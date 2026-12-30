/* Subject photos for the Subjects store, its row inspector and the Memory web.

   QM.subjectPhotos.cell(subject) is the column's cell and QM.subjectPhotos.panel(subject) the
   row inspector's section, for a subject {subject_id, type, name}. Only the user, a person or a
   pet has a photo; any other type shows a dash. Photos come from the subject-photos route, never
   from the memory reads, and are kept only in page memory: a map from subject to its photo,
   dropped whole whenever the user or the forget mark changes.

   An upload never sends the file as picked: the browser decodes it, draws it at most 2048 pixels
   a side and encodes it again as JPEG, which drops EXIF and GPS, with a thumbnail of at most
   256 pixels. A photo of a person who is not the user needs "I have this person's permission"
   every time, and again for a photo a rebuild brought back; a user's first photo in a data
   folder shows the storage notice once. Every dialog of this view is closed when a forget or a
   change of user drops the photos. */
(function () {
  "use strict";
  var QM = window.QM = window.QM || {};
  var TYPES = new Set(["user", "person", "pet"]);
  var MAX_SIDE = 2048;
  var MIN_SIDE = 256;
  var THUMB_SIDE = 256;
  var THUMB_BYTES = 32 * 1024;
  var MAX_BYTES = 4 * 1024 * 1024;

  var state = { user: null, photos: Object.create(null), loaded: null, notice: true,
    asked: new Set(), cells: [], dialogs: new Set(), busy: new Map(), generation: 0 };
  var CHANGED = "quotemem.console.portraits";
  var paintFigures;

  function current() {
    const generation = state.generation;
    return () => generation === state.generation && !QM.state?.ended &&
      (!QM.state || QM.state.user === state.user);
  }

  /* Retry only a busy album. Keep one body (including the upload id) and stop when
     the dialog or user changes. An ambiguous network failure is never replayed here. */
  async function write(route, body, entry, valid) {
    const user = QM.state?.user;
    let line, dismiss;
    try {
      for (let attempt = 0; ; attempt++) {
        try { return await QM.api.changePhotos(route, body); }
        catch (error) {
          if (error.status !== 503 || error.code !== "photos_settling") { throw error; }
          if (error.needsDoctor || error.message?.includes("quotemem doctor")) {
            error.needsDoctor = true;
            throw error;
          }
          if (attempt >= 3 || error.retryAfter > 10) { throw error; }
          if (!attempt) {
            if (entry) {
              line = QM.el("p.photo-line.media-wait", { role: "status", text: QM.t("media.wait") });
              entry.body.appendChild(line);
              line.scrollIntoView?.({ block: "nearest" });
            } else { dismiss = QM.toast("info", QM.t("media.wait")); }
          }
          await new Promise(resolve => setTimeout(resolve, Math.max(1, error.retryAfter || 1) * 1000));
          if (user !== QM.state?.user || QM.state?.ended || (valid && !valid()) ||
              (entry && !entry.body.isConnected)) {
            throw new Error(QM.t("media.changed"));
          }
        }
      }
    } finally {
      if (line && line.parentNode) { line.parentNode.removeChild(line); }
      if (dismiss) { dismiss(); }
    }
  }

  /* The list ------------------------------------------------------------------------------ */
  function reset(userId) {
    state.generation++;
    state.dialogs.forEach(entry => entry.close());
    state.user = userId;
    state.photos = Object.create(null);
    state.loaded = null;
    state.ready = false;
    state.failed = false;
    state.asked.clear();
    state.busy.clear();
    redraw();
  }

  /* Every dialog this view opens shows a picture or a thumbnail, so each is kept here and a
     forget or a change of user closes them all at once. */
  function openDialog(options) {
    const restore = rememberFocus();
    var entry = QM.dialog({ ...options, onClose() {
      state.dialogs.delete(entry);
      QM.clear(entry.body);
    } });
    entry.restore = restore;
    state.dialogs.add(entry);
    return entry;
  }

  function drop() {
    reset(null);
    state.cells = [];
  }

  function load(userId, force) {
    if (userId !== state.user) { drop(); state.user = userId; }
    if (state.loaded && !force) { return state.loaded; }
    const valid = current();
    const active = () => valid() && state.loaded === request;
    const request = QM.api.readPhotos("subject-photos", { user_id: userId }, active).then(data => {
      if (!active()) { return; }
      state.photos = Object.create(null);
      (data.photos || []).forEach(function (photo) { state.photos[photo.subject_id] = photo; });
      state.notice = data.notice_needed !== false;
      state.ready = true;
      state.failed = false;
      redraw();
      // The web offers review on the subject's own card only.
      if (!paintFigures) { promptRemovals(); }
      return state.photos;
    }, function (error) {
      if (!active()) { return; }
      state.loaded = null;
      state.photos = Object.create(null);
      state.ready = false;
      state.failed = true;
      redraw();
      throw error;
    });
    state.loaded = request;
    return request;
  }

  /* A forget changed what the user's memories hold: drop every photo kept in the page. */
  function forgetChanged() {
    var userId = state.user;
    reset(userId);
    if (userId) { refresh(); }
  }

  function refresh() {
    state.failed = false;
    const read = load(state.user, true);
    if (!state.ready) { redraw(); }
    read.catch(function () { /* The controls offer retry. */ });
  }

  window.addEventListener?.("storage", event => {
    if (state.user && event.key === CHANGED) { forgetChanged(); }
  });

  function redraw() {
    state.cells = state.cells.filter(function (entry) { return entry.node.isConnected; });
    state.cells.forEach(function (entry) { entry.draw(); });
    paintFigures?.();
  }

  function track(node, subject, draw) {
    const id = subject.subject_id;
    const status = QM.el("span.photo-progress", { role: "status" });
    const update = () => {
      const message = state.busy.get(id);
      status.hidden = !message;
      status.textContent = message ? QM.t(message) : "";
      node.querySelectorAll("button").forEach(b => { b.disabled = Boolean(message); });
    };
    const render = () => {
      const focused = node.contains(document.activeElement);
      draw();
      node.appendChild(status);
      update();
      if (focused) { node.querySelector("button")?.focus({ preventScroll: true }); }
    };
    if (!state.pruning) {
      state.pruning = true;
      queueMicrotask(() => {
        state.pruning = false;
        state.cells = state.cells.filter(entry => entry.node.isConnected);
      });
    }
    state.cells.push({ node, id, draw: render, update });
    render();
    return node;
  }

  function progress(subject, message) {
    const id = subject.subject_id;
    if (message) { state.busy.set(id, message); } else { state.busy.delete(id); }
    state.cells.forEach(entry => { if (entry.id === id) { entry.update(); } });
  }

  // Saving disables the opener and can replace its whole row before the dialog returns focus.
  function rememberFocus() {
    const opener = document.activeElement;
    const cell = state.cells.find(entry => entry.node.contains(opener));
    return entry => {
      if (!cell?.node.isConnected) { return; }
      const active = document.activeElement;
      if (active !== document.body &&
          (state.dialogs.has(entry) || !entry?.panel?.contains(active))) { return; }
      const button = opener.isConnected ? opener : cell.node.querySelector("button");
      button?.focus({ preventScroll: true });
    };
  }

  function loading() {
    return state.failed
      ? QM.el("button.link-btn.small", { type: "button", text: QM.t("photos.retry"),
          on: { click: refresh } })
      : QM.el("span.photo-line", { role: "status", text: QM.t("photos.loading") });
  }

  function allowed(subject) { return Boolean(subject && TYPES.has(subject.type)); }

  function thumbnail(id) {
    const p = state.photos[id];
    if (!allowed(p) || p.ask_remove || (p.type === "person" && !p.permission_confirmed)) {
      return null;
    }
    return p.thumb;
  }

  function portraitAlt(name) {
    const gap = QM.i18n.lang === "zh" && /\p{Script=Latin}\p{M}*$/u.test(name) ? " " : "";
    return QM.t("photos.alt", { name: name + gap });
  }

  function label(subject) {
    if (subject.type === "user") { return QM.t("photos.you"); }
    return subject.name || QM.t("photos.unnamed." + subject.type);
  }

  /* The cell ------------------------------------------------------------------------------ */
  function cell(subject) {
    if (!allowed(subject)) { return QM.el("span.photo-none", { text: "—", "aria-label": QM.t("photos.not_for_type") }); }
    var node = QM.el("div.photo-cell");
    return track(node, subject, function () {
      QM.clear(node);
      var photo = state.photos[subject.subject_id];
      if (!state.ready) { node.appendChild(loading()); return; }
      if (photo) {
        const thumb = thumbnail(subject.subject_id);
        node.appendChild(QM.el("button.photo-thumb", { type: "button", title: QM.t("photos.open"),
          "aria-label": QM.t("photos.open_for", { name: label(subject) }),
          on: { click: function () { preview(subject); } } },
          thumb ? QM.el("img", { src: thumb, alt: "" }) : QM.icon("eye-off")));
        if (photo.ask_remove) { node.appendChild(QM.chip(QM.t("photos.ask_chip"), "warn", "alert")); }
        if (!thumb) {
          node.appendChild(QM.el("button.link-btn.small", { type: "button",
            text: QM.t("photos.review"), on: { click: function () { preview(subject); } } }));
        }
        node.appendChild(QM.el("button.link-btn.small", { type: "button", text: QM.t("photos.replace"),
          on: { click: function () { pick(subject); } } }));
        node.appendChild(QM.el("button.link-btn.small.photo-remove", { type: "button", text: QM.t("photos.remove"),
          on: { click: function () { confirmRemove(subject); } } }));
      } else {
        node.appendChild(QM.el("span.photo-thumb.photo-empty", { "aria-hidden": "true" }, QM.icon("user")));
        node.appendChild(QM.el("button.link-btn.small", { type: "button", text: QM.t("photos.upload"),
          on: { click: function () { pick(subject); } } }));
      }
    });
  }

  /* The row panel ------------------------------------------------------------------------- */
  function panel(subject) {
    var node = QM.el("section.photo-panel", { "aria-label": QM.t("photos.panel_title") });
    if (!allowed(subject)) {
      node.appendChild(QM.el("h3.photo-panel-title", { text: QM.t("photos.panel_title") }));
      node.appendChild(QM.el("p.photo-line", { text: QM.t("photos.not_for_type") }));
      return node;
    }
    return track(node, subject, function () {
      QM.clear(node);
      node.appendChild(QM.el("h3.photo-panel-title", { text: QM.t("photos.panel_title") }));
      var photo = state.photos[subject.subject_id];
      if (!state.ready) { node.appendChild(loading()); return; }
      if (!photo) {
        node.appendChild(QM.el("div.photo-large.photo-empty", { "aria-hidden": "true" }, QM.icon("user")));
        node.appendChild(QM.el("p.photo-line", { text: QM.t("photos.none_" + (subject.type === "person" ? "person" : "other")) }));
        node.appendChild(QM.el("div.photo-actions", QM.el("button.btn.btn-primary.btn-sm", { type: "button",
          on: { click: function () { pick(subject); } } }, QM.icon("plus"), QM.el("span", { text: QM.t("photos.upload") }))));
        node.appendChild(QM.el("p.photo-hint", QM.icon("lock"), QM.el("span", { text: QM.t("photos.notice") })));
        return;
      }
      var image = QM.el("img", { src: photo.thumb, alt: portraitAlt(label(subject)) });
      node.appendChild(QM.el("div.photo-large", image));
      full(subject, photo, image);
      if (photo.ask_remove) {
        node.appendChild(QM.el("div.photo-ask", { role: "status" },
          QM.el("p", { text: QM.t("photos.ask_line") }),
          QM.el("div.photo-actions",
            QM.el("button.btn.btn-danger.btn-sm", { type: "button", text: QM.t("photos.remove"),
              on: { click: function () { remove(subject); } } }),
            QM.el("button.btn.btn-secondary.btn-sm", { type: "button", text: QM.t("photos.keep"),
              on: { click: function () { keep(subject); } } }))));
      }
      var facts = QM.el("dl.photo-facts",
        QM.el("dt", { text: QM.t("photos.size") }),
        QM.el("dd", { text: QM.t("photos.size_value", { w: photo.width, h: photo.height, kb: Math.max(1, Math.round(photo.bytes / 1024)) }) }),
        QM.el("dt", { text: QM.t("photos.added") }),
        QM.el("dd", { text: new Date(photo.added_at_ms).toLocaleString(QM.i18n && QM.i18n.lang === "zh" ? "zh-CN" : "en") }));
      if (subject.type === "person") {
        facts.appendChild(QM.el("dt", { text: QM.t("photos.permission") }));
        facts.appendChild(QM.el("dd", { text: QM.t(photo.permission_confirmed ? "photos.permission_yes" : "photos.permission_no") }));
      }
      node.appendChild(facts);
      if (subject.type === "person" && !photo.permission_confirmed) {
        node.appendChild(QM.el("div.photo-ask", { role: "status" },
          QM.el("p", { text: QM.t("photos.permit_line") }),
          QM.el("div.photo-actions",
            QM.el("button.btn.btn-primary.btn-sm", { type: "button", text: QM.t("photos.permit"),
              on: { click: function () { ask(subject); } } }))));
      }
      node.appendChild(QM.el("div.photo-actions",
        QM.el("button.btn.btn-secondary.btn-sm", { type: "button", on: { click: function () { pick(subject); } } },
          QM.icon("refresh"), QM.el("span", { text: QM.t("photos.replace") })),
        QM.el("button.btn.btn-ghost.btn-sm.photo-remove", { type: "button", on: { click: function () { confirmRemove(subject); } } },
          QM.icon("trash"), QM.el("span", { text: QM.t("photos.remove") }))));
      node.appendChild(QM.el("p.photo-hint", QM.icon("lock"), QM.el("span", { text: QM.t("photos.notice") })));
    });
  }

  /* The full picture replaces the thumbnail once it arrives; nothing of it is kept. */
  function full(subject, photo, image) {
    const valid = current();
    const request = { user_id: state.user, subject_id: subject.subject_id };
    QM.api.readPhotos("subject-photo/get", request, valid).then(function (data) {
      var now = state.photos[subject.subject_id];
      if (valid() && now === photo && image.isConnected) { image.src = data.image; }
    }, function () { /* the thumbnail stays */ });
  }

  function preview(subject) {
    var entry = openDialog({ title: label(subject), icon: "user", wide: true });
    entry.body.appendChild(panel(subject));
    entry.footer.appendChild(QM.el("button.btn.btn-secondary", { type: "button", text: QM.t("common.close"),
      on: { click: function () { entry.close(); } } }));
  }

  /* Upload -------------------------------------------------------------------------------- */
  function pick(subject) {
    const valid = current();
    var input = QM.el("input.photo-file", { type: "file", accept: "image/jpeg,image/png,image/webp,image/heic,image/heif" });
    input.addEventListener("change", function () {
      var file = input.files && input.files[0];
      if (file && valid()) { upload(subject, file); }
    });
    input.click();
  }

  function encode(canvas, type, quality) {
    return canvas.toDataURL(type, quality).split(",")[1] || "";
  }

  function draw(bitmap, side) {
    var scale = Math.min(1, side / Math.max(bitmap.width, bitmap.height));
    var canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return canvas;
  }

  /* Decode, draw again and encode: the bytes sent are new pixels, never the file's metadata. */
  function prepare(file) {
    if (!window.createImageBitmap) { return Promise.reject(new Error("photos.err.decode")); }
    return window.createImageBitmap(file).then(function (bitmap) {
      try {
        const big = draw(bitmap, MAX_SIDE);
        if (Math.min(big.width, big.height) < MIN_SIDE) { throw new Error("photos.err.small"); }
        const small = draw(bitmap, THUMB_SIDE);
        function jpeg(canvas, limit, quality, floor) {
          let encoded;
          do {
            encoded = encode(canvas, "image/jpeg", quality);
            quality -= 0.15;
          } while (encoded.length * 3 / 4 > limit && quality > floor);
          if (!encoded || encoded.length * 3 / 4 > limit) { throw new Error("photos.err.large"); }
          return encoded;
        }
        return { image: jpeg(big, MAX_BYTES, 0.9, 0.3), thumb: jpeg(small, THUMB_BYTES, 0.85, 0.2),
          width: big.width, height: big.height };
      } finally { bitmap.close?.(); }
    }, function () { throw new Error("photos.err.decode"); });
  }

  async function upload(subject, file) {
    const valid = current();
    if (!allowed(subject) || !valid() || !state.ready || state.busy.has(subject.subject_id)) {
      return;
    }
    const restore = rememberFocus();
    progress(subject, "photos.preparing");
    let prepared;
    try { prepared = await prepare(file); }
    catch (error) {
      const key = String(error.message).startsWith("photos.err.")
        ? error.message : "photos.err.decode";
      if (valid()) { QM.toast("error", QM.t("photos.err.title"), QM.t(key)); }
      return;
    } finally {
      if (valid()) { progress(subject); restore(); }
    }
    if (valid()) { return ask(subject, prepared); }
  }

  /* A rebuilt portrait needs the same consent as a new upload. */
  function ask(subject, prepared) {
    const photo = state.photos[subject.subject_id];
    const action = !prepared ? "permit" : photo ? "replace" : "upload";
    const entry = openDialog({
      title: QM.t("photos." + action + "_title", { name: label(subject) }), icon: "user",
    });
    if (prepared) {
      const src = "data:image/jpeg;base64," + prepared.thumb;
      const size = { w: prepared.width, h: prepared.height };
      entry.body.appendChild(QM.el("div.photo-confirm",
        QM.el("img.photo-confirm-image", { src, alt: "" }),
        QM.el("p.photo-line", { text: QM.t("photos.reencoded", size) })));
    } else {
      entry.body.appendChild(QM.el("p.photo-line", { text: QM.t("photos.permit_line") }));
    }
    const boxes = [];
    function box(key) {
      const input = QM.el("input", { type: "checkbox", on: { change: update } });
      boxes.push(input);
      entry.body.appendChild(QM.el("label.photo-check", input, QM.el("span", { text: QM.t(key) })));
      return input;
    }
    if (state.notice) {
      entry.body.appendChild(QM.el("p.photo-hint", QM.icon("lock"),
        QM.el("span", { text: QM.t("photos.notice") })));
    }
    const notice = state.notice && box("photos.notice_ack");
    const permission = subject.type === "person" && box("photos.permission_ack");
    if (permission) {
      entry.body.appendChild(QM.el("p.photo-hint", { text: QM.t("photos.permission_why") }));
    }
    const send = QM.el("button.btn.btn-primary", {
      type: "button", text: QM.t("photos." + action),
    });
    function update() {
      send.disabled = entry.busy || boxes.some(input => !input.checked);
    }
    update();
    send.addEventListener("click", () => {
      if (send.disabled || !state.dialogs.has(entry)) { return; }
      const request = prepared
        ? { replaces: photo?.rev ?? null, image_b64: prepared.image, thumb_b64: prepared.thumb }
        : { rev: photo.rev };
      change(subject, prepared ? "put" : "permit", {
        ...request, permission_confirmed: Boolean(permission && permission.checked),
        notice_acknowledged: Boolean(notice && notice.checked),
      }, entry);
    });
    entry.footer.appendChild(cancel(entry));
    entry.footer.appendChild(send);
    return entry;
  }

  function cancel(entry) {
    return QM.el("button.btn.btn-ghost", { type: "button", text: QM.t("common.cancel"),
      on: { click: () => { if (!entry.busy) { entry.close(); } } } });
  }

  async function change(subject, action, fields, entry) {
    const id = subject.subject_id;
    const valid = current();
    if (!valid() || !state.ready || state.busy.has(id)) { return; }
    const restore = entry?.restore || rememberFocus();
    const message = action === "remove" ? "photos.removing" : "photos.saving";
    const line = QM.el("p.photo-progress", { role: "status", text: QM.t(message) });
    function lock(busy) {
      if (!entry) { return; }
      entry.setBusy(busy);
      entry.body.querySelectorAll("input").forEach(box => { box.disabled = busy; });
      entry.footer.querySelectorAll("button").forEach(b => { b.disabled = busy; });
      if (busy) { entry.body.appendChild(line); } else { entry.body.removeChild(line); }
    }
    lock(true);
    progress(subject, message);
    try {
      await write("subject-photo/" + action, {
        user_id: state.user, subject_id: id, ...fields,
      }, entry, valid);
      try { window.localStorage.setItem(CHANGED, String(Date.now())); } catch { /* This tab. */ }
      if (!valid()) { return; }
      entry?.close();
      if (action === "remove") {
        delete state.photos[id];
        redraw();
        QM.toast("ok", QM.t("photos.removed"));
      } else if (action === "put") {
        QM.toast("ok", QM.t("photos.saved"));
      }
      await load(state.user, true).catch(() => { /* The controls offer retry. */ });
    } catch (error) {
      if (!valid()) { return; }
      lock(false);
      const key = error.needsDoctor ? "media.record" : "photos.code." + error.code;
      const stale = ["photo_changed", "subject_not_found", "photo_notice_required"];
      if (stale.includes(error.code)) { entry?.close(); refresh(); }
      const reason = QM.i18n.has(key) ? QM.t(key) : QM.t("media.failed");
      QM.toast("error", QM.t("photos.err.title"), reason);
    } finally {
      if (valid()) { progress(subject); restore(entry); }
    }
  }

  function confirmRemove(subject) {
    const photo = state.photos[subject.subject_id];
    if (!photo) { return; }
    const entry = openDialog({ title: QM.t("photos.remove_title", { name: label(subject) }),
      icon: "trash", tone: "danger" });
    entry.body.appendChild(QM.el("p", { text: QM.t("photos.remove_line") }));
    entry.footer.appendChild(cancel(entry));
    entry.footer.appendChild(QM.el("button.btn.btn-danger", {
      type: "button", text: QM.t("photos.remove"),
      on: { click: () => change(subject, "remove", { rev: photo.rev }, entry) },
    }));
  }

  function remove(subject) {
    const photo = state.photos[subject.subject_id];
    if (photo) { return change(subject, "remove", { rev: photo.rev }); }
  }

  function keep(subject) { return change(subject, "keep", {}); }

  /* After a forget took a memory about a subject that is still in other memories: ask
     once whether to remove its photo too. */
  function promptRemovals() {
    Object.keys(state.photos).forEach(function (id) {
      var photo = state.photos[id];
      if (!photo.ask_remove || state.asked.has(id)) { return; }
      state.asked.add(id);
      var subject = { subject_id: id, type: photo.type, name: null };
      var entry = openDialog({ title: QM.t("photos.ask_title"), icon: "alert", tone: "warn" });
      entry.body.appendChild(QM.el("div.photo-ask-dialog", QM.el("img.photo-confirm-image", { src: photo.thumb, alt: "" }),
        QM.el("p", { text: QM.t("photos.ask_line") })));
      entry.footer.appendChild(QM.el("button.btn.btn-secondary", { type: "button", text: QM.t("photos.keep"),
        on: { click: function () { entry.close(); keep(subject); } } }));
      entry.footer.appendChild(QM.el("button.btn.btn-danger", { type: "button", text: QM.t("photos.remove"),
        on: { click: function () { entry.close(); remove(subject); } } }));
    });
  }

  QM.subjectPhotos = {
    drop,
    thumbnail,
    onPortraits(fn) { paintFigures = fn; },
    allowed,
    load: load,
    write: write,
    portraitAlt: portraitAlt,
    forgetChanged: forgetChanged,
    cell: cell,
    panel: panel,
    upload: upload,
    prepare: prepare,
    types: [...TYPES],
  };
})();
