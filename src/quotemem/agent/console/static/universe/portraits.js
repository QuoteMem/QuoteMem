/* The Subjects store's portrait control inside the web. The first open card asks for
   photos. Only a portrait seen on a card can accompany a figure during this visit. */
import { portraitApi } from "./data.js";
import { format, getLang, t } from "./i18n.js";

const paired = () => window.location.protocol === "https:";

function dialog({ title, onClose }) {
  const { el } = window.QM;
  const panel = el("dialog.person-dialog.portrait-dialog", { "aria-label": title });
  const body = el("div.person-body");
  const status = el("p.person-error", { role: "alert" });
  const footer = el("div.person-footer");
  const entry = {
    body, footer, busy: false,
    setBusy(busy) {
      entry.busy = busy;
      status.textContent = "";
      if (busy) { panel.focus(); }
    },
    close() {
      panel.close();
      panel.remove();
      onClose();
    },
  };
  panel.addEventListener("keydown", event => event.stopPropagation());
  panel.addEventListener("cancel", event => {
    event.preventDefault();
    if (!entry.busy) { entry.close(); }
  });
  panel.append(el("h2", { text: title }), body, status, footer);
  document.body.append(panel);
  queueMicrotask(() => { if (panel.isConnected) { panel.showModal(); } });
  return entry;
}

function feedback(kind, title, detail) {
  const dialogs = document.querySelectorAll(".portrait-dialog[open] .person-error");
  const line = dialogs[dialogs.length - 1] || document.querySelector(".portrait-status");
  if (!line) { return; }
  const message = detail || title;
  line.textContent = message;
  const dismiss = () => { if (line.textContent === message) { line.textContent = ""; } };
  if (kind === "ok") { window.setTimeout(dismiss, 3000); }
  return dismiss;
}

/* The console and web share the portrait dictionary and the subject eligibility check.
   A paired phone has no portrait routes. */
async function album(user) {
  const strings = { en: {}, zh: {} };
  const aliases = { "common.close": "card.close", "common.cancel": "person.cancel" };
  const QM = window.QM = {
    api: portraitApi, state: { user },
    i18n: { strings, get lang() { return getLang(); },
      has: key => Object.hasOwn(strings[getLang()], key) },
    t: (key, vars) => aliases[key] ? t(aliases[key]) : format(strings[getLang()][key] || key, vars),
  };
  await Promise.all([
    import(new URL("../i18n-photos.js", import.meta.url)),
    paired() ? null : import(new URL("../views-photos.js", import.meta.url)),
  ]);
  return QM;
}

/* Load the table's DOM helpers and styles only for an eligible subject. */
async function controls(QM) {
  const style = document.createElement("link");
  style.rel = "stylesheet";
  style.href = new URL("../photos.css", import.meta.url);
  document.head.append(style);
  await import(new URL("../util.js", import.meta.url));
  const icon = QM.icon;
  QM.icon = name => {
    const svg = icon(name);
    const href = new URL("../icons.svg#i-" + name, import.meta.url);
    svg.querySelector("use").setAttribute("href", href);
    return svg;
  };
  QM.dialog = dialog;
  QM.toast = feedback;
}

export function createPortraits(state) {
  const shown = new Map();
  let pending, ready, photos, closed = false;
  let lastMark = Date.now();
  function paint() {
    for (const [id, old] of shown) {
      const next = photos.thumbnail(id);
      if (next !== old) {
        shown.set(id, next);
        state.emit("portrait", id);
      }
    }
  }

  function decorate(id, main) {
    if (!shown.has(id)) { return; }
    main.querySelector(".label-portrait")?.remove();
    const src = shown.get(id);
    if (src) { main.prepend(window.QM.el("img.label-portrait", { src, alt: "" })); }
  }

  async function mount(node, row) {
    try {
      pending ||= album(state.photoUser);
      const QM = await pending;
      if (!node.isConnected || closed) { return; }
      const words = QM.t;
      if (paired() || !QM.subjectPhotos.allowed(row)) {
        const key = paired() ? "photos.desktop" : "photos.not_for_type";
        const note = document.createElement("p");
        note.className = "card-note";
        note.textContent = words(key);
        node.replaceChildren(note);
        return;
      }
      ready ||= controls(QM);
      await ready;
      if (!node.isConnected || closed) { return; }
      const { el } = QM;
      if (!photos) {
        photos = QM.subjectPhotos;
        photos.onPortraits(paint);
      }
      if (!shown.has(row.subject_id)) { shown.set(row.subject_id, null); }
      const loaded = photos.load(state.photoUser);
      const title = el("span.portrait-title", { text: words("photos.panel_title") });
      node.setAttribute("aria-label", words("photos.panel_title"));
      const line = el("div.portrait-controls", title, photos.cell(row));
      const note = el("span", { text: words("photos.on_figure") });
      const status = el("span.portrait-status", { role: "status" });
      line.addEventListener("click", () => { status.textContent = ""; });
      node.replaceChildren(line, el("p.card-note", note, status));
      paint();
      await loaded.catch(() => { /* The cell offers retry. */ });
    } catch {
      if (!closed && node.isConnected) { node.textContent = t("card.photos_unavailable"); }
    }
  }

  function card(panel, row) {
    const node = document.createElement("section");
    node.className = "card-portrait";
    panel.appendChild(node);
    mount(node, row);
  }

  function drop() {
    closed = true;
    photos?.drop();
    shown.clear();
  }

  // Match memory photos' grace period for a missing forget mark.
  function mark(now) {
    if (now) { lastMark = Date.now(); }
    if (Date.now() - lastMark >= 30000 && !closed) { drop(); }
    if (closed && now) {
      closed = false;
      const id = state.selection?.id;
      const node = document.querySelector(".card-portrait");
      const e = state.data.entity(id);
      if (node && e) {
        mount(node, { subject_id: id, type: e.type, name: state.data.fullName(id) });
      }
    }
  }
  window.addEventListener("pagehide", drop);
  return { card, decorate, drop, mark };
}
