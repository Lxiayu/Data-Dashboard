# -*- coding: utf-8 -*-
"""运行时路径解析（打包支撑）。

- 开发模式：BASE_DIR = 项目根（backend/ 的上一级）；
- PyInstaller onedir：BASE_DIR = exe 所在目录（可写、便携），
  BUNDLE_DIR = sys._MEIPASS（即 _internal/，只读资源：frontend/ 与种子 DB）；
- 数据目录恒在 BASE_DIR 旁：首跑缺库时从包内种子复制，
  目标机解压即用，且数据随 exe 走（整目录拷贝即迁移）。
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
if FROZEN:
    BASE_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    BUNDLE_DIR = BASE_DIR

DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "localization.db"
FRONTEND_DIR = BUNDLE_DIR / "frontend"
SEED_DB = BUNDLE_DIR / "data" / "localization.db"
LOG_DIR = BASE_DIR / "logs"


def ensure_data() -> None:
    """建可写数据目录；首跑复制种子 DB（开发模式源==目标，自动跳过）。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not DB_PATH.exists() and SEED_DB.exists() and SEED_DB.resolve() != DB_PATH.resolve():
        shutil.copy2(SEED_DB, DB_PATH)