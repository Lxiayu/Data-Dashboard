/* ============================================================
   live.js — M3 实时链路（设计文档 §7）
   SSE 客户端（退避重连 + 降级轮询 + seq 缺口兜底）
   右侧滚动面板（50 条上限）/ 底部跑马灯（20 条）
   录入表单抽屉 / 模拟流开关
   ============================================================ */
"use strict";

async function reqJSON(method, path, body) {
  const res = await fetch("/api" + path, {
    method, headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data?.detail?.message || String(res.status));
    err.detail = data?.detail;   // 校验错误明细（errors 数组）供表单逐条展示
    throw err;
  }
  return data;
}
async function postJSON(path, body) { return reqJSON("POST", path, body); }

const Live = {
  es: null, lastSeq: 0, retryIdx: 0, retries: [1000, 2000, 5000, 10000],
  pollTimer: null, refreshTimer: null, tickerTimer: null, alertRefresh: null,
  /* M4：面板/跑马灯存原始记录，语言切换时按新字典重渲染 */
  panelItems: [], tickerItems: [], hovering: false, simRunning: false, alertCount: 0,
  connected: false, lastSyncText: "—",

  init() {
    $("#btn-entry").addEventListener("click", () => this.openEntry());
    $("#btn-import").addEventListener("click", () => this.openImport());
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
    this.connected = on;
    const b = $("#live-badge");
    b.classList.toggle("on", on);
    b.textContent = text || (on ? tr("live.on") : tr("live.off"));
  },
  setSyncTime(iso) {
    this.lastSyncText = iso ? fmtDateTime(iso) : "—";
    $("#sync-time").textContent = tr("app.sync", { time: this.lastSyncText });
  },
  /* 语言切换后重渲染实时区（徽标/模拟按钮/面板/跑马灯） */
  refreshTexts() {
    this.badge(this.connected);
    $("#sync-time").textContent = tr("app.sync", { time: this.lastSyncText });
    this.applySim({ running: this.simRunning });
    this.renderPanel();
    if (this.tickerItems.length) this.renderTicker();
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
      if (d.sync_status) this.setSyncTime(d.sync_status.created_at);
    });
    es.addEventListener("record_appended", e => {
      const d = JSON.parse(e.data);
      this.handleRecord(d.record, d.source, d.seq);
    });
    es.addEventListener("record_updated", e => this.handleMutation(JSON.parse(e.data), false));
    es.addEventListener("record_deleted", e => this.handleMutation(JSON.parse(e.data), true));
    es.addEventListener("sync_status", e => {
      const d = JSON.parse(e.data);
      if (d.ok) this.setSyncTime(d.last_sync);
      if (d.source === "import") { loadBoard(true); loadRecords(); }  // 它端导入后同步刷新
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
            if (imp) this.setSyncTime(imp.created_at);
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
    if (a.severity === "high") toast(tr("alert.high_toast", {
      rule: a.rule_code || "",
      metric: a.metric_name && I18n.has("metric." + a.metric_name) ? tr("metric." + a.metric_name) : (a.metric_name || ""),
    }), "bad");
    /* M5：预警看板在屏时防抖重拉台账（alert_new / alert_updated 共用） */
    if (state.board === "alerts") {
      clearTimeout(this.alertRefresh);
      this.alertRefresh = setTimeout(() => loadBoard(), 1500);
    }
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

  /* 它端修改/删除：刷新看板与明细；详情抽屉正开着该记录时同步重开/关闭 */
  handleMutation(d, deleted) {
    const seq = d.seq || 0;
    if (this.lastSeq && seq > this.lastSeq + 1) loadBoard();   // seq 缺口 → 全量重拉
    this.lastSeq = Math.max(this.lastSeq, seq);
    const id = deleted ? d.record_id : (d.record || {}).record_id;
    if (state.openRecordId && state.openRecordId === id) {
      if (deleted) closeDrawer(); else openRecord(id);
    }
    clearTimeout(this.refreshTimer);
    this.refreshTimer = setTimeout(() => { loadBoard(); loadRecords(); }, 800);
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

  /* 事件类型返回语言无关代码（effect/launch/review/accept），展示走 event.* 键 */
  eventType(rec) {
    if ((rec.viewers || 0) > 0 || (rec.revenue || 0) > 0) return "effect";
    if (rec.launch_status) return "launch";
    if (rec.review_status) return "review";
    return "accept";
  },
  keyValue(rec, type) {
    if (type === "effect") return tr("live.views", { n: fmtNum(rec.viewers) }) + " · " + fmtMoney(rec.revenue);
    if (type === "launch") return te(rec.launch_status);
    if (type === "review") return te(rec.review_status) + (rec.reject_reason ? ` · ${te(rec.reject_reason)}` : "");
    return te(rec.trans_result || rec.dub_result || "—");
  },

  /* ---------- 右侧滚动面板：顶部滑入，上限 50 条 ---------- */
  pushPanel(rec, source) {
    this.panelItems.unshift({ rec, source });
    if (this.panelItems.length > 50) this.panelItems.length = 50;
    const list = $("#stream-list");
    const ph = list.querySelector(".stream-placeholder");
    if (ph) ph.remove();
    list.prepend(this.panelItemEl(rec, source));
    while (list.children.length > 50) list.lastElementChild.remove();
    if (!this.hovering) list.scrollTop = 0;
  },
  panelItemEl(rec, source) {
    const type = this.eventType(rec);
    const match = this.matchesFilters(rec);
    const item = document.createElement("div");
    item.className = "stream-item" + (match ? "" : " dim");
    item.title = tr("live.click_detail");
    item.innerHTML = `
      <span class="lang-dot" style="background:${LANG_COLORS[rec.lang_code] || "var(--na)"}"></span>
      <div class="si-main">
        <div class="si-line1"><b>${esc(rec.version_id)}</b>
          <span class="si-type t-${type}">${tr("event." + type)}</span>
          ${match ? "" : `<span class="si-out">${tr("live.out_of_filter")}</span>`}</div>
        <div class="si-val">${esc(this.keyValue(rec, type))}</div>
        <div class="si-time">${esc(rec.stat_date)} · ${esc(source || "api")} · ${esc(rec.record_id)}</div>
      </div>`;
    item.addEventListener("click", () => openRecord(rec.record_id));
    return item;
  },
  renderPanel() {
    const list = $("#stream-list");
    list.innerHTML = "";
    if (!this.panelItems.length) {
      list.innerHTML = `<div class="stream-placeholder">${tr("live.placeholder")}</div>`;
      return;
    }
    for (const it of [...this.panelItems].reverse()) list.appendChild(this.panelItemEl(it.rec, it.source));
    if (!this.hovering) list.scrollTop = 0;
  },

  /* ---------- 底部跑马灯：最近 20 条，约 60px/s，hover 暂停 ---------- */
  pushTicker(rec) {
    this.tickerItems.unshift(rec);
    if (this.tickerItems.length > 20) this.tickerItems.length = 20;
    clearTimeout(this.tickerTimer);
    this.tickerTimer = setTimeout(() => this.renderTicker(), 100);  // 100ms 合并渲染
  },
  renderTicker() {
    const footer = $("#ticker"), track = $("#ticker-track");
    const html = this.tickerItems.map(rec => {
      const type = this.eventType(rec);
      return `<span class="tk-item"><bdi>${esc(rec.version_id)} · ${esc(rec.lang_code)}</bdi> · ${tr("event." + type)} · ${esc(this.keyValue(rec, type))}</span>`;
    }).join("");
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
  /* 选项 value 保持中文枚举原值（API 契约），显示文本走 te() */
  enSelect(id, opts, val, emptyLabel) {
    return `<select id="${id}">${emptyLabel != null ? `<option value="">${emptyLabel}</option>` : ""}${
      opts.map(o => `<option value="${esc(o)}" ${o === val ? "selected" : ""}>${esc(te(o))}</option>`).join("")}</select>`;
  },
  entryGroupTask() {
    const m = state.meta, today = new Date().toISOString().slice(0, 10);
    return `<div class="entry-group"><div class="drawer-section-title">${tr("entry.group_task")}</div><div class="entry-grid">`
      + this.enItem("en-stat_date", tr("field.stat_date"), this.enInput("en-stat_date", "date", today, "required"), true)
      + this.enItem("en-drama_id", tr("filter.drama"), `<select id="en-drama_id" required>${
          m.dramas.map(d => `<option value="${d.drama_id}">${d.drama_id} ${esc(I18n.dramaName(d.drama_id, d.drama_name))}</option>`).join("")}</select>`, true)
      + this.enItem("en-lang_code", tr("filter.lang"), `<select id="en-lang_code" required>${
          m.languages.map(l => `<option value="${l.lang_code}">${l.lang_code} ${esc(tr("lang." + l.lang_code))}</option>`).join("")}</select>`, true)
      + this.enItem("en-episode", tr("field.episode"), this.enInput("en-episode", "number", 1, "min=1 required"), true)
      + `<div class="en-item en-wide"><b>${tr("entry.version_auto")}</b><span id="en-version" class="en-preview">—</span></div>`
      + this.enItem("en-inbound_date", tr("field.inbound_date"), this.enInput("en-inbound_date", "date", ""))
      + this.enItem("en-planned_launch_date", tr("field.planned_launch_date"), this.enInput("en-planned_launch_date", "date", ""))
      + this.enItem("en-actual_launch_date", tr("field.actual_launch_date"), this.enInput("en-actual_launch_date", "date", ""))
      + this.enItem("en-supplier_id", tr("field.supplier_id"), this.enSelect("en-supplier_id", m.suppliers, "", tr("entry.unspecified")))
      + this.enItem("en-translator_id", tr("field.translator_id"), this.enInput("en-translator_id", "text", ""))
      + this.enItem("en-dubber_id", tr("field.dubber_id"), this.enInput("en-dubber_id", "text", ""))
      + `</div></div>`;
  },
  entryGroupCost() {
    return `<div class="entry-group"><div class="drawer-section-title">${tr("entry.group_cost")}</div><div class="entry-grid">`
      + this.enItem("en-trans_words", tr("field.trans_words"), this.enInput("en-trans_words", "number", "", "min=0"))
      + this.enItem("en-dub_minutes", tr("field.dub_minutes"), this.enInput("en-dub_minutes", "number", "", "min=0 step=0.1"))
      + this.enItem("en-labor_hours", tr("field.labor_hours"), this.enInput("en-labor_hours", "number", "", "min=0 step=0.1"))
      + this.enItem("en-outsource_cost", tr("field.outsource_cost"), this.enInput("en-outsource_cost", "number", "", "min=0 step=0.01"))
      + this.enItem("en-episode_cost", tr("field.episode_cost"), this.enInput("en-episode_cost", "number", "", "min=0 step=0.01"))
      + `</div></div>`;
  },
  entryGroupQuality() {
    const e = state.meta.enums, unfilled = tr("entry.unfilled");
    return `<div class="entry-group"><div class="drawer-section-title">${tr("entry.group_quality")}</div><div class="entry-grid">`
      + this.enItem("en-trans_result", tr("field.trans_result"), this.enSelect("en-trans_result", e.trans_results, "", unfilled))
      + this.enItem("en-rework_rounds", tr("field.rework_rounds"), this.enInput("en-rework_rounds", "number", 0, "min=0"))
      + this.enItem("en-dub_result", tr("field.dub_result"), this.enSelect("en-dub_result", e.dub_results, "", unfilled))
      + this.enItem("en-review_status", tr("field.review_status"), this.enSelect("en-review_status", e.review_statuses, "", unfilled))
      + this.enItem("en-reject_reason", tr("field.reject_reason"), this.enSelect("en-reject_reason", e.reject_reasons, "", unfilled))
      + this.enItem("en-review_hours", tr("field.review_hours"), this.enInput("en-review_hours", "number", "", "min=0 step=0.1"))
      + this.enItem("en-launch_status", tr("field.launch_status"), this.enSelect("en-launch_status", e.launch_statuses, "", unfilled))
      + `</div></div>`;
  },
  entryGroupEffect() {
    return `<div class="entry-group"><div class="drawer-section-title">${tr("entry.group_effect")}</div><div class="entry-grid">`
      + this.enItem("en-viewers", tr("field.viewers"), this.enInput("en-viewers", "number", 0, "min=0"))
      + this.enItem("en-complete_viewers", tr("field.complete_viewers"), this.enInput("en-complete_viewers", "number", 0, "min=0"))
      + this.enItem("en-payers", tr("field.payers"), this.enInput("en-payers", "number", 0, "min=0"))
      + this.enItem("en-revenue", tr("field.revenue"), this.enInput("en-revenue", "number", 0, "min=0 step=0.01"))
      + this.enItem("en-comments", tr("field.comments"), this.enInput("en-comments", "number", 0, "min=0"))
      + this.enItem("en-sentiment", tr("field.sentiment"), this.enInput("en-sentiment", "number", "", "min=0 max=1 step=0.01"))
      + this.enItem("en-delay_minutes", tr("field.delay_minutes"), this.enInput("en-delay_minutes", "number", 0, "min=0"))
      + `</div></div>`;
  },
  openEntry() {
    const drawer = $("#drawer");
    drawer.innerHTML = `
      <button class="close-x" title="${tr("common.close")}">×</button>
      <h2>${tr("entry.title")}</h2>
      <div class="drawer-sub">POST /api/records · source=manual · ${tr("entry.sub")}</div>
      <form id="entry-form">
        ${this.entryGroupTask()}${this.entryGroupCost()}${this.entryGroupQuality()}${this.entryGroupEffect()}
        <div id="entry-errors" class="entry-errors" hidden></div>
        <div class="entry-actions">
          <button type="submit" class="btn primary" id="en-submit">${tr("entry.submit")}</button>
          <button type="button" class="btn" id="en-cancel">${tr("entry.cancel")}</button>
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
        toast(tr("live.written", { id: res.record_ids[0], seq: res.seq_range ? res.seq_range[0] : "—" }), "");
        closeDrawer();
      } else {
        /* 软约束规则代码 → soft.* 键；其余（pydantic 硬约束）保留技术原文 */
        const errText = e => /^[a-z_]+$/.test(e) && I18n.has("soft." + e) ? tr("soft." + e) : e;
        box.innerHTML = res.rejected.map(r =>
          `<div>${tr("entry.row_error", { i: r.index + 1, msg: esc(r.errors.map(errText).join("; ")) })}</div>`).join("");
        box.hidden = false;
      }
    } catch (err) {
      box.innerHTML = `<div>${tr("entry.submit_fail", { msg: esc(err.message) })}</div>`;
      box.hidden = false;
    }
    btn.disabled = false;
  },

  /* ---------- 记录编辑抽屉（B+C：生产/状态字段可改，效果流水只读） ---------- */
  EDIT_IMMUTABLE: ["viewers", "complete_viewers", "payers", "revenue", "comments"],
  openEdit(rec) {
    state.openRecordId = null;   // 编辑中不被它端 mutation 事件重开详情覆盖表单
    const drawer = $("#drawer");
    drawer.innerHTML = `
      <button class="close-x" title="${tr("common.close")}">×</button>
      <h2>${tr("edit.title")} · <bdi>${esc(rec.record_id)}</bdi></h2>
      <div class="drawer-sub">PUT /api/records/${esc(rec.record_id)} · ${tr("edit.sub")}</div>
      <form id="edit-form">
        ${this.entryGroupTask()}${this.entryGroupCost()}${this.entryGroupQuality()}${this.entryGroupEffect()}
        <div class="quality-banner">${tr("edit.immutable_hint")}</div>
        <div id="edit-errors" class="entry-errors" hidden></div>
        <div class="entry-actions">
          <button type="submit" class="btn primary" id="ed-submit">${tr("edit.submit")}</button>
          <button type="button" class="btn" id="ed-cancel">${tr("entry.cancel")}</button>
        </div>
      </form>`;
    drawer.hidden = false; $("#drawer-mask").hidden = false;
    drawer.querySelector(".close-x").addEventListener("click", closeDrawer);
    $("#ed-cancel").addEventListener("click", closeDrawer);
    for (const k of ["stat_date", "drama_id", "lang_code", "episode", "inbound_date",
      "planned_launch_date", "actual_launch_date", "supplier_id", "translator_id", "dubber_id",
      "trans_words", "dub_minutes", "labor_hours", "outsource_cost", "episode_cost",
      "trans_result", "rework_rounds", "dub_result", "review_status", "reject_reason",
      "review_hours", "launch_status", "viewers", "complete_viewers", "payers", "revenue",
      "comments", "sentiment", "delay_minutes"]) {
      const el = $("#en-" + k);
      if (el) el.value = rec[k] == null ? "" : rec[k];
    }
    for (const k of this.EDIT_IMMUTABLE) $("#en-" + k).disabled = true;
    const upd = () => {
      const d = $("#en-drama_id").value, l = $("#en-lang_code").value, ep = +$("#en-episode").value || 0;
      $("#en-version").textContent = d && l && ep ? `${d}-${l}-${String(ep).padStart(2, "0")}` : "—";
    };
    ["en-drama_id", "en-lang_code", "en-episode"].forEach(id => $("#" + id).addEventListener("change", upd));
    upd();
    $("#en-reject_reason").disabled = rec.review_status !== "驳回";
    $("#en-review_status").addEventListener("change", e => {
      const rr = $("#en-reject_reason");
      rr.disabled = e.target.value !== "驳回";
      if (rr.disabled) rr.value = "";
    });
    $("#edit-form").addEventListener("submit", e => { e.preventDefault(); this.submitEdit(rec); });
  },

  async submitEdit(rec) {
    const val = id => $("#" + id).value.trim();
    const num = id => { const v = val(id); return v === "" ? undefined : Number(v); };
    const m = state.meta;
    const drama = m.dramas.find(d => d.drama_id === val("en-drama_id"));
    const lang = m.languages.find(l => l.lang_code === val("en-lang_code"));
    const changes = {
      stat_date: val("en-stat_date"), drama_id: val("en-drama_id"),
      drama_name: drama ? drama.drama_name : val("en-drama_id"),
      lang_code: val("en-lang_code"), episode: num("en-episode"),
    };
    if (drama) changes.genre = drama.genre;
    if (lang) changes.lang_name = lang.lang_name;
    /* 可空字段：清空 → null（允许抹掉原值）；后端对未变化字段不计入 changed */
    for (const k of ["inbound_date", "planned_launch_date", "actual_launch_date", "supplier_id",
      "translator_id", "dubber_id", "trans_result", "dub_result", "review_status",
      "reject_reason", "launch_status"])
      changes[k] = val("en-" + k) || null;
    for (const k of ["trans_words", "dub_minutes", "labor_hours", "outsource_cost",
      "episode_cost", "review_hours", "sentiment"]) {
      const v = num("en-" + k);
      changes[k] = v === undefined ? null : v;
    }
    for (const k of ["rework_rounds", "delay_minutes"]) {   // 非空 int：留空保持原值
      const v = num("en-" + k);
      if (v !== undefined) changes[k] = v;
    }
    const btn = $("#ed-submit"), box = $("#edit-errors");
    btn.disabled = true; box.hidden = true;
    try {
      const res = await reqJSON("PUT", "/records/" + encodeURIComponent(rec.record_id), changes);
      toast(res.changed.length ? tr("edit.done", { id: rec.record_id }) : tr("edit.no_changes"));
      closeDrawer(); loadBoard(true); loadRecords();
    } catch (err) {
      const errText = e => /^[a-z_]+$/.test(e) && I18n.has("soft." + e) ? tr("soft." + e) : e;
      const list = err.detail && err.detail.errors ? err.detail.errors.map(errText) : [err.message];
      box.innerHTML = list.map(t => `<div>${esc(t)}</div>`).join("");
      box.hidden = false;
    }
    btn.disabled = false;
  },

  async deleteRecord(rec) {
    if (!confirm(tr("edit.delete_confirm", { id: rec.record_id }))) return;
    try {
      await reqJSON("DELETE", "/records/" + encodeURIComponent(rec.record_id));
      toast(tr("edit.deleted", { id: rec.record_id }));
      closeDrawer(); loadBoard(true); loadRecords();
    } catch (err) { toast(tr("edit.delete_fail", { msg: err.message }), "bad"); }
  },

  /* ---------- Excel 批量导入抽屉（POST /api/import/excel） ---------- */
  async openImport() {
    const drawer = $("#drawer");
    drawer.innerHTML = `
      <button class="close-x" title="${tr("common.close")}">×</button>
      <h2>${tr("import.title")}</h2>
      <div class="drawer-sub">POST /api/import/excel · ${tr("import.sub")}</div>
      <form id="import-form">
        <div class="entry-group"><div class="entry-grid">
          <label class="en-item en-wide"><b>${tr("import.file")}</b>
            <input type="file" id="im-file" accept=".xlsx"></label>
          <label class="en-item"><b>${tr("import.mode")}</b>
            <select id="im-mode">
              <option value="append">${tr("import.mode_append")}</option>
              <option value="replace">${tr("import.mode_replace")}</option>
            </select></label>
        </div></div>
        <details class="fmt-help"><summary>${tr("import.fmt_title")}</summary>
          <div id="im-fmt" class="fmt-body">…</div></details>
        <div id="im-warn" class="quality-banner" hidden>${tr("import.replace_warn")}</div>
        <div id="im-errors" class="entry-errors" hidden></div>
        <div id="im-result" hidden></div>
        <div class="entry-actions">
          <button type="submit" class="btn primary" id="im-submit">${tr("import.submit")}</button>
          <a class="btn" href="/api/import/template" download>${tr("import.template")}</a>
          <button type="button" class="btn" id="im-cancel">${tr("entry.cancel")}</button>
        </div>
      </form>`;
    drawer.hidden = false; $("#drawer-mask").hidden = false;
    drawer.querySelector(".close-x").addEventListener("click", closeDrawer);
    $("#im-cancel").addEventListener("click", closeDrawer);
    $("#im-mode").addEventListener("change", e => { $("#im-warn").hidden = e.target.value !== "replace"; });
    $("#import-form").addEventListener("submit", e => { e.preventDefault(); this.submitImport(); });
    try {
      const s = await api("/import/schema");
      $("#im-fmt").innerHTML = this.renderImportSchema(s);
    } catch (_) { $("#im-fmt").textContent = "—"; }
  },

  /* 格式契约渲染：中文表头/枚举原值是文件契约字面量（同「模拟数据」例），
     用 fmt-contract 注释标记包裹，M4 扫描前剥离；标签文案走 i18n */
  renderImportSchema(s) {
    const lit = t => `<span class="contract-lit">${esc(t)}</span>`;
    const chips = arr => arr.map(lit).join(" ");
    const req = s.columns.filter(c => c.required);
    const enums = s.columns.filter(c => c.enum);
    const nonneg = s.columns.filter(c => c.non_negative);
    return `<!--fmt-contract-->
      <div class="fmt-row"><b>${tr("import.fmt_sheet")}</b>${lit("「" + s.sheet + "」")}</div>
      <div class="fmt-row"><b>${tr("import.fmt_headers", { n: s.columns.length })}</b>
        <div class="fmt-chips">${chips(s.columns.map(c => c.header))}</div></div>
      <div class="fmt-row"><b>${tr("import.fmt_required")}</b>
        <div class="fmt-chips">${chips(req.map(c => c.header))}</div></div>
      <div class="fmt-row"><b>${tr("import.fmt_enum")}</b>
        ${enums.map(c => `<div class="fmt-enum">${lit(c.header)} → ${chips(c.enum)}</div>`).join("")}</div>
      <div class="fmt-row"><b>${tr("import.fmt_nonneg")}</b>
        <div class="fmt-chips">${chips(nonneg.map(c => c.header))}</div></div>
      <div class="fmt-row">${tr("import.fmt_date")}</div>
      <div class="fmt-row">${tr("import.fmt_dedup")}</div>
      <div class="fmt-row">${tr("import.fmt_sample")}</div>
      <!--/fmt-contract-->`;
  },

  async submitImport() {
    const f = $("#im-file").files[0];
    const box = $("#im-errors"), out = $("#im-result"), btn = $("#im-submit");
    box.hidden = true; out.hidden = true;
    if (!f) { box.innerHTML = `<div>${tr("import.no_file")}</div>`; box.hidden = false; return; }
    if (!/\.xlsx$/i.test(f.name)) { box.innerHTML = `<div>${tr("import.bad_ext")}</div>`; box.hidden = false; return; }
    const mode = $("#im-mode").value;
    btn.disabled = true; btn.textContent = tr("import.running");
    try {
      const res = await fetch(`/api/import/excel?mode=${mode}&filename=${encodeURIComponent(f.name)}`,
        { method: "POST", body: f });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail?.message || String(res.status));
      out.innerHTML = `<div class="drawer-section-title">${tr("import.result")}</div>
        <div class="field-grid">
          <div class="fg-item"><b>${tr("import.batch")}</b><span>${esc(data.batch_id)}</span></div>
          <div class="fg-item"><b>${tr("import.rows_total")}</b><span>${fmtNum(data.rows_total)}</span></div>
          <div class="fg-item"><b>${tr("import.rows_ok")}</b><span>${fmtNum(data.rows_ok)}</span></div>
          <div class="fg-item"><b>${tr("import.rows_rejected")}</b><span>${fmtNum(data.rows_rejected)}</span></div>
        </div>` + (Object.keys(data.hard_errors || {}).length
          ? `<div class="entry-errors">${Object.entries(data.hard_errors).map(([k, v]) =>
            `<div>${esc(k)} × ${v}</div>`).join("")}</div>` : "")
        + (Object.keys(data.soft_violations || {}).length
          ? `<div class="drawer-section-title">${tr("import.soft")}</div><div class="quality-banner">${
            Object.entries(data.soft_violations).map(([k, v]) =>
              `<div>${esc(tr("soft." + k))} × ${v}</div>`).join("")}</div>` : "");
      out.hidden = false;
      toast(tr("import.done", { ok: data.rows_ok, rej: data.rows_rejected }));
      loadBoard(true); loadRecords();
    } catch (err) {
      box.innerHTML = `<div>${tr("import.fail", { msg: esc(err.message) })}</div>`;
      box.hidden = false;
    }
    btn.disabled = false; btn.textContent = tr("import.submit");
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
      toast(st.running ? tr("sim.started") : tr("sim.stopped"));
    } catch (err) { toast(tr("sim.fail", { msg: err.message }), "bad"); }
    btn.disabled = false;
  },
  async refreshSimStatus() {
    try { this.applySim(await api("/simulator/status")); } catch (_) {}
  },
  applySim(st) {
    this.simRunning = !!st.running;
    $("#btn-sim").textContent = st.running ? tr("sim.stop") : tr("sim.start");
    $("#sim-badge").hidden = !st.running;
  },
};