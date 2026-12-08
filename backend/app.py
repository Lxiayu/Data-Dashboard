# -*- coding: utf-8 -*-
"""FastAPI 入口（M1 最小集：health / meta / sync-status；M2 起逐页扩展）。

启动：uv run uvicorn backend.app:app --port 8000
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

from . import db, metrics
from .schemas import (
    DUB_RESULTS,
    LANG_CODES,
    LAUNCH_STATUSES,
    REJECT_REASONS,
    REVIEW_STATUSES,
    TRANS_RESULTS,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="本地化运营数据看板 API", version="0.1.0", lifespan=lifespan)


@app.get("/api/health")
def health():
    with db.get_conn() as conn:
        rows = conn.execute("SELECT COUNT(*) c FROM fact_record").fetchone()["c"]
    return {"ok": True, "db": db.DB_PATH.name, "rows": rows}


@app.get("/api/meta")
def meta():
    """枚举 / 语种 / 市场 / 剧目 / 日期范围 / 口径版本（前端筛选器数据源）。"""
    with db.get_conn() as conn:
        languages = [
            dict(r) for r in conn.execute(
                "SELECT DISTINCT lang_code, lang_name FROM fact_record ORDER BY lang_code"
            )
        ]
        markets = [
            r["market"] for r in conn.execute(
                "SELECT DISTINCT market FROM fact_record WHERE market IS NOT NULL ORDER BY market"
            )
        ]
        dramas = [
            dict(r) for r in conn.execute(
                "SELECT DISTINCT drama_id, drama_name, genre FROM fact_record ORDER BY drama_id"
            )
        ]
        suppliers = [
            r["supplier_id"] for r in conn.execute(
                "SELECT DISTINCT supplier_id FROM fact_record "
                "WHERE supplier_id IS NOT NULL ORDER BY supplier_id"
            )
        ]
        dmin, dmax, rows, versions = conn.execute(
            "SELECT MIN(stat_date), MAX(stat_date), COUNT(*), COUNT(DISTINCT version_id) "
            "FROM fact_record"
        ).fetchone()
        cfg = {
            r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_config")
        }
    return {
        "metric_version": cfg.get("metric_version", "BRD-v1.0"),
        "config": cfg,
        "languages": languages,
        "markets": markets,
        "dramas": dramas,
        "suppliers": suppliers,
        "date_range": {"min": dmin, "max": dmax},
        "counts": {"records": rows, "versions": versions},
        "enums": {
            "lang_codes": sorted(LANG_CODES),
            "trans_results": sorted(TRANS_RESULTS),
            "dub_results": sorted(DUB_RESULTS),
            "review_statuses": sorted(REVIEW_STATUSES),
            "reject_reasons": sorted(REJECT_REASONS),
            "launch_statuses": sorted(LAUNCH_STATUSES),
        },
    }


@app.get("/api/sync/status")
def sync_status():
    """各数据源最近一次同步状态（页脚与看板⑨数据质量区用）。"""
    with db.get_conn() as conn:
        sources = [
            dict(r) for r in conn.execute(
                "SELECT s.source, s.ok, s.rows, s.delay_minutes, s.message, s.created_at "
                "FROM sync_log s WHERE s.id = ("
                "  SELECT MAX(t.id) FROM sync_log t WHERE t.source = s.source)"
            )
        ]
    return {"server_time": datetime.now().isoformat(timespec="seconds"), "sources": sources}


@app.get("/api/dashboard/{module}")
def dashboard(module: str, request: Request):
    """单页全部 KPI + 图表数据（module ∈ home/trans/dub/version/review/launch/effect/res/alerts）。"""
    fn = metrics.BOARD_FUNCS.get(module)
    if not fn:
        raise HTTPException(404, detail={"code": "unknown_module", "message": f"未知看板模块: {module}",
                                         "detail": list(metrics.BOARD_FUNCS)})
    f = metrics.Filters.from_params(dict(request.query_params))
    with db.get_conn() as conn:
        data = fn(conn, f)
    data["module"] = module
    data["filters"] = {"d1": f.d1, "d2": f.d2, "lang": f.lang, "market": f.market,
                       "drama": f.drama, "supplier": f.supplier, "e1": f.e1, "e2": f.e2,
                       "status": f.status, "anomaly": f.anomaly}
    return data


@app.get("/api/records")
def records(request: Request, page: int = 1, size: int = 50, sort: str = "stat_date", order: str = "desc"):
    """明细分页（39 字段），与聚合接口共用筛选参数。"""
    f = metrics.Filters.from_params(dict(request.query_params))
    with db.get_conn() as conn:
        return metrics.records_list(conn, f, page, size, sort, order)


@app.get("/api/records/{record_id}")
def record_detail(record_id: str):
    """单条记录 + 版本时间线 + 关联预警（下钻终点）。"""
    with db.get_conn() as conn:
        data = metrics.record_detail(conn, record_id)
    if data is None:
        raise HTTPException(404, detail={"code": "not_found", "message": f"记录不存在: {record_id}"})
    return data


# 静态前端（SPA）：API 路由之后挂载，/ 直接返回 index.html
FRONTEND_DIR = db.ROOT / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")