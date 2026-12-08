# -*- coding: utf-8 -*-
"""诊断：v_version 入库月份分布 / 批次判定候选口径。"""
import sqlite3
import sys

sys.stdout.reconfigure(encoding="utf-8")
c = sqlite3.connect("data/localization.db")
c.row_factory = sqlite3.Row

print("--- 入库月份分布（v_version） ---")
for r in c.execute(
    "SELECT substr(inbound_date,1,7) m, COUNT(*) n, MIN(inbound_date) mn, MAX(inbound_date) mx "
    "FROM v_version GROUP BY m ORDER BY m"
):
    print(dict(r))

print("--- 入库日期范围（fact_record） ---")
print(tuple(c.execute("SELECT MIN(inbound_date), MAX(inbound_date) FROM fact_record").fetchone()))

print("--- 按计划上线月份分布 ---")
for r in c.execute(
    "SELECT substr(planned_launch_date,1,7) m, COUNT(*) n FROM v_version GROUP BY m ORDER BY m"
):
    print(dict(r))

print("--- 按入库>=2026-10-20 的批次统计 ---")
print(tuple(c.execute(
    "SELECT COUNT(*), SUM(actual_launch_date IS NOT NULL) FROM v_version "
    "WHERE inbound_date >= '2026-10-20'"
).fetchone()))

print("--- 样例：前 5 个版本的入库/计划/实际/状态 ---")
for r in c.execute(
    "SELECT version_id, inbound_date, planned_launch_date, actual_launch_date, launch_status "
    "FROM v_version ORDER BY version_id LIMIT 5"
):
    print(dict(r))