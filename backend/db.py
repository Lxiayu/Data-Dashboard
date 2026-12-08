# -*- coding: utf-8 -*-
"""SQLite 数据库层：连接、DDL、写锁（设计文档 §4）。

口径要点：
- 版本级指标一律基于视图 v_version（每个版本号取最新统计日期的一条，
  同日多条按 record_id 最大者，兼容“重复提交”异常）；
- 效果字段为日增量，30 日收入用 v_version_revenue（上线日起 30 天窗口）。
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "localization.db"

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

-- 版本级最新状态（生产指标唯一口径来源；窗口函数保证同日多条时确定性取一）
CREATE VIEW IF NOT EXISTS v_version AS
SELECT * FROM (
  SELECT f.*, ROW_NUMBER() OVER (
    PARTITION BY f.version_id ORDER BY f.stat_date DESC, f.record_id DESC
  ) AS rn
  FROM fact_record f
) WHERE rn = 1;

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