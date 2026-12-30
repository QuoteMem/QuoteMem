/* QuoteMem console: the memory assistant. The Memories page and a memory's drawer open it as a side
   panel; the floating button on every page (universe/assist-float.js; the viewer drags it out of
   the way) opens it as a small window, dragged by its heading. One conversation, two shapes. It
   asks the service (api/assist/stream, falling back to api/assist) and shows the answer as
   Markdown built from DOM nodes only: memory text cannot add markup. The service
   keeps no conversation; the transcript stays in this browser, per user, under the forget mark it
   was made under. It is shown only once the current mark is confirmed equal, and is cleared when
   the mark differs or cannot be read, and every stored transcript is checked when the console
   starts and after any forget, deletion or change of the privacy-data setting, so an old answer
   cannot keep on screen or at rest what the service would not show now. */
(function () {
  "use strict";
  var QM = window.QM = window.QM || {};
  var el = QM.el, icon = QM.icon, t = QM.t, tn = QM.tn;
  var NOTICE_STORE = "quotemem.console.assist.notice";
  var TRANSCRIPT_PREFIX = "quotemem.console.assist.t:";
  var MAX_TURNS = 20;
  var IDLE_MS = 90000;
  var MARK_EVERY_MS = 20000;
  var ULID = /^[0-9A-HJKMNP-TV-Z]{26}$/;
  var EXAMPLES = ["recent", "outdated", "contradict", "count"]; // with nothing selected
  var OF_MEMORY = ["that_day", "related", "source"], OF_SUBJECT = ["about", "latest", "others"], OF_SUBJECTS = ["between", "together", "each"];

  var s = { open: false, status: null, busy: false, context: null, markTimer: null,
    user: null, data: null, controller: null, verified: false, seenMark: undefined };
  var FLOAT = { w: 460, h: 780 };  // the window's size, where there is room (the universe page has the same: assist.js)
  var swept = false;
  var dom = {};
  // Only the open conversation can answer a choice. Never save it or replay it to a model.
  var choices = new WeakMap();
  // The questions that are a reply to a choice: part of its exchange.
  var replies = new WeakSet();
  var preview = null;
  var expiry = null;

  /* A forget that was confirmed keeps its dialog: its answer is shown there. */
  function dismissPreview() {
    if (preview && !preview.body.hasAttribute("data-confirmed")) {
      QM.clear(preview.body);
      preview.close();
    }
    preview = null;
  }

  /* Requests: same origin, the page key in its header, as api.js sends them. */
  function headers(json) {
    var h = { "Accept": json ? "application/json" : "text/event-stream" };
    var key = QM.api.pageKey();
    if (key) { h["x-quotemem-console"] = key; }
    h["Content-Type"] = "application/json";
    return h;
  }
  function failure(response, data) {
    var status = response.status;
    var code = data && typeof data.code === "string" ? data.code : null;
    var message = data && typeof data.message === "string" ? data.message : "";
    if (code === "phone_wait") { message = t("phone.wait", { seconds: data.seconds }); }
    if (QM.phone && status === 401) { QM.sessionEnded(); }
    return new QM.ApiError(status, code, message, data, QM.requestId(response));
  }
  function getJson(route) {
    var h = headers(true);
    delete h["Content-Type"];
    return fetch("api/" + route, { method: "GET", credentials: "same-origin", cache: "no-store", headers: h })
      .then(function (r) { return r.json().then(function (d) { if (!r.ok) { throw failure(r, d); } return d; }); },
        function () { throw new QM.ApiError(0, "network_error", ""); });
  }
  function postJson(route, body) {
    return fetch("api/" + route, { method: "POST", credentials: "same-origin", cache: "no-store",
      headers: headers(true), body: JSON.stringify(body) })
      .then(function (r) {
        return r.text().then(function (text) {
          var d = null;
          try { d = text ? JSON.parse(text) : {}; } catch (e) { d = null; }
          if (!r.ok) { throw failure(r, d); }
          return d || {};
        });
      }, function () { throw new QM.ApiError(0, "network_error", ""); });
  }

  /* The stream: data events, keepalive comments; idle after IDLE_MS without a byte. */
  function stream(body, onEvent) {
    var controller = window.AbortController ? new AbortController() : null;
    s.controller = controller;
    var started = false;
    return fetch("api/assist/stream", { method: "POST", credentials: "same-origin", cache: "no-store",
      headers: headers(false), body: JSON.stringify(body), signal: controller ? controller.signal : undefined })
      .then(function (r) {
        if (!r.ok || !r.body || !r.body.getReader) {
          return r.text().then(function (text) {
            var d = null;
            try { d = JSON.parse(text); } catch (e) { d = null; }
            var error = failure(r, d);
            error.beforeStart = r.ok;
            throw error;
          });
        }
        var request = QM.requestId(r);
        var reader = r.body.getReader();
        var decoder = new TextDecoder();
        var buffer = "";
        var timer = null;
        function arm() {
          clearTimeout(timer);
          timer = setTimeout(function () { if (controller) { controller.abort(); } }, IDLE_MS);
        }
        arm();
        function pump() {
          return reader.read().then(function (chunk) {
            arm();
            if (chunk.done) { clearTimeout(timer); return; }
            buffer += decoder.decode(chunk.value, { stream: true });
            var cut;
            while ((cut = buffer.indexOf("\n\n")) >= 0) {
              var block = buffer.slice(0, cut);
              buffer = buffer.slice(cut + 2);
              block.split("\n").forEach(function (line) {
                if (line.indexOf("data: ") !== 0) { return; }
                var event = null;
                try { event = JSON.parse(line.slice(6)); } catch (e) { event = null; }
                if (event) { if (event.type === "start") { started = true; } onEvent(event, request); }
              });
            }
            return pump();
          });
        }
        return pump();
      })
      .then(null, function (error) {
        if (!(error instanceof QM.ApiError)) {
          error = new QM.ApiError(0, controller && controller.signal.aborted ? "assistant_idle" : "network_error", "");
          error.beforeStart = !started;
        }
        throw error;
      });
  }

  /* Transcripts: per user, with the forget mark they were made under. */
  function storeKey(user) { return TRANSCRIPT_PREFIX + user; }
  function transcripts() { return QM.sample ? QMPrefs.tab : window.localStorage; }
  function load(user) {
    var data = null;
    try { data = JSON.parse(transcripts().getItem(storeKey(user)) || "null"); }
    catch (e) { data = null; }
    if (!data || typeof data !== "object" || !Array.isArray(data.turns)) { data = { mark: null, turns: [] }; }
    data.turns = whole(data.turns);
    return data;
  }
  /* The exchanges a reload can show whole: from each question to its answer. One that ended in
     something never stored (a choice, a clarification, a forget's preview) goes as a whole, so
     no question is left in the chat without its reply. */
  function whole(turns) {
    var kept = [], exchange = [];
    function end() {
      var last = exchange[exchange.length - 1];
      if (last && last.role === "assistant" && !exchange.some(function (turn) { return choices.has(turn); })) {
        kept = kept.concat(exchange);
      }
      exchange = [];
    }
    turns.forEach(function (turn) {
      if (turn && turn.role === "user" && !replies.has(turn)) { end(); }
      exchange.push(turn);
    });
    end();
    return kept;
  }
  function save() {
    if (!s.user || !s.data) { return; }
    s.data.turns = s.data.turns.slice(-MAX_TURNS * 2);
    if (QM.phone) { return; }
    var stored = { mark: s.data.mark, turns: whole(s.data.turns) };
    try { transcripts().setItem(storeKey(s.user), JSON.stringify(stored)); }
    catch (e) { /* storage may be full or off */ }
  }
  function clearTranscript(notice) {
    dismissPreview();
    if (!s.data) { return; }
    s.data.turns = [];
    save();
    renderTranscript();
    if (notice) { showNote(t("assist.cleared"), "info"); }
  }

  /* The forget mark, failing closed: the transcript shows only once the current mark equals the
     one it was made under; a different mark clears it (with a notice), and so does a check that
     fails, since a forget may be what is running. The "Talking about" statement goes the same
     way: once a mark has been seen in this panel, a different one (or a check that fails) drops
     it, since the memory it names may be the one forgotten. */
  function dropContext() {
    if (s.context) { select(null); } // the suggestions name it too
  }
  function checkMark() {
    var user = s.user;
    if (!user) { return Promise.resolve(null); }
    return postJson("graph_mark", { schema_version: 1, user_id: user }).then(function (doc) {
      var mark = doc && typeof doc.mark === "string" ? doc.mark : null;
      if (user !== s.user || !s.data) { return mark; }
      if (s.seenMark !== undefined && s.seenMark !== mark) { dropContext(); }
      s.seenMark = mark;
      if (s.data.mark !== mark) {
        var had = s.data.turns.length > 0;
        s.data.mark = mark;
        s.verified = true;
        clearTranscript(had);
      } else if (!s.verified) {
        s.verified = true;
        renderTranscript();
      }
      return mark;
    }, function () {
      if (user === s.user && s.data) {
        s.verified = true;
        if (s.seenMark !== undefined) { dropContext(); s.seenMark = undefined; }
        if (s.data.turns.length) { clearTranscript(false); }
      }
      return null;
    });
  }

  /* Every stored transcript, checked against its user's current mark: one that differs, or
     cannot be checked, is removed. Only a transcript still under the mark checked is removed,
     so one saved meanwhile under a newer mark stays. The panel says why it emptied when the
     mark has moved, as `checkMark` does. */
  function drop(user, checked, moved) {
    if (load(user).mark !== checked) { return; }
    try { transcripts().removeItem(storeKey(user)); } catch (e) { /* storage may be off */ }
    if (user === s.user) {
      var had = !!s.data && s.data.turns.length > 0;
      dismissPreview();
      s.data = { mark: null, turns: [] };
      renderTranscript();
      if (had && moved) { showNote(t("assist.cleared"), "info"); }
    }
  }
  function sweep() {
    if (QM.sample) { return; }
    if (!QM.api || !QM.api.hasKey()) { return; }
    swept = true;
    var keys = [];
    try {
      for (var i = 0; i < window.localStorage.length; i++) {
        var key = window.localStorage.key(i);
        if (key && key.indexOf(TRANSCRIPT_PREFIX) === 0) { keys.push(key); }
      }
    } catch (e) { return; }
    keys.forEach(function (key) {
      var user = key.slice(TRANSCRIPT_PREFIX.length);
      var stored = load(user);
      postJson("graph_mark", { schema_version: 1, user_id: user }).then(function (doc) {
        var mark = doc && typeof doc.mark === "string" ? doc.mark : null;
        if (mark !== stored.mark) { drop(user, stored.mark, true); }
      }, function () { drop(user, stored.mark); });
    });
  }

  /* Markdown as DOM -------------------------------------------------------------
     A memory the answer cites is drawn from what the service listed for it (statement,
     status, the day it was said on the viewer's clock, its subjects), never from the
     answer's own words. Inline it is a chip that wraps with the text; a bullet or a table
     row that is about one memory becomes a card: the statement, then the day, the subjects
     and the status. A table stays a table only when its rows are not memories. */
  function listed(id, memories) {
    return memories && Object.prototype.hasOwnProperty.call(memories, id) ? memories[id] : null;
  }

  function chipFor(id, memories, onChip) {
    var memory = listed(id, memories);
    if (!memory) { return null; }
    var label = String(memory.statement || id);
    if (label.length > 80) { label = label.slice(0, 77) + "…"; }
    return el("button.assist-chip.status-" + String(memory.status || "current"), {
      type: "button", title: String(memory.statement || id), "data-id": id,
      on: { click: function () { if (onChip) { onChip(id, memory); } } } },
    icon("memories", "icon-sm"), el("span", { text: label }));
  }

  function statusText(status) {
    return QM.i18n.has("status." + status) ? t("status." + status) : status;
  }

  /* A word the card already shows for this memory: a status (in either language) or its day. */
  var STATUSES = ["current", "past", "possibly_outdated"];
  function shownWord(word, memory) {
    var w = String(word).trim().toLowerCase();
    if (!w) { return true; }
    if (memory.day && w === String(memory.day).toLowerCase()) { return true; }
    if (/^\d{4}-\d{2}-\d{2}$/.test(w)) { return true; }
    return STATUSES.some(function (status) {
      return w === status || w === status.replace("_", " ") || w === statusText(status).toLowerCase();
    });
  }

  /* A value the privacy rules keep from the assistant, as its reads mark it. */
  var HIDDEN_VALUE = /\[redacted (?:credential|email|phone)\]/;

  /* One memory as a card: what it says, then when it was said, who it is about and its
     status (current is the default and is not named). `note` is the rest of the answer's
     line, as plain text: a leading bracket of what the card shows (its status, a date) goes
     with its closing bracket, so no half bracket stays. */
  function memoryCard(id, memories, onChip, note) {
    var memory = listed(id, memories);
    var status = String(memory.status || "current");
    var subjects = Array.isArray(memory.subjects) ? memory.subjects : [];
    var meta = [];
    if (typeof memory.day === "string" && memory.day) {
      meta.push(el("span.assist-mem-day", { text: t("assist.said_on", { date: memory.day }) }));
    }
    subjects.forEach(function (name) {
      meta.push(el("span.assist-mem-subject", { text: String(name), title: String(name) }));
    });
    if (status !== "current") {
      meta.push(el("span.assist-mem-status", { text: statusText(status) }));
    }
    var rest = String(note || "").replace(/^[\s:：,，;；—–\-·]+/, "");
    var group = /^[(（\[]([^()（）\[\]]*)[)）\]]/.exec(rest);
    if (group && group[1].split(/[\s,，;；·、/]+/).every(function (word) { return shownWord(word, memory); })) {
      rest = rest.slice(group[0].length);
    }
    rest = rest.replace(/^[\s:：,，;；—–\-·]+|[\s:：,，;；—–\-·.。]+$/g, "");
    var whole = /^[(（]([^()（）]*)[)）]$/.exec(rest);
    if (whole) { rest = whole[1].trim(); }
    if (rest && memory.day && rest === memory.day) { rest = ""; }
    // A value the privacy rules keep from the assistant: say so, so the memory does not look
    // as if it lost it.
    var hidden = HIDDEN_VALUE.test(String(memory.statement || ""));
    return el("button.assist-mem.status-" + status, { type: "button", "data-id": id,
      title: String(memory.statement || id),
      on: { click: function () { if (onChip) { onChip(id, memory); } } } },
    el("span.assist-mem-text", { text: String(memory.statement || id) }),
    meta.length ? el("span.assist-mem-meta", meta) : null,
    rest ? el("span.assist-mem-note", { text: rest }) : null,
    hidden ? el("span.assist-mem-hidden", { text: t("assist.hidden_value") }) : null);
  }

  var CITE = /`([0-9A-HJKMNP-TV-Z]{26})`|\b([0-9A-HJKMNP-TV-Z]{26})\b/g;

  /* The listed memory ids a piece of answer text cites, in order. */
  function cited(text, memories) {
    var found = [];
    var match;
    CITE.lastIndex = 0;
    while ((match = CITE.exec(text)) !== null) {
      var id = match[1] || match[2];
      if (listed(id, memories) && found.indexOf(id) < 0) { found.push(id); }
    }
    return found;
  }

  /* A bullet that starts with one cited memory and cites no other: that memory, and the
     rest of the line. */
  function memoryLine(text, memories) {
    var ids = cited(text, memories);
    if (ids.length !== 1) { return null; }
    var lead = /^\s*(?:\*\*)?`?([0-9A-HJKMNP-TV-Z]{26})`?(?:\*\*)?/.exec(text);
    if (!lead || lead[1] !== ids[0]) { return null; }
    return { id: ids[0], rest: text.slice(lead[0].length).replace(/[`*]/g, "") };
  }

  /* The model never sees a password, an address or a number: its answer holds a placeholder
     for each, and `values` what it stands for. The value goes into the text nodes once the
     Markdown is read, so no sign in it is taken for markup or dropped. */
  function filled(text, values) {
    return Object.keys(values || {}).reduce(function (said, token) {
      return said.split(token).join(String(values[token]));
    }, String(text));
  }
  function fill(node, values) {
    if (typeof node.data === "string") { node.data = filled(node.data, values); }
    Array.prototype.forEach.call(node.childNodes, function (child) { fill(child, values); });
  }

  /* Inline text: `code`, **bold**, and memory ids the answer may cite. */
  function inline(text, memories, onChip) {
    var out = [];
    var pattern = /`([^`\n]+)`|\*\*([^*\n]+)\*\*|([0-9A-HJKMNP-TV-Z]{26})/g;
    var last = 0;
    var match;
    while ((match = pattern.exec(text)) !== null) {
      if (match.index > last) { out.push(document.createTextNode(text.slice(last, match.index))); }
      var chip = null;
      if (match[1] !== undefined && ULID.test(match[1])) { chip = chipFor(match[1], memories, onChip); }
      if (match[3] !== undefined) { chip = chipFor(match[3], memories, onChip); }
      if (chip) { out.push(chip); }
      else if (match[1] !== undefined) { out.push(el("code", { text: match[1] })); }
      else if (match[2] !== undefined) { out.push(el("strong", { text: match[2] })); }
      else { out.push(document.createTextNode(match[0])); }
      last = pattern.lastIndex;
    }
    if (last < text.length) { out.push(document.createTextNode(text.slice(last))); }
    return out;
  }

  function cells(line) {
    var body = line.trim().replace(/^\|/, "").replace(/\|$/, "");
    return body.split("|").map(function (cell) { return cell.trim(); });
  }

  function plain(cell) { return cell.replace(/`/g, "").replace(/\*\*/g, ""); }

  function tableTools(tsv) {
    return el("div.assist-table-tools", QM.copyButton ? copyTsv(tsv) : null);
  }

  /* Columns a memory card already shows: its status, and the day it was said. */
  var STATUS_HEAD = /^(status|状态)$/i;
  var SAID_HEAD = /^(said|said on|said at|told|date|day|when|说于|说的|说的时间|日期|时间)$/i;

  function table(rows, memories, onChip, values) {
    var head = cells(rows[0]);
    var body = rows.slice(2).map(cells);
    var tsv = filled([head].concat(body).map(function (row) {
      return row.map(plain).join("\t");
    }).join("\n"), values);
    /* Rows that are each about one memory: a list of memory cards, the other cells their
       note, each named by its column (the cards have no header row), less what the card
       already shows (its status, the day it was said). The copy keeps the table. */
    var about = body.map(function (row) {
      var ids = cited(row.join(" "), memories);
      return ids.length === 1 ? ids[0] : null;
    });
    if (body.length && about.every(Boolean)) {
      return el("div.assist-list-wrap", tableTools(tsv),
        el("ul.assist-mems", body.map(function (row, at) {
          var memory = listed(about[at], memories);
          var note = [];
          row.forEach(function (cell, column) {
            if (cited(cell, memories).indexOf(about[at]) >= 0) { return; }
            var label = plain(head[column] || "");
            var value = plain(cell);
            if (STATUS_HEAD.test(label)) { return; }
            if (SAID_HEAD.test(label) && memory.day && value.indexOf(memory.day) === 0) {
              value = value.slice(memory.day.length).trim();
            }
            if (!value || value === "-" || value === "—" || (!label && shownWord(value, memory))) { return; }
            if (!/\d/.test(value) && shownWord(value, memory)) { return; }
            note.push(label ? label + (/[一-鿿]/.test(label) ? "：" : ": ") + value : value);
          });
          return el("li", memoryCard(about[at], memories, onChip, note.join(" · ")));
        })));
    }
    var numeric = head.map(function (cell, column) {
      return body.length > 0 && body.every(function (row) {
        return /^[\s\d.,%+\-–:]*$/.test(plain(row[column] || ""));
      });
    });
    var grid = el("table.assist-table",
      el("thead", el("tr", head.map(function (cell, column) {
        return el("th" + (numeric[column] ? ".is-num" : ""), { scope: "col" }, inline(cell, memories, onChip));
      }))),
      el("tbody", body.map(function (row) {
        return el("tr", row.map(function (cell, column) {
          return el("td" + (numeric[column] ? ".is-num" : ""), inline(cell, memories, onChip));
        }));
      })));
    return el("div.assist-table-wrap", tableTools(tsv), el("div.assist-table-scroll", grid));
  }

  function copyTsv(tsv) {
    return el("button.link-btn.tiny", { type: "button", on: { click: function () { QM.copyText(tsv); } } },
      icon("copy", "icon-sm"), el("span", { text: t("assist.copy_tsv") }));
  }

  /* Paragraphs, headings, lists, fenced code and pipe tables, with the `values` its
     placeholders stand for. */
  function markdown(text, memories, onChip, values) {
    var root = el("div.assist-md");
    var lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
    var i = 0;
    var para = [];
    function flush() {
      if (!para.length) { return; }
      root.appendChild(el("p", inline(para.join(" "), memories, onChip)));
      para = [];
    }
    while (i < lines.length) {
      var line = lines[i];
      var trimmed = line.trim();
      if (!trimmed) { flush(); i++; continue; }
      if (/^```/.test(trimmed)) {
        flush();
        var code = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i].trim())) { code.push(lines[i]); i++; }
        i++;
        root.appendChild(el("pre", el("code", { text: code.join("\n") })));
        continue;
      }
      var heading = /^(#{1,4})\s+(.*)$/.exec(trimmed);
      if (heading) {
        flush();
        root.appendChild(el("h4.assist-h", inline(heading[2], memories, onChip)));
        i++;
        continue;
      }
      if (trimmed.charAt(0) === "|" && i + 1 < lines.length && /^\|?\s*:?-{2,}/.test(lines[i + 1].trim())) {
        flush();
        var rows = [];
        while (i < lines.length && lines[i].trim().charAt(0) === "|") { rows.push(lines[i]); i++; }
        root.appendChild(table(rows, memories, onChip, values));
        continue;
      }
      var bullet = /^([-*]|\d+[.)])\s+(.*)$/.exec(trimmed);
      if (bullet) {
        flush();
        var ordered = /\d/.test(bullet[1].charAt(0));
        var items = [];
        while (i < lines.length) {
          var item = /^\s*([-*]|\d+[.)])\s+(.*)$/.exec(lines[i]);
          if (!item) { break; }
          items.push(item[2]);
          i++;
        }
        /* A list whose every item is about one memory is a list of memory cards. */
        var cards = items.map(function (body) { return memoryLine(body, memories); });
        if (cards.every(Boolean)) {
          root.appendChild(el("ul.assist-mems", cards.map(function (card) {
            return el("li", memoryCard(card.id, memories, onChip, card.rest));
          })));
          continue;
        }
        root.appendChild(el(ordered ? "ol" : "ul", items.map(function (body, at) {
          var card = cards[at];
          return el("li", card ? memoryCard(card.id, memories, onChip, card.rest) : inline(body, memories, onChip));
        })));
        continue;
      }
      para.push(trimmed);
      i++;
    }
    flush();
    if (values) { fill(root, values); }
    return root;
  }
  QM.assistMarkdown = markdown;

  /* The panel ----------------------------------------------------------------- */
  function toolName(tool) {
    return QM.i18n.has("assist.tool." + tool) ? t("assist.tool." + tool) : t("assist.tool.other");
  }

  function thought(steps, seconds) {
    if (!steps || !steps.length) { return null; }
    return el("details.assist-thought",
      el("summary", icon("chevron", "icon-sm"), el("span", { text: t("assist.thought", { s: seconds }) })),
      el("ol.assist-steps", steps.map(function (step) {
        return el("li" + (step.ok === false ? ".is-failed" : ""),
          el("div.assist-step-line",
            el("span.assist-step-tool", { text: toolName(step.tool) }),
            el("span.assist-step-meta", { text: t("assist.step_meta", { rows: step.rows || 0, ms: step.ms || 0 }) })),
          typeof step.detail === "string" && step.detail ? el("code.assist-step-detail", { text: step.detail }) : null);
      })));
  }

  function openChip(id, memory) {
    if (QM.assistEmbed) { QM.assistEmbed.openMemory(id); return; }
    QM.openMemory(id, memory);
  }

  function currentChoice() {
    var turns = s.data && s.data.turns;
    var choice = turns && choices.get(turns[turns.length - 1]);
    return choice && choice.ref ? choice : null;
  }

  function showChoices(meta, question, retry) {
    var rows = Array.isArray(meta.choices) ? meta.choices.slice(0, 5) : [];
    if (!rows.length || typeof meta.choose_ref !== "string" || !meta.choose_ref ||
        !rows.every(function (row, i) {
          return row && row.n === i + 1 && typeof row.statement === "string" && row.statement.trim() &&
            (row.takes === undefined || QM.forgetTakes.key(row));
        })) { return; }
    var turn = { role: "assistant", content: "" };
    var expires = retry ? retry.expires : Date.now() + 10 * 60 * 1000;
    choices.set(turn, { ref: meta.choose_ref, rows: rows, question: question, expires: expires,
      notice: QM.forgetNotice(meta) || retry && retry.notice, left: QM.notOffered(meta),
      search: QM.forgetSearch(meta),
      retry: !!retry, renew: retry && retry.renew, waits: !!retry && retry.waits, lang: /[一-鿿]/.test(question) ? "zh" : "en" });
    s.data.turns.push(turn);
    clearTimeout(expiry);
    expiry = setTimeout(function () {
      var active = currentChoice();
      if (active) { active.ref = null; renderTranscript(); }
    }, Math.max(0, expires - Date.now()));
  }

  // The service consumes a reference on read, before prepare can fail. On a new
  // attempt, ask for a fresh offer. Never apply old numbers to a changed list.
  function renewChoice(choice, body) {
    if (!choice || !choice.renew || /^(none|都不要|算了)[.。]?$/i.test(body.question)) {
      return Promise.resolve();
    }
    return postJson("assist", { user_id: body.user_id, question: choice.question,
      forget_mark: body.forget_mark, context: body.context }).then(function (meta) {
      if (meta.status === "yes" && meta.statement && meta.request_key) {
        return QM.api.forgetPrepare({ user_id: body.user_id, statement: meta.statement, request_key: meta.request_key });
      }
      return meta;
    }).then(function (offer) {
      if (offer.status !== "choose" || !offer.choose_ref || !Array.isArray(offer.choices)) {
        throw new Error("No choice available");
      }
      if (choice.rows.length !== offer.choices.length || !choice.rows.every(function (row, i) {
        var next = offer.choices[i];
        return next && row.n === next.n && row.memory_id && row.memory_id === next.memory_id &&
          row.statement === next.statement && row.takes === next.takes;
      })) { return offer; }
      body.choose_ref = offer.choose_ref;
    });
  }

  function choiceNode(choice) {
    if (choice.message) { return el("div.assist-turn.assist-a", el("p", { text: choice.message })); }
    var active = choice === currentChoice();
    var words = QM.i18n.strings[choice.lang];
    var boxes = [], texts = [];
    var one = QM.forgetTakes.one(choice.rows);
    function reply(text) {
      if (choice !== currentChoice() || s.busy || dom.form.hidden) { return; }
      dom.input.focus();
      ask(text);
    }
    var submit = el("button.btn.btn-primary", { type: "button", disabled: true, on: { click: function () {
      var numbers = boxes.filter(function (box) { return box.checked; }).map(function (box) { return box.value; });
      if (one && choice.rows[Number(numbers[0]) - 1].takes === "nothing") { reply(choice.lang === "zh" ? "都不要" : "none"); return; }
      if (numbers.length) { reply(numbers.join(choice.lang === "zh" ? "、" : " and ")); }
    } } }, t(one ? "forget.choose_go" : "assist.forget_selected"));
    var rows = choice.rows.map(function (row) {
      var number = el("strong", { text: row.n + "." });
      var takes = QM.forgetTakes.key(row);
      var earlier = QM.forgetTakes.earlier(choice.rows, row);
      var text = el("span", takes ? el("strong", { lang: choice.lang, text: words[takes] + " " }) : null, row.statement,
        earlier ? el("div.item-sub", { lang: choice.lang, text: words[earlier] }) : null);
      texts.push(text);
      if (!active) { return el("li", number, " ", text); }
      var box = el("input", { type: one ? "radio" : "checkbox", name: "assist-choice", value: row.n, on: { change: function () {
        submit.disabled = !boxes.some(function (item) { return item.checked; });
      } } });
      boxes.push(box);
      return el("li", el("label", box, number, text));
    });
    QM.tellApart(s.user, choice.rows, function (index, line) { texts[index].appendChild(el("div.item-sub", { text: line })); });
    var failed = choice.notice ? "assist.prepare_again" : "assist.prepare_failed";
    return el("div.assist-turn.assist-a.assist-choices",
      choice.notice ? el("p", { text: choice.notice }) : null,
      el("p", { lang: choice.lang, text: words[choice.waits ? "assist.list_waits" : choice.retry ? failed : "assist.found"] }),
      el("ol", { role: "list" }, rows),
      choice.left.map(function (left) {
        return el("div", el("p", { lang: choice.lang, text: words[left.key] }),
          el("ul", left.statements.map(function (text) { return el("li", { text: text }); })));
      }),
      choice.search ? el("p", { text: choice.search }) : null,
      active ? el("p", { lang: choice.lang, text: words[one ? "assist.choose_one" : "assist.choose"] }) : null,
      active ? el("div.assist-choice-actions", submit,
        el("button.btn.btn-secondary", { type: "button", on: { click: function () {
          reply(choice.lang === "zh" ? "都不要" : "none");
        } } }, t("assist.none"))) : null);
  }

  function turnNode(turn) {
    if (turn.role === "user") {
      return el("div.assist-turn.assist-q", el("div.assist-bubble", { text: turn.content }));
    }
    if (choices.has(turn)) { return choiceNode(choices.get(turn)); }
    var meta = turn.meta || {};
    var seconds = Math.max(1, Math.round((meta.elapsed_ms || 0) / 1000));
    var foot = meta.model ? el("div.assist-foot", { text: t("assist.footer", {
      model: meta.model, calls: tn("provider.calls", meta.calls && meta.calls.chat || 0) }) }) : null;
    return el("div.assist-turn.assist-a", thought(meta.steps, seconds),
      markdown(turn.content, meta.memories || {}, openChip, meta.values), foot);
  }

  /* A selected memory leads with the questions about it, "what else did we do that day" first. */
  /* What to ask: about the selected memory, about the selected subjects by name, else in general.
     Each entry is the question's words. */
  function examples() {
    var c = s.context;
    var others = c ? c.subjects.filter(function (x) { return x.id !== "user"; }) : [];
    var names = c && c.memory_id ? OF_MEMORY : !others.length ? EXAMPLES : others.length > 1 ? OF_SUBJECTS : OF_SUBJECT;
    return names.map(function (name) { return t("assist.example." + name, { name: named(others) }); });
  }

  function renderTranscript() {
    if (!dom.log) { return; }
    QM.clear(dom.log);
    var turns = s.data ? s.data.turns : [];
    if (turns.length && !s.verified) {
      /* Until the mark is confirmed, nothing of an old answer is drawn. */
      dom.log.appendChild(el("div.assist-checking", { "aria-busy": "true" }, QM.skeletonLines(2)));
      return;
    }
    if (!turns.length) {
      dom.log.appendChild(el("div.assist-empty",
        el("p.assist-empty-title", { text: !s.context ? t("assist.empty_title") : s.context.memory_id ? t("assist.empty_memory")
          : t("assist.empty_subject", { name: contextLabel(s.context) }) }),
        el("p.small.muted", { text: t("assist.empty_line") }),
        el("div.assist-examples", examples().map(function (words) {
          return el("button.assist-example", { type: "button", on: { click: function () {
            dom.input.value = words; dom.input.focus();
          } } }, el("span", { text: words }));
        }))));
      return;
    }
    turns.forEach(function (turn) { dom.log.appendChild(turnNode(turn)); });
    showLastTurn();
  }

  /* The latest question at the top and its answer from its first line: a long answer is read from
     its beginning, not from its last lines. A short one leaves the log at its end, as before. */
  function showLastTurn() {
    dom.log.scrollTop = dom.log.scrollHeight;
    var asked = dom.log.querySelectorAll ? dom.log.querySelectorAll(".assist-q") : [];
    var last = asked.length ? asked[asked.length - 1] : null;
    if (!last || !last.getBoundingClientRect) { return; }
    var above = dom.log.getBoundingClientRect().top + 12 - last.getBoundingClientRect().top;
    if (above > 0) { dom.log.scrollTop -= above; }
  }

  function showNote(text, tone) {
    if (!dom.note) { return; }
    QM.clear(dom.note);
    if (!text) { dom.note.hidden = true; return; }
    dom.note.hidden = false;
    dom.note.appendChild(el("div.note" + (tone === "danger" ? ".note-danger" : ""),
      icon(tone === "danger" ? "alert" : "info"), el("span", { text: text }),
      el("button.icon-btn.tiny", { type: "button", "aria-label": t("common.close"),
        on: { click: function () { showNote(null); } } }, icon("close", "icon-sm"))));
  }

  function renderContext() {
    if (!dom.context) { return; }
    QM.clear(dom.context);
    dom.context.hidden = !s.context;
    if (!s.context) { return; }
    dom.context.appendChild(el("span.assist-context-label", { text: t("assist.context") }));
    dom.context.appendChild(el("span.assist-context-text", { text: contextLabel(s.context) }));
    dom.context.appendChild(el("button.icon-btn.tiny", { type: "button", "aria-label": t("assist.context_clear"),
      on: { click: function () { select(null); dom.input.focus(); } } }, icon("close", "icon-sm")));
  }
  /* What the chip and the suggestions call the selection: the memory's statement or the names. */
  function contextLabel(c) {
    return c.memory_id ? String(c.label || c.memory_id) : named(c.subjects);
  }
  function named(subjects) {
    var names = subjects.map(function (x) { return x.id === "user" ? t("assist.you") : x.name || x.id; });
    var last = names.pop() || "";
    return names.length ? names.join(QM.i18n.lang === "zh" ? "、" : ", ") + t("assist.and") + last : last;
  }

  /* The one-time notice that questions and memories go to the configured provider. */
  var acceptedHost = null;
  function noticeHost() { return JSON.stringify([s.status.host || "", !!QM.phone]); }
  function noticeAccepted() {
    return (acceptedHost || QMPrefs.getItem(NOTICE_STORE)) === noticeHost();
  }
  /* The keyboard goes on from the question, or from the button of what stands in its place. */
  function land() {
    var to = dom.form.hidden ? dom.gate.querySelector("button, a") || dom.panel : dom.input;
    to.focus({ preventScroll: true });
  }
  function renderGate() {
    var at = document.activeElement;
    var waits = !!at && (at === dom.panel || dom.gate.contains(at));
    drawGate();
    if (waits) { land(); }
  }
  function drawGate() {
    QM.clear(dom.gate);
    var status = s.status;
    var ready = status && status.available;
    dom.gate.hidden = !!(ready && noticeAccepted());
    dom.form.hidden = !dom.gate.hidden;
    dom.model.textContent = ready && status.model ? status.model : "";
    if (!status) { dom.gate.appendChild(QM.skeletonLines(2)); return; }
    if (!ready) {
      var unread = status.error && !status.error.starting, starting = status.error || status.reason === "starting";
      dom.gate.appendChild(el("div.assist-gate",
        el("p", { text: unread ? QM.describeError(status.error) : t(starting ? "assist.starting" : "assist.no_provider") }),
        starting || QM.sample ? null : el("a.btn.btn-secondary", {
          href: QM.assistEmbed ? "./#settings" : "#settings",
          target: QM.assistEmbed ? "_top" : null, on: { click: close } },
          icon("settings"), el("span", { text: t("assist.open_settings") }))));
      return;
    }
    if (!noticeAccepted()) {
      dom.gate.appendChild(el("div.assist-gate",
        el("h3", icon("shield"), el("span", { text: t("assist.notice_title") })),
        el("p", { text: QM.phone ? t("phone.notice") : t("assist.notice_line", { model: status.model || "", host: status.host || "" }) }),
        QM.phone ? null : el("p.small.muted", { text: t("assist.notice_local") }),
        el("button.btn.btn-primary", { type: "button", on: { click: function () {
          acceptedHost = noticeHost();
          QMPrefs.setItem(NOTICE_STORE, acceptedHost);
          renderGate();
        } } }, el("span", { text: t("assist.notice_ok") }))));
    }
  }

  function build() {
    if (dom.panel) { return; }
    dom.model = el("span.assist-model");
    dom.log = el("div.assist-log", { "aria-live": "polite" });
    dom.note = el("div.assist-note", { hidden: true });
    dom.gate = el("div.assist-gate-wrap");
    dom.context = el("div.assist-context", { hidden: true });
    dom.input = el("textarea.input.assist-input", { rows: "2", "data-typed": "assist", maxlength: "4000",
      placeholder: t("assist.placeholder"), "aria-label": t("assist.placeholder"),
      on: { keydown: function (e) {
        if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); ask(); }
      } } });
    dom.send = el("button.btn.btn-primary.assist-send", { type: "submit" }, el("span", { text: t("assist.send") }));
    dom.form = el("form.assist-form", { on: { submit: function (e) { e.preventDefault(); ask(); } } },
      dom.context, el("div.assist-compose", dom.input, dom.send));
    dom.head = el("div.assist-head", { on: { pointerdown: headDown, pointermove: headMove, pointerup: headUp, pointercancel: headUp } },
      el("div.assist-title", icon("ask"), el("h2", { text: t("assist.title") }), dom.model),
      el("button.icon-btn", { type: "button", title: t("assist.clear"), "aria-label": t("assist.clear"),
        on: { click: function () { clearTranscript(false); } } }, icon("trash")),
      el("button.icon-btn", { type: "button", "aria-label": t("common.close"), on: { click: close } }, icon("close")));
    dom.panel = el("aside.assist-panel", { role: "complementary", "aria-label": t("assist.title"), tabindex: "-1", hidden: true },
      dom.head, dom.note, dom.log, dom.gate, dom.form);
    document.body.appendChild(dom.panel);
    listen();
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !e.defaultPrevented && s.open && !document.body.classList.contains("has-overlay")) { close(); }
    });
  }

  function rebuild() {
    if (!dom.panel) { return; }
    var wasOpen = s.open;
    dom.panel.parentNode.removeChild(dom.panel);
    dom = {};
    build();
    if (wasOpen) { s.open = false; open(null, s.want); }
    labelButton();
  }

  function useUser() {
    var user = QM.state && QM.state.user;
    if (user === s.user && s.data) { return; }
    dismissPreview();
    s.user = user || null;
    s.data = user ? load(user) : { mark: null, turns: [] };
    s.verified = false;
    s.seenMark = undefined;
    s.context = null;
    renderContext();
    renderTranscript();
  }

  /* The selection hook: a page calls QM.assistSelect({ memory_id, subjects: [{ id, name }], label, view })
     when the owner opens a memory or picks subjects (null when the selection is gone), and the
     panel follows it live. Only the ids go to the service, which reads their text from the
     listing itself; the label is what the page already shows, for the "Talking about" chip. */
  function select(selection) {
    var memoryId = selection && typeof selection.memory_id === "string" ? selection.memory_id : null;
    var subjects = !memoryId && selection && Array.isArray(selection.subjects) ? selection.subjects.filter(function (x) {
      return x && typeof x.id === "string" && x.id;
    }).slice(0, 8).map(function (x) { return { id: x.id, name: x.name ? String(x.name) : null }; }) : [];
    s.context = memoryId || subjects.length ? {
      memory_id: memoryId, subjects: subjects,
      label: selection.label ? String(selection.label) : null,
      view: typeof selection.view === "string" ? selection.view : null,
      page: typeof selection.page === "string" ? selection.page : null,
      said_ms: typeof selection.said_ms === "number" && isFinite(selection.said_ms) ? selection.said_ms : null } : null;
    // A page names it now, from what it shows now: it stands under the mark read now.
    if (s.context) { s.seenMark = undefined; checkMark(); }
    renderContext();
    if (dom.log && (!s.data || !s.data.turns.length)) { renderTranscript(); }
  }

  /* Its two shapes ----------------------------------------------------------------------
     side: the full-height panel at the right; float: the small window over the floating button.
     On a phone either one is the whole screen. */
  function shape(name) {
    var floating = name === "float" && !!s.button && window.innerWidth >= s.button.phone;
    s.want = name === "float" ? "float" : "side";
    s.shape = floating ? "float" : "side";
    dom.panel.classList.toggle("is-float", floating);
    document.body.classList.toggle("assist-open", s.open && !floating);
    if (floating) { s.box = s.button.box(FLOAT); }
    ["left", "top", "width", "height"].forEach(function (side, i) {
      dom.panel.style[side] = floating ? [s.box.x, s.box.y, s.box.w, s.box.h][i] + "px" : "";
    });
  }
  /* The window follows its heading, and keeps all of itself on the screen. */
  var grip = null;
  function headDown(e) {
    var framed = !!QM.assistEmbed && document.body.classList.contains("is-float");
    if ((s.shape !== "float" && !framed) || e.button > 0 || (e.target.closest && e.target.closest("button"))) { return; }
    if (framed) { // the page around this one moves the frame, by how far the pointer went on the screen
      grip = { id: e.pointerId, x: e.screenX, y: e.screenY, framed: true };
      QM.assistEmbed.drag(0, 0);
      try { dom.head.setPointerCapture(e.pointerId); } catch (err) { /* the pointer is already gone */ }
      return;
    }
    grip = { id: e.pointerId, dx: e.clientX - s.box.x, dy: e.clientY - s.box.y };
    try { dom.head.setPointerCapture(e.pointerId); } catch (err) { /* the pointer is already gone */ }
  }
  function headMove(e) {
    if (!grip || e.pointerId !== grip.id) { return; }
    if (grip.framed) { QM.assistEmbed.drag(e.screenX - grip.x, e.screenY - grip.y); return; }
    moveWindow(e.clientX - grip.dx, e.clientY - grip.dy);
  }
  function headUp(e) { if (grip && e.pointerId === grip.id) { grip = null; } }
  function moveWindow(x, y) {
    s.box.x = Math.round(Math.max(8, Math.min(x, document.documentElement.clientWidth - s.box.w - 8)));
    s.box.y = Math.round(Math.max(8, Math.min(y, window.innerHeight - s.box.h - 8)));
    dom.panel.style.left = s.box.x + "px";
    dom.panel.style.top = s.box.y + "px";
  }

  /* The floating button, on every page of the console (not in the universe's frame, which has
     its own). It steps aside while the assistant is open. */
  function labelButton() {
    if (!s.node) { return; }
    s.node.setAttribute("aria-label", t("assist.title"));
    s.node.title = t("assist.float_hint");
  }
  function showButton() {
    if (!s.node) { return; }
    s.node.hidden = s.open;
    if (!s.open) { s.button.refresh(); }
  }
  function room() {
    var phone = window.innerWidth < 760;
    var rail = document.querySelector(".rail");
    var bar = phone && rail ? rail.offsetHeight : 0;
    var left = phone || !rail ? 0 : rail.getBoundingClientRect().right;
    return { left: left + (phone ? 12 : 20), right: phone ? 12 : 24, top: 72, bottom: bar + (phone ? 12 : 24) };
  }
  function addButton() {
    var host = document.getElementById("app");
    if (s.node || QM.assistEmbed || !host) { return; }
    var module = import("./universe/assist-float.js");
    module.then(function (float) {
      s.node = el("button.assist-fab", { type: "button" }, icon("ask"));
      labelButton();
      host.appendChild(s.node);
      s.button = float.floatButton({ button: s.node, inset: room, onOpen: function () { open(null, "float"); } });
      s.button.phone = float.PHONE;
      // The page shows itself after this: its rail and tab bar have a size only then.
      if (window.ResizeObserver) { new ResizeObserver(showButton).observe(host); }
      showButton();
    }, function () { /* the Memories page's own button still opens it */ });
  }

  function open(options, as) {
    if (QM.demo?.needsChat(function () { open(options, as); })) { return; }
    build();
    useUser();
    if (options && (options.memoryId || options.subjects)) {
      select({ memory_id: options.memoryId, subjects: options.subjects, label: options.statement || null, said_ms: options.saidMs,
        page: options.page, view: options.view });
      if (options.question) { dom.input.value = options.question; }
    }
    renderContext();
    if (!s.open) {
      s.open = true;
      opener = document.activeElement;
      s.verified = false;
      dom.panel.hidden = false;
      renderTranscript();
      clearInterval(s.markTimer);
      s.markTimer = setInterval(checkMark, MARK_EVERY_MS);
    }
    shape(as);
    showButton();
    checkMark();
    getJson("assist/status").then(function (status) { s.status = status; renderGate(); },
      function (error) { s.status = { available: false, error: error }; renderGate(); });
    renderGate();
    setTimeout(land, 0);
  }

  /* What had the focus when the panel opened. It goes back there, or to the button, unless it is
     elsewhere on the page by then. */
  var opener = null;
  function close() {
    if (!s.open) { return; }
    var at = document.activeElement;
    var inside = !at || at === document.body || dom.panel.contains(at);
    dismissPreview();
    s.open = false;
    dom.panel.hidden = true;
    document.body.classList.remove("assist-open");
    grip = null;
    showButton();
    var back = opener && opener !== document.body && document.contains(opener) ? opener : s.node;
    if (inside && back) { back.focus({ preventScroll: true }); }
    opener = null;
    clearInterval(s.markTimer);
    if (QM.assistEmbed) { QM.assistEmbed.closed(); }
  }

  /* The viewer's clock: this browser's UTC offset at the selected memory's said time (so "that
     day" is its own day, across a daylight-saving change), else now. */
  function offsetAt(ms) {
    var offset = -new Date(typeof ms === "number" ? ms : Date.now()).getTimezoneOffset();
    return isFinite(offset) && Math.abs(offset) <= 1080 ? Math.round(offset) : 0;
  }

  function history() {
    return (s.data ? s.data.turns : []).filter(function (turn) { return !choices.has(turn); }).slice(-MAX_TURNS).map(function (turn) {
      return { role: turn.role, content: filled(turn.content, turn.meta && turn.meta.values) };
    });
  }

  function ask(reply) {
    var question = reply || dom.input.value.trim();
    if (!question || s.busy || !s.user) { return; }
    var user = s.user;
    var choice = currentChoice();
    s.busy = true;
    dom.send.disabled = true;
    showNote(null);
    checkMark().then(function () {
      if (user !== s.user || (choice && choice !== currentChoice())) { return null; }
      var body = { user_id: user, question: question, history: history(), forget_mark: s.data.mark,
        context: { page: s.context && s.context.page ? s.context.page : QM.state.section === "source" ? "source" : "memories",
          utc_offset_minutes: offsetAt(s.context && s.context.said_ms),
          view: s.context && s.context.view ? s.context.view : null,
          memory_id: s.context ? s.context.memory_id : null,
          subject_ids: s.context ? s.context.subjects.map(function (x) { return x.id; }) : [] } };
      if (choice) {
        body.choose_ref = choice.ref;
        choice.ref = null;
        clearTimeout(expiry);
      }
      var asked = { role: "user", content: question };
      var last = asked;  // of this exchange, while it is the current one
      if (choice) { replies.add(asked); }
      s.data.turns.push(asked);
      if (!reply) { dom.input.value = ""; }
      renderTranscript();
      var live = { steps: [], started: Date.now() };
      var pending = el("div.assist-turn.assist-a.is-pending",
        el("div.assist-thinking", el("span.assist-dots"), el("span", { text: t("assist.thinking") })),
        el("ol.assist-steps"));
      dom.log.appendChild(pending);
      dom.log.scrollTop = dom.log.scrollHeight;
      var result = { answer: null, meta: null, error: null };
      var request = null;
      function stillCurrent() {
        return user === s.user && s.data.turns[s.data.turns.length - 1] === last;
      }
      // The message is about something else: the service ended the question, and it is over here too.
      function listOver() {
        if (!choice || !stillCurrent()) { return; }
        last = { role: "assistant", content: "" };
        choices.set(last, { message: QM.i18n.strings[choice.lang]["assist.list_over"] });
        s.data.turns.push(last);
        choice = null;
      }
      function retryChoice(offer, waits) {
        // Move the single list below the reply, preserving its original deadline. A list that
        // still waits keeps its reference.
        s.data.turns = s.data.turns.filter(function (turn) { return choices.get(turn) !== choice; });
        showChoices(offer || { choices: choice.rows, choose_ref: body.choose_ref }, choice.question,
          { expires: choice.expires, renew: !offer && !waits, waits: waits, notice: choice.notice });
        save();
      }
      function onEvent(event, request) {
        if (event.type === "step") {
          live.steps.push(event);
          pending.querySelector(".assist-steps").appendChild(el("li", el("span.assist-step-tool", { text: toolName(event.tool) })));
          dom.log.scrollTop = dom.log.scrollHeight;
        } else if (event.type === "choice_over") { listOver(); }
        else if (event.type === "answer") { result.answer = event.text; }
        else if (event.type === "done") { result.meta = event; }
        else if (event.type === "error") { result.error = new QM.ApiError(0, event.code, event.message, null, request); }
      }
      return renewChoice(choice, body).then(function (changed) {
        if (!stillCurrent()) { return; }
        if (changed) { retryChoice(changed); return; }
        return stream(body, onEvent).then(null, function (error) {
          if (error && error.beforeStart && error.status === 0) {
            return postJson("assist", body).then(function (doc) { result.answer = doc.answer; result.meta = doc; });
          }
          throw error;
        });
      }).then(function () {
        if (result.error) { throw result.error; }
        if (!stillCurrent()) { return; }
        var meta = result.meta || {};
        if (meta.choice_over) { listOver(); }
        if (meta.status === "yes" && meta.statement && meta.request_key) {
          request = { user_id: user, statement: meta.statement, request_key: meta.request_key };
          if (meta.choose_ref) { request.choose_ref = meta.choose_ref; }
          return QM.api.forgetPrepare(request);
        }
        return meta;
      }).then(function (meta) {
        if (!stillCurrent()) { return; }
        if (choice && request && (!meta || (meta.status === "nothing_matched" || meta.status === "which_one") &&
            !QM.forgetNotice(meta))) {
          retryChoice();
          return;
        }
        if (!meta) { return; }
        if (request && meta.status === "confirmation_required" && meta.confirmation) {
          save();
          return checkMark().then(function () {
            if (s.open && stillCurrent()) {
              preview = QM.openForget({ prepared: meta, request: request }, function () {
                if (user === s.user) { dropContext(); clearTranscript(true); }
              });
            }
          });
        }
        if (meta.status === "no" && choice) {
          result.answer = QM.i18n.strings[choice.lang][choice.notice ? "assist.no_more" : "assist.cancelled"];
        } else if (meta.status === "expired") {
          result.answer = QM.i18n.strings[choice ? choice.lang : QM.i18n.lang]["assist.choice_expired"];
        }
        if (meta.history_dropped === true) { s.data.turns = s.data.turns.slice(s.data.turns.indexOf(asked)); }
        if (meta.status === "choose") {
          if (choice) { retryChoice(meta); } else { showChoices(meta, question); }
        } else if (meta.status === "which_one" || meta.status === "several" || meta.status === "nothing_matched" ||
            meta.status === "completed" || meta.status === "incomplete" || meta.status === "not_done" || meta.status === "pending") {
          // A clarification may name private details. Keep it out of storage and model history.
          var notice = { role: "assistant", content: "" };
          choices.set(notice, { message: meta.status === "several" ? t("assist.one_request")
            : meta.status === "which_one" ? [QM.forgetNotice(meta) || t("forget.which_line"), QM.forgetSearch(meta)].filter(Boolean).join(" · ")
            : QM.forgetReport(meta.receipt || meta) });
          s.data.turns.push(notice);
        } else if (result.answer) {
          if (typeof meta.forget_mark === "string") { s.data.mark = meta.forget_mark; }
          s.data.turns.push({ role: "assistant", content: String(result.answer), meta: {
            model: meta.model || null, calls: meta.calls || null, steps: meta.steps || live.steps,
            elapsed_ms: meta.elapsed_ms || Date.now() - live.started, memories: meta.memories || {},
            values: meta.values || {} } });
        }
        if (choice && meta.choice_waits) { retryChoice(null, true); }
        s.verified = true;
        save();
        if (meta.status === "choose") { return checkMark(); }
      }).then(null, function (error) {
        if (QM.sample) { (QM.demo || QM.assistEmbed)?.chatFailed(); }
        if (choice && stillCurrent()) { retryChoice(); return; }
        if (stillCurrent()) {
          s.data.turns.splice(s.data.turns.indexOf(asked), 1);
          if (!dom.input.value) { dom.input.value = question; }
        }
        if (error.code === "phone_wait") { showNote(error.message, "danger"); }
        else { showNote(QM.i18n.has("code." + error.code) ? t("code." + error.code) + " " + QM.errorCode(error) : QM.describeError(error), "danger"); }
      }).then(function () {
        renderTranscript();
      });
    }).then(function () {
      s.busy = false;
      dom.send.disabled = false;
    });
  }

  /* Hooks the Memories page and the memory drawer call -------------------------- */
  QM.pageActions = function (page) {
    if (page !== "memories" && page !== "source") { return []; }
    return [el("button.btn.btn-secondary.assist-open-btn", { type: "button", on: { click: function () { open(); } } },
      icon("ask"), el("span", { text: t("assist.button") }))];
  };
  QM.drawerActions = function (memoryId, memory, entry) {
    if (!memoryId) { return []; }
    return [el("button.btn.btn-secondary.assist-related-btn", { type: "button", on: { click: function () {
      entry.close();
      open({ memoryId: memoryId, statement: memory && memory.statement, saidMs: saidMs(memory),
        question: t("assist.example.related") });
    } } }, icon("ask"), el("span", { text: t("assist.ask_related") }))];
  };
  /* When a memory was said: its first quote's time, as the list shows it. */
  function saidMs(memory) {
    var quote = memory && Array.isArray(memory.quotes) && memory.quotes.length ? memory.quotes[0] : null;
    var told = memory && typeof memory.told_at_ms === "number" ? memory.told_at_ms : null;
    var said = quote && typeof quote.said_at_ms === "number" ? quote.said_at_ms : null;
    return told !== null ? told : said;
  }
  QM.assistSaidMs = saidMs;
  QM.assist = { open: open, close: close };
  QM.assistSelect = function (selection) { build(); useUser(); select(selection); };

  /* The bus (app.js) loads after this file: listen once the panel is first built. */
  var listening = false;
  function listen() {
    if (listening || !QM.on) { return; }
    listening = true;
    QM.on("user", function () {
      useUser();
      showButton(); // the page is shown by now: the button can take its place
      if (s.open) { checkMark(); }
      if (!swept) { sweep(); }
    });
    QM.on("memories-changed", function () { sweep(); if (s.open || s.context) { checkMark(); } });
    QM.on("lang", rebuild);
    QM.on("overlays-closed", function () { preview = null; });
  }
  document.addEventListener("DOMContentLoaded", function () { listen(); addButton(); });
  window.addEventListener("resize", function () { if (s.open) { shape(s.want); } });
  /* A deleted user's transcript goes at once (the sweep would also find its mark changed). */
  QM.assistDrop = function (user) {
    try { transcripts().removeItem(storeKey(user)); } catch (e) { /* storage may be off */ }
    if (user === s.user) { s.data = { mark: null, turns: [] }; renderTranscript(); }
  };
})();
