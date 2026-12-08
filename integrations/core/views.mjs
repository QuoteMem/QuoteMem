// The forget kernel's views in JavaScript: the same functions as the service's
// quotemem/forget_kernel/views.py, checked against a corpus of its outputs.
//
// Each view maps a text to a derived text and keeps an offset map: character i of
// a view came from the raw characters [starts[i], ends[i]). Offsets count code
// points, as Python does. U+0000 is a barrier that every view keeps.

import { DATA_CLDR, DATA_CONFUSABLES, DATA_ENTITIES, DATA_UCD, DATA_UNIHAN } from './views-data.mjs';

const BARRIER = String.fromCharCode(0);
const SEPARATOR = String.fromCharCode(0);
const REPLACEMENT = String.fromCharCode(0xfffd);
const MIN_B64_RUN = 8;
const MIN_B64_TEXT = 6;
const JSON_ROUNDS = 2;
const MAX_REFERENCE = 40;
const DIGIT_JOINERS = new Set([' ', '-', '.', '/']);
const B64_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
const B64_VALUE = new Map([...B64_ALPHABET].map((char, value) => [char, value]));
B64_VALUE.set('-', 62);
B64_VALUE.set('_', 63);
const HEX = new Set('0123456789abcdefABCDEF');
const ASCII_DIGITS = new Set('0123456789');
const JSON_SIMPLE = new Map([['n', '\n'], ['t', '\t'], ['r', '\r'], ['b', '\b'], ['f', '\f'],
  ['/', '/'], ['"', '"'], ['\\', '\\']]);

/** The names of the views, in order. */
export const VIEW_NAMES = ['raw', 'fold', 'skeleton', 'decoded', 'b64', 'digits', 'hanfold', 'numeric'];

const codePoints = (text) => Array.from(text);

class Built {
  constructor() {
    this.chars = [];
    this.starts = [];
    this.ends = [];
  }

  add(text, start, end) {
    for (const char of text) {
      this.chars.push(char);
      this.starts.push(start);
      this.ends.push(end);
    }
  }

  view(name) {
    return { name, text: this.chars.join(''), starts: this.starts, ends: this.ends };
  }
}

// --- tables ------------------------------------------------------------------------------

const rangeCache = new Map();
function ranges(key) {
  let found = rangeCache.get(key);
  if (!found) {
    const spans = DATA_UCD[key];
    found = [spans.map((span) => span[0]), spans.map((span) => span[1])];
    rangeCache.set(key, found);
  }
  return found;
}

const inCache = new Map();
function inTable(char, key) {
  const cacheKey = key + char;
  const known = inCache.get(cacheKey);
  if (known !== undefined) return known;
  const [lows, highs] = ranges(key);
  const code = char.codePointAt(0);
  let low = 0;
  let high = lows.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (lows[middle] <= code) low = middle + 1;
    else high = middle;
  }
  const index = low - 1;
  const result = index >= 0 && code <= highs[index];
  inCache.set(cacheKey, result);
  return result;
}

const isMark = (char) => inTable(char, 'mark');

/** Whether a code point is a letter or a number (Unicode category L or N). */
export const isLetterNumber = (char) => inTable(char, 'letter_number');

let digitValues = null;
/** The digit a code point writes, from the decimal digits and the Han numerals 0-9. */
export function digitValue(char) {
  if (!digitValues) {
    digitValues = new Map(Object.entries(DATA_UCD.decimal));
    for (const [char, value] of Object.entries(DATA_UNIHAN.numeric)) {
      if (value >= 0 && value <= 9 && !digitValues.has(char)) digitValues.set(char, value);
    }
  }
  const value = digitValues.get(char);
  return value === undefined ? null : value;
}

// --- raw and fold ------------------------------------------------------------------------

/** The text itself. */
export function raw(text) {
  const chars = codePoints(text);
  return { name: 'raw', text, starts: chars.map((_, index) => index), ends: chars.map((_, index) => index + 1) };
}

function* clusters(chars) {
  let index = 0;
  while (index < chars.length) {
    let end = index + 1;
    while (end < chars.length && chars[end] !== BARRIER && isMark(chars[end])) end += 1;
    yield [index, end];
    index = end;
  }
}

const pieceCache = new Map();
function foldPiece(piece) {
  let folded = pieceCache.get(piece);
  if (folded) return folded;
  folded = [];
  for (const char of piece.normalize('NFKC')) {
    if (inTable(char, 'cf')) continue;
    folded.push(inTable(char, 'white_space') ? ' ' : char.toLowerCase());
  }
  pieceCache.set(piece, folded);
  return folded;
}

function foldInto(built, chars, starts, ends) {
  let spaced = false;
  for (const [low, high] of clusters(chars)) {
    const start = starts[low];
    const end = ends[high - 1];
    for (const item of foldPiece(chars.slice(low, high).join(''))) {
      if (item === ' ') {
        if (spaced) built.ends[built.ends.length - 1] = end;
        else {
          built.add(' ', start, end);
          spaced = true;
        }
        continue;
      }
      spaced = false;
      built.add(item, start, end);
    }
  }
}

/** The fold view of a text, with its offset map. */
export function foldMapped(text) {
  const built = new Built();
  const chars = codePoints(text);
  foldInto(built, chars, chars.map((_, index) => index), chars.map((_, index) => index + 1));
  return built.view('fold');
}

/** NFKC, default lowercase, format characters removed, White_Space runs as one space. */
export const fold = (text) => foldMapped(text).text;

function refold(name, source) {
  const built = new Built();
  foldInto(built, codePoints(source.text), source.starts, source.ends);
  return built.view(name);
}

// --- skeleton and hanfold ----------------------------------------------------------------

const prototypeCache = new Map();
function prototype(char) {
  let found = prototypeCache.get(char);
  if (found !== undefined) return found;
  const table = DATA_CONFUSABLES.prototype;
  const mapped = codePoints(char.normalize('NFD')).map((part) => table[part] ?? part).join('');
  found = codePoints(mapped.normalize('NFD')).filter((part) => isLetterNumber(part)).join('');
  prototypeCache.set(char, found);
  return found;
}

function skeletonOf(folded) {
  const built = new Built();
  codePoints(folded.text).forEach((char, index) => {
    built.add(char === BARRIER ? BARRIER : prototype(char), folded.starts[index], folded.ends[index]);
  });
  return built.view('skeleton');
}

function hanfoldOf(folded) {
  const table = DATA_UNIHAN.simplified;
  const text = codePoints(folded.text).map((char) => table[char] ?? char).join('');
  return { name: 'hanfold', text, starts: folded.starts, ends: folded.ends };
}

// --- decoded -----------------------------------------------------------------------------

function compose(step, source) {
  return {
    name: source.name,
    text: step.chars.join(''),
    starts: step.starts.map((start) => source.starts[start]),
    ends: step.ends.map((end) => source.ends[end - 1]),
  };
}

const strictUtf8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
const lenientUtf8 = new TextDecoder('utf-8', { ignoreBOM: true });

function percent(source) {
  const text = codePoints(source.text);
  const step = new Built();
  let index = 0;
  while (index < text.length) {
    const char = text[index];
    if (char === '+') {
      step.add(' ', index, index + 1);
      index += 1;
      continue;
    }
    let end = index;
    const data = [];
    while (end + 2 < text.length && text[end] === '%' && HEX.has(text[end + 1]) && HEX.has(text[end + 2])) {
      data.push(parseInt(text[end + 1] + text[end + 2], 16));
      end += 3;
    }
    if (!data.length) {
      step.add(char, index, index + 1);
      index += 1;
      continue;
    }
    let decodedText = null;
    try {
      decodedText = strictUtf8.decode(Uint8Array.from(data));
    } catch {
      decodedText = null;
    }
    if (decodedText === null) {
      for (let position = index; position < end; position += 1) step.add(text[position], position, position + 1);
    } else step.add(decodedText, index, end);
    index = end;
  }
  return compose(step, source);
}

function scalar(code) {
  if (code <= 0 || code > 0x10ffff || (code >= 0xd800 && code <= 0xdfff)) return null;
  return String.fromCodePoint(code);
}

const allIn = (chars, set) => chars.every((char) => set.has(char));

function reference(text, index) {
  let close = -1;
  for (let position = index + 1; position < Math.min(text.length, index + MAX_REFERENCE); position += 1) {
    if (text[position] === ';') {
      close = position;
      break;
    }
  }
  if (close < 0) return null;
  const body = text.slice(index + 1, close);
  let value = null;
  if (body[0] === '#' && (body[1] === 'x' || body[1] === 'X')) {
    const digits = body.slice(2);
    if (digits.length < 1 || digits.length > 6 || !allIn(digits, HEX)) return null;
    value = scalar(parseInt(digits.join(''), 16));
  } else if (body[0] === '#') {
    const digits = body.slice(1);
    if (digits.length < 1 || digits.length > 7 || !allIn(digits, ASCII_DIGITS)) return null;
    value = scalar(parseInt(digits.join(''), 10));
  } else {
    const name = body.join('');
    value = Object.hasOwn(DATA_ENTITIES.named, name) ? DATA_ENTITIES.named[name] : null;
  }
  return value === null ? null : [value, close + 1];
}

function entities(source) {
  const text = codePoints(source.text);
  const step = new Built();
  let index = 0;
  while (index < text.length) {
    const found = text[index] === '&' ? reference(text, index) : null;
    if (found === null) {
      step.add(text[index], index, index + 1);
      index += 1;
    } else {
      step.add(found[0], index, found[1]);
      index = found[1];
    }
  }
  return compose(step, source);
}

function hex4(text, index) {
  const digits = text.slice(index, index + 4);
  return digits.length === 4 && allIn(digits, HEX) ? parseInt(digits.join(''), 16) : null;
}

function jsonEscape(text, index) {
  if (index + 1 >= text.length) return null;
  const letter = text[index + 1];
  if (JSON_SIMPLE.has(letter)) return [JSON_SIMPLE.get(letter), index + 2];
  if (letter !== 'u') return null;
  const high = hex4(text, index + 2);
  if (high === null) return null;
  if (high >= 0xd800 && high <= 0xdbff && text[index + 6] === '\\' && text[index + 7] === 'u') {
    const low = hex4(text, index + 8);
    if (low !== null && low >= 0xdc00 && low <= 0xdfff) {
      return [String.fromCodePoint(0x10000 + ((high - 0xd800) << 10) + (low - 0xdc00)), index + 12];
    }
  }
  const value = high ? scalar(high) : null;
  return value === null ? null : [value, index + 6];
}

function jsonStep(source) {
  const text = codePoints(source.text);
  const step = new Built();
  let index = 0;
  while (index < text.length) {
    const found = text[index] === '\\' ? jsonEscape(text, index) : null;
    if (found === null) {
      step.add(text[index], index, index + 1);
      index += 1;
    } else {
      step.add(found[0], index, found[1]);
      index = found[1];
    }
  }
  return compose(step, source);
}

/** The decoded view of a text. */
export function decoded(text) {
  let current = entities(percent(raw(text)));
  for (let round = 0; round < JSON_ROUNDS; round += 1) current = jsonStep(current);
  return refold('decoded', current);
}

// --- b64 ---------------------------------------------------------------------------------

const B64_RUN = new Set([...B64_VALUE.keys(), '=']);

function* b64Runs(text) {
  let index = 0;
  while (index < text.length) {
    if (!B64_RUN.has(text[index])) {
      index += 1;
      continue;
    }
    let end = index;
    while (end < text.length && B64_RUN.has(text[end])) end += 1;
    if (end - index >= MIN_B64_RUN) yield [index, end];
    index = end;
  }
}

function b64Decode(run) {
  const data = [];
  let bits = 0;
  let count = 0;
  for (const char of run) {
    if (char === '=') break;
    bits = ((bits << 6) | B64_VALUE.get(char)) & 0xffff;
    count += 6;
    if (count >= 8) {
      count -= 8;
      data.push((bits >> count) & 0xff);
    }
  }
  return Uint8Array.from(data);
}

/** The b64 view of a text. */
export function b64(text) {
  const chars = codePoints(text);
  const built = new Built();
  for (const [start, end] of b64Runs(chars)) {
    for (let offset = 0; offset < 4; offset += 1) {
      if (end - start - offset < MIN_B64_RUN) break;
      const data = b64Decode(chars.slice(start + offset, end));
      for (const piece of lenientUtf8.decode(data).split(REPLACEMENT)) {
        if (codePoints(piece).length < MIN_B64_TEXT) continue;
        if (built.chars.length) built.add(SEPARATOR, start + offset, end);
        built.add(fold(piece), start + offset, end);
      }
    }
  }
  return built.view('b64');
}

// --- digits ------------------------------------------------------------------------------

function digitsOf(folded) {
  const text = codePoints(folded.text);
  const built = new Built();
  let index = 0;
  while (index < text.length) {
    if (digitValue(text[index]) === null) {
      index += 1;
      continue;
    }
    if (built.chars.length) built.add(SEPARATOR, folded.starts[index], folded.starts[index]);
    while (index < text.length) {
      const value = digitValue(text[index]);
      if (value !== null) {
        built.add(String(value), folded.starts[index], folded.ends[index]);
        index += 1;
        continue;
      }
      if (DIGIT_JOINERS.has(text[index]) && index + 1 < text.length && digitValue(text[index + 1]) !== null) {
        index += 1;
        continue;
      }
      break;
    }
  }
  return built.view('digits');
}

// --- numeric -----------------------------------------------------------------------------

let monthNames = null;
function months() {
  if (!monthNames) {
    const named = new Map();
    DATA_CLDR.months.forEach((names, number) => {
      for (const name of names) named.set(`${fold(name)}${BARRIER}${number + 1}`, [codePoints(fold(name)), number + 1]);
    });
    monthNames = [...named.values()].sort((left, right) => {
      if (left[0].length !== right[0].length) return right[0].length - left[0].length;
      return compareCodePoints(left[0], right[0]);
    });
  }
  return monthNames;
}

function compareCodePoints(left, right) {
  const length = Math.min(left.length, right.length);
  for (let index = 0; index < length; index += 1) {
    const difference = left[index].codePointAt(0) - right[index].codePointAt(0);
    if (difference) return difference;
  }
  return left.length - right.length;
}

let markTable = null;
function marks() {
  if (!markTable) {
    markTable = new Map();
    const fields = ['year', 'month', 'day'];
    DATA_CLDR.marks.forEach((literals, index) => {
      for (const literal of literals) markTable.set(fold(literal), fields[index]);
    });
  }
  return markTable;
}

function numeralValue(char) {
  if (ASCII_DIGITS.has(char)) return null;
  const value = DATA_UNIHAN.numeric[char];
  return value === undefined ? digitValue(char) : value;
}

function hanValue(chars) {
  let total = 0n;
  let section = 0n;
  let number = 0n;
  for (const char of chars) {
    const value = BigInt(numeralValue(char) ?? 0);
    if (value < 10n) number = number * 10n + value;
    else if (value < 10000n) {
      section += (number || 1n) * value;
      number = 0n;
    } else {
      total = (total + section + number) * value;
      section = 0n;
      number = 0n;
    }
  }
  return total + section + number;
}

const letterAt = (text, index) => index >= 0 && index < text.length && isLetterNumber(text[index])
  && digitValue(text[index]) === null;

const startsWithAt = (text, name, index) => name.every((char, offset) => text[index + offset] === char);

function tokensOf(text) {
  const markOf = marks();
  const tokens = [];
  let index = 0;
  while (index < text.length) {
    const char = text[index];
    const month = months().find(([name]) => startsWithAt(text, name, index)
      && !(name[0].codePointAt(0) < 0x80 && letterAt(text, index - 1))
      && !(name[name.length - 1].codePointAt(0) < 0x80 && letterAt(text, index + name.length)));
    if (month) {
      tokens.push(['month', BigInt(month[1]), index, index + month[0].length]);
      index += month[0].length;
      continue;
    }
    if (ASCII_DIGITS.has(char)) {
      let end = index;
      while (end < text.length && ASCII_DIGITS.has(text[end])) end += 1;
      tokens.push(['num', BigInt(text.slice(index, end).join('')), index, end]);
      index = end;
      continue;
    }
    if (numeralValue(char) !== null) {
      let end = index;
      while (end < text.length && numeralValue(text[end]) !== null) end += 1;
      tokens.push(['han', hanValue(text.slice(index, end)), index, end]);
      index = end;
      continue;
    }
    if (markOf.has(char)) {
      tokens.push([`mark-${markOf.get(char)}`, 0n, index, index + 1]);
      index += 1;
      continue;
    }
    const last = tokens[tokens.length - 1];
    if (last && last[3] === index && (last[0] === 'num' || last[0] === 'han') && letterAt(text, index)) {
      let end = index;
      while (letterAt(text, end)) end += 1;
      tokens.push(['glue', 0n, index, end]);
      index = end;
      continue;
    }
    tokens.push([DIGIT_JOINERS.has(char) || char === ',' ? 'sep' : 'break', 0n, index, index + 1]);
    index += 1;
  }
  return tokens;
}

class Values {
  constructor(tokens) {
    this.tokens = tokens;
    this.found = [];
    this.used = new Set();
  }

  kind(index) {
    return index < this.tokens.length ? this.tokens[index][0] : 'end';
  }

  number(index) {
    const kind = this.kind(index);
    return kind === 'num' || kind === 'han';
  }

  skip(index, ...kinds) {
    while (kinds.includes(this.kind(index))) index += 1;
    return index;
  }

  emit(value, first, last) {
    this.found.push([value, this.tokens[first][2], this.tokens[last][3]]);
    for (let index = first; index <= last; index += 1) this.used.add(index);
  }
}

const pad = (value, width) => value.toString().padStart(width, '0');

function emitDate(values, parts, first, last) {
  const { month, day, year } = parts;
  if (month === undefined || month < 1n || month > 12n || (day !== undefined && (day < 1n || day > 31n))) return;
  if (year !== undefined && day !== undefined) values.emit(`${pad(year, 4)}-${pad(month, 2)}-${pad(day, 2)}`, first, last);
  else if (year !== undefined) values.emit(`${pad(year, 4)}-${pad(month, 2)}`, first, last);
  if (day !== undefined) values.emit(`${pad(month, 2)}-${pad(day, 2)}`, first, last);
}

function dateMarked(values, index) {
  const tokens = values.tokens;
  const parts = {};
  let cursor = index;
  let last;
  if (values.number(cursor) && values.kind(cursor + 1) === 'mark-year') {
    parts.year = tokens[cursor][1];
    cursor += 2;
  }
  if (values.kind(cursor) === 'month') {
    parts.month = tokens[cursor][1];
    last = cursor;
    cursor += 1;
    if (values.kind(cursor) === 'mark-month') {
      last = cursor;
      cursor += 1;
    }
  } else if (values.number(cursor) && values.kind(cursor + 1) === 'mark-month') {
    parts.month = tokens[cursor][1];
    last = cursor + 1;
    cursor += 2;
  } else return null;
  if (values.number(cursor) && values.kind(cursor + 1) === 'mark-day') {
    parts.day = tokens[cursor][1];
    last = cursor + 1;
  }
  if (Object.keys(parts).length < 2) return null;
  emitDate(values, parts, index, last);
  return last + 1;
}

function dateNamed(values, index) {
  const tokens = values.tokens;
  if (values.kind(index) === 'num' && tokens[index][1] <= 31n) {
    const monthAt = values.skip(values.skip(index + 1, 'glue'), 'sep', 'break');
    if (values.kind(monthAt) !== 'month' || monthAt - index > 3) return null;
    const parts = { day: tokens[index][1], month: tokens[monthAt][1] };
    let last = monthAt;
    const yearAt = values.skip(monthAt + 1, 'sep', 'break');
    if (values.kind(yearAt) === 'num' && yearAt - monthAt <= 2 && tokens[yearAt][1] >= 1000n && tokens[yearAt][1] <= 9999n) {
      parts.year = tokens[yearAt][1];
      last = yearAt;
    }
    emitDate(values, parts, index, last);
    return last + 1;
  }
  if (values.kind(index) === 'month') {
    const dayAt = values.skip(index + 1, 'sep', 'break');
    if (values.kind(dayAt) !== 'num' || dayAt - index > 2 || tokens[dayAt][1] > 31n) return null;
    const parts = { month: tokens[index][1], day: tokens[dayAt][1] };
    let last = values.skip(dayAt + 1, 'glue') - 1;
    const yearAt = values.skip(last + 1, 'sep', 'break');
    if (values.kind(yearAt) === 'num' && yearAt - last <= 3 && tokens[yearAt][1] >= 1000n && tokens[yearAt][1] <= 9999n) {
      parts.year = tokens[yearAt][1];
      last = yearAt;
    }
    emitDate(values, parts, index, last);
    return last + 1;
  }
  return null;
}

function dateIso(values, index) {
  const tokens = values.tokens;
  if (!(values.kind(index) === 'num' && tokens[index][3] - tokens[index][2] === 4)) return null;
  const shape = [0, 1, 2, 3, 4].map((offset) => values.kind(index + offset)).join(',');
  if (shape !== 'num,sep,num,sep,num') return null;
  emitDate(values, { year: tokens[index][1], month: tokens[index + 2][1], day: tokens[index + 4][1] }, index, index + 4);
  return index + 5;
}

function amounts(values, text) {
  const tokens = values.tokens;
  let index = 0;
  while (index < tokens.length) {
    if (values.used.has(index) || !values.number(index)) {
      index += 1;
      continue;
    }
    const first = index;
    let value = tokens[index][1];
    if (tokens[index][0] === 'num') {
      while (values.kind(index + 1) === 'sep' && text[tokens[index + 1][2]] === ','
        && values.kind(index + 2) === 'num' && tokens[index + 2][3] - tokens[index + 2][2] === 3) {
        value = value * 1000n + tokens[index + 2][1];
        index += 2;
      }
      const following = index + 1;
      if (values.kind(following) === 'han' && tokens[following][2] === tokens[index][3] && tokens[following][1] >= 10n) {
        value *= tokens[following][1];
        index = following;
      }
    }
    values.emit(value.toString(), first, index);
    index += 1;
  }
}

function numericValuesOf(text) {
  const values = new Values(tokensOf(text));
  let index = 0;
  while (index < values.tokens.length) {
    let following = null;
    if (!values.used.has(index)) following = dateMarked(values, index) ?? dateNamed(values, index) ?? dateIso(values, index);
    index = following ?? index + 1;
  }
  amounts(values, text);
  return values.found.sort((left, right) => (left[1] - right[1]) || (left[2] - right[2])
    || (left[0] < right[0] ? -1 : left[0] > right[0] ? 1 : 0));
}

function numericOf(folded) {
  const built = new Built();
  for (const [value, start, end] of numericValuesOf(codePoints(folded.text))) {
    if (built.chars.length) built.add(SEPARATOR, folded.starts[start], folded.ends[end - 1]);
    built.add(value, folded.starts[start], folded.ends[end - 1]);
  }
  return built.view('numeric');
}

/** The canonical amounts and dates a text writes, in order. */
export const numericValues = (text) => numericValuesOf(codePoints(fold(text))).map(([value]) => value);

// --- all views ---------------------------------------------------------------------------

/** Every view of a text, in VIEW_NAMES order: [{name, text, starts, ends}]. */
export function applyViews(text) {
  const folded = foldMapped(text);
  return [raw(text), folded, skeletonOf(folded), decoded(text), b64(text), digitsOf(folded), hanfoldOf(folded), numericOf(folded)];
}
