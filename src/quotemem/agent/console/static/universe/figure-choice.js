import "./prefs.js";
/* QuoteMem memory universe: the figures the viewer chose for the subjects on the page.

   Cached in this browser, per user and subject id, one for each look: { user: { subject: { look: n } } },
   the last chosen look last. Only ids and the choice are kept: nothing the user said, nor why a figure
   was drawn before (figures.js decides that). No DOM here; storage may be blocked or full, and then a
   local choice lasts as long as the page. The control is on the subject's card (card.js).

   chosen(user, subject, look) → the figure's number, or null · choose(user, subject, look, n or null):
   null resets this look for You, all looks for others · onChoice(fn) → a function that ends it;
   fn({ user, subject, look, n }) after each choice · lastChosen(user, subject) → [look, n] or null ·
   dropChoices(user, listed): lets go of the choices for subjects that are no longer listed. */

import { figureSyncKey, figureVersion, readFigures, writeFigure } from "./data.js";

export const KEY = "quotemem.universe.figures.v1";
// Animal picks encode only the coat, never what the memories say the species is.
export const PET_FIRST = 64;
export const PET_COUNTS = Object.freeze({ isles: 5, pixel: 3, real: 2 });
const LOOKS = Object.keys(PET_COUNTS);
// You belongs to the viewer even when the graph lists no people.
const subjects = (listed) => new Set(["user", ...listed]);
const valid = (look, n) => Number.isInteger(n) && n >= 0 && n < PET_FIRST + PET_COUNTS[look];

const inner = (v) => (v && typeof v === "object" && !Array.isArray(v) ? Object.entries(v) : []);

/* Map(user → Map(subject → Map(look → n))): an id is never used as a property name. */
function read(value) {
  let kept = null;
  try { kept = JSON.parse(value === undefined ? QMPrefs.getItem(KEY) : value); } catch (e) { return null; }
  return new Map(inner(kept).map(([user, ids]) => [user, new Map(inner(ids).map(([id, looks]) => [id,
    new Map(inner(looks).filter(([look, n]) => LOOKS.includes(look) && valid(look, n)))]))]));
}
let page = null; // the choices while storage does not take them: they end with the page
const all = () => page || read() || new Map();

function write(next) {
  const plain = (v) => (v instanceof Map ? Object.fromEntries(Array.from(v, ([k, x]) => [k, plain(x)])) : v);
  const value = next.size ? JSON.stringify(plain(next)) : null;
  page = QMPrefs.setItem(KEY, value) ? null : next;
}

const looksOf = (user, subject) => (all().get(user) || new Map()).get(subject) || new Map();

export function chosen(user, subject, look) {
  const n = looksOf(user, subject).get(look);
  return n === undefined ? null : n;
}

export function lastChosen(user, subject) {
  return [...looksOf(user, subject)].pop() || null;
}

const listeners = new Set();
const sessions = new Map();
export function onChoice(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function choose(user, subject, look, n) {
  if (!LOOKS.includes(look) || (n !== null && !valid(look, n))) { return; }
  const session = sessions.get(user);
  if (session && !session.people.has(subject)) { return; }
  const next = all();
  const mine = next.get(user) || new Map();
  const looks = mine.get(subject) || new Map();
  const clearAll = n === null && subject !== "user";
  if (session) {
    const state = syncState(user);
    if (clearAll) {
      // Automatic clears every saved look. The first response tells us about any other
      // looks saved elsewhere, even if the initial read has not arrived yet.
      for (const key of looks.size ? looks.keys() : [look]) { enqueue(state, subject, key, null); }
    } else { enqueue(state, subject, look, n); }
    saveState(user, state);
  }
  looks.delete(look); // so that the last chosen is the last
  if (n !== null) { looks.set(look, n); }
  if (clearAll || !looks.size) { mine.delete(subject); } else { mine.set(subject, looks); }
  if (mine.size) { next.set(user, mine); } else { next.delete(user); }
  write(next);
  listeners.forEach((fn) => fn({ user, subject, look, n }));
  session?.send();
}

export function dropChoices(user, listed) {
  const next = all();
  const mine = next.get(user);
  const here = subjects(listed);
  const session = sessions.get(user);
  if (session) { session.people = new Set([...session.people].filter((id) => here.has(id))); }
  const state = syncState(user);
  const pending = state.pending.filter((row) => here.has(row.subject));
  if (pending.length !== state.pending.length) { saveState(user, { ...state, pending }); }
  const gone = mine ? [...mine.keys()].filter((id) => !here.has(id)) : [];
  if (!gone.length) { return; }
  gone.forEach((id) => mine.delete(id));
  if (!mine.size) { next.delete(user); }
  write(next);
}

/* The cache above can always be replaced by the store. Only unsent changes travel the
   other way after the first successful read. Keep their order across reloads and tabs. */
const unsaved = new Map();
function syncState(user) {
  if (unsaved.has(user)) { return unsaved.get(user); }
  try {
    const state = JSON.parse(QMPrefs.getItem(figureSyncKey(user)));
    if (Number.isSafeInteger(state?.version) && Array.isArray(state.pending)) {
      state.pending = state.pending.filter((r) => typeof r?.subject === "string"
        && LOOKS.includes(r.look) && (r.n === null || valid(r.look, r.n)));
      return state;
    }
  } catch (err) { /* A missing or unreadable queue is empty. */ }
  return { taken: false, pending: [], version: 0 };
}

function saveState(user, state) {
  state.version += 1;
  if (QMPrefs.setItem(figureSyncKey(user), JSON.stringify(state))) { unsaved.delete(user); }
  else { unsaved.set(user, state); }
}

function enqueue(state, subject, look, n) {
  state.pending = state.pending.filter((r) => r.subject !== subject || r.look !== look);
  state.pending.push({ subject, look, n, version: state.version + 1 });
}

function ordered(record) {
  const looks = new Map();
  const last = record?.last;
  for (const look of LOOKS) {
    if (look !== last && valid(look, record?.[look])) { looks.set(look, record[look]); }
  }
  if (LOOKS.includes(last) && valid(last, record[last])) { looks.set(last, record[last]); }
  return looks;
}

function changed(user, before, after) {
  for (const subject of new Set([...before.keys(), ...after.keys()])) {
    const a = [...(before.get(subject) || [])];
    const b = [...(after.get(subject) || [])];
    if (JSON.stringify(a) === JSON.stringify(b)) { continue; }
    const [look, n] = b.at(-1) || [null, null];
    listeners.forEach((fn) => fn({ user, subject, look, n }));
  }
}

function replace(user, entries) {
  const next = all();
  const before = next.get(user) || new Map();
  const after = new Map(before);
  for (const [id, looks] of entries) {
    if (looks.size) { after.set(id, looks); } else { after.delete(id); }
  }
  if (after.size) { next.set(user, after); } else { next.delete(user); }
  write(next);
  changed(user, before, after);
}

function receive(user, people, figures) {
  const state = syncState(user);
  const mine = all().get(user) || new Map();
  const dirty = new Set(state.pending.map((r) => r.subject));
  const entries = new Map();
  for (const id of people) {
    if (dirty.has(id)) { continue; }
    if (!state.taken && mine.has(id) && !Object.hasOwn(figures, id)) {
      for (const [look, n] of mine.get(id)) { enqueue(state, id, look, n); }
    } else if (mine.has(id) || Object.hasOwn(figures, id)) {
      entries.set(id, ordered(figures[id]));
    }
  }
  if (!state.taken) { state.taken = true; saveState(user, state); }
  if (entries.size) { replace(user, entries); }
}

async function flush(user, session) {
  const failed = new Set();
  for (;;) {
    const row = syncState(user).pending.find((r) => session.people.has(r.subject) && !failed.has(r.subject));
    if (!row) { return; }
    const { subject, look, n } = row;
    let answer;
    try {
      answer = await writeFigure(user, subject, look, n);
    } catch (err) {
      // A service that only saves other people's choices returns 404 for You.
      // Keep that write queued for the next sync, including a return to Automatic.
      if (err.status !== 404 || subject === "user") { failed.add(subject); continue; }
      session.people.delete(subject);
      const state = syncState(user);
      state.pending = state.pending.filter((r) => r.subject !== subject);
      saveState(user, state);
      replace(user, [[subject, new Map()]]);
      continue;
    }
    const state = syncState(user);
    const at = state.pending.findIndex((r) => r.subject === subject && r.look === look && r.version === row.version);
    if (at < 0) { continue; } // superseded or forgotten while the request was in flight
    state.pending.splice(at, 1);
    const looks = ordered(answer);
    if (subject !== "user" && n === null && !state.pending.some((r) => r.subject === subject && r.n !== null)) {
      for (const key of looks.keys()) {
        if (key !== look && !state.pending.some((r) => r.subject === subject && r.look === key)) {
          enqueue(state, subject, key, null);
        }
      }
    }
    saveState(user, state);
    if (!state.pending.some((r) => r.subject === subject)) { replace(user, [[subject, looks]]); }
  }
}

/* A page paints from the cache immediately. Serialize writes across tabs where Web Locks
   are available. A storage event redraws the affected subjects only and never sends a POST. */
export function syncChoices(user, listed, initial) {
  let tail = Promise.resolve();
  let available = false;
  let reading = null;
  const session = { people: subjects(listed), send };
  sessions.set(user, session);
  function send() {
    // A service without the route answers 404 too. Only a working listing lets us
    // interpret a write's 404 as a forgotten subject.
    if (!available) { return reading || refresh(); }
    const run = () => flush(user, session);
    tail = tail.then(() => globalThis.navigator?.locks
      ? navigator.locks.request(figureSyncKey(user), run) : run()).catch(() => { /* retry later */ });
    return tail;
  }
  async function load(request) {
    let result = await request;
    if (!result) { available = false; return; }
    if (figureVersion(user) !== result.stamp) {
      result = await readFigures(user); // another page or a choice overtook this read
      if (!result) { available = false; return; }
    }
    available = true;
    if (figureVersion(user) === result.stamp) { receive(user, session.people, result.figures); }
    await send();
  }
  function refresh(request) {
    reading = load(request || readFigures(user)).finally(() => { reading = null; });
    return reading;
  }
  window.addEventListener("storage", (ev) => {
    if (ev.key !== KEY) { return; }
    changed(user, read(ev.oldValue)?.get(user) || new Map(), all().get(user) || new Map());
  });
  refresh(initial);
  return () => reading || refresh();
}

/* The page's regular forget check heard back. A failed write gets another chance
   without adding a timer or polling the figures route when nothing changed. */
export function retryChoices(user) {
  const session = sessions.get(user);
  if (session && syncState(user).pending.length) { return session.send(); }
}
