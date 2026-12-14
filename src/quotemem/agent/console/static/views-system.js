/* QuoteMem console: the system data view on the Memories page.

   Off (the default, never saved) the Memories page is unchanged, with one small switch at the
   right of its heading. On, the user's stores (api/system/tables) stand in one row right under
   that switch: Memories first (the page itself), then the others, the counts-only ones together
   at the end. A store opens in the place of the list below: Data | Schema, a grid of the
   columns the service sends with sort, filter chips, a text search over masked text, a pager
   and column statistics; a counts-only store opens as one summary card, and the tombstones as
   one number. Nothing is read while the switch is off. Every value reaches the page through
   textContent. */
(function () {
  "use strict";
  var QM = window.QM;
  var el = QM.el, icon = QM.icon, t = QM.t;

  var STORES = ["memories", "original_text", "quotes", "links", "subjects", "names", "versions",
    "candidates", "runs", "records", "controls", "searches", "tombstones"];
  var COUNTS_ONLY = { candidates: true, runs: true, records: true, controls: true, searches: true, tombstones: true };
  var SIZES = [25, 50, 100];
  var MARK_POLL_MS = 15000;

  var s = { on: false, store: "memories", tables: null, loading: false, error: null, gen: 0, mark: null,
    stores: {}, user: null };
  var dom = { root: null };
  var pollTimer = null;
  var wired = false;

  function storeState(name) {
    if (!s.stores[name]) {
      s.stores[name] = { mode: "data", offset: 0, limit: 50, order: null, filter: {}, q: "", data: null,
        error: null, loading: false, gen: 0, stats: null, statsField: null, statsError: null };
    }
    return s.stores[name];
  }

  function storeLabel(name) { return t("system.store." + name); }
  /* A column's description in the page's language; the descriptor's English otherwise. */
  function describe(name, c) {
    var key = "system.desc." + name + "." + c.field;
    return has(key) ? t(key) : String(c.description || c.field || "");
  }
  function browsable(name) { return name !== "memories" && name !== "original_text" && !COUNTS_ONLY[name]; }
  function has(key) { return QM.i18n.has(key); }
  function label(prefix, value) {
    if (value === null || value === undefined) { return t("system.none"); }
    var key = prefix + String(value);
    return has(key) ? t(key) : String(value);
  }
  function schemaOf(name) {
    var schema = s.tables && s.tables.schema;
    return schema && schema[name] && Array.isArray(schema[name].columns) ? schema[name].columns : [];
  }
  function columnOf(name, field) {
    return schemaOf(name).filter(function (c) { return c.field === field; })[0] || null;
  }
  function totalOf(name) {
    var found = (s.tables && s.tables.stores || []).filter(function (x) { return x.store === name; })[0];
    return found ? found.total : null;
  }
  function entryOf(name) {
    return (s.tables && s.tables.stores || []).filter(function (x) { return x.store === name; })[0] || null;
  }

  /* Errors: a running forget, and a store that changed while it was read. */
  function errorLine(error) {
    var code = error && error.code;
    if (code === "index_rebuilding" || code === "erasure_in_progress") { return t("system.err_forget_running"); }
    if (code === "delivery_busy" || code === "reception_stale" || code === "delivery_stale") { return t("system.err_changed"); }
    return QM.describeError(error);
  }

  /* Wiring: the Memories page calls attach() at the end of every build. */
  function wire() {
    if (wired) { return; }
    wired = true;
    QM.on("user", function () {
      reset();
      if (s.on) { load(); if (browsable(s.store)) { loadRows(s.store); } }
    });
    QM.on("memories-changed", function () { if (s.on) { reloadAll(); } });
    QM.on("page-restored", function () { if (s.on) { reloadAll(); } });
    document.addEventListener("visibilitychange", function () { if (s.on && !document.hidden) { checkMark(); } });
  }

  function reset() {
    s.tables = null; s.error = null; s.mark = null; s.stores = {}; s.gen++;
    s.user = QM.state.user;
  }

  function attach(root) {
    dom.root = root;
    wire();
    if (s.user !== QM.state.user) { reset(); }
    render();
  }

  function render() {
    var root = dom.root;
    if (!root) { return; }
    // A redraw keeps the focus on the store it was on.
    var active = document.activeElement;
    var held = active && active.getAttribute ? active.getAttribute("data-store") : null;
    Array.prototype.slice.call(root.querySelectorAll(":scope > .sys-stores, :scope > .sys-pane")).forEach(function (n) {
      root.removeChild(n);
    });
    root.classList.toggle("sys-on", s.on);
    root.classList.toggle("sys-other", s.on && s.store !== "memories");
    var head = root.querySelector(".mem-head");
    var old = root.querySelector(".sys-toggle");
    if (old) { old.parentNode.removeChild(old); }
    if (head) { head.appendChild(toggleButton()); }
    if (!s.on) { return; }
    root.insertBefore(storeList(), head ? head.nextSibling : root.firstChild);
    if (s.store !== "memories") { root.appendChild(pane()); }
    var again = held && root.querySelector('.sys-store[data-store="' + held + '"]');
    if (again) { again.focus(); }
  }

  function toggleButton() {
    var visible = s.on ? STORES.length : 1;
    return el("button.sys-toggle", { type: "button", role: "switch", "aria-checked": String(s.on),
      title: t("system.toggle_hint"), on: { click: toggle } },
      el("span.sys-switch", { "aria-hidden": "true" }, el("span.sys-knob")),
      el("span.sys-toggle-label", { text: t("system.toggle") }),
      el("span.sys-toggle-count", { text: visible + " / " + STORES.length }));
  }

  function toggle() {
    s.on = !s.on;
    if (!s.on) {
      s.store = "memories";
      stopPolling();
    } else {
      if (!s.tables) { load(); }
      startPolling();
    }
    render();
    var again = dom.root && dom.root.querySelector(".sys-toggle");
    if (again) { again.focus(); }
  }

  /* The stores: those that open as a page or a grid first, then the ones that give only counts,
     under that name once. */
  function storeList() {
    var open = el("ul.sys-list", { role: "list" });
    var counted = el("ul.sys-list", { role: "list", "aria-labelledby": "sys-counted" });
    STORES.forEach(function (name) {
      var total = totalOf(name);
      var current = name === s.store;
      var button = el("button.sys-store" + (current ? ".is-current" : ""), { type: "button",
        "aria-current": current ? "true" : null, "data-store": name,
        on: { click: function () { choose(name); } } },
        el("span.sys-store-name", { text: storeLabel(name) }),
        el("span.sys-store-count", { text: total === null ? (s.loading ? "…" : "") : QM.number(total) }));
      (COUNTS_ONLY[name] ? counted : open).appendChild(el("li", button));
    });
    var bar = el("nav.sys-stores", { "aria-label": t("system.stores") }, open,
      el("div.sys-counted", el("span.sys-counted-name", { id: "sys-counted", text: t("system.counts_only") }), counted));
    if (s.error) {
      bar.appendChild(el("p.small.sys-error", { role: "alert", text: errorLine(s.error) }));
      bar.appendChild(el("button.btn.btn-secondary.btn-sm", { type: "button", on: { click: reloadAll } },
        icon("refresh"), el("span", { text: t("system.reload") })));
    }
    return bar;
  }

  function choose(name) {
    if (name === "original_text" && document.getElementById("view-source")) {
      if (QM.openSource) { QM.openSource({}); } else { location.hash = "#source"; }
      return;
    }
    s.store = name;
    render();
    if (browsable(name) && !storeState(name).data) { loadRows(name); }
    var head = dom.root.querySelector(".sys-pane h2");
    if (head) { head.focus(); }
  }

  /* Reads ----------------------------------------------------------------------------- */
  function load() {
    var user = QM.state.user;
    if (!user) { return; }
    var gen = ++s.gen;
    s.loading = true; s.error = null;
    render();
    QM.api.systemTables(user).then(function (data) {
      if (gen !== s.gen) { return; }
      s.loading = false; s.tables = data; s.mark = data.forget_mark || null;
      render();
    }, function (error) {
      if (gen !== s.gen) { return; }
      s.loading = false; s.error = error;
      render();
    });
  }

  function reloadAll() {
    /* A forget or another change of the memories: the photos kept in the page go too. */
    if (QM.subjectPhotos) { QM.subjectPhotos.forgetChanged(); }
    if (QM.memoryPhotos) { QM.memoryPhotos.forgetChanged(); }
    var keep = {};
    Object.keys(s.stores).forEach(function (name) {
      var st = s.stores[name];
      keep[name] = { mode: st.mode, offset: st.offset, limit: st.limit, order: st.order, filter: st.filter, q: st.q };
    });
    reset();
    Object.keys(keep).forEach(function (name) {
      var st = storeState(name), k = keep[name];
      st.mode = k.mode; st.offset = k.offset; st.limit = k.limit; st.order = k.order; st.filter = k.filter; st.q = k.q;
    });
    load();
    if (browsable(s.store)) { loadRows(s.store); }
  }

  function query(name) {
    var st = storeState(name);
    var body = { user_id: QM.state.user, store: name, filter: st.filter, offset: st.offset, limit: st.limit };
    if (st.q) { body.q = st.q; }
    if (st.order) { body.order = st.order; }
    return body;
  }

  function loadRows(name) {
    var st = storeState(name);
    if (!QM.state.user) { return; }
    var gen = ++st.gen;
    st.loading = true; st.error = null;
    renderPane();
    QM.api.systemRows(query(name)).then(function (data) {
      if (gen !== st.gen) { return; }
      st.loading = false; st.data = data; st.offset = data.offset;
      if (data.forget_mark !== undefined && s.mark !== null && data.forget_mark !== s.mark) { reloadAll(); return; }
      renderPane();
    }, function (error) {
      if (gen !== st.gen) { return; }
      st.loading = false; st.error = error;
      renderPane();
    });
  }

  function loadStats(name, field) {
    var st = storeState(name);
    st.statsField = field; st.stats = null; st.statsError = null;
    renderPane();
    var body = { user_id: QM.state.user, store: name, field: field, filter: st.filter };
    if (st.q) { body.q = st.q; }
    QM.api.systemStats(body).then(function (data) {
      if (st.statsField !== field) { return; }
      st.stats = data;
      renderPane();
    }, function (error) {
      if (st.statsField !== field) { return; }
      st.statsError = error;
      renderPane();
    });
  }

  /* A forget made elsewhere (an agent's tool) changes the mark: read the stores again. */
  function checkMark() {
    var user = QM.state.user;
    if (!user || !s.on || !QM.api.graphMark) { return; }
    QM.api.graphMark(user).then(function (data) {
      if (!s.on || user !== QM.state.user) { return; }
      var mark = data && data.mark !== undefined ? data.mark : null;
      if (s.tables && mark !== s.mark) { reloadAll(); }
    }, function () { /* the next check tries again */ });
  }
  function startPolling() {
    stopPolling();
    pollTimer = setInterval(function () { if (!document.hidden && dom.root && !dom.root.hidden) { checkMark(); } }, MARK_POLL_MS);
  }
  function stopPolling() { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } }

  /* The selected store --------------------------------------------------------------------- */
  function pane() {
    var name = s.store;
    var st = storeState(name);
    var total = totalOf(name);
    var title = el("h2.sys-title", { tabindex: "-1" }, el("span", { text: storeLabel(name) }),
      total !== null ? el("span.sys-title-count", { text: "· " + QM.number(total) }) : null,
      COUNTS_ONLY[name] ? el("span.sys-badge", { text: t("system.counts_only") }) : null);
    var seg = el("div.seg.seg-sm", { role: "group", "aria-label": t("system.mode") });
    ["data", "schema"].forEach(function (mode) {
      seg.appendChild(el("button", { type: "button", "aria-pressed": String(st.mode === mode),
        on: { click: function () { st.mode = mode; renderPane(); } } }, el("span", { text: t("system.mode_" + mode) })));
    });
    /* The assistant stays at hand while a store is open (views-assist.js). */
    var head = el("div.sys-head", title,
      el("div.sys-head-actions", seg, QM.pageActions ? QM.pageActions("memories") : null));
    var body = el("div.sys-body");
    var section = el("section.sys-pane", { "aria-label": storeLabel(name) }, head, body);
    fillBody(body, name, st);
    return section;
  }

  function renderPane() {
    if (!dom.root || !s.on || s.store === "memories") { return; }
    var old = dom.root.querySelector(":scope > .sys-pane");
    var fresh = pane();
    if (old) { dom.root.replaceChild(fresh, old); } else { dom.root.appendChild(fresh); }
  }

  function fillBody(body, name, st) {
    if (st.mode === "schema") { body.appendChild(schemaView(name)); return; }
    if (!s.tables) {
      body.appendChild(s.error ? el("p.sys-error", { role: "alert", text: errorLine(s.error) }) : QM.skeletonLines(4));
      return;
    }
    if (name === "original_text") { body.appendChild(sourceCard()); return; }
    if (name === "tombstones") { body.appendChild(tombstoneCard()); return; }
    if (COUNTS_ONLY[name]) { body.appendChild(countsCard(name)); return; }
    gridView(body, name, st);
  }

  function sourceCard() {
    return el("div.card.sys-card",
      el("p.sys-big", { text: QM.number(totalOf("original_text") || 0) }),
      el("p", { text: t("system.messages") }),
      el("p.small.muted", { text: t("system.source_soon") }));
  }

  function tombstoneCard() {
    return el("div.card.sys-card.sys-tomb",
      el("p.sys-big", { text: t("system.forgotten_n", { n: QM.number(totalOf("tombstones") || 0) }) }),
      el("p.sys-note", { text: t("system.forgotten_never") }));
  }

  function timeText(ms) { return ms === null || ms === undefined ? "—" : QM.shortDate(ms); }

  function measureText(m) {
    var parts = [];
    var unit = m.name === "duration_ms" || m.name === "latency_ms" ? function (v) { return QM.duration ? QM.duration(v) : v + " ms"; }
      : m.name === "body_bytes" ? bytes : function (v) { return QM.number(v); };
    if (m.median !== undefined && m.median !== null) { parts.push(t("system.median") + " " + unit(m.median)); }
    if (m.p90 !== undefined && m.p90 !== null) { parts.push("p90 " + unit(m.p90)); }
    if (m.total !== undefined && m.total !== null) { parts.push(t("system.total") + " " + unit(m.total)); }
    if (m.largest !== undefined && m.largest !== null) { parts.push(t("system.largest") + " " + unit(m.largest)); }
    return parts.length ? label("system.measure.", m.name) + ": " + parts.join(" · ") : label("system.measure.", m.name) + ": —";
  }

  function bytes(n) {
    if (n < 1024) { return QM.number(n) + " B"; }
    if (n < 1048576) { return (Math.round(n / 102.4) / 10) + " KB"; }
    return (Math.round(n / 104857.6) / 10) + " MB";
  }

  function countsCard(name) {
    var entry = entryOf(name) || {};
    var summary = entry.summary || {};
    var card = el("div.card.sys-card");
    card.appendChild(el("p.sys-card-title", el("strong", { text: storeLabel(name) + " · " + QM.number(entry.total || 0) }),
      el("span.muted", { text: " (" + t("system.counts_only") + ")" })));
    (summary.groups || []).forEach(function (group) {
      var line = el("p.sys-group", el("span.sys-group-name", { text: label("system.group.", group.name) + ": " }));
      if (!group.values || !group.values.length) { line.appendChild(el("span.muted", { text: "—" })); }
      (group.values || []).forEach(function (v, i) {
        if (i) { line.appendChild(el("span.sys-sep", { "aria-hidden": "true", text: " · " })); }
        line.appendChild(el("span.sys-gv", el("span", { text: label("system.value.", v.value) }), " ", el("strong", { text: QM.number(v.count) }),
          v.last_ms ? el("span.muted", { text: " (" + timeText(v.last_ms) + ")" }) : null));
      });
      if (group.truncated) { line.appendChild(el("span.muted", { text: " · …" })); }
      card.appendChild(line);
    });
    (summary.measures || []).forEach(function (m) { card.appendChild(el("p.sys-group", { text: measureText(m) })); });
    if (summary.first_ms || summary.last_ms) {
      card.appendChild(el("p.sys-group", { text: summary.first_ms ? t("system.range", { from: timeText(summary.first_ms), to: timeText(summary.last_ms) })
        : t("system.last_update", { at: timeText(summary.last_ms) }) }));
    }
    card.appendChild(el("p.sys-note", { text: t("system.counts_note") }));
    return card;
  }

  /* Schema: every column with its treatment; NEVER columns greyed with their reason. */
  function schemaView(name) {
    var table = el("table.sys-grid.sys-schema");
    table.appendChild(el("thead", el("tr",
      ["field", "type", "treatment", "description"].map(function (k) { return el("th", { scope: "col", text: t("system.col_" + k) }); }))));
    var tbody = el("tbody");
    schemaOf(name).forEach(function (c) {
      var never = c.treatment === "NEVER";
      tbody.appendChild(el("tr" + (never ? ".is-never" : ""),
        el("td", el("code", { text: c.field })),
        el("td", { text: c.type }),
        el("td", QM.chip(t("system.treat." + c.treatment), c.treatment === "AS-IS" ? "ok" : c.treatment === "MASKED" ? "hl" : c.treatment === "META" ? "past" : "neutral")),
        el("td", el("span", { text: describe(name, c) }),
          never && c.reason ? el("span.sys-reason", { text: " " + t("system.reason." + c.reason) }) : null)));
    });
    table.appendChild(tbody);
    return el("div.sys-scroll", table,
      el("p.small.muted.sys-legend", { text: t("system.treat_legend") }));
  }

  /* Data: the grid, its toolbar, the stats panel and the pager. */
  function gridView(body, name, st) {
    var columns = schemaOf(name).filter(function (c) { return c.treatment === "AS-IS" || c.treatment === "MASKED"; });
    var hasText = columns.some(function (c) { return c.treatment === "MASKED" && c.type === "text"; });
    var tools = el("div.sys-tools");
    if (hasText) {
      var input = el("input.input", { type: "search", maxlength: "200", value: st.q, placeholder: t("system.search"),
        "aria-label": t("system.search") });
      var timer = null;
      input.addEventListener("input", function () {
        clearTimeout(timer);
        timer = setTimeout(function () { st.q = input.value.trim(); st.offset = 0; loadRows(name); }, 300);
      });
      tools.appendChild(el("div.input-icon.sys-search", icon("search"), input));
    }
    Object.keys(st.filter).forEach(function (field) {
      tools.appendChild(el("button.chip.chip-hl.sys-filter", { type: "button", title: t("system.filter_remove"),
        on: { click: function () { delete st.filter[field]; st.offset = 0; loadRows(name); } } },
        el("span", { text: field + " = " + label("system.value.", st.filter[field]) }), icon("close")));
    });
    tools.appendChild(el("button.icon-btn", { type: "button", title: t("system.reload"), "aria-label": t("system.reload"),
      on: { click: function () { loadRows(name); } } }, icon("refresh")));
    body.appendChild(tools);
    if (st.statsField) { body.appendChild(statsPanel(name, st)); }
    if (st.error) {
      body.appendChild(el("div.sys-error", { role: "alert" }, el("span", { text: errorLine(st.error) }), " ",
        el("button.btn.btn-secondary.btn-sm", { type: "button", on: { click: function () { loadRows(name); } } }, el("span", { text: t("system.reload") }))));
    }
    var data = st.data;
    if (!data) { body.appendChild(QM.skeletonLines(6)); return; }
    var table = el("table.sys-grid", { "aria-busy": String(!!st.loading) });
    var shown = (data.columns || []).filter(function (f) { return columns.some(function (c) { return c.field === f; }); });
    /* The masked text reads first, after the row's own id; the rest keep the service's order. */
    var texts = shown.filter(function (f) { var c = columnOf(name, f); return c && c.treatment === "MASKED"; });
    shown = shown.slice(0, 1).filter(function (f) { return texts.indexOf(f) < 0; }).concat(texts,
      shown.slice(1).filter(function (f) { return texts.indexOf(f) < 0; }));
    /* A Subjects row ends with its photo (views-photos.js), read from subject-photos and never a row field. */
    var photos = name === "subjects" && QM.subjectPhotos ? QM.subjectPhotos : null;
    if (photos) {
      shown = shown.concat(["photo"]);
      if (QM.memoryPhotos) { shown = shown.concat(["attachments"]); }
      photos.load(QM.state.user).catch(function () { /* the cells show no photo */ });
    }
    var tr = el("tr");
    shown.forEach(function (field) {
      var c = columnOf(name, field) || {};
      var sortable = c.treatment === "AS-IS";
      var sorted = st.order && st.order.field === field ? st.order.dir : null;
      var th = el("th", { scope: "col", "aria-sort": sorted ? (sorted === "asc" ? "ascending" : "descending") : null });
      th.appendChild(sortable ? el("button.sys-sort", { type: "button", title: describe(name, c),
        on: { click: function () {
          st.order = { field: field, dir: sorted === "asc" ? "desc" : "asc" };
          st.offset = 0; loadRows(name);
        } } }, el("span", { text: field }), icon(sorted === "asc" ? "sort-up" : sorted === "desc" ? "sort-down" : "sort", "icon-sm"))
        : el("span.sys-th", { title: describe(name, c), text: field }));
      if (c.stat && c.stat !== "none") {
        th.appendChild(el("button.icon-btn.sys-stat-btn", { type: "button", title: t("system.stats_for", { field: field }),
          "aria-label": t("system.stats_for", { field: field }), on: { click: function () { loadStats(name, field); } } }, icon("chip", "icon-sm")));
      }
      tr.appendChild(th);
    });
    table.appendChild(el("thead", tr));
    var tbody = el("tbody");
    (data.rows || []).forEach(function (row) {
      var line = el("tr.sys-row", { tabindex: "0", on: {
        click: function (e) { if (!e.target.closest("button")) { inspect(name, row, shown); } },
        keydown: function (e) { if (e.key === "Enter" && !e.target.closest("button")) { inspect(name, row, shown); } } } });
      shown.forEach(function (field) {
        if (field === "attachments") { line.appendChild(el("td", QM.memoryPhotos.badge(row.subject_id, true))); return; }
        line.appendChild(photos && field === "photo" ? el("td.sys-photo", photos.cell(row)) : cell(name, field, row[field]));
      });
      tbody.appendChild(line);
    });
    table.appendChild(tbody);
    if (!(data.rows || []).length) {
      body.appendChild(QM.emptyState("database", t("system.no_rows"), Object.keys(st.filter).length || st.q ? t("system.no_rows_filtered") : null));
    } else {
      body.appendChild(el("div.sys-scroll", table));
    }
    body.appendChild(pager(name, st, data));
  }

  function isId(field) { return /(^|_)id$/.test(field) && field !== "session_id"; }

  function cell(name, field, value) {
    var c = columnOf(name, field) || {};
    if (value === null || value === undefined) { return el("td.muted", { text: "—" }); }
    if (isId(field) && typeof value === "string") {
      var opens = field === "memory_id" || field === "from_id";
      return el("td.sys-id", opens ? el("button.link-btn", { type: "button", title: value,
        on: { click: function () { openMemory(value); } } }, el("code", { text: QM.shortMemoryId ? QM.shortMemoryId(value) : value }))
        : el("code", { title: value, text: QM.shortMemoryId ? QM.shortMemoryId(value) : value }));
    }
    if (c.type === "time" && typeof value === "number") { return el("td.sys-time", QM.timeEl(value, "date")); }
    if (typeof value === "boolean") { return el("td", { text: value ? t("system.yes") : t("system.no") }); }
    if (c.treatment === "MASKED") { return el("td.sys-text", { text: String(value) }); }
    if (c.type === "category" && c.treatment === "AS-IS") {
      return el("td", el("button.sys-cat", { type: "button", title: t("system.filter_by"),
        on: { click: function () { filterBy(name, field, value); } } }, el("span", { text: label("system.value.", value) })));
    }
    return el("td", { text: typeof value === "number" ? QM.number(value) : String(value) });
  }

  function openMemory(id) {
    var cached = QM.state.memoryCache && QM.state.memoryCache[id];
    if (QM.openMemory) { QM.openMemory(id, cached || {}); }
  }

  function filterBy(name, field, value) {
    var st = storeState(name);
    st.filter[field] = value;
    st.offset = 0;
    loadRows(name);
  }

  function pager(name, st, data) {
    var total = data.total || 0;
    var from = total ? data.offset + 1 : 0;
    var to = Math.min(total, data.offset + (data.rows || []).length);
    var last = total ? Math.floor((total - 1) / st.limit) * st.limit : 0;
    function go(offset) { st.offset = Math.max(0, offset); loadRows(name); }
    var size = el("select.select.sys-size", { "aria-label": t("system.page_size"),
      on: { change: function () { st.limit = Number(size.value); st.offset = 0; loadRows(name); } } });
    SIZES.forEach(function (n) { size.appendChild(el("option", { value: String(n), text: String(n), selected: n === st.limit })); });
    function nav(iconName, text, offset, disabled) {
      return el("button.icon-btn", { type: "button", title: text, "aria-label": text, disabled: disabled,
        on: { click: function () { go(offset); } } }, el("span", { "aria-hidden": "true", text: iconName }));
    }
    return el("div.sys-pager",
      el("span.sys-range", { role: "status", text: t("system.range_rows", { from: QM.number(from), to: QM.number(to), total: QM.number(total) }) }),
      el("label.sys-size-label", el("span", { text: t("system.page_size") }), size),
      nav("«", t("system.first"), 0, data.offset === 0),
      nav("‹", t("system.prev"), data.offset - st.limit, data.offset === 0),
      nav("›", t("system.next"), data.offset + st.limit, !data.has_more),
      nav("»", t("system.last"), last, !data.has_more));
  }

  function statsPanel(name, st) {
    var field = st.statsField;
    var close = el("button.icon-btn", { type: "button", "aria-label": t("common.close"),
      on: { click: function () { st.statsField = null; st.stats = null; renderPane(); } } }, icon("close"));
    var panel = el("div.card.sys-stats", { role: "region", "aria-label": t("system.stats_for", { field: field }) },
      el("div.sys-stats-head", el("strong", { text: t("system.stats_for", { field: field }) }), close));
    if (st.statsError) { panel.appendChild(el("p.sys-error", { text: errorLine(st.statsError) })); return panel; }
    var data = st.stats;
    if (!data) { panel.appendChild(QM.skeletonLines(2)); return panel; }
    panel.appendChild(el("p.small.muted", { text: t("system.stats_line", { total: QM.number(data.total), nulls: QM.number(data.nulls) }) }));
    var bars = [];
    if (data.kind === "category") {
      bars = (data.values || []).map(function (v) { return [label("system.value.", v.value), v.count]; });
    } else if (data.kind === "time") {
      if (data.range) { panel.appendChild(el("p", { text: t("system.range", { from: timeText(data.range.min), to: timeText(data.range.max) }) })); }
      bars = (data.months || []).map(function (m) { return [m.month, m.count]; });
    } else if (data.kind === "length") {
      panel.appendChild(el("p.small.muted", { text: t("system.length_only") }));
      bars = (data.lengths || []).map(function (b) { return [b.bucket, b.count]; });
    } else if (data.kind === "number" && data.percentiles) {
      var p = data.percentiles;
      panel.appendChild(el("div.sys-pct", ["p0", "p25", "p50", "p75", "p100"].map(function (k) {
        return el("div", el("span.muted", { text: k }), el("strong", { text: QM.number(p[k]) }));
      })));
    }
    var max = bars.reduce(function (m, b) { return Math.max(m, b[1]); }, 0) || 1;
    if (bars.length) {
      var list = el("div.sys-bars");
      bars.forEach(function (b) {
        var meter = el("meter.sys-meter", { min: "0", max: String(max), value: String(b[1]) });
        list.appendChild(el("div.sys-bar", el("span.sys-bar-label", { text: b[0] }), meter, el("span.sys-bar-n", { text: QM.number(b[1]) })));
      });
      panel.appendChild(list);
      if (data.truncated) { panel.appendChild(el("p.small.muted", { text: "…" })); }
    }
    return panel;
  }

  /* A row's inspector: the same projected fields, never raw JSON. */
  function inspect(name, row, fields) {
    var dlg = QM.dialog({ title: storeLabel(name), icon: "database" });
    var list = el("dl.sys-inspect");
    fields.forEach(function (field) {
      if ((field === "photo" || field === "attachments") && name === "subjects") { return; }
      var c = columnOf(name, field) || {};
      var value = row[field];
      var shown = value === null || value === undefined ? "—" : c.type === "time" && typeof value === "number" ? QM.absTime ? QM.absTime(value, true) : String(value)
        : typeof value === "boolean" ? (value ? t("system.yes") : t("system.no")) : String(value);
      var dd = el("dd", { text: shown });
      if (c.type === "category" && c.treatment === "AS-IS" && value !== null && value !== undefined) {
        dd.appendChild(el("button.link-btn.sys-filter-by", { type: "button", on: { click: function () { dlg.close(); filterBy(name, field, value); } } },
          el("span", { text: " " + t("system.filter_by") })));
      }
      if ((field === "memory_id" || field === "from_id") && typeof value === "string") {
        dd.appendChild(el("button.link-btn", { type: "button", on: { click: function () { dlg.close(); openMemory(value); } } },
          el("span", { text: " " + t("system.open_memory") })));
      }
      list.appendChild(el("dt", el("code", { text: field }), " ", el("span.muted", { text: t("system.treat." + c.treatment) })));
      list.appendChild(dd);
    });
    dlg.body.appendChild(list);
    if (name === "subjects" && QM.subjectPhotos) { dlg.body.appendChild(QM.subjectPhotos.panel(row)); }
    if (name === "subjects" && QM.memoryPhotos) { dlg.body.appendChild(QM.memoryPhotos.panel(null, row.subject_id)); }
    dlg.footer.appendChild(el("button.btn.btn-secondary", { type: "button", on: { click: function () { dlg.close(); } } }, el("span", { text: t("common.close") })));
  }

  QM.systemData = { attach: attach, stores: STORES, state: s };
})();
