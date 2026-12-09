/* ============================================================
   core.js — 状态 / 路由 / 全局筛选 / 主题切换 / KPI / 抽屉
   M2：只读九看板；M3 接入 SSE；M4 接入 i18n（tr/te，见 i18n.js）。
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
/* Intl 本地化格式（§9.3）：千分位/小数位随界面语言；缓存键含 locale */
function fmtNum(v, digits = 0) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const key = I18n.locale + ":" + digits;
  nfCache[key] = nfCache[key] || new Intl.NumberFormat(I18n.locale,
    { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return nfCache[key].format(v);
}
/* 金额口径统一人民币，仅展示格式本地化（不做汇率换算） */
function fmtMoney(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const key = I18n.locale + ":cny";
  nfCache[key] = nfCache[key] || new Intl.NumberFormat(I18n.locale,
    { style: "currency", currency: "CNY", maximumFractionDigits: 0 });
  return nfCache[key].format(v);
}
function fmtDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(String(iso).replace(" ", "T"));
  if (Number.isNaN(+d)) return String(iso);
  const key = I18n.locale + ":dt";
  nfCache[key] = nfCache[key] || new Intl.DateTimeFormat(I18n.locale,
    { dateStyle: "medium", timeStyle: "short" });
  return nfCache[key].format(d);
}
/* KPI 单位翻译：% 保留符号；元已由 fmtMoney 带货币符号，不再重复 */
const UNIT_KEYS = { "天":"unit.day", "小时":"unit.hour", "字/人日":"unit.words_pd",
                    "分钟/人日":"unit.min_pd", "个":"unit.count", "条":"unit.item" };
function tu(unit) {
  if (!unit || unit === "元") return "";
  if (unit === "%") return "%";
  return UNIT_KEYS[unit] ? tr(UNIT_KEYS[unit]) : unit;
}
function fmtKpiValue(k) {
  if (k.value === null || k.value === undefined) return "—";
  if (k.unit === "%") return fmtNum(k.value * 100, 1);
  if (k.unit === "元") return fmtMoney(k.value);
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
/* tr()/te() 由 i18n.js 提供（M4）；数据值中的业务枚举经 te() 翻译 */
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
         style="--item-color:${b.color}" title="${esc(tr("nav." + b.id))}">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"
           stroke-linecap="round" stroke-linejoin="round">${b.icon}</svg>
      <span class="nav-label">${esc(tr("nav." + b.id))}</span><span class="nav-dot"></span>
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
  /* 选项 value 保持数据原值（API 契约），显示文本走 i18n */
  const langOpts = m.languages.map(l => ({ value:l.lang_code, text:`${l.lang_code} ${tr("lang." + l.lang_code)}`, dot:LANG_COLORS[l.lang_code] }));
  const marketOpts = m.markets.map(x => ({ value:x, text:te(x) }));
  const dramaOpts = m.dramas.map(d => ({ value:d.drama_id, text:`${d.drama_id} ${I18n.dramaName(d.drama_id, d.drama_name)}` }));
  const supOpts = m.suppliers.map(s => ({ value:s, text:s }));
  const statusOpts = [...m.enums.launch_statuses, ...m.enums.review_statuses];
  $("#filterbar").innerHTML = `
    <div class="f-group"><label>${tr("filter.date")}</label>
      <input type="date" id="f-d1" value="${f.d1}"><span style="color:var(--sub)">→</span>
      <input type="date" id="f-d2" value="${f.d2}">
      <button class="preset-btn" data-preset="month">${tr("filter.month")}</button>
      <button class="preset-btn" data-preset="week">${tr("filter.week")}</button>
      <button class="preset-btn" data-preset="all">${tr("filter.all")}</button>
    </div>
    ${msDropdown("lang", tr("filter.lang"), langOpts)}
    ${msDropdown("market", tr("filter.market"), marketOpts)}
    ${msDropdown("drama", tr("filter.drama"), dramaOpts)}
    ${msDropdown("supplier", tr("filter.supplier"), supOpts)}
    <div class="f-group"><label>${tr("filter.episode")}</label>
      <input type="number" id="f-e1" min="1" placeholder="${tr("filter.ep_from")}" value="${f.e1}">
      <input type="number" id="f-e2" min="1" placeholder="${tr("filter.ep_to")}" value="${f.e2}">
    </div>
    <div class="f-group"><label>${tr("filter.status")}</label>
      <select id="f-status"><option value="">${tr("filter.all")}</option>
        ${statusOpts.map(s => `<option value="${esc(s)}" ${f.status === s ? "selected" : ""}>${esc(te(s))}</option>`).join("")}
      </select></div>
    <div class="f-group"><label style="cursor:pointer"><input type="checkbox" id="f-anomaly" ${f.anomaly ? "checked" : ""}> ${tr("filter.anomaly_only")}</label></div>
    <button class="btn small" id="f-reset">${tr("filter.reset")}</button>`;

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
function renderChips() {
  const f = state.filters, chips = [];
  const rm = tr("common.remove");
  for (const k of ["lang","market","drama","supplier"])
    for (const v of f[k])
      chips.push(`<span class="chip">${tr("filter." + k)}: ${esc(te(v))}<button data-k="${k}" data-v="${esc(v)}" title="${rm}">×</button></span>`);
  if (f.e1 !== "" || f.e2 !== "")
    chips.push(`<span class="chip">${tr("filter.episode")}: ${esc(f.e1 || "1")}–${esc(f.e2 || "∞")}<button data-k="episode" title="${rm}">×</button></span>`);
  if (f.status) chips.push(`<span class="chip">${tr("filter.status")}: ${esc(te(f.status))}<button data-k="status" title="${rm}">×</button></span>`);
  if (f.anomaly) chips.push(`<span class="chip">${tr("filter.anomaly_only")}<button data-k="anomaly" title="${rm}">×</button></span>`);
  if (f.d1 !== DEFAULT_FILTERS().d1 || f.d2 !== DEFAULT_FILTERS().d2)
    chips.push(`<span class="chip">${tr("filter.date")}: <bdi>${esc(f.d1)} → ${esc(f.d2)}</bdi><button data-k="dates" title="${tr("filter.restore_default")}">×</button></span>`);
  if (chips.length) chips.push(`<span class="chip clear-all" id="chip-clear">${tr("filter.clear_all")}</span>`);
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
  $("#board-title").textContent = tr("nav." + id);
  $("#board-sub").textContent = tr("nav." + id + ".sub");
  loadBoard();                                // 性能：旧画面保留到新数据到达，不再提前清空
}
/* ---------- 看板响应客户端缓存（stale-while-revalidate，性能） ---------- */
const boardCache = new Map();
const boardKey = board => board + "|" + JSON.stringify(filterParams());
function paintBoard(board, data, key) {
  state.data = data;
  state.paintedKey = key;
  $("#quality-banner").hidden = !(data.quality_banner || data.advice_frozen);
  renderKpis(data.kpis || []);
  Charts.disposeAll();                        // 释放旧实例，防止筛选刷新时泄漏
  Boards.render(board, data);
}
async function loadBoard(force = false) {
  const board = state.board;
  const key = boardKey(board);
  const cached = boardCache.get(key);
  /* 命中且当前画面不是该键 → 立即渲染旧数据，后台再拉新（切换体感即时） */
  if (cached && (force || state.paintedKey !== key)) paintBoard(board, cached, key);
  $("#charts").classList.add("loading");
  try {
    const data = await api("/dashboard/" + board, filterParams());
    if (state.board !== board) return;        // 快速切换时丢弃过期响应
    if (boardCache.size > 48) boardCache.clear();
    boardCache.set(key, data);
    if (force || !cached || JSON.stringify(cached) !== JSON.stringify(data))
      paintBoard(board, data, key);
    loadRecords();
  } catch (err) {
    toast(tr("toast.board_fail", { msg: err.message }), "bad");
  } finally {
    $("#charts").classList.remove("loading");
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
/* KPI 标签/提示按 kpi.{board}.{key} 取字典（后端中文 label 仅作兜底） */
function kpiText(k, suffix) {
  const bk = "kpi." + state.board + "." + k.key + suffix;
  if (I18n.has(bk)) return tr(bk);
  const gk = "kpi." + k.key + suffix;
  if (I18n.has(gk)) return tr(gk);
  return suffix ? k.tip : k.label;
}
function renderKpis(kpis) {
  $("#kpis").innerHTML = kpis.map((k, i) => {
    const label = kpiText(k, ""), tip = kpiText(k, ".tip");
    return `
    <div class="kpi-card">
      <div class="kpi-label">${esc(label)}
        ${tip ? `<span class="kpi-tip" title="${esc(tip)}">?</span>` : ""}</div>
      <div class="kpi-value ${k.value == null ? "na" : ""}" id="kpi-v-${i}">—</div>
      ${k.na ? `<div class="kpi-na">${esc(te(k.na))}</div>` : ""}
      ${k.num != null && k.den != null ? `<div class="kpi-fraction">${fmtNum(k.num, 0)} / ${fmtNum(k.den, 0)}</div>` : ""}
    </div>`;
  }).join("");
  kpis.forEach((k, i) => {
    const el = $("#kpi-v-" + i);
    if (k.key === "last_sync" && k.tip) {
      /* tip 为时间戳（ISO）或“尚无同步记录”文案 */
      el.textContent = /^\d{4}-\d{2}-\d{2}/.test(k.tip) ? fmtDateTime(k.tip) : te(k.tip);
      el.style.fontSize = "14px"; el.classList.remove("na"); return;
    }
    if (k.value == null) { el.textContent = "—"; state.kpiPrev[k.key] = null; return; }
    /* 实时刷新时从上一次数值继续 countUp（§7.3），而非每次从 0 开始 */
    const prev = state.kpiPrev[k.key];
    if (prev != null) el.dataset.raw = prev;
    state.kpiPrev[k.key] = k.value;
    const unitTxt = tu(k.unit);
    const unit = unitTxt ? `<span class="unit">${esc(unitTxt)}</span>` : "";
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
  return `<span class="status-pill ${cls}">${esc(te(s))}</span>`;
}
/* cols: [{key,label,num?,digits?,fmt?,pill?}] */
function dataTable(cols, rows) {
  if (!rows || !rows.length) return `<div class="empty-hint">${tr("common.empty")}</div>`;
  return `<div class="table-wrap"><table class="data"><thead><tr>${
    cols.map(c => `<th>${esc(c.label)}</th>`).join("")}</tr></thead><tbody>${
    rows.map((r, i) => `<tr data-i="${i}">${cols.map(c => {
      const v = r[c.key];
      if (c.pill) return `<td>${statusPill(v)}</td>`;
      if (c.fmt) return `<td class="${c.num ? "num" : ""}">${c.fmt(v, r)}</td>`;
      if (v == null) return `<td>—</td>`;
      return `<td class="${c.num ? "num" : ""}">${c.num ? fmtNum(v, c.digits ?? 0) : esc(te(v))}</td>`;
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
const recCols = () => [
  { key:"record_id", label:tr("field.record_id") }, { key:"stat_date", label:tr("field.stat_date") },
  { key:"version_id", label:tr("field.version_id") }, { key:"lang_code", label:tr("field.lang_code") },
  { key:"episode", label:tr("field.episode"), num:true }, { key:"viewers", label:tr("field.viewers"), num:true },
  { key:"payers", label:tr("field.payers"), num:true }, { key:"revenue", label:tr("field.revenue"), num:true },
  { key:"trans_result", label:tr("field.trans_result"), pill:true }, { key:"review_status", label:tr("field.review_status"), pill:true },
  { key:"launch_status", label:tr("field.launch_status"), pill:true },
];
async function loadRecords() {
  const box = $("#records-explorer");
  try {
    const p = { ...filterParams(), page:state.recPage, size:20, sort:state.recSort, order:state.recOrder };
    const data = await api("/records", p);
    const pages = Math.max(1, Math.ceil(data.total / data.size));
    box.innerHTML = tableCard(tr("records.title"),
      tr("records.note", { n: fmtNum(data.total) }),
      dataTable(recCols(), data.rows) +
      `<div class="pager">
        <button class="btn small" id="rec-prev" ${data.page <= 1 ? "disabled" : ""}>${tr("common.prev")}</button>
        <span>${fmtNum(data.page)} / ${fmtNum(pages)}</span>
        <button class="btn small" id="rec-next" ${data.page >= pages ? "disabled" : ""}>${tr("common.next")}</button>
        <span style="margin-inline-start:auto">${tr("common.sort")}</span>
        <select id="rec-sort">${["stat_date","revenue","viewers","payers","episode_cost","cycle_days","rework_rounds","comments"]
          .map(s => `<option value="${s}" ${s === state.recSort ? "selected" : ""}>${tr("field." + s)}</option>`).join("")}</select>
        <select id="rec-order"><option value="desc" ${state.recOrder === "desc" ? "selected" : ""}>${tr("common.desc")}</option>
          <option value="asc" ${state.recOrder === "asc" ? "selected" : ""}>${tr("common.asc")}</option></select>
      </div>`);
    bindTableRows(box, data.rows, r => openRecord(r.record_id));
    $("#rec-prev").addEventListener("click", () => { state.recPage--; loadRecords(); });
    $("#rec-next").addEventListener("click", () => { state.recPage++; loadRecords(); });
    $("#rec-sort").addEventListener("change", e => { state.recSort = e.target.value; state.recPage = 1; loadRecords(); });
    $("#rec-order").addEventListener("change", e => { state.recOrder = e.target.value; state.recPage = 1; loadRecords(); });
  } catch (err) {
    box.innerHTML = tableCard(tr("records.title"), "", `<div class="empty-hint">${tr("records.load_fail", { msg: esc(err.message) })}</div>`);
  }
}
/* ---------- 记录详情抽屉（39 字段 + 版本时间线 + 关联预警） ---------- */
const FIELD_KEYS = [
  "record_id","stat_date","drama_id","drama_name","genre",
  "lang_code","lang_name","market","currency","episode",
  "version_id","inbound_date","planned_launch_date","actual_launch_date",
  "cycle_days","supplier_id","translator_id","dubber_id",
  "trans_words","dub_minutes","labor_hours","outsource_cost",
  "episode_cost","trans_result","rework_rounds","dub_result",
  "review_status","reject_reason","review_hours","launch_status",
  "viewers","complete_viewers","payers","revenue",
  "comments","sentiment","delay_minutes","anomaly_type","anomaly_flag",
];
/* 字段值展示：枚举/题材/市场等走 te；剧目名/语种名走别名映射；ID/日期保持原值 */
function fieldValueText(k, v, rec) {
  if (v == null) return "—";
  if (k === "drama_name") return I18n.dramaName(rec.drama_id, v);
  if (k === "lang_name") return tr("lang." + rec.lang_code);
  return te(v);
}
async function openRecord(recordId) {
  try {
    const d = await api("/records/" + encodeURIComponent(recordId));
    const rec = d.record;
    const fields = FIELD_KEYS.map(k => `
      <div class="fg-item"><b>${tr("field." + k)}</b><span>${esc(fieldValueText(k, rec[k], rec))}</span></div>`).join("");
    const tl = dataTable([
      { key:"stat_date", label:tr("field.stat_date") }, { key:"viewers", label:tr("field.viewers"), num:true },
      { key:"payers", label:tr("field.payers"), num:true }, { key:"revenue", label:tr("field.revenue"), num:true },
      { key:"review_status", label:tr("field.review_status"), pill:true }, { key:"launch_status", label:tr("field.launch_status"), pill:true },
    ], d.timeline);
    $("#drawer").innerHTML = `
      <button class="close-x" title="${tr("common.close")}">×</button>
      <h2>${esc(I18n.dramaName(rec.drama_id, rec.drama_name))} · <bdi>${esc(rec.version_id)}</bdi></h2>
      <div class="drawer-sub">${esc(rec.record_id)} · ${esc(rec.stat_date)} · source=${esc(rec.source || "import")}</div>
      <div class="field-grid">${fields}</div>
      <div class="drawer-section-title">${tr("drawer.timeline", { n: fmtNum(d.timeline.length) })}</div>${tl}
      <div class="drawer-section-title">${tr("drawer.alerts")}</div>
      ${d.alerts.length ? `<div id="rec-alerts">${dataTable([{ key:"alert_id", label:tr("col.alert_id") }, { key:"rule_code", label:tr("col.rule") },
        { key:"severity", label:tr("col.severity"), fmt:v => esc(te(v)) }, { key:"status", label:tr("col.status"), fmt:v => esc(te(v)) }], d.alerts)}</div>`
        : `<div class="empty-hint">${tr("drawer.no_alerts")}</div>`}
      <div class="entry-actions">
        <button type="button" class="btn" id="rec-edit">${tr("edit.button")}</button>
        <button type="button" class="btn danger" id="rec-delete">${tr("edit.delete")}</button>
      </div>`;
    state.openRecordId = recordId;
    $("#drawer").hidden = false; $("#drawer-mask").hidden = false;
    $("#drawer .close-x").addEventListener("click", closeDrawer);
    if (d.alerts.length) bindTableRows($("#rec-alerts"), d.alerts, r => openAlert(r.alert_id));
    $("#rec-edit").addEventListener("click", () => Live.openEdit(rec));
    $("#rec-delete").addEventListener("click", () => Live.deleteRecord(rec));
  } catch (err) { toast(tr("toast.record_fail", { msg: err.message }), "bad"); }
}
/* ---------- 预警简报抽屉（M5：五段式 + 证据 + 下钻 + 处置闭环） ---------- */
function fmtByKind(v, kind) {
  if (v == null) return "—";
  if (kind === "rate") return fmtNum(v * 100, 1) + "%";
  if (kind === "money") return fmtMoney(v);
  if (kind === "days") return fmtNum(v, 1);
  if (kind === "ratio") return fmtNum(v, 2) + "×";
  return fmtNum(v, 0);
}
/* 证据行名称：metric.* / field.* 字典优先，其余走 te()（枚举/日期原样） */
function evName(name) {
  if (I18n.has("metric." + name)) return tr("metric." + name);
  if (I18n.has("field." + name)) return tr("field." + name);
  return te(name);
}
function alertScope(a) {
  const parts = [];
  if (a.lang_code) parts.push(tr("lang." + a.lang_code));
  if (a.drama_id) parts.push(I18n.dramaName(a.drama_id, a.drama_id));
  if (a.version_id) parts.push(a.version_id);
  return parts.length ? parts.join(" · ") : tr("brief.global");
}
async function openAlert(alertId) {
  try {
    const d = await api("/alerts/" + encodeURIComponent(alertId));
    const a = d.alert;
    const secs = d.sections.map(s => {
      const p = { ...s.params };
      if (s.id === "situation") {
        p.rule = tr("rule." + p.rule); p.metric = tr("metric." + p.metric);
        p.scope = alertScope(a);
        p.value = fmtByKind(p.value, p.kind); p.threshold = fmtByKind(p.threshold, p.kind);
        p.n = fmtNum(p.n);
      }
      return `<div class="brief-sec"><b>${tr("brief.sec." + s.id)}</b><p>${esc(tr(s.key, p))}</p></div>`;
    }).join("");
    const ev = d.evidence.map(r =>
      `<div class="ev-row"><span>${esc(evName(r.name))}</span><b>${esc(fmtByKind(r.n, r.kind))}</b></div>`).join("");
    const recs = (d.records || []).map(id =>
      `<button class="btn small rec-chip" data-id="${esc(id)}"><bdi>${esc(id)}</bdi></button>`).join("");
    const hist = d.history.length ? dataTable([
      { key:"created_at", label:tr("col.time"), fmt:v => `<bdi>${esc(fmtDateTime(v))}</bdi>` },
      { key:"action", label:tr("col.status"), fmt:v => esc(tr("action." + v)) },
      { key:"operator", label:tr("action.operator") }, { key:"reason", label:tr("action.reason") },
    ], d.history) : `<div class="empty-hint">${tr("brief.no_history")}</div>`;
    const actions = d.actions.length ? `
      <div class="drawer-section-title">${tr("action.title")}</div>
      <form id="alert-action-form" class="alert-action-form">
        <div class="aa-row">
          <select id="aa-action">${d.actions.map(x => `<option value="${x}">${tr("action." + x)}</option>`).join("")}</select>
          <input id="aa-operator" placeholder="${tr("action.operator")}" value="operator">
        </div>
        <textarea id="aa-reason" required placeholder="${tr("action.reason_ph")}" rows="2"></textarea>
        <button type="submit" class="btn primary">${tr("action.submit")}</button>
      </form>` : "";
    $("#drawer").innerHTML = `
      <button class="close-x" title="${tr("common.close")}">×</button>
      <h2>${esc(tr("rule." + a.rule_code))} · <bdi>${esc(a.alert_id)}</bdi></h2>
      <div class="drawer-sub">${esc(alertScope(a))} · ${esc(te(a.severity))} · ${esc(te(a.status))}
        · ${esc(tr("col.window"))}: <bdi>${esc(a.window_start || "—")} → ${esc(a.window_end || "—")}</bdi></div>
      ${secs}
      <div class="drawer-section-title">${tr("brief.evidence")}</div>
      <div class="ev-list">${ev || `<div class="empty-hint">${tr("common.empty")}</div>`}</div>
      <div class="brief-drill">
        <button class="btn small" id="aa-drill">${tr("brief.drill")}</button>
        ${recs ? `<span class="rec-chips">${recs}</span>` : ""}
      </div>
      ${actions}
      <div class="drawer-section-title">${tr("brief.history")}</div>${hist}`;
    $("#drawer").hidden = false; $("#drawer-mask").hidden = false;
    $("#drawer .close-x").addEventListener("click", closeDrawer);
    /* 数字下钻：简报筛选参数 → 全局筛选 + 明细浏览器（A08） */
    $("#aa-drill").addEventListener("click", () => {
      const f = state.filters, dr = d.drill || {};
      if (dr.d1) f.d1 = dr.d1;
      if (dr.d2) f.d2 = dr.d2;
      f.lang = dr.lang ? [dr.lang] : []; f.drama = dr.drama ? [dr.drama] : [];
      f.status = dr.status || "";
      f.e1 = dr.episode != null ? String(dr.episode) : "";
      f.e2 = dr.episode != null ? String(dr.episode) : "";
      closeDrawer(); applyFilters(); renderFilterBar();
      $("#records-explorer").scrollIntoView({ behavior: "smooth" });
    });
    $("#drawer").querySelectorAll(".rec-chip").forEach(b =>
      b.addEventListener("click", () => openRecord(b.dataset.id)));
    const form = $("#alert-action-form");
    if (form) form.addEventListener("submit", async e => {
      e.preventDefault();
      const reason = $("#aa-reason").value.trim();
      if (!reason) { toast(tr("action.reason_required"), "bad"); return; }
      try {
        await postJSON("/alerts/" + encodeURIComponent(alertId) + "/action", {
          action: $("#aa-action").value, reason,
          operator: $("#aa-operator").value.trim() || "operator" });
        toast(tr("action.done"));
        openAlert(alertId);
        if (state.board === "alerts") loadBoard();
      } catch (err) { toast(tr("action.fail", { msg: err.message }), "bad"); }
    });
  } catch (err) { toast(tr("toast.alert_fail", { msg: err.message }), "bad"); }
}
/* 版本级表格行 → 解析版本号 → 取该版本最新一条记录 → 抽屉 */
async function openVersion(versionId) {
  const m = /^([A-Z]\d+)-([A-Z]{2})-(\d{1,3})$/.exec(versionId || "");
  if (!m) { toast(tr("toast.bad_version", { id: versionId }), "bad"); return; }
  try {
    const p = { ...filterParams(), drama:m[1], lang:m[2], e1:+m[3], e2:+m[3], page:1, size:1, sort:"stat_date", order:"desc" };
    const d = await api("/records", p);
    if (d.rows.length) openRecord(d.rows[0].record_id);
    else toast(tr("toast.no_window_records"), "bad");
  } catch (err) { toast(tr("toast.drill_fail", { msg: err.message }), "bad"); }
}
function closeDrawer() { $("#drawer").hidden = true; $("#drawer-mask").hidden = true; state.openRecordId = null; }

/* ---------- 语言切换全量重渲染（I18n.setLocale 回调，不刷新页面） ---------- */
function rerenderAll() {
  renderNav(); renderFilterBar(); renderChips();
  $("#board-title").textContent = tr("nav." + state.board);
  $("#board-sub").textContent = tr("nav." + state.board + ".sub");
  if (state.meta) $("#metric-version").textContent = tr("app.metric", {
    v: state.meta.metric_version,
    records: fmtNum(state.meta.counts.records),
    versions: fmtNum(state.meta.counts.versions) });
  loadBoard(true);                            // 语言切换：数据不变也必须按新字典重绘
  if (typeof Live !== "undefined") Live.refreshTexts();
}
/* ---------- 初始化 ---------- */
async function init() {
  try {
    /* 性能：字典 / meta / 同步状态并行加载（原串行瀑布 ~1s → 并行 ~0.3s） */
    const [meta, sync] = await Promise.all([api("/meta"), api("/sync/status"), I18n.init()]);
    const sel = $("#ui-lang");
    sel.innerHTML = I18N_LOCALES.map(l => `<option value="${l.code}">${l.name}</option>`).join("");
    sel.value = I18n.locale;
    sel.addEventListener("change", () => I18n.setLocale(sel.value));
    state.meta = meta;
    $("#metric-version").textContent = tr("app.metric", {
      v: state.meta.metric_version,
      records: fmtNum(state.meta.counts.records),
      versions: fmtNum(state.meta.counts.versions) });
    const imp = (sync.sources || []).find(s => s.source === "import");
    $("#sync-time").textContent = tr("app.sync", { time: imp ? fmtDateTime(imp.created_at) : "—" });
  } catch (err) {
    toast(tr("toast.init_fail", { msg: err.message }), "bad"); return;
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