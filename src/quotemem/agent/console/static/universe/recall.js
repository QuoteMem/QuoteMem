/* The Memory web's subject and date filter. The graph owns the words and their dates. */
import { t, tn, formatDate, memoryDate } from "./i18n.js";
import { openMemory } from "./card.js";
import { shortcut } from "./keys.js";
import { query, midnight, dayOf } from "./recall-query.js";

function node(parent, tag, kind, text) {
  const el = document.createElement(tag);
  if (kind) { el.className = "recall-" + kind; }
  if (text) { el.textContent = text; }
  parent.appendChild(el);
  return el;
}

function button(parent, kind, text, action) {
  const b = node(parent, "button", kind, text);
  b.type = "button";
  b.addEventListener("click", action);
  return b;
}

// Keep distant pages as measured spacers. A focused card stays in the tab order.
function results(list, rows, draw) {
  list.replaceChildren();
  list.scrollTop = 0;
  if (!rows.length) {
    node(list, "p", "empty", t("recall.empty"));
    return null;
  }
  const size = 12;
  const show = page => {
    if (page.childElementCount) { return; }
    page.style.height = "";
    const start = Number(page.dataset.start);
    rows.slice(start, start + size).forEach(m => draw(page, m));
  };
  const observer = new IntersectionObserver(entries => {
    for (const { target, isIntersecting } of entries) {
      if (isIntersecting) { show(target); }
      else if (target.childElementCount && !target.contains(document.activeElement)) {
        target.style.height = target.offsetHeight + "px";
        target.replaceChildren();
      }
    }
  }, { root: list, rootMargin: "500px 0px" });
  for (let i = 0; i < rows.length; i += size) {
    const page = node(list, "div", "page");
    page.dataset.start = i;
    if (!i) { show(page); }
    else { page.style.height = Math.min(size, rows.length - i) * 110 + "px"; }
    observer.observe(page);
  }
  return observer;
}

function position(panel, x, y) {
  const v = window.visualViewport;
  const left = v?.offsetLeft || 0;
  const top = v?.offsetTop || 0;
  const w = v?.width ?? window.innerWidth;
  const h = v?.height ?? window.innerHeight;
  panel.style.maxHeight = Math.max(0, h - 16) + "px";
  panel.style.maxWidth = Math.max(0, w - 16) + "px";
  const width = panel.offsetWidth;
  const height = panel.offsetHeight;
  const fit = (at, start, room, used) =>
    Math.max(start + 8, Math.min(at, start + room - used - 8));
  const side = x + width + 16 > left + w ? x - width - 8 : x + 8;
  panel.style.left = fit(side, left, w, width) + "px";
  panel.style.top = fit(y - 26, top, h, height) + "px";
}

// Watch the release without stealing the drag, pinch or OrbitControls' pointer capture.
export function listenForRecall(container, canvas, open, signal) {
  let press = null;
  let timer = 0;
  let consumed = false;
  let last = -Infinity;
  const surface = el => el === canvas || el.classList.contains("roam-surface");
  const options = { capture: true, signal };
  function cancel() {
    clearTimeout(timer);
    press = null;
  }
  signal.addEventListener("abort", cancel);
  // Focusing the canvas blurs a previous button between pointerdown and pointerup.
  window.addEventListener("blur", cancel, { signal });
  window.addEventListener("pointerdown", ev => {
    cancel();
    consumed = false;
    if (!container.contains(ev.target) || !surface(ev.target) || !ev.isPrimary) { return; }
    const touch = ev.pointerType === "touch";
    if (touch && ev.target.closest?.(".is-handheld")) { return; }
    if (!touch && ev.button !== 2 && !(ev.button === 0 && ev.ctrlKey)) { return; }
    press = { id: ev.pointerId, x: ev.clientX, y: ev.clientY, touch };
    if (touch) {
      timer = setTimeout(() => {
        consumed = true;
        open(press.x, press.y);
      }, 610);
    }
  }, options);
  function moved(ev) {
    return Math.hypot(ev.clientX - press.x, ev.clientY - press.y) > (press.touch ? 9 : 5);
  }
  window.addEventListener("pointermove", ev => {
    if (press && ev.pointerId === press.id && moved(ev)) { press.drag = true; clearTimeout(timer); }
  }, options);
  window.addEventListener("pointercancel", cancel, options);
  // A long press can end over one of the buttons that it just revealed.
  container.addEventListener("touchend", ev => {
    if (consumed && ev.cancelable) { ev.preventDefault(); }
  }, { ...options, passive: false });
  container.addEventListener("click", ev => {
    if (!consumed || !ev.detail) { return; }
    ev.preventDefault();
    ev.stopImmediatePropagation();
  }, options);
  window.addEventListener("pointerup", ev => {
    if (!press || press.id !== ev.pointerId) { return; }
    last = performance.now();
    if (!press.touch) {
      consumed = true;
      if (!press.drag && !moved(ev)) { open(press.x, press.y); }
    }
    cancel();
  }, options);
  container.addEventListener("contextmenu", ev => {
    if (!surface(ev.target) && ev.target !== container) { return; }
    ev.preventDefault();
    // A trackpad or assistive menu request can arrive without pointer events.
    if (!press && performance.now() - last > 450 && ev.pointerType !== "touch") {
      open(ev.clientX, ev.clientY);
    }
  }, options);
  return () => consumed;
}

export function createRecall(container, state, { canvas, hit, choose, change, pause, hue }) {
  const { data } = state;
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const dock = node(container, "div", "dock");
  dock.setAttribute("data-label-avoid", "");
  const launch = button(dock, "launch", "", () => open());
  launch.setAttribute("aria-haspopup", "dialog");
  launch.setAttribute("aria-keyshortcuts", "R ContextMenu Shift+F10");
  const reset = button(dock, "reset", "×", () => {
    update({ who: [], period: "all" }, true);
    launch.focus({ preventScroll: true });
  });
  const panel = node(container, "dialog", "panel");
  panel.setAttribute("role", "dialog");
  let observer = null;
  let refresh = null;
  let anchor = null;
  let writing = false;

  function label() {
    const count = state.recall?.rows.length;
    launch.textContent = count === undefined ? t("recall.open") : tn("hover.memories", count);
    launch.title = t("recall.tip");
    reset.hidden = count === undefined;
    reset.setAttribute("aria-label", t("recall.clear"));
    reset.title = t("recall.clear");
  }

  function update(options, focus = false) {
    const q = query(data, state.moment.at, options);
    state.recall = q.who.length || q.period !== "all" ? q : null;
    label();
    refresh?.(q);
    change(state.recall);
    if (focus) {
      writing = true;
      state.setEntity(q.who.at(-1) || "user");
      writing = false;
    }
  }

  function close(focus = true) {
    if (!panel.open) { return; }
    panel.close();
    panel.replaceChildren();
    observer?.disconnect();
    observer = refresh = anchor = null;
    pause(false);
    if (focus) { container.focus({ preventScroll: true }); }
  }

  function open(x, y, target) {
    if (panel.open || !container.isConnected || container.hidden || container.inert ||
        state.view !== "web") {
      return;
    }
    state.pause();
    pause(true);
    const old = state.recall;
    const who = target === undefined ? old?.who ??
      (state.entityId === "user" ? [] : [state.entityId]) : target ? [target] : [];
    panel.setAttribute("aria-label", t("recall.open"));
    const bar = node(panel, "div", "bar");
    const count = node(bar, "strong", "count");
    count.setAttribute("role", "status");
    const clear = button(bar, "clear", t("recall.clear"), () => {
      search.value = "";
      update({ who: [], period: "all" }, true);
      fillNames();
      exit.focus({ preventScroll: true });
    });
    const exit = button(bar, "close", "×", () => close());
    exit.setAttribute("aria-label", t("card.close"));
    exit.autofocus = true;

    const filters = node(panel, "div", "filters");
    const heading = node(filters, "div", "heading");
    node(heading, "strong", "title", t("recall.who"));
    const search = node(heading, "input", "search");
    search.type = "search";
    search.placeholder = t("recall.search");
    search.setAttribute("aria-label", search.placeholder);
    search.hidden = data.subjects.length < 9;
    const names = node(filters, "div", "names");
    names.setAttribute("role", "group");
    names.setAttribute("aria-label", t("recall.who"));
    const when = node(filters, "div", "heading");
    node(when, "strong", "title", t("recall.when"));
    const dates = node(when, "span", "dates");
    const presets = node(filters, "div", "presets");
    const periods = ["week", "month", "year", "all"];
    const periodButtons = periods.map(period =>
      button(presets, "period", t("recall." + period), () => update({ ...q, period })));
    const track = node(filters, "div", "track");
    const thumbs = ["from", "to"].map(key => {
      const slider = node(track, "input", key);
      slider.type = "range";
      slider.setAttribute("aria-label", t("recall." + key));
      slider.addEventListener("input", () => {
        const value = Number(slider.value);
        const from = key === "from" ? Math.min(value, q.to) : q.from;
        const to = key === "to" ? Math.max(value, q.from) : q.to;
        update({ ...q, period: "range", from, to });
      });
      return slider;
    });
    const list = node(panel, "div", "list");
    list.setAttribute("aria-label", t("recall.newest"));
    list.setAttribute("role", "region");
    list.tabIndex = 0;

    let q;
    function dot(el, id) { el.style.setProperty("--who", hue(id)); }
    function fillNames(limit = 60) {
      const found = data.subjectsMatching(search.value).filter(e => !q.who.includes(e.id));
      names.replaceChildren();
      for (const e of [...q.who.map(data.entity), ...found.slice(0, limit)]) {
        const id = e.id;
        const label = data.fullName(id);
        const selected = q.who.includes(id);
        const b = button(names, "chip", label, () => {
          const remove = q.who.includes(id);
          const who = remove ? q.who.filter(i => i !== id) : [...q.who, id];
          b.setAttribute("aria-pressed", String(!remove));
          update({ ...q, who }, true);
        });
        b.title = label + " · " + t("type." + e.type);
        b.setAttribute("aria-pressed", String(selected));
        dot(b, id);
      }
      if (!found.length && !q.who.length) { node(names, "span", "empty", t("recall.noNames")); }
      if (found.length > limit) {
        button(names, "more", t("recall.more"), () => fillNames(limit + 60));
      }
    }
    search.addEventListener("input", () => { names.scrollTop = 0; fillNames(); });

    function card(parent, m) {
      const row = node(parent, "article", "card");
      const pick = button(row, "go", "", () => { close(); choose(m, q.who); });
      const time = node(pick, "span", "day", memoryDate(m));
      time.append(" · " + t("kind." + m.kind));
      node(pick, "span", "text", m.statement).dir = "auto";
      const people = node(pick, "span", "people");
      for (const id of data.anchors(m)) {
        dot(node(people, "span", "name", data.displayName(id)), id);
      }
      if (!QMPrefs.trial) { button(row, "source", t("recall.source") + " ↗", () => openMemory(m)); }
    }

    refresh = next => {
      const redraw = !q;
      q = next;
      count.textContent = tn("hover.memories", q.rows.length);
      clear.disabled = !state.recall;
      if (redraw) { fillNames(); }
      periodButtons.forEach((b, i) => {
        b.setAttribute("aria-pressed", String(q.period === periods[i]));
      });
      const days = [q.from, q.to];
      const strings = days.map(day => formatDate(midnight(day)));
      dates.textContent = strings.join(" – ");
      thumbs.forEach((s, i) => {
        s.min = q.min;
        s.max = q.max;
        s.value = days[i];
        s.setAttribute("aria-valuetext", strings[i]);
        const pct = 100 * (days[i] - q.min) / Math.max(1, q.max - q.min);
        track.style.setProperty(i ? "--to" : "--from", pct + "%");
      });
      observer?.disconnect();
      observer = results(list, q.rows, card);
    };
    update({ period: "all", ...old, who }, target !== undefined);
    anchor = [x ?? (window.innerWidth / 2), y ?? 80];
    panel.showModal();
    position(panel, ...anchor);
  }

  panel.addEventListener("cancel", ev => { ev.preventDefault(); close(); });
  panel.addEventListener("keydown", ev => {
    ev.stopPropagation();
    if (ev.key === "Escape" && !ev.isComposing) { ev.preventDefault(); close(); }
  });
  panel.addEventListener("pointerdown", ev => {
    if (ev.target === panel) {
      const r = panel.getBoundingClientRect();
      if (ev.clientX < r.left || ev.clientX > r.right ||
          ev.clientY < r.top || ev.clientY > r.bottom) { close(); }
    }
  });
  const resize = () => { if (anchor) { position(panel, ...anchor); } };
  window.addEventListener("resize", resize, { signal });
  window.visualViewport?.addEventListener("resize", resize, { signal });
  const consumed = listenForRecall(container, canvas, (x, y) => open(x, y, hit(x, y)), signal);
  document.addEventListener("keydown", ev => {
    if (state.view !== "web" || ev.repeat) { return; }
    const key = shortcut(ev);
    if (key === "ContextMenu" || (ev.shiftKey && key === "F10") || key === "r") {
      ev.preventDefault();
      open();
    }
  }, { signal });
  label();
  const off = [
    state.on("time", () => {
      if (state.recall && state.recall.max !== dayOf(state.moment.at)) { update(state.recall); }
    }),
    state.on("entity", id => {
      if (!writing && state.recall && state.view === "web") {
        update({ ...state.recall, who: [id] });
      }
    }),
    state.on("lang", label),
  ];
  return {
    consumed,
    hide() { close(false); },
    dispose() {
      close(false);
      lifetime.abort();
      off.forEach(fn => fn());
      dock.remove();
      panel.remove();
    },
  };
}
