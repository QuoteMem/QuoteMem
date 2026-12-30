/* QuoteMem console: Overview. */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t, tn = QM.tn;
  var view = QM.views.overview = {};
  var dom = {};
  var mem = { counts: null, newest: null, error: null, user: null, loading: false, pending: false };

  view.mount = function (root) {
    dom.root = root;
    dom.banner = el("div");
    dom.sample = el("div", { hidden: true });
    dom.photos = el("p.media-warning");
    dom.tiles = el("div.tiles");
    dom.spark = el("div");
    dom.newest = el("div");
    dom.providers = el("div");
    dom.health = el("div");
    root.appendChild(dom.banner);
    root.appendChild(dom.sample);
    root.appendChild(dom.photos);
    root.appendChild(dom.tiles);
    root.appendChild(el("div.grid.grid-main",
      el("div.stack-lg", dom.spark, dom.newest),
      el("div.stack-lg", dom.providers, dom.health)));
    if (QM.importCard) { root.appendChild(QM.importCard("overview")); }  /* views-import.js */
    QM.on("overview", function () { if (!root.hidden) { render(); } });
    QM.on("activity", function () { if (!root.hidden) { renderSpark(); } });
    /* The numbers and the newest cards are one user's: another user's page starts without them. */
    QM.on("user", function () { invalidateNewest(); if (!root.hidden) { render(); } });
    QM.on("memories-changed", invalidateNewest);
    QM.on("page-restored", invalidateNewest);
    QM.on("added", function () { mem.user = null; if (!root.hidden) { loadMemories(); } });
    QM.on("serving", function () { mem.user = null; if (!root.hidden) { loadMemories(); } });
    QM.on("lang", function () { render(); renderSpark(); renderNewest(); });
  };
  view.show = function () {
    if (QM.importCard) { QM.importCard("overview"); }
    render();
    renderSpark();
    if (QM.memoryPhotos && mem.user === QM.state.user) { QM.memoryPhotos.overview(dom.photos); }
    if (mem.user !== QM.state.user) { loadMemories(); } else { renderNewest(); }
  };

  /* A hidden Overview still owns the newest cards and their quotes. Drop both
     the cards and any list response that started before the forget or for another user. */
  var newestRead = 0;
  function invalidateNewest() {
    mem.user = null;
    newestRead++;
    mem.newest = mem.counts = mem.error = null;
    mem.loading = mem.pending = false;
    QM.clear(dom.newest);
    if (!dom.root.hidden) { loadMemories(); }
  }

  function loadMemories() {
    if (QM.memoryPhotos) { QM.memoryPhotos.overview(dom.photos); }
    var user = QM.state.user, read = ++newestRead;
    if (!user) { mem.user = null; renderNewest(); return; }
    mem.loading = true;
    renderNewest();
    function wanted() { return read === newestRead && user === QM.state.user; }
    QM.api.memories({ user_id: user, status: "all", limit: 5 }, wanted).then(function (data) {
      if (!wanted()) { return; }
      mem.user = user;
      mem.counts = data.counts || null;
      mem.newest = Array.isArray(data.memories) ? data.memories : [];
      mem.newest.forEach(function (m) { if (m && m.memory_id) { QM.state.memoryCache[m.memory_id] = m; } });
      mem.error = null; mem.loading = false;
      /* A running forget withholds memories that may stay: counts and a list it empties say
         nothing yet. The page reads again once the forget mark moves ("memories-changed"). */
      mem.pending = window.QMUniverse.pendingForget(data);
      if (mem.pending) { mem.counts = null; }
      render(); renderNewest();
    }, function (error) {
      if (!wanted()) { return; }
      mem.error = error; mem.loading = false; mem.counts = null;
      render(); renderNewest();
    });
  }

  function sumToday(kind) {
    var clients = QM.state.clients && Array.isArray(QM.state.clients.clients) ? QM.state.clients.clients : [];
    return clients.reduce(function (acc, c) {
      if (!c) { return acc; }  /* the owner's own Adds and Asks in this console count too */
      var v = c.today && typeof c.today[kind] === "number" ? c.today[kind] : 0;
      return acc + v;
    }, 0);
  }

  function render() {
    var doc = QM.state.overview;
    renderBanner(doc);
    renderTiles(doc);
    renderProviders(doc);
    renderHealth(doc);
  }

  function renderBanner(doc) {
    var box = QM.clear(dom.banner);
    if (!doc) { box.appendChild(el("div.skeleton.sk-tile", { "aria-hidden": "true" })); return; }
    if (QM.state.overviewError) { return; }  // The page already shows why this one is old.
    var s = QM.serviceState(doc);
    var cls = s.kind === "running" ? "" : s.kind === "attention" ? ".banner-warn" : ".banner-starting";
    var since = typeof doc.started_at_ms === "number" ? QM.duration(QM.now() - doc.started_at_ms) : null;
    var meta = [];
    if (doc.version) { meta.push("QuoteMem " + doc.version); }
    if (since && s.kind !== "starting") { meta.push(t("overview.up_for", { d: since })); }
    if (doc.console && doc.console.url) { meta.push(QM.hostOf(doc.console.url)); }
    var activeNow = doc.clients && typeof doc.clients.active === "number" ? doc.clients.active : 0;
    var title = s.kind === "running" ? (activeNow ? tn("overview.running_active", activeNow) : t("overview.running_idle")) : t("state." + s.kind);
    box.appendChild(el("div.banner" + cls, { role: "status" },
      el("div.banner-icon", s.kind === "starting" || s.kind === "stopping" ? el("span.spinner") : icon(s.kind === "running" ? "check" : "alert")),
      el("div.banner-body",
        el("div.banner-title", el("span", { text: title })),
        s.reasons && s.reasons.length
          ? s.reasons.map(function (r) { return el("div.banner-line", { text: r }); })
          : el("div.banner-line", { text: meta.join(" · ") })),
      s.kind === "attention" && !s.help ? null : bannerLink(s.help)));
  }

  function bannerLink(help) {
    if (QM.sample && help !== "faults") { return null; }
    return el("a.btn.btn-secondary.btn-sm", { href: help === "faults" ? "#activity" : help === "caps" ? "#settings" : "#agents",
      on: { click: function () { if (help === "caps" && QM.showCaps) { QM.showCaps(); } } } },
      el("span", { text: t(help === "faults" ? "overview.see_faults" : help === "caps" ? "overview.see_caps" : "overview.see_agents") }), icon("chevron"));
  }

  function tile(opts) {
    var node = el(opts.href ? "a.tile.tile-button" : "div.tile", opts.href ? { href: opts.href } : null,
      el("div.tile-label", icon(opts.icon, "icon-sm"), el("span", { text: opts.label })),
      el("div.tile-value", { text: opts.value }),
      opts.foot ? el("div.tile-foot", { text: opts.foot }) : null,
      opts.meter || null);
    if (opts.accent) { node.classList.add("tile-accent", "tile-" + opts.accent); }
    return node;
  }

  function renderTiles(doc) {
    var box = QM.clear(dom.tiles);
    if (!doc) { for (var i = 0; i < 4; i++) { box.appendChild(el("div.skeleton.sk-tile", { "aria-hidden": "true" })); } return; }
    var c = mem.counts;
    var dash = mem.loading && !c ? "…" : "–";
    box.appendChild(tile({ icon: "memories", label: t("overview.current"), value: c ? QM.number(c.current || 0) : dash,
      foot: QM.state.user ? QM.tUser("overview.for_user", QM.state.user) : null, accent: "ok", href: "#memories" }));
    box.appendChild(tile({ icon: "history", label: t("overview.past"), value: c ? QM.number(c.past || 0) : dash,
      foot: t("overview.past_foot"), accent: "past", href: "#memories" }));
    box.appendChild(tile({ icon: "alert", label: t("overview.outdated"), value: c ? QM.number(c.possibly_outdated || 0) : dash,
      foot: t("overview.outdated_foot"), accent: "warn", href: "#memories" }));
    var cl = doc.clients || {};
    box.appendChild(tile({ icon: "agents", label: t("overview.agents_now"), value: QM.number(cl.active || 0),
      foot: tn("overview.connected", Math.max(0, (cl.connected || 0) - (cl.active || 0))),
      accent: "ink", href: QM.sample ? null : "#agents" }));
    /* The last tile is what the day cost, where it has a cap, else the day's searches. */
    var spend = doc.spend;
    var capped = spend && !spend.totals_incomplete && spend.limits &&
      typeof spend.limits.budget_usd === "number";
    box.appendChild(tile({ icon: "plus", label: t("overview.adds_today"), value: QM.number(sumToday("add")),
      foot: capped ? tn("overview.searches_today", sumToday("search")) : t("overview.adds_foot"), accent: "hl", href: "#activity" }));
    if (capped) {
      var ratio = spend.limits.budget_usd > 0 ? Math.min(1, (spend.spent_usd || 0) / spend.limits.budget_usd) : 0;
      var fill = el("div.meter-fill" + (ratio >= 1 ? ".danger" : ratio > 0.8 ? ".warn" : ""));
      fill.style.setProperty("--w", Math.round(ratio * 100) + "%");
      box.appendChild(tile({ icon: "coins", label: t("overview.spend"), value: QM.money(spend.spent_usd || 0),
        foot: t("overview.of_cap", { cap: QM.money(spend.limits.budget_usd) }), meter: el("div.meter", fill) }));
    } else {
      box.appendChild(tile({ icon: "search", label: t("overview.searches_tile"), value: QM.number(sumToday("search")),
        foot: t("overview.searches_foot"), accent: "ink", href: "#activity" }));
    }
  }

  function renderSpark() {
    var box = QM.clear(dom.spark);
    var card = el("section.card", el("div.card-head", el("h2.card-title", icon("activity"), el("span", { text: t("overview.activity") })),
      el("a.card-link", { href: "#activity" }, el("span", { text: t("overview.open_activity") }), icon("chevron", "icon-sm"))));
    box.appendChild(card);
    if (!QM.state.activityLoaded) { card.appendChild(el("div.skeleton", { "aria-hidden": "true" })).classList.add("spark"); return; }
    var BUCKET = 5 * 60 * 1000, N = 24;
    var now = QM.now();
    var end = Math.ceil(now / BUCKET) * BUCKET;
    var start = end - N * BUCKET;
    var ok = [], err = [];
    for (var i = 0; i < N; i++) { ok.push(0); err.push(0); }
    var total = 0;
    QM.state.events.forEach(function (e) {
      if (!e || e.client === "console" || typeof e.at_ms !== "number" || e.at_ms < start || e.at_ms >= end) { return; }
      var b = Math.floor((e.at_ms - start) / BUCKET);
      if (typeof e.status === "number" && e.status >= 400) { err[b]++; } else { ok[b]++; }
      total++;
    });
    var max = 1;
    for (var j = 0; j < N; j++) { max = Math.max(max, ok[j] + err[j]); }
    var W = 480, H = 120, PAD = 18, gap = 4, bw = (W - gap * (N - 1)) / N;
    var svg = QM.svg("svg", { viewBox: "0 0 " + W + " " + H, preserveAspectRatio: "none", role: "img",
      "aria-label": tn("overview.spark_label", total), class: "spark" });
    var plot = H - PAD;
    for (var k = 0; k < N; k++) {
      var x = k * (bw + gap);
      var sum = ok[k] + err[k];
      if (!sum) { svg.appendChild(QM.svg("rect", { x: x, y: plot - 2, width: bw, height: 2, rx: 1, class: "spark-bar zero" })); continue; }
      var hOk = (ok[k] / max) * (plot - 6), hErr = (err[k] / max) * (plot - 6);
      var title = QM.svg("title", {});
      title.textContent = QM.clock(start + k * BUCKET).slice(0, 5) + " · " + tn("overview.requests", sum);
      var group = QM.svg("g", {});
      group.appendChild(title);
      if (ok[k]) { group.appendChild(QM.svg("rect", { x: x, y: plot - hOk - hErr, width: bw, height: Math.max(2, hOk), rx: 2, class: "spark-bar" })); }
      if (err[k]) { group.appendChild(QM.svg("rect", { x: x, y: plot - hErr, width: bw, height: Math.max(2, hErr), rx: 2, class: "spark-bar err" })); }
      svg.appendChild(group);
    }
    svg.appendChild(QM.svg("line", { x1: 0, y1: plot + 0.5, x2: W, y2: plot + 0.5, class: "spark-axis" }));
    [[0, "start"], [N / 2, "middle"], [N, "end"]].forEach(function (p) {
      var label = QM.svg("text", { x: p[0] === N ? W : p[0] * (bw + gap), y: H - 2, "text-anchor": p[1], class: "spark-label" });
      label.textContent = p[0] === N ? t("overview.now") : t("overview.ago_min", { m: (N - p[0]) * 5 });
      svg.appendChild(label);
    });
    card.appendChild(el("div.card-sub", { text: tn("overview.spark_sub", total) }));
    card.appendChild(svg);
    card.appendChild(el("div.spark-legend", el("span", el("i.swatch"), el("span", { text: t("overview.ok_requests") })),
      el("span", el("i.swatch.err"), el("span", { text: t("overview.err_requests") }))));
  }

  function renderNewest() {
    dom.sample.hidden = true;
    var box = QM.clear(dom.newest);
    var card = el("section.card", el("div.card-head", el("h2.card-title", icon("quote"), el("span", { text: t("overview.newest") })),
      el("a.card-link", { href: "#memories" }, el("span", { text: t("overview.all_memories") }), icon("chevron", "icon-sm"))));
    box.appendChild(card);
    if (!QM.state.user) { card.appendChild(QM.noUser("user", t("memories.no_user"), null)); return; }
    if (mem.error) {
      card.appendChild(el("div.note" + (mem.error.starting ? "" : ".note-danger"), icon(mem.error.starting ? "info" : "alert"),
        el("span", { text: mem.error.starting ? t("memories.starting_line") : QM.describeError(mem.error) })));
      return;
    }
    if (!mem.newest) { card.appendChild(QM.skeletonLines(5)); return; }
    if (mem.pending) {
      card.appendChild(el("div.note", icon("info"), el("span", { text: t("notice.pending") })));
    } else if (!mem.newest.length) {
      if (QM.sampleButton) {
        dom.sample.hidden = false;
        QM.clear(dom.sample).appendChild(el("section.sample-invitation",
          el("div", el("h2", { text: t("sample.title") }), el("p", { text: t("sample.line") })),
          QM.sampleButton()));
      }
      card.appendChild(QM.emptyState("quote", t("memories.empty"), t("overview.newest_empty"),
        el("button.btn.btn-primary.btn-sm", { type: "button", on: { click: function () { QM.openAdd(""); } } }, icon("plus"), el("span", { text: t("memories.add") }))));
      card.lastChild.classList.add("empty-sm");
      return;
    }
    var list = el("div.links");
    mem.newest.forEach(function (m) {
      var q = Array.isArray(m.quotes) && m.quotes[0] ? m.quotes[0] : null;
      list.appendChild(el("button.mem-link", { type: "button", on: { click: function () { QM.openMemory(m.memory_id, m); } } },
        el("span.mem-link-text",
          el("span", { text: String(m.statement || "") }),
          q ? el("span.mem-link-kind.break", { text: "“" + String(q.text || "") + "”" }) : QM.wordsRemoved(m, "span.mem-link-kind")),
        QM.statusChip(m.status), QM.timeEl(m.updated_at_ms || m.created_at_ms)));
    });
    card.appendChild(list);
  }

  function renderProviders(doc) {
    var box = QM.clear(dom.providers);
    var card = el("section.card", el("div.card-head", el("h2.card-title", icon("chip"), el("span", { text: t("overview.providers") }))));
    box.appendChild(card);
    if (!doc) { card.appendChild(QM.skeletonLines(4)); return; }
    var info = doc.console || {};
    ["chat", "embedding"].forEach(function (role) {
      var p = (doc.providers || {})[role] || {};
      var failing = p.consecutive_failures > 0;
      var never = !p.calls;
      var model = info[role === "chat" ? "chat_model" : "embedding_model"] || p.model || "–";
      var host = info[role === "chat" ? "chat_host" : "embedding_host"] || QM.hostOf(p.base_url) || "";
      var chip = failing ? QM.chip(t("provider.failing"), "danger") : never ? QM.chip(t("provider.unused"), "neutral") : QM.chip(t("provider.ok"), "ok");
      var meta = [];
      if (host) { meta.push(host); }
      if (p.calls) { meta.push(tn("provider.calls", p.calls)); }
      if (p.last_success_ms) { meta.push(t("provider.last_ok", { when: QM.relTime(p.last_success_ms) })); }
      card.appendChild(el("div.provider",
        el("div.provider-head", el("span.provider-role", { text: t("provider." + role) }), chip),
        el("div.provider-model", { text: model }),
        el("div.provider-meta", { text: meta.join(" · ") }),
        failing ? el("div.provider-meta", { text: (p.last_failure_part && p.last_failure_part !== role ? t("provider." + p.last_failure_part) + " · " : "") +
          t("provider.last_error", { when: QM.relTime(p.last_failure_ms), why: QM.faultText([p.last_failure_told]), code: p.last_failure || "?" }) }) : null));
    });
  }

  /* The repair command of a user. A user id is any text a client chose, so a copy button is
     offered only for ids a shell reads as one plain word; any other id is shown as a
     placeholder, never pasted into a command line. */
  function repairCommand(userId) {
    if (QM.sample) { return null; }
    var id = typeof userId === "string" ? userId : "";
    if (/^[A-Za-z0-9._@:+-]{1,128}$/.test(id) && id.charAt(0) !== "-") {
      var cmd = "quotemem repair --user-id " + id;
      return el("div.screen-cmd.section-gap", el("span", { text: cmd }), QM.copyButton(cmd));
    }
    return el("div.screen-cmd.section-gap", el("span", { text: "quotemem repair --user-id <"
      + (QM.datasetOf(id) === null ? "" : "dataset:") + t("health.user_id") + ">" }));
  }

  function renderHealth(doc) {
    var box = QM.clear(dom.health);
    var card = el("section.card", el("div.card-head", el("h2.card-title", icon("database"), el("span", { text: t("overview.store") }))));
    box.appendChild(card);
    if (!doc) { card.appendChild(QM.skeletonLines(3)); return; }
    var store = doc.store || {};
    var items = [];
    (Array.isArray(store.quarantined_users) ? store.quarantined_users : []).forEach(function (q) {
      items.push(el("div.health-item", icon("alert"), el("div",
        el("div", { text: t("health.quarantined", { user: QM.userName(q.user_id) || q.scope_id || "?" }) }),
        el("div.small.muted", { text: t("health.quarantined_hint", { code: q.error_code || q.stage || "?" }) }),
        repairCommand(q.user_id))));
    });
    (Array.isArray(store.forget_attention_users) ? store.forget_attention_users : []).forEach(function (f) {
      items.push(el("div.health-item", icon("alert"), el("div",
        el("div", { text: t("health.forget_attention", { user: QM.userName(f.user_id) || f.scope_id || "?" }) }),
        el("div.small.muted", { text: t("health.forget_hint") }),
        repairCommand(f.user_id))));
    });
    (Array.isArray(store.waiting) ? store.waiting : []).forEach(function (w) {
      items.push(el("div.health-item", icon("history"), el("div",
        el("div", { text: tn("health.waiting", w.saves, { when: QM.absTime(w.since_ms) }) }),
        el("div.small.muted", { text: t(w.held ? "health.waiting_held" : w.later_stored ? "health.waiting_passed" : "health.waiting_aside", { why: QM.faultText([w.why]) }) }))));
    });
    var now = QM.serviceState(doc, QM.state.overviewError);
    var trouble = QM.state.overviewError ? now.reasons[0] : QM.storeTrouble(store);
    if (trouble) { items.push(el("div.health-item", icon("alert"), el("div", { text: trouble }))); }
    if (items.length) { items.forEach(function (n) { card.appendChild(n); }); }
    else if (now.kind === "starting") { card.appendChild(el("div.note", icon("info"), el("span", { text: t("memories.starting_line") }))); }
    else { card.appendChild(el("div.health-ok", icon("shield"), el("span", { text: t("health.ok") }))); }
    var facts = el("dl.kv.section-gap");
    function fact(k, v) { if (v !== null && v !== undefined && v !== "") { facts.appendChild(el("dt", { text: t(k) })); facts.appendChild(el("dd", { text: String(v) })); } }
    fact("health.users", typeof store.users === "number" ? QM.number(store.users) : null);
    fact("user.datasets", store.datasets ? QM.number(store.datasets) : null);
    var review = store.review || (doc.console && doc.console.review);
    fact("settings.review", review && t("settings.review.value." + review));
    if (doc.adds && typeof doc.adds.in_flight === "number") { fact("health.adds_running", QM.number(doc.adds.in_flight)); }
    if (facts.childNodes.length) { card.appendChild(facts); }
  }
})();
