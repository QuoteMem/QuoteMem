/* QuoteMem console: Agents. */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t, tn = QM.tn;
  var view = QM.views.agents = {};
  var dom = {};
  var ORDER = { active: 0, connected: 1, idle: 2 };
  var KINDS = ["add", "search", "forget", "read", "error"];

  view.mount = function (root) {
    dom.root = root;
    ["overview", "users", "lang"].forEach(function (name) {
      QM.on(name, function () { if (!root.hidden) { render(); } });
    });
  };
  var lastSig = null;
  view.show = function () { lastSig = null; render(); };

  function lastAction(route) {
    var map = { "/memory/add": "add", "/memory/search": "search", "/memory/history": "history",
      "/memory/provenance": "provenance", "/memory/list": "list", "/memory/graph": "graph",
      "/memory/sessions": "source", "/memory/messages": "source",
      "/memory/forget/prepare": "forget", "/memory/forget/confirm": "forget",
      "/memory/add-results": "read", "/agent/status": "status",
      "/agent/admin/delete-user": "admin", "/agent/admin/repair": "admin", "/health": "status" };
    var kind = map[route] || "other";
    return t("kind." + kind);
  }

  function usersOf(c) {
    return (Array.isArray(c.users) ? c.users : []).filter(function (u) { return typeof u === "string"; }).map(QM.userName);
  }

  function card(c) {
    var stateKey = c.state === "active" ? "agents.using" : c.state === "connected" ? "agents.connected" : "agents.idle";
    var stateNode = el("span.agent-state.s-" + (c.state || "idle"),
      el("span.dot" + (c.state === "active" ? ".dot-live" : c.state === "connected" ? ".dot-ink" : "")),
      el("span", { text: c.state === "idle" ? t(stateKey, { when: QM.relTime(c.last_seen_ms) }) : t(stateKey) }));
    var counts = el("div.counts", { role: "table", "aria-label": t("agents.counts") });
    KINDS.forEach(function (k) {
      var today = c.today && typeof c.today[k] === "number" ? c.today[k] : 0;
      var total = c.counts && typeof c.counts[k] === "number" ? c.counts[k] : 0;
      counts.appendChild(el("div.count-cell" + (k === "error" && today ? ".err" : ""), { role: "cell" },
        el("div.count-name", { text: t("count." + k) }),
        el("div.count-num", { text: QM.number(today), title: t("agents.today") }),
        el("div.count-total", { text: t("agents.total", { n: QM.number(total) }) })));
    });
    var users = usersOf(c);
    var facts = el("div.agent-facts",
      el("span", icon("history"), el("span", { text: tn("agents.sessions", c.sessions_recent || 0) })),
      users.length ? el("span", { title: users.join(", ") }, icon("user"), el("span", { text: users.slice(0, 3).join(", ") + (users.length > 3 ? " +" + (users.length - 3) : "") })) : null,
      c.in_flight ? el("span", el("span.spinner"), el("span", { text: tn("agents.in_flight", c.in_flight) })) : null);
    var statusTone = typeof c.last_status === "number" ? (c.last_status >= 500 ? "err" : c.last_status >= 400 ? "warn" : "ok") : "";
    return el("article.card.agent" + (c.state === "active" ? ".is-active" : ""),
      el("div.agent-head", QM.avatar(c.id),
        el("div.agent-titles",
          el("div.agent-name", { text: QM.agentName(c.id) }),
          el("div.agent-id", { text: (c.version ? "v" + c.version + " · " : "") + c.id })),
        stateNode),
      c.id === "unknown" ? el("p.muted.small", { text: t("agents.unnamed") }) : null,
      facts,
      counts,
      el("div.agent-last",
        c.last_route ? [el("span", { text: t("agents.last") }), el("strong", { text: lastAction(c.last_route) }),
          typeof c.last_status === "number" ? el("span.status-code." + statusTone, { text: String(c.last_status) }) : null]
          : el("span", { text: t("agents.no_requests") }),
        el("span.spacer"), QM.timeEl(c.last_seen_ms)));
  }

  function render() {
    var data = QM.state.clients;
    var clients = ((data && Array.isArray(data.clients)) ? data.clients : []).filter(function (c) { return c && typeof c.id === "string"; });
    var sig = QM.i18n.lang + JSON.stringify([clients, clients.map(usersOf)]);
    if (data && sig === lastSig) { return; }
    lastSig = data ? sig : null;
    var root = QM.clear(dom.root);
    if (!data) {
      var g = el("div.agents");
      for (var i = 0; i < 3; i++) { g.appendChild(el("div.skeleton.sk-card", { "aria-hidden": "true" })); }
      root.appendChild(g);
      return;
    }
    clients.sort(function (a, b) {
      var oa = a.own ? 3 : ORDER[a.state] === undefined ? 2 : ORDER[a.state];
      var ob = b.own ? 3 : ORDER[b.state] === undefined ? 2 : ORDER[b.state];
      return oa - ob || (b.last_seen_ms || 0) - (a.last_seen_ms || 0);
    });
    var outside = clients.filter(function (c) { return !c.own; });
    if (!outside.length) {
      root.appendChild(el("div.card", QM.emptyState("agents", t("agents.empty"), t("agents.empty_line"))));
    } else {
      var active = outside.filter(function (c) { return c.state === "active"; }).length;
      var connected = outside.filter(function (c) { return c.state === "connected"; }).length;
      root.appendChild(el("p.muted.small", { text: tn("agents.summary", outside.length, { active: active, connected: connected }) }));
      var grid = el("div.agents.section-gap");
      clients.forEach(function (c) { grid.appendChild(card(c)); });
      root.appendChild(grid);
    }
    var seen = {};
    clients.forEach(function (c) { seen[String(c.tool || c.id).split(":")[0]] = true; });
    var missing = Object.keys(QM.TOOLS).filter(function (id) { return !seen[id]; });
    var list = el("div.connect-list");
    function connect(id, name, line) {
      list.appendChild(el("div.connect-item", QM.avatar(id, true), el("span.connect-name", { text: name }),
        el("code.cmd", { text: line, title: line }), QM.copyButton(line)));
    }
    missing.forEach(function (id) { connect(id, QM.TOOLS[id][0], "quotemem install " + QM.TOOLS[id][3]); });
    // No tool has to be known: one without a plugin names itself.
    connect("my-tool", t("agents.connect_own"), "x-quotemem-client: my-tool");
    root.appendChild(el("section.card.connect",
      el("div.card-head", el("h2.card-title", icon("link"), el("span", { text: t("agents.connect") }))),
      el("p.card-sub", { text: t("agents.connect_line") }),
      el("div.section-gap", list)));
  }
})();
