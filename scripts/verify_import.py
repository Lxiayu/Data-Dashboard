# -*- coding: utf-8 -*-
"""导入通道验收（G1）：POST /api/import/excel 三模式 + 校验层 + 清理恢复基线。

用法：uv run python scripts/verify_import.py   （需开发服务运行于 8000）
replace 模式的全量重导在打包验收中单独验证（会清空事实表，不在开发基线上跑）。
"""
import json
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from openpyxl import Workbook                      # noqa: E402
from backend import db                             # noqa: E402
from backend.importer import HEADER_MAP            # noqa: E402

BASE = "http://127.0.0.1:8000"
HEADERS = list(HEADER_MAP)
TEST_IDS = ["TEST-IMP-0001", "TEST-IMP-0002"]
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" | {detail}" if detail and not ok else ""))


def req(method, path, body=None, raw=False):
    data = body if raw else (json.dumps(body).encode() if body is not None else None)
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={} if raw else {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def make_xlsx(path, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "模拟数据"
    ws.append(HEADERS)
    for rec in rows:
        ws.append([rec.get(HEADER_MAP[h][0]) for h in HEADERS])
    wb.save(path)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    conn = sqlite3.connect(db.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("DELETE FROM fact_record WHERE record_id IN (?,?)", TEST_IDS)  # 幂等预清理
    conn.commit()
    base_n = conn.execute("SELECT COUNT(*) c FROM fact_record").fetchone()["c"]
    samples = [dict(r) for r in conn.execute(
        "SELECT * FROM fact_record ORDER BY record_id LIMIT 2")]
    conn.close()
    for i, rec in enumerate(samples):
        rec["record_id"] = TEST_IDS[i]
    tmp = ROOT / "data" / "_verify_import.xlsx"
    make_xlsx(tmp, samples)
    blob = tmp.read_bytes()

    st, d = req("POST", "/api/import/excel?mode=bogus", blob, raw=True)
    check("非法 mode → 400", st == 400 and d["detail"]["code"] == "bad_mode", str(d))
    st, d = req("POST", "/api/import/excel?mode=append", b"", raw=True)
    check("空上传体 → 400", st == 400 and d["detail"]["code"] == "empty_body", str(d))
    st, d = req("POST", "/api/import/excel?mode=append&path=" +
                urllib.parse.quote(str(ROOT / "no_such.xlsx")))
    check("服务器路径不存在 → 404", st == 404, str(d))
    st, d = req("POST", "/api/import/excel?mode=init", blob, raw=True)
    check("init 模式库非空 → 409 拒导", st == 409 and d["detail"]["code"] == "import_refused", str(d))

    st, d = req("POST", "/api/import/excel?mode=append&filename=verify.xlsx", blob, raw=True)
    check("append 新记录 2 行入库", st == 200 and d.get("rows_ok") == 2 and d.get("mode") == "append", str(d))
    check("导入后自动重评估返回 evaluation", isinstance(d.get("evaluation"), dict)
          and "new" in d["evaluation"], str(d)[:200])
    st, d = req("GET", "/api/records/" + TEST_IDS[0])
    check("新记录可查（明细接口）", st == 200
          and d.get("record", {}).get("record_id") == TEST_IDS[0], str(d)[:120])
    st, d = req("POST", "/api/import/excel?mode=append&filename=verify.xlsx", blob, raw=True)
    check("重复 append 全拒（跨库去重）", st == 200 and d.get("rows_ok") == 0
          and d.get("rows_rejected") == 2
          and d.get("hard_errors", {}).get("record_id:重复") == 2, str(d))
    st, d = req("GET", "/api/sync/status")
    imp = [s for s in d.get("sources", []) if s["source"] == "import"]
    check("sync_log 记录 import 批次（原始文件名）", bool(imp) and imp[0]["ok"] == 1
          and "verify.xlsx" in (imp[0].get("message") or ""), str(imp)[:160])

    # 清理：删除测试行 + 重评估，恢复 24,000 基线
    conn = sqlite3.connect(db.DB_PATH)
    conn.execute("DELETE FROM fact_record WHERE record_id IN (?,?)", TEST_IDS)
    conn.commit()
    n = conn.execute("SELECT COUNT(*) c FROM fact_record").fetchone()[0]
    conn.close()
    req("POST", "/api/alerts/evaluate")
    check("清理后恢复基线行数", n == base_n, f"{n} != {base_n}")
    tmp.unlink(missing_ok=True)

    n_pass = sum(1 for _, ok in results if ok)
    print(f"合计 {n_pass}/{len(results)} 项通过")
    sys.exit(0 if n_pass == len(results) else 1)


if __name__ == "__main__":
    main()
