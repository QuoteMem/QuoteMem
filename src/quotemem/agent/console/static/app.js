/* QuoteMem console: boot, session, routing, polling and the shell. */
(function () {
  "use strict";
  var QM = window.QM;
  var el = QM.el, icon = QM.icon, t = QM.t;
  var city = "universe/#view=web&wmode=3d&skin=real&intro=0";
  var SECTIONS = ["overview", "agents", "memories", "source", "activity", "cloud", "settings"];

  if (QM.phone) { SECTIONS = ["memories", "source"]; }
  if (QM.sample) { SECTIONS = ["memories", "source", "overview", "activity"]; }

  var state = QM.state = {
    section: null,
    overview: null,
    overviewError: null,
    revision: null,
    clients: null,
    users: null,
    user: null,
    /* The rows of memories that any view has read, by id, and the number of times they were
       dropped; an answer asked for under an earlier number is not kept (universe/media.js). */
    memoryCache: {},
    memoryGen: 0,
    events: [],
    lastSeq: 0,
    activityLoaded: false,
    ended: false,
    linkRefused: false,
    /* The refused link's code, kept in memory only so its page may ask once for a fresh
       sign-in (reopen), and whether the service said it may. */
    staleCode: null,
    reopen: false,
    starting: false,
  };

  /* Preferences ------------------------------------------------------------- */
  function pref(key, value) {
    var name = "quotemem.console." + key;
    if (value === undefined) { return QMPrefs.getItem(name); }
    QMPrefs.setItem(name, value);
    return null;
  }
  QM.pref = pref;

  /* Theme -------------------------------------------------------------------- */
  var THEMES = ["auto", "light", "dark"];
  function applyTheme(theme) {
    if (THEMES.indexOf(theme) < 0) { theme = "auto"; }
    QM.theme = theme;
    if (theme === "auto") { document.documentElement.removeAttribute("data-theme"); }
    else { document.documentElement.setAttribute("data-theme", theme); }
    var use = document.getElementById("theme-icon");
    if (use) { use.setAttribute("href", theme === "light" ? "#i-sun" : theme === "dark" ? "#i-moon" : "#i-monitor"); }
    var btn = document.getElementById("theme-toggle");
    if (btn) {
      var label = t("theme.toggle") + " · " + t("theme." + theme);
      btn.setAttribute("aria-label", label);
      btn.setAttribute("title", label);
    }
  }
  QM.setTheme = function (theme) {
    pref("theme", theme === "auto" ? null : theme);
    applyTheme(theme);
    QM.emit("prefs");
  };

  /* A tiny event bus for views ----------------------------------------------- */
  var bus = {};
  QM.on = function (name, fn) { (bus[name] = bus[name] || []).push(fn); };
  QM.emit = function (name, detail) { (bus[name] || []).forEach(function (fn) { fn(detail); }); };

  /* Session ----------------------------------------------------------------- */
  function codeFromHash() {
    var match = /(?:^#|&)code=([0-9a-fA-F]{16,128})(?:&|$)/.exec(location.hash || "");
    return match ? match[1] : null;
  }

  function showScreen(build) {
    var screen = document.getElementById("screen");
    var card = QM.clear(screen.querySelector(".screen-card"));
    build(card);
    screen.hidden = false;
    document.getElementById("app").hidden = true;
  }

  function sessionEnded() {
    if (state.ended) { return; }
    state.ended = true;
    QM.closeAllOverlays();
    if (QM.assist) { QM.assist.close(); } // its panel stands beside the page, not in it
    stopPolling();
    if (QM.views.settings && QM.views.settings.hide) { QM.views.settings.hide(); }
    if (QM.phone) {
      pref("key", null);
      document.body.hidden = true;
      location.replace("./#removed");
      return;
    }
    showScreen(function (card) {
      card.appendChild(el("span.screen-mark", { "aria-hidden": "true" }));
      /* A link used before, or opened after its minute, says so rather than "ended". */
      var link = state.linkRefused;
      card.appendChild(el("h1.screen-title", { text: t(link ? "ended.link_title" : "ended.title") }));
      if (link && state.reopen && state.staleCode) {
        reopenStep(card);
      } else {
        manualStep(card, link ? "ended.link_line" : "ended.line");
      }
      card.appendChild(el("p.screen-tray", icon("tray", "icon-sm"), el("span", { text: t("ended.tray") })));
    });
  }
  QM.sessionEnded = sessionEnded;

  /* The next step without the tray's help: the icon or the command. */
  function manualStep(card, line) {
    card.appendChild(el("p.screen-line", { text: t(line) }));
    card.appendChild(el("div.screen-cmd", el("span", { text: "quotemem open" }), QM.copyButton("quotemem open")));
  }

  /* A stale link whose service has a tray icon: one button asks the service, and its tray icon
     opens a new console window with a fresh code. This page never receives that code. Any
     refusal falls back to the icon and the command. */
  function reopenStep(card) {
    var line = el("p.screen-line", { text: t("ended.reopen_line") });
    var button = el("button.btn.btn-primary", { type: "button" }, icon("refresh"), el("span", { text: t("ended.reopen") }));
    var said = el("p.screen-line", { role: "status", "aria-live": "polite", hidden: true });
    var anchor = el("div.screen-card", { hidden: true });
    function say(key) { said.textContent = key ? t(key) : ""; said.hidden = !key; }
    button.addEventListener("click", function () {
      var code = state.staleCode;
      if (!code) { return; }
      button.disabled = true;
      say("ended.reopening");
      QM.api.reopen(code).then(function () {
        state.staleCode = null;
        button.remove();
        line.textContent = t("ended.reopened");
        say(null);
      }, function (error) {
        if (error && error.code === "console_reopen_wait") {
          button.disabled = false;
          say("ended.reopen_wait");
          return;
        }
        state.staleCode = null;
        button.remove();
        line.remove();
        say("ended.reopen_failed");
        manualStep(anchor, "ended.link_line");
        anchor.hidden = false;
      });
    });
    card.appendChild(line);
    card.appendChild(button);
    card.appendChild(said);
    card.appendChild(anchor);
  }

  /* Shell ------------------------------------------------------------------- */
  function showApp() {
    document.getElementById("screen").hidden = true;
    document.getElementById("app").hidden = false;
  }

  function route() {
    var name = (location.hash || "").replace(/^#/, "").split(/[?&/]/)[0];
    if (SECTIONS.indexOf(name) < 0) { name = SECTIONS[0]; }
    if (state.section === name) { return; }
    var previous = state.section;
    state.section = name;
    markSection(name);
    renderBanner();
    updateTitle();
    if (previous && QM.views[previous] && QM.views[previous].hide) { QM.views[previous].hide(); }
    var view = QM.views[name];
    if (view) {
      if (!view.mounted) { view.mount(document.getElementById("view-" + name)); view.mounted = true; }
      if (view.show) { view.show(); }
    }
    updatePicker();
    if (previous) { document.getElementById("main").focus({ preventScroll: true }); window.scrollTo(0, 0); }
    tick(!!previous);
  }

  /* The section shown: its rail item, its view, and body[data-section] (the Memories page's
     top bar holds the view switch; app.css). */
  function markSection(name) {
    document.body.dataset.section = name;
    Array.prototype.forEach.call(document.querySelectorAll(".nav-item"), function (a) {
      var active = a.getAttribute("data-section") === name;
      a.classList.toggle("active", active);
      if (active) { a.setAttribute("aria-current", "page"); } else { a.removeAttribute("aria-current"); }
    });
    SECTIONS.forEach(function (s) {
      document.getElementById("view-" + s).hidden = s !== name;
    });
  }

  function updateTitle(section) {
    var name = section || state.section || "overview";
    document.getElementById("page-title").textContent = t("nav." + name);
    document.getElementById("page-sub").textContent = t("sub." + name);
    document.title = t("nav." + name) + (QM.sample ? " · " + t("sample.name") : "") + " · QuoteMem";
  }

  /* The picker. A one-user service (the default): its user, the one every app saves under,
     then, in groups of their own and with their counts, the datasets and the other users ("not
     written by your apps") that hold memories: the store also keeps the name of one that was
     erased or only asked for. With neither (and none shown) the picker is hidden. A multi-user
     service, or one that names no default user: every stored user, then the datasets. */
  function isDataset(u) { return QM.datasetOf(u.user_id) !== null; }
  function pickerUsers() {
    var def = state.multiUser ? null : state.defaultUser;
    var counts = state.otherCounts || {};
    var datasets = [], others = [];
    (state.users || []).forEach(function (u) {
      if (u.user_id === def) { return; }
      if (!(counts[u.user_id] > 0 || (state.chatDatasets && state.chatDatasets.has(u.user_id))
          || u.user_id === state.user || (!def && !isDataset(u)))) { return; }
      (isDataset(u) ? datasets : others).push(u);
    });
    return { def: def, datasets: datasets, others: others, counts: counts };
  }
  function updatePicker() {
    var name = state.section || "overview";
    var noUser = name === "agents" || name === "activity" || name === "cloud" || name === "settings";
    var listed = pickerUsers();
    document.getElementById("user-pick").hidden = noUser || (!listed.datasets.length && (listed.def ? !listed.others.length : listed.others.length < 2));
  }
  QM.updatePicker = updatePicker;

  function renderUsers() {
    var select = document.getElementById("user-select");
    QM.clear(select);
    var listed = pickerUsers();
    function group(label, users) {
      if (!users.length) { return; }
      select.appendChild(el("optgroup", { label: label }, users.map(function (u) {
        var n = listed.counts[u.user_id];
        return el("option", { value: u.user_id, text: QM.userName(u.user_id) + (n > 0 ? " · " + QM.tn("user.n_memories", n) : "") });
      })));
    }
    if (listed.def) {
      select.appendChild(el("option", { value: listed.def, text: QM.userName(listed.def) + " · " + t("user.default") }));
    } else {
      listed.others.forEach(function (u) { select.appendChild(el("option", { value: u.user_id, text: QM.userName(u.user_id) })); });
    }
    group(t("user.datasets"), listed.datasets);
    if (listed.def) { group(t("user.others"), listed.others); }
    if (state.user) { select.value = state.user; }
    updatePicker();
  }

  /* The user this tab shows, kept per tab (sessionStorage, never the URL) whenever it changes,
     the automatic pick included: the memory universe page opened from this tab shows the same
     user, and coming back from it opens on that user again. The saved choice (pref "user") is
     written only when the viewer picks a user. */
  var VIEW_USER = "quotemem.console.view_user";
  function showUser(id) {
    state.user = id;
    try {
      if (id) { QMPrefs.tab.setItem(VIEW_USER, id); } else { QMPrefs.tab.removeItem(VIEW_USER); }
    } catch (e) { /* storage may be unavailable */ }
  }
  function shownBefore() {
    try { return QMPrefs.tab.getItem(VIEW_USER); } catch (e) { return null; }
  }

  function setUser(id) {
    if (!id || id === state.user) { return; }
    showUser(id);
    pref("user", id);
    if (document.getElementById("user-select").value !== id) { renderUsers(); }
    QM.emit("user", id);
  }
  QM.setUser = setUser;

  /* A dataset's mark changes with its contents. Other users have no mark. */
  var OTHER_COUNTED = 50;
  var OTHER_EVERY_MS = 300000;
  var countedFor = new Map();
  function held(counts) {
    var c = counts || {};
    return (c.current || 0) + (c.past || 0) + (c.possibly_outdated || 0);
  }
  /* A listing belongs to the picker row it started under. A newer reply takes priority. */
  QM.watchListing = function (id) {
    var row = countedFor.get(id);
    if (!row) { return; }
    var order = ++row.requested;
    return function (counts) {
      if (countedFor.get(id) !== row || order < row.received) { return; }
      row.received = order;
      if (!recordCount(row, held(counts))) { return; }
      renderUsers();
      QM.emit("users");
    };
  };
  /* Each count is usable when it arrives. Draw all replies in one frame together. */
  var countsQueued = false;
  function countsChanged() {
    if (countsQueued) { return; }
    countsQueued = true;
    requestAnimationFrame(function () {
      countsQueued = false;
      renderUsers();
      QM.emit("users");
    });
  }
  /* A dataset can hold original messages even when none made a memory. */
  function checkChats(row) {
    var id = row.id, check = {};
    row.chatCheck = check;
    function answer(visible, retry) {
      if (countedFor.get(id) !== row || row.chatCheck !== check) { return; }
      if (retry) { row.chatCheck = null; }
      if (state.chatDatasets.has(id) === visible) { return; }
      if (visible) { state.chatDatasets.add(id); } else { state.chatDatasets.delete(id); }
      countsChanged();
    }
    QM.api.source("sessions", { schema_version: 1, user_id: id, limit: 1 }).then(function (page) {
      answer(page.sessions.length > 0, false);
    }).catch(function () { answer(false, true); });
  }
  function recordCount(row, count) {
    var id = row.id, changed = state.otherCounts[id] !== count;
    state.otherCounts[id] = count;
    if (count) {
      delete row.chatCheck;
      state.chatDatasets.delete(id);
    } else if (QM.datasetOf(id) !== null && !row.chatCheck) {
      checkChats(row);
    }
    return changed;
  }
  function countOthers(force) {
    var def = state.multiUser ? null : state.defaultUser;
    var users = state.users || [];
    var counted = users.filter(isDataset).concat(!def ? [] : users.filter(function (u) {
      return u.user_id !== def && !isDataset(u);
    }).slice(0, OTHER_COUNTED));
    var before = countedFor, now = performance.now();
    var counts = Object.create(null), chats = new Set();
    countedFor = new Map();
    counted.forEach(function (u) {
      var id = u.user_id, old = before.get(id);
      if (old && old.erased === u.erased) {
        if (id in state.otherCounts) { counts[id] = state.otherCounts[id]; }
        if (state.chatDatasets.has(id)) { chats.add(id); }
        if (!force && !old.failed && (isDataset(u)
          ? u.count_mark && old.mark === u.count_mark : now - old.at < OTHER_EVERY_MS)) {
          countedFor.set(id, old);
          if (old.chatCheck === null && counts[id] === 0) { checkChats(old); }
          return;
        }
      }
      var row = { id: id, erased: u.erased, mark: u.count_mark, at: now,
        requested: 0, received: 0 };
      countedFor.set(id, row);
      var page = QM.api.memories({ user_id: id, status: "all", limit: 1 }, null, true);
      page.then(function (data) {
        var count = held(data && data.counts);
        if (countedFor.get(id) !== row || (row.received && state.otherCounts[id] !== count)) {
          return;
        }
        if (recordCount(row, count)) { countsChanged(); }
      }).catch(function () { row.failed = true; });
    });
    state.otherCounts = counts;
    state.chatDatasets = chats;
  }

  var lastUsers = 0, requestedUsers = 0, receivedUsers = 0;
  /* A save or another read can answer first. Revisions grow within one service run. */
  function overtaken(requested, revision) {
    return requested !== state.revision &&
      typeof revision === "number" && revision < state.revision;
  }

  /* The settings' revision, which the overview or a phone's user list brings. A new one means
     that a switch was turned elsewhere: what the page holds may be hidden or shown now, so an
     open drawer closes and every view reads again, as in `onPageShow`. */
  function settingsAt(revision) {
    if (typeof revision !== "number" || revision === state.revision) { return; }
    var known = state.revision !== null;
    state.revision = revision;
    if (known) { QM.closeIdleOverlays(); QM.emit("page-restored"); }
  }

  /* With `count`, what each dataset and each other user holds is counted again at once. */
  function loadUsers(count, listing) {
    var requested = state.revision, order = ++requestedUsers;
    lastUsers = performance.now();
    return (listing || QM.api.users()).then(function (data) {
      if (order < receivedUsers) { return state.users; }
      receivedUsers = order;
      if (!overtaken(requested, data.revision)) { settingsAt(data.revision); }
      /* The store's users; the default user is listed too, first, before it has memories. */
      var stored = Array.isArray(data.users) ? data.users.filter(function (u) {
        return u && typeof u.user_id === "string";
      }) : [];
      var def = typeof data.default_user_id === "string" ? data.default_user_id : null;
      var users = stored.slice();
      if (def && !users.some(function (u) { return u.user_id === def; })) {
        users.unshift({ user_id: def, "default": true });
      }
      state.users = users;
      state.demo = data.demo || null;
      state.defaultUser = def;
      state.multiUser = data.multi_user === true;
      function has(list, id) { return !!id && list.some(function (u) { return u.user_id === id; }); }
      /* Without a choice of the viewer's, open on the default user, the one the apps save
         under; another user only when the viewer picked it (in this tab, or saved). */
      var saved = has(users, pref("user")) ? pref("user") : null;
      var pick = state.user || (has(users, shownBefore()) ? shownBefore() : null);
      if (!has(users, pick)) { pick = saved || def || (stored[0] && stored[0].user_id) || null; }
      var changed = pick !== state.user;
      showUser(pick);
      countOthers(count === true);
      renderUsers();
      QM.emit("users");
      if (changed && pick) { QM.emit("user", pick); }
      return users;
    });
  }
  QM.loadUsers = loadUsers;

  function opening(phase) {
    return phase === "opening" || phase === "upgrading";
  }

  /* Service state, shared by the banner, the rail and the overview: what stops it now, before
     what an earlier answer said of it. `help` is the first cause's: where a person learns more
     of it ("faults") or changes it ("caps"). */
  QM.serviceState = function (doc, error) {
    if (error && error.status !== 401) {
      return { kind: error.starting ? "starting" : error.status ? "attention" : "unreachable",
        reasons: [QM.describeError(error)] };
    }
    if (!doc) { return { kind: "unknown" }; }
    var phase = doc.phase;
    if (phase === "probing" || opening(phase)) {
      var why = null;
      var probe = doc.probe || {};
      if (probe.ok === false && probe.code) {
        /* The hint is English. In another language its cause and the settings it names are said. */
        why = t("state.check_failed", { role: t("provider." + (probe.part || "chat")), code: probe.code,
          why: probe.hint && QM.i18n.lang === "en" ? probe.hint.replace(/\.?$/, ".")
            : QM.faultText([probe.told]) + (probe.settings && probe.settings.length
              ? t("state.look_at", { settings: probe.settings.join(", ")
                + (probe.pattern ? " = " + probe.pattern : "") }) : "") });
      } else {
        why = (doc.opening_text && doc.opening_text[QM.i18n.lang]) || t("state." + phase);
      }
      return { kind: "starting", reasons: [why] };
    }
    if (phase === "stopping") { return { kind: "stopping", reasons: [t("state.stopping_line")] }; }
    var reasons = [], help = null;
    function because(why, where) { reasons.push(why); help = help || where || null; }
    var providers = doc.providers || {};
    ["chat", "embedding"].forEach(function (role) {
      var p = providers[role];
      if (p && p.consecutive_failures > 0) {
        because(t("state.provider_failing", { role: t("provider." + (p.last_failure_part || role)), why: QM.faultText([p.last_failure_told]) }), "faults");
      }
    });
    if (doc.spend && doc.spend.exhausted) { because(QM.capReached(doc.spend), "caps"); }
    var store = doc.store || {};
    if (storeTrouble(store)) { because(storeTrouble(store), "faults"); }
    if (Array.isArray(store.quarantined_users) && store.quarantined_users.length) {
      because(QM.tn("state.quarantined", store.quarantined_users.length));
    }
    if (Array.isArray(store.forget_attention_users) && store.forget_attention_users.length) {
      because(QM.tn("state.forget_attention", store.forget_attention_users.length));
    }
    return { kind: reasons.length ? "attention" : "running", reasons: reasons, help: help };
  };
  /* What a reached cap of the day stops: Search embeds its question, and does so under a budget. */
  QM.capReached = function (spend) {
    if (spend.totals_incomplete) { return t("fault.why.spend_reset"); }
    return t(spend.embeddings_spent ? "state.embeds_reached" : "state.spend_reached");
  };
  /* The store that cannot be read, or whose disk takes nothing new; null for a sound one. */
  function storeTrouble(store) {
    return store.unavailable ? t("state.store_unavailable", { why: QM.faultText([store.unavailable]) })
      : store.disk ? t("state.store_refuses", { why: QM.faultText([store.disk]) }) : null;
  }
  QM.storeTrouble = storeTrouble;
  function starting() { return state.starting || QM.serviceState(state.overview, state.overviewError).kind === "starting"; }
  /* A page without a user: the store is still opening, or nobody has saved anything yet. */
  QM.noUser = function (sign, title, line) {
    return starting() ? QM.emptyState("refresh", t("state.starting"), t("memories.starting_line"))
      : QM.emptyState(sign, title, line, QM.sampleButton?.());
  };

  function renderRail() {
    var foot = QM.clear(document.getElementById("rail-status"));
    var doc = state.overview;
    var s = QM.serviceState(doc, state.overviewError);
    var dot = s.kind === "running" ? "dot-ok" : s.kind === "attention" ? "dot-warn" : "";
    foot.appendChild(el("div.rail-state", { title: t("state." + s.kind) },
      el("span.dot" + (dot ? "." + dot : "")), el("span.rail-state-label", { text: t("state." + s.kind) })));
    if (doc && doc.version) {
      foot.appendChild(el("div.rail-meta", { text: "v" + doc.version + (doc.console && doc.console.url ? " · " + QM.hostOf(doc.console.url) : "") }));
    }
    if (QM.phone || QM.sample) { return; }
    var badge = document.getElementById("nav-active");
    var active = doc && doc.clients ? doc.clients.active : 0;
    badge.hidden = !(active > 0);
    badge.textContent = String(active || "");
    badge.setAttribute("aria-label", QM.tn("agents.active_count", active || 0));
  }

  var moveSeen = false;
  function renderBanner() {
    var slot = QM.clear(document.getElementById("banner-slot"));
    var s = QM.serviceState(state.overview, state.overviewError);
    if (state.overviewError && state.overviewError.status !== 401) {
      // The service can exit before reporting why the store did not open.
      var lostOpening = state.overviewError.code === "network_error" &&
        state.overview && opening(state.overview.phase);
      slot.appendChild(el("div.banner.banner-danger", { role: "status" },
        el("div.banner-icon", icon("alert")),
        el("div.banner-body", el("div.banner-title", { text: t("state." + s.kind) }),
          el("div.banner-line", { text: lostOpening ? t("state.opening_lost") : s.reasons[0] }))));
      return;
    }
    var moved = state.overview && state.overview.store && state.overview.store.moved;
    if (moved && !moveSeen && !state.starting && s.kind !== "starting") {
      var foreign = moved === "computer";
      var older = moved === "backup" || state.overview.store.older;
      var title = foreign ? "move.computer" : older ? "move.backup" : "move.folder";
      slot.appendChild(el("div.banner.banner-warn", { role: "status" },
        el("div.banner-icon", icon("database")),
        el("div.banner-body",
          el("div.banner-title", { text: t(title) }),
          el("div.banner-line", { text: [foreign && t("move.single_computer"),
            foreign && older && t("move.backup"), older && t("move.forgotten"), t("move.paths"),
            t("move.phone")].filter(Boolean).join(" ") })),
        el("button.icon-btn", { type: "button", "aria-label": t("common.close"),
          on: { click: function () { moveSeen = true; renderBanner(); } } }, icon("close"))));
    }
    if (state.section === "overview") { return; }
    if (s.kind === "starting" || state.starting) {
      slot.appendChild(el("div.banner.banner-starting", { role: "status" },
        el("div.banner-icon", el("span.spinner")),
        el("div.banner-body", el("div.banner-title", { text: t("state.starting") }),
          el("div.banner-line", { text: (s.reasons && s.reasons[0]) || t("state.starting_line") }))));
    }
  }
  QM.renderBanner = renderBanner;

  /* Polling ------------------------------------------------------------------- */
  var timer = null;
  var lastOverview = 0, lastActivity = -Infinity, lastTimes = -Infinity;
  var checkedDisk = false;
  var inflight = { overview: false, activity: false };

  function updateNotice(doc) {
    var update = doc.update;
    if (update && update.notice && update.updated) {
      QM.toast("ok", QM.t("update.changed", update.updated), QM.t("update.stop"));
    }
  }

  function usersDue() {
    return !state.user || performance.now() - lastUsers >= 30000;
  }

  function refreshOverview() {
    if (inflight.overview) { return Promise.resolve(); }
    var requested = state.revision;
    var before = state.overview?.store, usersAtStart = requestedUsers;
    var ready = false, added = false;
    /* A phone checks the service by reading users. Share just this poll's request. */
    var listing = QM.phone && !document.hidden && usersDue() ? QM.api.users() : null;
    inflight.overview = true;
    return Promise.all([
      QM.api.overview(listing).then(function (doc) {
        if (doc.settings && overtaken(requested, doc.settings.revision)) { return; }
        var wasStarting = state.starting || QM.serviceState(state.overview).kind === "starting";
        state.overview = doc;
        state.overviewError = null;
        updateNotice(doc);
        if (doc.settings) { settingsAt(doc.settings.revision); }
        var kind = QM.serviceState(doc).kind;
        if (kind !== "starting") { state.starting = false; }
        if (wasStarting && kind !== "starting") { QM.emit("serving"); }
        ready = kind !== "starting";
      }, function (error) {
        if (error.status || state.overviewError?.code !== "schema_mismatch") {
          state.overviewError = error;
        }
      }),
      QM.api.clients().then(function (data) {
        state.clients = data;
        added = lookForAdds(data);
      }, function () { /* kept */ }),
    ]).then(function () {
      inflight.overview = false;
      if (state.ended) { return; }
      var store = state.overview?.store;
      var changed = before && store &&
        (before.datasets !== store.datasets || before.users !== store.users);
      if (ready && !document.hidden && usersAtStart === requestedUsers &&
          (changed || added && store?.datasets || usersDue())) {
        loadUsers(false, listing).catch(function () { /* retry on the next check */ });
      }
      renderRail();
      renderBanner();
      QM.emit("overview");
    });
  }
  QM.refreshOverview = refreshOverview;

  /* "added": an agent, a command or an import has ended an Add since the last look; a phone,
     which is told no numbers, takes every return to the page for one. `back`: the page was out
     of sight meanwhile. Only then is a list on the screen read again, so that no row moves under
     its reader; else it is read again when its section is opened next. */
  var addsHeld = null, away = false;
  function lookForAdds(data) {
    var listed = Array.isArray(data.clients), back = away;
    var ended = listed ? data.clients.reduce(function (sum, c) { return sum + (c.counts && c.counts.add || 0); }, 0) : null;
    var more = listed ? addsHeld !== null && ended !== addsHeld : back;
    addsHeld = ended;
    away = false;
    if (more) { QM.emit("added", back); }
    return more;
  }

  function refreshActivity() {
    if (inflight.activity) { return Promise.resolve(); }
    inflight.activity = true;
    var after = state.lastSeq;
    return QM.api.activity(after, 500).then(function (data) {
      var events = Array.isArray(data.events) ? data.events : [];
      var fresh = events.filter(function (e) { return e && typeof e.seq === "number" && e.seq > after; });
      if (typeof data.last_seq === "number" && data.last_seq < after) {
        state.events = [];  /* the service restarted: its feed starts again */
        fresh = events;
      }
      state.events = state.events.concat(fresh).slice(-1000);
      if (typeof data.last_seq === "number") { state.lastSeq = data.last_seq; }
      else if (fresh.length) { state.lastSeq = fresh[fresh.length - 1].seq; }
      state.activityLoaded = true;
      inflight.activity = false;
      QM.emit("activity", fresh);
      if (events.length >= 500) { refreshActivity(); }
    }, function () { inflight.activity = false; });
  }
  QM.refreshActivity = refreshActivity;

  function tick(force) {
    if (state.ended) { return; }
    if (document.visibilityState !== "visible" && !force) { return; }
    var now = performance.now();
    if (force || now - lastOverview >= 5000) {
      lastOverview = now;
      checkedDisk = false;
      refreshOverview();
    }
    if ((state.section === "activity" || state.section === "overview") && (force || now - lastActivity >= 3000)) {
      lastActivity = now; refreshActivity();
    }
    if (now - lastTimes >= 15000) { lastTimes = now; QM.refreshTimes(); }
  }
  function startPolling() { if (!timer) { timer = setInterval(function () { tick(false); }, 1000); } }
  function stopPolling() { if (timer) { clearInterval(timer); timer = null; } }
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") {
      lastUsers = -Infinity;
      tick(true);
    } else { away = true; }
  });

  /* Coming back --------------------------------------------------------------- */

  /* A tab that already holds a page key (back from the memory universe page, or a reload) draws
     the shell and the section's skeleton in its first frame instead of the full-screen opening
     screen. It shows no data: every read still needs the cookie and the key, and a 401 still
     ends the session (sessionEnded replaces the shell). Only sections with a skeleton do this. */
  function warmShell() {
    if (!QM.api.hasKey() || codeFromHash()) { return; }
    var name = (location.hash || "").replace(/^#/, "").split(/[?&/]/)[0];
    var view = QM.views[name];
    if (SECTIONS.indexOf(name) < 0 || !view || !view.skeleton) { return; }
    showApp();
    markSection(name);
    updateTitle(name);
    view.skeleton(document.getElementById("view-" + name));
  }

  /* The page is shown again from the back/forward cache: nothing it holds may be older than
     the store (a memory forgotten meanwhile leaves at once), so open overlays close and every
     view reads again. */
  function onPageShow(e) {
    if (!e.persisted || state.ended) { return; }
    QM.closeAllOverlays();
    tick(true);
    QM.emit("page-restored");
  }

  /* A cross-document view transition (app.css) lasts about 250 ms; a page that is slow to draw
     its first frame cuts it short instead of holding the old picture. */
  var TRANSITION_MAX_MS = 600;
  function onPageReveal(e) {
    var transition = e.viewTransition;
    if (!transition) { return; }
    var timer = window.setTimeout(function () { transition.skipTransition(); }, TRANSITION_MAX_MS);
    transition.finished.then(function () { window.clearTimeout(timer); }, function () { window.clearTimeout(timer); });
  }

  /* Boot ---------------------------------------------------------------------- */
  function boot() {
    /* route() owns the scroll position; the memories list restores its own (views-memories.js) */
    if ("scrollRestoration" in history) { history.scrollRestoration = "manual"; }
    window.addEventListener("pagereveal", onPageReveal);
    window.addEventListener("pageshow", onPageShow);
    if (QM.sample) {
      var launch = new URLSearchParams(location.hash.slice(1));
      if (launch.has("city") && codeFromHash()) {
        QMPrefs.resetSample();
        if (["setup", "console"].includes(launch.get("from"))) {
          QMPrefs.tab.setItem("fromTab", launch.get("from"));
        }
        var language = launch.get("lang");
        if (language === "en" || language === "zh") { pref("lang", language); }
      }
    }
    QM.i18n.init(pref("lang"));
    applyTheme(pref("theme") || "auto");
    if (QM.phone || QM.sample) {
      if (QM.phone) { document.documentElement.classList.add("phone"); }
      document.querySelectorAll(".nav-item").forEach(function (item) {
        if (SECTIONS.indexOf(item.dataset.section) < 0) { item.remove(); }
      });
    }
    QM.loadIcons();
    QM.bindSamples?.();
    warmShell();
    QM.api.on("session", sessionEnded);
    QM.api.on("storage", function () {
      /* One early check per interval, even if refreshing the page meets the same fault. */
      if (checkedDisk || QM.phone || state.ended || !state.overview || state.overviewError ||
          storeTrouble(state.overview.store || {})) { return; }
      checkedDisk = true;
      refreshOverview();
    });
    if (QM.memoryPhotos) { QM.memoryPhotos.wire(); }
    QM.followAdds();
    QM.api.on("starting", function () {
      if (!state.starting) { state.starting = true; renderBanner(); }
    });
    if (window.matchMedia) {
      var mq = window.matchMedia("(prefers-color-scheme: dark)");
      var onChange = function () { QM.emit("prefs"); };
      if (mq.addEventListener) { mq.addEventListener("change", onChange); }
    }

    /* A sign-in link opened again in this tab changes only its fragment, which loads nothing:
       the tab, even on the ended screen, would keep its old state until a reload. Only boot
       trades a code, so a fragment that brings one loads the page again (boot then removes the
       code from the address, which fires no hashchange). Listening from here covers the ended
       screen, which the shell's own listener below is never added for. */
    window.addEventListener("hashchange", function () {
      if (codeFromHash()) { location.reload(); }
    });

    var code = codeFromHash();
    var listing;
    var redeem = code ? QM.api.session(code).then(null, function (error) {
      state.linkRefused = !!(error && error.code === "console_code_invalid");
      state.staleCode = state.linkRefused ? code : null;
      state.reopen = state.linkRefused && !!(error.body && error.body.reopen === true);
      return null;
    }) : Promise.resolve(null);
    if (QM.sample && launch.has("city")) {
      redeem.then(async function () {
        history.replaceState(null, "", location.pathname + "#city");
        if (state.linkRefused || !QM.api.hasKey()) { sessionEnded(); return; }
        document.title = t("sample.name") + " · QuoteMem";
        QM.demo = await QMPrefs.demo();
        await QM.demo.mount(t, function (listener) { QM.on("lang", listener); }, QM.api.demo, true);
        if (state.ended) { return; }
        showScreen(function (card) {
          QM.demo.welcome(card, function () { location.replace(city); });
        });
      });
      return;
    }
    redeem.then(async function () {
      if (code) {
        var keep = (location.hash || "").replace(/(^#|&)code=[0-9a-fA-F]+/, "").replace(/^#&?/, "");
        history.replaceState(null, "", location.pathname + location.search + "#" + (keep || "overview"));
      }
      if (QM.sample) {
        QM.demo = await QMPrefs.demo();
        QM.demo.mount(t, function (listener) { QM.on("lang", listener); }, QM.api.demo);
      }
      if (QM.phone) {
        listing = QM.api.users();
        return QM.api.overview(listing);
      }
      return QM.api.overview();
    }).then(function (doc) {
      state.linkRefused = false;
      state.overview = doc;
      lastOverview = performance.now();
      if (doc.settings) { settingsAt(doc.settings.revision); }
      return Promise.all([
        QM.api.clients().then(function (c) { state.clients = c; lookForAdds(c); }, function () { return null; }),
        loadUsers(false, listing).then(null, function () { state.users = []; return null; }),
      ]);
    }).then(function () {
      if (state.ended) { return; }
      showApp();
      updateNotice(state.overview);
      renderRail();
      document.getElementById("user-select").addEventListener("change", function (e) { setUser(e.target.value); });
      document.getElementById("theme-toggle").addEventListener("click", function () {
        QM.setTheme(THEMES[(THEMES.indexOf(QM.theme) + 1) % THEMES.length]);
      });
      window.addEventListener("hashchange", route);
      route();
      startPolling();
    }, function (error) {
      if (state.ended) { return; }
      if (error && error.status === 401) { sessionEnded(); return; }
      showScreen(function (card) {
        card.appendChild(el("span.screen-mark", { "aria-hidden": "true" }));
        card.appendChild(el("h1.screen-title", { text: t("state." + (error ? QM.serviceState(null, error).kind : "unreachable")) }));
        card.appendChild(el("p.screen-line", { text: QM.describeError(error) }));
        card.appendChild(el("button.btn.btn-primary", { type: "button", on: { click: function () { location.reload(); } } },
          icon("refresh"), el("span", { text: t("common.retry") })));
      });
    });
  }

  QM.on("lang", function () {
    updateTitle();
    renderUsers();
    renderRail();
    renderBanner();
    applyTheme(QM.theme);
  });

  if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", boot); }
  else { boot(); }
})();
