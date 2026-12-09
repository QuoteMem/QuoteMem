/* QuoteMem console: the JSON API client.
   Same-origin requests only. A session is an HttpOnly cookie plus a page key, which
   every request carries in x-quotemem-console: the cookie reaches any program on this
   computer's loopback address, the key stays with this page (sessionStorage is per origin,
   port included). */
(function () {
  "use strict";
  var QM = window.QM = window.QM || {};
  var BASE = "api/";
  var KEY_STORE = "quotemem.console.key";
  var key = null;
  try { key = window.sessionStorage.getItem(KEY_STORE); } catch (e) { key = null; }
  function setKey(value) {
    key = typeof value === "string" && /^[0-9a-f]{64}$/.test(value) ? value : null;
    try {
      if (key) { window.sessionStorage.setItem(KEY_STORE, key); } else { window.sessionStorage.removeItem(KEY_STORE); }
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

  function request(method, route, body) {
    var init = {
      method: method,
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Accept": "application/json" },
    };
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
        if (response.status === 503) { emit("starting", error); }
        throw error;
      });
    }, function () {
      throw new ApiError(0, "network_error", "");
    });
  }

  function describeError(error) {
    if (!error) { return ""; }
    if (error instanceof ApiError) {
      var known = QM.i18n && QM.i18n.has("code." + error.code) ? QM.t("code." + error.code) : null;
      var parts = [];
      if (known) { parts.push(known); }
      if (error.message && error.message !== known) { parts.push(error.message); }
      parts.push("(" + error.code + (error.status ? " · " + error.status : "") + ")");
      return parts.join(" ");
    }
    return String(error.message || error);
  }

  /* After an Add, a forget or a user's deletion, an open memory universe page (in another tab
     of this browser) reloads: it listens for a change of this key. Only a time is stored. */
  var CHANGED_STORE = "quotemem.console.changed";
  function changed(data) {
    try { window.localStorage.setItem(CHANGED_STORE, String(Date.now())); } catch (e) { /* storage may be unavailable */ }
    return data;
  }

  QM.ApiError = ApiError;
  QM.describeError = describeError;
  QM.api = {
    on: function (kind, fn) { listeners[kind].push(fn); },
    session: function (code) {
      return request("POST", "session", { code: code }).then(function (data) { setKey(data.key); return data; });
    },
    logout: function () { return request("POST", "logout", {}).then(function (data) { setKey(null); return data; }); },
    overview: function () { return request("GET", "overview"); },
    clients: function () { return request("GET", "clients"); },
    activity: function (after, limit) {
      return request("GET", "activity?after=" + encodeURIComponent(String(after || 0)) +
        "&limit=" + encodeURIComponent(String(limit || 500)));
    },
    users: function () { return request("GET", "users"); },
    memories: function (body) { return request("POST", "memories", body); },
    history: function (userId, memoryId) { return request("POST", "history", { user_id: userId, memory_id: memoryId }); },
    provenance: function (userId, memoryId) { return request("POST", "provenance", { user_id: userId, memory_id: memoryId }); },
    search: function (userId, query, topK) { return request("POST", "search", { user_id: userId, query: query, top_k: topK || 10 }); },
    add: function (userId, text) { return request("POST", "add", { user_id: userId, text: text }).then(changed); },
    forgetPrepare: function (body) { return request("POST", "forget/prepare", body); },
    forgetConfirm: function (userId, confirmation) {
      return request("POST", "forget/confirm", { user_id: userId, confirmation: confirmation }).then(changed);
    },
    deleteUser: function (userId, confirm) {
      return request("POST", "delete-user", { user_id: userId, confirm: confirm }).then(changed);
    },
    tray: function (visible) { return request("POST", "tray", { visible: visible }); },
    providers: function () { return request("GET", "providers"); },
    changeProviders: function (body) { return request("POST", "providers/change", body); },
    cloud: function (method, route, body) { return request(method, "cloud/" + route, body); },
    imports: function () { return request("GET", "imports"); },
    importPreview: function (body) { return request("POST", "import/preview", body); },
    importStart: function (previewId) { return request("POST", "import/start", { preview_id: previewId }); },
    importControl: function (jobId, action) { return request("POST", "import/control", { job_id: jobId, action: action }); },
  };
})();
