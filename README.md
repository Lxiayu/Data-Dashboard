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
#    看板 UI:  http://127.0.0.1:8000/
#    API 文档: http://127.0.0.1:8000/docs
```

## 目录结构

```
backend/            FastAPI 后端
  db.py             SQLite 连接 / DDL / 视图（v_version、v_version_revenue）
  schemas.py        枚举常量 + 写入校验（pydantic）
  importer.py       Excel 流式导入 + 对账（python -m backend.importer）
  metrics.py        统一筛选构建器 + 九看板聚合 + 明细/下钻（M2）
  app.py            API 入口（health / meta / sync / dashboard / records）+ 静态托管
scripts/            检查与验收脚本
data/               运行数据（SQLite 库、导入报告；git 忽略，可重新生成）
frontend/           原生 HTML/CSS/JS 单页应用（无构建步骤）
  index.html        SPA 壳（顶栏/左导航/筛选栏/图表网格/抽屉）
  css/app.css       设计令牌 + 九看板独立主题 + 轻玻璃拟态
  js/core.js        状态/路由/筛选/chip/KPI countUp/记录抽屉
  js/charts.js      ECharts 封装（主题色实时读 CSS 变量，点击联动筛选）
  js/boards.js      九看板渲染器（§6.1–6.9）
  vendor/echarts.min.js  Apache ECharts 5.5.1（本地 vendored，离线可用）
```

## 九看板独立配色（M2 用户需求）

切换左侧导航时 `body[data-board]` 切换整套 CSS 令牌：背景色相、导航高亮、
KPI 强调色、图表系列渐变同步变化（轻玻璃拟态基底不变）：

| 看板 | 主题 | 主色 |
|---|---|---|
| 首页总览 | 青雾蓝 | #3D5BFF / #19C2D8 |
| 翻译管理 | 翡翠绿 | #059669 / #34D399 |
| 配音制作 | 琥珀橙 | #EA580C / #FBBF24 |
| 版本管理 | 紫罗兰 | #7C3AED / #A78BFA |
| 内容审核 | 玫瑰粉 | #DB2777 / #F472B6 |
| 上线发布 | 天青蓝 | #0284C7 / #38BDF8 |
| 效果分析 | 金棕 | #CA8A04 / #FACC15 |
| 资源管理 | 橄榄绿 | #65A30D / #A3E635 |
| 预警与质量 | 正红 | #DC2626 / #F87171 |

语种色板（系列识别）与状态色（藏蓝/橙/红/灰）保持全局一致，不随主题变化（BRD 色彩语义约束）。

## 关键口径

- 粒度：日期 × 剧目 × 语种 × 集数（24,000 行 / 800 版本 / 8 语种 / 10 剧目 / 30 天）。
- 版本级字段按 `v_version`（每版本最新统计日期）去重；效果字段为日增量。
- 比率一律 SUM(分子)/SUM(分母)，零分母 → NULL → 前端显示"—"。
- 对账"本月批次"= 入库日期 ≥ 2026-10-16 的 480 个版本（10 月下旬入库、11 月内交付）；
  上线准时率对账口径 = 按期上线 ÷ 已上线（工作簿口径，BRD 展示口径另见设计文档 §5.1）。
- 上线状态含第四态"已上线"（存量批次：10 月前上线、11 月在架）。

## 里程碑

- [x] M1 建库 + Excel 导入 + 对账通过（A01–A04）
- [x] M2 九看板只读 API + 前端页面 + 筛选下钻 + 九看板独立配色主题
- [ ] M3 写入 API + SSE + 滚动面板/跑马灯
- [ ] M4 九语言 i18n + RTL
- [ ] M5 预警引擎 R1–R7 + 验收 A01–A10 / U1–U6