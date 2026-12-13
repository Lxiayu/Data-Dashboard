/* 前端缓存正确性验收（stale-while-revalidate 不得显示错误数据）：
   在 Node vm 沙箱执行真实 core.js，fetch 桩可注入"服务端新响应"/延迟，
   验证：切回先渲染旧值但后台校验后必然更新为真值；过期响应丢弃；
   筛选串键隔离；语言切换强制重绘。不写数据库。
   运行：node scripts/verify_cache_client.js （需先启动 uvicorn :8000） */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const BASE = process.env.DASH_BASE || "http://127.0.0.1:8000";
const ROOT = path.resolve(__dirname, "..");
const RESULTS = [];
const check = (name, ok, detail = "") => {
  RESULTS.push([name, ok]);
  console.log(`  [${ok ? "PASS" : "FAIL"}] ${name}` + (detail ? `  (${detail})` : ""));
};
const settle = ms => new Promise(r => setTimeout(r, Math.round(ms * 1.5)));  // 并行负载留余量
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);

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
  insertBefore(n) { this.children.push(n); return n; }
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
const CSS_VARS = { "--brand": "#3D5BFF", "--brand2": "#19C2D8", "--ink": "#16233B",
  "--sub": "#5B6B85", "--line": "#DCE4F0", "--na": "#9AA7BC", "--ok": "#1F3A6E",
  "--warn": "#F59E0B", "--bad": "#E5484D", "--brand-soft": "rgba(61,91,255,.1)" };
const echartsStub = {
  init() { return { setOption() {}, on() {}, dispose() {}, isDisposed() { return false; }, resize() {} }; },
  getInstanceByDom() { return null; },
  graphic: { LinearGradient: class { constructor(...a) { this.args = a; } }, clipRectByRect: r => r },
};
/* fetch 桩：相对路径补 BASE；home 看板可注入覆盖响应/延迟（模拟服务端数据变化） */
let homeOverride = null, homeDelay = 0;
const realFetch = fetch;
async function stubFetch(url, opts) {
  const u = String(url);
  if (u.includes("/api/dashboard/home")) {
    if (homeDelay) await settle(homeDelay);
    if (homeOverride) return { ok: true, json: async () => homeOverride };
  }
  return realFetch(BASE + u, opts);
}
const sandbox = {
  document: documentStub,
  window: { addEventListener() {} },
  matchMedia: () => ({ matches: false }),
  getComputedStyle: () => ({ getPropertyValue: n => CSS_VARS[n] || "" }),
  performance: { now: () => 0 },
  requestAnimationFrame: () => {},
  setTimeout, clearTimeout, console, URLSearchParams, Intl,
  fetch: stubFetch,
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
const run = code => vm.runInContext(code, sandbox);
const freshHome = async (qs = "") =>
  (await realFetch(BASE + "/api/dashboard/home" + qs)).json();
(async () => {
  sandbox.__readJson = async p => JSON.parse(fs.readFileSync(path.join(ROOT, "frontend", p), "utf8"));
  await run("I18n.fetchJson = __readJson; I18n.init()");
  const Q = "?d1=2026-11-01&d2=2026-11-30";

  console.log("== 1 首屏与切回：缓存渲染后必须收敛到服务端真值 ==");
  await run("loadBoard()");
  const v1 = await freshHome(Q);
  check("首屏 state.data == 服务端真值", eq(run("state.data"), v1));
  run("setBoard('trans')"); await settle(500);
  run("setBoard('home')");
  check("切回立即渲染缓存（旧画面不白屏）", eq(run("state.data"), v1));
  await settle(500);
  check("切回后台校验后仍 == 真值", eq(run("state.data"), await freshHome(Q)));

  console.log("== 2 服务端数据变化：SWR 先旧后新，最终必须正确 ==");
  homeOverride = JSON.parse(JSON.stringify(v1));
  homeOverride.kpis[0].value = 0.5;
  homeOverride.charts.funnel[0] += 7;
  run("setBoard('trans')"); await settle(500);
  run("setBoard('home')");
  check("变化后切回：瞬时仍为旧缓存（SWR 语义）", eq(run("state.data"), v1));
  await settle(500);
  check("后台校验后更新为新真值", eq(run("state.data"), homeOverride));
  homeOverride = null;
  run("setBoard('trans')"); await settle(500);
  run("setBoard('home')");
  check("再次切回瞬时为上次缓存", eq(run("state.data.kpis")[0].value, 0.5));
  await settle(500);
  check("服务端还原后缓存自愈 == 真值", eq(run("state.data"), await freshHome(Q)));

  console.log("== 3 过期响应丢弃 / 筛选串键 / 语言强制重绘 ==");
  homeDelay = 400;
  run("state.board='home'; loadBoard()");
  run("setBoard('trans')");
  await settle(900);
  check("快速切换：迟到的 home 响应不得覆盖 trans 画面", run("state.data.module") === "trans");
  homeDelay = 0;
  run("setBoard('home')"); await settle(500);
  run("state.filters.lang=['ID']; applyFilters()"); await settle(500);
  const idData = await (await realFetch(BASE + "/api/dashboard/home" + Q + "&lang=ID")).json();
  check("lang=ID 画面 == 该筛选真值", eq(run("state.data"), idData));
  run("state.filters.lang=[]; applyFilters()");
  check("取消筛选瞬时渲染默认键缓存（不串 ID 数据）", eq(run("state.data.filters.lang"), []));
  await settle(500);
  check("取消筛选后 == 默认真值", eq(run("state.data"), await freshHome(Q)));
  const zhLabel = run("tr('kpi.home.readiness')");
  sandbox.__meta = await (await realFetch(BASE + "/api/meta")).json();
  run("state.meta = __meta");
  run("I18n.setLocale('en')"); await settle(600);
  const enLabel = run("tr('kpi.home.readiness')");
  const html = getEl("kpis").innerHTML;
  check("语言切换强制重绘：KPI 标签为 en 且无 zh 残留",
    html.includes(enLabel) && !html.includes(zhLabel), `${zhLabel} → ${enLabel}`);
  check("语言切换后数据仍 == 真值", eq(run("state.data"), await freshHome(Q)));

  const failed = RESULTS.filter(r => !r[1]);
  console.log(failed.length ? `\nCLIENT CACHE FAILED (${failed.length}/${RESULTS.length})`
    : `\nCLIENT CACHE ALL PASS (${RESULTS.length})`);
  process.exit(failed.length ? 1 : 0);
})().catch(e => { console.error("CLIENT CACHE ERROR:", e); process.exit(1); });