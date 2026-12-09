# -*- coding: utf-8 -*-
"""打包入口（PyInstaller onedir）：双击 exe 启动服务并打开浏览器。

- 单实例：8000~8010 中已有本应用监听时，只开浏览器并退出；
- 端口：首选 8000，被占用顺延 8001~8010，打开实际地址；
- 浏览器就绪轮询后打开（替代固定延时），避免服务未就绪的错误页观感；
- 启动分段计时（imports/数据目录/服务就绪）打印并落日志，供验收对比；
- 日志：控制台 + exe 旁 logs/server.log；关闭控制台窗口即停服务。
开发模式亦可 uv run python run_app.py。
"""
from __future__ import annotations

import logging
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

_T0 = time.perf_counter()
from backend import paths
from backend.app import app
_T_IMPORT_MS = (time.perf_counter() - _T0) * 1000


def _free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _ours(port: int) -> bool:
    """探活绕过系统代理（urllib 默认走代理，空端口会等满超时，曾致启动 +11s）。"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=1.0) as r:
            return b'"db":"localization.db"' in r.read()
    except Exception:
        return False


def _open_when_ready(port: int) -> None:
    """探活成功后才开浏览器（0.2s 间隔，上限 30s）。"""
    for _ in range(150):
        if _ours(port):
            logging.info("[startup] 服务就绪 %.0f ms（自进程启动）", (time.perf_counter() - _T0) * 1000)
            webbrowser.open(f"http://127.0.0.1:{port}/")
            return
        time.sleep(0.2)
    logging.warning("[startup] 30s 内服务未就绪，未自动开浏览器")


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    for p in range(8000, 8011):
        if not _free(p) and _ours(p):   # 无监听的端口直接跳过，不做 HTTP 探活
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
    logging.info("[startup] imports %.0f ms", _T_IMPORT_MS)
    logging.info("[startup] 数据目录就绪 %.0f ms", (time.perf_counter() - _T0) * 1000)
    print(f"本地化运营数据看板启动中：http://127.0.0.1:{port}/ （关闭本窗口即停止服务）")
    threading.Thread(target=_open_when_ready, args=(port,), daemon=True).start()
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=port, log_config=None, log_level="info")


if __name__ == "__main__":
    main()