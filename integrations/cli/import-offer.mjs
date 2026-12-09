// The question, when a tool is connected, of how much of its past history to import.
//
// After `quotemem install <tool> --write` sets up a tool whose past
// conversations can be imported (Claude Code, Codex, Cursor), the user is
// asked once how much of them to import: the last month (the default), the
// last 3 months, a date range, everything, or none. Any choice but none runs
// `quotemem import <tool>` for that range, which shows the preview (sessions,
// turns, estimated model calls and cost) and asks again before anything is
// sent; declining the preview imports nothing. The question is asked once per
// tool: the answer is noted in ~/.quotemem/import-asked.json (mode 600; tool
// names, times and the choice only). Without a terminal, or with --yes,
// nothing is asked and nothing is imported unless --import-history[=RANGE] is
// given (RANGE: 1m, the default, 3m, all, or FROM..TO dates; the import then
// runs with --yes).
import fs from 'node:fs';
import path from 'node:path';

/** The tools whose past conversations `quotemem import` reads, by install tool name. */
export const IMPORT_HOSTS = Object.freeze({ 'claude-code': 'claude-code', codex: 'codex', cursor: 'cursor' });
const NAMES = { 'claude-code': 'Claude Code', codex: 'Codex', cursor: 'Cursor' };
export const ASKED_FILE = 'import-asked.json';
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/**
 * The `quotemem import` range options of a range: `1m` (also `30d`), `3m` (`90d`),
 * `all`, or `FROM..TO` dates (TO may be left out); null for anything else.
 */
export function rangeArgs(range) {
  const text = String(range ?? '').trim().toLowerCase();
  if (text === '' || text === '1m' || text === '30d') return ['--range', '30d'];
  if (text === '3m' || text === '90d') return ['--range', '90d'];
  if (text === 'all') return ['--range', 'all'];
  const [since, until, extra] = text.split('..');
  if (extra === undefined && DATE.test(since ?? '') && (until === undefined || until === '' || DATE.test(until))) {
    return ['--since', since, ...(until ? ['--until', until] : [])];
  }
  return null;
}

function readAsked(file) {
  try {
    const value = JSON.parse(fs.readFileSync(file, 'utf8'));
    return value && typeof value === 'object' && value.hosts && typeof value.hosts === 'object' ? value : { hosts: {} };
  } catch {
    return { hosts: {} };
  }
}

function noteAsked(file, host, answer, now) {
  const value = readAsked(file);
  value.hosts[host] = { at_ms: now, answer };
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
    const temp = `${file}.${process.pid}.tmp`;
    fs.writeFileSync(temp, `${JSON.stringify(value)}\n`, { mode: 0o600 });
    fs.renameSync(temp, file);
  } catch {
    // Not noted: the question may come again next time.
  }
}

const CHOICES = [
  ['1', 'the last month', '1m'],
  ['2', 'the last 3 months', '3m'],
  ['3', 'a date range', 'dates'],
  ['4', 'everything', 'all'],
  ['5', 'none', 'none'],
];

/**
 * Ask how much of a newly connected tool's past history to import, and start that import.
 * @param {string} tool - the install tool name.
 * @param {{yes?: boolean, 'import-history'?: boolean|string}} flags - the install options.
 * @param {{dir: string, interactive: boolean, ask: (question: string) => Promise<string>,
 *   run: (argv: string[]) => Promise<number>, write: (line: string) => void, now?: number}} io -
 *   `dir`: ~/.quotemem; `run`: runs `quotemem import` with these arguments.
 * @returns {Promise<{asked: boolean, imported: boolean, code: number}>}
 */
export async function offerImport(tool, flags, io) {
  const host = IMPORT_HOSTS[tool];
  if (!host) return { asked: false, imported: false, code: 0 };
  const name = NAMES[host];
  const given = flags['import-history'];
  if (given !== undefined && given !== false) {
    const range = rangeArgs(given === true ? '1m' : given);
    if (!range) {
      io.write(`--import-history takes 1m, 3m, all or FROM..TO dates (YYYY-MM-DD); nothing was imported.`);
      return { asked: false, imported: false, code: 2 };
    }
    // Asked for on the command line: it needs no question, with a terminal or without.
    const code = await io.run([host, ...range, ...(flags.yes || !io.interactive ? ['--yes'] : [])]);
    return { asked: false, imported: true, code };
  }
  const file = path.join(io.dir, ASKED_FILE);
  const known = Boolean(readAsked(file).hosts[host]);
  if (flags.yes || !io.interactive || known) {
    if (!known) io.write(`Past ${name} conversations were not imported; \`quotemem import ${host}\` previews them.`);
    return { asked: false, imported: false, code: 0 };
  }
  io.write(`How much of your past ${name} history should QuoteMem import? A preview of the calls and cost comes first.`);
  for (const [key, label] of CHOICES) io.write(`  ${key}) ${label}${key === '1' ? ' (default)' : ''}`);
  const answer = String(await io.ask('choose [1]: ')).trim().toLowerCase();
  const choice = CHOICES.find(([key, , value]) => answer === key || answer === value) ?? (answer === '' ? CHOICES[0] : null);
  let range = choice ? choice[2] : 'none';
  if (range === 'dates') {
    const since = String(await io.ask('from (YYYY-MM-DD): ')).trim();
    const until = String(await io.ask('to, included (YYYY-MM-DD, empty: today): ')).trim();
    range = rangeArgs(`${since}..${until}`) ? `${since}..${until}` : 'none';
    if (range === 'none') io.write('Those are not dates.');
  }
  noteAsked(file, host, range, io.now ?? Date.now());
  if (range === 'none') {
    io.write(`Not imported. \`quotemem import ${host}\` or the console's Settings can import it later.`);
    return { asked: true, imported: false, code: 0 };
  }
  return { asked: true, imported: true, code: await io.run([host, ...rangeArgs(range)]) };
}
