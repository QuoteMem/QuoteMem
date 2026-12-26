/* QuoteMem console: the privacy data that Off only hides, and its removal for good. Rows of the
   group Privacy data of Settings: QM.keptRows(item) gives them while the setting is at Off.

   The service holds the state (agent/privacy_removal.py) and this page shows it: look at what is
   stored, read the list, confirm, follow the work, stop it or let it go on, and read what was
   done. Nothing here ever holds a value: the list shows each memory with its marks. The work
   goes on without the page. */
(function () {
  "use strict";
  var QM = window.QM;
  var el = QM.el, icon = QM.icon, t = QM.t, tn = QM.tn;
  var MARK = /(\[redacted (?:credential|email|phone)\]|\u2588+\**)/;
  var POLL_MS = 1000;
  var panel = null; // the one node of the rows, kept when Settings is drawn again
  var said = null; // says a new state to a screen reader, not each count of a running one
  var state = null, busy = false, shown = "", toldState = "", timer = null;

  function visible() { return !!panel && document.body.contains(panel) && !panel.closest("[hidden]"); }
  function moving() { return !!state && (state.state === "looking" || state.state === "removing"); }

  function take(doc) {
    var was = state && state.state;
    state = doc;
    busy = false;
    draw();
    clearTimeout(timer);
    if (moving()) { timer = setTimeout(load, POLL_MS); }
    if (doc.state === "done" && was === "removing") { QM.emit("memories-changed"); }
    return doc;
  }
  function load() {
    if (!visible()) { return Promise.resolve(null); }
    return QM.api.removeKept("status").then(take, function (error) {
      // A service that restarts comes back to its removal; one without this route has none.
      if (error && error.status === 404) { state = null; draw(); return; }
      if (moving()) { clearTimeout(timer); timer = setTimeout(load, 4 * POLL_MS); }
    });
  }
  function act(action, body, failed) {
    if (busy) { return Promise.resolve(null); }
    busy = true;
    draw();
    return QM.api.removeKept(action, body).then(take, function (error) {
      busy = false;
      QM.errorToast(error, failed || "kept.failed");
      load();
      return null;
    });
  }

  function button(cls, name, key, onClick) {
    return el("button.btn." + cls, { type: "button", "data-keep": "kept:" + name, "aria-disabled": busy ? "true" : null,
      on: { click: function () { if (!busy) { onClick(); } } } }, el("span", { text: t("kept." + key) }));
  }
  function line(text, cls) { return el("p" + (cls || ""), { text: text }); }
  function sum(counts) {
    return Object.keys(counts || {}).reduce(function (total, key) { return total + counts[key]; }, 0);
  }
  function units(counts) {
    return t("kept.units", { memories: tn("kept.memories", counts.memory || 0), messages: tn("kept.messages", counts.message || 0) });
  }
  function values(found) {
    return ["secret", "email", "phone"].filter(function (group) { return found[group]; })
      .map(function (group) { return tn("kept." + group, found[group]); }).join(t("kept.and"));
  }
  function names(users, after) {
    return users.map(function (id, at) { return QM.userName(id) + (after ? after(at) : ""); }).join(t("kept.and"));
  }
  function also(look) {
    return [look.counts.fact ? tn("kept.also.facts", look.counts.fact) : null, t("kept.also.notes"),
      look.names ? tn("kept.also.models", look.names) : null, t("kept.also.searched")].filter(Boolean).join(t("kept.dot"));
  }

  /* What must end before a user's part: who, why, and what helps. */
  function waits(list) {
    return list.map(function (wait) {
      var text = t("kept.wait." + wait.why, { user: QM.userName(wait.user) });
      if (wait.why === "forget") text += " " + t("kept.deletes");
      return el("div.note.set-note", icon("info"), el("span", { text: text }));
    });
  }

  // Looking ----------------------------------------------------------------------------------
  function found(look) {
    var nothing = !sum(look.counts) && !look.names && !look.registered;
    var named = look.named.length ? line(t("kept.named", { names: look.named.join(t("kept.and")) }), ".small.muted") : null;
    if (nothing) { return [line(t("kept.nothing"), ".kept-lead"), named, el("div.form-actions", button("btn-secondary.btn-sm", "look", "again", again))]; }
    var cloud = (QM.state.overview && QM.state.overview.cloud) || {};
    var parts = [
      look.changed ? line(t("kept.changed"), ".kept-ask") : null,
      line(sum(look.values) ? t("kept.found", { units: units(look.counts), values: values(look.values) }) : t("kept.found_none"), ".kept-lead"),
      look.registered ? line(tn("kept.registered", look.registered), ".small.muted") : null,
      look.users.length > 1 ? line(t("kept.users", { users: names(
        look.users.map(function (row) { return row.user; }), function (at) { return " " + QM.number(look.users[at].memories); }
      ) }), ".small.muted") : null,
      look.counts.memory ? el("div", button("btn-secondary.btn-sm", "list", "list", function () { showList(look); })) : null,
      line(t("kept.also", { what: also(look) }), ".small.muted"),
      named,
    ].concat(waits(look.waits), [
      state.blocked ? el("div.note.note-danger.set-note", icon("alert"), el("span", { text: t("kept.blocked." + state.blocked) })) : null,
      cloud.enabled ? line(t(cloud.state === "paused" ? "kept.cloud_paused" : "kept.cloud_on"), ".small.muted") : null,
      el("div.form-actions", button("btn-secondary.btn-sm", "look", "again", again),
        state.blocked ? null : button("btn-danger.btn-sm", "remove", "remove", function () { ask(look); })),
    ]);
    return parts;
  }
  function again() { act("look", {}); }

  /* The memories as they will read, a page at a time. */
  function showList(look) {
    var dlg = QM.dialog({ title: t("kept.list_title"), icon: "shield", wide: true });
    var rows = el("ul.kept-list"), at = 0, size = 50, total = 0, reading = false;
    var place = el("span.kept-place.small.muted", { role: "status" });
    // At an end the button stays in the tab order, so the focus is not lost with it.
    function turn(key, by) {
      return el("button.btn.btn-secondary.btn-sm", { type: "button", on: { click: function () { read(at + by); } } }, el("span", { text: t(key) }));
    }
    var back = turn("kept.previous", -size), next = turn("kept.next", size);
    function read(start) {
      if (reading || start < 0 || (start && start >= total)) { return; }
      reading = true;
      QM.api.removeKept("list", { look: look.id, start: start }).then(function (page) {
        reading = false;
        at = page.start;
        total = page.total;
        QM.clear(rows);
        page.memories.forEach(function (memory) {
          rows.appendChild(el("li", look.users.length > 1 ? el("span.tiny.muted", { text: QM.userName(memory.user) }) : null, marked(memory.text)));
        });
        place.textContent = t("kept.page", { from: QM.number(at + 1), to: QM.number(at + page.memories.length), n: QM.number(page.total) });
        back.setAttribute("aria-disabled", String(at === 0));
        next.setAttribute("aria-disabled", String(at + size >= total));
        dlg.body.scrollTop = 0;
      }, function (error) { dlg.close(); QM.errorToast(error, "kept.failed"); load(); });
    }
    dlg.body.appendChild(el("p.small.muted", { text: t("kept.list_line") }));
    dlg.body.appendChild(rows);
    dlg.footer.appendChild(place);
    dlg.footer.appendChild(back);
    dlg.footer.appendChild(next);
    read(0);
  }
  function marked(text) {
    var node = el("p");
    text.split(MARK).forEach(function (part, index) {
      if (part) { node.appendChild(index % 2 ? el("mark.kept-mark", { text: part }) : document.createTextNode(part)); }
    });
    return node;
  }

  function ask(look) {
    var cloud = (QM.state.overview && QM.state.overview.cloud) || {};
    var dlg = QM.dialog({ title: t("kept.ask.title"), icon: "shield", tone: "warn" });
    var cancel = el("button.btn.btn-secondary", { type: "button", on: { click: function () { dlg.close(); } } }, el("span", { text: t("common.cancel") }));
    var go = el("button.btn.btn-danger", { type: "button", on: { click: function () {
      go.disabled = cancel.disabled = true;
      dlg.setBusy(true);
      act("confirm", { look: look.id }).then(function () { dlg.setBusy(false); dlg.close(); focusOn("kept:remove"); });
    } } }, el("span", { text: t("kept.ask.button") }));
    dlg.body.appendChild(el("p.lead", { text: t("kept.ask.what", { units: units(look.counts) }) }));
    dlg.body.appendChild(line(t("kept.also", { what: also(look) })));
    dlg.body.appendChild(el("p", el("strong", { text: t("kept.ask.undone") }), " " + t("kept.ask.no_copy")));
    waits(look.waits.filter(function (wait) { return wait.why === "forget"; }))
      .forEach(function (note) { dlg.body.appendChild(note); });
    dlg.body.appendChild(line(t("kept.ask.short")));
    dlg.body.appendChild(line(t("kept.ask.time")));
    dlg.body.appendChild(el("p", el("strong", { text: t("kept.ask.not_reached") }), " " + t("kept.ask.places")));
    if (cloud.enabled) { dlg.body.appendChild(line(t(cloud.state === "paused" ? "kept.cloud_paused" : "kept.cloud_on"))); }
    dlg.footer.appendChild(cancel);
    dlg.footer.appendChild(go);
    requestAnimationFrame(function () { cancel.focus(); }); // the safe answer is the one at hand
  }

  // Removing ---------------------------------------------------------------------------------
  function progress(job) {
    var done = sum(job.done), all = sum(job.counts);
    var text = done < all || !all || job.waiting.length
      ? t("kept.removing", { done: QM.number(done), n: QM.number(all) }) : t("kept.proving");
    return [line(text, ".kept-lead"),
      el("progress.kept-progress", { max: String(all || 1), value: String(done), "aria-label": t("kept.removing_label") })]
      .concat(waits(job.waiting), [el("div.form-actions", button("btn-secondary.btn-sm", "stop", "stop", function () { act("stop", {}); }))]);
  }
  /* The service keeps only the code of what failed, never its words. */
  function failure(error) { return QM.faultText([error.code]) + " " + QM.errorCode(error); }
  /* A removal that does not go on by itself: why, and the two ways from here. */
  function halted(job) {
    var why = [];
    if (state.state === "stopped") { why.push(line(t("kept.stopped", { done: QM.number(sum(job.done)), n: QM.number(sum(job.counts)) }), ".kept-lead")); }
    if (state.state === "failed") {
      why.push(line(t(job.tries >= 3 ? "kept.failed_often" : "kept.failed_once"), ".kept-lead"));
      if (state.error) { why.push(line(failure(state.error), ".small.muted")); }
    }
    if (state.state === "incomplete") {
      why.push(line(t("kept.incomplete"), ".kept-lead"));
      job.places.forEach(function (place) { why.push(line(t("kept.place." + place.kind, { file: place.file || "" }))); });
      if (job.not_done_for.length) { why.push(line(t("kept.not_done_for", { users: names(job.not_done_for) }))); }
    }
    return why.concat([line(t("kept.stays"), ".small.muted"),
      el("div.form-actions", button("btn-secondary.btn-sm", "end", "end", function () { act("end", {}); }),
        button("btn-primary.btn-sm", "resume", state.state === "stopped" ? "resume" : "retry", function () { act("resume", {}); }))]);
  }
  function done(result) {
    return [el("p.kept-lead", icon("check"), el("span", { text: t("kept.done", { units: units(result.counts), date: QM.absTime(result.at_ms) }) })),
      line(t("kept.proved", { files: tn("kept.files", result.files) })),
      result.inside ? line(tn("kept.inside", result.inside) + " " + t("kept.visible"),
        ".small.muted") : null,
      result.short ? line(tn("kept.short", result.short), ".small.muted") : null,
      result.logs.length ? line(t("kept.logs", { files: result.logs.join(t("kept.and")) }), ".small.muted") : null,
      QM.state.overview && QM.state.overview.cloud && QM.state.overview.cloud.enabled ? line(t("kept.cloud_done"), ".small.muted") : null,
      line(t("kept.done_tools"), ".small.muted"),
      result.counts.forgotten ? line(t("kept.done_forgets"), ".small.muted") : null,
      el("div.form-actions", button("btn-secondary.btn-sm", "look", "again", again))];
  }

  // The rows ---------------------------------------------------------------------------------
  function body() {
    if (state.job) { return el("div.set-form", state.state === "removing" ? progress(state.job) : halted(state.job)); }
    if (state.state === "looking") {
      return el("div.set-form", line(t("kept.looking"), ".kept-lead"), el("progress.kept-progress", { "aria-label": t("kept.looking") }),
        el("div.form-actions", button("btn-secondary.btn-sm", "stop", "stop", function () { act("stop", {}); })));
    }
    if (state.look) { return el("div.set-form", found(state.look)); }
    if (state.result) { return el("div.set-form", done(state.result)); }
    return null;
  }
  function draw() {
    if (!panel) { return; }
    var sig = JSON.stringify([state, busy, QM.i18n.lang, QM.state.overview && QM.state.overview.cloud, QM.state.users]);
    if (sig === shown) { return; }
    shown = sig;
    var active = document.activeElement;
    var at = active && panel.contains(active) ? active.getAttribute("data-keep") || "" : null;
    QM.clear(panel).appendChild(said);
    if (state) {
      var open = body();
      panel.appendChild(el("div.setting-row", el("div.setting-text", el("div.setting-name", { text: t("kept.name") }),
        el("div.setting-desc", { text: t(state.held ? "kept.line_held" : "kept.line") })),
        open ? null : button("btn-secondary.btn-sm", "look", "look", again)));
      if (state.error && !state.job) { panel.appendChild(el("div.note.note-danger.set-note", icon("alert"), el("span", { text: failure(state.error) }))); }
      if (open) { panel.appendChild(open); }
      var lead = panel.querySelector(".kept-lead");
      if (state.state !== toldState) { toldState = state.state; said.textContent = lead ? lead.textContent : ""; }
    }
    if (at === null) { return; }
    focusOn(at);
  }
  /* The button `at`, or where it has gone the one that leads on. */
  function focusOn(at) {
    var all = Array.prototype.slice.call(panel.querySelectorAll("[data-keep]"));
    var next = all.filter(function (node) { return node.getAttribute("data-keep") === at; })[0]
      || panel.querySelector(".btn-primary") || all[0];
    if (next) { next.focus({ preventScroll: true }); }
  }

  QM.keptRows = function (item) {
    if (!item || item.value !== "off") { return null; }
    if (!panel) {
      panel = el("div.kept-rows", { role: "group" });
      said = el("span.sr-only", { role: "status" });
      QM.on("lang", draw);
      QM.on("users", draw);
      QM.on("overview", draw);
    }
    panel.setAttribute("aria-label", t("kept.name"));
    draw();
    setTimeout(load, 0); // once the rows are in the page
    return panel;
  };
})();
