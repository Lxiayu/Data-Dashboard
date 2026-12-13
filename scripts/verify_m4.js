/* M4 验收（U4）：9 语言字典覆盖率 100% + 9 语言×9 看板渲染无残留中文/键名
   + 阿拉伯语 RTL 镜像断言 + Intl 本地化格式。
   运行：node scripts/verify_m4.js （需先启动 uvicorn :8000） */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const BASE = process.env.DASH_BASE || "http://127.0.0.1:8000";
const ROOT = path.resolve(__dirname, "..");
const LOCALES = ["zh-CN", "en", "fr", "es", "pt", "ar", "th", "vi", "id"];
const BOARDS = ["home", "trans", "dub", "version", "review", "launch", "effect", "res", "alerts"];
const CJK = /[\u4e00-\u9fff]/;
const KEY_LEAK = /\b(?:app|nav|quality|filter|common|records|drawer|field|col|kpi|unit|chart|series|axis|funnel|mark|quad|tip|donut|role|dub|note|table|missing|alerts|alert|sync|enum|lang|drama|live|event|sim|entry|import|soft|toast)\.[a-zA-Z0-9_]+/;
const EMPTY_OK = new Set(["unit.count", "unit.item"]); // 英语等无量词语言允许空单位

let pass = 0, fail = 0;
function ok(name, cond, extra) {
  if (cond) { pass++; console.log("PASS " + name); }
  else { fail++; console.error("FAIL " + name + (extra ? "  → " + extra : "")); }
}

/* ---------- 1. 字典覆盖率 ---------- */
const dicts = {};
for (const lc of LOCALES) {
  dicts[lc] = JSON.parse(fs.readFileSync(path.join(ROOT, "frontend/i18n", lc + ".json"), "utf8"));
}
const zhKeys = Object.keys(dicts["zh-CN"]).sort();
for (const lc of LOCALES) {
  const ks = Object.keys(dicts[lc]).sort();
  const missing = zhKeys.filter(k => !(k in dicts[lc]));
  const extra = ks.filter(k => !(k in dicts["zh-CN"]));
  ok(`keys ${lc} (${ks.length})`, missing.length === 0 && extra.length === 0,
    "missing=" + missing.slice(0, 5).join(",") + " extra=" + extra.slice(0, 5).join(","));
  const empty = ks.filter(k => !EMPTY_OK.has(k) && String(dicts[lc][k]).trim() === "");
  ok(`values ${lc}`, empty.length === 0, empty.slice(0, 5).join(","));
}
/* 代码中使用的静态键全部存在 */
const usedKeys = new Set();
for (const f of ["i18n.js", "flags.js", "core.js", "charts.js", "boards.js", "live.js"]) {
  const s = fs.readFileSync(path.join(ROOT, "frontend/js", f), "utf8");
  for (const m of s.matchAll(/\b(?:tr|this\.t)\(\s*"([a-zA-Z0-9_.]+)"/g)) usedKeys.add(m[1]);
}
const html = fs.readFileSync(path.join(ROOT, "frontend/index.html"), "utf8");
for (const m of html.matchAll(/data-i18n(?:-html|-title|-aria)?="([a-zA-Z0-9_.]+)"/g)) usedKeys.add(m[1]);
const absent = [...usedKeys].filter(k => !k.endsWith(".") && !(k in dicts["zh-CN"]));
ok("code→dict coverage", absent.length === 0, absent.join(","));

/* ---------- DOM/ECharts 桩（与 smoke 同源，另捕获 setOption） ---------- */
class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.dataset = {};
    this.style = {}; this.hidden = false; this.textContent = "";
    this._html = ""; this.parentNode = null; this.className = "";
    this.offsetWidth = 600; this.scrollTop = 0; this.id = "";
    this.classList = { add() {}, remove() {}, toggle() {} };
  }
  set innerHTML(v) { this._html = String(v); this.children = []; }
  get innerHTML() { return this._html; }
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  addEventListener() {}
  setAttribute() {}
  querySelector() { return new El("div"); }
  querySelectorAll() { return []; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  prepend(c) { c.parentNode = this; this.children.unshift(c); return c; }
  insertBefore(n) { n.parentNode = this; this.children.push(n); return n; }
  remove() {
    if (this.parentNode) {
      const i = this.parentNode.children.indexOf(this);
      if (i >= 0) this.parentNode.children.splice(i, 1);
    }
  }
}
const byId = {};
function getEl(id) {
  const e = (byId[id] = byId[id] || new El("div"));
  e.id = id;
  if (!e.parentNode) e.parentNode = new El("div");
  return e;
}
const documentStub = {
  body: new El("body"), documentElement: new El("html"), title: "",
  querySelector(sel) { return sel.startsWith("#") ? getEl(sel.slice(1)) : new El("div"); },
  querySelectorAll() { return []; },
  getElementById: getEl,
  createElement(tag) { return new El(tag); },
  addEventListener() {},
};
const CSS_VARS = {
  "--brand": "#3D5BFF", "--brand2": "#19C2D8", "--ink": "#16233B", "--sub": "#5B6B85",
  "--line": "#DCE4F0", "--na": "#9AA7BC", "--ok": "#1F3A6E", "--warn": "#F59E0B",
  "--bad": "#E5484D", "--brand-soft": "rgba(61,91,255,.1)",
};
const captured = {};   // el.id → 最近一次 setOption
const echartsStub = {
  init(el) {
    return {
      setOption(opt) { captured[el.id || "?"] = opt; },
      on() {}, dispose() {}, isDisposed() { return false; }, resize() {},
    };
  },
  getInstanceByDom() { return null; },
  graphic: { LinearGradient: class { constructor(...a) { this.args = a; } }, clipRectByRect: r => r },
};
const sandbox = {
  document: documentStub,
  window: { addEventListener() {} },
  matchMedia: () => ({ matches: false }),
  getComputedStyle: () => ({ getPropertyValue: n => CSS_VARS[n] || "" }),
  performance: { now: () => 0 },
  requestAnimationFrame: () => {},
  setTimeout, clearTimeout, console, URLSearchParams, Intl,
  fetch: (u, o) => fetch(typeof u === "string" && u.startsWith("/") ? BASE + u : u, o),
  echarts: echartsStub,
  location: { hash: "", search: "" },
  history: { replaceState() {} },
  sessionStorage: { setItem() {}, getItem() { return null; } },
  localStorage: { setItem() {}, getItem() { return null; } },
};
sandbox.window.matchMedia = sandbox.matchMedia;
vm.createContext(sandbox);
for (const f of ["i18n.js", "flags.js", "core.js", "charts.js", "boards.js", "live.js"]) {
  vm.runInContext(fs.readFileSync(path.join(ROOT, "frontend/js", f), "utf8"), sandbox, { filename: f });
}
sandbox.__readJson = async p => JSON.parse(fs.readFileSync(path.join(ROOT, "frontend", p), "utf8"));
vm.runInContext("I18n.fetchJson = __readJson;", sandbox);

/* ---------- 主流程 ---------- */
(async () => {
  const meta = await (await fetch(BASE + "/api/meta")).json();
  const data = {};
  for (const b of BOARDS) data[b] = await (await fetch(BASE + "/api/dashboard/" + b)).json();
  const recs = await (await fetch(BASE + "/api/records?size=1")).json();
  const sampleRec = recs.rows[0];
  sandbox.__meta = meta;
  vm.runInContext("state.meta = __meta;", sandbox);

  /* 动态键族覆盖：kpi.{board}.{key} / enum.* / lang.* / drama.* / field.* / event.* / soft.* */
  const dynMissing = [];
  const need = k => { if (!(k in dicts["zh-CN"])) dynMissing.push(k); };
  for (const b of BOARDS) for (const k of data[b].kpis || []) {
    need(`kpi.${b}.${k.key}`);
    if (k.tip && k.key !== "last_sync") need(`kpi.${b}.${k.key}.tip`);
  }
  const enumVals = new Set([
    ...Object.entries(meta.enums).filter(([k]) => k !== "lang_codes").flatMap(([, v]) => v), "是", "否",
    ...meta.markets, ...meta.dramas.map(d => d.genre),
    ...(data.alerts.charts.anomalies || []).map(x => x.anomaly_type),
    ...(data.effect.charts.topics || []).map(x => x.topic),
    ...(data.effect.charts.title_words || []).map(x => x.word),
    "high", "medium", "low", "open", "accepted", "in_progress", "closed", "rejected", "transferred",
    "import", "manual", "api", "simulator", "数据源未接入", "尚无同步记录",
  ]);
  for (const v of enumVals) if (v) need("enum." + v);
  for (const l of meta.languages) need("lang." + l.lang_code);
  for (const d of meta.dramas) need("drama." + d.drama_id);
  for (const f of ["record_id","stat_date","drama_id","drama_name","genre","lang_code","lang_name","market","currency","episode","version_id","inbound_date","planned_launch_date","actual_launch_date","cycle_days","supplier_id","translator_id","dubber_id","trans_words","dub_minutes","labor_hours","outsource_cost","episode_cost","trans_result","rework_rounds","dub_result","review_status","reject_reason","review_hours","launch_status","viewers","complete_viewers","payers","revenue","comments","sentiment","delay_minutes","anomaly_type","anomaly_flag"]) need("field." + f);
  for (const e of ["effect", "launch", "review", "accept"]) need("event." + e);
  for (const s of ["date_order","reject_reason_missing","launch_without_pass","payers_gt_viewers","complete_gt_viewers","cycle_mismatch","version_id_mismatch"]) need("soft." + s);
  ok("dynamic key families", dynMissing.length === 0, dynMissing.slice(0, 8).join(","));

  /* 9 语言 × 9 看板 + 筛选栏/明细/抽屉/录入表单/实时区 渲染扫描 */
  for (const lc of LOCALES) {
    await vm.runInContext(`I18n.setLocale(${JSON.stringify(lc)}, true)`, sandbox);
    const problems = [];
    const scan = (label, raw) => {
      if (lc === "zh-CN") return;                    // 中文界面本身含中文
      /* value/data-v 属性是 API 契约数据值（中文枚举原值），非显示文本，剥离后再扫描；
         「模拟数据」为工作簿表名契约字面量（导入器按此名取表），同例剥离 */
      const htmlStr = String(raw).replace(/\s(?:value|data-v)="[^"]*"/g, "")
        .replace(/「模拟数据」/g, "")
        .replace(/<!--fmt-contract-->[\s\S]*?<!--\/fmt-contract-->/g, "");
      const cjk = CJK.exec(htmlStr);
      if (cjk) problems.push(`${label}: 残留中文 “…${htmlStr.slice(Math.max(0, cjk.index - 12), cjk.index + 12)}…”`);
      const leak = KEY_LEAK.exec(htmlStr);
      if (leak) problems.push(`${label}: 残留键名 ${leak[0]}`);
    };
    for (const b of BOARDS) {
      sandbox.__board = b; sandbox.__data = data[b];
      for (const k of Object.keys(captured)) delete captured[k];
      vm.runInContext(`state.board = __board; Charts.disposeAll();
        renderKpis(__data.kpis); Boards.render(__board, __data);
        renderFilterBar(); renderChips();`, sandbox);
      scan(`${lc}/${b}/kpis`, getEl("kpis").innerHTML);
      scan(`${lc}/${b}/charts`, getEl("charts").innerHTML);
      scan(`${lc}/${b}/tables`, getEl("tables").innerHTML);
      /* 关键词云为 DOM 渲染（不在 ECharts option 内），单独扫描词与提示的源语言残留 */
      if (b === "effect") scan(`${lc}/effect/wordcloud`, getEl("c-wordcloud").innerHTML);
      for (const [id, opt] of Object.entries(captured)) {
        scan(`${lc}/${b}/opt:${id}`, JSON.stringify(opt));
      }
    }
    scan(`${lc}/filterbar`, getEl("filterbar").innerHTML);
    scan(`${lc}/chips`, getEl("chips").innerHTML);
    await vm.runInContext("loadRecords()", sandbox);
    scan(`${lc}/records`, getEl("records-explorer").innerHTML);
    sandbox.__rid = sampleRec.record_id;
    await vm.runInContext("openRecord(__rid)", sandbox);
    scan(`${lc}/drawer-record`, getEl("drawer").innerHTML);
    vm.runInContext("Live.openEntry()", sandbox);
    scan(`${lc}/drawer-entry`, getEl("drawer").innerHTML);
    sandbox.__rec = sampleRec;
    vm.runInContext("Live.openEdit(__rec)", sandbox);
    scan(`${lc}/drawer-edit`, getEl("drawer").innerHTML);
    await vm.runInContext("Live.openImport()", sandbox);
    scan(`${lc}/drawer-import`, getEl("drawer").innerHTML);
    sandbox.__rec = sampleRec;
    vm.runInContext(`Live.panelItems = []; Live.tickerItems = [];
      document.querySelector("#stream-list").innerHTML = "";
      Live.pushPanel(__rec, "simulator"); Live.renderTicker();
      clearTimeout(Live.tickerTimer);`, sandbox);
    for (const ch of getEl("stream-list").children) scan(`${lc}/stream-item`, ch.innerHTML);
    scan(`${lc}/ticker`, getEl("ticker-track").innerHTML);
    ok(`render ${lc} (9 boards + drawer + entry + live)`, problems.length === 0, problems.slice(0, 4).join(" | "));
  }
  const missingKeys = vm.runInContext("[...I18n.missing]", sandbox);
  ok("no missing i18n keys at runtime", missingKeys.length === 0, missingKeys.slice(0, 8).join(","));

  /* RTL（ar）：html dir + ECharts 镜像（§9.4） */
  await vm.runInContext(`I18n.setLocale("ar", true)`, sandbox);
  ok("ar html[dir=rtl]", documentStub.documentElement.dir === "rtl");
  sandbox.__data = data.home;
  vm.runInContext(`state.board = "home"; Charts.disposeAll(); Boards.render("home", __data);`, sandbox);
  const roi = captured["c-langroi"];
  ok("ar hbar yAxis→right", roi && roi.yAxis && roi.yAxis.position === "right");
  ok("ar hbar xAxis inverse", roi && roi.xAxis && roi.xAxis.inverse === true);
  ok("ar hbar label→left", roi && roi.series[0].label.position === "left");
  sandbox.__data = data.version;
  vm.runInContext(`state.board = "version"; Charts.disposeAll(); Boards.render("version", __data);`, sandbox);
  const cover = captured["c-cover"];
  ok("ar donut legend→left", cover && cover.legend && cover.legend.left === 6);
  const gantt = captured["c-gantt"];
  ok("ar gantt yAxis→right", gantt && gantt.yAxis && gantt.yAxis.position === "right");
  await vm.runInContext(`I18n.setLocale("zh-CN", true)`, sandbox);
  ok("zh html[dir=ltr] restored", documentStub.documentElement.dir === "ltr");

  /* 散点自动缩放（§6.2②/§6.8②）：轴 zoom 至数据范围且均值线在视野内，率值轴 ≤1 */
  const inRange = (opt, ax) => opt.series[0].data.every(d => {
    const v = d.value[ax === "x" ? 0 : 1], a = opt[ax + "Axis"];
    return v >= a.min - 1e-9 && v <= a.max + 1e-9;
  });
  const marksIn = opt => opt.series[0].markLine.data.every(m =>
    m.xAxis != null ? (m.xAxis >= opt.xAxis.min && m.xAxis <= opt.xAxis.max)
                    : (m.yAxis >= opt.yAxis.min && m.yAxis <= opt.yAxis.max));
  sandbox.__data = data.trans;
  vm.runInContext(`state.board = "trans"; Charts.disposeAll(); Boards.render("trans", __data);`, sandbox);
  const sc = captured["c-scatter"];
  ok("scatter auto-zoom trans (non-zero origin, marks inside)", !!sc && sc.xAxis.min > 0 && sc.yAxis.min > 0 && sc.yAxis.max <= 1 && inRange(sc, "x") && inRange(sc, "y") && marksIn(sc));
  sandbox.__data = data.res;
  vm.runInContext(`state.board = "res"; Charts.disposeAll(); Boards.render("res", __data);`, sandbox);
  const sq = captured["c-quad"];
  ok("scatter auto-zoom res (pct axes zoomed, marks inside)", !!sq && sq.xAxis.min > 0.5 && sq.yAxis.min > 0.5 && sq.xAxis.max <= 1 && sq.yAxis.max <= 1 && inRange(sq, "x") && inRange(sq, "y") && marksIn(sq));

  /* Intl 本地化格式（§9.3） */
  const nf = lc => new Intl.NumberFormat(lc, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(12345.6);
  ok("Intl number en≠fr", nf("en") !== nf("fr"), `${nf("en")} vs ${nf("fr")}`);
  const money = lc => new Intl.NumberFormat(lc, { style: "currency", currency: "CNY", maximumFractionDigits: 0 }).format(1234);
  ok("Intl CNY zh≠ar", money("zh-CN") !== money("ar"), `${money("zh-CN")} vs ${money("ar")}`);
  sandbox.__v = 12345.6;
  await vm.runInContext(`I18n.setLocale("fr", true)`, sandbox);
  const frNum = vm.runInContext("fmtNum(__v, 1)", sandbox);
  ok("fmtNum follows locale", frNum === nf("fr"), frNum);
  await vm.runInContext(`I18n.setLocale("zh-CN", true)`, sandbox);

  console.log(fail ? `VERIFY M4 FAILED (${fail}/${pass + fail})` : `VERIFY M4 ALL PASS (${pass})`);
  process.exit(fail ? 1 : 0);
})().catch(err => { console.error("VERIFY M4 ERROR:", err); process.exit(1); });