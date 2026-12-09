# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir 规格：scripts/build_win.ps1 调用。

onedir（非 onefile）：启动免解压、DB/日志在 exe 旁可写；
datas 携带 frontend/ 与种子 DB（首跑复制到 exe 旁 data/）。
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent  # SPECPATH 即 spec 所在目录(packaging/)

a = Analysis(
    [str(ROOT / "run_app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / "frontend"), "frontend"),
        (str(ROOT / "data" / "localization.db"), "data"),
    ],
    hiddenimports=collect_submodules("uvicorn"),
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "pytest",
              "unittest", "pydoc", "pydoc_data", "lib2to3", "turtledemo",
              "idlelib", "ensurepip", "venv"],
    noarchive=False,
    optimize=2,  # 去 docstring 字节码：pyz 更小、加载更快
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LocalizationDashboard",
    console=True,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="LocalizationDashboard")