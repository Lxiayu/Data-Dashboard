# -*- coding: utf-8 -*-
"""M5 智能预警规则引擎（设计文档 §11，BRD 表 12）。

- R1–R7 阈值全部读 app_config（版本化留痕，PUT /api/config）；
- 触发顺序：先成熟度/样本量检查，再判绝对阈值；
- 同根因（rule|lang|drama|version|metric）合并更新 last_seen，不重复轰炸；
  条件消失时 open 预警自动 resolved（accepted/in_progress 不自动关闭）；
- 评估时机：写入后增量（受影响语种）+ 启动全量 + 每日 00:05 全量复核；
- 结果写 alert 表并 SSE 广播 alert_new / alert_updated（§12.3 载荷）；
- 简报五段式：文本由 i18n 模板键+参数生成（brief.*），9 语言可用；
- 处置闭环：接受/驳回/转交/关闭必填理由 → alert_action（A09/A10）。

近似口径（数据源限制，均在 evidence/简报中注明）：
- R3 审校产能：resource_calendar 无 reviewer 行时用配置 r3_review_capacity_per_day；
- R4 预算：数据集无预算字段，以该语种平均单集成本为预算代理；
- R6 负向评论：情感分 < r6_negative_sentiment 的记录的评论数占比。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta

from . import db

SEVERITY = {"R1": "high", "R2": "medium", "R3": "high", "R4": "medium",
            "R5": "high", "R6": "medium", "R7": "data"}
OPEN_STATUSES = ("open", "accepted", "in_progress")
TERMINAL_STATUSES = ("closed", "rejected", "resolved")
# 处置状态机（A09）：action → (允许的当前状态集合, 目标状态)
TRANSITIONS = {
    "accept":   ({"open"}, "accepted"),
    "reject":   ({"open"}, "rejected"),
    "transfer": ({"open", "accepted", "in_progress"}, "in_progress"),
    "close":    ({"accepted", "in_progress"}, "closed"),
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def cfg(conn: sqlite3.Connection) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_config")}


def _f(c: dict, key: str, default: float) -> float:
    try:
        return float(c.get(key, default))
    except (TypeError, ValueError):
        return default


def _anchor(conn: sqlite3.Connection) -> str:
    """数据锚点 = 最大统计日期（历史数据集不以今天为窗口基准）。"""
    return conn.execute("SELECT MAX(stat_date) FROM fact_record").fetchone()[0] or date.today().isoformat()


def _shift(d: str, days: int) -> str:
    return (date.fromisoformat(d) + timedelta(days=days)).isoformat()


def _lang_scope(langs: list[str] | None) -> tuple[str, list]:
    if langs:
        return f" AND lang_code IN ({','.join('?' * len(langs))})", list(langs)
    return "", []


def _alert_key(rule: str, lang=None, drama=None, version=None, metric=None) -> str:
    return "|".join([rule, lang or "", drama or "", version or "", metric or ""])


def _event(row: dict, kind: str) -> dict:
    return {"event": kind, "data": {k: row[k] for k in (
        "alert_id", "rule_code", "severity", "lang_code", "drama_id", "version_id",
        "metric_name", "metric_value", "threshold", "sample_n", "status")}}


# ---------------------------------------------------------------- 规则候选
def _r1(conn, c, langs) -> list[dict]:
    """单语种单日审核通过率<floor 且提交≥min，连续 N 日（v_version 口径）。"""
    floor = _f(c, "review_pass_floor", 0.9)
    min_n = int(_f(c, "r1_min_submissions", 20))
    need_days = int(_f(c, "r1_consecutive_days", 2))
    scope, args = _lang_scope(langs)
    rows = conn.execute(f"""SELECT lang_code lang, stat_date d, COUNT(*) submitted,
        SUM(review_status='通过') passed FROM v_version
        WHERE review_status IN ('通过','驳回'){scope}
        GROUP BY 1,2 HAVING submitted >= ? ORDER BY 1,2""", args + [min_n]).fetchall()
    by_lang: dict[str, list] = {}
    for r in rows:
        if r["passed"] / r["submitted"] < floor:
            by_lang.setdefault(r["lang"], []).append(dict(r))
    out = []
    for lang, days in by_lang.items():
        # 拆连续日期段（每日均低于阈值且样本达标），取最长段
        runs, cur = [], [days[0]]
        for prev, day in zip(days, days[1:]):
            if (date.fromisoformat(day["d"]) - date.fromisoformat(prev["d"])).days == 1:
                cur.append(day)
            else:
                runs.append(cur); cur = [day]
        runs.append(cur)
        run = max(runs, key=len)
        if len(run) < need_days:
            continue
        d1, d2 = run[0]["d"], run[-1]["d"]
        sample = sum(x["submitted"] for x in run)
        worst = min(x["passed"] / x["submitted"] for x in run)
        dist = [dict(r) for r in conn.execute("""SELECT reject_reason name, COUNT(*) n
            FROM v_version WHERE lang_code=? AND stat_date BETWEEN ? AND ?
            AND review_status='驳回' GROUP BY 1 ORDER BY n DESC""", [lang, d1, d2])]
        recs = [r[0] for r in conn.execute("""SELECT record_id FROM v_version
            WHERE lang_code=? AND stat_date BETWEEN ? AND ? AND review_status='驳回'
            ORDER BY record_id LIMIT 10""", [lang, d1, d2])]
        out.append({"key": _alert_key("R1", lang=lang), "rule": "R1", "lang": lang,
                    "metric": "review_pass_rate", "value": worst, "threshold": floor,
                    "w1": d1, "w2": d2, "n": sample,
                    "evidence": {"days": run, "reject_dist": dist, "records": recs,
                                 "drill": {"lang": lang, "d1": d1, "d2": d2, "status": "驳回"}}})
    return out


def _r2(conn, c, langs) -> list[dict]:
    """翻译/配音一次通过率环比下降≥drop_pp 且两窗样本≥min（14 日窗，计划上线日归属）。"""
    drop_pp = _f(c, "r2_drop_pp", 0.10)
    min_n = int(_f(c, "r2_min_sample", 30))
    win = int(_f(c, "r2_window_days", 14))
    anchor = _anchor(conn)
    cur1, cur2 = _shift(anchor, -(win - 1)), anchor
    prev1, prev2 = _shift(cur1, -win), _shift(cur1, -1)
    scope, args = _lang_scope(langs)
    out = []
    for stage, col in (("trans", "trans_result"), ("dub", "dub_result")):
        def window(d1, d2):
            return {r["lang"]: dict(r) for r in conn.execute(f"""SELECT lang_code lang,
                COUNT(*) delivered, SUM({col}='一次通过') fp FROM v_version
                WHERE {col} IN ('一次通过','返修后通过')
                AND planned_launch_date BETWEEN ? AND ?{scope}
                GROUP BY 1""", [d1, d2] + args)}
        cur, prev = window(cur1, cur2), window(prev1, prev2)
        for lang in sorted(set(cur) & set(prev)):
            a, b = cur[lang], prev[lang]
            if a["delivered"] < min_n or b["delivered"] < min_n:
                continue
            ra, rb = a["fp"] / a["delivered"], b["fp"] / b["delivered"]
            if rb - ra < drop_pp:
                continue
            sup = [dict(r) for r in conn.execute(f"""SELECT supplier_id name, COUNT(*) n
                FROM v_version WHERE lang_code=? AND {col} IN ('一次通过','返修后通过')
                AND planned_launch_date BETWEEN ? AND ?
                GROUP BY 1 ORDER BY n DESC LIMIT 8""", [lang, cur1, cur2])]
            out.append({"key": _alert_key("R2", lang=lang, metric=f"{stage}_first_pass"),
                        "rule": "R2", "lang": lang, "metric": f"{stage}_first_pass",
                        "value": ra, "threshold": rb - drop_pp, "w1": cur1, "w2": cur2,
                        "n": a["delivered"],
                        "evidence": {"stage": stage, "cur_rate": ra, "prev_rate": rb,
                                     "cur_n": a["delivered"], "prev_n": b["delivered"],
                                     "drop_pp": rb - ra, "supplier_dist": sup,
                                     "drill": {"lang": lang, "d1": cur1, "d2": cur2}}})
    return out


def _r3(conn, c, langs) -> list[dict]:
    """平均周期>10 天且待审积压>3 天审核产能（全局；增量评估不触发）。"""
    cycle_max = _f(c, "r3_cycle_days", 10)
    backlog_max = _f(c, "r3_backlog_days", 3)
    anchor = _anchor(conn)
    avg_cycle = conn.execute("""SELECT AVG(cycle_days) FROM v_version
        WHERE actual_launch_date BETWEEN ? AND ?""",
                             [_shift(anchor, -29), anchor]).fetchone()[0]
    backlog = conn.execute("SELECT COUNT(*) FROM v_version WHERE review_status='未提交'").fetchone()[0]
    # 审校产能：日历有 reviewer 行则按周可用工时/7/平均审核工时；否则用配置默认（近似口径）
    reviewer_hours = conn.execute("""SELECT SUM(available_hours) FROM resource_calendar
        WHERE role='reviewer' AND week_start <= ? AND date(week_start,'+6 day') >= ?""",
                                  [anchor, anchor]).fetchone()[0]
    avg_hours = conn.execute("""SELECT AVG(review_hours) FROM v_version
        WHERE review_status IN ('通过','驳回') AND review_hours > 0""").fetchone()[0]
    if reviewer_hours and avg_hours:
        capacity = reviewer_hours / 7.0 / avg_hours
        capacity_src = "calendar"
    else:
        capacity = _f(c, "r3_review_capacity_per_day", 8)
        capacity_src = "config"
    if not avg_cycle or capacity <= 0:
        return []
    backlog_days = backlog / capacity
    if avg_cycle <= cycle_max or backlog_days <= backlog_max:
        return []
    return [{"key": _alert_key("R3"), "rule": "R3", "metric": "backlog_days",
             "value": backlog_days, "threshold": backlog_max,
             "w1": _shift(anchor, -29), "w2": anchor, "n": backlog,
             "evidence": {"avg_cycle": avg_cycle, "cycle_threshold": cycle_max,
                          "backlog": backlog, "capacity_per_day": capacity,
                          "capacity_src": capacity_src, "backlog_days": backlog_days,
                          "drill": {"status": "未提交"}}}]


def _r4(conn, c, langs) -> list[dict]:
    """单集成本>预算×ratio 且返修轮次≥min（预算=语种平均单集成本，近似口径）。"""
    ratio = _f(c, "cost_budget_ratio", 1.2)
    min_rw = int(_f(c, "r4_min_rework", 2))
    budgets = {r["lang"]: r["budget"] for r in conn.execute(
        "SELECT lang_code lang, AVG(episode_cost) budget FROM v_version "
        "WHERE episode_cost > 0 GROUP BY 1")}
    out = []
    for lang, budget in sorted(budgets.items()):
        if langs and lang not in langs:
            continue
        rows = conn.execute("""SELECT version_id, drama_id, record_id, episode,
            episode_cost, rework_rounds FROM v_version
            WHERE lang_code=? AND episode_cost > ? AND rework_rounds >= ?
            ORDER BY episode_cost DESC, version_id LIMIT 50""", [lang, budget * ratio, min_rw])
        for r in rows:
            out.append({"key": _alert_key("R4", lang=lang, version=r["version_id"]),
                        "rule": "R4", "lang": lang, "drama": r["drama_id"],
                        "version": r["version_id"], "metric": "episode_cost_ratio",
                        "value": r["episode_cost"] / budget, "threshold": ratio,
                        "w1": None, "w2": None, "n": r["rework_rounds"],
                        "evidence": {"cost": r["episode_cost"], "budget": budget,
                                     "rework": r["rework_rounds"], "records": [r["record_id"]],
                                     "drill": {"lang": lang, "drama": r["drama_id"],
                                               "episode": r["episode"]}}})
    return out


def _r5(conn, c, langs) -> list[dict]:
    """成熟窗口 ROI<shrink 连续 2 窗且成本≥min（语种×剧目；15 日窗，上线+30 日成熟）。"""
    shrink = _f(c, "roi_shrink_line", 0.8)
    min_cost = _f(c, "r5_min_cost", 50000)
    win = int(_f(c, "r5_window_days", 15))
    anchor = _anchor(conn)
    w2e = _shift(anchor, -30)                 # 最晚成熟上线日（+30 日窗口恰好完整）
    w2s = _shift(w2e, -(win - 1))
    w1e = _shift(w2s, -1)
    w1s = _shift(w1e, -(win - 1))
    scope, args = _lang_scope(langs)
    rows = conn.execute(f"""SELECT v.lang_code lang, v.drama_id drama,
        SUM(CASE WHEN v.actual_launch_date BETWEEN ? AND ? THEN v.episode_cost ELSE 0 END) c1,
        SUM(CASE WHEN v.actual_launch_date BETWEEN ? AND ? THEN r.revenue_30d ELSE 0 END) r1,
        SUM(CASE WHEN v.actual_launch_date BETWEEN ? AND ? THEN 1 ELSE 0 END) n1,
        SUM(CASE WHEN v.actual_launch_date BETWEEN ? AND ? THEN v.episode_cost ELSE 0 END) c2,
        SUM(CASE WHEN v.actual_launch_date BETWEEN ? AND ? THEN r.revenue_30d ELSE 0 END) r2,
        SUM(CASE WHEN v.actual_launch_date BETWEEN ? AND ? THEN 1 ELSE 0 END) n2
        FROM v_version v JOIN v_version_revenue r USING(version_id)
        WHERE v.actual_launch_date BETWEEN ? AND ?{scope}
        GROUP BY 1,2""",
                        [w1s, w1e, w1s, w1e, w1s, w1e,
                         w2s, w2e, w2s, w2e, w2s, w2e, w1s, w2e] + args).fetchall()
    out = []
    for r in rows:
        if not r["n1"] or not r["n2"] or not r["c1"] or not r["c2"]:
            continue
        if r["c1"] + r["c2"] < min_cost:
            continue
        roi1, roi2 = r["r1"] / r["c1"], r["r2"] / r["c2"]
        if roi1 >= shrink or roi2 >= shrink:
            continue
        out.append({"key": _alert_key("R5", lang=r["lang"], drama=r["drama"]),
                    "rule": "R5", "lang": r["lang"], "drama": r["drama"],
                    "metric": "window_roi", "value": (r["r1"] + r["r2"]) / (r["c1"] + r["c2"]),
                    "threshold": shrink, "w1": w1s, "w2": w2e, "n": r["n1"] + r["n2"],
                    "evidence": {"windows": [
                        {"start": w1s, "end": w1e, "cost": r["c1"], "revenue": r["r1"],
                         "roi": roi1, "n": r["n1"]},
                        {"start": w2s, "end": w2e, "cost": r["c2"], "revenue": r["r2"],
                         "roi": roi2, "n": r["n2"]}],
                        "total_cost": r["c1"] + r["c2"],
                        "drill": {"lang": r["lang"], "drama": r["drama"]}}})
    return out


def _r6(conn, c, langs) -> list[dict]:
    """负向评论占比>threshold 且有效评论≥min（近 30 日，语种×剧目）。"""
    thr = _f(c, "negative_ratio_alert", 0.25)
    min_n = int(_f(c, "r6_min_comments", 200))
    neg_sent = _f(c, "r6_negative_sentiment", 0.4)
    anchor = _anchor(conn)
    d1 = _shift(anchor, -29)
    scope, args = _lang_scope(langs)
    rows = conn.execute(f"""SELECT lang_code lang, drama_id drama, SUM(comments) total,
        SUM(CASE WHEN sentiment < ? THEN comments ELSE 0 END) neg,
        SUM(sentiment*comments)/NULLIF(SUM(comments),0) avg_sent
        FROM fact_record WHERE stat_date BETWEEN ? AND ? AND comments > 0{scope}
        GROUP BY 1,2 HAVING total >= ?""", [neg_sent, d1, anchor] + args + [min_n]).fetchall()
    out = []
    for r in rows:
        ratio = r["neg"] / r["total"]
        if ratio <= thr:
            continue
        out.append({"key": _alert_key("R6", lang=r["lang"], drama=r["drama"]),
                    "rule": "R6", "lang": r["lang"], "drama": r["drama"],
                    "metric": "negative_ratio", "value": ratio, "threshold": thr,
                    "w1": d1, "w2": anchor, "n": r["total"],
                    "evidence": {"neg_comments": r["neg"], "total_comments": r["total"],
                                 "avg_sentiment": r["avg_sent"], "neg_sentiment_below": neg_sent,
                                 "drill": {"lang": r["lang"], "drama": r["drama"],
                                           "d1": d1, "d2": anchor}}})
    return out


def _r7(conn, c, langs) -> list[dict]:
    """数据延迟>2h 占比或审核状态缺失占比>1%（全局；未解除时冻结经营建议）。"""
    delay_min = _f(c, "sync_delay_alert_minutes", 120)
    thr = _f(c, "r7_missing_ratio", 0.01)
    anchor = _anchor(conn)
    d1 = _shift(anchor, -29)
    r = conn.execute("""SELECT COUNT(*) n, SUM(delay_minutes > ?) over_d,
        SUM(review_status IS NULL) miss FROM fact_record
        WHERE stat_date BETWEEN ? AND ?""", [delay_min, d1, anchor]).fetchone()
    if not r["n"]:
        return []
    delay_ratio, miss_ratio = (r["over_d"] or 0) / r["n"], (r["miss"] or 0) / r["n"]
    if delay_ratio <= thr and miss_ratio <= thr:
        return []
    primary = "delay_ratio" if delay_ratio > thr else "missing_status_ratio"
    value = delay_ratio if primary == "delay_ratio" else miss_ratio
    return [{"key": _alert_key("R7"), "rule": "R7", "metric": primary,
             "value": value, "threshold": thr, "w1": d1, "w2": anchor, "n": r["n"],
             "evidence": {"over_delay": r["over_d"] or 0, "delay_threshold_min": delay_min,
                          "delay_ratio": delay_ratio, "missing_status": r["miss"] or 0,
                          "missing_ratio": miss_ratio, "records_n": r["n"],
                          "drill": {"d1": d1, "d2": anchor}}}]


# ---------------------------------------------------------------- 评估与合并
def evaluate(conn: sqlite3.Connection, langs: list[str] | None = None,
             full: bool = True) -> list[dict]:
    """在给定连接（事务）内评估并合并预警，返回待广播事件列表。

    full=True：R1–R7 全量 + 全部 open 预警自动解除判定；
    full=False：仅受影响语种的 R1/R2/R4/R5/R6（R3/R7 全局规则跳过）。
    """
    c = cfg(conn)
    cands: list[dict] = []
    cands += _r1(conn, c, langs)
    cands += _r2(conn, c, langs)
    cands += _r4(conn, c, langs)
    cands += _r5(conn, c, langs)
    cands += _r6(conn, c, langs)
    if full:
        cands += _r3(conn, c, langs)
        cands += _r7(conn, c, langs)
    now, today = _now(), date.today().strftime("%Y%m%d")
    seq = conn.execute("SELECT COUNT(*) FROM alert WHERE alert_id LIKE ?",
                       [f"AL-{today}-%"]).fetchone()[0]
    events: list[dict] = []
    seen_keys = set()
    for cand in cands:
        seen_keys.add(cand["key"])
        row = conn.execute("SELECT * FROM alert WHERE alert_key=?", [cand["key"]]).fetchone()
        ev_json = json.dumps(cand["evidence"], ensure_ascii=False)
        if row is None:
            seq += 1
            aid = f"AL-{today}-{seq:04d}"
            conn.execute("""INSERT INTO alert(alert_id, alert_key, rule_code, severity,
                lang_code, drama_id, version_id, metric_name, metric_value, threshold,
                window_start, window_end, sample_n, evidence, status, first_seen, last_seen)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         [aid, cand["key"], cand["rule"], SEVERITY[cand["rule"]],
                          cand.get("lang"), cand.get("drama"), cand.get("version"),
                          cand["metric"], cand["value"], cand["threshold"],
                          cand["w1"], cand["w2"], cand["n"], ev_json, "open", now, now])
            events.append(_event(dict(conn.execute("SELECT * FROM alert WHERE alert_id=?",
                                                   [aid]).fetchone()), "alert_new"))
        else:
            old = dict(row)
            if old["status"] in TERMINAL_STATUSES:
                # 已闭环预警再次触发 → 重新打开（处置历史保留在 alert_action）
                conn.execute("""UPDATE alert SET status='open', metric_value=?, threshold=?,
                    window_start=?, window_end=?, sample_n=?, evidence=?,
                    first_seen=?, last_seen=?, resolved_at=NULL, owner=NULL WHERE alert_id=?""",
                             [cand["value"], cand["threshold"], cand["w1"], cand["w2"],
                              cand["n"], ev_json, now, now, old["alert_id"]])
                events.append(_event(dict(conn.execute("SELECT * FROM alert WHERE alert_id=?",
                                                       [old["alert_id"]]).fetchone()), "alert_new"))
            else:
                changed = (old["metric_value"] != cand["value"] or old["sample_n"] != cand["n"]
                           or old["window_end"] != cand["w2"])
                conn.execute("""UPDATE alert SET metric_value=?, threshold=?, window_start=?,
                    window_end=?, sample_n=?, evidence=?, last_seen=? WHERE alert_id=?""",
                             [cand["value"], cand["threshold"], cand["w1"], cand["w2"],
                              cand["n"], ev_json, now, old["alert_id"]])
                if changed:
                    events.append(_event(dict(conn.execute("SELECT * FROM alert WHERE alert_id=?",
                                                           [old["alert_id"]]).fetchone()),
                                         "alert_updated"))
    # 自动解除：本轮评估范围内、条件已消失的 open 预警（人工处置中的不动）
    if full:
        stale_sql, stale_args = "SELECT * FROM alert WHERE status='open'", []
    elif langs:
        ph = ",".join("?" * len(langs))
        stale_sql = (f"SELECT * FROM alert WHERE status='open' AND rule_code!='R4' "
                     f"AND lang_code IN ({ph})")
        stale_args = list(langs)
    else:
        stale_sql, stale_args = "SELECT * FROM alert WHERE 0", []
    for row in conn.execute(stale_sql, stale_args).fetchall():
        if row["alert_key"] not in seen_keys:
            conn.execute("UPDATE alert SET status='resolved', resolved_at=?, last_seen=? "
                         "WHERE alert_id=?", [now, now, row["alert_id"]])
            events.append(_event(dict(conn.execute("SELECT * FROM alert WHERE alert_id=?",
                                                   [row["alert_id"]]).fetchone()), "alert_updated"))
    return events


def _publish(events: list[dict]) -> None:
    from .realtime import bus
    for ev in events:
        bus.publish(ev["event"], ev["data"])


def run_full() -> dict:
    """全量评估（启动 / 每日 00:05 / 手动 / 阈值变更后）。"""
    with db.WRITE_LOCK, db.get_conn() as conn:
        events = evaluate(conn, full=True)
    _publish(events)
    return {"new": sum(e["event"] == "alert_new" for e in events),
            "updated": sum(e["event"] == "alert_updated" for e in events)}


# 写入后增量评估：后台单工作线程 + 语种集合并（200ms 合并窗），
# 避免评估计算阻塞写入链路（模拟器 0.5s/条场景，M3 时延口径不回退）。
_pending: set[str] = set()
_cv = threading.Condition()
_worker: threading.Thread | None = None


def _eval_worker() -> None:
    while True:
        with _cv:
            while not _pending:
                _cv.wait()
            langs = set(_pending)
            _pending.clear()
        time.sleep(0.2)                      # 合并突发写入
        with _cv:
            langs |= _pending
            _pending.clear()
        try:
            with db.WRITE_LOCK, db.get_conn() as conn:
                events = evaluate(conn, langs=sorted(langs), full=False)
            _publish(events)
        except Exception as exc:  # pragma: no cover
            print(f"[alerts] incremental evaluate failed: {exc}")


def evaluate_after_write(records: list[dict]) -> None:
    """写入后增量评估（异步合并）：仅受影响语种，R3/R7 留待全量复核。"""
    global _worker
    langs = {r["lang_code"] for r in records if r.get("lang_code")}
    if not langs:
        return
    with _cv:
        _pending.update(langs)
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_eval_worker, name="alerts-eval", daemon=True)
            _worker.start()
        _cv.notify()


def advice_frozen(conn: sqlite3.Connection) -> bool:
    """R7 未解除 → 全局冻结经营建议（§11.4）。"""
    return conn.execute(
        "SELECT 1 FROM alert WHERE rule_code='R7' AND status IN ('open','accepted','in_progress') "
        "LIMIT 1").fetchone() is not None


# ---------------------------------------------------------------- 列表 / 简报 / 处置
def list_alerts(conn, status: str | None = None, severity: str | None = None,
                rule: str | None = None, limit: int = 200) -> list[dict]:
    sql, args = "SELECT * FROM alert WHERE 1=1", []
    if status:
        sql += " AND status=?"; args.append(status)
    if severity:
        sql += " AND severity=?"; args.append(severity)
    if rule:
        sql += " AND rule_code=?"; args.append(rule)
    sql += " ORDER BY COALESCE(last_seen, first_seen) DESC, alert_id LIMIT ?"
    args.append(max(1, min(limit, 500)))
    return [dict(r) for r in conn.execute(sql, args)]


# 指标值类型（前端按 kind 选择 Intl 格式）
METRIC_KIND = {
    "review_pass_rate": "rate", "trans_first_pass": "rate", "dub_first_pass": "rate",
    "window_roi": "rate", "negative_ratio": "rate", "delay_ratio": "rate",
    "missing_status_ratio": "rate", "backlog_days": "days", "episode_cost_ratio": "ratio",
}


def _ev_rows(rule: str, e: dict) -> list[dict]:
    """证据区行：name 走 metric.*/field.*/te() 翻译，n 按 kind 格式化。"""
    if rule == "R1":
        return ([{"name": x["name"], "n": x["n"], "kind": "count"} for x in e.get("reject_dist", [])]
                + [{"name": x["d"], "n": x["submitted"], "kind": "count"} for x in e.get("days", [])])
    if rule == "R2":
        return [{"name": x["name"], "n": x["n"], "kind": "count"} for x in e.get("supplier_dist", [])]
    if rule == "R3":
        return [{"name": "avg_cycle_days", "n": e["avg_cycle"], "kind": "days"},
                {"name": "backlog", "n": e["backlog"], "kind": "count"},
                {"name": "capacity_per_day", "n": e["capacity_per_day"], "kind": "days"}]
    if rule == "R4":
        return [{"name": "episode_cost", "n": e["cost"], "kind": "money"},
                {"name": "budget_proxy", "n": e["budget"], "kind": "money"},
                {"name": "rework_rounds", "n": e["rework"], "kind": "count"}]
    if rule == "R5":
        return [{"name": f'{w["start"]} → {w["end"]}', "n": w["roi"], "kind": "rate"}
                for w in e.get("windows", [])]
    if rule == "R6":
        return [{"name": "neg_comments", "n": e["neg_comments"], "kind": "count"},
                {"name": "total_comments", "n": e["total_comments"], "kind": "count"}]
    if rule == "R7":
        return [{"name": "over_delay", "n": e["over_delay"], "kind": "count"},
                {"name": "missing_status", "n": e["missing_status"], "kind": "count"},
                {"name": "records_n", "n": e["records_n"], "kind": "count"}]
    return []


def brief(conn, alert_id: str) -> dict | None:
    """五段式结构化简报（§11.3）：i18n 模板键+参数，数字可下钻。"""
    row = conn.execute("SELECT * FROM alert WHERE alert_id=?", [alert_id]).fetchone()
    if not row:
        return None
    a = dict(row)
    e = json.loads(a.get("evidence") or "{}")
    rule = a["rule_code"]
    kind = METRIC_KIND.get(a["metric_name"], "count")
    sections = [
        {"id": "situation", "key": "brief.situation",
         "params": {"rule": rule, "metric": a["metric_name"], "value": a["metric_value"],
                    "threshold": a["threshold"], "n": a["sample_n"], "kind": kind}},
        {"id": "attribution", "key": f"brief.attribution.{rule}", "params": {}},
        {"id": "impact", "key": f"brief.impact.{rule}", "params": {}},
        {"id": "action", "key": f"brief.action.{rule}", "params": {}},
        {"id": "followup", "key": "brief.followup", "params": {"hours": 48}},
    ]
    history = [dict(r) for r in conn.execute(
        "SELECT action, reason, operator, created_at FROM alert_action "
        "WHERE alert_id=? ORDER BY id", [alert_id])]
    return {"alert": a, "sections": sections, "evidence": _ev_rows(rule, e),
            "records": e.get("records", []), "drill": e.get("drill", {}),
            "actions": [act for act, (allowed, _) in TRANSITIONS.items()
                        if a["status"] in allowed],
            "history": history}


def apply_action(conn, alert_id: str, action: str, reason: str,
                 operator: str | None) -> tuple[str | None, dict | None]:
    """处置闭环（A09）：必填理由 → alert_action；返回 (错误码, 更新后的预警)。"""
    row = conn.execute("SELECT * FROM alert WHERE alert_id=?", [alert_id]).fetchone()
    if not row:
        return "not_found", None
    if action not in TRANSITIONS:
        return "unknown_action", None
    if not (reason or "").strip():
        return "reason_required", None
    allowed, target = TRANSITIONS[action]
    if row["status"] not in allowed:
        return "invalid_transition", None
    now = _now()
    owner = (operator or "operator") if action == "transfer" else row["owner"]
    resolved = now if target in ("closed", "rejected") else None
    conn.execute("UPDATE alert SET status=?, owner=?, resolved_at=?, last_seen=? WHERE alert_id=?",
                 [target, owner, resolved, now, alert_id])
    conn.execute("INSERT INTO alert_action(alert_id, action, reason, operator) VALUES (?,?,?,?)",
                 [alert_id, action, reason.strip(), operator or "operator"])
    return None, dict(conn.execute("SELECT * FROM alert WHERE alert_id=?", [alert_id]).fetchone())
