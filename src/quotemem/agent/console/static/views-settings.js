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
  view.show = function () { QM.state.providers = null; render(true); };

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

  /* Models and providers: each role's provider, model, base URL and key (never shown; an
     empty key field keeps the saved one). The service checks a change with one call to each
     new endpoint before it saves it; another embedding model is refused (the store holds its
     vectors). */
  var ROLES = ["chat", "judge", "embed"];
  var FIELDS = ["provider", "model", "base_url", "api_key", "model_pattern"];

  function loadProviders() {
    return QM.api.providers().then(function (doc) {
      QM.state.providers = doc;
      if (!dom.root.hidden) { render(true); }
    }, function (error) { QM.state.providers = { error: error }; });
  }

  function roleForm(role, info, catalogDoc, follows) {
    var inputs = {};
    var models = (catalogDoc.models || []).filter(function (m) { return m.kind === (role === "embed" ? "embed" : "chat"); });
    var listId = "qm-models-" + role;
    var datalist = el("datalist", { id: listId });
    models.forEach(function (m) { datalist.appendChild(el("option", { value: m.model })); });
    var provider = el("select.select", { "aria-label": t("settings.provider") });
    (catalogDoc.providers || []).forEach(function (p) { provider.appendChild(el("option", { value: p.provider, text: p.provider })); });
    provider.value = info.provider || "dashscope";
    inputs.provider = provider;
    inputs.model = el("input.input", { type: "text", autocomplete: "off", spellcheck: "false", list: listId,
      value: info.model || "", "aria-label": t("settings.model"), readonly: role === "embed" });
    inputs.base_url = el("input.input", { type: "url", autocomplete: "off", spellcheck: "false",
      value: info.base_url || "", "aria-label": t("settings.base_url") });
    inputs.api_key = el("input.input", { type: "password", autocomplete: "off",
      placeholder: t(info.api_key === "set" ? "settings.key_set" : "settings.key_missing"), "aria-label": t("settings.api_key") });
    inputs.model_pattern = el("input.input", { type: "text", autocomplete: "off", spellcheck: "false",
      value: info.model_pattern || "", placeholder: t("settings.pattern_default"), "aria-label": t("settings.model_pattern") });
    var body = el("div.role-fields",
      el("label.field", el("span.field-label", { text: t("settings.provider") }), provider),
      el("label.field", el("span.field-label", { text: t("settings.model") }), inputs.model, datalist),
      el("label.field", el("span.field-label", { text: t("settings.base_url") }), inputs.base_url),
      el("label.field", el("span.field-label", { text: t("settings.api_key") }), inputs.api_key),
      role === "embed" ? null : el("label.field", el("span.field-label", { text: t("settings.model_pattern") }), inputs.model_pattern),
      role === "chat" && info.resolved_model ? el("p.tiny.muted", { text: t("settings.resolved", { model: info.resolved_model }) }) : null,
      role === "embed" ? el("p.tiny.muted", { text: t("settings.embed_bound") }) : null);
    var same = null;
    if (role === "judge") {
      same = el("input", { type: "checkbox", checked: follows });
      body.hidden = follows;
      same.addEventListener("change", function () { body.hidden = same.checked; });
    }
    return { role: role, inputs: inputs, info: info, same: same,
      node: el("fieldset.role-form", el("legend", { text: t("settings.role_" + role) }),
        same ? el("label.check", same, el("span", { text: t("settings.judge_same") })) : null, body) };
  }

  function changesOf(forms) {
    var body = {};
    forms.forEach(function (form) {
      var out = {};
      if (form.same && form.same.checked) {
        if (!form.info.follows_chat) { FIELDS.forEach(function (f) { if (f !== "api_key") { out[f] = ""; } }); }
      } else {
        FIELDS.forEach(function (f) {
          var input = form.inputs[f];
          if (!input) { return; }
          var value = input.value.trim();
          if (f === "api_key") { if (value) { out[f] = value; } return; }
          var before = form.info[f] === null || form.info[f] === undefined ? "" : String(form.info[f]);
          if (value !== before) { out[f] = value; }
        });
      }
      if (Object.keys(out).length) { body[form.role] = out; }
    });
    return body;
  }

  function modelsCard() {
    var doc = QM.state.providers;
    if (!doc) { loadProviders(); return card("chip", "settings.models", QM.skeletonLines(4)); }
    if (doc.error) { return card("chip", "settings.models", el("p.small.muted", { text: t("settings.models_unavailable") })); }
    var roles = doc.roles || {};
    var forms = ROLES.map(function (role) {
      var info = Object.assign({}, roles[role] || {});
      if (role === "judge") { info.follows_chat = doc.judge_follows_chat; }
      return roleForm(role, info, doc.catalog || {}, role === "judge" && doc.judge_follows_chat);
    });
    var save = el("button.btn.btn-primary.btn-sm", { type: "button" }, el("span", { text: t("settings.models_save") }));
    save.addEventListener("click", function () {
      var body = changesOf(forms);
      if (!Object.keys(body).length) { QM.toast("ok", t("settings.models_unchanged")); return; }
      save.disabled = true;
      QM.api.changeProviders(body).then(function (res) {
        QM.state.providers = res;
        QM.toast("ok", t(res && res.saved ? "settings.models_saved" : "settings.models_applied"));
        render(true);
      }, function (error) { save.disabled = false; QM.errorToast(error, "settings.models_failed"); });
    });
    return card("chip", "settings.models", el("div",
      forms.map(function (form) { return form.node; }),
      el("div.form-actions.section-gap", save),
      el("p.tiny.muted.section-gap", { text: t(doc.saved_to ? "settings.models_note" : "settings.models_note_unsaved", { file: doc.saved_to || "" }) })));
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

    grid.appendChild(modelsCard());
    if (QM.importCard) { grid.appendChild(QM.importCard()); }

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
