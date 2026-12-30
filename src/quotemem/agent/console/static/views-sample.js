/* Entry points on the normal console. The other mode runs in its own tab. */
(function () {
  "use strict";
  var QM = window.QM, el = QM.el, t = QM.t;
  if (QM.sample || QM.phone) { return; }

  var OFFER = "quotemem.console.demo-offer";
  var dismissOffer, launching;
  function refresh() {
    return QM.loadUsers(true).catch(function () { /* the shell will retry */ });
  }
  function start() {
    if (launching) { return; }
    launching = QMPrefs.openDemo(t, QM.api.demo).then(refresh)
      .finally(function () { launching = null; });
  }
  function clear() {
    if (dismissOffer) { dismissOffer(); dismissOffer = null; }
    QMPrefs.demo().then(function (demo) {
      demo.confirmClear(t, QM.api.demo, function (counts) {
        QMPrefs.setItem(OFFER, null);
        QM.toast("ok", t("sample.cleared"), counts);
        refresh();
      });
    });
  }
  QM.sampleButton = function (spec) {
    return el(spec || "button.btn.btn-primary.sample-link", {
      type: "button", on: { click: start },
    }, QM.icon("web"), el("span", { text: t("sample.name") }));
  };
  function removeButton(spec) {
    return el(spec, { type: "button", "aria-haspopup": "dialog", on: { click: clear } },
      QM.icon("trash"), el("span", { text: t("sample.clear") }));
  }
  QM.sampleHeader = function (node) {
    var key = [QM.state.demo?.installed, QM.i18n.lang].join("/");
    if (!node || node.getAttribute("data-state") === key) { return; }
    node.setAttribute("data-state", key);
    QM.clear(node).appendChild(QM.sampleButton("button.link-btn.sample-entry"));
    if (QM.state.demo?.installed) {
      node.appendChild(removeButton("button.link-btn.sample-remove"));
    }
  };
  QM.sampleRow = function () {
    return el("div.import-row", { "data-host": "sample" },
      el("div.setting-row", el("div.setting-text",
        el("div.setting-name", { text: t("sample.title") }),
        el("div.setting-desc", { text: t("sample.line") })),
        QM.sampleButton("button.btn.btn-secondary.btn-sm.sample-entry"),
        QM.state.demo?.installed
          ? removeButton("button.btn.btn-danger-quiet.btn-sm.sample-remove") : null));
  };
  function offer() {
    var info = QM.state.demo;
    if (!info?.installed) {
      if (dismissOffer) { dismissOffer(); dismissOffer = null; }
      return;
    }
    if (!info.installation || dismissOffer) { return; }
    if (!info.personal_count) {
      QMPrefs.setItem(OFFER, info.installation, true);
    } else if (QMPrefs.getItem(OFFER, true) === info.installation) {
      QMPrefs.setItem(OFFER, null, true);
      dismissOffer = QM.toast("info", t("sample.offer"), null, {
        text: t("sample.clear"), run: clear,
      });
    }
  }
  QM.bindSamples = function () {
    QM.on("users", offer);
    QM.on("added", function () {
      var info = QM.state.demo;
      if (info?.installed && !info.personal_count) { refresh(); }
    });
    window.addEventListener("focus", function () {
      if (QM.state.demo && !QM.state.ended) { refresh(); }
    });
  };
})();
