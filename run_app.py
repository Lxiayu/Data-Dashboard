# -*- coding: utf-8 -*-
"""打包入口（PyInstaller onedir）：双击 exe 启动服务并打开浏览器。

- 单实例：8000~8010 中已有本应用监听时，只开浏览器并退出；
- 端口：首选 8000，被占用顺延 8001~8010，打开实际地址；
- 浏览器就绪轮询后打开（替代固定延时），避免服务未就绪的错误页观感；
- 启动分段计时（imports/数据目录/服务就绪）打印并落日志，供验收对比；
- 启动准入（资源自律）：数据目录可写、exe 盘与系统盘空间、可用内存/提交余量；
  不足则中文提示拒启，内存紧张不自动开浏览器——不做压垮系统的"最后一根稻草"；
- 日志：控制台 + exe 旁 logs/server.log（2MB×3 滚动封顶）；关闭控制台窗口即停服务。
开发模式亦可 uv run python run_app.py。
"""
from __future__ import annotations

import ctypes
import logging
import logging.handlers
import os
import shutil
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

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


def _open_when_ready(port: int, auto_open: bool = True) -> None:
    """探活成功后才开浏览器（0.2s 间隔，上限 30s）；内存紧张时只提示地址不代开。"""
    for _ in range(150):
        if _ours(port):
            logging.info("[startup] 服务就绪 %.0f ms（自进程启动）", (time.perf_counter() - _T0) * 1000)
            if auto_open:
                webbrowser.open(f"http://127.0.0.1:{port}/")
            else:
                print(f"内存紧张，未自动打开浏览器；请手动访问 http://127.0.0.1:{port}/")
            return
        time.sleep(0.2)
    logging.warning("[startup] 30s 内服务未就绪，未自动开浏览器")


def _mem_status() -> tuple[int, int]:
    """(可用物理内存 MB, 可用提交 MB)；非 Windows 或调用失败返回 (-1, -1)，调用方跳过检查。"""
    if sys.platform != "win32":
        return -1, -1
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return -1, -1
        return int(st.ullAvailPhys // 1048576), int(st.ullAvailPageFile // 1048576)
    except Exception:
        return -1, -1


def _env_check(data_dir=None, base_dir=None, mem=None, sys_drive=None) -> int:
    """启动前环境自检（安全加固 + 资源自律）：可写 + exe 盘/系统盘空间 + 内存准入。

    "最后一根稻草"场景（事件 2004 资源耗尽）：系统已在悬崖边时拒绝添载荷，
    给中文可读提示而非把整机拖进假死。返回可用物理内存 MB（-1=未知）。
    参数可注入供验收单测；默认取实际环境。
    """
    data_dir = data_dir or paths.DATA_DIR
    base_dir = base_dir or paths.BASE_DIR
    probe = data_dir / ".write_probe"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        msg = (f"数据目录不可写：{data_dir}\n"
               "请勿把程序放在 Program Files、Windows 等受保护位置，也不要用管理员权限运行；\n"
               "请把整个文件夹移到用户目录（如桌面/下载）或 D 盘自建文件夹后重试。")
        logging.error("[startup] %s", msg)
        print(msg)
        sys.exit(1)
    free_mb = shutil.disk_usage(base_dir).free / (1024 * 1024)
    if free_mb < 200:
        msg = (f"程序所在磁盘仅剩 {free_mb:.0f} MB，空间严重不足，拒绝启动。\n"
               "系统盘濒满时 Windows 整体可能卡死；请清理磁盘（建议保留数 GB）或把程序移到其他盘。")
        logging.error("[startup] %s", msg)
        print(msg)
        sys.exit(1)
    if free_mb < 1024:
        logging.warning("[startup] 磁盘空间偏低：剩余 %.0f MB，建议清理至 1GB 以上", free_mb)
        print(f"警告：程序所在磁盘仅剩 {free_mb:.0f} MB，建议清理至 1GB 以上。")
    # 系统盘（页面文件所在盘）：exe 在他盘时 C 盘濒满同样会拖垮整机
    sys_drive = Path(sys_drive or (os.environ.get("SystemDrive", "C:") + "\\"))
    if sys_drive.drive.lower() != Path(base_dir).drive.lower():
        sys_free_mb = shutil.disk_usage(sys_drive).free / (1024 * 1024)
        if sys_free_mb < 200:
            msg = (f"系统盘（{sys_drive.drive}）仅剩 {sys_free_mb:.0f} MB，页面文件无法扩展，拒绝启动。\n"
                   "系统盘濒满时 Windows 整体可能卡死；请清理 C 盘（建议保留数 GB）后重试。")
            logging.error("[startup] %s", msg)
            print(msg)
            sys.exit(1)
        if sys_free_mb < 1024:
            logging.warning("[startup] 系统盘空间偏低：剩余 %.0f MB，建议清理至 1GB 以上", sys_free_mb)
            print(f"警告：系统盘（{sys_drive.drive}）仅剩 {sys_free_mb:.0f} MB，建议清理至 1GB 以上。")
    # 内存准入：可用物理内存/提交余量不足时拒启（直接对应事件 2004 资源耗尽场景）
    avail_phys, avail_commit = mem if mem is not None else _mem_status()
    if 0 <= avail_phys < 500:
        msg = (f"可用内存仅 {avail_phys} MB，不足以启动看板与浏览器，拒绝启动。\n"
               "请关闭其他程序（浏览器、Office 等）后重试；建议机器内存不低于 4GB。")
        logging.error("[startup] %s", msg)
        print(msg)
        sys.exit(1)
    if 0 <= avail_commit < 300:
        msg = (f"虚拟内存（提交）余量仅 {avail_commit} MB，拒绝启动。\n"
               "通常是系统盘濒满无法扩展页面文件或程序过多；请清理 C 盘或关闭其他程序后重试。")
        logging.error("[startup] %s", msg)
        print(msg)
        sys.exit(1)
    if 0 <= avail_phys < 1024:
        logging.warning("[startup] 可用内存偏低：%d MB，将不自动打开浏览器", avail_phys)
        print(f"警告：可用内存仅 {avail_phys} MB，为减轻负担将不自动打开浏览器，请手动访问。")
    return avail_phys


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    for p in range(8000, 8011):
        if not _free(p) and _ours(p):   # 无监听的端口直接跳过，不做 HTTP 探活
            phys, _ = _mem_status()
            if 0 <= phys < 1024:
                print(f"服务已在运行；内存紧张，未自动打开浏览器，请手动访问 http://127.0.0.1:{p}/")
            else:
                webbrowser.open(f"http://127.0.0.1:{p}/")
            return
    port = next((p for p in range(8000, 8011) if _free(p)), None)
    if port is None:
        print("8000~8010 端口均被占用，无法启动；请释放端口后重试。")
        sys.exit(1)
    try:
        paths.ensure_data()
        paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        print(f"无法创建数据/日志目录：{paths.BASE_DIR}\n"
              "请勿把程序放在 Program Files、Windows 等受保护位置；\n"
              "请把整个文件夹移到用户目录（如桌面/下载）或 D 盘自建文件夹后重试。")
        sys.exit(1)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(),
                  logging.handlers.RotatingFileHandler(
                      paths.LOG_DIR / "server.log", maxBytes=2 * 1024 * 1024,
                      backupCount=3, encoding="utf-8")],
    )
    mem_mb = _env_check()
    logging.info("[startup] imports %.0f ms", _T_IMPORT_MS)
    logging.info("[startup] 数据目录就绪 %.0f ms", (time.perf_counter() - _T0) * 1000)
    print(f"本地化运营数据看板启动中：http://127.0.0.1:{port}/ （关闭本窗口即停止服务）")
    auto_open = not (0 <= mem_mb < 1024)   # 低内存闸门：浏览器往往是最大提交内存源
    threading.Thread(target=_open_when_ready, args=(port, auto_open), daemon=True).start()
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=port, log_config=None, log_level="info")


if __name__ == "__main__":
    main()