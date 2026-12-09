# -*- coding: utf-8 -*-
"""G2 过渡通道：把 xlsx / CSV 分块（≤500 行/次）经 POST /api/records 追加入库。

注意：API 写入路径执行软约束（业务异常行会被拒收）；历史数据全保真导入
（软约束仅统计）请用 POST /api/import/excel 或 python -m backend.importer。
用法：
    uv run python scripts/import_records.py --xlsx 新增数据.xlsx
    uv run python scripts/import_records.py --csv 新增数据.csv --chunk 400 --source api
表头须与导入器 HEADER_MAP 的中文表头一致（列序不限）。
"""
import argparse
import csv
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from backend.importer import HEADER_MAP, convert_row   # noqa: E402


def read_rows(args):
    if args.xlsx:
        from openpyxl import load_workbook
        wb = load_workbook(args.xlsx, read_only=True, data_only=True)
        ws = wb["模拟数据"] if "模拟数据" in wb.sheetnames else wb[wb.sheetnames[0]]
        it = ws.iter_rows(values_only=True)
        headers = [str(h).strip() if h is not None else "" for h in next(it)]
        rows = list(it)
        wb.close()
    else:
        with open(args.csv, newline="", encoding="utf-8-sig") as fh:
            rd = csv.reader(fh)
            headers = [h.strip() for h in next(rd)]
            rows = [tuple(r) for r in rd]
    missing = [h for h in HEADER_MAP if h not in headers]
    if missing:
        raise SystemExit(f"缺少表头列: {missing}")
    return headers, rows


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="分块追加导入（G2 过渡通道）")
    ap.add_argument("--xlsx", type=Path)
    ap.add_argument("--csv", type=Path)
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--chunk", type=int, default=500)
    ap.add_argument("--source", default="api", choices=["api", "manual", "simulator"])
    args = ap.parse_args()
    if not args.xlsx and not args.csv:
        ap.error("需要 --xlsx 或 --csv")
    chunk = max(1, min(500, args.chunk))

    headers, rows = read_rows(args)
    recs, hard_bad = [], 0
    for row in rows:
        rec, errs = convert_row(headers, row)
        if rec is None:
            hard_bad += 1
        else:
            recs.append(rec)
    inserted = rejected = 0
    reasons = {}
    for i in range(0, len(recs), chunk):
        body = json.dumps({"records": recs[i:i + chunk], "source": args.source}).encode()
        r = urllib.request.Request(args.url + "/api/records", data=body,
                                   headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=120) as resp:
                d = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise SystemExit(f"第 {i // chunk + 1} 块写入失败: {e.code} {e.read()[:300]}")
        inserted += d.get("inserted", 0)
        rejected += len(d.get("rejected", []))
        for rej in d.get("rejected", []):
            for err in rej.get("errors", []):
                reasons[err] = reasons.get(err, 0) + 1
        print(f"块 {i // chunk + 1}: inserted={d.get('inserted')} rejected={len(d.get('rejected', []))}")
    print(json.dumps({"rows_read": len(rows), "hard_rejected_local": hard_bad,
                      "inserted": inserted, "rejected_by_api": rejected,
                      "reject_reasons": reasons}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
