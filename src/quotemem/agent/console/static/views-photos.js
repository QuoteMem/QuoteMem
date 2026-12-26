/* QuoteMem console: subject photos, the last column of the Subjects store and its row panel.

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
  var TYPES = { user: true, person: true, pet: true };
  var MAX_SIDE = 2048;
  var MIN_SIDE = 256;
  var THUMB_SIDE = 256;
  var THUMB_BYTES = 32 * 1024;
  var MAX_BYTES = 4 * 1024 * 1024;

  var state = { user: null, photos: {}, loaded: null, notice: true, asked: {}, cells: [], dialogs: [] };

  /* Retry only a busy album. Keep one body (including the upload id) and stop when
     the dialog or user changes. An ambiguous network failure is never replayed here. */
  async function write(route, body, entry) {
    const user = QM.state?.user;
    let line, dismiss;
    try {
      for (let attempt = 0; ; attempt++) {
        try { return await QM.api.changePhotos(route, body); }
        catch (error) {
          if (error.status !== 503 || error.code !== "photos_settling") { throw error; }
          if (error.message && error.message.includes("quotemem doctor")) {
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
          if (user !== QM.state?.user || QM.state?.ended || (entry && !entry.body.isConnected)) {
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
    state.user = userId;
    state.photos = {};
    state.loaded = null;
    state.asked = {};
  }

  /* Every dialog this view opens shows a picture or a thumbnail, so each is kept here and a
     forget or a change of user closes them all at once. */
  function openDialog(options) {
    var entry = QM.dialog(options);
    state.dialogs.push(entry);
    return entry;
  }

  function closeDialogs() {
    var open = state.dialogs;
    state.dialogs = [];
    open.forEach(function (entry) { entry.close(); });
  }

  function load(userId, force) {
    if (userId !== state.user) { closeDialogs(); reset(userId); }
    if (state.loaded && !force) { return state.loaded; }
    var asked = state.user;
    state.loaded = QM.api.readPhotos("subject-photos", { user_id: asked }, function () { return asked === state.user; }).then(function (data) {
      if (asked !== state.user) { return state.photos; }
      state.photos = {};
      (data.photos || []).forEach(function (photo) { state.photos[photo.subject_id] = photo; });
      state.notice = data.notice_needed !== false;
      redraw();
      promptRemovals();
      return state.photos;
    }, function (error) {
      state.loaded = null;
      state.photos = {};
      redraw();
      throw error;
    });
    return state.loaded;
  }

  /* A forget changed what the user's memories hold: drop every photo kept in the page. */
  function forgetChanged() {
    var userId = state.user;
    closeDialogs();
    reset(userId);
    redraw();
    if (userId) { load(userId).catch(function () { /* the cells show no photo */ }); }
  }

  function redraw() {
    state.cells = state.cells.filter(function (entry) { return entry.node.isConnected; });
    state.cells.forEach(function (entry) { entry.draw(); });
  }

  function track(node, draw) {
    state.cells.push({ node: node, draw: draw });
    draw();
    return node;
  }

  function allowed(subject) { return Boolean(subject && TYPES[subject.type]); }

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
    return track(node, function () {
      QM.clear(node);
      var photo = state.photos[subject.subject_id];
      if (!state.loaded) {
        node.appendChild(QM.el("span.photo-thumb.photo-empty", { "aria-hidden": "true" }));
        return;
      }
      if (photo) {
        node.appendChild(QM.el("button.photo-thumb", { type: "button", title: QM.t("photos.open"),
          "aria-label": QM.t("photos.open_for", { name: label(subject) }),
          on: { click: function () { preview(subject); } } },
          QM.el("img", { src: photo.thumb, alt: "" })));
        if (photo.ask_remove) { node.appendChild(QM.chip(QM.t("photos.ask_chip"), "warn", "alert")); }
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
    return track(node, function () {
      QM.clear(node);
      node.appendChild(QM.el("h3.photo-panel-title", { text: QM.t("photos.panel_title") }));
      var photo = state.photos[subject.subject_id];
      if (!state.loaded) {
        node.appendChild(QM.el("p.photo-line", { text: QM.t("photos.loading") }));
        return;
      }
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
              on: { click: function () { permit(subject); } } }))));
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
    QM.api.readPhotos("subject-photo/get", { user_id: state.user, subject_id: subject.subject_id }).then(function (data) {
      var now = state.photos[subject.subject_id];
      if (now && now.rev === photo.rev && image.isConnected) { image.src = data.image; }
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
    var input = QM.el("input.photo-file", { type: "file", accept: "image/jpeg,image/png,image/webp,image/heic,image/heif" });
    input.addEventListener("change", function () {
      var file = input.files && input.files[0];
      if (file) { upload(subject, file); }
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
      if (Math.min(bitmap.width, bitmap.height) < MIN_SIDE) { throw new Error("photos.err.small"); }
      var big = draw(bitmap, MAX_SIDE);
      var image = "", quality = 0.9;
      do { image = encode(big, "image/jpeg", quality); quality -= 0.15; } while (image.length * 3 / 4 > MAX_BYTES && quality > 0.3);
      if (image.length * 3 / 4 > MAX_BYTES) { throw new Error("photos.err.large"); }
      var small = draw(bitmap, THUMB_SIDE);
      var thumb = "", tq = 0.85;
      do { thumb = encode(small, "image/jpeg", tq); tq -= 0.15; } while (thumb.length * 3 / 4 > THUMB_BYTES && tq > 0.2);
      if (bitmap.close) { bitmap.close(); }
      return { image: image, thumb: thumb, width: big.width, height: big.height };
    }, function () { throw new Error("photos.err.decode"); });
  }

  function upload(subject, file) {
    return prepare(file).then(function (prepared) { return ask(subject, prepared); }, function (error) {
      QM.toast("error", QM.t("photos.err.title"), QM.t(String(error.message).indexOf("photos.err.") === 0 ? error.message : "photos.err.decode"));
    });
  }

  function ask(subject, prepared) {
    var current = state.photos[subject.subject_id];
    var entry = openDialog({ title: QM.t(current ? "photos.replace_title" : "photos.upload_title", { name: label(subject) }), icon: "user" });
    entry.body.appendChild(QM.el("div.photo-confirm",
      QM.el("img.photo-confirm-image", { src: "data:image/jpeg;base64," + prepared.thumb, alt: "" }),
      QM.el("p.photo-line", { text: QM.t("photos.reencoded", { w: prepared.width, h: prepared.height }) })));
    var boxes = [];
    function box(key) {
      var input = QM.el("input", { type: "checkbox" });
      boxes.push(input);
      input.addEventListener("change", update);
      entry.body.appendChild(QM.el("label.photo-check", input, QM.el("span", { text: QM.t(key) })));
      return input;
    }
    var notice = state.notice ? box("photos.notice_ack") : null;
    if (state.notice) { entry.body.insertBefore(QM.el("p.photo-hint", QM.icon("lock"), QM.el("span", { text: QM.t("photos.notice") })), notice.parentNode); }
    var permission = subject.type === "person" ? box("photos.permission_ack") : null;
    if (permission) { entry.body.appendChild(QM.el("p.photo-hint", { text: QM.t("photos.permission_why") })); }
    var send = QM.el("button.btn.btn-primary", { type: "button", text: QM.t(current ? "photos.replace" : "photos.upload") });
    function update() { send.disabled = entry.busy || boxes.some(function (input) { return !input.checked; }); }
    update();
    send.addEventListener("click", function () {
      entry.setBusy(true);
      boxes.forEach(input => { input.disabled = true; });
      update();
      write("subject-photo/put", {
        user_id: state.user, subject_id: subject.subject_id, replaces: current ? current.rev : null,
        image_b64: prepared.image, thumb_b64: prepared.thumb,
        permission_confirmed: Boolean(permission && permission.checked),
        notice_acknowledged: Boolean(notice && notice.checked),
      }, entry).then(function () {
        entry.setBusy(false);
        entry.close();
        QM.toast("ok", QM.t("photos.saved"));
        return load(state.user, true);
      }, function (error) {
        entry.setBusy(false);
        boxes.forEach(input => { input.disabled = false; });
        update();
        failed(error);
      });
    });
    entry.footer.appendChild(QM.el("button.btn.btn-ghost", { type: "button", text: QM.t("common.cancel"),
      on: { click: function () { entry.close(); } } }));
    entry.footer.appendChild(send);
    return entry;
  }

  function failed(error) {
    var key = error && error.needsDoctor ? "media.record" : "photos.code." + (error && error.code);
    QM.toast("error", QM.t("photos.err.title"), QM.i18n && QM.i18n.has(key) ? QM.t(key) : (error && error.message) || "");
    if (error && (error.code === "photo_changed" || error.code === "subject_not_found")) { load(state.user, true); }
  }

  /* Remove and keep ----------------------------------------------------------------------- */
  function confirmRemove(subject) {
    var entry = openDialog({ title: QM.t("photos.remove_title", { name: label(subject) }), icon: "trash", tone: "danger" });
    entry.body.appendChild(QM.el("p", { text: QM.t("photos.remove_line") }));
    entry.footer.appendChild(QM.el("button.btn.btn-ghost", { type: "button", text: QM.t("common.cancel"),
      on: { click: function () { entry.close(); } } }));
    entry.footer.appendChild(QM.el("button.btn.btn-danger", { type: "button", text: QM.t("photos.remove"),
      on: { click: function () { entry.close(); remove(subject); } } }));
  }

  function remove(subject) {
    var photo = state.photos[subject.subject_id];
    if (!photo) { return Promise.resolve(); }
    return write("subject-photo/remove", { user_id: state.user, subject_id: subject.subject_id, rev: photo.rev }).then(function () {
      delete state.photos[subject.subject_id];
      redraw();
      QM.toast("ok", QM.t("photos.removed"));
    }, failed);
  }

  function keep(subject) {
    return write("subject-photo/keep", { user_id: state.user, subject_id: subject.subject_id }).then(function () {
      var photo = state.photos[subject.subject_id];
      if (photo) { photo.ask_remove = false; }
      redraw();
    }, failed);
  }

  /* A rebuild brings a person's photo back without its permission record: ask for it again,
     with the notice when this user has not read it in this data folder. */
  function permit(subject) {
    var photo = state.photos[subject.subject_id];
    if (!photo) { return; }
    var entry = openDialog({ title: QM.t("photos.permit_title", { name: label(subject) }), icon: "user" });
    entry.body.appendChild(QM.el("p.photo-line", { text: QM.t("photos.permit_line") }));
    var boxes = [];
    function box(key) {
      var input = QM.el("input", { type: "checkbox" });
      boxes.push(input);
      input.addEventListener("change", update);
      entry.body.appendChild(QM.el("label.photo-check", input, QM.el("span", { text: QM.t(key) })));
      return input;
    }
    if (state.notice) { entry.body.appendChild(QM.el("p.photo-hint", QM.icon("lock"), QM.el("span", { text: QM.t("photos.notice") }))); }
    var notice = state.notice ? box("photos.notice_ack") : null;
    box("photos.permission_ack");
    entry.body.appendChild(QM.el("p.photo-hint", { text: QM.t("photos.permission_why") }));
    var send = QM.el("button.btn.btn-primary", { type: "button", text: QM.t("photos.permit") });
    function update() { send.disabled = entry.busy || boxes.some(function (input) { return !input.checked; }); }
    update();
    send.addEventListener("click", function () {
      entry.setBusy(true);
      boxes.forEach(input => { input.disabled = true; });
      update();
      write("subject-photo/permit", {
        user_id: state.user, subject_id: subject.subject_id, rev: photo.rev,
        permission_confirmed: true, notice_acknowledged: Boolean(notice && notice.checked),
      }, entry).then(function () {
        entry.setBusy(false);
        entry.close();
        return load(state.user, true);
      }, function (error) {
        entry.setBusy(false);
        boxes.forEach(input => { input.disabled = false; });
        update();
        failed(error);
      });
    });
    entry.footer.appendChild(QM.el("button.btn.btn-ghost", { type: "button", text: QM.t("common.cancel"),
      on: { click: function () { entry.close(); } } }));
    entry.footer.appendChild(send);
  }

  /* After a forget took a memory about a subject that is still in other memories: ask
     once whether to remove its photo too. */
  function promptRemovals() {
    Object.keys(state.photos).forEach(function (id) {
      var photo = state.photos[id];
      if (!photo.ask_remove || state.asked[id]) { return; }
      state.asked[id] = true;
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
    load: load,
    write: write,
    portraitAlt: portraitAlt,
    forgetChanged: forgetChanged,
    cell: cell,
    panel: panel,
    upload: upload,
    prepare: prepare,
    types: Object.keys(TYPES),
  };
})();
