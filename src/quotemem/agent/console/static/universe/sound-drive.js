/* QuoteMem memory universe: vehicle sound synthesis and mixing on any BaseAudioContext.

   Built on first use and released after RELEASE_S of silence. No DOM, no place names, no
   per-frame allocations, and no per-frame Web Audio node creation during steady driving.

   Node budget:
     - User's car: 12 persistent nodes (three pitch-locked engine range loops into a cabin/load
       low-pass, one filtered-noise road/wind stream, and one high-Q resonant slip/reverse branch
       fed by the same noise source) plus at most 1 active two-node one-shot slot (door, starter,
       engine-off, impact) = at most 14 nodes alive at any instant.
     - User's bicycle: 7 persistent nodes (freewheel pawl tick, chain mesh, rim-brake/tyre rub),
       swapped with the car rig so the two never stack.
     - Nearby traffic: up to 3 nearest slots within OTHER_RANGE m, 4 nodes per slot
       (loop source, distance low-pass, stereo panner, distance gain). */

export const RELEASE_S = 60;
export const OTHER_CAP = 3;
export const OTHER_RANGE = 45;
export const GEARS = 5;

export const DRIVE_CLIPS = Object.freeze([
  "car-idle.ogg",
  "car-mid.ogg",
  "car-high.ogg",
  "car-start.ogg",
  "car-off.ogg",
  "car-door-open.ogg",
  "car-door-close.ogg",
  "car-crash.ogg",
]);

export function driveFiles() {
  return [...DRIVE_CLIPS];
}

// Native firing fundamentals (Hz) of the three recorded engine loops (RPM = 30 * f0).
const LOOP_HZ = Object.freeze({ idle: 42.8, mid: 66.0, high: 103.0 });
const IDLE_RPM = 960;
const REV_RATIO = 215;
// Five forward ratios (RPM per m/s) and upshift/downshift speeds (m/s) covering 0..100 km/h.
const GEAR_RATIO = Object.freeze([560, 335, 198, 132, 94]);
const SHIFT_UP = Object.freeze([4.8, 8.4, 14.2, 21.0]);
const SHIFT_DOWN = Object.freeze([3.1, 6.2, 11.0, 16.8]);
const LONG_RATIO = [510, 340, 246, 188, 150, 123, 104];
const LONG_UP = [8, 12, 17, 22, 28, 35];
const LONG_DOWN = [6, 10, 14, 19, 24, 31];
const SHIFT_DIP_S = 0.12;

// Calibrated to the 48 kHz post bus: idle sits near -24 dBFS, full load near -14 dBFS.
const IDLE_LEVEL = 0.37;
const LOAD_LEVEL = 1.08;
const COAST_LEVEL = 0.43;
const OTHER_LEVEL = 0.24;

const { abs, cos, exp, max, min, PI, pow, round, sin, sqrt } = Math;
const clamp = (x, a, b) => (x < a ? a : x > b ? b : x);
const smooth = (a, b, x) => {
  const t = clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
};

function seeded(seed) {
  let a = seed >>> 0 || 0x51ed270b;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// Smooth out any AAC MDCT frame-padding jump once when a loop buffer is decoded.
function sealLoop(ctx, buf) {
  if (!buf || typeof buf.getChannelData !== "function") { return buf; }
  const d = buf.getChannelData(0);
  const len = d.length;
  if (len < 4096 || abs(d[0] - d[len - 1]) < 0.0025) { return buf; }
  const xf = min(1024, len >> 4);
  // The tail is already playing under the head. End at the start of
  // that overlap, or the last sample just moves the click one frame back.
  const end = len - xf;
  const loop = ctx.createBuffer(buf.numberOfChannels || 1, end, buf.sampleRate || ctx.sampleRate);
  for (let channel = 0; channel < (buf.numberOfChannels || 1); channel++) {
    const src = buf.getChannelData(channel), dst = loop.getChannelData(channel);
    dst.set(src.subarray(0, end));
    for (let i = 0; i < xf; i++) {
      const w = 0.5 - 0.5 * cos((PI * i) / xf);
      dst[i] = src[i] * w + src[end + i] * (1 - w);
    }
  }
  return loop;
}

// Seamless pink noise for tyre, wind, snow, brake rub and resonant slip synthesis.
function makeRoadNoise(ctx, rand) {
  const sr = ctx.sampleRate;
  const xf = max(64, round(0.35 * sr));
  const len = max(256, round(4.5 * sr));
  const total = len + xf;
  const raw = new Float32Array(total);
  let b0 = 0, b1 = 0, b2 = 0, sum = 0;
  for (let i = 0; i < total; i++) {
    const w = rand() * 2 - 1;
    b0 = 0.99765 * b0 + w * 0.099046;
    b1 = 0.963 * b1 + w * 0.2965164;
    b2 = 0.57 * b2 + w * 1.0526913;
    const v = b0 + b1 + b2 + w * 0.1848;
    raw[i] = v;
    sum += v * v;
  }
  const scale = 0.22 / sqrt(sum / total || 1);
  const buf = ctx.createBuffer(1, len, sr);
  const d = buf.getChannelData(0);
  for (let i = 0; i < len; i++) {
    if (i < xf) {
      const a = (i / xf) * PI * 0.5;
      d[i] = (raw[i] * sin(a) + raw[len + i] * cos(a)) * scale;
    } else {
      d[i] = raw[i] * scale;
    }
  }
  return buf;
}

// Clean harmonic fallback loop used while a recorded engine clip is still decoding.
function makeEngineFallback(ctx, f0, sixteen = false) {
  const sr = ctx.sampleRate;
  const cycles = sixteen ? 32 : max(8, round(0.45 * f0));
  const len = max(128, round((cycles * sr) / f0));
  const buf = ctx.createBuffer(1, len, sr);
  const d = buf.getChannelData(0);
  const w0 = (2 * PI * cycles) / len;
  let sum = 0;
  for (let i = 0; i < len; i++) {
    const ph = w0 * i;
    // Two crank turns per cycle. Four banks put sixteen pulses over a
    // lower exhaust note, with slight differences in their arrival times.
    const pulse = 4 * ph + 0.24 * sin(ph) + 0.12 * sin(ph / 4);
    const v = sixteen ? 0.53 * sin(ph) + 0.37 * sin(2 * ph + 0.3) + 0.27 * sin(ph / 2)
      + (0.38 + 0.09 * sin(ph / 4)) * sin(pulse) + 0.17 * sin(2 * pulse) + 0.08 * sin(3 * pulse)
      : 0.42 * sin(ph) + 0.36 * sin(2 * ph + 0.4) + 0.24 * sin(3 * ph + 1.1)
      + 0.14 * sin(4 * ph + 0.2) + 0.08 * sin(5 * ph + 1.7) + 0.05 * sin(6 * ph);
    d[i] = v;
    sum += v * v;
  }
  const scale = 0.15 / sqrt(sum / len || 1);
  for (let i = 0; i < len; i++) { d[i] *= scale; }
  return buf;
}

// Delicate bicycle freewheel pawl ticks (14 clicks per loop, damped dual-resonance impulses).
function makeFreewheelBuffer(ctx, rand) {
  const sr = ctx.sampleRate;
  const len = max(256, round(1.0 * sr));
  const buf = ctx.createBuffer(1, len, sr);
  const d = buf.getChannelData(0);
  const clicks = 14;
  for (let c = 0; c < clicks; c++) {
    const start = round((c * len) / clicks);
    const amp = 0.85 + 0.3 * rand();
    const span = min(len - start, max(16, round(0.0055 * sr)));
    for (let k = 0; k < span; k++) {
      const t = k / sr;
      const env = exp(-t * 1450);
      const metal = sin(2 * PI * 3350 * t) * 0.65 + sin(2 * PI * 5850 * t + 0.7) * 0.35;
      d[start + k] += amp * env * (metal * 0.75 + (rand() * 2 - 1) * 0.25) * 0.18;
    }
  }
  return buf;
}

// Soft bicycle chain-roller mesh with gentle pedal-stroke cadence.
function makeChainBuffer(ctx, rand) {
  const sr = ctx.sampleRate;
  const len = max(256, round(1.2 * sr));
  const buf = ctx.createBuffer(1, len, sr);
  const d = buf.getChannelData(0);
  const links = 24;
  let lp = 0, hp = 0;
  for (let i = 0; i < len; i++) {
    const u = i / len;
    const w = rand() * 2 - 1;
    lp += 0.28 * (w - lp);
    hp += 0.08 * (lp - hp);
    const link = 0.55 + 0.45 * sin(2 * PI * links * u);
    const stroke = 0.68 + 0.32 * sin(2 * PI * 2 * u);
    d[i] = (lp - hp) * link * stroke * 0.14;
  }
  return buf;
}

/* Pre-allocated mutable state carrier so a caller can fill and report a frame with zero heap
   allocation. */
export function createDriveState() {
  return {
    kind: "",        // "" | "car" | "bike"
    design: "",
    aboard: false,
    boarding: false, // animated door-entry in progress
    leaving: false,
    running: false,  // boarding a car whose engine was left running
    door: 0,         // door angle (rad)
    speed: 0,        // signed m/s
    pedal: 0,        // -1..1
    brake: 0,        // 0..1
    steer: 0,        // -1..1
    fast: false,
    impact: 0,       // >= 0, collision Δv / impulse intensity in m/s
    inside: false,   // first-person cabin view
    snow: false,     // winter snow surface
    dt: 1 / 60,
    othersCount: 0,
    othersDist: new Float32Array(OTHER_CAP),
    othersPan: new Float32Array(OTHER_CAP),
    othersSpeed: new Float32Array(OTHER_CAP),
    othersBike: new Uint8Array(OTHER_CAP),
  };
}

export function createDrive(ctx, out, opts = {}) {
  const rand = seeded(opts.seed === undefined ? 7 : opts.seed);
  const loadClip = typeof opts.loadClip === "function" ? opts.loadClip : null;
  const buffers = new Map();
  const requested = new Set();
  let disposed = false;

  // Shared procedural buffers, built lazily at the first active vehicle frame.
  let shared = null;
  function ensureShared() {
    if (!shared) {
      shared = {
        road: makeRoadNoise(ctx, rand),
        idle: makeEngineFallback(ctx, LOOP_HZ.idle),
        mid: makeEngineFallback(ctx, LOOP_HZ.mid),
        high: makeEngineFallback(ctx, LOOP_HZ.high),
        tick: makeFreewheelBuffer(ctx, rand),
        chain: makeChainBuffer(ctx, rand),
      };
    }
    return shared;
  }

  // Live node tracking for strict verification of the 14-node and 5-node caps.
  let userNodeCount = 0;
  let otherSlotNodes = 0;
  let carRig = null;
  let bikeRig = null;
  let shot = null;          // { src, gain, end }
  const otherSlots = [];    // up to OTHER_CAP items of { src, lp, pan, gain }

  // Vehicle state machine (gear, smoothed revolutions, ignition and door transitions).
  let gear = 1;
  let rpm = IDLE_RPM;
  let load = 0;
  let shiftUntil = -1;
  let ignition = "off";     // "off" | "waiting" | "starting" | "on"
  let startAt = -1;
  let catchAt = -1;
  let pendingCloseAt = -1;
  let wasAboard = false;
  let wasKind = "";
  let outside = false;      // the last frame heard was one on foot, so the next one aboard is a boarding
  let slide = 0;            // how far the tyres have let go, 0..1
  let maxDoorSeen = 0;
  let doorOpened = false;
  let doorClosed = false;
  let exitTurnedOff = false;
  let exitOpened = false;
  let exitClosed = false;
  let lastImpactAt = -1, lastContactAt = -1, lastHit = 0;
  let lastUserAt = -Infinity;
  let lastOtherAt = -Infinity;
  let lastFrameAt = -Infinity;
  let quieted = true;

  function blockRate(param) {
    try { param.automationRate = "k-rate"; } catch (e) { /* older engines */ }
  }
  function makeGain(v, to) {
    const g = ctx.createGain();
    g.gain.value = v;
    if (to) { g.connect(to); }
    return g;
  }
  function startLoop(buf, to, rate = 1, at = lastFrameAt) {
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.loop = true;
    src.playbackRate.value = rate;
    src.connect(to);
    src.start(max(ctx.currentTime, at));
    return src;
  }

  // Disconnecting a node also removes it from earlier, unrendered frames.
  // Keep the old path until its scheduled stop, or release it now for live audio.
  function retire(src, at, ...path) {
    const disconnect = () => {
      try { src.disconnect(); for (const node of path) { node.disconnect(); } } catch (e) { /* disconnected */ }
    };
    if (at > ctx.currentTime) {
      src.onended = disconnect;
      src.stop(at);
    } else {
      src.onended = null;
      try { src.stop(); } catch (e) { /* already stopped */ }
      disconnect();
    }
  }

  function clearShot(at) {
    if (!shot) { return; }
    const cur = shot;
    shot = null;
    userNodeCount = max(0, userNodeCount - 2);
    retire(cur.src, at, cur.gain);
  }

  function playShot(name, level, t, rate = 1, muffled = false) {
    const buf = buffers.get(name);
    if (!buf || disposed) { return false; }
    clearShot(t);
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.playbackRate.value = rate;
    const g = makeGain(level, muffled && carRig ? carRig.engFilter : out);
    src.connect(g);
    userNodeCount += 2;
    const item = { src, gain: g, end: t + (buf.duration || 0.5) / max(0.25, rate) };
    shot = item;
    src.onended = () => {
      if (shot === item) {
        shot = null;
        userNodeCount = max(0, userNodeCount - 2);
      }
      try { src.disconnect(); g.disconnect(); } catch (e) { /* disconnected */ }
    };
    src.start(max(ctx.currentTime, t));
    return true;
  }

  function requestClips() {
    if (!loadClip) { return; }
    for (let i = 0; i < DRIVE_CLIPS.length; i++) {
      const name = DRIVE_CLIPS[i];
      if (!requested.has(name)) {
        requested.add(name);
        Promise.resolve(loadClip(name)).then((buf) => {
          if (buf && !disposed) { setClip(name, buf); }
        }, () => {});
      }
    }
  }

  function swapLoopSource(holder, key, gainNode, buf, at = lastFrameAt) {
    const prev = holder[key];
    const rate = prev ? prev.playbackRate.value : 1;
    if (prev) { retire(prev, at); }
    holder[key] = startLoop(buf, gainNode, rate, at);
  }

  function dropBike(at) {
    if (!bikeRig) { return; }
    clearShot(at);
    const r = bikeRig;
    bikeRig = null;
    retire(r.tickSrc, at, r.tickGain);
    retire(r.chainSrc, at, r.chainGain);
    retire(r.roadSrc, at, r.roadFilter, r.roadGain);
    userNodeCount = 0;
  }

  function dropCar(at) {
    if (!carRig) { return; }
    clearShot(at);
    const r = carRig;
    carRig = null;
    retire(r.idleSrc, at, r.idleGain, r.engFilter);
    retire(r.midSrc, at, r.midGain);
    retire(r.highSrc, at, r.highGain);
    retire(r.roadSrc, at, r.roadFilter, r.roadGain, r.auxFilter, r.auxGain);
    userNodeCount = 0;
  }

  function ensureCar(sixteen) {
    if (carRig && carRig.sixteen !== sixteen) { dropCar(lastFrameAt); }
    if (carRig) { return carRig; }
    dropBike(lastFrameAt);
    requestClips();
    const sh = ensureShared();
    const engFilter = ctx.createBiquadFilter();
    engFilter.type = "lowpass";
    engFilter.frequency.value = 1500;
    engFilter.Q.value = 0.7;
    blockRate(engFilter.frequency);
    engFilter.connect(out);

    const idleGain = makeGain(0, engFilter);
    const midGain = makeGain(0, engFilter);
    const highGain = makeGain(0, engFilter);
    const loop = key => sixteen
      ? (sh[key + "16"] ??= makeEngineFallback(ctx, LOOP_HZ[key], true))
      : buffers.get("car-" + key + ".ogg") || sh[key];
    const idleSrc = startLoop(loop("idle"), idleGain);
    const midSrc = startLoop(loop("mid"), midGain);
    const highSrc = startLoop(loop("high"), highGain);

    const roadFilter = ctx.createBiquadFilter();
    roadFilter.type = "lowpass";
    roadFilter.frequency.value = 450;
    roadFilter.Q.value = 0.6;
    blockRate(roadFilter.frequency);
    const roadGain = makeGain(0, out);
    roadFilter.connect(roadGain);

    const auxFilter = ctx.createBiquadFilter();
    auxFilter.type = "bandpass";
    auxFilter.frequency.value = 1550;
    auxFilter.Q.value = 16;
    blockRate(auxFilter.frequency);
    blockRate(auxFilter.Q);
    const auxGain = makeGain(0, out);
    auxFilter.connect(auxGain);

    const roadSrc = startLoop(sh.road, roadFilter);
    roadSrc.connect(auxFilter);

    // 12 persistent nodes: 4 sources, 5 gains, 3 filters.
    userNodeCount = 12;
    carRig = {
      sixteen, boost: 0,
      idleSrc, idleGain, midSrc, midGain, highSrc, highGain, engFilter,
      roadSrc, roadFilter, roadGain, auxFilter, auxGain,
    };
    return carRig;
  }

  function ensureBike() {
    if (bikeRig) { return bikeRig; }
    dropCar(lastFrameAt);
    const sh = ensureShared();
    const tickGain = makeGain(0, out);
    const tickSrc = startLoop(sh.tick, tickGain);
    const chainGain = makeGain(0, out);
    const chainSrc = startLoop(sh.chain, chainGain);
    const roadFilter = ctx.createBiquadFilter();
    roadFilter.type = "bandpass";
    roadFilter.frequency.value = 1150;
    roadFilter.Q.value = 1.4;
    blockRate(roadFilter.frequency);
    const roadGain = makeGain(0, out);
    roadFilter.connect(roadGain);
    const roadSrc = startLoop(sh.road, roadFilter);
    // 7 persistent nodes: 3 sources, 3 gains, 1 filter.
    userNodeCount = 7;
    bikeRig = { tickSrc, tickGain, chainSrc, chainGain, roadSrc, roadFilter, roadGain };
    return bikeRig;
  }

  function ensureOtherSlot(idx, bike) {
    while (otherSlots.length <= idx && otherSlots.length < OTHER_CAP) {
      requestClips();
      const sh = ensureShared();
      const lp = ctx.createBiquadFilter();
      lp.type = "lowpass";
      lp.frequency.value = 1100;
      lp.Q.value = 0.6;
      blockRate(lp.frequency);
      const pan = ctx.createStereoPanner();
      const gain = makeGain(0, out);
      lp.connect(pan);
      pan.connect(gain);
      const src = startLoop(bike ? sh.tick : buffers.get("car-mid.ogg") || sh.mid, lp, 0.75);
      // 4 nodes per other car (<= 5).
      otherSlotNodes += 4;
      otherSlots.push({ src, lp, pan, gain });
    }
    return otherSlots[idx] || null;
  }

  function dropOthers(at) {
    if (!otherSlots.length) { return; }
    for (let i = 0; i < otherSlots.length; i++) {
      const s = otherSlots[i];
      retire(s.src, at, s.lp, s.pan, s.gain);
    }
    otherSlots.length = 0;
    otherSlotNodes = 0;
  }

  function setClip(name, buf) {
    if (!buf || disposed) { return; }
    const clean = name === "car-idle.ogg" || name === "car-mid.ogg" || name === "car-high.ogg"
      ? sealLoop(ctx, buf) : buf;
    buffers.set(name, clean);
    if (carRig && !carRig.sixteen) {
      if (name === "car-idle.ogg") { swapLoopSource(carRig, "idleSrc", carRig.idleGain, clean); }
      else if (name === "car-mid.ogg") { swapLoopSource(carRig, "midSrc", carRig.midGain, clean); }
      else if (name === "car-high.ogg") { swapLoopSource(carRig, "highSrc", carRig.highGain, clean); }
    }
  }

  function silenceRig(t, tau = 0.04) {
    if (carRig) {
      carRig.idleGain.gain.setTargetAtTime(0, t, tau);
      carRig.midGain.gain.setTargetAtTime(0, t, tau);
      carRig.highGain.gain.setTargetAtTime(0, t, tau);
      carRig.roadGain.gain.setTargetAtTime(0, t, tau);
      carRig.auxGain.gain.setTargetAtTime(0, t, tau);
    }
    if (bikeRig) {
      bikeRig.tickGain.gain.setTargetAtTime(0, t, tau);
      bikeRig.chainGain.gain.setTargetAtTime(0, t, tau);
      bikeRig.roadGain.gain.setTargetAtTime(0, t, tau);
    }
    for (let i = 0; i < otherSlots.length; i++) {
      otherSlots[i].gain.gain.setTargetAtTime(0, t, tau);
    }
  }

  function resetBoardingState() {
    ignition = "off";
    startAt = -1;
    catchAt = -1;
    maxDoorSeen = 0;
    doorOpened = false;
    doorClosed = false;
    exitTurnedOff = false;
    exitOpened = false;
    exitClosed = false;
    gear = 1;
    rpm = IDLE_RPM;
    load = 0;
    shiftUntil = -1;
  }

  function stepCar(s, t, dt) {
    const sixteen = s.design === "hyper", r = ensureCar(sixteen);
    const door = max(0, Number(s.door) || 0);
    const speed = Number(s.speed) || 0;
    const v = abs(speed);
    const pedal = clamp(Number(s.pedal) || 0, -1, 1);
    const brake = clamp(Number(s.brake) || 0, 0, 1);
    const steer = clamp(Number(s.steer) || 0, -1, 1);

    // Boarding sequence: door open -> sit & door close -> starter -> idle.
    if (!wasAboard || wasKind !== "car") {
      resetBoardingState();
      pendingCloseAt = -1;
      slide = 0;
      if (!outside) {
        // The sound comes back or is switched on during a drive: the engine is simply running.
        ignition = s.leaving ? "off" : "on";
        doorOpened = doorClosed = !s.boarding;
        exitTurnedOff = s.leaving;
      } else if (s.running) {
        ignition = "on";
        if (!s.boarding && door < 0.05) { playShot("car-door-close.ogg", 0.36, t); doorClosed = true; }
      } else if (!s.boarding && door < 0.05 && !s.leaving) {
        // Reduced motion or already-seated instant board: door latch then starter then idle.
        doorOpened = true;
        doorClosed = true;
        if (playShot("car-door-close.ogg", 0.38, t)) {
          ignition = "waiting";
          startAt = t + 0.26;
        } else {
          ignition = "starting";
          startAt = t;
          catchAt = t + 0.12;
        }
      }
    }

    if (!s.leaving) {
      // Somebody stepped into the door's sweep and the driver had to stay in.
      if (exitTurnedOff) {
        ignition = "on";
        exitTurnedOff = exitOpened = exitClosed = false;
      }
      if (door > maxDoorSeen) { maxDoorSeen = door; }
      if (!doorOpened && door > 0.06) {
        doorOpened = true;
        playShot("car-door-open.ogg", 0.30, t);
      }
      if (!doorClosed && maxDoorSeen > 0.18 && door < 0.05) {
        doorClosed = true;
        if (ignition === "off") {
          if (playShot("car-door-close.ogg", 0.38, t)) {
            ignition = "waiting";
            startAt = t + 0.28;
          } else {
            ignition = "starting";
            startAt = t;
            catchAt = t + 0.1;
          }
        } else {
          playShot("car-door-close.ogg", 0.36, t);
        }
      }
      if (ignition === "waiting" && t >= startAt) {
        ignition = "starting";
        const played = playShot("car-start.ogg", 0.42, t);
        catchAt = t + (played ? 0.52 : 0.08);
      }
      if ((ignition === "waiting" || ignition === "starting") && (v > 0.25 || abs(pedal) > 0.1)) {
        // Pulling away immediately brings the engine up without hesitation.
        ignition = "on";
      } else if (ignition === "starting" && t >= catchAt) {
        ignition = "on";
      }
    } else {
      // Leaving sequence: brake to standstill -> engine off -> door open -> door close.
      if (!exitTurnedOff && v < 0.08) {
        exitTurnedOff = true;
        ignition = "off";
        playShot("car-off.ogg", 0.34, t);
      }
      if (exitTurnedOff && !exitOpened && door > 0.22 && (!shot || door > 0.55 || t >= shot.end - 0.05)) {
        exitOpened = true;
        playShot("car-door-open.ogg", 0.28, t);
      }
      if (exitOpened && !exitClosed && door < 0.05) {
        exitClosed = true;
        playShot("car-door-close.ogg", 0.36, t);
      }
    }

    // Impact thud scaled to collision force (car.impact, bodies hit, trees).
    const hit = Number(s.impact) || 0;
    if (hit > 0.15) {
      // Pushing against the same bumper delivers a train of small impulses.
      // A fresh, harder blow can still interrupt the first one.
      if (t - lastImpactAt > 0.09 && (t - lastContactAt > 0.28 || hit > max(3, lastHit * 1.5))) {
        lastImpactAt = t;
        lastHit = hit;
        const force = clamp(sqrt(hit / 18), 0.14, 1);
        const rate = 0.70 + 0.34 * force;
        playShot("car-crash.ogg", 0.16 + 0.58 * force, t, rate, force < 0.46);
      }
      lastContactAt = t;
    }

    // Forward gears with hysteresis, or reverse.
    let targetRpm = IDLE_RPM;
    const reversing = speed < -0.08 || (speed <= 0.05 && pedal < -0.1);
    if (reversing) {
      gear = -1;
      targetRpm = IDLE_RPM + v * REV_RATIO + (pedal < 0 ? 75 * abs(pedal) : 0);
    } else {
      if (gear < 1) { gear = 1; }
      const up = sixteen ? LONG_UP : SHIFT_UP, down = sixteen ? LONG_DOWN : SHIFT_DOWN;
      while (gear < (sixteen ? LONG_RATIO.length : GEARS) && v >= up[gear - 1]) {
        gear += 1;
        shiftUntil = t + SHIFT_DIP_S;
      }
      while (gear > 1 && v < down[gear - 2]) {
        gear -= 1;
      }
      const loadSlip = pedal > 0 && !s.leaving ? (s.fast ? 140 : 85) * pedal : 0;
      targetRpm = IDLE_RPM + v * (sixteen ? LONG_RATIO : GEAR_RATIO)[gear - 1] + loadSlip;
    }

    const rateK = 1 - exp(-dt * (targetRpm < rpm ? 13 : 16));
    rpm += (targetRpm - rpm) * (dt > 0 ? rateK : 1);

    const wantLoad = !s.leaving && ignition === "on" && abs(pedal) > 0.05 && pedal * speed >= -0.2
      ? clamp(abs(pedal) * (reversing ? 0.28 : s.fast ? 1 : 0.72), 0, 1) : 0;
    load += (wantLoad - load) * (dt > 0 ? 1 - exp(-dt * 10) : 1);

    // Pitch-locked crossfade across the three recorded engine ranges (rates stay near 1).
    const f0 = rpm / 30;
    r.idleSrc.playbackRate.setTargetAtTime(clamp(f0 / LOOP_HZ.idle, 0.55, 3.4), t, 0.025);
    r.midSrc.playbackRate.setTargetAtTime(clamp(f0 / LOOP_HZ.mid, 0.45, 2.6), t, 0.025);
    r.highSrc.playbackRate.setTargetAtTime(clamp(f0 / LOOP_HZ.high, 0.30, 2.0), t, 0.025);

    let wIdle = 1 - smooth(1220, 2150, rpm);
    let wHigh = smooth(2350, 3350, rpm);
    let wMid = max(0, 1 - wIdle - wHigh) + 0.25 * smooth(1300, 2000, rpm) * (1 - smooth(2700, 3500, rpm));
    // Under load, retain extra low-mid range weight for a deeper chest note while keeping rate near 1.
    wIdle += 0.22 * load * (1 - smooth(1650, 2350, rpm));
    wMid += 0.24 * load;
    const norm = 1 / max(0.001, sqrt(wIdle * wIdle + wMid * wMid + wHigh * wHigh));
    wIdle *= norm; wMid *= norm; wHigh *= norm;

    const alive = ignition === "on" ? 1 : 0;
    const shiftDip = t < shiftUntil ? 0.66 : 1;
    const moving = smooth(0.15, 2.5, v);
    const baseLevel = IDLE_LEVEL * (1 - moving) + (COAST_LEVEL + (LOAD_LEVEL - COAST_LEVEL) * load) * moving;
    const cabinTrim = s.inside ? 0.84 : 1;
    const engAmp = alive * baseLevel * shiftDip * cabinTrim * (sixteen ? 0.8 : 1);
    const tau = alive ? 0.045 : 0.14;

    r.idleGain.gain.setTargetAtTime(engAmp * wIdle, t, tau);
    r.midGain.gain.setTargetAtTime(engAmp * wMid, t, tau);
    r.highGain.gain.setTargetAtTime(engAmp * wHigh, t, tau);

    // Deeper & louder under load, softer when rolling, more muffled inside the cabin.
    const rpmBright = smooth(1000, 3700, rpm);
    let engCut = 820 + 980 * rpmBright + 540 * load;
    if (s.inside) { engCut *= 0.68; }
    r.engFilter.frequency.setTargetAtTime(engCut, t, 0.05);

    // Tyre and wind noise grow with speed; winter snow muffles the surface roll.
    const speedNorm = clamp(v / (sixteen ? 42 : 28), 0, 1);
    const roadAmp = pow(speedNorm, 1.32) * (s.snow ? 0.24 : 0.31) * (s.inside ? 0.78 : 1);
    let roadCut = 340 + 1320 * speedNorm;
    if (s.snow) { roadCut = 240 + 360 * speedNorm; }
    if (s.inside) { roadCut *= 0.72; }
    r.roadFilter.frequency.setTargetAtTime(roadCut, t, 0.06);
    r.roadGain.gain.setTargetAtTime(roadAmp, t, 0.06);

    // The same noise branch whistles under boost and vents on lift-off.
    r.boost += (alive * wantLoad * smooth(1400, 4400, rpm) - r.boost) * (1 - exp(-dt * 5));
    if (gear === -1 && v > 0.12 && alive) {
      const whineHz = 310 + v * 95;
      const whineAmp = smooth(0.15, 1.8, v) * 0.34 * cabinTrim;
      r.auxFilter.Q.setTargetAtTime(30, t, 0.04);
      r.auxFilter.frequency.setTargetAtTime(whineHz, t, 0.04);
      r.auxGain.gain.setTargetAtTime(whineAmp, t, 0.05);
    } else {
      const hardBrake = brake > 0.5 && v > 8.5 ? smooth(8.5, 18, v) * brake : 0;
      const latG = abs(steer) * min(1.35 * v, sixteen ? 28 : 20);
      const hardTurn = v > 9.5 && latG > 13.5 ? smooth(13.5, 19.8, latG) * smooth(9.5, 15, v) : 0;
      // The tyres let go bit by bit: a touch of the wheel at speed stays quiet.
      const letGo = max(hardBrake, hardTurn);
      slide += (letGo - slide) * (1 - exp(-dt * (letGo > slide ? 2.4 : 11)));
      const slip = smooth(0.4, 0.95, slide) * (s.snow ? 0.25 : 1);
      if (slip > 0.01) {
        const squealHz = 1480 + 340 * clamp(v / 28, 0, 1) - 140 * hardBrake;
        r.auxFilter.Q.setTargetAtTime(14, t, 0.03);
        r.auxFilter.frequency.setTargetAtTime(squealHz, t, 0.04);
        r.auxGain.gain.setTargetAtTime(slip * 0.48 * (s.inside ? 0.72 : 1), t, 0.035);
      } else if (sixteen && r.boost > 0.01) {
        const vent = pedal <= 0;
        r.auxFilter.Q.setTargetAtTime(vent ? 0.85 : 42, t, 0.018);
        r.auxFilter.frequency.setTargetAtTime(vent ? 900 + 1600 * r.boost : 650 + 0.44 * rpm, t, 0.06);
        r.auxGain.gain.setTargetAtTime(r.boost * cabinTrim * (vent ? 0.26 : 0.41), t, 0.025);
      } else {
        r.auxGain.gain.setTargetAtTime(0, t, 0.04);
      }
    }
  }

  function stepBike(s, t) {
    const r = ensureBike();
    const v = abs(Number(s.speed) || 0);
    const pedal = Number(s.pedal) || 0;
    const brake = clamp(Number(s.brake) || 0, 0, 1);
    const rolling = smooth(0.25, 1.8, v);
    const pedalling = pedal > 0.05 && !s.leaving && v > 0.15;

    // Soft freewheel tick when coasting; chain mesh when pedalling; quiet rim-brake rub.
    const rate = clamp(0.45 + v * 0.22, 0.45, 2.2);
    r.tickSrc.playbackRate.setTargetAtTime(rate, t, 0.04);
    r.chainSrc.playbackRate.setTargetAtTime(clamp(0.65 + v * 0.16, 0.6, 1.9), t, 0.05);

    const tickAmp = rolling * (pedalling ? 0 : 0.11) * (1 - 0.35 * brake);
    const chainAmp = pedalling ? rolling * 0.13 : 0;
    const brakeAmp = brake > 0.1 && v > 0.3 ? rolling * brake * 0.10 : rolling * 0.018 * clamp(v / 7, 0, 1);

    r.tickGain.gain.setTargetAtTime(tickAmp, t, 0.04);
    r.chainGain.gain.setTargetAtTime(chainAmp, t, 0.05);
    r.roadFilter.frequency.setTargetAtTime(brake > 0.1 ? (s.snow ? 680 : 1350) : (s.snow ? 360 : 620), t, 0.05);
    r.roadGain.gain.setTargetAtTime(brakeAmp, t, 0.04);
  }

  function stepOthers(s, t) {
    const rawCount = s.othersCount | 0;
    let active = 0;
    for (let i = 0; i < rawCount && active < OTHER_CAP; i++) {
      const d = s.othersDist[i];
      if (!(d >= 0 && d < OTHER_RANGE)) { continue; }
      const bike = Boolean(s.othersBike?.[i]);
      const v = max(0, s.othersSpeed[i] || 0);
      const range = bike ? 18 : OTHER_RANGE;
      if (bike && (!v || d >= range)) { continue; }
      let slot = ensureOtherSlot(active, bike);
      if (!slot) { break; }
      // When a rider passes a car their distance order changes. Keep both
      // loops running and exchange their places in the list instead.
      const buf = bike ? shared.tick : buffers.get("car-mid.ogg") || shared.mid;
      for (let j = active + 1; slot.src.buffer !== buf && j < otherSlots.length; j++) {
        if (otherSlots[j].src.buffer === buf) {
          otherSlots[active] = otherSlots[j];
          otherSlots[j] = slot;
          slot = otherSlots[active];
        }
      }
      active += 1;
      // Fade before changing the source, also when a recording arrives.
      if (slot.src.buffer !== buf) {
        if (t <= ctx.currentTime && slot.gain.gain.value > 0.0005) {
          slot.gain.gain.setTargetAtTime(0, t, 0.008);
          continue;
        }
        swapLoopSource(slot, "src", slot.lp, buf, t);
      }
      const pan = clamp(s.othersPan[i] || 0, -1, 1);
      const falloff = pow(1 - d / range, 1.75) / (1 + 0.16 * d);
      const rate = bike ? clamp(v * 0.25, 0.4, 1.7) : clamp(0.64 + v * 0.055, 0.62, 1.35);
      const cut = (bike ? 6500 : 600 + 1150 * (1 - d / range)) * (s.inside && s.aboard && s.kind === "car" ? 0.72 : 1);
      slot.src.playbackRate.setTargetAtTime(rate, t, 0.06);
      slot.lp.frequency.setTargetAtTime(cut, t, 0.06);
      slot.pan.pan.setTargetAtTime(pan, t, 0.06);
      const level = bike ? 0.75 * smooth(0, 2, v) : OTHER_LEVEL;
      slot.gain.gain.setTargetAtTime(level * falloff, t, 0.06);
    }
    if (active > 0) { lastOtherAt = t; }
    for (let i = active; i < otherSlots.length; i++) {
      otherSlots[i].gain.gain.setTargetAtTime(0, t, 0.06);
    }
  }

  function checkRelease(now = ctx.currentTime) {
    if (!wasAboard && pendingCloseAt < 0 && (carRig || bikeRig) && now - lastUserAt >= RELEASE_S) {
      dropCar(now);
      dropBike(now);
    }
    if (otherSlots.length && now - lastOtherAt >= RELEASE_S) {
      dropOthers(now);
    }
  }

  return {
    frame(s, at) {
      if (disposed || !s) { return; }
      const t = at === undefined ? ctx.currentTime : at;
      const dt = clamp(Number(s.dt) || 1 / 60, 0, 0.25);
      lastFrameAt = t;
      quieted = false;

      // The walk to the handle gives the door clip time to decode on a quiet street.
      if (s.boarding && !s.aboard && s.kind === "car") { requestClips(); }
      if (s.aboard && (s.kind === "car" || s.kind === "bike")) {
        lastUserAt = t;
        if (s.kind === "car") { stepCar(s, t, dt); }
        else { stepBike(s, t); }
        wasAboard = true;
        wasKind = s.kind;
        outside = false;
      } else {
        if (wasAboard && wasKind === "car") {
          // Instant leave (reduced motion or forced exit): engine off, then door close.
          lastUserAt = t;
          if (!exitTurnedOff && ignition !== "off") {
            playShot("car-off.ogg", 0.32, t);
            pendingCloseAt = exitClosed ? -1 : t + 0.45;
          } else if (!exitClosed) {
            playShot("car-door-close.ogg", 0.36, t);
            pendingCloseAt = -1;
          }
          resetBoardingState();
        }
        wasAboard = false;
        wasKind = "";
        outside = true;
        if (pendingCloseAt > 0 && t >= pendingCloseAt) {
          pendingCloseAt = -1;
          lastUserAt = t;
          playShot("car-door-close.ogg", 0.34, t);
        }
        if (carRig) {
          carRig.idleGain.gain.setTargetAtTime(0, t, 0.08);
          carRig.midGain.gain.setTargetAtTime(0, t, 0.08);
          carRig.highGain.gain.setTargetAtTime(0, t, 0.08);
          carRig.roadGain.gain.setTargetAtTime(0, t, 0.06);
          carRig.auxGain.gain.setTargetAtTime(0, t, 0.05);
        }
        if (bikeRig) {
          bikeRig.tickGain.gain.setTargetAtTime(0, t, 0.05);
          bikeRig.chainGain.gain.setTargetAtTime(0, t, 0.05);
          bikeRig.roadGain.gain.setTargetAtTime(0, t, 0.05);
        }
      }

      stepOthers(s, t);
      checkRelease(t);
    },
    // Called on pause, dialog cover, walk end, view/look change, or stale frame watchdog.
    quiet(at = ctx.currentTime) {
      pendingCloseAt = -1;
      outside = false;
      if (wasAboard) {
        wasAboard = false;
        wasKind = "";
        resetBoardingState();
      }
      clearShot(at);
      if (!quieted) {
        quieted = true;
        silenceRig(at, 0.035);
      }
    },
    tick(now = ctx.currentTime) {
      // If the city stopped sending frames (paused city or dialog), mute immediately.
      if (!quieted && now - lastFrameAt > 0.22) {
        this.quiet(now);
      }
      checkRelease(now);
    },
    setClip,
    gear: () => gear,
    rpm: () => rpm,
    nodes: () => ({ user: userNodeCount, others: otherSlotNodes, slots: otherSlots.length }),
    dispose() {
      if (disposed) { return; }
      disposed = true;
      pendingCloseAt = -1;
      dropCar();
      dropBike();
      dropOthers();
      buffers.clear();
      shared = null;
    },
  };
}
