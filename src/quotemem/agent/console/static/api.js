/* QuoteMem console: the JSON API client.
   Same-origin requests only. A session is an HttpOnly cookie plus a page key, which
   every request carries in x-quotemem-console: the cookie reaches any program on this
   computer's loopback address, the key stays with this page (sessionStorage is per origin,
   port included). */
(function () {
  "use strict";
  var QM = window.QM = window.QM || {};
  QM.phone = window.location?.protocol === "https:";
  var BASE = "api/";
  var KEY_STORE = "quotemem.console.key";
  var key = null;
  try { key = (QM.phone ? window.localStorage : window.sessionStorage).getItem(KEY_STORE); } catch (e) { key = null; }
  function setKey(value) {
    key = typeof value === "string" && /^[0-9a-f]{64}$/.test(value) ? value : null;
    try {
      if (key) { (QM.phone ? window.localStorage : window.sessionStorage).setItem(KEY_STORE, key); } else { (QM.phone ? window.localStorage : window.sessionStorage).removeItem(KEY_STORE); }
    } catch (e) { /* storage may be unavailable: the key stays in memory */ }
  }

  function ApiError(status, code, message, body) {
    this.status = status;
    this.code = code || ("http_" + status);
    this.message = message || "";
    this.body = body;
  }

  var listeners = { session: [], starting: [], ready: [] };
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
        var error = new ApiError(response.status, code, message, data);
        if (response.status === 401 && route !== "session") { emit("session", error); }
        if (response.status === 503 && code === "photos_settling") {
          error.retryAfter = Number(response.headers?.get("Retry-After")) || 1;
        } else if (response.status === 503) { emit("starting", error); }
        throw error;
      });
    }, function () {
      throw new ApiError(0, signal && signal.aborted ? "aborted" : "network_error", "");
    });
  }

  /* What an error says: the page's words for its code, then the service's own message. The
     service writes in English, so a Chinese page shows only a message that is in Chinese.
     When neither says anything, plain words for what the code or the status means. */
  function describeError(error) {
    if (!error) { return ""; }
    if (error instanceof ApiError) {
      var known = QM.i18n && QM.i18n.has("code." + error.code) ? QM.t("code." + error.code) : null;
      var said = QM.i18n && QM.i18n.lang === "zh" && !/[\u4e00-\u9fff]/.test(error.message) ? "" : error.message;
      var parts = [];
      if (known) { parts.push(known); }
      if (said && said !== known) { parts.push(said); }
      if (!parts.length) {
        parts.push(QM.t("refused." + (QM.i18n.has("refused." + error.code) ? error.code
          : error.status === 429 || error.status === 503 ? "busy" : "failed")));
      }
      parts.push("(" + error.code + (error.status ? " · " + error.status : "") + ")");
      return parts.join(" ");
    }
    return String(error.message || error);
  }

  /* After an Add, a forget, a user's deletion or a change of the privacy-data setting, an open
     memory universe page (in another tab of this browser) reloads: it listens for a change of this key. Only a time is stored. */
  var CHANGED_STORE = "quotemem.console.changed";
  function changed(data) {
    try { window.localStorage.setItem(CHANGED_STORE, String(Date.now())); } catch (e) { /* storage may be unavailable */ }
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
  function newSitting(now) {
    var bytes = new Uint8Array(16), random = window.crypto || (typeof crypto === "undefined" ? null : crypto);
    if (random && random.getRandomValues) { random.getRandomValues(bytes); }
    else { for (var i = 0; i < bytes.length; i++) { bytes[i] = Math.floor(Math.random() * 256); } }
    var hex = Array.prototype.map.call(bytes, function (b) { return (b < 16 ? "0" : "") + b.toString(16); }).join("");
    return { id: "console-" + hex, last: now };
  }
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

  QM.ApiError = ApiError;
  QM.describeError = describeError;
  QM.api = {
    on: function (kind, fn) { listeners[kind].push(fn); },
    /* Whether this tab holds a page key; it says nothing of whether the session is still valid. */
    hasKey: function () { return key !== null; },
    session: function (code) {
      return request("POST", "session", { code: code }).then(function (data) { setKey(data.key); return data; });
    },
    /* A stale link's page asks the service for a fresh sign-in: the tray icon opens a new window
       with a new code. The answer holds no code. */
    reopen: function (code) { return request("POST", "reopen", { code: code }); },
    logout: function () { return request("POST", "logout", {}).then(function (data) { setKey(null); return data; }); },
    phoneAccess: function (body) { return request("POST", "phone", body); },
    overview: function () { if (QM.phone) { return QM.api.users().then(function () { return { phase: "serving" }; }); } return request("GET", "overview"); },
    clients: function () { if (QM.phone) { return Promise.resolve({}); } return request("GET", "clients"); },
    activity: function (after, limit) {
      return request("GET", "activity?after=" + encodeURIComponent(String(after || 0)) +
        "&limit=" + encodeURIComponent(String(limit || 500)));
    },
    users: function () { return request("GET", "users"); },
    memories: function (body) { return request("POST", "memories", body).then(QM.diarySources); },
    /* The user's memory graph, as the memory universe reads it (the subjects' hues). */
    graph: function (userId) { return request("POST", "graph", { schema_version: 1, user_id: userId }); },
    history: function (userId, memoryId, signal) { return request("POST", "history", { user_id: userId, memory_id: memoryId }, signal); },
    provenance: function (userId, memoryId, signal) { return request("POST", "provenance", { user_id: userId, memory_id: memoryId }, signal); },
    /* A memory's neighbourhood (the memory drawer): its subjects, the other memories of its
       message, those sharing a subject and its change links. */
    neighbourhood: function (userId, memoryId, signal) { return request("POST", "neighbourhood", { user_id: userId, memory_id: memoryId }, signal); },
    /* The Why of an Add item that wrote no memory: its cited words a read still shows. */
    itemProvenance: function (userId, item) { return request("POST", "provenance", { user_id: userId, item: item }); },
    search: function (userId, query, topK) { return request("POST", "search", { user_id: userId, query: query, top_k: topK || 10 }); },
    add: function (userId, text, diaryDate) {
      // Read the offset on the entry's day, which may be on the other side of a clock change.
      var at = diaryDate ? new Date(diaryDate + "T12:00") : new Date();
      var body = { user_id: userId, text: text, utc_offset_minutes: -at.getTimezoneOffset() };
      if (diaryDate) { body.diary_date = diaryDate; } else { body.session_id = sittingId(); }
      return request("POST", "add", body).then(changed);
    },
    heldItems: function (userId, limit, offset) {
      return request("POST", "add-held", { user_id: userId, limit: limit, offset: offset });
    },
    addReview: function (userId, ref, action) {
      var body = Array.isArray(ref) ? { user_id: userId, item_refs: ref, action: "drop" }
        : { user_id: userId, item_ref: ref, action: action };
      return request("POST", "add-review", body).then(changed);
    },
    forgetPrepare: function (body) { return request("POST", "forget/prepare", body); },
    forgetProgress: function (userId, binding) {
      return request("POST", "forget/confirm", { user_id: userId, progress: binding });
    },
    forgetConfirm: function (userId, confirmation) {
      return request("POST", "forget/confirm", { user_id: userId, confirmation: confirmation }).then(changed);
    },
    deleteUser: function (userId, confirm) {
      return request("POST", "delete-user", { user_id: userId, confirm: confirm }).then(changed);
    },
    tray: function (visible) { return request("POST", "tray", { visible: visible }); },
    /* The subjects' photos (views-photos.js): subject-photos and subject-photo/<action>. */
    subjectPhotos: function (route, body) { return request("POST", route, body); },
    providers: function () { return request("GET", "providers"); },
    changeProviders: function (body) { return request("POST", "providers/change", body); },
    // What every read shows changes with it: an open memory universe page reloads.
    // Keeping is sent with its confirmation only once the Settings dialog was accepted.
    privacy: function (value) {
      return request("POST", "privacy", value === "keep" ? { privacy_data: value, confirm: "keep" }
        : { privacy_data: value }).then(changed);
    },
    cloud: function (method, route, body) { return request(method, "cloud/" + route, body); },
    /* The original-text view: "sessions" or "messages" (views-source.js). */
    source: function (route, body) { return request("POST", route, body); },
    imports: function () { return request("GET", "imports"); },
    importPreview: function (body) { return request("POST", "import/preview", body); },
    importStart: function (previewId) { return request("POST", "import/start", { preview_id: previewId }); },
    importControl: function (jobId, action) { return request("POST", "import/control", { job_id: jobId, action: action }); },
    /* The system data view (views-system.js). */
    systemTables: function (userId) { return request("POST", "system/tables", { schema_version: 1, user_id: userId }); },
    systemRows: function (body) { return request("POST", "system/rows", Object.assign({ schema_version: 1 }, body)); },
    systemStats: function (body) { return request("POST", "system/stats", Object.assign({ schema_version: 1 }, body)); },
    graphMark: function (userId) { return request("POST", "graph_mark", { schema_version: 1, user_id: userId }); },
  };
})();
