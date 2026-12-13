# -*- coding: utf-8 -*-
"""指标计算层（设计文档 §5/§6/§8/§12）：统一筛选构建器 + 九看板聚合。

口径强制：
- 版本级指标查 v_version；效果窗口收入查 v_version_revenue；
- 比率 = SUM(分子)/NULLIF(SUM(分母),0)，零分母 → None → 前端"—"；
- 无数据源的指标返回 value=None + na="数据源未接入"，不伪造数值；
- 近似口径一律在 tip 中注明。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta

from .schemas import LAUNCH_STATUSES, REVIEW_STATUSES

PASS2 = ("一次通过", "返修后通过")
DEFAULT_D1, DEFAULT_D2 = "2026-11-01", "2026-11-30"
DIM_COLS = {"lang": "lang_code", "market": "market", "drama": "drama_id", "supplier": "supplier_id"}

# 剧目名题材元素词典（关键词云演示口径：子串匹配，无分词依赖；
# 新剧目名含词典词即自动命中；权重=窗口内上线版本30日归因收入）
TITLE_WORDS = ("总裁", "替身", "重生", "逆袭", "谎言", "失忆", "首富", "离婚", "前夫", "复合",
               "豪门", "养女", "闪婚", "归来", "少年", "夜色", "情深", "赘婿")


@dataclass
class Filters:
    d1: str = DEFAULT_D1
    d2: str = DEFAULT_D2
    lang: list[str] = field(default_factory=list)
    market: list[str] = field(default_factory=list)
    drama: list[str] = field(default_factory=list)
    supplier: list[str] = field(default_factory=list)
    e1: int | None = None
    e2: int | None = None
    status: str | None = None
    anomaly: bool = False

    @classmethod
    def from_params(cls, p: dict) -> "Filters":
        def csv(key):
            v = (p.get(key) or "").strip()
            return [x for x in v.split(",") if x] if v else []

        def int_or_none(key):
            v = (p.get(key) or "").strip()
            try:
                return int(v) if v else None
            except ValueError:
                return None

        d1 = (p.get("d1") or DEFAULT_D1).strip()
        d2 = (p.get("d2") or DEFAULT_D2).strip()
        try:
            date.fromisoformat(d1)
            date.fromisoformat(d2)
        except ValueError:
            d1, d2 = DEFAULT_D1, DEFAULT_D2
        if d1 > d2:
            d1, d2 = d2, d1
        status = (p.get("status") or "").strip() or None
        if status and status not in LAUNCH_STATUSES and status not in REVIEW_STATUSES:
            status = None
        return cls(d1=d1, d2=d2, lang=csv("lang"), market=csv("market"),
                   drama=csv("drama"), supplier=csv("supplier"),
                   e1=int_or_none("e1"), e2=int_or_none("e2"),
                   status=status, anomaly=(p.get("anomaly") in ("1", "true", "on")))

    def _dim_sql(self, alias: str) -> tuple[str, list]:
        sql, args = "", []
        for key, col in DIM_COLS.items():
            vals = getattr(self, key)
            if vals:
                sql += f" AND {alias}.{col} IN ({','.join('?' * len(vals))})"
                args += vals
        if self.e1 is not None:
            sql += f" AND {alias}.episode >= ?"
            args.append(self.e1)
        if self.e2 is not None:
            sql += f" AND {alias}.episode <= ?"
            args.append(self.e2)
        if self.status:
            col = "launch_status" if self.status in LAUNCH_STATUSES else "review_status"
            sql += f" AND {alias}.{col} = ?"
            args.append(self.status)
        return sql, args

    def fact_where(self, alias: str = "f") -> tuple[str, list]:
        """日增量事实表：日期作用于 stat_date。"""
        sql = f"{alias}.stat_date BETWEEN ? AND ?"
        args = [self.d1, self.d2]
        s, a = self._dim_sql(alias)
        sql += s
        args += a
        if self.anomaly:
            sql += f" AND {alias}.anomaly_flag = '是'"
        return sql, args

    def version_where(self, alias: str = "v", date_col: str = "planned_launch_date") -> tuple[str, list]:
        """版本级：日期默认作用于计划上线日（窗口内计划交付的版本）。"""
        sql = f"{alias}.{date_col} BETWEEN ? AND ?"
        args = [self.d1, self.d2]
        s, a = self._dim_sql(alias)
        sql += s
        args += a
        if self.anomaly:
            sql += f" AND {alias}.anomaly_flag = '是'"
        return sql, args


def ratio(num, den):
    if num is None or den in (None, 0):
        return None
    return num / den


def kpi(key, label, value, unit="", tip="", num=None, den=None, na=None):
    return {"key": key, "label": label, "value": value, "unit": unit,
            "tip": tip, "num": num, "den": den, "na": na}


def monday_of(d: str) -> str:
    dt = date.fromisoformat(d)
    return (dt - timedelta(days=dt.weekday())).isoformat()


def rows_dicts(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]
# ---------------------------------------------------------------- 1 首页
def board_home(c: sqlite3.Connection, f: Filters) -> dict:
    vw, va = f.version_where()
    r = c.execute(f"""SELECT COUNT(*) n,
        SUM(trans_result IN ('一次通过','返修后通过') AND dub_result IN ('一次通过','返修后通过')
            AND review_status='通过') ready,
        SUM(actual_launch_date IS NOT NULL) launched,
        AVG(CASE WHEN actual_launch_date IS NOT NULL THEN cycle_days END) avg_cycle
        FROM v_version v WHERE {vw}""", va).fetchone()
    ew, ea = f.version_where(date_col="actual_launch_date")
    rev = c.execute(f"""SELECT SUM(r.revenue_30d) rev, SUM(v.episode_cost) cost
        FROM v_version v JOIN v_version_revenue r USING(version_id) WHERE {ew}""", ea).fetchone()
    kpis = [
        kpi("readiness", "本地化就绪率", ratio(r["ready"], r["n"]), "%",
            "翻译/配音/审核均通过 ÷ 窗口内计划上线版本（BRD 首页核心）", r["ready"], r["n"]),
        kpi("launched", "完成上线版本数", r["launched"], "个", "窗口内计划且已实际上线的版本"),
        kpi("avg_cycle", "平均本地化周期", r["avg_cycle"], "天", "已上线版本：实际上线−入库（日历日）"),
        kpi("roi", "30日整体ROI", ratio(rev["rev"], rev["cost"]), "%",
            "窗口内上线版本的30日归因收入 ÷ 本地化总成本（非因果增量）", rev["rev"], rev["cost"]),
    ]
    funnel = c.execute(f"""SELECT COUNT(*) s1,
        SUM(trans_result IN ('一次通过','返修后通过')) s2,
        SUM(trans_result IN ('一次通过','返修后通过') AND dub_result IN ('一次通过','返修后通过')) s3,
        SUM(trans_result IN ('一次通过','返修后通过') AND dub_result IN ('一次通过','返修后通过')
            AND review_status='通过') s4,
        SUM(trans_result IN ('一次通过','返修后通过') AND dub_result IN ('一次通过','返修后通过')
            AND review_status='通过' AND actual_launch_date IS NOT NULL) s5
        FROM v_version v WHERE {vw}""", va).fetchone()
    daily = rows_dicts(c.execute(f"""SELECT actual_launch_date d, COUNT(*) n, AVG(cycle_days) cyc
        FROM v_version v WHERE {vw} AND actual_launch_date IS NOT NULL
        GROUP BY 1 ORDER BY 1""", va))
    lang_roi = rows_dicts(c.execute(f"""SELECT v.lang_code lang, SUM(r.revenue_30d) rev,
        SUM(v.episode_cost) cost, COUNT(*) n
        FROM v_version v JOIN v_version_revenue r USING(version_id) WHERE {ew}
        GROUP BY 1 ORDER BY 1""", ea))
    for x in lang_roi:
        x["roi"] = ratio(x["rev"], x["cost"])
    drama_prog = rows_dicts(c.execute(f"""SELECT drama_id, MAX(drama_name) drama_name, COUNT(*) total,
        SUM(trans_result IN ('一次通过','返修后通过')) trans_done,
        SUM(dub_result IN ('一次通过','返修后通过')) dub_done
        FROM v_version v WHERE {vw} GROUP BY 1 ORDER BY 1""", va))
    return {"kpis": kpis,
            "charts": {"funnel": [funnel[f"s{i}"] for i in range(1, 6)],
                       "daily_output": daily, "lang_roi": lang_roi, "drama_progress": drama_prog}}


# ---------------------------------------------------------------- 2 翻译管理
def board_trans(c: sqlite3.Connection, f: Filters) -> dict:
    vw, va = f.version_where()
    r = c.execute(f"""SELECT
        SUM(trans_result='一次通过') fp,
        SUM(trans_result IN ('一次通过','返修后通过')) delivered,
        SUM(trans_result='返修后通过') rework,
        SUM(episode_cost) cost, SUM(trans_words) words, SUM(labor_hours) hours
        FROM v_version v WHERE {vw}""", va).fetchone()
    kpis = [
        kpi("trans_first_pass", "翻译一次通过率", ratio(r["fp"], r["delivered"]), "%",
            "首轮合格 ÷ 首轮交付（返修后通过不计分子；未完成不计分母）", r["fp"], r["delivered"]),
        kpi("trans_rework", "翻译返修率", ratio(r["rework"], r["delivered"]), "%",
            "返修后通过 ÷ 已交付", r["rework"], r["delivered"]),
        kpi("cost_per_1k", "千字翻译成本", ratio((r["cost"] or 0) * 1000, r["words"]), "元",
            "近似口径：无独立翻译成本字段，以单集本地化成本÷字数×1000", r["cost"], r["words"]),
        kpi("trans_capacity", "翻译产能", ratio((r["words"] or 0) * 8, r["hours"]), "字/人日",
            "字数 ÷ 总工时 × 8h/人日（工时为版本级总工时近似）"),
    ]
    by_lang = rows_dicts(c.execute(f"""SELECT lang_code lang,
        SUM(trans_result='一次通过') fp, SUM(trans_result='返修后通过') rw,
        SUM(trans_result='未完成') un, COUNT(*) n
        FROM v_version v WHERE {vw} GROUP BY 1 ORDER BY 1""", va))
    scatter = rows_dicts(c.execute(f"""SELECT translator_id id, translator_id name,
        COUNT(*) n, SUM(trans_words) words, SUM(episode_cost) cost,
        SUM(trans_result='一次通过') fp,
        SUM(trans_result IN ('一次通过','返修后通过')) delivered
        FROM v_version v WHERE {vw} AND translator_id IS NOT NULL GROUP BY 1""", va))
    for x in scatter:
        x["cost_1k"] = ratio((x["cost"] or 0) * 1000, x["words"])
        x["fp_rate"] = ratio(x["fp"], x["delivered"])
    rework_hist = rows_dicts(c.execute(f"""SELECT MIN(rework_rounds,4) rounds, COUNT(*) n
        FROM v_version v WHERE {vw} GROUP BY 1 ORDER BY 1""", va))
    supplier = rows_dicts(c.execute(f"""SELECT supplier_id id, supplier_id name, COUNT(*) n,
        SUM(trans_result='一次通过') fp,
        SUM(trans_result IN ('一次通过','返修后通过')) delivered
        FROM v_version v WHERE {vw} GROUP BY 1 ORDER BY 1""", va))
    for x in supplier:
        x["fp_rate"] = ratio(x["fp"], x["delivered"])
    table = rows_dicts(c.execute(f"""SELECT version_id, drama_name, lang_code, translator_id,
        trans_words, trans_result, rework_rounds, supplier_id, episode_cost
        FROM v_version v WHERE {vw} ORDER BY rework_rounds DESC, version_id LIMIT 100""", va))
    return {"kpis": kpis, "charts": {"by_lang": by_lang, "translator_scatter": scatter,
            "rework_hist": rework_hist, "supplier": supplier}, "table": table}
# ---------------------------------------------------------------- 3 配音制作
def board_dub(c: sqlite3.Connection, f: Filters) -> dict:
    vw, va = f.version_where()
    r = c.execute(f"""SELECT SUM(dub_result='一次通过') fp,
        SUM(dub_result IN ('一次通过','返修后通过')) delivered,
        SUM(dub_result='返修后通过') rework,
        SUM(dub_minutes) minutes, SUM(labor_hours) hours, AVG(episode_cost) avg_cost
        FROM v_version v WHERE {vw}""", va).fetchone()
    kpis = [
        kpi("dub_first_pass", "配音一次通过率", ratio(r["fp"], r["delivered"]), "%",
            "首轮合格集数 ÷ 首轮交付验收集数（重录后通过不计分子）", r["fp"], r["delivered"]),
        kpi("dub_rework", "配音返工率", ratio(r["rework"], r["delivered"]), "%",
            "返修后通过 ÷ 已交付", r["rework"], r["delivered"]),
        kpi("dub_cost", "单集配音成本", None, "元", na="数据源未接入",
            tip="数据集无独立配音成本字段，二期接入成本台账后启用"),
        kpi("dub_capacity", "配音产能", ratio((r["minutes"] or 0) * 8, r["hours"]), "分钟/人日",
            "配音时长 ÷ 版本总工时 × 8h/人日（近似口径）"),
    ]
    drama_prog = rows_dicts(c.execute(f"""SELECT drama_id, MAX(drama_name) drama_name, COUNT(*) total,
        SUM(dub_result IN ('一次通过','返修后通过')) done
        FROM v_version v WHERE {vw} GROUP BY 1 ORDER BY 1""", va))
    dubber = rows_dicts(c.execute(f"""SELECT dubber_id id, dubber_id name, COUNT(*) n,
        SUM(dub_result='一次通过') fp, SUM(dub_result IN ('一次通过','返修后通过')) delivered
        FROM v_version v WHERE {vw} AND dubber_id IS NOT NULL GROUP BY 1
        HAVING delivered > 0 ORDER BY fp*1.0/delivered DESC, dubber_id LIMIT 15""", va))
    for x in dubber:
        x["fp_rate"] = ratio(x["fp"], x["delivered"])
    heat = rows_dicts(c.execute(f"""SELECT lang_code lang, dub_result res, COUNT(*) n
        FROM v_version v WHERE {vw} GROUP BY 1,2""", va))
    rework_est = {"rework_episodes": r["rework"] or 0, "avg_episode_cost": r["avg_cost"],
                  "estimate": (r["rework"] or 0) * (r["avg_cost"] or 0),
                  "tip": "近似口径：返工集数 × 平均单集本地化成本（无独立配音成本字段）"}
    return {"kpis": kpis, "charts": {"drama_progress": drama_prog, "dubber_rank": dubber,
            "lang_heat": heat, "rework_estimate": rework_est}}


# ---------------------------------------------------------------- 4 版本管理
def board_version(c: sqlite3.Connection, f: Filters) -> dict:
    vw, va = f.version_where()
    r = c.execute(f"""SELECT COUNT(*) n,
        SUM(actual_launch_date IS NOT NULL) launched,
        SUM(launch_status='按期上线') ontime,
        SUM(trans_result='一次通过' AND dub_result='一次通过') first_accept,
        SUM(trans_result IN ('一次通过','返修后通过') AND dub_result IN ('一次通过','返修后通过')) both_delivered,
        SUM(actual_launch_date IS NULL AND review_status != '驳回') wip,
        COUNT(DISTINCT CASE WHEN actual_launch_date IS NOT NULL THEN lang_code END) langs_launched
        FROM v_version v WHERE {vw}""", va).fetchone()
    kpis = [
        kpi("ontime_delivery", "版本按期交付率", ratio(r["ontime"], r["launched"]), "%",
            "近似口径：按期上线 ÷ 已上线（数据集无独立打包交付节点）", r["ontime"], r["launched"]),
        kpi("first_accept", "一次验收通过率", ratio(r["first_accept"], r["both_delivered"]), "%",
            "翻译+配音均一次通过 ÷ 双环节已交付", r["first_accept"], r["both_delivered"]),
        kpi("lang_coverage", "多语种覆盖率", ratio(r["langs_launched"], 8), "%",
            "已上线语种数 ÷ 8 目标语种", r["langs_launched"], 8),
        kpi("wip", "在制版本数", r["wip"], "个", "未上线且未被驳回的版本"),
    ]
    gantt = rows_dicts(c.execute(f"""SELECT version_id, drama_name, lang_code, inbound_date,
        planned_launch_date, actual_launch_date,
        CAST(julianday(actual_launch_date)-julianday(planned_launch_date) AS INTEGER) delay_days,
        supplier_id
        FROM v_version v WHERE {vw} AND actual_launch_date IS NOT NULL
        ORDER BY delay_days DESC, version_id LIMIT 40""", va))
    delay_hist = rows_dicts(c.execute(f"""SELECT
        CAST(julianday(actual_launch_date)-julianday(planned_launch_date) AS INTEGER) d, COUNT(*) n
        FROM v_version v WHERE {vw} AND actual_launch_date > planned_launch_date
        GROUP BY 1 ORDER BY 1""", va))
    cycle_split = rows_dicts(c.execute(f"""SELECT lang_code lang, AVG(cycle_days) cycle,
        AVG(labor_hours/8.0) work_days
        FROM v_version v WHERE {vw} AND actual_launch_date IS NOT NULL GROUP BY 1 ORDER BY 1""", va))
    for x in cycle_split:
        x["wait_days"] = max(0.0, (x["cycle"] or 0) - (x["work_days"] or 0))
    table = rows_dicts(c.execute(f"""SELECT version_id, drama_name, lang_code, planned_launch_date,
        actual_launch_date,
        CAST(julianday(actual_launch_date)-julianday(planned_launch_date) AS INTEGER) delay_days,
        supplier_id, launch_status
        FROM v_version v WHERE {vw} AND actual_launch_date > planned_launch_date
        ORDER BY delay_days DESC, version_id LIMIT 50""", va))
    return {"kpis": kpis, "charts": {"gantt": gantt, "lang_coverage": r["langs_launched"],
            "delay_hist": delay_hist, "cycle_split": cycle_split}, "table": table}
# ---------------------------------------------------------------- 5 内容审核
def board_review(c: sqlite3.Connection, f: Filters) -> dict:
    vw, va = f.version_where()
    r = c.execute(f"""SELECT SUM(review_status='通过') passed,
        SUM(review_status IN ('通过','驳回')) submitted,
        SUM(review_status='未提交') backlog,
        SUM(review_status='通过' AND rework_rounds=0) first_pass,
        SUM(review_status IN ('通过','驳回') AND rework_rounds=0) first_submitted,
        AVG(CASE WHEN review_status IN ('通过','驳回') THEN review_hours END) avg_hours
        FROM v_version v WHERE {vw}""", va).fetchone()
    kpis = [
        kpi("review_pass", "内容审核通过率", ratio(r["passed"], r["submitted"]), "%",
            "通过 ÷ 已提交（同版本按最后一次结果，v_version 去重）", r["passed"], r["submitted"]),
        kpi("first_review", "首审通过率", ratio(r["first_pass"], r["first_submitted"]), "%",
            "近似口径：无返修轮次版本的审核通过率（无独立首审标记）", r["first_pass"], r["first_submitted"]),
        kpi("review_hours", "平均审核时效", r["avg_hours"], "小时", "已提交版本的审核耗时均值"),
        kpi("backlog", "待审积压量", r["backlog"], "个", "审核状态=未提交的版本"),
    ]
    pareto = rows_dicts(c.execute(f"""SELECT reject_reason reason, COUNT(*) n
        FROM v_version v WHERE {vw} AND review_status='驳回' GROUP BY 1 ORDER BY n DESC""", va))
    total = sum(x["n"] for x in pareto) or 0
    acc = 0
    for x in pareto:
        acc += x["n"]
        x["cum"] = acc / total if total else None
    lang_reason = rows_dicts(c.execute(f"""SELECT lang_code lang, reject_reason reason, COUNT(*) n
        FROM v_version v WHERE {vw} AND review_status='驳回' GROUP BY 1,2""", va))
    trend = rows_dicts(c.execute(f"""SELECT planned_launch_date d, AVG(review_hours) h, COUNT(*) n
        FROM v_version v WHERE {vw} AND review_status IN ('通过','驳回')
        GROUP BY 1 ORDER BY 1""", va))
    genre_risk = rows_dicts(c.execute(f"""SELECT genre, COUNT(*) submitted,
        SUM(review_status='驳回') rejected
        FROM v_version v WHERE {vw} AND review_status IN ('通过','驳回')
        GROUP BY 1 ORDER BY rejected DESC""", va))
    for x in genre_risk:
        x["reject_rate"] = ratio(x["rejected"], x["submitted"])
    return {"kpis": kpis, "charts": {"pareto": pareto, "lang_reason": lang_reason,
            "hours_trend": trend, "genre_risk": genre_risk}}


# ---------------------------------------------------------------- 6 上线发布
def board_launch(c: sqlite3.Connection, f: Filters) -> dict:
    vw, va = f.version_where()
    aw, aa = f.version_where(date_col="actual_launch_date")
    r = c.execute(f"""SELECT COUNT(*) planned, SUM(launch_status='按期上线') ontime
        FROM v_version v WHERE {vw}""", va).fetchone()
    a = c.execute(f"""SELECT COUNT(*) launched, COUNT(DISTINCT market) markets
        FROM v_version v WHERE {aw}""", aa).fetchone()
    delays = [x["d"] for x in c.execute(f"""SELECT CAST(julianday(actual_launch_date)-julianday(planned_launch_date) AS INT) d
        FROM v_version v WHERE {aw} AND actual_launch_date > planned_launch_date""", aa)]
    delays.sort()
    median = delays[len(delays) // 2] if delays else None
    kpis = [
        kpi("launch_ontime", "上线准时率", ratio(r["ontime"], r["planned"]), "%",
            "BRD F01：按期上线 ÷ 窗口内计划上线版本（日粒度按实际≤计划计，±2h 容差不可分辨）",
            r["ontime"], r["planned"]),
        kpi("delay_median", "上线延迟中位数", median, "天", "延期版本的实际−计划天数中位数"),
        kpi("markets", "市场覆盖数", a["markets"], "个", "窗口内实际上线覆盖的目标市场"),
        kpi("launched", "窗口上线版本数", a["launched"], "个", "实际上线日在窗口内的版本"),
    ]
    daily = rows_dicts(c.execute(f"""SELECT d, SUM(planned) planned, SUM(actual) actual FROM (
        SELECT planned_launch_date d, 1 planned, 0 actual FROM v_version v WHERE {vw}
        UNION ALL
        SELECT actual_launch_date d, 0, 1 FROM v_version v WHERE {aw})
        GROUP BY d ORDER BY d""", va + aa))
    delay_hist = rows_dicts(c.execute(f"""SELECT
        CAST(julianday(actual_launch_date)-julianday(planned_launch_date) AS INTEGER) d, COUNT(*) n
        FROM v_version v WHERE {aw} AND actual_launch_date > planned_launch_date
        GROUP BY 1 ORDER BY 1""", aa))
    table = rows_dicts(c.execute(f"""SELECT version_id, drama_name, lang_code, market,
        planned_launch_date, actual_launch_date, launch_status,
        CAST(julianday(actual_launch_date)-julianday(planned_launch_date) AS INTEGER) delay_days
        FROM v_version v WHERE {aw} ORDER BY actual_launch_date DESC, version_id LIMIT 100""", aa))
    # 上线题材结构（版本级去重、实际上线日在窗口内；dramas 供点击→题材剧目筛选）
    gagg: dict[str, dict] = {}
    for gr in c.execute(f"""SELECT genre, drama_id, COUNT(*) n FROM v_version v
        WHERE {aw} AND genre IS NOT NULL AND genre != '' GROUP BY 1, 2""", aa):
        ga = gagg.setdefault(gr["genre"], {"genre": gr["genre"], "launched": 0, "dramas": []})
        ga["launched"] += gr["n"]
        ga["dramas"].append(gr["drama_id"])
    genre_launch = sorted(gagg.values(), key=lambda x: (-x["launched"], x["genre"]))
    gtot = sum(x["launched"] for x in genre_launch)
    for x in genre_launch:
        x["share"] = ratio(x["launched"], gtot)
        x["dramas"].sort()
    placeholders = [kpi("day1_playable", "首日可播放率", None, "%", na="数据源未接入"),
                    kpi("rollback", "发布回滚率", None, "%", na="数据源未接入")]
    return {"kpis": kpis + placeholders,
            "charts": {"daily": daily, "delay_hist": delay_hist, "genre_launch": genre_launch},
            "table": table}
# ---------------------------------------------------------------- 7 效果分析
def board_effect(c: sqlite3.Connection, f: Filters) -> dict:
    aw, aa = f.version_where(date_col="actual_launch_date")
    fw, fa = f.fact_where()
    r = c.execute(f"""SELECT SUM(r.revenue_30d) rev, SUM(v.episode_cost) cost, COUNT(*) n
        FROM v_version v JOIN v_version_revenue r USING(version_id) WHERE {aw}""", aa).fetchone()
    beh = c.execute(f"""SELECT SUM(viewers) viewers, SUM(complete_viewers) complete,
        SUM(payers) payers FROM fact_record f WHERE {fw}""", fa).fetchone()
    kpis = [
        kpi("roi", "本地化ROI", ratio(r["rev"], r["cost"]), "%",
            "窗口内上线版本：30日归因收入 ÷ 本地化总成本（非因果增量；100%观察线/80%红线）",
            r["rev"], r["cost"]),
        kpi("revenue_30d", "30日归因收入", r["rev"], "元", "v_version_revenue 固定30日窗口，退款已扣"),
        kpi("completion", "完播率", ratio(beh["complete"], beh["viewers"]), "%",
            "完播人数 ÷ 播放人数（窗口内日增量汇总）", beh["complete"], beh["viewers"]),
        kpi("pay_conv", "付费转化率", ratio(beh["payers"], beh["viewers"]), "%",
            "付费人数 ÷ 播放人数", beh["payers"], beh["viewers"]),
    ]
    lang = rows_dicts(c.execute(f"""SELECT v.lang_code lang, SUM(r.revenue_30d) rev,
        SUM(v.episode_cost) cost, AVG(v.episode_cost) avg_cost, COUNT(*) n
        FROM v_version v JOIN v_version_revenue r USING(version_id) WHERE {aw}
        GROUP BY 1 ORDER BY 1""", aa))
    for x in lang:
        x["roi"] = ratio(x["rev"], x["cost"])
    sentiment = rows_dicts(c.execute(f"""SELECT stat_date d,
        SUM(sentiment*comments)/NULLIF(SUM(comments),0) s, SUM(comments) comments
        FROM fact_record f WHERE {fw} AND comments > 0 GROUP BY 1 ORDER BY 1""", fa))
    for x in sentiment:
        x["neg_proxy"] = (1 - x["s"]) if x["s"] is not None else None
    # 模拟主题聚类（词典/信号映射，明确标注，非真实 NLP 聚类）
    sig = c.execute(f"""SELECT
        SUM(CASE WHEN reject_reason IN ('文化适配','宗教敏感') THEN 1 ELSE 0 END) culture,
        SUM(CASE WHEN reject_reason='字幕准确' THEN 1 ELSE 0 END) subtitle,
        SUM(dub_result='返修后通过') dub_rw FROM v_version v WHERE {aw}""", aa).fetchone()
    total_comments = c.execute(f"SELECT SUM(comments) n FROM fact_record f WHERE {fw}", fa).fetchone()["n"] or 0
    comp = ratio(beh["complete"], beh["viewers"]) or 0
    pay = ratio(beh["payers"], beh["viewers"]) or 0
    weights = {"文化不适": 1 + (sig["culture"] or 0) / 20, "字幕生硬": 1 + (sig["subtitle"] or 0) / 10,
               "配音出戏": 1 + (sig["dub_rw"] or 0) / 40, "剧情节奏": 1 + max(0, 0.6 - comp) * 5,
               "付费点不合理": 1 + max(0, 0.05 - pay) * 60}
    wsum = sum(weights.values())
    topics = [{"topic": k, "comments": round(total_comments * w / wsum), "share": w / wsum}
              for k, w in sorted(weights.items(), key=lambda kv: -kv[1])]
    # 剧目名关键词云（演示口径：固定词典子串分词，权重=窗口内上线版本30日归因收入；
    # 非真实评论文本——真实评论词云待二期评论原文接入，§11.5）
    drama_rev = rows_dicts(c.execute(f"""SELECT v.drama_id, MAX(v.drama_name) drama_name,
        SUM(r.revenue_30d) rev, COUNT(*) n
        FROM v_version v JOIN v_version_revenue r USING(version_id) WHERE {aw}
        GROUP BY 1""", aa))
    wagg: dict[str, dict] = {}
    for dr in drama_rev:
        for w in TITLE_WORDS:
            if w in (dr["drama_name"] or ""):
                wa = wagg.setdefault(w, {"word": w, "rev": 0.0, "n": 0, "dramas": []})
                wa["rev"] += dr["rev"] or 0
                wa["n"] += dr["n"]
                wa["dramas"].append({"id": dr["drama_id"], "name": dr["drama_name"]})
    title_words = sorted(wagg.values(), key=lambda x: -x["rev"])
    for x in title_words:
        x["dramas"].sort(key=lambda d: d["id"])
    immature = rows_dicts(c.execute(f"""SELECT version_id, lang_code, actual_launch_date,
        revenue_30d, CAST(julianday(date(actual_launch_date,'+30 day'))-julianday(date('now')) AS INT) days_left
        FROM v_version v JOIN v_version_revenue r USING(version_id)
        WHERE {aw} AND date(v.actual_launch_date,'+30 day') > date('now')
        ORDER BY actual_launch_date DESC, version_id LIMIT 50""", aa))
    return {"kpis": kpis, "charts": {"lang_roi_cost": lang, "revenue_share": lang,
            "sentiment": sentiment, "topics": topics,
            "topics_note": "模拟聚类：由驳回原因/返工/完播/付费信号词典映射生成，非真实NLP聚类",
            "title_words": title_words,
            "title_words_note": "演示口径：剧目名固定词典分词，权重=窗口内上线版本30日归因收入，非真实评论文本"},
            "immature": immature}
# ---------------------------------------------------------------- 8 资源管理
def board_res(c: sqlite3.Connection, f: Filters) -> dict:
    vw, va = f.version_where()
    # 工时归属：labor_hours 计译员、dub_minutes/60 计配音演员，周=计划上线所在周（近似口径）
    persons = rows_dicts(c.execute(f"""SELECT translator_id pid, translator_id name,
        'translator' role, planned_launch_date pld, SUM(labor_hours) hours
        FROM v_version v WHERE {vw} AND translator_id IS NOT NULL GROUP BY 1,4
        UNION ALL
        SELECT dubber_id, dubber_id, 'dubber', planned_launch_date, SUM(dub_minutes)/60.0
        FROM v_version v WHERE {vw} AND dubber_id IS NOT NULL GROUP BY 1,4""", va + va))
    demand: dict[tuple, float] = {}
    names: dict[str, tuple] = {}
    for x in persons:
        wk = monday_of(x["pld"])
        demand[(x["pid"], wk)] = demand.get((x["pid"], wk), 0) + (x["hours"] or 0)
        names[x["pid"]] = (x["name"], x["role"])
    cal = rows_dicts(c.execute("""SELECT person_id, week_start, available_hours FROM resource_calendar
        WHERE week_start <= ? AND date(week_start,'+6 day') >= ?""", [f.d2, f.d1]))
    avail = {(x["person_id"], x["week_start"]): x["available_hours"] for x in cal}
    weeks = sorted({w for _, w in avail})
    tot_d = sum(demand.get(k, 0) for k in avail)
    tot_a = sum(avail.values())
    by_role = {}
    for role in ("translator", "dubber"):
        ks = [k for k in avail if names.get(k[0], ("", ""))[1] == role]
        by_role[role] = ratio(sum(demand.get(k, 0) for k in ks), sum(avail[k] for k in ks))
    by_role["reviewer"] = None  # 审校工时数据源未接入
    out = c.execute(f"""SELECT SUM(outsource_cost) oc, SUM(episode_cost) ec
        FROM v_version v WHERE {vw}""", va).fetchone()
    suppliers = rows_dicts(c.execute(f"""SELECT supplier_id id, supplier_id name, COUNT(*) n,
        SUM(launch_status='按期上线') ontime, SUM(actual_launch_date IS NOT NULL) launched,
        SUM(trans_result='一次通过' AND dub_result='一次通过') fp,
        SUM(trans_result IN ('一次通过','返修后通过') AND dub_result IN ('一次通过','返修后通过')) delivered
        FROM v_version v WHERE {vw} GROUP BY 1 ORDER BY 1""", va))
    for x in suppliers:
        x["ontime_rate"] = ratio(x["ontime"], x["launched"])
        x["quality_rate"] = ratio(x["fp"], x["delivered"])
    kpis = [
        kpi("utilization", "资源利用率", ratio(tot_d, tot_a), "%",
            "已排期计费工时 ÷ 可用工时（工时按计划上线周归属；配音以分钟/60近似；审校无数据源）",
            round(tot_d, 1), tot_a),
        kpi("gap", "产能缺口", round(tot_d - tot_a, 1), "小时", "需求工时 − 可用工时（负值=富余）"),
        kpi("outsource_share", "外采成本占比", ratio(out["oc"], out["ec"]), "%",
            "外采成本 ÷ 单集本地化总成本", out["oc"], out["ec"]),
        kpi("supplier_ontime", "供应商准时交付率",
            ratio(sum(x["ontime"] or 0 for x in suppliers), sum(x["launched"] or 0 for x in suppliers)),
            "%", "按期上线 ÷ 已上线（供应商汇总）"),
    ]
    totals_by_person: dict[str, float] = {}
    for (p, _), v in demand.items():
        totals_by_person[p] = totals_by_person.get(p, 0) + v
    top = sorted(totals_by_person, key=lambda p: -totals_by_person[p])[:24]
    heat = [{"pid": p, "name": names[p][0], "role": names[p][1], "week": w,
             "util": ratio(demand.get((p, w), 0), avail.get((p, w)))}
            for p in top for w in weeks]
    cost_lang = rows_dicts(c.execute(f"""SELECT lang_code lang, SUM(outsource_cost) oc,
        SUM(episode_cost-outsource_cost) internal FROM v_version v WHERE {vw} GROUP BY 1 ORDER BY 1""", va))
    return {"kpis": kpis, "role_util": by_role,
            "charts": {"heatmap": {"weeks": weeks,
                       "persons": [{"pid": p, "name": names[p][0], "role": names[p][1]} for p in top],
                       "cells": heat},
                       "supplier_scatter": suppliers, "cost_split": cost_lang,
                       "supplier_quality": suppliers}}
# ---------------------------------------------------------------- 9 预警与数据质量
def board_alerts(c: sqlite3.Connection, f: Filters) -> dict:
    fw, fa = f.fact_where()
    sev = rows_dicts(c.execute("""SELECT severity, COUNT(*) n FROM alert
        WHERE status IN ('open','accepted','in_progress') GROUP BY 1"""))
    closed = c.execute("SELECT SUM(status='closed') cl, COUNT(*) tot FROM alert").fetchone()
    q = c.execute(f"""SELECT COUNT(*) n,
        SUM(delay_minutes <= 60 AND stat_date IS NOT NULL AND drama_id IS NOT NULL
            AND lang_code IS NOT NULL AND episode IS NOT NULL AND version_id IS NOT NULL) ok,
        SUM(delay_minutes > 120) over120,
        SUM(comments > 0 AND sentiment IS NULL) miss_sent,
        SUM(review_status='驳回' AND reject_reason IS NULL) miss_reason,
        SUM(actual_launch_date IS NOT NULL AND viewers IS NULL) miss_viewers,
        SUM(anomaly_flag='是') injected
        FROM fact_record f WHERE {fw}""", fa).fetchone()
    last = c.execute("SELECT source, ok, rows, delay_minutes, message, created_at FROM sync_log ORDER BY id DESC LIMIT 1").fetchone()
    kpis = [
        kpi("open_alerts", "未处置预警数", sum(x["n"] for x in sev), "条",
            "R1–R7 规则引擎实时触发；写入后增量评估 + 每日 00:05 全量复核"),
        kpi("closure", "预警闭环率", ratio(closed["cl"], closed["tot"]), "%",
            "已处置 ÷ 触发总数", closed["cl"], closed["tot"]),
        kpi("availability", "数据可用率", ratio(q["ok"], q["n"]), "%",
            "延迟≤60分钟且关键字段完整 ÷ 窗口内记录", q["ok"], q["n"]),
        kpi("last_sync", "最近同步", None, "", na=None,
            tip=(dict(last)["created_at"] if last else "尚无同步记录")),
    ]
    delay_hist = rows_dicts(c.execute(f"""SELECT CASE
        WHEN delay_minutes <= 15 THEN '0-15'
        WHEN delay_minutes <= 60 THEN '16-60'
        WHEN delay_minutes <= 120 THEN '61-120'
        ELSE '>120' END bucket, COUNT(*) n
        FROM fact_record f WHERE {fw} GROUP BY 1""", fa))
    order = {"0-15": 0, "16-60": 1, "61-120": 2, ">120": 3}
    delay_hist.sort(key=lambda x: order[x["bucket"]])
    missing = [
        {"field": "sentiment（有评论时）", "missing": q["miss_sent"], "base": q["n"], "rate": ratio(q["miss_sent"], q["n"])},
        {"field": "reject_reason（驳回时）", "missing": q["miss_reason"], "base": q["n"], "rate": ratio(q["miss_reason"], q["n"])},
        {"field": "viewers（已上线时）", "missing": q["miss_viewers"], "base": q["n"], "rate": ratio(q["miss_viewers"], q["n"])},
    ]
    anomalies = rows_dicts(c.execute(f"""SELECT anomaly_type, COUNT(*) records,
        COUNT(DISTINCT version_id) versions FROM fact_record f
        WHERE {fw} AND anomaly_flag='是' GROUP BY 1 ORDER BY records DESC""", fa))
    syncs = rows_dicts(c.execute("SELECT source, ok, rows, delay_minutes, message, created_at FROM sync_log ORDER BY id DESC LIMIT 20"))
    alerts = rows_dicts(c.execute("SELECT * FROM alert ORDER BY COALESCE(last_seen, first_seen) DESC, alert_id LIMIT 100"))
    r7_open = c.execute("SELECT 1 FROM alert WHERE rule_code='R7' "
                        "AND status IN ('open','accepted','in_progress') LIMIT 1").fetchone()
    return {"kpis": kpis, "severity": sev, "charts": {"delay_hist": delay_hist,
            "missing": missing, "anomalies": anomalies, "syncs": syncs}, "alerts": alerts,
            "quality_banner": bool((q["over120"] or 0) / max(q["n"], 1) > 0.01) or r7_open is not None,
            "engine_note": "规则引擎 R1–R7 已启用：写入后增量评估 + 每日 00:05 全量复核；点击台账行查看五段式简报并处置。"}


# ---------------------------------------------------------------- 明细与下钻
SORT_COLS = {"stat_date", "record_id", "version_id", "revenue", "viewers", "payers",
             "episode_cost", "cycle_days", "rework_rounds", "comments"}


def records_list(c: sqlite3.Connection, f: Filters, page: int, size: int, sort: str, order: str) -> dict:
    fw, fa = f.fact_where()
    sort = sort if sort in SORT_COLS else "stat_date"
    order = "DESC" if order.lower() == "desc" else "ASC"
    size = max(1, min(size, 200))
    page = max(1, page)
    total = c.execute(f"SELECT COUNT(*) n FROM fact_record f WHERE {fw}", fa).fetchone()["n"]
    rows = rows_dicts(c.execute(
        f"SELECT * FROM fact_record f WHERE {fw} ORDER BY {sort} {order}, record_id LIMIT ? OFFSET ?",
        fa + [size, (page - 1) * size]))
    return {"total": total, "page": page, "size": size, "rows": rows}


def record_detail(c: sqlite3.Connection, record_id: str) -> dict | None:
    row = c.execute("SELECT * FROM fact_record WHERE record_id=?", [record_id]).fetchone()
    if not row:
        return None
    rec = dict(row)
    timeline = rows_dicts(c.execute("""SELECT stat_date, viewers, payers, revenue, review_status,
        launch_status, comments, sentiment FROM fact_record WHERE version_id=?
        ORDER BY stat_date""", [rec["version_id"]]))
    alerts = rows_dicts(c.execute("""SELECT * FROM alert WHERE version_id=?
        OR (version_id IS NULL AND lang_code=? AND status IN ('open','accepted','in_progress'))
        ORDER BY COALESCE(last_seen, first_seen) DESC, alert_id LIMIT 20""",
                                  [rec["version_id"], rec["lang_code"]]))
    return {"record": rec, "timeline": timeline, "alerts": alerts}


BOARD_FUNCS = {
    "home": board_home, "trans": board_trans, "dub": board_dub, "version": board_version,
    "review": board_review, "launch": board_launch, "effect": board_effect,
    "res": board_res, "alerts": board_alerts,
}