# -*- coding: utf-8 -*-
"""M3 实时链路（设计文档 §7 / §12）：事件总线 + 统一写入管道 + 数据模拟器。

- EventBus：单调递增 seq，最近 500 条环形缓冲，Last-Event-ID 缺口补发，
  15s 心跳；写入发生在线程池（同步端点），经 call_soon_threadsafe 投递到
  各订阅者的 asyncio.Queue，保证跨线程安全。
- append_records：校验 → fact_record → sync_log → SSE 广播，单写者锁串行化；
  实时写入以软约束为拒绝依据（导入保留注入异常，二者口径不同，§12.2）。
- Simulator：演示数据流，按语种基线分布生成效果增量/新集数记录。
"""
from __future__ import annotations

import asyncio
import json
import random
import threading
from collections import deque
from datetime import date, datetime

from pydantic import ValidationError

from . import db
from .schemas import RecordIn, soft_violations

# fact_record 业务列（不含 created_at / source，写入时单独赋值）
COLUMNS = [
    "record_id", "stat_date", "drama_id", "drama_name", "genre", "lang_code",
    "lang_name", "market", "currency", "episode", "version_id", "inbound_date",
    "planned_launch_date", "actual_launch_date", "cycle_days", "supplier_id",
    "translator_id", "dubber_id", "trans_words", "dub_minutes", "labor_hours",
    "outsource_cost", "episode_cost", "trans_result", "rework_rounds",
    "dub_result", "review_status", "reject_reason", "review_hours",
    "launch_status", "viewers", "complete_viewers", "payers", "revenue",
    "comments", "sentiment", "delay_minutes", "anomaly_type", "anomaly_flag",
]


def _sse(event: str, data: dict, seq: int | None = None) -> str:
    head = (f"id: {seq}\n" if seq is not None else "") + f"event: {event}\n"
    return head + "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


class EventBus:
    """线程安全发布 / asyncio 订阅的事件总线。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self._ring: deque = deque(maxlen=500)
        self._subs: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish(self, event: str, data: dict) -> int:
        with self._lock:
            self._seq += 1
            seq = self._seq
            if isinstance(data, dict):
                data["seq"] = seq
            item = {"seq": seq, "event": event, "data": data}
            self._ring.append(item)
            subs = list(self._subs)
        if self._loop is not None:
            for q in subs:
                self._loop.call_soon_threadsafe(self._put, q, item)
        return seq

    @staticmethod
    def _put(q: asyncio.Queue, item: dict) -> None:
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:      # 慢消费者丢事件，前端 seq 缺口检测兜底
            pass

    async def subscribe(self, last_id: int | None = None):
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        with self._lock:
            self._subs.add(q)
            last_seq = self._seq
            gap = [it for it in self._ring if last_id is not None and it["seq"] > last_id]
        try:
            with db.get_conn() as conn:
                row = conn.execute(
                    "SELECT source, ok, delay_minutes, created_at FROM sync_log "
                    "ORDER BY id DESC LIMIT 1").fetchone()
            yield _sse("hello", {"last_seq": last_seq,
                                 "server_time": datetime.now().isoformat(timespec="seconds"),
                                 "sync_status": dict(row) if row else None})
            for it in gap:
                yield _sse(it["event"], it["data"], it["seq"])
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield _sse("heartbeat", {"t": datetime.now().isoformat(timespec="seconds")})
                    continue
                yield _sse(item["event"], item["data"], item["seq"])
        finally:
            with self._lock:
                self._subs.discard(q)


bus = EventBus()

def _next_record_id(conn) -> int:
    n = conn.execute(
        "SELECT MAX(CAST(substr(record_id, 2) AS INTEGER)) FROM fact_record "
        "WHERE record_id LIKE 'R%'").fetchone()[0]
    return (n or 0) + 1


def append_records(items: list[dict], source: str = "manual") -> dict:
    """统一写入管道：逐行校验，失败行不阻塞整批（§12.2）。

    返回 {inserted, rejected:[{index, record_id?, errors}], seq_range, record_ids}。
    """
    inserted: list[dict] = []
    rejected: list[dict] = []
    with db.WRITE_LOCK, db.get_conn() as conn:
        lang_info = {r["lang_code"]: dict(r) for r in conn.execute(
            "SELECT lang_code, MAX(lang_name) lang_name, MAX(market) market, "
            "MAX(currency) currency FROM fact_record GROUP BY lang_code")}
        drama_info = {r["drama_id"]: dict(r) for r in conn.execute(
            "SELECT drama_id, MAX(drama_name) drama_name, MAX(genre) genre "
            "FROM fact_record GROUP BY drama_id")}
        next_id = _next_record_id(conn)
        seen_ids: set[str] = set()
        for i, raw in enumerate(items):
            try:
                rec = RecordIn.model_validate(raw)
            except ValidationError as e:
                rejected.append({"index": i, "errors": [
                    f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]})
                continue
            d = rec.model_dump(mode="json")
            li = lang_info.get(d["lang_code"], {})
            di = drama_info.get(d["drama_id"], {})
            d["lang_name"] = d["lang_name"] or li.get("lang_name")
            d["market"] = d["market"] or li.get("market")
            d["currency"] = d["currency"] or li.get("currency")
            d["genre"] = d["genre"] or di.get("genre")
            if not d["version_id"]:
                d["version_id"] = f"{d['drama_id']}-{d['lang_code']}-{int(d['episode']):02d}"
            if d["cycle_days"] is None and d["inbound_date"] and d["actual_launch_date"]:
                d["cycle_days"] = (date.fromisoformat(d["actual_launch_date"])
                                   - date.fromisoformat(d["inbound_date"])).days
            errs = soft_violations(d)
            if errs:
                rejected.append({"index": i, "errors": errs})
                continue
            if not d["record_id"]:
                d["record_id"] = f"R{next_id:05d}"
                next_id += 1
            if d["record_id"] in seen_ids or conn.execute(
                    "SELECT 1 FROM fact_record WHERE record_id=?", (d["record_id"],)).fetchone():
                rejected.append({"index": i, "record_id": d["record_id"],
                                 "errors": ["duplicate_record_id"]})
                continue
            seen_ids.add(d["record_id"])
            d["anomaly_flag"] = d["anomaly_flag"] or ("是" if d["anomaly_type"] else "否")
            d["source"] = source
            conn.execute(
                f"INSERT INTO fact_record ({','.join(COLUMNS)}, source) "
                f"VALUES ({','.join('?' * (len(COLUMNS) + 1))})",
                [d[c] for c in COLUMNS] + [source])
            inserted.append(d)
        if inserted:
            conn.execute(
                "INSERT INTO sync_log(source, ok, rows, delay_minutes, message) VALUES (?,?,?,?,?)",
                (source, 1, len(inserted), 0,
                 f"实时写入 {len(inserted)} 条（拒绝 {len(rejected)} 条）"))
    # 事务提交后再广播，避免推送未落库数据
    seqs = [bus.publish("record_appended", {"source": source, "record": d}) for d in inserted]
    if inserted:
        bus.publish("sync_status", {"source": source, "ok": True, "delay_minutes": 0,
                                    "last_sync": datetime.now().isoformat(timespec="seconds")})
        # M5：写入后增量评估受影响语种（引擎异常不阻塞写入链路）
        try:
            from . import alerts
            alerts.evaluate_after_write(inserted)
        except Exception as exc:  # pragma: no cover
            print(f"[alerts] incremental evaluate failed: {exc}")
    return {"inserted": len(inserted), "rejected": rejected,
            "seq_range": [seqs[0], seqs[-1]] if seqs else None,
            "record_ids": [d["record_id"] for d in inserted]}

# B+C 纠错口径：生产/状态字段可改；主键与效果流水（日增量，跨日求和）不可变
IMMUTABLE_FIELDS = {"record_id", "viewers", "complete_viewers", "payers", "revenue", "comments"}
EDITABLE_FIELDS = [c for c in COLUMNS if c not in IMMUTABLE_FIELDS]


def update_record(record_id: str, changes: dict) -> tuple[str | None, dict | list]:
    """修改单条记录的生产/状态字段（与 append_records 同一套硬/软校验口径）。

    返回 (error_code, data)：成功 data={ok, record, changed}；error_code ∈
    not_found / empty_changes / field_not_editable / validation_failed。
    触发器随写维护 version_latest 快照与 data_version 缓存指纹，无需手动失效。
    """
    if not isinstance(changes, dict) or not changes:
        return "empty_changes", []
    bad = [k for k in changes if k in IMMUTABLE_FIELDS or k in ("source", "created_at")]
    unknown = [k for k in changes if k not in COLUMNS and k not in ("source", "created_at")]
    if bad or unknown:
        return "field_not_editable", sorted(bad + unknown)
    with db.WRITE_LOCK, db.get_conn() as conn:
        row = conn.execute("SELECT * FROM fact_record WHERE record_id=?",
                           (record_id,)).fetchone()
        if row is None:
            return "not_found", []
        old = dict(row)
        merged = {c: old[c] for c in COLUMNS}
        merged.update(changes)
        # 与写入同口径的派生补全：身份字段变化时同步派生字段（显式给出的除外）
        if "lang_code" in changes:
            li = conn.execute(
                "SELECT MAX(lang_name) lang_name, MAX(market) market, MAX(currency) currency "
                "FROM fact_record WHERE lang_code=?", (merged["lang_code"],)).fetchone()
            for k in ("lang_name", "market", "currency"):
                if k not in changes:
                    merged[k] = li[k]
        if "drama_id" in changes and "genre" not in changes:
            merged["genre"] = conn.execute(
                "SELECT MAX(genre) FROM fact_record WHERE drama_id=?",
                (merged["drama_id"],)).fetchone()[0]
        if any(k in changes for k in ("drama_id", "lang_code", "episode")) and "version_id" not in changes:
            merged["version_id"] = f"{merged['drama_id']}-{merged['lang_code']}-{int(merged['episode']):02d}"
        if any(k in changes for k in ("inbound_date", "actual_launch_date")) and "cycle_days" not in changes:
            merged["cycle_days"] = (
                (date.fromisoformat(merged["actual_launch_date"])
                 - date.fromisoformat(merged["inbound_date"])).days
                if merged["inbound_date"] and merged["actual_launch_date"] else None)
        if "anomaly_type" in changes and "anomaly_flag" not in changes:
            merged["anomaly_flag"] = "是" if merged["anomaly_type"] else "否"
        try:
            rec = RecordIn.model_validate(merged)
        except ValidationError as e:
            return "validation_failed", [
                f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]
        merged = rec.model_dump(mode="json")
        errs = soft_violations(merged)
        if errs:
            return "validation_failed", errs
        changed = [k for k in EDITABLE_FIELDS if merged[k] != old[k]]
        if not changed:
            return None, {"ok": True, "record": merged, "changed": []}
        conn.execute(
            f"UPDATE fact_record SET {','.join(k + '=?' for k in changed)} WHERE record_id=?",
            [merged[k] for k in changed] + [record_id])
        conn.execute(
            "INSERT INTO sync_log(source, ok, rows, delay_minutes, message) VALUES (?,?,?,?,?)",
            ("manual", 1, 1, 0, f"修改记录 {record_id}（{', '.join(changed)}）"))
    # 事务提交后再广播；评估带上旧行，语种变更时新旧语种都复核
    bus.publish("record_updated", {"record": merged, "changed": changed, "source": "manual"})
    bus.publish("sync_status", {"source": "manual", "ok": True, "delay_minutes": 0,
                                "last_sync": datetime.now().isoformat(timespec="seconds")})
    try:
        from . import alerts
        alerts.evaluate_after_write([old, merged])
    except Exception as exc:  # pragma: no cover
        print(f"[alerts] incremental evaluate failed: {exc}")
    return None, {"ok": True, "record": merged, "changed": changed}


def delete_record(record_id: str) -> tuple[str | None, dict]:
    """删除单条记录（硬删除 + sync_log 留痕）；预警自动解除由增量评估驱动。"""
    with db.WRITE_LOCK, db.get_conn() as conn:
        row = conn.execute("SELECT * FROM fact_record WHERE record_id=?",
                           (record_id,)).fetchone()
        if row is None:
            return "not_found", {}
        old = dict(row)
        conn.execute("DELETE FROM fact_record WHERE record_id=?", (record_id,))
        conn.execute(
            "INSERT INTO sync_log(source, ok, rows, delay_minutes, message) VALUES (?,?,?,?,?)",
            ("manual", 1, 1, 0, f"删除记录 {record_id}（{old['version_id']}）"))
    bus.publish("record_deleted", {"record_id": record_id, "record": old, "source": "manual"})
    bus.publish("sync_status", {"source": "manual", "ok": True, "delay_minutes": 0,
                                "last_sync": datetime.now().isoformat(timespec="seconds")})
    try:
        from . import alerts
        alerts.evaluate_after_write([old])
    except Exception as exc:  # pragma: no cover
        print(f"[alerts] incremental evaluate failed: {exc}")
    return None, {"ok": True, "record_id": record_id}


class Simulator:
    """演示数据流：每 interval_sec 生成 1 条记录（§7.1）。

    70% 概率为既有已上线版本的当日效果增量（复制版本级生产字段，
    与数据集"日增量行重复版本字段"的语义一致）；30% 为新集数生产记录。
    """

    COPY_FIELDS = [
        "drama_id", "drama_name", "genre", "lang_code", "lang_name", "market",
        "currency", "episode", "version_id", "inbound_date", "planned_launch_date",
        "actual_launch_date", "cycle_days", "supplier_id", "translator_id",
        "dubber_id", "trans_words", "dub_minutes", "labor_hours", "outsource_cost",
        "episode_cost", "trans_result", "rework_rounds", "dub_result",
        "review_status", "reject_reason", "review_hours", "launch_status",
    ]

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._inflight = None          # 在途写入线程 future（stop 需等其落库）
        self.interval = 3.0
        self.lang: str | None = None
        self.drama: str | None = None
        self.generated = 0
        self.started_at: str | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def status(self) -> dict:
        return {"running": self.running, "interval_sec": self.interval,
                "lang": self.lang, "drama": self.drama,
                "generated": self.generated, "started_at": self.started_at}

    async def start(self, interval_sec: float = 3.0, lang: str | None = None,
                    drama: str | None = None) -> dict:
        if self.running:
            raise RuntimeError("simulator_already_running")
        self.interval = max(0.5, min(60.0, float(interval_sec or 3.0)))
        self.lang = lang or None
        self.drama = drama or None
        self.generated = 0
        self.started_at = datetime.now().isoformat(timespec="seconds")
        self._task = asyncio.create_task(self._run())
        return self.status()

    async def stop(self) -> dict:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        # 取消不会终止 to_thread 的在途写线程：等其落库后再返回，
        # 否则调用方（如验收清理）删完后仍可能落一条模拟器记录污染基线
        if self._inflight is not None:
            try:
                await asyncio.wrap_future(self._inflight)
            except Exception:
                pass   # 在途写失败（如锁超时）不应让 stop 返回 500
            self._inflight = None
        return self.status()

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            rec = await asyncio.to_thread(self._generate)
            if rec is not None:
                self._inflight = loop.run_in_executor(None, append_records, [rec], "simulator")
                res = await self._inflight
                self._inflight = None
                self.generated += res["inserted"]
            await asyncio.sleep(self.interval)

    def _generate(self) -> dict | None:
        today = date.today().isoformat()
        with db.get_conn() as conn:
            where, args = "", []
            if self.lang:
                where += " AND lang_code=?"
                args.append(self.lang)
            if self.drama:
                where += " AND drama_id=?"
                args.append(self.drama)
            base = {r["lang_code"]: dict(r) for r in conn.execute(
                "SELECT lang_code, AVG(viewers) v, AVG(episode_cost) c "
                "FROM fact_record WHERE viewers > 0 GROUP BY lang_code")}
            if random.random() < 0.7:
                v = conn.execute(
                    "SELECT * FROM v_version WHERE actual_launch_date IS NOT NULL "
                    "AND review_status='通过'" + where + " ORDER BY RANDOM() LIMIT 1",
                    args).fetchone()
                if v is not None:
                    return self._effect_row(dict(v), base, today)
            return self._new_episode(conn, where, args, base, today)

    def _effect_row(self, v: dict, base: dict, today: str) -> dict:
        rec = {k: v[k] for k in self.COPY_FIELDS}
        b = base.get(v["lang_code"], {}).get("v") or 800
        viewers = max(1, int(b * random.uniform(0.5, 1.5)))
        payers = int(viewers * random.uniform(0.02, 0.08))
        rec.update({
            "stat_date": today, "viewers": viewers,
            "complete_viewers": int(viewers * random.uniform(0.3, 0.7)),
            "payers": payers, "revenue": round(payers * random.uniform(8, 20), 2),
            "comments": int(viewers * random.uniform(0.005, 0.02)),
            "sentiment": round(random.uniform(0.55, 0.9), 2),
            "delay_minutes": random.randint(0, 40),
            "anomaly_type": None, "anomaly_flag": "否",
        })
        return rec

    def _new_episode(self, conn, where: str, args: list, base: dict, today: str) -> dict | None:
        d = conn.execute(
            "SELECT DISTINCT drama_id, drama_name, genre FROM fact_record"
            + (" WHERE 1=1" + where if where else "") + " ORDER BY RANDOM() LIMIT 1",
            args).fetchone()
        if d is None:
            return None
        lang = self.lang or random.choice(sorted(base))
        ep = conn.execute(
            "SELECT MAX(episode) FROM fact_record WHERE drama_id=? AND lang_code=?",
            (d["drama_id"], lang)).fetchone()[0] or 0
        li = conn.execute(
            "SELECT lang_name, market, currency, supplier_id, translator_id, dubber_id "
            "FROM fact_record WHERE lang_code=? ORDER BY RANDOM() LIMIT 1", (lang,)).fetchone()
        inbound = date.fromordinal(date.today().toordinal() - 10).isoformat()
        cost = (base.get(lang, {}).get("c") or 5000) * random.uniform(0.85, 1.15)
        return {
            "stat_date": today, "drama_id": d["drama_id"], "drama_name": d["drama_name"],
            "genre": d["genre"], "lang_code": lang,
            "lang_name": li["lang_name"] if li else None,
            "market": li["market"] if li else None, "currency": li["currency"] if li else None,
            "episode": ep + 1, "inbound_date": inbound,
            "planned_launch_date": today, "actual_launch_date": today, "cycle_days": 10,
            "supplier_id": li["supplier_id"] if li else None,
            "translator_id": li["translator_id"] if li else None,
            "dubber_id": li["dubber_id"] if li else None,
            "trans_words": random.randint(2500, 4500),
            "dub_minutes": round(random.uniform(18, 30), 1),
            "labor_hours": round(random.uniform(20, 40), 1),
            "outsource_cost": round(random.uniform(500, 2000), 2),
            "episode_cost": round(cost, 2),
            "trans_result": "一次通过", "rework_rounds": 0, "dub_result": "一次通过",
            "review_status": "通过", "review_hours": round(random.uniform(2, 8), 1),
            "launch_status": "按期上线",
            "viewers": 0, "complete_viewers": 0, "payers": 0, "revenue": 0,
            "comments": 0, "sentiment": None,
            "delay_minutes": random.randint(0, 20), "anomaly_flag": "否",
        }


sim = Simulator()