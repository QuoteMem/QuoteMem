// A clockwise quarter turn puts the picture's origin at the top right.
// Read the actual element box so the map and canvas can have different origins.
export function walkPoint({ clientX, clientY }, element) {
  const r = element.getBoundingClientRect();
  return element.closest(".is-turned")
    ? { x: clientY - r.top, y: r.right - clientX }
    : { x: clientX - r.left, y: clientY - r.top };
}

const UPRIGHT = "quotemem.universe.upright";

// Borrow the screen only for this visit. A pending request may finish after
// the user has already left, or chosen to play upright.
export function walkScreen(container, surface, toggle, hud, t, clear, leave) {
  const root = document.documentElement, orientation = window.screen?.orientation;
  let upright = QMPrefs.getItem(UPRIGHT, true) === "1";
  let session, phone, ownsEntry, requested, locking, seated;
  let turn, tools, full;
  const moved = new Map();

  // Opened from the home screen, the page has the whole screen already.
  const filled = () => Boolean(document.fullscreenElement || window.navigator.standalone ||
    ["standalone", "fullscreen"].some(mode => window.matchMedia(`(display-mode: ${mode})`).matches));
  function label() {
    if (full) { full.textContent = t("real.roam.full"); full.hidden = filled(); }
    if (!turn) { return; }
    turn.textContent = t(upright ? "real.roam.sideways" : "real.roam.upright");
    turn.setAttribute("aria-pressed", String(!upright));
  }
  function layout() {
    clear();
    const portrait = window.innerHeight > window.innerWidth;
    const turned = portrait && phone && !upright && !seated;
    container.classList.toggle("is-turned", turned);
    label();
  }
  // The screen and the way it is held are two permissions: a page may get only the first.
  async function take() {
    try {
      if (!document.fullscreenElement) {
        await root.requestFullscreen();
        requested = true;
      }
      if (!session) { release(); return true; }
      if (phone && !upright && orientation?.lock && document.fullscreenElement) {
        locking = true;
        orientation.lock("landscape").catch(() => {}); // the picture turns instead
      }
      return true;
    } catch { return false; }
  }
  function unlock() {
    if (!locking) { return; }
    locking = false;
    try { orientation.unlock(); } catch { /* already released */ }
  }
  async function release() {
    unlock();
    const ours = requested;
    requested = false;
    if (ours && document.fullscreenElement === root) {
      try { await document.exitFullscreen(); } catch { /* already leaving */ }
    }
  }
  function borrow(el, parent) {
    if (!el) { return; }
    const marker = document.createComment("");
    el.replaceWith(marker);
    moved.set(el, marker);
    parent.append(el);
  }
  function start() {
    if (!window.matchMedia?.("(pointer: coarse)").matches || !window.navigator?.maxTouchPoints) { return; }
    phone = Math.min(screen.width, screen.height) < 600;
    session = new AbortController();
    const { signal } = session;
    container.classList.add("is-handheld");
    tools = document.createElement("div");
    tools.className = "roam-tools";
    surface.append(tools);
    borrow(hud.eyes, tools);
    borrow(hud.bring, tools);
    borrow(container.querySelector(".recall-dock"), tools);
    if (phone) {
      turn = document.createElement("button");
      turn.type = "button";
      turn.className = "roam-turn";
      turn.addEventListener("click", () => {
        upright = !upright;
        QMPrefs.setItem(UPRIGHT, upright ? "1" : "0", true);
        if (upright) { unlock(); } else if (!filled() || document.fullscreenElement) { take(); }
        layout();
      });
      tools.append(turn);
      try {
        history.pushState(history.state, "");
        ownsEntry = true;
      } catch { /* Some embedded pages have no history. */ }
      window.addEventListener("popstate", () => { ownsEntry = false; leave(); }, { signal });
      take();
    }
    // A thumb at the edge can end the full screen without meaning to. The walk goes on, and the
    // button that brings the full screen back appears.
    full = document.createElement("button");
    full.type = "button";
    full.className = "roam-full";
    full.addEventListener("click", async () => {
      if (!await take()) { hud.tell("real.roam.fullHow"); }
    });
    tools.append(full);
    document.addEventListener("fullscreenchange", () => {
      if (!document.fullscreenElement) { requested = locking = false; }
      label();
    }, { signal });
    borrow(toggle, tools);
    for (const el of container.querySelectorAll(".place-credit,.qm-twin-credits")) { borrow(el, surface); }
    window.addEventListener("resize", layout, { signal });
    surface.addEventListener("contextmenu", ev => {
      if (ev.pointerType === "mouse" || ev.pointerType === "pen") { return; }
      ev.preventDefault();
      ev.stopPropagation();
    }, { signal, capture: true });
    // All thumbs, including secondary ones, activate buttons on pointerup. A touch ends at the
    // element it began on, even if that one has left the page by then (a card that closed), so the
    // listener is there: the browser's own click would fall on whatever lies under it now.
    const noClick = ev => {
      if (!ev.target.closest("select,a,summary") && ev.cancelable) { ev.preventDefault(); }
    };
    surface.addEventListener("touchstart", ev => {
      ev.target.addEventListener("touchend", noClick, { passive: false, signal });
    }, { passive: true, signal, capture: true });
    layout();
  }
  function stop() {
    if (!session) { return; }
    session.abort();
    session = null;
    release();
    if (ownsEntry) { ownsEntry = false; history.back(); }
    for (const [el, marker] of moved) { marker.replaceWith(el); }
    moved.clear();
    tools.remove();
    turn = full = null;
    container.classList.remove("is-handheld", "is-turned");
  }
  return { start, stop, label, lend(on) { seated = on; layout(); }, get active() { return Boolean(session); } };
}
