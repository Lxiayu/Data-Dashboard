# -*- coding: utf-8 -*-
"""FastAPI 入口（M1 基础 / M2 九看板 / M3 实时链路）。

启动：uv run uvicorn backend.app:app --port 8000
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import alerts, db, importer, metrics, paths, realtime
from .schemas import (
    DUB_RESULTS,
    LANG_CODES,
    LAUNCH_STATUSES,
    REJECT_REASONS,
    REVIEW_STATUSES,
    TRANS_RESULTS,
)


async def _daily_reevaluate():
    """每日 00:05 全量复核（§11.2）。"""
    from datetime import timedelta
    while True:
        now = datetime.now()
        nxt = now.replace(hour=0, minute=5, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        await asyncio.sleep((nxt - now).total_seconds())
        try:
            await asyncio.to_thread(alerts.run_full)
        except Exception as exc:  # pragma: no cover
            print(f"[alerts] daily evaluate failed: {exc}")


_FIRST_EVAL = threading.Event()   # 启动全量评估完成信号（后台化，不阻塞端口就绪）


async def _initial_evaluate():
    """启动全量评估后台化：其余看板/SSE/写入立即就绪；
    预警族端点经 _FIRST_EVAL 等待首评完成（≤10s），口径不变。"""
    try:
        await asyncio.to_thread(alerts.run_full)
    except Exception as exc:  # pragma: no cover
        print(f"[alerts] initial evaluate failed: {exc}")
    finally:
        _FIRST_EVAL.set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    realtime.bus.attach_loop(asyncio.get_running_loop())
    first = asyncio.create_task(_initial_evaluate())
    daily = asyncio.create_task(_daily_reevaluate())
    yield
    daily.cancel()
    first.cancel()
    await realtime.sim.stop()


app = FastAPI(title="本地化运营数据看板 API", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def _static_no_cache(request: Request, call_next):
    """静态资源每次加载都向服务器校验（etag 304），避免修复后浏览器仍用旧 CSS/JS。
    hash 路由切看板不重新加载文档，故首次仍需用户刷新一次。"""
    resp = await call_next(request)
    p = request.url.path
    if p.startswith(("/css/", "/js/", "/i18n/")) or p in ("/", "/index.html"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _hostname_only(value: str) -> str:
    """从 Host/Origin 头提取主机名：去协议、端口与 IPv6 方括号，统一小写。"""
    v = value.strip().lower()
    if "://" in v:                       # Origin: http://127.0.0.1:8000
        v = v.split("://", 1)[1]
    v = v.split("/", 1)[0]               # Origin 可能带路径
    if v.startswith("["):                # IPv6 字面量 [::1]:8000
        return v[1:v.find("]")] if "]" in v else ""
    return v.rsplit(":", 1)[0] if ":" in v else v


@app.middleware("http")
async def _loopback_guard(request: Request, call_next):
    """回环守卫（安全加固）：服务只供本机使用，封死外部可达路径。

    - Host 必须是回环名：DNS rebinding 攻击中解析虽指向 127.0.0.1，
      但 Host 头仍是攻击者域名 → 403；
    - 带 Origin 的请求（浏览器跨站表单/脚本会携带）来源也须回环，
      堵恶意网页对本地 API 的调用；无 Origin（地址栏导航/本机脚本）放行。
    正常浏览器、验收脚本与 SSE 的 Host 均为 127.0.0.1/localhost，不受影响。
    """
    host = _hostname_only(request.headers.get("host", ""))
    if host not in _LOOPBACK_HOSTS:
        return JSONResponse(status_code=403, content={"detail": {
            "code": "forbidden_host", "message": "服务仅限本机访问（Host 校验失败）"}})
    origin = request.headers.get("origin")
    if origin and _hostname_only(origin) not in _LOOPBACK_HOSTS:
        return JSONResponse(status_code=403, content={"detail": {
            "code": "forbidden_origin", "message": "服务仅限本机访问（Origin 校验失败）"}})
    return await call_next(request)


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


# 看板响应缓存（性能）：键 = 模块 + 规范化筛选 + 数据指纹；写入/预警/阈值变化即失效
_DASH_CACHE: OrderedDict = OrderedDict()
_DASH_CACHE_MAX = 128


@app.get("/api/dashboard/{module}")
def dashboard(module: str, request: Request):
    """单页全部 KPI + 图表数据（module ∈ home/trans/dub/version/review/launch/effect/res/alerts）。"""
    fn = metrics.BOARD_FUNCS.get(module)
    if not fn:
        raise HTTPException(404, detail={"code": "unknown_module", "message": f"未知看板模块: {module}",
                                         "detail": list(metrics.BOARD_FUNCS)})
    f = metrics.Filters.from_params(dict(request.query_params))
    with db.get_conn() as conn:
        key = (module, json.dumps(asdict(f), sort_keys=True, ensure_ascii=False),
               db.data_fingerprint(conn))
        hit = _DASH_CACHE.get(key)
        if hit is not None:
            _DASH_CACHE.move_to_end(key)
            return hit
        data = fn(conn, f)
        data["advice_frozen"] = alerts.advice_frozen(conn)   # R7 未解除 → 冻结经营建议
    data["module"] = module
    data["filters"] = {"d1": f.d1, "d2": f.d2, "lang": f.lang, "market": f.market,
                       "drama": f.drama, "supplier": f.supplier, "e1": f.e1, "e2": f.e2,
                       "status": f.status, "anomaly": f.anomaly}
    _DASH_CACHE[key] = data
    if len(_DASH_CACHE) > _DASH_CACHE_MAX:
        _DASH_CACHE.popitem(last=False)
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


@app.post("/api/records")
def create_records(payload=Body(...)):
    """单条/批量写入（≤500，§12.1/§12.2）。

    接受：单条对象 / 对象数组 / {records:[...], source?}。
    逐行校验，失败行返回错误明细，成功行入库并 SSE 广播。
    """
    if isinstance(payload, list):
        items, source = payload, "api"
    elif isinstance(payload, dict):
        items = payload.get("records")
        if items is None:
            items = [payload]
        source = payload.get("source") or "manual"
    else:
        raise HTTPException(400, detail={"code": "bad_payload", "message": "请求体须为对象或数组"})
    if source not in ("manual", "api"):
        source = "api"
    if not isinstance(items, list) or not items:
        raise HTTPException(400, detail={"code": "empty_batch", "message": "records 不能为空"})
    if len(items) > 500:
        raise HTTPException(400, detail={"code": "batch_too_large",
                                         "message": f"单次最多 500 条，收到 {len(items)}"})
    return realtime.append_records(items, source)


@app.put("/api/records/{record_id}")
def update_record(record_id: str, payload: dict = Body(...)):
    """修改生产/状态字段（B+C 纠错）：效果流水字段不可变，校验与写入同口径。"""
    err, data = realtime.update_record(record_id, payload)
    if err == "not_found":
        raise HTTPException(404, detail={"code": err, "message": f"记录不存在: {record_id}"})
    if err == "empty_changes":
        raise HTTPException(400, detail={"code": err, "message": "请求体须为非空字段对象"})
    if err == "field_not_editable":
        raise HTTPException(400, detail={"code": err,
                                         "message": f"字段不可修改（效果流水只增）: {', '.join(data)}",
                                         "detail": data})
    if err == "validation_failed":
        raise HTTPException(422, detail={"code": err, "message": "; ".join(data), "errors": data})
    return data


@app.delete("/api/records/{record_id}")
def delete_record(record_id: str):
    """删除单条记录（硬删除 + 留痕），预警随增量评估自动解除。"""
    err, data = realtime.delete_record(record_id)
    if err == "not_found":
        raise HTTPException(404, detail={"code": err, "message": f"记录不存在: {record_id}"})
    return data


@app.post("/api/import/excel")
async def import_excel(request: Request, mode: str = "append", filename: str = "upload.xlsx",
                       path: str | None = None):
    """Excel 批量导入（设计文档 §13 的 HTTP 化）：上传 xlsx 原始字节或服务器路径。

    mode=append 追加（跨库 record_id 去重）/ replace 清空重导 / init 库非空拒导；
    校验层与 CLI 导入器完全一致（硬约束拒行、软约束仅统计）。
    不引 python-multipart：body 即文件字节，文件名走 query 参数。
    """
    if mode not in ("append", "replace", "init"):
        raise HTTPException(400, detail={"code": "bad_mode", "message": "mode 须为 append|replace|init"})
    tmp: Path | None = None
    try:
        if path:
            xlsx = Path(path)
            if not xlsx.is_file():
                raise HTTPException(404, detail={"code": "not_found", "message": f"文件不存在: {path}"})
        else:
            data = await request.body()
            if not data:
                raise HTTPException(400, detail={"code": "empty_body",
                                                 "message": "上传体为空：body 放 xlsx 字节或给 path 参数"})
            fd, tmp_name = tempfile.mkstemp(suffix=".xlsx", prefix="import_")
            tmp = Path(tmp_name)
            with os.fdopen(fd, "wb") as fh:   # 必须关闭 fd，否则 Windows 下临时文件被锁
                fh.write(data)
            xlsx = tmp
        stats = await asyncio.to_thread(importer.import_workbook, xlsx, False, mode,
                                        None if path else filename)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(409, detail={"code": "import_refused", "message": str(exc)})
    except Exception as exc:
        raise HTTPException(400, detail={"code": "bad_workbook", "message": f"工作簿解析失败: {exc}"})
    finally:
        if tmp is not None:
            for _ in range(10):   # Windows 下杀软/索引器可能短暂锁住新文件
                try:
                    tmp.unlink(missing_ok=True)
                    break
                except PermissionError:
                    time.sleep(0.2)
    stats["evaluation"] = await asyncio.to_thread(alerts.run_full)
    realtime.bus.publish("sync_status", {"source": "import", "ok": True, "delay_minutes": 0,
                                         "last_sync": datetime.now().isoformat(timespec="seconds")})
    return stats


@app.get("/api/import/schema")
def import_schema():
    """导入格式契约（表名/39列/必填/枚举/非负），供前端「格式要求」提示渲染。"""
    return importer.import_schema()


@app.get("/api/import/template")
async def import_template():
    """下载导入模板：39 中文表头 + 1 行示例（硬约束全过、软约束干净）。"""
    blob = await asyncio.to_thread(importer.build_template)
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="import_template.xlsx"'},
    )


@app.get("/api/alerts")
def alerts_list(status: str | None = None, severity: str | None = None,
                rule: str | None = None, limit: int = 200):
    """预警列表（第 9 看板台账）。"""
    _FIRST_EVAL.wait(timeout=10)   # 首载等待启动全评（已后台化，不拖慢其余看板）
    with db.get_conn() as conn:
        return {"alerts": alerts.list_alerts(conn, status, severity, rule, limit)}


@app.post("/api/alerts/evaluate")
def alerts_evaluate():
    """手动全量评估（演示/验收用；日常由写入增量 + 每日 00:05 驱动）。"""
    return alerts.run_full()


@app.get("/api/alerts/{alert_id}")
def alert_brief(alert_id: str):
    """结构化简报：五段式 + 证据 + 下钻参数 + 处置历史（§11.3）。"""
    _FIRST_EVAL.wait(timeout=10)
    with db.get_conn() as conn:
        data = alerts.brief(conn, alert_id)
    if data is None:
        raise HTTPException(404, detail={"code": "not_found", "message": f"预警不存在: {alert_id}"})
    return data


@app.post("/api/alerts/{alert_id}/action")
def alert_action(alert_id: str, payload: dict = Body(...)):
    """处置闭环：{action, reason, operator}，理由必填（A09），写 alert_action（A10）。"""
    _FIRST_EVAL.wait(timeout=10)
    action = (payload.get("action") or "").strip()
    reason = payload.get("reason") or ""
    operator = (payload.get("operator") or "").strip() or None
    with db.WRITE_LOCK, db.get_conn() as conn:
        err, row = alerts.apply_action(conn, alert_id, action, reason, operator)
    if err == "not_found":
        raise HTTPException(404, detail={"code": err, "message": f"预警不存在: {alert_id}"})
    if err == "reason_required":
        raise HTTPException(422, detail={"code": err, "message": "处置必须填写理由"})
    if err == "unknown_action":
        raise HTTPException(400, detail={"code": err, "message": f"未知处置动作: {action}",
                                         "detail": list(alerts.TRANSITIONS)})
    if err == "invalid_transition":
        raise HTTPException(409, detail={"code": err, "message": f"当前状态不允许 {action}"})
    realtime.bus.publish("alert_updated", {k: row[k] for k in (
        "alert_id", "rule_code", "severity", "lang_code", "metric_name",
        "metric_value", "threshold", "sample_n", "status")})
    return {"ok": True, "alert": row}


@app.get("/api/config")
def config_get():
    """阈值与口径配置 + 最近变更留痕。"""
    with db.get_conn() as conn:
        items = [dict(r) for r in conn.execute(
            "SELECT key, value, note, updated_at FROM app_config ORDER BY key")]
        log = [dict(r) for r in conn.execute(
            "SELECT key, old_value, new_value, operator, created_at FROM config_log "
            "ORDER BY id DESC LIMIT 50")]
    return {"config": items, "log": log}


@app.put("/api/config")
def config_put(payload: dict = Body(...)):
    """阈值变更：写 app_config + config_log 留痕，并触发全量重评估（A10）。"""
    key = (payload.get("key") or "").strip()
    value = payload.get("value")
    operator = (payload.get("operator") or "").strip() or "operator"
    if value is None or not str(value).strip():
        raise HTTPException(422, detail={"code": "value_required", "message": "value 不能为空"})
    value = str(value).strip()
    with db.WRITE_LOCK, db.get_conn() as conn:
        row = conn.execute("SELECT value FROM app_config WHERE key=?", [key]).fetchone()
        if row is None:
            raise HTTPException(404, detail={"code": "unknown_key", "message": f"未知配置项: {key}"})
        if key != "metric_version":
            try:
                if float(value) < 0:
                    raise ValueError
            except ValueError:
                raise HTTPException(422, detail={"code": "bad_value",
                                                 "message": "阈值须为非负数字"})
        conn.execute("UPDATE app_config SET value=?, updated_at=datetime('now','localtime') "
                     "WHERE key=?", [value, key])
        conn.execute("INSERT INTO config_log(key, old_value, new_value, operator) VALUES (?,?,?,?)",
                     [key, row["value"], value, operator])
    evaluation = alerts.run_full()
    return {"ok": True, "key": key, "value": value, "evaluation": evaluation}


@app.get("/api/stream")
async def stream(request: Request):
    """SSE 事件流（§7.2）。重连补发：Last-Event-ID 头或 last_id 查询参数。"""
    last = request.headers.get("last-event-id") or request.query_params.get("last_id")
    last_id = int(last) if last and last.isdigit() else None
    return StreamingResponse(
        realtime.bus.subscribe(last_id), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/simulator/start")
async def simulator_start(payload: dict = Body(default={})):
    try:
        return await realtime.sim.start(
            interval_sec=payload.get("interval_sec", 3),
            lang=payload.get("lang"), drama=payload.get("drama"))
    except RuntimeError:
        raise HTTPException(409, detail={"code": "already_running",
                                         "message": "模拟器已在运行，先 /api/simulator/stop"})


@app.post("/api/simulator/stop")
async def simulator_stop():
    return await realtime.sim.stop()


@app.get("/api/simulator/status")
def simulator_status():
    return realtime.sim.status()


# 静态前端（SPA）：API 路由之后挂载，/ 直接返回 index.html
FRONTEND_DIR = paths.FRONTEND_DIR
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")