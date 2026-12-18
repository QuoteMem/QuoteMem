/* QuoteMem console: Settings. Nothing here shows a key or a token.

   One column of groups beside a list of their names, which marks the group in view and goes to
   the one clicked. Every setting is one row: what it is, what it does, and its value or control
   at the right. What needs a form (a role's model, an import) opens under its row. */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t;
  var view = QM.views.settings = {};
  var dom = {};
  var lastSig = null;
  var editing = null; // the role whose form is open

  view.mount = function (root) {
    dom.root = root;
    QM.on("overview", function () { if (!root.hidden) { render(false); } });
    QM.on("lang", function () { if (!root.hidden) { render(true); } });
    QM.on("prefs", function () { if (!root.hidden) { render(true); } });
    QM.on("users", function () { if (!root.hidden) { fillUsers(); } }); // it comes every half minute
    window.addEventListener("scroll", mark, { passive: true });
    ["wheel", "touchmove", "keydown"].forEach(function (name) {
      root.addEventListener(name, function () { chosen = null; }, { passive: true });
    });
  };
  // Coming back starts afresh: nothing typed on an earlier visit stays.
  view.show = function () { QM.state.providers = null; editing = null; QM.clear(dom.root); render(true); };

  function seg(name, options, current, onPick, label) {
    var group = el("div.seg", { role: "group", "aria-label": label });
    options.forEach(function (o) {
      group.appendChild(el("button", { type: "button", "data-keep": name + ":" + o[0], "aria-pressed": String(o[0] === current), lang: o[2] || null,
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

  /* A redraw (another language, a switch, a saved model) keeps what is typed in the page and the
     focus: each field has a name of its own (data-keep). */
  function kind(n) { return n.tagName.toLowerCase(); }
  function fields() { return Array.prototype.slice.call(dom.root.querySelectorAll("[data-keep]")); }
  function held() {
    var active = document.activeElement;
    return { focus: active && active.getAttribute && dom.root.contains(active) ? active.getAttribute("data-keep") : null,
      values: fields().filter(function (n) { return kind(n) !== "button"; }).map(function (n) {
        return { name: n.getAttribute("data-keep"), value: n.value, checked: n.checked };
      }) };
  }
  function putBack(kept) {
    var now = fields();
    function find(name) { return now.filter(function (n) { return n.getAttribute("data-keep") === name; })[0]; }
    kept.values.forEach(function (was) {
      var node = find(was.name);
      if (!node || (node.value === was.value && node.checked === was.checked)) { return; }
      var list = kind(node) === "select";
      if (list && !Array.prototype.some.call(node.children, function (o) { return o.getAttribute("value") === was.value; })) { return; }
      node.value = was.value;
      node.checked = was.checked;
      node.dispatchEvent(new Event(list || node.type === "checkbox" ? "change" : "input"));
    });
    var at = kept.focus && find(kept.focus);
    if (at) { at.focus({ preventScroll: true }); }
  }

  function textOf(name, desc) {
    return el("div.setting-text", el("div.setting-name", { text: name }), desc ? el("div.setting-desc", { text: desc }) : null);
  }
  function row(nameKey, desc, control) { return el("div.setting-row", textOf(t(nameKey), desc), control); }

  /* A fact of the service: its name and its value, with a copy button where it is worth one. */
  function fact(key, value, copy) {
    var text = value === null || value === undefined || value === "" ? "–" : String(value);
    return el("div.set-fact", el("dt", { text: t(key) }), el("dd", el("span.break", { text: text }),
      copy && text !== "–" ? QM.copyButton(text) : null));
  }

  /* A group: its heading, a line under it, and one card of rows. */
  function group(name, iconName, titleKey, rows, line) {
    return el("section.set-group", { id: "set-" + name, "aria-labelledby": "set-" + name + "-name", "data-icon": iconName },
      el("h2.set-title", { id: "set-" + name + "-name", text: t(titleKey) }),
      line ? el("p.set-line", { text: line }) : null,
      el("div.card.set-card", rows));
  }

  /* Models and providers: one row for each role with what it uses now; Change opens its provider,
     model, base URL and key under the row (the key is never shown; an empty key field keeps the
     saved one). The service checks a change with one call to the new endpoint before it saves it;
     another embedding model is refused (the store holds its vectors). */
  var ROLES = ["chat", "judge", "embed"];
  var FIELDS = ["provider", "model", "base_url", "api_key", "model_pattern"];

  function loadProviders() {
    function shown() { if (!dom.root.hidden) { render(true); } }
    return QM.api.providers().then(function (doc) { QM.state.providers = doc; shown(); },
      function (error) { QM.state.providers = { error: error }; shown(); });
  }

  function roleRow(role, info, doc) {
    var follows = role === "judge" && doc.judge_follows_chat;
    var catalog = doc.catalog || {};
    var key = info.api_key === "set" ? "settings.has_key" : "settings.no_key";
    var value = el("div.set-value", follows ? el("span", { text: t("settings.judge_same") }) : [
      el("span.set-value-main", { text: info.model || "–" }),
      info.provider === "local" ? el("span.set-value-sub", { text: t("settings.local") }) :
      el("span.set-value-sub" + (info.api_key === "set" ? "" : ".is-missing"), { text: (info.provider ? info.provider + " · " : "") + t(key) })]);
    var open = editing === role;
    var change = el("button.btn.btn-secondary.btn-sm", { type: "button", "aria-expanded": String(open), "aria-controls": "set-role-" + role,
      "aria-label": t("settings.change_role", { role: t("settings.role_" + role) }),
      on: { click: function () { edit(open ? null : role, role); } } }, el("span", { text: t(open ? "common.close" : "settings.change") }));
    return [el("div.setting-row", { "data-role": role }, textOf(t("settings.role_" + role), t("settings.role_" + role + "_line")), value, change),
      open ? roleForm(role, info, catalog, follows) : null];
  }

  function edit(role, focus) {
    editing = role;
    render(true);
    var at = dom.root.querySelector(role ? "#set-role-" + role + " select, #set-role-" + role + " input" : '[data-role="' + focus + '"] button');
    if (at) { at.focus(); }
  }

  function roleForm(role, info, catalog, follows) {
    var inputs = {};
    var models = (catalog.models || []).filter(function (m) { return m.kind === (role === "embed" ? "embed" : "chat"); });
    var listId = "qm-models-" + role;
    var datalist = el("datalist", { id: listId });
    models.forEach(function (m) { datalist.appendChild(el("option", { value: m.model })); });
    function keep(name) { return role + ":" + name; }
    var provider = el("select.select", { "data-keep": keep("provider"), "aria-label": t("settings.provider") });
    (catalog.providers || []).forEach(function (p) { provider.appendChild(el("option", { value: p.provider, text: p.provider })); });
    if (role === "embed" && catalog.local_embedding) {
      provider.appendChild(el("option", { value: "local", text: t("settings.local") }));
    }
    provider.value = info.provider || "dashscope";
    inputs.provider = provider;
    inputs.model = el("input.input", { type: "text", "data-keep": keep("model"), autocomplete: "off", spellcheck: "false", list: listId,
      value: info.model || "", "aria-label": t("settings.model"), readonly: role === "embed" });
    inputs.base_url = el("input.input", { type: "url", "data-keep": keep("base_url"), autocomplete: "off", spellcheck: "false",
      value: info.provider === "local" ? "" : info.base_url || "", "aria-label": t("settings.base_url") });
    inputs.api_key = el("input.input", { type: "password", "data-keep": keep("api_key"), autocomplete: "off",
      placeholder: t(info.api_key === "set" ? "settings.key_set" : "settings.key_missing"), "aria-label": t("settings.api_key") });
    inputs.model_pattern = el("input.input", { type: "text", "data-keep": keep("model_pattern"), autocomplete: "off", spellcheck: "false",
      value: info.model_pattern || "", placeholder: t("settings.pattern_default"), "aria-label": t("settings.model_pattern") });
    var body = el("div.role-fields",
      el("label.field", el("span.field-label", { text: t("settings.provider") }), provider),
      el("label.field", el("span.field-label", { text: t("settings.model") }), inputs.model, datalist),
      el("label.field", el("span.field-label", { text: t("settings.base_url") }), inputs.base_url),
      el("label.field", el("span.field-label", { text: t("settings.api_key") }), inputs.api_key),
      role === "embed" ? null : el("label.field", el("span.field-label", { text: t("settings.model_pattern") }), inputs.model_pattern),
      role === "chat" && info.resolved_model ? el("p.tiny.muted", { text: t("settings.resolved", { model: info.resolved_model }) }) : null,
      role === "embed" ? el("p.tiny.muted", { text: t("settings.embed_bound") }) : null);
    var save = el("button.btn.btn-primary.btn-sm", { type: "submit" }, el("span", { text: t("settings.models_save") }));
    var blocked = false;
    if (role === "embed" && catalog.local_embedding) {
      var note = el("p.tiny.muted", { text: t("settings.local_note") });
      body.appendChild(note);
      function selectEmbedding() {
        var local = provider.value === "local";
        note.hidden = !local;
        inputs.model.value = local ? catalog.local_embedding : info.model;
        inputs.base_url.parentNode.hidden = inputs.api_key.parentNode.hidden = local;
        blocked = local && info.model !== catalog.local_embedding;
        save.disabled = blocked;
      }
      provider.addEventListener("change", selectEmbedding);
      selectEmbedding();
    }
    var same = null;
    if (role === "judge") {
      same = el("input", { type: "checkbox", "data-keep": keep("same"), checked: follows });
      body.hidden = follows;
      same.addEventListener("change", function () { body.hidden = same.checked; });
    }
    return el("form.set-form", { id: "set-role-" + role, "aria-label": t("settings.role_" + role), on: { submit: function (e) {
      e.preventDefault();
      if (blocked) { return; }
      var change = provider.value === "local" ? (info.provider === "local" ? {} : { provider: "local" }) : changeOf(inputs, info, same, follows);
      if (info.provider === "local" && provider.value !== "local") { change.model = info.model; }
      if (!Object.keys(change).length) { QM.toast("ok", t("settings.models_unchanged")); return; }
      var request = {};
      request[role] = change;
      save.disabled = true;
      QM.api.changeProviders(request).then(function (res) {
        QM.state.providers = res;
        QM.toast("ok", t(res && res.saved ? "settings.models_saved" : "settings.models_applied"));
        if (editing === role) { edit(null, role); } else { render(true); } // another form may be open by now
      }, function (error) {
        save.disabled = false;
        /* A failed check names the model and why, in English: the page's words for the same. */
        var check = /^The (chat|embedding) check failed \((\w+)\)/.exec(error && error.message || "");
        if (check && QM.i18n.lang === "zh") {
          QM.toast("error", t("settings.models_failed"), t("state.probe_failed", { role: t("provider." + check[1]), code: check[2] }));
        } else { QM.errorToast(error, "settings.models_failed"); }
      });
    } } },
      same ? el("label.check", same, el("span", { text: t("settings.judge_same") })) : null, body,
      el("div.form-actions", el("button.btn.btn-secondary.btn-sm", { type: "button", on: { click: function () { edit(null, role); } } },
        el("span", { text: t("common.cancel") })), save));
  }

  /* What a role's form changes: the fields that differ. A judge that follows chat again gives up
     its own; one that stops following it takes every field shown, since what is not sent would
     fall back to the service's defaults, not to chat's. */
  function changeOf(inputs, info, same, follows) {
    var out = {};
    if (same && same.checked) {
      if (!follows) { FIELDS.forEach(function (f) { if (f !== "api_key") { out[f] = ""; } }); }
      return out;
    }
    FIELDS.forEach(function (f) {
      var value = inputs[f].value.trim();
      if (f === "api_key") { if (value) { out[f] = value; } return; }
      if (value !== (follows || info[f] === null || info[f] === undefined ? "" : String(info[f]))) { out[f] = value; }
    });
    return out;
  }

  function modelRows() {
    var doc = QM.state.providers;
    if (!doc) { loadProviders(); return el("div.set-pad", QM.skeletonLines(3)); }
    if (doc.error) { return el("p.set-pad.small.muted", { text: t("settings.models_unavailable") }); }
    return ROLES.map(function (role) { return roleRow(role, (doc.roles || {})[role] || {}, doc); });
  }
  function modelsLine() {
    var doc = QM.state.providers;
    return !doc || doc.error ? null : t(doc.saved_to ? "settings.models_note" : "settings.models_note_unsaved", { file: doc.saved_to || "" });
  }

  /* Privacy data: one switch for secrets and email addresses and phone numbers. Turning it on
     asks first; turning it off hides what was kept at once. A setting the service's start pins
     (QUOTEMEM_PRIVACY_DATA or --privacy-data) shows as set by the environment, the switch off
     limits. */
  function setPrivacy(value) {
    return QM.api.privacy(value).then(function (res) {
      if (res && res.controls && QM.state.overview) { QM.state.overview.controls = res.controls; }
      QM.toast("ok", t(value === "keep" ? "settings.privacy_kept" : "settings.privacy_stopped"));
      QM.emit("memories-changed");
      render(true);
    }, function (error) { QM.errorToast(error, "settings.privacy_failed"); render(true); });
  }

  function confirmKeep() {
    var dlg = QM.dialog({ title: t("privacy.confirm_title"), icon: "shield", tone: "warn",
      onClose: function () { if (!dlg.done) { render(true); } } });
    dlg.body.appendChild(el("p.lead", { text: t("privacy.confirm_line") }));
    dlg.body.appendChild(el("ul.privacy-kinds",
      ["privacy.kind_passwords", "privacy.kind_keys", "privacy.kind_ids", "privacy.kind_email", "privacy.kind_phone"]
        .map(function (k) { return el("li", { text: t(k) }); })));
    dlg.body.appendChild(el("p.small.muted", { text: t("privacy.confirm_note") }));
    var go = el("button.btn.btn-primary", { type: "button" }, icon("shield"), el("span", { text: t("privacy.confirm_btn") }));
    go.addEventListener("click", function () {
      go.disabled = true;
      dlg.setBusy(true);
      dlg.done = true;
      setPrivacy("keep").then(function () { dlg.setBusy(false); dlg.close(); });
    });
    dlg.footer.appendChild(el("button.btn.btn-secondary", { type: "button", on: { click: function () { dlg.close(); } } },
      el("span", { text: t("common.cancel") })));
    dlg.footer.appendChild(go);
    requestAnimationFrame(function () { go.focus(); });
  }

  function privacyRow(controls) {
    var keep = controls.privacy_data === "keep";
    var pinned = controls.privacy_data_pinned === true;
    var box = el("input", { type: "checkbox", role: "switch", checked: keep, disabled: pinned,
      "aria-label": t("settings.privacy_data") });
    box.addEventListener("change", function () {
      // Keeping waits for the confirmation: the switch stays off until the service says keep.
      if (box.checked) { box.checked = false; confirmKeep(); } else { box.disabled = true; setPrivacy("off"); }
    });
    var control = el("label.switch" + (pinned ? ".is-pinned" : ""), box,
      el("span", { text: t(keep ? "common.on" : "common.off") }));
    var desc = keep ? "settings.privacy_keep" : controls.privacy_data_hidden ? "settings.privacy_hidden" : "settings.privacy_off";
    return [row("settings.privacy_data", t(desc), control),
      pinned ? el("div.note.set-note", icon("lock"), el("span", { text: t("settings.privacy_pinned") })) : null];
  }

  function serviceRows(doc) {
    var info = doc.console || {};
    var store = doc.store || {};
    return [el("dl.set-facts",
      fact("settings.version", doc.version),
      fact("settings.uptime", typeof doc.started_at_ms === "number" ? QM.duration(QM.now() - doc.started_at_ms) : null),
      fact("settings.url", info.url, true),
      fact("settings.pid", info.pid),
      fact("settings.data_dir", info.data_dir || store.data_dir, true),
      fact("settings.default_user", info.default_user_id || QM.state.defaultUser),
      fact("settings.add_mode", info.add_mode || store.add_mode),
      fact("settings.review", info.review || store.review)),
    row("settings.auto_repair", t("settings.auto_repair_line"),
      el("div.set-value", el("span", { text: repairText((doc.controls || {}).auto_repair) })))].concat(spendRow(doc.spend));
  }

  function spendRow(spend) {
    if (!spend || !spend.limits) { return [row("settings.spend", t("settings.no_cap_line"), null)]; }
    var budget = spend.limits.budget_usd;
    var capped = typeof budget === "number";
    var ratio = capped && budget > 0 ? Math.min(1, (spend.spent_usd || 0) / budget) : 0;
    var fill = el("div.meter-fill" + (ratio >= 1 ? ".danger" : ratio > 0.8 ? ".warn" : ""));
    fill.style.setProperty("--w", Math.round(ratio * 100) + "%");
    return [row("settings.spent_today", !capped ? t("settings.no_cap_line") : spend.resets_at_ms ? t("settings.resets_at", { time: QM.absTime(spend.resets_at_ms) }) : null,
      el("div.set-value", el("span.set-value-main", { text: QM.money(spend.spent_usd || 0) + (capped ? " / " + QM.money(budget) : "") }),
        capped ? el("div.meter", fill) : null)),
    spend.exhausted ? el("div.note.note-danger.set-note", icon("alert"), el("span", { text: t("state.spend_reached") })) : null];
  }

  function generalRows(doc) {
    var tray = doc.tray || {};
    var trayBtn = el("button.btn.btn-secondary.btn-sm", { type: "button", disabled: !tray.available,
      on: { click: function () {
        trayBtn.disabled = true;
        QM.api.tray(!tray.visible).then(function (res) {
          if (res && res.tray && QM.state.overview) { QM.state.overview.tray = res.tray; }
          QM.toast("ok", t(res && res.tray && res.tray.visible ? "settings.tray_shown" : "settings.tray_hidden"));
          render(true);
        }, function (error) { trayBtn.disabled = false; QM.errorToast(error); });
      } } }, el("span", { text: t(tray.visible ? "settings.tray_hide" : "settings.tray_show") }));
    var trayLine = t(tray.available ? (tray.visible ? "settings.tray_visible" : "settings.tray_hidden_now") : "settings.tray_unavailable",
      { reason: trayReason(tray.reason) });
    return [
      row("settings.language", null, seg("language", [["en", "English", "en"], ["zh", "中文", "zh-Hans"]], QM.i18n.lang, function (l) { QM.i18n.set(l); }, t("settings.language"))),
      row("settings.theme", null, seg("theme", [["auto", t("theme.auto"), null, "monitor"], ["light", t("theme.light"), null, "sun"], ["dark", t("theme.dark"), null, "moon"]],
        QM.theme, function (th) { QM.setTheme(th); }, t("settings.theme"))),
      row("settings.tray", trayLine + (tray.available && !tray.visible ? " " + t("settings.tray_note") : ""), trayBtn),
      row("settings.end_session", t("settings.end_session_line"),
        el("button.btn.btn-secondary.btn-sm", { type: "button", on: { click: function () {
          QM.api.logout().then(function () { QM.sessionEnded(); }, function () { QM.sessionEnded(); });
        } } }, el("span", { text: t("settings.end_session_btn") })))];
  }

  /* The users to erase from: the list is read again every half minute, and only a changed one is
     drawn, with the one chosen left chosen. */
  function fillUsers() {
    var pick = dom.users, users = QM.state.users || [];
    var sig = JSON.stringify(users.map(function (u) { return [u.user_id, u.label]; }));
    if (!pick || pick.getAttribute("data-users") === sig) { return; }
    var chosenUser = pick.value || QM.state.user;
    QM.clear(pick);
    users.forEach(function (u) { pick.appendChild(el("option", { value: u.user_id, text: u.label || u.user_id })); });
    pick.setAttribute("data-users", sig);
    var known = users.some(function (u) { return u.user_id === chosenUser; });
    if (users.length) { pick.value = known ? chosenUser : users[0].user_id; }
  }

  function eraseRows() {
    var pick = el("select.select", { "data-keep": "erase:user", "aria-label": t("settings.erase_user") });
    dom.users = pick;
    fillUsers();
    var typed = el("input.input", { type: "text", "data-keep": "erase:typed", autocomplete: "off", spellcheck: "false", placeholder: t("settings.erase_type") });
    var go = el("button.btn.btn-danger", { type: "button", disabled: true }, icon("trash"), el("span", { text: t("settings.erase_btn") }));
    function sync() { go.disabled = !pick.value || typed.value !== pick.value; }
    pick.addEventListener("change", function () { typed.value = ""; sync(); });
    typed.addEventListener("input", sync);
    go.addEventListener("click", function () {
      var user = pick.value;
      if (!user || typed.value !== user) { return; }
      go.disabled = true;
      QM.api.deleteUser(user, typed.value).then(function (result) {
        var title = t("settings.erased", { user: user });
        if (result && (result.photo_notice || result.photos_removed) && QM.memoryPhotos) {
          var done = QM.dialog({ title: title });
          QM.memoryPhotos.report(done.body, result);
          done.footer.appendChild(el("button.btn.btn-primary", { type: "button", text: t("common.done"),
            on: { click: function () { done.close(); } } }));
        } else { QM.toast("ok", title); }
        if (QM.assistDrop) { QM.assistDrop(user); }
        typed.value = "";
        QM.emit("memories-changed");
        QM.loadUsers().then(function () { render(true); }, function () { render(true); });
      }, function (error) { sync(); QM.errorToast(error, "settings.erase_failed"); });
    });
    return [el("div.danger-form",
      el("label.field", el("span.field-label", { text: t("settings.erase_user") }), pick),
      el("label.field", el("span.field-label", { text: t("settings.erase_confirm") }), typed),
      go)];
  }

  /* The list of groups: a click goes to one, and the one in view is marked. A group at the end of
     the page cannot reach the top, so the one clicked stays marked until the viewer scrolls. */
  var chosen = null;
  function groupList(groups) {
    var nav = el("nav.set-nav", { "aria-label": t("nav.settings") });
    groups.forEach(function (g) {
      nav.appendChild(el("button.set-link" + (g.id === "set-erase" ? ".is-danger" : ""), { type: "button", "data-group": g.id,
        on: { click: function () {
          chosen = g.id;
          mark();
          g.scrollIntoView({ block: "start", behavior: "smooth" });
        } } }, icon(g.getAttribute("data-icon")), el("span", { text: g.querySelector("h2").textContent })));
    });
    return nav;
  }
  function mark() {
    if (!dom.root || dom.root.hidden) { return; }
    var groups = Array.prototype.slice.call(dom.root.querySelectorAll(".set-group"));
    if (!groups.length) { return; }
    var at = groups[0].id;
    groups.forEach(function (g) { if (g.getBoundingClientRect().top < 160) { at = g.id; } });
    if (window.scrollY > 0 && window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2) { at = groups[groups.length - 1].id; }
    Array.prototype.forEach.call(dom.root.querySelectorAll(".set-link"), function (link) {
      var on = link.getAttribute("data-group") === (chosen || at);
      if (on === link.hasAttribute("aria-current")) { return; }
      if (!on) { link.removeAttribute("aria-current"); return; }
      link.setAttribute("aria-current", "true");
      link.parentNode.scrollLeft = link.offsetLeft - 16; // on a phone the list is one row that scrolls
    });
  }

  // Keep the link in this view only. Stop polling and discard it when leaving Settings.
  var phoneTimer, link, until, selected, deviceIds;
  view.hide = function () {
    clearTimeout(phoneTimer);
    link = null;
    if (dom.phone) { QM.clear(dom.phone); dom.phone = null; }
  };
  function phoneRows(redraw) {
    // Building the page again keeps the panel, as it keeps the import's: it only reads its status again.
    if (dom.phone) { dom.phoneAgain(redraw); return dom.phone; }
    clearTimeout(phoneTimer);
    var panel = dom.phone = el("div.set-pad.phone-panel", QM.skeletonLines(2));
    var serial = 0;
    var previous = "";
    var acting = false;
    function load(action, id) {
      var request = ++serial;
      acting = action !== "status";
      clearTimeout(phoneTimer);
      if (action === "off") {
        link = null;
        panel.querySelector(".phone-pair")?.remove();
      }
      QM.api.phoneAccess({ action: action, address: selected, id: id }).then(function (data) {
        if (request !== serial || dom.phone !== panel || dom.root.hidden) { return; }
        acting = false;
        var ids = data.devices.map(function (device) { return device.id; }).join();
        if (!data.active || ids !== deviceIds || Date.now() >= until) { link = null; }
        deviceIds = ids;
        if (data.link) { link = data; until = Date.now() + 120000; }
        var signature = JSON.stringify([data.enabled, data.active, data.host, data.devices, !!link]);
        if (action !== "status" || previous !== signature) { draw(data); }
        previous = signature;
        if (data.enabled) { phoneTimer = setTimeout(function () { load("status"); }, 5000); }
      }, function () {
        if (request !== serial || dom.phone !== panel) { return; }
        acting = false;
        previous = "";
        link = null;
        QM.clear(panel).append(el("p", { role: "alert", text: t("phone.error") }), button("refresh", "status"));
      });
    }
    function button(label, action, id) {
      return el("button.btn.btn-sm." + (action === "on" ? "btn-primary" : "btn-secondary"),
        { type: "button", text: t("phone." + label), on: { click: function () { load(action, id); } } });
    }
    function draw(data) {
      var tools = el("div.phone-tools");
      QM.clear(panel).appendChild(tools);
      if (data.enabled) {
        tools.appendChild(el("strong", { text: data.host || t("phone.paused") }));
        if (!data.active && data.addresses.indexOf(data.address) >= 0) {
          selected = data.address;
          tools.appendChild(button("on", "on"));
        }
        tools.appendChild(button("off", "off"));
      } else if (!data.addresses.length) {
        tools.appendChild(el("span", { text: t("phone.unsafe") }));
        tools.appendChild(button("refresh", "status"));
      } else {
        if (data.addresses.indexOf(selected) < 0) { selected = data.addresses[0]; }
        var pick = el("select.select", { "aria-label": t("phone.address"),
          on: { change: function () { selected = pick.value; } } },
          data.addresses.map(function (address) {
            return el("option", { text: address, value: address, selected: selected === address });
          }));
        tools.append(el("label", t("phone.address"), " ", pick), button("on", "on"));
      }
      if (!data.enabled) { return; }
      if (data.active) { tools.appendChild(button("pair", "pair")); }
      if (link) {
        panel.appendChild(el("div.phone-pair",
          el("img", { src: link.qr, alt: t("phone.scan"), width: 222, height: 222 }),
          el("div.phone-info", el("strong", { text: t("phone.scan") }),
            el("div.phone-link", el("code", { text: link.link }), QM.copyButton(link.link)),
            el("p.small", { text: t("phone.warning") }),
            el("code.tiny.muted", { text: "SHA-256 " + data.fingerprint }))));
      }
      panel.appendChild(el("strong", { text: t("phone.devices") }));
      if (!data.devices.length) { panel.appendChild(el("span.small.muted", { text: t("phone.empty") })); }
      data.devices.forEach(function (d) {
        panel.appendChild(el("div.phone-tools", el("div", el("b", { text: d.browser }),
          el("div.small.muted", { text: t("phone.seen", { first: QM.absTime(d.first * 1000), last: QM.absTime(d.last * 1000) }) })),
          button("remove", "remove", d.id)));
      });
    }
    dom.phoneAgain = function (redraw) {
      if (link && Date.now() >= until) { link = null; panel.querySelector(".phone-pair")?.remove(); }
      if (redraw) { previous = ""; } // another language: the next answer is drawn even if nothing changed
      if (!acting) { load("status"); }
    };
    load("status");
    return panel;
  }

  function render(force) {
    var doc = QM.state.overview;
    var sig = JSON.stringify([doc && doc.console, doc && doc.tray, doc && doc.spend && doc.spend.spent_usd, doc && doc.controls, doc && doc.version]);
    if (!force && sig === lastSig) { return; }
    var active = document.activeElement;
    if (!force && active && active !== document.body && dom.root.contains(active)) { return; }
    lastSig = sig;
    var kept = held();
    var root = QM.clear(dom.root);
    if (!doc) { root.appendChild(QM.skeletonLines(6)); return; }
    var groups = [
      group("general", "settings", "settings.general", generalRows(doc)),
      group("models", "chip", "settings.models", modelRows(), modelsLine()),
      group("phone", "monitor", "phone.title", phoneRows(force), t("phone.intro")),
      group("privacy", "shield", "settings.privacy", privacyRow(doc.controls || {})),
      QM.importRows ? group("import", "download", "import.title", QM.importRows("settings"), t("import.intro")) : null,
      group("service", "database", "settings.service", serviceRows(doc)),
      group("erase", "trash", "settings.erase", eraseRows(), t("settings.erase_line")),
    ].filter(Boolean);
    root.appendChild(el("div.settings", groupList(groups), el("div.set-main", groups)));
    putBack(kept);
    mark();
  }
})();
