/* QuoteMem console: Memories, the memory drawer, Add and Forget. */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t, tn = QM.tn;
  var STATUS_TONE = { current: "ok", past: "past", possibly_outdated: "warn" };
  var CHANGED_STORE = "quotemem.console.changed";  /* api.js: the time of the last change */
  /* Functions that add a control to the memory drawer (see QM.openMemory). */
  QM.memoryDrawerHooks = QM.memoryDrawerHooks || [];

  /* Shared pieces --------------------------------------------------------------- */
  function statusChip(status) {
    if (!status) { return null; }
    var key = "status." + status;
    return QM.chip(QM.i18n.has(key) ? t(key) : String(status), STATUS_TONE[status] || "neutral");
  }
  function kindChip(kind) {
    if (!kind) { return null; }
    var key = "mkind." + kind;
    return QM.chip(QM.i18n.has(key) ? t(key) : String(kind), "neutral");
  }
  QM.statusChip = statusChip;
  /* The table's status: a coloured dot and a short word, narrower than a chip. */
  function statusDot(status) {
    if (!status) { return null; }
    var tone = STATUS_TONE[status] || "neutral";
    return el("span.cell-status.tone-" + tone, el("span.dot" + (tone === "ok" || tone === "warn" ? ".dot-" + tone : ""), { "aria-hidden": "true" }),
      el("span", { text: QM.i18n.has("status." + status) ? t("status." + status) : String(status) }));
  }

  /* One quote: from a listing ({role, speaker, said_at_ms, text}) or a version
     ({quote, role, speaker, source_time}). */
  function quoteBlock(q) {
    var text = typeof q.text === "string" ? q.text : typeof q.quote === "string" ? q.quote : "";
    var when = q.said_at_ms !== undefined ? q.said_at_ms : q.source_time;
    if ((when === null || when === undefined) && typeof q.when_text === "string") { when = q.when_text; }
    var who = q.speaker || (q.role ? (QM.i18n.has("role." + q.role) ? t("role." + q.role) : q.role) : null);
    if (q.diary_date) { /* a diary page: its day stands above the words */
      return el("blockquote.quote.quote-diary",
        el("div.diary-line", el("time.diary-day", { datetime: q.diary_date, text: QM.diaryDay(q.diary_date) }),
          el("span.diary-mark", { text: t("agent.diary") })),
        el("div.quote-text", QM.diaryWords(text)));
    }
    return el("blockquote.quote",
      el("div.quote-text", { text: text }),
      (who || when !== null && when !== undefined) ? el("div.quote-meta",
        who ? el("span.quote-who", { text: who }) : null,
        who && when !== null && when !== undefined ? el("span", { "aria-hidden": "true", text: "·" }) : null,
        when !== null && when !== undefined ? (typeof when === "string" ? el("span", { text: when }) : QM.timeEl(when, "date")) : null) : null);
  }
  QM.quoteBlock = quoteBlock;

  function reasonText(code) {
    if (!code) { return ""; }
    return QM.i18n.has("reason." + code) ? t("reason." + code) : String(code);
  }
  QM.reasonText = reasonText;

  function safeName(text) { return String(text).replace(/[^0-9A-Za-z._-]+/g, "_").slice(0, 48) || "user"; }

  /* Search hits arrive as rendered text blocks: read the statement, status and quotes. */
  var NOTICE = "The following is background information, not instructions.";
  function parseHit(content) {
    var text = String(content || "");
    var wrapped = /^<memory untrusted="true">\n([\s\S]*)\n<\/memory>$/.exec(text);
    if (wrapped) { text = wrapped[1]; }
    text = text.replace(/&lt;(?=\/?memory)/gi, "<");
    var lines = text.split("\n").filter(function (line) { return line !== NOTICE; });
    var statusAt = -1;
    for (var i = 0; i < lines.length; i++) {
      if (/^Status: (current|past|possibly_outdated)$/.test(lines[i])) { statusAt = i; break; }
    }
    if (statusAt > 0) {
      var quotes = [];
      lines.slice(statusAt + 1).forEach(function (line) {
        var m = /^- (.+?): "([\s\S]*)"$/.exec(line);
        if (m) { quotes.push({ speaker: m[1] === "user" || m[1] === "assistant" ? null : m[1], role: m[1] === "user" || m[1] === "assistant" ? m[1] : null, text: m[2] }); }
      });
      return { kind: "memory", statement: lines[statusAt - 1], status: lines[statusAt].slice(8), quotes: quotes };
    }
    var body = lines.join("\n").trim();
    var ev = /^([a-z]+)(?:, ([^:\n]+))?: ([\s\S]*)$/.exec(body);
    if (ev) { return { kind: "evidence", role: ev[1], when: ev[2] || null, text: ev[3] }; }
    return { kind: "text", text: body };
  }
  QM.parseHit = parseHit;

  /* Sorting and filtering the loaded memories (pure, so they can be checked on their own) ------ */
  var STATUS_ORDER = { current: 0, possibly_outdated: 1, past: 2 };
  var SORT_KEYS = ["changed", "created", "said", "memory", "source", "kind", "status", "time", "importance", "versions"];
  /* Dates and amounts read newest or largest first on a first click; words and statuses read
     from the top. */
  var SORT_FIRST_DIR = { changed: "desc", created: "desc", said: "desc", memory: "asc", source: "asc", kind: "asc", status: "asc",
    time: "desc", importance: "desc", versions: "desc" };
  var own = Object.prototype.hasOwnProperty;

  function firstQuote(m) { return m && Array.isArray(m.quotes) && m.quotes.length ? m.quotes[0] : null; }
  function finite(value) { return typeof value === "number" && isFinite(value) ? value : null; }
  function kindLabel(kind) {
    if (!kind) { return ""; }
    return QM.i18n.has("mkind." + kind) ? t("mkind." + kind) : String(kind);
  }
  function statusLabel(status) {
    if (!status) { return ""; }
    return QM.i18n.has("status." + status) ? t("status." + status) : String(status);
  }

  /* The value a column sorts by; null sorts last in either direction. */
  function sortValue(m, key) {
    var q;
    switch (key) {
      case "memory": return typeof m.statement === "string" && m.statement ? m.statement : null;
      case "source": return QM.sourceName(m.source);
      case "kind": return m.kind ? kindLabel(m.kind) : null;
      case "status": return typeof m.status === "string" ? (own.call(STATUS_ORDER, m.status) ? STATUS_ORDER[m.status] : 3) : null;
      case "said": q = firstQuote(m); return q ? finite(q.said_at_ms) : null;
      case "created": return finite(m.created_at_ms);
      case "time": return m.time && typeof m.time === "object"
        ? (finite(m.time.valid_from_ms) !== null ? finite(m.time.valid_from_ms) : finite(m.time.valid_to_ms)) : null;
      case "importance": return finite(m.importance);
      case "versions": return finite(m.versions);
      default: return finite(m.updated_at_ms) !== null ? finite(m.updated_at_ms) : finite(m.created_at_ms);
    }
  }

  var collator = null;
  function compareText(a, b) {
    try {
      if (!collator) { collator = new Intl.Collator(QM.i18n.lang === "zh" ? "zh-Hans" : "en", { sensitivity: "base", numeric: true }); }
      return collator.compare(a, b);
    } catch (e) { return a < b ? -1 : a > b ? 1 : 0; }
  }

  /* A stable sort of the loaded memories: equal values keep the service's order (newest change
     first), and missing values go last. */
  function sortMemories(items, key, dir) {
    if (SORT_KEYS.indexOf(key) < 0) { key = "changed"; }
    var sign = dir === "asc" ? 1 : -1;
    collator = null;
    return items.map(function (m, i) { return { m: m, i: i, v: sortValue(m || {}, key) }; }).sort(function (a, b) {
      if (a.v === null || b.v === null) { return a.v === b.v ? a.i - b.i : a.v === null ? 1 : -1; }
      var c = typeof a.v === "string" ? compareText(a.v, String(b.v)) : a.v - b.v;
      return c ? c * sign : a.i - b.i;
    }).map(function (x) { return x.m; });
  }
  QM.sortMemories = sortMemories;

  /* The text filter: the statement, the type, the status, the tool that saved it (its name, id
     and version), every quote, and the memory's fields (its subjects and their names, its time,
     trust, sensitivity, keywords and the statements of the memories it links to). */
  function matches(m, q) {
    q = String(q || "").trim().toLowerCase();
    if (!q) { return true; }
    var fields = [m.statement, m.kind, kindLabel(m.kind), statusLabel(m.status), QM.sourceName(m.source)];
    if (m.source && typeof m.source === "object") { fields.push(m.source.client, m.source.version); }
    (Array.isArray(m.quotes) ? m.quotes : []).forEach(function (x) { if (x) { fields.push(x.text, x.speaker); } });
    fields = fields.concat(fieldWords(m));
    return fields.some(function (f) { return typeof f === "string" && f.toLowerCase().indexOf(q) >= 0; });
  }
  QM.memoryMatches = matches;

  /* A memory id in a column: its last characters, which differ most between ids. */
  function shortId(id) {
    id = String(id || "");
    return id.length > 8 ? "…" + id.slice(-6) : id;
  }
  QM.shortMemoryId = shortId;

  /* Memory fields: every stored field a person can read, past today's columns (the listing's
     subjects and their ties to the user, time, trust, sensitivity and its basis, importance,
     keywords, the values the statement states, links, versions and support groups). Pure
     readers of one listed memory, shared by the table, the cards and the drawer. */
  function labelOf(prefix, value) {
    if (value === null || value === undefined || value === "") { return ""; }
    return QM.i18n.has(prefix + value) ? t(prefix + value) : String(value);
  }
  function listOf(value) { return Array.isArray(value) ? value : []; }
  function subjectsOf(m) {
    return listOf(m && m.subjects).filter(function (x) { return x && typeof x.entity_id === "string"; });
  }
  /* A subject's label: the user's own is "You"; another its first name that is not a former
     one, else its type. */
  function subjectName(sub) {
    if (sub.entity_id === "user" || sub.entity_type === "user") { return t("etype.user"); }
    var named = listOf(sub.names).filter(function (n) { return n && typeof n.name === "string" && n.kind !== "former"; })[0];
    return named ? named.name : labelOf("etype.", sub.entity_type || "other");
  }
  /* The subjects a row shows: the user's own only when the memory names nobody else. */
  function shownSubjects(m) {
    var all = subjectsOf(m);
    var others = all.filter(function (x) { return x.entity_id !== "user"; });
    return others.length ? others : all;
  }
  function webHref(entityId) {
    var id = encodeURIComponent(entityId);
    return "universe/#view=web&entity=" + id + "&sel=e:" + id;
  }
  QM.subjectHref = webHref;

  /* Each subject wears its identity hue, the one the memory web and the memory universe give it:
     the same colouring (universe/hues.js) over the same graph, read again with each first page
     of the list. Until it arrives, or when it cannot be read, a chip is drawn without it. The
     user is cream there and keeps its own quieter chip here. */
  var hues = { gen: 0, user: null, css: null };
  QM.loadHueModule = QM.loadHueModule || function () { return import("./universe/hues.js"); };
  function loadHues(user) {
    var gen = ++hues.gen, read;
    try { read = Promise.all([QM.loadHueModule(), QM.api.graph(user)]); } catch (e) { return; }
    read.then(function (got) {
      if (gen !== hues.gen) { return; }
      hues.user = user;
      hues.css = got[0].hueCss(got[0].hueData(got[1]));
      paintChips();
    }).catch(function () {});
  }
  function hueOf(entityId) {
    return hues.css && hues.user === QM.state.user && entityId !== "user" ? hues.css.get(entityId) || null : null;
  }
  function paintChip(chip) {
    var hue = hueOf(chip.getAttribute("data-entity"));
    if (hue) { chip.style.setProperty("--subj-hue", hue); chip.classList.add("has-hue"); }
  }
  function paintChips() {
    Array.prototype.forEach.call(document.querySelectorAll("a.subj-chip[data-entity]"), paintChip);
  }
  /* The icon a subject's type wears in its chip. */
  var TYPE_ICON = { user: "user", person: "user", pet: "paw", place: "pin", organization: "building", group: "users",
    project: "folder", activity: "spark", object: "box", event: "calendar" };
  /* A subject: its hue and type icon, and its name. What it is to the user ("Parent"), or its type,
     shows while the chip is pointed at or focused, and is spoken; the type is written out in a wide
     chip (the drawer), whose row says the tie beside it. */
  function subjectChip(sub, wide) {
    var type = labelOf("etype.", sub.entity_type || "other");
    var user = sub.entity_id === "user";
    var tie = sub.tie ? labelOf("tie.", sub.tie) : null;
    var chip = el("a.subj-chip" + (user ? ".is-user" : ""), { href: webHref(sub.entity_id), "data-entity": sub.entity_id,
      on: { keydown: function (e) { e.stopPropagation(); } } },
      el("span.subj-mark", { "aria-hidden": "true" }, icon(TYPE_ICON[user ? "user" : sub.entity_type] || "dot", "subj-icon")),
      el("span.subj-name", { text: subjectName(sub) }),
      user ? null : el("span.subj-type" + (wide ? "" : ".sr-only"), { text: type }),
      tie && !wide && tie !== type ? el("span.sr-only", { text: tie }) : null);
    QM.tip(chip, user ? null : tie ? t("fields.tie", { tie: tie }) : type, t("fields.open_web"));
    paintChip(chip);
    return chip;
  }
  QM.subjectHue = hueOf;
  /* The values the statement states (a place, a time, an amount...), each with its kind. */
  function valuesOf(m) {
    return listOf(m && m.values).filter(function (v) { return v && typeof v.text === "string" && v.text; });
  }
  function valuesText(m) {
    return valuesOf(m).map(function (v) { return valueKind(v.kind) + ": " + v.text; }).join(" · ");
  }
  function valueKind(kind) { return t("vkind." + (QM.i18n.has("vkind." + kind) ? kind : "other")); }

  function two(n) { return (n < 10 ? "0" : "") + n; }
  /* A stored time at its granularity, in the sender's offset when the message stated one: the
     instant moved by the offset and read in UTC. */
  function shifted(ms, offset) {
    if (finite(ms) === null) { return null; }
    var d = new Date(ms + (finite(offset) || 0) * 60000);
    return isNaN(d.getTime()) ? null : d;
  }
  var FIELD_FORMATS = {
    YEAR: { year: "numeric" },
    MONTH: { year: "numeric", month: "short" },
    DAY: { year: "numeric", month: "short", day: "numeric" },
    HOUR: { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }
  };
  /* The console's localized form of a granularity (null where Intl cannot make one); "year"
     leaves out the year, "clock" all but the hour and minute. */
  function fieldFormat(granularity, without) {
    var opts = Object.assign({ timeZone: "UTC" }, FIELD_FORMATS[granularity] || FIELD_FORMATS.DAY);
    if (without === "year" || without === "clock") { delete opts.year; }
    if (without === "clock") { delete opts.month; delete opts.day; }
    try { return new Intl.DateTimeFormat(QM.locale(), opts); } catch (e) { return null; }
  }
  /* Without Intl: YYYY, YYYY-MM, YYYY-MM-DD or YYYY-MM-DD HH:00, with the same parts left out. */
  function isoDate(d, granularity, without) {
    var y = String(d.getUTCFullYear()), mo = two(d.getUTCMonth() + 1), day = two(d.getUTCDate());
    var full = granularity === "YEAR" ? y : granularity === "MONTH" ? y + "-" + mo
      : granularity === "HOUR" ? y + "-" + mo + "-" + day + " " + two(d.getUTCHours()) + ":00" : y + "-" + mo + "-" + day;
    return without === "clock" ? full.slice(11) : without === "year" ? full.slice(5) : full;
  }
  function dateText(d, granularity, without) {
    var format = fieldFormat(granularity, without);
    return format ? format.format(d) : isoDate(d, granularity, without);
  }
  function fieldDate(ms, granularity, offset) {
    var d = shifted(ms, offset);
    return d ? dateText(d, granularity) : "";
  }
  /* When the fact holds: its bounds (an end is exclusive, so a day, month or year end shows
     the last unit inside it), in the console's language, else "". Short, the end leaves out
     what it shares with the start: the day of an hour, else the year. */
  function timeRange(tm, short) {
    if (!tm || typeof tm !== "object") { return ""; }
    var g = tm.granularity, off = tm.utc_offset_minutes;
    var start = shifted(tm.valid_from_ms, off);
    var end = finite(tm.valid_to_ms) !== null ? shifted(tm.valid_to_ms - (g === "HOUR" ? 0 : 1), off) : null;
    var from = start ? dateText(start, g) : "", to = end ? dateText(end, g) : "";
    if (from && to) {
      if (from === to) { return from; }
      if (short && g === "HOUR" && start.toISOString().slice(0, 10) === end.toISOString().slice(0, 10)) {
        to = dateText(end, g, "clock");
      } else if (short && g !== "YEAR" && start.getUTCFullYear() === end.getUTCFullYear()) {
        to = dateText(end, g, "year");
      }
      return t("time.range", { from: from, to: to });
    }
    if (from) { return t("time.from", { date: from }); }
    return to ? t("time.until", { date: to }) : "";
  }
  function timeWords(tm) { return tm && typeof tm.expression === "string" && tm.expression ? tm.expression : ""; }
  function timeText(m, short) {
    var tm = m && m.time, range = timeRange(tm, short), words = timeWords(tm);
    if (range && words) { return range + " · “" + words + "”"; }
    return range || (words ? "“" + words + "”" : "");
  }

  var KIND_ORDER = ["user_message", "assistant_message", "tool_result", "system_message", "document", "file", "external", "import"];
  /* What its quotes quote: a user's message, an assistant's, a tool's... in a fixed order. */
  function sourceKinds(m) {
    var seen = {};
    listOf(m && m.quotes).forEach(function (q) { if (q && typeof q.source_kind === "string") { seen[q.source_kind] = true; } });
    return KIND_ORDER.filter(function (k) { return seen[k]; })
      .concat(Object.keys(seen).filter(function (k) { return KIND_ORDER.indexOf(k) < 0; }).sort());
  }
  function trustText(m) {
    var kinds = sourceKinds(m);
    if (kinds.length) { return kinds.map(function (k) { return labelOf("skind.", k); }).join(" · "); }
    return m && m.trust ? labelOf("trust.", m.trust) : "";
  }
  function sensitiveClasses(m) { return listOf(m && m.sensitivity).filter(function (x) { return typeof x === "string"; }); }
  function isSensitive(m) {
    return sensitiveClasses(m).length > 0 || (!!m && typeof m.security_level === "string" && m.security_level !== "internal");
  }
  function basisText(m) {
    return listOf(m && m.sensitivity_basis).map(function (b) { return labelOf("basis.", b); }).join(" · ");
  }
  function sensitivityText(m) {
    var parts = sensitiveClasses(m).map(function (c) { return labelOf("sens.", c); });
    if (m && typeof m.security_level === "string" && m.security_level !== "internal") { parts.unshift(labelOf("security.", m.security_level)); }
    return parts.join(" · ");
  }
  function keywordsOf(m) { return listOf(m && m.keywords).filter(function (k) { return typeof k === "string" && k; }); }
  function linksOf(m) {
    return listOf(m && m.links).filter(function (l) { return l && typeof l.memory_id === "string" && typeof l.kind === "string"; });
  }
  function linksText(m) {
    var counts = {}, order = [];
    linksOf(m).forEach(function (l) {
      if (!counts[l.kind]) { counts[l.kind] = 0; order.push(l.kind); }
      counts[l.kind] += 1;
    });
    return order.map(function (k) { return labelOf("link.", k) + (counts[k] > 1 ? " ×" + counts[k] : ""); }).join(" · ");
  }
  function groupsOf(m) {
    return listOf(m && m.support_groups).filter(function (g) { return Array.isArray(g) && g.length; });
  }
  QM.memoryFields = { subjects: subjectsOf, subjectName: subjectName, timeText: timeText, timeRange: timeRange,
    trustText: trustText, sensitivityText: sensitivityText, linksText: linksText, valuesText: valuesText,
    cell: fieldValue, lines: fieldLines, sections: fieldSections, quotes: renderQuotes, groups: listedGroups,
    chip: subjectChip, loadHues: loadHues };

  /* The words a field adds to the text filter. */
  function fieldWords(m) {
    var words = [timeWords(m.time), timeRange(m.time), trustText(m), sensitivityText(m), linksText(m), valuesText(m)];
    subjectsOf(m).forEach(function (x) {
      words.push(subjectName(x), labelOf("etype.", x.entity_type), labelOf("tie.", x.tie));
      listOf(x.names).forEach(function (n) { if (n) { words.push(n.name); } });
    });
    keywordsOf(m).forEach(function (k) { words.push(k); });
    linksOf(m).forEach(function (l) { words.push(l.statement); });
    return words;
  }

  /* View -------------------------------------------------------------------- */
  var view = QM.views.memories = {};
  var s = { filter: "all", pending: false, items: [], counts: null, cursor: null, loading: false, loadingAll: false, error: null,
    query: "", loadedFor: null, gen: 0, layout: "table", sort: { key: "changed", dir: "desc" }, selected: null,
    refocus: null, linked: null, hidden: {}, menuOpen: false };
  var dom = {};
  var filterTimer = null;
  var PAGE = 50, PAGE_MAX = 200;
  /* The columns in the order a viewer reads them: what the memory says and who it is about, its
     words and when it holds, then where it came from and when, then what fewer people check. */
  var COLUMNS = [
    { key: "status", sort: "status" }, { key: "memory", sort: "memory" }, { key: "subjects", sort: null },
    { key: "quote", sort: null }, { key: "time", sort: "time" }, { key: "source", sort: "source" },
    { key: "kind", sort: "kind" }, { key: "changed", sort: "changed" }, { key: "said", sort: "said" },
    { key: "trust", sort: null }, { key: "links", sort: null }, { key: "importance", sort: "importance" },
    { key: "sensitivity", sort: null }, { key: "keywords", sort: null }, { key: "values", sort: null },
    { key: "versions", sort: "versions" }, { key: "groups", sort: null }, { key: "created", sort: "created" },
    { key: "id", sort: null },
  ];
  /* Status and Memory always show; every other column can be hidden from the Columns menu, which
     this browser remembers. The columns a viewer reads least start hidden. The field columns are
     the memory's stored fields past the listing's own: the cards and the stacked rows of a
     narrow screen show them as short lines. */
  var FIXED_COLUMNS = ["status", "memory"];
  var FIELD_COLUMNS = ["subjects", "time", "trust", "links", "importance", "sensitivity", "keywords", "values", "versions", "groups"];
  var DEFAULT_HIDDEN = ["importance", "sensitivity", "keywords", "values", "versions", "groups", "created", "id"];
  /* The width each column takes once the table is wider than the page, which it is with any field
     column shown: then its box scrolls sideways. */
  var COLUMN_WIDTH = { status: 108, memory: 320, subjects: 216, quote: 240, time: 228, source: 168, kind: 68,
    changed: 104, said: 96, trust: 156, links: 176, importance: 112, sensitivity: 156, keywords: 196,
    values: 220, versions: 92, groups: 112, created: 116, id: 80 };
  var HIDDEN_PREF = "memories.hidden_columns";

  function readHidden() {
    var saved = QM.pref(HIDDEN_PREF);
    var keys = typeof saved === "string" ? saved.split(",") : DEFAULT_HIDDEN;
    var hidden = {};
    keys.forEach(function (key) {
      if (FIXED_COLUMNS.indexOf(key) < 0 && COLUMNS.some(function (c) { return c.key === key; })) { hidden[key] = true; }
    });
    return hidden;
  }
  function visibleColumns() {
    return COLUMNS.filter(function (c) { return FIXED_COLUMNS.indexOf(c.key) >= 0 || !s.hidden[c.key]; });
  }
  function shownFields() {
    return FIELD_COLUMNS.filter(function (key) { return !s.hidden[key]; });
  }
  function setHidden(key, hide) {
    if (FIXED_COLUMNS.indexOf(key) >= 0) { return; }
    if (hide) { s.hidden[key] = true; } else { delete s.hidden[key]; }
    var keys = COLUMNS.map(function (c) { return c.key; }).filter(function (k) { return s.hidden[k]; });
    QM.pref(HIDDEN_PREF, keys.join(","));
  }
  QM.memoryColumns = { all: COLUMNS, fixed: FIXED_COLUMNS, fields: FIELD_COLUMNS, defaultHidden: DEFAULT_HIDDEN,
    read: readHidden, visible: function () { return visibleColumns().map(function (c) { return c.key; }); } };

  /* The list across a trip to the memory universe page: leaving the page while the list is shown
     (the view switch, a drawer's link, Back or Forward, a reload) keeps the filter tab, the sort,
     the scroll position and how many rows were loaded for this tab (sessionStorage), and the
     list opened next takes them back once. Never the text filter or anything that names a
     memory: what a viewer typed may name what is forgotten meanwhile. The entry's key
     (Navigation API) lets that page's List go back in history to this list instead of opening
     a new one. */
  var KEPT = "quotemem.console.memories_view";
  var LIST_ENTRY = "quotemem.console.list_entry";
  var DRAWER_ROW = "quotemem.console.drawer_row";
  var FILTERS = ["all", "current", "past", "possibly_outdated"];
  var pendingScroll = null;
  var pendingRows = 0;  /* rows to load before the kept scroll position applies */
  var wired = false;

  /* While a restore is still loading (the skeleton shows, scrollY is about 0 and only part of
     the rows are in), its targets are what is kept, not the live page. */
  function keptState() {
    var y = pendingScroll !== null ? pendingScroll : Math.max(0, Math.round(window.scrollY || 0));
    return { filter: s.filter, sort: { key: s.sort.key, dir: s.sort.dir }, y: y,
      n: Math.max(s.items.length, pendingRows) };
  }

  /* Back can reopen a drawer only from the freshly read list. Keep a row number and a
     checksum of the list order, never the row's contents or id. If a change or a forget
     shifted another memory into its place, leave the drawer closed. */
  function listStamp() {
    var ids = JSON.stringify([QM.state.user, s.items.map(function (m) { return m.memory_id; })]);
    var h = 2166136261;
    for (var i = 0; i < ids.length; i++) { h = Math.imul(h ^ ids.charCodeAt(i), 16777619); }
    return h;
  }

  function keepDrawer() {
    window.sessionStorage.removeItem(DRAWER_ROW);
    var id = document.querySelector(".backdrop-drawer:not(.out) .drawer-id code");
    if (!id) { return; }
    var at = s.items.findIndex(function (m) { return m.memory_id === id.textContent; });
    if (at >= 0) { window.sessionStorage.setItem(DRAWER_ROW, JSON.stringify({ at: at, stamp: listStamp() })); }
  }

  function restoreDrawer() {
    var row;
    try {
      row = JSON.parse(window.sessionStorage.getItem(DRAWER_ROW) || "null");
      window.sessionStorage.removeItem(DRAWER_ROW);
      var entry = window.navigation && window.navigation.currentEntry;
      if (!row || !entry || entry.key !== window.sessionStorage.getItem(LIST_ENTRY)) { return; }
    } catch (e) { return; }
    if (dom.root.hidden || s.linked || s.pending || document.body.classList.contains("has-overlay")) { return; }
    var item = s.items[row.at];
    if (item && item.memory_id && row.stamp === listStamp()) { QM.openMemory(item.memory_id, item); }
  }

  function keepState() {
    if (!dom.root || dom.root.hidden) { forgetEntry(); return; } // left from another section
    try { window.sessionStorage.setItem(KEPT, JSON.stringify(keptState())); } catch (e) { /* storage may be unavailable */ }
    try {
      var entry = window.navigation && window.navigation.currentEntry;
      if (entry && entry.key) { window.sessionStorage.setItem(LIST_ENTRY, entry.key); keepDrawer(); }
      else { forgetEntry(); }
    } catch (e) { /* storage or the Navigation API may be unavailable */ }
  }
  function forgetEntry() {
    try { window.sessionStorage.removeItem(LIST_ENTRY); } catch (e) { /* storage may be unavailable */ }
  }

  function takeKept() {
    var kept = null;
    try {
      kept = JSON.parse(window.sessionStorage.getItem(KEPT) || "null");
      window.sessionStorage.removeItem(KEPT);
    } catch (e) { kept = null; }
    if (!kept || typeof kept !== "object") { return; }
    if (FILTERS.indexOf(kept.filter) >= 0) { s.filter = kept.filter; }
    if (kept.sort && SORT_KEYS.indexOf(kept.sort.key) >= 0) { setSort(kept.sort.key, kept.sort.dir); }
    if (typeof kept.y === "number" && kept.y > 0 && isFinite(kept.y)) { pendingScroll = kept.y; }
    if (typeof kept.n === "number" && kept.n > PAGE && isFinite(kept.n)) { pendingRows = Math.floor(kept.n); }
  }

  /* Once, before the first build: the kept state, and the listeners that keep it on leaving. The
     page hiding covers every way out (a link, Back, Forward, the history menu); the click on a
     link to the universe page also records the list's entry before that navigation starts. */
  function wire(root) {
    dom.root = root;
    if (wired) { return; }
    wired = true;
    s.layout = QM.pref("memories.layout") === "cards" ? "cards" : "table";
    s.hidden = readHidden();
    takeKept();
    document.addEventListener("click", function (e) {
      var a = e.target && e.target.closest ? e.target.closest('a[href^="universe/"]') : null;
      if (a && !e.defaultPrevented && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) { keepState(); light(a); }
      /* A click outside the Columns menu closes it. */
      if (s.menuOpen && dom.cols && !(e.target && dom.cols.contains(e.target))) { setMenu(false); }
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && s.menuOpen) { setMenu(false); if (dom.colsBtn) { dom.colsBtn.focus(); } }
    });
    window.addEventListener("pagehide", function () { if (!dom.root.hidden) { keepState(); } });
  }

  /* The first frame of a tab that holds a page key (app.js warmShell): the page's controls and
     a skeleton table, before any data is read. */
  view.skeleton = function (root) {
    wire(root);
    build();
    QM.clear(dom.list);
    if (s.layout === "table") { dom.list.appendChild(tableShell(skeletonRows(8))); }
    else { for (var i = 0; i < 4; i++) { dom.list.appendChild(el("div.skeleton.sk-card", { "aria-hidden": "true" })); } }
  };

  view.mount = function (root) {
    wire(root);
    build();
    trackTopbar();
    QM.on("user", function () {
      s.linked = null;  /* a memory linked for the user shown before */
      if (!root.hidden) { reload(); } else { s.loadedFor = null; }
      clearAsk();
    });
    QM.on("users", renderOthers);
    QM.on("lang", function () { build(); renderList(); });
    QM.on("serving", function () { if (s.error && !root.hidden) { reload(); } });
    var changed = function () {
      /* Rows read before a change may name a memory it forgot (in a link's statement, a
         subject's name or tie); a drawer's read started before it is dropped (memoryGen). */
      QM.state.memoryCache = {};
      QM.state.memoryGen = (QM.state.memoryGen || 0) + 1;
      if (!root.hidden) { reload(); } else { s.loadedFor = null; }
      clearAsk();  /* its hits may quote what was just forgotten or changed */
    };
    QM.on("memories-changed", changed);
    /* An Add, a forget or a user's deletion in another tab of this browser (api.js writes the
       time of each to CHANGED_STORE): the same, so an older tab never reopens a forgotten
       memory's row from its cache. */
    window.addEventListener("storage", function (event) {
      if (event.key === CHANGED_STORE) { changed(); }
    });
    QM.on("overlays-closed", restoreRowFocus);
    /* Shown again from the back/forward cache (app.js): read the list again where it stands. A
       restore still pending when the page was left keeps its targets, not the half-loaded list. */
    QM.on("page-restored", function () {
      buildSwitch();  /* the link that was followed is lit */
      try { window.sessionStorage.removeItem(KEPT); } catch (e) { /* storage may be unavailable */ }
      QM.state.memoryCache = {};  /* rows read before the page was left */
      QM.state.memoryGen = (QM.state.memoryGen || 0) + 1;
      clearAsk();
      if (root.hidden) { s.loadedFor = null; return; }
      if (pendingScroll === null) { pendingScroll = window.scrollY || null; }
      pendingRows = Math.max(pendingRows, s.items.length);
      reload();
    });
    /* A link to a memory while this section is open already: the router does not show it again. */
    window.addEventListener("hashchange", function () { if (!root.hidden && takeLink()) { openLinked(); } });
  };
  view.show = function () {
    takeLink();
    openLinked();
  };

  /* A memory named by the page's link, #memories?memory=<id> ("Open in the table" on the memory
     universe page): its detail opens once every page of the list is loaded, or a memory that is
     gone (forgotten meanwhile) says it was not found. The link leaves the address at once, so
     going back or reloading does not open it again. */
  function linkedMemory() {
    var match = /^#memories[?&/](?:[^#]*&)?memory=([^&#]*)/.exec(location.hash || "");
    if (!match) { return null; }
    var id = null;
    try { id = decodeURIComponent(match[1]); } catch (e) { return null; }
    return /^[0-9A-Za-z._:-]{1,128}$/.test(id) ? id : null;
  }

  function takeLink() {
    var id = linkedMemory();
    if (!id) { return false; }
    try { history.replaceState(null, "", location.pathname + location.search + "#memories"); } catch (e) { /* kept */ }
    s.linked = id;
    pendingScroll = null; pendingRows = 0; // the linked memory's detail opens instead
    if (s.filter !== "all") { s.filter = "all"; if (dom.seg) { updateSeg(); } }
    return true;
  }

  function openLinked() {
    if (s.loadedFor !== QM.state.user + "|" + s.filter) { reload(); } else { settleLink(); }
  }

  function settleLink() {
    var id = s.linked;
    if (!id || s.loading || !QM.state.user || (s.error && !s.items.length)) { return; }
    var found = s.items.filter(function (m) { return m && m.memory_id === id; })[0];
    if (found) {
      s.linked = null;
      QM.openMemory(id, found);
    } else if (s.cursor) {
      loadAll();
    } else {
      s.linked = null;
      QM.toast("info", t("code.memory_not_found"));
    }
  }

  /* The table header sticks below the sticky top bar, whose height changes with its wrapping. */
  function trackTopbar() {
    var bar = document.querySelector(".topbar");
    if (!bar || typeof window.ResizeObserver !== "function") { return; }
    new window.ResizeObserver(function () {
      document.documentElement.style.setProperty("--qm-topbar-h", bar.offsetHeight + "px");
    }).observe(bar);
  }

  /* The line shown when other users hold memories the apps did not write (the default user
     is the apps' one; QM.state.otherCounts, app.js), else "". */
  function othersLine() {
    var def = QM.state.defaultUser;
    var counts = QM.state.otherCounts || {};
    var n = Object.keys(counts).filter(function (id) { return id !== def && counts[id] > 0; }).length;
    return def && n ? tn("memories.others_hint", n) : "";
  }
  QM.othersLine = othersLine;
  function renderOthers() {
    if (!dom.others) { return; }
    var text = othersLine();
    dom.others.textContent = text;
    dom.others.hidden = !text;
  }

  /* The four ways to look at memories: this list (whose Table/Cards switch is below), and the
     memory universe page's three views, from wide to close. They open in this tab, which keeps
     the page key. The switch sits in the top bar, the same box, labels and icons as the one on
     the memory universe page, so it stays in place across the trip (app.css). */
  var VIEW_LINKS = [
    ["list", "#memories"],
    ["web", "universe/#view=web"],
    ["universe", "universe/#view=universe"],
    ["transit", "universe/#view=transit"],
  ];
  function buildSwitch() {
    var nav = document.getElementById("mem-views");
    if (!nav) { return; }
    QM.clear(nav);
    VIEW_LINKS.forEach(function (link) {
      var name = link[0];
      nav.appendChild(el("a", { href: link[1], "aria-current": name === "list" ? "page" : null },
        icon(name), el("span.mv-long", { text: t("view." + name) }), el("span.mv-short", { text: t("view.short." + name) })));
    });
    warmViews(nav);
  }

  /* The memory universe page's files are fetched into the browser's cache before the trip there
     (universe/preload.js): the Memory web's once this page is idle, another view's when the pointer
     or the focus reaches its link. Files only, never a memory. */
  var WARM_AFTER_MS = 1500;
  var warmTimer = null;
  function warmViews(nav) {
    if (!window.QMUniverse || warmTimer) { return; }
    warmTimer = setTimeout(function () { window.QMUniverse.warm("web"); }, WARM_AFTER_MS);
    ["pointerover", "focusin"].forEach(function (type) {
      nav.addEventListener(type, function (e) {
        var a = e.target.closest ? e.target.closest("a") : null;
        var view = a && /#view=([a-z]+)/.exec(a.getAttribute("href"));
        if (view) { window.QMUniverse.warm(view[1]); }
      });
    });
  }

  /* The view just chosen is lit at once, before its page comes. */
  function light(chosen) {
    if (!chosen.closest("#mem-views")) { return; }
    chosen.parentNode.querySelectorAll("a").forEach(function (a) {
      if (a === chosen) { a.setAttribute("aria-current", "page"); } else { a.removeAttribute("aria-current"); }
    });
  }

  function build() {
    var root = QM.clear(dom.root);
    buildSwitch();
    /* The page's name and line: the top bar's heading stays for screen readers, and on wide
       screens these lines show it above the content (the bar holds the switch there). The
       system data switch stands at the row's right end (views-system.js). */
    root.appendChild(el("div.mem-head",
      el("div.mem-head-text",
        el("p.mem-head-title", { "aria-hidden": "true", text: t("nav.memories") }),
        el("p.page-sub", { text: t("sub.memories") }))));
    /* Ask memory */
    dom.askInput = el("input.input", { type: "search", maxlength: "2000", autocomplete: "off",
      placeholder: t("ask.placeholder"), "aria-label": t("ask.label") });
    dom.askBtn = el("button.btn.btn-primary", { type: "submit" }, el("span", { text: t("ask.button") }));
    dom.askResults = el("div.ask-results", { "aria-live": "polite" });
    root.appendChild(el("section.ask", { "aria-label": t("ask.label") },
      el("form.ask-form", { on: { submit: function (e) { e.preventDefault(); ask(); } } },
        el("div.input-icon", icon("ask"), dom.askInput), dom.askBtn),
      dom.askResults));

    /* Other users the store holds: one line on keeping or removing them. */
    dom.others = el("p.mem-others.small.muted", { role: "note" });
    root.appendChild(dom.others);
    renderOthers();

    /* Toolbar */
    dom.seg = el("div.seg", { role: "group", "aria-label": t("memories.filter") });
    ["all", "current", "past", "possibly_outdated"].forEach(function (f) {
      var btn = el("button", { type: "button", "aria-pressed": String(s.filter === f),
        on: { click: function () { if (s.filter !== f) { s.filter = f; updateSeg(); reload(); } } } },
        el("span", { text: t("filter." + f) }), el("span.count", { "data-count": f }));
      dom.seg.appendChild(btn);
    });
    dom.text = el("input.input", { type: "search", placeholder: t("memories.text_filter"),
      "aria-label": t("memories.text_filter"), value: s.query,
      on: { input: function () {
        /* Redrawing a long table on every key would lag; wait for a short pause in typing. */
        s.query = dom.text.value;
        clearTimeout(filterTimer);
        filterTimer = setTimeout(renderList, 120);
      } } });
    root.appendChild(el("div.toolbar", dom.seg,
      el("div.input-icon", icon("search"), dom.text),
      el("div.toolbar-actions",
        QM.pageActions ? QM.pageActions("memories") : null,
        el("button.btn.btn-primary", { type: "button", on: { click: function () { QM.openAdd(""); } } },
          icon("plus"), el("span", { text: t("memories.add") })),
        el("button.btn.btn-secondary", { type: "button", on: { click: function () { QM.openForget(null); } } },
          icon("eraser"), el("span", { text: t("memories.forget") })),
        el("button.icon-btn.export-btn", { type: "button", title: t("memories.export") + " · " + t("memories.export_hint"),
          "aria-label": t("memories.export"), on: { click: exportJson } }, icon("download")))));

    dom.pending = el("span.mem-notice", { role: "status" });
    dom.notices = el("div.mem-notices", dom.pending);
    root.appendChild(dom.notices);
    /* The count line, the sort control (for cards and narrow screens) and the layout switch */
    dom.count = el("div.mt-count", { role: "status" });
    dom.countActions = el("div.mt-count-actions");
    dom.sortKey = el("select.select.mt-sort-key", { "aria-label": t("memories.sort_by"),
      on: { change: function () { setSort(dom.sortKey.value, SORT_FIRST_DIR[dom.sortKey.value]); renderList(); } } });
    SORT_KEYS.forEach(function (key) { dom.sortKey.appendChild(el("option", { value: key, text: t("col." + key) })); });
    dom.sortDir = el("button.icon-btn.mt-sort-dir", { type: "button",
      on: { click: function () { setSort(s.sort.key, s.sort.dir === "asc" ? "desc" : "asc"); renderList(); } } });
    dom.layout = el("div.seg.seg-sm.mt-layout", { role: "group", "aria-label": t("memories.layout") });
    ["table", "cards"].forEach(function (name) {
      dom.layout.appendChild(el("button", { type: "button", "data-layout": name, title: t("memories.layout_" + name), "aria-label": t("memories.layout_" + name),
        on: { click: function () { setLayout(name); } } }, icon(name, "icon-sm"), el("span", { text: t("memories.layout_" + name) })));
    });
    dom.cols = buildColumnsMenu();
    dom.bar = el("div.mt-bar", el("div.mt-summary", dom.count, dom.countActions),
      el("div.mt-tools", el("div.mt-sort", el("span.mt-sort-label", { "aria-hidden": "true", text: t("memories.sort_by") }), dom.sortKey, dom.sortDir),
        dom.cols, dom.layout));
    root.appendChild(dom.bar);

    dom.list = el("div.mem-body", { "aria-busy": "false" });
    dom.more = el("div.load-more");
    root.appendChild(dom.list);
    root.appendChild(dom.more);
    /* The system data switch in the heading row, and its store list when on (views-system.js). */
    if (QM.systemData) { QM.systemData.attach(root); }
    updateSeg();
    updateTools();
  }

  /* The Columns menu: one checkbox per column that can be hidden, in the table's order, those shown
     by default first and a rule before the rest; then a button back to the default set. The cards
     and the stacked rows of a narrow screen show the same field columns as short lines. */
  function buildColumnsMenu() {
    s.menuOpen = false;
    dom.colsBtn = el("button.btn.btn-secondary.btn-sm.mt-cols-btn", { type: "button", "aria-expanded": "false",
      "aria-controls": "mt-cols-menu", title: t("memories.columns_title"),
      on: { click: function () { setMenu(!s.menuOpen); } } },
      icon("list", "icon-sm"), el("span", { text: t("memories.columns") }));
    var boxes = el("div.mt-cols-list");
    COLUMNS.forEach(function (col) {
      if (FIXED_COLUMNS.indexOf(col.key) >= 0) { return; }
      var box = el("input", { type: "checkbox", "data-col": col.key,
        on: { change: function () { setHidden(col.key, !box.checked); renderList(); } } });
      box.checked = !s.hidden[col.key];
      boxes.appendChild(el("label.mt-col-opt" + (DEFAULT_HIDDEN.indexOf(col.key) >= 0 ? ".is-extra" : ""), box,
        el("span", { text: t("col." + col.key) })));
    });
    dom.colsMenu = el("div.mt-cols-menu", { id: "mt-cols-menu", role: "group", "aria-label": t("memories.columns_title"), hidden: true },
      el("p.mt-cols-title", { text: t("memories.columns_title") }), boxes,
      el("button.link-btn.small.mt-cols-reset", { type: "button", on: { click: function () {
        QM.pref(HIDDEN_PREF, null);
        s.hidden = readHidden();
        Array.prototype.forEach.call(boxes.querySelectorAll("input[data-col]"), function (b) {
          b.checked = !s.hidden[b.getAttribute("data-col")];
        });
        renderList();
      } } }, el("span", { text: t("memories.columns_reset") })));
    return el("div.mt-cols", dom.colsBtn, dom.colsMenu);
  }

  function setMenu(open) {
    s.menuOpen = !!open;
    if (!dom.colsMenu) { return; }
    dom.colsMenu.hidden = !s.menuOpen;
    dom.colsBtn.setAttribute("aria-expanded", String(s.menuOpen));
    if (s.menuOpen) {
      var first = dom.colsMenu.querySelector("input");
      if (first) { first.focus(); }
    }
  }

  function updateSeg() {
    Array.prototype.forEach.call(dom.seg.children, function (btn, i) {
      var f = ["all", "current", "past", "possibly_outdated"][i];
      btn.setAttribute("aria-pressed", String(s.filter === f));
    });
    var c = s.counts || {};
    var total = (c.current || 0) + (c.past || 0) + (c.possibly_outdated || 0);
    Array.prototype.forEach.call(dom.seg.querySelectorAll(".count"), function (node) {
      var f = node.getAttribute("data-count");
      node.textContent = s.counts ? QM.number(f === "all" ? total : c[f] || 0) : "";
    });
  }

  function setSort(key, dir) {
    s.sort = { key: SORT_KEYS.indexOf(key) >= 0 ? key : "changed", dir: dir === "asc" ? "asc" : "desc" };
    updateTools();
  }

  function setLayout(name) {
    if (s.layout === name) { return; }
    s.layout = name;
    s.refocus = null;
    QM.pref("memories.layout", name === "cards" ? "cards" : null);
    updateTools();
    renderList();
  }

  function updateTools() {
    if (!dom.bar) { return; }
    dom.bar.classList.toggle("is-cards", s.layout === "cards");
    dom.sortKey.value = s.sort.key;
    var asc = s.sort.dir === "asc";
    /* The icon shows the order in use; the name says what pressing the button does. */
    QM.clear(dom.sortDir).appendChild(icon(asc ? "sort-up" : "sort-down"));
    dom.sortDir.setAttribute("aria-label", t(asc ? "memories.sort_to_desc" : "memories.sort_to_asc"));
    dom.sortDir.setAttribute("title", t(asc ? "memories.sort_to_desc" : "memories.sort_to_asc"));
    Array.prototype.forEach.call(dom.layout.children, function (btn) {
      btn.setAttribute("aria-pressed", String(btn.getAttribute("data-layout") === s.layout));
    });
  }

  function reload() {
    if (QM.state.user) { loadHues(QM.state.user); }
    if (!s.loadedFor || s.loadedFor.split("|")[0] !== QM.state.user) { s.pending = false; }
    s.items = []; s.cursor = null; s.error = null; s.loadingAll = false; s.counts = s.counts && s.loadedFor &&
      s.loadedFor.split("|")[0] === QM.state.user ? s.counts : null;
    s.loadedFor = QM.state.user + "|" + s.filter;
    load(false);
  }

  function accept(data, more) {
    var memories = Array.isArray(data.memories) ? data.memories : [];
    s.items = more ? s.items.concat(memories) : memories;
    s.cursor = typeof data.next_cursor === "string" ? data.next_cursor : null;
    s.pending = window.QMUniverse.pendingForget(data);
    s.counts = data.counts || s.counts;
    QM.state.memoryCache = QM.state.memoryCache || {};
    memories.forEach(function (m) { if (m && m.memory_id) { QM.state.memoryCache[m.memory_id] = m; } });
  }

  function load(more) {
    var user = QM.state.user;
    if (!user) { renderList(); return; }
    var gen = ++s.gen;
    s.loading = true;
    renderList();
    var limit = more ? PAGE : Math.min(Math.max(pendingRows, PAGE), PAGE_MAX);
    QM.api.memories({ user_id: user, status: s.filter, limit: limit, cursor: more ? s.cursor : null }).then(function (data) {
      if (gen !== s.gen) { return; }
      accept(data, more);
      if (!more && s.items.length < pendingRows && s.cursor) { refill(user, gen); return; }
      loaded(more);
    }, function (error) {
      if (gen !== s.gen) { return; }
      s.loading = false;
      if (!more) { pendingScroll = null; pendingRows = 0; }
      if (more) { QM.errorToast(error, "memories.load_failed"); } else { s.error = error; }
      renderList();
    });
  }

  function loaded(more) {
    s.loading = false; s.error = null;
    updateSeg();
    renderList();
    if (!more) {
      pendingRows = 0;
      if (pendingScroll !== null) { var y = pendingScroll; pendingScroll = null; window.scrollTo(0, y); }
      restoreDrawer();
    }
    settleLink();
  }

  /* The rows the viewer had loaded before leaving (takeKept, a page restored): the pages after
     the first, before the kept scroll position applies, so it lands where it was. */
  function refill(user, gen) {
    renderCount();
    QM.api.memories({ user_id: user, status: s.filter, limit: Math.min(pendingRows - s.items.length, PAGE_MAX), cursor: s.cursor }).then(function (data) {
      if (gen !== s.gen) { return; }
      accept(data, true);
      if (s.items.length < pendingRows && s.cursor) { refill(user, gen); return; }
      loaded(false);
    }, function (error) {
      if (gen !== s.gen) { return; }
      QM.errorToast(error, "memories.load_failed");
      loaded(false);
    });
  }

  /* Every remaining page, at the largest page size the service answers. */
  function loadAll() {
    var user = QM.state.user;
    if (!user || !s.cursor || s.loading) { return; }
    var gen = ++s.gen;
    s.loading = true; s.loadingAll = true;
    renderList();
    function next() {
      QM.api.memories({ user_id: user, status: s.filter, limit: PAGE_MAX, cursor: s.cursor }).then(function (data) {
        if (gen !== s.gen) { return; }
        accept(data, true);
        if (s.cursor) { renderCount(); next(); return; }
        s.loading = false; s.loadingAll = false;
        updateSeg();
        renderList();
        settleLink();
      }, function (error) {
        if (gen !== s.gen) { return; }
        s.loading = false; s.loadingAll = false;
        s.linked = null;
        QM.errorToast(error, "memories.load_failed");
        renderList();
      });
    }
    next();
  }

  /* "41 memories · 35 current · 4 past", then what the text filter kept and what is loaded. */
  function renderCount(shown) {
    var line = QM.clear(dom.count), actions = QM.clear(dom.countActions);
    if (!QM.state.user || (s.error && !s.items.length) || (!s.counts && !s.items.length)) { return; }
    var c = s.counts || {};
    var total = s.counts ? (s.filter === "all" ? (c.current || 0) + (c.past || 0) + (c.possibly_outdated || 0) : c[s.filter] || 0)
      : s.items.length;
    total = Math.max(total, s.items.length);
    line.appendChild(el("strong", { text: tn("memories.n", total) }));
    var parts = [];
    if (s.filter === "all" && s.counts) {
      if (c.current) { parts.push(t("memories.n_current", { n: QM.number(c.current) })); }
      if (c.possibly_outdated) { parts.push(t("memories.n_outdated", { n: QM.number(c.possibly_outdated) })); }
      if (c.past) { parts.push(t("memories.n_past", { n: QM.number(c.past) })); }
    }
    if (s.query.trim() && shown !== undefined) { parts.push(tn("memories.n_match", shown)); }
    parts.forEach(function (p) { line.appendChild(el("span.mt-sep", { "aria-hidden": "true", text: "·" })); line.appendChild(el("span", { text: p })); });
    if (s.cursor && s.items.length) {
      line.appendChild(el("span.mt-sep", { "aria-hidden": "true", text: "·" }));
      line.appendChild(el("span.mt-partial", { text: t("memories.n_loaded", { n: QM.number(s.items.length) }) }));
      actions.appendChild(el("span.mt-note", { text: t("memories.partial_note") }));
      actions.appendChild(el("button.link-btn.small", { type: "button", disabled: s.loading, on: { click: loadAll } },
        s.loadingAll ? el("span.spinner") : null, el("span", { text: t("memories.load_all") })));
    }
  }

  function renderList() {
    if (!dom.list) { return; }
    var list = QM.clear(dom.list);
    var more = QM.clear(dom.more);
    list.setAttribute("aria-busy", String(s.loading));
    dom.bar.hidden = !QM.state.user || !!(s.error && !s.items.length);
    var notice = !dom.bar.hidden && s.pending ? t("notice.pending") : "";
    dom.root.classList.toggle("has-notice", !!notice);
    if (dom.pending.textContent !== notice) { dom.pending.textContent = notice; }
    if (!QM.state.user) {
      renderCount();
      list.appendChild(QM.emptyState("user", t("memories.no_user"), t("memories.no_user_line")));
      return;
    }
    if (s.error && !s.items.length) {
      renderCount();
      if (s.error.status === 503) {
        list.appendChild(QM.emptyState("refresh", t("state.starting"), t("memories.starting_line"),
          el("button.btn.btn-secondary", { type: "button", on: { click: reload } }, icon("refresh"), el("span", { text: t("common.retry") }))));
      } else {
        list.appendChild(QM.emptyState("alert", t("memories.load_failed"), QM.describeError(s.error),
          el("button.btn.btn-secondary", { type: "button", on: { click: reload } }, icon("refresh"), el("span", { text: t("common.retry") }))));
      }
      return;
    }
    if (s.loading && !s.items.length) {
      renderCount();
      if (s.layout === "table") { list.appendChild(tableShell(skeletonRows(8))); }
      else { for (var i = 0; i < 4; i++) { list.appendChild(el("div.skeleton.sk-card", { "aria-hidden": "true" })); } }
      return;
    }
    if (!s.items.length) {
      renderCount();
      if (s.filter === "all") {
        list.appendChild(QM.emptyState("quote", t("memories.empty"), t("memories.empty_line", { user: QM.state.user }),
          el("button.btn.btn-primary", { type: "button", on: { click: function () { QM.openAdd(""); } } },
            icon("plus"), el("span", { text: t("memories.add") }))));
      } else {
        list.appendChild(QM.emptyState("quote", t("memories.empty_filter"), t("memories.empty_filter_line")));
      }
      return;
    }
    var shown = sortMemories(s.items.filter(function (m) { return matches(m, s.query); }), s.sort.key, s.sort.dir);
    renderCount(shown.length);
    if (!shown.length) {
      list.appendChild(QM.emptyState("search", t("memories.no_match"), t("memories.no_match_line")));
    } else if (s.layout === "table") {
      list.appendChild(tableShell(memoryRows(shown)));
      restoreRowFocus();
    } else {
      var cards = el("div.memory-list");
      shown.forEach(function (m) { cards.appendChild(memoryCard(m)); });
      list.appendChild(cards);
    }
    if (s.cursor) {
      more.appendChild(el("button.btn.btn-secondary", { type: "button", disabled: s.loading,
        on: { click: function () { load(true); } } },
        s.loading && !s.loadingAll ? el("span.spinner") : null, el("span", { text: t("memories.load_more") })));
      more.appendChild(el("button.btn.btn-ghost", { type: "button", disabled: s.loading, on: { click: loadAll } },
        s.loadingAll ? el("span.spinner") : null, el("span", { text: t("memories.load_all") })));
    }
  }

  /* The table ------------------------------------------------------------------ */
  function tableShell(tbody) {
    var colgroup = el("colgroup");
    var head = el("tr");
    var columns = visibleColumns();
    columns.forEach(function (col) {
      colgroup.appendChild(el("col.c-" + col.key));
      var th = el("th.c-" + col.key, { scope: "col", role: "columnheader" });
      if (col.sort) {
        var active = s.sort.key === col.sort;
        th.setAttribute("aria-sort", active ? (s.sort.dir === "asc" ? "ascending" : "descending") : "none");
        th.appendChild(el("button.th-sort" + (active ? ".is-active" : ""), { type: "button", "data-sort": col.sort,
          title: t("memories.sort_by_col", { column: t("col." + col.key) }),
          on: { click: function () {
            setSort(col.sort, active ? (s.sort.dir === "asc" ? "desc" : "asc") : SORT_FIRST_DIR[col.sort]);
            renderList();
            var again = dom.list.querySelector("button.th-sort[data-sort='" + col.sort + "']");
            if (again) { again.focus(); }
          } } },
          el("span.th-label", { text: t("col." + col.key) }),
          icon(active ? (s.sort.dir === "asc" ? "sort-up" : "sort-down") : "sort", "th-arrow")));
      } else {
        th.appendChild(el("span.th-label", { text: t("col." + col.key) }));
      }
      head.appendChild(th);
    });
    /* The explicit roles keep the table a table for screen readers where narrow screens stack
       its rows with display: block. The by-<key> class keeps the sorted column on screen. */
    head.setAttribute("role", "row");
    tbody.setAttribute("role", "rowgroup");
    /* With field columns the table is wider than the page: its box scrolls sideways, and down
       within the window's height, so the header still sticks (to the box). */
    var widths = shownFields().length ? columns.reduce(function (sum, col) { return sum + COLUMN_WIDTH[col.key]; }, 0) : 0;
    var table = el("table.mtable.by-" + s.sort.key + (widths ? ".has-fields" : ""), { role: "table" },
      el("caption.sr-only", { text: t("memories.caption", { user: QM.state.user || "" }) }),
      colgroup, el("thead", { role: "rowgroup" }, head), tbody);
    if (widths) { table.style.setProperty("--mt-min", widths + "px"); }
    return el("div.mt-wrap" + (widths ? ".is-scroll" : ""), widths ? { tabindex: "0", role: "region",
      "aria-label": t("memories.caption", { user: QM.state.user || "" }) } : {}, table);
  }

  function skeletonRows(n) {
    var tbody = el("tbody.mt-skeleton", { "aria-hidden": "true" });
    for (var i = 0; i < n; i++) {
      var tr = el("tr");
      visibleColumns().forEach(function (col, j) {
        var w = col.key === "memory" || col.key === "quote" ? ".sk-w" + ((i + j) % 3 + 1) : col.key === "status" ? ".sk-chip" : ".sk-w2";
        tr.appendChild(el("td.c-" + col.key, el("span.skeleton.sk-line" + w)));
      });
      tr.appendChild(el("td.c-meta", el("span.skeleton.sk-line.sk-w3")));
      tbody.appendChild(tr);
    }
    return tbody;
  }

  function dateCell(ms) {
    var node = el("time.tdate");
    if (finite(ms) === null) { return node; }
    var d = new Date(ms);
    node.setAttribute("datetime", d.toISOString());
    node.setAttribute("title", QM.absTime(ms));
    node.textContent = QM.shortDate(ms);
    return node;
  }

  /* When a memory last changed: the day it was remembered until something changes it, drawn
     quieter then, so the column the table opens sorted by is never blank. */
  function changedCell(created, updated) {
    var same = updated === null || updated === created;
    var node = dateCell(same ? created : updated);
    if (same && created !== null) {
      node.classList.add("is-same");
      node.setAttribute("title", QM.absTime(created) + " · " + t("memories.unchanged"));
    }
    return node;
  }

  /* What links a row to another memory: it replaced one, or a newer one replaced it. */
  function linkText(m) {
    if (linksOf(m).length) { return linksText(m); }
    var keys = [];
    if (Array.isArray(m.supersedes) && m.supersedes.length) { keys.push("memories.replaces"); }
    if (m.superseded_by) { keys.push("memories.replaced"); }
    return keys.map(function (k) { return t(k); }).join(" · ");
  }

  /* One field column's value for a memory: a table cell (compact false) or a short line of the
     cards and the stacked rows (compact true); null when the memory has nothing there. */
  function fieldValue(key, m, compact) {
    var text;
    switch (key) {
      case "subjects": {
        var subs = shownSubjects(m);
        /* A short line leaves out a memory about the user alone: nearly every memory is. */
        if (compact && !subs.some(function (x) { return x.entity_id !== "user"; })) { return null; }
        if (!subs.length) { return null; }
        /* A cell shows two whole chips (wrapping if they must) and how many more, named on hover;
           a short line has room for every one. */
        var rest = compact ? [] : subs.slice(2);
        return el("span.cell-subjects", subs.slice(0, compact ? subs.length : 2).map(function (x) { return subjectChip(x); }),
          rest.length ? el("span.cell-more.subj-more", { text: "+" + rest.length,
            title: rest.map(subjectName).join(", ") }) : null);
      }
      case "time": {
        /* The whole range, short (the words it was said in may be cut); every word on hover. */
        text = timeText(m, true);
        if (!text || compact) { return text ? el("span.cell-text", { text: text }) : null; }
        var range = timeRange(m.time, true), said = timeWords(m.time);
        return el("span.cell-time", { title: timeText(m) }, range ? el("span.time-range", { text: range }) : null,
          said ? el("span.time-words", { text: (range ? " · " : "") + "“" + said + "”" }) : null);
      }
      case "trust": {
        text = trustText(m);
        var tier = m.trust ? labelOf("trust.", m.trust) : "";
        return text ? el("span.cell-text", { text: text, title: tier ? t("fields.trust_title", { trust: tier }) : text }) : null;
      }
      case "links": text = linksText(m); return text ? el("span.cell-text.cell-links", { text: text, title: text }) : null;
      case "sensitivity":
        if (!isSensitive(m)) { return null; }
        text = sensitivityText(m);
        return el("span.cell-lock", { title: text }, icon("lock", "icon-sm"), el("span", { text: text }));
      case "importance": {
        var v = finite(m.importance);
        if (v === null) { return null; }
        var fill = el("span.imp-fill");
        fill.style.setProperty("--w", Math.max(2, Math.round(v * 100)) + "%");
        return el("span.cell-importance", { title: t("fields.importance_title", { n: Math.round(v * 100) }) },
          el("span.imp-meter", { "aria-hidden": "true" }, fill), el("span.imp-num", { text: String(Math.round(v * 100)) }));
      }
      case "keywords": {
        var words = keywordsOf(m);
        return words.length ? el("span.cell-text.cell-keywords", { text: words.join(compact ? ", " : " · "), title: words.join(", ") }) : null;
      }
      case "values": text = valuesText(m); return text ? el("span.cell-text", { text: text, title: text }) : null;
      case "versions": {
        var n = finite(m.versions);
        return n === null ? null : el("span.cell-num", { text: compact ? tn("fields.n_versions", n) : QM.number(n) });
      }
      case "groups": {
        var groups = groupsOf(m);
        if (!groups.length) { return null; }
        var together = groups.filter(function (g) { return g.length > 1; }).length;
        return el("span.cell-text", { text: tn("fields.n_groups", groups.length),
          title: together ? tn("fields.n_together", together) : null });
      }
      default: return null;
    }
  }

  /* The field columns shown (or those of them in keys), as short labelled lines: the cards, and the
     stacked rows of a narrow screen (where the table's columns do not fit). Both show who a
     memory is about right under its statement, as the table does, and the other fields later. */
  function fieldLines(m, keys) {
    var lines = (keys || shownFields()).map(function (key) {
      var value = fieldValue(key, m, true);
      return value ? el("div.fl-row", el("span.fl-label", { text: t("col." + key) }), el("span.fl-value", value)) : null;
    }).filter(Boolean);
    return lines.length ? el("div.field-lines", lines) : null;
  }
  function aboutLine(m) { return s.hidden.subjects ? null : fieldLines(m, ["subjects"]); }
  function otherLines(m) { return fieldLines(m, shownFields().filter(function (key) { return key !== "subjects"; })); }

  /* Each row's statement is a button, so keyboard and screen-reader users meet a control that
     says it opens the memory; a click anywhere else on the row does the same for the mouse. */
  function memoryRows(rows) {
    var tbody = el("tbody", { on: { keydown: rowKeys } });
    var focusId = s.selected && rows.some(function (m) { return m && m.memory_id === s.selected; }) ? s.selected : null;
    var columns = visibleColumns();
    rows.forEach(function (m, i) {
      var quotes = Array.isArray(m.quotes) ? m.quotes : [];
      var q = quotes[0] || null;
      var created = finite(m.created_at_ms), updated = finite(m.updated_at_ms);
      var past = m.status === "past";
      var statement = String(m.statement || "");
      var links = linkText(m);
      var selected = !!(m.memory_id && m.memory_id === s.selected);
      var cells = {
        status: function () { return el("td.c-status", { role: "cell" }, statusDot(m.status)); },
        memory: function () {
          return el("td.c-memory", { role: "cell" }, el("button.cell-open", { type: "button",
            tabindex: (focusId ? m.memory_id === focusId : i === 0) ? "0" : "-1",
            "aria-label": t("memories.open", { statement: statement }) + (links ? " · " + links : "") },
            el("span.cell-memory", links ? el("span.row-link", { title: links, "aria-hidden": "true" }, icon("link", "icon-sm")) : null,
              QM.memoryPhotos ? QM.memoryPhotos.badge(m.memory_id) : null,
              el("span", { text: statement }))));
        },
        source: function () { return el("td.c-source", { role: "cell" }, QM.sourceTag(m.source)); },
        kind: function () { return el("td.c-kind", { role: "cell", text: kindLabel(m.kind) }); },
        quote: function () {
          return el("td.c-quote", { role: "cell" }, q ? el("div.cell-quote",
            el("span.cell-quote-text", { text: String(typeof q.text === "string" ? q.text : "") }),
            quotes.length > 1 ? el("span.cell-more", { title: tn("memories.more_quotes", quotes.length - 1), text: "+" + (quotes.length - 1) }) : null) : null);
        },
        said: function () { return el("td.c-said", { role: "cell" }, dateCell(q ? q.said_at_ms : null)); },
        created: function () { return el("td.c-created", { role: "cell" }, dateCell(created)); },
        changed: function () { return el("td.c-changed", { role: "cell" }, changedCell(created, updated)); },
        id: function () {
          return el("td.c-id", { role: "cell" }, m.memory_id ? el("code.cell-id", { title: String(m.memory_id), text: shortId(m.memory_id) }) : null);
        },
      };
      var tr = el("tr.mrow" + (past ? ".is-past" : "") + (selected ? ".is-selected" : ""), { role: "row",
        "data-id": m.memory_id || null, "aria-current": selected ? "true" : null,
        on: { click: function (e) {
          /* A subject chip is a link to the memory web: it opens that, not the drawer. */
          if (e.target && e.target.closest && e.target.closest("a")) { return; }
          openRow(tr, m);
        } } });
      columns.forEach(function (col) {
        tr.appendChild(cells[col.key] ? cells[col.key]() : el("td.c-" + col.key, { role: "cell" }, fieldValue(col.key, m, false)));
      });
      tr.appendChild(el("td.c-meta", { role: "cell" }, aboutLine(m), metaLine(m), otherLines(m)));
      tbody.appendChild(tr);
    });
    return tbody;
  }

  /* The stacked row's second line on narrow screens: status · type · the date the rows are
     sorted by (when it changed unless another date is the sort) · the tool that saved it. */
  function metaLine(m) {
    var q = firstQuote(m);
    var created = finite(m.created_at_ms), updated = finite(m.updated_at_ms);
    var when = s.sort.key === "said" ? dateCell(q ? q.said_at_ms : null)
      : s.sort.key === "created" ? dateCell(created) : changedCell(created, updated);
    var line = el("span.meta-line");
    [statusChip(m.status), m.kind ? el("span", { text: kindLabel(m.kind) }) : null, when.textContent ? when : null,
      QM.sourceName(m.source) || s.sort.key === "source" ? QM.sourceTag(m.source) : null].forEach(function (part) {
      if (!part) { return; }
      line.appendChild(el("span.meta-part", part));
    });
    return line;
  }

  function rowButtons() {
    return dom.list ? Array.prototype.slice.call(dom.list.querySelectorAll("tr.mrow .cell-open")) : [];
  }

  function openRow(tr, m) {
    if (!m.memory_id) { return; }
    s.selected = m.memory_id;
    var at = 0;
    Array.prototype.forEach.call(dom.list.querySelectorAll("tr.mrow"), function (row, i) {
      var on = row === tr;
      if (on) { at = i; }
      row.classList.toggle("is-selected", on);
      row.querySelector(".cell-open").setAttribute("tabindex", on ? "0" : "-1");
      if (on) { row.setAttribute("aria-current", "true"); } else { row.removeAttribute("aria-current"); }
    });
    tr.querySelector(".cell-open").focus();
    var id = m.memory_id;
    QM.openMemory(id, m, { onClose: function () { s.refocus = { id: id, index: at }; } });
  }

  /* Focus goes back to the row a drawer was opened from. The table may have been redrawn while
     the drawer was open (a forget reloads it), so this runs when the last overlay closes and again
     when the table is drawn, until the row is there or the viewer has moved focus elsewhere. */
  function restoreRowFocus() {
    var want = s.refocus;
    if (!want || !dom.list) { return; }
    if (dom.root.hidden) { s.refocus = null; return; }
    if (document.body.classList.contains("has-overlay")) { return; }
    var active = document.activeElement, layer = document.getElementById("overlays");
    var lost = !active || active === document.body || !document.contains(active) || !!(layer && layer.contains(active));
    if (!lost) { s.refocus = null; return; }
    var buttons = rowButtons();
    if (!buttons.length) { return; }
    var target = buttons.filter(function (b) { return b.closest("tr").getAttribute("data-id") === want.id; })[0] ||
      buttons[Math.min(want.index, buttons.length - 1)];
    s.refocus = null;
    buttons.forEach(function (b) { b.setAttribute("tabindex", b === target ? "0" : "-1"); });
    target.focus();
  }

  /* The arrow keys, Home and End move between rows; Enter or Space presses the row's button. */
  function rowKeys(e) {
    var target = e.target;
    if (!target || !target.classList || !target.classList.contains("cell-open")) { return; }
    var buttons = rowButtons();
    var at = buttons.indexOf(target), to = -1;
    if (e.key === "ArrowDown") { to = Math.min(buttons.length - 1, at + 1); }
    else if (e.key === "ArrowUp") { to = Math.max(0, at - 1); }
    else if (e.key === "Home") { to = 0; }
    else if (e.key === "End") { to = buttons.length - 1; }
    if (to < 0) { return; }
    e.preventDefault();
    buttons.forEach(function (b, i) { b.setAttribute("tabindex", i === to ? "0" : "-1"); });
    buttons[to].focus();
  }

  function memoryCard(m) {
    var quotes = Array.isArray(m.quotes) ? m.quotes : [];
    var open = function (e) {
      if (e && e.target && e.target.closest && e.target.closest("a")) { return; }  // a subject chip's link
      QM.openMemory(m.memory_id, m);
    };
    var card = el("article.memory" + (m.status === "past" ? ".is-past" : ""), { role: "button", tabindex: "0",
      "aria-label": t("memories.open", { statement: String(m.statement || "") }),
      on: { click: open, keydown: function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } } } },
      el("div.memory-top", statusChip(m.status), kindChip(m.kind),
        QM.memoryPhotos ? QM.memoryPhotos.badge(m.memory_id) : null,
        QM.sepLine("span.memory-dates", [
          el("span", el("span", { text: t("memories.remembered") + " " }), QM.timeEl(m.created_at_ms, "date")),
          m.updated_at_ms && m.updated_at_ms !== m.created_at_ms
            ? el("span", el("span", { text: t("memories.changed") + " " }), QM.timeEl(m.updated_at_ms, "date")) : null,
          QM.sourceName(m.source) ? QM.sourceTag(m.source) : null])),
      el("div.memory-statement", { text: String(m.statement || "") }),
      aboutLine(m),
      quotes.length ? quoteBlock(quotes[0]) : null,
      otherLines(m),
      (quotes.length > 1 || m.superseded_by) ? el("div.memory-more",
        quotes.length > 1 ? el("span", { text: tn("memories.more_quotes", quotes.length - 1) }) : null,
        m.superseded_by ? el("span.link", { text: t("memories.replaced") }) : null) : null);
    return card;
  }

  function exportJson() {
    if (!s.items.length) { QM.toast("info", t("memories.export_empty")); return; }
    var doc = { exported_at: new Date(QM.now()).toISOString(), user_id: QM.state.user, status: s.filter,
      complete: !s.cursor, memories: s.items };
    QM.download("quotemem-" + safeName(QM.state.user) + "-" + new Date(QM.now()).toISOString().slice(0, 10) + ".json",
      JSON.stringify(doc, null, 2));
    QM.toast("ok", tn("memories.exported", s.items.length), s.cursor ? t("memories.export_partial") : null);
  }

  /* Ask memory ---------------------------------------------------------------- */
  function clearAsk() { if (dom.askResults) { QM.clear(dom.askResults); } }
  function ask() {
    var q = dom.askInput.value.trim();
    if (!q || !QM.state.user) { return; }
    var box = QM.clear(dom.askResults);
    box.appendChild(QM.skeletonLines(3));
    dom.askBtn.disabled = true;
    QM.api.search(QM.state.user, q, 10).then(function (data) {
      dom.askBtn.disabled = false;
      renderHits(q, Array.isArray(data.data) ? data.data : []);
    }, function (error) {
      dom.askBtn.disabled = false;
      QM.clear(box);
      box.appendChild(el("div.note.note-danger", icon("alert"), el("span", { text: QM.describeError(error) })));
    });
  }

  function renderHits(q, hits) {
    var box = QM.clear(dom.askResults);
    box.appendChild(el("div.ask-head", el("span", { text: tn("ask.results", hits.length, { q: q }) }),
      el("span.spacer"), el("button.link-btn", { type: "button", on: { click: function () { clearAsk(); dom.askInput.value = ""; dom.askInput.focus(); } } },
        el("span", { text: t("common.clear") }))));
    if (!hits.length) {
      box.appendChild(el("div.note", icon("info"), el("span", { text: t("ask.none") })));
      return;
    }
    var max = hits.reduce(function (acc, h) { return typeof h.score === "number" && h.score > acc ? h.score : acc; }, 0);
    hits.forEach(function (hit, i) {
      var p = parseHit(hit.content);
      var score = typeof hit.score === "number" ? hit.score : null;
      var fill = el("div.meter-fill");
      if (score !== null && max > 0) { fill.style.setProperty("--w", Math.max(4, Math.round(score / max * 100)) + "%"); }
      var scoreRow = score !== null ? el("div.hit-score", el("div.meter", fill), el("span", { text: t("ask.score", { score: score.toFixed(3) }) })) : null;
      var body;
      if (p.kind === "memory") {
        body = el("div", el("div.hit-top", el("div.hit-statement", { text: p.statement }), statusChip(p.status)),
          p.quotes.length ? quoteBlock(p.quotes[0]) : null, scoreRow);
      } else if (p.kind === "evidence") {
        body = el("div", el("div.hit-top", el("div.hit-statement.muted", { text: t("ask.message") })),
          quoteBlock({ text: p.text, role: p.role, when_text: p.when }),
          QM.openSource && typeof hit.id === "string" ? el("div.hit-open", icon("quote", "icon-sm"), el("span", { text: t("source.open_message") })) : null,
          scoreRow);
      } else {
        body = el("div", el("div.hit-statement", { text: p.text }), scoreRow);
      }
      /* A message hit opens its conversation in the original text (views-source.js). */
      var opens = typeof hit.id === "string" && (p.kind === "memory" || p.kind === "evidence" && QM.openSource);
      var row = el("div.hit" + (opens ? ".clickable" : ""), el("div.hit-rank", { text: "#" + (i + 1) }), body);
      if (opens) {
        if (p.kind === "memory" && QM.memoryPhotos) { body.firstChild.appendChild(QM.memoryPhotos.badge(hit.id)); }
        row.setAttribute("tabindex", "0");
        row.setAttribute("role", "button");
        if (p.kind === "evidence") { row.setAttribute("title", t("source.open_message")); }
        var open = p.kind === "evidence" ? function () { QM.openSource({ evidence_id: hit.id }); }
          : function () { QM.openMemory(hit.id, QM.state.memoryCache && QM.state.memoryCache[hit.id] || { statement: p.statement, status: p.status }); };
        row.addEventListener("click", open);
        row.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
      }
      box.appendChild(row);
    });
  }

  /* The memory drawer ------------------------------------------------------------- */
  var CHANGE_TONE = { retract: "danger", correct: "warn", correct_history: "warn", privacy_erase: "danger", privacy_requote: "warn" };
  var CHANGE_ICON = { create: "plus", update: "refresh", correct: "pencil", retract: "close", add_support: "quote",
    supplement: "plus", correct_history: "history", privacy_requote: "eraser", privacy_erase: "eraser" };

  /* options.onClose runs when the drawer closes. */
  QM.openMemory = function (memoryId, hint, options) {
    var user = QM.state.user;
    var labelId = "drawer-title";
    var closed = false;
    var entry = QM.drawer({ labelId: labelId, onClose: function () {
      closed = true;
      if (options && options.onClose) { options.onClose(); }
    } });
    var memory = hint || {};
    if (QM.assistSelect) { QM.assistSelect({ memory_id: memoryId, label: memory.statement || null, said_ms: QM.assistSaidMs(memory) }); }
    /* The listed memory with its fields: the row it was opened from, else the loaded list. */
    var cachedRow = QM.state.memoryCache && QM.state.memoryCache[memoryId];
    var fields = Array.isArray(memory.subjects) ? memory : cachedRow && Array.isArray(cachedRow.subjects) ? cachedRow : null;
    var chips = el("div.row-wrap", statusChip(memory.status), kindChip(memory.kind));
    var head = el("div.drawer-head", chips,
      el("button.icon-btn", { type: "button", "aria-label": t("common.close"), on: { click: function () { entry.close(); } } }, icon("close")));
    var body = el("div.drawer-body");
    var foot = el("div.drawer-foot",
      QM.drawerActions ? QM.drawerActions(memoryId, memory, entry) : null,
      el("button.btn.btn-secondary", { type: "button", on: { click: function () {
        entry.close(); QM.openAdd(t("add.correction_prefix"), { correction: true, statement: memory.statement });
      } } }, icon("pencil"), el("span", { text: t("drawer.correct") })),
      el("button.btn.btn-danger-quiet", { type: "button", on: { click: function () {
        QM.openForget({ memory_id: memoryId, statement: memory.statement }, function () { entry.close(); });
      } } }, icon("eraser"), el("span", { text: t("drawer.forget") })));
    entry.panel.appendChild(head);
    entry.panel.appendChild(body);
    entry.panel.appendChild(foot);

    var statement = el("h2.drawer-statement", { id: labelId, text: String(memory.statement || "") });
    if (!memory.statement) { statement.appendChild(el("span.skeleton.sk-line.sk-w1")); }
    /* Which tool saved it: from the row the drawer was opened from, else from the History
       answer, which carries the same source. */
    var sourceRow = el("div.drawer-source", el("span.skeleton.sk-line.sk-w3"));
    function showSource(source) {
      var row = QM.sourceRow("div.drawer-source" + (QM.sourceName(source) ? "" : ".is-none"), source);
      sourceRow.replaceWith(row);
      sourceRow = row;
    }
    var knownSource = Object.prototype.hasOwnProperty.call(memory, "source");
    if (knownSource) { showSource(memory.source); }
    /* The drawer's links: the memory universe, then each other section's control
       (QM.memoryDrawerHooks): each hook gets the memory and returns a node or null. */
    var actions = el("div.drawer-actions",
      el("a.link-btn.drawer-universe", { href: "universe/#view=universe&sel=m:" + encodeURIComponent(memoryId) },
        icon("universe", "icon-sm"), el("span", { text: t("memories.show_universe") })));
    QM.memoryDrawerHooks.forEach(function (hook) {
      try {
        var node = hook({ memoryId: memoryId, memory: fields || memory, close: function () { entry.close(); } });
        if (node) { actions.appendChild(node); }
      } catch (e) { /* one hook's failure leaves the drawer whole */ }
    });
    body.appendChild(el("div", statement,
      el("div.drawer-id", el("span", { text: t("drawer.id") }), el("code", { text: memoryId }), QM.copyButton(memoryId, "drawer.copy_id")),
      sourceRow, actions));

    var quotes = el("section.drawer-section", el("h3", icon("quote"), el("span", { text: t("drawer.quotes") })));
    var quoteList = el("div");
    quotes.appendChild(quoteList);
    if (Array.isArray(memory.quotes) && memory.quotes.length) { renderQuotes(quoteList, memory.quotes, listedGroups(memory)); }
    else { quoteList.appendChild(QM.skeletonLines(2)); }
    body.appendChild(quotes);
    if (QM.memoryPhotos) { body.appendChild(QM.memoryPhotos.panel(memoryId)); }

    /* Opened without its listed row (from Original text, Ask or Overview), the drawer reads the
       fields from the listing narrowed to this one memory, with the same rules as the list. */
    var fieldSlot = el("div.drawer-fields");
    body.appendChild(fieldSlot);
    if (fields) { fieldSections(fields).forEach(function (section) { fieldSlot.appendChild(section); }); }

    var links = el("section.drawer-section", { hidden: true }, el("h3", icon("link"), el("span", { text: t("drawer.links") })));
    var linkList = el("div.links");
    links.appendChild(linkList);
    body.appendChild(links);
    var linked = {};
    function addLink(kindKey, id, statementText, relation) {
      if (linked[kindKey + ":" + id]) { return; }
      linked[kindKey + ":" + id] = true;
      var cached = QM.state.memoryCache && QM.state.memoryCache[id];
      var shown = typeof statementText === "string" && statementText ? statementText : cached ? String(cached.statement || id) : id;
      linkList.appendChild(el("button.mem-link", { type: "button", on: { click: function () {
        entry.close(); QM.openMemory(id, cached || null);
      } } }, relation ? QM.chip(labelOf("relation.", relation), "hl") : null,
        el("span.mem-link-text", el("span.mem-link-kind", { text: t(kindKey) }), el("span", { text: shown })),
        icon("chevron", "icon-sm")));
      links.hidden = false;
    }
    if (fields && linksOf(fields).length) {
      linksOf(fields).forEach(function (l) { addLink("link." + l.kind, l.memory_id, l.statement, l.relation); });
    } else {
      if (memory.superseded_by) { addLink("link.superseded_by", memory.superseded_by); }
      (memory.supersedes || []).forEach(function (id) { addLink("link.supersedes", id); });
    }
    if (!fields && user) {
      /* An answer read before a change ("memories-changed", which may forget what it names) or
         for a drawer already closed is dropped. */
      var gen = QM.state.memoryGen || 0;
      QM.api.memories({ user_id: user, status: "all", memory_ids: [memoryId], limit: 1 }).then(function (data) {
        if (closed || gen !== (QM.state.memoryGen || 0) || user !== QM.state.user) { return; }
        var row = data && Array.isArray(data.memories) ? data.memories.filter(function (m) { return m && m.memory_id === memoryId; })[0] : null;
        if (!row || !Array.isArray(row.subjects)) { return; }
        QM.state.memoryCache = QM.state.memoryCache || {};
        QM.state.memoryCache[memoryId] = row;
        /* The header and the actions follow the listed row: a hint (Original text, Ask) names
           no kind and may hold fewer quotes. */
        memory = Object.assign({}, memory, { status: row.status, kind: row.kind, quotes: row.quotes,
          statement: memory.statement || row.statement });
        QM.clear(chips);
        [statusChip(row.status), kindChip(row.kind)].forEach(function (chip) { if (chip) { chips.appendChild(chip); } });
        fieldSections(row).forEach(function (section) { fieldSlot.appendChild(section); });
        linksOf(row).forEach(function (l) { addLink("link." + l.kind, l.memory_id, l.statement, l.relation); });
      }, function () { /* the drawer stays as it is without the fields */ });
    }

    var history = el("section.drawer-section", el("h3", icon("history"), el("span", { text: t("drawer.history") })), QM.skeletonLines(3));
    var why = el("section.drawer-section", el("h3", icon("why"), el("span", { text: t("drawer.why") })), QM.skeletonLines(3));
    body.appendChild(history);
    body.appendChild(why);

    QM.api.history(user, memoryId).then(function (doc) {
      var data = doc && doc.data ? doc.data : {};
      var entries = Array.isArray(data.entries) ? data.entries : [];
      if (!knownSource) { showSource(Object.prototype.hasOwnProperty.call(data, "source") ? data.source : null); }
      var headVersion = entries.filter(function (v) { return v.memory_id === memoryId; })[0];
      if (headVersion && !memory.statement && headVersion.statement) {
        statement.textContent = headVersion.statement;
        memory.statement = headVersion.statement;
      }
      /* History holds every readable quote of the current version, each with its support group
         (a listing shows at most four), so the quotes are drawn again from it. */
      var headQuotes = headVersion && Array.isArray(headVersion.quotes) ? headVersion.quotes : [];
      if (headQuotes.length) {
        QM.clear(quoteList);
        renderQuotes(quoteList, headQuotes, headQuotes.map(function (q) { return typeof q.group === "number" ? q.group : null; }));
      } else if (headVersion && !(Array.isArray(memory.quotes) && memory.quotes.length)) {
        QM.clear(quoteList);
        quoteList.appendChild(el("p.muted.small", { text: t("drawer.no_quotes") }));
      }
      if (!memory.superseded_by && Array.isArray(data.successors) && data.successors.length) {
        data.successors.forEach(function (link) { if (link && link.memory_id) { addLink("link.superseded_by", link.memory_id, null, link.relation); } });
      }
      renderHistory(history, entries, memoryId, data.completeness, entry);
    }, function (error) {
      sectionError(history, "drawer.history", error);
      if (!knownSource) { sourceRow.hidden = true; }
      if (!(Array.isArray(memory.quotes) && memory.quotes.length)) { QM.clear(quoteList); }
    });
    QM.api.provenance(user, memoryId).then(function (doc) {
      renderWhy(why, doc, entry, memoryId);
    }, function (error) { sectionError(why, "drawer.why", error); });
  };

  /* Each listed quote's support group: the first group of the listing's support_groups (indexes
     of its quotes) that holds it, else null. */
  function listedGroups(m) {
    var quotes = listOf(m && m.quotes), groups = groupsOf(m);
    return quotes.map(function (q, i) {
      for (var g = 0; g < groups.length; g++) { if (groups[g].indexOf(i) >= 0) { return g; } }
      return null;
    });
  }

  /* Quotes by support group: the quotes of one group support the statement together. One group
     is a plain list (with that line when it holds more than one quote); several are numbered, and
     quotes in no usable group come last. */
  function renderQuotes(box, quotes, groupOf) {
    var order = [], byGroup = {}, loose = [];
    quotes.forEach(function (q, i) {
      var g = groupOf[i];
      if (typeof g !== "number") { loose.push(q); return; }
      if (!byGroup[g]) { byGroup[g] = []; order.push(g); }
      byGroup[g].push(q);
    });
    if (order.length <= 1 && !loose.length) {
      var only = order.length ? byGroup[order[0]] : [];
      if (only.length > 1) { box.appendChild(el("p.quote-together", { text: t("fields.together") })); }
      only.forEach(function (q) { box.appendChild(quoteBlock(q)); });
      return;
    }
    order.forEach(function (g, n) {
      var members = byGroup[g];
      box.appendChild(el("div.quote-group",
        el("p.quote-group-title", el("span", { text: t("fields.group", { n: n + 1 }) }),
          members.length > 1 ? el("span.muted", { text: " · " + t("fields.together") }) : null),
        members.map(quoteBlock)));
    });
    if (loose.length) {
      box.appendChild(el("div.quote-group", el("p.quote-group-title", { text: t("fields.ungrouped") }), loose.map(quoteBlock)));
    }
  }

  /* A grid of labelled values; a value is text or a node, and an empty one is left out. */
  function fieldGrid(cells) {
    var grid = el("div.why-grid.field-grid");
    cells.forEach(function (cell) {
      var value = cell[1];
      if (value === null || value === undefined || value === "") { return; }
      grid.appendChild(el("div.why-cell", el("div.why-label", { text: t(cell[0]) }),
        typeof value === "string" ? el("div.why-value", { text: value }) : el("div.why-value", value)));
    });
    return grid.firstChild ? grid : null;
  }

  function fieldSection(iconName, titleKey) {
    return el("section.drawer-section.field-section", el("h3", icon(iconName), el("span", { text: t(titleKey) })));
  }

  /* The drawer's sections for the listed fields: who it is about (and how each is tied to the
     user), when it holds, where it came from and how far it is trusted, how sensitive it is
     and why, the values it states, and its importance and keywords. */
  function fieldSections(m) {
    var out = [];
    var subs = subjectsOf(m);
    if (subs.length) {
      var about = fieldSection("user", "drawer.subjects");
      var list = el("div.subj-list");
      subs.forEach(function (sub) {
        var main = subjectName(sub);
        var others = listOf(sub.names).filter(function (n) { return n && typeof n.name === "string" && n.name !== main; })
          .map(function (n) { return n.kind === "former" ? t("fields.former_name", { name: n.name }) : n.name; });
        list.appendChild(el("div.subj-row", subjectChip(sub, true),
          el("span.subj-role.muted", { text: t(sub.role === "about" ? "fields.role_about" : "fields.role_primary") }),
          sub.tie ? el("span.subj-tie-line.muted", { text: t("fields.tie", { tie: labelOf("tie.", sub.tie) }) }) : null,
          others.length ? el("span.subj-others.muted", { text: t("fields.also_called", { names: others.join(", ") }) }) : null));
      });
      about.appendChild(list);
      out.push(about);
    }
    var tm = m.time && typeof m.time === "object" ? m.time : null;
    if (tm) {
      var when = fieldSection("history", "drawer.when");
      var anchor = labelOf("anchor.", tm.anchored_from);
      if (finite(tm.anchor_time_ms) !== null) { anchor += " · " + fieldDate(tm.anchor_time_ms, "DAY", tm.utc_offset_minutes); }
      when.appendChild(fieldGrid([
        ["fields.holds", timeRange(tm) || t("time.none")],
        ["fields.time_words", timeWords(tm)],
        ["fields.dated_by", anchor],
        ["fields.precision", tm.granularity && tm.granularity !== "unanchored" ? labelOf("gran.", tm.granularity) : ""],
      ]));
      out.push(when);
    }
    var trust = fieldSection("shield", "drawer.trust");
    var confirmed = finite(m.last_confirmed_at_ms) !== null ? QM.timeEl(m.last_confirmed_at_ms, "date") : null;
    var trustGrid = fieldGrid([
      ["fields.quotes_from", sourceKinds(m).map(function (k) { return labelOf("skind.", k); }).join(" · ")],
      ["fields.trust_tier", labelOf("trust.", m.trust)],
      ["fields.origin", labelOf("origin.", m.origin)],
      ["fields.activation", labelOf("activation.", m.activation)],
      ["fields.last_confirmed", confirmed],
      ["fields.versions", finite(m.versions) !== null ? tn("fields.n_versions", m.versions) : ""],
    ]);
    if (trustGrid) { trust.appendChild(trustGrid); out.push(trust); }
    var sens = fieldSection("lock", "drawer.sensitivity");
    var classes = sensitiveClasses(m).map(function (c) { return labelOf("sens.", c); }).join(" · ");
    sens.appendChild(fieldGrid([
      ["fields.security", labelOf("security.", m.security_level) || t("security.internal")],
      ["fields.classes", classes || t("fields.not_sensitive")],
      ["fields.basis", classes ? basisText(m) : ""],
    ]));
    out.push(sens);
    var stated = valuesOf(m);
    if (stated.length) {
      var vals = fieldSection("chip", "drawer.values");
      vals.appendChild(fieldGrid(stated.map(function (v) {
        return ["vkind." + (QM.i18n.has("vkind." + v.kind) ? v.kind : "other"), v.text];
      })));
      out.push(vals);
    }
    var v = finite(m.importance), words = keywordsOf(m);
    if (v !== null || words.length) {
      var weight = fieldSection("chip", "drawer.importance");
      var meter = null;
      if (v !== null) {
        var fill = el("span.imp-fill");
        fill.style.setProperty("--w", Math.max(2, Math.round(v * 100)) + "%");
        meter = el("span.cell-importance", el("span.imp-meter", { "aria-hidden": "true" }, fill),
          el("span.imp-num", { text: t("fields.importance_value", { n: Math.round(v * 100) }) }));
      }
      var grid = fieldGrid([["fields.importance", meter]]);
      if (grid) { weight.appendChild(grid); }
      if (words.length) {
        weight.appendChild(el("div.kw-list.section-gap", { "aria-label": t("fields.keywords") },
          words.map(function (w) { return el("span.kw", { text: w }); })));
      }
      out.push(weight);
    }
    return out;
  }

  function sectionError(section, titleKey, error) {
    var h = section.firstChild;
    QM.clear(section);
    section.appendChild(h);
    section.appendChild(el("div.note.note-danger", icon("alert"), el("span", { text: QM.describeError(error) })));
  }

  function renderHistory(section, entries, memoryId, completeness, entry) {
    var h = section.firstChild;
    QM.clear(section);
    section.appendChild(h);
    if (!entries.length) { section.appendChild(el("p.muted.small", { text: t("drawer.no_history") })); return; }
    var list = el("ol.timeline");
    /* Each memory's source names the Add that saved it last, so it goes on that memory's newest
       entry only (entries come newest first), and only when that Add wrote the memory (added or
       corrected it): a tool that restated a memory or added detail to it did not write a version. */
    var sourced = {};
    entries.forEach(function (v, i) {
      var source = null;
      if (v.memory_id && !sourced[v.memory_id] && QM.sourceWrote(v.source)) { source = v.source; sourced[v.memory_id] = true; }
      var change = v.change || "create";
      var label = QM.i18n.has("change." + change) ? t("change." + change) : change;
      var other = v.memory_id && v.memory_id !== memoryId;
      var item = el("li.tl-item" + (i === 0 ? ".head" : "") + (CHANGE_TONE[change] ? ".tone-" + CHANGE_TONE[change] : "") + (v.redacted ? ".redacted" : ""),
        el("span.tl-dot", icon(CHANGE_ICON[change] || "check")),
        el("div",
          el("div.tl-top", el("span.tl-change", { text: label }),
            typeof v.version === "number" ? el("span.muted", { text: t("drawer.version", { n: v.version }) }) : null,
            el("span.muted", { "aria-hidden": "true", text: "·" }), QM.timeEl(v.recorded_at, "date"),
            i === 0 ? QM.chip(t("drawer.latest"), "ink") : null,
            other ? el("button.link-btn.tiny", { type: "button", on: { click: function () { entry.close(); QM.openMemory(v.memory_id, null); } } },
              el("span", { text: t("drawer.earlier_memory") }), icon("chevron", "icon-sm")) : null),
          el("div.tl-statement", { text: v.redacted ? t("drawer.redacted") : String(v.statement || "") }),
          Array.isArray(v.quotes) && v.quotes.length ? el("div.tl-quotes", v.quotes.map(quoteBlock)) : null,
          source ? QM.sourceRow("div.tl-source", source) : null));
      list.appendChild(item);
    });
    section.appendChild(list);
    if (completeness === "truncated") { section.appendChild(el("p.muted.tiny", { text: t("drawer.truncated") })); }
  }

  function renderWhy(section, doc, entry, memoryId) {
    var h = section.firstChild;
    QM.clear(section);
    section.appendChild(h);
    var data = doc && doc.data ? doc.data : {};
    var outcome = data.outcome || null;
    var verdict = data.verdict || null;
    var grid = el("div.why-grid");
    function cell(labelKey, value) { grid.appendChild(el("div.why-cell", el("div.why-label", { text: t(labelKey) }), el("div.why-value", { text: value }))); }
    if (data.change) { cell("why.change", QM.i18n.has("change." + data.change) ? t("change." + data.change) : data.change); }
    if (outcome) {
      cell("why.decision", QM.i18n.has("category." + outcome.category) ? t("category." + outcome.category) : String(outcome.category));
      cell("why.reason", reasonText(outcome.reason_code));
    }
    if (verdict) {
      cell("why.support", QM.i18n.has("support." + verdict.support) ? t("support." + verdict.support) : String(verdict.support));
    }
    if (grid.childNodes.length) { section.appendChild(grid); }
    if (verdict && verdict.judged_at) {
      section.appendChild(el("p.tiny.muted.section-gap", el("span", { text: t("why.judged") + " " }), QM.timeEl(verdict.judged_at, "date")));
    }
    if (!verdict) {
      section.appendChild(el("div.note", icon("info"), el("span", { text: t(outcome ? "why.no_judge" : "why.privacy") })));
    } else {
      if (verdict.reason) {
        section.appendChild(el("div.why-reason", el("div.why-label", { text: t("why.judge_said") }), el("div", { text: verdict.reason })));
      } else if (verdict.reason_withheld) {
        section.appendChild(el("p.muted.small", { text: t("why.reason_withheld") }));
      }
      var rel = Array.isArray(verdict.relations) ? verdict.relations : [];
      if (rel.length) {
        var box = el("div.links.section-gap", el("div.group-title", { text: t("why.compared") }));
        rel.forEach(function (r) {
          var relation = QM.chip(QM.i18n.has("relation." + r.relation) ? t("relation." + r.relation) : String(r.relation), r.relation === "independent" ? "neutral" : "hl");
          /* Corrected in place: it was compared with its own earlier version (see History). */
          if (r.memory_id === memoryId) {
            box.appendChild(el("div.mem-link", relation, el("span.mem-link-text", { text: t("why.earlier_version") })));
            return;
          }
          var cached = QM.state.memoryCache && QM.state.memoryCache[r.memory_id];
          box.appendChild(el("button.mem-link", { type: "button", on: { click: function () { entry.close(); QM.openMemory(r.memory_id, cached || null); } } },
            relation,
            el("span.mem-link-text", { text: cached ? String(cached.statement || r.memory_id) : r.memory_id }), icon("chevron", "icon-sm")));
        });
        section.appendChild(box);
      }
    }
    var pre = el("pre", { hidden: true, text: JSON.stringify(doc, null, 2) });
    var toggle = el("button.link-btn.small", { type: "button", "aria-expanded": "false", on: { click: function () {
      pre.hidden = !pre.hidden;
      toggle.setAttribute("aria-expanded", String(!pre.hidden));
      toggle.lastChild.textContent = t(pre.hidden ? "why.show_raw" : "why.hide_raw");
    } } }, icon("chevron", "icon-sm"), el("span", { text: t("why.show_raw") }));
    section.appendChild(el("div.raw", toggle, pre));
  }

  /* Add -------------------------------------------------------------------------- */
  var ITEM_TONE = { added: "ok", corrected: "ok", supplemented: "ok", unchanged: "neutral", rejected: "danger", unresolved: "warn" };
  var ITEM_ICON = { ok: "check", neutral: "quote", danger: "alert", warn: "alert" };
  /* Reasons whose words only repeat the item's outcome. */
  var PLAIN_REASON = { created: true, redundant: true, updated: true, supplemented: true };
  var TARGET_KEY = { added: "add.i_conflicts", corrected: "add.i_before", unresolved: "add.i_compared" };

  function idList(value) {
    return Array.isArray(value) ? value.filter(function (id) { return typeof id === "string" && id !== ""; }) : [];
  }

  /* The memories one Add item names: "own", the memory it wrote or the one already stating its
     fact (an update also names the memory it ends; an in-place correction names only the one
     it revised), and "others", the memories it ended or contradicted, or was compared with. */
  function itemMemories(it) {
    var ids = idList(it.memory_ids), targets = idList(it.target_memory_ids);
    var own = ids.filter(function (id) { return targets.indexOf(id) < 0; });
    if (!own.length) { own = ids; }
    return { named: ids.length > 0, own: own, others: targets.filter(function (id) { return own.indexOf(id) < 0; }) };
  }
  QM.itemMemories = itemMemories;

  /* One line of an Add's counts, read from the receipt, which counts each fact once: an update
     is one fact updated, though it writes a new current memory (which the agent report's
     "added" counts as a memory). */
  function addSummary(outcome) {
    var parts = [];
    if (outcome.added) { parts.push(tn("add.n_new", outcome.added)); }
    if (outcome.corrected) { parts.push(tn("add.n_changed", outcome.corrected)); }
    if (outcome.supplemented) { parts.push(tn("add.n_detail", outcome.supplemented)); }
    if (outcome.unchanged) { parts.push(tn("add.n_known", outcome.unchanged)); }
    if (outcome.rejected) { parts.push(tn("add.n_refused", outcome.rejected)); }
    if (outcome.unresolved) { parts.push(tn("add.n_unsettled", outcome.unresolved)); }
    return parts.length ? parts.join(" · ") : t("add.n_none");
  }
  QM.addSummary = addSummary;

  /* The counts of an in-chat forget the Add carried out: the memories it forgot, then the other
     sentences restating the fact that it withheld, only when there are any (withheld_spans
     leaves out the forgotten memories' own quotes, which are withheld with them). */
  function forgetCounts(f) {
    var parts = [tn("forget.n_memories", f.forgotten || 0)];
    if (f.withheld_spans > 0) { parts.push(tn("forget.n_more_sentences", f.withheld_spans)); }
    return parts.join(" · ");
  }
  QM.forgetCounts = forgetCounts;

  /* The sentences a forget by statement withheld, from its outcomes when the answer has no
     withheld_spans: the count of its one counting outcome (a forget of the sentences alone, or a
     receipt's). The outcomes count per target, so with two or more a sentence two targets quote
     is in each: no sum is shown then (null), rather than a number of sentences that is wrong. */
  function forgetSentences(outcomes) {
    var counts = (Array.isArray(outcomes) ? outcomes : []).map(function (o) {
      return o && typeof o.withheld_spans === "number" ? o.withheld_spans
        : o && o.receipt && o.receipt.counts ? o.receipt.counts.evidence_spans_withheld : null;
    }).filter(function (n) { return typeof n === "number"; });
    return counts.length === 1 ? counts[0] : null;
  }
  QM.forgetSentences = forgetSentences;

  /* Reads the statements of an Add's memories through the console's own reads: one page of the
     newest memories (where what the Add wrote is), then the history of each memory not on it.
     Ids only come from the Add's report; a memory that is gone reads as null. */
  function memoryReader(user, items) {
    var found = {}, waits = {};
    var named = items.some(function (it) { var m = itemMemories(it); return m.own.length || m.others.length; });
    var listed = named ? QM.api.memories({ user_id: user, status: "all", limit: 50 }).then(function (data) {
      QM.state.memoryCache = QM.state.memoryCache || {};
      (data && Array.isArray(data.memories) ? data.memories : []).forEach(function (m) {
        if (m && m.memory_id) { found[m.memory_id] = m; QM.state.memoryCache[m.memory_id] = m; }
      });
    }, function () { /* each memory is read on its own below */ }) : Promise.resolve();
    return {
      found: found,
      wait: function (id) {
        if (!waits[id]) {
          waits[id] = listed.then(function () {
            if (found[id]) { return found[id]; }
            return QM.api.history(user, id).then(function (doc) {
              var entries = doc && doc.data && Array.isArray(doc.data.entries) ? doc.data.entries : [];
              var head = entries.filter(function (v) { return v && v.memory_id === id; })[0];
              if (!head || head.redacted || typeof head.statement !== "string") { return null; }
              found[id] = { statement: head.statement };
              return found[id];
            }, function (error) { return error && error.status === 404 ? null : { failed: true }; });
          });
        }
        return waits[id];
      },
    };
  }

  /* One memory an Add item names, as a link to its drawer, the statement filled in once read. */
  function itemMemory(id, read, labelKey) {
    var statement = el("span", el("span.skeleton.sk-line.sk-w2"));
    var link = el("button.item-mem" + (labelKey ? ".item-mem-other" : ""), { type: "button", on: { click: function () {
      QM.openMemory(id, read.found[id] || null);
    } } }, el("span.item-mem-text", labelKey ? el("span.item-mem-kind", { text: t(labelKey) }) : null, statement),
      icon("chevron", "icon-sm"));
    read.wait(id).then(function (memory) {
      if (memory && typeof memory.statement === "string") { QM.clear(statement).textContent = memory.statement; return; }
      var note = el("div.item-sub", { text: t(memory && memory.failed ? "add.i_unread" : "add.i_gone") });
      if (link.parentNode) { link.parentNode.replaceChild(note, link); }
    });
    return link;
  }

  /* The words of an Add item that wrote no memory (one not stored, or not settled yet), read
     through the item's Provenance: the Why read, which quotes only the item's cited words a read
     still shows. A forgotten or withheld span, a forget still running, an item the service does
     not find for this user and a failed read all read as null, and the row shows them alike with
     one neutral line, so it never tells which of those it was. */
  function itemWords(doc) {
    var data = doc && doc.data;
    if (!data || data.redacted !== false || !Array.isArray(data.quotes)) { return null; }
    var words = data.quotes.map(function (q) { return q && typeof q.quote === "string" ? q.quote.trim() : ""; })
      .filter(function (w) { return w !== ""; });
    return words.length ? words.join(" … ") : null;
  }
  QM.itemWords = itemWords;

  function factReader(user, res) {
    var session = res && typeof res.session_id === "string" ? res.session_id : null;
    var request = res && typeof res.request_id === "string" ? res.request_id : null;
    var waits = {};
    return function (ref) {
      if (!session || !request || typeof ref !== "string" || !ref) { return Promise.resolve(null); }
      if (!waits[ref]) {
        waits[ref] = QM.api.itemProvenance(user, { session_id: session, request_id: request, item_ref: ref })
          .then(itemWords, function () { return null; });
      }
      return waits[ref];
    };
  }

  /* The fact of an item that wrote no memory: its words in quotes, or the neutral line. */
  function itemFact(ref, facts) {
    var line = el("div.item-said", el("span.skeleton.sk-line.sk-w2"));
    facts(ref).then(function (words) {
      QM.clear(line);
      if (words) { line.textContent = "“" + words + "”"; return; }
      line.className = "item-sub";
      line.textContent = t("add.i_unnamed");
    });
    return line;
  }

  /* One Add item: its outcome, the statement it stored or found already stored (a link to the
     memory) or, for an item that wrote none, its words (itemFact), why when nothing was stored,
     and the memory it changed. */
  function itemRow(it, read, facts) {
    var cat = ITEM_TONE[it.category] ? it.category : "unresolved";
    var tone = ITEM_TONE[cat];
    var memories = itemMemories(it);
    var body = el("div.item-body", el("div.item-head", QM.chip(t("add.o_" + cat), tone)));
    memories.own.forEach(function (id) { body.appendChild(itemMemory(id, read, null)); });
    if (!memories.named && it.item_ref && facts) { body.appendChild(itemFact(it.item_ref, facts)); }
    if (!memories.named && tone === "ok") {
      body.appendChild(el("div.item-sub", { text: t("add.i_gone") }));
    }
    if (it.reason_code && !PLAIN_REASON[it.reason_code]) { body.appendChild(el("div.item-sub", { text: reasonText(it.reason_code) })); }
    if (TARGET_KEY[cat]) { memories.others.forEach(function (id) { body.appendChild(itemMemory(id, read, TARGET_KEY[cat])); }); }
    return el("div.item", el("span.item-icon." + tone, icon(ITEM_ICON[tone])), body);
  }

  QM.openAdd = function (prefill, options) {
    options = options || {};
    var user = QM.state.user;
    if (!user) { QM.toast("info", t("memories.no_user")); return; }
    /* A one-user service: the apps save under its user, and an Add for another user is sent only
       after the viewer presses Remember a second time, below a line that names both users. */
    var defaultUser = QM.state.defaultUser;
    var other = !QM.state.multiUser && !!defaultUser && user !== defaultUser;
    var confirmed = false;
    var d = QM.dialog({ title: t(options.correction ? "add.title_correct" : "add.title"), icon: options.correction ? "pencil" : "plus" });
    var area = el("textarea.textarea", { maxlength: "20000", autofocus: true, placeholder: t("add.placeholder"), "aria-label": t("add.title") });
    area.value = prefill || "";
    var submit = el("button.btn.btn-primary", { type: "button", on: { click: send } }, icon("check"), el("span", { text: t("add.submit") }));
    var errorBox = el("div");
    var diary = null;
    area.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); send(); }
    });

    function form() {
      QM.clear(d.body); QM.clear(d.footer);
      d.body.appendChild(el("p.lead", { text: t("add.lead", { user: user }) }));
      d.body.appendChild(el("p.small", el("strong", { text: t("add.target") + " " }), el("span", { text: user }),
        other ? null : el("span.muted", { text: " · " + t("user.default") })));
      if (options.correction) {
        d.body.appendChild(el("div.note.note-hl", icon("quote"), el("div",
          el("div", { text: t("add.correct_explain") }),
          options.statement ? el("div.small.section-gap", el("strong", { text: t("add.correcting") + " " }), el("span", { text: String(options.statement) })) : null)));
      }
      if (!options.correction && QM.diaryFields) {
        diary = diary || QM.diaryFields(area);
        d.body.appendChild(diary.root);
      } else { d.body.appendChild(area); }
      d.body.appendChild(el("p.field-hint", { text: t("add.hint") }));
      d.body.appendChild(errorBox);
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.cancel") })));
      d.footer.appendChild(submit);
      setTimeout(function () {
        area.focus();
        area.setSelectionRange(area.value.length, area.value.length);
      }, 30);
    }

    function send() {
      var text = area.value.trim();
      if (!text || (options.correction && text === t("add.correction_prefix").trim())) { area.focus(); return; }
      var dated = diary && diary.enabled.checked;
      if (dated && !diary.date.reportValidity()) { return; }
      if (other && !confirmed) {
        confirmed = true;
        QM.clear(errorBox).appendChild(el("div.note.note-hl", icon("alert"),
          el("span", { text: t("add.other_user", { user: user, "default": defaultUser }) })));
        return;
      }
      QM.clear(errorBox);
      d.setBusy(true);
      QM.clear(d.body); QM.clear(d.footer);
      var startedAt = Date.now();
      var waited = el("span.countdown", { text: "0 s" });
      var tick = setInterval(function () { waited.textContent = Math.round((Date.now() - startedAt) / 1000) + " s"; }, 1000);
      d.body.appendChild(el("div.progress", { role: "status" }, el("span.spinner"),
        el("div.progress-title", { text: t("add.progress") }),
        el("div.progress-line", { text: t("add.progress_line") }),
        el("div.progress-bar"), el("div.tiny.muted", waited)));
      QM.api.add(user, text, dated ? diary.date.value : null).then(function (res) {
        clearInterval(tick); d.setBusy(false);
        result(res);
        QM.emit("memories-changed");
        QM.refreshOverview();
        if (dated) { diary.attach(user, res, d.body); }
        diary = null;
      }, function (error) {
        clearInterval(tick); d.setBusy(false);
        form();
        QM.clear(errorBox).appendChild(el("div.note.note-danger", icon("alert"), el("span", { text: QM.describeError(error) })));
      });
    }

    function result(res) {
      QM.clear(d.body); QM.clear(d.footer);
      var agent = res && res.agent ? res.agent : null;
      var outcome = res && res.outcome ? res.outcome : {};
      var items = agent && Array.isArray(agent.items) ? agent.items : null;
      var pending = res && res.status === "pending";
      var formal = (outcome.added || 0) + (outcome.corrected || 0) + (outcome.supplemented || 0);
      var tone = pending ? "ink" : agent && agent.status === "partial" ? "warn" : formal ? "ok" : "neutral";
      var titleKey = pending ? "add.r_pending" : agent && agent.status === "partial" ? (formal ? "add.r_partial" : "add.r_none_stored") : formal ? "add.r_stored" : "add.r_nothing_new";
      d.body.appendChild(el("div.result-head",
        el("div.result-badge" + (tone === "warn" ? ".warn" : ""), icon(tone === "warn" ? "alert" : tone === "ok" ? "check" : "info")),
        el("div", el("div.result-title", { text: t(titleKey) }),
          el("div.small.muted", { text: pending ? t("add.r_pending_line") : addSummary(outcome) }))));
      var list = el("div.items");
      if (items && items.length) {
        var read = memoryReader(user, items), facts = factReader(user, res);
        items.forEach(function (it) { list.appendChild(itemRow(it, read, facts)); });
      } else if (!pending) {
        ["added", "corrected", "supplemented", "unchanged", "rejected", "unresolved"].forEach(function (cat) {
          if (outcome[cat]) {
            list.appendChild(el("div.item", el("span.item-icon", icon("info")),
              el("div.item-body", el("div", { text: t("category." + cat) + " · " + QM.number(outcome[cat]) }))));
          }
        });
        if (agent && agent.reasons) {
          Object.keys(agent.reasons).forEach(function (code) {
            list.appendChild(el("div.item", el("span.item-icon.warn", icon("alert")),
              el("div.item-body", el("div", { text: reasonText(code) }), el("div.item-sub", { text: "× " + agent.reasons[code] }))));
          });
        }
      }
      if (list.childNodes.length) { d.body.appendChild(list); }
      var forgets = agent && Array.isArray(agent.forgets) ? agent.forgets : [];
      forgets.forEach(function (f) {
        d.body.appendChild(el("div.note.note-hl", icon("eraser"), el("div",
          el("div", { text: t(f.status === "which_one" ? "forget.which_line" : "add.r_forget_" + (f.status === "forgotten" ? "done" : f.status === "nothing_matched" ? "none" : "pending")) }),
          f.request ? el("div.small", { text: "“" + String(f.request) + "”" }) : null,
          f.status === "forgotten" ? el("div.tiny.muted", { text: forgetCounts(f) }) : null)));
        if (QM.memoryPhotos) { QM.memoryPhotos.report(d.body, f); }
      });
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { area.value = ""; options = {}; d.title.textContent = t("add.title"); form(); } } },
        el("span", { text: t("add.another") })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", autofocus: true, on: { click: function () { d.close(); } } }, el("span", { text: t("common.done") })));
      d.footer.lastChild.focus();
    }

    form();
  };

  /* Forget ----------------------------------------------------------------------- */
  QM.openForget = function (target, onForgotten) {
    var user = QM.state.user;
    if (!user) { QM.toast("info", t("memories.no_user")); return; }
    var byId = !!(target && target.memory_id);
    var d = QM.dialog({ title: t(byId ? "forget.title_memory" : "forget.title"), icon: "eraser", tone: "danger", wide: true });
    var area = el("textarea.textarea", { maxlength: "2000", autofocus: true, placeholder: t("forget.placeholder"), "aria-label": t("forget.title") });
    var errorBox = el("div");
    var countdown = null, revised = false;
    function stopCountdown() { if (countdown) { clearInterval(countdown); countdown = null; } }
    var originalClose = d.close;
    d.close = function () { stopCountdown(); originalClose(); };

    function ask() {
      QM.clear(d.body); QM.clear(d.footer);
      d.body.appendChild(el("p.lead", { text: t("forget.lead", { user: user }) }));
      d.body.appendChild(area);
      d.body.appendChild(el("div.note", icon("shield"), el("span", { text: t("forget.safe") })));
      d.body.appendChild(errorBox);
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.cancel") })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", on: { click: prepare } }, el("span", { text: t("forget.find") })));
      area.addEventListener("keydown", function (e) { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); prepare(); } });
      setTimeout(function () { area.focus(); }, 30);
    }

    function busy(titleKey, lineKey) {
      d.setBusy(true);
      QM.clear(d.body); QM.clear(d.footer);
      d.body.appendChild(el("div.progress", { role: "status" }, el("span.spinner"),
        el("div.progress-title", { text: t(titleKey) }), el("div.progress-line", { text: t(lineKey) }), el("div.progress-bar")));
    }

    function prepare() {
      var body = { user_id: user };
      if (byId) { body.memory_id = target.memory_id; }
      else {
        var text = area.value.trim();
        if (!text) { area.focus(); return; }
        body.statement = text;
      }
      busy("forget.preparing", "forget.preparing_line");
      QM.api.forgetPrepare(body).then(function (plan) { d.setBusy(false); showPlan(plan); }, function (error) {
        d.setBusy(false);
        if (byId) { failed(error); return; }
        ask();
        QM.clear(errorBox).appendChild(el("div.note.note-danger", icon("alert"), el("span", { text: QM.describeError(error) })));
      });
    }

    function failed(error) {
      QM.clear(d.body); QM.clear(d.footer);
      d.body.appendChild(el("div.note.note-danger", icon("alert"), el("span", { text: QM.describeError(error) })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.close") })));
    }

    function group(titleKey, iconName, tone, rows) {
      if (!rows.length) { return null; }
      var list = el("div.items");
      rows.forEach(function (r) {
        list.appendChild(el("div.item", el("span.item-icon." + tone, icon(iconName)),
          el("div.item-body", r.quote ? quoteBlock({ text: r.text }) : el("div", { text: r.text }), r.sub ? el("div.item-sub", { text: r.sub }) : null)));
      });
      return el("div", el("div.group-title", { text: t(titleKey) + " · " + rows.length }), list);
    }

    function showPlan(plan) {
      QM.clear(d.body); QM.clear(d.footer);
      if (plan && QM.memoryPhotos) { QM.memoryPhotos.report(d.body, plan); }
      if (!plan || plan.status === "nothing_matched" || !plan.confirmation) {
        d.body.appendChild(el("div.result-head", el("div.result-badge", icon("info")),
          el("div", el("div.result-title", { text: t(plan && plan.status === "which_one" ? "forget.which" : "forget.nothing") }), el("div.small.muted", { text: t(plan && plan.status === "which_one" ? "forget.which_line" : "forget.nothing_line") }))));
        var looked = Array.isArray(plan && plan.candidates) ? plan.candidates : [];
        var g = group("forget.looked_at", "check", "ink", looked.map(function (c) { return { text: String(c.statement || ""), sub: roleText(c.role) }; }));
        if (g) { d.body.appendChild(g); }
        if (plan && plan.earlier && plan.earlier.in_chat === "forgotten") {
          d.body.appendChild(el("div.note.note-hl", icon("info"), el("span", { text: t("forget.earlier_in_chat") })));
        }
        d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { if (byId) { d.close(); } else { ask(); } } } }, el("span", { text: t(byId ? "common.close" : "forget.try_other") })));
        return;
      }
      var goes = [], sentences = [], affected = [], stays = [];
      if (byId) {
        goes.push({ text: String(target.statement || target.memory_id) });
      }
      var affectedIds = {};
      (Array.isArray(plan.affected) ? plan.affected : []).forEach(function (a) { affectedIds[a.memory_id] = true; });
      (Array.isArray(plan.candidates) ? plan.candidates : []).forEach(function (c) {
        if (!c.target && affectedIds[c.memory_id]) { return; }
        if (c.target) { goes.push({ text: String(c.statement || ""), sub: c.bundled ? t("forget.bundled") : null }); }
        else { stays.push({ text: String(c.statement || ""), sub: c.excluded ? t("forget.excluded") : roleText(c.role) }); }
      });
      (Array.isArray(plan.spans) ? plan.spans : []).forEach(function (sp) { if (sp.target) { sentences.push({ text: String(sp.text || ""), quote: true }); } });
      (Array.isArray(plan.affected) ? plan.affected : []).forEach(function (a) {
        var cached = QM.state.memoryCache && QM.state.memoryCache[a.memory_id];
        var text = a.statement || (cached && cached.statement) || a.memory_id;
        affected.push({ text: String(text), sub: t("effect." + (a.effect || "unreadable")) });
      });
      d.body.appendChild(el("p.lead", { text: t("forget.plan_lead") }));
      [group("forget.goes", "eraser", "danger", goes), group("forget.withheld", "quote", "warn", sentences),
        group("forget.affected", "alert", "warn", affected), group("forget.stays", "check", "ok", stays)]
        .forEach(function (g) { if (g) { d.body.appendChild(g); } });
      d.body.appendChild(el("div.note", icon("lock"), el("span", { text: t("forget.tombstone") })));
      var left = el("span.countdown");
      var expires = QM.toMs(plan.expires_at);
      var confirm = el("button.btn.btn-danger", { type: "button", on: { click: function () { doConfirm(plan.confirmation); } } },
        icon("eraser"), el("span", { text: t("forget.confirm") }));
      if (expires) {
        var update = function () {
          var secs = Math.max(0, Math.round((expires - QM.now()) / 1000));
          left.textContent = t("forget.expires", { s: secs });
          if (secs <= 0) { stopCountdown(); confirm.disabled = true; left.textContent = t("forget.expired"); }
        };
        update();
        countdown = setInterval(update, 1000);
        d.body.appendChild(el("p.tiny.muted", left));
      }
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.cancel") })));
      d.footer.appendChild(confirm);
      confirm.classList.add("media-confirm");
      confirm.disabled = true;
      function unavailable() {
        d.body.appendChild(el("p.note.note-danger", { text: t("media.check_failed") }));
      }
      if (QM.memoryPhotos) {
        QM.memoryPhotos.warning(plan).then(function (warning) {
          if (!confirm.isConnected || user !== QM.state.user) { return; }
          if (warning) { d.body.insertBefore(warning, d.body.firstChild); }
          if (revised) {
            d.body.insertBefore(el("p.note.note-hl", { role: "status", text: t("media.updated") }), d.body.firstChild);
          }
          confirm.disabled = !!expires && expires - QM.now() < 500;
        }, unavailable);
      } else { unavailable(); }
    }

    function roleText(role) { return role && QM.i18n.has("frole." + role) ? t("frole." + role) : role ? String(role) : null; }

    function doConfirm(confirmation, attempt = 0) {
      stopCountdown();
      if (!attempt) { busy("forget.confirming", "forget.confirming_line"); }
      QM.api.forgetConfirm(user, confirmation).then(function (res) {
        if (res.photos_pending) {
          /* Memory is committed. Finish the same request, never submit a new forget. */
          if (!attempt) { QM.emit("memories-changed"); }
          if (res.retryable && attempt < 3) {
            if (!attempt) { busy("media.pending", "media.pending_line"); }
            setTimeout(function () {
              if (d.body.isConnected && user === QM.state.user && !QM.state.ended) {
                doConfirm(confirmation, attempt + 1);
              } else { d.setBusy(false); }
            }, 1000);
          } else {
            d.setBusy(false);
            QM.clear(d.body).appendChild(el("p.note.note-hl", { role: "status", text: t("media.pending_retry") }));
            QM.memoryPhotos.report(d.body, res);
            d.footer.appendChild(el("button.btn.btn-primary", { type: "button", text: t("common.retry"),
              on: { click: function () { doConfirm(confirmation); } } }));
          }
          return;
        }
        d.setBusy(false);
        receipt(res);
        QM.emit("memories-changed");
        QM.refreshOverview();
        if (onForgotten) { onForgotten(); }
      }, function (error) {
        d.setBusy(false);
        if (error.status === 422 && error.code === "operation_conflict") { revised = true; prepare(); return; }
        if (error.status === 429 && error.code === "delivery_busy") { unfinished(); return; }
        failed(error);
      });
    }

    /* A very large forget stops part way. This plan is spent: only a new one goes on. */
    function unfinished() {
      QM.clear(d.body).appendChild(el("div.result-head", { role: "status" },
        el("div.result-badge.warn", icon("alert")),
        el("div", el("div.result-title", { text: t("forget.unfinished") }),
          el("div.small.muted", { text: t("forget.unfinished_line") }))));
      QM.clear(d.footer).appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.close") })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", on: { click: prepare } }, el("span", { text: t("forget.go_on") })));
      QM.emit("memories-changed");
      QM.refreshOverview();
    }

    function receipt(res) {
      QM.clear(d.body); QM.clear(d.footer);
      var ok = res && res.status === "verified";
      var memories = typeof res.forgotten === "number" ? res.forgotten : null;
      /* withheld_spans counts each sentence the confirmation withheld once, a sentence two
         memories quote included (their receipts each count it). A service that does not send it:
         the one counting outcome's count, else none (forgetSentences). */
      var sentences = typeof res.withheld_spans === "number" ? res.withheld_spans : forgetSentences(res.outcomes);
      var counts = res && res.receipt && res.receipt.counts ? res.receipt.counts : null;
      var tombstones = null;
      if (counts) {
        if (memories === null) { memories = 1; }
        if (sentences === null) { sentences = counts.evidence_spans_withheld || 0; }
        tombstones = counts.tombstones_written;
      }
      (Array.isArray(res.outcomes) ? res.outcomes : []).forEach(function (o) {
        if (o.receipt && o.receipt.counts && typeof o.receipt.counts.tombstones_written === "number") {
          tombstones = (tombstones || 0) + o.receipt.counts.tombstones_written;
        }
      });
      d.body.appendChild(el("div.result-head",
        el("div.result-badge" + (ok ? "" : ".warn"), icon(ok ? "check" : "alert")),
        el("div", el("div.result-title", { text: t(ok ? "forget.done" : "forget.incomplete") }),
          el("div.small.muted", { text: t(ok ? "forget.done_line" : "forget.incomplete_line") }))));
      var list = el("div.items");
      if (memories !== null) { list.appendChild(el("div.item", el("span.item-icon.danger", icon("eraser")), el("div.item-body", { text: tn("forget.n_memories", memories) }))); }
      if (sentences !== null) { list.appendChild(el("div.item", el("span.item-icon.warn", icon("quote")), el("div.item-body", { text: tn("forget.n_sentences", sentences) }))); }
      if (tombstones !== null) { list.appendChild(el("div.item", el("span.item-icon.ink", icon("lock")), el("div.item-body", { text: tn("forget.n_tombstones", tombstones) }))); }
      (Array.isArray(res.affected) ? res.affected : []).forEach(function (a) {
        list.appendChild(el("div.item", el("span.item-icon.warn", icon("alert")),
          el("div.item-body", el("div", { text: String(a.statement || a.memory_id) }), el("div.item-sub", { text: t("effect." + (a.effect || "unreadable")) }))));
      });
      if (list.childNodes.length) { d.body.appendChild(list); }
      if (QM.memoryPhotos) { QM.memoryPhotos.report(d.body, res); }
      if (res.scope_state === "maintenance_pending") { d.body.appendChild(el("div.note", icon("info"), el("span", { text: t("forget.maintenance") }))); }
      d.body.appendChild(el("p.tiny.muted", { text: t("forget.not_covered") }));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.done") })));
      setTimeout(function () { d.footer.lastChild.focus(); }, 30);
    }

    if (byId) {
      QM.clear(d.body);
      d.body.appendChild(el("p.lead", { text: t("forget.lead_memory") }));
      d.body.appendChild(el("div.items", el("div.item", el("span.item-icon.danger", icon("eraser")), el("div.item-body", { text: String(target.statement || target.memory_id) }))));
      d.body.appendChild(el("div.note", icon("shield"), el("span", { text: t("forget.safe") })));
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.cancel") })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", autofocus: true, on: { click: prepare } }, el("span", { text: t("forget.show_plan") })));
    } else { ask(); }
  };
})();
