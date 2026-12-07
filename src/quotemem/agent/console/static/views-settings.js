/* QuoteMem console: Settings. Nothing here shows a key or a token. */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t;
  var view = QM.views.settings = {};
  var dom = {};
  var lastSig = null;

  view.mount = function (root) {
    dom.root = root;
    QM.on("overview", function () { if (!root.hidden) { render(false); } });
    QM.on("lang", function () { if (!root.hidden) { render(true); } });
    QM.on("prefs", function () { if (!root.hidden) { render(true); } });
    QM.on("users", function () { if (!root.hidden) { render(true); } });
  };
  view.show = function () { render(true); };

  function kv(rows) {
    var dl = el("dl.kv");
    rows.forEach(function (r) {
      if (!r) { return; }
      dl.appendChild(el("dt", { text: t(r[0]) }));
      dl.appendChild(el("dd", el("span.break", { text: r[1] === null || r[1] === undefined || r[1] === "" ? "–" : String(r[1]) }), r[2] ? QM.copyButton(String(r[1])) : null));
    });
    return dl;
  }

  function card(iconName, titleKey) {
    var children = Array.prototype.slice.call(arguments, 2);
    return el("section.card", el("div.card-head", el("h2.card-title", icon(iconName), el("span", { text: t(titleKey) }))), children);
  }

  function seg(options, current, onPick, label) {
    var group = el("div.seg", { role: "group", "aria-label": label });
    options.forEach(function (o) {
      group.appendChild(el("button", { type: "button", "aria-pressed": String(o[0] === current), lang: o[2] || null,
        on: { click: function () { onPick(o[0]); } } }, o[3] ? icon(o[3], "icon-sm") : null, el("span", { text: o[1] })));
    });
    return group;
  }

  /* The service's own words for why there is no tray icon, and its repair policy, in the
     page's language; a value it does not know is shown as the service gave it. */
  var TRAY_REASONS = {
    "no desktop session": "no_desktop", "turned off by QUOTEMEM_TRAY": "off",
    "install quotemem[tray]": "extra", "the tray host stopped": "stopped",
    "the tray icon could not start": "failed", "unavailable": "none", "not started": "not_started",
    "GNOME shows it only with the AppIndicator extension": "gnome",
    "this desktop has no system tray": "no_tray",
  };
  function trayReason(reason) {
    if (!reason) { return "–"; }
    var key = Object.prototype.hasOwnProperty.call(TRAY_REASONS, reason) ? TRAY_REASONS[reason] : null;
    return key ? t("tray_reason." + key) : String(reason);
  }
  function repairText(policy) {
    if (!policy) { return "–"; }
    if (policy === "off") { return t("common.off"); }
    return QM.i18n.has("repair_policy." + policy) ? t("repair_policy." + policy) : String(policy);
  }

  function settingRow(nameKey, descKey, control, descVars) {
    return el("div.setting-row", el("div.setting-text", el("div.setting-name", { text: t(nameKey) }),
      descKey ? el("div.setting-desc", { text: t(descKey, descVars) }) : null), control);
  }

  function render(force) {
    var doc = QM.state.overview;
    var sig = JSON.stringify([doc && doc.console, doc && doc.tray, doc && doc.spend && doc.spend.spent_usd, doc && doc.controls, doc && doc.version]);
    if (!force && sig === lastSig) { return; }
    var active = document.activeElement;
    if (!force && active && active !== document.body && dom.root.contains(active)) { return; }
    lastSig = sig;
    var root = QM.clear(dom.root);
    if (!doc) { root.appendChild(QM.skeletonLines(6)); return; }
    var info = doc.console || {};
    var store = doc.store || {};
    var controls = doc.controls || {};
    var grid = el("div.settings");
    root.appendChild(grid);

    grid.appendChild(card("database", "settings.service", kv([
      ["settings.version", doc.version],
      ["settings.url", info.url, true],
      ["settings.data_dir", info.data_dir || store.data_dir, true],
      ["settings.pid", info.pid],
      ["settings.uptime", typeof doc.started_at_ms === "number" ? QM.duration(QM.now() - doc.started_at_ms) : null],
      ["settings.default_user", info.default_user_id || QM.state.defaultUser],
      ["settings.add_mode", info.add_mode || store.add_mode],
      ["settings.review", info.review || store.review],
    ])));

    var providers = doc.providers || {};
    grid.appendChild(card("chip", "settings.models", kv([
      ["settings.chat_model", info.chat_model || (providers.chat && providers.chat.model)],
      ["settings.chat_host", info.chat_host || QM.hostOf(providers.chat && providers.chat.base_url)],
      ["settings.embedding_model", info.embedding_model || (providers.embedding && providers.embedding.model)],
      ["settings.embedding_host", info.embedding_host || QM.hostOf(providers.embedding && providers.embedding.base_url)],
    ]), el("p.tiny.muted.section-gap", { text: t("settings.models_note") })));

    var spend = doc.spend;
    var spendBody;
    if (spend && spend.limits) {
      var budget = spend.limits.budget_usd;
      var ratio = typeof budget === "number" && budget > 0 ? Math.min(1, (spend.spent_usd || 0) / budget) : 0;
      var fill = el("div.meter-fill" + (ratio >= 1 ? ".danger" : ratio > 0.8 ? ".warn" : ""));
      fill.style.setProperty("--w", Math.round(ratio * 100) + "%");
      spendBody = el("div", kv([
        ["settings.spent_today", QM.money(spend.spent_usd || 0)],
        ["settings.cap", typeof budget === "number" ? QM.money(budget) : t("settings.no_cap")],
        ["settings.resets", spend.resets_at_ms ? QM.absTime(spend.resets_at_ms) : null],
      ]), typeof budget === "number" ? el("div.meter.section-gap", fill) : null,
      spend.exhausted ? el("div.note.note-danger.section-gap", icon("alert"), el("span", { text: t("state.spend_reached") })) : null);
    } else {
      spendBody = el("p.muted.small", { text: t("settings.no_cap_line") });
    }
    grid.appendChild(card("shield", "settings.privacy", el("div",
      settingRow("settings.pii", controls.scrub_pii ? "settings.pii_on" : "settings.pii_off",
        QM.chip(t(controls.scrub_pii ? "common.on" : "common.off"), controls.scrub_pii ? "ok" : "neutral")),
      settingRow("settings.secrets", controls.keep_secrets ? "settings.secrets_on"
        : controls.secrets_hidden ? "settings.secrets_hidden" : "settings.secrets_off",
        QM.chip(t(controls.keep_secrets ? "common.on" : controls.secrets_hidden
          ? "settings.secrets_hidden_chip" : "common.off"), controls.keep_secrets ? "warn" : "neutral")),
      settingRow("settings.auto_repair", "settings.auto_repair_line",
        QM.chip(repairText(controls.auto_repair), "neutral")))));
    grid.appendChild(card("coins", "settings.spend", spendBody));

    var tray = doc.tray || {};
    var trayBtn = el("button.btn.btn-secondary.btn-sm", { type: "button", disabled: !tray.available,
      on: { click: function () {
        trayBtn.disabled = true;
        QM.api.tray(!tray.visible).then(function (res) {
          if (res && res.tray && QM.state.overview) { QM.state.overview.tray = res.tray; }
          QM.toast("ok", t(res && res.tray && res.tray.visible ? "settings.tray_shown" : "settings.tray_hidden"));
          render(true);
        }, function (error) { trayBtn.disabled = false; QM.errorToast(error); });
      } } }, icon(tray.visible ? "eye-off" : "eye"), el("span", { text: t(tray.visible ? "settings.tray_hide" : "settings.tray_show") }));
    grid.appendChild(card("tray", "settings.tray", el("div",
      settingRow("settings.tray_icon", tray.available ? (tray.visible ? "settings.tray_visible" : "settings.tray_hidden_now") : "settings.tray_unavailable", trayBtn,
        { reason: trayReason(tray.reason) }),
      el("p.tiny.muted", { text: t("settings.tray_note") }))));

    grid.appendChild(card("globe", "settings.appearance", el("div",
      settingRow("settings.language", null, seg([["en", "English", "en"], ["zh", "中文", "zh-Hans"]], QM.i18n.lang, function (l) { QM.i18n.set(l); }, t("settings.language"))),
      settingRow("settings.theme", null, seg([["auto", t("theme.auto"), null, "monitor"], ["light", t("theme.light"), null, "sun"], ["dark", t("theme.dark"), null, "moon"]],
        QM.theme, function (th) { QM.setTheme(th); }, t("settings.theme"))))));

    grid.appendChild(card("lock", "settings.session", el("div",
      settingRow("settings.end_session", "settings.end_session_line",
        el("button.btn.btn-secondary.btn-sm", { type: "button", on: { click: function () {
          QM.api.logout().then(function () { QM.sessionEnded(); }, function () { QM.sessionEnded(); });
        } } }, el("span", { text: t("settings.end_session_btn") }))))));

    /* Danger zone */
    var users = QM.state.users || [];
    var pick = el("select.select", { "aria-label": t("settings.erase_user") });
    users.forEach(function (u) { pick.appendChild(el("option", { value: u.user_id, text: u.user_id })); });
    if (QM.state.user) { pick.value = QM.state.user; }
    var typed = el("input.input", { type: "text", autocomplete: "off", spellcheck: "false", placeholder: t("settings.erase_type") });
    var go = el("button.btn.btn-danger", { type: "button", disabled: true }, icon("trash"), el("span", { text: t("settings.erase_btn") }));
    function sync() { go.disabled = !pick.value || typed.value !== pick.value; }
    pick.addEventListener("change", function () { typed.value = ""; sync(); });
    typed.addEventListener("input", sync);
    go.addEventListener("click", function () {
      var user = pick.value;
      if (!user || typed.value !== user) { return; }
      go.disabled = true;
      QM.api.deleteUser(user, typed.value).then(function () {
        QM.toast("ok", t("settings.erased", { user: user }));
        typed.value = "";
        QM.emit("memories-changed");
        QM.loadUsers().then(function () { render(true); }, function () { render(true); });
      }, function (error) { sync(); QM.errorToast(error, "settings.erase_failed"); });
    });
    grid.appendChild(el("section.card.danger-zone",
      el("div.card-head", el("h2.card-title", icon("alert"), el("span", { text: t("settings.danger") }))),
      el("p.small.muted", { text: t("settings.erase_line") }),
      el("div.danger-form",
        el("label.field", el("span.field-label", { text: t("settings.erase_user") }), pick),
        el("label.field", el("span.field-label", { text: t("settings.erase_confirm") }), typed),
        go)));
  }
})();
