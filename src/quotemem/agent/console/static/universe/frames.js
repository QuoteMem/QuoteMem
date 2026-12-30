/* One clock for the 3D views and Play. A manually stepped clock supplies its own cadence.
   The stage stays mounted while asleep so the last picture survives an interruption. */
const ACTIVE = 1000 / 60;
const STEADY = 1000 / 40;
const AMBIENT = 1000 / 30;
const STILL = 1000;
const AWAY = 4000;
const IDLE = 30000;

export function createFrameLoop(draw, { busy, steady, still, resume, pause, playback } = {}) {
  const manual = Boolean(window.__vt || window.__pwClock);
  const held = new Set();
  const events = new AbortController();
  const listen = (target, name, fn, capture = false) => {
    target.addEventListener(name, fn, { signal: events.signal, capture, passive: true });
  };
  let running = false, sleeping = true;
  let raf = null, timer = null, away = Infinity;
  let touched = 0, active = 0, hover = 0, next = 0, period = 0;
  let sent = null, interval = 0;

  function sleep() {
    if (running && !sleeping) { pause?.(); }
    if (raf !== null) { window.cancelAnimationFrame(raf); raf = null; }
    if (timer !== null) { window.clearTimeout(timer); timer = null; }
    sleeping = true;
    held.clear();
    sent = null;
    period = interval = 0;
  }
  function request() {
    if (raf === null) { raf = window.requestAnimationFrame(frame); }
  }
  function wake() {
    if (!running || document.hidden) { return; }
    touched = performance.now();
    if (sleeping || timer !== null) {
      if (timer !== null) { window.clearTimeout(timer); timer = null; }
      resume?.();
      period = 0;
      sleeping = false;
      request();
    }
  }
  function input(event) {
    if (!running || document.hidden) { return; }
    wake();
    const { type, code, pointerId } = event;
    const key = pointerId ?? (code || event.key);
    if (type === "pointermove" && !event.buttons) {
      held.delete(key);
      hover = touched + 150;
      return;
    }
    if (type === "keydown" || type === "pointerdown") { held.add(key); }
    else if (type !== "pointermove") { held.delete(key); }
    if (away !== Infinity) { away = touched + AWAY; }
    if (!event.repeat) { active = touched + 900; }
  }
  function frame(now) {
    raf = null;
    if (!running || sleeping) { return; }
    if (manual) {
      request();
      if (!document.hidden) { draw(now); }
      return;
    }
    if (document.hidden || now >= away) { sleep(); return; }
    const hand = held.size > 0 || now < active;
    const moving = busy?.();
    const playing = playback || document.body.classList.contains("is-playing");
    if (hand || moving || playing) { touched = now; }
    if (now - touched >= IDLE) { sleep(); return; }

    // Measure the first refresh after submission. The wait for our deadline is deliberate.
    if (sent !== null) { interval = (now - sent) / 1000; sent = null; }
    const cruising = hand && now >= active && !moving && steady?.();
    const ms = playback ? AMBIENT : cruising ? STEADY : hand || moving ? ACTIVE :
      !playing && now >= hover && still?.() ? STILL : AMBIENT;
    if (ms !== period) {
      if (period === STILL) { resume?.(); }
      const keep = period && (ms > period || period === STEADY) && ms !== STILL;
      next = keep ? next + ms - period : now;
      period = ms;
    }
    // With a steady control, fit whole refreshes into 25 ms without exceeding 60 fps.
    // That gives one tick at 60 Hz, three at 120 or 144 Hz.
    const early = ms === STEADY ? Math.min(ms - ACTIVE + 0.5, interval * 1000 - 0.5) : 0.5;
    if (now + early < next) { request(); return; }
    if (ms === STEADY) { next = now; }
    // Carry the fractional refresh forward (e.g. two or three ticks at 144 Hz).
    next += ms;
    if (next <= now) { next = now + ms; }
    if (ms === STILL) {
      interval = 0;
      timer = window.setTimeout(() => { timer = null; request(); }, ms - 8);
    } else {
      sent = now;
      request();
    }
    draw(now);
  }
  if (!manual) {
    for (const name of ["keydown", "keyup", "wheel", "pointerdown", "pointermove",
      "pointerup", "pointercancel", "lostpointercapture", "click"]) {
      listen(window, name, input, true);
    }
    listen(window, "blur", () => { away = performance.now() + AWAY; held.clear(); });
    listen(window, "focus", () => { away = Infinity; wake(); });
    listen(window, "resize", wake);
  }
  listen(document, "visibilitychange", () => {
    if (document.hidden) { sleep(); }
    else { away = Infinity; wake(); }
  });
  function start() {
    if (running) { return; }
    running = true;
    wake();
  }
  function stop() { running = false; sleep(); }
  return {
    start, stop, wake,
    get running() { return running; },
    get interval() { return manual ? null : interval; },
    get moving() { return period === ACTIVE || period === STEADY; },
    dispose() { stop(); events.abort(); },
  };
}

// The meter counts submitted frames. A sleeping view has no current samples.
export function createFrameMeter(container, visible, renderer, tierName) {
  const N = 240;
  const dts = new Float32Array(N);
  const cpus = new Float32Array(N);
  const jss = new Float32Array(N);
  const sorted = new Float32Array(N);
  let i = 0;
  let filled = 0;
  let since = 0;
  let el = null;
  if (visible) {
    el = document.createElement("div");
    el.className = "fps-readout";
    el.setAttribute("aria-hidden", "true");
    container.appendChild(el);
  }
  function stats() {
    const out = {
      fps: 0, ms: 0, p95: 0, worst: 0, cpuMs: 0, jsMs: 0, jsP95: 0,
      frames: filled, tier: tierName(), calls: 0, triangles: 0, points: 0,
    };
    const n = filled;
    if (!n) { return out; }
    let sum = 0;
    let cpu = 0;
    let js = 0;
    let worst = 0;
    for (let k = 0; k < n; k++) { js += jss[k]; sorted[k] = jss[k]; }
    out.jsP95 = sorted.subarray(0, n).sort()[Math.min(n - 1, Math.floor(n * 0.95))];
    for (let k = 0; k < n; k++) {
      sum += dts[k];
      cpu += cpus[k];
      worst = Math.max(worst, dts[k]);
      sorted[k] = dts[k];
    }
    const view = sorted.subarray(0, n).sort();
    out.ms = (sum / n) * 1000;
    out.fps = n / sum;
    out.p95 = view[Math.min(n - 1, Math.floor(n * 0.95))] * 1000;
    out.worst = worst * 1000;
    out.cpuMs = cpu / n;
    out.jsMs = js / n;
    out.calls = renderer.info.render.calls;
    out.triangles = renderer.info.render.triangles;
    out.points = renderer.info.render.points;
    return out;
  }
  function publish() {
    if (!el) { return; }
    const s = stats();
    el.textContent = [
      s.fps.toFixed(0) + " fps", s.ms.toFixed(1) + " ms", "p95 " + s.p95.toFixed(1),
      "js " + s.jsMs.toFixed(1), "cpu " + s.cpuMs.toFixed(1), s.tier, s.calls + " calls",
    ].join(" · ");
    el.dataset.stats = JSON.stringify(s);
  }
  return {
    frame(dt, jsMs, renderMs) {
      if (dt <= 0) { return; }
      dts[i] = dt;
      cpus[i] = jsMs + renderMs;
      jss[i] = jsMs;
      i = (i + 1) % N;
      filled = Math.min(N, filled + 1);
      since += dt;
      if (el && since >= 0.5) {
        since = 0;
        publish();
      }
    },
    stats,
    reset() { i = filled = since = 0; publish(); },
    dispose() { if (el) { el.remove(); } },
  };
}
