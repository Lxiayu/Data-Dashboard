/* ============================================================
   boards.js — 九大看板渲染器（设计文档 §6.1–6.9）
   每页 = KPI 卡（core.renderKpis）→ 诊断图表区 → 明细表区；
   图表点击 → 全局筛选 chip；表格行 → 记录抽屉下钻。
   ============================================================ */
"use strict";

const Boards = (() => {
  const grid = () => $("#charts");
  const tables = () => $("#tables");
  function card(id, title, note = "", cls = "", wide = false) {
    return `<div class="chart-card ${wide ? "wide" : ""}">
      <div class="chart-title">${esc(title)}${note ? `<small>${esc(note)}</small>` : ""}</div>
      <div class="chart-box ${cls}" id="${id}"></div></div>`;
  }
  const el = id => document.getElementById(id);
  const langClick = p => { if (p.name) toggleFilter("lang", p.name); };
  const supClick = rows => p => { const r = rows[p.dataIndex]; if (r) toggleFilter("supplier", r.id); };
  const dramaClick = rows => p => { const r = rows[p.dataIndex]; if (r) toggleFilter("drama", r.drama_id); };
  const pctFmt = v => v == null ? "—" : (v * 100).toFixed(1) + "%";

  /* ---------------- 1 首页 ---------------- */
  function home(d) {
    const c = d.charts;
    grid().innerHTML =
      card("c-funnel", "生产流程漏斗", "窗口内计划上线版本 · 相邻环节转化") +
      card("c-daily", "每日上线产出与周期", "柱=完成上线版本 · 线=平均周期(天)") +
      card("c-langroi", "语种 30日 ROI", "点击条形 → 效果分析页下钻", "", false) +
      card("c-drama", "剧目翻译/配音进度", "点击条形追加剧目筛选");
    tables().innerHTML = "";
    Charts.funnel(el("c-funnel"), c.funnel);
    Charts.combo(el("c-daily"), c.daily_output, "d", "n", "cyc", "上线版本", "周期(天)");
    const roiRows = [...c.lang_roi].sort((a, b) => (a.roi ?? -1) - (b.roi ?? -1));
    Charts.hbar(el("c-langroi"), roiRows, {
      catKey: "lang", valKey: "roi", pct: true, name: "ROI",
      markLines: [{ value: 1.0, label: "观察线100%", color: Charts.theme().warn },
                  { value: 0.8, label: "红线80%", color: Charts.theme().bad }],
      colorBy: (v, t) => v < 0.8 ? t.bad : v < 1.0 ? t.warn : Charts.grad(t, true),
      onClick: p => { state.filters.lang = [p.name]; setBoard("effect"); },
    });
    Charts.progressDual(el("c-drama"), c.drama_progress, dramaClick(c.drama_progress));
  }

  /* ---------------- 2 翻译管理 ---------------- */
  function trans(d) {
    const c = d.charts, t = Charts.theme();
    grid().innerHTML =
      card("c-lang", "各语种翻译验收结果", "一次通过/返修后通过/未完成") +
      card("c-scatter", "译员象限：千字成本 × 一次通过率", "气泡=字数 · 右上=贵且差需关注", "tall") +
      card("c-rework", "返修轮次分布", "4 = 4轮及以上") +
      card("c-sup", "供应商一次通过率", "点击条形追加供应商筛选");
    const langs = c.by_lang.map(r => r.lang);
    Charts.stacked(el("c-lang"), langs, [
      { name: "一次通过", data: c.by_lang.map(r => r.fp), color: t.ok },
      { name: "返修后通过", data: c.by_lang.map(r => r.rw), color: t.warn },
      { name: "未完成", data: c.by_lang.map(r => r.un), color: t.na },
    ], langClick);
    const pts = c.translator_scatter.filter(x => x.cost_1k != null && x.fp_rate != null)
      .map(x => ({ name: x.id, x: x.cost_1k, y: x.fp_rate, size: x.words, n: x.n }));
    const avgX = pts.length ? pts.reduce((s, p) => s + p.x, 0) / pts.length : null;
    Charts.scatter(el("c-scatter"), pts, { xName: "千字成本(元)", yName: "一次通过率",
      qx: avgX, qxLabel: "均值", qy: 0.9, qyLabel: "90%" });
    Charts.hist(el("c-rework"), c.rework_hist.map(r => ({ ...r, rounds: r.rounds >= 4 ? "4+" : String(r.rounds) })),
      "rounds", "n", { xName: "返修轮次" });
    const sup = [...c.supplier].sort((a, b) => (a.fp_rate ?? 0) - (b.fp_rate ?? 0));
    Charts.hbar(el("c-sup"), sup, { catKey: "id", valKey: "fp_rate", pct: true, name: "一次通过率", onClick: supClick(sup) });
    const cols = [
      { key: "version_id", label: "版本号" }, { key: "drama_name", label: "剧目" },
      { key: "lang_code", label: "语种" }, { key: "translator_id", label: "译员" },
      { key: "trans_words", label: "字数", num: true }, { key: "trans_result", label: "验收", pill: true },
      { key: "rework_rounds", label: "返修轮次", num: true }, { key: "supplier_id", label: "供应商" },
      { key: "episode_cost", label: "单集成本", num: true },
    ];
    tables().innerHTML = tableCard("翻译验收明细（返修优先 TOP100）", "点击行 → 记录抽屉", dataTable(cols, d.table));
    bindTableRows(tables(), d.table, r => openVersion(r.version_id));
  }
  /* ---------------- 3 配音制作 ---------------- */
  function dub(d) {
    const c = d.charts, t = Charts.theme();
    grid().innerHTML =
      card("c-prog", "各剧目配音进度", "完成 ÷ 计划版本") +
      card("c-dubber", "配音演员一次通过率 TOP15", "按一次通过率降序") +
      card("c-heat", "语种 × 配音结果矩阵", "颜色深浅=版本数") +
      `<div class="chart-card"><div class="chart-title">重录成本估算<small>${esc(c.rework_estimate.tip)}</small></div>
        <div style="padding:22px 8px">
          <div class="kpi-value">¥${fmtNum(c.rework_estimate.estimate, 0)}</div>
          <div class="kpi-fraction">返工 ${fmtNum(c.rework_estimate.rework_episodes)} 集 × 平均单集成本 ¥${fmtNum(c.rework_estimate.avg_episode_cost, 0)}</div>
        </div></div>`;
    tables().innerHTML = "";
    const prog = c.drama_progress.map(r => ({ ...r, rate: r.total ? r.done / r.total : null }));
    Charts.hbar(el("c-prog"), prog, { catKey: "drama_name", valKey: "rate", pct: true, name: "配音完成率",
      onClick: dramaClick(c.drama_progress) });
    Charts.hbar(el("c-dubber"), c.dubber_rank, { catKey: "name", valKey: "fp_rate", pct: true, name: "一次通过率" });
    // 语种×结果矩阵（热力）
    const langs = [...new Set(c.lang_heat.map(x => x.lang))].sort();
    const resList = ["一次通过", "返修后通过", "未完成", "未开始"];
    const maxN = Math.max(1, ...c.lang_heat.map(x => x.n));
    Charts.mk(el("c-heat"), {
      textStyle: { color: t.sub }, grid: { left: 8, right: 20, top: 10, bottom: 46, containLabel: true },
      tooltip: { backgroundColor: "#fff", borderColor: t.line, textStyle: { color: t.ink, fontSize: 12 },
        formatter: p => `${langs[p.value[1]]} · ${resList[p.value[0]]}<br>版本数：${fmtNum(p.value[2])}` },
      xAxis: { type: "category", data: resList, axisLine: { lineStyle: { color: t.line } }, axisTick: { show: false },
        axisLabel: { color: t.sub, fontSize: 11 }, splitLine: { show: false } },
      yAxis: { type: "category", data: langs, axisLine: { lineStyle: { color: t.line } }, axisTick: { show: false },
        axisLabel: { color: t.sub, fontSize: 11 }, splitLine: { show: false } },
      visualMap: { min: 0, max: maxN, calculable: true, orient: "horizontal", left: "center", bottom: 0,
        itemHeight: 80, textStyle: { color: t.sub, fontSize: 10 },
        inRange: { color: ["#FFFFFF", t.brand2, t.brand] } },
      series: [{ type: "heatmap", data: c.lang_heat.map(x => [resList.indexOf(x.res), langs.indexOf(x.lang), x.n]),
        itemStyle: { borderColor: "#fff", borderWidth: 1, borderRadius: 3 },
        label: { show: true, color: t.ink, fontSize: 10 } }],
    }, p => toggleFilter("lang", langs[p.value[1]]));
  }

  /* ---------------- 4 版本管理 ---------------- */
  function version(d) {
    const c = d.charts, t = Charts.theme();
    grid().innerHTML =
      card("c-gantt", "版本排期甘特（延期 TOP40）", "蓝=入库→计划 · 红=延期段 · 深蓝刻度=按期/提前", "gantt", true) +
      card("c-cover", "多语种覆盖率", "已上线语种 ÷ 8 目标语种") +
      card("c-delay", "延期天数分布", "仅延期版本") +
      card("c-cycle", "周期构成（近似拆分）", "作业=工时/8h · 等待=周期−作业", "", true);
    const cover = [{ name: "已上线语种", value: c.lang_coverage }, { name: "未覆盖", value: Math.max(0, 8 - c.lang_coverage) }];
    Charts.donut(el("c-cover"), cover, { nameKey: "name", valKey: "value", valLabel: "语种数",
      colors: { "已上线语种": t.brand, "未覆盖": t.na } });
    Charts.hist(el("c-delay"), c.delay_hist, "d", "n", { xName: "延期天数", redAbove: 7 });
    const langs = c.cycle_split.map(r => r.lang);
    Charts.stacked(el("c-cycle"), langs, [
      { name: "作业(近似)", data: c.cycle_split.map(r => +(r.work_days ?? 0).toFixed(2)), color: t.brand },
      { name: "等待(近似)", data: c.cycle_split.map(r => +r.wait_days.toFixed(2)), color: t.na },
    ], langClick, true);
    const cols = [
      { key: "version_id", label: "版本号" }, { key: "drama_name", label: "剧目" },
      { key: "lang_code", label: "语种" }, { key: "planned_launch_date", label: "计划上线" },
      { key: "actual_launch_date", label: "实际上线" }, { key: "delay_days", label: "延期(天)", num: true },
      { key: "supplier_id", label: "供应商" }, { key: "launch_status", label: "状态", pill: true },
    ];
    tables().innerHTML = tableCard("延期 TOP 版本", "点击行 → 记录抽屉", dataTable(cols, d.table));
    bindTableRows(tables(), d.table, r => openVersion(r.version_id));
    // 甘特放入可滚动容器
    const g = el("c-gantt");
    const wrap = document.createElement("div");
    wrap.className = "chart-scroll";
    g.parentNode.insertBefore(wrap, g);
    wrap.appendChild(g);
    Charts.gantt(g, c.gantt, p => { if (p.data && p.data.row) openVersion(p.data.row.version_id); });
  }
  /* ---------------- 5 内容审核 ---------------- */
  function review(d) {
    const c = d.charts, t = Charts.theme();
    grid().innerHTML =
      card("c-pareto", "驳回原因帕累托", "抓前三类 · 线=累计占比") +
      card("c-langreason", "语种 × 驳回原因", "阿拉伯语文化适配预期最高", "tall") +
      card("c-hours", "审核时效趋势", "柱=提交量 · 线=平均审核耗时(h)", "", true);
    Charts.pareto(el("c-pareto"), c.pareto);
    const langs = [...new Set(c.lang_reason.map(x => x.lang))].sort();
    const reasons = [...new Set(c.lang_reason.map(x => x.reason))];
    const palette = [t.brand, t.brand2, t.warn, t.bad, t.na];
    Charts.stacked(el("c-langreason"), langs, reasons.map((rs, i) => ({
      name: rs, color: palette[i % palette.length],
      data: langs.map(l => (c.lang_reason.find(x => x.lang === l && x.reason === rs) || { n: 0 }).n),
    })), langClick, true);
    Charts.combo(el("c-hours"), c.hours_trend, "d", "n", "h", "提交量", "时效(h)");
    const cols = [
      { key: "genre", label: "题材" }, { key: "submitted", label: "提交审核", num: true },
      { key: "rejected", label: "驳回", num: true },
      { key: "reject_rate", label: "驳回率", num: true, fmt: pctFmt },
    ];
    tables().innerHTML = tableCard("高风险题材清单", "驳回率=驳回÷提交", dataTable(cols, d.charts.genre_risk));
  }

  /* ---------------- 6 上线发布 ---------------- */
  function launch(d) {
    const c = d.charts, t = Charts.theme();
    grid().innerHTML =
      card("c-daily", "每日计划 vs 实际上线", "阴影=计划与实际缺口", "", true) +
      card("c-delay", "上线延迟分布", "仅延期版本 · >7天标红");
    Charts.mk(el("c-daily"), {
      textStyle: { color: t.sub }, grid: { left: 8, right: 20, top: 36, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: { color: t.sub, fontSize: 11 } },
      tooltip: { trigger: "axis", backgroundColor: "#fff", borderColor: t.line, textStyle: { color: t.ink, fontSize: 12 } },
      xAxis: { type: "category", data: c.daily.map(r => r.d), axisLine: { lineStyle: { color: t.line } },
        axisTick: { show: false }, axisLabel: { color: t.sub, fontSize: 10, formatter: v => v.slice(5) } },
      yAxis: { type: "value", axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { color: t.sub, fontSize: 11 }, splitLine: { lineStyle: { color: t.line, type: "dashed", opacity: .6 } } },
      series: [
        { name: "计划上线", type: "line", smooth: true, data: c.daily.map(r => r.planned),
          lineStyle: { color: t.brand, width: 2 }, itemStyle: { color: t.brand }, symbolSize: 4,
          areaStyle: { color: t.brand, opacity: .07 } },
        { name: "实际上线", type: "line", smooth: true, data: c.daily.map(r => r.actual),
          lineStyle: { color: t.brand2, width: 2 }, itemStyle: { color: t.brand2 }, symbolSize: 4,
          areaStyle: { color: t.brand2, opacity: .10 } },
      ],
    });
    Charts.hist(el("c-delay"), c.delay_hist, "d", "n", { xName: "延迟天数", redAbove: 7 });
    const cols = [
      { key: "version_id", label: "版本号" }, { key: "drama_name", label: "剧目" },
      { key: "lang_code", label: "语种" }, { key: "market", label: "市场" },
      { key: "planned_launch_date", label: "计划" }, { key: "actual_launch_date", label: "实际" },
      { key: "launch_status", label: "状态灯", pill: true }, { key: "delay_days", label: "延迟(天)", num: true },
    ];
    tables().innerHTML = tableCard("重点版本发布看板（最近100条）", "点击行 → 记录抽屉", dataTable(cols, d.table));
    bindTableRows(tables(), d.table, r => openVersion(r.version_id));
  }
  /* ---------------- 7 效果分析 ---------------- */
  function effect(d) {
    const c = d.charts, t = Charts.theme();
    grid().innerHTML =
      card("c-roicost", "语种 ROI × 单集成本", "便宜≠高效 · 点击条形联动语种筛选", "tall") +
      card("c-share", "语种收入贡献（30日）", "点击扇区联动语种筛选", "tall") +
      card("c-sent", "评论情感走势", "负向率≈1−情感均值（近似）· 25%警戒线") +
      card("c-topics", "评论主题占比", c.topics_note);
    Charts.dualHbar(el("c-roicost"), c.lang_roi_cost, langClick);
    Charts.donut(el("c-share"), c.revenue_share, { nameKey: "lang", valKey: "rev", valLabel: "30日收入(元)",
      colors: LANG_COLORS, onClick: langClick });
    Charts.mk(el("c-sent"), {
      textStyle: { color: t.sub }, grid: { left: 8, right: 20, top: 36, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: { color: t.sub, fontSize: 11 } },
      tooltip: { trigger: "axis", backgroundColor: "#fff", borderColor: t.line, textStyle: { color: t.ink, fontSize: 12 },
        valueFormatter: v => v == null ? "—" : (v * 100).toFixed(1) + "%" },
      xAxis: { type: "category", data: c.sentiment.map(r => r.d), axisLine: { lineStyle: { color: t.line } },
        axisTick: { show: false }, axisLabel: { color: t.sub, fontSize: 10, formatter: v => v.slice(5) } },
      yAxis: { type: "value", min: 0, max: 1, axisLabel: { color: t.sub, fontSize: 10, formatter: v => (v * 100).toFixed(0) + "%" },
        splitLine: { lineStyle: { color: t.line, type: "dashed", opacity: .6 } } },
      series: [
        { name: "情感均值", type: "line", smooth: true, data: c.sentiment.map(r => r.s),
          lineStyle: { color: t.brand, width: 2 }, itemStyle: { color: t.brand }, symbolSize: 4 },
        { name: "负向率(近似)", type: "line", smooth: true, data: c.sentiment.map(r => r.neg_proxy),
          lineStyle: { color: t.bad, width: 1.5, type: "dashed" }, itemStyle: { color: t.bad }, symbolSize: 3,
          markLine: { symbol: "none", data: [{ yAxis: 0.25, lineStyle: { color: t.warn, type: "dashed" },
            label: { formatter: "警戒25%", color: t.warn, fontSize: 10 } }] } },
      ],
    });
    Charts.hbar(el("c-topics"), c.topics, { catKey: "topic", valKey: "share", pct: true, name: "占比" });
    const cols = [
      { key: "version_id", label: "版本号" }, { key: "lang_code", label: "语种" },
      { key: "actual_launch_date", label: "上线日期" },
      { key: "revenue_30d", label: "窗口内收入(未满30日)", num: true },
      { key: "days_left", label: "距成熟(天)", num: true },
    ];
    tables().innerHTML = tableCard("未成熟版本（上线未满30日）",
      "灰值展示 · 禁止触发确定性止损建议（BRD 成熟度口径）", dataTable(cols, d.immature));
    bindTableRows(tables(), d.immature, r => openVersion(r.version_id));
  }

  /* ---------------- 8 资源管理 ---------------- */
  function res(d) {
    const c = d.charts, t = Charts.theme();
    grid().innerHTML =
      `<div class="chart-card wide"><div class="chart-title">资源利用率三分列<small>译员/配音/审校 · 审校数据源未接入</small></div>
        <div class="gauge-row"><div class="chart-box" id="g-trans"></div><div class="chart-box" id="g-dub"></div><div class="chart-box" id="g-rev"></div></div></div>` +
      card("c-heat", "人员 × 周工时利用率热力", "闲置蓝 / 爆仓红 · TOP24 人员", "tall", true) +
      card("c-quad", "供应商质量-准时四象限", "X=准时交付率 · Y=一次验收合格率 · 气泡=版本数", "tall") +
      card("c-cost", "外采 vs 内部成本（按语种）", "外采成本占比见 KPI") +
      card("c-supq", "供应商一次验收合格率", "点击条形追加供应商筛选");
    Charts.gauge(el("g-trans"), d.role_util.translator, "译员");
    Charts.gauge(el("g-dub"), d.role_util.dubber, "配音演员");
    Charts.gauge(el("g-rev"), d.role_util.reviewer, "审校(未接入)");
    Charts.heatmap(el("c-heat"), c.heatmap);
    const pts = c.supplier_scatter.filter(x => x.ontime_rate != null && x.quality_rate != null)
      .map(x => ({ name: x.id, x: x.ontime_rate, y: x.quality_rate, size: x.n, n: x.n }));
    Charts.scatter(el("c-quad"), pts, { xName: "准时交付率", yName: "一次验收合格率",
      qx: 0.95, qxLabel: "95%", qy: 0.9, qyLabel: "90%", onClick: p => toggleFilter("supplier", p.name) });
    const langs = c.cost_split.map(r => r.lang);
    Charts.stacked(el("c-cost"), langs, [
      { name: "外采", data: c.cost_split.map(r => Math.round(r.oc ?? 0)), color: t.brand },
      { name: "内部", data: c.cost_split.map(r => Math.round(r.internal ?? 0)), color: t.na },
    ], langClick);
    const sup = [...c.supplier_quality].sort((a, b) => (a.quality_rate ?? 0) - (b.quality_rate ?? 0));
    Charts.hbar(el("c-supq"), sup, { catKey: "id", valKey: "quality_rate", pct: true, name: "合格率", onClick: supClick(sup) });
    tables().innerHTML = "";
  }
  /* ---------------- 9 智能预警与数据质量中心 ---------------- */
  function alerts(d) {
    const c = d.charts, t = Charts.theme();
    const sevPills = (d.severity || []).map(s =>
      `<span class="status-pill ${s.severity === "high" ? "bad" : s.severity === "medium" ? "warn" : "na"}">${esc(s.severity)} × ${s.n}</span>`).join(" ")
      || `<span class="status-pill na">当前无未处置预警</span>`;
    grid().innerHTML =
      card("c-delay", "数据延迟分布（分钟）", ">120 分钟标红（R7 阈值）") +
      `<div class="chart-card"><div class="chart-title">预警等级分布<small>规则引擎 M5 启用后实时触发</small></div>
        <div style="padding:18px 8px;display:flex;gap:8px;flex-wrap:wrap">${sevPills}</div>
        <div class="chart-note">${esc(d.engine_note)}</div></div>` +
      card("c-anomaly", "注入异常标记统计", "数据集预埋异常 · 记录数", "", true);
    Charts.hist(el("c-delay"), c.delay_hist, "bucket", "n", { xName: "延迟区间", redValues: [">120"] });
    Charts.hbar(el("c-anomaly"), c.anomalies, { catKey: "anomaly_type", valKey: "records", name: "记录数" });
    const missingCols = [
      { key: "field", label: "字段（条件）" }, { key: "missing", label: "缺失数", num: true },
      { key: "rate", label: "缺失率", num: true, fmt: pctFmt },
    ];
    const anomalyCols = [
      { key: "anomaly_type", label: "异常类型" }, { key: "records", label: "记录数", num: true },
      { key: "versions", label: "涉及版本", num: true },
    ];
    const syncCols = [
      { key: "created_at", label: "时间" }, { key: "source", label: "来源" },
      { key: "ok", label: "结果", fmt: v => v ? `<span class="status-pill ok">成功</span>` : `<span class="status-pill bad">失败</span>` },
      { key: "rows", label: "行数", num: true }, { key: "delay_minutes", label: "延迟(分)", num: true },
      { key: "message", label: "说明" },
    ];
    const alertCols = [
      { key: "alert_id", label: "编号" }, { key: "rule_code", label: "规则" },
      { key: "severity", label: "等级" }, { key: "metric_name", label: "指标" },
      { key: "metric_value", label: "指标值", num: true, digits: 3 },
      { key: "threshold", label: "阈值", num: true, digits: 3 }, { key: "status", label: "状态" },
    ];
    tables().innerHTML =
      tableCard("字段缺失率", "条件缺失 ÷ 窗口内记录", dataTable(missingCols, c.missing)) +
      tableCard("注入异常明细", "anomaly_flag=是", dataTable(anomalyCols, c.anomalies)) +
      tableCard("同步日志（最近20条）", "", dataTable(syncCols, c.syncs)) +
      tableCard("预警台账", d.alerts.length ? "" : "暂无预警 · 接受/驳回/转交操作将在 M5 启用",
        d.alerts.length ? dataTable(alertCols, d.alerts) : `<div class="empty-hint">${esc(d.engine_note)}</div>`);
  }
  const RENDERERS = { home, trans, dub, version, review, launch, effect, res, alerts };
  return { render(board, data) { (RENDERERS[board] || home)(data); } };
})();