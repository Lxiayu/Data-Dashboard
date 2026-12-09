# -*- coding: utf-8 -*-
"""打包入口（PyInstaller onedir）：双击 exe 启动服务并打开浏览器。

- 单实例：8000~8010 中已有本应用监听时，只开浏览器并退出；
- 端口：首选 8000，被占用顺延 8001~8010，打开实际地址；
- 日志：控制台 + exe 旁 logs/server.log；关闭控制台窗口即停服务。
开发模式亦可 uv run python run_app.py。
"""
from __future__ import annotations

import logging
import socket
import sys
import threading
import urllib.request
import webbrowser

from backend import paths
from backend.app import app


def _free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.0) as r:
            return b'"db":"localization.db"' in r.read()
    except Exception:
        return False


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    for p in range(8000, 8011):
        if _ours(p):
            webbrowser.open(f"http://127.0.0.1:{p}/")
            return
    port = next((p for p in range(8000, 8011) if _free(p)), None)
    if port is None:
        print("8000~8010 端口均被占用，无法启动；请释放端口后重试。")
        sys.exit(1)
    paths.ensure_data()
    paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(),
                  logging.FileHandler(paths.LOG_DIR / "server.log", encoding="utf-8")],
    )
    url = f"http://127.0.0.1:{port}/"
    print(f"本地化运营数据看板已启动：{url} （关闭本窗口即停止服务）")
    threading.Timer(1.2, webbrowser.open, args=(url,)).start()
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=port, log_config=None, log_level="info")


if __name__ == "__main__":
    main()