# -*- coding: utf-8 -*-
"""诊断2：寻找 480/432/2625600 的批次判定口径。"""
import sqlite3
import sys

sys.stdout.reconfigure(encoding="utf-8")
c = sqlite3.connect("data/localization.db")
c.row_factory = sqlite3.Row

print("--- 状态 × 实际上线月份 ---")
for r in c.execute(
    "SELECT launch_status, substr(actual_launch_date,1,7) m, COUNT(*) n "
    "FROM v_version GROUP BY 1,2 ORDER BY 1,2"
):
    print(dict(r))

print("--- 入库日期切点扫描（目标 480 版本 / 432 上线 / 成本 2625600） ---")
for day in range(10, 31):
    cut = f"2026-10-{day:02d}"
    r = c.execute(
        "SELECT COUNT(*) n, SUM(actual_launch_date IS NOT NULL) launched, SUM(episode_cost) cost "
        "FROM v_version WHERE inbound_date >= ?", (cut,)
    ).fetchone()
    if r["n"] in (480, 488) or (r["cost"] and abs(r["cost"] - 2625600) < 1):
        print(cut, dict(r))

print("--- 非已上线版本（488?）的入库分布 ---")
for r in c.execute(
    "SELECT substr(inbound_date,1,7) m, COUNT(*) n, MIN(inbound_date) mn, MAX(inbound_date) mx "
    "FROM v_version WHERE launch_status != '已上线' GROUP BY m"
):
    print(dict(r))

print("--- 未上线版本的入库日期列表 ---")
for r in c.execute(
    "SELECT version_id, inbound_date, planned_launch_date, review_status, launch_status "
    "FROM v_version WHERE launch_status='未上线' ORDER BY inbound_date"
):
    print(dict(r))