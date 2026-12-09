# -*- coding: utf-8 -*-
"""M3 验收（U2 写入 / U3 SSE 实时链路）。需服务已启动：
    uv run uvicorn backend.app:app --port 8000
    uv run python scripts/verify_m3.py

测试结束自动清理测试数据（source ∈ manual/api/simulator），不污染 M1 基线；
随后可复跑 scripts/verify_m1.py 确认 11/11。
"""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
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
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}


TODAY = date.today().isoformat()
INBOUND = (date.today() - timedelta(days=10)).isoformat()


def rec(episode: int, **kw) -> dict:
    base = {
        "stat_date": TODAY, "drama_id": "D01", "drama_name": "总裁的替身",
        "lang_code": "EN", "episode": episode,
        "inbound_date": INBOUND, "planned_launch_date": TODAY, "actual_launch_date": TODAY,
        "trans_result": "一次通过", "dub_result": "一次通过",
        "review_status": "通过", "launch_status": "按期上线",
        "episode_cost": 5200.0, "viewers": 0, "revenue": 0,
    }
    base.update(kw)
    return base


class SseClient:
    """极简 SSE 客户端：后台线程解析事件流。"""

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


def main() -> int:
    print("== M3 验收：写入 API + SSE + 模拟器 ==")
    _, health = req("GET", "/api/health")
    baseline_rows = health.get("rows", 0)
    check("health 基线", health.get("ok") is True, f"rows={baseline_rows}")

    # ---- U2：单条写入 ----
    st, res = req("POST", "/api/records", {"records": [rec(901)], "source": "manual"})
    rid = (res.get("record_ids") or [None])[0]
    check("单条写入 inserted=1", st == 200 and res.get("inserted") == 1, f"record_id={rid}")
    st, det = req("GET", f"/api/records/{rid}")
    check("新记录可查（source=manual，版本号自动拼接）",
          st == 200 and det["record"]["source"] == "manual"
          and det["record"]["version_id"] == "D01-EN-901"
          and det["record"]["cycle_days"] == 10)

    # ---- U2：硬约束拒绝（非法枚举） ----
    st, res = req("POST", "/api/records", {"records": [rec(902, lang_code="XX")]})
    check("非法 lang_code 拒绝", res.get("inserted") == 0 and len(res.get("rejected", [])) == 1,
          str(res.get("rejected", [{}])[0].get("errors", []))[:80])

    # ---- U2：软约束拒绝（驳回缺原因） ----
    st, res = req("POST", "/api/records",
                  {"records": [rec(903, review_status="驳回", launch_status=None,
                                   actual_launch_date=None)]})
    errs = res.get("rejected", [{}])[0].get("errors", [])
    check("软约束 reject_reason_missing 拒绝",
          res.get("inserted") == 0 and "reject_reason_missing" in errs, str(errs))

    # ---- U2：批量混合（失败行不阻塞整批） ----
    st, res = req("POST", "/api/records",
                  [rec(904), rec(905, lang_code="XX"), rec(906)])
    check("批量 3 条 → 2 成功 1 拒绝 + seq_range",
          res.get("inserted") == 2 and len(res.get("rejected", [])) == 1
          and res.get("seq_range") is not None, str(res.get("seq_range")))

    # ---- U2：重复主键拒绝 / 批量上限 ----
    st, res = req("POST", "/api/records", {"records": [rec(907, record_id=rid)]})
    check("重复 record_id 拒绝",
          "duplicate_record_id" in res.get("rejected", [{}])[0].get("errors", []))
    st, res = req("POST", "/api/records", [{}] * 501)
    check("批量 >500 → 400", st == 400)

    # ---- U3：SSE hello + record_appended 实时推送 ----
    sse = SseClient(BASE + "/api/stream")
    hello = sse.wait_for(lambda e: e["event"] == "hello")
    check("SSE hello（last_seq/server_time）", hello is not None
          and "last_seq" in hello["data"] and "server_time" in hello["data"])
    t0 = time.time()
    st, res = req("POST", "/api/records", {"records": [rec(908)], "source": "manual"})
    rid908 = res["record_ids"][0]
    ev = sse.wait_for(lambda e: e["event"] == "record_appended"
                      and e["data"].get("record", {}).get("record_id") == rid908)
    dt = time.time() - t0
    check("record_appended ≤2s 推送（U3）", ev is not None and dt <= 2.0, f"{dt:.2f}s")
    check("事件携带单调 seq（SSE id）", ev is not None and ev["id"] == ev["data"].get("seq"))
    seq_seen = ev["id"] if ev else 0
    sync_ev = sse.wait_for(lambda e: e["event"] == "sync_status")
    check("sync_status 事件", sync_ev is not None)
    sse.close()

    # ---- U3：Last-Event-ID（last_id）缺口补发 ----
    st, res = req("POST", "/api/records", {"records": [rec(909)], "source": "manual"})
    rid909 = res["record_ids"][0]
    sse2 = SseClient(BASE + f"/api/stream?last_id={seq_seen}")
    replay = sse2.wait_for(lambda e: e["event"] == "record_appended"
                           and e["data"].get("record", {}).get("record_id") == rid909)
    check("断线重连缺口补发", replay is not None and replay["id"] > seq_seen,
          f"last_id={seq_seen} → replay id={replay['id'] if replay else None}")
    sse2.close()

    # ---- U2/U3：模拟器 ----
    st, stt = req("POST", "/api/simulator/start", {"interval_sec": 0.5})
    check("模拟器启动", st == 200 and stt.get("running") is True)
    st, dup = req("POST", "/api/simulator/start", {})
    check("重复启动 → 409", st == 409)
    time.sleep(3.0)
    st, stt = req("GET", "/api/simulator/status")
    check("3s 内生成 ≥3 条（0.5s/条）", stt.get("generated", 0) >= 3, f"generated={stt.get('generated')}")
    st, stt = req("POST", "/api/simulator/stop")
    check("模拟器停止", st == 200 and stt.get("running") is False, f"st={st} stt={stt}")
    time.sleep(1.2)   # 排空在途写入（to_thread 中的 append 可能在 cancel 后落库）
    conn = sqlite3.connect(DB, timeout=30)
    n_sim = conn.execute("SELECT COUNT(*) FROM fact_record WHERE source='simulator'").fetchone()[0]
    check("simulator 行已入库", n_sim >= 3, f"rows={n_sim}")

    # ---- B+C 纠错：PUT 修改生产/状态字段 / DELETE 删除（校验与写入同口径） ----
    sse3 = SseClient(BASE + "/api/stream")
    st, res = req("PUT", f"/api/records/{rid908}", {"episode_cost": 6100.0})
    check("PUT 修改 episode_cost", st == 200 and res.get("ok") is True
          and res.get("changed") == ["episode_cost"], str(res)[:80])
    st, det = req("GET", f"/api/records/{rid908}")
    check("修改后详情生效", st == 200 and det["record"]["episode_cost"] == 6100.0)
    ev = sse3.wait_for(lambda e: e["event"] == "record_updated"
                       and e["data"].get("record", {}).get("record_id") == rid908)
    check("record_updated SSE 推送（带 seq）", ev is not None and ev["id"] == ev["data"].get("seq"))
    st, res = req("PUT", f"/api/records/{rid908}", {"viewers": 999})
    check("效果流水字段不可改 → 400", st == 400
          and res.get("detail", {}).get("code") == "field_not_editable", str(res)[:80])
    st, res = req("PUT", f"/api/records/{rid908}", {"review_status": "驳回"})
    errs = res.get("detail", {}).get("errors", [])
    check("修改仍过软约束（驳回缺原因 422）", st == 422 and "reject_reason_missing" in errs, str(errs))
    st, det = req("GET", f"/api/records/{rid908}")
    check("校验拒绝后原值未动", det["record"]["review_status"] == "通过")
    st, res = req("PUT", "/api/records/R99999", {"episode_cost": 1})
    check("修改不存在记录 → 404", st == 404)
    st, res = req("PUT", f"/api/records/{rid908}", {"episode_cost": 6100.0})
    check("无改动 PUT → changed 为空", st == 200 and res.get("changed") == [])
    st, res = req("PUT", f"/api/records/{rid908}", {"episode": 910})
    check("身份字段变更自动重拼 version_id", st == 200
          and res.get("record", {}).get("version_id") == "D01-EN-910"
          and "version_id" in res.get("changed", []), str(res)[:80])
    st, res = req("DELETE", f"/api/records/{rid909}")
    check("DELETE 删除记录", st == 200 and res.get("ok") is True)
    ev = sse3.wait_for(lambda e: e["event"] == "record_deleted"
                       and e["data"].get("record_id") == rid909)
    check("record_deleted SSE 推送", ev is not None)
    st, _ = req("GET", f"/api/records/{rid909}")
    check("删除后详情 404", st == 404)
    st, _ = req("DELETE", f"/api/records/{rid909}")
    check("重复删除 → 404", st == 404)
    sse3.close()

    # ---- 清理测试数据，恢复 M1 基线 ----
    conn.execute("DELETE FROM fact_record WHERE source IN ('manual','api','simulator')")
    conn.execute("DELETE FROM sync_log WHERE source IN ('manual','api','simulator')")
    conn.commit()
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