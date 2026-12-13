/* ============================================================
   charts.js — ECharts 5 封装：主题色实时读取 CSS 变量，
   随 body[data-board] 九套配色自动联动；点击回调 → 全局筛选。
   ============================================================ */
"use strict";

const Charts = (() => {
  const instances = [];
  /* RTL（阿拉伯语）：条形/类目轴镜像，时间轴保持 LTR（§9.4） */
  const rtl = () => typeof I18n !== "undefined" && I18n.rtl;
  function theme() {
    const cs = getComputedStyle(document.body);
    const get = n => cs.getPropertyValue(n).trim();
    return {
      brand: get("--brand"), brand2: get("--brand2"), ink: get("--ink"),
      sub: get("--sub"), line: get("--line"), na: get("--na"),
      ok: get("--ok"), warn: get("--warn"), bad: get("--bad"),
      soft: get("--brand-soft"),
    };
  }
  function base(t) {
    return {
      textStyle: { color: t.sub, fontFamily: '"Segoe UI","Noto Sans SC","Noto Sans Arabic","Noto Sans Thai",sans-serif' },
      grid: rtl() ? { left: 20, right: 8, top: 36, bottom: 8, containLabel: true }
                  : { left: 8, right: 20, top: 36, bottom: 8, containLabel: true },
      tooltip: {
        backgroundColor: "#fff", borderColor: t.line, borderWidth: 1,
        textStyle: { color: t.ink, fontSize: 12 },
        extraCssText: "box-shadow:0 8px 24px rgba(22,35,59,.12);border-radius:10px;",
      },
    };
  }
  function axis(t, extra = {}) {
    return Object.assign({
      axisLine: { lineStyle: { color: t.line } },
      axisTick: { show: false },
      axisLabel: { color: t.sub, fontSize: 11 },
      splitLine: { lineStyle: { color: t.line, type: "dashed", opacity: .6 } },
    }, extra);
  }
  function grad(t, horizontal = false) {
    return new echarts.graphic.LinearGradient(0, 0, horizontal ? 1 : 0, horizontal ? 0 : 1,
      [{ offset: 0, color: t.brand }, { offset: 1, color: t.brand2 }]);
  }
  function mk(el, option, onClick) {
    if (!el) return null;
    const old = echarts.getInstanceByDom(el);
    if (old) old.dispose();
    const chart = echarts.init(el);
    chart.setOption(option);
    if (onClick) chart.on("click", p => onClick(p));
    instances.push(chart);
    return chart;
  }
  function disposeAll() {
    while (instances.length) { const c = instances.pop(); if (!c.isDisposed()) c.dispose(); }
  }
  let rT = null;
  window.addEventListener("resize", () => {
    clearTimeout(rT);
    rT = setTimeout(() => instances.forEach(c => { if (!c.isDisposed()) c.resize(); }), 150);
  });
  const pct = v => v == null ? "—" : (v * 100).toFixed(1) + "%";
  const tipBox = (title, lines) =>
    `<b>${title}</b><br>` + lines.map(l => `${l[0]}: ${l[1]}`).join("<br>");
  /* 生产漏斗 */
  function funnel(el, values, onClick) {
    const t = theme(), names = [tr("funnel.s1"), tr("funnel.s2"), tr("funnel.s3"), tr("funnel.s4"), tr("funnel.s5")];
    const data = names.map((n, i) => ({
      name: n, value: values[i] ?? 0,
      itemStyle: { color: grad(t, true), opacity: 1 - i * 0.14 },
    }));
    return mk(el, Object.assign(base(t), {
      tooltip: Object.assign(base(t).tooltip, {
        formatter: p => tipBox(p.name, [[tr("tip.versions"), fmtNum(p.value)],
          [tr("tip.conv"), p.dataIndex ? pct(values[p.dataIndex] / (values[p.dataIndex - 1] || 1)) : "100%"]]),
      }),
      series: [{ type: "funnel", left: 20, right: 20, top: 10, bottom: 10,
        minSize: "18%", gap: 3, label: { show: true, position: "inside", color: "#fff",
          formatter: p => `${p.name} ${fmtNum(p.value)}` },
        itemStyle: { borderColor: "#fff", borderWidth: 1 }, data }],
    }), onClick);
  }
  /* 柱 + 线组合（日产出 + 周期） */
  function combo(el, rows, xKey, barKey, lineKey, barName, lineName, onClick) {
    const t = theme();
    return mk(el, Object.assign(base(t), {
      legend: { top: 0, textStyle: { color: t.sub, fontSize: 11 } },
      tooltip: Object.assign(base(t).tooltip, { trigger: "axis" }),
      xAxis: axis(t, { type: "category", data: rows.map(r => r[xKey]), splitLine: { show: false } }),
      yAxis: [axis(t, { type: "value", name: barName }),
              axis(t, { type: "value", name: lineName, splitLine: { show: false } })],
      series: [
        { name: barName, type: "bar", data: rows.map(r => r[barKey]), barMaxWidth: 22,
          itemStyle: { color: grad(t), borderRadius: [4, 4, 0, 0] } },
        { name: lineName, type: "line", yAxisIndex: 1, smooth: true,
          data: rows.map(r => r[lineKey] == null ? null : +r[lineKey].toFixed(2)),
          lineStyle: { color: t.brand2, width: 2 }, itemStyle: { color: t.brand2 }, symbolSize: 5 },
      ],
    }), onClick);
  }
  /* 横向条形（可带观察线/红线标记） */
  function hbar(el, rows, o) {
    const t = theme();
    const isPct = !!o.pct;
    const vals = rows.map(r => r[o.valKey] == null ? null : (isPct ? +(r[o.valKey] * 100).toFixed(2) : r[o.valKey]));
    const marks = (o.markLines || []).map(m => ({
      xAxis: isPct ? m.value * 100 : m.value,
      lineStyle: { color: m.color || t.bad, type: "dashed", width: 1.5 },
      label: { formatter: m.label, color: m.color || t.bad, fontSize: 10, position: "end" },
    }));
    const R = rtl();
    return mk(el, Object.assign(base(t), {
      tooltip: Object.assign(base(t).tooltip, {
        formatter: p => {
          const r = rows[p.dataIndex];
          const lines = [[o.name || tr("tip.value"), isPct ? pct(r[o.valKey]) : fmtNum(r[o.valKey], o.digits ?? 0)]];
          /* tipExtra：自定义证据行（提供时替代通用样本量行） */
          if (o.tipExtra) lines.push(...o.tipExtra(r));
          else lines.push([tr("tip.n"), fmtNum(r.n ?? r.total ?? 0)]);
          return tipBox(Flags.tip(te(r[o.catKey])), lines);
        },
      }),
      xAxis: axis(t, { type: "value", inverse: R, axisLabel: { color: t.sub, fontSize: 11, formatter: isPct ? "{value}%" : "{value}" } }),
      yAxis: axis(t, { type: "category", position: R ? "right" : "left", data: rows.map(r => te(r[o.catKey])), splitLine: { show: false },
        axisLabel: { color: t.sub, fontSize: 11, formatter: Flags.fmt, rich: Flags.rich } }),
      series: [{ type: "bar", data: vals, barMaxWidth: 18,
        itemStyle: { color: p => {
          const v = rows[p.dataIndex][o.valKey];
          if (o.colorBy && v != null) return o.colorBy(v, t);
          return grad(t, true);
        }, borderRadius: R ? [4, 0, 0, 4] : [0, 4, 4, 0] },
        label: { show: true, position: R ? "left" : "right", color: t.sub, fontSize: 10,
          formatter: p => p.value == null ? "—" : (isPct ? p.value.toFixed(1) + "%" : fmtNum(p.value, o.digits ?? 0)) },
        markLine: marks.length ? { symbol: "none", data: marks } : undefined }],
    }), o.onClick);
  }
  /* 堆叠柱 */
  function stacked(el, cats, series, onClick, horizontal = false) {
    const t = theme();
    const R = rtl() && horizontal;
    const catAxis = axis(t, { type: "category", data: cats, splitLine: { show: false },
      position: R ? "right" : undefined,
      axisLabel: { color: t.sub, fontSize: 11, formatter: Flags.fmt, rich: Flags.rich } });
    const valAxis = axis(t, { type: "value", inverse: R || undefined });
    return mk(el, Object.assign(base(t), {
      legend: { top: 0, textStyle: { color: t.sub, fontSize: 11 } },
      tooltip: Object.assign(base(t).tooltip, { trigger: "axis", axisPointer: { type: "shadow" } }),
      xAxis: horizontal ? valAxis : catAxis,
      yAxis: horizontal ? catAxis : valAxis,
      series: series.map(s => ({ name: s.name, type: "bar", stack: "total", data: s.data,
        barMaxWidth: 26, itemStyle: { color: s.color }, emphasis: { focus: "series" } })),
    }), onClick);
  }
  /* 散点（象限分析）：轴自动缩放至数据范围（含均值十字线，非强制零起点），
     率值轴 clamp [0,1]；气泡面积∝size、白描边分离重叠、悬停显示名称 */
  function scatter(el, points, o) {
    const t = theme();
    const maxSize = Math.max(1, ...points.map(p => p.size || 1));
    const marks = [];
    if (o.qx != null) marks.push({ xAxis: o.qx, lineStyle: { color: t.na, type: "dashed" }, label: { formatter: o.qxLabel || "", fontSize: 10, color: t.na } });
    if (o.qy != null) marks.push({ yAxis: o.qy, lineStyle: { color: t.na, type: "dashed" }, label: { formatter: o.qyLabel || "", fontSize: 10, color: t.na } });
    /* 自动缩放：extent 纳入均值线 → 两侧 15% padding → 向外取整 nice 步长(1/2/5×10^k)；
       span=0 退化时按 ±10%（率值轴 ±0.1）兜底；空数据保持默认轴 */
    function bounds(vals, mark, isPct) {
      if (!vals.length) return {};
      const all = mark != null ? vals.concat([mark]) : vals;
      let lo = Math.min(...all), hi = Math.max(...all);
      let span = hi - lo;
      if (span <= 0) span = Math.max(Math.abs(hi) * 0.1, isPct ? 0.1 : 1);
      lo -= span * 0.15; hi += span * 0.15;
      const raw = (hi - lo) / 4, mag = Math.pow(10, Math.floor(Math.log10(raw)));
      const step = mag * (raw / mag <= 1 ? 1 : raw / mag <= 2 ? 2 : raw / mag <= 5 ? 5 : 10);
      lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
      lo = Math.max(0, lo);
      if (isPct) hi = Math.min(1, hi);
      if (hi - lo <= 0) lo = Math.max(0, hi - (isPct ? 0.1 : step));
      return { min: +lo.toFixed(6), max: +hi.toFixed(6), span: hi - lo, step };
    }
    const xb = bounds(points.map(p => p.x), o.qx, !!o.xPct);
    const yb = bounds(points.map(p => p.y), o.qy, true);
    const dec = s => (s != null && s < 0.1 ? 1 : 0);   // zoom 后 span<10% 显示 1 位小数，避免刻度标签重复
    const yFmt = v => (v * 100).toFixed(dec(yb.span)) + "%";
    const xExtra = o.xPct ? { axisLabel: { color: t.sub, fontSize: 11, formatter: v => (v * 100).toFixed(dec(xb.span)) + "%" } } : {};
    return mk(el, Object.assign(base(t), {
      tooltip: Object.assign(base(t).tooltip, {
        formatter: p => tipBox(p.data.name, [[o.xName, o.xPct ? pct(p.data.value[0]) : fmtNum(p.data.value[0], 2)],
          [o.yName, pct(p.data.value[1])], [tr("tip.n"), fmtNum(p.data.n)]]),
      }),
      xAxis: axis(t, Object.assign({ type: "value", name: o.xName, nameTextStyle: { color: t.na, fontSize: 10 }, min: xb.min, max: xb.max, interval: xb.step }, xExtra)),
      yAxis: axis(t, { type: "value", name: o.yName, nameTextStyle: { color: t.na, fontSize: 10 }, min: yb.min, max: yb.max, interval: yb.step,
        axisLabel: { color: t.sub, fontSize: 11, formatter: yFmt } }),
      series: [{ type: "scatter",
        data: points.map(p => ({ name: p.name, value: [p.x, p.y], n: p.n, size: p.size,
          itemStyle: { color: p.color || t.brand, opacity: .8, borderColor: "#fff", borderWidth: 1 } })),
        symbolSize: (val, p) => 6 + 16 * Math.sqrt((p.data.size || 1) / maxSize),
        emphasis: { focus: "self", label: { show: true, position: "top", color: t.sub, fontSize: 10, formatter: p => p.data.name }, itemStyle: { opacity: 1 } },
        markLine: marks.length ? { symbol: "none", data: marks } : undefined }],
    }), o.onClick);
  }
  /* 直方图 */
  function hist(el, rows, xKey, nKey, o = {}) {
    const t = theme();
    return mk(el, Object.assign(base(t), {
      tooltip: Object.assign(base(t).tooltip, { trigger: "axis", axisPointer: { type: "shadow" } }),
      xAxis: axis(t, { type: "category", data: rows.map(r => String(r[xKey])), splitLine: { show: false },
        name: o.xName || "", nameTextStyle: { color: t.na, fontSize: 10 } }),
      yAxis: axis(t, { type: "value" }),
      series: [{ type: "bar", data: rows.map(r => ({ value: r[nKey],
          itemStyle: { color: (o.redAbove != null && +r[xKey] > o.redAbove) ||
                       (o.redValues || []).includes(r[xKey]) ? t.bad : grad(t),
                       borderRadius: [4, 4, 0, 0] } })),
        barMaxWidth: 30,
        label: { show: rows.length <= 12, position: "top", color: t.sub, fontSize: 10 } }],
    }), o.onClick);
  }
  /* 帕累托（柱=计数，线=累计占比） */
  function pareto(el, rows, onClick) {
    const t = theme();
    return mk(el, Object.assign(base(t), {
      tooltip: Object.assign(base(t).tooltip, { trigger: "axis" }),
      legend: { top: 0, textStyle: { color: t.sub, fontSize: 11 } },
      xAxis: axis(t, { type: "category", data: rows.map(r => te(r.reason)), splitLine: { show: false } }),
      yAxis: [axis(t, { type: "value", name: tr("axis.reject_n") }),
              axis(t, { type: "value", name: tr("axis.cum"), max: 100, splitLine: { show: false },
                axisLabel: { color: t.sub, fontSize: 11, formatter: "{value}%" } })],
      series: [
        { name: tr("series.reject_n"), type: "bar", data: rows.map(r => r.n), barMaxWidth: 30,
          itemStyle: { color: grad(t), borderRadius: [4, 4, 0, 0] },
          label: { show: true, position: "top", color: t.sub, fontSize: 10 } },
        { name: tr("series.cum_pct"), type: "line", yAxisIndex: 1,
          data: rows.map(r => r.cum == null ? null : +(r.cum * 100).toFixed(1)),
          lineStyle: { color: t.bad, width: 2 }, itemStyle: { color: t.bad }, symbolSize: 6,
          markLine: { symbol: "none", data: [{ yAxis: 80, lineStyle: { color: t.warn, type: "dashed" },
            label: { formatter: "80%", color: t.warn, fontSize: 10 } }] } },
      ],
    }), onClick);
  }
  /* 环形占比 */
  function donut(el, rows, o) {
    const t = theme(), R = rtl();
    return mk(el, Object.assign(base(t), {
      tooltip: Object.assign(base(t).tooltip, {
        formatter: p => tipBox(Flags.tip(p.name), [[o.valLabel || tr("tip.value"), fmtNum(p.value, o.digits ?? 0)], [tr("tip.share"), p.percent + "%"]]),
      }),
      legend: Object.assign({ orient: "vertical", top: "middle",
        textStyle: { color: t.sub, fontSize: 11, rich: Flags.rich }, formatter: Flags.fmt },
        R ? { left: 6 } : { right: 6 }),
      series: [{ type: "pie", radius: ["46%", "70%"], center: [R ? "62%" : "38%", "52%"],
        avoidLabelOverlap: true, padAngle: 2,
        itemStyle: { borderRadius: 6, borderColor: "#fff", borderWidth: 2 },
        label: { show: false }, emphasis: { label: { show: true, fontSize: 13, fontWeight: 600, color: t.ink } },
        data: rows.map(r => ({ name: r[o.nameKey], value: r[o.valKey] ?? 0,
          itemStyle: { color: o.colors ? o.colors[r[o.nameKey]] || t.brand : undefined } })) }],
    }), o.onClick);
  }
  /* 人员×周利用率热力（闲置蓝 / 爆仓红） */
  function heatmap(el, hm, onClick) {
    const t = theme();
    const yNames = hm.persons.map(p => `${p.name}${p.role === "dubber" ? tr("role.dub_short") : tr("role.trans_short")}`);
    const cells = hm.cells.filter(c => c.util != null).map(c => [
      hm.weeks.indexOf(c.week), hm.persons.findIndex(p => p.pid === c.pid), +c.util.toFixed(3)]);
    return mk(el, Object.assign(base(t), {
      grid: { left: 8, right: 20, top: 10, bottom: 60, containLabel: true },
      tooltip: Object.assign(base(t).tooltip, {
        formatter: p => {
          const c = hm.cells.find(x => x.week === hm.weeks[p.value[0]] && x.pid === hm.persons[p.value[1]].pid);
          return tipBox(`${yNames[p.value[1]]} · ${p.value[0] !== undefined ? hm.weeks[p.value[0]] : ""}`,
            [[tr("tip.util"), pct(c ? c.util : null)], [tr("tip.role"), hm.persons[p.value[1]].role === "dubber" ? tr("role.dubber") : tr("role.translator")]]);
        },
      }),
      xAxis: axis(t, { type: "category", data: hm.weeks, splitLine: { show: false },
        axisLabel: { color: t.sub, fontSize: 10, formatter: v => v.slice(5) } }),
      yAxis: axis(t, { type: "category", data: yNames, splitLine: { show: false },
        position: rtl() ? "right" : "left", axisLabel: { color: t.sub, fontSize: 10 } }),
      visualMap: { min: 0, max: 1.6, calculable: true, orient: "horizontal", left: "center", bottom: 0,
        itemHeight: 90, textStyle: { color: t.sub, fontSize: 10 },
        inRange: { color: ["#38BDF8", "#DBEAFE", "#FDE68A", "#E5484D"] },
        formatter: v => (v * 100).toFixed(0) + "%" },
      series: [{ type: "heatmap", data: cells, progressive: 0,
        itemStyle: { borderColor: "#fff", borderWidth: 1, borderRadius: 3 },
        emphasis: { itemStyle: { shadowBlur: 8, shadowColor: "rgba(22,35,59,.3)" } } }],
    }), onClick);
  }
  /* 仪表盘（资源利用率三分列） */
  function gauge(el, value, name) {
    const t = theme();
    return mk(el, Object.assign(base(t), {
      series: [{ type: "gauge", startAngle: 210, endAngle: -30, min: 0, max: 1.6,
        radius: "92%", center: ["50%", "58%"],
        progress: { show: true, width: 12, itemStyle: { color: grad(t, true) } },
        axisLine: { lineStyle: { width: 12, color: [[1, t.line]] } },
        axisTick: { show: false }, splitLine: { show: false },
        axisLabel: { show: false }, pointer: { show: false },
        anchor: { show: false },
        title: { show: true, offsetCenter: [0, "72%"], color: t.sub, fontSize: 12 },
        detail: { valueAnimation: true, offsetCenter: [0, "18%"], fontSize: 20, fontWeight: 700,
          color: value == null ? t.na : t.brand, fontFamily: "Consolas,monospace",
          formatter: v => value == null ? "—" : (v * 100).toFixed(1) + "%" },
        data: [{ value: value ?? 0, name }] }],
    }));
  }
  /* 版本排期甘特（入库→计划上线→实际上线，延期标红） */
  function gantt(el, rows, onClick) {
    const t = theme();
    const ts = d => d ? +new Date(d + "T00:00:00") : null;
    const data = rows.map((r, i) => ({
      value: [i, ts(r.inbound_date), ts(r.planned_launch_date), ts(r.actual_launch_date || r.planned_launch_date), r.delay_days || 0],
      /* row 内剧目名先翻译，避免 option 数据携带源语言文本（§9.2） */
      row: { ...r, drama_name: I18n.dramaName((r.version_id || "").split("-")[0], r.drama_name) },
    }));
    function render(params, api) {
      const idx = api.value(0);
      const start = api.coord([api.value(1), idx]);
      const plan = api.coord([api.value(2), idx]);
      const act = api.coord([api.value(3), idx]);
      const h = Math.max(6, api.size([0, 1])[1] * 0.46);
      const cs = params.coordSys;
      const children = [];
      const planRect = echarts.graphic.clipRectByRect(
        { x: start[0], y: start[1] - h / 2, width: Math.max(1, plan[0] - start[0]), height: h },
        { x: cs.x, y: cs.y, width: cs.width, height: cs.height });
      if (planRect) children.push({ type: "rect", shape: planRect,
        style: { fill: t.brand, opacity: .38, borderRadius: 3 } });
      if (act[0] > plan[0]) {
        const delayRect = echarts.graphic.clipRectByRect(
          { x: plan[0], y: start[1] - h / 2, width: act[0] - plan[0], height: h },
          { x: cs.x, y: cs.y, width: cs.width, height: cs.height });
        if (delayRect) children.push({ type: "rect", shape: delayRect, style: { fill: t.bad, opacity: .85, borderRadius: 3 } });
      } else {
        children.push({ type: "rect",
          shape: { x: act[0] - 2, y: start[1] - h / 2 - 2, width: 4, height: h + 4 },
          style: { fill: t.ok } });
      }
      return { type: "group", children };
    }
    return mk(el, Object.assign(base(t), {
      grid: { left: 8, right: 30, top: 30, bottom: 8, containLabel: true },
      tooltip: Object.assign(base(t).tooltip, {
        formatter: p => {
          const r = p.data.row;
          return tipBox(r.version_id, [[tr("tip.drama"), r.drama_name],
            [tr("funnel.s1"), r.inbound_date],
            [tr("series.planned"), r.planned_launch_date], [tr("series.actual"), r.actual_launch_date || "—"],
            [tr("tip.delay"), (r.delay_days > 0 ? "+" : "") + fmtNum(r.delay_days ?? 0) + " " + tr("unit.day")],
            [tr("filter.supplier"), r.supplier_id || "—"]]);
        },
      }),
      xAxis: axis(t, { type: "time", splitLine: { show: true, lineStyle: { color: t.line, type: "dashed", opacity: .5 } } }),
      yAxis: axis(t, { type: "category", data: rows.map(r => r.version_id), inverse: true,
        position: rtl() ? "right" : "left",
        splitLine: { show: false }, axisLabel: { color: t.sub, fontSize: 10, fontFamily: "Consolas,monospace" } }),
      series: [{ type: "custom", renderItem: render, encode: { x: [1, 2, 3], y: 0 }, data }],
    }), onClick);
  }
  /* 剧目双向进度条（翻译/配音完成率） */
  function progressDual(el, rows, onClick) {
    const t = theme(), R = rtl();
    return mk(el, Object.assign(base(t), {
      legend: { top: 0, textStyle: { color: t.sub, fontSize: 11 } },
      tooltip: Object.assign(base(t).tooltip, { trigger: "axis", axisPointer: { type: "shadow" },
        valueFormatter: v => v == null ? "—" : v.toFixed(1) + "%" }),
      xAxis: axis(t, { type: "value", max: 100, inverse: R, axisLabel: { color: t.sub, fontSize: 11, formatter: "{value}%" } }),
      yAxis: axis(t, { type: "category", data: rows.map(r => I18n.dramaName(r.drama_id, r.drama_name)),
        position: R ? "right" : "left", splitLine: { show: false }, axisLabel: { color: t.sub, fontSize: 10 } }),
      series: [
        { name: tr("series.trans_done"), type: "bar", barMaxWidth: 10, itemStyle: { color: t.brand, borderRadius: R ? [3, 0, 0, 3] : [0, 3, 3, 0] },
          data: rows.map(r => r.total ? +(r.trans_done / r.total * 100).toFixed(1) : null) },
        { name: tr("series.dub_done"), type: "bar", barMaxWidth: 10, itemStyle: { color: t.brand2, borderRadius: R ? [3, 0, 0, 3] : [0, 3, 3, 0] },
          data: rows.map(r => r.total ? +((r.dub_done ?? r.done ?? 0) / r.total * 100).toFixed(1) : null) },
      ],
    }), onClick);
  }
  /* 语种 ROI + 单集成本 双轴横向对照（便宜≠高效） */
  function dualHbar(el, rows, onClick) {
    const t = theme(), R = rtl();
    return mk(el, Object.assign(base(t), {
      legend: { top: 0, textStyle: { color: t.sub, fontSize: 11 } },
      tooltip: Object.assign(base(t).tooltip, {
        formatter: p => {
          const r = rows[p.dataIndex];
          return tipBox(Flags.tip(r.lang), [["ROI", pct(r.roi)], [tr("tip.avg_cost"), fmtMoney(r.avg_cost)],
            [tr("tip.rev30"), fmtMoney(r.rev)], [tr("tip.n"), fmtNum(r.n)]]);
        },
      }),
      grid: R ? { left: 20, right: 8, top: 42, bottom: 8, containLabel: true }
              : { left: 8, right: 20, top: 42, bottom: 8, containLabel: true },
      xAxis: [
        axis(t, { type: "value", position: "bottom", inverse: R, axisLabel: { color: t.sub, fontSize: 10, formatter: "{value}%" } }),
        axis(t, { type: "value", position: "top", inverse: R, splitLine: { show: false },
          axisLabel: { color: t.na, fontSize: 10, formatter: v => fmtMoney(v) } }),
      ],
      yAxis: axis(t, { type: "category", data: rows.map(r => r.lang), position: R ? "right" : "left", splitLine: { show: false },
        axisLabel: { color: t.sub, fontSize: 11, formatter: Flags.fmt, rich: Flags.rich } }),
      series: [
        { name: "ROI", type: "bar", xAxisIndex: 0, barMaxWidth: 12,
          data: rows.map(r => r.roi == null ? null : +(r.roi * 100).toFixed(1)),
          itemStyle: { color: p => {
            const v = rows[p.dataIndex].roi;
            return v != null && v < 0.8 ? t.bad : grad(t, true);
          }, borderRadius: R ? [4, 0, 0, 4] : [0, 4, 4, 0] },
          markLine: { symbol: "none", data: [
            { xAxis: 100, lineStyle: { color: t.warn, type: "dashed" }, label: { formatter: "100%", color: t.warn, fontSize: 10 } },
            { xAxis: 80, lineStyle: { color: t.bad, type: "dashed" }, label: { formatter: "80%", color: t.bad, fontSize: 10 } }] } },
        { name: tr("tip.avg_cost"), type: "bar", xAxisIndex: 1, barMaxWidth: 12,
          data: rows.map(r => r.avg_cost == null ? null : +r.avg_cost.toFixed(0)),
          itemStyle: { color: t.na, opacity: .55, borderRadius: R ? [4, 0, 0, 4] : [0, 4, 4, 0] } },
      ],
    }), onClick);
  }
  /* 关键词云（CSS 标签云：字号∝sqrt(权重)，零插件依赖；词经 te() 翻译，
     主题色 brand2→brand 插值，点击回调联动筛选，flex 逻辑布局 RTL 自动镜像；
     DOM 文本可被 i18n 验收扫描，优于 canvas 词云） */
  function cloud(el, rows, o) {
    if (!el) return;
    if (!rows.length) { el.innerHTML = `<div class="empty-hint">${tr("common.empty")}</div>`; return; }
    const t = theme();
    const vals = rows.map(r => r[o.valKey] ?? 0);
    const max = Math.max(...vals), min = Math.min(...vals);
    const span = Math.max(1e-9, max - min);
    const pa = /^#(..)(..)(..)$/.exec(t.brand2), pb = /^#(..)(..)(..)$/.exec(t.brand);
    const mix = k => {
      if (!pa || !pb) return t.brand;
      const ch = i => Math.round(parseInt(pa[i], 16) + (parseInt(pb[i], 16) - parseInt(pa[i], 16)) * k);
      return `rgb(${ch(1)},${ch(2)},${ch(3)})`;
    };
    el.innerHTML = `<div class="word-cloud">` + rows.map((r, i) => {
      const k = Math.sqrt(((r[o.valKey] ?? 0) - min) / span);
      const label = te(r[o.catKey]);
      const tip = o.tip ? o.tip(r) : label;
      return `<b class="wc-word" data-i="${i}" style="font-size:${(12 + 18 * k).toFixed(1)}px;color:${mix(k)}" title="${esc(tip)}">${esc(label)}</b>`;
    }).join("") + `</div>`;
    if (o.onClick) el.querySelectorAll(".wc-word").forEach(b =>
      b.addEventListener("click", () => o.onClick(rows[+b.dataset.i])));
  }
  return { theme, mk, disposeAll, grad, pct,
    funnel, combo, hbar, stacked, scatter, hist, pareto, donut, heatmap, gauge, gantt, progressDual, dualHbar, cloud };
})();