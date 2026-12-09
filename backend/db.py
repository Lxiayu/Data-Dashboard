# -*- coding: utf-8 -*-
"""SQLite 数据库层：连接、DDL、写锁（设计文档 §4）。

口径要点：
- 版本级指标一律基于视图 v_version（每个版本号取最新统计日期的一条，
  同日多条按 record_id 最大者，兼容“重复提交”异常）；
- 性能：v_version 底层为物化快照表 version_latest（fact_record 触发器随写维护，
  启动全量重建），避免每条查询重算全表窗口函数；口径与原窗口视图逐位一致；
- 效果字段为日增量，30 日收入用 v_version_revenue（上线日起 30 天窗口）。
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from . import paths

ROOT = paths.BASE_DIR  # 兼容别名：开发模式=项目根，冻结模式=exe 目录
DATA_DIR = paths.DATA_DIR
DB_PATH = paths.DB_PATH
paths.ensure_data()

# SQLite 单写者：所有写操作经此锁串行化（设计文档 §7.1 / §16）
WRITE_LOCK = threading.Lock()

DDL = """
CREATE TABLE IF NOT EXISTS fact_record (
  record_id           TEXT PRIMARY KEY,
  stat_date           TEXT NOT NULL,
  drama_id            TEXT NOT NULL,
  drama_name          TEXT NOT NULL,
  genre               TEXT,
  lang_code           TEXT NOT NULL,
  lang_name           TEXT,
  market              TEXT,
  currency            TEXT,
  episode             INTEGER NOT NULL,
  version_id          TEXT NOT NULL,
  inbound_date        TEXT,
  planned_launch_date TEXT,
  actual_launch_date  TEXT,
  cycle_days          INTEGER,
  supplier_id         TEXT,
  translator_id       TEXT,
  dubber_id           TEXT,
  trans_words         INTEGER,
  dub_minutes         REAL,
  labor_hours         REAL,
  outsource_cost      REAL,
  episode_cost        REAL,
  trans_result        TEXT,
  rework_rounds       INTEGER DEFAULT 0,
  dub_result          TEXT,
  review_status       TEXT,
  reject_reason       TEXT,
  review_hours        REAL,
  launch_status       TEXT,
  viewers             INTEGER DEFAULT 0,
  complete_viewers    INTEGER DEFAULT 0,
  payers              INTEGER DEFAULT 0,
  revenue             REAL DEFAULT 0,
  comments            INTEGER DEFAULT 0,
  sentiment           REAL,
  delay_minutes       INTEGER DEFAULT 0,
  anomaly_type        TEXT,
  anomaly_flag        TEXT,
  created_at          TEXT DEFAULT (datetime('now','localtime')),
  source              TEXT DEFAULT 'import'
);
CREATE INDEX IF NOT EXISTS idx_fr_date    ON fact_record(stat_date);
CREATE INDEX IF NOT EXISTS idx_fr_lang    ON fact_record(lang_code, stat_date);
CREATE INDEX IF NOT EXISTS idx_fr_version ON fact_record(version_id, stat_date);
CREATE INDEX IF NOT EXISTS idx_fr_drama   ON fact_record(drama_id);
CREATE INDEX IF NOT EXISTS idx_fr_sup     ON fact_record(supplier_id);

-- 版本级最新状态（生产指标唯一口径来源；同日多条按 record_id 最大者）
-- 性能：物化快照表替代逐查询重算的窗口视图（触发器随写随维护，口径不变）
CREATE TABLE IF NOT EXISTS version_latest AS SELECT * FROM fact_record WHERE 0;
CREATE UNIQUE INDEX IF NOT EXISTS idx_vl_version ON version_latest(version_id);
CREATE INDEX IF NOT EXISTS idx_vl_plan   ON version_latest(planned_launch_date);
CREATE INDEX IF NOT EXISTS idx_vl_actual ON version_latest(actual_launch_date);
CREATE INDEX IF NOT EXISTS idx_vl_lang   ON version_latest(lang_code);
CREATE INDEX IF NOT EXISTS idx_vl_drama  ON version_latest(drama_id);

-- 插入：仅当新行不早于现快照行时替换（ORDER BY stat_date DESC, record_id DESC 口径）
CREATE TRIGGER IF NOT EXISTS trg_fr_latest_ai AFTER INSERT ON fact_record BEGIN
  DELETE FROM version_latest
   WHERE version_id = NEW.version_id
     AND (stat_date < NEW.stat_date
          OR (stat_date = NEW.stat_date AND record_id <= NEW.record_id));
  INSERT OR IGNORE INTO version_latest SELECT * FROM fact_record WHERE rowid = NEW.rowid;
END;
-- 删除：若删掉的正是快照行则按同口径重算该版本
CREATE TRIGGER IF NOT EXISTS trg_fr_latest_ad AFTER DELETE ON fact_record BEGIN
  DELETE FROM version_latest WHERE version_id = OLD.version_id AND record_id = OLD.record_id;
  INSERT OR IGNORE INTO version_latest
    SELECT * FROM fact_record f WHERE f.version_id = OLD.version_id
    ORDER BY f.stat_date DESC, f.record_id DESC LIMIT 1;
END;
-- 更新：重算涉及版本（version_id 变更时两侧都重算）
CREATE TRIGGER IF NOT EXISTS trg_fr_latest_au AFTER UPDATE ON fact_record BEGIN
  DELETE FROM version_latest WHERE version_id IN (OLD.version_id, NEW.version_id);
  INSERT OR IGNORE INTO version_latest
    SELECT * FROM fact_record f WHERE f.version_id = OLD.version_id
    ORDER BY f.stat_date DESC, f.record_id DESC LIMIT 1;
  INSERT OR IGNORE INTO version_latest
    SELECT * FROM fact_record f WHERE f.version_id = NEW.version_id
      AND NEW.version_id <> OLD.version_id
    ORDER BY f.stat_date DESC, f.record_id DESC LIMIT 1;
END;

CREATE VIEW IF NOT EXISTS v_version AS SELECT * FROM version_latest;

-- 版本级 30 日效果汇总（上线后 30 天窗口，含上线当日）
CREATE VIEW IF NOT EXISTS v_version_revenue AS
SELECT v.version_id,
       SUM(f.revenue)          AS revenue_30d,
       SUM(f.comments)         AS comments_30d,
       SUM(f.viewers)          AS viewers_30d,
       SUM(f.complete_viewers) AS complete_30d,
       SUM(f.payers)           AS payers_30d
FROM v_version v
JOIN fact_record f ON f.version_id = v.version_id
WHERE v.actual_launch_date IS NOT NULL
  AND f.stat_date >= v.actual_launch_date
  AND f.stat_date <  date(v.actual_launch_date, '+30 day')
GROUP BY v.version_id;
"""
DDL += """
CREATE TABLE IF NOT EXISTS resource_calendar (
  person_id       TEXT NOT NULL,
  role            TEXT NOT NULL,
  week_start      TEXT NOT NULL,
  available_hours REAL NOT NULL DEFAULT 40,
  PRIMARY KEY(person_id, week_start)
);

CREATE TABLE IF NOT EXISTS alert (
  alert_id     TEXT PRIMARY KEY,
  rule_code    TEXT NOT NULL,
  severity     TEXT NOT NULL,
  lang_code    TEXT, drama_id TEXT, version_id TEXT,
  metric_name  TEXT, metric_value REAL, threshold REAL,
  window_start TEXT, window_end TEXT,
  sample_n     INTEGER,
  evidence     TEXT,
  status       TEXT DEFAULT 'open',
  first_seen   TEXT, last_seen TEXT, resolved_at TEXT,
  owner        TEXT
);

CREATE TABLE IF NOT EXISTS alert_action (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  alert_id   TEXT NOT NULL,
  action     TEXT NOT NULL,
  reason     TEXT NOT NULL,
  operator   TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS sync_log (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  source        TEXT NOT NULL,
  ok            INTEGER NOT NULL,
  rows          INTEGER,
  delay_minutes INTEGER,
  message       TEXT,
  created_at    TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS import_batch (
  batch_id      TEXT PRIMARY KEY,
  filename      TEXT,
  rows_total    INTEGER,
  rows_ok       INTEGER,
  rows_rejected INTEGER,
  started_at    TEXT,
  finished_at   TEXT
);

CREATE TABLE IF NOT EXISTS app_config (
  key        TEXT PRIMARY KEY,
  value      TEXT,
  updated_at TEXT DEFAULT (datetime('now','localtime')),
  note       TEXT
);

-- 阈值/口径变更留痕（M5，验收 A10）
CREATE TABLE IF NOT EXISTS config_log (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  key        TEXT NOT NULL,
  old_value  TEXT,
  new_value  TEXT,
  operator   TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);

-- 写计数器：任何业务表写入经触发器 +1，作为看板响应缓存的精确失效指纹
-- （聚合指纹会漏掉状态型 UPDATE/成本互偿/处置流转/sync_log 写入等内容变化）
CREATE TABLE IF NOT EXISTS data_version (
  id INTEGER PRIMARY KEY CHECK (id=1), v INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO data_version(id, v) VALUES (1, 0);
CREATE TRIGGER IF NOT EXISTS trg_dv_fr_ai AFTER INSERT ON fact_record BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_fr_ad AFTER DELETE ON fact_record BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_fr_au AFTER UPDATE ON fact_record BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_al_ai AFTER INSERT ON alert BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_al_ad AFTER DELETE ON alert BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_al_au AFTER UPDATE ON alert BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_aa_ai AFTER INSERT ON alert_action BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_cfg_ai AFTER INSERT ON app_config BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_cfg_au AFTER UPDATE ON app_config BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_cfg_ad AFTER DELETE ON app_config BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_sl_ai AFTER INSERT ON sync_log BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_rc_ai AFTER INSERT ON resource_calendar BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_rc_ad AFTER DELETE ON resource_calendar BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS trg_dv_rc_au AFTER UPDATE ON resource_calendar BEGIN
  UPDATE data_version SET v=v+1 WHERE id=1; END;
"""

# 默认配置（阈值/口径版本，改动留痕；设计文档 §11.1）
DEFAULT_CONFIG = {
    "metric_version": ("BRD-v1.0", "指标口径版本"),
    "roi_observation_line": ("1.0", "ROI 观察线（100%）"),
    "roi_shrink_line": ("0.8", "连续两成熟窗口低于此值进入收缩评估"),
    "cost_budget_ratio": ("1.2", "R4 单集成本超预算倍数阈值"),
    "review_pass_floor": ("0.9", "R1 审核通过率下限"),
    "negative_ratio_alert": ("0.25", "R6 负向评论占比阈值"),
    "sync_delay_alert_minutes": ("120", "R7 数据延迟阈值（分钟）"),
    # M5 规则引擎补充阈值（§11.1）
    "r1_min_submissions": ("20", "R1 单日最小提交样本"),
    "r1_consecutive_days": ("2", "R1 连续低于阈值天数"),
    "r2_drop_pp": ("0.10", "R2 一次通过率环比降幅阈值（百分点）"),
    "r2_min_sample": ("30", "R2 两窗最小交付样本"),
    "r2_window_days": ("14", "R2 环比窗口长度（天）"),
    "r3_cycle_days": ("10", "R3 平均周期阈值（天）"),
    "r3_backlog_days": ("3", "R3 待审积压阈值（天产能）"),
    "r3_review_capacity_per_day": ("8", "R3 审校日产能默认值（审校日历未接入时的近似口径）"),
    "r4_min_rework": ("2", "R4 最小返修轮次"),
    "r5_min_cost": ("50000", "R5 两窗合计成本下限（元）"),
    "r5_window_days": ("15", "R5 成熟窗口长度（天）"),
    "r6_min_comments": ("200", "R6 最小有效评论数"),
    "r6_negative_sentiment": ("0.4", "R6 负向判定情感分上限（近似口径）"),
    "r7_missing_ratio": ("0.01", "R7 延迟/状态缺失占比阈值"),
}


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def get_conn():
    """事务型连接：正常提交、异常回滚。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """建库建表（幂等）。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        # 性能迁移：旧窗口视图 → 物化快照视图（先删旧定义再按新 DDL 重建）
        conn.execute("DROP VIEW IF EXISTS v_version")
        conn.executescript(DDL)
        # M5 迁移：alert 表补 alert_key（同根因合并键）+ 唯一索引（幂等）
        try:
            conn.execute("ALTER TABLE alert ADD COLUMN alert_key TEXT")
        except sqlite3.OperationalError:
            pass  # 列已存在
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_alert_key ON alert(alert_key)")
        for key, (value, note) in DEFAULT_CONFIG.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_config(key, value, note) VALUES (?,?,?)",
                (key, value, note),
            )
        # 启动全量重建快照（幂等；此后由触发器随写维护，覆盖历史库/外部 SQL 变更）
        rebuild_version_snapshot(conn)


def rebuild_version_snapshot(conn: sqlite3.Connection) -> None:
    """按 v_version 原窗口口径全量重建 version_latest（启动/修复用，~80ms）。"""
    cols = ",".join(r[1] for r in conn.execute("PRAGMA table_info(fact_record)"))
    conn.execute("DELETE FROM version_latest")
    conn.execute(f"""INSERT INTO version_latest({cols})
        SELECT {cols} FROM (
          SELECT f.*, ROW_NUMBER() OVER (
            PARTITION BY f.version_id ORDER BY f.stat_date DESC, f.record_id DESC
          ) AS rn FROM fact_record f
        ) WHERE rn = 1""")


def data_fingerprint(conn: sqlite3.Connection) -> int:
    """看板响应缓存键的数据指纹：写计数器（触发器维护，O(1) 读取）。

    任何业务表（fact_record/alert/alert_action/app_config/sync_log/resource_calendar）
    的插入/更新/删除都 +1，缓存精确失效；聚合指纹（count/sum）会漏掉
    状态型 UPDATE、成本跨语种互偿、处置流转、sync_log 写入等内容变化。
    """
    return conn.execute("SELECT v FROM data_version WHERE id=1").fetchone()[0]