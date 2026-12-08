# -*- coding: utf-8 -*-
"""M1 验收检查（设计文档 §15.1 A01–A04）。

用法：uv run python scripts/verify_m1.py
前置：已执行 uv run python -m backend.importer --force
"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8")

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))


def main() -> None:
    conn = sqlite3.connect(ROOT / "data" / "localization.db")
    conn.row_factory = sqlite3.Row
    q = lambda sql, *a: conn.execute(sql, a).fetchone()

    # A01：全量入库 + 对账通过
    rows = q("SELECT COUNT(*) c FROM fact_record")["c"]
    check("A01.rows=24000", rows == 24000, f"actual={rows}")
    report = json.loads((ROOT / "data" / "import_report.json").read_text(encoding="utf-8"))
    check("A01.reconcile_all_pass", report["all_pass"],
          f"{sum(c['pass'] for c in report['checks'])}/{len(report['checks'])}")
    stats = report.get("import_stats") or {}
    check("A01.no_rejected_rows", stats.get("rows_rejected") == 0, str(stats.get("rows_rejected")))

    # A02：抽样 KPI 独立重算（SUM分子/SUM分母），与对账报告一致
    core = {c["name"]: c["actual"] for c in report["checks"] if c["name"].startswith("core.")}
    r = q("""SELECT SUM(review_status='通过')*1.0/NULLIF(SUM(review_status IN ('通过','驳回')),0) v
             FROM v_version WHERE inbound_date >= '2026-10-16'""")
    check("A02.review_pass_recompute", abs(r["v"] - core["core.batch_review_pass"]) < 1e-9,
          f"{r['v']}")
    rev = q("""SELECT SUM(f.revenue) v FROM fact_record f JOIN v_version v
               ON v.version_id=f.version_id
               WHERE v.inbound_date >= '2026-10-16' AND v.actual_launch_date IS NOT NULL""")["v"]
    cost = q("""SELECT SUM(episode_cost) v FROM v_version
                WHERE inbound_date >= '2026-10-16'""")["v"]
    check("A02.roi_recompute", abs(rev / cost - core["core.batch_roi"]) < 1e-9, f"{rev / cost}")

    # A03：比率口径 = SUM/SUM；零分母 → NULL（前端显示 —）
    r = q("""SELECT SUM(viewers) s, AVG(viewers) a FROM fact_record WHERE lang_code='EN'""")
    check("A03.sum_available", r["s"] is not None and r["s"] > 0, f"sum={r['s']}")
    r = q("""SELECT SUM(complete_viewers)*1.0/NULLIF(SUM(viewers),0) v
             FROM fact_record WHERE 1=0""")
    check("A03.zero_denominator_null", r["v"] is None, "empty-set ratio is NULL")
    # 视图行数 = 上线且 30 天窗口与数据期（2026-11）有交集的版本数
    # （9 月/10 月初上线的版本窗口在 11 月前结束，无窗口内记录，属正确行为）
    n = q("SELECT COUNT(*) c FROM v_version_revenue")["c"]
    expect = q("""SELECT COUNT(*) c FROM v_version
                  WHERE actual_launch_date IS NOT NULL
                    AND actual_launch_date <= '2026-11-30'
                    AND date(actual_launch_date, '+30 day') > '2026-11-01'""")["c"]
    check("A03.revenue_view_rows", n == expect, f"v_version_revenue rows={n} expect={expect}")

    # A04：主键唯一 / 版本号格式 / 版本视图无重复
    dup = q("SELECT COUNT(*) c FROM (SELECT record_id FROM fact_record GROUP BY record_id HAVING COUNT(*)>1)")["c"]
    check("A04.record_id_unique", dup == 0, f"dups={dup}")
    bad = q("""SELECT COUNT(*) c FROM fact_record
               WHERE version_id != drama_id || '-' || lang_code || '-' || printf('%02d', episode)""")["c"]
    check("A04.version_id_format", bad == 0, f"bad={bad}")
    vv = q("SELECT COUNT(*) c FROM v_version")["c"]
    check("A04.v_version=800", vv == 800, f"actual={vv}")

    conn.close()
    for name, ok, detail in CHECKS:
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    n_pass = sum(1 for _, ok, _ in CHECKS if ok)
    print(f"M1 验收: {n_pass}/{len(CHECKS)} 通过")
    sys.exit(0 if n_pass == len(CHECKS) else 1)


if __name__ == "__main__":
    main()