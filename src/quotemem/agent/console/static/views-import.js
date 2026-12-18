/* QuoteMem console: Import past history, a card of the Overview (the dashboard) and of Settings.
   One row for each tool whose conversations are on this computer, each with its own range: the
   last month (the default), the last 3 months, dates, everything, and for a tool imported before
   only what is new since then. A preview shows the sessions, turns, model calls and cost that
   an import would take; nothing is sent until its import is confirmed. Then the row shows the
   progress, pause, resume and cancel, and the end report. The service runs the import in the
   background, so leaving the page does not stop it. QM.importCard(slot) gives the card of one
   page and QM.importRows(slot) its rows alone; all show the same state. */
(function () {
  "use strict";
  var QM = window.QM;
  var el = QM.el, t = QM.t, tn = QM.tn;
  var HOSTS = ["claude-code", "codex", "cursor"];
  var NAMES = { "claude-code": "Claude Code", codex: "Codex", cursor: "Cursor" };
  var RANGES = ["30d", "90d", "dates", "all"];
  var state = { status: null, previews: {}, ranges: {}, dates: {}, busy: {}, error: null };
  var slots = {};
  var timer = null;

  function user() { return QM.state.user || QM.state.defaultUser || null; }

  function load() {
    return QM.api.imports().then(function (doc) {
      state.status = doc;
      state.error = null;
      draw();
      schedule();
    }, function (error) { state.error = error; draw(); });
  }

  function running() {
    return ((state.status && state.status.sources) || []).some(function (source) {
      return (source.jobs || []).some(function (job) { return job.state === "running"; });
    });
  }

  function schedule() {
    if (timer !== null) { window.clearTimeout(timer); timer = null; }
    if (running()) { timer = window.setTimeout(load, 2000); }
  }

  function sources() {
    var listed = (state.status && state.status.sources) || [];
    return HOSTS.map(function (host) {
      return listed.filter(function (s) { return s.host === host; })[0] || { host: host, found: false, imports: [], jobs: [] };
    });
  }

  function lastImport(source) {
    return (source.imports || []).filter(function (mark) { return mark.user_id === user(); })[0] || null;
  }

  function jobOf(source, states) {
    return (source.jobs || []).filter(function (job) {
      return job.user_id === user() && states.indexOf(job.state) >= 0;
    })[0] || null;
  }

  function rangeOf(source) {
    return state.ranges[source.host] || (lastImport(source) ? "new" : "30d");
  }

  function counts(map) {
    var keys = Object.keys(map || {});
    if (!keys.length) { return null; }
    return keys.map(function (key) {
      return QM.i18n.has("import.reason." + key) ? t("import.reason." + key, { n: QM.number(map[key]) })
        : t("import.reason.other", { n: QM.number(map[key]), reason: key });
    }).join(" · ");
  }

  // The service excludes until_ms. Show the last day included in the import.
  function lastDay(until) { return QM.absTime(until - 1, false); }

  function previewLines(doc) {
    var span = doc.range || {};
    var est = doc.estimate || {};
    var basis = est.basis || {};
    var lines = [
      t("import.preview.range", { from: span.since_ms == null ? t("import.preview.beginning") : QM.absTime(span.since_ms, false),
        to: lastDay(span.until_ms) }),
      t("import.preview.counts", { sessions: tn("import.sessions", doc.sessions || 0), turns: tn("import.turns", doc.turns || 0),
        adds: tn("import.adds", doc.adds || 0) }),
    ];
    var skipped = counts(doc.skipped);
    if (skipped) { lines.push(t("import.preview.skipped", { list: skipped })); }
    if (doc.redaction) { lines.push(t("import.preview.redaction", { n: tn("source.messages", doc.redacted_messages || 0) })); }
    if (doc.adds) {
      var cost = typeof est.cost_usd === "number" ? t("import.preview.cost", { cost: QM.money(est.cost_usd) })
        : t("import.preview.no_price");
      lines.push(t("import.preview.estimate", { chat: QM.number(est.chat_calls || 0), embed: QM.number(est.embedding_calls || 0),
        model: basis.chat_model || "–", input: QM.number(est.input_tokens || 0), output: QM.number(est.output_tokens || 0),
        time: QM.duration((est.seconds || 0) * 1000) }) + " " + cost);
      lines.push(t("import.preview.basis", { calls: basis.chat_calls_per_add || 3, turns: basis.turns_per_add || 3 }));
    }
    (doc.projects || []).slice(0, 8).forEach(function (row) {
      lines.push(t("import.preview.project", { project: row.project || "–", sessions: tn("import.sessions", row.sessions), turns: tn("import.turns", row.turns) }));
    });
    return lines;
  }

  function jobLines(job) {
    var totals = job.totals || {};
    var calls = totals.calls || {};
    var held = Number.isSafeInteger(totals.held) && totals.held > 0;
    var lines = [t(held ? "import.job.withHeld" : "import.job.progress", {
      done: QM.number(totals.adds_done || 0), adds: tn("import.adds", totals.adds || 0),
      stored: QM.number(totals.turns_stored || 0), turns: tn("import.turns", totals.turns || 0), memories: tn("memories.n", totals.memories || 0) })];
    var skipped = counts(totals.skipped);
    if (skipped) { lines.push(t("import.preview.skipped", { list: skipped })); }
    if (held) { lines.push(QM.tn("held.import", totals.held)); }
    if (totals.failed_adds) { lines.push(t("import.job.failed_adds", { n: tn("import.adds", totals.failed_adds) })); }
    lines.push(t("import.job.calls", { chat: QM.number(calls.chat || 0), embed: QM.number(calls.embedding || 0) }));
    return lines;
  }

  function act(host, work) {
    state.busy[host] = true;
    draw();
    return work().then(function () { state.busy[host] = false; return load(); }, function (error) {
      state.busy[host] = false;
      QM.errorToast(error, "import.failed");
      draw();
    });
  }

  function preview(source) {
    var host = source.host;
    var range = rangeOf(source);
    var body = { host: host };
    if (user()) { body.user_id = user(); }
    if (range === "dates") {
      var dates = state.dates[host] || {};
      if (!dates.since) { QM.toast("error", t("import.dates_needed")); return null; }
      body.since = dates.since;
      if (dates.until) { body.until = dates.until; }
    } else {
      body.range = range;
    }
    return act(host, function () {
      return QM.api.importPreview(body).then(function (doc) { state.previews[host] = doc; });
    });
  }

  function start(host) {
    var doc = state.previews[host];
    if (!doc) { return null; }
    return act(host, function () {
      return QM.api.importStart(doc.preview_id).then(function () { delete state.previews[host]; });
    });
  }

  function controlJob(host, job, action) {
    return act(host, function () { return QM.api.importControl(job.job_id, action); });
  }

  function button(label, onClick, primary, disabled) {
    return el(primary ? "button.btn.btn-primary.btn-sm" : "button.btn.btn-secondary.btn-sm", { type: "button", disabled: disabled,
      on: { click: onClick } }, el("span", { text: label }));
  }

  function rangePicker(source) {
    var host = source.host;
    var options = lastImport(source) ? ["new"].concat(RANGES) : RANGES;
    var select = el("select.select", { "aria-label": t("import.range"), disabled: !!state.busy[host] });
    options.forEach(function (range) { select.appendChild(el("option", { value: range, text: t("import.range." + range) })); });
    select.value = rangeOf(source);
    select.addEventListener("change", function () { state.ranges[host] = select.value; delete state.previews[host]; draw(); });
    return select;
  }

  function datePickers(source) {
    if (rangeOf(source) !== "dates") { return null; }
    var dates = state.dates[source.host] = state.dates[source.host] || {};
    return el("div.role-fields", ["since", "until"].map(function (name) {
      var input = el("input.input", { type: "date", value: dates[name] || "", disabled: !!state.busy[source.host], "aria-label": t("import.date_" + name) });
      input.addEventListener("change", function () { dates[name] = input.value; });
      return el("label.field", el("span.field-label", { text: t("import.date_" + name) }), input);
    }));
  }

  /* One tool: its name and what was imported last, the range and the button at the right; what a
     preview found, a running import or its end report stands under them. */
  function row(source) {
    var host = source.host;
    var busy = Boolean(state.busy[host]);
    var mark = lastImport(source);
    var doc = state.previews[host];
    var job = jobOf(source, ["running", "paused"]);
    var about = mark ? t("import.last", { date: lastDay(mark.until_ms), turns: tn("import.turns", mark.turns), memories: tn("memories.n", mark.memories) }) : null;
    var lines = [], under = [], control;
    if (job) {
      var wait = job.wait ? " · " + (QM.i18n.has("import.wait." + job.wait) ? t("import.wait." + job.wait) : t("import.wait.other")) : "";
      lines = [t("import.job.state." + job.state) + wait].concat(jobLines(job));
      control = [job.state === "running" ? button(t("import.pause"), function () { controlJob(host, job, "pause"); }, false, busy)
        : button(t("import.resume"), function () { controlJob(host, job, "resume"); }, true, busy),
        button(t("import.cancel"), function () { controlJob(host, job, "cancel"); }, false, busy)];
    } else {
      var ended = jobOf(source, ["done", "cancelled", "failed"]);
      if (ended) {
        lines = [t("import.job.state." + ended.state)].concat(jobLines(ended));
        if (!doc && ended.totals && Number.isSafeInteger(ended.totals.held) && ended.totals.held > 0) {
          under.push(el("button.link-btn.small.import-held", { type: "button", text: t("held.open"),
            on: { click: function () { QM.held.open(ended.user_id); } } }));
        }
      }
      control = [rangePicker(source), doc ? null : button(t(rangeOf(source) === "new" ? "import.preview_new" : "import.preview"), function () { preview(source); }, false, busy)];
      if (!doc) { under.push(datePickers(source)); }
    }
    if (doc && !job) {
      lines = previewLines(doc);
      under.push(el("p.tiny.muted", { text: t("import.preview.nothing_sent") }));
      under.push(el("div.form-actions", button(t("import.back"), function () { delete state.previews[host]; draw(); }, false, busy),
        doc.turns ? button(t("import.confirm", { n: tn("import.turns", doc.turns) }), function () { start(host); }, true, busy)
          : el("span.small.muted", { text: t("import.nothing") })));
    }
    lines.forEach(function (line, i) { under.splice(i, 0, el(i ? "p.small.muted" : "p.small", { text: line })); });
    under = under.filter(Boolean);
    return el("div.import-row", { "data-host": host, role: "group", "aria-label": NAMES[host] },
      el("div.setting-row", el("div.setting-text", el("div.setting-name", { text: NAMES[host] }), about ? el("div.setting-desc", { text: about }) : null),
        el("div.set-controls", control)),
      under.length ? el("div.set-form", under) : null);
  }

  function drawInto(body) {
    QM.clear(body);
    if (state.error) { body.appendChild(el("p.set-pad.small.muted", { text: t("import.unavailable") })); return; }
    if (!state.status) { body.appendChild(el("div.set-pad", QM.skeletonLines(3))); return; }
    var found = sources().filter(function (source) { return source.found; });
    if (!found.length) { body.appendChild(el("p.set-pad.small.muted", { text: t("import.none_found") })); return; }
    found.forEach(function (source) { body.appendChild(row(source)); });
  }

  function draw() {
    Object.keys(slots).forEach(function (name) {
      var slot = slots[name];
      if (slot.title) { slot.title.textContent = t("import.title"); slot.line.textContent = t("import.intro"); }
      drawInto(slot.body);
    });
  }

  var hooked = false;
  function refresh() {
    if (!hooked) {
      hooked = true;
      QM.on("lang", draw);
      QM.on("user", function () { state.previews = {}; state.ranges = {}; draw(); });
    }
    draw();
    load();
  }

  /* The card of one page (`slot`): the same node each time, refreshed from the service. */
  QM.importCard = function (slot) {
    if (!slots[slot]) {
      var title = el("span", { text: t("import.title") });
      var line = el("p.small.muted", { text: t("import.intro") });
      var body = el("div.import-body");
      slots[slot] = { title: title, line: line, body: body,
        node: el("section.card", el("div.card-head", el("h2.card-title", QM.icon("download"), title)), line, body) };
    }
    refresh();
    return slots[slot].node;
  };
  /* The rows alone, for a page that gives them their own heading (Settings). */
  QM.importRows = function (slot) {
    if (!slots[slot]) { slots[slot] = { body: el("div.import-body") }; }
    refresh();
    return slots[slot].body;
  };
})();
