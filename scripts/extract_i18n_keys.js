/* 提取代码中使用的静态 i18n 键（辅助字典编写/覆盖率校验） */
"use strict";
const fs = require("fs");
const path = require("path");
const ROOT = path.resolve(__dirname, "..");
const files = ["core", "charts", "boards", "live", "i18n", "flags"].map(f => path.join(ROOT, "frontend/js", f + ".js"));
const keys = new Set();
for (const f of files) {
  const s = fs.readFileSync(f, "utf8");
  for (const m of s.matchAll(/\btr\(\s*"([a-zA-Z0-9_.]+)"/g)) keys.add(m[1]);
}
const html = fs.readFileSync(path.join(ROOT, "frontend/index.html"), "utf8");
for (const m of html.matchAll(/data-i18n(?:-html|-title|-aria)?="([a-zA-Z0-9_.]+)"/g)) keys.add(m[1]);
console.log([...keys].sort().join("\n"));
console.log("TOTAL", keys.size);