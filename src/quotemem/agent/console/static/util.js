/* QuoteMem console: DOM helpers, time formatting, toasts, dialogs and drawers.
   Every piece of data reaches the page through textContent or createElement. */
(function () {
  "use strict";
  var QM = window.QM = window.QM || {};
  var SVG_NS = "http://www.w3.org/2000/svg";

  /* el("div.card.wide", {attrs}, children...) */
  function el(spec, attrs) {
    var parts = spec.split(".");
    var node = document.createElement(parts[0] || "div");
    for (var i = 1; i < parts.length; i++) { if (parts[i]) node.classList.add(parts[i]); }
    var start = 1;
    if (attrs && typeof attrs === "object" && !(attrs instanceof Node) && !Array.isArray(attrs)) {
      start = 2;
      Object.keys(attrs).forEach(function (key) {
        var value = attrs[key];
        if (value === null || value === undefined || value === false) { return; }
        if (key === "text") { node.textContent = String(value); }
        else if (key === "on") {
          Object.keys(value).forEach(function (ev) { node.addEventListener(ev, value[ev]); });
        } else if (key === "class") {
          String(value).split(" ").forEach(function (c) { if (c) { node.classList.add(c); } });
        } else if (key === "style") {
          throw new Error("style attributes are not allowed");
        } else if (value === true) { node.setAttribute(key, ""); }
        else { node.setAttribute(key, String(value)); }
      });
    }
    for (var j = start; j < arguments.length; j++) { append(node, arguments[j]); }
    return node;
  }

  function append(node, child) {
    if (child === null || child === undefined || child === false) { return; }
    if (Array.isArray(child)) { child.forEach(function (c) { append(node, c); }); return; }
    if (child instanceof Node) { node.appendChild(child); return; }
    node.appendChild(document.createTextNode(String(child)));
  }

  function clear(node) {
    while (node.firstChild) { node.removeChild(node.firstChild); }
    return node;
  }

  function icon(name, extra) {
    var svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "icon" + (extra ? " " + extra : ""));
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    var use = document.createElementNS(SVG_NS, "use");
    use.setAttribute("href", "#i-" + name);
    svg.appendChild(use);
    return svg;
  }

  /* The icon sprite is our own static file, parsed with DOMParser and imported. */
  function loadIcons() {
    return fetch("icons.svg", { credentials: "same-origin" }).then(function (r) {
      return r.ok ? r.text() : "";
    }).then(function (text) {
      if (!text) { return; }
      var doc = new DOMParser().parseFromString(text, "image/svg+xml");
      var root = doc.documentElement;
      if (!root || root.nodeName !== "svg") { return; }
      var holder = document.getElementById("icon-sprite");
      Array.prototype.forEach.call(root.querySelectorAll("symbol"), function (symbol) {
        holder.appendChild(document.importNode(symbol, true));
      });
    }).catch(function () { /* icons are decoration */ });
  }

  function svg(name, attrs) {
    var node = document.createElementNS(SVG_NS, name);
    Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, String(attrs[k])); });
    return node;
  }

  /* Time ----------------------------------------------------------------- */
  function lang() { return QM.i18n ? QM.i18n.lang : "en"; }
  function locale() { return lang() === "zh" ? "zh-Hans" : "en"; }

  function toMs(value) {
    if (value === null || value === undefined || value === "") { return null; }
    if (typeof value === "number") { return isFinite(value) ? value : null; }
    var parsed = Date.parse(String(value));
    return isNaN(parsed) ? null : parsed;
  }

  function absTime(value, withTime) {
    var ms = toMs(value);
    if (ms === null) { return ""; }
    try {
      var opts = withTime === false
        ? { year: "numeric", month: "short", day: "numeric" }
        : { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" };
      return new Intl.DateTimeFormat(locale(), opts).format(new Date(ms));
    } catch (e) { return new Date(ms).toISOString(); }
  }

  function shortDate(value) {
    var ms = toMs(value);
    if (ms === null) { return ""; }
    var d = new Date(ms);
    var sameYear = d.getFullYear() === new Date(QM.now()).getFullYear();
    try {
      return new Intl.DateTimeFormat(locale(), sameYear
        ? { month: "short", day: "numeric" }
        : { year: "numeric", month: "short", day: "numeric" }).format(d);
    } catch (e) { return d.toISOString().slice(0, 10); }
  }

  function clock(value) {
    var ms = toMs(value);
    if (ms === null) { return ""; }
    try {
      return new Intl.DateTimeFormat(locale(), { hour: "2-digit", minute: "2-digit", second: "2-digit" })
        .format(new Date(ms));
    } catch (e) { return new Date(ms).toISOString().slice(11, 19); }
  }

  function relTime(value) {
    var ms = toMs(value);
    if (ms === null) { return QM.t("time.never"); }
    var diff = (ms - QM.now()) / 1000;
    var abs = Math.abs(diff);
    if (abs < 45) { return QM.t("time.just_now"); }
    var units = [["minute", 60], ["hour", 3600], ["day", 86400], ["month", 2592000], ["year", 31536000]];
    var unit = units[0];
    for (var i = 0; i < units.length; i++) { if (abs >= units[i][1]) { unit = units[i]; } }
    var n = Math.round(diff / unit[1]);
    try {
      return new Intl.RelativeTimeFormat(locale(), { numeric: "auto" }).format(n, unit[0]);
    } catch (e) { return String(Math.abs(n)) + " " + unit[0] + "s"; }
  }

  function duration(ms) {
    if (ms === null || ms === undefined || !isFinite(ms)) { return "–"; }
    var s = Math.max(0, Math.floor(ms / 1000));
    var d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    if (d > 0) { return QM.t("dur.dh", { d: d, h: h }); }
    if (h > 0) { return QM.t("dur.hm", { h: h, m: m }); }
    if (m > 0) { return QM.t("dur.m", { m: m }); }
    return QM.t("dur.s", { s: s });
  }

  /* A <time> element: relative text, absolute on hover, refreshed by the ticker. */
  function timeEl(value, mode) {
    var ms = toMs(value);
    var node = el("time.rel");
    if (ms === null) { node.textContent = QM.t("time.never"); return node; }
    node.setAttribute("datetime", new Date(ms).toISOString());
    node.setAttribute("title", absTime(ms));
    node.dataset.ms = String(ms);
    node.dataset.mode = mode || "rel";
    node.textContent = mode === "date" ? shortDate(ms) : relTime(ms);
    return node;
  }

  function refreshTimes(root) {
    Array.prototype.forEach.call((root || document).querySelectorAll("time.rel[data-mode='rel']"),
      function (node) { node.textContent = relTime(Number(node.dataset.ms)); });
  }

  function number(n) {
    if (n === null || n === undefined || !isFinite(n)) { return "–"; }
    try { return new Intl.NumberFormat(locale()).format(n); } catch (e) { return String(n); }
  }

  function money(n) {
    if (n === null || n === undefined || !isFinite(n)) { return "–"; }
    var digits = n < 1 ? 4 : 2;
    return "$" + Number(n).toFixed(digits);
  }

  function hostOf(url) {
    if (!url || typeof url !== "string") { return null; }
    try { return new URL(url).host; } catch (e) { return url; }
  }

  /* Toasts --------------------------------------------------------------- */
  function toast(kind, title, detail) {
    var region = document.getElementById("toasts");
    var node = el("div.toast.toast-" + kind, { role: kind === "error" ? "alert" : "status" },
      icon(kind === "error" ? "alert" : kind === "ok" ? "check" : "info", "toast-icon"),
      el("div.toast-body", el("div.toast-title", { text: title }),
        detail ? el("div.toast-detail", { text: detail }) : null),
      el("button.icon-btn.toast-close", { type: "button", "aria-label": QM.t("common.close"),
        on: { click: function () { dismiss(); } } }, icon("close")));
    region.appendChild(node);
    requestAnimationFrame(function () { node.classList.add("in"); });
    var timer = setTimeout(dismiss, kind === "error" ? 9000 : 4500);
    function dismiss() {
      clearTimeout(timer);
      node.classList.remove("in");
      node.classList.add("out");
      setTimeout(function () { if (node.parentNode) { node.parentNode.removeChild(node); } }, 200);
    }
    return dismiss;
  }

  function errorToast(error, fallbackKey) {
    var title = QM.t(fallbackKey || "error.generic");
    var detail = QM.describeError(error);
    toast("error", title, detail);
  }

  function copyText(text) {
    function done() { toast("ok", QM.t("common.copied")); }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, fallback);
    } else { fallback(); }
    function fallback() {
      var area = el("textarea.offscreen", { readonly: true, "aria-hidden": "true" });
      area.value = text;
      document.body.appendChild(area);
      area.select();
      try { document.execCommand("copy"); done(); } catch (e) { toast("error", QM.t("common.copy_failed")); }
      document.body.removeChild(area);
    }
  }

  function copyButton(text, labelKey) {
    return el("button.icon-btn.copy-btn", { type: "button", title: QM.t(labelKey || "common.copy"),
      "aria-label": QM.t(labelKey || "common.copy"),
      on: { click: function (e) { e.stopPropagation(); copyText(text); } } }, icon("copy"));
  }

  function download(name, text) {
    var blob = new Blob([text], { type: "application/json" });
    var url = URL.createObjectURL(blob);
    var a = el("a.offscreen", { href: url, download: name });
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(url); document.body.removeChild(a); }, 500);
  }

  /* Overlays: dialogs and the drawer share focus trapping and Esc -------- */
  var overlays = [];
  var FOCUSABLE = "a[href],button:not([disabled]),input:not([disabled]),select:not([disabled])," +
    "textarea:not([disabled]),[tabindex]:not([tabindex='-1'])";

  function focusables(node) {
    return Array.prototype.filter.call(node.querySelectorAll(FOCUSABLE), function (n) {
      return n.offsetParent !== null || n === document.activeElement;
    });
  }

  document.addEventListener("keydown", function (event) {
    var top = overlays[overlays.length - 1];
    if (!top) { return; }
    if (event.key === "Escape") {
      if (top.canClose()) { event.preventDefault(); top.close(); }
      return;
    }
    if (event.key === "Tab") {
      var items = focusables(top.panel);
      if (!items.length) { event.preventDefault(); top.panel.focus(); return; }
      var first = items[0], last = items[items.length - 1];
      if (event.shiftKey && (document.activeElement === first || !top.panel.contains(document.activeElement))) {
        event.preventDefault(); last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !top.panel.contains(document.activeElement))) {
        event.preventDefault(); first.focus();
      }
    }
  });

  function openOverlay(kind, options) {
    var opener = document.activeElement;
    var backdrop = el("div.backdrop.backdrop-" + kind);
    var panel = el("div." + kind, { role: "dialog", "aria-modal": "true", tabindex: "-1",
      "aria-labelledby": options.labelId || null });
    if (options.wide) { panel.classList.add("dialog-wide"); }
    backdrop.appendChild(panel);
    var layer = document.getElementById("overlays");
    layer.appendChild(backdrop);
    document.body.classList.add("has-overlay");
    var entry = {
      panel: panel, backdrop: backdrop, busy: false,
      canClose: function () { return !entry.busy; },
      close: function () {
        var index = overlays.indexOf(entry);
        if (index < 0) { return; }
        overlays.splice(index, 1);
        backdrop.classList.remove("in");
        backdrop.classList.add("out");
        setTimeout(function () { if (backdrop.parentNode) { backdrop.parentNode.removeChild(backdrop); } }, 200);
        if (!overlays.length) { document.body.classList.remove("has-overlay"); }
        if (options.onClose) { options.onClose(); }
        if (opener && opener.focus && document.contains(opener)) { opener.focus(); }
        /* A view can put focus back itself when the element that opened the overlay is gone. */
        if (!overlays.length && QM.emit) { QM.emit("overlays-closed"); }
      },
    };
    backdrop.addEventListener("mousedown", function (event) {
      if (event.target === backdrop && entry.canClose()) { entry.close(); }
    });
    overlays.push(entry);
    requestAnimationFrame(function () {
      backdrop.classList.add("in");
      /* What opened it may have put the focus on one of its controls already. */
      if (panel !== document.activeElement && panel.contains(document.activeElement)) { return; }
      var target = panel.querySelector("[autofocus]") || focusables(panel)[0] || panel;
      target.focus();
    });
    return entry;
  }

  function closeAllOverlays() {
    while (overlays.length) { overlays[overlays.length - 1].close(); }
  }

  /* A dialog: header (title, close), body, footer. */
  function dialog(options) {
    var id = "dlg-" + Math.random().toString(36).slice(2);
    var entry = openOverlay("dialog", { labelId: id, wide: options.wide, onClose: options.onClose });
    var body = el("div.dialog-body");
    var footer = el("div.dialog-footer");
    var closeBtn = el("button.icon-btn.dialog-close", { type: "button", "aria-label": QM.t("common.close"),
      on: { click: function () { if (entry.canClose()) { entry.close(); } } } }, icon("close"));
    var title = el("h2.dialog-title", { id: id, text: options.title });
    entry.panel.appendChild(el("div.dialog-head",
      options.icon ? el("span.dialog-icon" + (options.tone ? ".tone-" + options.tone : ""), icon(options.icon)) : null,
      title, closeBtn));
    entry.panel.appendChild(body);
    entry.panel.appendChild(footer);
    entry.body = body;
    entry.footer = footer;
    entry.title = title;
    entry.setBusy = function (busy) {
      entry.busy = busy;
      closeBtn.disabled = busy;
    };
    return entry;
  }

  function drawer(options) {
    var entry = openOverlay("drawer", { labelId: options.labelId, onClose: options.onClose });
    return entry;
  }

  function skeletonLines(count, cls) {
    var wrap = el("div.skeleton-group" + (cls ? "." + cls : ""), { "aria-hidden": "true" });
    for (var i = 0; i < count; i++) { wrap.appendChild(el("div.skeleton.sk-line.sk-w" + ((i % 3) + 1))); }
    return wrap;
  }

  function emptyState(iconName, title, line, action) {
    return el("div.empty",
      el("div.empty-art", icon(iconName)),
      el("div.empty-title", { text: title }),
      line ? el("p.empty-line", { text: line }) : null,
      action || null);
  }

  function chip(text, tone, iconName) {
    return el("span.chip" + (tone ? ".chip-" + tone : ""), iconName ? icon(iconName) : null, el("span", { text: text }));
  }

  /* A hint over `node` while the pointer is on it or the keyboard is at it: `head`, and a quieter
     `line` under it. One node for the page, found by the attributes, so a redraw takes it along. */
  var tipNode = null, tipping = false;
  function hideTip() {
    if (tipNode && tipNode.parentNode) { tipNode.parentNode.removeChild(tipNode); }
    tipNode = null;
  }
  function showTip(event) {
    var at = event.target && event.target.closest ? event.target.closest("[data-tip]") : null;
    hideTip();
    if (!at || event.pointerType === "touch" || (event.type === "focusin" && !at.matches(":focus-visible"))) { return; }
    tipNode = el("div.tip", { "aria-hidden": "true" }, el("strong", { text: at.getAttribute("data-tip") }),
      at.getAttribute("data-tip-line") ? el("span", { text: at.getAttribute("data-tip-line") }) : null);
    document.body.appendChild(tipNode);
    var r = at.getBoundingClientRect(), w = tipNode.offsetWidth, h = tipNode.offsetHeight;
    tipNode.style.left = Math.round(Math.max(8, Math.min(r.left + r.width / 2 - w / 2, document.documentElement.clientWidth - w - 8))) + "px";
    tipNode.style.top = Math.round(r.top - h - 6 < 8 ? r.bottom + 6 : r.top - h - 6) + "px";
  }
  function tip(node, head, line) {
    node.setAttribute("data-tip", head || line || "");
    if (head && line) { node.setAttribute("data-tip-line", line); }
    if (tipping || !document.addEventListener) { return; }
    tipping = true;
    document.addEventListener("pointerover", showTip);
    document.addEventListener("focusin", showTip);
    ["focusout", "pointerdown", "scroll"].forEach(function (name) { document.addEventListener(name, hideTip, true); });
  }

  /* Tools: one display name and monogram per client id, for the Agents page, the activity feed
     and each memory's source (no third-party logos) ------------------------------------------ */
  var TOOLS = {
    "claude-code": ["Claude Code", "CC", 0, "claude-code"],
    "codex": ["Codex", "CX", 2, "codex"],
    "cursor": ["Cursor", "CU", 5, "cursor"],
    "gemini-cli": ["Gemini CLI", "GE", 4, "gemini"],
    "cline": ["Cline", "CL", 3, "cline"],
    "goose": ["goose", "GO", 7, "goose"],
    "devin": ["Windsurf / Devin", "WD", 6, "devin"],
    "opencode": ["OpenCode", "OC", 1, "opencode"],
    "openclaw": ["OpenClaw", "OW", 3, "openclaw"],
    "dsh": ["DSH", "DS", 4, "dsh"],
    "continue": ["Continue", "CN", 6, "continue"],
  };
  /* A known tool's entry; ids such as "constructor" are not looked up on Object.prototype. */
  function knownTool(id) { return Object.prototype.hasOwnProperty.call(TOOLS, id) ? TOOLS[id] : null; }
  function hashIndex(text) {
    var h = 0;
    for (var i = 0; i < text.length; i++) { h = (h * 31 + text.charCodeAt(i)) >>> 0; }
    return h % 8;
  }

  /* The name a client id reads as: "Claude Code", "DSH · MCP" for mcp:dsh, "QuoteMem CLI". An id
     the console does not know reads as itself. */
  function agentName(id) {
    id = String(id || "unknown");
    if (knownTool(id)) { return knownTool(id)[0]; }
    if (id === "mcp") { return QM.t("agent.mcp"); }
    if (id.indexOf("mcp:") === 0) {
      var rest = id.slice(4);
      if (!rest) { return QM.t("agent.mcp"); }
      return QM.t("agent.mcp_named", { name: knownTool(rest) ? knownTool(rest)[0] : rest });
    }
    if (id === "quotemem-cli") { return QM.t("agent.cli"); }
    if (id === "quotemem-diary") { return QM.t("agent.diary"); }
    if (id === "console") { return QM.t("agent.console"); }
    if (id === "unknown") { return QM.t("agent.unknown"); }
    if (id === "other") { return QM.t("agent.other"); }  /* a label the service does not show */
    return id;
  }

  /* A tool's monogram; size is "sm" (28 px) or "xs" (18 px, beside a name in a line of text). */
  function avatar(id, size) {
    id = String(id || "unknown");
    var letters, color;
    if (knownTool(id)) { letters = knownTool(id)[1]; color = knownTool(id)[2]; }
    else if (id === "console" || id === "quotemem-cli" || id === "quotemem-diary") { letters = "QM"; color = 0; }
    else if (id === "unknown") { letters = "?"; color = 7; }
    else if (id === "other") { letters = "\u2026"; color = 7; }  /* a label the service does not show */
    else if (id.indexOf("mcp:") === 0 && knownTool(id.slice(4))) { letters = knownTool(id.slice(4))[1]; color = knownTool(id.slice(4))[2]; }
    else if (id.indexOf("mcp") === 0) {
      var name = id.slice(4).replace(/[^0-9a-z]/gi, "");
      letters = "M" + (name ? name.charAt(0).toUpperCase() : "");
      color = hashIndex(id);
    } else { letters = id.replace(/[^0-9a-z]/gi, "").slice(0, 2).toUpperCase() || "?"; color = hashIndex(id); }
    var cls = size === true || size === "sm" ? ".avatar-sm" : size === "xs" ? ".avatar-xs" : "";
    return el("span.avatar.avatar-" + color + cls, { "aria-hidden": "true", text: letters });
  }

  /* Which tool saved a memory: the "source" the service sends with each memory ({client,
     version, at_ms, action}, or null when it kept no record). The client names itself in its
     requests; the service does not verify it, so the console shows the name and never calls it
     verified. The action says what that tool's Add did: "added" and "corrected" wrote the
     memory; "supplemented" and "unchanged" only added detail to it or restated it, which the
     service keeps when no Add that wrote it was recorded (a memory saved before sources were). */
  var SOURCE_ACTIONS = ["added", "corrected", "supplemented", "unchanged"];
  var SOURCE_VERBS = { added: "source.saved_by", corrected: "source.saved_by",
    supplemented: "source.detail_by", unchanged: "source.confirmed_by" };
  function validSource(source) {
    return !!(source && typeof source === "object" && typeof source.client === "string" && source.client);
  }
  function sourceName(source) { return validSource(source) ? agentName(source.client) : null; }
  function sourceActionKey(source) {
    return validSource(source) && SOURCE_ACTIONS.indexOf(source.action) >= 0 ? source.action : null;
  }
  function sourceAction(source) {
    var action = sourceActionKey(source);
    return action ? QM.t("source.action." + action) : "";
  }
  /* Whether the source's tool wrote the memory's current statement (added or corrected it). */
  function sourceWrote(source) {
    var action = sourceActionKey(source);
    return action === "added" || action === "corrected";
  }
  /* "Claude Code 0.4.0": the name and, when the tool sent one, its version. */
  function sourceTool(source) {
    if (!validSource(source)) { return null; }
    var version = typeof source.version === "string" && source.version ? source.version : null;
    return agentName(source.client) + (version ? " " + version : "");
  }
  function sourceMs(source) { return validSource(source) ? toMs(source.at_ms) : null; }
  /* The tooltip of a source: the tool with its version, what it did and when, and that the
     tool named itself; for null, that the memory was saved before sources were recorded. */
  function sourceTitle(source) {
    if (!validSource(source)) { return QM.t("source.none_title"); }
    var parts = [sourceTool(source)];
    if (sourceAction(source)) { parts.push(sourceAction(source)); }
    if (sourceMs(source) !== null) { parts.push(absTime(sourceMs(source), false)); }
    return parts.join(" · ") + "\n" + QM.t("source.self_declared");
  }
  /* The parts of a source's line, with the verb its action earns and the date in the console's
     own short form: ["Saved by Claude Code 0.4.0", "Nov 27", "corrected"], ["Confirmed by
     Codex", "Nov 27"]. An action the console does not know reads "From {tool}". */
  function sourceParts(source) {
    if (!validSource(source)) { return [QM.t("source.none_title")]; }
    var action = sourceActionKey(source);
    var parts = [QM.t(action ? SOURCE_VERBS[action] : "source.from", { tool: sourceTool(source) })];
    if (sourceMs(source) !== null) { parts.push(shortDate(sourceMs(source))); }
    if (action && SOURCE_VERBS[action] === "source.saved_by") { parts.push(sourceAction(source)); }
    return parts;
  }
  /* "Saved by Claude Code 0.4.0 · Nov 27 · added", as text. */
  function sourceLine(source) { return sourceParts(source).join(" · "); }
  /* A compact source: the tool's monogram and name, or a muted dash with an explanation. */
  function sourceTag(source) {
    if (!validSource(source)) {
      return el("span.src-tag.src-none", { title: QM.t("source.none_title") },
        el("span", { "aria-hidden": "true", text: "—" }),
        el("span.sr-only", { text: QM.t("source.none") }));
    }
    return el("span.src-tag", { title: sourceTitle(source) }, avatar(source.client, "xs"),
      el("span.src-name", { text: sourceName(source) }));
  }

  /* A line of parts with a "·" between them, drawn by CSS. Each part carries its separator
     before it, and the line starts one separator to the left inside a clipping box, so the
     separator of the part that starts a line, first or wrapped, is never seen and no line
     ends with one. Parts are nodes or text; empty ones are left out. */
  function sepLine(spec, parts) {
    return el((spec || "span") + ".sep-clip", el("span.sep-line", parts.filter(function (part) {
      return part !== null && part !== undefined && part !== false && part !== "";
    }).map(function (part) { return el("span.meta-part", part instanceof Node ? part : el("span", { text: String(part) })); })));
  }
  /* A source's line as separated parts, beside its tool's monogram. */
  function sourceRow(spec, source) {
    return el(spec, { title: sourceTitle(source) },
      validSource(source) ? avatar(source.client, "xs") : el("span.src-dash", { "aria-hidden": "true", text: "—" }),
      sepLine("span", sourceParts(source)));
  }

  QM.TOOLS = TOOLS;
  QM.agentName = agentName;
  QM.avatar = avatar;
  QM.sourceName = sourceName;
  QM.sourceTool = sourceTool;
  QM.sourceAction = sourceAction;
  QM.sourceWrote = sourceWrote;
  QM.sourceTitle = sourceTitle;
  QM.sourceParts = sourceParts;
  QM.sourceLine = sourceLine;
  QM.sourceTag = sourceTag;
  QM.sourceRow = sourceRow;
  QM.sepLine = sepLine;
  QM.el = el;

  /* What a numbered answer to a forget takes (`takes` of its row): the words that label the row,
     and whether the rows are the ways to answer for one memory, so that one is picked. */
  var TAKES = { part: "forget.takes_part", whole: "forget.takes_whole", nothing: "forget.takes_nothing" };
  QM.forgetTakes = {
    key: function (row) { return Object.prototype.hasOwnProperty.call(TAKES, row.takes) ? TAKES[row.takes] : null; },
    one: function (rows) {
      return rows.some(function (row) { return row.takes === "part" || row.takes === "nothing"; });
    },
    /* A part that leaves what its memory says now takes only earlier words about it. Its text is
       then the same as the memory's other rows, so the row says what goes. */
    earlier: function (rows, row) {
      return row.takes === "part" && rows.some(function (other) {
        return other !== row && other.memory_id === row.memory_id && other.statement === row.statement;
      }) ? "forget.takes_earlier" : null;
    }
  };

  /* A choice can follow a write. "Keep this" is an answer, not a receipt. */
  var FORGET_LINE = { forgotten: "add.r_forget_done", verified: "forget.done", nothing_matched: "add.r_forget_none",
    which_one: "forget.which_line", choose: "add.r_forget_choose", incomplete: "add.r_forget_part",
    not_done: "add.r_forget_not_done", left: "add.r_forget_left" };

  function changed(f) { return f.forgotten > 0 || f.withheld_spans > 0; }

  /* Where else a forget that did what was asked found something that may still tell it:
     "messages", "memories", or null when the answer says that anything else is left to do. */
  QM.forgetRest = function (f) {
    var left = Array.isArray(f.remains) ? f.remains : [];
    if (f.status !== "incomplete" || !left.length || !left.every(function (r) {
      return r && (r.kind === "readable" || r.kind === "unchecked") &&
        (r.surface === "evidence" || r.surface === "memory" || r.surface === "memory_head");
    })) { return null; }
    return left.some(function (r) { return r.surface === "evidence"; }) ? "messages" : "memories";
  };

  QM.forgetLine = function (f) {
    if (changed(f) && QM.forgetRest(f)) { return "add.r_forget_rest"; }
    if (f.status === "left" && changed(f)) { return "add.r_forget_left_part"; }
    if (f.status === "nothing_matched" && f.withheld_spans > 0) { return "forget.words_withheld"; }
    if (f.status === "choose" || f.status === "which_one") {
      if (changed(f)) { return "add.r_forget_choose"; }
      var rows = f.choices || [];
      if (f.part_only || rows.some(function (row) { return row.takes === "part"; }) && rows.every(function (row) {
        return row.memory_id === rows[0].memory_id;
      })) { return "forget.part_line"; }
    }
    return FORGET_LINE[f.status] || "add.r_forget_pending";
  };

  QM.forgetCounts = function (f) {
    var parts = [];
    if (f.forgotten > 0) { parts.push(QM.tn("forget.n_memories", f.forgotten)); }
    if (f.withheld_spans > 0) {
      parts.push(QM.tn(parts.length ? "forget.n_more_sentences" : "forget.n_sentences", f.withheld_spans));
    }
    return parts.join(" · ");
  };

  /* The service's standard notices (api/memory_forget.py) and the console's own words for them. */
  var NOTICES = {
    "What was clear is already forgotten. The lines are what is left to decide.": "forget.part_done",
    "Nothing has changed yet. One line takes only what is clear. Every other line that takes something takes that too.": "forget.part_waits",
    "No memory matched. The words that tell it in your messages are withheld.": "forget.words_withheld"
  };

  /* Translate the standard notices. Keep a specific explanation as plain text. `alone`: the lines
     of the question aren't shown beside it. */
  QM.forgetNotice = function (f, alone) {
    var message = typeof f.message === "string" ? f.message.trim() : "";
    var key = Object.prototype.hasOwnProperty.call(NOTICES, message) ? NOTICES[message] : null;
    if (alone && key === "forget.part_waits") { key = "forget.part_waits_alone"; }
    return [QM.forgetCounts(f), key ? QM.t(key) : message].filter(Boolean).join(" · ");
  };

  QM.forgetReport = function (f) {
    var notice = QM.forgetNotice(f, true);
    if (f.status === "choose" || f.status === "which_one") {
      return notice ? notice + " " + QM.t("add.r_forget_choose") : QM.t(QM.forgetLine(f));
    }
    if (f.status === "nothing_matched") {
      if (f.withheld_spans > 0 && !f.forgotten && !f.message) { return notice + " · " + QM.t("forget.words_withheld"); }
      if (notice) { return notice; }
      if (f.earlier && f.earlier.in_chat === "forgotten") { return QM.t("forget.earlier_in_chat"); }
    }
    return [notice, QM.t(QM.forgetLine(f))].filter(Boolean).join(" · ");
  };

  /* Rows of one question that say the same words of different memories: `put(index, line)` gets
     what tells each apart, when it was said and, where that is the same too, its id's end. The
     memories are read once for one list of rows, however often it is drawn. */
  var saidOf = new WeakMap();
  QM.tellApart = function (user, rows, put) {
    function words(row) { return String(row.statement || "").trim(); }
    var same = rows.filter(function (row) {
      return row.memory_id && rows.some(function (other) {
        return other.memory_id && other.memory_id !== row.memory_id && words(other) === words(row);
      });
    });
    if (!same.length) { return; }
    if (!saidOf.has(rows)) {
      var ids = Array.from(new Set(same.map(function (row) { return row.memory_id; })));
      saidOf.set(rows, QM.api.memories({ user_id: user, status: "all", memory_ids: ids, limit: ids.length }).then(function (data) {
        var said = {};
        (data && data.memories || []).forEach(function (m) { said[m.memory_id] = m.quotes && m.quotes[0] ? m.quotes[0].said_at_ms : null; });
        return said;
      }, function () { return {}; }));
    }
    saidOf.get(rows).then(function (said) {
      function when(row) { return absTime(said[row.memory_id]); }
      same.forEach(function (row) {
        var alone = when(row) && same.every(function (other) {
          return other.memory_id === row.memory_id || words(other) !== words(row) || when(other) !== when(row);
        });
        put(rows.indexOf(row), [when(row) ? QM.t("forget.said_at", { date: when(row) }) : "",
          alone ? "" : "…\u2060" + String(row.memory_id).slice(-6)].filter(Boolean).join(" · "));
      });
    });
  };
  QM.svg = svg;
  QM.clear = clear;
  QM.icon = icon;
  QM.loadIcons = loadIcons;
  QM.toMs = toMs;
  QM.absTime = absTime;
  QM.shortDate = shortDate;
  QM.locale = locale;
  QM.clock = clock;
  QM.relTime = relTime;
  QM.duration = duration;
  QM.timeEl = timeEl;
  QM.refreshTimes = refreshTimes;
  QM.number = number;
  QM.money = money;
  QM.hostOf = hostOf;
  QM.toast = toast;
  QM.errorToast = errorToast;
  QM.copyText = copyText;
  QM.copyButton = copyButton;
  QM.download = download;
  QM.dialog = dialog;
  QM.drawer = drawer;
  QM.closeAllOverlays = closeAllOverlays;
  QM.skeletonLines = skeletonLines;
  QM.emptyState = emptyState;
  QM.chip = chip;
  QM.tip = tip;
  QM.now = function () { return Date.now() + (QM.clockSkew || 0); };
})();
