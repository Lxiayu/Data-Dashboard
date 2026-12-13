# -*- coding: utf-8 -*-
"""性能改动正确性验收：物化快照口径 / 服务端缓存失效与串键 / 并发读写。需服务已启动：
    uv run uvicorn backend.app:app --port 8000
    uv run python scripts/verify_perf.py

真值来源：内存库复制全部基表 + 原始窗口视图（改动前 DDL），直接跑 metrics 函数，
与 API 响应（含缓存命中那次）逐字段深比对；快照表与窗口重算逐行 multiset 比对。
测试行 TP 前缀，结束自动清理并恢复 alert/config 快照，不污染基线。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import alerts, db, metrics  # noqa: E402

BASE = os.environ.get("DASH_BASE", "http://127.0.0.1:8000")
DB = Path(__file__).resolve().parent.parent / "data" / "localization.db"
RESULTS: list[tuple[str, bool, str]] = []

ORIG_VV = """CREATE VIEW v_version AS
  SELECT * FROM (
    SELECT f.*, ROW_NUMBER() OVER (
      PARTITION BY f.version_id ORDER BY f.stat_date DESC, f.record_id DESC
    ) AS rn FROM fact_record f
  ) WHERE rn = 1"""
ORIG_VR = """CREATE VIEW v_version_revenue AS
  SELECT v.version_id, SUM(f.revenue) AS revenue_30d, SUM(f.comments) AS comments_30d,
         SUM(f.viewers) AS viewers_30d, SUM(f.complete_viewers) AS complete_30d,
         SUM(f.payers) AS payers_30d
  FROM v_version v JOIN fact_record f ON f.version_id = v.version_id
  WHERE v.actual_launch_date IS NOT NULL AND f.stat_date >= v.actual_launch_date
    AND f.stat_date < date(v.actual_launch_date, '+30 day')
  GROUP BY v.version_id"""


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def req(method: str, path: str, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}


def get_raw(path: str) -> str:
    with urllib.request.urlopen(BASE + path, timeout=60) as resp:
        return resp.read().decode("utf-8")


def truth_conn() -> sqlite3.Connection:
    """内存真值库：基表全复制 + 改动前的窗口视图（不经过快照/缓存）。"""
    src = sqlite3.connect(DB, timeout=30)
    mem = sqlite3.connect(":memory:")
    mem.row_factory = sqlite3.Row
    tables = [r[0] for r in src.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "AND name <> 'version_latest'")]
    for t in tables:
        cols = [r[1] for r in src.execute(f"PRAGMA table_info({t})")]
        mem.execute(f"CREATE TABLE {t} ({','.join(cols)})")
        mem.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(cols))})",
                        src.execute(f"SELECT * FROM {t}").fetchall())
    # 索引一并复制：保证 GROUP BY/ORDER BY 查询计划与生产库一致（无索引时分组顺序可能不同）
    # 跳过物化快照表自身的索引（真值库不含 version_latest）
    idx_sql = [r[0] for r in src.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL "
        "AND sql NOT LIKE '%version_latest%'")]
    src.close()
    for s in idx_sql:
        mem.execute(s)
    mem.execute(ORIG_VV)
    mem.execute(ORIG_VR)
    return mem


def expected(module: str, params: dict) -> dict:
    f = metrics.Filters.from_params(params)
    tc = truth_conn()
    data = metrics.BOARD_FUNCS[module](tc, f)
    data["advice_frozen"] = alerts.advice_frozen(tc)
    tc.close()
    data["module"] = module
    data["filters"] = {"d1": f.d1, "d2": f.d2, "lang": f.lang, "market": f.market,
                       "drama": f.drama, "supplier": f.supplier, "e1": f.e1, "e2": f.e2,
                       "status": f.status, "anomaly": f.anomaly}
    return data


def deep_eq(a, b, tol: float = 1e-9) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(deep_eq(a[k], b[k], tol) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(deep_eq(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= tol * max(1.0, abs(a), abs(b))
    return a == b


def get_cached(module: str, params: dict | None = None):
    """连取两次：第二次必命中缓存；返回 (解析结果, 两次字节一致)。"""
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    t1 = get_raw(f"/api/dashboard/{module}{q}")
    t2 = get_raw(f"/api/dashboard/{module}{q}")
    return json.loads(t2), t1 == t2


def snap_eq(conn) -> bool:
    cols = ",".join(r[1] for r in conn.execute("PRAGMA table_info(fact_record)"))
    a = sorted(conn.execute(f"SELECT {cols} FROM version_latest").fetchall())
    b = sorted(conn.execute(
        f"SELECT {cols} FROM (SELECT f.*, ROW_NUMBER() OVER ("
        f"PARTITION BY f.version_id ORDER BY f.stat_date DESC, f.record_id DESC) rn "
        f"FROM fact_record f) WHERE rn = 1").fetchall())
    return a == b


def mk(rid: str, stat_date: str, rev: float, ep: int = 901, **kw) -> dict:
    base = {"record_id": rid, "stat_date": stat_date, "drama_id": "D01",
            "drama_name": "绩效测试剧", "lang_code": "ID", "episode": ep,
            "trans_result": "一次通过", "dub_result": "一次通过",
            "review_status": "通过", "episode_cost": 5000.0, "revenue": rev,
            # 带排期/上线日期：进入 home/version/effect 的窗口口径，变异才可见
            "inbound_date": "2026-11-10", "planned_launch_date": "2026-11-20",
            "actual_launch_date": "2026-11-25", "cycle_days": 15,
            "launch_status": "延期上线"}
    base.update(kw)
    return base


def post(items: list[dict]) -> None:
    st, res = req("POST", "/api/records", {"records": items, "source": "manual"})
    assert st == 200 and res.get("inserted") == len(items), f"写入失败: {res}"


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
        conn.executemany(f"INSERT INTO {t} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", rows)
    conn.commit()


def kpi(data: dict, kid: str):
    return next(k["value"] for k in data["kpis"] if k["key"] == kid)


def main() -> int:
    conn = sqlite3.connect(DB, timeout=30)
    snap = snapshot(conn)
    base_rows = conn.execute("SELECT COUNT(*) FROM fact_record").fetchone()[0]
    anchor = conn.execute("SELECT MAX(stat_date) FROM fact_record").fetchone()[0]
    try:
        return run_checks(conn, snap, base_rows, anchor)
    finally:
        # 中断/异常也必须清理，避免测试行污染基线（历史教训）
        try:
            cleanup(conn, snap, base_rows)
        except Exception as exc:
            print(f"  [WARN] cleanup failed: {exc}")
        conn.close()


def run_checks(conn, snap, base_rows, anchor) -> int:

    print("== 1 物化快照 vs 原始窗口口径（基线） ==")
    check("快照 multiset 与窗口重算逐行一致", snap_eq(conn), f"rows={base_rows}")

    print("== 2 九看板：缓存命中响应 vs 内存真值库深比对 ==")
    for b in metrics.BOARD_FUNCS:
        got, same = get_cached(b)
        check(f"{b}: 两次响应字节一致（缓存命中）", same)
        check(f"{b}: 缓存内容 == 原始口径真值", deep_eq(got, expected(b, {})))

    print("== 3 触发器维护矩阵（每次变异后快照+API 双真值比对） ==")
    ins = ("INSERT INTO fact_record (record_id,version_id,stat_date,drama_id,drama_name,"
           "lang_code,episode,episode_cost,revenue,source) VALUES (?,?,?,?,?,?,901,5000,?,'manual')")
    steps = [
        ("插入新版本", ins, ("TP00001", "D01-ID-901", "2026-01-01", "D01", "绩效测试剧", "ID", 100)),
        ("插入更早日期（不应顶替）", ins, ("TP00002", "D01-ID-901", "2025-12-01", "D01", "绩效测试剧", "ID", 999)),
        ("同日更大 record_id（应顶替）", ins, ("TP00003", "D01-ID-901", "2026-01-01", "D01", "绩效测试剧", "ID", 200)),
        ("插入更新日期（应顶替）", ins, ("TP00004", "D01-ID-901", "2026-02-01", "D01", "绩效测试剧", "ID", 300)),
        ("UPDATE 最新行数值", "UPDATE fact_record SET revenue=350 WHERE record_id='TP00004'", None),
        ("UPDATE 最新行日期改早（应回退）", "UPDATE fact_record SET stat_date='2025-01-01' WHERE record_id='TP00004'", None),
        ("DELETE 当前最新行（应回退）", "DELETE FROM fact_record WHERE record_id='TP00003'", None),
        ("DELETE 非最新行（不应变化）", "DELETE FROM fact_record WHERE record_id='TP00002'", None),
        ("DELETE 全部行（版本应消失）", "DELETE FROM fact_record WHERE record_id IN ('TP00001','TP00004')", None),
    ]
    for name, sql, args in steps:
        conn.execute(sql, args or ())
        conn.commit()
        check(f"{name}: 快照一致", snap_eq(conn))
        got, _same = get_cached("home")
        check(f"{name}: API(含缓存) == 真值", deep_eq(got, expected("home", {})))

    print("== 4 缓存语义：串键 / 失效 / 淘汰 / 并发 ==")
    en1, _ = get_cached("home", {"lang": "EN"})
    id1, _ = get_cached("home", {"lang": "ID"})
    en2, same_en = get_cached("home", {"lang": "EN"})
    check("筛选串键隔离：EN != ID", not deep_eq(en1, id1))
    check("同筛选重复命中字节一致", same_en and deep_eq(en1, en2))
    check("lang=EN 缓存内容 == 真值", deep_eq(en1, expected("home", {"lang": "EN"})))
    check("lang=ID 缓存内容 == 真值", deep_eq(id1, expected("home", {"lang": "ID"})))
    d1, _ = get_cached("home", {"d1": "2026-01-01"})
    check("日期筛选缓存内容 == 真值", deep_eq(d1, expected("home", {"d1": "2026-01-01"})))

    post([mk("TP00010", anchor, 12345.0, ep=902)])
    time.sleep(1.0)   # 排空后台增量评估，避免 last_seen 刷新掩盖指纹盲区
    got, _ = get_cached("home")
    check("写入后缓存失效：home == 真值", deep_eq(got, expected("home", {})))

    print("== 3b 聚合指纹盲区：内容变化但 count/rowid/收入/成本合计不变 ==")
    for b in ("home", "review"):
        get_cached(b)                      # 暖缓存：指纹此刻稳定
    conn.execute("UPDATE fact_record SET review_status='驳回', reject_reason='字幕准确' "
                 "WHERE record_id='TP00010'")
    conn.commit()
    for b in ("home", "review"):
        got, _ = get_cached(b)
        check(f"状态型 UPDATE 后 {b}(含缓存) == 真值", deep_eq(got, expected(b, {})))
    post([mk("TP00012", anchor, 0.0, ep=905, lang_code="EN")])
    time.sleep(1.0)
    for b in ("home", "effect"):
        get_cached(b)
    # 成本跨语种互偿：SUM(episode_cost) 不变，但语种 ROI 图内容变化
    conn.execute("UPDATE fact_record SET episode_cost=5100 WHERE record_id='TP00010'")
    conn.execute("UPDATE fact_record SET episode_cost=4900 WHERE record_id='TP00012'")
    conn.commit()
    for b in ("home", "effect"):
        got, _ = get_cached(b)
        check(f"成本互偿 UPDATE 后 {b}(含缓存) == 真值", deep_eq(got, expected(b, {})))
    get_cached("alerts")
    conn.execute("INSERT INTO sync_log(source, ok, rows, delay_minutes, message) "
                 "VALUES ('simulator', 1, 0, 0, 'perf 测试同步')")
    conn.commit()
    got, _ = get_cached("alerts")
    check("sync_log 写入后 alerts(含缓存) == 真值", deep_eq(got, expected("alerts", {})))

    for i in range(130):   # 超出 LRU 128，淘汰最早条目
        day = f"2020-01-{(i % 28) + 1:02d}"
        get_raw(f"/api/dashboard/home?d1={day}&d2={day}")
    got, _ = get_cached("home")
    check("LRU 淘汰后默认键重算仍 == 真值", deep_eq(got, expected("home", {})))

    base_v = kpi(expected("home", {}), "launched")
    seen: set = set()
    lock = threading.Lock()

    def reader():
        for _ in range(6):
            g, _s = get_cached("home")
            with lock:
                seen.add(kpi(g, "launched"))
            time.sleep(0.02)

    threads = [threading.Thread(target=reader) for _ in range(6)]
    for t in threads:
        t.start()
    for _ in range(3):
        post([mk("TP00011", anchor, 777.0, ep=903)])
        time.sleep(0.05)
        conn.execute("DELETE FROM fact_record WHERE record_id='TP00011'")
        conn.commit()
        time.sleep(0.05)
    for t in threads:
        t.join()
    check("并发读写期间响应只取合法状态", seen <= {base_v, base_v + 1}, f"seen={sorted(seen)}")
    got, _ = get_cached("home")
    check("并发结束后 home == 真值", deep_eq(got, expected("home", {})))

    st, _ = req("PUT", "/api/config", {"key": "review_pass_floor", "value": "0.93"})
    check("阈值变更接口 200", st == 200)
    got, _ = get_cached("alerts")
    check("阈值变更后 alerts 缓存失效 == 真值", deep_eq(got, expected("alerts", {})))
    req("PUT", "/api/config", {"key": "review_pass_floor", "value": "0.9"})
    got, _ = get_cached("alerts")
    check("阈值还原后 alerts == 真值", deep_eq(got, expected("alerts", {})))

    print("== 5 处置全链路缓存失效（R1 样例：accept→transfer→close） ==")
    prev = conn.execute("SELECT date(MAX(stat_date), '-1 day') FROM fact_record").fetchone()[0]
    r1_rows = []
    for d in (prev, anchor):          # 连续两日 × 20 提交全驳回 → 过样本量门控触发 R1(ID)
        for i in range(20):
            r1_rows.append(mk(f"TP{20 + len(r1_rows):05d}", d, 0.0, ep=904 + len(r1_rows),
                              review_status="驳回", reject_reason="字幕准确",
                              actual_launch_date=None, cycle_days=None,
                              launch_status="未上线"))
    post(r1_rows)
    time.sleep(1.0)   # 后台增量评估排空
    st, lst = req("GET", "/api/alerts?status=open&rule=R1")
    rid = next((a["alert_id"] for a in lst.get("alerts", []) if a.get("lang_code") == "ID"), None)
    check("R1(ID) 样例触发", rid is not None)
    if rid:
        for act in ("accept", "transfer", "close"):
            before, _ = get_cached("alerts")
            st, _ = req("POST", f"/api/alerts/{rid}/action",
                        {"action": act, "reason": "perf 缓存失效测试", "operator": "verify_perf"})
            check(f"处置 {act} 接口 200", st == 200)
            after, _ = get_cached("alerts")
            check(f"处置 {act} 后 alerts 内容变化", not deep_eq(before, after))
            check(f"处置 {act} 后 alerts(含缓存) == 真值", deep_eq(after, expected("alerts", {})))

    print("== 6 清理与基线恢复（finally 自动执行） ==")
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n== 结果：{len(RESULTS) - len(failed)}/{len(RESULTS)} 通过 ==")
    for name, _ok, detail in failed:
        print(f"  FAIL: {name}  {detail}")
    return 1 if failed else 0


def cleanup(conn, snap: dict, base_rows: int) -> None:
    conn.execute("DELETE FROM fact_record WHERE record_id LIKE 'TP%'")
    conn.execute("DELETE FROM sync_log WHERE source IN ('manual','api')")
    conn.execute("DELETE FROM sync_log WHERE message='perf 测试同步'")
    conn.commit()
    restore(conn, snap)
    rows = conn.execute("SELECT COUNT(*) FROM fact_record").fetchone()[0]
    check("清理后行数回到基线", rows == base_rows, f"{rows} == {base_rows}")
    check("清理后快照 multiset 一致", snap_eq(conn))
    got, _ = get_cached("home")
    check("清理后 home(含缓存) == 真值", deep_eq(got, expected("home", {})))


if __name__ == "__main__":
    sys.exit(main())
