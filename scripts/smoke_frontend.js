/* M2 前端渲染冒烟：轻量 DOM/ECharts 桩 + 真实 API 数据，
   在 Node 中执行 core.js / charts.js / boards.js 的九看板渲染路径。
   运行：node scripts/smoke_frontend.js （需先启动 uvicorn :8000） */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const BASE = process.env.DASH_BASE || "http://127.0.0.1:8000";
const ROOT = path.resolve(__dirname, "..");

class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.dataset = {};
    this.style = {}; this.hidden = false; this.textContent = "";
    this._html = ""; this.parentNode = null; this.className = "";
    this.offsetWidth = 600; this.scrollTop = 0;
    this.classList = { add() {}, remove() {}, toggle() {} };
  }
  set innerHTML(v) { this._html = String(v); }
  get innerHTML() { return this._html; }
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  addEventListener() {}
  querySelector() { return new El("div"); }
  querySelectorAll() { return []; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  prepend(c) { c.parentNode = this; this.children.unshift(c); return c; }
  insertBefore(n, ref) { n.parentNode = this; this.children.push(n); return n; }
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
  if (!e.parentNode) e.parentNode = new El("div"); // 模拟真实 DOM 中卡片父节点
  return e;
}
const documentStub = {
  body: new El("body"),
  documentElement: new El("html"),
  title: "",
  querySelector(sel) {
    if (sel.startsWith("#")) return getEl(sel.slice(1));
    return new El("div");
  },
  querySelectorAll() { return []; },
  getElementById(id) { return getEl(id); },
  createElement(tag) { return new El(tag); },
  addEventListener() {},
};
const CSS_VARS = {
  "--brand": "#3D5BFF", "--brand2": "#19C2D8", "--ink": "#16233B", "--sub": "#5B6B85",
  "--line": "#DCE4F0", "--na": "#9AA7BC", "--ok": "#1F3A6E", "--warn": "#F59E0B",
  "--bad": "#E5484D", "--brand-soft": "rgba(61,91,255,.1)",
};
let setOptionCount = 0;
const echartsStub = {
  init(el) {
    return {
      setOption(opt) {
        if (!opt || typeof opt !== "object") throw new Error("bad option");
        setOptionCount++;
      },
      on() {}, dispose() {}, isDisposed() { return false; }, resize() {},
    };
  },
  getInstanceByDom() { return null; },
  graphic: {
    LinearGradient: class { constructor(...a) { this.args = a; } },
    clipRectByRect: (r) => r,
  },
};
const sandbox = {
  document: documentStub,
  window: { addEventListener() {} },
  matchMedia: () => ({ matches: false }),
  getComputedStyle: () => ({ getPropertyValue: n => CSS_VARS[n] || "" }),
  performance: { now: () => 0 },
  requestAnimationFrame: () => {},
  setTimeout, clearTimeout, console, URLSearchParams, Intl, fetch,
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

(async () => {
  const boards = ["home", "trans", "dub", "version", "review", "launch", "effect", "res", "alerts"];
  let fail = 0;
  // M4：加载 zh-CN 字典（文件系统直读，模拟浏览器 fetch i18n/*.json）
  try {
    sandbox.__readJson = async p => JSON.parse(fs.readFileSync(path.join(ROOT, "frontend", p), "utf8"));
    await vm.runInContext(`I18n.fetchJson = __readJson; I18n.init()`, sandbox);
    console.log("I18N init OK (locale=" + vm.runInContext("I18n.locale", sandbox) + ")");
  } catch (err) { fail++; console.error("I18N FAIL:", err.message); }
  for (const b of boards) {
    try {
      const res = await fetch(`${BASE}/api/dashboard/${b}`);
      const data = await res.json();
      sandbox.__board = b; sandbox.__data = data;
      vm.runInContext("state.board = __board; renderKpis(__data.kpis); Boards.render(__board, __data);", sandbox);
      console.log(`RENDER ${b.padEnd(8)} OK  (charts setOption 累计 ${setOptionCount})`);
    } catch (err) {
      fail++;
      console.error(`RENDER ${b} FAIL: ${err.message}`);
    }
  }
  // 筛选联动路径：toggleFilter + chip 渲染 + openVersion 解析
  try {
    vm.runInContext(`state.meta = { languages: [], markets: [], dramas: [], suppliers: [],
      enums: { launch_statuses: [], review_statuses: [] }, date_range: { min: "2026-11-01", max: "2026-11-30" } };
      toggleFilter("lang", "AR"); renderChips();
      if (!state.filters.lang.includes("AR")) throw new Error("toggleFilter 未生效");
      toggleFilter("lang", "AR");
      if (state.filters.lang.includes("AR")) throw new Error("toggleFilter 取消未生效");`, sandbox);
    console.log("FILTER toggle/chips OK");
  } catch (err) { fail++; console.error("FILTER FAIL:", err.message); }
  // M3 实时链路：滚动面板 / 跑马灯 / 筛选匹配（不建立真实 SSE 连接）
  try {
    vm.runInContext(`
      const recIn = { record_id:"R90001", stat_date:"2026-11-15", drama_id:"D01", lang_code:"AR",
        market:"MENA", episode:3, version_id:"D01-AR-03", viewers:1200, revenue:88.5,
        launch_status:"按期上线", review_status:"通过", anomaly_flag:"否", supplier_id:"S01" };
      const recOut = { ...recIn, record_id:"R90002", stat_date:"2026-12-07", version_id:"D01-AR-04" };
      if (!Live.matchesFilters(recIn)) throw new Error("matchesFilters 误判窗口内记录");
      if (Live.matchesFilters(recOut)) throw new Error("matchesFilters 误判窗口外记录");
      Live.handleRecord(recIn, "simulator", 1);
      Live.handleRecord(recOut, "simulator", 2);
      clearTimeout(Live.refreshTimer); clearTimeout(Live.tickerTimer);
      const list = document.querySelector("#stream-list");
      if (list.children.length !== 2) throw new Error("面板条数错误: " + list.children.length);
      if (!list.children[0].className.includes("dim")) throw new Error("窗口外记录未淡显");
      if (Live.eventType(recIn) !== "effect") throw new Error("事件类型判定错误");
      Live.renderTicker();
      if (Live.tickerItems.length !== 2) throw new Error("跑马灯条数错误");
      for (let i = 0; i < 60; i++) Live.pushPanel({ ...recIn, record_id:"X"+i }, "api");
      if (list.children.length !== 50) throw new Error("面板未截断到 50: " + list.children.length);
      for (let i = 0; i < 30; i++) Live.pushTicker({ ...recIn, record_id:"Y"+i });
      clearTimeout(Live.tickerTimer);
      if (Live.tickerItems.length !== 20) throw new Error("跑马灯未截断到 20");`, sandbox);
    console.log("LIVE panel/ticker/filters OK");
  } catch (err) { fail++; console.error("LIVE FAIL:", err.message); }
  // 堆叠层级回归：backdrop-filter 使筛选栏/卡片各自成堆叠上下文，
  // 弹层 z-index 跨不出父上下文，故筛选栏整体层级必须介于 ticker 与 topbar 之间
  try {
    const css = fs.readFileSync(path.join(ROOT, "frontend", "css", "app.css"), "utf8");
    const rule = sel => {
      const m = css.match(new RegExp(sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\s*\\{([^}]*)\\}"));
      if (!m) throw new Error("缺少规则 " + sel);
      return m[1];
    };
    const z = (body, sel) => {
      const m = body.match(/z-index:\s*(\d+)/);
      if (!m) throw new Error(sel + " 缺少 z-index");
      return +m[1];
    };
    const fb = rule("#filterbar"), pop = rule(".ms-pop");
    if (!/position:\s*(relative|absolute|fixed|sticky)/.test(fb))
      throw new Error("#filterbar 需定位才能让 z-index 生效");
    if (!/position:\s*absolute/.test(pop) || z(pop, ".ms-pop") <= 0)
      throw new Error(".ms-pop 需绝对定位且正 z-index");
    const zf = z(fb, "#filterbar"), zt = z(rule("#topbar"), "#topbar"), zk = z(rule("#ticker"), "#ticker");
    if (!(zk < zf && zf < zt))
      throw new Error(`层级序错误 ticker(${zk}) < filterbar(${zf}) < topbar(${zt})`);
    console.log(`STACK filterbar z=${zf} (ticker ${zk} < ${zf} < topbar ${zt}) OK`);
  } catch (err) { fail++; console.error("STACK FAIL:", err.message); }
  console.log(fail ? `SMOKE FAILED (${fail})` : "SMOKE ALL PASS");
  process.exit(fail ? 1 : 0);
})();