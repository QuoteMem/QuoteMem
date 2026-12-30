/* QuoteMem console: Original text. The user's conversations as the service keeps them, and one
   conversation's messages in order (sessions and messages routes). The service renders every
   message through the store's masking: a withheld run arrives as a piece with no text, shown as
   one marker; a message still being processed arrives with no text. The list's filter is sent
   to the service, which matches it against the shown text only; in an open conversation it
   reads only the pieces received. Either way a forgotten word can never match. A piece the
   listed memories quote is highlighted; it opens the memory. QM.openSource({conversation |
   memory_id | evidence_id}) opens a conversation on its message (the memory drawer, Ask's
   message hits). A conversation target can include a zero-based position for a held item.
   Original text opens and pages conversations by the opaque handle the service gives them.
   It never displays the session id a tool sent.

   Nothing shown may outlive a forget. Every answer carries the view mark it was read under
   (view_mark), which every forget changes when it is accepted, released, expired or committed,
   and everything held here belongs to one mark: an answer under another (a later page, a late
   first page, a conversation opened after a forget) is never drawn, and everything held is
   dropped and read again. A forget made in this tab, and one made anywhere else (in a chat,
   through MCP, in another tab) that moves the mark the page watches (universe/media.js), emits
   "memories-changed". This section reads the mark before it draws anything held again (when it
   is shown again, and on Back from a conversation, which may never have answered); a page
   restored from the back/forward cache reads again. While a forget is accepted and not yet
   applied, the service withholds every message and says so (pending_forget): the list shows a
   note, never the first-run empty state. */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t, tn = QM.tn;
  var view = QM.views.source = {};
  var dom = {};
  var PAGE = 100;
  var QUERY_MS = 300;    /* the list's filter is sent once typing pauses */
  var s = {
    user: null, sessions: [], next: null, loading: false, error: null,
    gen: 0,          /* the reads held; an answer of an older read is dropped */
    query: "",       /* the filter the list was read with */
    pending: false,  /* a forget is accepted and not yet applied: the service withholds every message */
    open: null,      /* the conversation shown: { conversation, target, messages, memories, next, prev, total, focus } */
    target: null,    /* a conversation to open on show: { conversation | memory_id | evidence_id } */
    filter: "",
    mark: undefined, /* the view mark of every answer held here (undefined: none held yet) */
    settling: null,  /* the read (gen) whose mark must answer before anything held is drawn again */
  };

  function api(route, body, told) {
    return QM.api.source(route, body, told);
  }

  /* The user's view mark (changed by every forget accepted, released, expired or committed);
     undefined when it cannot be read. */
  function readMark(user) {
    return api("graph_mark", { schema_version: 1, user_id: user }).then(function (body) {
      return body && (typeof body.mark === "string" || body.mark === null) ? body.mark : undefined;
    }, function () { return undefined; });
  }

  /* A forget changed what may be shown since something held here was read: overlays that may
     show the forgotten words close (a forget confirmed here moves the mark too, and its dialog
     stays for the answer), and every view reads again ("memories-changed"; this section drops
     everything it holds, dropAll). */
  function changed() {
    if (QM.closeIdleOverlays) { QM.closeIdleOverlays(); }
    QM.emit("memories-changed");
  }

  /* Every answer belongs to exactly one view mark (view_mark), and everything held here to one:
     the first answer held fixes it. An answer under another mark was read across a forget
     (before or after it, whatever order answers arrive in): it is not drawn, and nothing held
     is kept (changed). */
  function under(mark) {
    if (typeof mark !== "string" && mark !== null) { changed(); return false; }
    if (s.mark === undefined) { s.mark = mark; return true; }
    if (mark === s.mark) { return true; }
    changed();
    return false;
  }

  /* Drop everything held here; read again what was on screen when the section is shown. */
  function dropAll(detail) {
    var open = !dom.root.hidden && s.open;
    var forgotten = detail && detail.forgottenConversation;
    if (forgotten) {
      s.filter = dom.filter.value = "";
      restoreFocus = !dom.root.hidden;
    }
    var again = open && open.target && open.target.position !== undefined ? open.target
      : open && open.conversation ? { conversation: open.conversation }
      : open && open.target ? open.target : null;
    s.gen += 1; s.mark = undefined; s.settling = null;
    s.user = null; s.open = null; s.sessions = []; s.next = null; s.pending = false; s.target = again;
    if (open && (open.forgotten || (forgotten && forgotten === open.conversation))) {
      s.target = null;
      s.open = { forgotten: true };
    }
    if (dom.root.hidden) { render(); } else { view.show(); }
  }

  view.skeleton = function (root) {
    QM.clear(root);
    root.appendChild(QM.skeletonLines(6));
  };

  view.mount = function (root) {
    QM.clear(root);
    dom.root = root;
    dom.filter = el("input.input.src-filter", { type: "search", autocomplete: "off",
      "aria-label": t("source.filter"), placeholder: t("source.filter_hint"),
      on: { input: function () {
        s.filter = dom.filter.value;
        render();
        if (!s.open) { queryLater(); }
      } } });
    dom.back = el("button.btn.btn-secondary.src-back", { type: "button", on: { click: function () {
      left = s.open && s.open.conversation;
      s.open = null; s.target = null;
      /* A list dropped (another user, a changed mark) or older than an Add is read again; one
         held is drawn again only once the mark is (settle): the conversation may never have
         answered, and a forget may have been made since the list was read. */
      if (s.old || s.user !== QM.state.user || s.query !== s.filter.trim()) { load(); } else { settle(); }
      window.scrollTo(0, 0);
    } } }, icon("back"), el("span", { text: t("source.back") }));
    dom.bar = el("div.toolbar.src-bar", dom.back, el("div.src-filter-wrap", icon("search"), dom.filter),
      el("span.spacer"), dom.count = el("span.muted.src-count"));
    dom.body = el("div.src-body");
    root.appendChild(dom.bar);
    root.appendChild(dom.body);
    root.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || e.defaultPrevented || !s.open || (e.target === dom.filter && dom.filter.value)) { return; }
      dom.back.click();
    });
    QM.on("user", function () {
      s.gen += 1; s.mark = undefined; s.settling = null;
      s.user = null; s.open = null; s.sessions = []; s.next = null; s.pending = false;
      if (!root.hidden) { load(); }
    });
    /* A forget may withhold words already shown: drop every message held here, and read the
       open conversation again only while this section is on screen. A page restored from the
       back/forward cache may be older than a forget made meanwhile: the same. */
    QM.on("memories-changed", dropAll);
    QM.on("mark", function (mark) {
      if (root.hidden || s.mark === undefined || s.settling !== null) { return; }
      if (mark !== s.mark) { changed(); }
    });
    QM.on("overlays-closed", function () {
      if (dom.root.hidden || !(restoreFocus || QM.focusLost())) { return; }
      restoreFocus = false;
      (s.open ? dom.back : dom.filter).focus();
    });
    QM.on("page-restored", dropAll);
    QM.on("added", function (back) {
      if (back && !root.hidden && !s.open) { load(); } else { s.old = true; }
    });
    QM.on("overview", refreshAdds);
    QM.on("serving", function () { s.user = null; if (!root.hidden) { load(); } });
    QM.on("lang", function () {
      dom.filter.setAttribute("aria-label", t("source.filter"));
      dom.filter.setAttribute("placeholder", t("source.filter_hint"));
      dom.back.lastChild.textContent = t("source.back");
      render();
    });
  };

  view.show = function () {
    if (s.target) { openTarget(s.target); s.target = null; return; }
    if (s.old || s.user !== QM.state.user) { load(); return; }
    settle();
  };

  /* Draw what is held only once the mark is read again: it was read before the section was
     hidden, or before a conversation that never answered was asked for, and a forget may have
     been made meanwhile (in a chat, through MCP). The same mark draws it; another tells every
     view, and an unknown one drops what is held here and reads again. Any newer read (a load,
     a drop, another user) ends the wait. */
  function settle() {
    if (s.mark === undefined) { render(); return; }
    var user = s.user, gen = s.gen, held = s.mark;
    s.settling = gen;
    render();
    readMark(user).then(function (mark) {
      if (s.settling !== gen || s.gen !== gen || QM.state.user !== user) { return; }
      s.settling = null;
      if (mark !== undefined && mark === held) { render(); return; }
      if (mark === undefined) { dropAll(); return; }
      changed();
    });
  }

  /* Open a conversation: from the drawer, Ask, or a conversation row. */
  QM.openSource = function (target) {
    if (QM.closeAllOverlays) { QM.closeAllOverlays(); }
    s.target = target;
    if (QM.state.section === "source") { view.show(); }
    else { location.hash = "#source"; }
  };

  /* Read the list again from its first page, with the filter as it stands. */
  function load() {
    var user = QM.state.user;
    s.gen += 1; s.settling = null; s.old = false;
    s.user = user; s.query = s.filter.trim();
    s.sessions = []; s.next = null; s.pending = false; s.error = null;
    if (!s.open) { s.mark = undefined; }
    if (!user) { render(); return; }
    s.loading = true;
    render();
    more();
  }

  var queryTimer = null;
  function queryLater() {
    if (queryTimer) { clearTimeout(queryTimer); }
    queryTimer = setTimeout(function () {
      queryTimer = null;
      if (!s.open && s.query !== s.filter.trim()) { load(); }
    }, QUERY_MS);
  }

  /* The next page of the list. A page read under another mark than the pages shown is never
     appended to them (under). */
  function more() {
    var user = s.user, gen = s.gen;
    var body = { schema_version: 1, user_id: user, limit: 50, cursor: s.next };
    if (s.query) { body.query = s.query; }
    function wanted() { return gen === s.gen && user === QM.state.user; }
    api("sessions", body, function (running) {
      if (!wanted()) { return false; }
      if (s.pending !== running) { s.pending = running; if (!s.open) { render(); } }
    }).then(function (data) {
      if (!wanted() || !under(data.view_mark)) { return; }
      s.loading = false;
      s.sessions = s.sessions.concat(data.sessions || []);
      s.next = data.next_cursor || null;
      s.pending = data.pending_forget === true;
      if (!s.open) { render(); }
    }, function (error) {
      if (!wanted()) { return; }
      s.loading = false; s.error = error; if (!s.open) { render(); }
    });
  }

  /* Open a conversation. Its answer is drawn only while it is still the conversation asked for,
     for the same user, and under the mark of everything else held here (under). */
  function openTarget(target) {
    var user = QM.state.user;
    s.settling = null;
    if (s.user !== user) { s.user = null; }
    if (!s.sessions.length && !s.next && !s.pending && !s.loading) { s.mark = undefined; }
    var body = { schema_version: 1, user_id: user, limit: PAGE };
    ["conversation", "memory_id", "evidence_id"].forEach(function (key) { if (target[key]) { body[key] = target[key]; } });
    var positioned = target.conversation && Number.isSafeInteger(target.position) && target.position >= 0;
    if (positioned) {
      s.filter = dom.filter.value = "";
      body.limit = Math.min(500, Math.max(PAGE, target.position + 10));
    }
    var req = s.open = { loading: true, conversation: target.conversation || null, target: target,
      messages: [], memories: {} };
    function current() { return s.open === req && QM.state.user === user; }
    function told(running) {
      if (!current()) { return false; }
      if (req.pending !== running) { req.pending = running; render(); }
    }
    render();
    if (QM.focusLost()) { dom.back.focus(); }  /* the row that opened it is gone */
    /* The service takes a handle and opaque cursors, never a session id or position.
       Keep only the page that contains the message. Each read must still have the same mark. */
    var last = -1;
    function received(data) {
      if (!current() || !under(data.view_mark)) { return; }
      if (positioned) {
        var messages = data.messages || [];
        if (data.conversation !== target.conversation || target.position >= data.total) {
          missing(); return;
        }
        if (!messages.some(function (m) { return m.position === target.position; })) {
          var end = messages[messages.length - 1];
          if (!data.next_cursor || !end || end.position <= last || end.position >= target.position) {
            missing(); return;
          }
          last = end.position;
          body = Object.assign({}, body, { cursor: data.next_cursor });
          api("messages", body, told).then(received, failed);
          return;
        }
      }
      s.open = { conversation: data.conversation, target: target, total: data.total, checks: [],
        messages: data.messages || [],
        memories: memoryMap({}, data.memories), next: data.next_cursor, prev: data.prev_cursor,
        focus: positioned ? { position: target.position } : data.focus || null };
      watchAdds(s.open, body, data);
      render();
      if (!s.open.focus) { window.scrollTo(0, 0); }
      if (s.user !== user) {
        s.gen += 1; s.user = user; s.sessions = []; s.next = null; s.pending = false;
        s.loading = true; more();
      }
    }
    function missing() { failed({ code: "not_found" }); }
    function failed(error) {
      if (!current()) { return; }
      var gone = positioned && (error.code === "not_found" || error.code === "invalid_request" || error.status === 404);
      s.open = { error: error, gone: gone, conversation: target.conversation || null,
        target: target, messages: [], memories: {} };
      render();
      if (positioned) {
        var note = dom.body.querySelector(".note-danger");
        if (note) { note.setAttribute("tabindex", "-1"); note.focus(); }
      }
    }
    api("messages", body, told).then(received, failed);
  }

  function memoryMap(into, list) {
    (list || []).forEach(function (m) { into[m.memory_id] = m; });
    return into;
  }

  /* Only pages with unfinished work need another look. Keep their original opaque cursors
     and read at most one per overview tick, including retries that end without a new Add. */
  function watchAdds(open, body, data) {
    var pending = (data.messages || []).filter(function (m) {
      return m.state === "processing" || m.add_state === "reading" || m.add_state === "waiting";
    });
    if (pending.length) { open.checks.push({ body: body, pending: pending }); }
  }

  function refreshAdds() {
    var open = s.open;
    if (!open || !open.checks || !open.checks.length || open.checking || open.paging ||
        dom.root.hidden || s.settling !== null) { return; }
    var check = open.checks.shift();
    function current() { return s.open === open && QM.state.user === check.body.user_id; }
    open.checking = true;
    api("messages", check.body, current).then(function (data) {
      open.checking = false;
      if (!current() || !under(data.view_mark)) { return; }
      var rows = data.messages || [], changedRows = [], checked = [];
      for (var i = 0; i < check.pending.length; i++) {
        var old = check.pending[i], index = old.position - open.messages[0].position;
        var fresh = rows.length && rows[old.position - rows[0].position];
        /* A backdated message can move a page. Never attach its result to another row. */
        if (!fresh || open.messages[index] !== old || fresh.received_at_ms !== old.received_at_ms ||
            (old.state === "shown" && messageText(fresh) !== messageText(old))) {
          dropAll(); return;
        }
        open.messages[index] = fresh;
        checked.push(fresh);
        if (JSON.stringify(old) !== JSON.stringify(fresh)) { changedRows.push(fresh); }
      }
      watchAdds(open, check.body, { messages: checked });
      if (changedRows.length) {
        s.old = true;
        memoryMap(open.memories, data.memories);
        open.updateRows(changedRows);
      }
    }, function () {
      open.checking = false;
      if (current()) { open.checks.push(check); }
    });
  }

  /* Earlier (before) or later (cursor) messages of the open conversation, under its mark. */
  function page(direction) {
    var open = s.open;
    if (open.paging) { return; }
    var body = { schema_version: 1, user_id: QM.state.user, conversation: open.conversation, limit: PAGE };
    body[direction === "earlier" ? "before" : "cursor"] = direction === "earlier" ? open.prev : open.next;
    open.paging = direction;
    open.drawPage([]);
    api("messages", body, function () { return s.open === open; }).then(function (data) {
      if (s.open !== open || !under(data.view_mark)) { return; }
      open.paging = null;
      memoryMap(open.memories, data.memories);
      if (direction === "earlier") {
        open.messages = (data.messages || []).concat(open.messages);
        open.prev = data.prev_cursor;
      } else {
        open.messages = open.messages.concat(data.messages || []);
        open.next = data.next_cursor;
      }
      open.total = data.total;
      watchAdds(open, body, data);
      open.drawPage(data.messages || [], direction === "earlier");
    }, function (error) {
      if (s.open !== open) { return; }
      open.paging = null; QM.errorToast(error); open.drawPage([]);
    });
  }

  function scrollToFocus() {
    var node = dom.body.querySelector(".src-msg.is-focus");
    if (node) {
      node.scrollIntoView({ block: "center" });
      var mark = node.querySelector("mark.is-focus") || node;
      if (mark.focus) { mark.setAttribute("tabindex", "-1"); mark.focus({ preventScroll: true }); }
    }
  }

  /* Rendering -------------------------------------------------------------------- */
  function pendingNote() {
    return el("div.note.src-pending", icon("info"), el("span", { text: t("source.forget_pending") }));
  }

  function render() {
    if (!dom.body) { return; }
    var open = s.open;
    dom.back.hidden = !open;
    QM.clear(dom.body);
    dom.count.textContent = "";
    if (!QM.state.user) {
      dom.body.appendChild(QM.noUser("quote", t("source.no_user"), null));
      return;
    }
    if (s.settling !== null && s.settling === s.gen) {
      dom.back.hidden = true;
      dom.body.appendChild(QM.skeletonLines(6));
      return;
    }
    if (open) { renderConversation(open); return; }
    if (s.error) {
      dom.body.appendChild(s.error.starting ? QM.emptyState("refresh", t("state.starting"), t("memories.starting_line"))
        : el("div.note.note-danger", icon("alert"), el("span", { text: QM.describeError(s.error) })));
      return;
    }
    /* While a forget is pending the service withholds every message: say so, never "no
       conversations yet". */
    var pending = s.pending ? pendingNote() : null;
    if (s.loading && !s.sessions.length) {
      if (pending) { dom.body.appendChild(pending); }
      dom.body.appendChild(QM.skeletonLines(6));
      return;
    }
    if (!s.sessions.length) {
      dom.body.appendChild(pending || (s.query ? el("div.note", icon("info"), el("span", { text: t("source.no_conversation_match") }))
        : QM.emptyState("quote", t("source.empty"), t("source.empty_line"), QM.sampleButton?.())));
      return;
    }
    if (pending) { dom.body.appendChild(pending); }
    /* The service matched the filter (s.query) against the shown text; the rows are its. */
    dom.count.textContent = s.next ? tn("source.conversations_loaded", s.sessions.length)
      : tn("source.conversations", s.sessions.length);
    var list = el("div.src-sessions", { role: "list" });
    s.sessions.forEach(function (entry, index) { list.appendChild(sessionRow(entry, index)); });
    dom.body.appendChild(list);
    if (left) {
      var from = s.sessions.findIndex(function (entry) { return entry.conversation === left; });
      left = null;
      /* The button that led back is hidden by now, and a browser may not have dropped its focus yet. */
      if (QM.focusLost() || document.activeElement === dom.back) { (from < 0 ? dom.filter : list.childNodes[from].firstChild).focus({ preventScroll: from < 0 }); }
    }
    if (s.next) {
      dom.body.appendChild(el("div.src-more", el("button.btn.btn-secondary", { type: "button", on: { click: function (e) {
        e.currentTarget.disabled = true; more();
      } } }, el("span", { text: t("source.more_conversations") }))));
    }
  }

  /* The time a conversation or a message arrived, where nothing says when it was said. */
  function added(ms) {
    return el("span.muted", stamp(ms, t("source.added", { at: QM.absTime(ms) })));
  }

  function sessionRow(entry, index) {
    var description = "src-description-" + index, received = entry.time_basis === "received";
    /* The tools are those of the memories it made, which went with words that are withheld. */
    var hidden = (entry.preview || []).length > 0 && entry.preview.every(function (piece) { return piece.withheld; });
    var tools = (entry.tools || []).map(function (tool) {
      return el("span.src-tool", QM.avatar ? QM.avatar(tool, "xs") : null, el("span", { text: QM.agentName ? QM.agentName(tool) : tool }));
    });
    var row = el("button.src-session", { type: "button", on: { click: function () {
      openTarget({ conversation: entry.conversation });
    } } },
      el("div.src-session-main", { id: description },
        preview(entry.preview),
        el("div.src-session-when", received ? added(entry.last_at_ms) : stamp(entry.last_at_ms, QM.shortDate(entry.first_at_ms) === QM.shortDate(entry.last_at_ms)
          ? QM.absTime(entry.last_at_ms) : QM.shortDate(entry.first_at_ms) + " – " + QM.absTime(entry.last_at_ms)))),
      el("div.src-session-facts",
        el("span.src-fact", icon("ask", "icon-sm"), el("span", { text: tn("source.messages", entry.messages) })),
        el("span.src-fact", icon("memories", "icon-sm"), el("span", { text: tn("source.memories", entry.memories) })),
        tools.length ? el("span.src-tools", tools) : hidden ? null : el("span.src-tools.muted", { text: t("source.tool_unknown") })),
      icon("chevron", "icon-sm"));
    var label = t("source.delete");
    var remove = el("button.icon-btn.src-delete", {
      type: "button", "aria-label": label, title: label, "aria-haspopup": "dialog",
      "aria-describedby": description, on: { click: function () {
        QM.openDelete({ conversation: entry.conversation, first: entry.first_at_ms,
          last: entry.last_at_ms, received: received });
      } },
    }, icon("trash"));
    return el("div.src-session-row", { role: "listitem" }, row,
      forgetButton(entry.conversation, description, entry), remove);
  }

  /* A conversation of notes, like a console sitting (api.js sends the notes of one sitting as
     one conversation), named in its forget by its notes and the first and last time it shows.
     The service never returns the session id, and a conversation's tools are those that saved
     the memories quoting it, not the sender: an agent's conversation whose memories a console
     note rewrote lists the console alone too, and so may a diary entry or a CLI or MCP note.
     So the wording claims no sender ("these N notes, added between …"), and only an open
     conversation read whole whose tools are the console's alone and whose every message is the
     user's (notes have no replies) gets it. The list's rows hold no roles: their forget, and
     any other conversation's, is named by its counts only. */
  function sittingOf(entry, open) {
    var tools = entry && Array.isArray(entry.tools) ? entry.tools : [];
    var messages = open && Array.isArray(open.messages) ? open.messages : [];
    var whole = !!open && !open.next && !open.prev && messages.length > 0 && messages.length === open.total;
    return tools.length === 1 && tools[0] === "console" && whole
      && messages.every(function (m) { return m && m.role === "user"; })
      && Number.isSafeInteger(entry.first_at_ms) && Number.isSafeInteger(entry.last_at_ms)
      ? { first_at_ms: entry.first_at_ms, last_at_ms: entry.last_at_ms } : null;
  }
  view.sittingOf = sittingOf;

  var restoreFocus = false;
  var left = null;  /* the conversation just left, whose row takes the focus again */
  function forgetButton(conversation, description, entry, open) {
    var label = t("source.forget");
    return el(description ? "button.icon-btn.src-forget" : "button.btn.btn-secondary.src-forget", {
      type: "button", "aria-label": label, "aria-haspopup": "dialog",
      "aria-describedby": description, title: description ? label : null,
      on: { click: function () {
        var sitting = sittingOf(entry, open);
        QM.openForget(sitting ? { conversation: conversation, sitting: sitting } : { conversation: conversation });
      } },
    }, icon("eraser"), description ? null : el("span", { text: label }));
  }

  /* The scope of a sitting's forget, in words: its notes (the plan's message count) and the
     first and last time the conversation shows; never where they came from. */
  view.sittingLine = function (sitting, messages) {
    if (!sitting || !Number.isSafeInteger(messages) || messages < 1) { return null; }
    var from = QM.absTime(sitting.first_at_ms), to = QM.absTime(sitting.last_at_ms);
    return el("p.lead.src-sitting", { text: from === to ? tn("source.sitting_at", messages, { at: from })
      : tn("source.sitting", messages, { from: from, to: to }) });
  };

  view.forgetSummary = function (counts) {
    if (!counts || ![counts.messages, counts.memories_forgotten, counts.memories_kept].every(function (n) {
      return Number.isSafeInteger(n) && n >= 0;
    })) { return null; }
    return el("p.lead.src-summary", { role: "status", text: [
      tn("source.messages", counts.messages),
      tn("source.forgotten_count", counts.memories_forgotten),
      tn("source.kept_count", counts.memories_kept),
    ].join(" · ") });
  };

  /* A conversation's first words as the service rendered them (its first shown user message):
     each withheld run one marker; nothing when no message shows text. */
  function preview(pieces) {
    if (!Array.isArray(pieces) || !pieces.length) { return null; }
    var line = el("div.src-session-preview");
    var q = s.query.toLowerCase();
    pieces.forEach(function (piece) {
      line.appendChild(piece.withheld ? withheldMark() : highlight(piece.text, q));
    });
    return line;
  }

  /* A time, as text, with its full form on hover. */
  function stamp(ms, text) {
    var node = el("time", { text: text, title: QM.absTime(ms) });
    try { node.setAttribute("datetime", new Date(ms).toISOString()); } catch (e) { /* out of range */ }
    return node;
  }

  function messageText(message) {
    return (message.pieces || []).map(function (piece) { return piece.text || ""; }).join("");
  }

  function renderConversation(open) {
    if (open.forgotten) {
      dom.body.appendChild(el("div.note.src-forgotten", { role: "status" },
        icon("check"), el("span", { text: t("source.forgotten") })));
      return;
    }
    var total = el("span.muted");
    var head = el("div.src-conv-head",
      el("div.src-conv-title", icon("quote"), el("span", { text: t("source.conversation") })),
      total);
    dom.body.appendChild(head);
    if (open.error) {
      var problem = open.gone ? t("code.not_found") : QM.describeError(open.error);
      dom.body.appendChild(el("div.note.note-danger", icon("alert"), el("span", { text: problem })));
      return;
    }
    if (open.loading) {
      if (open.pending) { dom.body.appendChild(pendingNote()); }
      dom.body.appendChild(QM.skeletonLines(8));
      return;
    }
    if (open.conversation) {
      head.appendChild(forgetButton(open.conversation, null, s.sessions.filter(function (entry) {
        return entry.conversation === open.conversation;
      })[0], open));
    }
    var q = s.filter.trim().toLowerCase();
    var drawing = false;
    function control(direction, label) {
      var button = el("button.btn.btn-secondary", { type: "button",
        on: { click: function () { page(direction); } } }, el("span", { text: label }));
      var box = dom.body.appendChild(el("div.src-more", button));
      return function (cursor) {
        button.disabled = drawing || !!open.paging;
        box.hidden = !cursor;
      };
    }
    var earlier = open.prev && control("earlier", t("source.earlier"));
    var list = dom.body.appendChild(el("ol.src-messages"));
    var empty = q && dom.body.appendChild(el("div.note", icon("info"), el("span")));
    var later = open.next && control("later", t("source.later"));
    /* A new filter or language replaces this renderer. A page under the same mark
       only adds its own rows, in order, on the requested side of the list. */
    function drawPage(messages, before) {
      var first = before && list.firstChild;
      messages.forEach(function (message) {
        if (q && messageText(message).toLowerCase().indexOf(q) < 0) { return; }
        var item = messageItem(message, open, q);
        if (first) { list.insertBefore(item, first); } else { list.appendChild(item); }
      });
      var matched = list.childNodes.length;
      if (q) {
        dom.count.textContent = tn("source.matches", matched);
        empty.hidden = drawing || !!matched;
        empty.lastChild.textContent = empty.hidden ? "" : t("source.no_match");
      }
      total.textContent = typeof open.total === "number" ? tn("source.messages", open.total) : "";
      if (earlier) { earlier(open.prev); }
      if (later) { later(open.next); }
    }
    /* A page can arrive while a new filter is still drawing the previous rows. */
    function received(messages, before) {
      if (drawing && messages.length) { render(); return; }
      drawPage(messages, before);
    }
    var focus = open.focus && !open.drawPage;
    open.drawPage = received;
    open.updateRows = function (messages) {
      if (drawing || q) { render(); return; }
      messages.forEach(function (message) {
        var item = list.querySelector('[data-position="' + message.position + '"]');
        if (item) { item.replaceWith(messageItem(message, open, q)); }
      });
    };
    var rows = open.messages;
    function drawFrom(start) {
      if (s.open !== open || open.drawPage !== received) { return; }
      var end = start + PAGE;
      drawing = end < rows.length;
      list.setAttribute("aria-busy", String(drawing));
      drawPage(rows.slice(start, end));
      if (drawing) { window.requestAnimationFrame(function () { drawFrom(end); }); }
      else if (focus) { scrollToFocus(); }
    }
    drawFrom(0);
  }

  function who(message) {
    if (message.speaker) { return message.speaker; }
    if (message.role) { return QM.i18n.has("role." + message.role) ? t("role." + message.role) : message.role; }
    return null;
  }

  function withheldMark() {
    return el("span.src-withheld", { title: t("source.withheld_title"), text: t("source.withheld") });
  }

  /* One message: who and when, its pieces (quoted ones highlighted), the memories it made. */
  function messageItem(message, open, q) {
    var focus = open.focus && open.focus.position === message.position;
    var item = el("li.src-msg.src-" + (message.role || "none") + (focus ? ".is-focus" : "") + ".is-" + message.state,
      { "data-position": String(message.position) });
    var name = who(message);
    item.appendChild(el("div.src-msg-meta",
      name ? el("span.src-who", { text: name }) : null,
      message.state === "withheld" ? el("span.muted", { text: t("source.withheld_message") }) : null,
      message.said_at_ms !== null && message.said_at_ms !== undefined ? stamp(message.said_at_ms, QM.absTime(message.said_at_ms))
        : message.received_at_ms ? added(message.received_at_ms) : null,
      el("span.src-pos.muted", { text: "#" + (message.position + 1) })));
    var text = el("div.src-msg-text"), hides = message.state !== "shown";
    if (message.state === "processing") {
      text.appendChild(el("span.src-processing", icon("refresh", "icon-sm"), el("span", { text: t("source.processing") })));
    } else if (message.state === "withheld") {
      text.appendChild(withheldMark());
    } else {
      (message.pieces || []).forEach(function (piece) {
        if (piece.withheld) { hides = true; text.appendChild(withheldMark()); return; }
        var ids = piece.memory_ids || [];
        if (!ids.length) { text.appendChild(highlight(piece.text, q)); return; }
        var focused = focus && open.focus.memory_id && ids.indexOf(open.focus.memory_id) >= 0;
        var mark = el("mark.src-quote" + (focused ? ".is-focus" : ""), {
          title: ids.map(function (id) { var m = open.memories[id]; return m ? m.statement : id; }).join("\n"),
          role: "button", tabindex: "0",
          on: { click: function () { openMemory(ids[0], open); },
                keydown: function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openMemory(ids[0], open); } } } },
          highlight(piece.text, q));
        text.appendChild(mark);
      });
    }
    item.appendChild(text);
    if ((message.memory_ids || []).length) {
      var chips = el("div.src-chips", el("span.src-chips-label.muted", { text: t("source.made") }));
      message.memory_ids.forEach(function (id) {
        var m = open.memories[id] || { memory_id: id };
        chips.appendChild(el("button.src-chip", { type: "button", title: m.statement || id,
          on: { click: function () { openMemory(id, open); } } },
          QM.statusChip ? QM.statusChip(m.status) : null,
          el("span.src-chip-text", { text: m.statement || id })));
      });
      item.appendChild(chips);
    }
    if (message.add_state === "held") {
      item.appendChild(el("button.link-btn.small", { type: "button", text: t("source.held"),
        title: t("held.open"), on: { click: function () { QM.held.open(QM.state.user); } } }));
    } else if (message.add_state === "waiting") {
      item.appendChild(el("p.src-unmade-line", { text: t("source.waiting",
        { why: QM.faultText([message.waiting_reason]) }) }));
    } else if (message.add_state === "reading") {
      item.appendChild(el("p.src-processing.small", icon("refresh", "icon-sm"),
        el("span", { text: t("source.reading") })));
    } else if (message.add_state === "completed" && !hides &&
               message.role === "user" && !(message.memory_ids || []).length) {
      unmade(item);
    }
    return item;
  }

  /* A completed reading with no visible quote. */
  function unmade(item) {
    var line = el("p.src-unmade-line", { hidden: true, text: t("source.made_none") });
    var sign = el("button.src-unmade", { type: "button", "aria-expanded": "false", text: t("source.unmade"), on: { click: function () {
      line.hidden = !line.hidden;
      sign.setAttribute("aria-expanded", String(!line.hidden));
    } } });
    item.firstChild.insertBefore(sign, item.firstChild.lastChild);
    item.appendChild(line);
  }

  /* The filter's matches inside one text: marked, the text itself unchanged. */
  function highlight(text, q) {
    text = String(text || "");
    if (!q) { return document.createTextNode(text); }
    var span = el("span");
    var lower = text.toLowerCase();
    var at = 0;
    for (;;) {
      var found = lower.indexOf(q, at);
      if (found < 0 || !q.length) { break; }
      if (found > at) { span.appendChild(document.createTextNode(text.slice(at, found))); }
      span.appendChild(el("span.src-hit", { text: text.slice(found, found + q.length) }));
      at = found + q.length;
    }
    if (at < text.length) { span.appendChild(document.createTextNode(text.slice(at))); }
    return span;
  }

  function openMemory(id, open) {
    var m = open.memories[id];
    QM.openMemory(id, m ? { statement: m.statement, status: m.status } : null);
  }

  /* The memory drawer's link to its original words: one of the drawer's hooks
     (QM.memoryDrawerHooks in views-memories.js). */
  QM.memoryDrawerHooks = QM.memoryDrawerHooks || [];
  QM.memoryDrawerHooks.push(function (drawer) {
    return el("button.link-btn.drawer-source-link", { type: "button", on: { click: function () {
      drawer.close(); QM.openSource({ memory_id: drawer.memoryId });
    } } }, icon("quote", "icon-sm"), el("span", { text: t("source.open") }));
  });
})();
