/* Held Add items. Only the location of the message is shown. No memory or quote reads. */
(function () {
  "use strict";
  var QM = window.QM, el = QM.el, t = QM.t, tn = QM.tn;

  function isHeld(item) { return item && item.reason_code === "possible_restatement"; }
  function locationOf(item) {
    var ms = item.said_at_ms;
    // A handle stands on its own. Older responses used an explicit empty label
    // to signal that there was no session to open.
    var noSession = item.session_id === null ||
      (typeof item.session_id === "string" && !item.session_id.trim());
    return {
      ref: typeof item.item_ref === "string" && item.item_ref.trim() ? item.item_ref : null,
      tool: typeof item.tool === "string" ? item.tool : null,
      time: Number.isSafeInteger(ms) && Math.abs(ms) <= 8640000000000000 ? ms : null,
      conversation: !noSession && typeof item.conversation === "string" && item.conversation.trim()
        ? item.conversation : null,
      position: Number.isSafeInteger(item.position) && item.position >= 0 ? item.position : null,
    };
  }

  /* An HTTP success alone is never a storage receipt. A confirmation consumes the reference,
     including when the new Add is declined or unresolved. */
  function outcome(action, res) {
    if (!res || (res.success !== undefined && res.success !== true) ||
        res.status === "failed" || res.status === "error" || res.error) { return "failed"; }
    if (action === "drop") { return res.status === "dropped" ? "dropped" : "unknown"; }
    var agent = res.agent || {}, counts = res.outcome;
    if (res.status === "pending" || agent.status === "pending") { return "pending"; }
    if (agent.status === "failed" || agent.status === "deleted" || agent.status === "error") { return "failed"; }
    if (Array.isArray(agent.items) && agent.items.some(isHeld)) { return "held"; }
    if (agent.status && agent.status !== "stored" && agent.status !== "partial") { return "unknown"; }
    if (!counts || typeof counts !== "object") { return "unknown"; }
    var categories = ["added", "corrected", "supplemented", "rejected", "unresolved", "unchanged"];
    if (categories.some(function (key) {
      return counts[key] !== undefined && (!Number.isSafeInteger(counts[key]) || counts[key] < 0);
    })) { return "unknown"; }
    if (counts.added || counts.corrected || counts.supplemented) {
      return counts.rejected || counts.unresolved || agent.status === "partial" ? "partial" : "saved";
    }
    if (counts.rejected) { return "refused"; }
    if (counts.unresolved) { return "unresolved"; }
    return counts.unchanged ? "unchanged" : "unknown";
  }

  function failure(error) {
    if (!error || !error.status) { return "network"; }
    if (error.status === 403 || error.status === 404 || error.status === 410 ||
        (error.status === 422 && error.code === "operation_conflict")) { return "unavailable"; }
    return "failed";
  }

  function describe(place) {
    var parts = [];
    if (place.tool) { parts.push(t("held.from", { tool: QM.agentName(place.tool) })); }
    if (place.time !== null) { parts.push(QM.absTime(place.time)); }
    if (place.position !== null) { parts.push(t("held.message", { n: QM.number(place.position + 1) })); }
    return el("div.held-place",
      parts.length ? el("div", { text: parts.join(" · ") }) : null,
      place.conversation ? el("div.held-session.tiny.muted",
        el("bdi", { text: t("held.conversation", { id: place.conversation.slice(0, 10) }) }),
        QM.copyButton(place.conversation, "held.copy")) : null);
  }

  /* A dialog can close and reopen before a response. Only outstanding calls are shared. */
  var running = new Map(), latest = 0;
  function key(user, ref) { return JSON.stringify([user, ref]); }
  function current(user) { return user === (QM.state.user || QM.state.defaultUser); }

  /* Older services lack the listing. Remember only that capability for this page,
     sharing the first probe across rapid navigation. A transient failure can retry. */
  var supported = null, probing = null;
  async function count(user) {
    if (probing) { await probing; }
    if (supported === false) { return 0; }
    var request = QM.api.heldItems(user, 1, 0).then(function (page) {
      supported = true;
      return page.total;
    }, function (error) {
      if (error && error.status === 404) { supported = false; }
      return 0;
    });
    if (supported === null) { probing = request; }
    try { return await request; }
    finally { if (probing === request) { probing = null; } }
  }

  async function readAll(user) {
    var places = new Map(), offset = 0;
    while (true) {
      var page = await QM.api.heldItems(user, 100, offset);
      if (!Array.isArray(page.items) || !Number.isSafeInteger(page.total) || page.total < 0) {
        throw new Error("Invalid listing");
      }
      page.items.forEach(function (item) {
        if (!isHeld(item)) { return; }
        var place = locationOf(item);
        if (place.ref) { places.set(place.ref, place); }
      });
      if (page.next_offset === null) {
        if (places.size !== page.total) { throw new Error("Listing changed"); }
        return places;
      }
      if (!Number.isSafeInteger(page.next_offset) || page.next_offset <= offset ||
          page.next_offset >= page.total || !page.items.length) { throw new Error("Invalid offset"); }
      offset = page.next_offset;
    }
  }

  function button(style, label, click) {
    return el("button.btn.btn-sm." + style, { type: "button", text: t(label), on: { click: click } });
  }

  function review(d, user, items) {
    var all = !items, rows = [], active = true, generation = 0;
    var observed = new Set();
    var why = el("p"), hint = el("p.small.muted", { text: t("held.close") });
    var bulk = button("btn-ghost", "held.all", leaveAll);
    var message = el("p.small", { role: "status" });
    var list = el("div.items.held-list");
    var context = el("p.small.muted", { text: t("held.hidden"), hidden: true });
    var head = el("div.held-intro", why, context, hint, bulk, message);
    d.body.appendChild(head);
    d.body.appendChild(list);
    bulk.hidden = true;

    function open() { return active && current(user) && !d.backdrop.classList.contains("out"); }
    function waiting() { return rows.filter(function (row) { return row.state === "ready"; }); }
    function update() {
      var left = waiting();
      var busy = rows.filter(function (row) { return row.state === "busy"; }).length;
      bulk.hidden = left.length + busy < 2;
      bulk.disabled = !!busy;
      hint.hidden = why.hidden = !left.length && !busy;
      if (left.length + busy < rows.length) { why.textContent = t("held.remaining"); }
      context.hidden = !rows.some(function (row) { return row.source && row.state !== "done"; });
      list.hidden = !rows.length;
    }
    function focusNext(after) {
      if (!open()) { return; }
      var first = rows.slice(rows.indexOf(after) + 1).find(function (row) { return row.state === "ready"; }) || waiting()[0];
      var target = first ? first.drop : d.footer.lastChild;
      if (target) { target.focus(); }
    }
    function finish(row, text) {
      row.state = "done";
      row.actions.hidden = true;
      row.status.textContent = text;
      row.ref = null;
    }
    function add(place) {
      var row = { ref: place.ref, state: "ready" };
      row.drop = button("btn-ghost", "held.drop", function () { decide(row, "drop"); });
      if (!rows.length && place.ref) { row.drop.autofocus = true; }
      row.confirm = button("btn-secondary", "held.confirm", function () { decide(row, "confirm"); });
      row.actions = el("div.held-actions", row.drop, QM.phone ? el("span.small.muted", { text: t("phone.save") }) : row.confirm);
      if (place.conversation && place.position !== null) {
        var target = { conversation: place.conversation, position: place.position };
        row.source = el("button.link-btn.held-context", { type: "button", text: t("held.context"),
          on: { click: function () {
            if (!open() || row.state !== "ready") { return; }
            d.close();
            QM.openSource(target);
          } } });
        row.actions.appendChild(row.source);
      }
      row.status = el("div.held-result.small", { role: "status", tabindex: "-1" });
      var number = QM.number(rows.length + 1);
      var placeNode = describe(place);
      list.appendChild(el("div.item", { role: "group", "aria-label": placeNode.textContent || number },
        el("span.held-index", { text: number }),
        el("div.item-body", placeNode, row.actions, row.status)));
      rows.push(row);
      if (!place.ref) { finish(row, t("held.unavailable")); return; }
      var call = running.get(key(user, place.ref));
      if (call) {
        busy(row);
        if (!observed.has(call)) {
          observed.add(call);
          call.then(function () { observed.delete(call); if (open()) { refresh(); } });
        }
      }
    }
    function busy(row) {
      row.state = "busy";
      row.status.textContent = t("held.working");
      if (row.actions.contains(document.activeElement)) { row.status.focus(); }
      row.drop.disabled = row.confirm.disabled = true;
      if (row.source) { row.source.disabled = true; }
    }
    function fill(places) {
      why.textContent = places.length ? tn("held.why", places.length) : "";
      message.textContent = places.length ? "" : t("held.empty");
      places.forEach(add);
      update();
    }

    async function refresh() {
      var read = ++generation, countRead = ++latest;
      try {
        if (!open()) {
          var page = await QM.api.heldItems(user, 1, 0);
          if (current(user) && countRead === latest) { QM.emit("held-count", { user: user, total: page.total }); }
          return;
        }
        var places = await readAll(user);
        if (current(user) && countRead === latest) { QM.emit("held-count", { user: user, total: places.size }); }
        if (!open() || read !== generation) { return; }
        rows.forEach(function (row) {
          if (row.state === "done" || running.has(key(user, row.ref))) { return; }
          if (!places.has(row.ref)) { finish(row, t("held.unavailable")); }
          else if (row.state === "busy") {
            row.state = "ready";
            row.drop.disabled = row.confirm.disabled = false;
            if (row.source) { row.source.disabled = false; }
            row.status.textContent = "";
          }
        });
        update();
      } catch (error) {
        if (open() && read === generation) {
          message.textContent = t("held.loadFailed");
          rows.forEach(function (row) {
            if (row.state === "busy" && !running.has(key(user, row.ref))) { finish(row, t("held.unknown")); }
          });
          update();
        }
      }
    }

    async function decide(row, action) {
      if (!open() || row.state !== "ready" || running.has(key(user, row.ref))) { return; }
      busy(row);
      update();
      var id = key(user, row.ref);
      var call = QM.api.addReview(user, row.ref, action).then(function (res) {
        var state = outcome(action, res);
        return state === "partial" ? t("held.partial", { summary: QM.addSummary(res.outcome) }) : t("held." + state);
      }, function (error) { return t("held." + failure(error)); });
      running.set(id, call);
      var text = await call;
      running.delete(id);
      if (open()) {
        finish(row, text);
        update();
        if (document.activeElement === row.status) { focusNext(row); }
      } else if (current(user)) { QM.toast("info", text); }
      if (action === "confirm" && current(user)) {
        // refresh() below already reads the latest count, even if the dialog closed.
        QM.emit("memories-changed", { skipHeldRead: true });
        QM.refreshOverview();
      }
      await refresh();
    }

    /* Drop only the references the viewer saw. Never fold newer arrivals into this choice.
       A mixed response gives totals, never the identity of an unavailable row. */
    async function dropBatches(refs) {
      var dropped = 0, used = 0;
      for (var start = 0; start < refs.length; start += 100) {
        var chunk = refs.slice(start, start + 100);
        var res = await QM.api.addReview(user, chunk, "drop");
        if (!res || res.status !== "dropped" || !Number.isSafeInteger(res.dropped) ||
            !Number.isSafeInteger(res.unavailable) || res.dropped < 0 || res.unavailable < 0 ||
            res.dropped + res.unavailable !== chunk.length) { return null; }
        dropped += res.dropped;
        used += res.unavailable;
        if (start + chunk.length < refs.length) { await QM.api.heldItems(user, 1, 0); }
      }
      return { dropped: dropped, used: used };
    }

    async function leaveAll() {
      var rest = waiting();
      var ids = rest.map(function (row) { return key(user, row.ref); });
      if (!open() || rest.length < 2 || bulk.disabled || ids.some(function (id) { return running.has(id); })) { return; }
      message.tabIndex = -1;
      message.textContent = t("held.working");
      message.focus();
      rest.forEach(busy);
      update();
      var call = dropBatches(rest.map(function (row) { return row.ref; })).catch(function () { return null; });
      ids.forEach(function (id) { running.set(id, call); });
      var result = await call;
      ids.forEach(function (id) { running.delete(id); });
      var text = result ? t(result.used ? "held.bulk" : "held.leftOut",
        { n: QM.number(result.dropped), used: QM.number(result.used) })
        : t("held.bulkUnknown");
      if (open()) {
        if (result) { rest.forEach(function (row) { finish(row, result.used ? "" : t("held.dropped")); }); }
        update();
        message.textContent = text;
      } else if (current(user)) { QM.toast("info", text); }
      await refresh();
      if (open() && document.activeElement === message && !waiting().length) { d.footer.lastChild.focus(); }
    }

    function close() {
      active = false;
      window.removeEventListener("pagehide", d.close);
      rows = [];
      QM.clear(list);
    }
    window.addEventListener("pagehide", d.close);
    if (all) {
      message.textContent = t("held.working");
      readAll(user).then(function (places) {
        if (!open()) { return; }
        fill(Array.from(places.values()));
        QM.emit("held-count", { user: user, total: places.size });
        focusNext();
      }, function () { if (open()) { message.textContent = t("held.loadFailed"); } });
    } else { fill(items.map(locationOf)); }
    return { close: close, focus: focusNext };
  }

  QM.held = {
    isHeld: isHeld, count: count, outcome: outcome, failure: failure, review: review,
    open: function (user, restoreFocus) {
      if (!user || !current(user)) { return; }
      var d = QM.dialog({ title: t("held.title"), icon: "info", onClose: function () {
        group.close();
        if (restoreFocus && current(user)) { restoreFocus(); }
      } });
      d.footer.appendChild(button("btn-primary", "common.done", d.close));
      var group = review(d, user, null);
    },
  };
})();
