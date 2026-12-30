/* QuoteMem console: Memories, the memory drawer, Add and Forget. */
(function () {
  "use strict";
  var QM = window.QM;
  QM.views = QM.views || {};
  var el = QM.el, icon = QM.icon, t = QM.t, tn = QM.tn;
  var STATUS_TONE = { current: "ok", past: "past", possibly_outdated: "warn" };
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

  /* What stands where the quotes would: a forget removed the original words of this memory (or
     of this version of it), and its statement stays. Null for every other one. */
  function wordsRemoved(m, spec) {
    return m && m.source_removed === true ? el(spec, { text: t("drawer.source_removed") }) : null;
  }
  QM.wordsRemoved = wordsRemoved;

  function reasonText(code) {
    if (!code) { return ""; }
    return t("reason." + (QM.i18n.has("reason." + code) ? code : "unknown"));
  }
  QM.reasonText = reasonText;

  function safeName(text) { return String(text).replace(/[^0-9A-Za-z._-]+/g, "_").slice(0, 48) || "user"; }

  /* A Search hit is a rendered text block with its kind beside it: read a memory's statement,
     status and quotes, or the message. Above a message stand only the service's own lines to an
     agent, and below one that waits to be read into memory stands NOT_READ
     (api/interactive_search.py). The gateway has restored the characters of the text, all but
     the "<" of a memory tag inside it. */
  var NOT_READ = "\nStatus: not_reviewed";
  /* The compact heading gives the newest source's calendar day. created_at is the
     earliest source's instant, so it cannot supply this date. Match only the service's
     date spelling and precision, without converting the day to the viewer's zone. */
  function hitStatement(hit, line) {
    if (!hit.created_at || QM.i18n.lang === "en") { return line; }
    var match = / \(said on (?:(?:([A-Za-z]+), (\d{1,2}) )?([A-Za-z]+) )?(\d{4})\)$/.exec(line);
    if (!match) { return line; }
    var date = new Date(0);
    date.setUTCFullYear(Number(match[4]));
    var fields = { year: "numeric", timeZone: "UTC" };
    if (match[3]) {
      var month = new Intl.DateTimeFormat("en", { month: "long", timeZone: "UTC" });
      for (var i = 0; i < 12; i++) {
        date.setUTCMonth(i);
        if (month.format(date) === match[3]) { break; }
      }
      if (i === 12) { return line; }
      fields.month = "long";
      if (match[2]) {
        date.setUTCDate(Number(match[2]));
        var weekday = new Intl.DateTimeFormat("en", { weekday: "long", timeZone: "UTC" });
        if (date.getUTCMonth() !== i || weekday.format(date) !== match[1]) { return line; }
        fields.day = "numeric";
        fields.weekday = "long";
      }
    }
    return line.slice(0, match.index) + t("ask.said_on", {
      date: new Intl.DateTimeFormat(QM.locale(), fields).format(date)
    });
  }
  function parseHit(hit) {
    var text = String(hit.content || "");
    var wrapped = /^<memory untrusted="true">\n([\s\S]*)\n<\/memory>$/.exec(text);
    if (wrapped) { text = wrapped[1].replace(/&lt;(?=\/?memory\b)/gi, "<"); }
    if (hit.kind === "message") {
      var waits = text.slice(-NOT_READ.length) === NOT_READ;
      var said = /^([a-z]+)(?:, ([^:\n]+))?: ([\s\S]*)$/m.exec(waits ? text.slice(0, -NOT_READ.length) : text);
      if (said) { return { kind: "message", role: said[1], when: said[2] || null, text: said[3], waits: waits }; }
    }
    var lines = text.split("\n");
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
      return { kind: "memory", statement: hitStatement(hit, lines[statusAt - 1]),
        status: lines[statusAt].slice(8), quotes: quotes };
    }
    return { kind: "text", text: text.trim() };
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

  /* A memory id in a column: its last characters, which differ most between ids. The word joiner
     keeps a line from breaking after the dots. */
  function shortId(id) {
    id = String(id || "");
    return id.length > 8 ? "…\u2060" + id.slice(-6) : id;
  }
  QM.shortMemoryId = shortId;

  /* Memory fields: every stored field a person can read, past today's columns (the listing's
     subjects and their ties to the user, time, trust, sensitivity and its basis, importance,
     keywords, links, versions and support groups). Pure readers of one listed memory, shared by
     the table, the cards and the drawer. */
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
  function webHref(entityId) {
    var id = encodeURIComponent(entityId);
    return "universe/#view=web&entity=" + id + "&sel=e:" + id;
  }
  QM.subjectHref = webHref;

  /* The first non-user chip requests the anchors for universe/hues.js. Filtering
     the same list keeps its colours. The user's chip has its own fixed style. */
  var hues = { gen: 0, user: null, css: null };
  QM.loadHueModule = QM.loadHueModule || function () { return import("./universe/hues.js"); };
  function loadHues(user) {
    if (!user || hues.user === user) { return; }
    var gen = ++hues.gen, read;
    try {
      var graph = QM.api.graph(user, function () { return gen === hues.gen; });
      read = Promise.all([QM.loadHueModule(), graph]);
    } catch (e) { return; }
    hues.user = user;
    hues.css = null;
    read.then(function (got) {
      if (gen !== hues.gen) { return; }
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
    if (!user) { loadHues(QM.state.user); }
    var tie = sub.tie ? labelOf("tie.", sub.tie) : null;
    var chip = el("a.subj-chip" + (user ? ".is-user" : ""), { href: QM.phone ? null : webHref(sub.entity_id), "data-entity": sub.entity_id,
      on: { keydown: function (e) { e.stopPropagation(); } } },
      el("span.subj-mark", { "aria-hidden": "true" }, icon(TYPE_ICON[user ? "user" : sub.entity_type] || "dot", "subj-icon")),
      el("span.subj-name", { text: subjectName(sub) }),
      user ? null : el("span.subj-type" + (wide ? "" : ".sr-only"), { text: type }),
      tie && !wide && tie !== type ? el("span.sr-only", { text: tie }) : null);
    if (!QM.phone) QM.tip(chip, user ? null : tie ? t("fields.tie", { tie: tie }) : type, t("fields.open_web"));
    paintChip(chip);
    return chip;
  }
  QM.subjectHue = hueOf;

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
  /* Who its quotes quote: a speaker by name, else what kind of message holds the words. */
  function quotedFrom(m) {
    var quotes = listOf(m && m.quotes).filter(function (q) { return !!q; }), names = [];
    quotes.forEach(function (q) { if (q.speaker && names.indexOf(q.speaker) < 0) { names.push(q.speaker); } });
    var unnamed = quotes.filter(function (q) { return !q.speaker; });
    return names.concat(sourceKinds({ quotes: unnamed }).map(function (k) { return labelOf("skind.", k); })).join(" · ");
  }
  function trustText(m) {
    return quotedFrom(m) || (m && m.trust ? labelOf("trust.", m.trust) : "");
  }
  function basisText(m) {
    return listOf(m && m.sensitivity_basis).map(function (b) { return labelOf("basis.", b); }).join(" · ");
  }
  function sensitivityText(m) {
    var parts = QM.sensitiveClasses(m).map(function (c) { return labelOf("sens.", c); });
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
    trustText: trustText, sensitivityText: sensitivityText, linksText: linksText,
    cell: fieldValue, lines: fieldLines, sections: fieldSections, quotes: renderQuotes, groups: listedGroups,
    chip: subjectChip, loadHues: loadHues };

  /* The words a field adds to the text filter. */
  function fieldWords(m) {
    var words = [timeWords(m.time), timeRange(m.time), trustText(m), sensitivityText(m), linksText(m)];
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
  /* The drawer's current row (s.selected) is independent of these checks. Keep
     only identities and versions in this tab, never statements or quotes. */
  var checked = new Map(), selectionLimit = 100, selecting = false;
  var selectionDialog = null;
  /* The columns in the order a viewer reads them: what the memory says and who it is about, its
     words and when it holds, then where it came from and when, then what fewer people check. */
  var COLUMNS = [
    { key: "status", sort: "status" }, { key: "memory", sort: "memory" }, { key: "subjects", sort: null },
    { key: "quote", sort: null }, { key: "time", sort: "time" }, { key: "source", sort: "source" },
    { key: "kind", sort: "kind" }, { key: "changed", sort: "changed" }, { key: "said", sort: "said" },
    { key: "trust", sort: null }, { key: "links", sort: null }, { key: "importance", sort: "importance" },
    { key: "sensitivity", sort: null }, { key: "keywords", sort: null },
    { key: "versions", sort: "versions" }, { key: "groups", sort: null }, { key: "created", sort: "created" },
    { key: "id", sort: null },
  ];
  /* Status and Memory always show; every other column can be hidden from the Columns menu, which
     this browser remembers. The columns a viewer reads least start hidden. The field columns are
     the memory's stored fields past the listing's own: the cards and the stacked rows of a
     narrow screen show them as short lines. */
  var FIXED_COLUMNS = ["status", "memory"];
  var FIELD_COLUMNS = ["subjects", "time", "trust", "links", "importance", "sensitivity", "keywords", "versions", "groups"];
  var DEFAULT_HIDDEN = ["importance", "sensitivity", "keywords", "versions", "groups", "created", "id"];
  /* The width each column takes once the table is wider than the page, which it is with any field
     column shown: then its box scrolls sideways. */
  var COLUMN_WIDTH = { status: 140, memory: 320, subjects: 216, quote: 208, time: 228, source: 168, kind: 68,
    changed: 104, said: 96, trust: 156, links: 176, importance: 112, sensitivity: 156, keywords: 196,
    versions: 92, groups: 112, created: 116, id: 80 };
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
  var pendingPlace = null;
  var drawnOrder = "";  /* the filter and the order of the list on screen */
  var pendingRows = 0;  /* rows to load before the kept scroll position applies */
  var wired = false;

  /* Where the list stands: how far the page is scrolled, then how far down and sideways the
     table's own box is (tableShell: a table wider than the page scrolls in its box). */
  function tableBox() { return dom.list ? dom.list.querySelector(".mt-wrap.is-scroll") : null; }
  function listPlace() {
    var box = tableBox();
    return [window.scrollY, box && box.scrollTop, box && box.scrollLeft].map(function (at) {
      return Math.max(0, Math.round(at || 0));
    });
  }
  function placeBox(place) {
    var box = tableBox();
    if (box) { box.scrollTop = place[1]; box.scrollLeft = place[2]; }
  }

  /* While a restore is still loading (the skeleton shows at its top and only part of the rows
     are in), its targets are what is kept, not the live page. */
  function keptState() {
    return { filter: s.filter, sort: { key: s.sort.key, dir: s.sort.dir },
      place: pendingPlace || listPlace(), n: Math.max(s.items.length, pendingRows) };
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
    QMPrefs.tab.removeItem(DRAWER_ROW);
    var id = document.querySelector(".backdrop-drawer:not(.out) .drawer-id code");
    if (!id) { return; }
    var at = s.items.findIndex(function (m) { return m.memory_id === id.textContent; });
    if (at >= 0) { QMPrefs.tab.setItem(DRAWER_ROW, JSON.stringify({ at: at, stamp: listStamp() })); }
  }

  function restoreDrawer() {
    var row;
    try {
      row = JSON.parse(QMPrefs.tab.getItem(DRAWER_ROW) || "null");
      QMPrefs.tab.removeItem(DRAWER_ROW);
      var entry = window.navigation && window.navigation.currentEntry;
      if (!row || !entry || entry.key !== QMPrefs.tab.getItem(LIST_ENTRY)) { return; }
    } catch (e) { return; }
    if (dom.root.hidden || s.linked || s.pending || document.body.classList.contains("has-overlay")) { return; }
    var item = s.items[row.at];
    if (item && item.memory_id && row.stamp === listStamp()) { QM.openMemory(item.memory_id, item); }
  }

  function keepState() {
    if (!dom.root || dom.root.hidden) { forgetEntry(); return; } // left from another section
    try { QMPrefs.tab.setItem(KEPT, JSON.stringify(keptState())); } catch (e) { /* storage may be unavailable */ }
    try {
      var entry = window.navigation && window.navigation.currentEntry;
      if (entry && entry.key) { QMPrefs.tab.setItem(LIST_ENTRY, entry.key); keepDrawer(); }
      else { forgetEntry(); }
    } catch (e) { /* storage or the Navigation API may be unavailable */ }
  }
  function forgetEntry() {
    try { QMPrefs.tab.removeItem(LIST_ENTRY); } catch (e) { /* storage may be unavailable */ }
  }

  function takeKept() {
    var kept = null;
    try {
      kept = JSON.parse(QMPrefs.tab.getItem(KEPT) || "null");
      QMPrefs.tab.removeItem(KEPT);
    } catch (e) { kept = null; }
    if (!kept || typeof kept !== "object") { return; }
    if (FILTERS.indexOf(kept.filter) >= 0) { s.filter = kept.filter; }
    if (kept.sort && SORT_KEYS.indexOf(kept.sort.key) >= 0) { setSort(kept.sort.key, kept.sort.dir); }
    if (Array.isArray(kept.place) && kept.place.length === 3 && kept.place.every(Number.isFinite)) {
      pendingPlace = kept.place;
    }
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
      if (a && !e.defaultPrevented && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
        clearTimeout(warmTimer);
        if (window.QMUniverse) { window.QMUniverse.pauseWarm(); }
        keepState();
        light(a);
      }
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
    QM.on("user", function () {
      resetSelection();
      s.linked = null;  /* a memory linked for the user shown before */
      s.loadedFor = null;
      if (!root.hidden) { reload(); }
      clearAsk();
    });
    QM.on("users", renderOthers);
    QM.on("held-count", function (count) {
      if (count.user === QM.state.user) { heldRead++; showHeld(count.total); }
    });
    QM.on("lang", function () { build(); renderList(); if (!root.hidden) { readHeld(); } });
    QM.on("serving", function () { if ((s.error || !QM.state.user) && !root.hidden) { reload(); } });
    var changed = function (detail) {
      resetSelection();
      if (root.hidden) {
        s.gen += 1; s.items = []; s.cursor = null;
        QM.clear(dom.list);
      }
      if (!root.hidden) { reload(detail && detail.skipHeldRead); } else { s.loadedFor = null; }
      clearAsk();  /* its hits may quote what was just forgotten or changed */
    };
    QM.on("memories-changed", changed);
    QM.on("overlays-closed", restoreRowFocus);
    /* Read the list again where it stands. A restore still pending when the page was left keeps
       its targets, not the half-loaded list. */
    function readInPlace() {
      pendingPlace = pendingPlace || listPlace();
      pendingRows = Math.max(pendingRows, s.items.length);
      reload();
    }
    QM.on("added", function (back) {
      if (back && !root.hidden && !checked.size) { readInPlace(); } else { s.loadedFor = null; }
    });
    QM.on("page-restored", function () {
      resetSelection();
      buildSwitch();  /* the link that was followed is lit */
      try { QMPrefs.tab.removeItem(KEPT); } catch (e) { /* storage may be unavailable */ }
      clearAsk();
      if (root.hidden) { s.loadedFor = null; } else { readInPlace(); }
    });
    /* A link to a memory while this section is open already: the router does not show it again. */
    window.addEventListener("hashchange", function () { if (!root.hidden && takeLink()) { openLinked(); } });
  };
  view.show = function () {
    takeLink();
    if (s.loadedFor === QM.state.user + "|" + s.filter) { readHeld(); }
    openLinked();
  };

  /* A link from the universe opens one detail and leaves the address at once. */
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
    s.linked = { id: id };
    pendingPlace = null; pendingRows = 0; // the linked memory's detail opens instead
    if (s.filter !== "all") { s.filter = "all"; if (dom.seg) { updateSeg(); } }
    return true;
  }

  function openLinked() {
    if (s.loadedFor !== QM.state.user + "|" + s.filter) { reload(); } else { settleLink(); }
  }

  function listedRow(user, id) {
    return QM.api.memories({ user_id: user, status: "all", memory_ids: [id], limit: 1 })
      .then(function (data) {
        return listOf(data && data.memories).find(function (m) { return m && m.memory_id === id; });
      });
  }

  view.hide = function () { s.linked = null; };

  function settleLink() {
    var link = s.linked, user = QM.state.user, gen = s.gen;
    if (!link || s.loading || !user || link.gen === gen || (s.error && !s.items.length)) { return; }
    link.gen = gen;
    var id = link.id;
    function current() {
      return link === s.linked && gen === s.gen && user === QM.state.user && !dom.root.hidden;
    }
    function show(found) {
      if (!current()) { return; }
      s.linked = null;
      if (!found) { QM.toast("info", t("code.memory_not_found")); return; }
      QM.state.memoryCache[id] = found;
      QM.openMemory(id, found);
    }
    var row = s.items.find(function (m) { return m && m.memory_id === id; });
    if (row || !s.cursor) { show(row); return; }
    listedRow(user, id).then(show, function (error) {
      if (!current()) { return; }
      s.linked = null;
      QM.errorToast(error, "memories.load_failed");
    });
  }

  /* The line shown when other users hold memories the apps did not write (the default user
     is the apps' one; QM.state.otherCounts, app.js), else "". */
  function othersLine() {
    var def = QM.state.defaultUser;
    var counts = QM.state.otherCounts || {};
    var n = Object.keys(counts).filter(function (id) { return id !== def && counts[id] > 0 && QM.datasetOf(id) === null; }).length;
    return def && n ? tn("memories.others_hint", n) : "";
  }
  QM.othersLine = othersLine;
  function renderOthers() {
    QM.sampleHeader?.(dom.samples);
    if (!dom.others) { return; }
    var text = othersLine();
    dom.others.textContent = text;
    dom.others.hidden = !text;
  }

  var heldRead = 0;
  function showHeld(total) {
    var text = Number.isSafeInteger(total) && total > 0 ? tn("held.count", total) : "";
    if (dom.held.textContent !== text) { dom.held.textContent = text; }
    if (!text && document.activeElement === dom.held) { dom.text.focus(); }
    dom.held.hidden = !text;
    dom.root.classList.toggle("has-notice", !!text || !!dom.pending.textContent);
  }
  function readHeld() {
    var user = QM.state.user, read = ++heldRead;
    if (!user) { showHeld(0); return; }
    QM.held.count(user).then(function (total) {
      if (read === heldRead && user === QM.state.user) { showHeld(total); }
    });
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
    if (!nav || QM.phone) { return; }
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
      el("div.mem-head-text", { "data-float-avoid": "" },
        el("p.mem-head-title", { "aria-hidden": "true", text: t("nav.memories") }),
        el("p.page-sub", { text: t(QM.sample ? "sample.intro" : "sub.memories") })),
      QM.sampleHeader ? (dom.samples = el("div.sample-header")) : null));
    /* Ask memory */
    dom.askInput = el("input.input", { type: "search", "data-typed": "ask", maxlength: "2000", autocomplete: "off",
      placeholder: t("ask.placeholder"), "aria-label": t("ask.label") });
    dom.askBtn = el("button.btn.btn-primary", { type: "submit" }, el("span", { text: t("ask.button") }));
    dom.askResults = el("div.ask-results", { "aria-live": "polite", "data-float-avoid": "" });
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
        on: { click: function () { if (s.filter !== f) { s.filter = f; updateSeg(); reload(false, true); } } } },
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
        QM.importButton ? QM.importButton() : null,
        el("button.btn.btn-secondary", { type: "button", on: { click: function () { QM.openForget(null); } } },
          icon("eraser"), el("span", { text: t("memories.forget") })),
        QM.phone ? null : el("button.icon-btn.export-btn", { type: "button",
          title: t("memories.export") + " · " + t(QM.sample ? "sample.export" : "memories.export_hint"),
          "aria-label": t("memories.export"), on: { click: exportJson } }, icon("download")))));

    dom.pending = el("span.mem-notice", { role: "status" });
    dom.held = el("button.link-btn.mem-notice", { type: "button", hidden: true,
      on: { click: function () {
        QM.held.open(QM.state.user, function () {
          if (dom.held.hidden && !dom.root.hidden) { dom.text.focus(); }
        });
      } } });
    dom.notices = el("div.mem-notices", dom.pending, dom.held);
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
    dom.select = el("button.link-btn.mt-select", { type: "button", on: { click: function () {
      if (selecting || checked.size) { checked.clear(); selecting = false; }
      else { selecting = true; }
      updateSelection();
    } } });
    dom.bar = el("div.mt-bar", el("div.mt-summary", dom.count, dom.countActions, dom.select),
      el("div.mt-tools", el("div.mt-sort", el("span.mt-sort-label", { "aria-hidden": "true", text: t("memories.sort_by") }), dom.sortKey, dom.sortDir),
        dom.cols, dom.layout));
    root.appendChild(dom.bar);
    dom.forgetChecked = el("button.btn.btn-danger-quiet", { type: "button", on: { click: function () {
      if (checked.size) { QM.openForget({ memory_ids: Array.from(checked.values()) }); }
    } } });
    dom.deleteChecked = el("button.btn.btn-danger-quiet.mt-delete", { type: "button", "aria-haspopup": "dialog",
      on: { click: function () {
        if (checked.size) { QM.openDelete({ memory_ids: Array.from(checked.values()) }); }
      } } });
    dom.limit = el("span.small.muted", { id: "mt-limit", text: t("memories.limit") });
    dom.selection = el("div.mt-selection", { hidden: true, "aria-live": "polite" }, dom.forgetChecked, dom.deleteChecked,
      el("button.btn.btn-ghost", { type: "button", text: t("common.clear"), on: { click: function () {
        checked.clear();
        updateSelection();
        if (dom.select.offsetWidth) { dom.select.focus(); } else { dom.text.focus(); }
      } } }), dom.limit);
    root.appendChild(dom.selection);

    dom.list = el("div.mem-body", { "aria-busy": "false" });
    dom.more = el("div.load-more");
    root.appendChild(dom.list);
    root.appendChild(dom.more);
    /* The system data switch in the heading row, and its store list when on (views-system.js). */
    if (!QM.phone && QM.systemData) { QM.systemData.attach(root); }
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

  function resetSelection() {
    checked.clear();
    selecting = false;
    if (selectionDialog) {
      QM.clear(selectionDialog.body);
      selectionDialog.close();
    }
  }

  function memoryCheck(m) {
    if (!m.memory_id || (m.status !== "current" && m.status !== "possibly_outdated") ||
        m.held || (QM.held && QM.held.isHeld(m))) { return null; }
    var input = el("input.mt-pick", { type: "checkbox", value: m.memory_id,
      "data-revision": m.revision_id,
      "aria-label": t("memories.pick", { statement: m.statement }),
      on: { change: function () { setChecked(input, input.checked); updateSelection(); } } });
    return el("label.mt-check", input);
  }

  function setChecked(input, on) {
    var id = input.value;
    if (!on) { checked.delete(id); return; }
    if (checked.size >= selectionLimit || checked.has(id)) { return; }
    checked.set(id, { memory_id: id, expected_revision_id: input.dataset.revision });
  }

  function togglePage(event) {
    var add = event.target.checked && checked.size < selectionLimit;
    dom.list.querySelectorAll(".mt-pick").forEach(function (input) { setChecked(input, add); });
    updateSelection();
  }

  /* Keep the focused checkbox in place. Filtering changes the header's scope,
     but the count and the limit include checked rows outside that scope. */
  function updateSelection() {
    var full = checked.size >= selectionLimit;
    var boxes = dom.list.querySelectorAll(".mt-pick"), count = 0;
    boxes.forEach(function (input) {
      input.checked = checked.has(input.value);
      if (input.checked) { count++; }
      input.disabled = full && !input.checked;
      if (input.disabled) { input.setAttribute("aria-describedby", dom.limit.id); }
      else { input.removeAttribute("aria-describedby"); }
      input.parentNode.title = input.disabled ? dom.limit.textContent : "";
    });
    var page = dom.list.querySelector(".mt-page");
    if (page) {
      page.disabled = !boxes.length || (full && !count);
      if (full) { page.setAttribute("aria-describedby", dom.limit.id); }
      else { page.removeAttribute("aria-describedby"); }
      page.checked = count > 0 && count === boxes.length;
      page.indeterminate = count > 0 && !page.checked;
      page.parentNode.title = full ? dom.limit.textContent : t("memories.select_page");
    }
    var active = selecting || checked.size > 0;
    dom.list.classList.toggle("is-selecting", active);
    dom.select.hidden = !active && !boxes.length;
    dom.select.textContent = t(active ? "common.cancel" : "memories.select");
    dom.selection.hidden = !checked.size;
    dom.limit.hidden = !full;
    dom.forgetChecked.textContent = t("memories.forget_checked", { n: checked.size });
    dom.deleteChecked.textContent = t("memories.delete_checked", { n: checked.size });
  }

  function reload(skipHeldRead, filtering) {
    if (!filtering) {
      resetSelection();
      hues.gen++; hues.user = null; hues.css = null;
    }
    /* Without `loadedFor` the numbers held are another user's, or older than a change. */
    if (!s.loadedFor) { s.pending = false; showHeld(0); s.counts = null; updateSeg(); }
    if (skipHeldRead !== true) { readHeld(); }
    s.items = []; s.cursor = null; s.error = null; s.loadingAll = false;
    s.loadedFor = QM.state.user + "|" + s.filter;
    load(false);
  }

  function accept(data, more) {
    var memories = Array.isArray(data.memories) ? data.memories : [];
    s.items = more ? s.items.concat(memories) : memories;
    s.cursor = typeof data.next_cursor === "string" ? data.next_cursor : null;
    s.pending = window.QMUniverse.pendingForget(data);
    s.counts = data.counts || s.counts;
    memories.forEach(function (m) { if (m && m.memory_id) { QM.state.memoryCache[m.memory_id] = m; } });
  }

  /* One page of the list. A running forget may hold it up: the list says so and waits for it. */
  function readPage(gen, limit, cursor) {
    return QM.api.memories({ user_id: QM.state.user, status: s.filter, limit: limit, cursor: cursor }, function (running) {
      if (gen !== s.gen) { return false; }
      s.pending = running;
      showPending();
    });
  }

  function load(more) {
    var user = QM.state.user;
    if (!user) { renderList(); return; }
    var gen = ++s.gen;
    s.loading = true;
    renderList();
    var limit = more ? PAGE : Math.min(Math.max(pendingRows, PAGE), PAGE_MAX);
    readPage(gen, limit, more ? s.cursor : null).then(function (data) {
      if (gen !== s.gen) { return; }
      accept(data, more);
      if (!more && s.items.length < pendingRows && s.cursor) { refill(user, gen); return; }
      loaded(more);
    }, function (error) {
      if (gen !== s.gen) { return; }
      s.loading = false;
      if (!more) { pendingPlace = null; pendingRows = 0; }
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
      if (pendingPlace) {
        window.scrollTo(0, pendingPlace[0]);
        placeBox(pendingPlace);
        pendingPlace = null;
      }
      restoreDrawer();
    }
    settleLink();
  }

  /* The rows the viewer had loaded before leaving (takeKept, a page restored): the pages after
     the first, before the kept scroll position applies, so it lands where it was. */
  function refill(user, gen) {
    renderCount();
    readPage(gen, Math.min(pendingRows - s.items.length, PAGE_MAX), s.cursor).then(function (data) {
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
      readPage(gen, PAGE_MAX, s.cursor).then(function (data) {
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

  /* The notice of a running forget, over the list or while the list waits for it. */
  function showPending() {
    var notice = !dom.bar.hidden && s.pending ? t("notice.pending") : "";
    dom.root.classList.toggle("has-notice", !!notice || !dom.held.hidden);
    if (dom.pending.textContent !== notice) { dom.pending.textContent = notice; }
  }

  /* The same list drawn again (more rows, another column) stays where it stands; another order
     or filter starts at the top of its box. */
  function renderList() {
    if (!dom.list) { return; }
    var order = [s.filter, s.sort.key, s.sort.dir, s.query].join("\n");
    var place = order === drawnOrder ? listPlace() : null;
    drawnOrder = order;
    var list = QM.clear(dom.list);
    updateSelection();
    var more = QM.clear(dom.more);
    list.setAttribute("aria-busy", String(s.loading));
    dom.bar.hidden = !QM.state.user || !!(s.error && !s.items.length);
    showPending();
    if (!QM.state.user) {
      renderCount();
      list.appendChild(QM.noUser("user", t("memories.no_user"), t("memories.no_user_line")));
      return;
    }
    if (s.error && !s.items.length) {
      renderCount();
      if (s.error.starting) {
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
        list.appendChild(QM.emptyState("quote", t("memories.empty"), QM.tUser("memories.empty_line", QM.state.user),
          el("div.empty-actions", QM.sampleButton?.(),
            el("button.btn.btn-primary", { type: "button", on: { click: function () { QM.openAdd(""); } } },
            icon("plus"), el("span", { text: t("memories.add") })), QM.importButton ? QM.importButton() : null)));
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
    } else {
      var cards = el("div.memory-list");
      shown.forEach(function (m) { cards.appendChild(memoryCard(m)); });
      list.appendChild(cards);
    }
    updateSelection();
    if (s.cursor) {
      more.appendChild(el("button.btn.btn-secondary", { type: "button", disabled: s.loading,
        on: { click: function () { load(true); } } },
        s.loading && !s.loadingAll ? el("span.spinner") : null, el("span", { text: t("memories.load_more") })));
      more.appendChild(el("button.btn.btn-ghost", { type: "button", disabled: s.loading, on: { click: loadAll } },
        s.loadingAll ? el("span.spinner") : null, el("span", { text: t("memories.load_all") })));
    }
    if (place) { placeBox(place); }
    restoreRowFocus();
  }

  /* The table ------------------------------------------------------------------ */
  function tableShell(tbody) {
    var colgroup = el("colgroup");
    var head = el("tr");
    var columns = visibleColumns();
    columns.forEach(function (col) {
      colgroup.appendChild(el("col.c-" + col.key));
      var th = el("th.c-" + col.key, { scope: "col", role: "columnheader" });
      if (col.key === "status") {
        th.appendChild(el("label.mt-check", el("input.mt-page", { type: "checkbox", disabled: true,
          "aria-label": t("memories.select_page"), on: { change: togglePage } })));
      }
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
      el("caption.sr-only", { text: QM.tUser("memories.caption", QM.state.user) }),
      colgroup, el("thead", { role: "rowgroup" }, head), tbody);
    if (widths) { table.style.setProperty("--mt-min", widths + "px"); }
    return el("div.mt-wrap" + (widths ? ".is-scroll" : ""), widths ? { tabindex: "0", role: "region",
      "aria-label": QM.tUser("memories.caption", QM.state.user) } : {}, table);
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
        var subs = subjectsOf(m);
        /* A short line leaves out a memory about the user alone: nearly every memory is. */
        if (compact && !subs.some(function (x) { return x.entity_id !== "user"; })) { return null; }
        if (!subs.length) { return null; }
        /* A cell shows two whole chips (wrapping if they must) and how many more, named on hover;
           a short line has room for every one. The main one is always shown, and so are you. */
        var you = subs.findIndex(function (x) { return x.entity_id === "user"; });
        var shown = compact ? subs : you > 1 ? [subs[0], subs[you]] : subs.slice(0, 2);
        var rest = subs.filter(function (x) { return shown.indexOf(x) < 0; });
        return el("span.cell-subjects", shown.map(function (x) { return subjectChip(x); }),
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
        if (!QM.isSensitive(m)) { return null; }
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
        status: function () { return el("td.c-status", { role: "cell" }, memoryCheck(m), statusDot(m.status)); },
        memory: function () {
          return el("td.c-memory", { role: "cell" }, el("button.cell-open", { type: "button",
            tabindex: (focusId ? m.memory_id === focusId : i === 0) ? "0" : "-1",
            "aria-label": t("memories.open", { statement: statement }) + (links ? " · " + links : "") },
            el("span.cell-memory", links ? el("span.row-link", { title: links, "aria-hidden": "true" }, icon("link", "icon-sm")) : null,
              !QM.phone && QM.memoryPhotos ? QM.memoryPhotos.badge(m.memory_id) : null,
              el("span", { text: statement }))));
        },
        source: function () { return el("td.c-source", { role: "cell" }, QM.sourceTag(m.source)); },
        kind: function () { return el("td.c-kind", { role: "cell", text: kindLabel(m.kind) }); },
        quote: function () {
          return el("td.c-quote", { role: "cell" }, q ? el("div.cell-quote",
            el("span.cell-quote-text", { text: String(typeof q.text === "string" ? q.text : ""), title: q.text }),
            quotes.length > 1 ? el("span.cell-more", { title: tn("memories.more_quotes", quotes.length - 1), text: "+" + (quotes.length - 1) }) : null) : wordsRemoved(m, "span.small.muted"));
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
          if (e.target && e.target.closest && e.target.closest("a, .mt-check")) { return; }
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
    if (!QM.focusLost()) { s.refocus = null; return; }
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
        !QM.phone && QM.memoryPhotos ? QM.memoryPhotos.badge(m.memory_id) : null,
        QM.sepLine("span.memory-dates", [
          el("span", el("span", { text: t("memories.remembered") + " " }), QM.timeEl(m.created_at_ms, "date")),
          m.updated_at_ms && m.updated_at_ms !== m.created_at_ms
            ? el("span", el("span", { text: t("memories.changed") + " " }), QM.timeEl(m.updated_at_ms, "date")) : null,
          QM.sourceName(m.source) ? QM.sourceTag(m.source) : null])),
      el("div.memory-statement", { text: String(m.statement || "") }),
      aboutLine(m),
      quotes.length ? quoteBlock(quotes[0]) : wordsRemoved(m, "p.small.muted"),
      otherLines(m),
      (quotes.length > 1 || m.superseded_by) ? el("div.memory-more",
        quotes.length > 1 ? el("span", { text: tn("memories.more_quotes", quotes.length - 1) }) : null,
        m.superseded_by ? el("span.link", { text: t("memories.replaced") }) : null) : null);
    return el("div.mt-card", memoryCheck(m), card);
  }

  function exportJson() {
    if (!s.items.length) { QM.toast("info", t("memories.export_empty")); return; }
    var doc = { exported_at: new Date(QM.dateNow()).toISOString(), user_id: QM.state.user, status: s.filter,
      complete: !s.cursor, memories: s.items };
    QM.download("quotemem-" + safeName(QM.state.user) + "-" + new Date(QM.dateNow()).toISOString().slice(0, 10) + ".json",
      JSON.stringify(doc, null, 2));
    QM.toast("ok", tn("memories.exported", s.items.length),
      QM.sample ? t("sample.export") : s.cursor ? t("memories.export_partial") : null);
  }

  /* Ask memory ---------------------------------------------------------------- */
  var askGeneration = 0;
  function clearAsk() {
    askGeneration++;
    if (dom.askResults) { QM.clear(dom.askResults); dom.askBtn.disabled = false; }
  }
  function ask() {
    var q = dom.askInput.value.trim();
    if (!q || !QM.state.user) { return; }
    var box = QM.clear(dom.askResults);
    var generation = ++askGeneration;
    box.appendChild(QM.skeletonLines(3));
    dom.askBtn.disabled = true;
    var gen = QM.state.memoryGen, user = QM.state.user;
    QM.api.search(user, q, 10).then(function (data) {
      if (generation !== askGeneration) { return; }
      dom.askBtn.disabled = false;
      if (gen !== QM.state.memoryGen || user !== QM.state.user) { return; }
      renderHits(q, Array.isArray(data.data) ? data.data : [], data.keyword_only === true);
    }, function (error) {
      if (generation !== askGeneration) { return; }
      dom.askBtn.disabled = false;
      if (gen !== QM.state.memoryGen || user !== QM.state.user) { return; }
      QM.clear(box);
      box.appendChild(el("div.note.note-danger", icon("alert"), el("span", { text: QM.describeError(error) })));
    });
  }

  function renderHits(q, hits, byWords) {
    var box = QM.clear(dom.askResults);
    box.appendChild(el("div.ask-head", el("span", { text: tn("ask.results", hits.length, { q: q }) }),
      el("span.spacer"), el("button.link-btn", { type: "button", on: { click: function () { clearAsk(); dom.askInput.value = ""; dom.askInput.focus(); } } },
        el("span", { text: t("common.clear") }))));
    if (byWords) { box.appendChild(el("p.small.muted", { text: t("ask.by_words") })); }
    if (!hits.length) {
      box.appendChild(el("div.note", icon("info"), el("span", { text: t(byWords ? "ask.none_by_words" : "ask.none") })));
      return;
    }
    var max = hits.reduce(function (acc, h) { return typeof h.score === "number" && h.score > acc ? h.score : acc; }, 0);
    hits.forEach(function (hit, i) {
      var p = parseHit(hit);
      var score = typeof hit.score === "number" ? hit.score : null;
      var fill = el("div.meter-fill");
      if (score !== null && max > 0) { fill.style.setProperty("--w", Math.max(4, Math.round(score / max * 100)) + "%"); }
      var scoreRow = score !== null ? el("div.hit-score", el("div.meter", fill), el("span", { text: t("ask.score", { score: score.toFixed(3) }) })) : null;
      var body;
      if (p.kind === "memory") {
        body = el("div", el("div.hit-top", el("div.hit-statement", { text: p.statement }), statusChip(p.status)),
          p.quotes.length ? quoteBlock(p.quotes[0]) : null, scoreRow);
      } else if (p.kind === "message") {
        body = el("div", el("div.hit-top", el("div.hit-statement.muted", { text: t("ask.message." + (QM.i18n.has("ask.message." + p.role) ? p.role : "other")) +
          (p.waits ? " · " + t("ask.waits") : "") })),
          quoteBlock({ text: p.text, role: p.role, when_text: p.when }),
          QM.openSource && !p.waits && typeof hit.id === "string" ? el("div.hit-open", icon("quote", "icon-sm"), el("span", { text: t("source.open_message") })) : null,
          scoreRow);
      } else {
        body = el("div", el("div.hit-statement", { text: p.text }), scoreRow);
      }
      /* A message hit opens its conversation in the original text (views-source.js). */
      var opens = typeof hit.id === "string" && (p.kind === "memory" || p.kind === "message" && QM.openSource && !p.waits);
      var row = el("div.hit" + (opens ? ".clickable" : ""), el("div.hit-rank", { text: "#" + (i + 1) }), body);
      if (opens) {
        if (p.kind === "memory" && QM.memoryPhotos) { body.firstChild.appendChild(QM.memoryPhotos.badge(hit.id)); }
        row.setAttribute("tabindex", "0");
        row.setAttribute("role", "button");
        if (p.kind === "message") { row.setAttribute("title", t("source.open_message")); }
        var open = p.kind === "message" ? function () { QM.openSource({ evidence_id: hit.id }); }
          : function () { QM.openMemory(hit.id, { statement: p.statement, status: p.status }); };
        row.addEventListener("click", open);
        row.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
      }
      box.appendChild(row);
    });
  }

  /* The memory's neighbourhood (api/neighbourhood) ------------------------------------------ */
  /* The drawer's small picture of the memory: the memory in the middle, its subjects around it,
     and the memories said in the same message, changing it or sharing a subject. At most NB_MAX
     nodes (the memory and up to NB_SUBJECTS subjects among them); the rest is "+N more". SVG, no
     WebGL; keyboards and screen readers get the same nodes as a list. */
  var NB_MAX = 25, NB_SUBJECTS = 6;
  var NB_W = 360, NB_H = 232;
  var NB_KINDS = ["message", "change", "subject"];
  var NB_LABEL = 14;  /* characters of a subject's name the picture writes */

  /* The answer's neighbours, each once: the same message's first, then the changes, then those
     sharing a subject. */
  function nbNeighbours(nb, selfId) {
    var seen = {}, out = [];
    seen[selfId] = true;
    [["message", nb && nb.same_message], ["change", nb && nb.changes], ["subject", nb && nb.same_subject]].forEach(function (pair) {
      listOf(pair[1]).forEach(function (m) {
        if (!m || typeof m.memory_id !== "string" || !m.memory_id || seen[m.memory_id]) { return; }
        seen[m.memory_id] = true;
        out.push({ id: m.memory_id, kind: pair[0], statement: typeof m.statement === "string" ? m.statement : "",
          status: typeof m.status === "string" ? m.status : null,
          relation: typeof m.relation === "string" ? m.relation : null,
          subjects: listOf(m.subject_ids).filter(function (x) { return typeof x === "string"; }) });
      });
    });
    return out;
  }
  /* The memory's subjects, each once, the user's own named as everywhere else ("You"). */
  function nbSubjects(nb) {
    var seen = {};
    return listOf(nb && nb.subjects).filter(function (x) {
      if (!x || typeof x.subject_id !== "string" || !x.subject_id || seen[x.subject_id]) { return false; }
      seen[x.subject_id] = true;
      return true;
    }).map(function (x) {
      var user = x.subject_id === "user" || x.kind === "user";
      return { id: x.subject_id, user: user,
        name: user ? t("etype.user") : typeof x.name === "string" && x.name ? x.name : labelOf("etype.", x.kind || "other") };
    });
  }
  /* Where each node stands: the memory in the middle, the subjects on an inner ring, the
     neighbours on an outer one (from the top, clockwise: the same message's, the changes, then
     those sharing a subject, grouped by the subject they hang from: a named one before the
     user's own), each subject turned towards its own group. */
  function nbLayout(subjects, items) {
    var cx = NB_W / 2, cy = NB_H / 2;
    var shownSubjects = subjects.slice(0, NB_SUBJECTS);
    var shown = items.slice(0, Math.max(0, NB_MAX - 1 - shownSubjects.length));
    var index = {};
    shownSubjects.forEach(function (sub, i) { index[sub.id] = i; });
    function home(item) {
      var known = item.subjects.filter(function (id) { return Object.prototype.hasOwnProperty.call(index, id); });
      var named = known.filter(function (id) { return !shownSubjects[index[id]].user; });
      return named.length ? index[named[0]] : known.length ? index[known[0]] : shownSubjects.length;
    }
    var direct = shown.filter(function (item) { return item.kind !== "subject"; });
    var shared = shown.filter(function (item) { return item.kind === "subject"; })
      .map(function (item, i) { return { item: item, home: home(item), i: i }; })
      .sort(function (a, b) { return a.home - b.home || a.i - b.i; });
    var ordered = direct.map(function (item) { return { item: item, home: -1 }; }).concat(shared), n = ordered.length;
    var placed = ordered.map(function (x, i) {
      var a = -Math.PI / 2 + 2 * Math.PI * (i + 0.5) / Math.max(n, 1);
      var sub = x.home >= 0 && x.home < shownSubjects.length ? shownSubjects[x.home].id : null;
      return { item: x.item, home: sub, a: a, x: cx + 148 * Math.cos(a), y: cy + 92 * Math.sin(a) };
    });
    var k = shownSubjects.length;
    var angles = shownSubjects.map(function (sub, j) {
      var sx = 0, sy = 0;
      placed.forEach(function (p) {
        if (p.home === sub.id) { sx += Math.cos(p.a); sy += Math.sin(p.a); }
      });
      return sx * sx + sy * sy > 1e-6 ? Math.atan2(sy, sx) : Math.PI / 2 + 2 * Math.PI * j / Math.max(k, 1);
    });
    /* Keep subjects apart: a few passes push each away from its nearest neighbour on the ring. */
    var gap = Math.min(2 * Math.PI / Math.max(k, 1), 0.95);
    for (var pass = 0; pass < 8 && k > 1; pass++) {
      for (var p1 = 0; p1 < k; p1++) {
        for (var p2 = 0; p2 < k; p2++) {
          if (p1 === p2) { continue; }
          var d = Math.atan2(Math.sin(angles[p1] - angles[p2]), Math.cos(angles[p1] - angles[p2]));
          if (Math.abs(d) < gap) { angles[p1] += (d >= 0 ? 1 : -1) * (gap - Math.abs(d)) / 2; }
        }
      }
    }
    var subjectsAt = shownSubjects.map(function (sub, j) {
      var a = angles[j];
      return { sub: sub, a: a, x: cx + 74 * Math.cos(a), y: cy + 46 * Math.sin(a) };
    });
    return { cx: cx, cy: cy, subjects: subjectsAt, items: placed,
      more: items.length - shown.length + subjects.length - shownSubjects.length };
  }
  function nbKindLabel(kind) { return t("nb.kind." + kind); }
  function nbShort(text) { return text.length > NB_LABEL ? text.slice(0, NB_LABEL - 1) + "…" : text; }
  function nbLine(x1, y1, x2, y2, cls) {
    return QM.svg("line", { x1: x1.toFixed(1), y1: y1.toFixed(1), x2: x2.toFixed(1), y2: y2.toFixed(1), "class": cls });
  }
  /* A neighbour's mark: a dot for the same message, a diamond for a change, a ring for a shared
     subject (the legend shows the same three). */
  function nbShape(kind, x, y, r) {
    if (kind === "change") {
      return QM.svg("path", { d: "M" + x.toFixed(1) + " " + (y - r - 1).toFixed(1) + "l" + (r + 1) + " " + (r + 1) +
        "l-" + (r + 1) + " " + (r + 1) + "l-" + (r + 1) + " -" + (r + 1) + "z", "class": "nb-shape" });
    }
    return QM.svg("circle", { cx: x.toFixed(1), cy: y.toFixed(1), r: kind === "subject" ? r - 1.5 : r, "class": "nb-shape" });
  }
  function nbText(x, y, text, cls, anchor) {
    var node = QM.svg("text", { x: x.toFixed(1), y: y.toFixed(1), "class": cls, "text-anchor": anchor || "middle" });
    node.textContent = text;
    return node;
  }
  /* The picture. Pointing at a neighbour names it; a click opens it (the list below does the same
     for a keyboard). */
  function nbPicture(layout, open, more) {
    var root = QM.svg("svg", { viewBox: "0 0 " + NB_W + " " + NB_H, "class": "nb-graph", "aria-hidden": "true", focusable: "false" });
    var edges = QM.svg("g", { "class": "nb-edges" }), nodes = QM.svg("g", { "class": "nb-nodes" });
    root.appendChild(edges);
    root.appendChild(nodes);
    var at = {};
    layout.subjects.forEach(function (p) {
      at[p.sub.id] = p;
      edges.appendChild(nbLine(layout.cx, layout.cy, p.x, p.y, "nb-e nb-e-about"));
    });
    layout.items.forEach(function (p) {
      var item = p.item;
      if (p.home && at[p.home]) {
        edges.appendChild(nbLine(at[p.home].x, at[p.home].y, p.x, p.y, "nb-e nb-e-subject"));
      } else {
        edges.appendChild(nbLine(layout.cx, layout.cy, p.x, p.y, "nb-e nb-e-" + item.kind));
      }
      var g = QM.svg("g", { "class": "nb-node nb-k-" + item.kind + (item.status === "past" ? " is-past" : ""), "data-memory": item.id });
      g.appendChild(nbShape(item.kind, p.x, p.y, 7));
      g.addEventListener("click", function () { open(item); });
      QM.tip(g, item.statement || item.id, nbKindLabel(item.kind) + (item.relation ? " · " + labelOf("link.", item.relation) : ""));
      nodes.appendChild(g);
    });
    layout.subjects.forEach(function (p) {
      var g = QM.svg("g", { "class": "nb-subject" + (p.sub.user ? " is-user" : "") });
      var dot = QM.svg("circle", { cx: p.x.toFixed(1), cy: p.y.toFixed(1), r: 6.5 });
      var hue = hueOf(p.sub.id);
      if (hue && dot.style) { dot.style.setProperty("--nb-hue", hue); g.setAttribute("class", "nb-subject has-hue"); }
      g.appendChild(dot);
      var below = p.y >= layout.cy;
      g.appendChild(nbText(p.x, p.y + (below ? 19 : -11), nbShort(p.sub.name), "nb-name"));
      nodes.appendChild(g);
    });
    var self = QM.svg("g", { "class": "nb-self" });
    self.appendChild(QM.svg("circle", { cx: layout.cx, cy: layout.cy, r: 15, "class": "nb-ring" }));
    self.appendChild(QM.svg("circle", { cx: layout.cx, cy: layout.cy, r: 10, "class": "nb-dot" }));
    nodes.appendChild(self);
    if (layout.more > 0) {
      var plus = nbText(NB_W - 4, NB_H - 6, t("nb.more", { n: layout.more }), "nb-more" + (more ? " is-link" : ""), "end");
      if (more) { plus.addEventListener("click", more); }
      nodes.appendChild(plus);
    }
    return root;
  }
  /* The legend: one swatch per kind of node the picture shows. */
  function nbSwatch(kind) {
    var root = QM.svg("svg", { viewBox: "0 0 28 14", "class": "nb-swatch", "aria-hidden": "true", focusable: "false" });
    if (kind === "self") {
      root.appendChild(QM.svg("circle", { cx: 14, cy: 7, r: 5, "class": "nb-self-dot" }));
      return root;
    }
    if (kind === "about") {
      root.appendChild(QM.svg("circle", { cx: 14, cy: 7, r: 4.5, "class": "nb-subject-dot" }));
      return root;
    }
    root.appendChild(nbLine(1, 7, 20, 7, "nb-e nb-e-" + kind));
    var g = QM.svg("g", { "class": "nb-node nb-k-" + kind });
    g.appendChild(nbShape(kind, 21, 7, 4.5));
    root.appendChild(g);
    return root;
  }
  function nbLegend(layout) {
    var kinds = ["self"].concat(layout.subjects.length ? ["about"] : [], NB_KINDS.filter(function (kind) {
      return layout.items.some(function (p) { return p.item.kind === kind; });
    }));
    return el("ul.nb-legend", kinds.map(function (kind) {
      return el("li", nbSwatch(kind), el("span", { text: kind === "self" ? t("nb.this") : kind === "about" ? t("nb.subject") : nbKindLabel(kind) }));
    }));
  }
  /* A neighbour as a row of the drawer: its status (or how it changes this memory) and statement. */
  function nbRow(item, open, subjectNames) {
    var chip = item.kind === "change" && item.relation ? QM.chip(labelOf("link.", item.relation), "hl") : statusChip(item.status);
    var note = item.kind === "subject" && subjectNames ? subjectNames(item) : "";
    return el("button.mem-link.nb-row", { type: "button", "data-memory": item.id, on: { click: function () { open(item); } } }, chip,
      el("span.mem-link-text", note ? el("span.mem-link-kind", { text: note }) : null, el("span", { text: item.statement || item.id })),
      icon("chevron", "icon-sm"));
  }
  /* The picture's nodes as a list, for a keyboard or a screen reader. */
  function nbList(layout, open, more) {
    var names = {};
    layout.subjects.forEach(function (p) { names[p.sub.id] = p.sub.name; });
    function shares(item) {
      var named = item.subjects.filter(function (id) { return names[id]; }).map(function (id) { return names[id]; });
      return named.length ? t("nb.shares", { names: named.join(", ") }) : "";
    }
    var box = el("details.nb-list", el("summary", { text: t("nb.as_list") }));
    if (layout.subjects.length) {
      box.appendChild(el("p.nb-list-subjects", { text: t("nb.subjects", { names: layout.subjects.map(function (p) { return p.sub.name; }).join(", ") }) }));
    }
    NB_KINDS.forEach(function (kind) {
      var rows = layout.items.filter(function (p) { return p.item.kind === kind; });
      if (!rows.length) { return; }
      box.appendChild(el("div.nb-list-group", el("h4", { text: nbKindLabel(kind) }),
        el("div.links", rows.map(function (p) { return nbRow(p.item, open, shares); }))));
    });
    if (layout.more > 0) {
      box.appendChild(more ? el("button.link-btn.nb-more-btn", { type: "button", on: { click: more } },
        icon("universe", "icon-sm"), el("span", { text: t("nb.more_open", { n: layout.more }) }))
        : el("p.muted.small", { text: t("nb.more", { n: layout.more }) }));
    }
    return box;
  }

  /* "Open the universe here": the memory universe over this page in a frame, this memory
     selected (as the universe page frames its assistant, universe/assist.js), with a close
     button, Esc (in the frame too) and a link to the page itself. Focus goes back to the control
     that opened it. Full screen at 760 px or narrower (app.css).
     This page refuses to be framed, so the framed page's links back to it (its List tab, its
     brand, "Open in the table", its sign-in link) are not followed in the frame: the page asks
     (CONSOLE_LINK, universe/data.js), and the frame closes and this page follows the link,
     one to this page only. The drawer the frame opened over (under) closes with it: the link
     opens what it names ("Open in the table": that memory's drawer, the same memory's too), so
     the page never shows two drawers. */
  var CONSOLE_LINK = "quotemem.console.link";
  function openUniverseHere(memoryId, from, under) {
    var href = "universe/#view=universe&sel=m:" + encodeURIComponent(memoryId);
    if (from && from.focus) { from.focus(); }  /* the overlay gives focus back to what had it */
    var follow = function (event) {
      var data = event.data, home = new URL("./", location.href).href;
      if (event.source !== frame.contentWindow || event.origin !== location.origin) { return; }
      if (!data || data.type !== CONSOLE_LINK || typeof data.href !== "string") { return; }
      var rest = data.href.indexOf(home) === 0 ? data.href.slice(home.length) : null;
      if (rest === null || !(rest === "" || rest.charAt(0) === "#")) { return; }
      dialog.close();
      if (under) { under.close(); }
      location.assign(data.href);
    };
    var dialog = QM.dialog({ title: t("memories.show_universe"), wide: true,
      onClose: function () { window.removeEventListener("message", follow); } });
    window.addEventListener("message", follow);
    dialog.panel.classList.add("dialog-frame");
    dialog.backdrop.classList.add("backdrop-frame");
    var frame = el("iframe.nb-frame", { src: href, title: t("nb.frame") });
    frame.addEventListener("load", function () {
      /* Esc pressed inside the frame (same origin) closes it too, before the page's own keys. */
      try {
        frame.contentWindow.addEventListener("keydown", function (e) {
          if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); dialog.close(); }
        }, true);
      } catch (e) { /* a page of another origin: the close button and Esc outside still work */ }
    });
    dialog.body.appendChild(frame);
    var page = el("a.link-btn.nb-page", { href: href }, icon("universe", "icon-sm"), el("span", { text: t("nb.new_page") }));
    page.addEventListener("click", function () { dialog.close(); });
    dialog.footer.appendChild(page);
    return dialog;
  }
  QM.openUniverseHere = openUniverseHere;

  /* What stands open over the page after a change (an Add, a forget, a change elsewhere): the
     drawer drops what it showed and reads its memory again; a plan to forget that waits for its
     confirmation is no longer the one that would be carried out. */
  var drawerLive = null, planLive = null, watching = false;
  function watchChanges() {
    if (watching) { return; }
    watching = true;
    if (QM.on) {
      QM.on("memories-changed", function () {
        if (drawerLive) { drawerLive(); }
        if (planLive) { planLive(); }
      });
    }
  }
  QM.neighbourhoodLayout = { layout: nbLayout, neighbours: nbNeighbours, subjects: nbSubjects, max: NB_MAX };

  /* The memory drawer ------------------------------------------------------------- */
  var CHANGE_TONE = { retract: "danger", correct: "warn", correct_history: "warn", privacy_erase: "danger", privacy_requote: "warn" };
  var CHANGE_ICON = { create: "plus", update: "refresh", correct: "pencil", retract: "close", add_support: "quote",
    supplement: "plus", correct_history: "history", privacy_requote: "eraser", privacy_erase: "eraser" };

  /* The node with the statement of a memory a drawer names: from the page's rows, else its id
     until the statement is read, one read for all that are named in a turn. An answer read
     before a change is dropped; a memory that is not listed keeps its id. */
  var unread = null;
  function namedMemory(id) {
    var known = keptRow(id);
    var node = el("span", { text: String(known && known.statement || id) });
    if (known || !QM.state.user) { return node; }
    if (!unread) {
      var named = unread = {}, gen = QM.state.memoryGen || 0, user = QM.state.user;
      setTimeout(function () {
        unread = null;
        var ids = Object.keys(named).slice(0, 100);
        QM.api.memories({ user_id: user, status: "all", memory_ids: ids, limit: ids.length }).then(function (data) {
          if (gen !== (QM.state.memoryGen || 0) || user !== QM.state.user) { return; }
          var cache = QM.state.memoryCache;
          listOf(data && data.memories).forEach(function (m) {
            cache[m.memory_id] = m;
            listOf(named[m.memory_id]).forEach(function (n) { n.textContent = String(m.statement || m.memory_id); });
          });
        }, function () { /* the ids stay */ });
      }, 0);
    }
    (unread[id] = unread[id] || []).push(node);
    return node;
  }

  /* options.onClose runs when the drawer closes. */
  QM.openMemory = function (memoryId, hint, options) {
    var closed = false, leave = null;
    var entry = QM.drawer({ labelId: "drawer-title", onClose: function () {
      closed = true;
      leave();
      if (options && options.onClose) { options.onClose(); }
    } });
    aboutMemory(memoryId, keptRow(memoryId) || hint || {});
    /* A change may have forgotten the memory, or words that the drawer shows. The read by its id
       alone waits for this turn's listeners. */
    function again() {
      leave();
      QM.clear(entry.panel);
      setTimeout(function () {
        if (closed) { return; }
        leave = drawMemory(entry, memoryId, null, again);
        if (document.activeElement === document.body) { entry.panel.focus({ preventScroll: true }); }
      }, 0);
    }
    watchChanges();
    leave = drawMemory(entry, memoryId, hint, again);
  };

  /* The row of a memory that the page has read since the last change, or null. */
  function keptRow(id) { return QM.state.memoryCache[id] || null; }

  /* The assistant talks about the memory of the open drawer, named as the drawer shows it. */
  function aboutMemory(id, memory) {
    if (QM.assistSelect) { QM.assistSelect({ memory_id: id, label: memory.statement || null, said_ms: QM.assistSaidMs(memory) }); }
  }

  /* Draws the memory in the drawer, from its listed row, else from what the page that opened it
     knew (`hint`) or from its id alone, and returns what ends its reads. A change draws it anew
     (`again`); a memory that is gone closes the drawer. */
  function drawMemory(entry, memoryId, hint, again) {
    var user = QM.state.user;
    var labelId = "drawer-title";
    var closed = false;
    /* The drawer's reads of its memory, History and Why (reads) and the neighbourhood
       (nbReads): cancelled when it closes, and when a forget of its memory is confirmed (their
       answer could only be that the memory is gone, or that the service is busy erasing it).
       While that forget runs (forgetting) a change reads nothing; when it does not finish, the
       drawer reads all three again. */
    var reads = null, nbReads = null, forgetting = false;
    function leave() {
      closed = true;
      if (reads) { reads.abort(); }
      if (nbReads) { nbReads.abort(); }
      if (drawerLive === changed) { drawerLive = null; }
    }
    function changed() { if (forgetting) { readNeighbourhood(); } else { again(); } }
    /* Its fields and links come from the listed row alone: a hint may be older than a change. */
    var listed = keptRow(memoryId), memory = listed || hint || {};
    var fields = listed && Array.isArray(listed.subjects) ? listed : null;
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
        QM.openForget({ memory_id: memoryId, statement: memory.statement,
          onConfirm: stopReads, onKept: readAgain },
        function () { entry.close(); });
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
    /* The drawer's links: the memory universe over this page (not on a phone, which has no
       universe), then each other section's control (QM.memoryDrawerHooks): each hook gets the
       memory and returns a node or null. */
    var universeHere = QM.phone ? null : el("button.link-btn.drawer-universe", { type: "button", "aria-haspopup": "dialog",
      on: { click: function () { openUniverseHere(memoryId, universeHere, entry); } } },
      icon("universe", "icon-sm"), el("span", { text: t("memories.universe_here") }));
    var actions = el("div.drawer-actions", universeHere);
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
    else { quoteList.appendChild(wordsRemoved(memory, "p.small.muted") || QM.skeletonLines(2)); }
    body.appendChild(quotes);
    if (!QM.phone && QM.memoryPhotos) { body.appendChild(QM.memoryPhotos.panel(memoryId)); }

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
      linkList.appendChild(el("button.mem-link", { type: "button", on: { click: function () {
        entry.close(); QM.openMemory(id);
      } } }, relation ? QM.chip(labelOf("relation.", relation), "hl") : null,
        el("span.mem-link-text", el("span.mem-link-kind", { text: t(kindKey) }),
          typeof statementText === "string" && statementText ? el("span", { text: statementText }) : namedMemory(id)),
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
      listedRow(user, memoryId).then(function (row) {
        if (closed || gen !== (QM.state.memoryGen || 0) || user !== QM.state.user) { return; }
        if (!row || !Array.isArray(row.subjects)) { return; }
        QM.state.memoryCache[memoryId] = row;
        /* The header and the actions follow the listed row: a hint (Original text, Ask) names
           no kind and may hold fewer quotes. */
        memory = Object.assign({}, memory, { status: row.status, kind: row.kind, quotes: row.quotes,
          statement: row.statement || memory.statement });
        aboutMemory(memoryId, memory);
        statement.textContent = String(memory.statement || "");
        QM.clear(chips);
        [statusChip(row.status), kindChip(row.kind)].forEach(function (chip) { if (chip) { chips.appendChild(chip); } });
        fieldSections(row).forEach(function (section) { fieldSlot.appendChild(section); });
        linksOf(row).forEach(function (l) { addLink("link." + l.kind, l.memory_id, l.statement, l.relation); });
      }, function () { /* the drawer stays as it is without the fields */ });
    }

    /* The neighbourhood: the other memories of the same message, then the picture (hidden while
       there is nothing to show). An answer read before a change or for a drawer already closed
       is dropped. */
    var siblings = el("section.drawer-section.nb-siblings", { hidden: true },
      el("h3", icon("quote"), el("span", { text: t("nb.same_message") })));
    var siblingList = el("div.links");
    siblings.appendChild(siblingList);
    var near = el("section.drawer-section.nb-near", { hidden: true },
      el("h3", icon("universe"), el("span", { text: t("nb.title") })));
    var nearBody = el("div.nb-body");
    near.appendChild(nearBody);
    body.appendChild(siblings);
    body.appendChild(near);
    var nbRead = 0;
    function openNeighbour(item) {
      entry.close();
      QM.openMemory(item.id, { statement: item.statement, status: item.status });
    }
    function drawNeighbourhood(nb) {
      var items = nbNeighbours(nb, memoryId);
      items.filter(function (item) { return item.kind === "message"; }).forEach(function (item) {
        siblingList.appendChild(nbRow(item, openNeighbour));
      });
      siblings.hidden = !siblingList.children.length;
      var subjects = nbSubjects(nb);
      if (!items.length) { return; }
      var layout = nbLayout(subjects, items);
      var more = QM.phone ? null : function () { openUniverseHere(memoryId, universeHere, entry); };
      nearBody.appendChild(nbPicture(layout, openNeighbour, more));
      nearBody.appendChild(nbLegend(layout));
      nearBody.appendChild(nbList(layout, openNeighbour, more));
      near.hidden = false;
    }
    function readNeighbourhood() {
      var read = ++nbRead;
      if (nbReads) { nbReads.abort(); nbReads = null; }
      siblings.hidden = true;
      near.hidden = true;
      QM.clear(siblingList);
      QM.clear(nearBody);
      if (closed || forgetting || !user || !QM.api.neighbourhood) { return; }
      setTimeout(function () {
        if (closed || forgetting || read !== nbRead) { return; }
        var gen = QM.state.memoryGen || 0;
        nbReads = new AbortController();
        var signal = nbReads.signal;
        QM.api.neighbourhood(user, memoryId, signal).then(function (doc) {
          if (signal.aborted || closed || read !== nbRead || gen !== (QM.state.memoryGen || 0) || user !== QM.state.user) { return; }
          if (!doc || doc.memory_id !== memoryId) { return; }
          drawNeighbourhood(doc);
        }, function (error) {
          /* A memory forgotten meanwhile (404) has no neighbourhood: nothing to show, as for a
             read a change, a forget of this memory or a closed drawer cancelled or left
             behind. Any other failure says so. */
          if (signal.aborted || closed || read !== nbRead || (error && error.status === 404)) { return; }
          QM.clear(nearBody).appendChild(el("div.note.note-danger", icon("alert"),
            el("span", { text: QM.describeError(error) })));
          near.hidden = false;
        });
      }, 0);
    }
    drawerLive = changed;
    readNeighbourhood();

    var history = el("section.drawer-section", el("h3", icon("history"), el("span", { text: t("drawer.history") })), QM.skeletonLines(3));
    var why = el("section.drawer-section", el("h3", icon("why"), el("span", { text: t("drawer.why") })), QM.skeletonLines(3));
    body.appendChild(history);
    body.appendChild(why);
    loadReads();

    /* A forget of this memory is confirmed: no read of it may answer about it. */
    function stopReads() {
      forgetting = true;
      if (reads) { reads.abort(); }
      readNeighbourhood();
    }
    /* That forget did not finish: the memory may still be there. */
    function readAgain() {
      forgetting = false;
      loadReads();
      readNeighbourhood();
    }

    function loadReads() {
      if (closed) { return; }
      if (reads) {
        [history, why].forEach(function (section) {
          var h = section.firstChild;
          QM.clear(section);
          section.appendChild(h);
          section.appendChild(QM.skeletonLines(3));
        });
      }
      reads = new AbortController();
      var signal = reads.signal;
      QM.api.history(user, memoryId, signal).then(function (doc) {
        if (signal.aborted) { return; }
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
          quoteList.appendChild(wordsRemoved(headVersion, "p.small.muted") || el("p.muted.small", { text: t("drawer.no_quotes") }));
        }
        if (!memory.superseded_by && Array.isArray(data.successors) && data.successors.length) {
          data.successors.forEach(function (link) { if (link && link.memory_id) { addLink("link.superseded_by", link.memory_id, null, link.relation); } });
        }
        renderHistory(history, entries, memoryId, data.completeness, entry);
      }, function (error) {
        if (signal.aborted) { return; }
        if (error && error.code === "memory_not_found") {
          entry.close();
          QM.toast("info", t("drawer.gone"));
          return;
        }
        sectionError(history, "drawer.history", error);
        if (!knownSource) { sourceRow.hidden = true; }
        if (!(Array.isArray(memory.quotes) && memory.quotes.length)) { QM.clear(quoteList); }
      });
      QM.api.provenance(user, memoryId, signal).then(function (doc) {
        if (!signal.aborted) { renderWhy(why, doc, entry, memoryId); }
      }, function (error) { if (!signal.aborted) { sectionError(why, "drawer.why", error); } });
    }
    return leave;
  }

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
     and why, and its importance and keywords. */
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
      ["fields.quotes_from", quotedFrom(m)],
      ["fields.trust_tier", labelOf("trust.", m.trust)],
      ["fields.origin", labelOf("origin.", m.origin)],
      ["fields.activation", labelOf("activation.", m.activation)],
      ["fields.last_confirmed", confirmed],
      ["fields.versions", finite(m.versions) !== null ? tn("fields.n_versions", m.versions) : ""],
    ]);
    if (trustGrid) { trust.appendChild(trustGrid); out.push(trust); }
    var sens = fieldSection("lock", "drawer.sensitivity");
    var classes = QM.sensitiveClasses(m).map(function (c) {
      return labelOf("sens.", c);
    }).join(" · ");
    sens.appendChild(fieldGrid([
      ["fields.security", labelOf("security.", m.security_level) || t("security.internal")],
      ["fields.classes", classes || t("fields.not_sensitive")],
      ["fields.basis", classes ? basisText(m) : ""],
    ]));
    out.push(sens);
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
            other ? el("button.link-btn.tiny", { type: "button", on: { click: function () { entry.close(); QM.openMemory(v.memory_id); } } },
              el("span", { text: t("drawer.earlier_memory") }), icon("chevron", "icon-sm")) : null),
          el("div.tl-statement", { text: v.redacted ? t("drawer.redacted") : String(v.statement || "") }),
          Array.isArray(v.quotes) && v.quotes.length ? el("div.tl-quotes", v.quotes.map(quoteBlock)) : wordsRemoved(v, "div.tl-quotes.small.muted"),
          source ? QM.sourceRow("div.tl-source", source) : null));
      list.appendChild(item);
    });
    section.appendChild(list);
    if (completeness === "truncated") { section.appendChild(el("p.muted.tiny", { text: t("drawer.truncated") })); }
  }

  /* How the reason of a review without a model begins (quotemem.ingestion.lean_judge). */
  var LOCAL_REVIEW = "Lean local review: ";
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
      if (verdict.reason && verdict.reason.indexOf(LOCAL_REVIEW) === 0) {
        section.appendChild(el("p.muted.small", { text: t("why.no_judge") }));
      } else if (verdict.reason) {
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
          box.appendChild(el("button.mem-link", { type: "button", on: { click: function () { entry.close(); QM.openMemory(r.memory_id); } } },
            relation, el("span.mem-link-text", namedMemory(r.memory_id)), icon("chevron", "icon-sm")));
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
    /* Diary attachments also use this helper. Held items are never photo targets. */
    if (QM.held && QM.held.isHeld(it)) { return { named: false, own: [], others: [] }; }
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

  /* What a forget's answer says happened, read against the memories it was asked to forget
     (targets: its plan's targets, the selected rows, the one memory) and the plan's targets that
     also say something else (bundled: forgotten whole, as the plan showed "forget.bundled").
     state is one of:
     - "done": verified, nothing left;
     - "whole": a bundled target was taken whole now and nothing is left: verified, or the
       service's own outcome for that loss, {memory_id: target, outcome: "taken_whole"} (the
       forget owner's distinct outcome; the reader trusts it once it is sent);
     - "whole_check": a bundled target was taken whole now, and the answer also has a
       left_readable outcome with no memory id (or the leftover marker beside a bundle, a
       "plan" remain of kind "unchecked"). Until the service sends taken_whole, its answer for
       a bundled take carries that same null-id left_readable whether or not something is
       really still readable, so the console cannot tell the two apart and says both;
     - "partly": anything else left (another remain, a memory left readable, a possible match
       unless the account says "forgotten": the votes read it as someone else; a changed
       target), or an incomplete answer nothing above explains.
     A target is never listed as its own dependent: its "unreadable"/"forgotten" entries in
     affected are dropped; a part the answer keeps ("requoted", "reworded") stays listed.
     A plan by id is answered per memory, each with its own status and remains. */
  function forgetResult(res, targets, bundled, plan) {
    if (allAnnounced(res, plan)) { return { state: "done", ok: true, affected: [] }; }
    var ids = {};
    listOf(targets).forEach(function (id) { if (typeof id === "string" && id) { ids[id] = true; } });
    var outcomes = listOf(res && res.outcomes), remains = listOf(res && res.remains);
    var affected = listOf(res && res.affected).filter(function (a) {
      return a && !(ids[a.memory_id] === true && a.effect !== "requoted" && a.effect !== "reworded");
    });
    var kept = {};
    affected.forEach(function (a) { if (a.effect === "requoted" || a.effect === "reworded") { kept[a.memory_id] = true; } });
    function takenNow(id) {
      return outcomes.some(function (o) { return o && o.memory_id === id && (o.outcome === "verified" || o.outcome === "taken_whole"); });
    }
    var own = remains.filter(function (r) {
      return r && r.kind === "bundled" && r.surface === "memory_head" && ids[r.row_ref] === true;
    });
    var markers = remains.filter(function (r) { return r && r.surface === "plan" && r.kind === "unchecked"; });
    var others = remains.length - own.length - markers.length;
    var said = outcomes.filter(function (o) { return o && o.outcome === "taken_whole" && ids[o.memory_id] === true; });
    var whole = {};
    said.map(function (o) { return o.memory_id; }).concat(own.map(function (r) { return r.row_ref; }), listOf(bundled))
      .forEach(function (id) { if (ids[id] === true && takenNow(id) && !kept[id]) { whole[id] = true; } });
    var wholeTaken = Object.keys(whole).length > 0;
    var nullLeft = outcomes.some(function (o) {
      return o && o.outcome === "left_readable" && !o.memory_id && !listOf(o.possible_matches).length;
    });
    var complete = !!(res && res.account && res.account.state === "forgotten");
    var hardLeft = outcomes.some(function (o) {
      return o && (o.outcome === "changed" || !complete && o.outcome === "left_readable" && (o.memory_id || listOf(o.possible_matches).length));
    });
    var status = res && res.status, state;
    if (hardLeft || others > 0) { state = "partly"; }
    else if (nullLeft || markers.length) { state = wholeTaken ? "whole_check" : "partly"; }
    else if (wholeTaken && (status === "verified" || status === "incomplete" && (own.length || said.length))) { state = "whole"; }
    else { state = status === "verified" ? "done" : "partly"; }
    return { state: state, ok: state === "done" || state === "whole", affected: affected };
  }
  QM.forgetResult = forgetResult;

  /* Whether what one memory's answer still names are only memories that the plan said would be
     forgotten with it. The service names each as "bundled" (taken whole, it said something else
     too) and counts the answer as incomplete, but they are gone, as shown before the consent. */
  function announcedOnly(left, plan) {
    var said = {};
    listOf(plan && plan.affected).forEach(function (a) { if (a && a.effect === "forgotten") { said[a.memory_id] = true; } });
    return listOf(left).every(function (r) {
      return r && r.kind === "bundled" && r.surface === "memory_head" && said[r.row_ref] === true;
    });
  }
  function gone(outcome, plan) {
    return outcome.status === "verified" ||
      outcome.status === "incomplete" && listOf(outcome.remains).length > 0 && announcedOnly(outcome.remains, plan);
  }
  function allAnnounced(res, plan) {
    var outcomes = listOf(res && res.outcomes);
    return res && res.status === "incomplete" && outcomes.length > 0 && announcedOnly(res.remains, plan) &&
      outcomes.every(function (o) { return o && gone(o, plan); });
  }

  /* Reads the statements of an Add's memories through the console's own reads: one page of the
     newest memories (where what the Add wrote is), then the history of each memory not on it.
     Ids only come from the Add's report; a memory that is gone reads as null. */
  function memoryReader(user, items) {
    var found = {}, waits = {}, gen = QM.state.memoryGen;
    var named = items.some(function (it) { var m = itemMemories(it); return m.own.length || m.others.length; });
    var listed = named ? QM.api.memories({ user_id: user, status: "all", limit: 50 }).then(function (data) {
      (data && Array.isArray(data.memories) ? data.memories : []).forEach(function (m) {
        if (!m || !m.memory_id) { return; }
        found[m.memory_id] = m;
        if (gen === QM.state.memoryGen) { QM.state.memoryCache[m.memory_id] = m; }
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

  /* What an Add's answer is called, and whether it is only an ordinary one: with a hold or a
     forget in it the review count changes too. */
  function addTitle(res) {
    var agent = (res && res.agent) || {}, outcome = (res && res.outcome) || {};
    var formal = (outcome.added || 0) + (outcome.corrected || 0) + (outcome.supplemented || 0);
    if (agent.status === "deleted") { return "add.r_deleted"; }
    if (agent.status === "partial") { return formal ? "add.r_partial" : "add.r_none_stored"; }
    return formal ? "add.r_stored" : "add.r_nothing_new";
  }
  function ordinaryAdd(res) {
    var agent = (res && res.agent) || {};
    return !listOf(agent.items).some(QM.held.isHeld) && !listOf(agent.forgets).length;
  }

  /* Each change of an Add (QM.adds) is shown in one place: the dialog that follows it, else one
     notice, which stays while there is something to look at. */
  function sayAdd(add) {
    var plain = !!add.answer && !add.diary && add.answer.agent && add.answer.agent.status === "stored" && ordinaryAdd(add.answer);
    var key = add.answer ? addTitle(add.answer) : add.done ? (add.saved ? "add.unfinished" : "add.refused")
      : add.saved ? "add.r_pending" : add.error ? "add.unsent" : "add.sending";
    if (add.notice && add.said === key) { return; }
    if (add.notice) { add.notice(); add.notice = null; }
    if (add.done && !add.answer && !add.error) { return; }
    add.said = key;
    var words = add.body.text.length > 80 ? add.body.text.slice(0, 80) + "…" : add.body.text;
    add.notice = QM.toast(plain ? "ok" : add.done && add.error ? "error" : "info", t(key), words,
      plain ? null : { text: t("add.show"), run: function () { add.notice = null; QM.openAdd("", { add: add }); } });
  }
  QM.followAdds = function () {
    QM.api.on("add", function (add) {
      if (add.view) { add.view(); } else { sayAdd(add); }
      if (add.answer) {
        QM.emit("memories-changed", { skipHeldRead: ordinaryAdd(add.answer) });
        QM.refreshOverview();
        /* Erased elsewhere: what is written next names the erasure. */
        if (addTitle(add.answer) === "add.r_deleted") { QM.loadUsers().then(null, function () { return null; }); }
      }
    });
    QM.api.on("ready", QM.adds.resume);
  };

  /* options.add: an Add already sent, to follow or to show its answer. */
  QM.openAdd = function (prefill, options) {
    if (!options?.add && QM.demo?.needsChat(function () { QM.openAdd(prefill, options); })) {
      return;
    }
    options = options || {};
    var add = options.add || null;
    var user = add ? add.user : QM.state.user;
    if (!user) { QM.toast("info", t("memories.no_user")); return; }
    /* A one-user service: the apps save under its user, and an Add for another user, unless it is
       a dataset, is sent only after the viewer presses Remember a second time, below a line that
       names both users. */
    var defaultUser = QM.state.defaultUser;
    var other = !QM.state.multiUser && !!defaultUser && user !== defaultUser && QM.datasetOf(user) === null;
    var confirmed = false;
    var review = null;
    function closeReview() { if (review) { review.close(); review = null; } }
    var tick = null;
    /* The Add goes on without this dialog. */
    function leave() {
      clearInterval(tick);
      if (add) { add.view = null; sayAdd(add); add = null; }
    }
    var d = QM.dialog({ onClose: function () { closeReview(); leave(); },
      title: t(options.correction ? "add.title_correct" : "add.title"), icon: options.correction ? "pencil" : "plus" });
    var area = el("textarea.textarea", { maxlength: "20000", autofocus: true, placeholder: t("add.placeholder"), "aria-label": t("add.title") });
    area.value = prefill || "";
    var submit = el("button.btn.btn-primary", { type: "button", on: { click: send } }, icon("check"), el("span", { text: t("add.submit") }));
    var errorBox = el("div");
    var diary = null;
    area.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); send(); }
    });

    /* The words to send. They stay, and cannot be sent again, until the service has them. */
    function form() {
      closeReview();
      submit.disabled = area.readOnly = !!add;
      QM.clear(d.body); QM.clear(d.footer);
      d.body.appendChild(el("p.lead", { text: QM.tUser("add.lead", user) }));
      if (QM.sample) {
        d.body.appendChild(el("div.note.note-hl", icon("info"),
          el("span", { text: t("sample.manual") })));
      }
      d.body.appendChild(el("p.small", el("strong", { text: QM.tUser("add.target", user) + " " }), el("span", { text: QM.userName(user) }),
        user === defaultUser ? el("span.muted", { text: " · " + t("user.default") }) : null));
      if (options.correction) {
        d.body.appendChild(el("div.note.note-hl", icon("quote"), el("div",
          el("div", { text: t("add.correct_explain") }),
          options.statement ? el("div.small.section-gap", el("strong", { text: t("add.correcting") + " " }), el("span", { text: String(options.statement) })) : null)));
      }
      if (!QM.phone && !options.correction && QM.diaryFields) {
        diary = diary || QM.diaryFields(area);
        d.body.appendChild(diary.root);
      } else { d.body.appendChild(area); }
      d.body.appendChild(el("p.field-hint", { text: t("add.hint") }));
      if (!options.correction && QM.importButton && !QM.phone) {
        d.body.appendChild(el("p.field-hint", { text: t("add.whole_chats") + " " },
          QM.importButton("button.link-btn", function () { if (!area.value.trim()) { d.close(); } })));
      }
      d.body.appendChild(errorBox);
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t(add ? "common.close" : "common.cancel") })));
      d.footer.appendChild(submit);
      if (add) { return; }
      setTimeout(function () {
        area.focus();
        area.setSelectionRange(area.value.length, area.value.length);
      }, 30);
    }

    function send() {
      if (add) { return; }
      var text = area.value.trim();
      if (!text || (options.correction && text === t("add.correction_prefix").trim())) { area.focus(); return; }
      var dated = diary && diary.enabled.checked;
      if (dated && !diary.date.reportValidity()) { return; }
      if (other && !confirmed) {
        confirmed = true;
        QM.clear(errorBox).appendChild(el("div.note.note-hl", icon("alert"),
          el("span", { text: t("add.other_user", { user: QM.userName(user), "default": QM.userName(defaultUser) }) })));
        return;
      }
      add = QM.adds.send(user, text, dated ? diary.date.value : null);
      if (dated) { add.diary = diary; }
      add.view = follow;
      follow();
    }

    /* Show the Add this dialog follows, at each of its changes until its final answer. */
    function follow() {
      var sent = add;
      clearInterval(tick);
      if (sent.done) {
        add = sent.view = null;
        if (sent.answer) { result(sent); } else if (sent.error) { refused(sent); } else { d.close(); }
      } else if (sent.saved) { processing(sent); } else { sending(sent); }
      d.hold();
    }

    function note(tone, text, more) {
      QM.clear(errorBox).appendChild(el("div.note" + tone, icon("alert"), el("div", el("div", { text: text }), more)));
    }

    /* What an Add that is sent again by itself waits for. */
    function whyWaiting(error) {
      return error.code === "provider_unavailable" ? t("add.provider_busy") : QM.describeError(error);
    }

    function sending(sent) {
      form();
      if (!sent.error) {
        QM.clear(errorBox).appendChild(el("div.note", { role: "status" }, el("span.spinner"), el("span", { text: t("add.sending") })));
        return;
      }
      note(".note-hl", t(sent.kept ? "add.unsent_line" : "add.unsent_here"), el("div.small.section-gap", el("div", { text: whyWaiting(sent.error) }),
        el("button.btn.btn-ghost.btn-sm", { type: "button", text: t("add.stop"), on: { click: function () {
          add = sent.view = null;
          QM.adds.stop(sent);
          form();
          note(".note-hl", t("add.stopped"));
        } } })));
    }

    function processing(sent) {
      QM.clear(d.body); QM.clear(d.footer);
      var waited = el("span.countdown");
      function count() { waited.textContent = Math.max(0, Math.round((Date.now() - sent.at) / 1000)) + " s"; }
      count();
      tick = setInterval(count, 1000);
      d.body.appendChild(el("div.progress", { role: "status" }, el("span.spinner"),
        el("div.progress-title", { text: t("add.r_pending") }),
        el("div.progress-line", { text: t("add.r_pending_line") }),
        sent.error && sent.error.code !== "delivery_busy" ? el("div.progress-line", { text: whyWaiting(sent.error) }) : null,
        el("div.progress-bar"), el("div.tiny.muted", waited)));
      ends();
    }

    function refused(sent) {
      area.value = sent.body.text;
      form();
      note(".note-danger", t(sent.saved ? "add.unfinished" : "add.refused"), el("div.small", { text: QM.describeError(sent.error) }));
    }

    function ends() {
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () {
        leave(); area.value = ""; diary = null; options = {}; d.title.textContent = t("add.title"); QM.clear(errorBox); form();
      } } }, el("span", { text: t("add.another") })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", autofocus: true, on: { click: function () { d.close(); } } }, el("span", { text: t("common.done") })));
      d.footer.lastChild.focus();
    }

    function result(sent) {
      var res = sent.answer;
      QM.clear(d.body); QM.clear(d.footer); QM.clear(errorBox);
      var agent = res.agent || null;
      var outcome = res.outcome || {};
      var items = agent && Array.isArray(agent.items) ? agent.items : null;
      var held = items ? items.filter(QM.held.isHeld) : [];
      var unread = agent && agent.waiting;
      var formal = (outcome.added || 0) + (outcome.corrected || 0) + (outcome.supplemented || 0);
      var tone = agent && agent.status === "partial" ? "warn" : formal ? "ok" : "neutral";
      if (!held.length || formal || unread) {
        d.body.appendChild(el("div.result-head",
          el("div.result-badge" + (tone === "warn" ? ".warn" : ""), icon(tone === "warn" ? "alert" : tone === "ok" ? "check" : "info")),
          el("div", el("div.result-title", { text: t(addTitle(res)) }),
            unread ? el("div.small", { text: t("add.r_unread", { why: QM.faultText([unread.why]) }) }) : null,
            (unread || agent && agent.status === "deleted") && !Object.keys(outcome).some(function (k) { return outcome[k] > 0; }) ? null
              : el("div.small.muted", { text: addSummary(outcome) }))));
      }
      var list = el("div.items");
      if (items && items.length) {
        var ordinary = items.filter(function (it) { return !QM.held.isHeld(it); });
        var read = memoryReader(user, ordinary), facts = factReader(user, res);
        ordinary.forEach(function (it) { list.appendChild(itemRow(it, read, facts)); });
        if (held.length) { review = QM.held.review(d, user, held); }
      } else {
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
          el("div", { text: QM.forgetReport(f) }),
          f.request ? el("div.small", { text: "“" + String(f.request) + "”" }) : null)));
        var still = stillMentioned(f, function () { d.close(); });
        if (still) { d.body.appendChild(still); }
        if (QM.memoryPhotos) { QM.memoryPhotos.report(d.body, f); }
      });
      ends();
      if (review) { review.focus(); }
      if (sent.diary) { sent.diary.attach(user, res, d.body); }
      else if (sent.body.diary_date) { d.body.appendChild(el("p.note.note-hl", { role: "status", text: t("diary.skipped") })); }
      diary = null;
    }

    if (!add) { form(); return; }
    area.value = add.body.text;
    add.view = follow;
    follow();
  };

  /* Forget ----------------------------------------------------------------------- */
  /* Prepare checks every revision from the list against the same store snapshot. */
  async function selectedPlan(user, ids, deleting) {
    var changed = ids.filter(function (row) { return !row.expected_revision_id; });
    if (changed.length) {
      throw new QM.ApiError(409, "revision_changed", "", {
        memory_ids: changed.map(function (row) { return row.memory_id; })
      });
    }
    if (deleting) {
      var deletion = await QM.api.forgetPrepare({ user_id: user, delete_sources: ids });
      var binding = deletion && deletion.confirmation;
      var pins = listOf(binding && binding.delete_sources), targets = listOf(binding && binding.targets);
      if (pins.length !== ids.length || !ids.every(function (entry, i) {
        return pins[i].memory_id === entry.memory_id && pins[i].expected_revision_id === entry.expected_revision_id &&
          targets.some(function (m) { return m.memory_id === entry.memory_id && m.expected_revision_id === entry.expected_revision_id; });
      })) { throw new Error(t("delete.unavailable")); }
      return deletion;
    }
    var plan = await QM.api.forgetPrepare({ user_id: user, memory_ids: ids });
    var selected = listOf(plan.selected), pinned = listOf(plan.confirmation && plan.confirmation.memory_ids);
    if (selected.length !== ids.length || pinned.length !== ids.length || !ids.every(function (entry, index) {
      var shown = selected[index], confirmed = pinned[index];
      return shown.statement && shown.memory_id === entry.memory_id && shown.revision_id === entry.expected_revision_id &&
        confirmed.memory_id === entry.memory_id && confirmed.expected_revision_id === entry.expected_revision_id;
    })) { throw new Error(t("memories.plan_missing")); }
    return plan;
  }

  function selectedName(rows, id) {
    var index = rows.findIndex(function (row) { return row.memory_id === id; });
    return index < 0 ? shortId(id) : t("memories.numbered", { n: index + 1, id: shortId(id) });
  }

  function changedSelection(dialog, user, rows, ids) {
    dialog.body.appendChild(el("p.note.note-danger", { role: "alert", text: t("memories.changed_selection") }));
    var items = new Map();
    rows.forEach(function (row) {
      if (ids.indexOf(row.memory_id) < 0) { return; }
      var item = el("div.item-body", { text: selectedName(rows, row.memory_id) });
      dialog.body.appendChild(el("div.item", item));
      items.set(row.memory_id, item);
    });
    dialog.footer.appendChild(el("button.btn.btn-primary", { type: "button", text: t("memories.refresh"),
      on: { click: function () { dialog.close(); QM.emit("memories-changed"); dom.text.focus(); } } }));
    dialog.footer.lastChild.focus();
    /* The old statement may already be gone. Name only what List still shows. */
    if (!items.size) { return; }
    QM.api.memories({ user_id: user, status: "all", memory_ids: Array.from(items.keys()), limit: items.size })
      .then(function (data) {
        if (selectionDialog !== dialog || user !== QM.state.user) { return; }
        listOf(data.memories).forEach(function (m) {
          if (items.has(m.memory_id)) { items.get(m.memory_id).appendChild(el("div.item-sub", { text: m.statement })); }
        });
      }, function () { /* The preview numbers and short ids still identify the changed rows. */ });
  }

  function selectionReceipt(dialog, rows, res, plan) {
    var list = el("div.items.mt-verdicts"), verified = 0;
    var outcomes = new Map();
    listOf(res.outcomes).forEach(function (o) { outcomes.set(o.memory_id, gone(o, plan) ? "verified" : o.status); });
    rows.forEach(function (row) {
      var ok = outcomes.get(row.memory_id) === "verified";
      if (ok) { verified++; }
      list.appendChild(el("div.item", el("span.item-icon." + (ok ? "ok" : "warn"), icon(ok ? "check" : "alert")),
        el("div.item-body", { text: selectedName(rows, row.memory_id) + " · " + t(ok ? "forget.done" : "forget.incomplete") })));
    });
    dialog.body.appendChild(el("p.small.mt-totals", { role: "status",
      text: t("memories.verified_total", { n: verified, total: rows.length }) }));
    dialog.body.appendChild(list);
  }

  /* An unavailable listing leaves IDs to retry, without words or actions. */
  function mentionIds(ids) {
    return ids.map(function (id) { return { memory_id: id }; });
  }

  async function listedMentions(user, ids) {
    var gen = QM.state.memoryGen;
    try {
      var page = await QM.api.memories({
        user_id: user, status: "all", memory_ids: ids, limit: ids.length
      });
      if (user !== QM.state.user || QM.state.ended || gen !== QM.state.memoryGen ||
          !Array.isArray(page.memories)) { return mentionIds(ids); }
      var found = new Map();
      page.memories.forEach(function (m) { if (m) { found.set(m.memory_id, m); } });
      return ids.map(function (id) { return found.get(id); }).filter(Boolean);
    } catch (_) { return mentionIds(ids); }
  }

  /* A second forget can also account for others from the first result, even by count. */
  function unreportedMentions(ids, asked, confirmation, res) {
    var account = res.account || {};
    var told = new Set(asked.concat(listOf(confirmation && confirmation.reword),
      listOf(account.gone), listOf(account.reworded)));
    listOf(res.affected).concat(listOf(res.outcomes), listOf(res.still_mentions))
      .forEach(function (m) { if (m) { told.add(m.memory_id); } });
    var heads = listOf(account.left).concat(listOf(account.kept)).filter(function (r) {
      return r && r.surface === "memory_head" && r.row_ref;
    });
    if (res.still_mentions_more && !heads.length) { return []; }
    heads.forEach(function (r) { told.add(r.row_ref); });
    return ids.filter(function (id) { return !told.has(id); });
  }

  /* Each mention opens by ID and can be forgotten with its own plan. */
  function stillMentioned(answer, close) {
    var user = QM.state.user, gen = QM.state.memoryGen;
    var mentions = QM.forgetMentions(answer);
    var rows = mentions.rows.filter(function (m) {
      return typeof m.statement === "string" && m.statement.trim();
    });
    var more = mentions.note ? el("p.small.muted", { text: mentions.note }) : null;
    if (!rows.length) { return more; }
    var picking = false;
    async function forgetToo(m) {
      if (picking || user !== QM.state.user || QM.state.ended) { return; }
      picking = true;
      if (gen !== QM.state.memoryGen) {
        var now = await listedMentions(user, [m.memory_id]);
        if (!box.isConnected || user !== QM.state.user || QM.state.ended) { return; }
        m = QM.forgetMentions({ still_mentions: now }).rows[0];
      }
      close();
      if (!m || !m.statement) { QM.toast("info", t("memories.changed_selection")); return; }
      QM.openForget({ memory_id: m.memory_id, statement: m.statement,
        still: mentions.rows.map(function (row) { return row.memory_id; }) });
    }
    var box = el("div.forget-still", el("div.group-title", { text: t("forget.still") }),
      el("p.small.muted", { text: t("forget.still_line") }),
      el("div.items", rows.map(function (m) {
        return el("div.item", el("span.item-icon.ink", icon("info")),
          el("button.item-mem.forget-still-open", { type: "button", on: { click: function () {
            close();
            if (user === QM.state.user && !QM.state.ended) { QM.openMemory(m.memory_id); }
          } } },
            el("span.item-mem-text", { text: m.statement }), icon("chevron", "icon-sm")),
          el("button.btn.btn-ghost.btn-sm", { type: "button",
            "aria-label": t("forget.too_named", { statement: m.statement }),
            on: { click: function () { forgetToo(m); } } }, el("span", { text: t("forget.too") })));
      })), more);
    return box;
  }

  /* How a forget ended: "done", "whole", "whole_check" or "partly" (forgetResult), or
     "unfinished". The head names it in data-forgot, with its line, how far its search got, the
     ids of what still mentions it and no text of it, so the memory universe can show it again
     (showForgotten) after it loads itself anew. */
  function forgotHead(state, answer) {
    var rest = state === "partly" && answer ? restOf(answer) : null;
    var ok = state === "done" || state === "whole", whole = state === "whole" || state === "whole_check";
    var title = whole ? "forget.whole_title" : ok ? "forget.done" : state === "unfinished" ? "forget.unfinished" : "forget.incomplete";
    var line = answer && answer.line ? answer.line : state === "whole_check" ? "forget.whole_check_line" : ok ? "forget.done_line"
      : QM.forgetReason(answer) ? QM.forgetReason(answer) : state === "unfinished" ? "forget.unfinished_line" : rest ? "forget.rest_" + rest : "forget.incomplete_line";
    var account = answer && answer.account, mentions = QM.forgetMentions(answer);
    var said = { state: state, line: line, search: account && account.search,
      unplaced: account && account.unplaced, outcome: account && account.state,
      still: mentions.rows.map(function (m) { return m.memory_id; }).filter(Boolean),
      more: mentions.more };
    return el("div.result-head", { role: state === "unfinished" ? "status" : null, "data-forgot": JSON.stringify(said) },
      el("div.result-badge" + (ok ? "" : ".warn"), icon(ok ? "check" : "alert")),
      el("div", el("div.result-title", { text: t(title) }),
        el("div.small.muted", { text: t(line) }), searchLine(answer)));
  }
  function searchLine(answer) {
    var text = QM.forgetSearch(answer);
    return text ? el("div.small.muted", { text: text }) : null;
  }
  /* What is left besides the plan's targets, all of which are gone (QM.forgetRest), or null.
     Memories count only when the answer names them, as the line points to their list. An outcome
     left_readable without a memory id is the check's word for that same rest. */
  function restOf(res) {
    var rest = QM.forgetRest(res);
    var targets = listOf(res.outcomes).filter(function (o) {
      return !o || o.outcome !== "left_readable" || o.memory_id || listOf(o.possible_matches).length;
    });
    var gone = targets.length ? targets.every(function (o) {
      return o && (o.outcome === "verified" || o.outcome === "taken_whole");
    }) : res.receipt && res.receipt.status === "verified";
    if (!gone || !rest) { return null; }
    return rest === "messages" || QM.forgetMentions(res).rows.length ? rest : null;
  }
  QM.showForgotten = function (kept) {
    var said = JSON.parse(kept), user = QM.state.user;
    var answer = { still_mentions_more: said.more,
      line: said.line,
      account: { search: said.search, unplaced: said.unplaced, state: said.outcome } };
    var d = QM.dialog({ title: t("forget.title"), icon: "eraser", tone: "danger", wide: true });
    d.footer.appendChild(el("button.btn.btn-primary", { type: "button", autofocus: true,
      on: { click: function () { d.close(); } } }, el("span", { text: t("common.done") })));
    function show(rows) {
      if (!d.body.isConnected || user !== QM.state.user || QM.state.ended) { return; }
      answer.still_mentions = rows;
      QM.clear(d.body).appendChild(forgotHead(said.state, answer));
      var still = stillMentioned(answer, function () { d.close(); });
      if (still) { d.body.appendChild(still); }
      if (said.state !== "unfinished") {
        d.body.appendChild(el("p.tiny.muted", { text: t("forget.not_covered") }));
      }
    }
    show(mentionIds(said.still));
    if (said.still.length) { listedMentions(user, said.still).then(show); }
  };

  QM.openDelete = function (target) {
    if (!target || (!target.conversation && !listOf(target.memory_ids).length)) { return; }
    return openRemoval(target, null, true);
  };
  QM.openForget = function (target, onForgotten) {
    if (!target && QM.demo?.needsChat(function () { QM.openForget(target, onForgotten); })) {
      return;
    }
    return openRemoval(target, onForgotten, false);
  };

  function openRemoval(target, onForgotten, deleting) {
    var user = QM.state.user;
    if (!user) { QM.toast("info", t("memories.no_user")); return; }
    var byId = !!(target && target.memory_id);
    var local = byId && QM.demo?.withoutChat();
    var prepared = target && target.prepared;
    var rows = target && target.memory_ids;
    var conversation = target && target.conversation;
    var title = rows ? t("memories.forget_checked", { n: rows.length })
      : t(conversation ? "source.forget" : byId ? "forget.title_memory" : "forget.title");
    if (deleting) { title = rows ? t("memories.delete_checked", { n: rows.length }) : t("source.delete"); }
    var actionIcon = deleting ? "trash" : "eraser";
    var d = QM.dialog({ title: title, icon: actionIcon, tone: "danger", wide: true });
    watchChanges();
    var extraIds = new Set(), shared = false, closed = false;
    function current() { return !closed && d.body.isConnected && user === QM.state.user && !QM.state.ended; }
    var area = el("textarea.textarea", { maxlength: "2000", autofocus: true, placeholder: t("forget.placeholder"), "aria-label": t("forget.title"),
      on: { keydown: function (e) { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); prepare(); } } } });
    var errorBox = el("div");
    var countdown = null, revised = false;
    /* target.onConfirm runs before the first confirmation is sent, target.onKept when the
       dialog then closes without the forget having finished (the memory drawer cancels and
       reads again its reads of the memory). */
    var confirming = false, settled = false;
    /* The plan last shown: its preview names a part the answer keeps (requoted, reworded),
       which the answer itself names by id only. */
    var shownPlan = null;
    function stopCountdown() { if (countdown) { clearInterval(countdown); countdown = null; } }
    var originalClose = d.close;
    d.close = function () {
      closed = true;
      planLive = null;
      if (selectionDialog === d) { selectionDialog = null; }
      stopCountdown();
      originalClose();
      if (confirming && !settled && target && target.onKept) { confirming = false; target.onKept(); }
      if (rows && !checked.size && dom.text && !dom.root.hidden) { dom.text.focus(); }
    };

    function ask() {
      QM.clear(d.body); QM.clear(d.footer);
      d.body.appendChild(el("p.lead", { text: QM.tUser("forget.lead", user) }));
      d.body.appendChild(area);
      d.body.appendChild(el("div.note", icon("shield"), el("span", { text: t("forget.safe") })));
      d.body.appendChild(errorBox);
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.cancel") })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", on: { click: prepare } }, el("span", { text: t("forget.find") })));
      setTimeout(function () { area.focus(); }, 30);
    }

    function busy(titleKey, lineKey) {
      planLive = null;
      d.setBusy(true);
      QM.clear(d.body); QM.clear(d.footer);
      d.body.appendChild(el("div.progress", { role: "status" }, el("span.spinner"),
        el("div.progress-title", { text: t(titleKey) }), el("div.progress-line", { text: t(lineKey) }), el("div.progress-bar")));
    }

    function prepare() {
      if (rows) {
        selectionDialog = d;
        busy("forget.preparing", deleting ? "delete.checking" : "forget.preparing_line");
        selectedPlan(user, rows, deleting).then(function (plan) {
          if (selectionDialog !== d) { return; }
          d.setBusy(false);
          showPlan(plan);
        }, function (error) {
          if (selectionDialog === d) { d.setBusy(false); failed(error); }
        });
        return;
      }
      var body = { user_id: user };
      if (byId) { body.memory_id = target.memory_id; }
      else if (conversation) { body.conversation = conversation; }
      else if (prepared) { body = target.request; }
      else {
        var text = area.value.trim();
        if (!text) { area.focus(); return; }
        body.statement = text;
      }
      busy("forget.preparing", local ? "forget.local_check"
        : conversation ? "source.preparing" : "forget.preparing_line");
      QM.api.forgetPrepare(body).then(function (plan) {
        if (deleting && !current()) { return; }
        d.setBusy(false); showPlan(plan);
      }, function (error) {
        d.setBusy(false);
        if (byId || conversation || prepared) { failed(error); return; }
        refused(error);
      });
    }

    /* Each step replaces the controls, and the focused one with them: a keyboard goes on from
       `button`, with the dialog's text still at its top. */
    function goOnFrom(button) { button.focus({ preventScroll: true }); }

    /* Only the open statement dialog still has the user's original request. */
    function offerContinuation(answer) {
      var search = answer && answer.account && answer.account.search;
      if (target || deleting || !search || !search.near || !area.value.trim()) { return; }
      var button = el("button.btn.btn-secondary.continue-search", {
        type: "button", text: t("forget.continue_search"), on: { click: function () {
          if (button.disabled || !current()) { return; }
          button.disabled = true;
          revised = confirming = settled = false;
          shownPlan = null;
          prepare();
        } }
      });
      d.footer.appendChild(button);
    }

    function failed(error, line) {
      QM.clear(d.body); QM.clear(d.footer);
      if (rows && error.code === "revision_changed") {
        changedSelection(d, user, rows, listOf(error.body && error.body.memory_ids));
        return;
      }
      d.body.appendChild(el("div.note.note-danger", icon("alert"), el("span", { text: line || QM.describeError(error) })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.close") })));
      goOnFrom(d.footer.lastChild);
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

    function notOffered(plan) {
      return el("div", QM.notOffered(plan).map(function (left) {
        if (left.countOnly) { return el("p.small.muted", { text: left.statements[0] }); }
        return group(left.key, "info", "ink", left.statements.map(function (text) { return { text: text }; }));
      }));
    }

    /* Several memories fit the words: the service lists them and takes numbers as the answer
       (choose_ref is good for one). Nothing is selected before that; its plan comes next.
       Where the words name only a part of a memory, the rows are the ways to answer: one. */
    function choose(plan) {
      var boxes = [];
      var notice = QM.forgetNotice(plan);
      if (notice) { d.body.appendChild(el("p.note", { text: notice })); }
      var one = QM.forgetTakes.one(plan.choices);
      var go = el("button.btn.btn-primary", { type: "button", disabled: true, on: { click: function () {
        var numbers = boxes.filter(function (b) { return b.checked; }).map(function (b) { return b.value; });
        if (one && plan.choices[Number(numbers[0]) - 1].takes === "nothing") { d.close(); return; }
        busy("forget.preparing", "forget.preparing_line");
        QM.api.forgetPrepare({ user_id: user, statement: numbers.join(" and "), choose_ref: plan.choose_ref })
          .then(function (next) { d.setBusy(false); showPlan(next); }, refused);
      } } }, el("span", { text: t("forget.choose_go") }));
      d.body.appendChild(el("div.result-head", el("div.result-badge", icon("info")),
        el("div", el("div.result-title", { text: t(one ? "forget.takes_which" : "forget.which") }),
          el("div.small.muted", { text: t(one ? "forget.takes_line" : "forget.choose_line") }), searchLine(plan))));
      var bodies = [];
      d.body.appendChild(el("div.items", plan.choices.map(function (row) {
        var box = el("input", { type: one ? "radio" : "checkbox", name: "forget-choice", value: String(row.n), on: { change: function () {
          go.disabled = !boxes.some(function (b) { return b.checked; });
        } } });
        boxes.push(box);
        var takes = QM.forgetTakes.key(row);
        var earlier = QM.forgetTakes.earlier(plan.choices, row);
        bodies.push(el("span.item-body", takes ? el("strong", { text: t(takes) + " " }) : null, String(row.statement || ""),
          earlier ? el("div.item-sub", { text: t(earlier) }) : null));
        return el("label.item.forget-choice", box, bodies[bodies.length - 1]);
      })));
      d.body.appendChild(notOffered(plan));
      QM.tellApart(user, plan.choices, function (index, line) { bodies[index].appendChild(el("div.item-sub", { text: line })); });
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: ask } }, el("span", { text: t("forget.try_other") })));
      d.footer.appendChild(go);
      boxes[0].focus();
    }

    function refused(error) {
      d.setBusy(false);
      ask();
      QM.clear(errorBox).appendChild(el("div.note.note-danger", icon("alert"), el("span", { text: QM.describeError(error) })));
    }

    /* Each change gets a fresh preview, including the source and photo warnings.
       The client sends only ids. It never supplies a replacement statement. */
    function offerEdits(plan) {
      var pinned = plan.confirmation, boxes = [];
      function update() {
        var body = { user_id: user, reword: boxes.filter(function (box) {
          return box.checked;
        }).map(function (box) { return box.value; }) };
        if (rows) { body.memory_ids = pinned.memory_ids; }
        else { body.memory_id = pinned.memory_id; body.expected_revision_id = pinned.expected_revision_id; }
        stopCountdown();
        busy("forget.preparing", "forget.preparing_line");
        QM.api.forgetPrepare(body).then(function (next) {
          if (user !== QM.state.user || !d.body.isConnected) { return; }
          d.setBusy(false);
          showPlan(next);
        }, function (error) { d.setBusy(false); failed(error); });
      }
      d.body.appendChild(el("div.group-title", { text: t("forget.edit_also") }));
      d.body.appendChild(el("p.small.muted", { text: t("forget.edit_hint") }));
      d.body.appendChild(el("div.items", plan.edits.map(function (edit) {
        var box = el("input", { type: "checkbox", value: edit.memory_id, on: { change: update } });
        box.checked = listOf(pinned.reword).indexOf(edit.memory_id) >= 0;
        boxes.push(box);
        return el("label.item.forget-choice", box, el("span.item-body",
          el("span", { text: edit.statement }), el("div.item-sub", { text: edit.after })));
      })));
    }

    function showPlan(plan) {
      if (closed) { return; }
      QM.clear(d.body); QM.clear(d.footer);
      if (plan && plan.status === "choose" && plan.choose_ref && listOf(plan.choices).length) { choose(plan); return; }
      shownPlan = plan;
      if (plan && plan.status === "completed" && plan.receipt) { receipt(plan.receipt, null); return; }
      var summary = null;
      if (deleting) {
        var counts = plan && plan.conversation, binding = plan && plan.confirmation;
        var targets = listOf(binding && binding.targets);
        if (!current() || !binding || !binding.plan_binding || plan.status !== "confirmation_required" ||
            binding.user_id !== user || (conversation && binding.conversation !== conversation) ||
            !counts || !Number.isSafeInteger(counts.messages) || counts.messages < 1 ||
            counts.memories_forgotten !== targets.length || !Number.isSafeInteger(counts.memories_kept) ||
            counts.memories_kept < 0 || !listOf(binding.spans).length) {
          failed(new Error(t("delete.unavailable"))); return;
        }
        extraIds.clear();
        if (rows) {
          var previewed = new Set(listOf(plan.candidates).filter(function (m) {
            return m && m.target && m.statement;
          }).map(function (m) { return m.memory_id; }));
          if (!targets.every(function (m) { return m && previewed.has(m.memory_id); })) {
            failed(new Error(t("delete.unavailable"))); return;
          }
          var picked = new Set(rows.map(function (item) { return item.memory_id; }));
          targets.forEach(function (m) { if (!picked.has(m.memory_id)) { extraIds.add(m.memory_id); } });
        }
        shared = !!rows && (counts.shared || extraIds.size > 0 || counts.memories_kept > 0);
        summary = el("p.lead", { text: t(conversation ? "delete.conversation" : "delete.summary",
          { messages: tn("source.messages", counts.messages), memories: tn("source.memories", counts.memories_forgotten) }) });
        d.body.appendChild(summary);
        if (conversation && Number.isFinite(target.first) && Number.isFinite(target.last)) {
          d.body.appendChild(el("p.small.muted", { text: target.received ? t("source.added", { at: QM.absTime(target.last) })
            : QM.absTime(target.first) + (target.first === target.last ? "" : " – " + QM.absTime(target.last)) }));
        }
        if (shared) {
          d.body.appendChild(el("div.note.note-danger", { role: "alert" }, icon("alert"),
            el("span", { text: t("delete.shared") })));
        }
        if (counts.memories_kept) {
          d.body.appendChild(el("p.small", { text: tn("delete.kept", counts.memories_kept) }));
        }
        d.body.appendChild(el("p.tiny.muted", { text: t("forget.not_covered") }));
      } else if (conversation) {
        summary = QM.views.source.forgetSummary(plan && plan.conversation);
        if (!summary || !plan.confirmation || plan.status !== "confirmation_required") {
          d.body.appendChild(el("p.note.note-danger", { role: "alert", text: t("source.no_preview") }));
          d.footer.appendChild(el("button.btn.btn-secondary", { type: "button", text: t("common.close"),
            on: { click: function () { d.close(); } } }));
          goOnFrom(d.footer.lastChild);
          return;
        }
        var scope = QM.views.source.sittingLine && QM.views.source.sittingLine(target.sitting, plan.conversation.messages);
        if (scope) { d.body.appendChild(scope); }
        d.body.appendChild(summary);
      }
      if (conversation && plan.conversation.said_elsewhere > 0) {
        d.body.appendChild(el("p.small", {
          text: tn("delete.elsewhere", plan.conversation.said_elsewhere)
        }));
      }
      if (plan && plan.continuing) {
        d.body.appendChild(el("p.note", { text: t("forget.series", { total: plan.continuing }) }));
      }
      if (plan && QM.memoryPhotos) { QM.memoryPhotos.report(d.body, plan); }
      var mentions = QM.forgetMentions(plan);
      if (mentions.note) { d.body.appendChild(el("p.small.muted", { text: mentions.note })); }
      if (!plan || plan.status === "nothing_matched" || !plan.confirmation) {
        var notice = plan && QM.forgetNotice(plan);
        var which = plan && plan.status === "which_one";
        var none = plan && plan.status === "nothing_matched" && !notice && !plan.earlier;
        var why = none && QM.forgetReason(plan), stays = none && QM.forgetStays(plan);
        /* The service's own question is the title. The general one above it would ask twice. */
        var asks = which && /[?\uff1f]$/.test(notice);
        d.body.appendChild(el("div.result-head", el("div.result-badge", icon("info")),
          el("div", el("div.result-title", { text: asks ? notice : which ? t("forget.which") : none ? t(why ? "forget.nothing_done" : "forget.nothing")
            : plan ? QM.forgetReport(plan) : t("forget.unfinished") }),
          which && !asks || none ? el("div.small.muted", { text: [notice || t(which ? "forget.which_line" : why || "forget.nothing_line"), stays && t(stays)].filter(Boolean).join(" ") }) : null,
          which || none ? searchLine(plan) : null)));
        var looked = Array.isArray(plan && plan.candidates) ? plan.candidates : [];
        var g = group("forget.looked_at", "check", "ink", looked.map(function (c) { return { text: String(c.statement || ""), sub: roleText(c.role) }; }));
        if (g) { d.body.appendChild(g); }
        if (plan && plan.earlier && plan.earlier.in_chat === "forgotten" && (which || notice)) {
          d.body.appendChild(el("div.note.note-hl", icon("info"), el("span", { text: t("forget.earlier_in_chat") })));
        }
        var closeOnly = byId || prepared;
        if (plan && plan.status === "nothing_matched") { offerContinuation(plan); }
        d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { if (closeOnly) { d.close(); } else { ask(); } } } }, el("span", { text: t(closeOnly ? "common.close" : "forget.try_other") })));
        goOnFrom(d.footer.lastChild);
        return;
      }
      var goes = [], extra = [], sentences = [], affected = [], stays = [];
      mentions.rows.forEach(function (m) {
        stays.push({ text: m.statement, sub: t("forget.mentions_detail") });
      });
      if (byId) {
        goes.push({ text: String(target.statement || t("forget.this_memory")) });
      }
      /* A plan by id names what goes in `selected`: for ticked rows, a numbered answer, and
         words that are exactly one memory's. The single memory of `byId` is named above. */
      var selected = !byId && !conversation && Array.isArray(plan.selected);
      if (selected) {
        plan.selected.forEach(function (m) {
          goes.push({ text: m.statement, sub: rows ? selectedName(rows, m.memory_id) : null });
        });
      }
      var affectedIds = {};
      (Array.isArray(plan.affected) ? plan.affected : []).forEach(function (a) { affectedIds[a.memory_id] = true; });
      (Array.isArray(plan.candidates) ? plan.candidates : []).forEach(function (c) {
        if (!c.target && affectedIds[c.memory_id]) { return; }
        if (c.target) { (extraIds.has(c.memory_id) ? extra : goes).push({ text: String(c.statement || ""), sub: c.bundled ? t("forget.bundled") : null }); }
        else { stays.push({ text: String(c.statement || ""), sub: c.excluded ? t("forget.excluded")
          : c.role === "same_fact" ? t("forget.maybe_meant") : roleText(c.role) }); }
      });
      (!conversation && Array.isArray(plan.spans) ? plan.spans : []).forEach(function (sp) { if (selected || sp.target) { sentences.push({ text: String(sp.text || ""), quote: true }); } });
      (Array.isArray(plan.affected) ? plan.affected : []).forEach(function (a) {
        if (a.effect === "requoted") {
          stays.push({ text: String(a.statement || t("forget.kept_part")), sub: t(conversation ? "source.requoted" : "effect.requoted") });
          return;
        }
        var known = keptRow(a.memory_id);
        var text = a.statement || (!rows && !conversation && known && known.statement) || t("forget.related");
        affected.push({ text: String(text), sub: t("effect." + (a.effect || "unreadable")) });
      });
      if (!conversation && !deleting) { d.body.appendChild(el("p.lead", { text: t("forget.plan_lead") })); }
      [group("delete.extra", "trash", "danger", extra),
        group(deleting ? "delete.goes" : "forget.goes", actionIcon, "danger", goes), group("forget.withheld", "quote", "warn", sentences),
        group("forget.affected", "alert", "warn", affected), group("forget.stays", "check", "ok", stays)]
        .forEach(function (g) { if (g) { d.body.appendChild(g); } });
      if ((rows || byId) && listOf(plan.edits).length) { offerEdits(plan); }
      if (!conversation && !deleting) {
        var note = plan.confirmation.local_only ? "forget.local_only" : "forget.tombstone";
        d.body.appendChild(el("div.note", icon("lock"), el("span", { text: t(note) })));
      }
      var left = el("span.countdown");
      var expires = QM.toMs(plan.expires_at);
      var confirm = el("button.btn.btn-danger", { type: "button", on: { click: function () {
        if (deleting && (confirm.disabled || !current() || shownPlan !== plan ||
            (expires && expires <= QM.now()) || (rows && selectionDialog !== d))) { return; }
        confirm.disabled = true;
        doConfirm(plan.confirmation);
      } } }, icon(actionIcon), el("span", { text: t(!deleting ? "forget.confirm" :
        shared ? "delete.confirm_all" : "delete.confirm") }));
      if (expires) {
        var update = function () {
          var secs = Math.max(0, Math.round((expires - QM.now()) / 1000));
          left.textContent = t("forget.expires", { time: QM.duration((secs > 60 ? Math.ceil(secs / 60) * 60 : secs) * 1000) });
          if (secs <= 0) { stopCountdown(); confirm.disabled = true; left.textContent = t("forget.expired"); }
        };
        update();
        countdown = setInterval(update, 1000);
        d.body.appendChild(el("p.tiny.muted", left));
      }
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.cancel") })));
      d.footer.appendChild(confirm);
      d.body.scrollTop = 0;
      goOnFrom(d.footer.firstChild);
      confirm.classList.add("media-confirm");
      confirm.disabled = true;
      /* media.js has disabled the confirmation: a plan made before a change is not confirmed. */
      planLive = function () {
        var focused = document.activeElement === confirm;
        var again = el("button.btn.btn-primary", { type: "button", on: { click: prepare } }, el("span", { text: t("forget.plan_again") }));
        planLive = null;
        stopCountdown();
        QM.clear(left);
        d.footer.replaceChild(again, confirm);
        d.body.insertBefore(el("p.note.note-hl", { role: "status", text: t("forget.plan_old") }), d.body.firstChild);
        d.body.scrollTop = 0;
        if (focused) { goOnFrom(again); }
      };
      function unavailable() {
        if (!confirm.isConnected) { return; }
        d.body.appendChild(el("p.note.note-danger", { text: t("media.check_failed") }));
      }
      if (QM.memoryPhotos) {
        QM.memoryPhotos.warning(plan).then(function (warning) {
          if (!confirm.isConnected || user !== QM.state.user) { return; }
          if (warning) { d.body.insertBefore(warning, summary ? summary.nextSibling : d.body.firstChild); }
          if (revised) {
            d.body.insertBefore(el("p.note.note-hl", { role: "status", text: t("media.updated") }), summary ? summary.nextSibling : d.body.firstChild);
          }
          confirm.disabled = !!expires && expires - QM.now() < 500;
        }, unavailable);
      } else { unavailable(); }
    }

    /* The assistant already has a keyed preview. Keep retries bound to the same request. */
    if (prepared) {
      showPlan(prepared);
      return d;
    }

    function roleText(role) { return role && QM.i18n.has("frole." + role) ? t("frole." + role) : role ? String(role) : null; }

    function finished(verified) {
      settled = true;
      var forgotten = conversation && verified && user === QM.state.user;
      if (forgotten) {
        d.body.appendChild(el("div.note", icon("lock"), el("span", { text: t("source.reimport") })));
      }
      QM.emit("memories-changed", forgotten ? { forgottenConversation: conversation } : undefined);
      QM.refreshOverview();
      if (onForgotten) { onForgotten(); }
    }

    function doConfirm(confirmation, attempt = 0) {
      stopCountdown();
      if (!confirming && target && target.onConfirm) { confirming = true; target.onConfirm(); }
      if (!attempt) {
        if (deleting) { busy("delete.busy", "delete.working"); }
        else {
          busy("forget.confirming", confirmation.local_only
            ? "forget.local_check" : "forget.confirming_line");
        }
      }
      /* From here a change closes no plan: it may be this forget's own, and its answer is due.
         The memory universe keeps the panel open for it (universe/assist.js). */
      if (selectionDialog === d) { selectionDialog = null; }
      d.body.setAttribute("data-confirmed", "");
      QM.api.forgetConfirm(user, confirmation).then(function (res) {
        if (rows && !deleting && user === QM.state.user) {
          s.query = dom.text.value = dom.askInput.value = "";
        }
        if (res.progress) {
          d.setBusy(false);
          unfinished(res.progress);
          if (!conversation || res.progress.status === "pending") { QM.emit("memories-changed"); }
          return;
        }
        if (res.photos_pending) {
          /* Memory is committed. Finish the same request, never submit a new forget. */
          settled = true;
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
            goOnFrom(d.footer.lastChild);
          }
          return;
        }
        receipt(res, confirmation);
      }, function (error) {
        d.setBusy(false);
        /* It waits, or no answer came, or the service says so: part of it may be done. */
        var unknown = error.status === 429 || !error.status || !!error.body && error.body.maybe_done === true;
        if (deleting) {
          failed(error, unknown ? t("delete.incomplete") : null);
          QM.emit("memories-changed");
          QM.refreshOverview();
          return;
        }
        if (error.status === 422 && error.code === "operation_conflict") {
          /* The memories changed since the plan: every view reads them again first, so that no
             later look at the forget mark takes the revised plan for an old one. */
          revised = true;
          QM.emit("memories-changed");
          prepare();
          return;
        }
        if (unknown) { unfinished(null, error); return; }
        failed(error);
      });
    }

    function unfinished(progress, error) {
      if (selectionDialog === d) { selectionDialog = null; }
      if (progress) {
        var running = progress.status === "pending";
        var checked = progress.status === "verified" && progress.forgotten === progress.total;
        var line = el("p.lead", { role: "status", text: t("forget.progress", progress) });
        QM.clear(d.body).appendChild(line);
        d.body.appendChild(el("p.small.muted", { text: t(running ? "forget.running" : checked ? "forget.done" : "forget.incomplete_line") }));
        QM.clear(d.footer).appendChild(el("button.btn.btn-ghost", { type: "button", text: t("common.close"),
          on: { click: function () { d.close(); } } }));
        goOnFrom(d.footer.lastChild);
        function visible() { return line.isConnected && user === QM.state.user && !QM.state.ended; }
        function poll() {
          if (!visible()) { return; }
          QM.api.forgetProgress(user, progress.plan_binding).then(function (res) {
            if (visible()) { unfinished(res.progress); }
          }, function (error) {
            if (!visible()) { return; }
            if (error.status === 429) { setTimeout(poll, 4000); return; }
            d.footer.appendChild(el("button.btn.btn-primary", { type: "button", text: t("common.retry"),
              on: { click: function () { unfinished(progress); } } }));
          });
        }
        if (running) { setTimeout(poll, 4000); }
        else { finished(checked); }
        return;
      }
      QM.clear(d.body).appendChild(forgotHead("unfinished"));
      if (error && /^storage_/.test(error.code)) { d.body.appendChild(el("p.small", { text: t("code." + error.code) })); }
      QM.clear(d.footer).appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.close") })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", on: { click: prepare } }, el("span", { text: t("forget.go_on") })));
      goOnFrom(d.footer.lastChild);
      QM.emit("memories-changed");
      QM.refreshOverview();
    }

    /* A replay has no confirmation. Only a new write triggers a page refresh. */
    async function receipt(res, confirmation) {
      var asked = listOf(confirmation && confirmation.targets)
        .concat(listOf(confirmation && confirmation.memory_ids), listOf(rows))
        .map(function (x) { return x && x.memory_id; });
      if (byId) { asked.push(target.memory_id); }
      if (target && target.still && current()) {
        var ids = unreportedMentions(target.still, asked, confirmation, res);
        if (ids.length) {
          var gen = QM.state.memoryGen;
          var named = listOf(res.still_mentions);
          var mentions = named.concat(await listedMentions(user, ids));
          if (current() && gen !== QM.state.memoryGen) {
            var visible = named.filter(Boolean).map(function (m) { return m.memory_id; });
            mentions = await listedMentions(user, visible.concat(ids));
          }
          res = Object.assign({}, res, { still_mentions: mentions });
        }
      }
      if (confirmation) { d.setBusy(false); }
      if (target && target.still && !current()) { return; }
      var result = renderReceipt(res, confirmation, asked);
      if (confirmation) { finished(result.ok); }
    }

    function renderReceipt(res, confirmation, asked) {
      QM.clear(d.body); QM.clear(d.footer);
      var result = forgetResult(res, asked, confirmation && confirmation.bundled, shownPlan);
      if (deleting) {
        var counts = shownPlan.conversation;
        result.ok = result.ok && res.status === "verified" && res.forgotten === counts.memories_forgotten;
        d.body.appendChild(el(result.ok ? "div.note" : "div.note.note-danger", { role: "status" },
          icon(result.ok ? "check" : "alert"), el("span", { text: result.ok
            ? t("delete.done", { messages: tn("source.messages", counts.messages), memories: tn("source.memories", res.forgotten) }) : t("delete.incomplete") })));
        if (res.said_elsewhere > 0) { d.body.appendChild(el("p.small", { text: tn("delete.elsewhere", res.said_elsewhere) })); }
        if (QM.memoryPhotos) { QM.memoryPhotos.report(d.body, res); }
        d.footer.appendChild(el("button.btn.btn-primary", { type: "button", text: t("common.done"),
          on: { click: function () { d.close(); } } }));
        goOnFrom(d.footer.lastChild);
        return result;
      }
      var kept = {};
      result.affected.forEach(function (a) { if (a.effect === "requoted" || a.effect === "reworded") { kept[a.memory_id] = true; } });
      /* What a kept part now says: the answer's own statement, else the plan's preview of it
         (the service previews a kept part with what it will say, never the forgotten words),
         else a plain "the part you kept". Any other entry is named by the answer's statement
         outside a selection, else as a related memory: never by its id. */
      var previews = {};
      listOf(shownPlan && shownPlan.affected).forEach(function (a) {
        if (a && typeof a.statement === "string" && a.statement.trim() && (a.effect === "requoted" || a.effect === "reworded")) { previews[a.memory_id] = a.statement; }
      });
      function named(a, stays) {
        if (stays) { return a.statement || previews[a.memory_id] || t("forget.kept_part"); }
        return !rows && a.statement || t("forget.related");
      }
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
      if (confirmation?.local_only && result.state === "partly" &&
          listOf(res.account?.gone).includes(confirmation.memory_id) &&
          res.remains?.length && res.remains.every(r => r.kind === "unchecked")) {
        res = { ...res, line: "forget.local_result" };
      }
      d.body.appendChild(forgotHead(result.state, res));
      var list = el("div.items");
      if (rows) { selectionReceipt(d, rows, res, shownPlan); }
      else if (QM.forgetWords(res)) {
        list.appendChild(el("div.item", el("span.item-icon.warn", icon("quote")), el("div.item-body", { text: QM.forgetWords(res) })));
      } else {
        if (memories !== null) { list.appendChild(el("div.item", el("span.item-icon.danger", icon("eraser")), el("div.item-body", { text: tn("forget.n_memories", memories) }))); }
        if (sentences !== null) { list.appendChild(el("div.item", el("span.item-icon.warn", icon("quote")), el("div.item-body", { text: tn("forget.n_sentences", sentences) }))); }
        if (tombstones !== null) { list.appendChild(el("div.item", el("span.item-icon.ink", icon("lock")), el("div.item-body", { text: tn("forget.n_tombstones", tombstones) }))); }
      }
      (conversation ? [] : result.affected).forEach(function (a) {
        var stays = kept[a.memory_id] === true;
        list.appendChild(el("div.item", el("span.item-icon." + (stays ? "ok" : "warn"), icon(stays ? "check" : "alert")),
          el("div.item-body", el("div", { text: String(named(a, stays)) }), el("div.item-sub", { text: t("effect." + (a.effect || "unreadable")) }))));
      });
      if (list.childNodes.length) { d.body.appendChild(list); }
      var still = stillMentioned(res, function () { d.close(); });
      if (still) { d.body.appendChild(still); }
      if (QM.memoryPhotos) { QM.memoryPhotos.report(d.body, res); }
      if (res.account && res.account.review_pending) {
        d.body.appendChild(el("p.note", { role: "status", text: t("forget.review_pending") }));
      }
      if (res.scope_state === "maintenance_pending") { d.body.appendChild(el("div.note", icon("info"), el("span", { text: t("forget.maintenance") }))); }
      d.body.appendChild(el("p.tiny.muted", { text: t("forget.not_covered") }));
      if (res.status === "incomplete") { offerContinuation(res); }
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.done") })));
      setTimeout(function () { d.footer.lastChild.focus(); }, 30);
      return result;
    }

    if (rows || conversation) { prepare(); }
    else if (byId) {
      QM.clear(d.body);
      d.body.appendChild(el("p.lead", { text: t(local ? "forget.local_lead"
        : "forget.lead_memory") }));
      d.body.appendChild(el("div.items", el("div.item", el("span.item-icon.danger", icon("eraser")), el("div.item-body", { text: String(target.statement || t("forget.this_memory")) }))));
      d.body.appendChild(el("div.note", icon("shield"), el("span", { text: t("forget.safe") })));
      d.footer.appendChild(el("button.btn.btn-ghost", { type: "button", on: { click: function () { d.close(); } } }, el("span", { text: t("common.cancel") })));
      d.footer.appendChild(el("button.btn.btn-primary", { type: "button", autofocus: true, on: { click: prepare } }, el("span", { text: t("forget.show_plan") })));
    } else { ask(); }
  }
})();
