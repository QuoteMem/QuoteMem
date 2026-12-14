// Client-side secret redaction: best-effort and pattern based. The service
// refuses to make a memory of a secret as a second line of defence.

// Text beyond the per-message (or query) cap is cut before redaction, so a
// huge paste costs no regex time; this margin keeps a secret that straddles
// the cut detectable.
export const REDACT_MARGIN = 512;

function luhn(digits) {
  let sum = 0;
  for (let i = 0; i < digits.length; i += 1) {
    let d = digits.charCodeAt(digits.length - 1 - i) - 48;
    if (i % 2 === 1) {
      d *= 2;
      if (d > 9) d -= 9;
    }
    sum += d;
  }
  return sum % 10 === 0;
}

function prcIdValid(id) {
  const weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2];
  const checks = '10X98765432';
  let sum = 0;
  for (let i = 0; i < 17; i += 1) sum += (id.charCodeAt(i) - 48) * weights[i];
  return checks[sum % 11] === id[17].toUpperCase();
}

function entropy(text) {
  const counts = new Map();
  for (const ch of text) counts.set(ch, (counts.get(ch) ?? 0) + 1);
  let h = 0;
  for (const n of counts.values()) {
    const p = n / text.length;
    h -= p * Math.log2(p);
  }
  return h;
}

const SECRET_RULES = [
  ['private_key', /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z0-9 ]*PRIVATE KEY-----|$)/g],
  ['aws_key', /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g],
  ['github_token', /\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b/g],
  ['api_key', /\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}/g],
  ['stripe_key', /\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{10,}\b/g],
  ['huggingface_token', /\bhf_[A-Za-z0-9]{30,}\b/g],
  ['npm_token', /\bnpm_[A-Za-z0-9]{36,}\b/g],
  ['slack_token', /\bxox[abposr]-[A-Za-z0-9-]{10,}/g],
  ['google_key', /\bAIza[0-9A-Za-z_-]{35}\b/g],
  ['jwt', /\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}/g],
  ['bearer', /\b(?:Bearer|Token|Basic)\s+[A-Za-z0-9._~+/=-]{16,}/g],
];

const ASSIGNMENT = /((?:password|passwd|passphrase|pwd|secret|api[_ -]?key|access[_ -]?key|access[_ -]?token|auth[_ -]?token|token|private[_ -]?key|client[_ -]?secret|密码|口令|密钥|令牌)\s*(?:[:=：]|is\s+|是|为)\s*)(["']?)([^\s"'，。,;；]{4,})\2/giu;
const URL_CREDENTIALS = /\b([a-z][a-z0-9+.-]*:\/\/)([^\s/:@]+):([^\s/@]+)@/gi;
const CARD = /(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])/g;
// A US social security number in its usual 3-2-4 form; never area 000, 666
// or 9xx, group 00 or serial 0000.
const SSN = /(?<![\d-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\d-])/g;
const PRC_ID = /(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])/g;
const LONG_TOKEN = /[A-Za-z0-9+/_=-]{40,}/g;

const asciiLetter = (code) => (code >= 97 && code <= 122) || (code >= 65 && code <= 90);

/**
 * Whether a value said bare after a label (`text.slice(start, end)`, not quoted) is
 * hidden: unless it reads as the first word of ordinary text, a plain word (fewer than 8
 * characters, ASCII letters only, no capital after the first) that more words follow
 * (spaces or tabs, then an ASCII letter): "password: what do I use". A single token is
 * hidden whatever it is ("password: kitten"). The service applies the same test
 * (quotemem.ingestion.boundary.bare_value_counts).
 * @param {string} text - the text the value is in.
 * @param {number} start - the value's first UTF-16 index.
 * @param {number} end - the index after the value.
 * @returns {boolean} whether it counts as a secret.
 */
export function bareValueCounts(text, start, end) {
  if ([...text.slice(start, end)].length >= 8) return true;
  for (let index = start; index < end; index += 1) {
    const code = text.charCodeAt(index);
    if (!asciiLetter(code) || (code <= 90 && index > start)) return true;
  }
  let after = end;
  while (after < text.length && (text[after] === ' ' || text[after] === '\t')) after += 1;
  return !(after > end && after < text.length && asciiLetter(text.charCodeAt(after)));
}

/**
 * Replace secrets and credentials with `[REDACTED:<kind>]` markers.
 * @param {string} input - message or query text.
 * @returns {{text: string, secretOnly: boolean, kinds: string[]}} the redacted text;
 *   `secretOnly` means too little non-secret text is left to be worth storing.
 */
export function redactText(input) {
  let text = String(input ?? '');
  const kinds = new Set();
  const mark = (kind) => {
    kinds.add(kind);
    return `[REDACTED:${kind}]`;
  };
  for (const [kind, pattern] of SECRET_RULES) text = text.replace(pattern, () => mark(kind));
  text = text.replace(URL_CREDENTIALS, (_m, scheme) => `${scheme}${mark('url_credentials')}@`);
  text = text.replace(ASSIGNMENT, (match, prefix, quote, value, offset, string) => (value.startsWith('[REDACTED:') || (!quote && !bareValueCounts(string, offset + prefix.length, offset + match.length)) ? match : `${prefix}${quote}${mark('credential')}${quote}`));
  text = text.replace(SSN, () => mark('id_number'));
  text = text.replace(CARD, (match) => {
    const digits = match.replace(/\D/g, '');
    return digits.length >= 13 && digits.length <= 19 && luhn(digits) ? mark('card_number') : match;
  });
  text = text.replace(PRC_ID, (match) => (prcIdValid(match) ? mark('id_number') : match));
  text = text.replace(LONG_TOKEN, (match) => {
    if (/^[0-9a-fA-F]+$/.test(match)) return match; // hashes such as git SHAs
    const classes = [/[a-z]/, /[A-Z]/, /\d/].filter((re) => re.test(match)).length;
    return classes >= 3 && entropy(match) > 4.5 ? mark('token') : match;
  });
  const rest = text.replace(/\[REDACTED:[a-z_]+\]/g, '').replace(/\s+/g, '');
  const secretOnly = kinds.has('private_key') || (kinds.size > 0 && [...rest].length < 8);
  return { text, secretOnly, kinds: [...kinds] };
}

// The tokens of a text that may be a secret value, as the service finds them
// (quotemem.agent.secrets.candidate_tokens; a shared fixture checks both): a
// maximal run of characters other than whitespace, quotes and listed
// delimiters (brackets among them), or a whole word (WORD: brackets inside);
// within either each segment without Han, Kana or Hangul; and the part after
// its last `=` or `:` when 4 or more characters long.
const RUN = /[^\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"'\uff0c\u3002,;\uff1b\uff1a\u3001\uff08\uff09\u300c\u300d()[\]{}<>\x00\x85\x1c-\x1f]+/gu;
const WORD = /[^\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"'\uff0c\u3002,;\uff1b\x00\x85\x1c-\x1f]+/gu;
const HAN_FREE = /[^\u2e80-\u2fdf\u3005\u3007\u3021-\u3029\u3038-\u303b\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\u{20000}-\u{3134f}]+/gu;
const EDGES = new Set([...'"\'\u201c\u201d\u2018\u2019\u00ab\u00bb()[]{}<>\u300c\u300d\u300e\u300f\uff08\uff09\u3010\u3011`*_~']);
const TRAILING = new Set([...'.,;:!?\u3002\uff0c\uff1b\uff1a\uff01\uff1f\u3001\u2026']);

/**
 * The [start, end) spans of the candidate value tokens of `text`, sorted.
 * @param {string} text
 * @returns {Array<[number, number]>}
 */
export function candidateTokens(text) {
  const found = new Map();
  const add = (start, end) => found.set(`${start}:${end}`, [start, end]);
  const source = String(text ?? '');
  for (const run of [...source.matchAll(RUN), ...source.matchAll(WORD)]) {
    const piece = run[0];
    add(run.index, run.index + piece.length);
    for (const segment of piece.matchAll(HAN_FREE)) add(run.index + segment.index, run.index + segment.index + segment[0].length);
    const cut = Math.max(piece.lastIndexOf('='), piece.lastIndexOf(':'));
    if (cut >= 0 && [...piece.slice(cut + 1)].length >= 4) add(run.index + cut + 1, run.index + piece.length);
  }
  return [...found.values()].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
}

// Where matchTokens cuts a token: a URL's path, query and fragment marks, a
// backslash (an escape) and a Markdown link's `](`; it takes up to JOINED
// adjacent pieces together, in tokens up to CUT_UP_TO code points long.
const SPLIT = /\]\(|[&?\/=\\#]/g;
const JOINED = 4;
const CUT_UP_TO = 2048;
const MIN_VALUE_CHARS = 4;

/**
 * The [start, end) spans of the tokens of `text` a known value is looked for in
 * (quotemem.agent.secrets.match_tokens; the shared fixture checks both): each
 * candidate token, and within it the pieces between the SPLIT marks, alone or
 * with adjacent ones (`user/hunter22/x`, `?pass=hunter22&user=sam`), each at
 * least MIN_VALUE_CHARS code points long.
 * @param {string} text
 * @returns {Array<[number, number]>}
 */
export function matchTokens(text) {
  const source = String(text ?? '');
  const tokens = candidateTokens(source);
  const found = new Map(tokens.map(([start, end]) => [`${start}:${end}`, [start, end]]));
  for (const [start, end] of tokens) {
    const piece = source.slice(start, end);
    if ([...piece].length > CUT_UP_TO) continue;
    const marks = [...piece.matchAll(SPLIT)];
    if (!marks.length) continue;
    const lows = [0, ...marks.map((mark) => mark.index + mark[0].length)];
    const highs = [...marks.map((mark) => mark.index), piece.length];
    lows.forEach((low, first) => {
      for (const high of highs.slice(first, first + JOINED)) {
        const [a, b] = [start + low, start + high];
        if ([...source.slice(a, b)].length >= MIN_VALUE_CHARS) found.set(`${a}:${b}`, [a, b]);
      }
    });
  }
  return [...found.values()].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
}

/**
 * A value's comparable form: composed, outer quotes, brackets and Markdown
 * marks (` * _ ~) and trailing sentence punctuation removed ("hunter22.",
 * "hunter22," and "**hunter22**" are one value).
 * @param {string} text
 * @returns {string}
 */
export function normalizeValue(text) {
  let chars = [...String(text ?? '').normalize('NFC').trim()];
  let previous = -1;
  while (chars.length !== previous) {
    previous = chars.length;
    while (chars.length && EDGES.has(chars[0])) chars.shift();
    while (chars.length && (EDGES.has(chars[chars.length - 1]) || TRAILING.has(chars[chars.length - 1]))) chars.pop();
  }
  return chars.join('');
}
