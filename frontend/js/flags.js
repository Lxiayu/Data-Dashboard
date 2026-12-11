/* ============================================================
   flags.js — 语种国旗标识（纯显示层）
   映射依据 fact_record.market 列：EN=美国 ES=墨西哥 FR=法国 PT=巴西
   AR=沙特阿拉伯 TH=泰国 ID=印度尼西亚 VI=越南。
   Windows 的 Segoe UI Emoji 不含国旗字形（emoji 国旗会退化为字母），
   故用内嵌 SVG（data URI，离线可用）+ ECharts rich text 渲染。
   关键约束：类目轴 data / series name 保持纯语种代码（点击下钻用
   p.name 设全局筛选），国旗只经 axisLabel.formatter / legend.formatter
   与 tooltip HTML 注入，不污染任何数据契约。
   ============================================================ */
"use strict";

const Flags = (() => {
  const W = 18, H = 12;                       // 显示尺寸（3:2）
  /* 五角星 polygon 点串（外接圆半径 r，内接 0.382r） */
  function star(cx, cy, r, fill) {
    const pts = [];
    for (let i = 0; i < 10; i++) {
      const a = (-90 + i * 36) * Math.PI / 180, rr = i % 2 === 0 ? r : r * 0.382;
      pts.push((cx + rr * Math.cos(a)).toFixed(2) + "," + (cy + rr * Math.sin(a)).toFixed(2));
    }
    return `<polygon points="${pts.join(" ")}" fill="${fill}"/>`;
  }
  const rect = (x, y, w, h, fill) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}"/>`;
  /* 统一外壳：60×40 viewBox + 发丝边框（保证白底旗在浅色卡片上可见） */
  const svg = body =>
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 40" width="60" height="40">${body}` +
    `<rect x="0.5" y="0.5" width="59" height="39" fill="none" stroke="#000" stroke-opacity="0.18"/></svg>`;
  const uri = s => "data:image/svg+xml;charset=UTF-8," + encodeURIComponent(s);

  /* EN → 美国：13 道红白条纹 + 蓝色星区 */
  let us = "";
  for (let i = 0; i < 13; i++) us += rect(0, +(i * 40 / 13).toFixed(2), 60, +(40 / 13).toFixed(2), i % 2 === 0 ? "#B22234" : "#FFFFFF");
  us += rect(0, 0, 24, 21.54, "#3C3B6E");
  for (let r = 0; r < 4; r++) for (let c = 0; c < 5; c++) us += star(3 + c * 4.5, 3 + r * 5, 1.6, "#FFFFFF");
  /* ES → 墨西哥：绿白红竖三等分 + 中央国徽（小尺寸简化） */
  const mx = rect(0, 0, 20, 40, "#006847") + rect(20, 0, 20, 40, "#FFFFFF") + rect(40, 0, 20, 40, "#CE1126") +
    `<circle cx="30" cy="19" r="4.2" fill="#9A7B4F"/><path d="M25 23q5 4 10 0" stroke="#006847" stroke-width="1.6" fill="none"/>`;
  /* FR → 法国：蓝白红竖三等分 */
  const fr = rect(0, 0, 20, 40, "#0055A4") + rect(20, 0, 20, 40, "#FFFFFF") + rect(40, 0, 20, 40, "#EF4135");
  /* PT → 巴西：绿底 + 黄色菱形 + 蓝色天球仪（白色绶带简化） */
  const br = rect(0, 0, 60, 40, "#009C3B") +
    `<polygon points="30,4 56,20 30,36 4,20" fill="#FFDF00"/>` +
    `<circle cx="30" cy="20" r="8" fill="#002776"/>` +
    `<path d="M22.6 18.6q7.4-2.6 14.8 1.2" stroke="#FFFFFF" stroke-width="1.8" fill="none"/>` +
    star(27, 24, 1, "#FFFFFF") + star(33, 23, 0.8, "#FFFFFF") + star(30, 15.5, 0.8, "#FFFFFF");
  /* AR → 沙特阿拉伯：绿底 + 白色清真言 + 宝刀（Tahoma 含阿拉伯字形） */
  const sa = rect(0, 0, 60, 40, "#006C35") +
    `<text x="30" y="16" font-size="6.5" fill="#FFFFFF" text-anchor="middle" font-family="Tahoma,'Segoe UI',sans-serif">لا إله إلا الله محمد رسول الله</text>` +
    rect(13, 26, 30, 2, "#FFFFFF") + rect(43, 25, 3, 4, "#FFFFFF") + rect(46, 26, 3, 2, "#FFFFFF");
  /* TH → 泰国：红白蓝白红 1:1:2:1:1 */
  const th = rect(0, 0, 60, 6.67, "#A51931") + rect(0, 6.67, 60, 6.67, "#F4F5F8") +
    rect(0, 13.34, 60, 13.32, "#2D2A4A") + rect(0, 26.66, 60, 6.67, "#F4F5F8") + rect(0, 33.33, 60, 6.67, "#A51931");
  /* ID → 印度尼西亚：上红下白 */
  const id = rect(0, 0, 60, 20, "#CE1126") + rect(0, 20, 60, 20, "#FFFFFF");
  /* VI → 越南：红底黄星 */
  const vn = rect(0, 0, 60, 40, "#DA251D") + star(30, 20, 12, "#FFFF00");

  const SVG = { EN: svg(us), ES: svg(mx), FR: svg(fr), PT: svg(br), AR: svg(sa), TH: svg(th), ID: svg(id), VI: svg(vn) };
  const URI = {};
  const rich = {};
  for (const k of Object.keys(SVG)) {
    URI[k] = uri(SVG[k]);
    rich["flag_" + k] = {
      backgroundColor: { image: URI[k], width: W, height: H },
      width: W, height: H, align: "center", verticalAlign: "middle",
    };
  }
  const has = c => Object.prototype.hasOwnProperty.call(SVG, c);
  /* 轴标签/图例：rich 占位符 + 原代码（非语种值原样返回） */
  const fmt = v => has(v) ? `{flag_${v}|} ${v}` : v;
  /* tooltip HTML：内嵌 img + 原代码 */
  const tip = v => has(v)
    ? `<img src="${URI[v]}" width="${W}" height="${H}" alt="" style="vertical-align:-2px;margin-right:5px">${v}`
    : v;
  return { W, H, rich, fmt, tip, has };
})();
