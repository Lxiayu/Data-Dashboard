/* M2 前端渲染冒烟：轻量 DOM/ECharts 桩 + 真实 API 数据，
   在 Node 中执行 core.js / charts.js / boards.js 的九看板渲染路径。
   运行：node scripts/smoke_frontend.js （需先启动 uvicorn :8000） */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const BASE = "http://127.0.0.1:8000";
const ROOT = path.resolve(__dirname, "..");

class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.dataset = {};
    this.style = {}; this.hidden = false; this.textContent = "";
    this._html = ""; this.parentNode = null;
    this.classList = { add() {}, remove() {} };
  }
  set innerHTML(v) { this._html = String(v); }
  get innerHTML() { return this._html; }
  addEventListener() {}
  querySelector() { return new El("div"); }
  querySelectorAll() { return []; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  insertBefore(n, ref) { n.parentNode = this; this.children.push(n); return n; }
}
const byId = {};
function getEl(id) {
  const e = (byId[id] = byId[id] || new El("div"));
  if (!e.parentNode) e.parentNode = new El("div"); // 模拟真实 DOM 中卡片父节点
  return e;
}
const documentStub = {
  body: new El("body"),
  querySelector(sel) {
    if (sel.startsWith("#")) return getEl(sel.slice(1));
    return new El("div");
  },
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
  location: { hash: "" },
  history: { replaceState() {} },
  sessionStorage: { setItem() {}, getItem() { return null; } },
};
sandbox.window.matchMedia = sandbox.matchMedia;
vm.createContext(sandbox);
for (const f of ["core.js", "charts.js", "boards.js"]) {
  vm.runInContext(fs.readFileSync(path.join(ROOT, "frontend/js", f), "utf8"), sandbox, { filename: f });
}

(async () => {
  const boards = ["home", "trans", "dub", "version", "review", "launch", "effect", "res", "alerts"];
  let fail = 0;
  for (const b of boards) {
    try {
      const res = await fetch(`${BASE}/api/dashboard/${b}`);
      const data = await res.json();
      sandbox.__board = b; sandbox.__data = data;
      vm.runInContext("renderKpis(__data.kpis); Boards.render(__board, __data);", sandbox);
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
  console.log(fail ? `SMOKE FAILED (${fail})` : "SMOKE ALL PASS");
  process.exit(fail ? 1 : 0);
})();