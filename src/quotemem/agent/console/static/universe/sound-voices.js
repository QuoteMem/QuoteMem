/* QuoteMem memory universe: who says what when a person or a pet is clicked, and the sound settings.

   No DOM, no audio: plain functions that sound.js uses and the tests call directly.

   Greetings. Eight designed voices (AI-generated from a written description; no real person was
   recorded or cloned), each with four short lines in Chinese and in English (audio/CREDITS.txt).
   - A person keeps one voice: a weighted pick from a hash of its subject id, so the same person
     always sounds the same, and neighbours mostly differ.
   - Who the person is narrows the pick (a hint, below): the voice follows the figure the look drew,
     and in a look that draws no people the user's own words. Without a hint the pick is an adult's voice of either sex (the 25- and 45-year-olds three times as often as the
     70-year-olds); a child's voice only ever for a hint that says child.
   - The line rotates: a person's n-th greeting says line (hash + n) mod 4.
   - The language follows the page's language (Chinese for zh*, English otherwise).
   - A person greets at most once per GREET_INTERVAL_S; a repeat click within it plays only the
     pick tone. Pets follow the same rule with their own sounds.

   Pets. The species is the one the look draws: the pixel look and the Cloud Isles both draw a cat,
   a dog, a rabbit or a bird from a hash of the id (pixel.js petSpecies, isles-figures.js
   petSpecies); the realistic look draws only dogs; the other looks use the pixel look's choice. A
   look may also register a pet's species as a hint ({species}). A rabbit makes no call: it plays
   the pick tone.

   Hints. state.voiceHints (main.js) maps a subject id to {female, age, species}: female true or
   false; age "child", "young", "middle", "old" or "adult" (the default: any adult); species "cat",
   "dog", "rabbit" or "bird". figures.js gives a person's; sound.js reads them.

   Settings. Three volumes (music and ambience, voices, effects), each 0..1, remembered per browser
   (localStorage), default DEFAULT_LEVEL. They take effect once the sound is on. */

export const GREET_INTERVAL_S = 30;
export const DEFAULT_LEVEL = 0.6;
export const KINDS = Object.freeze(["music", "voices", "effects"]);
export const LEVEL_KEYS = Object.freeze({
  music: "quotemem.universe.sound.music",
  voices: "quotemem.universe.sound.voices",
  effects: "quotemem.universe.sound.effects",
});

/* The voices: [name, weight, female, age]. A person's voice is a weighted pick among the voices
   its hint allows (an adult's of either sex without one). */
export const VOICES = Object.freeze([
  ["woman25", 3, true, "young"], ["man25", 3, false, "young"],
  ["woman45", 3, true, "middle"], ["man45", 3, false, "middle"],
  ["woman70", 1, true, "old"], ["man70", 1, false, "old"],
  ["girl8", 1, true, "child"], ["boy10", 1, false, "child"],
]);
const ADULT_AGES = Object.freeze(["young", "middle", "old"]);
export const LINES = 4;
export const LANGS = Object.freeze(["zh", "en"]);
/* The pets' sound files per species (a rabbit has none). */
export const PET_CALLS = Object.freeze({ dog: 3, cat: 3, bird: 3, rabbit: 0 });
const PET_KINDS = ["cat", "dog", "rabbit", "bird"];

/* FNV-1a, the same hash the looks use for their figures (pixel.js idHash, isles-figures.js fnv1a). */
export function fnv1a(text) {
  let h = 0x811c9dc5;
  const s = String(text ?? "");
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

/* FNV-1a with a final avalanche (murmur3's fmix32): ids that differ only in their last characters
   land far apart, so neighbours rarely share a voice. */
function spread(text) {
  let h = fnv1a(text);
  h ^= h >>> 16; h = Math.imul(h, 0x85ebca6b);
  h ^= h >>> 13; h = Math.imul(h, 0xc2b2ae35);
  h ^= h >>> 16;
  return h >>> 0;
}

/* The first value of isles-figures.js rngFrom(seed) (mulberry32). */
function firstDraw(seed) {
  let a = seed >>> 0;
  a = (a + 0x6d2b79f5) >>> 0;
  let t = a;
  t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}

/* The voices a hint allows ({female, age}; see the header): an adult's of either sex by default. */
export function voicePool(hint) {
  const h = hint && typeof hint === "object" ? hint : {};
  const ages = h.age === "child" ? ["child"] : ADULT_AGES.includes(h.age) ? [h.age] : ADULT_AGES;
  return VOICES.filter(([, , female, age]) => ages.includes(age)
    && (typeof h.female !== "boolean" || female === h.female));
}

/* The voice of a person (by subject id and its hint, if any): stable, a weighted pick. */
export function voiceFor(id, hint) {
  const pool = voicePool(hint);
  const total = pool.reduce((sum, [, w]) => sum + w, 0);
  let k = spread(`voice|${id}`) % total;
  for (const [name, w] of pool) {
    if (k < w) { return name; }
    k -= w;
  }
  return pool[0][0];
}

/* The greeting language for the page's language. */
export function greetLang(lang) {
  return String(lang || "").toLowerCase().startsWith("zh") ? "zh" : "en";
}

/* The line (1..LINES) of a person's n-th greeting (n from 0). */
export function lineFor(id, n) {
  return ((spread(`line|${id}`) + (n >>> 0)) % LINES) + 1;
}

/* The greeting's file name. */
export function greetFile(voice, lang, line) {
  return `greet-${voice}-${lang}-${line}.ogg`;
}

/* The species a look draws for a pet (a hint's species wins; the realistic look draws dogs only). */
export function petKind(id, look, hint) {
  if (hint && PET_KINDS.includes(hint.species)) { return hint.species; }
  if (look === "real") { return "dog"; }
  if (look === "isles") { return PET_KINDS[Math.floor(firstDraw(fnv1a(String(id ?? ""))) * 4)]; }
  return PET_KINDS[fnv1a(id) % 4];
}

/* A subject's hint from the state's map (null without one). */
export function hintOf(state, id) {
  const hints = state && state.voiceHints;
  return hints && typeof hints.get === "function" ? hints.get(id) || null : null;
}

/* The pet's call file for its n-th call (null for a species without one). */
export function petFile(kind, id, n) {
  const count = PET_CALLS[kind] || 0;
  if (!count) { return null; }
  return `pet-${kind}-${((spread(`pet|${id}`) + (n >>> 0)) % count) + 1}.ogg`;
}

/* Every file the voices and pets may play (the tests check that each ships and is credited). */
export function voiceFiles() {
  const out = [];
  for (const [voice] of VOICES) {
    for (const lang of LANGS) {
      for (let line = 1; line <= LINES; line += 1) { out.push(greetFile(voice, lang, line)); }
    }
  }
  for (const [kind, count] of Object.entries(PET_CALLS)) {
    for (let k = 1; k <= count; k += 1) { out.push(`pet-${kind}-${k}.ogg`); }
  }
  return out;
}

/* The once-per-interval rule: due(id, now) says whether that subject may greet at `now` (seconds)
   and, when it may, counts it (the next greeting says the next line). */
export function createGreeter(interval = GREET_INTERVAL_S) {
  const last = new Map();
  const count = new Map();
  return {
    due(id, now) {
      const at = last.get(id);
      if (at !== undefined && now - at < interval) { return false; }
      last.set(id, now);
      count.set(id, (count.get(id) || 0) + 1);
      if (last.size > 512) { // forget subjects not heard from for a while
        for (const [key, t] of last) { if (now - t >= interval) { last.delete(key); } }
      }
      return true;
    },
    /* how many greetings this subject has had (the first is 1) */
    count(id) { return count.get(id) || 0; },
  };
}

/* The three volumes from storage (each 0..1; missing, blocked or invalid: the default). */
export function loadLevels(storage) {
  const levels = {};
  for (const kind of KINDS) {
    let v = NaN;
    try { v = parseFloat(storage ? storage.getItem(LEVEL_KEYS[kind]) : ""); } catch (e) { v = NaN; }
    levels[kind] = v >= 0 && v <= 1 ? v : DEFAULT_LEVEL;
  }
  return levels;
}

/* Remember one volume (clamped to 0..1, two decimals); storage may be blocked. */
export function saveLevel(storage, kind, value) {
  if (!KINDS.includes(kind)) { return null; }
  const v = Math.round(Math.max(0, Math.min(1, Number(value) || 0)) * 100) / 100;
  try { if (storage) { storage.setItem(LEVEL_KEYS[kind], String(v)); } } catch (e) { /* blocked */ }
  return v;
}

/* A slider's 0..1 to a gain: the default level is unity, the top about +6 dB. */
export function levelGain(v) {
  const x = Math.max(0, Math.min(1, Number(v) || 0));
  return x <= 0 ? 0 : Math.pow(x / DEFAULT_LEVEL, 1.4);
}
