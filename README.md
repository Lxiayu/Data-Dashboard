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
  alerts.py         规则引擎 R1–R7 + 五段式简报 + 处置状态机（M5）
  app.py            API 入口（dashboard / records / alerts / config / stream / simulator）+ 静态托管
scripts/            检查与验收脚本
  verify_m1.py      M1 验收（A01–A04，11 项）
  verify_m3.py      M3 验收（U2/U3：写入/SSE/模拟器/修改/删除，32 项，自动清理测试数据）
  verify_m4.js      M4 验收（U4：9 语言覆盖率/无残留中文/RTL/Intl，40 项）
  verify_m5.py      M5 验收（A07–A10：R1–R7 触发/门控/简报/处置/留痕，31 项，自动清理并恢复快照）
  verify_import.py  导入通道验收（G1：三模式/校验/契约/模板，13 项，自动清理恢复基线）
  verify_packaged.py 打包净目录验收（导入 replace/去重 + B+C 修改删除 + 前端资源，12 项）
  verify_security.py 安全加固验收（回环守卫 Host/Origin + 启动自检/资源准入，23 项）
  collect_forensics.ps1 客户机只读一键取证（事件/磁盘/杀软/补丁/启动项/运行痕迹→zip；支持工具，不入发行包）
  collect_forensics.bat 取证脚本双击包装（建议右键以管理员身份运行）
  取证判定矩阵.md    取证结果→六条归因线判定矩阵 + 事件ID/蓝屏码速查 + 时间线交叉验证（支持文档）
  smoke_frontend.js 前端无头冒烟（九看板渲染 + 筛选联动 + 实时面板/跑马灯）
   verify_flags.js   语种国旗显示层验收（ECharts SSR：8 旗入轴标签/图例、类目不污染，6 项）

  extract_i18n_keys.js 提取代码中使用的 i18n 键（字典维护辅助）
data/               运行数据（SQLite 库、导入报告；git 忽略，可重新生成）
frontend/           原生 HTML/CSS/JS 单页应用（无构建步骤）
  index.html        SPA 壳（顶栏/左导航/筛选栏/图表网格/抽屉）
  css/app.css       设计令牌 + 九看板独立主题 + 轻玻璃拟态
  js/i18n.js        九语言引擎（tr/te/剧目别名、?lang= 覆盖、localStorage、RTL）（M4）
   js/flags.js       语种国旗（内嵌 SVG data URI + ECharts rich；纯显示层，不污染类目/筛选契约）

  js/core.js        状态/路由/筛选/chip/KPI countUp/记录抽屉/预警简报抽屉（M5）
  js/charts.js      ECharts 封装（主题色实时读 CSS 变量，点击联动筛选，RTL 镜像）
  js/boards.js      九看板渲染器（§6.1–6.9）
  js/live.js        SSE 客户端 / 滚动面板 / 跑马灯 / 录入表单 / 模拟流开关（M3）
  i18n/*.json       9 语言字典（zh-CN/en/fr/es/pt/ar/th/vi/id，各 631 键）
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
- **Excel 批量导入**：顶栏「导入 Excel」→ 抽屉选 .xlsx 与模式
  （追加=保留现有数据、重复记录ID拒收；全量重导=清空事实表，带不可撤销警告）；
  `POST /api/import/excel?mode=append|replace|init`（body 为 xlsx 原始字节，或 `path=` 服务器路径），
  校验层与 CLI 导入器一致（硬约束拒行、软约束仅统计，保留注入异常）；
  返回 batch_id / 行数统计 / 硬错误汇总，导入后自动全量重评估预警并广播 sync_status；
  CLI 等价：`python -m backend.importer --append | --force`。
  过渡通道 `scripts/import_records.py`：xlsx/CSV 分块 ≤500 行经 `/api/records` 写入
  （注意该路径执行软约束，业务异常行会被拒收；全保真历史导入请用上面的导入通道）。
  抽屉内置「格式要求」折叠块（契约来自 `GET /api/import/schema`，单一事实来源）与
  「下载模板」按钮（`GET /api/import/template`：39 中文表头 + 1 行干净示例）。
  验收：`uv run python scripts/verify_import.py`（13 项，结束自动清理恢复基线）。
- **模拟流**：右侧面板「▶ 模拟流」或 `POST /api/simulator/start {interval_sec:3, lang?, drama?}`；
  按语种基线分布生成效果增量/新集数记录（source=simulator），顶栏显示「模拟流运行中」徽标。
- **SSE**：`GET /api/stream`（hello / record_appended / sync_status / heartbeat），
  单调 seq + 最近 500 条环形缓冲，重连携带 `Last-Event-ID` 头或 `last_id` 参数补发缺口；
  前端断线指数退避重连（1/2/5/10s）+ 每 10s 降级轮询同步状态。
- **实时展示**：新记录 ≤2s 进入右侧滚动面板（上限 50 条、顶部滑入、筛选外淡显标注）
  与底部跑马灯（最近 20 条、约 60px/s、hover 暂停）；命中当前筛选时 2s 防抖刷新
  KPI（countUp 从旧值续滚）与图表。
- **记录纠错（B+C）**：`PUT /api/records/{id}` 仅允许改生产/状态字段（约 30 个），
  效果流水（观看/完播/付费/收入/评论，日增量跨日求和）与主键不可变，违反返回 400；
  校验与写入同口径（硬约束 + 软约束），身份字段变更自动同步版本号/周期等派生字段；
  `DELETE /api/records/{id}` 硬删除并留痕。两者均写 sync_log、提交后广播
  `record_updated` / `record_deleted` SSE、触发受影响语种预警增量评估（删除可自动解除预警）；
  快照与缓存指纹由触发器随写维护。前端记录详情抽屉提供「编辑/删除」入口（删除需确认）。
- **验收**：`uv run python scripts/verify_m3.py`（32 项，含 SSE 推送时延/缺口补发/模拟器/修改删除，
  结束自动清理测试数据）；`node scripts/smoke_frontend.js`（含实时面板/跑马灯路径）。

## 多语言界面（M4）

- **9 种界面语言**：简体中文 / English / Français / Español / Português / العربية（RTL）/
  ไทย / Tiếng Việt / Bahasa Indonesia。顶栏 🌐 下拉以原生语言名显示；
  选择持久化到 localStorage，`?lang=ar` 参数可覆盖；切换即时生效不刷新页面。
- **字典**：`frontend/i18n/{code}.json` 各 631 键（nav/kpi/field/chart/series/enum/
  drama/form/live/soft/toast/rule/metric/brief/action…）；缺失键回退 en 字典并控制台告警。
  翻译函数命名 `tr()`（避免与图表主题局部变量 `t` 遮蔽），数据枚举经 `te()` 翻译。
- **数据值翻译**：API 返回的中文枚举（验收/审核/上线状态、驳回原因、题材、市场、
  异常类型、主题）走 `enum.*` 键；KPI 标签/提示按 `kpi.{board}.{key}` 取字典；
  剧目名中文界面保留原名，其他语言显示英文别名（`drama.D01…D10`）。
  表单选项/筛选器的 `value` 保持中文原值（API 契约不变），仅显示文本翻译。
- **本地化格式**：`Intl.NumberFormat(locale)` 千分位/小数位（阿拉伯语使用阿拉伯数字）；
  金额统一人民币口径，仅展示格式本地化（`Intl` CNY，不做汇率换算）；
  同步时间 `Intl.DateTimeFormat`；版本号/ID/日期保持 LTR（`bdi`/CSS 隔离）。
- **RTL（阿拉伯语）**：`html[dir=rtl]`，导航/实时面板/抽屉随 flex 逻辑属性自动镜像；
  ECharts 条形图 yAxis 右置 + xAxis 反向 + 标签左置，环图 legend 换侧，
  甘特/热力 y 轴右置（时间轴保持 LTR）；跑马灯滚动反向。
- **界面语言 ≠ 数据语种**：两者独立存储互不联动（§9.6）——界面选阿拉伯语仍可筛选英语版本数据。
- **验收**：`node scripts/verify_m4.js`（40 项：9 字典键集一致且覆盖代码全部用键、
  9 语言 × 9 看板 + 抽屉/录入表单/实时区渲染无残留中文与键名、ar RTL 断言、Intl 格式）。

## 智能预警与处置闭环（M5）

- **规则引擎 R1–R7**（`backend/alerts.py`，BRD 表 12）：审核合规（连续 2 日通过率<90% 且日提交≥20）、
  质量环比（一次通过率降≥10pp 且两窗样本≥30）、周期失控（平均周期>10 天且积压>3 天产能）、
  成本超支（>预算×1.2 且返修≥2）、回收不足（两成熟窗 ROI<80% 且成本≥5 万）、
  口碑恶化（负向占比>25% 且评论≥200）、数据质量（延迟>2h 或状态缺失占比>1%）。
  先样本量/成熟度门控再判阈值；阈值全部存 `app_config`（21 项），`PUT /api/config` 变更留痕（`config_log`）并触发重评估。
- **评估时机**：写入后后台增量评估（受影响语种，200ms 合并窗，不阻塞写入链路）
  + 启动全量 + 每日 00:05 全量复核 + `POST /api/alerts/evaluate` 手动；
  同根因（rule|lang|drama|version|metric）合并更新 `last_seen`，条件消失自动 `resolved`；
  结果 SSE 广播 `alert_new / alert_updated`（导航角标 + 高危 toast）。
- **五段式简报**：`GET /api/alerts/{id}` → 异常现状/初步归因/影响评估/行动建议/跟踪回填，
  文本由 `brief.*` 模板键+参数生成（9 语言）；证据区数字可下钻（一键应用筛选到明细浏览器），
  驳回记录 ID 直达记录抽屉。
- **处置闭环**：接受/驳回/转交/关闭必填理由 → `alert_action` 留痕；
  状态机 open→accepted→in_progress→closed（驳回→rejected），非法流转 409；
  已闭环预警条件再触发时重新打开，处置历史保留。
- **R7 冻结**：数据级预警未解除时所有看板返回 `advice_frozen=true`，全局显示质量横幅（BRD 数据质量优先）。
- **近似口径**（数据源限制，简报中注明）：R3 审校产能用配置默认 8 版/日（审校日历未接入）；
  R4 预算以语种平均单集成本为代理；R6 负向=情感分<0.4 记录的评论占比。
- **验收**：`uv run python scripts/verify_m5.py`（31 项：构造样例触发 R1–R7 + 样本量/连续窗口反例、
  SSE 推送、简报结构与 9 语言键覆盖、处置状态机、阈值/处置留痕、自动解除；结束恢复数据与预警快照）。

## 性能与缓存

- **版本快照物化**：`v_version` 底层改为 `version_latest` 表（`fact_record` 的
  INSERT/DELETE/UPDATE 触发器按原窗口口径随写维护，启动时全量重建），
  消除"每条查询重算 24k 行窗口函数"的开销；`metrics.py` 全部 SQL 与口径不变。
  实测首页聚合 851ms → ~90ms（冷）/ ~30ms（缓存，含客户端开销）。
- **服务端响应缓存**：`/api/dashboard/{module}` 按 模块+规范化筛选+数据指纹
  缓存于 LRU（128 条）；指纹为 `data_version` 写计数器（六张业务表的
  INSERT/UPDATE/DELETE 触发器 +1，O(1) 读取），任何内容变化精确失效——
  聚合指纹（count/sum）会漏掉状态型 UPDATE、成本跨语种互偿、处置流转、sync_log 写入。
- **前端启动并行**：字典 / `/api/meta` / `/api/sync/status` 由串行瀑布改 `Promise.all`。
- **切换不白屏**：旧画面保留到新数据到达（等待期图表网格淡显 `.chart-grid.loading`）；
  看板级客户端缓存 stale-while-revalidate：切回立即渲染上次响应，后台拉新、变化才重绘；
  语言切换强制重绘（`loadBoard(true)`）。
- **正确性验收**：`uv run python scripts/verify_perf.py`（64 项：快照 vs 原始窗口口径
  逐行 multiset、九看板缓存响应 vs 内存真值库深比对、触发器变异矩阵、指纹盲区、
  串键/LRU/并发、处置全链路失效；TP 前缀测试行 finally 自动清理）；
  `node scripts/verify_cache_client.js`（13 项：SWR 先旧后新必收敛真值、过期响应丢弃、
  筛选串键、语言强制重绘；fetch 桩模拟服务端变化，不写库）。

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
- [x] M4 九语言 i18n + RTL + Intl 本地化格式（U4）
- [x] M5 预警引擎 R1–R7 + 简报 + 处置闭环（A07–A10）；整体回归 A01–A10 全绿
      （M1 11/11 · M3 32/32 · M4 40/40 · M5 31/31 · 前端冒烟通过）
## Windows 打包与部署（目标机无 Python / 无 Node）

产物为 **PyInstaller onedir** 便携目录：解释器与全部依赖冻结在内，目标机零安装。

### 构建（构建机需 uv + Python 3.14）

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_win.ps1
# 产物：dist/LocalizationDashboard/  与  dist/LocalizationDashboard-win-x64.zip（约 20MB）
```

规格见 `packaging/dashboard.spec`：datas 携带 `frontend/` 与种子 `data/localization.db`；
`hiddenimports=collect_submodules("uvicorn")` 防漏协议模块；onedir（非 onefile）保证启动速度与可写数据目录。
`backend.app` 直接引用 `importer`，PyInstaller 据此自动收集 openpyxl——打包版 Excel 导入开箱可用；
openpyxl 为惰性加载（仅导入/模板时加载），启动常驻内存更低。

### 目标机使用

1. **解压前右键 zip → 属性 → 勾选「解除锁定」再解压**（去掉互联网标记，避免大部分 SmartScreen 提示）；
2. 解压到普通用户可写目录（如 `D:\工具\`、桌面/下载；路径含中文/空格均可），
   **勿放 Program Files / Windows 等受保护位置**，无需也不要用管理员权限运行；
   程序所在盘与系统盘（C 盘）都保持数 GB 空闲（任一所在盘剩余 <200MB 时程序拒绝启动并提示，<1GB 警告）；
   机器内存建议 ≥4GB（可用内存 <500MB 拒启，<1GB 不自动开浏览器，控制台提示手动访问）；
3. 双击 `LocalizationDashboard.exe`：首跑自动在 exe 旁生成 `data/localization.db`（24,000 行基线）与 `logs/`，
   并自动打开浏览器 http://127.0.0.1:8000/ （内存紧张时不自动开，按控制台提示手动访问）；
4. 关闭控制台窗口即停止服务；再次双击为单实例（只开浏览器，不重复起服务）；
5. 8000 被占用时自动顺延 8001~8010 并打开实际地址；
6. 数据迁移/备份 = 拷贝 exe 旁 `data/` 目录；整目录拷贝即整体迁移；**重装系统前务必备份 `data/`**。
7. 批量更新数据：顶栏「导入 Excel」上传工作簿（追加 / 全量重导），抽屉内可展开「格式要求」、
   下载导入模板照填，目标机无需 Python 环境。

zip 内附 `使用说明.txt`（上述步骤 + 杀软误报还原/排除指引）。
未签名 exe 首次运行可能触发 SmartScreen：「更多信息 → 仍要运行」。

**安全加固与资源自律**：服务仅绑 127.0.0.1 且带 Host/Origin 回环守卫（DNS rebinding 与恶意网页
跨站调用一律 403，局域网/公网不可达）；启动自检数据目录可写、exe 盘与系统盘空间、可用内存/提交余量，
不足则中文提示拒启；openpyxl 惰性加载、日志 2MB×3 滚动封顶，不做压垮低配机器的"最后一根稻草"；
无自启动/注册表操作、不执行外来代码、不要管理员权限。验收：`uv run python scripts/verify_security.py`（23 项）。
路径解析见 `backend/paths.py`（冻结感知：BASE_DIR=exe 旁可写，BUNDLE_DIR=_internal 只读）；
入口 `run_app.py` 开发模式亦可用：`uv run python run_app.py`。

### 启动性能（实测）

- 进程启动 → `/api/health` 就绪：**约 1.1s**（热启动，见日志 `[startup] 服务就绪`）；
  新副本冷启动约 2.6s（含首跑种子库复制）。优化前同环境实测约 12~14s。
- 关键优化：
  1. 单实例探测只探"有监听"的端口，且探活绕过系统代理——此前 urllib 默认走代理，
     11 个空端口各等满 1s 超时，凭空给启动加约 11s（本次提速的主因）；
  2. 启动全量预警评估后台化（`_FIRST_EVAL` 事件），不阻塞端口就绪；
     预警族端点等待首评完成（≤10s）后返回，口径不变；
  3. 浏览器改为就绪轮询（0.2s 间隔、上限 30s）后打开，替代固定 1.2s 延时的错误页观感；
  4. spec `optimize=2`（去 docstring 字节码）+ 扩充 excludes，冻结体积更小。
- 启动分段计时（imports / 数据目录就绪 / 服务就绪）打印到控制台并落 `logs/server.log`，
  可在目标机复核；首跑 Defender/SmartScreen 扫描 `_internal/` 可能另加数秒一次性开销。