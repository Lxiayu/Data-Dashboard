/* ============================================================
   core.js — 状态 / 路由 / 全局筛选 / 主题切换 / KPI / 抽屉
   M2：只读九看板；M3 接入 SSE，M4 接入 i18n（t() 预留）。
   ============================================================ */
"use strict";

const LANG_COLORS = { EN:"#3D5BFF", ES:"#0FB5C9", FR:"#8B5CF6", PT:"#10B981",
                      AR:"#D97706", TH:"#F0647A", VI:"#38BDF8", ID:"#84A93E" };

const BOARDS = [
  { id:"home",    name:"首页总览",   color:"#3D5BFF", sub:"本地化就绪率 · 生产漏斗 · 语种 ROI（北极星）",
    icon:'<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/>' },
  { id:"trans",   name:"翻译管理",   color:"#059669", sub:"翻译一次通过率 · 译员象限 · 返修分布",
    icon:'<path d="M4 5h9M8.5 3v2M6 5c0 5 3 9 7 11M11 5c0 5-3 9-7 11"/><path d="m13 21 4-9 4 9M14.5 18h5"/>' },
  { id:"dub",     name:"配音制作",   color:"#EA580C", sub:"配音一次通过率 · 演员排行 · 语种热力",
    icon:'<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>' },
  { id:"version", name:"版本管理",   color:"#7C3AED", sub:"按期交付率 · 排期甘特 · 延期分布",
    icon:'<path d="m12 3 9 5-9 5-9-5 9-5"/><path d="m3 13 9 5 9-5"/>' },
  { id:"review",  name:"内容审核",   color:"#DB2777", sub:"审核通过率 · 驳回帕累托 · 题材风险",
    icon:'<path d="M12 3 5 6v5c0 5 3 8 7 10 4-2 7-5 7-10V6l-7-3"/><path d="m9 12 2 2 4-4"/>' },
  { id:"launch",  name:"上线发布",   color:"#0284C7", sub:"上线准时率 · 计划 vs 实际 · 延迟分布",
    icon:'<path d="M12 3c3 2 5 6 5 10l-5 4-5-4c0-4 2-8 5-10"/><circle cx="12" cy="10" r="1.6"/><path d="M7 17l-2 4 4-2M17 17l2 4-4-2"/>' },
  { id:"effect",  name:"效果分析",   color:"#CA8A04", sub:"本地化 ROI · 收入贡献 · 情感与主题（下钻主路径）",
    icon:'<path d="M5 20v-6M10 20V8M15 20v-9M20 20V5"/><path d="M3 21h18"/>' },
  { id:"res",     name:"资源管理",   color:"#65A30D", sub:"资源利用率 · 人员×周热力 · 供应商四象限",
    icon:'<circle cx="9" cy="8" r="3"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6"/><circle cx="17" cy="9" r="2.4"/><path d="M16 14.5c2.8.4 5 2.6 5 5.5"/>' },
  { id:"alerts",  name:"预警与质量", color:"#DC2626", sub:"数据可用率 · 延迟分布 · 注入异常（规则引擎 M5）",
    icon:'<path d="M6 16v-5a6 6 0 0 1 12 0v5l2 3H4l2-3"/><path d="M10 21a2 2 0 0 0 4 0"/>' },
];
const BOARD_BY_ID = Object.fromEntries(BOARDS.map(b => [b.id, b]));

const DEFAULT_FILTERS = () => ({ d1:"2026-11-01", d2:"2026-11-30",
  lang:[], market:[], drama:[], supplier:[], e1:"", e2:"", status:"", anomaly:false });

const state = { board:"home", filters:DEFAULT_FILTERS(), meta:null, data:null,
                recPage:1, recSort:"stat_date", recOrder:"desc", kpiPrev:{} };

/* ---------- 工具 ---------- */
const $ = sel => document.querySelector(sel);
const nfCache = {};
function fmtNum(v, digits = 0) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const key = digits;
  nfCache[key] = nfCache[key] || new Intl.NumberFormat("zh-CN",
    { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return nfCache[key].format(v);
}
function fmtKpiValue(k) {
  if (k.value === null || k.value === undefined) return "—";
  if (k.unit === "%") return fmtNum(k.value * 100, 1);
  if (k.unit === "元") return "¥" + fmtNum(k.value, 0);
  if (k.unit === "天" || k.unit === "小时" || k.unit === "字/人日" || k.unit === "分钟/人日")
    return fmtNum(k.value, 1);
  return fmtNum(k.value, 0);
}
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g,
    ch => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[ch]));
}
function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  $("#toast-root").appendChild(el);
  setTimeout(() => el.remove(), 4200);
}
async function api(path, params) {
  const qs = params ? "?" + new URLSearchParams(params).toString() : "";
  const res = await fetch("/api" + path + qs);
  if (!res.ok) {
    let detail = "";
    try { detail = (await res.json()).detail?.message || ""; } catch (_) {}
    throw new Error(`${res.status} ${detail}`);
  }
  return res.json();
}
function filterParams() {
  const f = state.filters, p = { d1:f.d1, d2:f.d2 };
  for (const k of ["lang","market","drama","supplier"]) if (f[k].length) p[k] = f[k].join(",");
  if (f.e1 !== "") p.e1 = f.e1;
  if (f.e2 !== "") p.e2 = f.e2;
  if (f.status) p.status = f.status;
  if (f.anomaly) p.anomaly = "1";
  return p;
}
/* t()：M4 i18n 引擎接入点，当前直通中文 */
function t(key, fallback) { return fallback ?? key; }
/* ---------- URL hash 持久化（#/board?filters） ---------- */
function writeHash() {
  const p = new URLSearchParams(filterParams());
  const qs = p.toString();
  history.replaceState(null, "", "#/" + state.board + (qs ? "?" + qs : ""));
  sessionStorage.setItem("dash.filters", JSON.stringify(state.filters));
}
function readHash() {
  const h = location.hash.replace(/^#\/?/, "");
  const [board, qs] = h.split("?");
  if (BOARD_BY_ID[board]) state.board = board;
  const p = new URLSearchParams(qs || "");
  const f = DEFAULT_FILTERS();
  if (p.get("d1")) f.d1 = p.get("d1");
  if (p.get("d2")) f.d2 = p.get("d2");
  for (const k of ["lang","market","drama","supplier"])
    if (p.get(k)) f[k] = p.get(k).split(",").filter(Boolean);
  f.e1 = p.get("e1") || ""; f.e2 = p.get("e2") || "";
  f.status = p.get("status") || ""; f.anomaly = p.get("anomaly") === "1";
  state.filters = f;
}

/* ---------- 左侧导航（九看板，各自主题色） ---------- */
function renderNav() {
  $("#sidenav").innerHTML = BOARDS.map(b => `
    <div class="nav-item ${b.id === state.board ? "active" : ""}" data-board="${b.id}"
         style="--item-color:${b.color}" title="${esc(b.name)}">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"
           stroke-linecap="round" stroke-linejoin="round">${b.icon}</svg>
      <span class="nav-label">${esc(b.name)}</span><span class="nav-dot"></span>
    </div>`).join("");
  $("#sidenav").querySelectorAll(".nav-item").forEach(el =>
    el.addEventListener("click", () => setBoard(el.dataset.board)));
}

/* ---------- 全局筛选栏 ---------- */
function msDropdown(key, label, options) {
  const sel = state.filters[key];
  const summary = sel.length ? `${label} · ${sel.length}` : label;
  return `<details class="ms" data-key="${key}" data-label="${esc(label)}">
    <summary>${esc(summary)} ▾</summary>
    <div class="ms-pop">${options.map(o => `
      <label><input type="checkbox" value="${esc(o.value)}" ${sel.includes(o.value) ? "checked" : ""}>
      ${o.dot ? `<span class="lang-dot" style="background:${o.dot}"></span>` : ""}${esc(o.text)}</label>`).join("")}
    </div></details>`;
}
function renderFilterBar() {
  const m = state.meta, f = state.filters;
  const langOpts = m.languages.map(l => ({ value:l.lang_code, text:`${l.lang_code} ${l.lang_name}`, dot:LANG_COLORS[l.lang_code] }));
  const marketOpts = m.markets.map(x => ({ value:x, text:x }));
  const dramaOpts = m.dramas.map(d => ({ value:d.drama_id, text:`${d.drama_id} ${d.drama_name}` }));
  const supOpts = m.suppliers.map(s => ({ value:s, text:s }));
  const statusOpts = [...m.enums.launch_statuses, ...m.enums.review_statuses];
  $("#filterbar").innerHTML = `
    <div class="f-group"><label>日期</label>
      <input type="date" id="f-d1" value="${f.d1}"><span style="color:var(--sub)">→</span>
      <input type="date" id="f-d2" value="${f.d2}">
      <button class="preset-btn" data-preset="month">本月</button>
      <button class="preset-btn" data-preset="week">近7天</button>
      <button class="preset-btn" data-preset="all">全部</button>
    </div>
    ${msDropdown("lang", "语种", langOpts)}
    ${msDropdown("market", "市场", marketOpts)}
    ${msDropdown("drama", "剧目", dramaOpts)}
    ${msDropdown("supplier", "供应商", supOpts)}
    <div class="f-group"><label>集数</label>
      <input type="number" id="f-e1" min="1" placeholder="起" value="${f.e1}">
      <input type="number" id="f-e2" min="1" placeholder="止" value="${f.e2}">
    </div>
    <div class="f-group"><label>状态</label>
      <select id="f-status"><option value="">全部</option>
        ${statusOpts.map(s => `<option ${f.status === s ? "selected" : ""}>${esc(s)}</option>`).join("")}
      </select></div>
    <div class="f-group"><label style="cursor:pointer"><input type="checkbox" id="f-anomaly" ${f.anomaly ? "checked" : ""}> 仅注入异常</label></div>
    <button class="btn small" id="f-reset">重置</button>`;

  $("#f-d1").addEventListener("change", e => { state.filters.d1 = e.target.value || DEFAULT_FILTERS().d1; applyFilters(); });
  $("#f-d2").addEventListener("change", e => { state.filters.d2 = e.target.value || DEFAULT_FILTERS().d2; applyFilters(); });
  $("#f-e1").addEventListener("change", e => { state.filters.e1 = e.target.value; applyFilters(); });
  $("#f-e2").addEventListener("change", e => { state.filters.e2 = e.target.value; applyFilters(); });
  $("#f-status").addEventListener("change", e => { state.filters.status = e.target.value; applyFilters(); });
  $("#f-anomaly").addEventListener("change", e => { state.filters.anomaly = e.target.checked; applyFilters(); });
  $("#f-reset").addEventListener("click", () => { state.filters = DEFAULT_FILTERS(); applyFilters(); renderFilterBar(); });
  $("#filterbar").querySelectorAll(".preset-btn").forEach(btn => btn.addEventListener("click", () => {
    const max = state.meta.date_range.max;
    if (btn.dataset.preset === "month") { state.filters.d1 = "2026-11-01"; state.filters.d2 = "2026-11-30"; }
    else if (btn.dataset.preset === "week") {
      const d = new Date(max + "T00:00:00"); d.setDate(d.getDate() - 6);
      state.filters.d1 = d.toISOString().slice(0, 10); state.filters.d2 = max;
    } else { state.filters.d1 = state.meta.date_range.min; state.filters.d2 = max; }
    applyFilters(); renderFilterBar();
  }));
  $("#filterbar").querySelectorAll("details.ms").forEach(dd => {
    dd.querySelectorAll("input[type=checkbox]").forEach(cb => cb.addEventListener("change", () => {
      const key = dd.dataset.key;
      const vals = [...dd.querySelectorAll("input:checked")].map(x => x.value);
      state.filters[key] = vals;
      dd.querySelector("summary").textContent =
        dd.dataset.label + (vals.length ? ` · ${vals.length}` : "") + " ▾";
      applyFilters();
    }));
  });
}
/* ---------- 筛选 chip 行 / 图表点击联动 ---------- */
const CHIP_LABELS = { lang:"语种", market:"市场", drama:"剧目", supplier:"供应商" };
function renderChips() {
  const f = state.filters, chips = [];
  for (const k of ["lang","market","drama","supplier"])
    for (const v of f[k])
      chips.push(`<span class="chip">${CHIP_LABELS[k]}: ${esc(v)}<button data-k="${k}" data-v="${esc(v)}" title="移除">×</button></span>`);
  if (f.e1 !== "" || f.e2 !== "")
    chips.push(`<span class="chip">集数: ${esc(f.e1 || "1")}–${esc(f.e2 || "∞")}<button data-k="episode" title="移除">×</button></span>`);
  if (f.status) chips.push(`<span class="chip">状态: ${esc(f.status)}<button data-k="status" title="移除">×</button></span>`);
  if (f.anomaly) chips.push(`<span class="chip">仅注入异常<button data-k="anomaly" title="移除">×</button></span>`);
  if (f.d1 !== DEFAULT_FILTERS().d1 || f.d2 !== DEFAULT_FILTERS().d2)
    chips.push(`<span class="chip">日期: ${esc(f.d1)} → ${esc(f.d2)}<button data-k="dates" title="恢复默认">×</button></span>`);
  if (chips.length) chips.push(`<span class="chip clear-all" id="chip-clear">清空全部</span>`);
  $("#chips").innerHTML = chips.join("");
  $("#chips").querySelectorAll(".chip button").forEach(btn => btn.addEventListener("click", () => {
    const k = btn.dataset.k;
    if (k === "episode") { state.filters.e1 = ""; state.filters.e2 = ""; }
    else if (k === "status") state.filters.status = "";
    else if (k === "anomaly") state.filters.anomaly = false;
    else if (k === "dates") { state.filters.d1 = DEFAULT_FILTERS().d1; state.filters.d2 = DEFAULT_FILTERS().d2; }
    else state.filters[k] = state.filters[k].filter(x => x !== btn.dataset.v);
    applyFilters(); renderFilterBar();
  }));
  const clear = $("#chip-clear");
  if (clear) clear.addEventListener("click", () => { state.filters = DEFAULT_FILTERS(); applyFilters(); renderFilterBar(); });
}
/* 图表点击 → 追加/取消筛选（再次点击同值取消） */
function toggleFilter(key, value) {
  if (key === "status") state.filters.status = state.filters.status === value ? "" : value;
  else {
    const arr = state.filters[key];
    state.filters[key] = arr.includes(value) ? arr.filter(x => x !== value) : [...arr, value];
  }
  applyFilters(); renderFilterBar();
}
function applyFilters() {
  state.recPage = 1;
  writeHash(); renderChips(); loadBoard();
}

/* ---------- 看板切换（主题随 data-board 切换） ---------- */
function setBoard(id) {
  if (!BOARD_BY_ID[id]) id = "home";
  state.board = id; state.recPage = 1; state.kpiPrev = {};
  document.body.dataset.board = id;           // ← 九套配色 UI 的切换开关
  renderNav(); writeHash();
  const b = BOARD_BY_ID[id];
  $("#board-title").textContent = b.name;
  $("#board-sub").textContent = b.sub;
  Charts.disposeAll();
  loadBoard();
}
async function loadBoard() {
  const board = state.board;
  try {
    const data = await api("/dashboard/" + board, filterParams());
    if (state.board !== board) return;        // 快速切换时丢弃过期响应
    state.data = data;
    $("#quality-banner").hidden = !data.quality_banner;
    renderKpis(data.kpis || []);
    Charts.disposeAll();                      // 释放旧实例，防止筛选刷新时泄漏
    Boards.render(board, data);
    loadRecords();
  } catch (err) {
    toast("看板加载失败：" + err.message, "bad");
  }
}

/* ---------- KPI 卡（countUp 700ms） ---------- */
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
function countUp(el, to, format) {
  const from = parseFloat(el.dataset.raw || "0") || 0;
  el.dataset.raw = to;
  if (reduceMotion || from === to) { el.innerHTML = format(to); return; }
  const t0 = performance.now(), dur = 700;
  (function step(now) {
    const p = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - p, 3);
    el.innerHTML = format(from + (to - from) * e);
    if (p < 1) requestAnimationFrame(step);
  })(t0);
}
function renderKpis(kpis) {
  $("#kpis").innerHTML = kpis.map((k, i) => `
    <div class="kpi-card">
      <div class="kpi-label">${esc(k.label)}
        ${k.tip ? `<span class="kpi-tip" title="${esc(k.tip)}">?</span>` : ""}</div>
      <div class="kpi-value ${k.value == null ? "na" : ""}" id="kpi-v-${i}">—</div>
      ${k.na ? `<div class="kpi-na">${esc(k.na)}</div>` : ""}
      ${k.num != null && k.den != null ? `<div class="kpi-fraction">${fmtNum(k.num, 0)} / ${fmtNum(k.den, 0)}</div>` : ""}
    </div>`).join("");
  kpis.forEach((k, i) => {
    const el = $("#kpi-v-" + i);
    if (k.key === "last_sync" && k.tip) {
      el.textContent = k.tip; el.style.fontSize = "14px"; el.classList.remove("na"); return;
    }
    if (k.value == null) { el.textContent = "—"; state.kpiPrev[k.key] = null; return; }
    /* 实时刷新时从上一次数值继续 countUp（§7.3），而非每次从 0 开始 */
    const prev = state.kpiPrev[k.key];
    if (prev != null) el.dataset.raw = prev;
    state.kpiPrev[k.key] = k.value;
    const unit = k.unit ? `<span class="unit">${esc(k.unit)}</span>` : "";
    countUp(el, k.value, v => fmtKpiValue({ ...k, value: v }) + unit);
  });
}
/* ---------- 通用表格 ---------- */
function statusPill(s) {
  if (!s) return `<span class="status-pill na">—</span>`;
  const ok = ["按期上线", "一次通过", "通过", "已上线"].includes(s);
  const bad = ["驳回", "延期上线"].includes(s);
  const warn = ["返修后通过", "未提交", "未上线", "未完成"].includes(s);
  const cls = ok ? "ok" : bad ? "bad" : warn ? "warn" : "na";
  return `<span class="status-pill ${cls}">${esc(s)}</span>`;
}
/* cols: [{key,label,num?,digits?,fmt?,pill?}] */
function dataTable(cols, rows) {
  if (!rows || !rows.length) return `<div class="empty-hint">当前筛选下暂无数据</div>`;
  return `<div class="table-wrap"><table class="data"><thead><tr>${
    cols.map(c => `<th>${esc(c.label)}</th>`).join("")}</tr></thead><tbody>${
    rows.map((r, i) => `<tr data-i="${i}">${cols.map(c => {
      const v = r[c.key];
      if (c.pill) return `<td>${statusPill(v)}</td>`;
      if (c.fmt) return `<td class="${c.num ? "num" : ""}">${c.fmt(v, r)}</td>`;
      if (v == null) return `<td>—</td>`;
      return `<td class="${c.num ? "num" : ""}">${c.num ? fmtNum(v, c.digits ?? 0) : esc(v)}</td>`;
    }).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function bindTableRows(container, rows, onRow) {
  container.querySelectorAll("tbody tr").forEach(tr =>
    tr.addEventListener("click", () => onRow(rows[+tr.dataset.i])));
}
function tableCard(title, note, inner) {
  return `<div class="table-card"><div class="chart-title">${esc(title)}
    ${note ? `<small>${esc(note)}</small>` : ""}</div>${inner}</div>`;
}

/* ---------- 明细记录浏览器（所有看板共享，下钻终点入口） ---------- */
const REC_COLS = [
  { key:"record_id", label:"记录ID" }, { key:"stat_date", label:"日期" },
  { key:"version_id", label:"版本号" }, { key:"lang_code", label:"语种" },
  { key:"episode", label:"集数", num:true }, { key:"viewers", label:"播放", num:true },
  { key:"payers", label:"付费", num:true }, { key:"revenue", label:"收入", num:true },
  { key:"trans_result", label:"翻译", pill:true }, { key:"review_status", label:"审核", pill:true },
  { key:"launch_status", label:"上线", pill:true },
];
async function loadRecords() {
  const box = $("#records-explorer");
  try {
    const p = { ...filterParams(), page:state.recPage, size:20, sort:state.recSort, order:state.recOrder };
    const data = await api("/records", p);
    const pages = Math.max(1, Math.ceil(data.total / data.size));
    box.innerHTML = tableCard("明细记录（日增量粒度）",
      `共 ${fmtNum(data.total)} 条 · 点击行查看 39 字段详情`,
      dataTable(REC_COLS, data.rows) +
      `<div class="pager">
        <button class="btn small" id="rec-prev" ${data.page <= 1 ? "disabled" : ""}>上一页</button>
        <span>${data.page} / ${pages}</span>
        <button class="btn small" id="rec-next" ${data.page >= pages ? "disabled" : ""}>下一页</button>
        <span style="margin-inline-start:auto">排序</span>
        <select id="rec-sort">${["stat_date","revenue","viewers","payers","episode_cost","cycle_days","rework_rounds","comments"]
          .map(s => `<option ${s === state.recSort ? "selected" : ""}>${s}</option>`).join("")}</select>
        <select id="rec-order"><option value="desc" ${state.recOrder === "desc" ? "selected" : ""}>降序</option>
          <option value="asc" ${state.recOrder === "asc" ? "selected" : ""}>升序</option></select>
      </div>`);
    bindTableRows(box, data.rows, r => openRecord(r.record_id));
    $("#rec-prev").addEventListener("click", () => { state.recPage--; loadRecords(); });
    $("#rec-next").addEventListener("click", () => { state.recPage++; loadRecords(); });
    $("#rec-sort").addEventListener("change", e => { state.recSort = e.target.value; state.recPage = 1; loadRecords(); });
    $("#rec-order").addEventListener("change", e => { state.recOrder = e.target.value; state.recPage = 1; loadRecords(); });
  } catch (err) {
    box.innerHTML = tableCard("明细记录", "", `<div class="empty-hint">加载失败：${esc(err.message)}</div>`);
  }
}
/* ---------- 记录详情抽屉（39 字段 + 版本时间线 + 关联预警） ---------- */
const FIELD_LABELS = {
  record_id:"记录ID", stat_date:"统计日期", drama_id:"剧目ID", drama_name:"剧目名称", genre:"题材",
  lang_code:"语种代码", lang_name:"语种", market:"目标市场", currency:"币种", episode:"集数",
  version_id:"版本号", inbound_date:"入库日期", planned_launch_date:"计划上线", actual_launch_date:"实际上线",
  cycle_days:"本地化周期(天)", supplier_id:"供应商", translator_id:"译员", dubber_id:"配音演员",
  trans_words:"翻译字数", dub_minutes:"配音时长(分)", labor_hours:"投入工时(h)", outsource_cost:"外采成本",
  episode_cost:"单集成本", trans_result:"翻译验收", rework_rounds:"返修轮次", dub_result:"配音验收",
  review_status:"审核状态", reject_reason:"驳回原因", review_hours:"审核耗时(h)", launch_status:"上线状态",
  viewers:"播放人数", complete_viewers:"完播人数", payers:"付费人数", revenue:"当日收入",
  comments:"评论数", sentiment:"情感均值", delay_minutes:"数据延迟(分)", anomaly_type:"异常类型", anomaly_flag:"异常标记",
};
async function openRecord(recordId) {
  try {
    const d = await api("/records/" + encodeURIComponent(recordId));
    const rec = d.record;
    const fields = Object.keys(FIELD_LABELS).map(k => `
      <div class="fg-item"><b>${FIELD_LABELS[k]}</b><span>${rec[k] == null ? "—" : esc(rec[k])}</span></div>`).join("");
    const tl = dataTable([
      { key:"stat_date", label:"日期" }, { key:"viewers", label:"播放", num:true },
      { key:"payers", label:"付费", num:true }, { key:"revenue", label:"收入", num:true },
      { key:"review_status", label:"审核", pill:true }, { key:"launch_status", label:"上线", pill:true },
    ], d.timeline);
    $("#drawer").innerHTML = `
      <button class="close-x" title="关闭">×</button>
      <h2>${esc(rec.drama_name)} · ${esc(rec.version_id)}</h2>
      <div class="drawer-sub">${esc(rec.record_id)} · ${esc(rec.stat_date)} · source=${esc(rec.source || "import")}</div>
      <div class="field-grid">${fields}</div>
      <div class="drawer-section-title">版本状态时间线（${d.timeline.length} 天）</div>${tl}
      <div class="drawer-section-title">关联预警</div>
      ${d.alerts.length ? dataTable([{ key:"alert_id", label:"编号" }, { key:"rule_code", label:"规则" },
        { key:"severity", label:"等级" }, { key:"status", label:"状态" }], d.alerts)
        : `<div class="empty-hint">暂无关联预警（规则引擎 M5 启用）</div>`}`;
    $("#drawer").hidden = false; $("#drawer-mask").hidden = false;
    $("#drawer .close-x").addEventListener("click", closeDrawer);
  } catch (err) { toast("记录加载失败：" + err.message, "bad"); }
}
/* 版本级表格行 → 解析版本号 → 取该版本最新一条记录 → 抽屉 */
async function openVersion(versionId) {
  const m = /^([A-Z]\d+)-([A-Z]{2})-(\d+)$/.exec(versionId || "");
  if (!m) { toast("无法解析版本号：" + versionId, "bad"); return; }
  try {
    const p = { ...filterParams(), drama:m[1], lang:m[2], e1:+m[3], e2:+m[3], page:1, size:1, sort:"stat_date", order:"desc" };
    const d = await api("/records", p);
    if (d.rows.length) openRecord(d.rows[0].record_id);
    else toast("该版本在当前日期窗口内无记录，可放宽日期筛选", "bad");
  } catch (err) { toast("下钻失败：" + err.message, "bad"); }
}
function closeDrawer() { $("#drawer").hidden = true; $("#drawer-mask").hidden = true; }

/* ---------- 初始化 ---------- */
async function init() {
  try {
    state.meta = await api("/meta");
    $("#metric-version").textContent =
      `口径 ${state.meta.metric_version} · ${fmtNum(state.meta.counts.records)} 条记录 / ${fmtNum(state.meta.counts.versions)} 个版本`;
    const sync = await api("/sync/status");
    const imp = (sync.sources || []).find(s => s.source === "import");
    $("#sync-time").textContent = "最近同步 " + (imp ? imp.created_at : "—");
  } catch (err) {
    toast("初始化失败：" + err.message, "bad"); return;
  }
  readHash();
  renderNav(); renderFilterBar(); renderChips();
  $("#drawer-mask").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeDrawer(); });
  window.addEventListener("hashchange", () => { readHash(); renderFilterBar(); renderChips(); setBoard(state.board); });
  setBoard(state.board);
  if (typeof Live !== "undefined") Live.init();   // M3 实时链路
}
document.addEventListener("DOMContentLoaded", init);