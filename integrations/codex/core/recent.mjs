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
// - for FORGOTTEN_KEEP_MS after a forget they or the kept forgets of this
//   computer know of: one kept to apply again (forget.mjs noteForgotten),
//   one carried out through an MCP server that saves no chat
//   (noteForgetTime: its time only), one finished (its outcome), one still
//   running when its note was given, and one the service reported carrying
//   out while it stored a batch (its own check of the chat for requests). A
//   message said after a forget may state again what it took, in other
//   words than the request's, and the service may refuse to store it;
// - while a forget waits in the queue of one of these folders;
// - while one of them holds a message with a word of forgetting, deleting
//   or not keeping, or a request the plugins read as one (mayAskToForget):
//   the service may read it as a request that the plugin does not. Nor when
//   the message being asked has one.
// Nor is a message given from a chat in which a message of the user or a
// line of the assistant ("Paste your API key:") states or announces a
// password, a key, a token or a code (namesSecret) in the last
// RECENT_MAX_AGE_MS before the oldest message that may be given: the service
// refuses to store a batch that states one, even when its value comes in the
// next message.
// A message whose time is not known is not given, and a reading that takes
// longer than RECENT_READ_MS gives nothing.
import fs from 'node:fs';
import path from 'node:path';

import { ownerKey, sha16 } from './capture.mjs';
import { JOB_FILE } from './diskqueue.mjs';
import { FORGOTTEN_KEEP_MS, detectForgetRequests, forgottenFiles } from './forget.mjs';
import { sentences } from './gate.mjs';
import { pinnedUrl } from './listener.mjs';
import { readJson, writeFileAtomic } from './lock.mjs';
import { homeDir } from './proc.mjs';
import { keepsSecrets, redactFor } from './secrets.mjs';

/** How long ago a message may have been said to be given. */
export const RECENT_MAX_AGE_MS = 30 * 60_000;
/** The most messages given, newest first. */
export const RECENT_MAX = 4;
/** The most characters of one message given; a longer one is cut. */
export const RECENT_CHARS = 400;
/** The longest the reading may take; a longer one gives nothing. */
export const RECENT_READ_MS = 300;

// Words of forgetting, deleting or not keeping; mayAskToForget also counts every
// request detectForgetRequests reads.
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
 * Whether a message may ask to forget something: a word of forgetting, deleting or not keeping,
 * or a request the plugin's own reading finds (detectForgetRequests).
 */
export function mayAskToForget(text) {
  const t = String(text ?? '');
  return FORGET_WORDS.some((re) => re.test(t)) || (ERASE.test(t) && ERASE_FROM.test(t))
    || LONG_STOPS.test(t) || detectForgetRequests(t).length > 0;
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
const SHORT = String.raw`pins?(?:[ _-]?(?:code|number))?|cvv|otp`;
const PLAIN = String.raw`tokens?|secrets?|pass`;
const CODE = String.raw`pins?(?:[ _-]?(?:code|number))?|cvv|otp`
  + String.raw`|(?:verification|security|confirmation|one[ _-]?time)[ _-]?(?:codes?|passwords?)`;
const OPEN = String.raw`(?<![\p{L}\p{N}_])`;
const KEY_OPEN = String.raw`(?<![\p{L}\p{N}])`;
const CLOSE = String.raw`(?![\p{L}\p{N}_])`;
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
// The labels the service's own check reads in its other languages (compared
// lower case, NFKC). One in Latin letters states a value with a separator,
// or after up to 8 words and a copula of those languages (LATIN_COPULA: "Mi
// contraseña del banco es …"), a number of 4 to 10 digits, or, for a Turkish
// label (up to 2 words before) and for "password … hai", a value with a digit
// or a sign; it announces one at the end of a message. One in another script
// counts anywhere in a message.
const SECRET_LABELS = [
  'contraseña|contrasena|clave de acceso|clave secreta|código de verificación',
  'codigo de verificacion|código de confirmación|codigo de confirmacion|código otp|codigo otp',
  'senha|palavra-passe|palavra passe|código de verificação|codigo de verificacao',
  'código de confirmação|codigo de confirmacao',
  'mot de passe|mot-de-passe|mdp|code de vérification|code de verification',
  'code de confirmation|code otp|code à usage unique',
  "password|parola d'ordine|parola d’ordine|codice di verifica|codice di conferma|codice otp",
  'passwort|kennwort|bestätigungscode|bestaetigungscode|verifizierungscode|verifikationscode',
  'einmalcode',
  'пароль|код подтверждения|код проверки|проверочный код|одноразовый код',
  'كلمة المرور|كلمة مرور|كلمة السر|كلمه المرور|كلمه مرور|كلمه السر|الرقم السري|الرمز السري',
  'باسورد|الباسورد|رمز التحقق|رمز التأكيد|رمز التفعيل|كود التحقق|كود التفعيل',
  'पासवर्ड|पास्वर्ड|ओटीपी|सत्यापन कोड|वेरिफिकेशन कोड',
  'รหัสผ่าน|พาสเวิร์ด|รหัสยืนยัน|รหัส otp|รหัสotp|โอทีพี',
  '비밀번호|비밀 번호|비번|패스워드|암호|인증번호|인증 번호|인증코드|인증 코드|확인코드|확인 코드',
  'パスワード|ﾊﾟｽﾜｰﾄﾞ|暗証番号|パスコード|認証コード|確認コード|認証番号|確認番号',
  'ワンタイムパスワード|ワンタイムコード',
  '密码|密碼|口令|验证码|驗證碼|校验码|校驗碼|动态码|動態碼|密钥|密鑰|令牌',
  'şifre|şifrem|şifren|şifresi|şifremiz|şifreniz|parola|parolam|parolan|parolası|parolamız',
  'parolanız|sifre|sifrem|sifresi|sifreniz|doğrulama kodu|dogrulama kodu|doğrulama kodunuz',
  'onay kodu|onay kodunuz',
  'mật khẩu|mat khau|mã xác minh|mã xác thực|mã xác nhận|mã otp|ma xac minh|ma xac thuc',
  'ma xac nhan|ma otp',
  'kata sandi|katasandi|kode verifikasi|kode otp|kode konfirmasi',
].join('|').split('|').map((label) => label.normalize('NFKC').toLowerCase());
const IN_LATIN = /^[\p{Script=Latin}\s'’-]+$/u;
const alternation = (labels) => [...labels].sort((a, b) => b.length - a.length)
  .map((label) => label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
const LATIN = alternation(SECRET_LABELS.filter((label) => IN_LATIN.test(label)));
const ANYWHERE = SECRET_LABELS.filter((label) => !IN_LATIN.test(label));
const TURKISH = alternation(SECRET_LABELS.filter((label) => /^(?:şifre|parola|sifre)/u
  .test(label)));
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
// Keys and tokens of a known form, a little wider than the service's own
// check: the plugin's redaction removes most of them first.
const SECRET_FORMS = [
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/i,
  /\b(?:sk|rk)[-_][A-Za-z0-9_-]{12,}/,
  /\b(?:AKIA|ASIA)[A-Z0-9]{12,}/,
  /\bgh[pousr]_[A-Za-z0-9]{20,}/,
  /\bgithub_pat_[A-Za-z0-9_]{20,}/,
  /\bxox[abposr]-[A-Za-z0-9-]{8,}/,
  /\bbearer\s+\S{6,}/i,
  /\beyJ[\w-]{6,}\.[\w-]{6,}\.[\w-]{6,}/,
];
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
 * combining or halfwidth voiced marks counts as one that does.
 */
export function namesSecret(text) {
  const t = String(text ?? '');
  if (SECRET_FORMS.some((re) => re.test(t)) || LONG_MARKS.test(t)) return true;
  const folded = t.normalize('NFKC').toLowerCase().replace(LONG_SPACE, '$1');
  return NAMED_EN.some((re) => re.test(folded)) || NAMED_LATIN.some((re) => re.test(folded))
    || ANYWHERE.some((label) => folded.includes(label));
}

const FOLDER_PARTS = ['queue', 'sessions', 'owners'];
const holdsState = (dir) => FOLDER_PARTS.some((part) => fs.existsSync(path.join(dir, part)));
const namesIn = (dir) => {
  try {
    return fs.readdirSync(dir);
  } catch {
    return [];
  }
};

/**
 * List a state folder outside ~/.quotemem in ~/.quotemem/folders (one file
 * per folder, 0600), so the other plugins of this computer read its forgets
 * (stateFolders). Never throws.
 * @param {object} env - whose home holds the list.
 * @param {string} dir - the state folder.
 */
export function listStateFolder(env, dir) {
  try {
    const resolved = path.resolve(dir);
    const root = path.join(homeDir(env ?? {}), '.quotemem');
    if (path.dirname(resolved) === root) return;
    const file = path.join(root, 'folders', `${sha16(resolved)}.json`);
    if (fs.existsSync(file)) return;
    writeFileAtomic(file, JSON.stringify({ version: 1, dir: resolved }));
  } catch {
    // the other plugins do not read this folder's forgets
  }
}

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

// The plugin's state folders of this computer that hold a queue, chats or
// owners: this one, QUOTEMEM_STATE_DIR's, each one in ~/.quotemem (one per
// host), the Codex plugin's (<CODEX_HOME or ~/.codex>/quotemem), the Claude
// Code plugin's (state in each plugin data folder of ~/.claude and of
// CLAUDE_CONFIG_DIR) and each one listed in ~/.quotemem/folders.
function stateFolders(own, env) {
  const dirs = new Set([own]);
  const add = (dir) => {
    if (holdsState(dir)) dirs.add(path.resolve(dir));
  };
  const named = String(env?.QUOTEMEM_STATE_DIR ?? '').trim();
  if (named) dirs.add(path.resolve(named));
  const home = homeDir(env ?? {});
  const root = path.join(home, '.quotemem');
  for (const name of namesIn(root)) add(path.join(root, name));
  const codex = String(env?.CODEX_HOME ?? '').trim();
  add(path.join(codex ? path.resolve(codex) : path.join(home, '.codex'), 'quotemem'));
  const claude = String(env?.CLAUDE_CONFIG_DIR ?? '').trim();
  const bases = new Set([path.join(home, '.claude'), ...(claude ? [path.resolve(claude)] : [])]);
  for (const base of bases) {
    const data = path.join(base, 'plugins', 'data');
    for (const name of namesIn(data)) add(path.join(data, name, 'state'));
  }
  const listed = path.join(root, 'folders');
  for (const name of namesIn(listed).filter((n) => /^[0-9a-f]{16}\.json$/.test(n))) {
    const dir = readJson(path.join(listed, name))?.dir;
    if (typeof dir === 'string' && path.isAbsolute(dir)) add(dir);
  }
  return [...dirs];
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

// The user messages of `owners` (ownersOf) one state folder holds, added to
// `out` as {text, time, upper, chat, mine, fresh}: `time` as said (NaN when
// not known), `upper` a time it was surely said by (when its batch was cut or
// its chat's file written), `mine` whether it is `owner`'s, `fresh` whether
// its batch was cut, or its chat's file written, since `since`; a chat that
// named a secret lately as {secret, chat}. False when a forget of `owners` waits in
// its queue, or the reading passed `deadline`. `asking`: the chat whose open
// turn is the message being asked.
function readFolder(dir, owner, owners, asking, since, deadline, out) {
  let names = [];
  try { names = fs.readdirSync(path.join(dir, 'queue')).sort(); } catch { names = []; }
  for (const name of names) {
    const match = JOB_FILE.exec(name);
    if (!match || !owners.has(match[4])) continue;
    if (Date.now() > deadline) return false;
    const job = readJson(path.join(dir, 'queue', name));
    if (!job || typeof job !== 'object') continue;
    if (job.kind === 'forget') {
      // One with no outcome yet waits, or runs.
      const results = path.join(dir, 'owners', match[4], 'results');
      const done = typeof job.request_id === 'string'
        && fs.existsSync(path.join(results, `${sha16(job.request_id)}.json`));
      if (!done) return false;
      continue;
    }
    const stamp = Number(match[1]);
    const upper = Math.min(stamp, Number(job.created) || stamp);
    const batch = {
      upper, chat: job.body?.session_id, mine: match[4] === owner, fresh: stamp >= since,
    };
    for (const m of Array.isArray(job.body?.messages) ? job.body.messages : []) {
      noteMessage(m, batch, out);
    }
  }
  let files = [];
  try { files = fs.readdirSync(path.join(dir, 'sessions')); } catch { files = []; }
  for (const name of files.filter((n) => /^[0-9a-f]{16}\.json$/.test(n))) {
    if (Date.now() > deadline) return false;
    const file = path.join(dir, 'sessions', name);
    let upper = 0;
    try { upper = fs.statSync(file).mtimeMs; } catch { continue; }
    const data = readJson(file);
    if (!data || typeof data !== 'object' || !owners.has(data.user)) continue;
    const chat = data.sessionId;
    if (typeof chat !== 'string') continue;
    const fresh = upper >= since;
    const kept = { upper, chat, mine: data.user === owner, fresh };
    // A credential named up to RECENT_MAX_AGE_MS before the oldest message
    // that may be given: its value may be the next message.
    const named = Number(data.secretAt) >= since - RECENT_MAX_AGE_MS;
    if (fresh && named) out.push({ secret: true, chat });
    for (const m of Array.isArray(data.capture?.pending) ? data.capture.pending : []) {
      noteMessage(m, kept, out);
    }
    const running = Array.isArray(data.running) ? data.running : [];
    for (const turn of [...running, chat === asking ? null : data.open]) {
      for (const user of Array.isArray(turn?.users) ? turn.users : []) {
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

// The latest time of a forget of `owners` kept to apply again (forget.mjs
// noteForgotten), or noted with no words (noteForgetTime): in the folders of
// forgottenFiles and in each state folder's own.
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
    const owner = ownerKey(settings.url, settings.userId);
    const owners = ownersOf(settings);
    const clock = now ?? Date.now();
    const since = clock - RECENT_MAX_AGE_MS;
    const own = path.resolve(settings.stateDir);
    const folders = stateFolders(own, env);
    const messages = [];
    for (const dir of folders) {
      const found = [];
      if (!readFolder(dir, owner, owners, session, since, deadline, found)) return [];
      for (const m of found) messages.push({ ...m, own: dir === own });
    }
    // Read after the queues: a forget that ended meanwhile left its outcome.
    const user = { url: settings.url, userId: settings.userId };
    let forgot = keptForgets(env, user, folders, owners);
    for (const dir of folders) forgot = Math.max(forgot, forgetsIn(dir, owners));
    if (forgot > clock - FORGOTTEN_KEEP_MS) return [];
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
