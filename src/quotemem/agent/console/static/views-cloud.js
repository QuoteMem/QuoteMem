/* QuoteMem console: Cloud copy. An end-to-end encrypted copy of the store in a folder the user
   picks: setting it up with a recovery key, the frequency, Sync now, pause, its status and
   receipts, the recovery key's test and replacement, the restore command and turning it off.
   The recovery words are shown as selectable text only while a dialog is open: the page never
   stores them, copies them to the clipboard or sends them anywhere but this service. */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t;
  var view = QM.views.cloud = {};
  var MODES = ["manual", "15min", "hourly", "daily"];
  var STATES = ["off", "ok", "syncing", "waiting", "paused", "attention", "replaced"];
  /* The chip tone and icon of each state. */
  var LOOKS = {
    off: ["neutral", "cloud-off"], ok: ["ok", "cloud-check"], syncing: ["", "cloud-sync"],
    waiting: ["neutral", "cloud"], paused: ["past", "cloud-off"], attention: ["warn", "alert"],
    replaced: ["danger", "cloud-off"],
  };
  /* Receipts whose older copies are deleted after the new one is made. */
  var ROTATIONS = ["forget", "delete_user", "compact", "recovery_key", "older_copy", "takeover"];
  var COMPACT_COMMAND = "quotemem compact";

  /* Pure parts (run under Node by the tests) ------------------------------------------------ */
  function has(object, key) { return !!object && Object.prototype.hasOwnProperty.call(object, key); }

  /* The state of a status document or summary; anything unknown reads as off. */
  function stateOf(doc) {
    if (!doc || doc.enabled !== true) { return "off"; }
    return STATES.indexOf(doc.state) >= 0 ? doc.state : "off";
  }

  function tone(state) { return has(LOOKS, state) ? LOOKS[state][0] : "neutral"; }
  function stateIcon(state) { return has(LOOKS, state) ? LOOKS[state][1] : "cloud"; }

  /* Sizes in decimal units with one decimal place, as the command line prints them. */
  function bytes(n) {
    if (typeof n !== "number" || !isFinite(n) || n < 0) { return "–"; }
    if (n < 1000) { return Math.round(n) + " B"; }
    var units = ["KB", "MB", "GB", "TB"];
    var value = n / 1000;
    var unit = 0;
    while (value >= 999.95 && unit < units.length - 1) { value /= 1000; unit++; }
    return value.toFixed(1) + " " + units[unit];
  }

  /* The share of a run done, 0 to 1, or null while its size is unknown. */
  function progress(running) {
    if (!running || typeof running.total_bytes !== "number" || running.total_bytes <= 0) { return null; }
    var done = typeof running.done_bytes === "number" ? running.done_bytes : 0;
    return Math.max(0, Math.min(1, done / running.total_bytes));
  }

  /* The line under a running copy: its phase, with the bytes while it uploads. */
  function progressText(running) {
    if (!running) { return ""; }
    if (running.kind === "turn_off") { return t("cloud.running.turn_off"); }
    var phase = ["snapshot", "upload", "commit", "purge"].indexOf(running.phase) >= 0 ? running.phase : "snapshot";
    if (phase === "upload") {
      return t("cloud.phase.upload", { done: bytes(running.done_bytes), total: bytes(running.total_bytes) });
    }
    return t("cloud.phase." + phase);
  }

  /* What the buttons may do in a state: Sync now, pause or resume, and the attention action. */
  function actions(doc) {
    var state = stateOf(doc);
    var turning = !!(doc && doc.running && doc.running.kind === "turn_off");
    var attention = doc && doc.attention && typeof doc.attention === "object" ? doc.attention : null;
    var action = attention && ["retry", "reupload", "turn_off"].indexOf(attention.action) >= 0 ? attention.action : null;
    return {
      sync: state !== "off" && state !== "paused" && state !== "replaced" && !turning,
      pause: state === "off" || state === "replaced" || turning ? null : (doc.paused ? "resume" : "pause"),
      attention: action,
      running: !!(doc && doc.running),
    };
  }

  /* Whether turning off must keep the copy: the folder is gone, the copy is not this
     computer's to delete, or deleting it failed. */
  function keepRequired(doc) {
    if (!doc) { return false; }
    return doc.folder_available === false || stateOf(doc) === "replaced" ||
      !!(doc.attention && (doc.attention.code === "cloud_folder_foreign" || doc.attention.action === "turn_off"));
  }

  /* The rail's dot: the overview's summary needs attention, was taken over, or the folder still
     holds what was forgotten. */
  function navAlert(summary) {
    var state = stateOf(summary);
    return state === "attention" || state === "replaced" || !!(summary && summary.rotation_pending === true && state !== "off");
  }

  /* How long until the next status read: quickly while a copy runs or a setup is open. */
  function pollDelay(doc, settingUp) {
    return settingUp || (doc && (doc.running || stateOf(doc) === "syncing")) ? 2000 : 10000;
  }

  /* Each receipt's lines after its kind: users, the deletion of older copies, no room. */
  function receiptLines(receipt) {
    var lines = [];
    if (Array.isArray(receipt.users) && receipt.users.length) {
      lines.push(t("cloud.receipt.users", { users: receipt.users.map(QM.userName).join(", ") }));
    }
    if (typeof receipt.purged_at_ms === "number") {
      lines.push(t("cloud.receipt.purged", { when: QM.absTime ? QM.absTime(receipt.purged_at_ms) : String(receipt.purged_at_ms) }));
    } else if (ROTATIONS.indexOf(receipt.kind) >= 0) {
      lines.push(t("cloud.receipt.pending"));
    }
    if (receipt.no_room) { lines.push(t("cloud.receipt.no_room")); }
    return lines;
  }

  /* An error's words: the console's text for its code, else the service's message. */
  function errorText(error) {
    if (!error) { return ""; }
    if (error.code && QM.i18n && QM.i18n.has("code." + error.code)) { return t("code." + error.code); }
    return QM.describeError ? QM.describeError(error) : String(error.message || error);
  }

  QM.cloud = {
    stateOf: stateOf, tone: tone, bytes: bytes, progress: progress, progressText: progressText,
    actions: actions, keepRequired: keepRequired, navAlert: navAlert, pollDelay: pollDelay,
    receiptLines: receiptLines, approved: approved,
  };
  if (typeof document === "undefined" || !QM.api) { return; }

  /* The sprite of this page's icons, added to the page's own sprite. */
  function loadIcons() {
    return fetch("icons-cloud.svg", { credentials: "same-origin" }).then(function (r) {
      return r.ok ? r.text() : "";
    }).then(function (text) {
      if (!text) { return; }
      var doc = new DOMParser().parseFromString(text, "image/svg+xml");
      var root = doc.documentElement;
      var holder = document.getElementById("icon-sprite");
      if (!root || root.nodeName !== "svg" || !holder) { return; }
      Array.prototype.forEach.call(root.querySelectorAll("symbol"), function (symbol) {
        holder.appendChild(document.importNode(symbol, true));
      });
    }).catch(function () { /* icons are decoration */ });
  }
  loadIcons();

  /* State ------------------------------------------------------------------------------------ */
  var dom = {};
  var status = null;
  var statusError = null;
  var lastSig = null;
  var timer = null;
  var inflight = false;
  var visible = false;
  var settingUp = false;
  var turningOff = false;

  function updateNavDot() {
    var dot = document.getElementById("nav-cloud");
    if (!dot) { return; }
    var summary = QM.state && QM.state.overview ? QM.state.overview.cloud : null;
    var alert = navAlert(summary);
    dot.hidden = !alert;
    dot.setAttribute("role", "img");
    dot.setAttribute("aria-label", t("cloud.nav_attention"));
    dot.setAttribute("title", t("cloud.nav_attention"));
  }

  function listen() {
    QM.on("overview", updateNavDot);
    QM.on("lang", function () {
      updateNavDot();
      if (visible) { render(true); }
    });
  }
  if (!QM.sample) {
    if (QM.on) { listen(); } else { document.addEventListener("DOMContentLoaded", listen); }
  }

  view.mount = function (root) { dom.root = root; };
  view.show = function () {
    visible = true;
    render(true);
    load().then(schedule);
  };
  view.hide = function () {
    visible = false;
    clearTimeout(timer);
    timer = null;
  };
  document.addEventListener("visibilitychange", function () {
    if (visible && document.visibilityState === "visible") { load().then(schedule); }
  });

  function schedule() {
    clearTimeout(timer);
    timer = null;
    if (!visible) { return; }
    timer = setTimeout(function () {
      if (document.visibilityState !== "visible") { schedule(); return; }
      load().then(schedule);
    }, pollDelay(status, settingUp));
  }

  function load() {
    if (inflight) { return Promise.resolve(); }
    inflight = true;
    return QM.api.cloud("GET", "status").then(function (doc) {
      inflight = false;
      setStatus(doc);
    }, function (error) {
      inflight = false;
      statusError = error;
      render(false);
    });
  }

  function setStatus(doc) {
    var was = stateOf(status);
    status = doc && typeof doc === "object" ? doc : null;
    statusError = null;
    if (turningOff && stateOf(status) === "off") {
      turningOff = false;
      QM.toast("ok", t("cloud.turnoff.done"));
    }
    if (was !== stateOf(status) && QM.state && QM.state.overview) { QM.refreshOverview(); }
    render(false);
  }

  /* Rendering -------------------------------------------------------------------------------- */
  function card(iconName, titleKey, extraClass) {
    var children = Array.prototype.slice.call(arguments, 3);
    return el("section.card.cloud-card" + (extraClass ? "." + extraClass : ""),
      el("div.card-head", el("h2.card-title", icon(iconName), el("span", { text: t(titleKey) }))), children);
  }

  function note(kind, iconName, text) {
    return el("div.note" + (kind ? ".note-" + kind : ""), icon(iconName), el("span", { text: text }));
  }

  function button(spec, iconName, labelKey, onClick, attrs) {
    var options = { type: "button", on: { click: onClick } };
    Object.keys(attrs || {}).forEach(function (key) { options[key] = attrs[key]; });
    return el("button.btn." + spec, options, iconName ? icon(iconName) : null, el("span", { text: t(labelKey) }));
  }

  function render(force) {
    if (!dom.root || !visible) { return; }
    var sig = JSON.stringify([status, statusError && statusError.code, turningOff, QM.i18n.lang]);
    if (!force && sig === lastSig) { return; }
    var active = document.activeElement;
    if (!force && active && dom.root.contains(active) && /^(SELECT|INPUT|TEXTAREA)$/.test(active.tagName)) { return; }
    var focusKey = active && dom.root.contains(active) ? active.getAttribute("data-key") : null;
    lastSig = sig;
    var root = QM.clear(dom.root);
    if (!status && statusError) {
      if (statusError.status === 404) {
        root.appendChild(QM.emptyState("cloud-off", t("cloud.unavailable"), null));
        return;
      }
      root.appendChild(el("div.cloud-grid", el("section.card.cloud-wide",
        note("danger", "alert", QM.describeError(statusError)),
        el("div.cloud-actions", button("btn-secondary.btn-sm", "refresh", "common.retry", function () { load(); })))));
      return;
    }
    if (!status) { root.appendChild(QM.skeletonLines(6)); return; }
    var state = stateOf(status);
    var grid = el("div.cloud-grid");
    root.appendChild(grid);
    if (state === "off") {
      grid.appendChild(offCard());
      grid.appendChild(restoreCard(false));
    } else {
      grid.appendChild(statusCard(state));
      grid.appendChild(detailsCard(state));
      if (state !== "replaced") {
        grid.appendChild(privacyCard());
        grid.appendChild(recoveryCard());
        grid.appendChild(restoreCard(true));
      }
      grid.appendChild(receiptsCard());
      if (state !== "replaced") { grid.appendChild(dangerCard()); }
    }
    if (statusError) { grid.insertBefore(el("div.cloud-wide", note("danger", "alert", QM.describeError(statusError))), grid.firstChild); }
    if (focusKey) {
      var again = root.querySelector("[data-key='" + focusKey + "']");
      if (again && !again.disabled) { again.focus({ preventScroll: true }); }
    }
  }

  function offCard() {
    return el("section.card.cloud-hero.cloud-wide",
      el("div.cloud-hero-art", icon("cloud", "icon-lg")),
      el("div.cloud-hero-body",
        el("h2.cloud-hero-title", { text: t("cloud.off.title") }),
        el("p.cloud-hero-line", { text: t("cloud.server.intro") }),
        el("p.cloud-hero-line", { text: t("cloud.off.line2") }),
        el("p.cloud-hero-line", { text: t("cloud.off.line3") }),
        el("div.cloud-actions", button("btn-primary", "cloud", "cloud.off.start", function () { openSetup(); },
          { "data-key": "start" }),
          button("btn-secondary", null, "cloud.server.use", function () { openSetup(true); }))));
  }

  function statusCard(state) {
    var acts = actions(status);
    var running = status.running && typeof status.running === "object" ? status.running : null;
    var body = el("div.cloud-status-body");
    var lines = el("div.cloud-status-lines");
    var head = el("div.cloud-status-head",
      QM.chip(t("cloud.state." + state), tone(state), null),
      status.paused && state !== "paused" ? QM.chip(t("cloud.state.paused"), "past", null) : null);
    lines.appendChild(head);
    if (running) {
      var ratio = progress(running);
      var fill = el("div.meter-fill.cloud-meter-fill");
      fill.style.setProperty("--w", ratio === null ? "0%" : Math.round(ratio * 100) + "%");
      lines.appendChild(el("div.cloud-run", el("span.spinner.cloud-spinner", { "aria-hidden": "true" }),
        el("span", { text: progressText(running) })));
      lines.appendChild(el("div.meter.cloud-meter" + (ratio === null ? ".cloud-meter-busy" : ""), {
        role: "progressbar", "aria-label": progressText(running), "aria-valuemin": "0", "aria-valuemax": "100",
        "aria-valuenow": ratio === null ? null : String(Math.round(ratio * 100)) }, fill));
      if (running.queued) { lines.appendChild(el("p.small.muted", { text: t("cloud.sync_queued") })); }
    } else if (state === "waiting" && status.waiting) {
      var reason = status.waiting.reason;
      var waitKey = status.server && reason === "folder_unavailable" ? "cloud.server.offline" : "cloud.wait." + reason;
      lines.appendChild(el("p.cloud-status-line", { text: t(QM.i18n.has(waitKey) ? waitKey : "cloud.state.waiting") }));
    } else if (state === "paused") {
      lines.appendChild(el("p.cloud-status-line", { text: t("cloud.paused_line") }));
    } else if (state === "replaced") {
      lines.appendChild(el("p.cloud-status-line", { text: t("cloud.replaced.line") }));
    }
    if (state !== "replaced" && !running) {
      lines.appendChild(el("p.cloud-status-sub",
        el("span.muted", { text: t("cloud.last") + " " }),
        typeof status.last_success_ms === "number" ? QM.timeEl(status.last_success_ms, "computer")
          : el("span", { text: t("cloud.last_none") })));
    }
    if (status.attention && state !== "replaced") { lines.appendChild(attentionNote(acts.attention)); }
    body.appendChild(el("div.cloud-status-art.cloud-tone-" + (tone(state) || "ink"), icon(stateIcon(state), "icon-lg")));
    body.appendChild(lines);

    var buttons = el("div.cloud-actions");
    if (state === "replaced") {
      buttons.appendChild(button("btn-danger", "cloud-off", "cloud.replaced.action", function () { openTurnOff(); },
        { "data-key": "replaced" }));
    } else {
      var sync = button("btn-primary", running ? null : "refresh", "cloud.sync_now", syncNow,
        { disabled: !acts.sync, "data-key": "sync" });
      if (running && acts.sync) { sync.insertBefore(el("span.spinner.cloud-btn-spinner", { "aria-hidden": "true" }), sync.firstChild); }
      buttons.appendChild(sync);
      if (status.server) {
        buttons.appendChild(button("btn-secondary", null, "cloud.web.open", webRequests,
          { disabled: !status.copy || status.rotation_pending || !!running, "data-key": "web" }));
      }
      if (acts.pause) {
        buttons.appendChild(button("btn-secondary", null, "cloud." + acts.pause, function () { pauseOrResume(acts.pause); },
          { "data-key": "pause" }));
      }
    }
    body.appendChild(buttons);
    return el("section.card.cloud-status.cloud-wide.cloud-status-" + state, { "aria-live": "polite" }, body);
  }

  function webRequests() {
    var user = QM.state.user || QM.state.defaultUser;
    if (!user) { QM.toast("warn", t("cloud.web.user")); return; }
    var dlg = QM.dialog({ title: t("cloud.web.open"), icon: "cloud" });
    dlg.body.appendChild(el("p", { text: QM.tUser("cloud.web.check", user) }));
    var list = el("div.cloud-grid");
    dlg.body.appendChild(list);
    dlg.footer.appendChild(button("btn-secondary", null, "common.cancel", dlg.close));
    dlg.setBusy(true);
    QM.api.cloud("POST", "web/pending", {}).then(function (answer) {
      dlg.setBusy(false);
      if (!answer.requests.length) { list.appendChild(el("p", { text: t("cloud.web.none") })); }
      answer.requests.forEach(function (request) {
        var line = el("div.cloud-actions.cloud-wide",
          el("strong.mono", { text: request.code }), el("span", { text: request.browser }));
        var allow = button("btn-primary", null, "cloud.web.allow", function () {
          dlg.setBusy(true);
          allow.disabled = true;
          approved("web/approve", { session: request.session, public: request.public, user_id: user })
            .then(function (doc) {
              dlg.setBusy(false);
              allow.disabled = false;
              if (doc) { dlg.close(); QM.toast("ok", t("cloud.web.done")); }
            }, failed);
        });
        line.appendChild(allow);
        list.appendChild(line);
      });
    }, failed);
    function failed(error) { dlg.setBusy(false); dlg.close(); QM.errorToast(error); }
  }

  function attentionNote(action) {
    var attention = status.attention;
    var code = typeof attention.code === "string" ? attention.code : "";
    var needsRepair = code === "cloud_store_needs_repair";
    var repair = needsRepair && attention.repair_commands;
    var localized = (!needsRepair || repair) && QM.i18n.has("code." + code);
    var text = localized ? t("code." + code) : String(attention.message || code);
    if (status.server) {
      var message = {
        cloud_folder_unavailable: "cloud.server.offline", cloud_folder_full: "cloud.server.full",
        cloud_folder_not_writable: "cloud.server.denied", cloud_copy_missing: "cloud.server.missing",
        cloud_copy_incomplete: "cloud.server.missing"
      }[code];
      if (message) { text = t(message); }
    }
    var children = [];
    if (!status.server && action === "reupload" && code === "cloud_folder_unavailable") {
      children.push(el("p", { text: t("cloud.attn.missing_root") }));
    }
    children.push(el("p", { text: text }));
    if (repair) {
      children.push(el("p", { text: t("cloud.repair.stop") }));
      if (repair.compact) {
        children.push(el("p.break", { text: t("cloud.repair.compact", {
          doctor: repair.compact[0], compact: repair.compact[1] }) }));
      }
      repair.vacuum.forEach(function (command) {
        children.push(el("p.break", { text: t("cloud.repair.vacuum", { command: command }) }));
      });
      children.push(el("p", { text: t("cloud.repair.restart") }));
    }
    if (attention.detail) { children.push(el("p.tiny.muted", { text: t("cloud.attn.detail", { detail: String(attention.detail) }) })); }
    if (action === "reupload") {
      children.push(el("div.cloud-note-actions", button("btn-secondary.btn-sm", "cloud", "cloud.attn.reupload", reupload,
        { "data-key": "reupload" })));
    } else if (action === "turn_off") {
      children.push(el("div.cloud-note-actions", button("btn-secondary.btn-sm", "cloud-off", "cloud.replaced.action",
        function () { openTurnOff(); }, { "data-key": "attn-off" })));
    }
    return el("div.note.note-hl.cloud-attention", { role: "status" }, icon("alert"), el("div.cloud-note-body", children));
  }

  function kv(rows) {
    var dl = el("dl.kv.cloud-kv");
    rows.forEach(function (row) {
      if (!row) { return; }
      dl.appendChild(el("dt", { text: t(row[0]) }));
      var value = row[1];
      dl.appendChild(el("dd", value instanceof Node ? value : el("span.break", { text: value === null || value === undefined || value === "" ? "–" : String(value) })));
    });
    return dl;
  }

  function folderValue() {
    var parts = [el("span.break.mono", { text: status.folder || "–" })];
    if (status.folder_available === false) {
      parts.push(el("span.cloud-folder-missing", icon("alert", "icon-sm"),
        el("span", { text: t(status.server ? "cloud.server.offline" : "code.cloud_folder_unavailable") })));
    } else if (typeof status.folder_free_bytes === "number") {
      parts.push(el("span.muted.small", { text: t("cloud.free", { free: bytes(status.folder_free_bytes) }) }));
    }
    return el("span.cloud-folder", parts);
  }

  function nextValue() {
    if (status.paused) { return t("cloud.next_paused"); }
    if (status.mode === "manual") { return t("cloud.next_manual"); }
    if (typeof status.next_due_ms === "number") { return t("cloud.next_at", { when: QM.absTime(status.next_due_ms) }); }
    return null;
  }

  function frequencySelect() {
    var select = el("select.select.cloud-select", { "aria-label": t("cloud.frequency"), "data-key": "frequency" });
    MODES.forEach(function (mode) { select.appendChild(el("option", { value: mode, text: t("cloud.mode." + mode) })); });
    select.value = MODES.indexOf(status.mode) >= 0 ? status.mode : "hourly";
    select.addEventListener("change", function () {
      var mode = select.value;
      select.disabled = true;
      QM.api.cloud("POST", "frequency", { mode: mode }).then(function (doc) {
        QM.toast("ok", t("cloud.frequency_saved"));
        select.disabled = false;
        select.blur();
        setStatus(doc);
      }, function (error) {
        select.disabled = false;
        select.value = status.mode;
        QM.errorToast(error);
      });
    });
    return select;
  }

  function detailsCard(state) {
    if (state === "replaced") { return card("folder", "cloud.details", "cloud-wide", kv([[status.server ? "cloud.server.title" : "cloud.folder", folderValue()]])); }
    var copy = status.copy && typeof status.copy === "object" ? status.copy : null;
    return card("folder", "cloud.details", null, kv([
      [status.server ? "cloud.server.title" : "cloud.folder", folderValue()],
      status.account ? ["cloud.server.account", status.account] : null,
      ["cloud.frequency", frequencySelect()],
      ["cloud.last", typeof status.last_success_ms === "number" ? QM.absTime(status.last_success_ms) : t("cloud.last_none")],
      ["cloud.next", nextValue()],
      ["cloud.changes", t(status.changes_waiting ? "cloud.changes_yes" : "cloud.changes_no")],
      ["cloud.size", copy ? bytes(copy.bytes) : null],
      ["cloud.key_version", copy && typeof copy.epoch === "number" ? t("cloud.key_value", {
        epoch: copy.epoch, when: typeof status.epoch_since_ms === "number" ? QM.absTime(status.epoch_since_ms, false) : "–" }) : null],
      ["cloud.recovery.title", typeof status.recovery_set_at_ms === "number"
        ? t("cloud.recovery_set", { when: QM.absTime(status.recovery_set_at_ms, false) }) : null],
    ]));
  }

  function privacyCard() {
    return card("shield", "cloud.privacy.title", null,
      el("p.small.muted", { text: t(status.server ? "cloud.server.scope" : "cloud.privacy.line") }),
      status.rotation_pending ? el("div.cloud-gap", note("hl", "alert", t("cloud.privacy.pending"))) : null,
      status.compact_advised ? el("div.cloud-gap", note("", "info", t("cloud.compact_advised", { command: COMPACT_COMMAND }))) : null);
  }

  function recoveryCard() {
    return card("key", "cloud.recovery.title", null,
      el("p.small.muted", { text: t("cloud.recovery.line") }),
      status.recovery_pending ? el("div.cloud-gap", note("hl", "alert", t("cloud.recovery.pending"))) : null,
      el("div.cloud-actions",
        button("btn-secondary.btn-sm", "check", "cloud.recovery.test", function () { openTest(); }, { "data-key": "test" }),
        button("btn-ghost.btn-sm", "refresh", "cloud.recovery.replace", function () { openReplace(); },
          { disabled: !!status.paused, "data-key": "replace", title: status.paused ? t("code.cloud_paused") : null })));
  }

  function restoreCard(on) {
    var command = on && typeof status.restore_command === "string" && status.restore_command
      ? status.restore_command : "quotemem cloud restore --folder PATH";
    return card("download", "cloud.restore.title", on ? null : "cloud-wide",
      el("p.small.muted", { text: t(on && status.server ? "cloud.server.restore" : "cloud.restore.line") }),
      el("div.screen-cmd.cloud-cmd", el("span.break", { text: command }), QM.copyButton(command)),
      el("p.tiny.muted.cloud-restore-note", { text: t("cloud.restore.note") }));
  }

  function receiptsCard() {
    var receipts = Array.isArray(status.receipts) ? status.receipts.slice(0, 20) : [];
    var body;
    if (!receipts.length) {
      body = el("p.small.muted", { text: t("cloud.receipts_empty") });
    } else {
      body = el("ul.cloud-receipts");
      receipts.forEach(function (receipt) {
        if (!receipt || typeof receipt !== "object") { return; }
        var kind = typeof receipt.kind === "string" && QM.i18n.has("cloud.receipt." + receipt.kind) ? receipt.kind : null;
        body.appendChild(el("li.cloud-receipt",
          el("div.cloud-receipt-top", el("span.cloud-receipt-kind", { text: kind ? t("cloud.receipt." + kind) : String(receipt.kind || "") }),
            typeof receipt.at_ms === "number" ? el("span.tiny.muted", { text: QM.absTime(receipt.at_ms) }) : null),
          receiptLines(receipt).map(function (line) { return el("div.small.muted.break", { text: line }); })));
      });
    }
    return card("history", "cloud.receipts", "cloud-wide", body);
  }

  function dangerCard() {
    var turning = !!(status.running && status.running.kind === "turn_off");
    return el("section.card.danger-zone.cloud-wide",
      el("div.card-head", el("h2.card-title", icon("alert"), el("span", { text: t("settings.danger") }))),
      el("div.setting-row.cloud-danger-row", el("div.setting-text",
        el("div.setting-name", { text: t("cloud.off_action") }),
        el("div.setting-desc", { text: t("cloud.off_line") })),
        button("btn-danger-quiet.btn-sm", "trash", "cloud.off_action", function () { openTurnOff(); },
          { disabled: turning, "data-key": "off" })));
  }

  /* Actions ---------------------------------------------------------------------------------- */
  function approved(action, request) {
    return QM.api.cloud("POST", "approval", { action: action, request: request }).then(function (issued) {
      var remote = request.invite || (status && status.server);
      var code = window.prompt(t(remote ? "cloud.server.approve" : "cloud.approval.prompt", { reference: issued.reference }));
      if (code === null || !code.trim()) { return null; }
      return QM.api.cloud("POST", action, { approval_id: issued.approval_id, approval_code: code.trim() });
    });
  }

  function syncNow() {
    QM.api.cloud("POST", "sync", {}).then(function (answer) {
      if (answer && answer.queued) {
        /* Behind a running copy, or until the current wait ends. */
        QM.toast("ok", t(answer.running ? "cloud.sync_queued" : "cloud.sync_waits"));
      } else {
        QM.toast("ok", t("cloud.sync_started"));
      }
      load().then(schedule);
    }, function (error) { QM.errorToast(error); load(); });
  }

  function pauseOrResume(which) {
    approved(which, {}).then(function (doc) { if (doc) { setStatus(doc); } }, QM.errorToast);
  }

  function reupload() {
    approved("reupload", {}).then(function (doc) { if (doc) { setStatus(doc); schedule(); } },
      function (error) { QM.errorToast(error); });
  }

  /* Dialog parts ----------------------------------------------------------------------------- */
  function errorLine() { return el("div.cloud-error", { role: "alert", hidden: true }); }
  function showError(line, text) {
    line.hidden = !text;
    QM.clear(line);
    if (text) { line.appendChild(icon("alert", "icon-sm")); line.appendChild(el("span", { text: text })); }
  }

  function stepLabel(n) { return el("p.cloud-step", { text: t("cloud.setup.step", { n: n }) }); }

  /* The 24 words, numbered, in rows of four, as a sheet that also prints alone. */
  function wordSheet(words) {
    var list = el("ol.cloud-words", { "aria-label": t("cloud.setup.words_label") });
    words.forEach(function (word, index) {
      list.appendChild(el("li.cloud-word-item", el("span.cloud-word-n", { "aria-hidden": "true", text: String(index + 1) }),
        el("span.cloud-word", { text: String(word) })));
    });
    return el("div.cloud-sheet",
      el("h3.cloud-sheet-title", { text: t("cloud.setup.key_title") }),
      list,
      el("p.small.cloud-sheet-line", { text: t("cloud.setup.key_line1") }),
      el("p.small.cloud-sheet-line", { text: t("cloud.setup.key_line2") }));
  }

  function printSheet() {
    var body = document.body;
    function done() {
      body.classList.remove("cloud-printing");
      window.removeEventListener("afterprint", done);
    }
    body.classList.add("cloud-printing");
    window.addEventListener("afterprint", done);
    try { window.print(); } finally { setTimeout(done, 1000); }
  }

  /* The recovery key steps shared by setup and replacement: show the words, then type two of
     them back. `flow` gives the routes, the step numbers and what to do when it ends. */
  function keySteps(dlg, flow) {
    var pending = null;
    var expiry = null;

    function clearPending() {
      clearTimeout(expiry);
      expiry = null;
      pending = null;
    }

    function expired() {
      clearPending();
      flow.restart(t("cloud.setup.expired"));
    }

    function begin(answer) {
      if (!answer || !Array.isArray(answer.words) || !answer.setup_id) { return; }
      pending = answer;
      clearTimeout(expiry);
      var seconds = typeof answer.expires_in_s === "number" ? answer.expires_in_s : 900;
      expiry = setTimeout(expired, seconds * 1000);
      showWords();
    }

    function showWords() {
      var body = QM.clear(dlg.body), footer = QM.clear(dlg.footer);
      dlg.title.textContent = t(flow.title);
      if (flow.steps) { body.appendChild(stepLabel(flow.steps[0])); }
      body.appendChild(el("h3.cloud-dialog-sub", { text: t("cloud.setup.key_title") }));
      if (pending.path && pending.path.indexOf("https://") === 0) {
        body.appendChild(el("p.break", { text: t("cloud.server.keep", { locator: pending.path }) }));
      }
      if (flow.confirmRoute === "setup/confirm") {
        body.appendChild(el("p.small", { text: t("cloud.setup.outside") }));
      }
      body.appendChild(wordSheet(pending.words));
      var check = el("input", { type: "checkbox", "data-key": "written" });
      var next = button("btn-primary", null, "cloud.setup.next", function () { showConfirm(); }, { disabled: true });
      check.addEventListener("change", function () { next.disabled = !check.checked; });
      body.appendChild(el("label.cloud-check-row", check, el("span", { text: t("cloud.setup.written") })));
      footer.appendChild(button("btn-ghost.cloud-print", "print", "cloud.setup.print", printSheet));
      footer.appendChild(el("span.spacer"));
      if (flow.back) {
        footer.appendChild(button("btn-secondary", null, "cloud.setup.back", function () {
          cancelPending();
          flow.back();
        }));
      }
      footer.appendChild(next);
      requestAnimationFrame(function () {
        body.scrollTop = 0;
        check.focus({ preventScroll: true });
      });
    }

    function showConfirm() {
      var body = QM.clear(dlg.body), footer = QM.clear(dlg.footer);
      if (flow.steps) { body.appendChild(stepLabel(flow.steps[1])); }
      body.appendChild(el("h3.cloud-dialog-sub", { text: t("cloud.setup.confirm_title") }));
      body.appendChild(el("p.lead", { text: t("cloud.setup.confirm_line") }));
      var positions = Array.isArray(pending.confirm_positions) ? pending.confirm_positions.slice(0, 2) : [];
      var inputs = positions.map(function (position) {
        return el("input.input.cloud-word-input", { type: "text", autocomplete: "off", autocapitalize: "none",
          autocorrect: "off", spellcheck: "false", "data-position": String(position) });
      });
      var row = el("div.cloud-confirm");
      inputs.forEach(function (input, index) {
        row.appendChild(el("label.field", el("span.field-label", { text: t("cloud.setup.word_n", { n: positions[index] }) }), input));
      });
      body.appendChild(row);
      var error = errorLine();
      body.appendChild(error);
      var finish = button("btn-primary", "check", flow.finishKey, submit, { disabled: true });
      function sync() { finish.disabled = dlg.busy || inputs.some(function (input) { return !input.value.trim(); }); }
      inputs.forEach(function (input) {
        input.addEventListener("input", sync);
        input.addEventListener("keydown", function (event) {
          if (event.key === "Enter" && !finish.disabled) { event.preventDefault(); submit(); }
        });
      });
      footer.appendChild(el("span.spacer"));
      footer.appendChild(button("btn-secondary", null, "cloud.setup.back", function () { showWords(); }));
      footer.appendChild(finish);
      requestAnimationFrame(function () { if (inputs[0]) { inputs[0].focus(); } });

      function submit() {
        var answers = {};
        inputs.forEach(function (input) { answers[input.getAttribute("data-position")] = input.value.trim(); });
        dlg.setBusy(true);
        finish.disabled = true;
        showError(error, "");
        QM.api.cloud("POST", flow.confirmRoute, { setup_id: pending.setup_id, answers: answers }).then(function (doc) {
          dlg.setBusy(false);
          clearPending();
          flow.done(doc);
        }, function (failure) {
          dlg.setBusy(false);
          if (failure && failure.code === "cloud_setup_expired") { expired(); return; }
          var text = errorText(failure);
          var left = failure && failure.body ? failure.body.attempts_left : null;
          if (typeof left === "number") { text += " " + QM.tn("cloud.setup.tries_left", left); }
          showError(error, text);
          sync();
          if (inputs[0]) { inputs[0].select(); inputs[0].focus(); }
        });
      }
    }

    function cancelPending() {
      if (!pending) { return; }
      var id = pending.setup_id;
      clearPending();
      QM.api.cloud("POST", "setup/cancel", { setup_id: id }).then(null, function () { return null; });
    }

    return {
      begin: begin,
      pending: function () { return pending !== null; },
      cancel: cancelPending,
    };
  }

  /* Closing a dialog while words are shown asks first, and drops them. */
  function guardClose(dlg, steps) {
    var base = dlg.canClose;
    dlg.canClose = function () {
      if (!base()) { return false; }
      if (steps.pending() && !window.confirm(t("cloud.setup.cancel_confirm"))) { return false; }
      return true;
    };
  }

  /* Set up ----------------------------------------------------------------------------------- */
  function openSetup(remote) {
    var dlg = QM.dialog({ title: t("cloud.setup.title"), icon: "cloud", wide: true,
      onClose: function () { settingUp = false; steps.cancel(); clearTimeout(checkTimer); schedule(); } });
    settingUp = true;
    schedule();
    var chosen = { path: "", mode: "hourly" };
    var places = null;
    var checkTimer = null;
    var checkSeq = 0;
    var checked = null;
    var steps = keySteps(dlg, {
      title: "cloud.setup.title", steps: [2, 3], confirmRoute: "setup/confirm", finishKey: "cloud.setup.finish",
      back: function () { folderStep(null); },
      restart: function (why) { folderStep(why); },
      done: function (doc) {
        dlg.close();
        QM.toast("ok", t("cloud.setup.done"));
        setStatus(doc);
        schedule();
      },
    });
    guardClose(dlg, steps);

    if (!remote) QM.api.cloud("GET", "places").then(function (answer) {
      places = answer && Array.isArray(answer.places) ? answer.places : [];
      if (!steps.pending()) { renderPlaces(); }
    }, function () { places = []; renderPlaces(); });

    var placesBox = el("div.cloud-places", { role: "radiogroup", "aria-label": t("cloud.setup.places") });
    var pathInput = el("input.input.cloud-path", { type: "text", autocomplete: "off", spellcheck: "false",
      autocapitalize: "none", id: "cloud-path", "aria-describedby": "cloud-path-hint cloud-path-check" });
    var checkLine = el("div.cloud-check-line", { id: "cloud-path-check", "aria-live": "polite" });
    var modeSelect = el("select.select.cloud-select", { id: "cloud-mode" });
    MODES.forEach(function (mode) { modeSelect.appendChild(el("option", { value: mode, text: t("cloud.mode." + mode) })); });
    var nextBtn = button("btn-primary", null, "cloud.setup.next", startKey, { disabled: true });
    var stepError = errorLine();

    pathInput.addEventListener("input", function () {
      chosen.path = pathInput.value;
      Array.prototype.forEach.call(placesBox.querySelectorAll("input"), function (radio) {
        radio.checked = radio.value === pathInput.value;
      });
      if (remote) { nextBtn.disabled = !chosen.path.trim(); }
      else { queueCheck(350); }
    });
    pathInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !nextBtn.disabled) { event.preventDefault(); startKey(); }
    });
    modeSelect.addEventListener("change", function () { chosen.mode = modeSelect.value; });

    function renderPlaces() {
      QM.clear(placesBox);
      if (places === null) { placesBox.appendChild(QM.skeletonLines(2)); return; }
      if (!places.length) {
        placesBox.appendChild(el("p.small.muted", { text: t("cloud.setup.places_none") }));
        return;
      }
      places.forEach(function (place, index) {
        if (!place || typeof place.path !== "string") { return; }
        var radio = el("input", { type: "radio", name: "cloud-place", value: place.path, id: "cloud-place-" + index });
        radio.checked = place.path === chosen.path;
        radio.addEventListener("change", function () {
          if (!radio.checked) { return; }
          pathInput.value = place.path;
          chosen.path = place.path;
          queueCheck(0);
        });
        var kind = typeof place.kind === "string" && QM.i18n.has("cloud.place." + place.kind) ? t("cloud.place." + place.kind) : null;
        placesBox.appendChild(el("label.cloud-place", { "for": "cloud-place-" + index }, radio,
          el("span.cloud-place-text",
            el("span.cloud-place-name", el("span.break", { text: String(place.label || place.path) }), kind ? QM.chip(kind, "neutral", null) : null),
            el("span.cloud-place-path.mono.break", { text: place.path })),
          typeof place.free_bytes === "number" ? el("span.cloud-place-free.small.muted", { text: t("cloud.free", { free: bytes(place.free_bytes) }) }) : null));
      });
    }

    function queueCheck(delay) {
      clearTimeout(checkTimer);
      checked = null;
      nextBtn.disabled = true;
      var path = chosen.path.trim();
      if (!path) { QM.clear(checkLine); return; }
      QM.clear(checkLine).appendChild(el("span.cloud-check-state", el("span.spinner.cloud-spinner", { "aria-hidden": "true" }),
        el("span", { text: t("cloud.setup.checking") })));
      checkTimer = setTimeout(function () { runCheck(path); }, delay);
    }

    function runCheck(path) {
      var seq = ++checkSeq;
      QM.api.cloud("POST", "check-folder", { path: path }).then(function (result) {
        if (seq !== checkSeq) { return; }
        showCheck(path, result || {});
      }, function (error) {
        if (seq !== checkSeq) { return; }
        showCheck(path, { ok: false, code: error && error.code, message: errorText(error) });
      });
    }

    function showCheck(path, result) {
      QM.clear(checkLine);
      checked = result.ok === true ? path : null;
      nextBtn.disabled = checked === null;
      if (result.ok === true) {
        checkLine.appendChild(el("span.cloud-check-state.cloud-check-ok", icon("check", "icon-sm"),
          el("span", { text: t("cloud.setup.check_ok", { free: bytes(result.free_bytes) }) })));
      } else {
        var code = typeof result.code === "string" ? result.code : "";
        checkLine.appendChild(el("span.cloud-check-state.cloud-check-bad", icon("alert", "icon-sm"),
          el("span", { text: QM.i18n.has("code." + code) ? t("code." + code) : String(result.message || code) })));
      }
      var warnings = Array.isArray(result.warnings) ? result.warnings : [];
      ["same_disk", "cloud_drive"].forEach(function (warning) {
        if (warnings.indexOf(warning) >= 0) { checkLine.appendChild(note("hl", "info", t("cloud.setup." + warning))); }
      });
    }

    function folderStep(why) {
      var body = QM.clear(dlg.body), footer = QM.clear(dlg.footer);
      dlg.title.textContent = t("cloud.setup.title");
      body.appendChild(stepLabel(1));
      body.appendChild(el("h3.cloud-dialog-sub", { text: t(remote ? "cloud.server.use" : "cloud.setup.folder_title") }));
      if (why) { body.appendChild(note("hl", "alert", why)); }
      if (!remote) {
        body.appendChild(el("div.field", el("span.field-label", { text: t("cloud.setup.places") }), placesBox));
        renderPlaces();
      } else { pathInput.type = "password"; }
      pathInput.value = chosen.path;
      body.appendChild(el("div.field", el("label.field-label", { "for": "cloud-path", text: t(remote ? "cloud.server.invite" : "cloud.setup.path_label") }), pathInput,
        el("span.field-hint", { id: "cloud-path-hint", text: t(remote ? "cloud.server.hint" : "cloud.setup.path_hint") }), checkLine));
      modeSelect.value = chosen.mode;
      body.appendChild(el("div.field", el("label.field-label", { "for": "cloud-mode", text: t("cloud.setup.frequency") }), modeSelect));
      body.appendChild(stepError);
      showError(stepError, "");
      footer.appendChild(el("span.spacer"));
      footer.appendChild(button("btn-secondary", null, "common.cancel", function () { if (dlg.canClose()) { dlg.close(); } }));
      footer.appendChild(nextBtn);
      if (remote) { nextBtn.disabled = !chosen.path.trim(); }
      else if (chosen.path.trim()) { queueCheck(0); }
      requestAnimationFrame(function () { pathInput.focus(); });
    }

    function startKey() {
      if (!remote && (checked === null || checked !== chosen.path.trim())) { return; }
      dlg.setBusy(true);
      nextBtn.disabled = true;
      approved("setup", remote ? { invite: chosen.path.trim(), mode: chosen.mode } : { path: checked, mode: chosen.mode }).then(function (answer) {
        dlg.setBusy(false);
        nextBtn.disabled = false;
        if (answer) { steps.begin(answer); }
      }, function (error) {
        dlg.setBusy(false);
        nextBtn.disabled = false;
        showError(stepError, errorText(error));
      });
    }

    folderStep(null);
  }

  /* Recovery key: test and replace ----------------------------------------------------------- */
  function openTest() {
    var dlg = QM.dialog({ title: t("cloud.recovery.test_title"), icon: "key" });
    var area = el("textarea.textarea.cloud-words-input", { id: "cloud-test-words", rows: "4", autocomplete: "off",
      autocapitalize: "none", autocorrect: "off", spellcheck: "false" });
    var result = el("div.cloud-test-result", { "aria-live": "polite" });
    var check = button("btn-primary", "check", "cloud.recovery.check", run, { disabled: true });
    area.addEventListener("input", function () { check.disabled = dlg.busy || !area.value.trim(); QM.clear(result); });
    dlg.body.appendChild(el("p.lead", { text: t("cloud.recovery.test_line") }));
    dlg.body.appendChild(el("div.field", el("label.field-label", { "for": "cloud-test-words", text: t("cloud.recovery.words_label") }), area));
    dlg.body.appendChild(result);
    dlg.footer.appendChild(button("btn-secondary", null, "common.close", function () { dlg.close(); }));
    dlg.footer.appendChild(check);
    requestAnimationFrame(function () { area.focus(); });

    function run() {
      var words = area.value;
      dlg.setBusy(true);
      check.disabled = true;
      QM.clear(result);
      QM.api.cloud("POST", "recovery/verify", { words: words }).then(function (answer) {
        dlg.setBusy(false);
        check.disabled = false;
        var when = answer && typeof answer.taken_at_ms === "number" ? " (" + QM.absTime(answer.taken_at_ms) + ")" : "";
        result.appendChild(el("div.note.cloud-note-ok", icon("check"),
          el("span", { text: t("cloud.recovery.ok", { folder: (status && status.folder) || "–" }) + when })));
      }, function (error) {
        dlg.setBusy(false);
        check.disabled = false;
        var text = errorText(error);
        var position = error && error.body ? error.body.position : null;
        if (typeof position === "number") { text += " " + t("cloud.recovery.position", { n: position }); }
        result.appendChild(note("danger", "alert", text));
      });
    }
  }

  function openReplace() {
    var dlg = QM.dialog({ title: t("cloud.recovery.replace_title"), icon: "key", wide: true,
      onClose: function () { settingUp = false; steps.cancel(); schedule(); } });
    settingUp = true;
    var steps = keySteps(dlg, {
      title: "cloud.recovery.replace_title", steps: null, confirmRoute: "recovery/confirm",
      finishKey: "cloud.recovery.replace", back: null,
      restart: function (why) { intro(why); },
      done: function (doc) {
        dlg.close();
        QM.toast("ok", t("cloud.recovery.replaced"));
        setStatus(doc);
        schedule();
      },
    });
    guardClose(dlg, steps);

    function intro(why) {
      var body = QM.clear(dlg.body), footer = QM.clear(dlg.footer);
      if (why) { body.appendChild(note("hl", "alert", why)); }
      body.appendChild(el("p.lead", { text: t("cloud.recovery.replace_line") }));
      var error = errorLine();
      body.appendChild(error);
      var next = button("btn-primary", null, "cloud.setup.next", function () {
        dlg.setBusy(true);
        next.disabled = true;
        approved("recovery", {}).then(function (answer) {
          dlg.setBusy(false);
          next.disabled = false;
          if (answer) { steps.begin(answer); }
        }, function (failure) {
          dlg.setBusy(false);
          next.disabled = false;
          showError(error, errorText(failure));
        });
      });
      footer.appendChild(button("btn-secondary", null, "common.cancel", function () { dlg.close(); }));
      footer.appendChild(next);
      requestAnimationFrame(function () { next.focus(); });
    }
    intro(null);
  }

  /* Turn off --------------------------------------------------------------------------------- */
  function openTurnOff() {
    var keep = keepRequired(status);
    var dlg = QM.dialog({ title: t("cloud.turnoff.title"), icon: "alert", tone: "danger" });
    dlg.body.appendChild(el("p.lead", { text: t(keep ? "cloud.turnoff.line_keep" : "cloud.turnoff.line", { folder: (status && status.folder) || "–" }) }));
    var box = el("input", { type: "checkbox" });
    if (keep) {
      dlg.body.appendChild(el("label.cloud-check-row", box, el("span", { text: t("cloud.turnoff.keep") })));
    }
    var error = errorLine();
    dlg.body.appendChild(error);
    var confirm = button("btn-danger", "cloud-off", "cloud.turnoff.confirm", function () {
      dlg.setBusy(true);
      confirm.disabled = true;
      approved("disable", { confirm: "turn off", keep_copy: keep && box.checked }).then(function (doc) {
        dlg.setBusy(false);
        confirm.disabled = keep && !box.checked;
        if (!doc) { return; }
        turningOff = true;
        dlg.close();
        setStatus(doc);
        schedule();
      }, function (failure) {
        dlg.setBusy(false);
        confirm.disabled = keep && !box.checked;
        showError(error, errorText(failure));
      });
    }, { disabled: keep });
    box.addEventListener("change", function () { confirm.disabled = !box.checked; });
    dlg.footer.appendChild(button("btn-secondary", null, "common.cancel", function () { dlg.close(); }));
    dlg.footer.appendChild(confirm);
  }
})();
