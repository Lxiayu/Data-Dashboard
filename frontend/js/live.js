/* ============================================================
   live.js — M3 实时链路（设计文档 §7）
   SSE 客户端（退避重连 + 降级轮询 + seq 缺口兜底）
   右侧滚动面板（50 条上限）/ 底部跑马灯（20 条）
   录入表单抽屉 / 模拟流开关
   ============================================================ */
"use strict";

async function postJSON(path, body) {
  const res = await fetch("/api" + path, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data?.detail?.message || String(res.status));
  return data;
}

const Live = {
  es: null, lastSeq: 0, retryIdx: 0, retries: [1000, 2000, 5000, 10000],
  pollTimer: null, refreshTimer: null, tickerTimer: null,
  tickerItems: [], hovering: false, simRunning: false, alertCount: 0,

  init() {
    $("#btn-entry").addEventListener("click", () => this.openEntry());
    $("#btn-stream-toggle").addEventListener("click", () => this.setPanel(false));
    $("#stream-reopen").addEventListener("click", () => this.setPanel(true));
    $("#btn-sim").addEventListener("click", () => this.toggleSim());
    const list = $("#stream-list");
    list.addEventListener("mouseenter", () => { this.hovering = true; });
    list.addEventListener("mouseleave", () => { this.hovering = false; });
    this.refreshSimStatus();
    this.connect();
  },

  setPanel(open) {
    $("#stream-panel").classList.toggle("collapsed", !open);
    $("#stream-reopen").hidden = open;
  },

  badge(on, text) {
    const b = $("#live-badge");
    b.classList.toggle("on", on);
    b.textContent = text || (on ? "实时流 · LIVE" : "连接中断 · 数据可能延迟");
  },

  /* ---------- SSE 连接与兜底（§7.4） ---------- */
  connect() {
    if (this.es) { this.es.close(); this.es = null; }
    const url = "/api/stream" + (this.lastSeq ? "?last_id=" + this.lastSeq : "");
    const es = this.es = new EventSource(url);
    es.onopen = () => {
      this.badge(true); this.retryIdx = 0;
      if (this.pollTimer) { clearInterval(this.pollTimer); this.pollTimer = null; }
    };
    es.addEventListener("hello", e => {
      const d = JSON.parse(e.data);
      if (!this.lastSeq) this.lastSeq = d.last_seq || 0;   // 首连不回放历史
      if (d.sync_status) $("#sync-time").textContent = "最近同步 " + d.sync_status.created_at;
    });
    es.addEventListener("record_appended", e => {
      const d = JSON.parse(e.data);
      this.handleRecord(d.record, d.source, d.seq);
    });
    es.addEventListener("sync_status", e => {
      const d = JSON.parse(e.data);
      if (d.ok) $("#sync-time").textContent = "最近同步 " + d.last_sync;
    });
    es.addEventListener("heartbeat", () => {});
    es.addEventListener("alert_new", e => this.handleAlert(JSON.parse(e.data)));
    es.addEventListener("alert_updated", e => this.handleAlert(JSON.parse(e.data)));
    es.onerror = () => {
      es.close(); this.es = null;
      this.badge(false);
      const delay = this.retries[Math.min(this.retryIdx, this.retries.length - 1)];
      this.retryIdx++;
      setTimeout(() => this.connect(), delay);
      if (!this.pollTimer) {
        this.pollTimer = setInterval(async () => {
          try {
            const s = await api("/sync/status");
            const imp = (s.sources || []).find(x => x.source === "import");
            if (imp) $("#sync-time").textContent = "最近同步 " + imp.created_at;
          } catch (_) {}
        }, 10000);
      }
    };
  },

  handleAlert(a) {
    this.alertCount++;
    const nav = document.querySelector('.nav-item[data-board="alerts"]');
    if (nav) {
      let b = nav.querySelector(".badge");
      if (!b) { b = document.createElement("span"); b.className = "badge"; nav.appendChild(b); }
      b.textContent = this.alertCount;
    }
    if (a.severity === "high") toast(`高危预警 ${a.rule_code || ""}：${a.metric_name || ""}`, "bad");
  },

  /* ---------- 新记录处理（§7.3 / §8.4） ---------- */
  handleRecord(rec, source, seq) {
    if (!rec) return;
    if (this.lastSeq && seq > this.lastSeq + 1) loadBoard();   // seq 缺口 → 全量重拉
    this.lastSeq = Math.max(this.lastSeq, seq || 0);
    this.pushPanel(rec, source);
    this.pushTicker(rec);
    if (this.matchesFilters(rec)) {
      clearTimeout(this.refreshTimer);
      this.refreshTimer = setTimeout(() => loadBoard(), 2000);  // 2s 防抖增量刷新
    }
  },

  matchesFilters(rec) {
    const f = state.filters;
    if (rec.stat_date < f.d1 || rec.stat_date > f.d2) return false;
    if (f.lang.length && !f.lang.includes(rec.lang_code)) return false;
    if (f.market.length && !f.market.includes(rec.market)) return false;
    if (f.drama.length && !f.drama.includes(rec.drama_id)) return false;
    if (f.supplier.length && !f.supplier.includes(rec.supplier_id)) return false;
    if (f.e1 !== "" && rec.episode < +f.e1) return false;
    if (f.e2 !== "" && rec.episode > +f.e2) return false;
    if (f.status && rec.launch_status !== f.status && rec.review_status !== f.status) return false;
    if (f.anomaly && rec.anomaly_flag !== "是") return false;
    return true;
  },

  eventType(rec) {
    if ((rec.viewers || 0) > 0 || (rec.revenue || 0) > 0) return "效果";
    if (rec.launch_status) return "上线";
    if (rec.review_status) return "审核";
    return "验收";
  },
  keyValue(rec, type) {
    if (type === "效果") return `播放 ${fmtNum(rec.viewers)} · ¥${fmtNum(rec.revenue)}`;
    if (type === "上线") return rec.launch_status;
    if (type === "审核") return rec.review_status + (rec.reject_reason ? ` · ${rec.reject_reason}` : "");
    return rec.trans_result || rec.dub_result || "—";
  },

  /* ---------- 右侧滚动面板：顶部滑入，上限 50 条 ---------- */
  pushPanel(rec, source) {
    const list = $("#stream-list");
    const ph = list.querySelector(".stream-placeholder");
    if (ph) ph.remove();
    const type = this.eventType(rec);
    const match = this.matchesFilters(rec);
    const item = document.createElement("div");
    item.className = "stream-item" + (match ? "" : " dim");
    item.title = "点击查看记录详情";
    item.innerHTML = `
      <span class="lang-dot" style="background:${LANG_COLORS[rec.lang_code] || "var(--na)"}"></span>
      <div class="si-main">
        <div class="si-line1"><b>${esc(rec.version_id)}</b>
          <span class="si-type t-${type}">${type}</span>
          ${match ? "" : `<span class="si-out">不在当前筛选内</span>`}</div>
        <div class="si-val">${esc(this.keyValue(rec, type))}</div>
        <div class="si-time">${esc(rec.stat_date)} · ${esc(source || "api")} · ${esc(rec.record_id)}</div>
      </div>`;
    item.addEventListener("click", () => openRecord(rec.record_id));
    list.prepend(item);
    while (list.children.length > 50) list.lastElementChild.remove();
    if (!this.hovering) list.scrollTop = 0;
  },

  /* ---------- 底部跑马灯：最近 20 条，约 60px/s，hover 暂停 ---------- */
  pushTicker(rec) {
    const type = this.eventType(rec);
    this.tickerItems.unshift(
      `${rec.version_id} · ${rec.lang_code} · ${type} · ${this.keyValue(rec, type)}`);
    if (this.tickerItems.length > 20) this.tickerItems.length = 20;
    clearTimeout(this.tickerTimer);
    this.tickerTimer = setTimeout(() => this.renderTicker(), 100);  // 100ms 合并渲染
  },
  renderTicker() {
    const footer = $("#ticker"), track = $("#ticker-track");
    const html = this.tickerItems.map(t => `<span class="tk-item">${esc(t)}</span>`).join("");
    track.innerHTML = `<div class="tk-half">${html}</div><div class="tk-half" aria-hidden="true">${html}</div>`;
    footer.hidden = false;
    document.body.classList.add("has-ticker");
    const half = track.querySelector(".tk-half");
    const dur = Math.max(8, half.offsetWidth / 60);   // 60px/s
    track.style.animationDuration = dur + "s";
  },

  /* ---------- 录入表单抽屉（§7.1 手动表单） ---------- */
  enItem(id, label, ctl, req) {
    return `<label class="en-item" for="${id}"><b>${label}${req ? " *" : ""}</b>${ctl}</label>`;
  },
  enInput(id, type, val, extra) {
    return `<input id="${id}" type="${type}" value="${val ?? ""}" ${extra || ""}>`;
  },
  enSelect(id, opts, val, emptyLabel) {
    return `<select id="${id}">${emptyLabel != null ? `<option value="">${emptyLabel}</option>` : ""}${
      opts.map(o => `<option value="${esc(o)}" ${o === val ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  },
  entryGroupTask() {
    const m = state.meta, today = new Date().toISOString().slice(0, 10);
    return `<div class="entry-group"><div class="drawer-section-title">任务结构</div><div class="entry-grid">`
      + this.enItem("en-stat_date", "统计日期", this.enInput("en-stat_date", "date", today, "required"), true)
      + this.enItem("en-drama_id", "剧目", `<select id="en-drama_id" required>${
          m.dramas.map(d => `<option value="${d.drama_id}">${d.drama_id} ${esc(d.drama_name)}</option>`).join("")}</select>`, true)
      + this.enItem("en-lang_code", "语种", `<select id="en-lang_code" required>${
          m.languages.map(l => `<option value="${l.lang_code}">${l.lang_code} ${esc(l.lang_name)}</option>`).join("")}</select>`, true)
      + this.enItem("en-episode", "集数", this.enInput("en-episode", "number", 1, "min=1 required"), true)
      + `<div class="en-item en-wide"><b>版本号（自动拼接）</b><span id="en-version" class="en-preview">—</span></div>`
      + this.enItem("en-inbound_date", "入库日期", this.enInput("en-inbound_date", "date", ""))
      + this.enItem("en-planned_launch_date", "计划上线", this.enInput("en-planned_launch_date", "date", ""))
      + this.enItem("en-actual_launch_date", "实际上线", this.enInput("en-actual_launch_date", "date", ""))
      + this.enItem("en-supplier_id", "供应商", this.enSelect("en-supplier_id", m.suppliers, "", "（未指定）"))
      + this.enItem("en-translator_id", "译员ID", this.enInput("en-translator_id", "text", ""))
      + this.enItem("en-dubber_id", "配音演员ID", this.enInput("en-dubber_id", "text", ""))
      + `</div></div>`;
  },
  entryGroupCost() {
    return `<div class="entry-group"><div class="drawer-section-title">成本工时</div><div class="entry-grid">`
      + this.enItem("en-trans_words", "翻译字数", this.enInput("en-trans_words", "number", "", "min=0"))
      + this.enItem("en-dub_minutes", "配音时长(分)", this.enInput("en-dub_minutes", "number", "", "min=0 step=0.1"))
      + this.enItem("en-labor_hours", "人工工时(h)", this.enInput("en-labor_hours", "number", "", "min=0 step=0.1"))
      + this.enItem("en-outsource_cost", "外采费用(元)", this.enInput("en-outsource_cost", "number", "", "min=0 step=0.01"))
      + this.enItem("en-episode_cost", "单集成本(元)", this.enInput("en-episode_cost", "number", "", "min=0 step=0.01"))
      + `</div></div>`;
  },
  entryGroupQuality() {
    const e = state.meta.enums;
    return `<div class="entry-group"><div class="drawer-section-title">质量审核</div><div class="entry-grid">`
      + this.enItem("en-trans_result", "翻译验收", this.enSelect("en-trans_result", e.trans_results, "", "（未填写）"))
      + this.enItem("en-rework_rounds", "返修轮次", this.enInput("en-rework_rounds", "number", 0, "min=0"))
      + this.enItem("en-dub_result", "配音验收", this.enSelect("en-dub_result", e.dub_results, "", "（未填写）"))
      + this.enItem("en-review_status", "审核状态", this.enSelect("en-review_status", e.review_statuses, "", "（未填写）"))
      + this.enItem("en-reject_reason", "驳回原因", this.enSelect("en-reject_reason", e.reject_reasons, "", "（未填写）"))
      + this.enItem("en-review_hours", "审核耗时(h)", this.enInput("en-review_hours", "number", "", "min=0 step=0.1"))
      + this.enItem("en-launch_status", "上线状态", this.enSelect("en-launch_status", e.launch_statuses, "", "（未填写）"))
      + `</div></div>`;
  },
  entryGroupEffect() {
    return `<div class="entry-group"><div class="drawer-section-title">效果数据（日增量）</div><div class="entry-grid">`
      + this.enItem("en-viewers", "播放人数", this.enInput("en-viewers", "number", 0, "min=0"))
      + this.enItem("en-complete_viewers", "完播人数", this.enInput("en-complete_viewers", "number", 0, "min=0"))
      + this.enItem("en-payers", "付费人数", this.enInput("en-payers", "number", 0, "min=0"))
      + this.enItem("en-revenue", "当日收入(元)", this.enInput("en-revenue", "number", 0, "min=0 step=0.01"))
      + this.enItem("en-comments", "评论数", this.enInput("en-comments", "number", 0, "min=0"))
      + this.enItem("en-sentiment", "情感均值(0–1)", this.enInput("en-sentiment", "number", "", "min=0 max=1 step=0.01"))
      + this.enItem("en-delay_minutes", "数据延迟(分)", this.enInput("en-delay_minutes", "number", 0, "min=0"))
      + `</div></div>`;
  },
  openEntry() {
    const drawer = $("#drawer");
    drawer.innerHTML = `
      <button class="close-x" title="关闭">×</button>
      <h2>录入数据</h2>
      <div class="drawer-sub">POST /api/records · source=manual · 带 * 为必填</div>
      <form id="entry-form">
        ${this.entryGroupTask()}${this.entryGroupCost()}${this.entryGroupQuality()}${this.entryGroupEffect()}
        <div id="entry-errors" class="entry-errors" hidden></div>
        <div class="entry-actions">
          <button type="submit" class="btn primary" id="en-submit">提交写入</button>
          <button type="button" class="btn" id="en-cancel">取消</button>
        </div>
      </form>`;
    drawer.hidden = false; $("#drawer-mask").hidden = false;
    drawer.querySelector(".close-x").addEventListener("click", closeDrawer);
    $("#en-cancel").addEventListener("click", closeDrawer);
    const upd = () => {
      const d = $("#en-drama_id").value, l = $("#en-lang_code").value, ep = +$("#en-episode").value || 0;
      $("#en-version").textContent = d && l && ep ? `${d}-${l}-${String(ep).padStart(2, "0")}` : "—";
    };
    ["en-drama_id", "en-lang_code", "en-episode"].forEach(id => $("#" + id).addEventListener("change", upd));
    upd();
    $("#en-reject_reason").disabled = true;
    $("#en-review_status").addEventListener("change", e => {
      const rr = $("#en-reject_reason");
      rr.disabled = e.target.value !== "驳回";
      if (rr.disabled) rr.value = "";
    });
    $("#entry-form").addEventListener("submit", e => { e.preventDefault(); this.submitEntry(); });
  },

  async submitEntry() {
    const val = id => $("#" + id).value.trim();
    const num = id => { const v = val(id); return v === "" ? undefined : Number(v); };
    const m = state.meta;
    const drama = m.dramas.find(d => d.drama_id === val("en-drama_id"));
    const lang = m.languages.find(l => l.lang_code === val("en-lang_code"));
    const rec = {
      stat_date: val("en-stat_date"), drama_id: val("en-drama_id"),
      drama_name: drama ? drama.drama_name : val("en-drama_id"),
      genre: drama ? drama.genre : undefined,
      lang_code: val("en-lang_code"), lang_name: lang ? lang.lang_name : undefined,
      episode: num("en-episode"),
    };
    for (const k of ["inbound_date", "planned_launch_date", "actual_launch_date", "supplier_id",
      "translator_id", "dubber_id", "trans_result", "dub_result", "review_status",
      "reject_reason", "launch_status"])
      if (val("en-" + k) !== "") rec[k] = val("en-" + k);
    for (const k of ["trans_words", "dub_minutes", "labor_hours", "outsource_cost", "episode_cost",
      "rework_rounds", "review_hours", "viewers", "complete_viewers", "payers", "revenue",
      "comments", "sentiment", "delay_minutes"]) {
      const v = num("en-" + k);
      if (v !== undefined) rec[k] = v;
    }
    const btn = $("#en-submit"), box = $("#entry-errors");
    btn.disabled = true; box.hidden = true;
    try {
      const res = await postJSON("/records", { records: [rec], source: "manual" });
      if (res.inserted > 0) {
        toast(`已写入 ${res.record_ids[0]}（seq ${res.seq_range ? res.seq_range[0] : "—"}）`, "");
        closeDrawer();
      } else {
        box.innerHTML = res.rejected.map(r =>
          `<div>第 ${r.index + 1} 行：${esc(r.errors.join("；"))}</div>`).join("");
        box.hidden = false;
      }
    } catch (err) {
      box.innerHTML = `<div>提交失败：${esc(err.message)}</div>`;
      box.hidden = false;
    }
    btn.disabled = false;
  },

  /* ---------- 模拟流开关（顶栏徽标 + 面板按钮） ---------- */
  async toggleSim() {
    const btn = $("#btn-sim");
    btn.disabled = true;
    try {
      const st = this.simRunning
        ? await postJSON("/simulator/stop")
        : await postJSON("/simulator/start", { interval_sec: 3 });
      this.applySim(st);
      toast(st.running ? "模拟流已启动（每 3 秒 1 条，source=simulator）" : "模拟流已停止");
    } catch (err) { toast("模拟器操作失败：" + err.message, "bad"); }
    btn.disabled = false;
  },
  async refreshSimStatus() {
    try { this.applySim(await api("/simulator/status")); } catch (_) {}
  },
  applySim(st) {
    this.simRunning = !!st.running;
    $("#btn-sim").textContent = st.running ? "⏸ 停止模拟" : "▶ 模拟流";
    $("#sim-badge").hidden = !st.running;
  },
};