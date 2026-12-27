/* QuoteMem console: Activity, the last faults of the service over a live feed of requests
   (never their content). */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t, tn = QM.tn;
  var view = QM.views.activity = {};
  var dom = {};
  var s = { agent: "", showConsole: false, fresh: {}, faults: undefined, faultsAt: 0, allFaults: false };
  var MAX_ROWS = 300;
  var FAULTS_SHOWN = 3, FAULTS_EVERY_MS = 30000;
  var narrow = window.matchMedia ? window.matchMedia("(max-width: 759px)") : null;

  view.mount = function (root) {
    dom.root = root;
    build();
    QM.on("activity", function (fresh) {
      (fresh || []).forEach(function (e) { s.fresh[e.seq] = true; });
      if (!root.hidden && (!s.rendered || (fresh && fresh.length))) { s.rendered = true; renderOptions(); renderRows(); }
      if (!root.hidden && (performance.now() - s.faultsAt >= FAULTS_EVERY_MS
          || (fresh || []).some(failed))) { loadFaults(); }
      setTimeout(function () { s.fresh = {}; }, 1600);
    });
    QM.on("lang", function () { build(); renderRows(); });
    if (narrow && narrow.addEventListener) { narrow.addEventListener("change", function () { if (!root.hidden) { renderRows(); } }); }
  };
  view.show = function () { s.rendered = QM.state.activityLoaded; renderOptions(); renderRows(); loadFaults(); };

  function build() {
    var root = QM.clear(dom.root);
    dom.select = el("select.select", { "aria-label": t("activity.filter"), on: { change: function () { s.agent = dom.select.value; renderRows(); } } });
    dom.toggle = el("input", { type: "checkbox", on: { change: function () { s.showConsole = dom.toggle.checked; renderOptions(); renderRows(); } } });
    dom.toggle.checked = s.showConsole;
    dom.body = el("div");
    dom.faults = el("section.faults", { "aria-labelledby": "faults-name", hidden: true });
    root.appendChild(dom.faults);
    root.appendChild(el("div.toolbar",
      el("label.input-icon", icon("agents"), el("span.sr-only", { text: t("activity.filter") }), dom.select),
      el("label.switch", dom.toggle, el("span", { text: t("activity.show_console") })),
      el("span.spacer"),
      el("span.live", el("span.dot.dot-live"), el("span", { text: t("activity.live") }))));
    dom.select.classList.add("input");
    root.appendChild(dom.body);
    renderFaults();
    renderOptions();
  }

  /* The last faults, from the service's log, which the report file holds too: of requests, of
     work that goes on after an answer, and of earlier starts. The service says what was being
     done and why in words of its own; the page says them in its language. `s.faults` is null
     when the service cannot read its log, and undefined until it has said anything. */
  function failed(e) { return !!e && e.status >= 500; }
  function loadFaults() {
    s.faultsAt = performance.now();
    return QM.api.faults().then(function (data) {
      var rows = data && Array.isArray(data.faults) ? data.faults : null;
      if (JSON.stringify(rows) === JSON.stringify(s.faults)) { return; }
      s.faults = rows;
      renderFaults();
    }, function () { /* what is shown stays, and the next look asks again */ });
  }
  function faultRow(f) {
    return el("li.fault",
      el("div.fault-text",
        el("div.fault-what", el("strong", { text: t("fault.work." + f.work) }),
          el("span", { text: QM.faultText(f.reasons) }),
          f.later ? el("span", { text: t("fault.later." + f.later) }) : null),
        el("div.fault-facts",
          el("span", { text: QM.absTime(f.at_ms) }), f.tool ? el("span", { text: QM.agentName(f.tool) }) : null,
          f.times > 1 ? el("span", { text: "× " + QM.number(f.times) }) : null,
          el("span.fault-id", el("span", { text: t("fault.id") }), el("code", { text: f.id }), QM.copyButton(f.id, "fault.copy_id")))),
      el("button.link-btn.fault-report", { type: "button", on: { click: QM.showReport } }, el("span", { text: t("fault.report") })));
  }
  function renderFaults() {
    var box = QM.clear(dom.faults);
    box.hidden = s.faults === undefined;
    if (box.hidden) { return; }
    var all = s.faults ? s.faults.length : 0;
    box.appendChild(el("h2.faults-name", { id: "faults-name", text: t("fault.title") }));
    if (!all) { box.appendChild(el("p.faults-none", { text: t(s.faults ? "fault.none" : "fault.unreadable") })); return; }
    box.appendChild(el("ul.card.fault-list", (s.allFaults ? s.faults : s.faults.slice(0, FAULTS_SHOWN)).map(faultRow)));
    if (all <= FAULTS_SHOWN) { return; }
    box.appendChild(el("button.link-btn.fault-more", { type: "button", "aria-expanded": String(s.allFaults), on: { click: function () {
      s.allFaults = !s.allFaults;
      renderFaults();
      dom.faults.lastChild.focus();
    } } }, el("span", { text: s.allFaults ? t("fault.fewer") : t("fault.all", { n: all }) })));
  }

  function renderOptions() {
    var ids = {};
    QM.state.events.forEach(function (e) { if (e && typeof e.client === "string") { ids[e.client] = true; } });
    if (!s.showConsole) { delete ids.console; }
    var current = s.agent;
    QM.clear(dom.select);
    dom.select.appendChild(el("option", { value: "", text: t("activity.all_agents") }));
    Object.keys(ids).sort().forEach(function (id) { dom.select.appendChild(el("option", { value: id, text: QM.agentName(id) })); });
    if (current && !ids[current]) { s.agent = current = ""; }
    dom.select.value = current;
  }

  function visible() {
    var rows = [];
    for (var i = QM.state.events.length - 1; i >= 0 && rows.length < MAX_ROWS; i--) {
      var e = QM.state.events[i];
      if (!e) { continue; }
      if (!s.showConsole && e.client === "console") { continue; }
      if (s.agent && e.client !== s.agent) { continue; }
      rows.push(e);
    }
    /* Events are numbered as they end; the table shows when each started, newest first. */
    rows.sort(function (a, b) { return ((b.at_ms || 0) - (a.at_ms || 0)) || (b.seq - a.seq); });
    return rows;
  }

  function statusNode(e) {
    var code = typeof e.status === "number" ? e.status : null;
    var tone = code === null ? "" : code >= 500 ? ".err" : code >= 400 ? ".warn" : ".ok";
    var outcome = e.outcome && QM.i18n.has("outcome." + e.outcome) ? t("outcome." + e.outcome) : null;
    return el("span.row", el("span.status-code" + tone, { text: code === null ? "…" : String(code) }),
      outcome ? QM.chip(outcome, e.outcome === "partial" ? "warn" : "ok") : null);
  }

  /* Why part of an Add made no memory, in plain words; the event carries the reason codes with
     their counts, never what was said. Nothing when it carries none. */
  function whyNode(e, spec) {
    var reasons = e.reasons && typeof e.reasons === "object" ? Object.keys(e.reasons) : [];
    if (e.kind !== "add" || !reasons.length) { return null; }
    return el(spec, { text: t("activity.not_kept", { reasons: reasons.map(function (code) {
      return QM.reasonText(code) + (e.reasons[code] > 1 ? " × " + QM.number(e.reasons[code]) : "");
    }).join(" · ") }) });
  }

  function kindText(kind) { return QM.i18n.has("kind." + kind) ? t("kind." + kind) : String(kind || "other"); }
  function ms(v) { return typeof v === "number" ? (v < 1000 ? Math.round(v) + " ms" : (v / 1000).toFixed(1) + " s") : "–"; }

  function renderRows() {
    var box = QM.clear(dom.body);
    if (!QM.state.activityLoaded) {
      box.appendChild(el("div.table-wrap", el("div.card", QM.skeletonLines(6))));
      return;
    }
    var rows = visible();
    if (!rows.length) {
      box.appendChild(el("div.card", QM.emptyState("activity", t("activity.empty"), t("activity.empty_line"))));
      return;
    }
    if (narrow && narrow.matches) {
      var cards = el("div.act-cards");
      rows.forEach(function (e) {
        cards.appendChild(el("div.act-card", QM.avatar(e.client, true),
          el("div.act-main", { text: QM.agentName(e.client) + " · " + kindText(e.kind) }),
          statusNode(e),
          el("div.act-sub", QM.timeEl(e.at_ms), el("span", { text: (e.user_id ? " · " + QM.userName(e.user_id) : "") + " · " + ms(e.duration_ms) })), whyNode(e, "div.act-sub")));
      });
      box.appendChild(cards);
      return;
    }
    var tbody = el("tbody");
    rows.forEach(function (e) {
      var tr = el("tr" + (s.fresh[e.seq] ? ".fresh" : ""),
        el("td", el("span", { title: QM.absTime(e.at_ms), text: QM.clock(e.at_ms) }), el("span.muted.tiny", { text: " · " }), QM.timeEl(e.at_ms)),
        el("td", el("span.cell-agent", QM.avatar(e.client, true), el("span", { text: QM.agentName(e.client) }))),
        el("td", { text: kindText(e.kind) }),
        el("td.break", { text: QM.userName(e.user_id) || "–" }),
        el("td", statusNode(e), whyNode(e, "div.act-why")),
        el("td.num", { text: ms(e.duration_ms) }));
      tbody.appendChild(tr);
    });
    box.appendChild(el("div.table-wrap", el("table.data",
      el("thead", el("tr",
        el("th", { scope: "col", text: t("activity.time") }), el("th", { scope: "col", text: t("activity.agent") }),
        el("th", { scope: "col", text: t("activity.action") }), el("th", { scope: "col", text: t("activity.user") }),
        el("th", { scope: "col", text: t("activity.result") }), el("th.num", { scope: "col", text: t("activity.duration") }))),
      tbody)));
    if (rows.length >= MAX_ROWS) { box.appendChild(el("p.tiny.muted.section-gap", { text: t("activity.capped", { n: MAX_ROWS }) })); }
  }
})();
