# -*- coding: utf-8 -*-
"""临时检查脚本：打印工作簿三个工作表的关键内容，用于锁定导入对账基准。"""
import sys
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
XLSX = ROOT / "第8组本地化运营专员_模拟数据集_24000条.xlsx"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    wb = load_workbook(XLSX, read_only=True, data_only=True)
    print("sheets:", wb.sheetnames)

    print("\n=== 汇总指标（全部行） ===")
    for row in wb["汇总指标"].iter_rows(values_only=True):
        print(row)

    print("\n=== 字段说明（前 45 行） ===")
    for i, row in enumerate(wb["字段说明"].iter_rows(values_only=True)):
        if i >= 45:
            break
        print(row)

    print("\n=== 模拟数据（表头 + 前 3 行） ===")
    for i, row in enumerate(wb["模拟数据"].iter_rows(values_only=True)):
        if i >= 4:
            break
        print(row)
    wb.close()


if __name__ == "__main__":
    main()