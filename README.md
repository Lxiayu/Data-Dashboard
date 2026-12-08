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
  realtime.py       事件总线（seq/环形缓冲/补发）+ 写入管道 + 数据模拟器（M3）
  app.py            API 入口（dashboard / records / stream / simulator）+ 静态托管
scripts/            检查与验收脚本
  verify_m1.py      M1 验收（A01–A04，11 项）
  verify_m3.py      M3 验收（U2/U3：写入/SSE/模拟器，19 项，自动清理测试数据）
  smoke_frontend.js 前端无头冒烟（九看板渲染 + 筛选联动 + 实时面板/跑马灯）
data/               运行数据（SQLite 库、导入报告；git 忽略，可重新生成）
frontend/           原生 HTML/CSS/JS 单页应用（无构建步骤）
  index.html        SPA 壳（顶栏/左导航/筛选栏/图表网格/抽屉）
  css/app.css       设计令牌 + 九看板独立主题 + 轻玻璃拟态
  js/core.js        状态/路由/筛选/chip/KPI countUp/记录抽屉
  js/charts.js      ECharts 封装（主题色实时读 CSS 变量，点击联动筛选）
  js/boards.js      九看板渲染器（§6.1–6.9）
  js/live.js        SSE 客户端 / 滚动面板 / 跑马灯 / 录入表单 / 模拟流开关（M3）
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

## 实时数据链路（M3）

- **录入**：顶栏「录入数据」→ 分组表单抽屉（任务结构/成本工时/质量审核/效果），
  版本号自动拼接、驳回原因联动必填；提交 `POST /api/records`（source=manual）。
- **API 写入**：`POST /api/records` 支持单条 / 数组 / `{records:[...]}`（≤500 条/次），
  逐行校验（硬约束 + 软约束），失败行返回错误明细不阻塞整批；
  缺省 record_id 自动续号（R24001…），version_id 按 剧目-语种-集数 拼接，周期自动复算。
- **模拟流**：右侧面板「▶ 模拟流」或 `POST /api/simulator/start {interval_sec:3, lang?, drama?}`；
  按语种基线分布生成效果增量/新集数记录（source=simulator），顶栏显示「模拟流运行中」徽标。
- **SSE**：`GET /api/stream`（hello / record_appended / sync_status / heartbeat），
  单调 seq + 最近 500 条环形缓冲，重连携带 `Last-Event-ID` 头或 `last_id` 参数补发缺口；
  前端断线指数退避重连（1/2/5/10s）+ 每 10s 降级轮询同步状态。
- **实时展示**：新记录 ≤2s 进入右侧滚动面板（上限 50 条、顶部滑入、筛选外淡显标注）
  与底部跑马灯（最近 20 条、约 60px/s、hover 暂停）；命中当前筛选时 2s 防抖刷新
  KPI（countUp 从旧值续滚）与图表。
- **验收**：`uv run python scripts/verify_m3.py`（19 项，含 SSE 推送时延/缺口补发/模拟器，
  结束自动清理测试数据）；`node scripts/smoke_frontend.js`（含实时面板/跑马灯路径）。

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
- [x] M3 写入 API + SSE + 滚动面板/跑马灯 + 录入表单/模拟器（U2/U3）
- [ ] M4 九语言 i18n + RTL
- [ ] M5 预警引擎 R1–R7 + 验收 A01–A10 / U1–U6