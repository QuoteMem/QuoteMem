/* QuoteMem console: Settings. Nothing here shows a key or a token.

   One column of groups beside a list of their names, which marks the group in view and goes to
   the one clicked. Every setting is one row: what it is, what it does, and its value or control
   at the right. A setting of the service is drawn by `settingRow` from what its owner reports;
   the language and the theme are this browser's own. What needs a form (an import, the model
   of a role) opens under its row. */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t;
  var view = QM.views.settings = {};
  var dom = {};
  var lastSig = null, lastRevision;
  var changing = {}; // the settings whose change, or the question before it, has no answer yet, and the buttons at work
  var asked = null; // the control that a question about its change took the focus from

  view.mount = function (root) {
    dom.root = root;
    QM.on("overview", function () { if (!root.hidden) { render(false); } });
    QM.on("lang", function () { if (!root.hidden) { render(true); } });
    QM.on("prefs", function () { if (!root.hidden) { render(true); } });
    QM.on("users", function () { if (!root.hidden) { fillUsers(); } }); // it comes every half minute
    // The page may have been drawn again under the question.
    QM.on("overlays-closed", function () {
      var at = asked && fieldOf(asked);
      asked = null;
      if (at && !dom.root.contains(document.activeElement)) { at.focus({ preventScroll: true }); }
    });
    window.addEventListener("scroll", mark, { passive: true });
    ["wheel", "touchmove", "keydown", "pointerdown"].forEach(function (name) {
      root.addEventListener(name, function () { chosen = null; aimed = null; }, { passive: true });
    });
  };
  // Coming back starts afresh: nothing typed on an earlier visit stays.
  view.show = function () { QM.state.providers = editing = readAt = null; QM.clear(dom.root); render(true); };

  function seg(name, options, current, onPick, label) {
    var group = el("div.seg", { role: "group", "aria-label": label });
    options.forEach(function (o) {
      group.appendChild(el("button", { type: "button", "data-keep": name + ":" + o[0], "aria-pressed": String(o[0] === current), lang: o[2] || null,
        on: { click: function () { onPick(o[0]); } } }, o[3] ? icon(o[3], "icon-sm") : null, el("span", { text: o[1] })));
    });
    return group;
  }

  /* The service's own words for why there is no tray icon, in the page's language; a reason it
     does not know is shown as the service gave it. */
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

  /* A redraw (another language, a switch, a saved model) keeps what somebody typed and the focus:
     each field has a name of its own (data-keep). A field nobody touched, or whose value the
     service has taken, shows what the service says now. */
  var drawn = {}; // each field as the last redraw left it, by its name
  function kind(n) { return n.tagName.toLowerCase(); }
  function fields() { return Array.prototype.slice.call(dom.root.querySelectorAll("[data-keep]")); }
  function fieldOf(name) { return fields().filter(function (n) { return n.getAttribute("data-keep") === name; })[0]; }
  function look(node) { return { name: node.getAttribute("data-keep"), value: node.value, checked: node.checked }; }
  function typed(node) {
    var was = drawn[node.getAttribute("data-keep")];
    return kind(node) !== "button" && !(was && was.value === node.value && was.checked === node.checked);
  }
  function held() {
    var active = document.activeElement;
    return { focus: active && active.getAttribute && dom.root.contains(active) ? active.getAttribute("data-keep") : null,
      values: fields().filter(typed).map(look) };
  }
  function putBack(kept) {
    kept.values.forEach(function (was) {
      var node = fieldOf(was.name);
      if (!node || (node.value === was.value && node.checked === was.checked)) { return; }
      var list = kind(node) === "select";
      if (list && !Array.prototype.some.call(node.children, function (o) { return o.getAttribute("value") === was.value; })) { return; }
      node.value = was.value;
      node.checked = was.checked;
      node.dispatchEvent(new Event(list || node.type === "checkbox" ? "change" : "input"));
    });
    var at = kept.focus && fieldOf(kept.focus);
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

  /* The models: one setting with three parts. Its row says where they come from and what a
     change does; under it each part has a row with what it uses now, and Change opens its form
     there. A form sends the fields that differ, with the revision it was filled from: the
     service tests the new models before it saves and uses them. No key is ever shown, and
     another address needs its key typed. The embedding model is only shown, since the stored
     vectors belong to it. */
  var ROLES = ["chat", "judge", "embed"];
  var IDENTITY = ["provider", "model", "base_url", "model_pattern"];
  var editing = null; // the open form: its `role`, the `doc` it was filled from, and `more`
  var readAt = null; // the revision of the settings the models were read for

  function loadModels(revision) {
    readAt = revision;
    function shown(doc) {
      if (readAt !== revision) { return; } // a change was answered meanwhile
      QM.state.providers = doc;
      if (!dom.root.hidden) { render(true); }
    }
    QM.api.providers().then(shown, function (error) { shown({ error: error }); });
  }
  function hold(doc) { QM.state.providers = doc; readAt = doc.revision; }

  function modelRows(doc) {
    if (!doc.settings) { return el("div.set-pad", QM.skeletonLines(3)); }
    if (readAt !== doc.settings.revision) { loadModels(doc.settings.revision); }
    var item = itemOf(doc, "models"), models = QM.state.providers;
    return [settingRow(item)].concat(!models ? el("div.set-pad", QM.skeletonLines(3))
      : models.error ? el("p.set-pad.small.muted", { text: t("settings.models_unavailable") })
        : ROLES.map(function (role) { return partRow(item, role, models); }));
  }

  function partRow(item, role, doc) {
    var info = doc.roles[role], follows = role === "judge" && doc.judge_follows_chat;
    var key = info.api_key === "set" ? "settings.has_key" : info.api_key === "not_needed" ? "settings.key_unneeded" : "settings.no_key";
    var missing = info.api_key !== "set" && info.api_key !== "not_needed";
    var value = el("div.set-value", follows ? el("span", { text: t("settings.judge_same") }) : [
      el("span.set-value-main", { text: info.model || "–" }),
      info.provider === "local" ? el("span.set-value-sub", { text: t("settings.local") }) :
      el("span.set-value-sub" + (missing ? ".is-missing" : ""), { text: QM.hostOf(info.base_url) + " · " + t(key) })]);
    var open = !!editing && editing.role === role && !item.locked_by;
    var change = el("button.btn.btn-secondary.btn-sm", { type: "button", "data-keep": role + ":change", disabled: !!item.locked_by,
      "aria-expanded": String(open), "aria-controls": "set-role-" + role, "aria-label": t("settings.change_role", { role: t("settings.role_" + role) }),
      on: { click: function () { if (open) { shut(role); } else { edit(role, doc); } } } }, el("span", { text: t(open ? "common.close" : "settings.change") }));
    return [el("div.setting-row", { "data-role": role }, textOf(t("settings.role_" + role), t("settings.role_" + role + "_line")), value, change),
      open ? partForm(role, editing) : null];
  }

  function edit(role, doc) {
    editing = { role: role, doc: doc, more: false };
    render(true);
    fieldOf(role === "judge" ? "judge:same" : role + ":provider").focus();
  }
  function shut(role) {
    if (editing && editing.role === role) { editing = null; } // another form may be open by now
    render(true);
    var at = fieldOf(role + ":change");
    if (at && !editing) { at.focus({ preventScroll: true }); }
  }

  function partForm(role, form) {
    var doc = form.doc, info = doc.roles[role], catalog = doc.catalog, local = role === "embed" && catalog.local_embedding;
    var follows = role === "judge" && doc.judge_follows_chat;
    var prices = role === "embed" ? ["price_per_mtok"] : ["price_input_per_mtok", "price_output_per_mtok"];
    var inputs = {}, was = {}, busy = false;
    function labelled(name, control, value) {
      control.setAttribute("data-keep", role + ":" + name);
      inputs[name] = control;
      was[name] = value;
      return el("label.field", el("span.field-label", { text: t("settings.part." + name) }), control);
    }
    function text(name, value, more) {
      return labelled(name, el("input.input", Object.assign({ type: "text", autocomplete: "off", spellcheck: "false", value: value }, more)), value);
    }
    function pick(name, value, options) {
      var list = el("select.select", options.map(function (one) { return el("option", { value: one[0], text: one[1], selected: one[0] === value }); }));
      list.value = value;
      return labelled(name, list, value);
    }
    function named(name) { return el("p.tiny.muted", { id: "set-" + name + "-" + role, text: t("settings." + name) }); }

    var known = el("datalist", { id: "set-models-" + role }, catalog.models.filter(function (one) { return one.kind === "chat"; })
      .map(function (one) { return el("option", { value: one.model }); }));
    var newKey = named("new_address"), priceNote = named("price_note"), localNote = local ? named("local_note") : null;
    var body = el("div.role-fields",
      pick("provider", info.provider, catalog.providers.map(function (one) { return [one.provider, one.provider]; })
        .concat(local || info.provider === "local" ? [["local", t("settings.local")]] : [])),
      text("model", info.model || "", role === "embed" ? { readonly: true } : { list: "set-models-" + role, required: true }), known,
      text("base_url", info.provider === "local" ? "" : info.base_url || "", { type: "url" }),
      text("api_key", "", { type: "password", "aria-describedby": "set-new_address-" + role }),
      newKey,
      prices.map(function (name) {
        return text(name, doc.parts[role + "_" + name] || "", { type: "number", min: 0, step: "any",
          placeholder: t(role === "judge" ? "settings.price_of_chat" : "settings.price_unknown") });
      }),
      priceNote,
      role === "chat" && info.resolved_model ? el("p.tiny.muted", { text: t("settings.resolved", { model: info.resolved_model }) }) : null,
      role === "embed" ? el("p.tiny.muted", { text: t("settings.embed_bound") }) : null,
      localNote);
    var more = el("details.set-more", { open: form.more, on: { toggle: function () { form.more = more.open; } } },
      el("summary", { "data-keep": role + ":more", text: t("settings.more") }),
      el("div.role-fields", text("model_pattern", info.model_pattern || "", { placeholder: t("settings.pattern_default") }),
        Object.keys(doc.options).filter(function (part) { return part.indexOf(role + "_") === 0; }).map(function (part) {
          return pick(part.slice(role.length + 1), doc.options[part].value, doc.options[part].choices.map(function (one) {
            return [one, valueText({ name: part }, one)];
          }));
        })));
    var save = el("button.btn.btn-primary.btn-sm", { type: "submit", "data-keep": role + ":save" }, el("span", { text: t("settings.models_save") }));
    var same = role === "judge" ? el("input", { type: "checkbox", "data-keep": "judge:same", checked: follows }) : null;
    if (same) { same.checked = follows; }

    /* What the fields say together. Another provider brings its own address; another model or
       address has no price yet; a model on this computer has none of these at all. */
    function here() { return inputs.provider.value === "local"; }
    function homeOf(name) {
      var one = catalog.providers.filter(function (each) { return each.provider === name; })[0];
      return (one && one.base_url) || "";
    }
    function other(names) { return names.some(function (name) { return inputs[name].value.trim() !== was[name]; }); }
    function sync() {
      var moved = other(["model", "base_url"]);
      prices.forEach(function (name) {
        if (moved && inputs[name].value === was[name]) { inputs[name].value = ""; }
        else if (!moved && !inputs[name].value) { inputs[name].value = was[name]; }
      });
      newKey.hidden = here() || info.api_key !== "set" || !other(["base_url"]);
      inputs.api_key.placeholder = t(!newKey.hidden ? "settings.key_missing" : info.api_key === "set" ? "settings.key_set" :
        info.api_key === "not_needed" ? "settings.key_unneeded" : "settings.key_missing");
      inputs.base_url.required = !here() && !homeOf(inputs.provider.value);
      body.hidden = more.hidden = !!same && same.checked;
      if (!local) { return; }
      ["base_url", "api_key"].concat(prices).forEach(function (name) { inputs[name].parentNode.hidden = here(); });
      priceNote.hidden = more.hidden = here();
      localNote.hidden = !here();
      inputs.model.value = here() ? local : info.provider === "local" ? doc.embedding_bound : info.model;
      save.disabled = here() && doc.embedding_bound !== local;
    }
    inputs.provider.addEventListener("change", function () {
      inputs.base_url.value = inputs.provider.value === was.provider ? was.base_url : homeOf(inputs.provider.value);
      sync();
    });
    ["model", "base_url"].forEach(function (name) { inputs[name].addEventListener("input", sync); });
    if (same) { same.addEventListener("change", sync); }
    sync();

    /* The parts to change. A judge that follows chat again gives up all of its own; one that
       stops following it takes every field shown, for what is not sent would be a default. */
    function changes() {
      var out = {}, moved = other(["model", "base_url"]);
      if (same && same.checked) {
        if (!follows) { IDENTITY.concat("api_key", prices).forEach(function (name) { out[role + "_" + name] = null; }); }
        return out;
      }
      if (here()) { return info.provider === "local" ? out : { embed_provider: "local" }; }
      Object.keys(inputs).forEach(function (name) {
        var value = inputs[name].value.trim(), typed = value && (name === "api_key" || (moved && prices.indexOf(name) >= 0));
        if (role === "embed" && name === "model") { return; }
        if (typed || (name !== "api_key" && value !== (follows ? "" : was[name]))) { out[role + "_" + name] = value || null; }
      });
      return out;
    }

    var self = el("form.set-form", { id: "set-role-" + role, "aria-label": t("settings.role_" + role), on: { submit: function (e) {
      e.preventDefault();
      if (busy || save.disabled) { return; }
      var parts = changes();
      if (!Object.keys(parts).length) { QM.toast("ok", t("settings.models_unchanged")); return; }
      busy = true;
      save.setAttribute("aria-disabled", "true"); // it keeps the focus
      save.firstChild.textContent = t("settings.models_testing");
      QM.api.changeModels(parts, doc.revision).then(function (now) {
        taken(now);
        shut(role);
      }, function (error) {
        busy = false;
        save.removeAttribute("aria-disabled");
        save.firstChild.textContent = t("settings.models_save");
        refused(error);
        if (error.code === "key_required" && error.body.about.role === role) { inputs.api_key.focus(); }
        if (error.code !== "settings_changed") { return; }
        // Filled again: what was typed here belongs to models that are no longer there.
        hold(error.body.models);
        if (self.parentNode) { self.parentNode.removeChild(self); }
        if (editing === form) { edit(role, error.body.models); } else { render(true); }
      });
    } } },
      same ? el("label.check", same, el("span", { text: t("settings.judge_same") })) : null, body, more,
      el("div.form-actions", el("button.btn.btn-secondary.btn-sm", { type: "button", on: { click: function () { shut(role); } } },
        el("span", { text: t("common.cancel") })), save));
    return self;
  }

  /* A setting of the service ------------------------------------------------------------------
     `settingRow` draws every one from the item its owner reports (`Snapshot.item` of
     core/settings.py): the value in force, where it comes from, what it takes, when a change
     acts and what it does to what is stored, and what locks it. The page adds only the words:
     `settings.<name>` and, after a dot, `line` and/or `is.<value>` (what it does), `value.<value>`
     (a value's name), `to.<value>` or `change` (what a change does, instead of the common
     words), `now.<value>` or `now` (said after the change, with the item's note where it has
     one), `ask` (the question before a value to confirm). */
  function own(item, part) {
    var key = "settings." + item.name + "." + part;
    return QM.i18n.has(key) ? t(key) : null;
  }
  function sentences(list) { return list.filter(Boolean).join(QM.i18n.lang === "zh" ? "" : " "); }
  /* The word a number setting takes for no number at all; null when it has none. */
  function noNumber(item) { return (item.takes && item.takes.number && item.takes.number.none) || null; }
  function valueText(item, value) {
    if (item.takes && item.takes.parts) { return t("settings.models.others"); }
    if (noNumber(item) && (!value || value === noNumber(item))) { return t("settings.no_cap"); }
    if (value === null || value === undefined || value === "") { return "–"; }
    return own(item, "value." + value) || (value === "on" || value === "off" ? t("common." + value) : String(value));
  }
  function choiceText(item, made) {
    var value = valueText(item, made.value);
    return typeof made.chosen_at_ms !== "number" ? t("settings.choice", { value: value })
      : t("settings.choice_of", { value: value, date: QM.absTime(made.chosen_at_ms, false) });
  }
  function sourceText(item) {
    if (!item.source) { return null; }
    var from = "settings.from." + item.source;
    return sentences([
      item.file ? t("settings.from.file", { file: item.file })
        : typeof item.chosen_at_ms === "number" ? t("settings.from.chosen_on", { date: QM.absTime(item.chosen_at_ms, false) })
        : t(QM.i18n.has(from) ? from : "settings.from.start"),
      item.replaced ? t("settings.replaced", { choice: choiceText(item, item.replaced) }) : null,
      item.set_aside ? t("settings.set_aside", { choice: choiceText(item, item.set_aside) }) : null,
      item.last_run && !item.replaced && !item.set_aside ? t("settings.last_run", { value: valueText(item, item.last_run) }) : null]);
  }
  /* What a change does: of a switch with two values, to the other one. */
  function effectText(item) {
    var choices = (item.takes && item.takes.choices) || [];
    var other = choices.length === 2 ? choices.filter(function (one) { return one !== item.value; })[0] : null;
    return (other && own(item, "to." + other)) || own(item, "change") || sentences([t("settings.acts." + item.acts, { name: item.given_with }),
      item.earlier && item.earlier !== "none" ? t("settings.earlier." + item.earlier) : null]);
  }

  function settingRow(item, shown) {
    return el("div.setting-row", { "data-setting": item.name },
      el("div.setting-text", el("div.setting-name", { text: t("settings." + item.name) }),
        el("div.setting-desc", {
          text: sentences([own(item, "is." + item.value), own(item, "line")]),
        }),
        item.note && own(item, item.note) ? el("div.setting-desc.is-note", { text: own(item, item.note) }) : null,
        el("div.setting-more", { text: sentences([sourceText(item), item.locked_by ? null : effectText(item)]) }),
        item.locked_by ? el("div.setting-more.is-locked", icon("lock", "icon-sm"), el("span", { text: t("settings.locked", { by: item.locked_by }) })) : null),
      item.takes ? shown : shown || el("div.set-value", el("span.set-value-main", { text: valueText(item, item.value) })),
      item.takes ? settingControl(item) : null);
  }

  /* The control of a setting that can be changed while the service runs: a switch when it is one
     value or off, a list of its values, or a field for a number or a text with its own button.
     A number that may be none has a button for that too. A setting of several parts has only
     the way back from a choice to what the start gave: its parts have their own rows.
     What the service says counts: a switch and a list show the new value when it has answered.
     Until then the control takes no other change, and keeps the focus: it is not disabled. */
  function settingControl(item) {
    var takes = item.takes, choices = takes.choices;
    if (takes.parts) {
      if (item.source !== "chosen") { return null; }
      var back = el("button.btn.btn-ghost.btn-sm", { type: "button", "data-keep": "setting:" + item.name,
        disabled: !!item.locked_by, "aria-disabled": changing[item.name] ? "true" : null,
        on: { click: function () {
          var next = fieldOf("chat:change"); // this button goes with the choice
          if (next) { next.focus(); }
          choose(item, null, back);
        } } }, el("span", { text: own(item, "back") }));
      return back;
    }
    var attrs = { "data-keep": "setting:" + item.name, disabled: !!item.locked_by, "aria-label": t("settings." + item.name),
      "aria-disabled": changing[item.name] ? "true" : null };
    if (choices && choices.length === 2 && choices.indexOf("off") >= 0) {
      var on = choices.filter(function (one) { return one !== "off"; })[0];
      var box = el("input", Object.assign(attrs, { type: "checkbox", role: "switch", checked: item.value === on }));
      box.addEventListener("change", function () {
        var wanted = box.checked ? on : "off";
        box.checked = !box.checked;
        choose(item, wanted, box);
      });
      return el("label.switch" + (item.locked_by ? ".is-pinned" : ""), box, el("span", { text: valueText(item, item.value) }));
    }
    if (choices) {
      var list = el("select.select", attrs, choices.map(function (one) {
        return el("option", { value: one, text: valueText(item, one), selected: one === item.value });
      }));
      list.addEventListener("change", function () {
        var wanted = list.value;
        list.value = item.value;
        choose(item, wanted, list);
      });
      return el("div.set-controls", list);
    }
    var number = takes.number, none = noNumber(item);
    var shown = none && item.value === none ? "" : String(item.value);
    var field = el("input.input", Object.assign(attrs, { autocomplete: "off", value: shown, placeholder: none ? t("settings.no_cap") : null },
      number ? { type: "number", min: number.low, max: number.high, step: number.whole ? 1 : "any" } : { type: "text", spellcheck: "false" }));
    var save = el("button.btn.btn-secondary.btn-sm", { type: "submit", disabled: true }, el("span", { text: t("common.save") }));
    field.addEventListener("input", function () { save.disabled = !!item.locked_by || field.value.trim() === shown; });
    var lift = none && shown ? el("button.btn.btn-ghost.btn-sm", { type: "button", disabled: !!item.locked_by,
      on: { click: function () { field.focus(); choose(item, none, field); } } }, el("span", { text: t("settings.no_cap") })) : null;
    return el("form.set-controls", { on: { submit: function (e) {
      e.preventDefault();
      if (save.disabled) { return; }
      field.focus(); // the button may have it, and has nothing to save when the answer is there
      choose(item, field.value.trim() || none || "", field); // an empty field reads "No cap"
    } } }, field, save, lift);
  }

  function choose(item, value, control) {
    if (changing[item.name]) { return; }
    changing[item.name] = { typed: control.value };
    control.setAttribute("aria-disabled", "true");
    if (item.confirm === value) { confirmChange(item, value); } else { changeTo(item, value); }
  }
  function settled(item) {
    delete changing[item.name];
    render(true);
  }

  /* The answer is the setting as it is now. Its own revision does not make this page read
     everything again (`settingsAt` of app.js), so what shows memories reads here. */
  function changeTo(item, value) {
    return QM.api.changeSetting(item.name, value, item.confirm === value).then(function (now) {
      taken(now);
      var name = "setting:" + item.name, node = fieldOf(name);
      if (node && node.value === changing[item.name].typed) { drawn[name] = look(node); }
      settled(item);
    }, function (error) { refused(error); settled(item); });
  }
  function taken(now) {
    var settings = QM.state.overview && QM.state.overview.settings;
    if (now.models) { hold(now.models); }
    if (settings) {
      QM.state.revision = settings.revision = now.revision;
      settings.items = settings.items.map(function (one) { return one.name === now.name ? now : one; });
    }
    QM.toast(now.follow_up ? "warn" : "ok", (now.note && own(now, "now." + now.value + "." + now.note)) || own(now, "now." + now.value)
      || own(now, now.source === "chosen" ? "now" : "now.start") || t("settings.changed", { name: t("settings." + now.name), value: valueText(now, now.value) }),
      now.follow_up ? t("settings.follow_up") : null);
    if (now.earlier === "shown") { QM.emit("memories-changed"); }
  }
  /* Why nothing changed. Of a part of the models it names the part, in the page's words. */
  function refused(error) {
    var about = (error && error.body && error.body.about) || {}, test = "settings.test." + about.why;
    var role = about.role && t("settings.role_" + about.role);
    if (about.why) {
      QM.toast("error", t("settings.not_changed"), t("settings.test", { role: role,
        why: t(QM.i18n.has(test) ? test : "settings.test.other", { code: about.why }) }));
    } else if (about.part) {
      QM.toast("error", t("settings.not_changed"), t("settings.part_refused",
        { role: role, part: t("settings.part." + about.part), why: QM.describeError(error) }));
    } else if (role || (error && ["price_needed", "settings_changed"].indexOf(error.code) >= 0)) {
      QM.toast("error", t("settings.not_changed"), t("refused." + error.code, { role: role }));
    } else { QM.errorToast(error, "settings.not_changed"); }
  }

  /* A value that loosens a protection asks first. Leaving the question leaves the setting. */
  function confirmChange(item, value) {
    var accepted = false;
    asked = "setting:" + item.name;
    var dlg = QM.dialog({ title: own(item, "ask.title"), icon: "shield", tone: "warn",
      onClose: function () { if (!accepted) { settled(item); } } });
    for (var n = 1; own(item, "ask." + n); n++) { dlg.body.appendChild(el(n === 1 ? "p.lead" : "p", { text: own(item, "ask." + n) })); }
    var go = el("button.btn.btn-primary", { type: "button" }, icon("shield"), el("span", { text: own(item, "ask.button") }));
    go.addEventListener("click", function () {
      go.disabled = true;
      dlg.setBusy(true);
      accepted = true;
      changeTo(item, value).then(function () { dlg.setBusy(false); dlg.close(); });
    });
    dlg.footer.appendChild(el("button.btn.btn-secondary", { type: "button", on: { click: function () { dlg.close(); } } },
      el("span", { text: t("common.cancel") })));
    dlg.footer.appendChild(go);
    requestAnimationFrame(function () { go.focus(); });
  }

  /* The settings with a place of their own. Any other one that is reported has a row in the group
     Service when it can be changed here (`takes`) or the page has words for it (`line`);
     `quotemem settings` lists them all. */
  var CAPS = ["daily_budget_usd", "daily_chat_calls", "daily_embed_calls"];
  var PLACED = ["privacy_data", "review", "models"].concat(CAPS);
  function otherRows(doc) {
    return ((doc.settings && doc.settings.items) || []).filter(function (item) {
      return PLACED.indexOf(item.name) < 0 && (item.takes || own(item, "line"));
    }).map(function (item) { return settingRow(item); });
  }

  /* A setting as its owner reports it. The report leaves out one at its default: that is `value`,
     and the rest is what the owner would say of it. */
  function itemOf(doc, name, value, variable, acts, earlier) {
    return ((doc.settings && doc.settings.items) || []).find(function (item) { return item.name === name; })
      || { name: name, value: value, acts: acts, earlier: earlier, given_with: variable };
  }

  function privacyRow(doc) {
    if (!doc.settings) { return el("div.set-pad", QM.skeletonLines(2)); } // the service has not said it yet
    var item = itemOf(doc, "privacy_data");
    return [settingRow(item), QM.keptRows ? QM.keptRows(item) : null];
  }

  function updateFacts(doc) {
    var report = doc.update;
    if (!report) { return []; }
    var auto = itemOf(doc, "auto_update").value;
    var blocked = auto === "off" ? "off" : report.blocked;
    if (auto === "on" && blocked === "off") { blocked = "paused"; }
    var lines = [];
    if (blocked) { lines.push(t("update." + blocked)); }
    if (!blocked || report.state === "failed") {
      lines.push(t("update." + (report.state || "unknown")));
      if (report.preparing) { lines.push(t("update.stop")); }
    }
    var rows = [
      fact("update.latest", report.latest),
      fact("update.checked", report.checked_at ? QM.absTime(report.checked_at) : null),
      fact("update.status", sentences(lines)),
    ];
    if (report.updated && report.notes) {
      rows.push(el("div.set-fact", el("dt", { text: t("update.notes") }),
        el("dd", el("a", { href: report.notes, target: "_blank", rel: "noopener noreferrer",
          text: t("update.changed", report.updated) }))));
    }
    if (report.download && blocked === "permission") {
      rows.push(el("div.set-fact", el("dt", { text: t("update.download") }),
        el("dd", el("a", { href: report.download, target: "_blank", rel: "noopener noreferrer",
          text: "QuoteMem " + report.latest }))));
      rows.push(fact("update.replace", sentences([
        t("update.quit"), t("update." + report.platform), t("update.verify"),
      ])));
    } else if (blocked !== "permission") {
      rows.push(fact("update.look", "quotemem update --check", true),
        fact("update.install", "quotemem update", true));
    }
    return rows;
  }

  function serviceRows(doc) {
    var info = doc.console || {};
    var store = doc.store || {};
    return [el("dl.set-facts",
      fact("settings.version", doc.version), updateFacts(doc),
      fact("settings.uptime", typeof doc.started_at_ms === "number" ? QM.duration(QM.now() - doc.started_at_ms) : null),
      fact("settings.url", info.url, true),
      fact("settings.pid", info.pid),
      fact("settings.data_dir", info.data_dir || store.data_dir, true),
      fact("settings.default_user", QM.userName(info.default_user_id || QM.state.defaultUser))),
    settingRow(itemOf(doc, "review", info.review || store.review, "QUOTEMEM_REVIEW", "new_folder", "none"))].concat(otherRows(doc), spendRows(doc));
  }

  /* A button of the page: `work` begins what it does. Until that ends another press does nothing
     and the button keeps the focus: it is not disabled. */
  function action(name, attrs, textKey, work) {
    var button = el("button.btn.btn-secondary.btn-sm", Object.assign({ type: "button", "data-keep": name,
      "aria-disabled": changing[name] ? "true" : null, on: { click: function () {
        if (changing[name]) { return; }
        changing[name] = true;
        button.setAttribute("aria-disabled", "true");
        function ended() { // the page may have been drawn again meanwhile
          delete changing[name];
          (fieldOf(name) || button).removeAttribute("aria-disabled");
        }
        work().then(ended, ended);
      } } }, attrs), el("span", { text: t(textKey) }));
    return button;
  }

  /* The browser saves the report; the person reads it and sends it by hand. */
  function reportRow() {
    return row("settings.report", t("settings.report_line"), action("report", { id: "set-report" }, "settings.report_btn", function () {
      return QM.api.report().then(function (file) { QM.download(file.name, file.text, "text/plain"); },
        function (error) { QM.errorToast(error, "settings.report_failed"); });
    }));
  }
  /* From another page to a control of this one, which stays in view while the rest of the page
     loads, until the viewer moves: the report of a fault, the caps of the day. */
  var aimed = null;
  function aim() {
    var control = aimed && aimed();
    if (!control) { return; }
    control.focus({ preventScroll: true });
    control.scrollIntoView({ block: "center" });
  }
  QM.showReport = function () { show(function () { return document.getElementById("set-report"); }); };
  QM.showCaps = function () { show(function () { return CAPS.map(fieldOf).filter(Boolean)[0]; }); };
  function show(control) {
    aimed = control;
    chosen = "set-service";
    window.addEventListener("hashchange", aim, { once: true }); // after the page of the address is shown
    window.location.hash = "#settings";
  }

  /* The caps of a day: money, chat calls and embedding calls, each beside what the day used. */
  function capItems(doc) {
    return ((doc.settings && doc.settings.items) || []).filter(function (item) { return CAPS.indexOf(item.name) >= 0; });
  }
  function spendRows(doc) {
    dom.used = {};
    dom.reachedLine = el("span");
    dom.reached = el("div.note.note-danger.set-note", icon("alert"), dom.reachedLine);
    var rows = capItems(doc).map(function (item) {
      dom.used[item.name] = el("div.set-value");
      return settingRow(item, dom.used[item.name]);
    });
    fillSpend(doc);
    return rows.concat(dom.reached);
  }
  /* What the day used, and that a cap is reached: no control stands in it, so `render` keeps it
     true while somebody is in the page. */
  function fillSpend(doc) {
    var spend = doc.spend || {}, calls = spend.calls || {}, tokens = spend.unpriced_tokens;
    var used = { daily_budget_usd: QM.money(spend.spent_usd || 0), daily_chat_calls: QM.number(calls.chat || 0), daily_embed_calls: QM.number(calls.embedding || 0) };
    var share = { daily_budget_usd: spend.spent_usd || 0, daily_chat_calls: calls.chat || 0, daily_embed_calls: calls.embedding || 0 };
    capItems(doc).forEach(function (item) {
      var limit = item.value === "" || item.value === noNumber(item) ? null : Number(item.value);
      var ratio = limit === null ? 0 : limit > 0 ? Math.min(1, share[item.name] / limit) : 1;
      var fill = el("div.meter-fill" + (ratio >= 1 ? ".danger" : ratio > 0.8 ? ".warn" : ""));
      fill.style.setProperty("--w", Math.round(ratio * 100) + "%");
      var box = QM.clear(dom.used[item.name]);
      if (spend.totals_incomplete) {
        box.textContent = t("settings.usage_unknown");
        return;
      }
      [el("span.set-value-main", { text: t("settings.used_today", { used: used[item.name] }) }), limit === null ? null : el("div.meter", fill),
        limit !== null && spend.resets_at_ms ? el("span.set-value-sub", { text: t("settings.resets_at", { time: QM.absTime(spend.resets_at_ms) }) }) : null,
        item.name === "daily_budget_usd" && tokens ? el("span.set-value-sub", { text: t("settings.unpriced", { n: QM.number(tokens) }) }) : null,
      ].forEach(function (part) { if (part) { box.appendChild(part); } });
    });
    dom.reached.hidden = !spend.exhausted;
    dom.reachedLine.textContent = spend.exhausted ? QM.capReached(spend) : "";
  }

  function endSession() {
    function end() { QM.api.logout().then(QM.sessionEnded, QM.sessionEnded); }
    if (!QM.adds.unsaved()) { end(); return; }
    var dlg = QM.dialog({ title: t("settings.end_session"), icon: "alert", tone: "warn" });
    dlg.body.appendChild(el("p.lead", { text: t("settings.end_unsaved") }));
    dlg.footer.appendChild(el("button.btn.btn-secondary", { type: "button", on: { click: function () { dlg.close(); } } },
      el("span", { text: t("common.cancel") })));
    dlg.footer.appendChild(el("button.btn.btn-danger", { type: "button", on: { click: end } },
      el("span", { text: t("settings.end_session_btn") })));
  }

  function generalRows(doc) {
    var tray = doc.tray || {};
    var trayBtn = action("tray", { disabled: !tray.available }, tray.visible ? "settings.tray_hide" : "settings.tray_show", function () {
      return QM.api.tray(!tray.visible).then(function (res) {
        if (res && res.tray && QM.state.overview) { QM.state.overview.tray = res.tray; }
        QM.toast("ok", t(res && res.tray && res.tray.visible ? "settings.tray_shown" : "settings.tray_hidden"));
        render(true);
      }, function (error) { QM.errorToast(error); });
    });
    var trayLine = t(tray.available ? (tray.visible ? "settings.tray_visible" : "settings.tray_hidden_now") : "settings.tray_unavailable",
      { reason: trayReason(tray.reason) });
    return [
      row("settings.language", null, seg("language", [["en", "English", "en"], ["zh", "中文", "zh-Hans"]], QM.i18n.lang, function (l) { QM.i18n.set(l); }, t("settings.language"))),
      row("settings.theme", null, seg("theme", [["auto", t("theme.auto"), null, "monitor"], ["light", t("theme.light"), null, "sun"], ["dark", t("theme.dark"), null, "moon"]],
        QM.theme, function (th) { QM.setTheme(th); }, t("settings.theme"))),
      row("settings.tray", trayLine + (tray.available && !tray.visible ? " " + t("settings.tray_note") : ""), trayBtn),
      row("settings.end_session", t(tray.available && tray.visible ? "settings.end_session_line" : "settings.end_session_open"),
        el("button.btn.btn-secondary.btn-sm", { type: "button", on: { click: endSession } }, el("span", { text: t("settings.end_session_btn") })))];
  }

  /* The users to erase from: the list is read again every half minute, and only a changed one is
     drawn, with the one chosen left chosen. */
  function fillUsers() {
    var pick = dom.users, users = QM.state.users || [];
    var sig = JSON.stringify(users.map(function (u) { return [u.user_id, u.label]; }));
    if (!pick || pick.getAttribute("data-users") === sig) { return; }
    var chosenUser = pick.value || QM.state.user;
    QM.clear(pick);
    var datasets = el("optgroup", { label: t("user.datasets") });
    users.forEach(function (u) {
      (QM.datasetOf(u.user_id) === null ? pick : datasets)
        .appendChild(el("option", { value: u.user_id, text: QM.userName(u.user_id) }));
    });
    if (datasets.firstChild) { pick.appendChild(datasets); }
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
    /* A dataset is confirmed by its name, a person by his id. */
    function sure() { return !!pick.value && typed.value === (QM.datasetOf(pick.value) || pick.value); }
    function sync() { go.disabled = !sure(); }
    pick.addEventListener("change", function () { typed.value = ""; sync(); });
    typed.addEventListener("input", sync);
    go.addEventListener("click", function () {
      var user = pick.value, name = QM.userName(user);
      if (!sure()) { return; }
      go.disabled = true;
      QM.api.deleteUser(user, user).then(function (result) {
        var title = t("settings.erased", { user: name });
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
      }, function (error) {
        if (request !== serial || dom.phone !== panel) { return; }
        acting = false;
        previous = "";
        link = null;
        QM.clear(panel).append(el("p", { role: "alert", text: t(error && error.code === "settings_locked" ? "refused.settings_locked" : "phone.error") }), button("refresh", "status"));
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
    var sig = JSON.stringify([doc && doc.console, doc && doc.tray, doc && doc.spend,
      doc && doc.settings, doc && doc.update, doc && doc.version]);
    if (!force && sig === lastSig) { return; }
    // A setting turned elsewhere is drawn at once, and so is what the day used; anything else
    // waits until nobody is in the page.
    var revision = doc && doc.settings && doc.settings.revision;
    var active = document.activeElement;
    if (!force && revision === lastRevision && active && active !== document.body && dom.root.contains(active)) {
      if (doc) { fillSpend(doc); }
      return;
    }
    lastSig = sig;
    lastRevision = revision;
    var kept = held();
    var root = QM.clear(dom.root);
    if (!doc) { root.appendChild(QM.skeletonLines(6)); return; }
    var groups = [
      group("general", "settings", "settings.general", generalRows(doc)),
      group("models", "chip", "settings.models_title", modelRows(doc), t("settings.models_note")),
      group("phone", "monitor", "phone.title", phoneRows(force), t("phone.intro")),
      group("privacy", "shield", "settings.privacy", privacyRow(doc)),
      QM.importRows ? group("import", "import", "import.title", QM.importRows("settings"), t("import.intro")) : null,
      group("service", "database", "settings.service", serviceRows(doc).concat(reportRow())),
      group("erase", "trash", "settings.erase", eraseRows(), t("settings.erase_line")),
    ].filter(Boolean);
    if (doc.update && doc.update.download && itemOf(doc, "auto_update").value !== "off") {
      var service = groups.findIndex(function (g) { return g.id === "set-service"; });
      groups.unshift(groups.splice(service, 1)[0]);
    }
    root.appendChild(el("div.settings", groupList(groups), el("div.set-main", groups)));
    drawn = {};
    fields().forEach(function (node) { drawn[node.getAttribute("data-keep")] = look(node); });
    putBack(kept);
    mark();
    aim();
  }
})();
