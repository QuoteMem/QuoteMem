// The one rule of what counts as privacy data, as the plugins read it: secrets (passwords,
// keys, tokens, ID and card numbers) and contacts (email addresses, phone numbers).
//
// What a value looks like is the service's table, privacy-forms.json, which
// `python -m quotemem.core.privacy_rule` writes. That module says what each part of the table
// means and how a text is read. This one reads a text the same way, step by step, so a text
// hidden here is the text the service alone would have written. A test there runs the same
// texts through both.
import fs from 'node:fs';

// Without the table nothing would count as privacy data. So a plugin that cannot read it does
// not load, and nothing is saved or sent.
const TABLE = JSON.parse(fs.readFileSync(new URL('./privacy-forms.json', import.meta.url), 'utf8'));

if (!Array.isArray(TABLE.forms) || !TABLE.forms.length) {
  throw new Error('The privacy rule has no forms');
}

/** What is written in place of a value of each group: secret, email, phone. */
export const MARKS = TABLE.marks;
/** The labels that tell a value, as words, by language and kind. */
export const LABELS = TABLE.labels;

// How many characters past the end of a text that is cut are read for a value
// that stands across it (headOf).
export const REDACT_MARGIN = 512;

// The patterns -------------------------------------------------------------------------------
const compiled = (pattern, flags = '', classes = TABLE.classes) => new RegExp(
  pattern.replace(/\{\{([a-z]+)\}\}/g, (_, name) => classes[name]), `u${flags}`);

/**
 * A text as labels are looked for in it: in small letters, each case of i, s and k one letter.
 * @param {string} text
 * @returns {string}
 */
export const folded = (text) => text.toLowerCase()
  .replaceAll('i\u0307', 'i').replaceAll('\u0131', 'i').replaceAll('\u017f', 's');

// Each label as the words it is made of, the longest first, with its accents composed and apart.
const inWords = (labels) => [...new Set(labels.flatMap(
  (label) => ['NFC', 'NFD'].map((form) => folded(label.normalize(form)))))]
  .map((label) => label.split(' ').sort((a, b) => b.length - a.length));
// Whether a text in small letters holds all words of one of the labels.
function inText(labels, small) {
  for (const words of labels) {
    if (!small.includes(words[0])) continue;
    if (words.length === 1 || words.every((word) => small.includes(word))) return true;
  }
  return false;
}

// A form with the words of its labels and its patterns, each compiled when a text first needs
// it: `search` finds a value, `behind` one right behind another of the same form.
function reading(form, classes) {
  let search;
  let behind;
  return {
    form,
    labels: form.labels.join(),
    words: inWords(form.labels),
    search: () => (search ??= compiled(form.before + form.pattern, 'dg', classes)),
    behind: () => (behind ??= form.before ? compiled(form.pattern, 'dy', classes) : null),
  };
}
const readings = (step, classes) => TABLE.forms.filter((form) => form.step === step)
  .map((form) => reading(form, classes));

const STATED = readings('stated');
const VALUES = [...STATED, ...readings('loose')];
const UNLABELLED = STATED.filter(({ form }) => !form.labels.length);
const NUMBERS = readings('number');
const TOKENS = readings('token');

// What asks at every character whether it is a digit. The digits beyond the first 65,536
// characters each cost a comparison there, so they are left out for a text without such a
// character. `enough` matches a text of as many digits as the shortest number has.
function digits(digit) {
  const classes = { ...TABLE.classes, digit };
  const contacts = readings('contact', classes);
  const [emails, phones] = ['email', 'phone'].map(
    (group) => contacts.filter(({ form }) => form.group === group));
  return { enough: compiled('^(?:[^{{digit}}]*[{{digit}}]){8}', '', classes), emails, phones };
}
const ALL_DIGITS = digits(TABLE.classes.digit);
const FIRST_DIGITS = digits(TABLE.classes.digit.replace(/[\ud800-\udfff][^]*/, ''));
const digitsOf = (text) => (/[\ud800-\udfff]/.test(text) ? ALL_DIGITS : FIRST_DIGITS);

const SPACES = compiled('[{{space}}]+', 'g');
const SPACE = compiled('^[{{space}}]$');
// What already stands in a value's place; its first group is the mark of a contact.
const MARKER = compiled(TABLE.marker, 'g');
// What a text read holds in place of each character of a value found before, or of a mark.
const { secret: SECRET, email: CONTACT } = TABLE.blanks;
const STOOD = compiled(`[${SECRET}${CONTACT}]+|${TABLE.begun}`, 'g');

// Without all words of one label no form of a label is tried. Of the English ones only those of
// the loose forms (`credential`) count within a word: "mapping" holds no PIN.
const { en: { credential: LOOSE, ...ENGLISH }, ...OTHERS } = LABELS;
const LABEL_WORDS = inWords(
  [...LOOSE, ...Object.values(OTHERS).flatMap((kinds) => Object.values(kinds).flat())]);
const ASCII_LABELS = LABEL_WORDS.filter(([longest]) => /^[\x00-\x7f]+$/.test(longest));
const BEGINNINGS = inWords(Object.values(ENGLISH).flat());
const BEGINNING = compiled(TABLE.beginning);
function holdsLabel(text) {
  const small = folded(text);
  const labels = /^[\x00-\x7f]*$/.test(small) ? ASCII_LABELS : LABEL_WORDS;
  return inText(labels, small) || (inText(BEGINNINGS, small) && BEGINNING.test(text));
}

// What a match must pass besides ------------------------------------------------------------
const MIN_VALUE_CHARS = 4;
const EDGES = new Set(TABLE.copies.edges);
const TRAILING = new Set(TABLE.copies.trailing);
const DISTINCT = compiled(TABLE.copies.distinct);
// A character that a value's comparable form keeps wherever it stands.
const OWN = compiled(
  `[^{{space}}${[...EDGES, ...TRAILING].join('').replace(/[\]\[\\^-]/g, '\\$&')}]`);
// More characters than this are enough for a value however many of them compose to one. A long
// run of combining marks is so never composed, which takes a time by the square of its length.
const LONG_ENOUGH = 64;

/**
 * A value's comparable form: composed, outer quotes, brackets and Markdown
 * marks (` * _ ~) and trailing sentence punctuation removed ("hunter22.",
 * "hunter22," and "**hunter22**" are one value).
 * @param {string} text
 * @returns {string}
 */
export const normalizeValue = (text) => bared(String(text ?? '').normalize('NFC'));

function bared(value) {
  const chars = [...value];
  let start = 0;
  let end = chars.length;
  while (start < end && SPACE.test(chars[start])) start += 1;
  while (start < end && SPACE.test(chars[end - 1])) end -= 1;
  let before = -1;
  while (end - start !== before) {
    before = end - start;
    while (start < end && EDGES.has(chars[start])) start += 1;
    while (start < end && (EDGES.has(chars[end - 1]) || TRAILING.has(chars[end - 1]))) end -= 1;
  }
  return chars.slice(start, end).join('');
}

const VARIABLE = compiled(`^(?:${TABLE.valueChecks.variable})$`);
const BARE_VARIABLE = compiled('^' + TABLE.valueChecks.bareVariable);
const variable = (value, bare) => (bare ? BARE_VARIABLE : VARIABLE).test(value);
const EXPRESSION = compiled(TABLE.valueChecks.expression, 'y');
const PROSE = compiled(TABLE.valueChecks.prose, 'y');
const ANNOTATION = compiled(TABLE.valueChecks.type, 'y');
const TYPED_LABEL = compiled(TABLE.valueChecks.typedLabel);
const SHELL_OR_CALL = compiled(TABLE.valueChecks.shellOrCall, 'y');
const BINDING = compiled(TABLE.valueChecks.binding);
const ASSIGN = compiled(TABLE.valueChecks.assign);
const EARLIER_FIELD = compiled(TABLE.valueChecks.field);
const AFTER_OWNER = compiled(TABLE.valueChecks.owner);
const AMOUNT = compiled(`^(?:${TABLE.valueChecks.amount})$`);

function luhn(number) {
  let sum = 0;
  for (let i = 0; i < number.length; i += 1) {
    const digit = Number(number[number.length - 1 - i]) * (1 + (i % 2));
    sum += digit > 9 ? digit - 9 : digit;
  }
  return sum % 10 === 0;
}

function prcId(number) {
  const weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2];
  const sum = weights.reduce((total, weight, i) => total + Number(number[i]) * weight, 0);
  return '10X98765432'[sum % 11] === number[17].toUpperCase();
}

const JOINED_WORDS = compiled(TABLE.joinedWords);

// Whether a run of characters reads as a random one: letters of both cases and digits, with an
// entropy of more than 4.5 bits a character.
function random(value) {
  if (/^[0-9a-fA-F]+$/.test(value)
    || ![/[a-z]/, /[A-Z]/, /[0-9]/].every((kind) => kind.test(value))) return false;
  if (JOINED_WORDS.test(value)) return false;
  const counts = new Map();
  for (const sign of value) counts.set(sign, (counts.get(sign) ?? 0) + 1);
  let entropy = 0;
  for (const count of counts.values()) {
    entropy -= (count / value.length) * Math.log2(count / value.length);
  }
  return entropy > 4.5;
}

const CHECKS = {
  // A value after a label is not the name of a variable (`${API_KEY}`), nor, without quotation
  // marks (`bare`), the first word of ordinary text: "password: what do I use".
  value: (value, text, end, bare, label) => {
    const start = end - value.length;
    const before = text.slice(label, start);
    if (variable(value, bare) || EARLIER_FIELD.test(before)) return false;
    if (!bare) return true;
    if (AMOUNT.test(value) && AFTER_OWNER.test(before)) return false;
    if (matchAt(PROSE, text, start)) return false;
    if (matchAt(ANNOTATION, text, start)
        && TYPED_LABEL.test(text.slice(Math.max(0, label - 1), start))) return false;
    if (matchAt(EXPRESSION, text, start)) {
      return !BINDING.test(text.slice(Math.max(0, start - 32), start));
    }
    return !(matchAt(SHELL_OR_CALL, text, start)
      && ASSIGN.test(text.slice(Math.max(0, start - 32), start)));
  },
  prc_id: prcId,
  random,
  digits8: (value) => ALL_DIGITS.enough.test(value),
};

// Where the card number ends that begins at `start`, or `start` when none does. What stands
// behind it, its expiry or its check number, reads as more groups of it. So the last group is
// left out until the check digit is right.
const LEAST_CARD = 13;
function cardEnd(text, start, end) {
  for (let last = end; ;) {
    const digits = text.slice(start, last).replace(/[ -]/g, '');
    if (digits.length < LEAST_CARD) return start;
    if (luhn(digits)) return last;
    last = Math.max(text.lastIndexOf(' ', last - 1), start);
  }
}

// Where the value ends that a pattern matched from `start` to `end`; `start` when it is none.
// One without quotation marks (`bare`) does not hold the full stop of its sentence.
function valueEnd(check, value, text, start, end, bare, label) {
  if (check === 'luhn') return cardEnd(text, start, end);
  if (check && !CHECKS[check](value, text, end, bare, label)) return start;
  return check === 'value' && bare && end > start + 1 && '.。'.includes(text[end - 1])
    ? end - 1 : end;
}

// Reading a text ----------------------------------------------------------------------------
const matchAt = (pattern, text, at) => {
  pattern.lastIndex = at;
  return pattern.exec(text);
};

const whole = (pattern, flags = '') => compiled(`^(?:${pattern})$`, flags);
const CELL = whole(TABLE.columns.cell, 'd');
const LAST_CELL = whole(TABLE.columns.lastCell, 'd');
const DIVIDER = whole(TABLE.columns.divider);
const FIELD_VALUE = whole(TABLE.columns.value);
const CSV_CELL = compiled(TABLE.columns.csv, 'y');
const CSV_VALUE = whole(TABLE.columns.quoted);
const ROW_VALUE = whole(`[ \\t]*${TABLE.columns.value}[ \\t\\r]*`);

function cellsOf(line, separator) {
  if (separator !== ',' || !line.includes('"')) return line.split(separator);
  const cells = [];
  let at = 0;
  while (at <= line.length) {
    const match = matchAt(CSV_CELL, line, at);
    if (!match) return line.split(separator);
    cells.push(match[0]);
    at += match[0].length + 1;
  }
  return cells;
}

// A header applies to rows of the same width. Without a ruler a value needs a shape.
function columns(read, text, found) {
  if (!text.includes('\n')) return;
  for (const separator of TABLE.columns.separators) {
    if (!text.includes(separator)) continue;
    let offset = 0;
    let width = 0;
    const positions = new Set();
    let ruled = false;
    for (const line of text.split('\n')) {
      let cursor = offset;
      offset += line.length + 1;
      const cells = cellsOf(line, separator);
      if (cells.length !== width || cells.length < 2) positions.clear();
      if (cells.length < 2) continue;
      if (!positions.size) {
        if (line.includes(SECRET) || cells.some((s) => ROW_VALUE.test(s))) continue;
        cells.forEach((raw, index) => {
          if (matchAt(read.search(), raw, 0)) positions.add(index);
        });
        width = cells.length;
        ruled = false;
        continue;
      }
      if (separator === '|' && line.includes('-')
          && cells.every((s) => !/[^ \t\r]/.test(s) || DIVIDER.test(s))) {
        ruled = true;
        continue;
      }
      for (const [index, raw] of cells.entries()) {
        const at = cursor;
        cursor += raw.length + 1;
        if (!positions.has(index)) continue;
        const last = !ruled && index === width - 1;
        const match = (last ? LAST_CELL : CELL).exec(raw);
        if (!match) continue;
        const group = match.findIndex((v, i) => i > 0 && v !== undefined);
        const value = match[group];
        const bare = group === 3;
        const shape = separator === ',' && group === 1 ? CSV_VALUE : FIELD_VALUE;
        if (!ruled && !(last && bare) && !shape.test(value)) continue;
        if (variable(value, bare) || (bare && matchAt(EXPRESSION, value, 0))) continue;
        const start = at + match.indices[group][0];
        found.push({ form: read.form, start, end: start + value.length });
      }
    }
  }
}

// What the forms find in a text, form by form, as {form, start, end}. The value of a match is
// its first group that matched, else the whole match; the second group is one without
// quotation marks.
function hits(reads, text) {
  let [enough, small] = [];
  const active = (reads === VALUES || reads === STATED) && !holdsLabel(text)
    ? UNLABELLED : reads;
  const told = new Map();
  const holds = ({ form: { needs }, labels, words }) => {
    if (needs === 'label') {
      if (!told.has(labels)) told.set(labels, inText(words, small ??= folded(text)));
      return told.get(labels);
    }
    if (needs === 'digits') return (enough ??= digitsOf(text).enough.test(text));
    return needs === null || needs.some((part) => text.includes(part));
  };
  const found = [];
  const labels = [];
  const ends = new Set();
  const value = (form, match) => {
    const group = Math.max(0, match.findIndex((part, index) => index > 0 && part !== undefined));
    const [start, stop] = match.indices[group];
    const end = valueEnd(form.check, match[group], text, start, stop, group === 2, match.index);
    return { form, start, end };
  };
  for (const read of active) {
    if (!holds(read)) continue;
    const { form, search, behind } = read;
    if (form.check === 'column') {
      columns(read, text, found);
      continue;
    }
    if (form.labels.length && behind()) labels.push(read);
    const next = (at) => ((form.labels.length ? null : behind()) && (matchAt(behind(), text, at)
      ?? (text[at] === ' ' ? matchAt(behind(), text, at + 1) : null)))
      ?? matchAt(search(), text, at);
    for (let match = matchAt(search(), text, 0); match;) {
      const hit = value(form, match);
      if (hit.end > hit.start) {
        found.push(hit);
        if (form.labels.length && hit.end === match.indices[0][1]) ends.add(hit.end);
      }
      match = next(Math.max(hit.end, match.indices[0][1]));
    }
  }
  const pending = [...ends];
  while (pending.length) {
    const at = pending.pop();
    if (at === text.length || /\s/u.test(text[at])) continue;
    for (const { form, behind } of labels) {
      const match = matchAt(behind(), text, at);
      if (!match) continue;
      const hit = value(form, match);
      if (hit.end > hit.start && !ends.has(hit.end)) {
        found.push(hit);
        ends.add(hit.end);
        if (hit.end === match.indices[0][1]) pending.push(hit.end);
      }
    }
  }
  return found;
}

// A text as the forms read it: blank where a mark stands. A blank of its own is an ordinary
// character.
const readFrom = (text) => text.replace(/[\0\x01]/g, '\ufffd')
  .replace(MARKER, (mark, contact) => (contact ? CONTACT : SECRET).repeat(mark.length));

// The index of the first of ascending numbers that is greater than `limit`.
function firstOver(numbers, limit) {
  let low = 0;
  let high = numbers.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (numbers[middle] > limit) high = middle;
    else low = middle + 1;
  }
  return low;
}

// What gives the pieces of a value of a text (readFrom) outside the marks in it. A value that
// begins with a mark, or with fewer than MIN_VALUE_CHARS characters before one, was taken out
// before: nothing of it is left. What reads as a mark only begun right after a character of the
// value is the value's own ("Tiger77[s]").
function piecesOf(text) {
  const stood = [...text.matchAll(STOOD)].map((mark) => [mark.index, mark.index + mark[0].length]);
  if (stood.length === 0) return (start, end) => [[start, end]];
  const lows = stood.map(([low]) => low);
  const highs = stood.map(([, high]) => high);
  const enough = ([start, end]) => {
    let value = text.slice(start, end);
    if (value.length > LONG_ENOUGH) value = bared(value);
    return value.length > LONG_ENOUGH || [...normalizeValue(value)].length >= MIN_VALUE_CHARS;
  };
  return (start, end) => {
    let inside = stood.slice(firstOver(highs, start), firstOver(lows, end - 1));
    if (inside.length > 0) {
      const own = text.slice(start, end).search(OWN);
      inside = inside.filter(([low]) => text[low] === SECRET || text[low] === CONTACT
        || own < 0 || start + own >= low || SPACE.test(text[low - 1]));
    }
    if (inside.length === 0) return [[start, end]];
    if (!enough([start, inside[0][0]])) return [];
    return [...inside.map(([low], index) => [index ? inside[index - 1][1] : start, low]),
      [inside.at(-1)[1], end]].filter(enough);
  };
}

// Values in order, secrets that overlap or touch made one, which the first kind names.
function merged(found) {
  const out = [];
  for (const one of [...found].sort((a, b) => a.start - b.start || b.end - a.end)) {
    const last = out.at(-1);
    if (last && one.group === 'secret' && last.group === 'secret' && one.start <= last.end) {
      last.end = Math.max(last.end, one.end);
    } else out.push({ ...one });
  }
  return out;
}

// A text with `mark(value)` in the place of each value; the values are apart and in order.
function written(text, found, mark) {
  let out = '';
  let cursor = 0;
  for (const one of found) {
    out += text.slice(cursor, one.start) + mark(one);
    cursor = one.end;
  }
  return out + text.slice(cursor);
}
const blanked = (text, found) => written(text, found,
  ({ group, start, end }) => TABLE.blanks[group].repeat(end - start));

const valued = ({ form, start, end }) => ({ kind: form.kind, group: form.group, start, end });
const foundBy = (reads, text) => hits(reads, text).map(valued);

// The keys of a known form and the values after labels. A value after a loose label gives way
// to a key that starts at the same place.
function valuesIn(text) {
  const known = new Set();
  const found = hits(VALUES, text).filter(({ form, start }) => {
    if (!form.check) known.add(start);
    return form.step !== 'loose' || !known.has(start);
  });
  if (found.length === 0) return [];
  const pieces = piecesOf(text);
  return merged(found.flatMap(({ form, start: from, end: to }) => pieces(from, to)
    .map(([start, end]) => valued({ form, start, end }))));
}

// The same substring search as the service's Automaton. Each state remembers the
// longest match ending there. It covers every suffix that ends at the same place.
function occurrences(text, values) {
  const state = () => ({ next: new Map(), fail: null, hit: null });
  const root = state();
  for (const [value, kind] of values) {
    let at = root;
    for (const sign of value) {
      if (!at.next.has(sign)) at.next.set(sign, state());
      at = at.next.get(sign);
    }
    at.hit = { length: value.length, kind };
  }
  const step = (at, sign) => {
    while (at !== root && !at.next.has(sign)) at = at.fail;
    return at.next.get(sign) ?? root;
  };
  const queue = [...root.next.values()];
  for (const child of queue) child.fail = root;
  for (const at of queue) {
    for (const [sign, child] of at.next) {
      child.fail = step(at.fail, sign);
      child.hit ??= child.fail.hit;
      queue.push(child);
    }
  }
  let at = root;
  let end = 0;
  const found = [];
  for (const sign of text) {
    at = step(at, sign);
    end += sign.length;
    if (at.hit) {
      found.push({ kind: at.hit.kind, group: 'secret', start: end - at.hit.length, end });
    }
  }
  return found;
}

function withCopies(text, found) {
  const values = new Map();
  for (const { start, end, kind } of found) {
    const piece = text.slice(start, end);
    if (!DISTINCT.test(piece)) continue;
    for (const [low, high] of [[0, piece.length], ...candidateTokens(piece)]) {
      const raw = bared(piece.slice(low, high));
      const value = [...raw].length <= TABLE.copies.compose ? normalizeValue(raw) : raw;
      if (!DISTINCT.test(value)) continue;
      const form = piece.slice(low, high);
      if (!values.has(form)) values.set(form, kind);
      if (!values.has(raw)) values.set(raw, kind);
      if (!values.has(value)) values.set(value, kind);
    }
  }
  return values.size ? merged([...found, ...occurrences(text, values)]) : found;
}

// The secrets of a text. A long random token is looked for around a value that begins within a
// word, too. A phone number of which one of them is a part belongs to it whole.
function secretsIn(text) {
  const values = valuesIn(text);
  const apart = values.filter(({ start }) => !/[A-Za-z0-9_]/.test(text[start - 1] ?? ''));
  const found = merged(
    [...values, ...foundBy(NUMBERS, text), ...foundBy(TOKENS, blanked(text, apart))]);
  if (found.length === 0) return found;
  const ends = found.map(({ end }) => end);
  const whole = foundBy(digitsOf(text).phones, text).flatMap(({ start, end }) => {
    const first = found[firstOver(ends, start)];
    return first && first.start < end ? [{ ...first, start, end }] : [];
  });
  return withCopies(text, merged([...found, ...whole]));
}

function contactsIn(text) {
  const { emails, phones } = digitsOf(text);
  const found = merged(foundBy(emails, text));
  return merged([...found, ...foundBy(phones, blanked(text, found))]);
}

/**
 * Every value of a text, apart and in order. The text is read again without what was found, as
 * that can leave the next value readable: as often as `readings` of the table says, and more
 * often until `readUpTo` characters are read.
 * @param {string} text
 * @returns {{kind: string, group: 'secret'|'email'|'phone', start: number, end: number}[]}
 *   `start` and `end` in UTF-16 units.
 */
export function find(text) {
  const read = readFrom(text);
  let found = [];
  const enough = (reading) => reading >= TABLE.readings
    && reading * [...read].length >= TABLE.readUpTo;
  for (let reading = 0; !enough(reading); reading += 1) {
    const left = blanked(read, found);
    const secrets = secretsIn(left);
    const more = [...secrets, ...contactsIn(blanked(left, secrets))];
    if (more.length === 0) break;
    found = merged([...found, ...more]);
  }
  return found;
}

/** How a key of a known form begins. */
export const KEY_STARTS = [...new Set(STATED.filter(({ form }) => form.kind === 'api_key'
  && Array.isArray(form.needs)).flatMap(({ form }) => form.needs))];

/**
 * Whether a message can give away a credential in another message of this chat.
 * A queue may already hold a marker in the field. A marker alone can be a card.
 * @param {string} text
 * @returns {boolean}
 */
export const statesSecret = (text) => (text.includes(MARKS.secret) && holdsLabel(text))
  || hits(VALUES, readFrom(text)).length > 0;

/**
 * A text with the mark of its group in place of each value of the groups.
 * @param {string} input - message or query text.
 * @param {string[]} groups - what is hidden.
 * @returns {string}
 */
export function hide(input, groups = Object.keys(MARKS)) {
  const text = String(input ?? '');
  return written(text, find(text).filter(({ group }) => groups.includes(group)),
    ({ group }) => MARKS[group]);
}

/**
 * Hide every secret and contact of a text. A mark is no value, so a hidden text is hidden
 * unchanged.
 * @param {string} input - message or query text.
 * @returns {{text: string, secretOnly: boolean, kinds: string[]}} the hidden text; `secretOnly`:
 *   it holds a private key, or too little stands beside its secrets to be worth saving; `kinds`:
 *   what was found. A contact never makes a text `secretOnly`.
 */
export function redactText(input) {
  const text = String(input ?? '');
  const found = find(text);
  const left = written(text, found, () => '').replace(MARKER, '').replace(SPACES, '');
  return {
    text: written(text, found, ({ group }) => MARKS[group]),
    secretOnly: found.some(({ kind }) => kind === 'private_key')
      || (found.some(({ group }) => group === 'secret') && [...left].length < 8),
    kinds: [...new Set(found.map(({ kind }) => kind))],
  };
}

/**
 * Whether a hidden text says anything beside the marks of its values.
 * @param {string} text - a text of redactText or hide.
 * @returns {boolean}
 */
export const saysMore = (text) => /[\p{L}\p{N}]/u.test(text.replace(MARKER, ''));

// A text with BLANK in place of every character of its values and marks.
const BLANK = '\0';
const taken = (text) => written(text, find(text), ({ start, end }) => BLANK.repeat(end - start))
  .replace(MARKER, (mark) => BLANK.repeat(mark.length));

/**
 * The first `max` characters of a text, less a value that is recognized in the text and would
 * not be in them: one that goes on after the cut, or that only what follows it tells (the `@`
 * after a password in an address). A marker counts as a value. Every text a plugin shortens
 * for the service is cut here, as the service cuts with quotemem.agent.cut_values.clip.
 * @param {string} input - message or query text.
 * @param {number} max - the most characters kept.
 * @returns {string} the beginning of the text.
 */
export function headOf(input, max) {
  const text = String(input ?? '');
  if (text.length <= max) return text;
  const near = text.slice(0, max + REDACT_MARGIN).replaceAll(BLANK, ' ');
  const values = taken(near);
  const startOf = (last) => {
    let start = last;
    while (start > 0 && values[start - 1] === BLANK) start -= 1;
    return start;
  };
  let end = values[max] === BLANK ? startOf(max) : max;
  while (end > 0) {
    const last = values.lastIndexOf(BLANK, end - 1);
    if (last < 0 || end - last > REDACT_MARGIN) break;
    const start = startOf(last);
    const alone = taken(near.slice(0, end)).slice(start, last + 1);
    if (alone === BLANK.repeat(alone.length)) break;
    end = start;
  }
  return text.slice(0, end);
}

// The tokens of a text that may be a secret value, as the service finds them
// (quotemem.agent.secrets.candidate_tokens; a shared fixture checks both): a
// maximal run of characters other than whitespace, quotes and listed
// delimiters (brackets among them), or a whole word (WORD: brackets inside);
// within either each segment without Han, Kana or Hangul; and the part after
// its last `=` or `:` when 4 or more characters long.
const RUN = compiled(TABLE.copies.run, 'g');
const WORD = compiled(TABLE.copies.word, 'g');
const HAN_FREE = compiled(TABLE.copies.hanFree, 'g');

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
