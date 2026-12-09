/* QuoteMem console: Import past history, a card of the Overview (the dashboard) and of Settings.
   One row for each tool whose conversations are on this computer, each with its own range: the
   last month (the default), the last 3 months, dates, everything, and for a tool imported before
   only what is new since then. A preview shows the sessions, turns, model calls and cost that
   an import would take; nothing is sent until its import is confirmed. Then the row shows the
   progress, pause, resume and cancel, and the end report. The service runs the import in the
   background, so leaving the page does not stop it. QM.importCard(slot) gives the card of one
   page; every card shows the same state. */
(function () {
  "use strict";
  var QM = window.QM;
  var el = QM.el, t = QM.t;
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

  function previewLines(doc) {
    var span = doc.range || {};
    var est = doc.estimate || {};
    var basis = est.basis || {};
    var lines = [
      t("import.preview.range", { from: span.since_ms ? QM.absTime(span.since_ms, false) : t("import.preview.beginning"),
        to: QM.absTime(span.until_ms, false) }),
      t("import.preview.counts", { sessions: QM.number(doc.sessions || 0), turns: QM.number(doc.turns || 0),
        adds: QM.number(doc.adds || 0) }),
    ];
    var skipped = counts(doc.skipped);
    if (skipped) { lines.push(t("import.preview.skipped", { list: skipped })); }
    if (doc.redaction) { lines.push(t("import.preview.redaction", { n: QM.number(doc.redacted_messages || 0) })); }
    if (doc.adds) {
      var cost = typeof est.cost_usd === "number" ? t("import.preview.cost", { cost: QM.money(est.cost_usd) })
        : t("import.preview.no_price");
      lines.push(t("import.preview.estimate", { chat: QM.number(est.chat_calls || 0), embed: QM.number(est.embedding_calls || 0),
        model: basis.chat_model || "–", input: QM.number(est.input_tokens || 0), output: QM.number(est.output_tokens || 0),
        time: QM.duration((est.seconds || 0) * 1000) }) + " " + cost);
      lines.push(t("import.preview.basis", { calls: basis.chat_calls_per_add || 3, turns: basis.turns_per_add || 3 }));
    }
    (doc.projects || []).slice(0, 8).forEach(function (row) {
      lines.push(t("import.preview.project", { project: row.project || "–", sessions: QM.number(row.sessions), turns: QM.number(row.turns) }));
    });
    return lines;
  }

  function jobLines(job) {
    var totals = job.totals || {};
    var calls = totals.calls || {};
    var lines = [t("import.job.progress", { done: QM.number(totals.adds_done || 0), adds: QM.number(totals.adds || 0),
      stored: QM.number(totals.turns_stored || 0), turns: QM.number(totals.turns || 0), memories: QM.number(totals.memories || 0) })];
    var skipped = counts(totals.skipped);
    if (skipped) { lines.push(t("import.preview.skipped", { list: skipped })); }
    if (totals.failed_adds) { lines.push(t("import.job.failed_adds", { n: QM.number(totals.failed_adds) })); }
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

  function control(host, job, action) {
    return act(host, function () { return QM.api.importControl(job.job_id, action); });
  }

  function button(label, onClick, primary, disabled) {
    return el(primary ? "button.btn.btn-primary.btn-sm" : "button.btn.btn-sm", { type: "button", disabled: disabled,
      on: { click: onClick } }, el("span", { text: label }));
  }

  function rangePicker(source) {
    var host = source.host;
    var current = rangeOf(source);
    var options = lastImport(source) ? ["new"].concat(RANGES) : RANGES;
    var select = el("select.select", { "aria-label": t("import.range") });
    options.forEach(function (range) { select.appendChild(el("option", { value: range, text: t("import.range." + range) })); });
    select.value = current;
    select.addEventListener("change", function () { state.ranges[host] = select.value; delete state.previews[host]; draw(); });
    var parts = [el("label.field", el("span.field-label", { text: t("import.range") }), select)];
    if (current === "dates") {
      var dates = state.dates[host] = state.dates[host] || {};
      ["since", "until"].forEach(function (name) {
        var input = el("input.input", { type: "date", value: dates[name] || "", "aria-label": t("import.date_" + name) });
        input.addEventListener("change", function () { dates[name] = input.value; });
        parts.push(el("label.field", el("span.field-label", { text: t("import.date_" + name) }), input));
      });
    }
    return el("div.role-fields", parts);
  }

  function row(source) {
    var host = source.host;
    var busy = Boolean(state.busy[host]);
    var children = [el("legend", { text: NAMES[host] })];
    var mark = lastImport(source);
    if (mark) {
      children.push(el("p.small", { text: t("import.last", { date: QM.absTime(mark.until_ms, false),
        turns: QM.number(mark.turns), memories: QM.number(mark.memories) }) }));
    }
    var job = jobOf(source, ["running", "paused"]);
    if (job) {
      var wait = job.wait ? " · " + (QM.i18n.has("import.wait." + job.wait) ? t("import.wait." + job.wait) : t("import.wait.other")) : "";
      children.push(el("p.small", { text: t("import.job.state." + job.state) + wait }));
      jobLines(job).forEach(function (line) { children.push(el("p.small.muted", { text: line })); });
      children.push(el("div.form-actions",
        job.state === "running" ? button(t("import.pause"), function () { control(host, job, "pause"); }, false, busy)
          : button(t("import.resume"), function () { control(host, job, "resume"); }, true, busy),
        button(t("import.cancel"), function () { control(host, job, "cancel"); }, false, busy)));
      return el("fieldset.role-form", { "data-host": host }, children);
    }
    var ended = jobOf(source, ["done", "cancelled", "failed"]);
    if (ended) {
      children.push(el("p.small", { text: t("import.job.state." + ended.state) }));
      jobLines(ended).forEach(function (line) { children.push(el("p.small.muted", { text: line })); });
    }
    children.push(rangePicker(source));
    var doc = state.previews[host];
    if (doc) {
      previewLines(doc).forEach(function (line) { children.push(el("p.small", { text: line })); });
      children.push(el("p.tiny.muted", { text: t("import.preview.nothing_sent") }));
      children.push(el("div.form-actions",
        doc.turns ? button(t("import.confirm", { n: QM.number(doc.turns) }), function () { start(host); }, true, busy)
          : el("span.small.muted", { text: t("import.nothing") }),
        button(t("import.back"), function () { delete state.previews[host]; draw(); }, false, busy)));
    } else {
      children.push(el("div.form-actions", button(t(mark ? "import.preview_new" : "import.preview"),
        function () { preview(source); }, true, busy)));
    }
    return el("fieldset.role-form", { "data-host": host }, children);
  }

  function drawInto(body) {
    QM.clear(body);
    if (state.error) { body.appendChild(el("p.small.muted", { text: t("import.unavailable") })); return; }
    if (!state.status) { body.appendChild(QM.skeletonLines(3)); return; }
    var found = sources().filter(function (source) { return source.found; });
    if (!found.length) { body.appendChild(el("p.small.muted", { text: t("import.none_found") })); return; }
    body.appendChild(el("p.small.muted", { text: t("import.intro") }));
    found.forEach(function (source) { body.appendChild(row(source)); });
  }

  function draw() {
    Object.keys(slots).forEach(function (name) {
      var slot = slots[name];
      slot.title.textContent = t("import.title");
      drawInto(slot.body);
    });
  }

  var hooked = false;

  /* The card of one page (`slot`): the same node each time, refreshed from the service. */
  QM.importCard = function (slot) {
    var name = slot || "settings";
    if (!slots[name]) {
      var title = el("span", { text: t("import.title") });
      var body = el("div.import-body");
      slots[name] = { title: title, body: body,
        node: el("section.card", el("div.card-head", el("h2.card-title", QM.icon("database"), title)), body) };
    }
    if (!hooked) {
      hooked = true;
      QM.on("lang", draw);
      QM.on("user", function () { state.previews = {}; state.ranges = {}; draw(); });
    }
    draw();
    load();
    return slots[name].node;
  };
})();
