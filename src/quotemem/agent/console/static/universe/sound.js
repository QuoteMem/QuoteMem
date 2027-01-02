import "./prefs.js";
/* QuoteMem memory universe: the sound of each look, greetings, and pets. Off by default.

   One engine (createEngine) runs on any BaseAudioContext, so the page plays it on an AudioContext
   and a dev tool renders the same code through an OfflineAudioContext. Everything the page plays
   is synthesised live with the Web Audio API or ships with the package (audio/, credited in
   audio/CREDITS.txt): no network beyond the console's own origin, nothing fetched before the
   sound is turned on.

   The bed, per look (createEngine's `look`):
     cosmos   calm and starry, all synthesised:
              drone    D2, A2, D3, A3: a sine and a triangle per pitch, a few cents apart, each
                       breathing on its own slow LFO, through a low-pass whose cutoff drifts; one
                       colour voice crossfades every 20-50 s between E3 F#3 A3 B3 C#4 D4
              shimmer  glass tones in D major pentatonic (D5..A6), placed by a seeded scheduler (a
                       melodic random walk, sometimes a short rising figure), long tails
              bells    now and then a distant low bell (D4, A4, D5), almost all reverb
              wind     19 s of pink noise read by two sources at different, drifting rates (no
                       fixed repeat) through two slowly sweeping band-passes, faint, wide
     pixel    the same engine with chip voices: the pad's pairs a triangle and a faint square, the
              shimmer short arpeggios of a narrow pulse wave (D4..A5, a random walk, so no figure
              repeats as a tune), the bells a low soft triangle, no wind
     comic    light and playful, all synthesised: a softer pad in F, and now and then a two-bar
              phrase in a gentle swing: an FM marimba walking over F major pentatonic above a
              pizzicato bass on the first and third beats, then a rest of a few seconds
     isles    Cloud Isles: a calm generated harp loop (audio/music-isles.ogg) over a wind-and-
              birdsong ambience (audio/amb-isles.ogg); until they are loaded, or if they cannot be
              decoded, soft procedural harp plucks in G pentatonic
     real     the realistic look: a soft piano loop (audio/music-real.ogg) over a city plaza by the
              water (audio/amb-real.ogg); the same procedural fallback, as soft piano plucks in C
   The synthesised beds run at 24 kHz through a procedural convolution reverb, a glue compressor,
   an 8.5 kHz low-pass and a limiter; the recorded beds and the voices run at 48 kHz on their own
   path past those (a recording keeps its top end). A final ceiling (a brick wall at -2 dBFS)
   covers both paths, so no slider setting clips. The LFO rates are incommensurate and the
   schedulers random, so nothing synthesised loops audibly; the recorded loops are seamless.

   Cues (short, low, rate-limited): hover (a soft chime whose pitch rises with the memory's
   strength), select (a gentle bell), pick (a soft tone in that pick's register), sweep (2D/3D:
   an airy band of noise gliding up to 3D, down to 2D; "Best view": a shorter one), sparkle (a
   memory flaring in while time plays; at most 3 a second). Each look voices them its own way:
   cosmos and real struck glass and bells, pixel chip blips, comic a wooden marimba and pizzicato,
   isles a bright kalimba; each in its bed's key (cosmos and pixel D, comic and real F, isles G).

   Greetings and pets (sound-voices.js): clicking a person greets in one of eight designed voices
   (AI-generated, no real person; a woman's, a man's or a child's as the look registers in
   state.voiceHints, an adult's otherwise), in the page's language, at most once per 30 s per person; a
   pet makes its species' call (CC0 recordings). A repeat click within the 30 s plays only the
   pick tone. Each greeting also emits the state's "greet" event ({id, kind}), with or without
   sound: the Cloud Isles' figures turn toward the viewer and wave on it (web.js, universe.js).
   In the realistic look's Memory web (state.greetsOnMeeting) a pick says nothing but its tone: the
   people picked walk up to each other, and each greets when its turn comes there (the "meet" event,
   {id, kind, answer}), by the same rule and voices; an answer never repeats the line it answers.

   The control (wireSound): a speaker button in the top bar, off by default and remembered per
   viewer (localStorage), M toggles it. Its panel (hover, focus or a long press) has three volume
   sliders, each remembered: music and ambience, voices, effects; once the sound is on all three
   play. Audio starts only from a user gesture; a remembered "on" waits for one (every gesture
   tries again until the browser lets the context run). It fades out (2 s) when switched off or
   the tab is hidden and suspends the context; a minute after it is switched off it closes the
   context and drops the decoded files (the next gesture with the sound on builds them again);
   nothing runs per frame. Reduced motion changes no
   sound (and the panel has no level meters). */

import { SKIN } from "./skin.js";
import { shortcut } from "./keys.js";
import {
  DEFAULT_LEVEL, KINDS, createGreeter, greetFile, greetLang, levelGain, lineFor, loadLevels,
  hintOf, petFile, petKind, saveLevel, voiceFor,
} from "./sound-voices.js";
import { createDrive, createDriveState, driveFiles } from "./sound-drive.js";
export { createDriveState, driveFiles };

const KEY_ON = "quotemem.universe.sound";
export { DEFAULT_LEVEL };
/* The synthesised looks' context rate: everything sits below the 8.5 kHz master low-pass, and the
   audio thread does about a third of the work of 48 kHz (the 5.5 s convolution reverb is most of
   it; measured on an ARM server). The browser resamples to the device. */
export const SAMPLE_RATE = 24000;
/* The recorded looks' rate (their music and ambience keep their top end). */
export const FILE_RATE = 48000;
export const LOOKS = Object.freeze(["cosmos", "pixel", "comic", "isles", "real"]);
/* The recorded beds, per look (files in audio/). */
export const LOOK_FILES = Object.freeze({
  isles: Object.freeze({ music: "music-isles.ogg", ambience: "amb-isles.ogg" }),
  real: Object.freeze({ music: "music-real.ogg", ambience: "amb-real.ogg" }),
});
/* Beside this module, whatever page loads it: the page that tries the city out keeps its files in
   a folder of their own. */
export const AUDIO_DIR = new URL("./audio/", import.meta.url).href;
/* The state event a greeting emits: payload {id, kind} (kind "person" or "pet"). A look whose
   figures turn and wave listens to it; it fires whether or not the sound is on. */
export const GREET_EVENT = "greet";
const FADE_S = 2;
const LEAD_S = 1.6;          // the scheduler places notes this far ahead
const TICK_MS = 400;         // and runs this often (a timer, never per frame)
const SPEAK_LATE_S = 1.2;    // a greeting whose clip takes longer than this to arrive is skipped

// Calibration (measured with ffmpeg ebur128 on offline renders): the cosmos bed at the default
// volume sits near -24 LUFS integrated with true peaks below -6 dBFS.
const LEVEL = 0.17; // at 24 kHz a 3-minute bed measures -24.4 LUFS, true peak -9.8 dBFS (0.15 gave -25.4)
// The layers' balance (bus gains; measured alone: drone about -27.5 LUFS, shimmer -30, bells -34, wind -37)
// and the cues' level against the bed.
const MIX = { drone: 0.46, shimmer: 15, bells: 3.7, wind: 0.26, cue: 8 };
// The recorded path (past the synthesised beds' limiter): the loops are mastered to -20 LUFS
// (music) and -24 LUFS (ambience), the greetings to -16 LUFS with true peaks at or below -1.5 dBTP
// as encoded, the pets to -18 LUFS; these gains put the music near -26 LUFS, the ambience near -32
// and a greeting near -20.5 at the default levels.
const FILE = { music: 0.5, ambience: 0.5, voice: 0.6 }; // a greeting about 4 dB over a bed (offline reels)
const VOICE_CAP = 2;          // at most two clips (greetings, pets) at once
// The ceiling: a brick wall over everything the engine plays (the sliders' top is about +6 dB, and
// two greetings may overlap a loud bed), threshold -2 dBFS, ratio 20. A DynamicsCompressorNode adds
// make-up gain of (1 / its gain at 0 dBFS)^0.6 (the Web Audio spec; here 1.9 dB x 0.6 = 1.14 dB):
// CEILING_TRIM takes it back, so below the threshold the ceiling changes nothing.
const CEILING = { threshold: -2, knee: 0, ratio: 20, attack: 0.001, release: 0.15 };
const CEILING_TRIM = Math.pow(10, (-(-CEILING.threshold - (-CEILING.threshold) / CEILING.ratio) * 0.6) / 20);
// The realistic look's cues: the struck glass of cosmos a minor third up, in F (its piano loop's key).
const REAL_TR = 3;
// The clips (greetings, pets) also ship as AAC (.m4a) for browsers that cannot decode Ogg Opus
// (Safari before 18.4): the page decodes PROBE_OGG (20 ms of silence, Ogg Opus) once and picks
// the format; without Ogg the recorded beds stay procedural (their AAC copies would pass the
// sounds' budget). A sound turned off for RELEASE_S gives its decoded files and its context back.
const PROBE_OGG = "T2dnUwACAAAAAAAAAAAAAAAAAAAAAAIotXIBE09wdXNIZWFkAQE4AYC7AAAAAABPZ2dTAAAAAAAAAAAAAAAAAAABAAAASZW+VAEuT3B1c1RhZ3MGAAAAZmZtcGVnAQAAABQAAABlbmNvZGVyPUxhdmMgbGlib3B1c09nZ1MABPgEAAAAAAAAAAAAAAIAAAD01aksAgcGCAvkuaC8hAgHxrMOxg==";
const RELEASE_S = 60;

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
// The pixel skin's chip voices
const ARP = [62, 64, 66, 69, 71, 74, 76, 78, 81];             // D4 .. A5, D major pentatonic
const ARP_STEP = 0.17;                                        // seconds between an arpeggio's notes
const TRIAD = [[74, 78, 81], [86, 90, 93]];                   // D major, in two octaves
// The comic look: F major pentatonic, a gentle swing
const COMIC_TR = 3;                                           // its pad: the drone a minor third up (F)
const MARIMBA = [65, 67, 69, 72, 74, 77, 79, 81, 84];         // F4 .. C6
const PIZZ = [[41, 48], [46, 53], [48, 55], [43, 50]];        // F2-C3, Bb2-F3, C3-G3, G2-D3 (bar roots)
const COMIC_BPM = 96;
const COMIC_PICK = [60, 65, 69, 72];                          // C4 F4 A4 C5
// The recorded looks' fallback plucks and the isles' kalimba cues
const HARP = [55, 57, 59, 62, 64, 67, 69, 71, 74, 76, 79];    // G3 .. G5, G major pentatonic
const PIANO = [60, 62, 64, 67, 69, 72, 74, 76, 79];           // C4 .. G5, C major pentatonic
const ISLE_PICK = [67, 71, 74, 79];                           // G4 B4 D5 G5

// Partials as [ratio, level, decay share]; a partial above 7 kHz is skipped.
const GLASS = [[1, 1, 1], [2, 0.32, 0.55], [3, 0.1, 0.35], [4.2, 0.035, 0.2]];
const BELL = [[0.5, 0.22, 1.1], [1, 1, 1], [2, 0.42, 0.6], [3, 0.16, 0.4], [4.2, 0.05, 0.25]];
const CHIME = [[1, 1, 1], [2, 0.18, 0.5], [3, 0.05, 0.3]];
const SOFT = [[1, 1, 1], [2, 0.22, 0.7], [3, 0.06, 0.45]];
const TINY = [[1, 1, 1], [2, 0.12, 0.4]];
// FM voices as {ratio, index (peak modulation depth as a multiple of the pitch), bright (how fast the index falls, s)}
const WOOD = { ratio: 4, index: 2.2, bright: 0.05 };          // a marimba bar
const PLUCK = { ratio: 1, index: 1.6, bright: 0.04 };         // a pizzicato string
const KALIMBA = { ratio: 5.4, index: 1.1, bright: 0.03 };     // a bright metal tine
const HARPV = { ratio: 2, index: 0.7, bright: 0.09 };         // a soft harp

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
    const slide = Math.pow(1200 / 7000, 1 / len), decay = Math.pow(10, -3 / (sr * rt));
    let lp = 0, fc = 7000, envelope = 1;
    for (let i = 0; i < len; i++) {
      const t = i / sr;
      const k = 1 - Math.exp((-2 * Math.PI * fc) / sr);
      lp += k * (rand() * 2 - 1 - lp);
      const swell = t < 0.09 ? Math.sin((t / 0.09) * Math.PI * 0.5) : 1;
      const tail = t > seconds - 0.3 ? (seconds - t) / 0.3 : 1;
      const v = lp * envelope * swell * tail;
      fc *= slide;
      envelope *= decay;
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

/* The context rate for a look (recorded looks run at 48 kHz). */
export function sampleRateFor(look) {
  return LOOK_FILES[look] ? FILE_RATE : SAMPLE_RATE;
}

/* The engine: the whole graph on one context.
   opts: {seed, look (LOOKS; cosmos by default), levels: {music, voices, effects} (0..1, the
   sliders; DEFAULT_LEVEL each by default), layers: {drone, shimmer, bells, wind} (overrides of the
   look's own)}.
   start(at) starts the bed's sources (silent until fadeTo); scheduleUntil(t) places the bed's notes
   up to t; cue(kind, opts, at) plays a cue (false when rate-limited or over the voice cap);
   setMusic(buffer) / setAmbience(buffer) loop a recorded bed; voice(buffer, opts, at) plays a
   greeting or a pet's call (false over its cap); setLevel(kind, v) moves one slider's level. */
export function createEngine(ctx, opts = {}) {
  const rand = seeded(opts.seed === undefined ? 1 : opts.seed);
  const look = LOOKS.includes(opts.look) ? opts.look : "cosmos";
  const chip = look === "pixel";
  const comic = look === "comic";
  const filed = Boolean(LOOK_FILES[look]); // a recorded bed: the synthesised one only as a fallback
  const layers = {
    drone: !filed, shimmer: !filed, bells: !filed && !comic, wind: !filed && !chip && !comic, pluck: filed,
    ...(opts.layers || {}),
  };
  const levels = {};
  for (const kind of KINDS) {
    const v = opts.levels && typeof opts.levels[kind] === "number" ? opts.levels[kind] : DEFAULT_LEVEL;
    levels[kind] = Math.max(0, Math.min(1, v));
  }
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

  /* Master: [bed + cues: mix → glue → air → limiter → trim] + [recorded beds, voices] → post →
     ceiling → fade → out */
  const fade = gain(0, ctx.destination);
  const ceilingTrim = gain(CEILING_TRIM, fade); // the ceiling's automatic make-up gain, taken back
  const ceiling = ctx.createDynamicsCompressor();
  ceiling.threshold.value = CEILING.threshold; ceiling.knee.value = CEILING.knee; ceiling.ratio.value = CEILING.ratio;
  ceiling.attack.value = CEILING.attack; ceiling.release.value = CEILING.release;
  ceiling.connect(ceilingTrim);
  const post = gain(1, ceiling);
  const trim = gain(0.6, post); // the limiter's automatic make-up gain, taken back
  const limiter = ctx.createDynamicsCompressor();
  limiter.threshold.value = -10; limiter.knee.value = 0; limiter.ratio.value = 20;
  limiter.attack.value = 0.002; limiter.release.value = 0.2;
  limiter.connect(trim);
  const air = ctx.createBiquadFilter();
  air.type = "lowpass"; air.frequency.value = 8500; air.Q.value = 0.5;
  air.connect(limiter);
  const glue = ctx.createDynamicsCompressor();
  glue.threshold.value = -30; glue.knee.value = 20; glue.ratio.value = 2;
  glue.attack.value = 0.08; glue.release.value = 0.8;
  glue.connect(air);
  const mix = gain(LEVEL, glue);

  /* Reverb (a short room for the recorded looks: only cues and fallback plucks use it there) */
  const verbIn = gain(1);
  const verbHp = ctx.createBiquadFilter();
  verbHp.type = "highpass"; verbHp.frequency.value = 140; verbHp.Q.value = 0.5;
  const pre = ctx.createDelay(0.2);
  pre.delayTime.value = 0.035;
  const conv = ctx.createConvolver();
  conv.normalize = false;
  conv.buffer = opts.impulse?.sampleRate === ctx.sampleRate ? opts.impulse :
    filed ? makeImpulse(ctx, 2.6, 2.3, rand) : makeImpulse(ctx, 5.5, 5.2, rand);
  verbIn.connect(verbHp); verbHp.connect(pre); pre.connect(conv); conv.connect(gain(filed ? 0.4 : 0.55, mix));

  /* The three levels: the synthesised bed (dry and its reverb sends), the cues, the recorded path */
  const bed = gain(levelGain(levels.music), mix);
  const bedVerb = gain(levelGain(levels.music), verbIn);
  const fx = gain(levelGain(levels.effects), mix);
  const fxVerb = gain(levelGain(levels.effects), verbIn);
  const driveBus = gain(levelGain(levels.effects), post);
  const fileBed = gain(levelGain(levels.music), post);
  const voiceOut = gain(levelGain(levels.voices) * FILE.voice, post);
  const drive = createDrive(ctx, driveBus, {
    seed: (opts.seed === undefined ? 1 : opts.seed) ^ 0x5f3759df,
    loadClip: opts.loadClip,
  });

  /* Drone (comic: a minor third up and softer) */
  const tr = comic ? COMIC_TR : 0;
  const droneLp = ctx.createBiquadFilter();
  droneLp.type = "lowpass"; droneLp.frequency.value = comic ? 680 : 520; droneLp.Q.value = 0.6;
  const droneBus = gain(layers.drone ? MIX.drone * (comic ? 0.55 : 1) : 0, bed);
  droneLp.connect(droneBus);
  const droneSend = gain(0.22, bedVerb);
  droneLp.connect(gain(layers.drone ? MIX.drone * (comic ? 0.55 : 1) : 0, droneSend));
  lfo(0.0123, 230, droneLp.frequency);
  lfo(0.0071, 0.25, droneLp.Q);
  function pair(f, to) { // a sine and a softer triangle a few cents apart (chip: a triangle and a faint square)
    const d = 3 + rand() * 4;
    const a = ctx.createOscillator();
    if (chip) { a.type = "triangle"; }
    a.frequency.value = f * cents(d);
    const b = ctx.createOscillator();
    b.type = chip ? "square" : "triangle";
    b.frequency.value = f * cents(-d);
    a.connect(to);
    b.connect(gain(chip ? 0.07 : 0.45, to));
    sources.push(a, b);
    return [a, b];
  }
  if (layers.drone) {
    for (const [midi, level, rate] of DRONE) {
      const vg = gain(level, droneLp);
      lfo(rate, level * 0.35, vg.gain);
      pair(hz(midi + tr), vg);
    }
  }
  const COLOR_LEVEL = 0.045;
  const color = [];
  let colorOn = 0;
  let colorMidi = COLOR[2];
  if (layers.drone) {
    for (let k = 0; k < 2; k++) {
      const vg = gain(k === 0 ? COLOR_LEVEL : 0, droneLp);
      color.push({ g: vg, osc: pair(hz((k === 0 ? colorMidi : COLOR[3]) + tr), vg) });
    }
  }

  /* Shimmer, bells, plucks and cues: a dry bus and the reverb */
  const shimmerBus = gain(layers.shimmer || layers.pluck ? MIX.shimmer : 0, bed);
  const shimmerVerb = gain(layers.shimmer || layers.pluck ? MIX.shimmer : 0, bedVerb);
  const bellBus = gain(layers.bells ? MIX.bells : 0, bed);
  const bellVerb = gain(layers.bells ? MIX.bells : 0, bedVerb);
  const cueBus = gain(MIX.cue, fx);
  const cueVerb = gain(MIX.cue, fxVerb);

  /* Wind */
  // 19 s of noise, read by two sources at different, slowly drifting rates: neither stream comes
  // back to the same sound at a fixed period (an 11 s loop at rate 1 measures as a sample-exact
  // repeat, r = 0.94 at 11 s; tools: the 3-minute repetition check)
  let noise = !layers.wind && look === "real" ? null : makeNoise(ctx, 19, rand);
  const windBus = gain(layers.wind ? MIX.wind : 0);
  const windLp = ctx.createBiquadFilter(); // dark: the wind never hisses
  windLp.type = "lowpass"; windLp.frequency.value = 1800; windLp.Q.value = 0.5;
  windLp.connect(windBus);
  windBus.connect(bed);
  windBus.connect(gain(0.35, bedVerb));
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

  /* Notes: every note's end time in a fixed ring (the cap; no per-note bookkeeping arrays) */
  const NOTE_CAP = 14;
  const noteEnds = new Float64Array(NOTE_CAP);
  function noteSlot(at) {
    for (let i = 0; i < NOTE_CAP; i++) { if (noteEnds[i] <= at) { return i; } }
    return -1;
  }
  function voices(at = ctx.currentTime) {
    let n = 0;
    for (let i = 0; i < NOTE_CAP; i++) { if (noteEnds[i] > at) { n += 1; } }
    return n;
  }

  /* One struck tone: additive partials with a soft attack and an exponential tail.
     amp: peak level; decay: seconds to about -60 dB; wet: the share sent to the reverb. */
  function strike(at, f, amp, decay, pan, wet, partials, dry, verb, attack = 0.012) {
    const slot = noteSlot(at);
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
    noteEnds[slot] = end;
    return true;
  }

  /* The chip voices: one oscillator (triangle, square or a 25% pulse) through a low-pass a few
     harmonics up, a quick attack and a short exponential tail. */
  let pulse = null;
  if (chip) { // a 25% pulse wave, its first 24 harmonics
    const n = 25;
    const real = new Float32Array(n);
    const imag = new Float32Array(n);
    for (let k = 1; k < n; k++) {
      real[k] = Math.sin(2 * Math.PI * k * 0.25) / (k * Math.PI);
      imag[k] = (1 - Math.cos(2 * Math.PI * k * 0.25)) / (k * Math.PI);
    }
    pulse = ctx.createPeriodicWave(real, imag);
  }
  function chipNote(at, f, amp, decay, pan, wet, type, dry, verb, attack = 0.004, bright = 5) {
    const slot = noteSlot(at);
    if (slot < 0) { return false; }
    const o = ctx.createOscillator();
    if (type === "pulse") { o.setPeriodicWave(pulse); } else { o.type = type; }
    o.frequency.value = f;
    const lp = ctx.createBiquadFilter();
    lp.type = "lowpass"; lp.frequency.value = Math.min(5200, f * bright); lp.Q.value = 0.5;
    const g = gain(0);
    const tau = decay / 6.9;
    g.gain.setValueAtTime(0, at);
    g.gain.linearRampToValueAtTime(amp, at + attack);
    g.gain.setTargetAtTime(0, at + attack, tau);
    const p = ctx.createStereoPanner();
    p.pan.value = pan;
    const dg = gain(1 - wet, dry);
    const wg = gain(wet, verb);
    o.connect(lp); lp.connect(g); g.connect(p); p.connect(dg); p.connect(wg);
    const stop = at + attack + tau * 9;
    o.start(at); o.stop(stop);
    o.onended = () => { lp.disconnect(); g.disconnect(); p.disconnect(); dg.disconnect(); wg.disconnect(); };
    noteEnds[slot] = stop;
    return true;
  }

  /* An FM note (the comic's marimba and pizzicato, the isles' kalimba and harp): a sine carrier
     whose frequency a sine modulator moves; the modulation falls away fast (the strike's
     brightness), the level more slowly. */
  function fmNote(at, f, amp, decay, pan, wet, voice, dry, verb, attack = 0.003) {
    const slot = noteSlot(at);
    if (slot < 0) { return false; }
    const car = ctx.createOscillator();
    car.frequency.value = f;
    const mod = ctx.createOscillator();
    mod.frequency.value = f * voice.ratio;
    const depth = gain(0);
    depth.gain.setValueAtTime(f * voice.index, at);
    depth.gain.setTargetAtTime(0, at, voice.bright);
    mod.connect(depth); depth.connect(car.frequency);
    const g = gain(0);
    const tau = decay / 6.9;
    g.gain.setValueAtTime(0, at);
    g.gain.linearRampToValueAtTime(amp, at + attack);
    g.gain.setTargetAtTime(0, at + attack, tau);
    const p = ctx.createStereoPanner();
    p.pan.value = pan;
    const dg = gain(1 - wet, dry);
    const wg = gain(wet, verb);
    car.connect(g); g.connect(p); p.connect(dg); p.connect(wg);
    const stop = at + attack + tau * 9;
    car.start(at); mod.start(at); car.stop(stop); mod.stop(stop);
    car.onended = () => { mod.disconnect(); depth.disconnect(); g.disconnect(); p.disconnect(); dg.disconnect(); wg.disconnect(); };
    noteEnds[slot] = stop;
    return true;
  }

  /* An airy sweep: noise through a band-pass gliding between two frequencies, panning across
     (chip: the glide moves in eight audible steps). */
  function sweep(at, f0, f1, dur, amp) {
    const slot = noteSlot(at);
    if (slot < 0) { return false; }
    const src = ctx.createBufferSource();
    src.buffer = noise ||= makeNoise(ctx, 19, rand);
    const bp = ctx.createBiquadFilter(); // two band-passes in a row: a narrow, dark band (no hiss)
    bp.type = "bandpass"; bp.Q.value = 1.2;
    blockRate(bp.frequency);
    const bp2 = ctx.createBiquadFilter();
    bp2.type = "bandpass"; bp2.Q.value = 1.2;
    blockRate(bp2.frequency);
    bp.frequency.setValueAtTime(f0, at);
    bp2.frequency.setValueAtTime(f0, at);
    if (chip) {
      for (let k = 1; k < 8; k++) {
        const f = f0 * Math.pow(f1 / f0, k / 7);
        bp.frequency.setValueAtTime(f, at + (dur * k) / 8);
        bp2.frequency.setValueAtTime(f, at + (dur * k) / 8);
      }
    } else {
      bp.frequency.exponentialRampToValueAtTime(f1, at + dur);
      bp2.frequency.exponentialRampToValueAtTime(f1, at + dur);
    }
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
    noteEnds[slot] = at + dur + 0.05;
    return true;
  }

  /* The recorded beds and the clips (the 48 kHz path past the limiter) */
  let musicOn = false;
  const loops = {};
  function loopIn(name, buffer, level, seconds) {
    if (!buffer || loops[name]) { return false; }
    const at = ctx.currentTime + 0.05;
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.loop = true;
    const g = gain(0, fileBed);
    g.gain.setValueAtTime(0, at);
    g.gain.linearRampToValueAtTime(level, at + seconds);
    src.connect(g);
    src.start(at, rand() * Math.max(0, buffer.duration - 1)); // anywhere in the loop: no fixed opening
    loops[name] = { src, g };
    return true;
  }
  const clipEnds = new Float64Array(VOICE_CAP);
  function voice(buffer, o = {}, at) {
    if (!buffer) { return false; }
    const t = Math.max(at === undefined ? ctx.currentTime : at, ctx.currentTime) + 0.01;
    let slot = -1;
    for (let i = 0; i < VOICE_CAP; i++) { if (clipEnds[i] <= t) { slot = i; break; } }
    if (slot < 0) { return false; }
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    const p = ctx.createStereoPanner();
    p.pan.value = Math.max(-1, Math.min(1, o.pan || 0));
    const g = gain(typeof o.gain === "number" ? o.gain : 1, p);
    src.connect(g); p.connect(voiceOut);
    src.start(t);
    src.onended = () => { src.disconnect(); g.disconnect(); p.disconnect(); };
    clipEnds[slot] = t + buffer.duration;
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
  function arpAt(at) { // chip: a short arpeggio of pulse notes from a random-walk root, up or down, by step or skip
    const r = rand();
    const step = r < 0.3 ? -1 : r < 0.6 ? 1 : r < 0.8 ? -2 : 2;
    walk = Math.max(0, Math.min(ARP.length - 3, walk + step));
    const notes = 3 + Math.floor(rand() * 3);
    const up = rand() < 0.6;
    const stride = rand() < 0.5 ? 1 : 2;
    const pan = rand() * 1.2 - 0.6;
    let t = at;
    for (let k = 0; k < notes; k++) {
      const idx = Math.min(ARP.length - 1, walk + (up ? k : notes - 1 - k) * stride);
      const amp = 0.016 * (0.6 + 0.4 * rand()) * (k === 0 ? 1.15 : 1);
      chipNote(t, hz(ARP[idx]), amp, 0.55 + rand() * 0.3, pan, 0.5, "pulse", shimmerBus, shimmerVerb, 0.004, 4);
      t += ARP_STEP;
    }
    return t;
  }
  function phraseAt(at) { // comic: two swung bars, a marimba walk over a pizzicato bass, then a rest
    const beat = 60 / COMIC_BPM;
    const swing = beat * 0.64; // the off-beat eighth comes late
    let t = at;
    for (let bar = 0; bar < 2; bar++) {
      const [lo, hi] = PIZZ[Math.floor(rand() * PIZZ.length)];
      fmNote(t, hz(lo), 0.05, 0.9, -0.25, 0.2, PLUCK, shimmerBus, shimmerVerb, 0.004);
      fmNote(t + 2 * beat, hz(hi), 0.04, 0.8, -0.2, 0.2, PLUCK, shimmerBus, shimmerVerb, 0.004);
      for (let b = 0; b < 4; b++) {
        for (const off of [0, swing]) {
          if (rand() < 0.42) { continue; }
          const r = rand();
          walk = Math.max(0, Math.min(MARIMBA.length - 1, walk + (r < 0.35 ? -1 : r < 0.7 ? 1 : r < 0.85 ? -2 : 2)));
          const amp = 0.022 * (0.7 + 0.3 * rand()) * (off ? 0.8 : 1);
          fmNote(t + b * beat + off, hz(MARIMBA[walk]), amp, 0.7 + rand() * 0.3, 0.3 - rand() * 0.2, 0.3, WOOD, shimmerBus, shimmerVerb);
        }
      }
      t += 4 * beat;
    }
    return t;
  }
  function pluckAt(at) { // the recorded looks' fallback: soft harp (isles) or piano (real) plucks, a slow walk
    const scale = look === "isles" ? HARP : PIANO;
    const r = rand();
    walk = Math.max(0, Math.min(scale.length - 2, walk + (r < 0.3 ? -1 : r < 0.6 ? 1 : r < 0.8 ? -2 : 2)));
    const notes = rand() < 0.3 ? 2 : 1;
    let t = at;
    for (let k = 0; k < notes; k++) {
      const f = hz(scale[Math.min(scale.length - 1, walk + k * 2)]);
      const amp = 0.04 * (0.6 + 0.4 * rand());
      if (look === "isles") { fmNote(t, f, amp, 2.6, rand() * 1.2 - 0.6, 0.45, HARPV, shimmerBus, shimmerVerb, 0.006); }
      else { strike(t, f, amp, 3.2, rand() * 1.2 - 0.6, 0.4, SOFT, shimmerBus, shimmerVerb, 0.008); }
      t += 0.32 + rand() * 0.2;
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
    while ((layers.shimmer || (layers.pluck && !musicOn)) && nextShimmer < until) {
      if (comic) {
        const end = phraseAt(nextShimmer);
        nextShimmer = end + 2.5 + rand() * 5.5; // a rest of a few seconds between phrases
        continue;
      }
      const end = layers.shimmer ? (chip ? arpAt(nextShimmer) : shimmerAt(nextShimmer)) : pluckAt(nextShimmer);
      const gap = -Math.log(1 - rand()) * 2.6; // exponential gaps, mean 2.6 s
      nextShimmer = Math.max(end + 0.4, nextShimmer + 0.7 + gap);
    }
    while (layers.bells && nextBell < until) {
      if (chip) { chipNote(nextBell, hz(DISTANT[Math.floor(rand() * DISTANT.length)] - 12), 0.05, 2.4 + rand(), rand() * 1.2 - 0.6, 0.8, "triangle", bellBus, bellVerb, 0.03, 3); }
      else { strike(nextBell, hz(DISTANT[Math.floor(rand() * DISTANT.length)]), 0.06, 8 + rand() * 3, rand() * 1.2 - 0.6, 0.88, BELL, bellBus, bellVerb, 0.03); }
      nextBell += 16 + rand() * 26;
    }
    while (layers.drone && nextColor < until) {
      // the colour voice: the silent slot takes a new tone, then the two crossfade over 9 s
      let midi = colorMidi;
      while (midi === colorMidi) { midi = COLOR[Math.floor(rand() * COLOR.length)]; }
      const t = nextColor;
      const from = color[colorOn];
      const to = color[1 - colorOn];
      to.osc[0].frequency.setValueAtTime(hz(midi + tr) * cents(4), t);
      to.osc[1].frequency.setValueAtTime(hz(midi + tr) * cents(-4), t);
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

  /* Cues, rate-limited by their own clock (the context time), so offline renders match. Each look
     voices them its own way (chip, comic, isles, or the struck glass of cosmos and real). */
  const isles = look === "isles";
  const ctr = look === "real" ? REAL_TR : 0; // the struck-glass cues' key: D (cosmos) or F (real)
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
      if (chip) { return chipNote(t, hz(midi), o.entity ? 0.05 : 0.042, 0.16, rand() * 0.6 - 0.3, 0.2, "square", cueBus, cueVerb, 0.003, 3); }
      if (comic) { return fmNote(t, hz(midi + COMIC_TR), o.entity ? 0.05 : 0.04, 0.18, rand() * 0.6 - 0.3, 0.15, { ratio: 1.5, index: 2.4, bright: 0.012 }, cueBus, cueVerb, 0.002); } // a wood-block tick
      if (isles) { return fmNote(t, hz(midi - 2), o.entity ? 0.05 : 0.04, 0.6, rand() * 0.6 - 0.3, 0.25, KALIMBA, cueBus, cueVerb); }
      return strike(t, hz(midi + ctr), o.entity ? 0.07 : 0.06, 1.1, rand() * 0.6 - 0.3, 0.35, CHIME, cueBus, cueVerb, 0.008);
    }
    if (kind === "select") {
      if (t - last.select < 0.2) { return false; }
      last.select = t;
      if (chip) { // two notes a fifth apart, the second a beat later
        const root = o.entity ? 69 : 74;
        const a = chipNote(t, hz(root), 0.075, 0.6, -0.1, 0.35, "triangle", cueBus, cueVerb, 0.004, 4);
        const b = chipNote(t + 0.11, hz(root + 7), 0.07, 0.9, 0.1, 0.4, "triangle", cueBus, cueVerb, 0.004, 4);
        return a || b;
      }
      if (comic || isles) { // two plucks a fourth apart (comic: pizzicato; isles: kalimba)
        const root = (comic ? (o.entity ? 65 : 72) : (o.entity ? 67 : 74));
        const voiceOf = comic ? PLUCK : KALIMBA;
        const a = fmNote(t, hz(root), 0.07, 0.7, -0.1, 0.3, voiceOf, cueBus, cueVerb);
        const b = fmNote(t + 0.1, hz(root + 5), 0.065, 0.9, 0.1, 0.35, voiceOf, cueBus, cueVerb);
        return a || b;
      }
      return strike(t, hz((o.entity ? 62 : 69) + ctr), 0.1, 3.2, 0, 0.45, BELL, cueBus, cueVerb, 0.01);
    }
    if (kind === "pick") {
      if (t - last.pick < 0.12) { return false; }
      last.pick = t;
      const slot = Math.max(0, Math.min(PICK.length - 1, o.slot | 0));
      const pan = (slot - 1.5) * 0.25;
      if (chip) { return chipNote(t, hz(PICK[slot]), 0.06, 0.45, pan, 0.3, "square", cueBus, cueVerb, 0.004, 3); }
      if (comic) { return fmNote(t, hz(COMIC_PICK[slot]), 0.08, 0.9, pan, 0.3, WOOD, cueBus, cueVerb); }
      if (isles) { return fmNote(t, hz(ISLE_PICK[slot]), 0.07, 1.2, pan, 0.35, KALIMBA, cueBus, cueVerb); }
      return strike(t, hz(PICK[slot] + ctr), 0.11, 1.7, pan, 0.4, SOFT, cueBus, cueVerb, 0.025);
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
      if (chip || comic || isles) { // a short rising triad
        const triad = chip ? TRIAD[rand() < 0.5 ? 0 : 1] : comic ? [77, 81, 84] : [79, 83, 86];
        const amp = 0.016 + rand() * 0.006;
        const pan = rand() * 1.2 - 0.6;
        let ok = false;
        for (let k = 0; k < 3; k++) {
          ok = (chip ? chipNote(t + k * 0.045, hz(triad[k]), amp, 0.3, pan, 0.45, "pulse", cueBus, cueVerb, 0.002, 4)
            : fmNote(t + k * 0.05, hz(triad[k]), amp * 1.4, 0.4, pan, 0.4, comic ? WOOD : KALIMBA, cueBus, cueVerb, 0.002)) || ok;
        }
        return ok;
      }
      return strike(t, hz(SPARKLE[Math.floor(rand() * SPARKLE.length)] + ctr), 0.022 + rand() * 0.012, 0.6, rand() * 1.2 - 0.6, 0.5, TINY, cueBus, cueVerb, 0.004);
    }
    return false;
  }

  /* One slider's level (music: the synthesised bed and the recorded one; effects: the cues;
     voices: greetings and pets). */
  function setLevel(kind, v, at) {
    if (!KINDS.includes(kind)) { return; }
    levels[kind] = Math.max(0, Math.min(1, Number(v) || 0));
    const t = Math.max(at === undefined ? ctx.currentTime : at, ctx.currentTime);
    const g = levelGain(levels[kind]);
    const to = (node, value) => node.gain.setTargetAtTime(value, t, 0.06);
    if (kind === "music") { to(bed, g); to(bedVerb, g); to(fileBed, g); }
    if (kind === "effects") { to(fx, g); to(fxVerb, g); to(driveBus, g); }
    if (kind === "voices") { to(voiceOut, g * FILE.voice); }
  }

  return {
    ctx,
    look,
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
    scheduleUntil(until) { scheduleUntil(until); drive.tick(ctx.currentTime); },
    fadeTo,
    setLevel,
    levels() { return { ...levels }; },
    cue,
    voice,
    drive,
    effects(play) { play(ctx, driveBus); },
    setMusic(buffer) { const ok = loopIn("music", buffer, FILE.music, 4); if (ok) { musicOn = true; } return ok; },
    setAmbience(buffer) { return loopIn("ambience", buffer, FILE.ambience, 3); },
    voices,
    dispose() {
      drive.dispose();
      for (const s of sources) { try { s.stop(); } catch (e) { /* not started */ } }
      for (const name of Object.keys(loops)) { try { loops[name].src.stop(); } catch (e) { /* not started */ } }
      fade.disconnect();
    },
  };
}

/* The page's controller ---------------------------------------------------------------------- */

let live = null; // the controller, once wired: the views' cues go through it

/* A cue from a view (a one-line call where it fires); silent unless the sound is on and audible. */
export function cue(kind, opts) {
  if (live) { live.cue(kind, opts); }
}

/* Per-frame vehicle report from the city walk (zero allocation); silent unless sound is on and unobstructed. */
export function driveFrame(report) {
  if (live) { live.drive(report); }
}

// While the player is taking a seat, prepare the two short reverberation tails.
// The audio device and the recorded beds still wait for a sound gesture.
let prepared;
export function prepareEffects(ready) {
  if (!live?.canPrepare() || typeof requestIdleCallback !== "function" || typeof AudioBuffer !== "function") return;
  const sampleRate = FILE_RATE;
  const heap = { sampleRate, createBuffer: (numberOfChannels, length) => new AudioBuffer({numberOfChannels, length, sampleRate}) };
  let next = requestIdleCallback(() => {
    if (!live?.canPrepare()) return;
    ready();
    next = requestIdleCallback(() => {
      if (live?.canPrepare()) prepared = makeImpulse(heap, 2.6, 2.3, seeded(Date.now()));
    });
  });
  return () => { cancelIdleCallback(next); prepared = null; };
}

export function playEffects(play, firstChoice = false) { live?.effects(play, firstChoice); }

/* Silence vehicle sounds immediately when the walk pauses, ends, or is covered. */
export function driveQuiet() {
  if (live) { live.driveQuiet(); }
}

/* wireSound(state, button, t, look): the top bar's speaker button (and its panel of three
   volume sliders), M, the state's cues (select, picks with greetings and pets, both views' 2D/3D
   modes, memories flaring in while time plays) and the tab's visibility. `look` defaults to the
   page's skin. Returns {toggle()}. */
export function wireSound(state, button, t, look = SKIN) {
  const fixedLook = arguments.length >= 4;
  const activeLook = () => (fixedLook ? look : SKIN);
  const AC = window.AudioContext || window.webkitAudioContext;
  const store = QMPrefs;
  let on = false, chosen = false;
  try {
    const pref = store?.getItem(KEY_ON);
    on = pref === "1";
    chosen = pref != null;
  } catch (e) { /* storage may be blocked */ }
  const levels = loadLevels(store);
  let ctx = null;
  let engine = null;
  let running = false;   // the context plays (started from a gesture, not suspended)
  let timer = 0;
  let suspendTimer = 0;
  let releaseTimer = 0;
  // fallbacks: files that could not be fetched or decoded, and an Ogg probe that failed (the pick
  // tone or the procedural bed played instead); releases: contexts closed after a minute off
  const stats = { jsMs: 0, calls: 0, cues: 0, greetings: 0, pets: 0, fetches: 0, fallbacks: 0, releases: 0, lastClip: null };
  if (state.options && state.options.debug) {
    window.__qmu_sound = { stats, voices: () => (engine ? engine.voices() : 0), driveNodes: () => (engine ? engine.drive.nodes() : { user: 0, others: 0, slots: 0 }), on: () => on, running: () => running, context: () => (ctx ? ctx.state : "none"), rate: () => (ctx ? ctx.sampleRate : 0), look: () => activeLook(), levels: () => ({ ...levels }), format: () => format, clips: () => clips.size };
  }

  /* The panel: built here (CSP: createElement only), shown on hover, focus or a long press. */
  const wrap = document.createElement("div");
  wrap.className = "sound-ctl";
  button.parentNode.insertBefore(wrap, button);
  wrap.appendChild(button);
  const pop = document.createElement("div");
  pop.className = "sound-pop";
  const panel = document.createElement("div");
  panel.className = "sound-panel";
  panel.setAttribute("role", "group");
  const rows = {};
  for (const kind of KINDS) {
    const name = document.createElement("span");
    name.className = "sound-name";
    const slider = document.createElement("input");
    slider.type = "range"; slider.min = "0"; slider.max = "100"; slider.step = "1";
    slider.className = "sound-volume";
    slider.dataset.kind = kind;
    slider.value = String(Math.round(levels[kind] * 100));
    const readout = document.createElement("span");
    readout.className = "sound-readout";
    panel.append(name, slider, readout);
    rows[kind] = { name, slider, readout };
    slider.addEventListener("input", () => {
      levels[kind] = saveLevel(store, kind, Number(slider.value) / 100);
      paintLevel(kind);
      if (engine) { engine.setLevel(kind, levels[kind]); }
    });
  }
  const note = document.createElement("p");
  note.className = "sound-note";
  const noteText = document.createElement("span");
  const credits = document.createElement("a");
  credits.href = `${AUDIO_DIR}CREDITS.txt`;
  credits.target = "_blank";
  credits.rel = "noopener noreferrer";
  note.append(noteText, " ", credits);
  panel.appendChild(note);
  pop.appendChild(panel);
  wrap.appendChild(pop);

  function paintLevel(kind) {
    const r = rows[kind];
    r.readout.textContent = `${Math.round(levels[kind] * 100)}%`;
    r.slider.setAttribute("aria-valuetext", r.readout.textContent);
  }
  function label() {
    button.setAttribute("title", t("sound.label"));
    button.setAttribute("aria-label", t("sound.label"));
    panel.setAttribute("aria-label", t("sound.volume"));
    for (const kind of KINDS) {
      rows[kind].name.textContent = t(`sound.${kind}`);
      rows[kind].slider.setAttribute("aria-label", t(`sound.${kind}`));
      paintLevel(kind);
    }
    noteText.textContent = t("sound.ai_note");
    credits.textContent = t("sound.credits");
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

  /* The shipped clips and beds: fetched from the console's own origin (connect-src 'self') and
     decoded once, only after the sound is on; a file that cannot be fetched or decoded is null.
     The format (Ogg Opus, or AAC for the clips) is chosen once by decoding PROBE_OGG. */
  const clips = new Map();
  let format = null;   // "ogg" or "m4a" once the probe has answered
  let probe = null;
  function decode(c, bytes) {
    return new Promise((resolve) => { // the promise form, and the callback form of older engines
      const done = (buf) => resolve(buf || null);
      try {
        const p = c.decodeAudioData(bytes, done, () => resolve(null));
        if (p && p.then) { p.then(done, () => resolve(null)); }
      } catch (e) { resolve(null); }
    });
  }
  function probeFormat() {
    if (!probe) {
      const raw = window.atob(PROBE_OGG);
      const bytes = new Uint8Array(raw.length);
      for (let i = 0; i < raw.length; i += 1) { bytes[i] = raw.charCodeAt(i); }
      probe = decode(ctx, bytes.buffer).then((buf) => {
        format = buf ? "ogg" : "m4a";
        if (!buf) { stats.fallbacks += 1; }
        return format;
      });
    }
    return probe;
  }
  function clip(name, bed = false) {
    if (!ctx || !name) { return Promise.resolve(null); }
    if (!clips.has(name)) {
      const c = ctx;
      clips.set(name, probeFormat().then((fmt) => {
        if (bed && fmt !== "ogg") { return null; } // no Ogg: the procedural bed plays
        const file = fmt === "ogg" ? name : name.replace(/\.ogg$/, ".m4a");
        stats.fetches += 1;
        return window.fetch(AUDIO_DIR + file, { credentials: "same-origin", cache: "default" })
          .then((res) => (res.ok ? res.arrayBuffer() : null))
          .then((bytes) => (bytes ? decode(c, bytes) : null))
          .catch(() => null)
          .then((buf) => { if (!buf) { stats.fallbacks += 1; } return buf; });
      }));
    }
    return clips.get(name);
  }
  function loadBeds() {
    const files = LOOK_FILES[engine.look];
    if (!files) { return; }
    const e = engine;
    clip(files.music, true).then((buf) => { if (engine === e) { e.setMusic(buf); } });
    clip(files.ambience, true).then((buf) => { if (engine === e) { e.setAmbience(buf); } });
  }
  /* Off for RELEASE_S: the engine, the decoded files and the context go (startAudio rebuilds them). */
  function release() {
    releaseTimer = 0;
    if (on || !ctx) { return; }
    stopTimer();
    unlisten();
    const c = ctx;
    try { engine.dispose(); } catch (e) { /* already stopped */ }
    engine = null;
    ctx = null;
    running = false;
    clips.clear();
    try { const p = c.close(); if (p && p.catch) { p.catch(() => {}); } } catch (e) { /* closed */ }
    stats.releases += 1;
    paint();
  }

  // Browsers let a context start only after a user activation, and not every event is one (a touch's
  // pointerdown, Escape or Tab are not). Until the context really runs, every gesture tries again.
  const GESTURES = ["pointerup", "click", "touchend", "keydown"];
  let listening = false;
  function wake(ev) {
    if (ev.type === "keydown" && shortcut(ev) === "m") { return; } // M itself toggles
    if (wrap.contains(ev.target)) { return; } // the button and sliders handle themselves
    if (!on || (ctx && ctx.state === "running")) { unlisten(); return; }
    startAudio();
  }
  function listen() { if (!listening) { listening = true; GESTURES.forEach((type) => document.addEventListener(type, wake, true)); } }
  function unlisten() { if (listening) { listening = false; GESTURES.forEach((type) => document.removeEventListener(type, wake, true)); } }

  // Only ever called from a user gesture (a click, a key, or a gesture after a remembered "on").
  function startAudio() {
    if (!AC) { return; }
    window.clearTimeout(suspendTimer);
    window.clearTimeout(releaseTimer);
    releaseTimer = 0;
    if (!ctx) {
      try { ctx = new AC({ latencyHint: "balanced", sampleRate: sampleRateFor(look) }); } catch (e) { ctx = null; }
      if (!ctx) { try { ctx = new AC({ latencyHint: "balanced" }); } catch (e) { ctx = null; return; } } // an engine without the option
      engine = createEngine(ctx, { seed: (Date.now() ^ (Math.random() * 4294967296)) >>> 0,
        loadClip: (name) => clip(name, false), impulse: prepared, look, levels });
      prepared = null;
      engine.start(ctx.currentTime + 0.05);
      probeFormat(); // the format is known before the first click (no network: a 163-byte probe)
      loadBeds();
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
    engine.drive.quiet();
    engine.fadeTo(0, seconds);
    window.clearTimeout(suspendTimer);
    suspendTimer = window.setTimeout(() => {
      if (!ctx || audible()) { return; }
      stopTimer();
      ctx.suspend();
      if (!on) {
        running = false;
        paint();
        window.clearTimeout(releaseTimer);
        releaseTimer = window.setTimeout(release, RELEASE_S * 1000);
      }
    }, seconds * 1000 + 150);
  }
  function setOn(next, gesture) {
    if (!AC) { return; }
    chosen = true;
    on = next;
    try { if (store) { store.setItem(KEY_ON, on ? "1" : "0"); } } catch (e) { /* storage may be blocked */ }
    if (on && gesture) { startAudio(); } else if (!on) { unlisten(); quiet(FADE_S); }
    paint();
  }
  // "On" but not playing (a remembered "on" waiting for a gesture, dimmed; or a context the browser
  // has not let start yet): the click or M starts it rather than turning it off.
  function waiting() { return on && (!running || (ctx && ctx.state !== "running" && !document.hidden)); }
  function toggle() { if (AC && waiting()) { startAudio(); return; } setOn(!on, true); }

  // A remembered "on" waits for the page's first gesture (browsers start audio only from one).
  if (on && AC) { listen(); }

  // The button: a click toggles; a long press (touch) opens the panel instead.
  // On phones the panel spans the screen under the button (app.css): its top follows the button,
  // whose row moves as the top bar wraps (CSSOM: allowed by the page's CSP).
  function placePop() {
    if (wrap.style && button.getBoundingClientRect) { wrap.style.setProperty("--sound-top", `${Math.round(button.getBoundingClientRect().bottom)}px`); }
  }
  ["pointerenter", "focusin"].forEach((type) => wrap.addEventListener(type, placePop));
  let pressTimer = 0;
  let longPress = false;
  button.addEventListener("pointerdown", (ev) => {
    longPress = false;
    if (ev.pointerType === "mouse") { return; }
    pressTimer = window.setTimeout(() => { longPress = true; placePop(); wrap.classList.add("is-open"); }, 450);
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach((type) => button.addEventListener(type, () => window.clearTimeout(pressTimer)));
  button.addEventListener("click", (ev) => {
    if (longPress) { ev.preventDefault(); longPress = false; return; }
    toggle();
  });
  button.addEventListener("contextmenu", (ev) => { if (longPress) { ev.preventDefault(); } });
  document.addEventListener("pointerdown", (ev) => { if (!wrap.contains(ev.target)) { wrap.classList.remove("is-open"); } });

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
    // a planet click picks it and opens its card: the pick's tone (or greeting) says it, no bell on top
    if (sel.kind === "entity" && justPicked === sel.id) { justPicked = null; return; }
    play("select", { entity: sel.kind === "entity" });
  });

  /* Greetings and pets: a newly picked person greets (or a pet calls) when its interval has
     passed; otherwise, and whenever its clip is not there in time, the pick tone plays. */
  const greeter = createGreeter();
  const petter = createGreeter();
  const clock = () => performance.now() / 1000;
  /* The n-th (from 0) clip of a person or pet: its voice or species from the look's hint, if any. */
  function clipAt(id, type, n) {
    const hint = hintOf(state, id);
    if (type === "person") { return greetFile(voiceFor(id, hint), greetLang(state.lang), lineFor(id, n)); }
    return petFile(petKind(hint), id, n);
  }
  function clipFor(id, type) {
    return clipAt(id, type, Math.max(0, (type === "person" ? greeter : petter).count(id) - 1));
  }
  function ahead(id) { // the next clip of a person or a pet, fetched before it is wanted
    const ent = audible() ? state.data.entity(id) : null;
    if (!ent || (ent.type !== "person" && ent.type !== "pet")) { return; }
    const name = clipAt(id, ent.type, (ent.type === "person" ? greeter : petter).count(id));
    if (name) { clip(name); }
  }
  function speak(name, slot, tone = true) { // tone: the pick tone stands in for a clip that does not come
    const asked = clock();
    const pan = (Math.max(0, Math.min(3, slot | 0)) - 1.5) * 0.25;
    clip(name).then((buf) => {
      if (!audible()) { return; }
      if (buf && clock() - asked <= SPEAK_LATE_S && engine.voice(buf, { pan })) { stats.lastClip = name; return; }
      if (!tone) { return; }
      timed(() => { if (engine.cue("pick", { slot })) { stats.cues += 1; } });
    });
  }
  const quietPicks = () => Boolean(state.greetsOnMeeting) && state.view === "web"; // they greet when they meet
  function react(p) {
    const ent = state.data.entity(p.id);
    const type = ent ? ent.type : null;
    if (quietPicks()) { ahead(p.id); play("pick", { slot: p.slot }); return; }
    if (type === "person" || type === "pet") {
      const rule = type === "person" ? greeter : petter;
      if (rule.due(p.id, clock())) {
        state.emit(GREET_EVENT, { id: p.id, kind: type });
        const name = clipFor(p.id, type);
        if (name && audible()) {
          stats[type === "person" ? "greetings" : "pets"] += 1;
          speak(name, p.slot);
          return;
        }
      }
    }
    play("pick", { slot: p.slot });
  }
  let said = { line: 0, at: -Infinity }; // the last hello of a meeting
  state.on("meet", (g) => {
    const ent = g && quietPicks() ? state.data.entity(g.id) : null;
    const type = ent ? ent.type : null;
    if (type !== "person" && type !== "pet") { return; }
    const rule = type === "person" ? greeter : petter;
    if (!rule.due(g.id, clock())) { return; }
    state.emit(GREET_EVENT, { id: g.id, kind: type });
    let n = rule.count(g.id) - 1;
    if (type === "person") {
      if (clock() - said.at < 6 && lineFor(g.id, n) === said.line) { n += 1; } // never the same words back
      said = { line: lineFor(g.id, n), at: clock() };
    }
    const name = clipAt(g.id, type, n);
    if (!name || !audible()) { return; }
    stats[type === "person" ? "greetings" : "pets"] += 1;
    speak(name, state.pickSlot ? state.pickSlot(g.id) : 0, false);
  });
  let pickedIds = new Set(state.picks.map((p) => p.id));
  state.on("picks", (list) => {
    justPicked = null;
    for (const p of list) {
      if (!pickedIds.has(p.id)) { justPicked = p.id; react(p); }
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
  state.on("view", (v) => { if (engine && v !== "web") { engine.drive.quiet(); } });

  function dialogCovers() {
    return Boolean(document.querySelector && document.querySelector('dialog[open], [role="dialog"]:not(dialog, [hidden])'));
  }

  live = {
    canPrepare: () => look === "real" && !ctx && !chosen,
    effects(play, firstChoice) {
      // Playing an instrument is itself a sound gesture. A remembered mute always wins.
      if (firstChoice && !chosen) { setOn(true, true); }
      if (engine && audible() && state.view === "web" && activeLook() === "real" && !dialogCovers()) {
        engine.effects(play);
      }
    },
    cue(kind, opts) {
      if (kind === "hover" || kind === "sweep") { play(kind, opts); }
      // a person or pet under the pointer: its next clip is fetched now, so a click plays at once
      if (kind === "hover" && opts && opts.entity && opts.id) { ahead(opts.id); }
    },
    drive(report) {
      if (!engine || !audible() || state.view !== "web" || activeLook() !== "real" || dialogCovers()) {
        if (engine) { engine.drive.quiet(); }
        return;
      }
      engine.drive.frame(report);
      if (report?.soundscape) { engine.effects(report.soundscape); }
    },
    driveQuiet() {
      if (engine) { engine.drive.quiet(); }
    },
    toggle,
  };
  return live;
}
