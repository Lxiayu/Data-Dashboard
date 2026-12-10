# -*- coding: utf-8 -*-
"""安全加固验收：回环守卫（Host/Origin 校验）+ 启动环境自检（可写/磁盘空间）。

用法：uv run python scripts/verify_security.py   （API 项需开发服务运行于 8000；
自检项为函数级单测，不需要服务。）结束自动清理测试行，恢复基线。
"""
import http.client
import json
import shutil
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RESULTS: list[tuple[str, bool]] = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail and not ok else ""))


def hreq(method, path, body=None, headers=None):
    """可自定义 Host/Origin 的请求（urllib 不便覆盖 Host，用 http.client）。"""
    conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=30)
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=hdrs)
    r = conn.getresponse()
    raw = r.read()
    conn.close()
    try:
        return r.status, json.loads(raw or b"{}")
    except json.JSONDecodeError:
        return r.status, {"raw": raw[:120].decode("utf-8", "replace")}


def rows():
    return hreq("GET", "/api/health")[1].get("rows")


REC = {"stat_date": "2026-12-01", "drama_id": "D01", "drama_name": "总裁的替身",
       "lang_code": "EN", "episode": 997, "review_status": "通过",
       "launch_status": "按期上线", "episode_cost": 100.0}


def api_checks():
    base = rows()
    st, d = hreq("GET", "/api/health")
    check("正常 Host → 200", st == 200 and d.get("rows") == base, str(d)[:80])
    st, d = hreq("GET", "/api/health", headers={"Host": "evil.example.com"})
    check("伪造 Host（DNS rebinding 场景）→ 403 forbidden_host",
          st == 403 and d.get("detail", {}).get("code") == "forbidden_host", str(d)[:80])
    st, _ = hreq("GET", "/api/health", headers={"Host": "localhost:8000"})
    check("Host=localhost → 放行", st == 200)
    st, _ = hreq("GET", "/", headers={"Host": "evil.example.com"})
    check("静态资源同样受守卫（伪造 Host → 403）", st == 403)

    # 缺失 Host：HTTP/1.1 协议层(h11)或守卫层拒绝均可，总之不放行
    conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=10)
    conn.putrequest("GET", "/api/health", skip_host=True)
    conn.endheaders()
    r = conn.getresponse(); r.read(); conn.close()
    check("缺失 Host → 拒绝（400/403）", r.status in (400, 403), str(r.status))

    st, d = hreq("POST", "/api/records", {"records": [REC], "source": "api"},
                 headers={"Origin": "http://evil.example.com"})
    check("外域 Origin 写入 → 403 forbidden_origin",
          st == 403 and d.get("detail", {}).get("code") == "forbidden_origin", str(d)[:80])
    check("被拒写入未落库", rows() == base, f"{rows()} != {base}")
    st, _ = hreq("POST", "/api/records", {"records": [REC], "source": "api"},
                 headers={"Origin": "null"})
    check("Origin=null（沙箱页面）→ 403", st == 403)

    st, d = hreq("POST", "/api/records", {"records": [REC], "source": "api"},
                 headers={"Origin": "http://127.0.0.1:8000"})
    rid1 = (d.get("record_ids") or [None])[0]
    check("合法 Origin（本机页面）写入 → 200", st == 200 and rid1, str(d)[:80])
    rec2 = dict(REC, episode=998)
    st, d = hreq("POST", "/api/records", {"records": [rec2], "source": "api"})
    rid2 = (d.get("record_ids") or [None])[0]
    check("无 Origin（本机脚本）写入 → 200", st == 200 and rid2, str(d)[:80])
    for rid in (rid1, rid2):
        if rid:
            hreq("DELETE", f"/api/records/{rid}")
    check("清理后行数回到基线", rows() == base, f"{rows()} != {base}")

    # SSE：正常 Host 收到 hello；伪造 Host 被拒
    conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=5)
    conn.request("GET", "/api/stream")
    r = conn.getresponse()
    head = r.read(64)
    conn.close()
    check("SSE 正常 Host → 200 且推送 hello", r.status == 200 and b"hello" in head, head[:40])
    st, d = hreq("GET", "/api/stream", headers={"Host": "evil.example.com"})
    check("SSE 伪造 Host → 403", st == 403, str(d)[:80])


def env_checks():
    import run_app

    # 不可写目录：把"目录"指向一个文件 → 写探针必然 OSError → SystemExit(1)
    try:
        run_app._env_check(data_dir=ROOT / "README.md", base_dir=ROOT)
        check("不可写目录 → 拒绝启动", False, "未退出")
    except SystemExit as e:
        check("不可写目录 → 拒绝启动", e.code == 1, str(e.code))

    real_usage = shutil.disk_usage
    with tempfile.TemporaryDirectory() as td:
        try:
            shutil.disk_usage = lambda p: types.SimpleNamespace(free=100 * 1024 * 1024)
            try:
                run_app._env_check(data_dir=Path(td), base_dir=Path(td))
                check("磁盘 <200MB → 拒绝启动", False, "未退出")
            except SystemExit as e:
                check("磁盘 <200MB → 拒绝启动", e.code == 1, str(e.code))
            shutil.disk_usage = lambda p: types.SimpleNamespace(free=500 * 1024 * 1024)
            run_app._env_check(data_dir=Path(td), base_dir=Path(td))
            check("磁盘 <1GB → 警告但放行", True)
        finally:
            shutil.disk_usage = real_usage
        run_app._env_check(data_dir=Path(td), base_dir=ROOT)
        check("正常环境自检通过（探针文件已清理）",
              not (Path(td) / ".write_probe").exists())

        # 内存准入（注入 mem=(可用物理MB, 可用提交MB)）
        try:
            run_app._env_check(data_dir=Path(td), base_dir=ROOT, mem=(300, 4000))
            check("可用内存 <500MB → 拒绝启动", False, "未退出")
        except SystemExit as e:
            check("可用内存 <500MB → 拒绝启动", e.code == 1, str(e.code))
        try:
            run_app._env_check(data_dir=Path(td), base_dir=ROOT, mem=(4000, 200))
            check("提交余量 <300MB → 拒绝启动", False, "未退出")
        except SystemExit as e:
            check("提交余量 <300MB → 拒绝启动", e.code == 1, str(e.code))
        r = run_app._env_check(data_dir=Path(td), base_dir=ROOT, mem=(800, 4000))
        check("可用内存 <1GB → 警告放行并返回内存值（浏览器闸门依据）", r == 800, str(r))
        r = run_app._env_check(data_dir=Path(td), base_dir=ROOT, mem=(4000, 8000))
        check("内存充足 → 放行", r == 4000, str(r))
        r = run_app._env_check(data_dir=Path(td), base_dir=ROOT, mem=(-1, -1))
        check("内存未知（非 Windows）→ 跳过检查", r == -1, str(r))

        # 系统盘濒满（exe 在他盘）：仅对注入的系统盘路径返回低空间
        sysd = Path(td) / "sysdrive"
        try:
            shutil.disk_usage = (lambda p: types.SimpleNamespace(free=100 * 1024 * 1024)
                                 if Path(p) == sysd else real_usage(p))
            try:
                run_app._env_check(data_dir=Path(td), base_dir=ROOT,
                                   mem=(4000, 8000), sys_drive=sysd)
                check("系统盘濒满（exe 在他盘）→ 拒绝启动", False, "未退出")
            except SystemExit as e:
                check("系统盘濒满（exe 在他盘）→ 拒绝启动", e.code == 1, str(e.code))
        finally:
            shutil.disk_usage = real_usage


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    print("== 安全加固验收：回环守卫 + 启动自检 ==")
    api_checks()
    env_checks()
    n_pass = sum(1 for _, ok in RESULTS if ok)
    print(f"\n== 结果：{n_pass}/{len(RESULTS)} 通过 ==")
    sys.exit(0 if n_pass == len(RESULTS) else 1)


if __name__ == "__main__":
    main()