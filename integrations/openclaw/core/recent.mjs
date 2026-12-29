// The user's own recent messages that the memory service cannot search yet.
//
// A turn reaches the service in a batch (every `captureEvery` user turns, at
// a session's end, after idle time, or when a new chat starts), and a search
// finds it once the service has stored it: some seconds after it saved the
// batch, longer while it completes an earlier batch of the same user. So a
// prompt's recall also gives these messages (recentWords), read from this
// state folder's own files: the batches its queue holds for the same user at
// the same service (the owner), saved by the service or not sent yet, and the
// turns its chats hold to send (session files). Each is what the user's own
// message states (its sentences that do not ask) as it was kept here, with
// the redaction of what is sent (redact.mjs). The assistant's words, another
// owner's messages, another state folder's and the message being asked are
// never given.
//
// None is given unless the service, in its answer to the search the recall
// makes, says that the user has no forget on record, of any age and from any
// route (the x-quotemem-forgets header is `none`): a message said after a
// forget may state again what the forget took, in other words than the
// request's, and the service refuses to store it. An answer that does not
// say so (an older service), and a search with no answer, give none.
//
// They are also held back after the forgets that the plugins of this
// computer made or were told of, also before the service has them on record.
// The plugin's state folders of this computer (stateFolders) are read for the
// forgets of the user at the service, also where the service's address on
// this computer is written another way (ownersOf: localhost for 127.0.0.1):
// this one, QUOTEMEM_STATE_DIR's, each one in ~/.quotemem, the Codex and
// Claude Code plugins' own, and each one a hook listed in ~/.quotemem/folders
// (listStateFolder). None is given
// - for FORGOTTEN_KEEP_MS after a forget known on this computer, including
//   a timestamp saved by noteForgetTime, one finished (its outcome), one still
//   running when its note was given, and one the service reported carrying
//   out while it stored a batch (its own check of the chat for requests). A
//   message said after a forget may state again what it took, in other
//   words than the request's, and the service may refuse to store it;
// - while a forget waits in the queue of one of these folders;
// - while one of them holds a message with a word of forgetting, deleting
//   or not keeping (mayAskToForget):
//   the service may read it as a request. Nor when
//   the message being asked has one.
// Nor is a message given from a chat in which a message of the user or a
// line of the assistant ("Paste your API key:") states or announces a
// password, a key, a token or a code (namesSecret) in the last
// RECENT_MAX_AGE_MS before the oldest message that may be given: the service
// refuses to store a batch that states one, even when its value comes in the
// next message.
// A message whose time is not known is not given, and a reading that takes
// longer than RECENT_READ_MS gives nothing.
//
// Whether something said in another chat still waits to be stored is asked on
// its own (waitsElsewhere): it reads none of the words, so it is answered also
// where no message may be given.
import fs from 'node:fs';
import path from 'node:path';

import { ownerKey, sha16 } from './capture.mjs';
import { JOB_FILE } from './diskqueue.mjs';
import { FORGOTTEN_KEEP_MS, forgottenFiles } from './forget.mjs';
import { namesIn, stateFolders } from './folders.mjs';
import { sentences } from './gate.mjs';
import { pinnedUrl } from './listener.mjs';
import { readJson, writeFileAtomic } from './lock.mjs';
import { KEY_STARTS, LABELS, folded, statesSecret } from './redact.mjs';
import { keepsSecrets, redactFor } from './secrets.mjs';

/** How long ago a message may have been said to be given. */
export const RECENT_MAX_AGE_MS = 30 * 60_000;
/** The most messages given, newest first. */
export const RECENT_MAX = 4;
/** The most characters of one message given; a longer one is cut. */
export const RECENT_CHARS = 400;
/** The longest the reading may take; a longer one gives nothing. */
export const RECENT_READ_MS = 300;

// Words of forgetting, deleting or not keeping.
const NOT = String.raw`(?:(?:do|did|does|wo|ca|should|would|could|must|need|is|are|was|were)`
  + String.raw`n['’]?t|do not|did not|does not|cannot|can not|never|no longer|not|stop|quit`
  + String.raw`|cease|without)`;
const KEEP = String.raw`(?:remember|keep|kept|stor(?:e|ing)|sav(?:e|ing)|record|retain|memori[sz]`
  + String.raw`|note|log)`;
const FORGET_WORDS = [
  /forg[eo]t/i,
  new RegExp(String.raw`\b${NOT}\b[^.!?\n]{0,40}?\b${KEEP}`, 'i'),
  /忘|删|刪|清除|清空|抹去|抹掉|移除/u,
  /把[^。！？!?\n]{0,40}去掉/u,
  /(?:不要|别|別|不用|不再|不许|不准|勿|无需|不必)再?(?:帮我)?(?:记|記|保存|存|留|录|錄)/u,
];
const ERASE = /\b(?:delet|eras|remov|wip|purg|scrub|clear|drop|discard|unlearn)/i;
// A run of more than 64 stops ("!!!..."): splitting such a message into sentences takes a time
// that grows with the run's square, so it counts as one that may ask to forget.
const LONG_STOPS = /[.!?]{65}/;
const ERASE_FROM = new RegExp(String.raw`\b(?:memor(?:y|ies)|records?|notes|histor(?:y|ies)`
  + String.raw`|told you|i (?:said|mentioned|shared|wrote))\b`, 'i');

/**
 * Whether a message may ask to forget something: a word of forgetting, deleting or not keeping.
 */
export function mayAskToForget(text) {
  const t = String(text ?? '');
  return FORGET_WORDS.some((re) => re.test(t)) || (ERASE.test(t) && ERASE_FROM.test(t))
    || LONG_STOPS.test(t);
}

// What states or announces a password, a key, a token or a code. In English a
// message states one with a label, a separator and a value, as the service's
// own check reads it, and in a few more forms. A label in full (LONG), or pwd
// and pw, takes a colon, an equals sign, an arrow, "is" or "it's" as its
// separator, or a value with a digit right after it ("password hunter2"); a
// label in full after an underscore (OPENAI_API_KEY=…), a short one (SHORT)
// or a plain word (PLAIN) only a colon, an equals sign or an arrow. A code's label (CODE) also
// takes a number of 3 to 10 digits, right after it, after a separator (also
// 是, 为, は, 는, 은), or after a few words and "is" ("The OTP they texted me
// is 448812"). A message announces one when it ends with a label in full, or
// with a label and its separator: its value may come in the next message.
const LONG = String.raw`pass(?:word|wd|code|phrase)s?`
  + String.raw`|(?:api|access|secret|private)[ _-]?keys?(?:[ _-]?secrets?)?|client[ _-]?secrets?`
  + String.raw`|(?:access|auth|session|refresh|api|bearer)[ _-]?tokens?`
  + String.raw`|(?:verification|security|confirmation|one[ _-]?time)[ _-]?(?:codes?|passwords?)`;
const SHORT = String.raw`(?:pins?|cv[vc]2?)(?:[ _-]?(?:code|number))?|otp`;
const PLAIN = String.raw`tokens?|secrets?|pass`;
const CODE = String.raw`${SHORT}`
  + String.raw`|(?:verification|security|confirmation|one[ _-]?time)[ _-]?(?:codes?|passwords?)|(?:door|gate|entry|alarm|garage|lock|access)[ _-]?codes?`;
// Where a label (in Latin letters) starts and ends: beside a Latin letter or a digit it is
// part of a longer word. A letter of another script is not: "我的PIN是4821" has no space.
const OPEN = String.raw`(?<![\p{Script=Latin}\p{N}_])`;
const KEY_OPEN = String.raw`(?<![\p{Script=Latin}\p{N}])`;
const CLOSE = String.raw`(?![\p{Script=Latin}\p{N}_])`;
const QUOTE = String.raw`["'“”‘’]?`;
const SETS = String.raw`(?:[:=：＝]|=>|->)`;
const IS = String.raw`(?<!\p{L})is(?!\p{L})`;
const ITS = String.raw`,?\s*it(?:['’]s|\s+is)(?!\p{L})`;
const VALUE = String.raw`[^\s"'“”‘’]`;
const DIGITS = String.raw`(?=[^\s"'“”‘’]*\d)[^\s"'“”‘’]{4,}`;
const SAYS = String.raw`(?:${SETS}|${IS})`;
const FULL = String.raw`(?:${LONG}|pwd|pw)`;
const NAMED_EN = [
  new RegExp(String.raw`${OPEN}${FULL}${CLOSE}${QUOTE}\s*(?:${SAYS}|${ITS})\s*${QUOTE}${VALUE}`,
    'u'),
  new RegExp(String.raw`${KEY_OPEN}(?:${LONG})${CLOSE}${QUOTE}\s*${SETS}\s*${QUOTE}${VALUE}`, 'u'),
  new RegExp(String.raw`${OPEN}${FULL}${CLOSE}\s+${QUOTE}${DIGITS}`, 'u'),
  new RegExp(String.raw`${OPEN}(?:${SHORT}|${PLAIN})${CLOSE}${QUOTE}\s*${SETS}\s*${QUOTE}${VALUE}`,
    'u'),
  new RegExp(String.raw`${OPEN}(?:${CODE})${CLOSE}${QUOTE}\s*(?:${SAYS}|${ITS}|#|no\.?|是|为|為|は`
    + String.raw`|는|은)?\s*${QUOTE}\d{3,10}(?!\d)`, 'u'),
  new RegExp(String.raw`${OPEN}(?:${CODE})${CLOSE}(?:\s+[^\s.!?;:,]+){1,4}?\s*(?:${SAYS}|${ITS})\s*`
    + String.raw`${QUOTE}\d{3,10}(?!\d)`, 'u'),
  new RegExp(String.raw`${OPEN}(?:${LONG})${CLOSE}${QUOTE}\s*(?:${SAYS}\s*${QUOTE}\s*)?$`, 'u'),
  new RegExp(String.raw`${OPEN}(?:pwd|pw)${CLOSE}${QUOTE}\s*${SAYS}\s*${QUOTE}\s*$`, 'u'),
  new RegExp(String.raw`${OPEN}(?:${SHORT}|${PLAIN})${CLOSE}${QUOTE}\s*${SETS}\s*${QUOTE}\s*$`,
    'u'),
];
// The labels of the rule's table (redact.mjs), but the English ones in Latin letters, which the
// forms above read. One in Latin letters states a value with a separator, or after up to 8 words
// and a copula of those languages (LATIN_COPULA: "Mi contraseña del banco es …"), a number of 4
// to 10 digits, or, for a Turkish label (up to 2 words before) and for "password … hai", a value
// with a digit or a sign; it announces one at the end of a message. One in another script counts
// anywhere in a message, and so does the code of a door in Chinese.
const small = (words) => words.map((word) => folded(word.normalize('NFKC')));
const labelsOf = (languages) => small(
  languages.flatMap((language) => Object.values(LABELS[language]).flat()));
const IN_LATIN = /^[\p{Script=Latin}\s'’-]+$/u;
const alternation = (labels) => [...new Set(labels)].sort((a, b) => b.length - a.length)
  .map((label) => label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
const LANGUAGES = Object.keys(LABELS);
const LATIN = alternation(labelsOf(LANGUAGES.filter((language) => language !== 'en'))
  .filter((label) => IN_LATIN.test(label)));
const ANYWHERE = [...new Set(labelsOf(LANGUAGES).filter((label) => !IN_LATIN.test(label))),
  '门禁码', '門禁碼'];
const TURKISH = alternation(small(LABELS.tr.password));
const LATIN_COPULA = String.raw`(?<!\p{L})(?:es|é|est|c['’]est|è|e['’]|ist|lautet|heißt|heisst`
  + String.raw`|là|la|adalah|ialah|yaitu|yakni)(?!\p{L})`;
const GAP = String.raw`(?:[\s,]+[^\s,:=：＝.!?;]+){0,8}?[\s,]*`;
const MARKED = String.raw`(?=[^\s"'“”‘’]*[\d\p{P}\p{S}])[^\s"'“”‘’]{4,}`;
const COPULA = String.raw`(?:${SETS}|${LATIN_COPULA})`;
const NAMED_LATIN = [
  new RegExp(String.raw`(?:${LATIN})${CLOSE}${QUOTE}${GAP}${COPULA}\s*${QUOTE}${VALUE}`, 'u'),
  new RegExp(String.raw`(?:${LATIN})${CLOSE}${QUOTE}\s*${COPULA}?\s*${QUOTE}\d{4,10}(?!\d)`, 'u'),
  new RegExp(String.raw`(?:${LATIN})${CLOSE}${QUOTE}\s*$`, 'u'),
  new RegExp(String.raw`(?:${LATIN})${CLOSE}${QUOTE}${GAP}${COPULA}\s*${QUOTE}\s*$`, 'u'),
  new RegExp(String.raw`${OPEN}(?:${TURKISH})${CLOSE}(?:\s+[^\s.!?;:,]+){0,2}?\s+${QUOTE}${MARKED}`,
    'u'),
  new RegExp(String.raw`${OPEN}password${CLOSE}\s+${QUOTE}${MARKED}${QUOTE}\s+`
    + String.raw`(?:hai|hain|tha|thi|है|हैं|था|थी)(?![\p{L}\p{M}\p{N}_])`, 'u'),
];
// A key of a known beginning, 15 characters with it or more, also one too short for the rule: it
// may be cut, or typed in parts.
const CUT_KEY = new RegExp(String.raw`(?<![A-Za-z0-9])(?=(?:${alternation(KEY_STARTS)})`
  + String.raw`[A-Za-z_-]{0,40}\d)[A-Za-z0-9_-]{15,}`, 'u');
// A run of more than two white-space characters, read as its first two: no
// label, separator or value above tells a longer run from those two, and a
// long run is then read in one pass.
const LONG_SPACE = /(\s\s)\s+/gu;
// A run of more than 64 combining marks, or of halfwidth voiced marks that NFKC
// turns into combining marks. NFKC orders the marks of a run in a time that
// grows with the run's square, so a text holding one is read as naming a
// secret, which only keeps its chat's messages out of recall.
const LONG_MARKS = /[\p{M}\uff9e\uff9f]{65}/u;

/**
 * Whether a message states or announces a password, a key, a token or a code
 * (a label with a separator and a value, or a label that ends the message),
 * or holds a key or token of a known form; a text with a run of more than 64
 * combining or halfwidth voiced marks counts as one that does. A text is read
 * once per process: the answers of the last SECRET_MEMO texts are kept (by a
 * hash, never the text), as a prompt, its reply and the recent messages ask
 * about the same words.
 */
export function namesSecret(text) {
  const t = String(text ?? '');
  const key = sha16(['names-secret', t]);
  const known = secretMemo.get(key);
  if (known !== undefined) return known;
  const answer = readsSecret(t);
  secretMemo.set(key, answer);
  if (secretMemo.size > SECRET_MEMO) secretMemo.delete(secretMemo.keys().next().value);
  secretReads += 1;
  return answer;
}

/** How many texts namesSecret has read in this process (each text once). */
export function secretReadCount() {
  return secretReads;
}

const SECRET_MEMO = 64;
const secretMemo = new Map();
let secretReads = 0;

function readsSecret(t) {
  if (LONG_MARKS.test(t) || CUT_KEY.test(t) || statesSecret(t)) return true;
  const said = folded(t.normalize('NFKC')).replace(LONG_SPACE, '$1');
  return NAMED_EN.some((re) => re.test(said)) || NAMED_LATIN.some((re) => re.test(said))
    || ANYWHERE.some((label) => said.includes(label));
}

export { listStateFolder } from './folders.mjs';

// The file of a forget's time next to an owner's kept forgets: `<owner>.json`
// there keeps their words (forget.mjs forgottenFiles), `<owner>.time.json`
// only when the last forget of the user was.
const timeFile = (file) => file.replace(/\.json$/, '.time.json');

/**
 * Note when a forget of the user was made, with no words, next to the kept
 * forgets (forget.mjs forgottenFiles: 0600 in a 0700 folder): the recall of
 * the plugins of this computer then gives no recent message for
 * FORGOTTEN_KEEP_MS (recentWords). For an MCP server that saves no chat,
 * which keeps no forget's words to apply again. Never throws.
 * @param {object} env - whose home holds the kept forgets.
 * @param {object} owner - {url, userId}: the service and the user.
 */
export function noteForgetTime(env, owner, at = Date.now()) {
  for (const file of forgottenFiles(env, owner)) {
    try {
      const known = Number(readJson(timeFile(file))?.at);
      if (!(known >= at)) writeFileAtomic(timeFile(file), JSON.stringify({ version: 1, at }));
    } catch {
      // the other forgets still hold the recent messages back
    }
  }
}

// The turns of a batch's request id (capture.mjs buildJobs): `:t<first>-<last>:`,
// or `:x…` for turns read from a transcript, then `:p<part>` for a part of a
// batch split in several.
const TURNS = /:[tx](\d+)-\d+(?::p(\d+))?:[0-9a-f]{16}$/;

/**
 * Whether the service may make a memory of a batch that holds more than its
 * user messages state: one of them comes after an assistant line of the
 * batch, which it may take up ("How about Biscuit?" "Love it."), or the
 * batch does not begin its chat, and the service reads the chat's previous
 * batch with it.
 * @param {object} job - a batch of the queue.
 */
export function leansOnReplies(job) {
  let replied = false;
  for (const m of Array.isArray(job?.body?.messages) ? job.body.messages : []) {
    if (m?.role === 'user' && replied) return true;
    if (m?.role === 'assistant') replied = true;
  }
  const turns = TURNS.exec(String(job?.request_id ?? ''));
  return !turns || Number(turns[1]) > 1 || Number(turns[2] ?? 1) > 1;
}

/**
 * The owners (capture.mjs ownerKey) of the user at the service: its address
 * as written, and, for a service on this computer, the other ways the same
 * address is written (listener.mjs pinnedUrl: localhost and 0.0.0.0 are
 * 127.0.0.1, [::] is ::1), which another agent of this computer may use.
 */
function ownersOf(settings) {
  if (settings.store) return new Set([ownerKey(settings.url, settings.userId, settings.store)]);
  const urls = new Set([settings.url]);
  try {
    const pinned = new URL(pinnedUrl(settings.url));
    const hosts = {
      '127.0.0.1': ['127.0.0.1', 'localhost', '0.0.0.0'], '[::1]': ['[::1]', '[::]'],
    };
    for (const host of hosts[pinned.hostname] ?? []) {
      const url = new URL(pinned.href);
      url.hostname = host;
      urls.add(url.href.replace(/\/+$/, ''));
    }
  } catch {
    // the address as written
  }
  return new Set([...urls].map((url) => ownerKey(url, settings.userId)));
}

// One message of a batch or of a chat's turns to send, with what its batch
// or chat gives (`kept`): the user's added to `out`; a line of the assistant
// that names a secret, in a batch cut or a chat written lately, as {secret, chat}.
function noteMessage(m, kept, out) {
  if (typeof m?.content !== 'string') return;
  if (m.role === 'user') out.push({ text: m.content, time: Number(m.timestamp), ...kept });
  else if (m.role === 'assistant' && kept.fresh && namesSecret(m.content)) {
    out.push({ secret: true, chat: kept.chat });
  }
}

// The jobs of `owners` one state folder's queue holds, as {job, owner, at}: `at` when it was
// queued.
function* jobsIn(dir, owners) {
  for (const name of namesIn(path.join(dir, 'queue')).sort()) {
    const match = JOB_FILE.exec(name);
    if (!match || !owners.has(match[4])) continue;
    const job = readJson(path.join(dir, 'queue', name));
    yield {
      job: job && typeof job === 'object' ? job : {},
      owner: match[4], at: job?.queuedAt ?? job?.created,
    };
  }
}

// The chats one state folder holds, as {data, written}: a session's state and when it was written.
function* chatsIn(dir) {
  for (const name of namesIn(path.join(dir, 'sessions'))) {
    if (!/^[0-9a-f]{16}\.json$/.test(name)) continue;
    const file = path.join(dir, 'sessions', name);
    let written = 0;
    try { written = fs.statSync(file).mtimeMs; } catch { continue; }
    const data = readJson(file);
    yield { data: data && typeof data === 'object' ? data : {}, written };
  }
}

// The messages a chat's turns to send hold, and its turns still open or running.
const pendingOf = (data) => (Array.isArray(data.capture?.pending) ? data.capture.pending : []);
const turnsOf = (data) => [...(Array.isArray(data.running) ? data.running : []), data.open];
const usersOf = (turn) => (Array.isArray(turn?.users) ? turn.users : []);

// The user messages of `owners` (ownersOf) one state folder holds, added to
// `out` as {text, time, upper, chat, mine, fresh}: `time` as said (NaN when
// not known), `upper` a time it was surely said by (when its batch was cut or
// its chat's file written), `mine` whether it is `owner`'s, `fresh` whether
// its batch was cut, or its chat's file written, since `since`; a chat that
// named a secret lately as {secret, chat}. False when a forget of `owners` waits in
// its queue, or the reading passed `deadline`. `asking`: the chat whose open
// turn is the message being asked.
function readFolder(dir, owner, owners, asking, since, deadline, out) {
  for (const { job, owner: by, at } of jobsIn(dir, owners)) {
    if (Date.now() > deadline) return false;
    if (job.kind === 'forget') {
      // One with no outcome yet waits, or runs.
      const results = path.join(dir, 'owners', by, 'results');
      const done = typeof job.request_id === 'string'
        && fs.existsSync(path.join(results, `${sha16(job.request_id)}.json`));
      if (!done) return false;
      continue;
    }
    const upper = Math.min(at, Number(job.created) || at);
    const batch = { upper, chat: job.body?.session_id, mine: by === owner, fresh: at >= since };
    for (const m of Array.isArray(job.body?.messages) ? job.body.messages : []) {
      noteMessage(m, batch, out);
    }
  }
  for (const { data, written: upper } of chatsIn(dir)) {
    if (Date.now() > deadline) return false;
    const chat = data.sessionId;
    if (!owners.has(data.user) || typeof chat !== 'string') continue;
    const fresh = upper >= since;
    const kept = { upper, chat, mine: data.user === owner, fresh };
    // A credential named up to RECENT_MAX_AGE_MS before the oldest message
    // that may be given: its value may be the next message.
    const named = Number(data.secretAt) >= since - RECENT_MAX_AGE_MS;
    if (fresh && named) out.push({ secret: true, chat });
    for (const m of pendingOf(data)) noteMessage(m, kept, out);
    for (const turn of turnsOf(chat === asking ? { ...data, open: null } : data)) {
      for (const user of usersOf(turn)) {
        if (typeof user?.text !== 'string') continue;
        out.push({ text: user.text, time: Number(user.time), ...kept });
      }
    }
  }
  return true;
}

// The latest time of a forget of `owners` that one state folder knows of:
// its outcomes, the forgets still running when their note was given, and
// the service's own forgets of requests in the batches it stored.
function forgetsIn(dir, owners) {
  let latest = -Infinity;
  const note = (value) => {
    const time = Number(value);
    if (Number.isFinite(time) && time > latest) latest = time;
  };
  for (const owner of owners) {
    const ownerDir = path.join(dir, 'owners', owner);
    note(readJson(path.join(ownerDir, 'state.json'))?.chatForgetAt);
    const chat = readJson(path.join(ownerDir, 'chat-forgets.json'));
    const running = readJson(path.join(ownerDir, 'forgets.json'))?.items;
    for (const list of [chat?.items, chat?.told, running]) {
      for (const item of Array.isArray(list) ? list : []) note(item?.at);
    }
    for (const result of namesIn(path.join(ownerDir, 'results'))) {
      try {
        note(fs.statSync(path.join(ownerDir, 'results', result)).mtimeMs);
      } catch {
        // gone
      }
    }
  }
  return latest;
}

// Latest forget time for these owners across shared and host state folders.
function keptForgets(env, user, folders, owners) {
  const dirs = new Set(forgottenFiles(env, user).map((file) => path.dirname(file)));
  for (const dir of folders) dirs.add(path.join(dir, 'forgotten'));
  let latest = -Infinity;
  for (const dir of dirs) {
    for (const owner of owners) {
      const file = path.join(dir, `${owner}.json`);
      latest = Math.max(latest, Number(readJson(timeFile(file))?.at) || -Infinity);
      try { latest = Math.max(latest, fs.statSync(file).mtimeMs); } catch { continue; }
      const items = readJson(file)?.items;
      for (const item of Array.isArray(items) ? items : []) {
        latest = Math.max(latest, Number(item?.at) || -Infinity);
      }
    }
  }
  return latest;
}

// A sentence that ends with a question mark.
const QUESTION = /[?？][\s"'”’)\]）】」』]*$/u;

// What a message states: its sentences that do not end with a question mark.
function stated(text) {
  return sentences(text).filter((piece) => !QUESTION.test(piece)).join('').trim();
}

// A message cut to RECENT_CHARS, at a space when one is near.
function clip(text) {
  if (text.length <= RECENT_CHARS) return text;
  const head = text.slice(0, RECENT_CHARS);
  const space = head.lastIndexOf(' ');
  return `${space > RECENT_CHARS - 40 ? head.slice(0, space) : head}…`;
}

// What a message gives: what it states, redacted as what is sent (redact.mjs),
// cut to RECENT_CHARS; '' for a message that is a secret or states nothing.
function givenText(message, settings) {
  const redacted = redactFor(settings, message.text);
  return redacted.secretOnly ? '' : clip(stated(redacted.text));
}

/**
 * The user's own recent messages the service cannot search yet, newest
 * first: at most RECENT_MAX, each cut to RECENT_CHARS (the top of this file
 * says which are left out). Never throws: any failure gives none.
 * @param {object} options
 * @param {object} options.settings - the hook's settings (stateDir, url, userId, captureEvery).
 * @param {object} [options.env] - where the kept forgets and the other state folders are found.
 * @param {string|null} [options.session] - the asking chat's session id: its open turn is the
 *   message being asked, which is not given.
 * @param {string} [options.asked] - the message being asked.
 * @param {string|null} [options.forgets] - the x-quotemem-forgets header of the service's
 *   answer to a search of the user: none is given unless it is 'none' (the user has no
 *   forget on record).
 * @returns {{text: string, at: number, key: string}[]} `at`: when it was said; `key`: names it
 *   for the recall memory (recall.mjs rememberIds).
 */
export function recentWords({ forgets = null, ...options } = {}) {
  return forgets === 'none' ? readMessages(options) : [];
}

/**
 * Read the user's own recent messages now, before the recall's search (a
 * batch stored after this reading is found by the search), to give them once
 * the service has answered it: the function returned gives them, as
 * recentWords does, when it is passed the answer's x-quotemem-forgets header
 * and that is 'none'; else none. Never throws.
 * @param {object} options - recentWords' options, without `forgets`.
 * @returns {(forgets: string|null|undefined) => {text: string, at: number, key: string}[]}
 */
export function readRecent(options = {}) {
  const found = readMessages(options);
  return (forgets) => (forgets === 'none' ? found : []);
}

// What recentWords gives when the service says the user has no forget on record.
function readMessages({ settings, env = process.env, session = null, asked = '', now } = {}) {
  try {
    if (!(settings.captureEvery > 0) || mayAskToForget(asked)) return [];
    const deadline = Date.now() + RECENT_READ_MS;
    const late = () => Date.now() > deadline;
    const owner = ownerKey(settings.url, settings.userId, settings.store);
    const owners = ownersOf(settings);
    const clock = now ?? Date.now();
    const since = clock - RECENT_MAX_AGE_MS;
    const own = path.resolve(settings.stateDir);
    const folders = stateFolders(own, env);
    const user = settings;
    const forgotSince = () => {
      let latest = keptForgets(env, user, folders, owners);
      for (const dir of folders) latest = Math.max(latest, forgetsIn(dir, owners));
      return latest;
    };
    // A forget these folders know of holds every message back: none is read.
    if (forgotSince() > clock - FORGOTTEN_KEEP_MS) return [];
    const messages = [];
    for (const dir of folders) {
      const found = [];
      if (!readFolder(dir, owner, owners, session, since, deadline, found)) return [];
      for (const m of found) messages.push({ ...m, own: dir === own });
    }
    // Read again after the queues: a forget that ended meanwhile left its outcome.
    if (forgotSince() > clock - FORGOTTEN_KEEP_MS) return [];
    const blocked = new Set();
    const kept = keepsSecrets(settings);
    for (const m of messages) {
      if (late()) return [];
      if (m.secret) {
        // A service that keeps secrets gives them back anyway: nothing to hold.
        if (!kept) blocked.add(m.chat);
        continue;
      }
      if (mayAskToForget(m.text)) return [];
      if (!kept && m.fresh && namesSecret(m.text)) blocked.add(m.chat);
    }
    const ready = messages
      .filter((m) => m.own && m.mine && m.fresh && !m.secret && Number.isFinite(m.time)
        && !blocked.has(m.chat))
      .map((m) => ({ ...m, at: Math.min(m.time, m.upper) }))
      .filter((m) => m.at >= since)
      .sort((a, b) => b.at - a.at);
    const out = [];
    const seen = new Set();
    for (const m of ready) {
      if (late()) return [];
      const text = givenText(m, settings);
      const same = text.replace(/\s+/g, ' ');
      if (!same || seen.has(same)) continue;
      seen.add(same);
      out.push({ text, at: m.at, key: `said:${sha16([same.slice(0, 200), m.at])}` });
      if (out.length >= RECENT_MAX) break;
    }
    if (late()) return [];
    return out;
  } catch {
    return [];
  }
}

/**
 * Whether something the user said in another chat is not stored yet: a batch with a message of
 * theirs in the queue of a state folder of this computer (stateFolders), saved by the service or
 * not sent yet, or a turn that such a folder's chat holds to send. No with capture off, where
 * nothing is sent. Read before a search: what is stored after this reading may be missed by it.
 * Never throws.
 * @param {object} options
 * @param {object} options.settings - the hook's settings (stateDir, url, userId, captureEvery).
 * @param {object} [options.env] - where the other state folders are found.
 * @param {string|null} [options.session] - the asking chat's session id: its own words are in
 *   front of the model.
 */
export function waitsElsewhere({ settings, env = process.env, session = null }) {
  if (!(settings.captureEvery > 0)) return false;
  try {
    const owners = ownersOf(settings);
    const said = (m) => m?.role === 'user';
    for (const dir of stateFolders(path.resolve(settings.stateDir), env)) {
      // The chats before the queue: a batch is in the queue before its chat lets go of it.
      for (const { data } of chatsIn(dir)) {
        if (!owners.has(data.user) || data.sessionId === session) continue;
        if (pendingOf(data).some(said)) return true;
        if (turnsOf(data).some((turn) => usersOf(turn).length > 0)) return true;
      }
      for (const { job } of jobsIn(dir, owners)) {
        const messages = job.body?.messages;
        if (job.body?.session_id === session || !Array.isArray(messages)) continue;
        if (messages.some(said)) return true;
      }
    }
  } catch {
    // a folder that cannot be read says nothing
  }
  return false;
}
