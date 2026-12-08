/* ============================================================
   i18n.js — M4 九语言界面引擎（设计文档 §9）
   - 9 种界面语言（zh-CN/en/fr/es/pt/ar/th/vi/id），ar 为 RTL；
   - ?lang= 参数覆盖 > localStorage 持久化 > 默认 zh-CN；
   - 切换即时生效不刷新页面；缺失键回退 en 字典并控制台告警；
   - tr(key, params) 模板插值；te(value) 业务枚举翻译；
   - 界面语言与数据语种筛选相互独立（§9.6）。
   注意：翻译函数命名 tr 而非 t，避免与 boards/charts 内
   局部主题变量 t = Charts.theme() 遮蔽冲突。
   ============================================================ */
"use strict";

const I18N_LOCALES = [
  { code: "zh-CN", name: "简体中文",        dir: "ltr" },
  { code: "en",    name: "English",         dir: "ltr" },
  { code: "fr",    name: "Français",        dir: "ltr" },
  { code: "es",    name: "Español",         dir: "ltr" },
  { code: "pt",    name: "Português",       dir: "ltr" },
  { code: "ar",    name: "العربية",         dir: "rtl" },
  { code: "th",    name: "ไทย",             dir: "ltr" },
  { code: "vi",    name: "Tiếng Việt",      dir: "ltr" },
  { code: "id",    name: "Bahasa Indonesia", dir: "ltr" },
];

const I18n = {
  locale: "zh-CN", dict: {}, en: {}, rtl: false,
  missing: new Set(),
  /* 可注入的 JSON 加载器（Node 冒烟测试用绝对地址覆盖） */
  fetchJson: async p => {
    const r = await fetch(p);
    if (!r.ok) throw new Error("i18n load failed: " + p + " " + r.status);
    return r.json();
  },
  valid(code) { return I18N_LOCALES.some(l => l.code === code); },

  async init() {
    let code = null;
    try { code = new URLSearchParams(location.search).get("lang"); } catch (_) {}
    if (!this.valid(code)) { try { code = localStorage.getItem("dash.lang"); } catch (_) {} }
    if (!this.valid(code)) code = "zh-CN";
    this.en = await this.fetchJson("i18n/en.json");
    await this.setLocale(code, true);
  },

  async setLocale(code, first = false) {
    if (!this.valid(code)) code = "zh-CN";
    if (!Object.keys(this.en).length) this.en = await this.fetchJson("i18n/en.json");
    this.dict = code === "en" ? this.en : await this.fetchJson("i18n/" + code + ".json");
    this.locale = code;
    this.rtl = code === "ar";
    try { localStorage.setItem("dash.lang", code); } catch (_) {}
    document.documentElement.lang = code;
    document.documentElement.dir = this.rtl ? "rtl" : "ltr";
    document.title = this.t("app.title");
    this.applyStatic();
    const sel = document.getElementById("ui-lang");
    if (sel && sel.value !== code) sel.value = code;
    if (!first && typeof rerenderAll === "function") rerenderAll();
  },

  has(key) { return this.dict[key] != null || this.en[key] != null; },

  t(key, params) {
    let s = this.dict[key];
    if (s == null) s = this.en[key];
    if (s == null) {
      if (!this.missing.has(key)) { this.missing.add(key); console.warn("[i18n] missing key:", key); }
      return key;
    }
    if (params) s = s.replace(/\{(\w+)\}/g, (m, k) => params[k] != null ? String(params[k]) : m);
    return s;
  },

  /* 业务枚举/数据值翻译：未知值原样返回（ID/日期/版本号不翻译） */
  te(v) {
    if (v == null || v === "") return v;
    const k = "enum." + v;
    return this.has(k) ? this.t(k) : v;
  },

  /* 剧目名：中文界面保留原名，其他语言显示英文别名（§9.2） */
  dramaName(id, zhName) {
    if (this.locale === "zh-CN") return zhName;
    const k = "drama." + id;
    return this.has(k) ? this.t(k) : zhName;
  },

  applyStatic() {
    document.querySelectorAll("[data-i18n]").forEach(el =>
      { el.textContent = this.t(el.getAttribute("data-i18n")); });
    document.querySelectorAll("[data-i18n-html]").forEach(el =>
      { el.innerHTML = this.t(el.getAttribute("data-i18n-html")); });
    document.querySelectorAll("[data-i18n-title]").forEach(el =>
      { el.title = this.t(el.getAttribute("data-i18n-title")); });
    document.querySelectorAll("[data-i18n-aria]").forEach(el =>
      { el.setAttribute("aria-label", this.t(el.getAttribute("data-i18n-aria"))); });
  },
};

function tr(key, params) { return I18n.t(key, params); }
function te(v) { return I18n.te(v); }