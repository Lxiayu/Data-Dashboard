# -*- coding: utf-8 -*-
"""Excel 历史数据导入 + 对账（设计文档 §13，里程碑 M1）。

用法：
    uv run python -m backend.importer            # 首次导入 + 对账
    uv run python -m backend.importer --force    # 清空事实表后重导
    uv run python -m backend.importer --append   # 追加导入（重复记录ID拒收）
    uv run python -m backend.importer --reconcile-only

规则：
- 按表头名称映射 39 列（不依赖列序）；日期兼容 datetime 与 Excel 序列号；
- 硬约束（必填/枚举/类型/非负/主键唯一）不通过的行拒收并计数；
- 业务软约束仅统计告警、不拒行——保留注入异常，保证 24,000 行全量入库（A01）；
- 对账口径 = 工作簿“汇总指标”表：核心指标按“本月批次”（10 月下旬入库，
  入库日期 >= 2026-10-16；存量批次入库 <= 2026-10-15）。
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path

# openpyxl 惰性加载（资源自律）：仅导入/模板功能用到，启动不常驻，省数十 MB 内存

from . import db
from .schemas import (
    ANOMALY_FLAGS,
    DUB_RESULTS,
    LANG_CODES,
    LAUNCH_STATUSES,
    REJECT_REASONS,
    REVIEW_STATUSES,
    TRANS_RESULTS,
    soft_violations,
)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_XLSX = ROOT / "第8组本地化运营专员_模拟数据集_24000条.xlsx"
EXCEL_EPOCH = date(1899, 12, 30)  # Excel 1900 日期系统（含闰年 bug 补偿）
BATCH_SIZE = 1000

# 表头 → (字段名, 类型)；类型 req_* 为必填
HEADER_MAP: dict[str, tuple[str, str]] = {
    "记录ID": ("record_id", "req_str"),
    "统计日期": ("stat_date", "req_date"),
    "剧目ID": ("drama_id", "req_str"),
    "剧目名称": ("drama_name", "req_str"),
    "题材": ("genre", "str"),
    "语种代码": ("lang_code", "req_str"),
    "语种": ("lang_name", "str"),
    "目标市场": ("market", "str"),
    "币种": ("currency", "str"),
    "集数": ("episode", "req_int"),
    "版本号": ("version_id", "req_str"),
    "入库日期": ("inbound_date", "date"),
    "计划上线日期": ("planned_launch_date", "date"),
    "实际上线日期": ("actual_launch_date", "date"),
    "本地化周期(天)": ("cycle_days", "int"),
    "供应商ID": ("supplier_id", "str"),
    "译员ID": ("translator_id", "str"),
    "配音演员ID": ("dubber_id", "str"),
    "翻译字数": ("trans_words", "int"),
    "配音分钟": ("dub_minutes", "float"),
    "人工工时(小时)": ("labor_hours", "float"),
    "外采费用(元)": ("outsource_cost", "float"),
    "单集本地化成本(元)": ("episode_cost", "float"),
    "翻译验收结果": ("trans_result", "str"),
    "返修轮次": ("rework_rounds", "int"),
    "配音验收结果": ("dub_result", "str"),
    "审核状态": ("review_status", "str"),
    "驳回原因": ("reject_reason", "str"),
    "审核时效(小时)": ("review_hours", "float"),
    "上线状态": ("launch_status", "str"),
    "当日播放人数": ("viewers", "int"),
    "当日完播人数": ("complete_viewers", "int"),
    "付费人数": ("payers", "int"),
    "当日收入(元)": ("revenue", "float"),
    "评论数": ("comments", "int"),
    "情感得分": ("sentiment", "float"),
    "数据延迟(分钟)": ("delay_minutes", "int"),
    "异常类型": ("anomaly_type", "str"),
    "异常标记": ("anomaly_flag", "str"),
}
FIELDS = [f for f, _ in HEADER_MAP.values()]

ENUM_CHECKS = {
    "lang_code": LANG_CODES,
    "trans_result": TRANS_RESULTS,
    "dub_result": DUB_RESULTS,
    "review_status": REVIEW_STATUSES,
    "reject_reason": REJECT_REASONS,
    "launch_status": LAUNCH_STATUSES,
    "anomaly_flag": ANOMALY_FLAGS,
}
NON_NEGATIVE = {
    "cycle_days", "trans_words", "dub_minutes", "labor_hours", "outsource_cost",
    "episode_cost", "rework_rounds", "review_hours", "viewers",
    "complete_viewers", "payers", "revenue", "comments", "delay_minutes",
}


def to_date(v) -> str | None:
    """datetime / Excel 序列号 / ISO 字符串 → 'YYYY-MM-DD'；空 → None。"""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (int, float)):
        return (EXCEL_EPOCH + timedelta(days=int(v))).isoformat()
    s = str(v).strip()
    try:
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        return (EXCEL_EPOCH + timedelta(days=int(float(s)))).isoformat()


def to_num(v, cast):
    if v is None or v == "":
        return None
    return cast(v)


def to_str(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def convert_row(headers: list[str], row: tuple) -> tuple[dict | None, list[str]]:
    """按表头映射并做类型转换 + 硬约束校验。返回 (记录字典, 硬错误列表)。"""
    rec: dict = {}
    errors: list[str] = []
    for idx, header in enumerate(headers):
        if header not in HEADER_MAP:
            continue
        field, kind = HEADER_MAP[header]
        v = row[idx] if idx < len(row) else None
        try:
            if kind in ("date", "req_date"):
                rec[field] = to_date(v)
            elif kind in ("int", "req_int"):
                rec[field] = to_num(v, int)
            elif kind == "float":
                rec[field] = to_num(v, float)
            else:
                rec[field] = to_str(v)
        except (TypeError, ValueError):
            errors.append(f"{field}:类型转换失败({v!r})")
            rec[field] = None
        if kind.startswith("req_") and rec.get(field) is None:
            errors.append(f"{field}:必填缺失")
    for field, allowed in ENUM_CHECKS.items():
        v = rec.get(field)
        if v is not None and v not in allowed:
            errors.append(f"{field}:枚举非法({v})")
    for field in NON_NEGATIVE:
        v = rec.get(field)
        if v is not None and v < 0:
            errors.append(f"{field}:负值({v})")
    if rec.get("episode") is not None and rec["episode"] < 1:
        errors.append("episode:必须>=1")
    return (None, errors) if errors else (rec, [])
def import_workbook(xlsx: Path, force: bool = False, mode: str | None = None,
                    display_name: str | None = None) -> dict:
    """流式读取“模拟数据”表并批量入库，返回导入统计。

    mode: init=库非空拒导（默认）；replace=清空事实表重导；append=追加（跨库 record_id 去重）。
    force 为 CLI 旧开关，等价 mode=replace；display_name 供上传场景记录原始文件名。
    """
    mode = mode or ("replace" if force else "init")
    if mode not in ("init", "replace", "append"):
        raise ValueError(f"未知导入模式: {mode}")
    db.init_db()
    started = datetime.now()
    batch_id = "IMP-" + started.strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    name = display_name or xlsx.name

    with db.get_conn() as conn:
        existing = conn.execute("SELECT COUNT(*) c FROM fact_record").fetchone()["c"]
        if existing and mode == "init":
            raise ValueError(f"fact_record 已有 {existing} 行；追加用 mode=append，重导用 mode=replace/--force")
        if existing and mode == "replace":
            conn.execute("DELETE FROM fact_record")
        seen: set[str] = set()
        if mode == "append" and existing:
            seen = {r["record_id"] for r in conn.execute("SELECT record_id FROM fact_record")}

    from openpyxl import load_workbook  # 惰性加载：首次导入才付出加载成本
    wb = load_workbook(xlsx, read_only=True, data_only=True)
    try:
        ws = wb["模拟数据"]
    except KeyError:
        names = wb.sheetnames
        wb.close()
        raise ValueError(f"工作簿缺少「模拟数据」工作表（现有: {names}）") from None
    rows_iter = ws.iter_rows(values_only=True)
    try:
        first = next(rows_iter)
    except StopIteration:
        wb.close()
        raise ValueError("「模拟数据」工作表为空（第 1 行须为表头）") from None
    headers = [str(h).strip() if h is not None else "" for h in first]
    missing = [h for h in HEADER_MAP if h not in headers]
    if missing:
        wb.close()
        raise ValueError(f"工作簿缺少列: {missing}")

    sql = (
        f"INSERT INTO fact_record ({','.join(FIELDS)}, source) "
        f"VALUES ({','.join('?' * (len(FIELDS) + 1))})"
    )
    buf: list[tuple] = []
    total = ok = rejected = 0
    hard_errors: dict[str, int] = {}
    soft_counts: dict[str, int] = {}

    with db.WRITE_LOCK, db.get_conn() as conn:
        for row in rows_iter:
            if row is None or all(v is None for v in row):
                continue
            total += 1
            rec, errs = convert_row(headers, row)
            if errs:
                rejected += 1
                for e in errs:
                    key = e.split("(")[0]
                    hard_errors[key] = hard_errors.get(key, 0) + 1
                continue
            rid = rec["record_id"]
            if rid in seen:
                rejected += 1
                hard_errors["record_id:重复"] = hard_errors.get("record_id:重复", 0) + 1
                continue
            seen.add(rid)
            for code in soft_violations(rec):
                soft_counts[code] = soft_counts.get(code, 0) + 1
            buf.append(tuple(rec[f] for f in FIELDS) + ("import",))
            ok += 1
            if len(buf) >= BATCH_SIZE:
                conn.executemany(sql, buf)
                conn.commit()
                buf.clear()
        if buf:
            conn.executemany(sql, buf)
            conn.commit()

        # 资源日历初始化：译员/配音按数据中出现的人员 × 数据周（周一）× 40h
        persons = conn.execute(
            "SELECT DISTINCT translator_id AS p, 'translator' AS r FROM fact_record "
            "WHERE translator_id IS NOT NULL "
            "UNION SELECT DISTINCT dubber_id, 'dubber' FROM fact_record "
            "WHERE dubber_id IS NOT NULL"
        ).fetchall()
        dmin, dmax = conn.execute(
            "SELECT MIN(stat_date), MAX(stat_date) FROM fact_record"
        ).fetchone()
        weeks: list[str] = []
        if dmin and dmax:
            monday = date.fromisoformat(dmin)
            monday -= timedelta(days=monday.weekday())
            end = date.fromisoformat(dmax)
            while monday <= end:
                weeks.append(monday.isoformat())
                monday += timedelta(days=7)
        for p in persons:
            for w in weeks:
                conn.execute(
                    "INSERT OR IGNORE INTO resource_calendar(person_id, role, week_start) "
                    "VALUES (?,?,?)",
                    (p["p"], p["r"], w),
                )

        finished = datetime.now()
        conn.execute(
            "INSERT INTO sync_log(source, ok, rows, delay_minutes, message) "
            "VALUES ('import', 1, ?, 0, ?)",
            (ok, f"{name} batch={batch_id}"),
        )
        conn.execute(
            "INSERT INTO import_batch(batch_id, filename, rows_total, rows_ok, "
            "rows_rejected, started_at, finished_at) VALUES (?,?,?,?,?,?,?)",
            (batch_id, name, total, ok, rejected,
             started.isoformat(timespec="seconds"), finished.isoformat(timespec="seconds")),
        )
    wb.close()
    return {
        "batch_id": batch_id,
        "mode": mode,
        "rows_total": total,
        "rows_ok": ok,
        "rows_rejected": rejected,
        "hard_errors": hard_errors,
        "soft_violations": soft_counts,
        "calendar_persons": len(persons),
        "calendar_weeks": len(weeks),
        "elapsed_seconds": round((finished - started).total_seconds(), 2),
    }
def import_schema() -> dict:
    """导入格式契约（供前端格式提示渲染）：表名 + 39 列 + 必填/枚举/非负。

    单一事实来源 = HEADER_MAP / ENUM_CHECKS / NON_NEGATIVE，契约改动 UI 自动跟随。
    """
    columns = []
    for header, (field, kind) in HEADER_MAP.items():
        col = {"header": header, "field": field,
               "type": kind.removeprefix("req_"), "required": kind.startswith("req_")}
        if field in ENUM_CHECKS:
            col["enum"] = sorted(ENUM_CHECKS[field])
        if field in NON_NEGATIVE:
            col["non_negative"] = True
        if field == "episode":
            col["min"] = 1
        columns.append(col)
    return {"sheet": "模拟数据", "columns": columns, "dedup_field": "record_id"}


# 模板示例行：硬约束全过、软约束干净（日期顺序/周期差/版本号规则/人数包含关系均对齐）
TEMPLATE_SAMPLE = {
    "record_id": "REC-TPL-0001", "stat_date": date(2026, 11, 20),
    "drama_id": "D01", "drama_name": "示例剧目", "genre": "都市",
    "lang_code": "EN", "lang_name": "英语", "market": "北美", "currency": "USD",
    "episode": 1, "version_id": "D01-EN-01",
    "inbound_date": date(2026, 10, 20), "planned_launch_date": date(2026, 11, 1),
    "actual_launch_date": date(2026, 11, 1), "cycle_days": 12,
    "supplier_id": "SUP-01", "translator_id": "TR-01", "dubber_id": "DB-01",
    "trans_words": 5000, "dub_minutes": 45.0, "labor_hours": 20.0,
    "outsource_cost": 3000.0, "episode_cost": 6000.0,
    "trans_result": "一次通过", "rework_rounds": 0, "dub_result": "一次通过",
    "review_status": "通过", "reject_reason": None, "review_hours": 24.0,
    "launch_status": "按期上线", "viewers": 10000, "complete_viewers": 6000,
    "payers": 300, "revenue": 1500.0, "comments": 200, "sentiment": 0.8,
    "delay_minutes": 10, "anomaly_type": None, "anomaly_flag": "否",
}


def build_template() -> bytes:
    """生成导入模板 xlsx：「模拟数据」表 = 39 中文表头 + 1 行示例（导入前请替换/删除）。"""
    from openpyxl import Workbook  # 惰性加载
    wb = Workbook()
    ws = wb.active
    ws.title = "模拟数据"
    ws.append(list(HEADER_MAP))
    ws.append([TEMPLATE_SAMPLE[f] for f, _ in HEADER_MAP.values()])
    bio = BytesIO()
    wb.save(bio)
    wb.close()
    return bio.getvalue()


# ---- 对账基准：工作簿“汇总指标”表（核心指标口径 = 本月批次） ----
# 批次判定：本月批次 480 个版本入库于 2026-10-20 ~ 10-30（“10月下旬入库、11月内完成”），
# 存量批次 320 个版本入库于 2026-09-15 ~ 10-15；10-16 ~ 10-19 无入库记录，
# 故取切点 2026-10-16（该切点下 480 版本 / 432 上线 / 成本 2,625,600 与汇总指标一致）。
BATCH_INBOUND_MIN = "2026-10-16"

EXPECTED_OVERALL = {
    "rows_total": 24000, "versions_total": 800, "langs": 8, "dramas": 10, "days": 30,
}
EXPECTED_CORE = {
    "batch_versions": 480,
    "batch_launched": 432,
    "batch_trans_complete": 0.9625,
    "batch_dub_complete": 0.9333333333333333,
    "batch_review_pass": 0.9642857142857143,
    "batch_ontime": 0.9375,
    "batch_cost": 2625600.0,
    "batch_revenue": 3389936.04,
    "batch_roi": 1.291109095063985,
    "batch_avg_cost_launched": 6077.777777777777,
    "batch_avg_cycle": 11.83333333333333,
}
# 语种: (版本数, 已上线, 总成本, 30日收入, ROI, 单集成本, 平均周期, 审核通过率)
EXPECTED_LANG = {
    "EN": (96, 88, 595200.0, 1107072.07, 1.860000117607527, 6763.636363636364, 11.8, 0.9777777777777777),
    "ES": (80, 71, 440000.0, 651199.95, 1.479999886363636, 6197.183098591549, 12.0, 0.9594594594594594),
    "FR": (48, 43, 326400.0, 430847.98, 1.31999993872549, 7590.697674418605, 11.9, 0.9772727272727273),
    "PT": (56, 49, 291200.0, 352352.13, 1.210000446428571, 5942.857142857143, 11.6, 0.9423076923076923),
    "AR": (64, 54, 480000.0, 460800.02, 0.9600000416666667, 8888.888888888889, 11.8, 0.9473684210526315),
    "TH": (56, 53, 212800.0, 187264.0, 0.88, 4015.094339622642, 11.4, 0.9814814814814815),
    "VI": (40, 38, 144000.0, 106560.02, 0.7400001388888889, 3789.473684210526, 12.3, 0.9743589743589743),
    "ID": (40, 36, 136000.0, 93839.87, 0.689999044117647, 3777.777777777778, 11.8, 0.9473684210526315),
}
EXPECTED_ANOMALY = {
    "审核驳回": 720, "数据延迟": 240, "交付延期": 480,
    "负向评论激增": 120, "成本异常": 240, "重复提交": 120,
}

_BATCH_WHERE = f"inbound_date >= '{BATCH_INBOUND_MIN}'"
_CORE_SQL = f"""
SELECT COUNT(*) AS batch_versions,
       SUM(actual_launch_date IS NOT NULL) AS batch_launched,
       SUM(trans_result IN ('一次通过','返修后通过'))*1.0/COUNT(*) AS batch_trans_complete,
       SUM(dub_result IN ('一次通过','返修后通过'))*1.0/COUNT(*) AS batch_dub_complete,
       SUM(review_status='通过')*1.0/NULLIF(SUM(review_status IN ('通过','驳回')),0) AS batch_review_pass,
       SUM(launch_status='按期上线')*1.0/NULLIF(SUM(actual_launch_date IS NOT NULL),0) AS batch_ontime,
       SUM(episode_cost) AS batch_cost,
       SUM(episode_cost)/NULLIF(SUM(actual_launch_date IS NOT NULL),0) AS batch_avg_cost_launched,
       AVG(CASE WHEN actual_launch_date IS NOT NULL THEN cycle_days END) AS batch_avg_cycle
FROM v_version WHERE {_BATCH_WHERE}
"""
_REVENUE_SQL = f"""
SELECT SUM(f.revenue) AS r FROM fact_record f
JOIN v_version v ON v.version_id = f.version_id
WHERE v.inbound_date >= '{BATCH_INBOUND_MIN}' AND v.actual_launch_date IS NOT NULL
"""
_LANG_SQL = f"""
SELECT lang_code, COUNT(*) AS versions,
       SUM(actual_launch_date IS NOT NULL) AS launched,
       SUM(episode_cost) AS cost,
       SUM(episode_cost)/NULLIF(SUM(actual_launch_date IS NOT NULL),0) AS avg_cost,
       AVG(CASE WHEN actual_launch_date IS NOT NULL THEN cycle_days END) AS avg_cycle,
       SUM(review_status='通过')*1.0/NULLIF(SUM(review_status IN ('通过','驳回')),0) AS review_pass
FROM v_version WHERE {_BATCH_WHERE} GROUP BY lang_code
"""
_LANG_REV_SQL = f"""
SELECT v.lang_code, SUM(f.revenue) AS revenue FROM fact_record f
JOIN v_version v ON v.version_id = f.version_id
WHERE v.inbound_date >= '{BATCH_INBOUND_MIN}' AND v.actual_launch_date IS NOT NULL
GROUP BY v.lang_code
"""
def _check(checks: list, name: str, expected, actual, tol: float) -> None:
    ok = actual is not None and abs(float(actual) - float(expected)) <= tol
    checks.append({"name": name, "expected": expected, "actual": actual, "tol": tol, "pass": ok})


def reconcile(import_stats: dict | None = None) -> dict:
    """SQL 重算并与工作簿汇总指标逐项对账（设计文档 §13.3，验收 A01/A02）。"""
    checks: list[dict] = []
    with db.get_conn() as conn:
        base = dict(conn.execute(
            "SELECT COUNT(*) AS rows_total, COUNT(DISTINCT version_id) AS versions_total, "
            "COUNT(DISTINCT lang_code) AS langs, COUNT(DISTINCT drama_id) AS dramas, "
            "COUNT(DISTINCT stat_date) AS days FROM fact_record"
        ).fetchone())
        for name, exp in EXPECTED_OVERALL.items():
            _check(checks, f"overall.{name}", exp, base[name], 0)

        core = dict(conn.execute(_CORE_SQL).fetchone())
        core["batch_revenue"] = conn.execute(_REVENUE_SQL).fetchone()["r"]
        core["batch_roi"] = (
            core["batch_revenue"] / core["batch_cost"] if core["batch_cost"] else None
        )
        for name, exp in EXPECTED_CORE.items():
            tol = 0 if name in ("batch_versions", "batch_launched") else (
                0.01 if name in ("batch_cost", "batch_revenue", "batch_avg_cost_launched")
                else 0.005 if name == "batch_avg_cycle" else 0.0005
            )
            _check(checks, f"core.{name}", exp, core[name], tol)

        lang_rev = {r["lang_code"]: r["revenue"] for r in conn.execute(_LANG_REV_SQL)}
        for row in conn.execute(_LANG_SQL):
            lc = row["lang_code"]
            exp = EXPECTED_LANG.get(lc)
            if exp is None:
                _check(checks, f"lang.{lc}.unexpected", 0, 1, 0)
                continue
            revenue = lang_rev.get(lc)
            roi = revenue / row["cost"] if revenue is not None and row["cost"] else None
            actuals = (row["versions"], row["launched"], row["cost"], revenue, roi,
                       row["avg_cost"], row["avg_cycle"], row["review_pass"])
            names = ("versions", "launched", "cost", "revenue", "roi",
                     "avg_cost", "avg_cycle", "review_pass")
            # 分语种平均周期在工作簿中四舍五入到 1 位小数，容差取 0.05
            tols = (0, 0, 0.01, 0.01, 0.0005, 0.01, 0.05, 0.0005)
            for nm, ev, av, tl in zip(names, exp, actuals, tols):
                _check(checks, f"lang.{lc}.{nm}", ev, av, tl)

        anomaly = {
            r["anomaly_type"]: r["c"] for r in conn.execute(
                "SELECT anomaly_type, COUNT(*) c FROM fact_record "
                "WHERE anomaly_flag='是' GROUP BY anomaly_type"
            )
        }
        for name, exp in EXPECTED_ANOMALY.items():
            _check(checks, f"anomaly.{name}", exp, anomaly.get(name, 0), 0)

    all_pass = all(c["pass"] for c in checks)
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "scope": f"核心指标口径=本月批次（入库日期 >= {BATCH_INBOUND_MIN}），与工作簿汇总指标表一致",
        "import_stats": import_stats,
        "checks": checks,
        "all_pass": all_pass,
    }
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (db.DATA_DIR / "import_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Excel 导入 + 对账（M1）")
    ap.add_argument("--xlsx", type=Path, default=DEFAULT_XLSX, help="工作簿路径")
    ap.add_argument("--force", action="store_true", help="清空事实表后重导")
    ap.add_argument("--append", action="store_true", help="追加导入（重复记录ID拒收）")
    ap.add_argument("--reconcile-only", action="store_true", help="只对账不导入")
    args = ap.parse_args()

    stats = None
    if not args.reconcile_only:
        mode = "append" if args.append else ("replace" if args.force else "init")
        try:
            stats = import_workbook(args.xlsx, mode=mode)
        except ValueError as exc:
            print(f"导入被拒绝: {exc}")
            sys.exit(1)
        print("=== 导入统计 ===")
        print(json.dumps(stats, ensure_ascii=False, indent=2))

    report = reconcile(stats)
    print("=== 对账结果 ===")
    for c in report["checks"]:
        mark = "PASS" if c["pass"] else "FAIL"
        print(f"[{mark}] {c['name']}: expected={c['expected']} actual={c['actual']}")
    n_pass = sum(1 for c in report["checks"] if c["pass"])
    print(f"合计 {n_pass}/{len(report['checks'])} 项通过 → {'全部通过' if report['all_pass'] else '存在失败项'}")
    print(f"报告已保存: {db.DATA_DIR / 'import_report.json'}")
    sys.exit(0 if report["all_pass"] else 1)


if __name__ == "__main__":
    main()