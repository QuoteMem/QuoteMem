/* A dated entry uses the ordinary Add dialog and receipt. Files stay in the picker until
   Add has returned memory ids, then go through the same tag and permission flow as photos. */
(function () {
  "use strict";
  var QM = window.QM, el = QM.el, label = QM.t;

  /* A replay keeps the session on the quoted evidence, but has no client log. Only label
     a whole row when every quote is shown and from a diary. Do not infer a receipt time. */
  QM.diarySources = function (page) {
    if (page && Array.isArray(page.memories)) {
      page.memories.forEach(function (row) {
        if (row && !row.source && !row.quotes_omitted && Array.isArray(row.quotes) && row.quotes.length &&
            row.quotes.every(function (q) { return q && q.diary_date; })) {
          row.source = { client: "quotemem-diary" };
        }
      });
    }
    return page;
  };

  /* An entry's day written out with its weekday, in the page's language. */
  QM.diaryDay = function (day) {
    var at = /^\d{4}-\d{2}-\d{2}$/.test(String(day)) ? new Date(day + "T12:00") : null;
    if (!at || isNaN(at)) { return String(day || ""); }
    try {
      return new Intl.DateTimeFormat(QM.locale(), { weekday: "long", year: "numeric", month: "long", day: "numeric" }).format(at);
    } catch (error) { return String(day); }
  };

  /* An entry's words as they were written. The Add dialog asks for a title on the first line, so
     a short first line above others is set apart as one; every character stays. */
  QM.diaryWords = function (text) {
    var first = text.indexOf("\n");
    if (first < 1 || first > 80 || !text.slice(first).trim()) { return [el("span", { text: text })]; }
    return [el("span.diary-title", { text: text.slice(0, first) }), el("span", { text: text.slice(first) })];
  };

  /* The entry's page around the Add dialog's own text box: the day, the words, the photos.
     Unchecked, only the text box shows. */
  QM.diaryFields = function (area) {
    var day = el("span.diary-day", { "aria-hidden": "true" });
    var date = el("input.input", { type: "date", required: true, on: { input: written } });
    var today = new Date();
    date.value = new Date(today.getTime() - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    function written() { day.textContent = QM.diaryDay(date.value); }
    written();
    var picker = el("input.diary-files", { type: "file", multiple: true,
      accept: "image/jpeg,image/png,image/webp,image/heic,image/heif" });
    var head = el("div.diary-head", { hidden: true }, day,
      el("label.diary-date", el("span.sr-only", { text: label("diary.date") }), date));
    var foot = el("label.diary-photos", { hidden: true }, el("span.field-label", { text: label("diary.photos") }), picker);
    var hint = el("p.field-hint", { hidden: true, text: label("diary.title") });
    var page = el("div.diary-page", head, area, foot);
    var enabled = el("input", { type: "checkbox", on: { change: function () {
      head.hidden = foot.hidden = hint.hidden = !enabled.checked;
      page.className = enabled.checked ? "diary-page is-diary" : "diary-page";
      if (!enabled.checked) { picker.value = ""; }
    } } });
    var root = el("div.diary-entry", el("label.check", enabled, el("span", { text: label("diary.entry") })), page, hint);

    async function attach(user, receipt, body) {
      var files = Array.from(picker.files);
      picker.value = "";
      if (!files.length) { return; }
      var ids = new Set();
      var items = receipt.agent && receipt.agent.items;
      if (Array.isArray(items)) {
        items.forEach(function (item) {
          QM.itemMemories(item).own.forEach(function (id) { ids.add(id); });
        });
      }
      var notice = el("p.note.note-hl", { role: "status" });
      body.appendChild(notice);
      if (receipt.status === "pending") {
        notice.textContent = label("diary.pending");
        return;
      }
      if (!ids.size) {
        notice.textContent = label(Array.isArray(items) ? "diary.none" : "diary.skipped");
        return;
      }
      if (QM.state.user !== user || !QM.memoryPhotos) {
        notice.textContent = label("diary.skipped");
        return;
      }
      notice.textContent = label("diary.attaching");
      try {
        var count = await QM.memoryPhotos.upload(Array.from(ids), files);
        notice.textContent = label("diary.saved", { count: count, total: files.length });
      } catch (error) {
        notice.textContent = label("diary.failed") + " " + QM.describeError(error);
      }
    }

    return { root: root, enabled: enabled, date: date, attach: attach };
  };
})();
