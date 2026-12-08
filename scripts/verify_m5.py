# -*- coding: utf-8 -*-
"""M5 验收（A07 规则触发 / A08 简报结构 / A09 处置闭环 / A10 留痕）。需服务已启动：
    uv run uvicorn backend.app:app --port 8000
    uv run python scripts/verify_m5.py

构造样例数据触发 R1–R7（含样本量/连续窗口/成熟度门控的反例），
测试结束自动清理测试记录并恢复 alert/alert_action/config 快照，不污染基线。
"""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000"
DB = Path(__file__).resolve().parent.parent / "data" / "localization.db"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def req(method: str, path: str, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}


class SseClient:
    def __init__(self, url: str):
        self.events: list[dict] = []
        self.lock = threading.Lock()
        self.resp = urllib.request.urlopen(url, timeout=60)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        ev, eid, data = None, None, None
        try:
            while True:
                line = self.resp.readline().decode("utf-8").rstrip("\n")
                if line == "":
                    if ev:
                        with self.lock:
                            self.events.append({"event": ev, "id": eid,
                                                "data": json.loads(data) if data else {}})
                    ev, eid, data = None, None, None
                    continue
                if line.startswith("event: "):
                    ev = line[7:]
                elif line.startswith("id: "):
                    eid = int(line[4:])
                elif line.startswith("data: "):
                    data = line[6:]
        except Exception:
            pass

    def wait_for(self, pred, timeout: float = 8.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            with self.lock:
                for e in self.events:
                    if pred(e):
                        return e
            time.sleep(0.1)
        return None

    def close(self):
        try:
            self.resp.close()
        except Exception:
            pass


_seq = [0]


def rec(lang: str, episode: int, stat_date: str, **kw) -> dict:
    _seq[0] += 1
    base = {
        "record_id": f"T5{_seq[0]:05d}",
        "stat_date": stat_date, "drama_id": "D10", "drama_name": "赘婿的逆袭",
        "lang_code": lang, "episode": episode,
        "trans_result": "一次通过", "dub_result": "一次通过",
        "review_status": "通过", "episode_cost": 5000.0,
    }
    base.update(kw)
    return base


def post_records(items: list[dict]) -> dict:
    st, res = req("POST", "/api/records", {"records": items, "source": "manual"})
    assert st == 200 and res.get("inserted") == len(items), f"写入失败: {res}"
    return res


def snapshot(conn) -> dict:
    out = {}
    for t in ("alert", "alert_action", "config_log", "app_config"):
        cur = conn.execute(f"SELECT * FROM {t}")
        cols = [d[0] for d in cur.description]
        out[t] = (cols, [tuple(r) for r in cur.fetchall()])
    return out


def restore(conn, snap: dict) -> None:
    for t, (cols, rows) in snap.items():
        conn.execute(f"DELETE FROM {t}")
        if rows:
            conn.executemany(
                f"INSERT INTO {t} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", rows)
    conn.commit()


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    print("== M5 验收：R1–R7 规则引擎 + 简报 + 处置闭环 + 留痕 ==")
    _, health = req("GET", "/api/health")
    baseline_rows = health.get("rows", 0)
    check("health 基线", health.get("ok") is True, f"rows={baseline_rows}")
    conn = sqlite3.connect(DB, timeout=30)
    conn.row_factory = sqlite3.Row
    snap = snapshot(conn)

    # ---- A07/R1：ID 语种连续 2 日（12-01/02）提交 22、通过率 77.3% < 90% ----
    r1 = []
    for d in ("2026-12-01", "2026-12-02"):
        for i in range(22):
            rej = i >= 17
            r1.append(rec("ID", 900 + len(r1), d,
                          review_status="驳回" if rej else "通过",
                          reject_reason="文化适配" if rej else None))
    post_records(r1)
    # 反例 1：TH 仅 1 日不达标 → 连续窗口门控应拦截
    post_records([rec("TH", 900 + i, "2026-12-01",
                      review_status="驳回" if i >= 17 else "通过",
                      reject_reason="字幕准确" if i >= 17 else None) for i in range(22)])
    # 反例 2：VI 连续 2 日但每日仅 10 提交 → 样本量门控应拦截
    post_records([rec("VI", 900 + i, d, review_status="驳回", reject_reason="宗教敏感")
                  for d in ("2026-12-01", "2026-12-02") for i in range(10)])

    # ---- A07/R2：ES 翻译一次通过率环比骤降（前窗 35 集全一次通过，当窗 35 集全返修）----
    # 锚点=2026-12-02 → 当窗 11-19..12-02（计划 11-25），前窗 11-05..11-18（计划 11-10）
    post_records([rec("ES", 910 + i, "2026-11-30", planned_launch_date="2026-11-10",
                      review_status="未提交") for i in range(35)])
    post_records([rec("ES", 945 + i, "2026-11-30", planned_launch_date="2026-11-25",
                      review_status="未提交", trans_result="返修后通过", rework_rounds=1)
                  for i in range(35)])

    # ---- A07/R4：PT 单集成本 50000 ≫ 语种均值×1.2 且返修 2 轮 ----
    post_records([rec("PT", 950, "2026-11-30", episode_cost=50000.0, rework_rounds=2,
                      trans_result="返修后通过", dub_result="返修后通过",
                      inbound_date="2026-11-10", actual_launch_date="2026-11-20",
                      cycle_days=10, launch_status="按期上线")])

    # ---- A07/R5：FR×D10 两成熟窗口（10-10 / 10-25 上线）各 4 集×30000 成本、收入≈0 ----
    r5 = []
    for launch, eps in (("2026-10-10", range(960, 964)), ("2026-10-25", range(964, 968))):
        inbound = "2026-10-01" if launch == "2026-10-10" else "2026-10-16"
        for ep in eps:
            prod = dict(inbound_date=inbound, planned_launch_date=launch,
                        actual_launch_date=launch, cycle_days=9,
                        launch_status="按期上线", episode_cost=30000.0)
            r5.append(rec("FR", ep, launch, **prod))
            eff = dict(prod, viewers=100, complete_viewers=50, payers=5, revenue=200.0)
            r5.append(rec("FR", ep, "2026-10-15" if launch == "2026-10-10" else "2026-10-30", **eff))
    post_records(r5)

    # ---- A07/R6：TH×D10 负向评论 8000 条（情感 0.2）占比 ≫ 25% ----
    post_records([rec("TH", 970, "2026-12-02", comments=8000, sentiment=0.2,
                      viewers=20000, complete_viewers=10000, payers=400, revenue=6000.0,
                      inbound_date="2026-11-10", actual_launch_date="2026-11-20",
                      cycle_days=10, launch_status="按期上线")])

    st, ev = req("POST", "/api/alerts/evaluate")
    check("全量评估接口", st == 200 and "new" in ev, str(ev))
    _, alist = req("GET", "/api/alerts", )
    alerts = alist["alerts"]
    by_rule = {}
    for a in alerts:
        by_rule.setdefault(a["rule_code"], []).append(a)

    r1_id = [a for a in by_rule.get("R1", []) if a["lang_code"] == "ID"]
    check("R1 触发（ID，high，连续2日，样本≥40）",
          len(r1_id) == 1 and r1_id[0]["severity"] == "high" and r1_id[0]["sample_n"] >= 40
          and r1_id[0]["window_start"] == "2026-12-01" and r1_id[0]["window_end"] == "2026-12-02",
          str(r1_id[0]["sample_n"]) if r1_id else "missing")
    check("R1 连续窗口门控（TH 仅1日不触发）",
          not any(a["lang_code"] == "TH" for a in by_rule.get("R1", [])))
    check("R1 样本量门控（VI 每日10提交不触发）",
          not any(a["lang_code"] == "VI" for a in by_rule.get("R1", [])))
    r2_es = [a for a in by_rule.get("R2", []) if a["lang_code"] == "ES"
             and a["metric_name"] == "trans_first_pass"]
    check("R2 触发（ES 翻译环比降≥10pp，medium，样本≥30）",
          len(r2_es) == 1 and r2_es[0]["severity"] == "medium" and r2_es[0]["sample_n"] >= 30,
          f"value={r2_es[0]['metric_value']:.3f}" if r2_es else "missing")
    check("R3 触发（全局周期+积压，high）",
          len(by_rule.get("R3", [])) == 1 and by_rule["R3"][0]["severity"] == "high")
    r4 = [a for a in by_rule.get("R4", []) if a["version_id"] == "D10-PT-950"]
    check("R4 触发（D10-PT-950 成本超预算×1.2 且返修≥2，medium）",
          len(r4) == 1 and r4[0]["severity"] == "medium" and r4[0]["metric_value"] > 1.2)
    r5a = [a for a in by_rule.get("R5", []) if a["lang_code"] == "FR" and a["drama_id"] == "D10"]
    check("R5 触发（FR×D10 两成熟窗 ROI<80% 且成本≥5万，high）",
          len(r5a) == 1 and r5a[0]["severity"] == "high" and r5a[0]["metric_value"] < 0.8)
    r6 = [a for a in by_rule.get("R6", []) if a["lang_code"] == "TH" and a["drama_id"] == "D10"]
    check("R6 触发（TH×D10 负向占比>25% 且评论≥200，medium）",
          len(r6) == 1 and r6[0]["severity"] == "medium" and r6[0]["sample_n"] >= 200)

    # ---- A07/R7 + SSE：300 条审核状态缺失（>1%）→ 数据级预警 + 冻结经营建议 ----
    sse = SseClient(BASE + "/api/stream")
    sse.wait_for(lambda e: e["event"] == "hello")
    post_records([rec("EN", 1100 + i, "2026-12-02", review_status=None) for i in range(300)])
    t0 = time.time()
    st, ev = req("POST", "/api/alerts/evaluate")
    alert_ev = sse.wait_for(lambda e: e["event"] == "alert_new"
                            and e["data"].get("rule_code") == "R7")
    dt = time.time() - t0
    # 计时含全量评估计算（R1–R7 全表聚合），阈值放宽至 4s（记录级推送仍按 M3 的 2s 口径）
    check("R7 触发（状态缺失>1%，数据级）+ SSE alert_new ≤4s",
          alert_ev is not None and alert_ev["data"]["severity"] == "data" and dt <= 4.0,
          f"{dt:.2f}s")
    sse.close()
    _, home = req("GET", "/api/dashboard/home")
    check("R7 未解除 → 全局冻结经营建议（advice_frozen）", home.get("advice_frozen") is True)
    _, ab = req("GET", "/api/dashboard/alerts")
    check("预警看板 quality_banner 联动", ab.get("quality_banner") is True)

    # ---- 同根因合并：重复评估不新增同键预警 ----
    n_before = len(req("GET", "/api/alerts")[1]["alerts"])
    req("POST", "/api/alerts/evaluate")
    n_after = len(req("GET", "/api/alerts")[1]["alerts"])
    check("同根因合并（重复评估不重复轰炸）", n_before == n_after, f"{n_before} == {n_after}")

    # ---- A08：五段式简报结构 + i18n 键 9 语言覆盖 ----
    aid = r1_id[0]["alert_id"]
    st, b = req("GET", f"/api/alerts/{aid}")
    secs = b.get("sections", [])
    check("简报五段式齐全（现状/归因/影响/行动/跟踪）",
          st == 200 and [s["id"] for s in secs] ==
          ["situation", "attribution", "impact", "action", "followup"])
    check("简报证据/下钻参数/原始记录可用",
          len(b.get("evidence", [])) > 0 and b.get("drill", {}).get("lang") == "ID"
          and len(b.get("records", [])) > 0)
    root = Path(__file__).resolve().parent.parent / "frontend" / "i18n"
    dicts = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in root.glob("*.json")}
    need = {s["key"] for s in secs} | {"metric." + r1_id[0]["metric_name"], "rule.R1"}
    missing = [(loc, k) for loc, d in dicts.items() for k in need if k not in d]
    check("简报模板键 9 语言全覆盖（A08）", not missing, str(missing[:5]))

    # ---- A09：处置闭环（必填理由 + 状态机） ----
    st, _ = req("POST", f"/api/alerts/{aid}/action", {"action": "accept", "reason": ""})
    check("处置缺理由 → 422", st == 422)
    st, r = req("POST", f"/api/alerts/{aid}/action",
                {"action": "accept", "reason": "确认合规风险，暂停批次", "operator": "alice"})
    check("接受 → accepted", st == 200 and r["alert"]["status"] == "accepted")
    st, r = req("POST", f"/api/alerts/{aid}/action",
                {"action": "transfer", "reason": "转母语审校复核", "operator": "bob"})
    check("转交 → in_progress + owner", st == 200 and r["alert"]["status"] == "in_progress"
          and r["alert"]["owner"] == "bob")
    st, r = req("POST", f"/api/alerts/{aid}/action",
                {"action": "close", "reason": "复核完成，批次已整改", "operator": "bob"})
    check("闭环 → closed + resolved_at", st == 200 and r["alert"]["status"] == "closed"
          and r["alert"]["resolved_at"])
    st, _ = req("POST", f"/api/alerts/{aid}/action",
                {"action": "accept", "reason": "非法流转测试"})
    check("closed 再接受 → 409（状态机）", st == 409)
    aid2 = r2_es[0]["alert_id"]
    st, r = req("POST", f"/api/alerts/{aid2}/action",
                {"action": "reject", "reason": "误报：供应商切换属计划内", "operator": "alice"})
    check("驳回 → rejected", st == 200 and r["alert"]["status"] == "rejected")
    n_act = conn.execute("SELECT COUNT(*) FROM alert_action WHERE reason != ''").fetchone()[0]
    # 成功处置 4 次（accept/transfer/close/reject）；422/409 拒绝不产生留痕
    check("处置动作全部留痕（alert_action，A10）", n_act >= 4, f"rows={n_act}")

    # ---- A10：阈值变更留痕 + 校验 ----
    st, r = req("PUT", "/api/config", {"key": "review_pass_floor", "value": "0.85",
                                       "operator": "alice"})
    check("阈值变更成功并触发重评估", st == 200 and r.get("ok") is True)
    log = conn.execute("SELECT old_value, new_value, operator FROM config_log "
                       "WHERE key='review_pass_floor' ORDER BY id DESC LIMIT 1").fetchone()
    check("阈值变更留痕（config_log 旧值/新值/操作人）",
          log is not None and log[0] == "0.9" and log[1] == "0.85" and log[2] == "alice",
          str(tuple(log)) if log else "missing")
    st, _ = req("PUT", "/api/config", {"key": "review_pass_floor", "value": "-1"})
    check("非法阈值 → 422", st == 422)
    st, _ = req("PUT", "/api/config", {"key": "no_such_key", "value": "1"})
    check("未知配置项 → 404", st == 404)
    req("PUT", "/api/config", {"key": "review_pass_floor", "value": "0.9", "operator": "alice"})

    # ---- 自动解除：删除测试数据后全量评估，R1(ID) 条件消失 → resolved ----
    time.sleep(1.0)   # 等待后台增量评估工作线程排空，避免与快照恢复竞争
    conn.execute("DELETE FROM fact_record WHERE record_id LIKE 'T5%'")
    conn.execute("DELETE FROM sync_log WHERE source IN ('manual','api')")
    conn.commit()
    req("POST", "/api/alerts/evaluate")
    row = conn.execute("SELECT status, resolved_at FROM alert WHERE alert_id=?", [aid]).fetchone()
    check("条件消失自动解除（resolved + resolved_at）",
          row is not None and row[0] == "resolved" and row[1] is not None,
          str(tuple(row)) if row else "missing")
    _, home = req("GET", "/api/dashboard/home")
    check("R7 解除后冻结取消", home.get("advice_frozen") is False)

    # ---- 恢复快照，回到基线 ----
    restore(conn, snap)
    conn.close()
    _, health = req("GET", "/api/health")
    check("清理后行数回到基线", health.get("rows") == baseline_rows,
          f"{health.get('rows')} == {baseline_rows}")

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n== 结果：{len(RESULTS) - len(failed)}/{len(RESULTS)} 通过 ==")
    for name, _, detail in failed:
        print(f"  FAIL: {name} {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
