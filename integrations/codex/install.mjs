#!/usr/bin/env node
// Direct install of QuoteMem into the Codex CLI, as an alternative to the
// plugin (`codex plugin marketplace add` + `codex plugin add`).
//
//   node integrations/codex/install.mjs                  # dry run: print what would change
//   node integrations/codex/install.mjs --write          # install
//   node integrations/codex/install.mjs --write --notify # also set the legacy notify program
//   node integrations/codex/install.mjs --uninstall --write
//   options: --codex-home DIR (default $CODEX_HOME or ~/.codex), --node PATH (default this node)
//
// It changes two files in the Codex home and nothing else:
//   hooks.json   the five QuoteMem hooks are added (other hooks are kept)
//   config.toml  a marked block with [mcp_servers.quotemem]; with --notify,
//                a marked `notify = [...]` line at the top, only when the
//                file sets no notify program of its own
// Codex writes config.toml too: it puts its new tables above the last comment,
// so between the marks, and drops comments when it saves its servers. So what
// is QuoteMem's there is told by the program it starts, never by the marks
// around it. Running it again replaces its own entries and keeps what else the
// server's table holds. --uninstall takes out what this copy of QuoteMem
// wrote, or a copy that is gone (startsHere), and deletes a file that held
// nothing else and was not there before. The token is never written,
// and never needed in Codex's environment (where Codex's shell tool, and so
// the model, could read it): the hooks and the MCP server read the service's
// own <data-dir>/token, or the file QUOTEMEM_TOKEN_FILE names. Codex runs new
// hooks only after you trust them with /hooks.
import { isUtf8 } from 'node:buffer';
import fs from 'node:fs';
import path from 'node:path';

import { checkParents, removeFile } from './core/files.mjs';
import { installedPath, isCommand, loadEntry } from './core/entry.mjs';
import { writeFileAtomic } from './core/lock.mjs';
import { homeDir } from './core/proc.mjs';
import { inlineStrings, statements } from './toml.mjs';

export const HOOK_PATH = installedPath(import.meta.url, new URL('./hook.mjs', import.meta.url));
export const SERVER_PATH = installedPath(import.meta.url, new URL('./server.mjs', import.meta.url));
export const EVENTS = { SessionStart: 3, UserPromptSubmit: 15, Stop: 3, Interrupt: 2, SessionEnd: 3 };
// What Codex forwards from its environment to the MCP server (it starts stdio
// servers with a minimal one): the same settings the hooks read, including
// where the token file is. QUOTEMEM_TOKEN is still forwarded when set, but no
// setup needs it.
export const MCP_ENV_VARS = [
  'QUOTEMEM_URL', 'QUOTEMEM_TOKEN_FILE', 'QUOTEMEM_DATA_DIR', 'XDG_DATA_HOME', 'QUOTEMEM_HTTP_AUTH_MODE',
  'QUOTEMEM_USER_ID', 'QUOTEMEM_TIMEOUT_MS', 'QUOTEMEM_CAPTURE_EVERY',
  'QUOTEMEM_AUTO_UPDATE', 'QUOTEMEM_AUTOSTART', 'QUOTEMEM_LOCK_SETTINGS',
  'QUOTEMEM_TOKEN', 'QUOTEMEM_HTTP_AUTH_SECRET',
];
const BEGIN = '# >>> quotemem (managed by integrations/codex/install.mjs; keep your own settings outside these lines)';
const END = '# <<< quotemem';
const NOTIFY_BEGIN = '# >>> quotemem notify (managed by integrations/codex/install.mjs)';
const NOTIFY_END = '# <<< quotemem notify';
const SERVER = ['mcp_servers', 'quotemem'];

export function configFiles(home) {
  return { hooksFile: path.join(home, 'hooks.json'), configFile: path.join(home, 'config.toml') };
}

/** Whether a hook command is one of ours (any install location). */
export function isOurs(command) {
  return typeof command === 'string' && /integrations[\\/]+codex[\\/]+hook\.mjs/.test(command);
}

// A double-quoted shell word: `"`, `\`, `$` and backticks are escaped, so
// /bin/sh never expands a path. On Windows a path is written as given, in
// quotes: a backslash there is a path separator, not an escape, and a file
// name cannot hold a quote.
const quote = (text, platform) => (platform === 'win32'
  ? `"${String(text)}"`
  : `"${String(text).replace(/(["\\$`])/g, '\\$1')}"`);
const tomlString = (text) => JSON.stringify(text);

/**
 * The path of this Node to write into other programs' files: a link on PATH that leads to it
 * when there is one, else the file itself. Homebrew's /opt/homebrew/bin/node leads into the
 * folder of one version, which the next upgrade deletes. For a keg-only formula the stable
 * link is opt/<formula> itself. Other linked folders can belong to a single shell (fnm).
 */
export function nodePath(env = process.env, exe = process.execPath) {
  try {
    const real = fs.realpathSync(exe);
    const formula = path.resolve(path.dirname(real), '..', '..');
    const cellar = path.dirname(formula);
    const opt = path.basename(cellar) === 'Cellar'
      ? path.join(path.dirname(cellar), 'opt', path.basename(formula), 'bin') : null;
    for (const dir of String(env.PATH ?? env.Path ?? '').split(path.delimiter)) {
      if (!path.isAbsolute(dir)) continue;
      const file = path.join(dir, path.basename(exe));
      try {
        const link = fs.lstatSync(file, { throwIfNoEntry: false })?.isSymbolicLink();
        if (!link && path.resolve(dir) !== opt) continue;
        if (fs.realpathSync(file) === real) return file;
      } catch { /* An unreadable or broken entry does not rule out a later link. */ }
    }
  } catch { /* the file itself */ }
  return exe;
}

/**
 * The Node and the QuoteMem script that `text` starts, or null: a hook command, or a file that
 * names both in double quotes. `raw`: a Windows command, whose backslashes are no escapes.
 */
export function programOf(text, { raw = false } = {}) {
  const words = [...String(text ?? '').matchAll(raw ? /"([^"]*)"/g : /"((?:\\.|[^"\\])*)"/g)]
    .map(([, word]) => (raw ? word : word.replace(/\\(.)/g, '$1')));
  const at = words.findIndex((word) => /[\\/]integrations[\\/].*\.mjs$/.test(word));
  return at > 0 ? { command: words[at - 1], script: words[at] } : null;
}

/**
 * Whether what QuoteMem wrote into another program's file is this copy's to take out: it
 * starts one of this copy's `scripts`, whichever Node runs it, or it can start nothing any
 * more, for its script or its Node is gone. Another copy that still works keeps its entries.
 */
export function startsHere(program, scripts, platform = process.platform) {
  const norm = (file) => (platform === 'win32' ? path.resolve(file).toLowerCase() : path.resolve(file));
  const gone = (file) => path.isAbsolute(file) && !fs.existsSync(file);
  if (typeof program?.command !== 'string' || typeof program.script !== 'string') return false;
  return scripts.some((script) => norm(script) === norm(program.script)) || gone(program.script) || gone(program.command);
}

const CODEX_SCRIPTS = [HOOK_PATH, SERVER_PATH];
const hookStartsHere = (command) => startsHere(programOf(command, { raw: process.platform === 'win32' }), CODEX_SCRIPTS);

/** The hook command line for one event. */
export function hookCommand(node, event, platform = process.platform) {
  return `${quote(node, platform)} ${quote(HOOK_PATH, platform)} ${event}`;
}

/** hooks.json with our handlers replaced (with `remove`: this copy's taken out). */
export function mergeHooks(existing, node, { remove = false } = {}) {
  const file = existing && typeof existing === 'object' ? structuredClone(existing) : {};
  const hooks = file.hooks && typeof file.hooks === 'object' ? file.hooks : {};
  const drop = (command) => isOurs(command) && (!remove || hookStartsHere(command));
  for (const [event, groups] of Object.entries(hooks)) {
    if (!Array.isArray(groups)) continue;
    hooks[event] = groups
      .map((group) => (group && Array.isArray(group.hooks) ? { ...group, hooks: group.hooks.filter((h) => !drop(h?.command)) } : group))
      .filter((group) => !(group && Array.isArray(group.hooks) && group.hooks.length === 0));
    if (hooks[event].length === 0) delete hooks[event];
  }
  if (!remove) {
    for (const [event, timeout] of Object.entries(EVENTS)) {
      hooks[event] = [...(hooks[event] ?? []), { hooks: [{ type: 'command', command: hookCommand(node, event), timeout }] }];
    }
  }
  file.hooks = hooks;
  return file;
}

// The keys of the server's table that mcpBlock writes.
const WRITTEN_KEYS = new Set(['command', 'args', 'env', 'env_vars', 'tool_timeout_sec']);

/** The [mcp_servers.quotemem] block. */
export function mcpBlock(node) {
  return [
    BEGIN,
    '[mcp_servers.quotemem]',
    `command = ${tomlString(node)}`,
    `args = [${tomlString(SERVER_PATH)}]`,
    'env = { QUOTEMEM_AUTO = "1" }',
    `env_vars = [${MCP_ENV_VARS.map(tomlString).join(', ')}]`,
    'tool_timeout_sec = 600',
    END,
  ].join('\n');
}

export function notifyBlock(node) {
  return [NOTIFY_BEGIN, `notify = [${[node, HOOK_PATH, 'notify'].map(tomlString).join(', ')}]`, NOTIFY_END].join('\n');
}

const under = (path, statement) => path.every((part, i) => statement.path[i] === part);
const at = (path, statement) => statement.path.length === path.length && under(path, statement);

/**
 * What of a config.toml (its statements) a QuoteMem wrote, of any copy, by what it starts:
 * `server` and `notify`, each {command, script} or null. `own`: another quotemem server.
 */
function writtenIn(list, table = SERVER) {
  const program = (command, script) => (/integrations[\\/]+codex[\\/]+(?:hook|server)\.mjs$/.test(script ?? '') ? { command, script } : null);
  const strings = (...path) => list.find((statement) => at(path, statement))?.strings ?? [];
  const server = list.some((statement) => statement.header && at(table, statement))
    ? program(strings(...table, 'command')[0], strings(...table, 'args')[0]) : null;
  return {
    server,
    notify: program(...strings('notify')),
    own: server === null && list.some((statement) => under(table, statement)),
  };
}

const isMark = (marks, line) => marks.includes(line.trim());

/** Whether a config.toml holds anything a QuoteMem wrote, of any copy. */
function configHolds(text) {
  const { server, notify } = writtenIn(statements(text) ?? []);
  return Boolean(server || notify) || text.split('\n').some((line) => isMark([BEGIN, END, NOTIFY_BEGIN, NOTIFY_END], line));
}

/** Read only the MCP settings the installer owns. Codex may rewrite the table. */
export function inspectServer(text, node) {
  const list = statements(text);
  if (!list) return { problem: 'is not valid TOML. Fix the file first' };
  const entries = list.filter((item) => under(SERVER, item));
  const { server, own } = writtenIn(list);
  if (own) return {
    present: true, problem: 'has a custom [mcp_servers.quotemem]. Review and move it first',
  };
  const env = Object.create(null);
  for (const item of entries) {
    if (item.path[2] !== 'env' || item.header) continue;
    if (item.path.length === 4) env[item.path[3]] = item.strings[0];
    else Object.assign(env, inlineStrings(text.split('\n').slice(item.from, item.to).join('\n')));
  }
  const block = mcpBlock(node);
  const same = statements(block).every((expected) => {
    if (expected.header || expected.path[2] === 'env') return true;
    const actual = entries.find((item) => at(expected.path, item));
    if (!actual) return false;
    if (expected.strings.length) {
      return JSON.stringify(actual.strings) === JSON.stringify(expected.strings);
    }
    const value = (source, line) => source.split('\n')[line].split('=')[1]?.split('#')[0].trim();
    return value(text, actual.from) === value(block, expected.from);
  });
  const launches = list.filter((item) => item.header && item.path[0] === SERVER[0]
    && item.path.length === SERVER.length && writtenIn(list, item.path).server).length;
  return {
    present: launches > 0, env, duplicate: launches > 1, misplaced: launches === 1 && !server,
    current: server && same && env.QUOTEMEM_AUTO === '1',
  };
}

/** `text` without the lines `drop(line, index)` names, and with `block` in the place of line `place`. */
function rewrite(text, drop, place, block) {
  const out = [];
  let cut = false;
  for (const [index, line] of text.split('\n').entries()) {
    if (index === place) out.push(block);
    if (index === place || drop(line, index)) {
      cut = true;
      continue;
    }
    // The empty line that set a block apart goes with it.
    const spare = cut && line.trim() === '' && (out.at(-1) ?? '').trim() === '';
    if (!spare) out.push(line);
    cut = false;
  }
  return out.join('\n');
}

/**
 * The new config.toml text, or a problem. Only statements that QuoteMem wrote are replaced
 * or taken out (writtenIn), with the marks around them; every other line stays as it is.
 * @returns {{text?: string, problem?: string, notes: string[]}}
 */
export function mergeConfig(existing, node, { remove = false, notify = false } = {}) {
  const old = existing ?? '';
  const notes = [];
  const list = statements(old);
  if (list === null) return { problem: 'config.toml is not valid TOML: a string, a list or a table name in it has no end; fix it first', notes };
  const written = writtenIn(list);
  if (!remove && written.own) {
    return { problem: 'config.toml already has its own [mcp_servers.quotemem]; remove it or install the plugin instead', notes };
  }
  if (!remove && list.some(({ path: [top, event] }) => top === 'hooks' && event !== undefined && event !== 'state')) {
    return { problem: 'config.toml defines hooks inline; Codex warns when hooks.json and inline hooks share a layer. Add the QuoteMem hooks to config.toml yourself, or install the plugin instead', notes };
  }
  if (remove && written.own) notes.push('config.toml: its [mcp_servers.quotemem] was not written by QuoteMem, so it is kept');
  const goes = (program) => program !== null && (!remove || startsHere(program, CODEX_SCRIPTS));
  const server = goes(written.server);
  const notifies = goes(written.notify);
  // Codex and the person keep settings of their own in the server's table.
  const replaced = (statement) => at(SERVER, statement) || WRITTEN_KEYS.has(statement.path[SERVER.length]);
  const lines = new Set(list
    .filter((statement) => (server && under(SERVER, statement) && (remove || replaced(statement))) || (notifies && at(['notify'], statement)))
    .flatMap(({ from, to }) => Array.from({ length: to - from }, (_, i) => from + i)));
  const marks = [
    ...(server || !written.server ? [BEGIN, END] : []),
    ...(notifies || !written.notify ? [NOTIFY_BEGIN, NOTIFY_END] : []),
  ];
  const place = !remove && server ? list.find((statement) => statement.header && at(SERVER, statement)).from : null;
  let text = rewrite(old, (line, index) => lines.has(index) || isMark(marks, line), place, mcpBlock(node));
  if (remove) return { text, notes };
  if (place === null) text = `${text.replace(/\n*$/, '')}${text.trim() ? '\n\n' : ''}${mcpBlock(node)}\n`;
  if (notify && !notifies && list.some((statement) => at(['notify'], statement))) {
    notes.push('config.toml already sets notify; the QuoteMem notify program was not added (the hooks do not need it)');
  } else if (notify) text = `${notifyBlock(node)}\n\n${text}`;
  return { text, notes };
}

/** Read settings with an optional UTF-8 mark. Never merge lossy text. */
export function readConfigText(file) {
  let bytes;
  try {
    bytes = fs.readFileSync(file);
  } catch (error) {
    if (error.code === 'ENOENT') return null;
    throw error;
  }
  if (bytes.includes(0) || !isUtf8(bytes)) {
    // Removal can report a possible entry without merging the undecodable settings.
    const holds = /quotemem/i.test(bytes.toString('latin1').replaceAll('\0', ''));
    throw Object.assign(new Error(file + ' is not UTF-8 text. Save it as UTF-8 and try again.'),
      { code: 'EILSEQ', path: file, holds });
  }
  return bytes.toString('utf8').replace(/^\uFEFF/, '');
}

// The file a path names, through any symlinks (a dotfile kept in a dotfiles
// repo stays a link to it).
function realTarget(file) {
  let target = file;
  for (let hops = 0; hops < 32; hops += 1) {
    let link;
    try {
      link = fs.readlinkSync(target);
    } catch {
      return target; // not a link, or missing
    }
    target = path.resolve(path.dirname(target), link);
  }
  return target;
}

/** Where the text a config file had without QuoteMem is kept (writeConfigFile). */
export const backupOf = (file) => `${realTarget(file)}.quotemem.bak`;

/**
 * Replace a config file safely: through symlinks to the real file, keeping
 * its permission bits (a 0600 file holding other servers' keys stays 0600).
 * An old text without QuoteMem in it (`ours(old)` is false) is first copied to
 * `<file>.quotemem.bak` with the same bits, so the backup always holds the
 * file as it was before QuoteMem changed it. A new file gets `mode` (default
 * 0644). A file that holds `text` already is left alone; `text` null deletes it.
 * @returns {{written: boolean, backup: string|null}} `backup`: the copy made now.
 */
function writeConfigFile(file, text, { mode = null, ours = () => false } = {}) {
  if (text === null) {
    removeFile(file);
    return { written: true, backup: null };
  }
  const target = realTarget(file);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  let old = null;
  let bits = mode ?? 0o644;
  try {
    const stat = fs.statSync(target);
    bits = mode ?? (stat.mode & 0o7777);
    old = fs.readFileSync(target);
    if (old.equals(Buffer.from(text)) && (stat.mode & 0o7777) === bits) return { written: false, backup: null };
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  let backup = null;
  if (old !== null && !ours(old.toString('utf8'))) {
    backup = backupOf(target);
    writeFileAtomic(backup, old, { mode: bits & 0o666, busyMs: 2000 });
  }
  // A Windows app reading its settings can hold the target open for up to two seconds.
  writeFileAtomic(target, text, { mode: bits, busyMs: 2000 });
  return { written: true, backup };
}

/**
 * Apply the plan for one tool. Collect failures so every file left behind is named.
 * Only an install writes through a link to a shared config.
 */
export function writeConfigFiles(entries, remove) {
  const done = [];
  const problems = [];
  for (const { file, text, mode, mark, ours } of entries) {
    try {
      if (remove && text !== null) {
        checkParents(file);
        if (fs.lstatSync(file, { throwIfNoEntry: false })?.isSymbolicLink()) {
          problems.push(`Could not remove QuoteMem from ${file} through a link.`);
          continue;
        }
      }
      done.push(writeConfigFile(file, text, {
        mode, ours: ours ?? ((old) => Boolean(mark) && old.includes(mark)),
      }));
    } catch (error) {
      if (!remove && text !== null) throw error;
      problems.push(`Could not remove QuoteMem from ${file} (${error.code ?? 'error'}).`);
    }
  }
  return { done, problems };
}

/**
 * Plan (and with `write`, apply) the install.
 * @returns {{ok: boolean, lines: string[], file: string, kept?: boolean, holds?: boolean}}
 *   `file`: the config.toml it is about, or the file that cannot be read; `kept`: a removal
 *   left what another copy of QuoteMem wrote; `holds`: it found what a QuoteMem wrote.
 */
export function install({ codexHome, node = nodePath(), write = false, remove = false, notify = false }) {
  const lines = [];
  const { hooksFile, configFile } = configFiles(codexHome);
  const hooksText = readConfigText(hooksFile);
  let hooksJson = null;
  if (hooksText !== null && hooksText.trim()) {
    try {
      hooksJson = JSON.parse(hooksText);
    } catch {
      return { ok: false, file: hooksFile, lines: [`${hooksFile} is not valid JSON; fix it first (nothing was changed)`] };
    }
  }
  const configText = readConfigText(configFile);
  const config = mergeConfig(configText, node, { remove, notify });
  if (config.problem) return { ok: false, file: configFile, lines: [`${config.problem} (nothing was changed)`] };
  const hooks = mergeHooks(hooksJson, node, { remove });
  const hooksOut = `${JSON.stringify(hooks, null, 2)}\n`;
  const files = [
    {
      file: hooksFile, old: hooksText, text: hooksOut, what: 'hooks', ours: isOurs,
      empty: Object.keys(hooks.hooks).length === 0 && Object.keys(hooks).length === 1,
      same: JSON.stringify(hooks) === JSON.stringify(hooksJson),
    },
    {
      file: configFile, old: configText, text: config.text, what: 'blocks',
      ours: configHolds, empty: !config.text.trim(),
      same: config.text === configText,
    },
  ];

  lines.push(`${write ? '' : '[dry run] '}${remove ? 'uninstall from' : 'install into'} ${codexHome}`);
  let kept = false;
  let holds = false;
  let changes = files;
  if (remove) {
    const had = files.filter((entry) => entry.old !== null && entry.ours(entry.old));
    holds = had.length > 0;
    // A file that held nothing else goes, unless it was there before QuoteMem.
    for (const entry of had) if (entry.empty && !fs.existsSync(backupOf(entry.file))) entry.text = null;
    for (const entry of had) {
      const stays = entry.text !== null && entry.ours(entry.text);
      kept ||= stays;
      lines.push(`${entry.file}: ${entry.text === null ? `${write ? 'deleted' : 'would be deleted'} (it held only QuoteMem ${entry.what})`
        : stays ? `its QuoteMem ${entry.what} start another QuoteMem, so they are kept` : `QuoteMem ${entry.what} ${write ? 'taken out' : 'would be taken out'}`}`);
    }
    if (had.length === 0) lines.push(`${codexHome} holds nothing QuoteMem wrote; nothing to remove.`);
    lines.push(...config.notes);
    changes = had.filter((entry) => !entry.same);
  } else {
    lines.push(`${hooksFile}: QuoteMem hooks for ${Object.keys(EVENTS).join(', ')}`,
      `${configFile}: [mcp_servers.quotemem] block${notify && config.text.includes(NOTIFY_BEGIN) ? ' and notify program' : ''}`, ...config.notes);
  }
  if (!write) {
    for (const entry of changes) if (entry.text !== null) lines.push('', `--- ${path.basename(entry.file)}`, entry.text.trimEnd());
    if (changes.length > 0) lines.push('', 'Run again with --write to apply.');
    return { ok: true, lines, file: configFile, kept, holds };
  }
  const { done, problems } = writeConfigFiles(changes, remove);
  if (problems.length) return { ok: false, file: configFile, holds, lines: problems };
  for (const { backup } of done) if (backup) lines.push(`backup of the old file: ${backup}`);
  if (!remove) {
    lines.push(
      '',
      'Next:',
      '  1. For a service on this computer nothing is needed: its token file is read. For one elsewhere, set QUOTEMEM_URL and',
      '     QUOTEMEM_TOKEN_FILE (a file holding its token) in the shell that starts codex. Do not export the token itself.',
      '  2. Start codex and run /hooks: review and trust the five QuoteMem hooks. Codex skips untrusted hooks.',
    );
  }
  return { ok: true, lines, file: configFile, kept, holds };
}

function argValue(argv, name) {
  const i = argv.indexOf(name);
  return i >= 0 && i + 1 < argv.length ? argv[i + 1] : null;
}

if (isCommand(import.meta.url) && !await loadEntry('codex/install.mjs', import.meta.url)) {
  const argv = process.argv.slice(2);
  if (argv.includes('--help') || argv.includes('-h')) {
    console.log('usage: node integrations/codex/install.mjs [--write] [--uninstall] [--notify] [--codex-home DIR] [--node PATH]');
    process.exit(0);
  }
  const codexHome = path.resolve(argValue(argv, '--codex-home') ?? process.env.CODEX_HOME ?? path.join(homeDir(), '.codex'));
  const result = install({
    codexHome,
    node: argValue(argv, '--node') ?? nodePath(),
    write: argv.includes('--write'),
    remove: argv.includes('--uninstall'),
    notify: argv.includes('--notify'),
  });
  for (const line of result.lines) (result.ok ? console.log : console.error)(line);
  process.exit(result.ok ? 0 : 2);
}
