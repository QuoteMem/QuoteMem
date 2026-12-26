// Where each table header and each key of a TOML text stands, by line. It is enough
// to take one table or key out of a file that other programs write too, and to leave
// every other line as it is. Values are not interpreted; only their strings are read.

// Strings, comments, and every other character alone. A quote that is a token of its
// own begins a string that has no end.
const TOKEN = /"""(?:\\[\s\S]|[^\\])*?"{3,5}|'''[\s\S]*?'{3,5}|"(?:\\.|[^"\\\n])*"(?!")|'[^'\n]*'(?!')|#[^\n]*|[\s\S]/g;
const ESCAPES = { b: '\b', t: '\t', n: '\n', f: '\f', r: '\r', e: '\x1b' };

/** The text of a TOML string token. */
function textOf(token) {
  const width = /^(?:"""|''')/.test(token) ? 3 : 1;
  const inner = token.slice(width, -width);
  if (token[0] === "'") return inner;
  return inner.replace(/\\(?:u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|([\s\S]))/g, (_, short, long, char) => (
    char ? ESCAPES[char] ?? char : String.fromCodePoint(Math.min(0x10ffff, Number.parseInt(short ?? long, 16)))));
}

/** String values in a flat inline table such as a server's environment. */
export function inlineStrings(text) {
  const fields = Object.create(null);
  let key = '';
  let value = false;
  for (const [token] of text.slice(text.indexOf('{') + 1).matchAll(TOKEN)) {
    if (/^\s$/.test(token) || token.startsWith('#')) continue;
    if (token === '}') break;
    if (token === ',') {
      key = '';
      value = false;
    } else if (token === '=') value = true;
    else if (!value) key += token.length === 1 ? token : textOf(token);
    else if (token.length > 1) fields[key] = textOf(token);
  }
  return fields;
}

/**
 * The statements of `text` in order, or null when a string, a list or a header has no end.
 * Comments and empty lines belong to none.
 * @returns {{header: boolean, path: string[], strings: string[], from: number, to: number}[] | null}
 *   `path`: the table's, or the key's with its table before it; `strings`: the strings of
 *   the value; `from`, `to`: its first line and the line after its last, counted from 0.
 */
export function statements(text) {
  const out = [];
  let table = [];
  let now = null; // the statement being read, with where its reading stands
  let line = 0;
  const close = () => {
    if (now === null) return;
    const { header, path, strings, from, to } = now;
    if (header) table = path;
    out.push({ header, path, strings, from, to });
    now = null;
  };
  for (const [token] of text.matchAll(TOKEN)) {
    const first = line;
    for (const char of token) if (char === '\n') line += 1;
    if (token === '\n' && now?.depth === 0) close();
    if (token === '\n' && now?.header) return null;
    if (/^\s$/.test(token) || token[0] === '#') continue;
    if (token === '"' || token === "'") return null;
    now ??= { header: token === '[', path: token === '[' ? [] : [...table], strings: [], from: first, depth: 0, naming: true, bare: false };
    now.to = line + 1;
    const string = token.length > 1;
    if (!string && '[{'.includes(token)) now.depth += 1;
    else if (!string && ']}'.includes(token)) now.depth -= 1;
    else if (!now.naming) {
      if (string) now.strings.push(textOf(token));
    } else if (token === '=') now.naming = false;
    else if (token === '.') now.bare = false;
    else if (now.bare) now.path[now.path.length - 1] += token;
    else {
      now.path.push(string ? textOf(token) : token);
      now.bare = !string;
    }
  }
  if (now && now.depth !== 0) return null;
  close();
  return out;
}
