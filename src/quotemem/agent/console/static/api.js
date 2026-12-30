/* QuoteMem console: the JSON API client.
   Same-origin requests only. A session is an HttpOnly cookie plus a page key, which
   every request carries in x-quotemem-console: the cookie reaches any program on this
   computer's loopback address, the key stays with this page (sessionStorage is per origin,
   port included). */
(function () {
  "use strict";
  var QM = window.QM = window.QM || {};
  QM.phone = window.location?.protocol === "https:";
  QM.sample = !!globalThis.QMPrefs?.sample;
  var BASE = "api/";
  var KEY_STORE = "quotemem.console.key";
  var key = null;
  function pageStore() {
    if (QM.sample) { return QMPrefs.tab; }
    return QM.phone ? window.localStorage : window.sessionStorage;
  }
  function addStore() { return QM.sample ? QMPrefs.tab : window.localStorage; }
  try { key = pageStore().getItem(KEY_STORE); } catch (e) { key = null; }
  function setKey(value) {
    key = typeof value === "string" && /^[0-9a-f]{64}$/.test(value) ? value : null;
    try {
      if (key) { pageStore().setItem(KEY_STORE, key); } else { pageStore().removeItem(KEY_STORE); }
    } catch (e) { /* storage may be unavailable: the key stays in memory */ }
  }

  /* message: a refusal of the program begins with its code, which errorCode shows at the end.
     request: the id of the request's line in the service's log (requestId), when it has one.
     starting: the store is not open yet. Every other 503 has a code of its own. */
  function ApiError(status, code, message, body, request) {
    this.status = status;
    this.code = code || ("http_" + status);
    this.message = message && message.indexOf(this.code + ": ") === 0 ? message.slice(this.code.length + 2) : message || "";
    this.body = body;
    this.request = request || "";
    this.starting = status === 503 && (!code || code === "service_unhealthy");
  }
  function requestId(response) {
    var id = response.headers?.get("x-quotemem-request");
    return /^[a-z]{10}$/.test(id || "") ? id : "";
  }

  var listeners = { session: [], starting: [], ready: [], add: [], storage: [] };
  function emit(kind, detail) { listeners[kind].forEach(function (fn) { fn(detail); }); }

  /* signal (optional): an AbortSignal that cancels the request; it then rejects with code
     "aborted" and nothing is reported. */
  function request(method, route, body, signal) {
    var init = {
      method: method,
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Accept": "application/json" },
    };
    if (route === "overview" && typeof document !== "undefined" && !document.hidden) {
      init.headers["x-quotemem-notices"] = "1";
    }
    if (signal) { init.signal = signal; }
    if (key && route !== "session") { init.headers["x-quotemem-console"] = key; }
    if (method === "POST") {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body || {});
    }
    return fetch(BASE + route, init).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        if (text) { try { data = JSON.parse(text); } catch (e) { data = null; } }
        if (response.ok) {
          if (route !== "session") { emit("ready"); }
          return data === null ? {} : data;
        }
        var code = data && typeof data.code === "string" ? data.code : null;
        var message = data && typeof data.message === "string" ? data.message : "";
        var error = new ApiError(response.status, code, message, data, requestId(response));
        error.retryAfter = Number(response.headers?.get("Retry-After")) || (code === "photos_settling" ? 1 : 0);
        if (response.status === 401 && route !== "session") { emit("session", error); }
        if (error.starting) { emit("starting", error); }
        if (route === "add" || route === "forget/prepare") { QM.demo?.chatFailed(); }
        if (code === "storage_failed" || code === "storage_full" || code === "disk_full") {
          emit("storage", error);
        }
        throw error;
      });
    }, function () {
      throw new ApiError(0, signal && signal.aborted ? "aborted" : "network_error", "");
    });
  }

  /* Only user reads have a forget mark. Startup reads can still receive Retry-After.
     A running forget can refuse a user read: it waits for the
     forget and asks again (universe/preload.js). `told`, when given, hears whether one holds the
     answer up, and ends the asking by answering false, as an aborted `signal` does. */
  function read(route, body, told, signal) {
    var look = body && function () {
      return QM.api.graphMark(body.user_id).catch(function () { return null; });
    };
    return window.QMUniverse.delivered(function () {
      return request(body ? "POST" : "GET", route, body, signal);
    }, look, told || (signal && function () { return !signal.aborted; }));
  }

  /* What an error says: the page's words for its code, then the service's own message. The
     service writes in English, so a Chinese page shows only a message that is in Chinese.
     When neither says anything, plain words for what the code or the status means. A model that
     the day's cap keeps from being called is told by the cap: the overview knows it. */
  function describeError(error) {
    if (!error) { return ""; }
    if (error instanceof ApiError) {
      var spend = QM.state && QM.state.overview && QM.state.overview.spend;
      if (spend && spend.totals_incomplete && spend.exhausted &&
          (error.code === "provider_unavailable" || error.code === "spend_cap_reached")) {
        return QM.t("fault.why.spend_reset") + " " + errorCode(error);
      }
      if (error.code === "provider_unavailable" && spend && spend.exhausted) {
        return QM.t("code.spend_cap_reached") + " " + errorCode(error);
      }
      var known = QM.i18n && QM.i18n.has("code." + error.code) ? QM.t("code." + error.code) : null;
      var said = QM.i18n && QM.i18n.lang === "zh" && !/[\u4e00-\u9fff]/.test(error.message) ? "" : error.message;
      var parts = [];
      if (known && !said.startsWith(known)) { parts.push(known); }
      if (said) { parts.push(said); }
      if (!parts.length) {
        parts.push(QM.t("refused." + (QM.i18n.has("refused." + error.code) ? error.code
          : error.status === 429 || error.status === 503 ? "busy" : "failed")));
      }
      parts.push(errorCode(error));
      return parts.join(" ");
    }
    return String(error.message || error);
  }
  /* The sentence for the service's own words of a failure, the likeliest cause first. */
  function faultText(words) {
    var keys = [];
    (words || []).forEach(function (word) { keys.push("fault.why." + word, "code." + word, "refused." + word); });
    return QM.t(keys.filter(QM.i18n.has)[0] || "fault.why.unknown");
  }
  /* What somebody who helps the user needs: the code, the status and the request's id. */
  function errorCode(error) {
    return "(" + [error.code, error.status, error.request].filter(Boolean).join(" · ") + ")";
  }

  /* After an Add, a forget, a user's deletion or a change of the privacy-data setting, an open
     memory universe page (in another tab of this browser) reloads: it listens for a change of this key. Only a time is stored. */
  var CHANGED_STORE = "quotemem.console.changed";
  function changed(data) {
    try { addStore().setItem(CHANGED_STORE, String(Date.now())); } catch (e) { /* unavailable */ }
    return data;
  }

  /* One console sitting: the notes added from this page together are one conversation
     (session_id console-<32 hex>), so a note reads the notes before it as context ("she" finds
     the note naming her) and a correction typed right after stays ordered behind its original.
     The id is made when the page loads and lives in this page's memory only (no other frame
     of the tab makes Adds): a reload starts a new sitting, and so does an Add after
     SITTING_IDLE_MS without one or on another local day, so a sitting never reaches back to
     another day. A diary entry is a conversation of its own and takes no sitting. */
  var SITTING_IDLE_MS = 30 * 60 * 1000;
  function newId() {
    var bytes = new Uint8Array(16), random = window.crypto || (typeof crypto === "undefined" ? null : crypto);
    if (random && random.getRandomValues) { random.getRandomValues(bytes); }
    else { for (var i = 0; i < bytes.length; i++) { bytes[i] = Math.floor(Math.random() * 256); } }
    return "console-" + Array.prototype.map.call(bytes, function (b) { return (b < 16 ? "0" : "") + b.toString(16); }).join("");
  }
  function newSitting(now) { return { id: newId(), last: now }; }
  function localDay(ms) { var d = new Date(ms); return d.getFullYear() + "-" + d.getMonth() + "-" + d.getDate(); }
  var sitting = newSitting(Date.now());
  function sittingId() {
    var now = Date.now();
    if (now - sitting.last >= SITTING_IDLE_MS || now < sitting.last || localDay(now) !== localDay(sitting.last)) {
      sitting = newSitting(now);
    }
    sitting.last = now;
    return sitting.id;
  }

  /* Adds. One click is one request: the page names it once (request_id, session, time and offset)
     and sends that same request until it reads the final answer, so a lost answer, a reload or a
     restart of the service never makes a second Add. Until then this browser keeps it, and it
     goes on when the console is opened again; on a phone only the open page keeps it, and
     signing out ends it. An Add here is
     {user, at, body, saved, error, done, answer}: saved once the service answered that it holds
     the words (202), error while the last try got no answer or was put off, done with its answer
     or with the refusal in error. "add" is emitted at each change. */
  var ADDS_STORE = "quotemem.console.adds";
  var FIRST_RESEND_MS = 1000, MAX_RESEND_MS = 5000, MAX_PUT_OFF_MS = 3600000;
  /* Refusals for now. Any other 4xx is final. */
  var PUT_OFF = [401, 408, 425, 429];
  var adds = [], loaded = false;

  function keptAdds() {
    try {
      var kept = JSON.parse(addStore().getItem(ADDS_STORE));
      return (Array.isArray(kept) ? kept : []).filter(function (k) {
        return k && k.body && typeof k.body.request_id === "string" && typeof k.body.text === "string";
      });
    } catch (e) { return []; }
  }
  function isKept(add) { return keptAdds().some(function (k) { return k.body.request_id === add.body.request_id; }); }
  /* Keep, or with keep false remove, what is needed to go on with an Add. */
  function store(add, keep) {
    if (QM.phone) { add.kept = false; return; }
    var kept = keptAdds().filter(function (k) { return k.body.request_id !== add.body.request_id; });
    if (keep) { kept.push({ at: add.at, saved: add.saved, body: add.body }); }
    try {
      if (kept.length) { addStore().setItem(ADDS_STORE, JSON.stringify(kept)); }
      else { addStore().removeItem(ADDS_STORE); }
    } catch (e) { /* storage may be unavailable: this page still follows the Add */ }
    add.kept = keep && isKept(add);
  }
  function track(kept) {
    var add = { user: kept.body.user_id, at: kept.at, body: kept.body, saved: !!kept.saved, kept: true,
      error: null, done: false, answer: null, sending: null, timer: null, tries: 0 };
    adds.push(add);
    return add;
  }
  function settle(add, answer, error) {
    clearTimeout(add.timer);
    add.done = true; add.answer = answer; add.error = error;
    adds = adds.filter(function (a) { return a !== add; });
    store(add, false);
    if (answer) { changed(answer); }
    emit("add", add);
    goOn();
  }
  /* Adopt earlier clicks from other tabs before appending a new one. The queue keeps
     their order even when the clock repeats a time or goes back. */
  function firstUnsaved(userId) {
    keptAdds().forEach(function (kept) {
      if (kept.body.user_id === userId && !kept.saved &&
          !adds.some(function (a) { return a.body.request_id === kept.body.request_id; })) {
        emit("add", track(kept));
      }
    });
    return adds.find(function (a) { return a.user === userId && !a.saved; });
  }
  function failing(add, error) {
    var news = (add.error && add.error.code) !== (error && error.code);
    add.error = error;
    if (news) { emit("add", add); }
  }
  /* One try, unless another is on its way. What a user wrote is saved in the order they wrote
     it: a request to forget never passes the words before it. */
  function sendAdd(add) {
    if (add.sending || add.done) { return add.sending || Promise.resolve(); }
    /* Another tab stopped it, or read its answer. */
    if (add.kept && !add.saved && !isKept(add)) { settle(add, null, null); return Promise.resolve(); }
    clearTimeout(add.timer);
    add.timer = null;
    var first = add.saved ? add : firstUnsaved(add.user);
    if (first !== add) { failing(add, first.error); return first.timer ? Promise.resolve() : sendAdd(first); }
    add.sending = request("POST", "add", add.body).then(function (data) {
      add.sending = null;
      if (add.done) { return; }
      if (data.status !== "pending") { settle(add, data, null); return; }
      var news = !add.saved || !!add.error;
      add.saved = true; add.error = null;
      later(add, 0);
      /* Signing out in another tab took it away: it is not kept again. */
      if (news) { store(add, !add.kept || isKept(add)); emit("add", add); goOn(); }
    }, function (error) {
      add.sending = null;
      if (add.done) { return; }
      if (error.status >= 400 && error.status < 500 && PUT_OFF.indexOf(error.status) < 0) { settle(add, null, error); return; }
      failing(add, error);
      /* An ended session waits for the next sign-in (resumeAdds). */
      if (error.status !== 401) { later(add, error.retryAfter * 1000); }
      /* What waits behind it waits for the same reason. */
      adds.forEach(function (a) { if (a.user === add.user && !a.saved && !a.timer && !a.sending) { failing(a, error); } });
    });
    return add.sending;
  }
  function later(add, putOff) {
    var wait = Math.min(MAX_RESEND_MS, FIRST_RESEND_MS * Math.pow(1.25, add.tries++));
    add.timer = setTimeout(function () { add.timer = null; sendAdd(add); }, Math.max(wait, Math.min(putOff || 0, MAX_PUT_OFF_MS)));
  }
  /* Send what waits for no timer: also an Add behind one that was saved or ended. */
  function goOn() { adds.slice().forEach(function (add) { if (!add.timer) { sendAdd(add); } }); }
  function resumeAdds() {
    if (!loaded) {
      loaded = true;
      keptAdds().forEach(function (kept) {
        if (!adds.some(function (a) { return a.body.request_id === kept.body.request_id; })) { emit("add", track(kept)); }
      });
    }
    goOn();
  }
  /* Resolves once the service holds everything the user wrote here; rejects when a try fails. */
  function allSaved(userId) {
    var first = firstUnsaved(userId);
    if (!first) { return Promise.resolve(); }
    return sendAdd(first).then(function () {
      if (!first.saved && !first.done) { throw new ApiError(0, "words_unsaved", ""); }
      return allSaved(userId);
    });
  }
  /* End these Adds here, whatever becomes of a try that arrived. */
  function drop(these) {
    these.forEach(function (add) { add.done = true; });
    these.forEach(function (add) { settle(add, null, null); });
  }
  /* How often the user was erased when this page last read its users (app.js): the service takes
     no words from before an erasure the page did not know of. */
  function erased(userId) {
    var row = ((QM.state && QM.state.users) || []).find(function (user) { return user.user_id === userId; });
    return (row && row.erased) || 0;
  }
  var afterWrite = null;
  QM.adds = {
    send: function (userId, text, diaryDate) {
      var now = Date.now();
      // Read the offset on the entry's day, which may be on the other side of a clock change.
      var at = diaryDate ? new Date(diaryDate + "T12:00") : new Date(now + (QM.dateSkew || 0));
      var body = { user_id: userId, text: text, request_id: newId(), utc_offset_minutes: -at.getTimezoneOffset(), erased: erased(userId) };
      if (diaryDate) { body.diary_date = diaryDate; } else { body.session_id = sittingId(); body.timestamp = at.toISOString(); }
      if (!diaryDate && afterWrite && afterWrite[0] > at.getTime()) {
        body.after_write = afterWrite;
      }
      var first = firstUnsaved(userId);
      var add = track({ at: now, body: body });
      store(add, true);
      /* A click tries at once, also what waits before it. */
      if (first) { add.error = first.error; }
      sendAdd(first || add);
      return add;
    },
    /* Go on with what this browser keeps and with what an ended session stopped. */
    resume: resumeAdds,
    /* Send it no more. A try that arrived is still finished by the service. */
    stop: function (add) { settle(add, null, null); },
    /* Whether the service does not hold some of them yet: signing out gives these up. */
    unsaved: function () { return keptAdds().concat(adds).some(function (a) { return !a.saved; }); },
  };

  QM.ApiError = ApiError;
  QM.describeError = describeError;
  QM.faultText = faultText;
  QM.errorCode = errorCode;
  QM.requestId = requestId;
  /* How far this browser's clock is from the two clocks an overview gives: the service's, which
     never runs backwards and with which its times are compared (QM.now), and the computer's own,
     which says what day it is (QM.dateNow). */
  function clocks(doc) {
    afterWrite = doc.after_write || null;
    var here = Date.now();
    if (typeof doc.now_ms === "number") { QM.clockSkew = doc.now_ms - here; }
    if (typeof doc.computer_ms === "number") { QM.dateSkew = doc.computer_ms - here; }
    return doc;
  }

  QM.api = {
    on: function (kind, fn) { listeners[kind].push(fn); },
    /* Whether this tab holds a page key; it says nothing of whether the session is still valid. */
    hasKey: function () { return key !== null; },
    /* The page key, for the requests of the assistant, which streams its answers. */
    pageKey: function () { return key; },
    session: function (code) {
      return request("POST", "session", { code: code }).then(function (data) { setKey(data.key); return data; });
    },
    /* A stale link's page asks the service for a fresh sign-in: the tray icon opens a new window
       with a new code. The answer holds no code. */
    reopen: function (code) { return request("POST", "reopen", { code: code }); },
    /* What this browser keeps goes with the session, answered or not: whoever opens the console
       next neither reads nor sends it. */
    logout: function () {
      afterWrite = null;
      try { addStore().removeItem(ADDS_STORE); } catch (e) { /* storage may be unavailable */ }
      drop(adds.slice());
      return request("POST", "logout", {}).then(function (data) { setKey(null); return data; });
    },
    phoneAccess: function (body) { return request("POST", "phone", body); },
    overview: function (listing) {
      if (QM.phone) {
        return (listing || QM.api.users()).then(function () { return { phase: "serving" }; });
      }
      return read("overview").then(clocks);
    },
    clients: function () { return QM.phone ? Promise.resolve({}) : read("clients"); },
    activity: function (after, limit) {
      return read("activity?after=" + encodeURIComponent(String(after || 0)) +
        "&limit=" + encodeURIComponent(String(limit || 500)));
    },
    users: function () { return read("users"); },
    demo: function (body) { return request(body ? "POST" : "GET", "demo", body); },
    /* {name, text}: a report file about what the service did and what failed. */
    report: function () { return read("report"); },
    /* {faults: [...]}: the last faults, from the same log. */
    faults: function () { return read("faults"); },
    /* Bind the picker row before the read, including any retries. */
    memories: function (body, told, counting) {
      var report = !counting && QM.watchListing?.(body.user_id);
      return read("memories", body, told).then(QM.diarySources).then(function (data) {
        if (report && data && data.counts) { report(data.counts); }
        return data;
      });
    },
    graph: function (userId, told) {
      return read("graph", { schema_version: 1, user_id: userId, anchors_only: true }, told);
    },
    history: function (userId, memoryId, signal) { return read("history", { user_id: userId, memory_id: memoryId }, null, signal); },
    provenance: function (userId, memoryId, signal) { return read("provenance", { user_id: userId, memory_id: memoryId }, null, signal); },
    /* A memory's neighbourhood (the memory drawer): its subjects, the other memories of its
       message, those sharing a subject and its change links. */
    neighbourhood: function (userId, memoryId, signal) { return read("neighbourhood", { user_id: userId, memory_id: memoryId }, null, signal); },
    /* The Why of an Add item that wrote no memory: its cited words a read still shows. */
    itemProvenance: function (userId, item) { return read("provenance", { user_id: userId, item: item }); },
    search: function (userId, query, topK) { return read("search", { user_id: userId, query: query, top_k: topK || 10 }); },
    heldItems: function (userId, limit, offset) {
      return read("add-held", { user_id: userId, limit: limit, offset: offset });
    },
    addReview: function (userId, ref, action) {
      var body = Array.isArray(ref) ? { user_id: userId, item_refs: ref, action: "drop" }
        : { user_id: userId, item_ref: ref, action: action };
      return request("POST", "add-review", body).then(changed);
    },
    /* A forget never passes the words before it: they are sent first. */
    forgetPrepare: function (body) { return allSaved(body.user_id).then(function () { return request("POST", "forget/prepare", body); }); },
    forgetProgress: function (userId, binding) {
      return request("POST", "forget/confirm", { user_id: userId, progress: binding });
    },
    forgetConfirm: function (userId, confirmation) {
      return request("POST", "forget/confirm", { user_id: userId, confirmation: confirmation }).then(changed);
    },
    deleteUser: function (userId, confirm) {
      return request("POST", "delete-user", { user_id: userId, confirm: confirm }).then(function (data) {
        /* What this browser still keeps for the user goes too: it is not sent after the erasure. */
        keptAdds().forEach(function (kept) { if (kept.body.user_id === userId) { store(kept, false); } });
        drop(adds.filter(function (add) { return add.user === userId; }));
        return changed(data);
      });
    },
    tray: function (visible) { return request("POST", "tray", { visible: visible }); },
    /* The photos (views-photos.js, universe/media.js): a read of them, and a change. */
    readPhotos: function (route, body, told) { return read(route, body, told); },
    changePhotos: function (route, body) { return request("POST", route, body); },
    providers: function () { return read("providers"); },
    /* `parts` are the fields that change, null for none; `revision` that of what they are
       changed from (`providers`). */
    changeModels: function (parts, revision) {
      return request("POST", "settings", { name: "models", value: parts, revision: revision });
    },
    /* Turn a switch. What every read shows can change with it: an open memory universe page
       reloads. `confirm` repeats a value that a dialog asked for first. */
    changeSetting: function (name, value, confirm) {
      return request("POST", "settings", confirm ? { name: name, value: value, confirm: value }
        : { name: name, value: value }).then(changed);
    },
    cloud: function (method, route, body) { return request(method, "cloud/" + route, body); },
    /* The original-text view: "sessions" or "messages" (views-source.js). */
    source: function (route, body, told) { return read(route, body, told); },
    imports: function () { return read("imports"); },
    importFile: function (part, signal) { return request("POST", "import/file", part, signal); },
    importPreview: function (body) { return request("POST", "import/preview", body); },
    importStart: function (previewId) { return request("POST", "import/start", { preview_id: previewId }); },
    importControl: function (jobId, action) { return request("POST", "import/control", { job_id: jobId, action: action }); },
    /* One step of the removal of kept privacy data (views-kept.js). */
    removeKept: function (action, body) { return request("POST", "remove-kept/" + action, body || {}); },
    /* The system data view (views-system.js). */
    systemTables: function (userId) { return read("system/tables", { schema_version: 1, user_id: userId }); },
    systemRows: function (body) { return read("system/rows", Object.assign({ schema_version: 1 }, body)); },
    systemStats: function (body) { return read("system/stats", Object.assign({ schema_version: 1 }, body)); },
    graphMark: function (userId) { return request("POST", "graph_mark", { schema_version: 1, user_id: userId }); },
  };
})();
