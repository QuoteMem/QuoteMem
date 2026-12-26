/* Memory photos in the console. Keep pixels only in open panels. Invalidate every
   outstanding read before clearing those panels, even on a change for the same user.

   It also watches the forget mark for the whole console (preload.js): "memories-changed" tells
   every view of a forget made anywhere, and "mark" gives the mark that still holds, for a view
   that knows the mark of its own answers. It listens before any view does, so what the page
   holds of its memories (QM.state.memoryCache) is gone when the views read again. */
(function () {
  "use strict";
  const QM = window.QM, el = QM.el, t = QM.t, tn = QM.tn;
  const dialogs = new Set();
  const FEW = 4;
  let generation = 0, pending = [], warned = false;

  function context() {
    const user = QM.state.user, start = generation;
    const current = () => user && user === QM.state.user && start === generation;
    async function call(route, body, entry) {
      if (!current()) { throw new Error(t("media.changed")); }
      const request = { user_id: user, ...body };
      const result = entry ? await QM.subjectPhotos.write(route, request, entry)
        : await QM.api.readPhotos(route, request, current);
      if (!current()) { throw new Error(t("media.changed")); }
      if (result && result.vault_set_aside && !warned) {
        warned = true;
        window.alert(t("media.set_aside"));
      }
      return result;
    }
    return { user, current, call,
      index: (ids, subject) => call("attachments/index", { memory_ids: ids, subject_id: subject }) };
  }

  function empty(selector) {
    document.querySelectorAll(selector).forEach(node => {
      QM.clear(node);
      node.textContent = "";
      if (node.classList.contains("media-badge")) { node.removeAttribute("title"); }
    });
  }

  function takeAway() {
    generation++;
    pending = [];
    dialogs.forEach(d => d.close());
    empty(".media-panel, .media-badge");
  }

  function forgetChanged() {
    takeAway();
    document.querySelectorAll(".media-confirm").forEach(node => { node.disabled = true; });
    empty(".media-warning");
  }

  /* `held` is what the mark said as the views started to read (preload.js, markStale). A look that
     fails says nothing of forgets, so the views stay; the photos leave the page once none has
     answered for UNSEEN_MS, and come back with the mark. */
  const UNSEEN_MS = 30000;
  let held = null, failed = false, readAt = 0, seenAt = 0, away = false;
  async function checkMark() {
    const ctx = context();
    if (!ctx.current() || QM.state.ended) { return; }
    let now;
    try { now = await QM.api.graphMark(ctx.user); } catch (error) {
      if (!ctx.current()) { return; }
      failed = true;
      if (!away && Date.now() - seenAt >= UNSEEN_MS) { away = true; takeAway(); }
      return;
    }
    if (!ctx.current()) { return; }
    seenAt = Date.now();
    if (!held && !failed) {
      held = { mark: now.mark, during: now.pending_forget === true, at: readAt };
    } else if (!held || window.QMUniverse.markStale(held, now)) { // or read under no known mark
      QM.emit("memories-changed");
    } else if (now.mark === held.mark) {
      if (away) { away = false; redraw(); }
      QM.emit("mark", held.mark);
    }
  }

  function wire() {
    const look = window.QMUniverse.watchMark(checkMark);
    const readAgain = () => {
      readAt = Date.now();
      held = null;
      failed = away = false;
      /* A row may name what was forgotten, hidden or changed: in its words, a link's statement
         or a subject's name. */
      QM.state.memoryCache = {};
      QM.state.memoryGen = (QM.state.memoryGen || 0) + 1;
      forgetChanged();
      look();
    };
    ["user", "memories-changed", "page-restored"].forEach(change => QM.on(change, readAgain));
    QM.api.on("session", forgetChanged);
    window.addEventListener("pagehide", forgetChanged);
    /* An Add, a forget or a user's deletion in another tab of this browser (api.js). */
    window.addEventListener("storage", event => {
      if (event.key === "quotemem.console.changed") { QM.emit("memories-changed"); }
    });
  }

  /* Coalesce one render's list, search and system cells. The index has no images. */
  function badge(id, subject) {
    const node = el("span.media-badge", { "data-memory": subject ? null : id, "data-subject": subject ? id : null });
    if (!pending.length) { queueMicrotask(drawBadges); }
    pending.push(node);
    return node;
  }

  async function drawBadges() {
    const ctx = context(), cells = pending.filter(node => node.isConnected);
    pending = [];
    if (!cells.length || !ctx.current()) { return; }
    const ids = [...new Set(cells.map(node => node.getAttribute("data-memory")).filter(Boolean))];
    try {
      const counts = new Map();
      let data;
      for (let i = 0; i < Math.max(1, ids.length); i += 200) {
        data = await ctx.index(ids.slice(i, i + 200));
        Object.entries(data.memories).forEach(([id, rows]) => counts.set(id, rows.length));
      }
      cells.forEach(node => {
        const subject = node.getAttribute("data-subject");
        const n = subject ? data.subjects[subject] || 0 : counts.get(node.getAttribute("data-memory"));
        QM.clear(node);
        if (n) {
          node.appendChild(QM.icon("photo"));
          node.appendChild(el("span", { "aria-hidden": "true", text: String(n) }));
          node.appendChild(el("span.sr-only", { text: tn("media.count", n) }));
        } else if (subject) { node.textContent = "0"; }
        node.setAttribute("title", tn("media.count", n || 0));
      });
    } catch (error) {
      if (ctx.current()) { cells.forEach(node => { node.textContent = "…"; node.title = t("media.failed"); }); }
    }
  }

  async function subjects(ctx) {
    const rows = new Map([["user", { subject_id: "user", type: "user" }]]);
    let offset = 0;
    while (ctx.current()) {
      const page = await QM.api.systemRows({ user_id: ctx.user, store: "subjects", offset, limit: 200 });
      page.rows.forEach(row => rows.set(row.subject_id, row));
      if (!page.has_more || !page.rows.length) { break; }
      offset += page.rows.length;
    }
    return rows;
  }

  function label(row) {
    if (row.type === "user") { return t("photos.you"); }
    return (row.name || row.subject_id) + " · " + (QM.i18n.has("etype." + row.type) ? t("etype." + row.type) : row.type);
  }

  function dialog(title, cancel) {
    const d = QM.dialog({ title, onClose() {
      dialogs.delete(d);
      QM.clear(d.body);
      if (cancel) { cancel(); }
    } });
    dialogs.add(d);
    return d;
  }

  function chooseTags(rows, suggested, picture, notice, save) {
    return new Promise((resolve, reject) => {
      const d = dialog(t("media.add"), () => resolve(null));
      const tags = el("fieldset.media-tags", el("legend", { text: t("media.tags") }));
      const beside = el("div.media-who", tags);
      d.body.appendChild(el("div.media-choice",
        el("img.media-preview", { src: "data:image/jpeg;base64," + picture.thumb, alt: "" }), beside));
      d.body.appendChild(noticeLine());
      function box(parent, text, checked) {
        const input = el("input", { type: "checkbox", on: { change: update } });
        input.checked = checked;
        parent.appendChild(el("label.photo-check", input, el("span", { text })));
        return input;
      }
      const options = [...rows.values()].map(row => ({ row, input: box(tags, label(row), suggested.has(row.subject_id)) }));
      const ack = notice && box(d.body, t("photos.notice_ack"), false);
      const permission = box(beside, t("media.permission"), false);
      permission.parentNode.classList.add("media-permission");
      const send = el("button.btn.btn-primary", { type: "button", text: t("photos.upload") });
      const status = el("p.photo-line.media-feedback", { role: "status", hidden: true });
      d.body.appendChild(status);
      let requestId;
      function update(event) {
        if (event) { requestId = undefined; }
        if (event && tags.contains(event.target)) { permission.checked = false; }
        const person = options.some(o => o.input.checked && o.row.type === "person");
        permission.parentNode.hidden = !person;
        send.disabled = Boolean((ack && !ack.checked) || (person && !permission.checked));
      }
      update();
      send.addEventListener("click", async () => {
        if (send.disabled) { return; }
        d.setBusy(true);
        status.hidden = true;
        const inputs = d.body.querySelectorAll("input");
        inputs.forEach(input => { input.disabled = true; });
        send.disabled = true;
        try {
          requestId = requestId || globalThis.crypto.randomUUID();
          await save(d, { request_id: requestId, tags: options.filter(o => o.input.checked).map(o => o.row.subject_id),
            notice_acknowledged: Boolean(ack && ack.checked),
            permission_confirmed: !permission.parentNode.hidden && permission.checked });
          resolve(true);
          d.close();
        } catch (error) {
          if (!dialogs.has(d)) { return; }
          const gone = error.status === 410 && error.code === "photo_gone";
          if (!gone && error.code !== "photos_settling") {
            reject(error);
            d.close();
            return;
          }
          /* A removed upload can only become a new one by an explicit click. */
          if (gone) { requestId = undefined; }
          status.textContent = t(gone ? "media.gone" : error.needsDoctor ? "media.record" : "media.paused");
          status.hidden = false;
          send.textContent = t(gone ? "media.again" : "common.retry");
          inputs.forEach(input => { input.disabled = false; });
          d.setBusy(false);
          update();
          send.focus();
          status.scrollIntoView?.({ block: "nearest" });
        }
      });
      d.footer.appendChild(send);
    });
  }

  /* The diary passes only the memories its Add yielded. Each file gets a fresh decision. */
  async function upload(memoryIds, files) {
    if (!memoryIds.length || !files.length) { return 0; }
    const ctx = context(), ids = [...new Set(memoryIds)];
    const data = await ctx.index(ids);
    if (ids.some(id => !data.memories[id])) { throw new Error(t("media.changed")); }
    const rows = await subjects(ctx);
    const suggested = new Set(ids.flatMap(id => data.suggestions[id] || []));
    let saved = 0;
    for (const file of files) {
      const picture = await QM.subjectPhotos.prepare(file).catch(error => { throw new Error(t(error.message)); });
      if (!ctx.current()) { break; }
      const uploaded = await chooseTags(rows, suggested, picture, data.notice_needed && !saved,
        (entry, choice) => ctx.call("attachment/put", {
          memory_ids: ids, image_b64: picture.image, thumb_b64: picture.thumb, ...choice,
        }, entry));
      if (!uploaded || !ctx.current()) { break; }
      saved++;
      changed();
    }
    return saved;
  }

  function changed() {
    try { window.localStorage.setItem("quotemem.console.changed", String(Date.now())); } catch (error) { /* tab only */ }
    redraw();
  }

  function redraw() {
    pending = Array.from(document.querySelectorAll(".media-badge"));
    drawBadges();
    document.querySelectorAll(".media-panel").forEach(node => node.refresh());
  }

  function name(item) { return t("media.photo", { id: item.item_id, w: item.w, h: item.h }); }

  /* How a photo is told apart without its pixels: its size, then its whole id, which may wrap. */
  function nameLines(item) {
    return [el("span.media-size", { text: t("media.size", { w: item.w, h: item.h }) }),
      el("code.media-id", { text: item.item_id })];
  }

  function noticeLine() {
    return el("p.photo-hint", QM.icon("lock"), el("span", { text: t("media.notice") }));
  }

  function panel(memory, subject) {
    const user = QM.state.user, node = el("section.drawer-section.photo-panel.media-panel");
    let version = 0;
    async function refresh() {
      const ctx = context(), draw = ++version;
      const current = () => ctx.current() && ctx.user === user && draw === version && node.isConnected;
      QM.clear(node);
      const head = el("div.media-head", el("h3", QM.icon("photo"), el("span", { text: t("media.title") })));
      node.appendChild(head);
      try {
        if (!held) { await checkMark(); }
        if (!current()) { return; }
        const data = await ctx.index(memory ? [memory] : [], subject);
        if (!current()) { return; }
        if (memory && data.memories[memory]) {
          const input = el("input.photo-file", { type: "file", multiple: true, accept: "image/jpeg,image/png,image/webp,image/heic,image/heif" });
          input.addEventListener("change", () => {
            if (current()) { upload([memory], Array.from(input.files)).catch(error => QM.errorToast(error, "photos.err.title")); }
            input.value = "";
          });
          head.appendChild(input);
          head.appendChild(el("button.btn.btn-ghost.btn-sm", { type: "button", on: { click: () => input.click() } },
            QM.icon("plus"), el("span", { text: t("media.add") })));
        }
        const items = subject ? data.tagged : data.memories[memory] || [];
        const images = new Map();
        const list = el("ul.media-list");
        if (items.length) { node.appendChild(list); }
        items.forEach(item => {
          const row = el("li.media-row");
          if (item.state === "shown") {
            const img = el("img", { alt: "" });
            images.set(item.item_id, { img, rev: item.rev });
            row.appendChild(el("button.photo-thumb", { type: "button", "aria-label": name(item),
              on: { click: () => preview(ctx, item) } }, img));
          } else {
            row.appendChild(el("span.photo-thumb.photo-empty", { "aria-hidden": "true" }, QM.icon("eye-off")));
          }
          row.appendChild(el("div.media-facts",
            item.state === "shown" ? null : el("span.media-held", { text: t("media.hidden") }), nameLines(item)));
          row.appendChild(el("button.link-btn.small", { type: "button", text: t("media.edit"),
            "aria-label": t("media.edit") + " · " + name(item),
            on: { click: () => edit(ctx, item, data.notice_needed) } }));
          list.appendChild(row);
        });
        const ids = [...images.keys()];
        for (let i = 0; current() && i < ids.length; i += 24) {
          const result = await ctx.call("attachments/thumbs", { item_ids: ids.slice(i, i + 24) });
          if (!current()) { return; }
          result.items.forEach(photo => {
            const slot = images.get(photo.item_id);
            if (slot && slot.rev === photo.rev) { slot.img.src = photo.thumb; }
          });
        }
      } catch (error) {
        if (current()) { node.appendChild(el("p.photo-line", { text: t("media.failed") })); }
      }
    }
    node.refresh = refresh;
    queueMicrotask(refresh);
    return node;
  }

  async function preview(ctx, item) {
    const d = dialog(t("media.single"));
    try {
      const photo = await ctx.call("attachment/get", { item_id: item.item_id });
      if (!dialogs.has(d)) { return; }
      if (photo.rev !== item.rev) { throw new Error(t("media.changed")); }
      d.body.appendChild(el("figure.media-figure", el("img.media-full", { src: photo.image, alt: name(item) }),
        el("figcaption.media-facts", nameLines(item))));
    } catch (error) { d.body.textContent = t("media.failed"); }
  }

  async function edit(ctx, item, notice) {
    const d = dialog(t("media.edit"));
    let renew = false;
    async function apply(action, row) {
      if (d.busy) { return; }
      const person = action === "tag" && row.type === "person" || action === "keep" && renew;
      if (person && notice && !window.confirm(t("media.notice") + " " + t("photos.notice_ack"))) { return; }
      if (person && !window.confirm(t("media.permission"))) { return; }
      if (action === "remove" && !window.confirm(t("photos.remove_line"))) { return; }
      d.setBusy(true);
      try {
        await ctx.call("attachment/" + action, { item_id: item.item_id, rev: item.rev,
          subject_id: row && row.subject_id, permission_confirmed: person,
          notice_acknowledged: Boolean(person && notice) }, d);
        d.close();
        changed();
      } catch (error) {
        d.setBusy(false);
        if (error.code === "photos_settling") {
          QM.toast("info", t(error.needsDoctor ? "media.record" : "photos.code.photos_settling"));
        } else { QM.errorToast(error, "media.failed"); }
      }
    }
    function button(text, action, row, look) {
      return el("button.btn.btn-sm" + (look || ".btn-secondary"), { type: "button", text, on: { click: () => apply(action, row) } });
    }
    d.footer.appendChild(button(t("media.delete"), "remove", undefined, ".btn-danger-quiet"));
    const who = el("div.media-who");
    d.body.appendChild(el("div.media-facts", nameLines(item)));
    d.body.appendChild(who);
    d.body.appendChild(noticeLine());
    try {
      const rows = await subjects(ctx);
      if (!ctx.current() || !dialogs.has(d)) { return; }
      if (item.state === "asking") {
        renew = !item.permission_confirmed && item.tags.some(id => rows.get(id)?.type === "person");
        who.appendChild(el("p.photo-line", { text: t("media.hidden") }));
        who.appendChild(el("p.photo-line", { text: item.tags.map(id => rows.has(id) ? label(rows.get(id)) : id).join(" · ") }));
        d.footer.appendChild(button(t("photos.keep"), "keep", undefined, ".btn-primary"));
        return;
      }
      who.appendChild(el("p.field-label", { text: t("media.tags") }));
      rows.forEach(row => {
        const tagged = item.tags.includes(row.subject_id);
        who.appendChild(el("div.media-tag" + (tagged ? ".is-tagged" : ""), el("span", { text: label(row) }),
          button(t(tagged ? "media.untag" : "media.tag"), tagged ? "untag" : "tag", row, tagged ? null : ".btn-ghost")));
      });
    } catch (error) { d.body.textContent = t("media.failed"); }
  }

  /* The service sends a single notice. Translate its known sentences, preserving any
     unfamiliar text verbatim. Only a server-issued directory name can enter a command. */
  function report(parent, result) {
    if (result.photos_removed > 0) {
      parent.appendChild(el("p.photo-line", { text: tn("media.removed", result.photos_removed) }));
    }
    if (!result.photo_notice) { return; }
    const box = el("section.media-copies", { role: "note" });
    const album = /Forgetting cannot reach the album set aside in console\/(photos-set-aside-[a-z0-9_]{8}) in your data folder\. After recovery, remove it with (quotemem doctor --delete-album \1 --yes)\./g;
    const rest = result.photo_notice.replace(album, (_, name, command) => {
      box.appendChild(el("div.media-copy",
        el("strong", QM.icon("alert"), el("span", { text: t("media.copy") })),
        el("p", { text: t("media.path") }), el("code", { text: "console/" + name }),
        el("p", { text: t("media.recover") }), el("code", { text: command })));
      return "";
    }).trim();
    if (rest) {
      const copies = new Map([
        ["Photos may still be in earlier exports.", "media.exports"],
        ["Photos may still be in the encrypted cloud copy.", "media.cloud"],
        ["Photos may still be in earlier exports and the encrypted cloud copy.", "media.both"],
      ]);
      box.appendChild(el("p", { text: copies.has(rest) ? t(copies.get(rest)) : rest }));
    }
    parent.appendChild(box);
  }

  async function warning(plan) {
    const ctx = context();
    if (!held) { await checkMark(); }
    if (!ctx.current()) { throw new Error(t("media.changed")); }
    const rows = plan.photo_fates;
    if (!Array.isArray(rows)) { throw new Error(t("media.check_failed")); }
    if (!rows.length) { return null; }
    const groups = { deleted: [], review: [] };
    for (const row of rows) {
      if (!row || typeof row.fate !== "string" || !Object.hasOwn(groups, row.fate) ||
          typeof row.item_id !== "string" || !row.item_id.trim() || !Number.isSafeInteger(row.added_ms) ||
          !Number.isSafeInteger(row.w) || row.w <= 0 || !Number.isSafeInteger(row.h) || row.h <= 0) {
        throw new Error(t("media.check_failed"));
      }
      groups[row.fate].push(row);
    }
    /* Portraits use subject ids. Resolve their names before enabling confirmation. */
    // A phone has no system table access. Identify each affected photo by id, time and size.
    const known = QM.phone ? new Map() : await subjects(ctx);
    if (!ctx.current()) { throw new Error(t("media.changed")); }
    function line(item) {
      const subject = known.get(item.item_id);
      const facts = subject ? [QM.subjectPhotos.portraitAlt(subject.name || label(subject))] : [];
      facts.push(QM.absTime(item.added_ms, false), t("media.size", { w: item.w, h: item.h }));
      return el("li.media-name", el("span.media-size", { text: facts.join(" · ") }),
        subject ? null : el("code.media-id", { text: item.item_id }));
    }
    const box = el("div.media-warning", { role: "alert" });
    /* Every photo is named: the first few at once, the rest one press away. */
    function group(items, key, icon, tone) {
      if (!items.length) { return; }
      const few = items.length > FEW + 1 ? FEW : items.length;
      const body = el("div", el("strong", { text: tn(key, items.length) }), el("ul.media-names", items.slice(0, few).map(line)));
      if (few < items.length) {
        body.appendChild(el("details.media-rest", el("summary", { text: tn("media.more", items.length - few) }),
          el("ul.media-names", items.slice(few).map(line))));
      }
      box.appendChild(el("section.media-fate" + tone, QM.icon(icon), body));
    }
    group(groups.deleted, "media.remove", "trash", ".is-deleted");
    group(groups.review, "media.review", "eye", ".is-review");
    return box;
  }

  /* Keep the last count until a fresh one arrives. A context change clears every warning. */
  let overviewRead = 0;
  async function overview(node) {
    const ctx = context(), read = ++overviewRead;
    if (!ctx.current()) { node.textContent = ""; return; }
    try {
      const data = await ctx.index([]);
      if (read === overviewRead) {
        node.textContent = data.asking ? tn("media.asking", data.asking) : "";
      }
    } catch (error) { /* The memory and subject panels report availability. */ }
  }

  QM.memoryPhotos = { wire, badge, panel, upload, warning, report, overview, forgetChanged };
})();
