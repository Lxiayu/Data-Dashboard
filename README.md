# 短剧出海 · 本地化运营数据看板

9 大看板 · FastAPI + SQLite + SSE 实时追加 · 9 语言界面（含阿拉伯语 RTL）。
需求与详细设计见《数据看板设计文档.md》（BRD 口径 F01–F08 / 预警 R1–R7 / 验收 A01–A10）。

## 快速开始

```powershell
# 1. 安装依赖（uv 管理，Python >= 3.14）
uv sync

# 2. 导入 24,000 行模拟数据并自动对账（工作簿“汇总指标”基准，86 项检查）
uv run python -m backend.importer --force

# 3. M1 验收检查（A01–A04）
uv run python scripts/verify_m1.py

# 4. 启动服务
uv run uvicorn backend.app:app --port 8000
#    API 文档: http://127.0.0.1:8000/docs
```

## 目录结构

```
backend/            FastAPI 后端
  db.py             SQLite 连接 / DDL / 视图（v_version、v_version_revenue）
  schemas.py        枚举常量 + 写入校验（pydantic）
  importer.py       Excel 流式导入 + 对账（python -m backend.importer）
  app.py            API 入口（M1: health / meta / sync-status）
scripts/            检查与验收脚本
data/               运行数据（SQLite 库、导入报告；git 忽略，可重新生成）
frontend/           前端（M2 起）
```

## 关键口径

- 粒度：日期 × 剧目 × 语种 × 集数（24,000 行 / 800 版本 / 8 语种 / 10 剧目 / 30 天）。
- 版本级字段按 `v_version`（每版本最新统计日期）去重；效果字段为日增量。
- 比率一律 SUM(分子)/SUM(分母)，零分母 → NULL → 前端显示"—"。
- 对账"本月批次"= 入库日期 ≥ 2026-10-16 的 480 个版本（10 月下旬入库、11 月内交付）；
  上线准时率对账口径 = 按期上线 ÷ 已上线（工作簿口径，BRD 展示口径另见设计文档 §5.1）。
- 上线状态含第四态"已上线"（存量批次：10 月前上线、11 月在架）。

## 里程碑

- [x] M1 建库 + Excel 导入 + 对账通过（A01–A04）
- [ ] M2 九看板只读 API + 前端页面 + 筛选下钻
- [ ] M3 写入 API + SSE + 滚动面板/跑马灯
- [ ] M4 九语言 i18n + RTL
- [ ] M5 预警引擎 R1–R7 + 验收 A01–A10 / U1–U6