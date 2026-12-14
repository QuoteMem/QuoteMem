/* Parallel City: one place per scene. The service owns the files and download;
   this browser alone keeps the choice, and only this visit can switch on completion. */
import { places } from "./data.js";
import { t, onLang, number } from "./i18n.js";
import { reloadLook } from "./skin.js";

const HOME = "waterfront";
const BUILT_IN = { id: HOME, built_in: true, state: "ready" };
const KEY = "quotemem.universe.place";
const NARROW = "(max-width: 759px)";
const LIGHT = {
  morning: Date.UTC(2026, 6, 5, 7), noon: Date.UTC(2026, 6, 5, 11, 40),
  sunset: Date.UTC(2026, 6, 5, 18, 15), dusk: Date.UTC(2026, 6, 5, 19, 40), now: null,
};
const active = (row) => row.state === "downloading" || row.state === "checking";
const size = (bytes) => number(Math.round(bytes / 1_000_000)) + " MB";
const nameOf = (id) => {
  const key = "place." + id;
  return t(key) === key ? id : t(key);
};

function read(key) {
  try { return window.localStorage.getItem(KEY + key); }
  catch (error) {
    try { return window.sessionStorage.getItem(KEY + key); } catch (blocked) { return null; }
  }
}
function keep(key, value) {
  try { window.localStorage.setItem(KEY + key, value); }
  catch (error) {
    try { window.sessionStorage.setItem(KEY + key, value); } catch (blocked) { /* no storage */ }
  }
}

export function supportsPlace(gl) {
  // The ground uses a texture array and 4096 px maps. The lights and shadows share the fragment units.
  return Boolean(gl && gl.texImage3D && gl.getParameter(gl.MAX_TEXTURE_SIZE) >= 4096
    && gl.getParameter(gl.MAX_RENDERBUFFER_SIZE) >= 4096 && gl.getParameter(gl.MAX_TEXTURE_IMAGE_UNITS) >= 16);
}

export function progress(row) {
  return Math.min(100, Math.max(0, Math.floor(100 * (row.bytes_done || 0) / row.bytes)));
}

export function problem(row) {
  if (row.error === "disk_full" && row.bytes_needed > 0) { return t("place.space", { size: size(row.bytes_needed) }); }
  const code = ["disk_full", "network", "checksum", "refused", "cancelled"].includes(row.error) ? row.error : "error";
  return t("place." + code);
}

async function catalogue() {
  const { places: rows } = await places();
  if (!Array.isArray(rows) || !rows.some((r) => r.id === HOME && r.built_in)) { throw new Error("places"); }
  return rows.filter((r) => r.id === HOME || (/^[a-z0-9-]+$/.test(r.id) && r.bytes > 0 && r.installed_bytes > 0));
}

export async function choosePlace() {
  const choice = {};
  if (typeof window === "undefined") { return choice; }
  const query = new URLSearchParams(window.location.search);
  if (query.has("twin")) { return { search: window.location.search, override: true }; }
  try {
    choice.notice = window.sessionStorage.getItem(KEY + ".notice");
    choice.focus = window.sessionStorage.getItem(KEY + ".focus") === "1";
    window.sessionStorage.removeItem(KEY + ".focus");
    window.sessionStorage.removeItem(KEY + ".notice");
  } catch (error) { /* optional */ }
  const id = read("");
  if (!id || id === HOME) { return choice; }
  // Check a saved choice before importing the renderer. A narrow window keeps the desktop preference.
  if (window.matchMedia(NARROW).matches) { return choice; }
  try {
    const gl = document.createElement("canvas").getContext("webgl2");
    const supported = supportsPlace(gl);
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
    if (!supported) { return choice; }
  } catch (error) { return choice; }
  try {
    choice.rows = await catalogue();
    if (choice.rows.some((row) => row.id === id && row.state === "ready")) {
      const light = read(".light");
      choice.light = Object.hasOwn(LIGHT, light) ? light : "morning";
      const params = new URLSearchParams({ twin: id });
      if (LIGHT[choice.light] !== null) { params.set("twinAt", new Date(LIGHT[choice.light]).toISOString()); }
      choice.search = "?" + params;
      return choice;
    }
    keep("", HOME);
  } catch (error) { /* keep the preference through a temporary service failure */ }
  choice.notice = "fallback";
  return choice;
}

function switchPlace(id, notice) {
  if (notice !== "narrow") { keep("", id); }
  try {
    if (notice) { window.sessionStorage.setItem(KEY + ".notice", notice); }
    window.sessionStorage.setItem(KEY + ".focus", "1");
  } catch (error) { /* optional */ }
  reloadLook("real");
}

export function waterfront(notice) { switchPlace(HOME, notice); }

function element(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) { node.className = cls; }
  if (text) { node.textContent = text; }
  return node;
}

function button(key, text, click) {
  const node = element("button", "place-action", text);
  node.type = "button";
  node.dataset.placeAction = key;
  node.addEventListener("click", click);
  return node;
}

// A second live town would double up on textures, shadows and render targets.
// Keep one status node from the first paint through the first drawn ground.
let opening = null;
function openingLine(container, id, light = false) {
  const box = element("div", light ? "place-opening is-light" : "place-opening");
  const text = element("span");
  text.setAttribute("aria-live", "polite");
  text.setAttribute("aria-atomic", "true");
  const meter = element("progress");
  meter.setAttribute("aria-hidden", "true");
  meter.value = 0;
  meter.hidden = light;
  box.append(text, meter);
  container.append(box);
  const label = () => { text.textContent = t("place.opening", { name: nameOf(id) }); };
  label();
  const off = onLang(label);
  return { meter, remove() { off(); box.remove(); } };
}

// Before graph, catalogue and scene construction, give the viewer a way back.
export function beginOpening() {
  const id = read("");
  if (!id || id === HOME || t("place." + id) === "place." + id || window.matchMedia(NARROW).matches ||
      new URLSearchParams(window.location.search).has("twin")) { return false; }
  const view = document.getElementById("view-web");
  const bar = element("div", "u-controls place-early");
  const back = button(HOME, "", () => waterfront());
  back.className = "u-best";
  const label = () => { back.textContent = t("place.label") + " · " + nameOf(HOME); };
  label();
  const off = onLang(label);
  bar.append(back, document.getElementById("skin-switch"));
  view.append(bar);
  document.getElementById("screen").hidden = true;
  opening = openingLine(view, id);
  opening.retire = () => {
    off();
    if (bar.contains(document.getElementById("skin-switch"))) {
      document.getElementById("stage").append(document.getElementById("skin-switch"));
    }
    bar.remove();
  };
  return true;
}

export function placeMenu(controls, gl, twin, current = HOME, choice, firstPicture) {
  const view = document.getElementById("view-web");
  opening?.retire();
  const line = twin ? opening || openingLine(view, current) : null;
  if (!twin) { opening?.remove(); }
  opening = null;
  let stopProgress = null, lightTimer = 0, lightLine = null;
  function finishOpening() {
    if (!stopProgress) { return; }
    stopProgress();
    stopProgress = null;
    line.remove();
  }
  if (line) {
    stopProgress = twin.onOpeningProgress((part) => { line.meter.value = part; });
    firstPicture.then(finishOpening, finishOpening);
  }
  function endLight() {
    clearTimeout(lightTimer);
    lightLine?.remove();
    lightLine = null;
  }
  function waitForLight() {
    if (disposed || !shown || !twin.lighting) { endLight(); return; }
    if (!stopProgress && !lightLine) { lightLine = openingLine(view, current, true); }
    lightTimer = setTimeout(waitForLight, 100);
  }
  const narrow = window.matchMedia(NARROW);
  const supported = supportsPlace(gl);
  const available = () => !narrow.matches && supported && !choice.override;
  const root = element("div", "place");
  const trigger = button("open", "", () => setOpen(menu.hidden));
  trigger.className = "place-toggle";
  trigger.setAttribute("aria-controls", "place-menu");
  trigger.setAttribute("aria-expanded", "false");
  const menu = element("div", "place-panel");
  menu.id = "place-menu";
  menu.setAttribute("role", "group");
  menu.hidden = true;
  const note = element("div", "place-line");
  const live = element("span", "sr-only");
  live.setAttribute("role", "status");
  const dialog = element("dialog", "place-dialog");
  dialog.setAttribute("aria-labelledby", "place-heading");
  dialog.setAttribute("aria-describedby", "place-detail");
  root.append(trigger, menu, note, live, dialog);
  controls.append(root);

  let loaded = Boolean(choice.rows);
  let rows = choice.rows || [BUILT_IN];
  let shown = false, disposed = false, busy = false, reading = false, timer = 0;
  let revision = 0, signature = "";
  let wanted = null, retry = null, notice = choice.notice, last = "";
  // A tab that reopens can report completion, but only the tab that asked switches automatically.
  let following = read(".install");
  function follow(id) {
    following = id;
    keep(".install", id || "");
  }
  const act = (action, row) => async () => {
    if (busy) { return; }
    busy = true;
    revision++; // a list requested before this action must not restore the old row
    wanted = action === "install" ? row.id : null;
    if (wanted) { follow(wanted); }
    notice = retry = null;
    render();
    try {
      const next = await places(action, row.id);
      if (disposed) { return; }
      if (next.id !== row.id || !next.state) { throw new Error("place"); }
      rows = rows.map((r) => r.id === row.id ? next : r);
      if (action !== "install" && following === row.id) { follow(null); }
      if (action === "remove" && current === row.id) { waterfront("removed"); return; }
      if (action === "remove") { notice = "removed"; }
      if (action === "cancel") { notice = "cancelled"; }
      settle();
    } catch (error) { retry = act(action, row); }
    finally { busy = false; update(); }
  };

  function select(id) {
    wanted = null;
    setOpen(false, true);
    if (id !== current) { switchPlace(id); }
    else if (available()) { keep("", id); }
  }

  function settle() {
    const row = rows.find((r) => r.id === following);
    if (row && active(row)) { return; }
    if (following) { follow(null); }
    if (row?.state === "ready") {
      if (wanted === row.id && shown && available() && !document.hidden && !dialog.open) { select(row.id); }
      else if (row.id !== current) { notice = "ready"; }
    }
    wanted = null;
  }

  async function refresh() {
    if (!shown || disposed || busy || reading || !available()) { return; }
    reading = true;
    const start = revision;
    try {
      const next = await catalogue();
      if (disposed || start !== revision) { return; }
      rows = next;
      loaded = true;
      retry = null;
      if (current !== HOME && !rows.some((r) => r.id === current && r.state === "ready")) {
        waterfront("fallback"); return;
      }
      settle();
    } catch (error) { if (start === revision) { retry = refresh; } }
    finally { reading = false; update(); }
  }

  function update() {
    clearTimeout(timer);
    if (disposed) { return; }
    render();
    if (shown && available() && !busy && !retry && rows.some(active)) { timer = setTimeout(refresh, 1000); }
  }

  function ask(row, remove) {
    const vars = { name: nameOf(row.id), size: size(row.bytes), disk: size(row.installed_bytes) };
    const title = element("h2", "", t(remove ? "place.removeTitle" : "place.downloadTitle", vars));
    title.id = "place-heading";
    const detail = element("p", "", t(remove ? "place.removeDetail" : "place.downloadDetail", vars));
    detail.id = "place-detail";
    const actions = element("div", "place-buttons");
    const later = button("later", t("place.later"), () => dialog.close());
    const yes = button("yes", t(remove ? "place.remove" : "place.download"), () => {
      dialog.close();
      act(remove ? "remove" : "install", row)();
    });
    yes.classList.add("place-primary");
    actions.append(later, yes);
    dialog.replaceChildren(title, detail, actions);
    dialog.showModal();
  }

  function rowPanel(row) {
    const box = element("div", "place-row");
    const ready = row.state === "ready";
    const isCurrent = row.id === current;
    const name = nameOf(row.id);
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", name);
    if (ready || row.state === "absent") {
      const pick = button(row.id, name, () => ready ? select(row.id) : ask(row, false));
      pick.className = "place-pick";
      if (isCurrent) { pick.setAttribute("aria-current", "true"); }
      pick.disabled = busy || Boolean(choice.override);
      if (!ready) { pick.append(element("span", "", t("place.download") + " · " + size(row.bytes))); }
      box.append(pick);
    } else { box.append(element("strong", "", name)); }
    if (ready && !row.built_in) {
      const remove = button("remove-" + row.id, t("place.remove") + " · " + size(row.installed_bytes), () => ask(row, true));
      remove.disabled = busy;
      box.append(remove);
    }
    if (active(row)) {
      const cancel = button("cancel-" + row.id, t("place.cancel"), act("cancel", row));
      cancel.disabled = busy;
      box.append(cancel);
      const meter = element("progress");
      meter.dataset.id = row.id;
      meter.max = 100;
      if (row.state === "downloading") { meter.value = progress(row); }
      meter.setAttribute("aria-label", name);
      box.append(meter, element("span", "place-detail", status(row)));
    }
    if (row.state === "failed") {
      box.append(button("retry-" + row.id, t("place.retry"), act("install", row)), element("span", "place-detail", problem(row)));
      if (row.error === "network") { box.append(element("code", "place-detail", "quotemem place install " + row.id + " --file <zip>")); }
    }
    return box;
  }

  function lighting() {
    const label = element("label", "place-row", t("place.light"));
    const select = element("select");
    select.dataset.placeAction = "light";
    for (const key of Object.keys(LIGHT)) { select.add(new Option(t("place." + key), key)); }
    select.value = choice.light;
    select.addEventListener("change", () => {
      choice.light = select.value;
      keep(".light", choice.light);
      twin.setTime(LIGHT[choice.light]);
      endLight();
      lightTimer = setTimeout(waitForLight, 1000);
    });
    label.append(select);
    return label;
  }

  function status(row) {
    return row.state === "checking" ? t("place.checking") : t("place.progress", { n: progress(row) });
  }

  function render() {
    const here = nameOf(current);
    if (trigger.textContent !== t("place.label") + here) {
      trigger.replaceChildren(element("span", "", t("place.label")), document.createTextNode(here));
    }
    menu.setAttribute("aria-label", t("place.label"));
    const pending = rows.find(active);
    const failed = rows.find((row) => row.state === "failed");
    let line = notice ? t("place." + notice) : "";
    if (failed && notice !== "fallback") { line = problem(failed); }
    if (pending) { line = nameOf(pending.id) + " · " + status(pending); }
    if (retry) { line = t("place.error"); }
    note.textContent = line;
    note.hidden = !line || !menu.hidden;
    const milestone = pending?.state === "downloading" && !retry ? pending.id + Math.floor(progress(pending) / 25) : line;
    if (milestone !== last) { live.textContent = line; last = milestone; }
    if (menu.hidden) { signature = ""; return; }
    // Keep focus, pointer targets and an open light picker stable across progress polls.
    const key = JSON.stringify([t("place.label"), available(), loaded, busy, Boolean(retry), notice,
      rows.map((r) => [r.id, r.state, r.error, r.bytes, r.installed_bytes, r.bytes_needed])]);
    if (key === signature) {
      menu.querySelectorAll("progress").forEach((meter) => {
        const row = rows.find((r) => r.id === meter.dataset.id);
        if (row.state === "downloading") {
          meter.value = progress(row);
          meter.nextElementSibling.textContent = status(row);
        }
      });
      return;
    }
    signature = key;
    const focus = menu.contains(document.activeElement) && document.activeElement.dataset.placeAction;
    menu.replaceChildren();
    if (!available()) {
      if (!choice.override) { menu.append(rowPanel(BUILT_IN)); }
      menu.append(element("p", "", t(choice.override ? "place.address" : narrow.matches ? "place.narrow" : "place.graphics")));
    } else {
      for (const row of rows) { menu.append(rowPanel(row)); }
      if (!loaded && !retry) { menu.append(element("p", "place-loading", t("place.loading"))); }
      if (twin) { menu.append(lighting()); }
      if (retry) { menu.append(element("p", "", line), button("retry", t("place.retry"), retry)); }
      else if (!pending && notice && (!failed || notice === "fallback")) { menu.append(element("p", "", line)); }
    }
    if (focus) {
      const same = Array.from(menu.querySelectorAll("[data-place-action]")).find((node) => node.dataset.placeAction === focus);
      (same && !same.disabled ? same : trigger).focus({ preventScroll: true });
    }
  }

  function setOpen(open, focus = false) {
    menu.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));
    render();
    if (open) {
      const chosen = menu.querySelector("button[aria-current]:enabled");
      (chosen || menu.querySelector("button:enabled"))?.focus({ preventScroll: true });
      if (!retry) { refresh(); }
    } else {
      if (focus) { trigger.focus({ preventScroll: true }); }
      if (shown && notice && !retry) { notice = null; note.hidden = true; }
    }
  }
  function outside(event) {
    if (!menu.hidden && !dialog.open && !root.contains(event.target)) { setOpen(false); }
  }
  function resize() {
    if (dialog.open) { dialog.close(); }
    if (narrow.matches && twin && !choice.override) { waterfront("narrow"); return; }
    if (!narrow.matches && notice === "narrow") { notice = null; }
    update();
    refresh();
  }
  root.addEventListener("keydown", (event) => {
    if (dialog.open) { event.stopPropagation(); return; }
    if (menu.hidden) { return; }
    event.stopPropagation();
    if (event.key === "Escape") { event.preventDefault(); setOpen(false, true); }
    if (event.target.tagName === "BUTTON" && ["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault();
      const items = Array.from(menu.querySelectorAll("button:not(:disabled), select"));
      const step = event.key === "ArrowDown" ? 1 : -1;
      items[(items.indexOf(event.target) + items.length + step) % items.length]?.focus();
    }
  });
  document.addEventListener("pointerdown", outside);
  document.addEventListener("focusin", outside);
  narrow.addEventListener("change", resize);
  const off = onLang(render);
  render();
  return {
    show() {
      shown = true;
      if (choice.focus) {
        choice.focus = false;
        requestAnimationFrame(() => { if (shown && !disposed) { trigger.focus({ preventScroll: true }); } });
      }
      if (following || rows.some(active) || (twin && !choice.rows)) { refresh(); }
      choice.rows = null;
    },
    hide() {
      endLight();
      shown = false; wanted = null; clearTimeout(timer);
      if (dialog.open) { dialog.close(); }
      setOpen(false);
    },
    dispose() {
      finishOpening(); endLight();
      disposed = true; clearTimeout(timer); off();
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      narrow.removeEventListener("change", resize);
    },
  };
}
