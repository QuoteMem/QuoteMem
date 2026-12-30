/* QuoteMem console: Import chats, a card of the Overview (the dashboard) and of Settings, and a
   dialog that the Memories page opens. All show one state: QM.importCard(slot) gives the card of
   a page, QM.importRows(slot) its rows alone, and QM.openImport() the dialog.

   The first row takes chat files of any program. The page hands them to the service on this
   computer in parts and keeps nothing of them. The service says what it understood, and names
   each question that is open with what answers it, so that this page and the command ask the
   same. Every speaker needs an answer before the import button opens. What a file says is masked
   by the service and shown as text.

   Then comes one row for each tool whose conversations are on this computer, each with its own
   range: the last month (the default), the last 3 months, dates, everything, and for a tool
   imported before only what is new since then.

   A preview shows what an import would take and cost; nothing goes to a model until its import
   is confirmed. Then the row shows the progress, pause, resume and cancel, and the end report.
   The service runs the import in the background, so leaving the page does not stop it. */
(function () {
  "use strict";
  var QM = window.QM;
  if (QM.sample) { return; }
  var el = QM.el, t = QM.t, tn = QM.tn;
  var HOSTS = ["claude-code", "codex", "cursor"];
  var NAMES = { "claude-code": "Claude Code", codex: "Codex", cursor: "Cursor" };
  var FILE = "chat-file";
  var RANGES = ["30d", "90d", "dates", "all"];
  var PART_BYTES = 4 * 1024 * 1024;  // chat_folder.PART_BYTES
  var PAGE = 20;
  var WHO = ["me", "ai", "person", "leave_out"];
  var state = { status: null, previews: {}, ranges: {}, dates: {}, replies: {}, busy: {}, error: null };
  var slots = {};
  var timer = null;
  var reading = null, lastRead = 0;
  var IDLE_MS = 30000;

  // Whom an import is for: these are the conversations of the person the service runs for,
  // whoever's page is open. A service that names nobody asks for the page's user. A dataset is
  // nobody: a file goes into one only when its row says so.
  function user() {
    var id = QM.state.defaultUser || QM.state.user || null;
    return id === null || QM.datasetOf(id) !== null ? null : id;
  }

  function load() {
    var request = reading = QM.api.imports();
    return request.then(function (doc) {
      if (reading !== request) { return; }
      reading = null;
      lastRead = performance.now();
      var changed = state.status && importsChanged(state.status, doc);
      state.status = doc;
      state.error = null;
      if (changed) {
        // An import ended: its dataset may be new, and the memories shown may have grown.
        QM.loadUsers(true).then(null, function () { return null; });
        QM.emit("memories-changed");
      }
      var place = file.error && file.error.place;
      if (place && !fileJobs().some(function (job) { return underWay(job) && job.user_id === place; })) { file.error = null; }
      draw();
      schedule();
    }, function (error) {
      if (reading !== request) { return; }
      reading = null;
      lastRead = performance.now();
      // A service that restarts comes back to its imports.
      if (state.status && error && error.status !== 404) { schedule(); return; }
      state.error = error;
      draw();
    });
  }

  function jobs(doc) {
    return (doc.sources || []).flatMap(function (source) { return source.jobs || []; });
  }
  function running(job) { return job.state === "running" || job.settling; }
  function underWay(job) { return job.state === "running" || job.state === "paused"; }

  /* An import can start and finish between looks. A preview changes no memories. */
  function importsChanged(before, after) {
    var old = new Map(jobs(before).map(function (job) { return [job.job_id, job]; }));
    var changed = jobs(after).some(function (job) {
      var previous = old.get(job.job_id);
      old.delete(job.job_id);
      return !running(job) && job.started_ms &&
        (!previous || running(previous) || previous.state !== job.state);
    });
    return changed || Array.from(old.values()).some(running);
  }

  function schedule() {
    if (timer !== null) { window.clearTimeout(timer); timer = null; }
    if (jobs(state.status).some(running)) { timer = window.setTimeout(load, 2000); }
  }

  /* The shell's refresh also finds jobs started outside a visible panel. */
  function checkImports() {
    if (document.hidden || reading || timer !== null || performance.now() - lastRead < IDLE_MS) {
      return;
    }
    if (Object.values(slots).some(function (slot) {
      return document.contains(slot.body) && !slot.body.closest("[hidden]");
    })) { load(); }
  }

  function sourceOf(host) {
    var listed = (state.status && state.status.sources) || [];
    return listed.filter(function (s) { return s.host === host; })[0] || { host: host, found: false, imports: [], jobs: [] };
  }

  /* Drawing. A part is [key, what it shows, make, fill]: one that shows the same as before stays
     as it is, so that what a person has open, chosen or half typed is not taken from him. `fill`
     draws the parts inside a part. A control has a name (`data-k`) by which it is found again. */
  function keep(home, parts) {
    var had = home.importParts || {}, now = home.importParts = {};
    var active = document.activeElement, lost = null;
    parts = parts.filter(Boolean).map(function (part) {
      var shows = JSON.stringify([QM.i18n.lang, part[1]]);
      var old = had[part[0]];
      var one = now[part[0]] = old && old.shows === shows ? old : { shows: shows, node: part[2]() };
      if (part[3]) { part[3](one.node); }
      return one.node;
    });
    Object.keys(had).forEach(function (key) {
      var old = had[key];
      if (now[key] === old) { return; }
      if (active && old.node.contains(active)) {
        lost = { part: key, control: active === old.node ? old.control : active.getAttribute("data-k") };
      }
      if (old.node.parentNode === home) { home.removeChild(old.node); }
    });
    var at = home.firstChild;
    parts.forEach(function (node) {
      if (node === at) { at = at.nextSibling; } else { home.insertBefore(node, at); }
    });
    if (lost) { refocus(home, now[lost.part], lost.control); }
  }
  /* The control that had the focus gets it back. While it is shut, and when it is gone, the part it
     stood in has the focus, or what is around that: the keyboard goes on from there. */
  function refocus(home, part, control) {
    var again = Array.prototype.filter.call(home.querySelectorAll("[data-k]"), function (node) {
      return node.getAttribute("data-k") === control; })[0];
    if (again) { again.focus(); }
    if (again && document.activeElement === again) { return; }
    if (part) { part.control = control; }
    var place = part ? part.node : home;
    place.tabIndex = -1;
    place.focus({ preventScroll: true });
  }

  function button(key, label, onClick, primary, disabled) {
    return el(primary ? "button.btn.btn-primary.btn-sm" : "button.btn.btn-secondary.btn-sm", { type: "button", disabled: disabled,
      "data-k": key, on: { click: onClick } }, el("span", { text: label }));
  }
  /* A list to choose from: options are [value, words], any value. */
  function chooser(key, label, options, value, onChange) {
    var select = el("select.select", { "aria-label": label, "data-k": key });
    options.forEach(function (option, i) { select.appendChild(el("option", { value: String(i), text: option[1] })); });
    select.value = String(Math.max(0, options.map(function (option) { return option[0]; }).indexOf(value)));
    select.addEventListener("change", function () { onChange(options[Number(select.value)][0]); });
    return select;
  }
  function check(key, label, checked, onChange) {
    var box = el("input", { type: "checkbox", checked: checked, "data-k": key });
    box.checked = checked;
    box.addEventListener("change", function () { onChange(box.checked); });
    return el("label.check", box, el("span", { text: label }));
  }
  function field(label, control) { return el("label.field", el("span.field-label", { text: label }), control); }
  function lines(texts) {
    return texts.map(function (line, i) { return el(i ? "p.small.muted" : "p.small", { text: line }); });
  }
  function dateFields(key, dates, disabled, changed) {
    return el("div.role-fields", ["since", "until"].map(function (name) {
      var input = el("input.input", { type: "date", value: dates[name] || "", disabled: disabled, "aria-label": t("import.date_" + name), "data-k": name + ":" + key });
      input.addEventListener("change", function () { dates[name] = input.value; if (changed) { changed(); } });
      return field(t("import.date_" + name), input);
    }));
  }

  // What a preview or a job says -------------------------------------------------------------
  function counts(map, key) {
    var keys = Object.keys(map || {});
    if (!keys.length) { return null; }
    return keys.map(function (name) {
      return QM.i18n.has(key + name) ? t(key + name, { n: QM.number(map[name]) })
        : t("import.reason.other", { n: QM.number(map[name]), reason: name });
    }).join(" · ");
  }

  // The service excludes until_ms. Show the last day included in the import.
  function lastDay(until) { return QM.absTime(until - 1, false); }

  function previewLines(doc) {
    var span = doc.range || {};
    var est = doc.estimate || {};
    var basis = est.basis || {};
    var chats = doc.host === FILE ? "import.chats" : "import.sessions";
    var found = [];
    if ((QM.state.users || []).length > 1 || doc.host === FILE) {
      found.push(QM.tUser("import.preview.user", doc.user_id));
    }
    if (!doc.undated_only) {
      var from = span.since_ms == null ? t("import.preview.beginning")
        : QM.absTime(span.since_ms, false);
      found.push(t("import.preview.range", { from: from, to: lastDay(span.until_ms) }));
    }
    found.push(t("import.preview.counts", { sessions: tn(chats, doc.sessions || 0),
      turns: tn("import.turns", doc.turns || 0), adds: tn("import.adds", doc.adds || 0) }));
    var skipped = counts(doc.skipped, "import.reason.");
    if (skipped) { found.push(t("import.preview.skipped", { list: skipped })); }
    if (doc.word_matches) { found.push(tn("import.preview.words", doc.word_matches)); }
    if (doc.combined_chats) { found.push(tn("import.preview.combined", doc.combined_chats)); }
    if (doc.word_matches || doc.combined_chats) {
      found.push(t("import.preview.separate"));
    }
    var passed = counts(doc.messages_skipped, "import.passed.");
    if (passed) { found.push(t("import.preview.passed", { list: passed })); }
    if (doc.redaction && doc.redacted_messages) {
      found.push(t("import.preview.redaction", {
        n: tn("source.messages", doc.redacted_messages) }));
    }
    if (doc.adds) {
      var cost = typeof est.cost_usd === "number" ? t("import.preview.cost", { cost: QM.money(est.cost_usd) })
        : t("import.preview.no_price");
      found.push(t("import.preview.estimate", { chat: QM.number(est.chat_calls || 0), embed: QM.number(est.embedding_calls || 0),
        model: basis.chat_model || "–",
        time: QM.duration((est.seconds || 0) * 1000) }) + " " + cost);
      if (est.untested) { found.push(t("import.preview.untested")); }
    }
    (doc.projects || []).slice(0, 8).forEach(function (row) {
      found.push(t("import.preview.project", { project: row.project || "–", sessions: tn("import.sessions", row.sessions), turns: tn("import.turns", row.turns) }));
    });
    return found;
  }

  function estimateDetails(doc) {
    if (!doc.adds) { return null; }
    var est = doc.estimate || {}, basis = est.basis || {};
    return el("details.import-part", el("summary", { text: t("import.estimate_details") }),
      el("p.small.muted", { text: t("import.preview.basis", {
        calls: basis.chat_calls_per_add || 3, turns: basis.turns_per_add || 3,
        input: QM.number(est.input_tokens || 0), output: QM.number(est.output_tokens || 0) }) }));
  }

  function jobLines(job) {
    var totals = job.totals || {};
    var calls = totals.calls || {};
    var held = heldIn(job);
    var found = [t(held ? "import.job.withHeld" : "import.job.progress", {
      done: QM.number(totals.adds_done || 0), adds: tn("import.adds", totals.adds || 0),
      stored: QM.number(totals.turns_stored || 0), turns: tn("import.turns", totals.turns || 0), memories: tn("memories.n", totals.memories || 0) })];
    var skipped = counts(totals.skipped, "import.reason.");
    if (skipped) { found.push(t("import.preview.skipped", { list: skipped })); }
    if (held) { found.push(QM.tn("held.import", totals.held)); }
    if (totals.failed_adds) {
      var why = Object.keys(totals.failed || {}).map(function (code) { return QM.number(totals.failed[code]) + " " + code.replace(/_/g, " "); });
      found.push(t("import.job.failed_adds", { n: tn("import.adds", totals.failed_adds), why: why.length ? " (" + why.join(", ") + ")" : "" }));
    }
    if (calls.chat || calls.embedding) {
      found.push(t("import.job.calls", {
        chat: QM.number(calls.chat || 0), embed: QM.number(calls.embedding || 0) }));
    }
    return found;
  }
  function heldIn(job) {
    var totals = job.totals || {};
    return Number.isSafeInteger(totals.held) && totals.held > 0;
  }
  function stateLine(job) {
    if (job.settling) { return t("import.job.settling"); }
    if (job.state === "running" || job.state === "paused") {
      return t("import.job.state." + job.state) + (!job.wait ? ""
        : " " + t(QM.i18n.has("import.wait." + job.wait) ? "import.wait." + job.wait : "import.wait.other"));
    }
    return t("import.job.state." + job.state)
      + (job.error && QM.i18n.has("import.error." + job.error) ? " " + t("import.error." + job.error) : "");
  }
  function heldButton(job) {
    return el("button.link-btn.small.import-held", { type: "button", text: t("held.open"), "data-k": "held:" + job.job_id,
      on: { click: function () { QM.held.open(job.user_id); } } });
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
  function control(host, job, action) {
    return act(host, function () { return QM.api.importControl(job.job_id, action); });
  }
  function jobButtons(host, job) {
    var busy = !!state.busy[host];
    return [job.state === "running" ? button("go:" + job.job_id, t("import.pause"), function () { control(host, job, "pause"); }, false, busy)
      : button("go:" + job.job_id, t("import.resume"), function () { control(host, job, "resume"); }, true, busy),
      button("cancel:" + job.job_id, t("import.cancel"), function () { control(host, job, "cancel"); }, false, busy)];
  }

  // The rows of the tools ---------------------------------------------------------------------
  function lastImport(source) {
    return (source.imports || []).filter(function (mark) { return mark.user_id === user(); })[0] || null;
  }

  // The newest import of this page's user. A one-user service ends the imports left for other
  // users ("user_changed"): the card of its main user, who imports next, tells that too.
  function jobOf(source, states) {
    return (source.jobs || []).filter(function (job) {
      var told = job.user_id === user() || (!QM.state.multiUser && job.error === "user_changed");
      return told && states.indexOf(job.state) >= 0;
    })[0] || null;
  }

  function rangeOf(source) {
    return state.ranges[source.host] || (lastImport(source) ? "new" : "30d");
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
    if (state.replies[host] === false) { body.capture_assistant = "none"; }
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

  function rangePicker(source) {
    var host = source.host;
    var options = lastImport(source) ? ["new"].concat(RANGES) : RANGES;
    var select = el("select.select", { "aria-label": t("import.range"), disabled: !!state.busy[host], "data-k": "range:" + host });
    options.forEach(function (range) { select.appendChild(el("option", { value: range, text: t("import.range." + range) })); });
    select.value = rangeOf(source);
    select.addEventListener("change", function () { state.ranges[host] = select.value; delete state.previews[host]; draw(); });
    return select;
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
    var said = [], under = [], controls;
    if (job) {
      said = [stateLine(job)].concat(jobLines(job));
      controls = jobButtons(host, job);
    } else {
      var ended = jobOf(source, ["done", "cancelled", "failed"]);
      if (ended && !doc) {
        said = [stateLine(ended)].concat(jobLines(ended));
        if (heldIn(ended)) { under.push(heldButton(ended)); }
      }
      controls = [rangePicker(source), doc ? null : button("look:" + host, t(rangeOf(source) === "new" ? "import.preview_new" : "import.preview"), function () { preview(source); }, false, busy)];
      if (!doc && rangeOf(source) === "dates") { under.push(dateFields(host, state.dates[host] = state.dates[host] || {}, busy)); }
    }
    if (doc && !job) {
      said = previewLines(doc);
      under.push(estimateDetails(doc));
      under.push(check("replies:" + host, t("import.replies"), state.replies[host] !== false, function (on) {
        state.replies[host] = on;
        delete state.previews[host];
        preview(source);
      }));
      under.push(el("p.tiny.muted", { text: t("import.preview.nothing_sent") }));
      under.push(el("div.form-actions", button("back:" + host, t("import.back"), function () { delete state.previews[host]; draw(); }, false, busy),
        doc.turns ? button("import:" + host, t("import.confirm", { n: tn("import.turns", doc.turns) }), function () { start(host); }, true, busy)
          : el("span.small.muted", { text: t("import.nothing") })));
    }
    under = lines(said).concat(under);
    return el("div.import-row", { "data-host": host, role: "group", "aria-label": NAMES[host] },
      el("div.setting-row", el("div.setting-text", el("div.setting-name", { text: NAMES[host] }), about ? el("div.setting-desc", { text: about }) : null),
        el("div.set-controls", controls)),
      under.length ? el("div.set-form", under) : null);
  }

  // The row of the chat files ----------------------------------------------------------------
  /* What the service asks only until it is answered; it stays on the page, so that the answer can
     be changed. */
  var ORDERS = ["date_order", "newest_first"], ONCE = ORDERS.concat("messages", "text");
  /* The files a person chose, from the choice to the confirmation. `doc` is what the service last
     said of them, `asked` the request that it answers: with any answer changed since, the
     numbers are old, and the import waits for a new preview. `readAs`: the fields that `doc` was
     read with (`unread`). `preview`: the last one that the service holds for these files. `pick`:
     whether all the conversations are taken or none, `but` for those named, in whatever range the
     person saw them. A new choice of files is a new object, so that what comes back for an earlier
     one is told from it. */
  function noFile() {
    return { phase: "choose", day: "", bytes: 0, count: 0, sent: 0, upload: null,
      stop: null, doc: null, preview: null, read: 0, asked: null, readAs: null,
      fields: {}, who: Object.create(null), order: null, newest: null, once: {},
      encoding: null, noHeader: false, to: "dataset", name: "", range: "30d", dates: {},
      replies: true, pick: { all: true, but: {} }, query: "", page: 0, open: {}, error: null, note: null };
  }
  var file = noFile();
  function has(map, key) { return Object.prototype.hasOwnProperty.call(map, key); }

  function datasetName() {
    // Match the service's str.strip(), which preserves U+FEFF.
    var value = file.name, first = 0, end = value.length;
    var space = /[\p{White_Space}\u001c-\u001f]/u;
    while (first < end && space.test(value[first])) { first += 1; }
    while (first < end && space.test(value[end - 1])) { end -= 1; }
    return value.slice(first, end);
  }

  /* The preview request that says all the person has chosen. */
  function fileRequest() {
    var f = file, body = { host: FILE, upload_id: f.upload, capture_assistant: f.replies ? "final" : "none" };
    var name = datasetName();
    if (f.to === "mine") { body.user_id = user(); }
    else if (name) { body.user_id = "dataset:" + name; }
    if (Object.keys(f.fields).length) { body.fields = f.fields; }
    if (!unread() && Object.keys(f.who).length) { body.who = f.who; }
    if (f.day) { body.day = f.day; }
    if (f.order !== null) { body.date_order = f.order; }
    if (f.newest !== null) { body.newest_first = f.newest; }
    if (f.encoding !== null) { body.encoding = f.encoding; }
    if (f.noHeader) { body.no_header = true; }
    if (f.range !== "dates") { body.range = f.range; } else {
      if (f.dates.since) { body.since = f.dates.since; }
      if (f.dates.until) { body.until = f.dates.until; }
    }
    var named = Object.keys(f.pick.but);
    if (!f.pick.all) { body.sessions = named; } else if (named.length) { body.exclude_sessions = named; }
    return body;
  }
  function taken(id) { return file.pick.all !== has(file.pick.but, id); }
  function take(id, on) { if (on === file.pick.all) { delete file.pick.but[id]; } else { file.pick.but[id] = true; } }
  function fieldsNow() { return JSON.stringify([file.fields, file.noHeader]); }
  /* Whether the fields are others than those the files were read with. Then nobody knows yet who
     speaks in them, or which chats they hold. */
  function unread() { return !!file.doc && fieldsNow() !== file.readAs; }
  function listed() { return (file.doc && file.doc.session_list) || []; }
  function chatOf(f) { return f.doc && f.doc.chat; }

  function base64(blob) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result).split(",")[1] || ""); };
      reader.onerror = function () { reject(new QM.ApiError(0, "unreadable_here")); };
      reader.readAsDataURL(blob);
    });
  }

  /* Hand the files to the service, one after another in parts, then ask what is in them. */
  async function send(files) {
    var chosen = Array.prototype.slice.call(files || []);
    if (!chosen.length) { return; }
    release();
    var f = file = noFile();
    f.phase = "sending";
    f.count = chosen.length;
    f.stop = new AbortController();
    chosen.forEach(function (one) { f.bytes += one.size; });
    draw();
    try {
      for (var n = 0; n < chosen.length; n++) {
        var offset = 0;
        do {
          var data = await base64(chosen[n].slice(offset, offset + PART_BYTES));
          if (file !== f) { return; }
          var part = { file: n, name: chosen[n].name, offset: offset, total_bytes: chosen[n].size, data: data };
          if (f.upload) { part.upload_id = f.upload; }
          var taken = await QM.api.importFile(part, f.stop.signal);
          if (file !== f) { return; }
          f.upload = taken.upload_id;
          f.sent += Math.min(PART_BYTES, chosen[n].size - offset);
          offset += PART_BYTES;
          draw();
        } while (offset < chosen[n].size);
      }
    } catch (error) {
      if (file === f) { f.phase = "failed"; refused(error); }
      return;
    }
    await look();
  }

  /* Read the files with the person's answers. One reading goes on at a time: a field that is
     chosen meanwhile is read after it. */
  function look(note) {
    var f = file;
    if (f.phase === "reading" || f.phase === "starting") { return null; }
    if (f.range === "dates" && !f.dates.since) { QM.toast("error", t("import.dates_needed")); return null; }
    var asked = JSON.stringify(fileRequest()), fields = fieldsNow();
    f.phase = "reading";
    f.error = null;
    draw();
    return QM.api.importPreview(JSON.parse(asked)).then(function (doc) {
      if (file !== f) { cancel(doc.preview_id); return; }
      understood(doc, asked, fields);
      f.note = note || null;
      if (unread()) { look(); }
      else if (doc.chat && doc.chat.since_ms === null && f.range !== "all") {
        f.range = "all";
        look();
      }
      draw();
    }, function (error) {
      if (file !== f || gone(error)) { return; }
      /* A refusal that comes after the files were read says what is in them. */
      if (error.body && error.body.chat) { understood(error.body, asked, fields); }
      f.phase = f.doc ? "shown" : "failed";
      if (f.doc && fieldsNow() !== fields) { look(); }
      /* The service knows the fields of what was imported into a place before, which can name
         other speakers. */
      else if (error.code === "chat_speaker" && Object.keys(f.who).length) {
        f.who = Object.create(null);
        look(t("import.refused.chat_speaker"));
      }
      else { refused(error); return; }
      draw();
    });
  }
  function understood(doc, asked, fields) {
    var f = file;
    f.phase = "shown";
    f.doc = doc;
    f.preview = doc.preview_id || f.preview;
    f.read += 1;
    f.asked = asked;
    f.readAs = fields;
    if (doc.chat && !unread()) {
      Object.keys(f.who).forEach(function (name) {
        if (!doc.chat.speakers.some(function (one) { return one.name === name; })) {
          delete f.who[name];
        }
      });
      if (!doc.chat.times.none) { f.day = ""; }
    }
    questions().forEach(function (q) { if (ONCE.indexOf(q.answer) >= 0) { f.once[q.answer] = q; } });
    if (questions(true).some(function (q) { return q.answer !== "who"; })) { f.open.fields = true; }
  }

  /* The service holds the files no more: it was started again, or they waited too long. */
  function gone(error) {
    if (error.code !== "import_expired" || !error.body || error.body.reason !== "files") { return false; }
    file = noFile();
    file.error = { text: t("import.file.gone") };
    draw();
    return true;
  }

  function startFile() {
    var f = file;
    f.phase = "starting";
    draw();
    return QM.api.importStart(f.doc.preview_id).then(function () { file = noFile(); return load(); }, function (error) {
      if (file !== f) { return null; }
      f.phase = "shown";
      if (gone(error)) { return null; }
      /* Another window made a preview for the same place, or this one waited too long. */
      if (error.code === "import_expired" || error.code === "import_not_found") { return look(t("import.file.renewed")); }
      refused(error);
      return null;
    });
  }

  function cancel(id) {
    return id ? QM.api.importControl(id, "cancel").then(null, function () { return null; }) : Promise.resolve();
  }
  /* Let go of what the service holds for this page. */
  function release() {
    if (file.stop) { file.stop.abort(); }
    return cancel(file.preview);
  }
  function startOver() {
    release().then(load);
    file = noFile();
    draw();
  }

  /* A refusal is brought into view and stays until the files are read again. One for the import
     that is under way in the same `place` ends with that import (`load`). */
  function refused(error) {
    file.error = refusal(error);
    if (error.code === "import_busy" && file.doc) { file.error.place = file.doc.user_id; load(); }
    draw();
    Object.keys(slots).forEach(function (name) {
      var said = slots[name].body.querySelector('.import-file [role="alert"]');
      if (said) { said.scrollIntoView({ block: "nearest" }); }
    });
  }
  /* Why files are not taken, in the page's words: by the reason or the code the service gives. */
  function refusal(error) {
    var body = error.body || {};
    var key = ["import.refused." + error.code + "." + body.reason, "import.refused." + error.code, "code." + error.code]
      .filter(function (one) { return QM.i18n.has(one); })[0];
    return { text: key ? t(key) : QM.describeError(error), shown: body.shown || null,
      csv: body.csv && (body.reason === "no_chat" || body.reason === "csv") };
  }

  /* The questions that the files leave open; `unsaid`: only those without an answer yet. */
  function questions(unsaid) {
    var chat = chatOf(file);
    return ((chat && chat.questions) || []).filter(function (q) {
      if (q.answer === null) { return false; }
      return !unsaid || (q.answer === "who" ? chat.speakers.some(function (one) { return !whoOf(one); })
        : q.answer === "date_order" ? file.order === null : q.answer === "newest_first" ? file.newest === null
          : !has(file.fields, q.answer));
    });
  }
  function whoOf(speaker) { return has(file.who, speaker.name) ? file.who[speaker.name] : speaker.who; }
  function ask(q) {
    var names = q.names.filter(function (name, i) { return q.names.indexOf(name) === i; });
    return t("import.ask." + q.about, { list: names.slice(0, 20).join(", ") + (names.length > 20 ? ", …" : ""),
      a: q.names[0], b: q.names[1], c: QM.i18n.has("import.first." + q.names[2]) ? t("import.first." + q.names[2]) : q.names[2] });
  }

  function chooseFiles() {
    var input = el("input", { type: "file", multiple: true, hidden: true });
    function away() { if (input.parentNode) { input.parentNode.removeChild(input); } }
    input.addEventListener("cancel", away);
    input.addEventListener("change", function () { away(); send(input.files); });
    document.body.appendChild(input);
    input.click();
  }

  function fileHead() {
    var controls = file.phase === "choose" ? null
      : file.phase === "sending" || (file.phase === "reading" && !file.doc) ? button("stop", t("import.file.stop"), startOver)
        : button("other", t("import.file.other"), chooseFiles, false, file.phase !== "shown" && file.phase !== "failed");
    return el("div.setting-row", el("div.setting-text", el("div.setting-name", { text: t("import.file.name") }),
      el("div.setting-desc", { text: t("import.file.line") })), controls ? el("div.set-controls", controls) : null);
  }
  function dropZone() {
    return el("div.import-drop", button("choose", t("import.file.choose"), chooseFiles, true), el("span.small.muted", { text: t("import.file.drop") }));
  }
  function progressPart() {
    var share = file.bytes ? file.sent / file.bytes : 1;
    return el("div.import-progress", { role: "status" },
      el("p.small", { text: file.phase === "sending" ? t("import.file.sending", { files: tn("import.files", file.count),
        done: QM.cloud.bytes(file.sent), total: QM.cloud.bytes(file.bytes) }) : t("import.file.reading") }),
      file.phase === "sending" ? el("progress", { max: "100", value: String(Math.round(100 * share)) }) : el("progress"));
  }
  function firstRow() {
    return check("no-header", t("import.file.no_header"), file.noHeader, function (on) {
      file.noHeader = on;
      file.fields = {};
      file.who = Object.create(null);
      file.once = {};
      file.order = file.newest = null;
      draw();
      look();
    });
  }
  function errorPart() {
    var shown = file.error.shown;
    return el("div.note.note-danger", { role: "alert" }, QM.icon("alert"), el("div", el("div", { text: file.error.text }),
      file.error.csv && !chatOf(file) ? firstRow() : null,
      shown ? el("div.import-encodings", el("p.small", { text: t("import.file.which_line") }),
        Object.keys(shown).map(function (encoding) {
          return el("button.import-encoding", { type: "button", "data-k": "encoding:" + encoding, on: { click: function () { file.encoding = encoding; look(); } } },
            el("span", { text: shown[encoding] }), el("span.tiny.muted", { text: encoding }));
        })) : null));
  }

  function part(name, children) {
    return el("div.import-part", { "data-part": name }, name === "found" ? null : el("div.field-label", { text: t("import." + name) }), children);
  }

  /* What was understood: the program, how much and from when, the first messages, and all that is
     read in another way than one might think. */
  function foundPart() {
    var chat = chatOf(file), times = chat.times, notes = [];
    var vars = { program: chat.program || t("import.file.program"), chats: tn("import.chats", chat.conversations),
      messages: tn("source.messages", chat.messages) };
    if (chat.since_ms !== null) { vars.from = QM.absTime(chat.since_ms, false); vars.to = QM.absTime(chat.until_ms, false); }
    if (file.note) { notes.push(file.note); }
    if (chat.messages_of_further_speakers) {
      notes.push(t("import.who.limit", { n: QM.number(chat.speakers.length) }) + " " +
        t("import.who.further", { n: tn("source.messages", chat.messages_of_further_speakers) }) +
        " " + t("import.who.split"));
    }
    if (chat.conversations_with_me && chat.conversations > 1 && !chat.people) {
      notes.push(t("import.who.mine", { chats: tn("import.chats", chat.conversations_with_me), names: chat.speakers.filter(function (one) {
        return one.who === "me"; }).slice(0, 5).map(function (one) { return one.name; }).join(", ") }));
    }
    if (times.none && chat.since_ms !== null) { notes.push(t("import.note.undated_some", { n: tn("source.messages", times.none) })); }
    else if (times.none && !chat.questions.some(function (q) { return q.answer === "time"; })) { notes.push(t("import.note.undated")); }
    if (times.of_the_message_before) { notes.push(t("import.note.time_before", { n: tn("source.messages", times.of_the_message_before) })); }
    if (times.of_the_conversation) { notes.push(t("import.note.time_chat", { n: tn("source.messages", times.of_the_conversation) })); }
    if (times.without_a_zone) { notes.push(t("import.note.no_zone")); }
    if (chat.newest_first) { notes.push(t("import.note.newest_first")); }
    if (chat.letters_mended) { notes.push(t("import.note.mended")); }
    if (chat.changed) { notes.push(t("import.note.changed")); }
    chat.questions.forEach(function (q) { if (q.answer === null) { notes.push(ask(q)); } });
    var left = Object.keys(chat.left_out).map(function (name) {
      return t("import.left_out." + name, { n: QM.number(chat.left_out[name]) });
    });
    if (chat.files.another_kind_of_chat) {
      left.push(t("import.note.other_files", {
        n: tn("import.files", chat.files.another_kind_of_chat) }));
    }
    if (chat.files.no_chat) {
      left.push(t("import.note.no_chat", { n: tn("import.files", chat.files.no_chat) }));
    }
    var summary = t("import.omitted");
    if (chat.left_out.attached) {
      summary += " · " + tn("import.attachments", chat.left_out.attached);
    }
    var omitted = left.length ? opener("omitted", summary) : null;
    if (omitted) {
      lines(left).forEach(function (line) { omitted.appendChild(line); });
    }
    return part("found", [
      el("p.import-found", { role: "status", text: t("import.file.found" + (chat.since_ms === null ? "" : vars.from === vars.to ? "_day" : "_dates"), vars) }),
      el("div.import-first", { role: "group", "aria-label": t("import.file.first") }, chat.first.map(function (one) {
        return el("p.small", el("strong", { text: one.speaker + ": " }), el("span", { text: one.text })); })),
      chat.csv_headers || file.noHeader ? firstRow() : null,
      notes.map(function (note) { return el("p.small.muted", { text: note }); }), omitted]);
  }

  /* Another field is read at once: only then the page can show who speaks, and ask about them. */
  function setField(name, value) {
    /* Another list of messages has fields of its own. */
    if (name === "messages") { file.fields = {}; delete file.once.text; }
    file.fields[name] = value;
    if (name === "messages" || name === "time") {
      file.order = file.newest = null;
      ORDERS.forEach(function (one) { delete file.once[one]; });
    }
    draw();
    look();
  }
  function fieldControl(name) {
    var chat = chatOf(file), f = file;
    var q = questions().filter(function (one) { return one.answer === name; })[0];
    var given = has(f.fields, name);
    var value = given ? f.fields[name] : has(chat.fields, name) ? chat.fields[name] : null;
    var optional = ["text", "speaker", "time", "conversation"];
    if (!q && !given && value === null && optional.indexOf(name) < 0) { return null; }
    var paths = ((q || f.once[name] || {}).choices || []).filter(function (path) { return path !== null; });
    function add(path) { if (paths.indexOf(path) < 0) { paths.push(path); } }
    if (value !== null) { add(value); }
    var examples = Object.create(null);
    chat.fields_seen.forEach(function (one) {
      examples[one.field] = one.example;
      if (name !== "messages" && name !== "answer" ? name !== "text" || one.text : false) { add(one.field); }
    });
    var options = paths.map(function (path) {
      if (name === "text" && path.endsWith("[]")) {
        return [path, t("import.fields.items", { name: path.slice(0, -2) })];
      }
      if (name === "text" && path.indexOf('"') < 0) {
        var fields = path.split("{or}");
        if (fields.length > 2) {
          return [path, t("import.fields.first", { names: fields.join(", ") })];
        }
        if (fields.length === 2) {
          return [path, t("import.fields.both", { a: fields[0], b: fields[1] })];
        }
      }
      return [path, (path || t("import.field.each")) + (examples[path] ? " · " + examples[path] : "")]; });
    if (QM.i18n.has("import.field.none." + name)) { options.push([null, t("import.field.none." + name)]); }
    var unsaid = q && !given;
    if (unsaid || (value === null && options.every(function (one) { return one[0] !== null; }))) {
      options.unshift([undefined, t("import.choose")]);
      value = undefined;
    }
    return el("div.import-field", q ? el("p.small.import-ask", { text: ask(q) }) : null,
      field(t("import.field." + name), chooser("field:" + name, t("import.field." + name), options, value, function (chosen) {
        if (chosen !== undefined) { setField(name, chosen); }
      })));
  }
  function orderControl(q) {
    var dates = q.answer === "date_order", key = dates ? "order" : "newest";
    var options = q.choices.map(function (one) { return [one, t((dates ? "import.first." : "import.newest.") + one)]; });
    if (file[key] === null) { options.unshift([undefined, t("import.choose")]); }
    return el("div.import-field", el(file[key] === null ? "p.small.import-ask" : "p.field-label", { text: ask(q) }),
      chooser("field:" + key, ask(q), options, file[key] === null ? undefined : file[key], function (chosen) {
        if (chosen !== undefined) { file[key] = chosen; draw(); }
      }));
  }
  function opener(name, title) {
    var details = el("details.import-part", { "data-part": name, open: !!file.open[name] }, el("summary", { "data-k": "open:" + name, text: title }));
    var f = file;
    details.addEventListener("toggle", function () { f.open[name] = details.open; });
    return details;
  }
  function fieldsPart() {
    var details = opener("fields", t("import.fields"));
    ["messages", "text", "answer", "speaker", "time", "conversation"].forEach(function (name) {
      var one = fieldControl(name);
      if (one) { details.appendChild(one); }
    });
    ORDERS.forEach(function (answer) {
      var q = questions().filter(function (one) { return one.answer === answer; })[0] || file.once[answer];
      if (q) { details.appendChild(orderControl(q)); }
    });
    return details;
  }

  /* Who every speaker is. The words of an AI make no memory, so nobody is taken for the person
     or for an AI by a guess: one who is in every conversation is only shown as perhaps him. */
  function whoPart() {
    var chat = chatOf(file);
    var open = chat.speakers.filter(function (one) { return !whoOf(one); });
    function choice(key, label, value, choose) {
      var options = WHO.map(function (who) { return [who, t("import.who." + who)]; });
      if (!value) { options.unshift([undefined, t("import.choose")]); }
      return chooser(key, label, options, value || undefined, function (who) { if (who) { choose(who); draw(); } });
    }
    return part("who", [
      questions(true).filter(function (q) { return q.answer === "who"; }).map(function (q) { return el("p.small.import-ask", { text: ask(q) }); }),
      el("div.import-speakers", chat.speakers.map(function (one) {
        return el("div.import-speaker" + (whoOf(one) ? "" : ".is-open"),
          el("div.import-speaker-text", el("div", el("strong", { text: one.name }), el("span.small.muted", { text: " · " + tn("source.messages", one.messages) })),
            chat.suggested === one.name && !whoOf(one) ? el("div.small", { text: t("import.who.perhaps") }) : null,
            one.example ? el("div.small.muted.import-example", { text: one.example, title: one.example }) : null),
          choice("who:" + one.name, one.name, whoOf(one), function (who) { file.who[one.name] = who; }));
      })),
      open.length > 4 ? el("div.import-speaker", el("div.import-speaker-text", el("strong", { text: t("import.who.rest", { n: QM.number(open.length) }) })),
        choice("who-rest", t("import.who.rest", { n: QM.number(open.length) }), null, function (who) {
          open.forEach(function (one) { file.who[one.name] = who; });
        })) : null]);
  }

  /* Where the chats go. The name is the dataset the service proposed, until the person types one. */
  function ownName() { return datasetName() || QM.datasetOf(file.doc.user_id) || proposed; }
  var proposed = "";
  function mirror(input) {
    Object.keys(slots).forEach(function (name) {
      Array.prototype.forEach.call(slots[name].body.querySelectorAll("[data-k]"), function (other) {
        if (other !== input && other.getAttribute("data-k") === input.getAttribute("data-k")) { other.value = input.value; }
      });
    });
  }
  var groups = 0;
  function toPart() {
    /* The panel can stand on the page more than once, and one group has one choice. */
    var group = "import-to-" + (groups += 1), names = group + "-names";
    var mine = user(), name = el("input.input", {
      type: "text", autocomplete: "off", spellcheck: "false",
      "data-k": "name", "aria-label": t("import.to.name"), disabled: file.to !== "dataset", list: names });
    name.value = ownName();
    name.addEventListener("input", function () { file.name = name.value; mirror(name); draw(); });
    function choice(to, label) {
      var radio = el("input", { type: "radio", name: group, checked: file.to === to, "data-k": "to:" + to });
      radio.checked = file.to === to;
      if (to === "mine" && chatOf(file).messages_of_further_speakers) {
        radio.setAttribute("disabled", "");
      }
      radio.addEventListener("change", function () { file.to = to; draw(); });
      return el("label.check", radio, el("span", { text: label }));
    }
    var datasets = (QM.state.users || []).map(function (u) { return QM.datasetOf(u.user_id); }).filter(Boolean);
    return part("to", [el("div.import-to", choice("dataset", t("import.to.dataset")), name,
      el("datalist", { id: names }, datasets.map(function (one) { return el("option", { value: one }); }))),
      mine === null ? null : choice("mine", t("import.to.mine", { user: QM.userName(mine) }))]);
  }
  function toHint() {
    var id = "dataset:" + ownName();
    var there = (QM.state.users || []).some(function (u) { return u.user_id === id; });
    var hint = el("p.small.muted", { text: file.to === "mine" ? t("import.to.warn")
      : there ? t("import.to.adds", { user: ownName() }) : t("import.to.apart") });
    if (!file.doc.joined_by_id || stale()) { return hint; }
    var joined = tn("import.to.joined", file.doc.joined_by_id);
    return el("div", hint, el("p.small", { text: joined + " " + t("import.to.separate") }));
  }

  function rangePart() {
    var chat = chatOf(file), doc = file.doc, skipped = doc.skipped || {};
    var children = [];
    if (chat.since_ms !== null) {
      var options = RANGES.map(function (range) { return [range, t("import.range." + range)]; });
      children.push(chooser("range", t("import.range"), options, file.range, function (range) {
        file.range = range;
        draw();
      }));
      if (file.range === "dates") {
        children.push(dateFields(FILE, file.dates, false, draw));
      } else if (file.range !== "all") {
        children.push(el("p.small.muted", { text: t("import.part.counted") }));
      }
      var outside = (skipped.out_of_range || 0) + (skipped.untimed || 0);
      if (outside && file.range !== "all" && JSON.parse(file.asked).range === file.range) {
        var counts = { turns: tn("import.turns", outside) };
        if (doc.outside_chats) { counts.chats = tn("import.chats", doc.outside_chats); }
        children.push(el("p.small.import-ask", {
          text: t(counts.chats ? "import.outside" : "import.outside_turns", counts) }),
          button("everything", t("import.range.all"), function () {
            file.range = "all";
            look();
          }, false, file.phase !== "shown"));
      }
    }
    if (chat.times.none) {
      var day = el("input.input", { type: "date", "data-k": "day", value: file.day,
        min: "2000-01-01", "aria-label": t("import.day") });
      day.addEventListener("change", function () { file.day = day.value; draw(); });
      children.push(field(t("import.day"), day));
    }
    if (chat.speakers.some(function (one) { return whoOf(one) === "ai"; }) && !chat.people) {
      children.push(check("replies", t("import.replies"), file.replies, function (on) {
        file.replies = on;
        draw();
      }), el("p.small.muted", { text: t("import.replies.line") }));
    }
    return part("part", children);
  }

  /* The conversations of that part, to leave some out: with a search and in pages. */
  function matching() {
    var words = file.query.trim().toLowerCase();
    return listed().filter(function (one) { return !words || String(one.title || "").toLowerCase().indexOf(words) >= 0; });
  }
  function listPart() {
    var details = opener("list", t("import.list"));
    details.importBody = el("div");
    details.appendChild(details.importBody);
    return details;
  }
  function fillList(details) {
    var rows = listed(), found = matching(), pages = Math.max(1, Math.ceil(found.length / PAGE));
    var page = file.page = Math.min(file.page, pages - 1), shown = found.slice(page * PAGE, page * PAGE + PAGE);
    var chosen = rows.filter(function (one) { return taken(one.session_id); }).length;
    details.querySelector("summary").textContent = t("import.list") + " · " + t("import.list.count", { n: QM.number(chosen), total: QM.number(rows.length) });
    function every(on) {
      if (!file.query.trim()) { file.pick = { all: on, but: {} }; }
      else { found.forEach(function (one) { if (one.session_id) { take(one.session_id, on); } }); }
      draw();
    }
    keep(details.importBody, [
      ["search", 0, function () {
        var input = el("input.input", { type: "search", placeholder: t("import.list.search"), "aria-label": t("import.list.search"), "data-k": "search" });
        input.value = file.query;
        input.addEventListener("input", function () { file.query = input.value; file.page = 0; mirror(input); draw(); });
        return el("div.input-icon", QM.icon("search"), input);
      }],
      ["every", [file.query, file.read], function () {
        return el("div.import-every", button("all", t("import.list.all"), function () { every(true); }), button("none", t("import.list.none"), function () { every(false); }));
      }],
      ["rows", [file.read, file.query, page, shown.map(function (one) { return taken(one.session_id); })], function () {
        if (!shown.length) { return el("p.small.muted", { text: t("import.list.empty") }); }
        return el("div.import-chats", shown.map(function (one) {
          var box = el("input", { type: "checkbox", disabled: !one.session_id, "data-k": "chat:" + one.session_id });
          box.checked = taken(one.session_id);
          box.addEventListener("change", function () { take(one.session_id, box.checked); draw(); });
          return el("label.import-chat", box, el("span.import-chat-title", { text: one.title || t("import.list.untitled") }),
            el("span.tiny.muted", { text: QM.absTime(one.last_ms, false) + " · " + tn("import.turns", one.turns) }));
        }));
      }],
      pages < 2 ? null : ["pages", [found.length, page], function () {
        function turn(by) { return function () { file.page = page + by; draw(); }; }
        return el("div.import-every", button("page-back", t("import.list.back"), turn(-1), false, page === 0),
          el("span.small.muted", { text: t("import.list.page", { from: QM.number(page * PAGE + 1), to: QM.number(Math.min(found.length, page * PAGE + PAGE)), total: QM.number(found.length) }) }),
          button("page-next", t("import.list.next"), turn(1), false, page === pages - 1));
      }],
    ]);
  }

  function stale() { return JSON.stringify(fileRequest()) !== file.asked; }
  function actionsPart() {
    /* What was open in another reading of the files is not asked any more. */
    var doc = file.doc, busy = file.phase !== "shown", open = unread() ? [] : questions(true);
    var who = open.some(function (q) { return q.answer === "who"; });
    var main = stale() || !doc.preview_id
      ? button("look", t(busy ? "import.file.reading" : doc.preview_id ? "import.update" : "import.look"), function () { look(); }, true, busy || open.length > 0)
      : doc.turns ? button("import", t("import.confirm_file"), startFile, true, busy)
        : el("span.small.muted", { text: t("import.nothing") });
    return el("div", open.length ? el("p.small.import-ask", { text: t(who ? "import.who.open" : "import.fields.open") }) : null,
      el("div.form-actions", button("again", t("import.again"), startOver, false, file.phase === "starting"), main));
  }

  function fillFile(form) {
    var f = file, chat = chatOf(f);
    if (f.doc && !datasetName() && f.to === "dataset") {
      proposed = QM.datasetOf(f.doc.user_id) || proposed;
    }
    var error = f.error ? ["error", f.error, errorPart] : null, busy = error && f.error.place;
    var reading = ["progress", [f.phase, f.phase === "sending" ? f.sent : 0], progressPart];
    if (!chat) {
      keep(form, [f.phase === "sending" || f.phase === "reading" ? reading : error]);
      return;
    }
    keep(form, [
      ["found", [f.read, f.noHeader], foundPart],
      ["fields", [f.read, f.fields, f.order, f.newest], fieldsPart],
      !unread() ? ["who", [f.read, f.who], whoPart] : f.phase === "reading" ? reading : null,
      ["to", [f.to, f.read ? proposed : "", (QM.state.users || []).length,
        chat.messages_of_further_speakers], toPart],
      ["hint", [f.to, ownName(), (QM.state.users || []).length, stale(), f.doc.joined_by_id],
        toHint],
      busy ? error : null,
      ["range", [f.read, f.range, f.replies, f.who, f.phase], rangePart],
      !unread() && (listed().length > 1 || listed().some(function (one) { return !taken(one.session_id); })) ? ["list", 0, listPart, fillList] : null,
      stale() || !f.doc.preview_id ? null : ["counts", f.read, function () {
        return part("counts", lines(previewLines(f.doc)).concat(estimateDetails(f.doc),
          el("p.tiny.muted", { text: t("import.file.received") }))); }],
      busy ? null : error,
      ["actions", [f.read, f.phase, stale(), unread(), questions(true).map(function (q) { return q.answer; })], actionsPart],
    ]);
  }

  /* An import of files under way, one that waits for its confirmation since the page was read
     again, or the report of the last one with the way to what it brought. */
  function fileJobs() {
    var jobs = sourceOf(FILE).jobs || [], idle = file.phase === "choose";
    var ended = jobs.filter(function (job) {
      return ["done", "failed", "cancelled"].indexOf(job.state) >= 0 && job.started_ms; })[0];
    return jobs.filter(function (job) {
      return underWay(job) || job.settling ||
        (idle && (job === ended || job.state === "previewed"));
    });
  }
  function jobPart(job) {
    var busy = !!state.busy[FILE], totals = job.totals || {};
    var into = QM.tUser("import.preview.user", job.user_id);
    if (job.state === "previewed") {
      return el("div.set-form", { "data-job": job.job_id }, lines([t("import.waiting")].concat(previewLines(job.preview || {}))),
        el("div.form-actions", button("cancel:" + job.job_id, t("import.give_up"), function () { control(FILE, job, "cancel"); }, false, busy),
          button("go:" + job.job_id, t("import.confirm_file"), function () {
            act(FILE, function () { return QM.api.importStart(job.job_id); });
          }, true, busy || !totals.turns)));
    }
    var live = underWay(job);
    return el("div.set-form", { "data-job": job.job_id }, lines([stateLine(job) + " " + into]),
      live ? el("progress", { max: String(totals.adds || 1), value: String(totals.adds_done || 0), "aria-label": t("import.job.state." + job.state) }) : null,
      jobLines(job).map(function (line) { return el("p.small.muted", { text: line }); }),
      !live && heldIn(job) ? heldButton(job) : null,
      el("div.form-actions", live ? jobButtons(FILE, job)
        : !job.settling && totals.turns_stored > 0 ? button("show:" + job.job_id,
          QM.tUser("import.show", job.user_id), function () { show(job.user_id); }, true) : null));
  }
  /* The memories of one user, on the Memories page. */
  function show(id) {
    return QM.loadUsers().then(function () {
      QM.setUser(id);
      if (slots.dialog) { slots.dialog.dialog.close(); }
      window.location.hash = "#memories";
    }, QM.errorToast);
  }

  function carriesFiles(event) {
    return !!event.dataTransfer && Array.prototype.indexOf.call(event.dataTransfer.types, "Files") >= 0;
  }
  function fileRow() {
    var node = el("div.import-row.import-file", { "data-host": FILE, role: "group", "aria-label": t("import.file.name") });
    function over(on) { return function (event) {
      if (!carriesFiles(event) || (event.relatedTarget && node.contains(event.relatedTarget))) { return; }
      event.preventDefault();
      node.classList.toggle("is-over", on);
    }; }
    node.addEventListener("dragover", over(true));
    node.addEventListener("dragleave", over(false));
    node.addEventListener("drop", function (event) {
      over(false)(event);
      if (event.dataTransfer && event.dataTransfer.files.length && file.phase !== "starting") { send(event.dataTransfer.files); }
    });
    return node;
  }
  function fillRow(node) {
    keep(node, [
      ["head", [file.phase, !!file.doc], fileHead],
      file.phase === "choose" ? ["drop", 0, dropZone] : null,
      file.phase === "choose" && !file.error ? null : ["form", 0, function () { return el("div.set-form"); }, fillFile],
    ].concat(fileJobs().map(function (job) {
      return ["job:" + job.job_id, [job, state.busy[FILE]], function () { return jobPart(job); }];
    })));
  }

  // The panel --------------------------------------------------------------------------------
  function drawInto(body, slot) {
    var sample = slot !== "overview" && QM.sampleRow
      ? [["sample", QM.state.demo?.installed, QM.sampleRow]] : [];
    if (state.error) {
      keep(body, sample.concat([["error", 0, function () {
        return el("p.set-pad.small.muted", { text: t("import.unavailable") });
      }]]));
      return;
    }
    if (!state.status) {
      keep(body, sample.concat([["wait", 0, function () {
        return el("div.set-pad", QM.skeletonLines(3));
      }]]));
      return;
    }
    var found = HOSTS.map(sourceOf).filter(function (source) { return source.found; });
    keep(body, sample.concat([["file", 0, fileRow, fillRow]], found.map(function (source) {
      var host = source.host;
      return [host, [source, user(), (QM.state.users || []).length > 1, state.previews[host], state.ranges[host], state.busy[host]],
        function () { return row(source); }];
    }), found.length ? [] : [["none", 0, function () { return el("p.set-pad.small.muted", { text: t("import.none_found") }); }]]));
  }

  function draw() {
    Object.keys(slots).forEach(function (name) {
      var slot = slots[name];
      if (slot.title) { slot.title.textContent = t("import.title"); slot.line.textContent = t("import.intro"); }
      drawInto(slot.body, name);
    });
  }

  var hooked = false;
  function refresh() {
    if (!hooked) {
      hooked = true;
      QM.on("lang", draw);
      QM.on("users", draw);
      QM.on("overview", checkImports);
      QM.on("user", function () { state.previews = {}; state.ranges = {}; draw(); });
      /* A file that is dropped beside the row would take the browser away from the page. */
      ["dragover", "drop"].forEach(function (name) {
        document.addEventListener(name, function (event) {
          if (event.defaultPrevented || !carriesFiles(event) || event.target.tagName === "INPUT") { return; }
          event.preventDefault();
          event.dataTransfer.dropEffect = "none";
        });
      });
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
        node: el("section.card", el("div.card-head", el("h2.card-title", QM.icon("import"), title)), line, body) };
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
  /* The same panel over the page that is open. What is under way goes on without the dialog. */
  QM.openImport = function () {
    if (slots.dialog) { return; }
    var dialog = QM.dialog({ title: t("import.title"), icon: "import", wide: true, onClose: function () { delete slots.dialog; } });
    dialog.body.appendChild(el("p.small.muted", { text: t("import.intro") }));
    dialog.body.appendChild(QM.importRows("dialog"));
    slots.dialog.dialog = dialog;
  };
  /* The button that opens it; none on a phone, whose entrance reaches no import. `before` runs
     first. */
  QM.importButton = function (spec, before) {
    return QM.phone ? null : el(spec || "button.btn.btn-secondary", { type: "button",
      on: { click: function () { if (before) { before(); } QM.openImport(); } } },
      spec ? null : QM.icon("import"), el("span", { text: t("import.title") }));
  };
})();
