/* 国旗显示层验收：node 直跑 vendored ECharts SSR（svg renderer），
   断言 8 面语种国旗以 <image href="data:image/svg+xml…"> 进入轴标签/图例，
   且类目 data / 非语种值不被显示层污染。运行：node scripts/verify_flags.js */
"use strict";
const fs = require("fs"), path = require("path"), vm = require("vm"), os = require("os");
const ROOT = path.resolve(__dirname, "..");
const echarts = require(path.join(ROOT, "frontend/vendor/echarts.min.js"));
const sandbox = { Math, Object, encodeURIComponent, console };
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(ROOT, "frontend/js/flags.js"), "utf8"), sandbox);
const Flags = vm.runInContext("Flags", sandbox);
const langs = ["EN", "ES", "FR", "PT", "AR", "TH", "ID", "VI"];
let fail = 0;
const ck = (name, ok) => { console.log((ok ? "PASS " : "FAIL ") + name); if (!ok) fail++; };

ck("非语种值原样返回", Flags.fmt("S01") === "S01" && Flags.fmt("一次通过") === "一次通过");
ck("语种类目 data 不被污染（fmt 仅显示层）", langs.every(l => Flags.fmt(l) === `{flag_${l}|} ${l}`));

const chart = echarts.init(null, null, { renderer: "svg", ssr: true, width: 640, height: 420 });
chart.setOption({
  xAxis: { type: "value" },
  yAxis: { type: "category", data: langs, axisLabel: { formatter: Flags.fmt, rich: Flags.rich } },
  series: [{ type: "bar", data: [204.4, 168.5, 151.2, 139.8, 116.4, 95.9, 77.5, 76.9] }],
});
const svg = chart.renderToSVGString();
const uris = [...svg.matchAll(/href="data:image\/svg\+xml[^"]*"/g)].map(m => m[0]);
ck("轴标签 8 个 <image>", (svg.match(/<image/g) || []).length === 8);
ck("8 面国旗 URI 互不相同", new Set(uris).size === 8);
fs.writeFileSync(path.join(os.tmpdir(), "flag_ssr_proof.svg"), svg);

const c2 = echarts.init(null, null, { renderer: "svg", ssr: true, width: 640, height: 420 });
c2.setOption({
  legend: { textStyle: { rich: Flags.rich }, formatter: Flags.fmt },
  series: [{ type: "pie", data: langs.map(l => ({ name: l, value: 1 })) }],
});
const svg2 = c2.renderToSVGString();
ck("环图图例 8 个 <image>", (svg2.match(/<image/g) || []).length === 8);
ck("tooltip HTML 含 img", Flags.tip("EN").startsWith("<img ") && Flags.tip("S01") === "S01");
console.log(fail ? `VERIFY FLAGS FAILED (${fail})` : "VERIFY FLAGS ALL PASS (6)");
process.exit(fail ? 1 : 0);
