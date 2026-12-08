/* QuoteMem memory universe: the sound of the universe, a calm and starry soundscape. Off by default.

   Everything is generated live with the Web Audio API: no audio files, no samples, no network.
   One engine (createEngine) runs on any BaseAudioContext, so the page plays it on an
   AudioContext and a dev tool renders the same code through an OfflineAudioContext.

   The bed (calm, spacious, never repeating):
     drone    D2, A2, D3, A3: a sine and a triangle per pitch, a few cents apart, each breathing on
              its own slow LFO, through a low-pass whose cutoff drifts; one colour voice crossfades
              every 20-50 s between the pentatonic and lydian tones above (E3 F#3 A3 B3 C#4 D4)
     shimmer  glass tones in D major pentatonic (D5..A6), placed by a seeded scheduler (a melodic
              random walk, sometimes a short rising figure), long tails, mostly in the reverb
     bells    now and then a distant low bell (D4, A4, D5), almost all reverb
     wind     19 s of pink noise read by two sources at different, drifting rates (no fixed repeat)
              through two slowly sweeping band-passes, faint, wide
   all through a procedurally generated convolution reverb (5.5 s, darker as it decays), a gentle
   glue compressor, a low-pass at 8.5 kHz (no air hiss, no harsh tops) and a limiter.
   The LFO rates are incommensurate and the scheduler is random, so nothing loops audibly.

   Cues (short, low, rate-limited; part of the same switch): hover (a soft chime whose pitch rises
   with the memory's strength), select (a gentle bell), pick (a soft tone in that pick's register),
   sweep (2D/3D in either view: an airy band of noise gliding up to 3D, down to 2D; "Best view" in
   either view: a shorter one),
   sparkle (a memory flaring in while time plays; at most 3 a second).

   The control (wireSound): a speaker button in the top bar, off by default and remembered per viewer
   (localStorage), M toggles it, a volume slider shows on hover, focus or a long press. Audio starts
   only from a user gesture; a remembered "on" waits for one (every gesture tries again until the
   browser lets the context run). It fades out (2 s) when
   switched off or the tab is hidden and suspends the context; nothing runs per frame. */

const KEY_ON = "quotemem.universe.sound";
const KEY_VOL = "quotemem.universe.soundvol";
export const DEFAULT_VOLUME = 0.6;
// The context runs at 24 kHz: everything here sits below the 8.5 kHz master low-pass, and the audio
// thread does about a third of the work of 48 kHz (the 5.5 s convolution reverb is most of it;
// measured on an ARM server). The browser resamples to the device.
export const SAMPLE_RATE = 24000;
const FADE_S = 2;
const LEAD_S = 1.6;          // the scheduler places notes this far ahead
const TICK_MS = 400;         // and runs this often (a timer, never per frame)

// Calibration (measured with ffmpeg ebur128 on offline renders): the bed at the default
// volume sits near -24 LUFS integrated with true peaks below -6 dBFS.
const LEVEL = 0.17; // at 24 kHz a 3-minute bed measures -24.4 LUFS, true peak -9.8 dBFS (0.15 gave -25.4)
// The layers' balance (bus gains; measured alone: drone about -27.5 LUFS, shimmer -30, bells -34, wind -37)
// and the cues' level against the bed.
const MIX = { drone: 0.46, shimmer: 15, bells: 3.7, wind: 0.26, cue: 8 };

const hz = (midi) => 440 * Math.pow(2, (midi - 69) / 12);
const cents = (c) => Math.pow(2, c / 1200);

const DRONE = [ // midi, level, breath rate (Hz)
  [38, 0.30, 0.0213],
  [45, 0.17, 0.0347],
  [50, 0.10, 0.0291],
  [57, 0.035, 0.0461],
];
const COLOR = [52, 54, 57, 59, 61, 62];                       // E3 F#3 A3 B3 C#4 D4
const SHIMMER = [74, 76, 78, 81, 83, 86, 88, 90, 93];         // D5 .. A6, D major pentatonic
const DISTANT = [62, 69, 74];                                 // D4 A4 D5
const HOVER = [69, 71, 74, 76, 78, 81, 83, 86];               // A4 .. D6: weak low, strong high
const PICK = [62, 66, 69, 74];                                // D4 F#4 A4 D5: one register per pick slot
const SPARKLE = [86, 88, 90, 93, 95];                         // D6 .. B6

// Partials as [ratio, level, decay share]; a partial above 7 kHz is skipped.
const GLASS = [[1, 1, 1], [2, 0.32, 0.55], [3, 0.1, 0.35], [4.2, 0.035, 0.2]];
const BELL = [[0.5, 0.22, 1.1], [1, 1, 1], [2, 0.42, 0.6], [3, 0.16, 0.4], [4.2, 0.05, 0.25]];
const CHIME = [[1, 1, 1], [2, 0.18, 0.5], [3, 0.05, 0.3]];
const SOFT = [[1, 1, 1], [2, 0.22, 0.7], [3, 0.06, 0.45]];
const TINY = [[1, 1, 1], [2, 0.12, 0.4]];

/* A small seeded generator (mulberry32). */
function seeded(seed) {
  let a = seed >>> 0 || 0x9e3779b9;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/* The reverb's impulse: stereo noise, a soft swell, a 60 dB decay over `rt` seconds, darker as it
   decays (a one-pole low-pass sliding from 7 kHz to 1.2 kHz), normalised to unit energy. */
function makeImpulse(ctx, seconds, rt, rand) {
  const sr = ctx.sampleRate;
  const len = Math.round(seconds * sr);
  const buf = ctx.createBuffer(2, len, sr);
  let energy = 0;
  for (let ch = 0; ch < 2; ch++) {
    const d = buf.getChannelData(ch);
    let lp = 0;
    for (let i = 0; i < len; i++) {
      const t = i / sr;
      const fc = 7000 * Math.pow(1200 / 7000, t / seconds);
      const k = 1 - Math.exp((-2 * Math.PI * fc) / sr);
      lp += k * (rand() * 2 - 1 - lp);
      const swell = t < 0.09 ? Math.sin((t / 0.09) * Math.PI * 0.5) : 1;
      const tail = t > seconds - 0.3 ? (seconds - t) / 0.3 : 1;
      const v = lp * Math.pow(10, (-3 * t) / rt) * swell * tail;
      d[i] = v;
      energy += v * v;
    }
  }
  const g = 1 / Math.sqrt(energy / 2);
  for (let ch = 0; ch < 2; ch++) {
    const d = buf.getChannelData(ch);
    for (let i = 0; i < len; i++) { d[i] *= g; }
  }
  return buf;
}

/* Pink noise (Kellet's filter), mono, looping without a seam: the last `xf` seconds are
   crossfaded (equal power) into the start. RMS about 0.25. */
function makeNoise(ctx, seconds, rand) {
  const sr = ctx.sampleRate;
  const xf = Math.round(0.5 * sr);
  const total = Math.round(seconds * sr) + xf;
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
  const scale = 0.25 / Math.sqrt(sum / total);
  const len = total - xf;
  const buf = ctx.createBuffer(1, len, sr);
  const d = buf.getChannelData(0);
  for (let i = 0; i < len; i++) {
    if (i < xf) {
      const a = (i / xf) * Math.PI * 0.5;
      d[i] = (raw[i] * Math.sin(a) + raw[len + i] * Math.cos(a)) * scale;
    } else {
      d[i] = raw[i] * scale;
    }
  }
  return buf;
}

/* The engine: the whole graph on one context.
   opts: {seed, volume (0..1), layers: {drone, shimmer, bells, wind} (all on by default)}.
   start(at) starts the bed's sources (silent until fadeTo); scheduleUntil(t) places the bed's notes
   up to t; cue(kind, opts, at) plays a cue (false when rate-limited or over the voice cap). */
export function createEngine(ctx, opts = {}) {
  const rand = seeded(opts.seed === undefined ? 1 : opts.seed);
  const layers = { drone: true, shimmer: true, bells: true, wind: true, ...(opts.layers || {}) };
  const sources = [];
  const gain = (v, to) => { const g = ctx.createGain(); g.gain.value = v; if (to) { g.connect(to); } return g; };
  // A modulated filter parameter at audio rate recomputes the filter's coefficients every sample;
  // these move over tens of seconds, so once per 128-sample block is plenty (measured: the audio
  // thread's cost on an ARM server).
  const blockRate = (param) => { try { param.automationRate = "k-rate"; } catch (e) { /* older engines */ } };
  const lfo = (freq, depth, param) => {
    blockRate(param);
    const o = ctx.createOscillator();
    o.frequency.value = freq;
    const g = gain(depth);
    o.connect(g); g.connect(param);
    sources.push(o);
    return o;
  };

  /* Master: mix → glue → air → volume → limiter → trim → fade → out */
  const fade = gain(0, ctx.destination);
  const trim = gain(0.6, fade); // the limiter's automatic make-up gain, taken back
  const limiter = ctx.createDynamicsCompressor();
  limiter.threshold.value = -10; limiter.knee.value = 0; limiter.ratio.value = 20;
  limiter.attack.value = 0.002; limiter.release.value = 0.2;
  limiter.connect(trim);
  const volume = gain(volumeGain(opts.volume === undefined ? DEFAULT_VOLUME : opts.volume), limiter);
  const air = ctx.createBiquadFilter();
  air.type = "lowpass"; air.frequency.value = 8500; air.Q.value = 0.5;
  air.connect(volume);
  const glue = ctx.createDynamicsCompressor();
  glue.threshold.value = -30; glue.knee.value = 20; glue.ratio.value = 2;
  glue.attack.value = 0.08; glue.release.value = 0.8;
  glue.connect(air);
  const mix = gain(LEVEL, glue);

  /* Reverb */
  const verbIn = gain(1);
  const verbHp = ctx.createBiquadFilter();
  verbHp.type = "highpass"; verbHp.frequency.value = 140; verbHp.Q.value = 0.5;
  const pre = ctx.createDelay(0.2);
  pre.delayTime.value = 0.035;
  const conv = ctx.createConvolver();
  conv.normalize = false;
  conv.buffer = makeImpulse(ctx, 5.5, 5.2, rand);
  verbIn.connect(verbHp); verbHp.connect(pre); pre.connect(conv); conv.connect(gain(0.55, mix));

  /* Drone */
  const droneLp = ctx.createBiquadFilter();
  droneLp.type = "lowpass"; droneLp.frequency.value = 520; droneLp.Q.value = 0.6;
  const droneBus = gain(layers.drone ? MIX.drone : 0, mix);
  droneLp.connect(droneBus);
  const droneSend = gain(0.22, verbIn);
  droneBus.connect(droneSend);
  lfo(0.0123, 230, droneLp.frequency);
  lfo(0.0071, 0.25, droneLp.Q);
  function pair(f, to) { // a sine and a softer triangle a few cents apart
    const d = 3 + rand() * 4;
    const a = ctx.createOscillator();
    a.frequency.value = f * cents(d);
    const b = ctx.createOscillator();
    b.type = "triangle";
    b.frequency.value = f * cents(-d);
    a.connect(to);
    b.connect(gain(0.45, to));
    sources.push(a, b);
    return [a, b];
  }
  if (layers.drone) {
    for (const [midi, level, rate] of DRONE) {
      const vg = gain(level, droneLp);
      lfo(rate, level * 0.35, vg.gain);
      pair(hz(midi), vg);
    }
  }
  const COLOR_LEVEL = 0.045;
  const color = [];
  let colorOn = 0;
  let colorMidi = COLOR[2];
  if (layers.drone) {
    for (let k = 0; k < 2; k++) {
      const vg = gain(k === 0 ? COLOR_LEVEL : 0, droneLp);
      color.push({ g: vg, osc: pair(hz(k === 0 ? colorMidi : COLOR[3]), vg) });
    }
  }

  /* Shimmer, bells and cues: a dry bus and the reverb */
  const shimmerBus = gain(layers.shimmer ? MIX.shimmer : 0, mix);
  const bellBus = gain(layers.bells ? MIX.bells : 0, mix);
  const bellVerb = gain(layers.bells ? MIX.bells : 0, verbIn);
  const shimmerVerb = gain(layers.shimmer ? MIX.shimmer : 0, verbIn);
  const cueBus = gain(MIX.cue, mix);
  const cueVerb = gain(MIX.cue, verbIn);

  /* Wind */
  // 19 s of noise, read by two sources at different, slowly drifting rates: neither stream comes
  // back to the same sound at a fixed period (an 11 s loop at rate 1 measures as a sample-exact
  // repeat, r = 0.94 at 11 s; tools: the 3-minute repetition check)
  const noise = makeNoise(ctx, 19, rand);
  const windBus = gain(layers.wind ? MIX.wind : 0, mix);
  const windLp = ctx.createBiquadFilter(); // dark: the wind never hisses
  windLp.type = "lowpass"; windLp.frequency.value = 1800; windLp.Q.value = 0.5;
  windLp.connect(windBus);
  windBus.connect(gain(0.35, verbIn));
  lfo(0.0173, layers.wind ? MIX.wind * 0.55 : 0, windBus.gain);
  if (layers.wind) {
    [[-0.65, 0, 0.0231, 640, 1, 0.0097], [0.65, 7.3, 0.0289, 760, 0.87, 0.0133]].forEach(([pan, offset, rate, fc, speed, drift]) => {
      const src = ctx.createBufferSource();
      src.buffer = noise;
      src.loop = true;
      src.loopStart = 0;
      src.loopEnd = noise.duration;
      src.playbackRate.value = speed;
      lfo(drift, speed * 0.06, src.playbackRate);
      src.__offset = offset;
      const bp = ctx.createBiquadFilter();
      bp.type = "bandpass"; bp.frequency.value = fc; bp.Q.value = 0.8;
      lfo(rate, fc * 0.55, bp.frequency);
      const p = ctx.createStereoPanner();
      p.pan.value = pan;
      src.connect(bp); bp.connect(p); p.connect(windLp);
      sources.push(src);
    });
  }

  /* Voices: every note's end time in a fixed ring (the cap; no per-note bookkeeping arrays) */
  const VOICE_CAP = 14;
  const voiceEnds = new Float64Array(VOICE_CAP);
  function voiceSlot(at) {
    for (let i = 0; i < VOICE_CAP; i++) { if (voiceEnds[i] <= at) { return i; } }
    return -1;
  }
  function voices(at = ctx.currentTime) {
    let n = 0;
    for (let i = 0; i < VOICE_CAP; i++) { if (voiceEnds[i] > at) { n += 1; } }
    return n;
  }

  /* One struck tone: additive partials with a soft attack and an exponential tail.
     amp: peak level; decay: seconds to about -60 dB; wet: the share sent to the reverb. */
  function strike(at, f, amp, decay, pan, wet, partials, dry, verb, attack = 0.012) {
    const slot = voiceSlot(at);
    if (slot < 0) { return false; }
    const p = ctx.createStereoPanner();
    p.pan.value = pan;
    const dg = gain(1 - wet, dry);
    const wg = gain(wet, verb);
    p.connect(dg); p.connect(wg);
    let end = at;
    let last = null;
    for (const [ratio, level, share] of partials) {
      const fr = f * ratio;
      if (fr > 7000) { continue; }
      const o = ctx.createOscillator();
      o.frequency.value = fr;
      const g = gain(0); // silent before its first event (a source may start a sample early)
      const a = attack * (ratio < 1 ? 3 : 1);
      const tau = (decay * share) / 6.9;
      g.gain.setValueAtTime(0, at);
      g.gain.linearRampToValueAtTime(amp * level, at + a);
      g.gain.setTargetAtTime(0, at + a, tau);
      o.connect(g); g.connect(p);
      const stop = at + a + tau * 9;
      o.start(at); o.stop(stop);
      if (stop > end) { end = stop; last = o; }
      o.onended = () => { g.disconnect(); };
    }
    if (last) { last.onended = () => { p.disconnect(); dg.disconnect(); wg.disconnect(); }; }
    voiceEnds[slot] = end;
    return true;
  }

  /* An airy sweep: noise through a band-pass gliding between two frequencies, panning across. */
  function sweep(at, f0, f1, dur, amp) {
    const slot = voiceSlot(at);
    if (slot < 0) { return false; }
    const src = ctx.createBufferSource();
    src.buffer = noise;
    const bp = ctx.createBiquadFilter(); // two band-passes in a row: a narrow, dark band (no hiss)
    bp.type = "bandpass"; bp.Q.value = 1.2;
    blockRate(bp.frequency);
    bp.frequency.setValueAtTime(f0, at);
    bp.frequency.exponentialRampToValueAtTime(f1, at + dur);
    const bp2 = ctx.createBiquadFilter();
    bp2.type = "bandpass"; bp2.Q.value = 1.2;
    blockRate(bp2.frequency);
    bp2.frequency.setValueAtTime(f0, at);
    bp2.frequency.exponentialRampToValueAtTime(f1, at + dur);
    const g = gain(0);
    g.gain.setValueAtTime(0, at);
    g.gain.linearRampToValueAtTime(amp, at + dur * 0.38);
    g.gain.linearRampToValueAtTime(0, at + dur);
    const p = ctx.createStereoPanner();
    p.pan.setValueAtTime(f1 > f0 ? -0.45 : 0.45, at);
    p.pan.linearRampToValueAtTime(f1 > f0 ? 0.45 : -0.45, at + dur);
    const wg = gain(0.5, cueVerb);
    src.connect(bp); bp.connect(bp2); bp2.connect(g); g.connect(p); p.connect(cueBus); p.connect(wg);
    src.start(at, rand() * 16); src.stop(at + dur + 0.05);
    src.onended = () => { src.disconnect(); bp.disconnect(); bp2.disconnect(); g.disconnect(); p.disconnect(); wg.disconnect(); };
    voiceEnds[slot] = at + dur + 0.05;
    return true;
  }

  /* The bed's scheduler */
  let started = false;
  let nextShimmer = 0;
  let nextBell = 0;
  let nextColor = 0;
  let walk = 4;
  function shimmerAt(at) {
    // a melodic random walk over the pentatonic, mostly steps; now and then a leap
    const r = rand();
    const step = r < 0.15 ? Math.round(rand() * 8) - walk : r < 0.4 ? -1 : r < 0.62 ? 1 : r < 0.78 ? -2 : r < 0.92 ? 2 : 3;
    walk = Math.max(0, Math.min(SHIMMER.length - 1, walk + step));
    const notes = rand() < 0.24 ? 2 + Math.floor(rand() * 2) : 1;
    let t = at;
    for (let k = 0; k < notes; k++) {
      const idx = Math.min(SHIMMER.length - 1, walk + k * (1 + Math.floor(rand() * 2)));
      const high = idx / (SHIMMER.length - 1);
      const amp = 0.05 * (0.45 + 0.55 * rand()) * (1 - 0.35 * high);
      strike(t, hz(SHIMMER[idx]), amp, 3.5 + rand() * 4, rand() * 1.4 - 0.7, 0.62 + rand() * 0.3, GLASS, shimmerBus, shimmerVerb, 0.01 + rand() * 0.02);
      t += 0.13 + rand() * 0.24;
    }
    return t;
  }
  function scheduleUntil(until) {
    if (!started) { return; }
    // After a main-thread stall longer than the lead, skip what is missed rather than playing it
    // all at once (offline renders schedule from time 0, so this never fires there).
    const now = ctx.currentTime;
    if (nextShimmer < now - 0.05) { nextShimmer = now + 0.2 + rand() * 1.5; }
    if (nextBell < now - 0.05) { nextBell = now + 3 + rand() * 8; }
    if (nextColor < now - 0.05) { nextColor = now + 0.2; }
    while (layers.shimmer && nextShimmer < until) {
      const end = shimmerAt(nextShimmer);
      const gap = -Math.log(1 - rand()) * 2.6; // exponential gaps, mean 2.6 s
      nextShimmer = Math.max(end + 0.4, nextShimmer + 0.7 + gap);
    }
    while (layers.bells && nextBell < until) {
      strike(nextBell, hz(DISTANT[Math.floor(rand() * DISTANT.length)]), 0.06, 8 + rand() * 3, rand() * 1.2 - 0.6, 0.88, BELL, bellBus, bellVerb, 0.03);
      nextBell += 16 + rand() * 26;
    }
    while (layers.drone && nextColor < until) {
      // the colour voice: the silent slot takes a new tone, then the two crossfade over 9 s
      let midi = colorMidi;
      while (midi === colorMidi) { midi = COLOR[Math.floor(rand() * COLOR.length)]; }
      const t = nextColor;
      const from = color[colorOn];
      const to = color[1 - colorOn];
      to.osc[0].frequency.setValueAtTime(hz(midi) * cents(4), t);
      to.osc[1].frequency.setValueAtTime(hz(midi) * cents(-4), t);
      from.g.gain.setValueAtTime(COLOR_LEVEL, t + 0.05);
      from.g.gain.linearRampToValueAtTime(0, t + 9);
      to.g.gain.setValueAtTime(0, t + 0.05);
      to.g.gain.linearRampToValueAtTime(COLOR_LEVEL, t + 9);
      colorOn = 1 - colorOn;
      colorMidi = midi;
      nextColor = t + 9 + 12 + rand() * 30;
    }
  }

  /* Fades: a raised-cosine curve from where the gain is (or will be) to the target. */
  let fadeEnd = 0;
  let fadeTarget = 0;
  function fadeTo(target, seconds = FADE_S, at) {
    const now = ctx.currentTime;
    if (at === undefined && target === fadeTarget) { return; } // already there or on its way
    const t0 = Math.max(at === undefined ? now : at, now);
    const param = fade.gain;
    let from;
    if (t0 >= fadeEnd) { from = fadeTarget; param.cancelScheduledValues(t0); }
    else { from = param.value; param.cancelScheduledValues(0); }
    const curve = new Float32Array(33);
    for (let i = 0; i <= 32; i++) { curve[i] = from + (target - from) * (0.5 - 0.5 * Math.cos((Math.PI * i) / 32)); }
    param.setValueCurveAtTime(curve, t0, Math.max(0.02, seconds));
    fadeEnd = t0 + Math.max(0.02, seconds);
    fadeTarget = target;
  }

  /* Cues, rate-limited by their own clock (the context time), so offline renders match. */
  const last = { hover: -1, select: -1, pick: -1, sweep: -1, sparkle: -1 };
  let lastHoverId = null;
  let tokens = 3;
  let tokensAt = 0;
  let hoverTokens = 3;  // hover: a burst of 3, then at most 4 a second (a sweep across a dense lane)
  let hoverAt = 0;
  function cue(kind, o = {}, at) {
    const t = Math.max(at === undefined ? ctx.currentTime : at, ctx.currentTime) + 0.005;
    if (kind === "hover") {
      hoverTokens = Math.min(3, hoverTokens + (t - hoverAt) * 4);
      hoverAt = t;
      if (hoverTokens < 1 || t - last.hover < 0.1 || (o.id && o.id === lastHoverId && t - last.hover < 1.5)) { return false; }
      hoverTokens -= 1;
      last.hover = t; lastHoverId = o.id || null;
      const s = typeof o.s === "number" ? Math.max(0, Math.min(1, o.s)) : null;
      const midi = s === null ? HOVER[o.entity ? 1 : 3] : HOVER[Math.round(s * (HOVER.length - 1))];
      return strike(t, hz(midi), o.entity ? 0.07 : 0.06, 1.1, rand() * 0.6 - 0.3, 0.35, CHIME, cueBus, cueVerb, 0.008);
    }
    if (kind === "select") {
      if (t - last.select < 0.2) { return false; }
      last.select = t;
      return strike(t, hz(o.entity ? 62 : 69), 0.1, 3.2, 0, 0.45, BELL, cueBus, cueVerb, 0.01);
    }
    if (kind === "pick") {
      if (t - last.pick < 0.12) { return false; }
      last.pick = t;
      const slot = Math.max(0, Math.min(PICK.length - 1, o.slot | 0));
      return strike(t, hz(PICK[slot]), 0.11, 1.7, (slot - 1.5) * 0.25, 0.4, SOFT, cueBus, cueVerb, 0.025);
    }
    if (kind === "sweep") {
      if (t - last.sweep < 0.35) { return false; }
      last.sweep = t;
      if (o.best) { return sweep(t, 600, 1500, 0.9, 0.24); }
      return o.dir === "down" ? sweep(t, 2400, 380, 1.3, 0.3) : sweep(t, 380, 2400, 1.3, 0.3);
    }
    if (kind === "sparkle") {
      tokens = Math.min(3, tokens + (t - tokensAt) * 3);
      tokensAt = t;
      if (tokens < 1 || t - last.sparkle < 0.12) { return false; }
      tokens -= 1;
      last.sparkle = t;
      return strike(t, hz(SPARKLE[Math.floor(rand() * SPARKLE.length)]), 0.022 + rand() * 0.012, 0.6, rand() * 1.2 - 0.6, 0.5, TINY, cueBus, cueVerb, 0.004);
    }
    return false;
  }

  return {
    ctx,
    start(at = ctx.currentTime) {
      if (started) { return; }
      started = true;
      for (const s of sources) {
        if (s.__offset !== undefined) { s.start(at, s.__offset); } else { s.start(at); }
      }
      nextShimmer = at + 1.2 + rand() * 1.5;
      nextBell = at + 6 + rand() * 8;
      nextColor = at + 10 + rand() * 10;
    },
    scheduleUntil,
    fadeTo,
    setVolume(v, at) { volume.gain.setTargetAtTime(volumeGain(v), Math.max(at === undefined ? ctx.currentTime : at, ctx.currentTime), 0.06); },
    cue,
    voices,
    dispose() {
      for (const s of sources) { try { s.stop(); } catch (e) { /* not started */ } }
      fade.disconnect();
    },
  };
}

/* The slider's 0..1 to a gain: the default volume is unity, the top about +6 dB. */
function volumeGain(v) {
  const x = Math.max(0, Math.min(1, v));
  return x <= 0 ? 0 : Math.pow(x / DEFAULT_VOLUME, 1.4);
}

/* The page's controller ---------------------------------------------------------------------- */

let live = null; // the controller, once wired: the views' cues go through it

/* A cue from a view (a one-line call where it fires); silent unless the sound is on and audible. */
export function cue(kind, opts) {
  if (live) { live.cue(kind, opts); }
}

/* wireSound(state, button, t): the top bar's speaker button (and its volume slider), M, the
   state's cues (select, picks, both views' 2D/3D modes, memories flaring in while time plays) and the
   tab's visibility. Returns {toggle()}. */
export function wireSound(state, button, t) {
  const AC = window.AudioContext || window.webkitAudioContext;
  let on = false;
  let vol = DEFAULT_VOLUME;
  try {
    on = window.localStorage.getItem(KEY_ON) === "1";
    const v = parseFloat(window.localStorage.getItem(KEY_VOL));
    if (v >= 0 && v <= 1) { vol = v; }
  } catch (e) { /* storage may be blocked */ }
  let ctx = null;
  let engine = null;
  let running = false;   // the context plays (started from a gesture, not suspended)
  let timer = 0;
  let suspendTimer = 0;
  const stats = { jsMs: 0, calls: 0, cues: 0 };
  if (state.options && state.options.debug) { window.__qmu_sound = { stats, voices: () => (engine ? engine.voices() : 0), on: () => on, running: () => running, context: () => (ctx ? ctx.state : "none"), rate: () => (ctx ? ctx.sampleRate : 0) }; }

  /* The slider: built here (CSP: createElement only), shown on hover, focus or a long press. */
  const wrap = document.createElement("div");
  wrap.className = "sound-ctl";
  button.parentNode.insertBefore(wrap, button);
  wrap.appendChild(button);
  const pop = document.createElement("div");
  pop.className = "sound-pop";
  const panel = document.createElement("div");
  panel.className = "sound-panel";
  const slider = document.createElement("input");
  slider.type = "range"; slider.min = "0"; slider.max = "100"; slider.step = "1";
  slider.className = "sound-volume";
  slider.value = String(Math.round(vol * 100));
  const readout = document.createElement("span");
  readout.className = "sound-readout";
  panel.append(slider, readout);
  pop.appendChild(panel);
  wrap.appendChild(pop);

  function label() {
    button.setAttribute("title", t("sound.label"));
    button.setAttribute("aria-label", t("sound.label"));
    slider.setAttribute("aria-label", t("sound.volume"));
    readout.textContent = `${Math.round(vol * 100)}%`;
    slider.setAttribute("aria-valuetext", readout.textContent);
    if (!AC) { button.setAttribute("title", t("sound.unavailable")); }
  }
  function paint() {
    button.setAttribute("aria-pressed", String(on));
    wrap.classList.toggle("is-on", on);
    wrap.classList.toggle("is-armed", on && !running);
  }
  if (!AC) { button.disabled = true; on = false; }
  label();
  paint();
  state.on("lang", label);

  function audible() { return on && running && !document.hidden; }
  function timed(fn) { // fn takes no closure: called from timers, events and every frame while time plays
    const t0 = performance.now();
    fn();
    stats.jsMs += performance.now() - t0;
    stats.calls += 1;
  }
  function schedule() { if (engine && running) { engine.scheduleUntil(ctx.currentTime + LEAD_S); } }
  function tick() { timed(schedule); }
  function startTimer() { if (!timer) { timer = window.setInterval(tick, TICK_MS); } tick(); }
  function stopTimer() { window.clearInterval(timer); timer = 0; }

  // Browsers let a context start only after a user activation, and not every event is one (a touch's
  // pointerdown, Escape or Tab are not). Until the context really runs, every gesture tries again.
  const GESTURES = ["pointerup", "click", "touchend", "keydown"];
  let listening = false;
  function wake(ev) {
    if (ev.type === "keydown" && (ev.key === "m" || ev.key === "M")) { return; } // M itself toggles
    if (wrap.contains(ev.target)) { return; } // the button and slider handle themselves
    if (!on || (ctx && ctx.state === "running")) { unlisten(); return; }
    startAudio();
  }
  function listen() { if (!listening) { listening = true; GESTURES.forEach((type) => document.addEventListener(type, wake, true)); } }
  function unlisten() { if (listening) { listening = false; GESTURES.forEach((type) => document.removeEventListener(type, wake, true)); } }

  // Only ever called from a user gesture (a click, a key, or a gesture after a remembered "on").
  function startAudio() {
    if (!AC) { return; }
    window.clearTimeout(suspendTimer);
    if (!ctx) {
      try { ctx = new AC({ latencyHint: "balanced", sampleRate: SAMPLE_RATE }); } catch (e) { ctx = null; }
      if (!ctx) { try { ctx = new AC({ latencyHint: "balanced" }); } catch (e) { ctx = null; return; } } // an engine without the option
      engine = createEngine(ctx, { seed: (Date.now() ^ (Math.random() * 4294967296)) >>> 0, volume: vol });
      engine.start(ctx.currentTime + 0.05);
    }
    running = true;
    paint();
    if (!document.hidden) { engine.fadeTo(1, FADE_S); }
    startTimer();
    if (ctx.state === "running") { unlisten(); return; }
    listen(); // a resume refused or left pending (no activation yet): the next gesture tries again
    ctx.resume().then(() => { if (ctx.state === "running") { unlisten(); } }, () => {});
  }
  function quiet(seconds) { // fade out, then suspend the context (no CPU while silent)
    if (!ctx || !running) { return; }
    engine.fadeTo(0, seconds);
    window.clearTimeout(suspendTimer);
    suspendTimer = window.setTimeout(() => {
      if (!audible()) { stopTimer(); ctx.suspend(); if (!on) { running = false; paint(); } }
    }, seconds * 1000 + 150);
  }
  function setOn(next, gesture) {
    if (!AC) { return; }
    on = next;
    try { window.localStorage.setItem(KEY_ON, on ? "1" : "0"); } catch (e) { /* storage may be blocked */ }
    if (on && gesture) { startAudio(); } else if (!on) { unlisten(); quiet(FADE_S); }
    paint();
  }
  // "On" but not playing (a remembered "on" waiting for a gesture, dimmed; or a context the browser
  // has not let start yet): the click or M starts it rather than turning it off.
  function waiting() { return on && (!running || (ctx && ctx.state !== "running" && !document.hidden)); }
  function toggle() { if (AC && waiting()) { startAudio(); return; } setOn(!on, true); }

  // A remembered "on" waits for the page's first gesture (browsers start audio only from one).
  if (on && AC) { listen(); }

  // The button: a click toggles; a long press (touch) opens the slider instead.
  let pressTimer = 0;
  let longPress = false;
  button.addEventListener("pointerdown", (ev) => {
    longPress = false;
    if (ev.pointerType === "mouse") { return; }
    pressTimer = window.setTimeout(() => { longPress = true; wrap.classList.add("is-open"); }, 450);
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach((type) => button.addEventListener(type, () => window.clearTimeout(pressTimer)));
  button.addEventListener("click", (ev) => {
    if (longPress) { ev.preventDefault(); longPress = false; return; }
    toggle();
  });
  button.addEventListener("contextmenu", (ev) => { if (longPress) { ev.preventDefault(); } });
  document.addEventListener("pointerdown", (ev) => { if (!wrap.contains(ev.target)) { wrap.classList.remove("is-open"); } });
  slider.addEventListener("input", () => {
    vol = Number(slider.value) / 100;
    try { window.localStorage.setItem(KEY_VOL, String(vol)); } catch (e) { /* storage may be blocked */ }
    readout.textContent = `${Math.round(vol * 100)}%`;
    slider.setAttribute("aria-valuetext", readout.textContent);
    if (engine) { engine.setVolume(vol); }
  });

  document.addEventListener("visibilitychange", () => {
    if (!ctx || !on) { return; }
    if (document.hidden) { quiet(1); }
    else if (running) {
      window.clearTimeout(suspendTimer);
      ctx.resume().catch(() => {});
      engine.fadeTo(1, FADE_S);
      startTimer();
    }
  });

  /* Cues from the shared state (both views) */
  let justPicked = null;
  function play(kind, opts) {
    if (!audible()) { return; }
    timed(() => { if (engine.cue(kind, opts)) { stats.cues += 1; } });
  }
  state.on("select", (sel) => {
    if (!sel) { return; }
    // a planet click picks it and opens its card: the pick's tone says it, no bell on top
    if (sel.kind === "entity" && justPicked === sel.id) { justPicked = null; return; }
    play("select", { entity: sel.kind === "entity" });
  });
  let pickedIds = new Set(state.picks.map((p) => p.id));
  state.on("picks", (list) => {
    justPicked = null;
    for (const p of list) {
      if (!pickedIds.has(p.id)) { justPicked = p.id; play("pick", { slot: p.slot }); }
    }
    pickedIds = new Set(list.map((p) => p.id));
  });
  const modeSweep = (mode) => play("sweep", { dir: mode === "3d" ? "up" : "down" });
  state.on("umode", modeSweep); // the Universe's 2D/3D
  state.on("wmode", modeSweep); // the Memory web's 2D/3D

  // A memory flaring in while time plays: binary search over the creation times of what the view
  // shows (the Universe: its entity's memories; the Web: all), no allocation per frame.
  const allByTime = state.data.memories.map((m) => m.created_at_ms).sort((a, b) => a - b);
  const perEntity = new Map();
  function times() {
    if (state.view === "web") { return allByTime; }
    let arr = perEntity.get(state.entityId);
    if (!arr) { arr = state.data.memoriesOf(state.entityId).map((m) => m.created_at_ms).sort((a, b) => a - b); perEntity.set(state.entityId, arr); }
    return arr;
  }
  const upper = (arr, x) => { let lo = 0, hi = arr.length; while (lo < hi) { const mid = (lo + hi) >> 1; if (arr[mid] <= x) { lo = mid + 1; } else { hi = mid; } } return lo; };
  let prevT = state.time;
  let fromT = 0;
  let toT = 0;
  function flare() { // no closure per frame: the span is in fromT, toT
    const arr = times();
    const n = upper(arr, toT) - upper(arr, fromT);
    if (n > 0 && engine.cue("sparkle", {})) { stats.cues += 1; }
  }
  state.on("time", (T) => {
    fromT = prevT;
    toT = T;
    prevT = T;
    if (!state.playing || toT <= fromT || !audible()) { return; }
    timed(flare);
  });
  state.on("play", () => { prevT = state.time; });

  live = {
    cue(kind, opts) { if (kind === "hover" || kind === "sweep") { play(kind, opts); } },
    toggle,
  };
  return live;
}
