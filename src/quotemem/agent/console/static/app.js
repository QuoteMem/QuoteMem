/* QuoteMem console: boot, session, routing, polling and the shell. */
(function () {
  "use strict";
  var QM = window.QM;
  var el = QM.el, icon = QM.icon, t = QM.t;
  var SECTIONS = ["overview", "agents", "memories", "source", "activity", "cloud", "settings"];

  if (QM.phone) { SECTIONS = ["memories", "source"]; }

  var state = QM.state = {
    section: null,
    overview: null,
    overviewError: null,
    clients: null,
    users: null,
    user: null,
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
    try {
      if (value === undefined) { return window.localStorage.getItem("quotemem.console." + key); }
      if (value === null) { window.localStorage.removeItem("quotemem.console." + key); }
      else { window.localStorage.setItem("quotemem.console." + key, value); }
    } catch (e) { /* storage may be unavailable */ }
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
      card.appendChild(el("img.screen-mark", { src: "logo.svg", alt: "", width: 64, height: 64 }));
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
    updateTitle();
    if (previous && QM.views[previous] && QM.views[previous].hide) { QM.views[previous].hide(); }
    var view = QM.views[name];
    if (view) {
      if (!view.mounted) { view.mount(document.getElementById("view-" + name)); view.mounted = true; }
      if (view.show) { view.show(); }
    }
    updatePicker();
    if (previous) { document.getElementById("main").focus({ preventScroll: true }); window.scrollTo(0, 0); }
    tick(true);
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
    document.title = t("nav." + name) + " · QuoteMem";
  }

  /* The picker. A one-user service (the default): its user, the one every app saves under,
     then, in a group of their own, the other users the store holds that have memories ("not
     written by your apps"), with their counts; with no such user (and none shown) the picker
     is hidden. A multi-user service, or one that names no default user: every stored user. */
  function pickerUsers() {
    var def = state.multiUser ? null : state.defaultUser;
    var counts = state.otherCounts || {};
    var others = (state.users || []).filter(function (u) {
      return u.user_id !== def && (!def || counts[u.user_id] > 0 || u.user_id === state.user);
    });
    return { def: def, others: others, counts: counts };
  }
  function updatePicker() {
    var name = state.section || "overview";
    var noUser = name === "agents" || name === "activity" || name === "cloud" || name === "settings";
    var listed = pickerUsers();
    document.getElementById("user-pick").hidden = noUser || (listed.def ? !listed.others.length : listed.others.length < 2);
  }
  QM.updatePicker = updatePicker;

  function renderUsers() {
    var select = document.getElementById("user-select");
    QM.clear(select);
    var listed = pickerUsers();
    if (listed.def) {
      var shown = (state.users || []).filter(function (u) { return u.user_id === listed.def; })[0];
      select.appendChild(el("option", { value: listed.def, text: ((shown && shown.label) || listed.def) + " · " + t("user.default") }));
      if (listed.others.length) {
        select.appendChild(el("optgroup", { label: t("user.others") }, listed.others.map(function (u) {
          var n = listed.counts[u.user_id];
          return el("option", { value: u.user_id, text: (u.label || u.user_id) + (n > 0 ? " · " + QM.tn("user.n_memories", n) : "") });
        })));
      }
    } else {
      listed.others.forEach(function (u) { select.appendChild(el("option", { value: u.user_id, text: u.label || u.user_id })); });
    }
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
      if (id) { window.sessionStorage.setItem(VIEW_USER, id); } else { window.sessionStorage.removeItem(VIEW_USER); }
    } catch (e) { /* storage may be unavailable */ }
  }
  function shownBefore() {
    try { return window.sessionStorage.getItem(VIEW_USER); } catch (e) { return null; }
  }

  function setUser(id) {
    if (!id || id === state.user) { return; }
    showUser(id);
    pref("user", id);
    var select = document.getElementById("user-select");
    if (select.value !== id) { select.value = id; }
    QM.emit("user", id);
  }
  QM.setUser = setUser;

  /* How many memories each other user holds (one listing each, read again when the users change
     or after five minutes; at most OTHER_COUNTED users). */
  var OTHER_COUNTED = 50;
  var COUNTS_EVERY_MS = 300000;
  var countedFor = null;
  var countedAt = 0;
  function countOthers() {
    var def = state.multiUser ? null : state.defaultUser;
    var others = (state.users || []).map(function (u) { return u.user_id; }).filter(function (id) {
      return id !== def;
    }).slice(0, OTHER_COUNTED);
    var key = others.join("\n");
    if (!def || (key === countedFor && Date.now() - countedAt < COUNTS_EVERY_MS)) { return Promise.resolve(); }
    countedFor = key;
    countedAt = Date.now();
    return Promise.all(others.map(function (id) {
      return QM.api.memories({ user_id: id, status: "all", limit: 1 }).then(function (data) {
        var c = (data && data.counts) || {};
        return [id, (c.current || 0) + (c.past || 0) + (c.possibly_outdated || 0)];
      }, function () { return [id, null]; });
    })).then(function (pairs) {
      var counts = {};
      pairs.forEach(function (p) { if (p[1] !== null) { counts[p[0]] = p[1]; } });
      state.otherCounts = counts;
      renderUsers();
      QM.emit("users");
    });
  }

  var lastUsers = 0;
  function loadUsers() {
    lastUsers = Date.now();
    return QM.api.users().then(function (data) {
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
      renderUsers();
      QM.emit("users");
      if (changed && pick) { QM.emit("user", pick); }
      countOthers().then(null, function () { return null; });
      return users;
    });
  }
  QM.loadUsers = loadUsers;

  /* Service state, shared by the banner, the rail and the overview */
  QM.serviceState = function (doc, error) {
    if (error && error.code === "network_error") { return { kind: "unreachable" }; }
    if (!doc) { return { kind: "unknown" }; }
    var phase = doc.phase;
    if (phase === "probing" || phase === "opening") {
      var why = null;
      var probe = doc.probe || {};
      if (probe.ok === false && probe.code) {
        why = t("state.probe_failed", { role: t("provider." + (probe.role === "embedding" ? "embedding" : "chat")), code: probe.code });
        if (probe.hint) { why += " " + probe.hint; }
      } else { why = t(phase === "probing" ? "state.probing" : "state.opening"); }
      return { kind: "starting", reasons: [why] };
    }
    if (phase === "stopping") { return { kind: "stopping", reasons: [t("state.stopping_line")] }; }
    var reasons = [];
    var providers = doc.providers || {};
    ["chat", "embedding"].forEach(function (role) {
      var p = providers[role];
      if (p && p.consecutive_failures > 0) {
        reasons.push(t("state.provider_failing", { role: t("provider." + role), code: p.last_failure || "?" }));
      }
    });
    var spend = doc.spend;
    if (spend && spend.exhausted) { reasons.push(t("state.spend_reached")); }
    var store = doc.store || {};
    if (store.unavailable) { reasons.push(t("state.store_unavailable", { code: store.unavailable })); }
    if (Array.isArray(store.quarantined_users) && store.quarantined_users.length) {
      reasons.push(QM.tn("state.quarantined", store.quarantined_users.length));
    }
    if (Array.isArray(store.forget_attention_users) && store.forget_attention_users.length) {
      reasons.push(QM.tn("state.forget_attention", store.forget_attention_users.length));
    }
    return { kind: reasons.length ? "attention" : "running", reasons: reasons };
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
    if (QM.phone) { return; }
    var badge = document.getElementById("nav-active");
    var active = doc && doc.clients ? doc.clients.active : 0;
    badge.hidden = !(active > 0);
    badge.textContent = String(active || "");
    badge.setAttribute("aria-label", QM.tn("agents.active_count", active || 0));
  }

  function renderBanner() {
    var slot = QM.clear(document.getElementById("banner-slot"));
    if (state.overviewError && state.overviewError.status !== 401) {
      // The service can exit before reporting why the store did not open.
      var lostOpening = state.overviewError.code === "network_error" &&
        state.overview && state.overview.phase === "opening";
      slot.appendChild(el("div.banner.banner-danger", { role: "status" },
        el("div.banner-icon", icon("alert")),
        el("div.banner-body", el("div.banner-title", { text: t("state.unreachable") }),
          el("div.banner-line", { text: lostOpening ? t("state.opening_lost") : QM.describeError(state.overviewError) }))));
      return;
    }
    if (state.section === "overview") { return; }
    var s = QM.serviceState(state.overview);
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
  var lastOverview = 0, lastActivity = 0, lastTimes = 0;
  var inflight = { overview: false, activity: false };

  function refreshOverview() {
    if (inflight.overview) { return Promise.resolve(); }
    inflight.overview = true;
    return Promise.all([
      QM.api.overview().then(function (doc) {
        if (typeof doc.now_ms === "number") { QM.clockSkew = doc.now_ms - Date.now(); }
        var wasStarting = state.starting || QM.serviceState(state.overview).kind === "starting";
        state.overview = doc;
        state.overviewError = null;
        var kind = QM.serviceState(doc).kind;
        if (kind !== "starting") { state.starting = false; }
        if (wasStarting && kind !== "starting") { QM.emit("serving"); }
        /* Users the store could not list while it opened, and users that agents add later. */
        if (kind !== "starting" && (!state.user || Date.now() - lastUsers >= 30000)) {
          loadUsers().then(null, function () { return null; });
        }
      }, function (error) { state.overviewError = error; }),
      QM.api.clients().then(function (data) { state.clients = data; }, function () { /* kept */ }),
    ]).then(function () {
      inflight.overview = false;
      if (state.ended) { return; }
      renderRail();
      renderBanner();
      QM.emit("overview");
    });
  }
  QM.refreshOverview = refreshOverview;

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
    var now = Date.now();
    if (force || now - lastOverview >= 5000) { lastOverview = now; refreshOverview(); }
    if ((state.section === "activity" || state.section === "overview") && (force || now - lastActivity >= 3000)) {
      lastActivity = now; refreshActivity();
    }
    if (now - lastTimes >= 15000) { lastTimes = now; QM.refreshTimes(); }
  }
  function startPolling() { if (!timer) { timer = setInterval(function () { tick(false); }, 1000); } }
  function stopPolling() { if (timer) { clearInterval(timer); timer = null; } }
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") { tick(true); }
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
    QM.i18n.init(pref("lang"));
    applyTheme(pref("theme") || "auto");
    if (QM.phone) {
      document.documentElement.classList.add("phone");
      document.querySelectorAll(".nav-item").forEach(function (item) {
        if (SECTIONS.indexOf(item.dataset.section) < 0) { item.remove(); }
      });
    }
    QM.loadIcons();
    warmShell();
    QM.api.on("session", sessionEnded);
    if (QM.memoryPhotos) { QM.memoryPhotos.wire(); }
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
    var redeem = code ? QM.api.session(code).then(null, function (error) {
      state.linkRefused = !!(error && error.code === "console_code_invalid");
      state.staleCode = state.linkRefused ? code : null;
      state.reopen = state.linkRefused && !!(error.body && error.body.reopen === true);
      return null;
    }) : Promise.resolve(null);
    redeem.then(function () {
      if (code) {
        var keep = (location.hash || "").replace(/(^#|&)code=[0-9a-fA-F]+/, "").replace(/^#&?/, "");
        history.replaceState(null, "", location.pathname + location.search + "#" + (keep || "overview"));
      }
      return QM.api.overview();
    }).then(function (doc) {
      state.linkRefused = false;
      state.overview = doc;
      if (typeof doc.now_ms === "number") { QM.clockSkew = doc.now_ms - Date.now(); }
      return Promise.all([
        QM.api.clients().then(function (c) { state.clients = c; }, function () { return null; }),
        loadUsers().then(null, function () { state.users = []; return null; }),
      ]);
    }).then(function () {
      if (state.ended) { return; }
      showApp();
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
        card.appendChild(el("img.screen-mark", { src: "logo.svg", alt: "", width: 64, height: 64 }));
        card.appendChild(el("h1.screen-title", { text: t("state.unreachable") }));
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
