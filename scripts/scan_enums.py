# -*- coding: utf-8 -*-
"""扫描工作簿枚举列的真实取值分布（用于校正 schemas 枚举）。"""
import sys
from collections import Counter
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
XLSX = ROOT / "第8组本地化运营专员_模拟数据集_24000条.xlsx"
COLS = ["语种代码", "翻译验收结果", "配音验收结果", "审核状态", "驳回原因", "上线状态", "异常标记", "异常类型"]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    wb = load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb["模拟数据"]
    it = ws.iter_rows(values_only=True)
    headers = list(next(it))
    idx = {c: headers.index(c) for c in COLS}
    counters = {c: Counter() for c in COLS}
    for row in it:
        for c, i in idx.items():
            counters[c][row[i]] += 1
    for c in COLS:
        print(f"--- {c} ---")
        for v, n in counters[c].most_common():
            print(f"  {v!r}: {n}")
    wb.close()


if __name__ == "__main__":
    main()