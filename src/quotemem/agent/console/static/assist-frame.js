/* QuoteMem console: the memory assistant framed by the memory universe page (assist.html).

   The universe page (universe/assist.js) frames this page beside its 3D view and talks to it
   with postMessage, from this origin only: it says which user it shows, the language and what
   to open ({type: "assist-open", user, lang, memoryId, label, subjects, question, saidMs, page,
   view, and forgot: the result of a forget that the page was showing before it loaded itself
   again}), and what is selected since then ({type: "assist-context", the same selection});
   this page answers "assist-ready" once it can open, "assist-closed" when the viewer closes the
   panel, "assist-drag" while its heading is dragged (when "assist-shape" said it floats) and
   "assist-select" with a memory id when a memory in an answer is clicked, which the
   universe shows in place. Only ids and the label the universe already shows cross; the
   service reads each memory's text itself, as it does for the Memories page. */
(function () {
  "use strict";
  var QM = window.QM;
  var ORIGIN = window.location.origin;
  var bus = {};
  QM.state = { user: null, section: "universe", memoryCache: {}, memoryGen: 0 };
  QM.on = function (name, fn) { (bus[name] = bus[name] || []).push(fn); };
  QM.emit = function (name, detail) { (bus[name] || []).forEach(function (fn) { fn(detail); }); };

  function post(message) {
    if (window.parent && window.parent !== window) { window.parent.postMessage(message, ORIGIN); }
  }
  QM.assistEmbed = {
    chatFailed: function () { post({ type: "assist-chat-failed" }); },
    closed: function () { post({ type: "assist-closed" }); },
    drag: function (dx, dy) { post({ type: "assist-drag", dx: dx, dy: dy }); }, // since its heading was pressed
    openMemory: function (id) { post({ type: "assist-select", memoryId: String(id) }); },
  };
  QM.openMemory = function (id) { QM.assistEmbed.openMemory(id); };
  QM.refreshOverview = function () { post({ type: "assist-changed" }); };

  function text(value, limit) { return typeof value === "string" ? value.slice(0, limit) : null; }

  /* What is selected on the universe page, checked: a memory, or the subjects with their names. */
  function selectionOf(data) {
    return {
      memory_id: text(data.memoryId, 26), label: text(data.label, 500),
      subjects: (Array.isArray(data.subjects) ? data.subjects : []).slice(0, 8).map(function (x) {
        return { id: text(x && x.id, 64), name: text(x && x.name, 200) };
      }).filter(function (x) { return x.id; }),
      said_ms: typeof data.saidMs === "number" && isFinite(data.saidMs) ? data.saidMs : null,
      page: data.page === "web" || data.page === "universe" ? data.page : "universe",
      view: typeof data.view === "string" && /^[a-z0-9]{1,32}$/i.test(data.view) ? data.view : null,
    };
  }

  function setLang(lang) {
    if ((lang === "en" || lang === "zh") && lang !== QM.i18n.lang) {
      QM.i18n.turn(lang);
      document.title = QM.t("assist.frame_title");
    }
  }

  window.addEventListener("message", function (event) {
    if (event.origin !== ORIGIN || event.source !== window.parent) { return; }
    var data = event.data && typeof event.data === "object" ? event.data : {};
    if (data.type === "assist-lang") { setLang(data.lang); return; }
    if (data.type === "assist-shape") { document.body.classList.toggle("is-float", data.floating === true); return; }
    if (data.type === "assist-close") { if (QM.assist) { QM.assist.close(); } return; }
    if (data.type === "assist-context") {
      if (data.user === QM.state.user) { QM.assistSelect(selectionOf(data)); }
      return;
    }
    if (data.type !== "assist-open") { return; }
    setLang(data.lang);
    var user = typeof data.user === "string" ? data.user : null; // whole: a part of it names somebody else
    if (user && user !== QM.state.user) {
      QM.state.user = user;
      QM.emit("user", user);
    }
    var sel = selectionOf(data);
    QM.assist.open({ memoryId: sel.memory_id, subjects: sel.subjects, statement: sel.label, saidMs: sel.said_ms,
      page: sel.page, view: sel.view, question: text(data.question, 4000) || "" });
    if (user && typeof data.forgot === "string") { QM.showForgotten(data.forgot); }
  });

  document.addEventListener("DOMContentLoaded", function () {
    var saved = null;
    try { saved = QMPrefs.getItem("quotemem.console.lang"); } catch (e) { saved = null; }
    try {
      var theme = QMPrefs.getItem("quotemem.console.theme");
      if (theme === "light" || theme === "dark") { document.documentElement.setAttribute("data-theme", theme); }
    } catch (e) { /* follow the system theme */ }
    QM.i18n.init(saved);
    QM.memoryPhotos.wire();
    document.title = QM.t("assist.frame_title");
    QM.loadIcons();
    post({ type: "assist-ready" });
  });
})();
