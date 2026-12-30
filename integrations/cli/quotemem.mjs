#!/usr/bin/env node
// quotemem: one command for every QuoteMem integration (npm package `quotemem`).
//
//   quotemem setup                      the memory service's model settings, once;
//                                       the service then starts by itself
//   quotemem open                       the memory console (memories, agents) in a window
//   quotemem start                      start the memory service and wait until it serves
//   quotemem status | stop              the memory service on this computer
//   quotemem update [--check] [--json]  look for a release and optionally install it
//   quotemem autostart | uninstall      the desktop app's sign-in item; uninstall the Mac app
//   quotemem install <tool> [--write]   set up one agent (dry run by default)
//   quotemem mcp                        the QuoteMem MCP server (stdio)
//   quotemem hook <agent> <event>       the hook program for one agent
//   quotemem doctor                     check the settings, uvx and the service
//   quotemem doctor --compact           rewrite the stopped store without its free pages
//   quotemem --version | --help
//
//   quotemem serve | check | report | memories | import | export | rebuild | delete-user | repair | bench | cloud ...
//                                       the service's own commands: run as
//                                       `uvx quotemem <command> <args>` (the
//                                       Python package `quotemem`; the desktop
//                                       app's own Python when there is one,
//                                       autostart.mjs serviceLauncher), with the
//                                       settings of ~/.quotemem/service.env;
//                                       memories, repair, delete-user and cloud also
//                                       with the plugins' URL, user and token
//
// Everything runs on this computer. Plugin settings come from QUOTEMEM_*
// variables or ~/.quotemem/env; the service's model settings from
// ~/.quotemem/service.env. Keys and the token are never printed, and never
// taken from the command line.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { removeDirectory, removeFile, writableFolder } from '../core/files.mjs';
import { loadEntry } from '../core/entry.mjs';
import {
  BUNDLE_FILE, DEFAULT_PORT, bundledRuntime, recordedRuntime, resumeService, selectedRelease,
  servicePaths,
} from '../core/autostart.mjs';
import { nodePath } from '../codex/install.mjs';
import { nativeMarkers } from '../core/native.mjs';
import { homeDir } from '../core/proc.mjs';
import { readUpdate, removeReleases } from '../core/release.mjs';
import {
  CLI_CLIENT, cmdSetup, cmdStatus, cmdStop, doctorLines, runServiceCommand, setupInGitBash, startLines, usedLines,
  pluginQueue, serviceHelp, updateLine, waitingLines, waitReason,
} from './service.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const PACKAGE_DIR = path.resolve(here, '..', '..');
const integration = (...parts) => path.join(PACKAGE_DIR, 'integrations', ...parts);
const VERSION = JSON.parse(fs.readFileSync(path.join(PACKAGE_DIR, 'package.json'), 'utf8')).version;

/** Hook programs by agent: [script, the arguments before the event]. */
const HOOKS = {
  'claude-code': [integration('claude-code', 'scripts', 'hook.mjs'), []],
  codex: [integration('codex', 'hook.mjs'), []],
  gemini: [integration('hooks', 'quotemem-hook.mjs'), ['gemini']],
  cursor: [integration('hooks', 'quotemem-hook.mjs'), ['cursor']],
  cline: [integration('hooks', 'quotemem-hook.mjs'), ['cline']],
  goose: [integration('hooks', 'quotemem-hook.mjs'), ['goose']],
  devin: [integration('hooks', 'quotemem-hook.mjs'), ['devin']],
};
const HOOK_ALIASES = { claude: 'claude-code', 'gemini-cli': 'gemini', windsurf: 'devin' };

/** Commands of the Python service, handed to `uvx quotemem` unchanged. */
const SERVICE_COMMANDS = [
  'serve', 'check', 'report', 'memories', 'import', 'export', 'rebuild', 'format',
  'delete-user', 'repair', 'bench', 'cloud', 'forget', 'compact', 'phone', 'place',
  'settings', 'remove-kept', 'sample',
];
/** Where `quotemem serve` listens unless told otherwise (the service's DEFAULT_PORT). */
const SERVICE_PORT = String(DEFAULT_PORT);
/** How long a SIGINT may take to reach the service on its own before it is passed on. */
const SIGINT_GRACE_MS = 500;

function serviceSpec(command, release) {
  return `quotemem${command === 'bench' ? '[bench]' : ''}==${release}`;
}

const USAGE = `quotemem ${VERSION}: auditable long-term memory for agents

QuoteMem runs on your computer: the agents' plugins share one memory service
(\`quotemem serve\`). Run \`quotemem setup\` once; after that the service
starts by itself whenever an agent needs it, and keeps running for all of them.

  quotemem setup                      give the memory service its models, keys,
                                      thinking and review, once
  quotemem setup --ui                 the same in a window (the desktop app's setup page)
  quotemem sample                     open demo mode in a separate folder, no key needed
  quotemem sample clear               clear demo data and its local model
  quotemem open                       see and manage your memories: the memory
                                      console, in a window (starts the service
                                      first when it is not running)
  quotemem start                      start the memory service now and wait until
                                      it serves (the desktop app does at sign-in)
  quotemem status                     is the memory service running? pid, URL, log
  quotemem update [--check] [--json]  update QuoteMem or just check for a new version
  quotemem stop                       stop plugin workers and the memory service
                                      (use quotemem start to resume)
  quotemem autostart on|off|status    start the desktop app when you sign in
  quotemem uninstall                  remove downloaded releases and the desktop app
                                      (with npm, also show how to remove the package)

plugin commands:
  quotemem install <tool> [--write]   set up one agent; a dry run unless --write
  quotemem install <tool> --remove [--write]   take QuoteMem out of it again
  quotemem mcp                        run the QuoteMem MCP server (stdio)
  quotemem hook <agent> <event>       run the hook program (agents: ${Object.keys(HOOKS).join(', ')})
  quotemem doctor                     check the settings, the token, uvx and the service
  quotemem doctor --delete-album NAME --yes  delete one set-aside album after recovery
  quotemem doctor --compact           rewrite the stopped store without the free pages that
                                      may keep deleted words (stop the service first)
  quotemem --version

service commands (run as \`uvx quotemem <command> ...\` with the settings of
~/.quotemem/service.env; they need uv):
  quotemem serve [options]            run the memory service on 127.0.0.1:${SERVICE_PORT} by hand
                                      (data: ~/.local/share/quotemem)
  quotemem check                      check its configuration and probe the model providers
  quotemem format [--data-dir DIR] [--json] [--undo]  inspect or undo a pending upgrade
  quotemem report [--out FILE]        write a file about what the service did and what
                                      failed, to attach to a GitHub issue yourself: no
                                      memories, names, keys or paths. An issue is public
  quotemem memories [--user U] [--status S] [--json | --html FILE]
                                      list what is remembered (read-only): status,
                                      statement, dates and quotes; --html FILE
                                      writes a local read-only page. The user is
                                      the agents' (QUOTEMEM_USER_ID below)
                                      unless --user is given
  quotemem import <tool> [--range 30d|90d|all|new] [--since DAY] [--until DAY]
                                      bring a tool's past conversations into memory
                                      (claude-code, codex, cursor): a preview of the
                                      last 30 days first; nothing is sent until you
                                      confirm. \`quotemem import status\` shows imports
  quotemem import sample              another name for \`quotemem sample\`
  quotemem import FILE                bring in a chat file (JSON, JSON Lines, CSV or ZIP)
  quotemem forget ...                 forget selected memories or a conversation
  quotemem place list | build | install | remove
                                      Parallel City places (\`quotemem place --help\`)
  quotemem place model status | build | list | ...
                                      3D models of places from your own photos
  quotemem phone on | off | status    connect a phone on a private network
  quotemem settings [set | clear]     show or change the settings, also while the service runs
  quotemem remove-kept                show the hidden privacy data, or remove it for good
  quotemem export | rebuild | delete-user | repair | compact
                                      store maintenance; \`quotemem <command> --help\`
  quotemem bench ...                  the benchmark tools
  quotemem cloud ...                  the encrypted cloud copy (see quotemem cloud --help)

The plugins use the service on this computer, http://127.0.0.1:${SERVICE_PORT}, unless
QUOTEMEM_URL says otherwise.
The token is read from a file, never needed in the environment: a service on
this computer is reached with its own token, another one with the file
QUOTEMEM_TOKEN_FILE names. QUOTEMEM_USER_ID defaults to the name \`quotemem setup\`
saved, else your OS user name, so every agent shares one memory. The commands that ask
the service (memories, import, forget, phone, place, settings, remove-kept, cloud,
repair, delete-user) reach it the same way, also with the settings of
~/.quotemem/env.
Run \`quotemem install --help\` for the tools.
`;

/** The options of a command: `flags` stand alone, `values` take one (never a key), `either` may. */
const INSTALL_OPTIONS = { flags: ['write', 'remove', 'all', 'detect', 'json', 'yes'], values: ['codex-home', 'dir', 'project', 'node'], either: ['import-history'] };
const SETUP_OPTIONS = {
  flags: ['yes', 'local-embeddings', 'no-check'],
  values: ['preset', 'chat-url', 'chat-model', 'chat-structured-output', 'chat-reasoning', 'chat-model-pattern', 'embed-url', 'embed-model', 'review', 'user'],
  either: [],
};

/** The options and the other words of `argv`; `problem`: the first word the command does not know. */
function parseArgs(argv, { flags: alone, values, either }) {
  const flags = {};
  const rest = [];
  let problem = null;
  for (let i = 0; i < argv.length; i += 1) {
    const [, name, value] = /^--([^=]+)(?:=([\s\S]*))?$/.exec(argv[i]) ?? [];
    if (argv[i] === '-h' || (name === 'help' && value === undefined)) flags.help = true;
    else if (name === undefined && !argv[i].startsWith('-')) rest.push(argv[i]);
    else if (value === undefined && [...alone, ...either].includes(name)) flags[name] = true;
    else if (value !== undefined && [...values, ...either].includes(name)) flags[name] = value;
    else if (values.includes(name) && i + 1 < argv.length && !argv[i + 1].startsWith('--')) flags[name] = argv[++i];
    // A value may be a key, which is never shown.
    else problem ??= values.includes(name) ? `--${name} needs a value` : `unknown option ${name === undefined ? argv[i] : `--${name}`}`;
  }
  return { flags, rest, problem };
}

/** Say why `command` did nothing, and where its options are; its exit code. */
function misused(command, problem) {
  process.stderr.write(`quotemem ${command}: ${problem} (nothing was done). \`quotemem ${command} --help\` shows how it is used.\n`);
  return 2;
}

const STATUS_USAGE = `usage: quotemem status

Says whether the memory service runs, its address, process and log, and the
settings it uses. Exit code: 0 while it serves, 1 otherwise.
`;
const STOP_USAGE = `usage: quotemem stop

Stops the plugins' background programs and the memory service. No agent starts
it again until \`quotemem start\`.
`;
const UPDATE_USAGE = `usage: quotemem update [--check] [--json]

Look for a newer release and switch to it when the memory service is idle.
You can check and update with automatic updates off. The setting stays off.
An older managed service without an idle check restarts immediately.
  --check   only look for a new version
  --json    print the update state as JSON
`;
const DOCTOR_USAGE = `usage: quotemem doctor
       quotemem doctor --compact
       quotemem doctor --delete-album NAME --yes

Checks the settings, the token, uvx and the service; no key or token is shown.
Exit code: 0 when nothing failed, 1 otherwise.
  --compact       rewrite the stopped store without the free pages that may keep
                  deleted words
  --delete-album  delete one set-aside album that doctor lists
`;

/** The exit code after `--help` (0) or a word the command does not know (2); null: run it. */
function usageOnly(command, argv, usage, known = () => false) {
  if (argv.includes('--help') || argv.includes('-h')) {
    process.stdout.write(usage);
    return 0;
  }
  const word = argv.find((arg) => !known(arg));
  return word === undefined ? null : misused(command, `unknown option ${word}`);
}

async function cmdUpdate(argv) {
  const { flags, rest, problem } = parseArgs(argv, {
    flags: ['check', 'json'], values: [], either: [],
  });
  if (flags.help) return usageOnly('update', argv, UPDATE_USAGE);
  if (problem || rest.length) return misused('update', problem ?? 'it takes no other words');
  const { runUpdate } = await import('../core/update.mjs');
  let state;
  let code = 0;
  try {
    state = await runUpdate({ check: Boolean(flags.check) });
    if (state.state === 'failed' && !flags.check) code = 1;
  } catch (error) {
    // Registry and launcher errors can contain credentials.
    state = readUpdate(servicePaths().dir);
    process.stderr.write(error?.code === 'network'
      ? 'Could not check for updates. Try again later.\n'
      : 'QuoteMem could not finish the update. Run `quotemem doctor`.\n');
    code = 1;
  }
  process.stdout.write(`${flags.json ? JSON.stringify(state) : updateLine(state)}\n`);
  return code;
}

async function cmdInstall(argv) {
  const { flags, rest, problem } = parseArgs(argv, INSTALL_OPTIONS);
  const { install, toolList, toolOf, detectApps, removeConnected } = await import('./install.mjs');
  if (!flags.help) {
    if (problem) return misused('install', problem);
    if (rest.length > 1) return misused('install', `it sets up one tool at a time, not ${rest.join(' and ')}`);
    if (rest.length > 0 && flags.all) return misused('install', '--all is for every tool; leave it out to name one');
  }
  const node = flags.node ?? nodePath();
  if (flags.detect && !flags.help) {
    const found = detectApps({ node });
    if (flags.json) process.stdout.write(`${JSON.stringify(found, null, 2)}\n`);
    else if (found.apps.length === 0) process.stdout.write('No desktop app with MCP settings was found (WorkBuddy, Claude Desktop, Cherry Studio, Cursor).\n');
    else process.stdout.write(`${found.apps.map((a) => `${a.name.padEnd(15)} ${a.file ?? a.dir}${a.connected ? ' (connected)' : ''}${a.problem ? ` (${a.problem})` : ''}`).join('\n')}\n`);
    return 0;
  }
  if (flags.remove && flags.all && !flags.help) {
    const result = removeConnected({
      write: Boolean(flags.write), project: flags.project, dir: flags.dir,
      codexHome: flags['codex-home'],
    });
    (result.ok ? process.stdout : process.stderr).write(`${result.lines.join('\n')}\n`);
    if (result.ok && flags.write) await removeReleases(servicePaths().dir);
    return result.ok ? 0 : 1;
  }
  if (flags.help || rest.length === 0) {
    process.stdout.write([
      'usage: quotemem install <tool> [--write] [--remove]',
      '       quotemem install --detect [--json]      the desktop apps found, with the entry each would get',
      '       quotemem install --remove --all [--write] [--project DIR] [--dir DIR]',
      '                       [--codex-home DIR]   check recorded, usual and named folders',
      '',
      'Prints what it would do; --write writes the files. The token is never written.',
      '--remove takes out the entries this QuoteMem wrote for the tool. If the tool installed',
      'the plugin itself, it says how to remove it there. --remove --write also clears the',
      'downloaded releases shared by all tools. Your memories and settings stay.',
      'Options: --project DIR (Devin, Continue; default .), --codex-home DIR (Codex),',
      '         --dir DIR (Cline hooks folder), --node PATH (default: this node),',
      '         --import-history[=1m|3m|all|FROM..TO] (Claude Code, Codex, Cursor: also import',
      '         that much of its past conversations; without it a terminal is asked)',
      '',
      'tools:',
      ...toolList(),
      '',
    ].join('\n'));
    return rest.length === 0 && !flags.help ? 2 : 0;
  }
  if (!toolOf(rest[0])) {
    process.stderr.write(`quotemem: unknown tool ${JSON.stringify(rest[0])}\ntools:\n${toolList().join('\n')}\n`);
    return 2;
  }
  const result = install(rest[0], {
    write: Boolean(flags.write),
    node,
    project: path.resolve(flags.project ?? process.cwd()),
    args: flags,
  });
  (result.ok ? process.stdout : process.stderr).write(`${result.lines.join('\n')}\n`);
  if (!result.ok) return 1;
  if (flags.write && flags.remove) await removeReleases(servicePaths().dir);
  if (flags.write && !flags.remove) {
    if (result.installed && !resumeService(process.env, bundledRuntime())) {
      process.stderr.write('QuoteMem is being stopped or this desktop copy was removed. Run the install again from a working copy.\n');
      return 1;
    }
    // Once per newly connected tool: how much past history to import (default 1 month).
    const { offerImport } = await import('./import-offer.mjs');
    const { imported, code } = await offerImport(toolOf(rest[0]), flags, {
      dir: path.join(homeDir(), '.quotemem'),
      interactive: Boolean(process.stdin.isTTY && process.stdout.isTTY),
      ask: askLine,
      run: (args) => cmdService('import', args),
      write: (line) => process.stdout.write(`${line}\n`),
    });
    // The tool is set up either way; a failed import says so and can run again later.
    if (imported && code !== 0) process.stderr.write(`quotemem: the import did not finish (exit ${code}); \`quotemem import ${toolOf(rest[0])}\` runs it again\n`);
    return 0;
  }
  return 0;
}

/** One answer typed on the terminal. */
async function askLine(question) {
  const readline = await import('node:readline');
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  try {
    return await new Promise((resolve) => rl.question(question, resolve));
  } finally {
    rl.close();
  }
}

async function cmdMcp(argv) {
  process.argv = [process.argv[0], integration('dsh', 'server.mjs'), ...argv];
  await import(pathToFileURL(integration('dsh', 'server.mjs')).href);
}


async function cmdHook(argv) {
  const name = String(argv[0] ?? '').toLowerCase();
  const agent = HOOK_ALIASES[name] ?? name;
  if (!Object.hasOwn(HOOKS, agent) || argv.length < 2 || argv.includes('--help')) {
    const out = argv.includes('--help') ? process.stdout : process.stderr;
    out.write(`usage: quotemem hook <agent> <event> < payload.json\nagents: ${Object.keys(HOOKS).join(', ')}\n`);
    return argv.includes('--help') ? 0 : 2;
  }
  const [script, prefix] = HOOKS[agent];
  // Each hook program reads its own argv and runs when it is the main script.
  process.argv = [process.argv[0], script, ...prefix, ...argv.slice(1)];
  await import(pathToFileURL(script).href);
  return null;
}

/** The first executable named `names` on PATH, or null. */
function findOnPath(names, env = process.env) {
  const dirs = String(env.PATH ?? env.Path ?? '').split(path.delimiter).filter(Boolean);
  for (const dir of dirs) {
    for (const name of names) {
      const file = path.join(dir, name);
      try {
        if (!fs.statSync(file).isFile()) continue;
        fs.accessSync(file, fs.constants.X_OK);
        return file;
      } catch {
        // not here
      }
    }
  }
  return null;
}

function uvxPath(env = process.env) {
  return findOnPath(process.platform === 'win32' ? ['uvx.exe', 'uvx'] : ['uvx'], env);
}

/**
 * The user the plugins store under (QUOTEMEM_USER_ID, also from
 * ~/.quotemem/env, else the OS user name), so `quotemem memories` lists the
 * memories the agents saved; the service's default user is the same one.
 * `problem` says why that user is not known.
 */
async function pluginUser() {
  const config = pathToFileURL(integration('core', 'config.mjs'));
  const { hostEnv, resolveUser } = await import(config.href);
  const { env, problem } = hostEnv(process.env);
  return { userId: resolveUser(env).userId, problem };
}

async function cmdService(command, argv) {
  if (command === 'import' && argv[0] === 'sample') return cmdService('sample', argv.slice(1));
  // Only serve starts a service. Other commands use this package's Python release.
  // clientEnvironment supplies the URL and token for calls to the service.
  // A preview of `quotemem import <tool>` reads for the plugins' user too.
  const { serviceEnvProblem } = await import(pathToFileURL(integration('core', 'autostart.mjs')).href);
  // A report must come out whatever is wrong here.
  const unread = ['report', 'sample'].includes(command) ? null : serviceEnvProblem(process.env);
  if (unread) {
    process.stderr.write(`quotemem ${command}: ${unread}\n`);
    return 1;
  }
  const imports = command === 'import' && ['claude-code', 'codex', 'cursor'].includes(argv[0]);
  if ((command === 'memories' || imports) && !argv.some((arg) => arg === '--user' || arg.startsWith('--user='))) {
    const { userId, problem } = await pluginUser();
    if (problem) {
      process.stderr.write(`quotemem ${command}: ${problem}\n`);
      return 1;
    }
    argv = [...argv, '--user', userId];
  }
  const release = command === 'serve' ? selectedRelease(servicePaths().dir) : VERSION;
  const { child, launcher } = await runServiceCommand(command, argv, { release });
  if (!child) {
    const spec = serviceSpec(command, release);
    process.stderr.write(`quotemem: \`quotemem ${command}\` runs the Python service through uvx, `
      + 'which is not on PATH; install uv (https://docs.astral.sh/uv/) or run '
      + `\`pipx run --spec '${spec}' quotemem ${command}\`\n`);
    return 127;
  }
  const alive = () => child.exitCode === null && child.signalCode === null;
  const passOn = (signal) => () => { if (alive()) child.kill(signal); };
  // Ctrl-C reaches the service directly (same process group), so a SIGINT is
  // passed on only when the service is still running after a short grace: a
  // SIGINT sent to this process alone (kill -INT, a supervisor) then reaches it
  // too. It is passed on at most once.
  let sigintTimer = null;
  const onSigint = () => {
    if (sigintTimer !== null || !alive()) return;
    sigintTimer = setTimeout(passOn('SIGINT'), SIGINT_GRACE_MS);
  };
  // The Windows console delivers Ctrl+C and Ctrl+Break to the service directly.
  // Node's child.kill on Windows would terminate it before its drain.
  const consoleSignal = () => {};
  const handlers = process.platform === 'win32'
    ? { SIGINT: consoleSignal, SIGBREAK: consoleSignal, SIGTERM: passOn('SIGTERM') }
    : { SIGINT: onSigint, SIGTERM: passOn('SIGTERM'), SIGHUP: passOn('SIGHUP') };
  for (const [signal, handler] of Object.entries(handlers)) process.on(signal, handler);
  const [code, signal] = await new Promise((resolve) => {
    child.on('error', (error) => {
      process.stderr.write(`quotemem: could not start ${launcher.kind === 'uvx' ? 'uvx' : `the QuoteMem app's Python (${launcher.command})`} (${error.code ?? error.name})\n`);
      resolve([127, null]);
    });
    child.on('exit', (exitCode, exitSignal) => resolve([exitCode, exitSignal]));
  });
  clearTimeout(sigintTimer);
  for (const [name, handler] of Object.entries(handlers)) process.off(name, handler);
  if (signal) {
    process.kill(process.pid, signal);
    return 128 + (os.constants.signals[signal] ?? 0);
  }
  if (code === 0 && command === 'delete-user' && !serviceHelp(argv)) {
    const { dropKeptEverywhere } = await import('../core/history-kept.mjs');
    const left = dropKeptEverywhere(path.join(homeDir(), '.quotemem'), process.env);
    for (const file of left) process.stderr.write(`Could not clear plugin history: ${file}\n`);
    if (left.length) return 1;
  }
  return code ?? 1;
}

function deleteAlbum(local, args) {
  const [flag, name, confirmation] = args;
  if (!local?.dataDir || flag !== '--delete-album' || !/^photos-set-aside-[a-z0-9_]{8}$/.test(name)
      || args.length !== 3 || confirmation !== '--yes') {
    process.stderr.write('Deletion cannot be undone. To confirm, run quotemem doctor --delete-album NAME --yes for one local album listed by doctor.\n');
    return 2;
  }
  const dir = path.join(local.dataDir, 'console');
  const saved = path.join(dir, name);
  const parts = new Set(['photos.sqlite3', 'photos.sqlite3-wal', 'photos.sqlite3-shm', 'photos.sqlite3-journal']);
  const kept = (why) => {
    process.stderr.write(`quotemem: ${why} Nothing was deleted.\n`);
    return 1;
  };
  const found = [dir, saved].map((at) => fs.lstatSync(at, { throwIfNoEntry: false }));
  if (!found.every(Boolean)) return kept(`${dir} holds no set-aside album ${name}. \`quotemem doctor\` lists the ones it holds.`);
  if (!found.every((entry) => entry.isDirectory())) return kept(`${saved} is not a folder of its own, or ${dir} is not.`);
  const files = fs.readdirSync(saved, { withFileTypes: true });
  if (files.some((file) => !parts.has(file.name) || !file.isFile())) return kept(`${saved} holds a file that is not of an album. Look into the folder first.`);
  for (const file of files) removeFile(path.join(saved, file.name));
  removeDirectory(saved);
  process.stdout.write(`Deleted the set-aside album ${saved}.\n`);
  return 0;
}

async function cmdDoctor(args) {
  const { envFilePath, hostEnv, parseEnvFile } = await import(pathToFileURL(integration('hooks', 'env.mjs')).href);
  const { resolveSettings } = await import(pathToFileURL(integration('core', 'config.mjs')).href);
  const { serviceTokenFile } = await import(pathToFileURL(integration('core', 'token.mjs')).href);
  const { readServiceEnv } = await import(pathToFileURL(integration('core', 'autostart.mjs')).href);
  const { env, problem: fileProblem } = hostEnv(process.env);
  const settings = resolveSettings({}, env, { client: CLI_CLIENT, version: VERSION });
  if (args.includes('--delete-album')) return deleteAlbum(settings.localService, args);
  const lines = [];
  let ok = true;
  const line = (good, text) => {
    if (good === false) ok = false;
    lines.push(`${good === false ? 'FAIL' : good === null ? 'note' : ' ok '}  ${text}`);
  };
  const [major, minor] = process.versions.node.split('.').map(Number);
  line(major > 20 || (major === 20 && minor >= 3), `node ${process.versions.node} (needs 20.3 or later)`);
  line(true, `quotemem ${VERSION} at ${PACKAGE_DIR}`);
  const versions = adapterVersions();
  const odd = versions.filter(([, v]) => v !== VERSION);
  line(odd.length === 0, odd.length === 0 ? `all ${versions.length} adapter manifests are ${VERSION}` : `adapter versions differ: ${odd.map(([n, v]) => `${n} ${v}`).join(', ')}`);
  line(!settings.problem || !/URL/.test(settings.problem), `service URL ${settings.url ?? `(invalid): ${settings.problem}`}`);
  const pending = !settings.token && settings.localService?.autostart;
  const fromServiceEnv = settings.localService?.configured && Boolean(readServiceEnv(env)?.QUOTEMEM_TOKEN || readServiceEnv(env)?.QUOTEMEM_HTTP_AUTH_SECRET);
  const tokenFrom = process.env.QUOTEMEM_TOKEN || process.env.QUOTEMEM_HTTP_AUTH_SECRET
    ? 'the environment'
    : settings.tokenSource === 'service'
      ? (fromServiceEnv ? `the service's settings (${settings.localService.envFile})` : `the service's own token file (${serviceTokenFile(env, settings.localService)})`)
    : settings.tokenSource === 'file' || process.env.QUOTEMEM_TOKEN_FILE ? 'the file QUOTEMEM_TOKEN_FILE names'
    : '~/.quotemem/env';
  if (!settings.url) line(null, 'the token is looked for once the service URL is valid');
  else line(settings.token ? true : pending ? null : false, settings.token
    ? `token found in ${tokenFrom} (not shown)`
    : pending ? 'no token yet: the memory service creates it on its first start, and the plugins read it'
      : `no token: ${settings.problem && /TOKEN_FILE/.test(settings.problem) && !/another computer/.test(settings.problem) ? settings.problem
        : settings.localService ? 'run `quotemem setup` once (the service then starts by itself, and the plugins read its token), or start `quotemem serve` on this computer'
          : 'for a service on another computer, set QUOTEMEM_TOKEN_FILE to a private file that holds its token'}`);
  if (process.env.QUOTEMEM_TOKEN || process.env.QUOTEMEM_HTTP_AUTH_SECRET) {
    line(null, 'the token is exported in this shell: an agent started from it hands it to its own shell tool, where the model can print it; unset it, and leave the token in its file');
  }
  const setup = await doctorLines(env, settings);
  for (const [good, text] of setup) line(good, text);
  const refused = setup.some(([, , code]) => code === 'schema_mismatch');
  const data = settings.localService?.dataDir;
  if (data && !refused) {
    const state = path.join(data, 'rebuild', 'state.json');
    if (fs.existsSync(state)) {
      try {
        const missed = JSON.parse(fs.readFileSync(state, 'utf8')).missed_people;
        if (missed?.length) {
          const noun = missed.length === 1 ? 'decision' : 'decisions';
          line(null, `Rebuild could not apply ${missed.length} person ${noun}.`);
          await cmdService('memories', ['--data-dir', data, '--missed-people']);
        }
      } catch {
        line(false, 'Could not read the result of the last rebuild.');
      }
    }
  }
  const ownerNote = { os: ' (the OS user name, the default in every agent; `npx quotemem setup` saves a name)', default: ' (no OS user name was found; `npx quotemem setup` saves a name)', setup: ' (saved by `npx quotemem setup`)' };
  line(!fileProblem, fileProblem ?? `memory owner (QUOTEMEM_USER_ID): ${settings.userId}${ownerNote[settings.userSource] ?? ''}`);
  line(null, 'Claude Code plugin options override the URL, token and memory name when set.');
  for (const warning of settings.warnings) line(null, warning);
  const installs = (await import('./install.mjs')).inspectInstalls(settings);
  for (const [good, text] of installs.lines) line(good, text);
  const app = appRuntimeLine(env);
  if (app) line(true, app);
  const uvx = uvxPath(env);
  if (uvx || !app) {
    line(uvx ? true : null, uvx
      ? `uvx at ${uvx} (runs \`quotemem serve\` and the other service commands${app ? ' the app does not' : ''})`
      : 'uvx not on PATH: `quotemem serve` and the other service commands need uv (https://docs.astral.sh/uv/); a service started another way is not affected');
  }
  const folders = await import(pathToFileURL(integration('core', 'folders.mjs')).href);
  let used = [];
  let said = null;
  if (settings.url && !refused) {
    const http = await import(pathToFileURL(path.join(here, '..', 'core', 'http.mjs')).href);
    // A service on this computer is reached at one address (`localhost` is 127.0.0.1).
    const base = http.onThisComputer(settings.url) ? http.pinnedUrl(settings.url) : settings.url;
    const health = await probe(`${base}/health`, { method: 'GET' });
    const down = settings.localService?.autostart
      ? `service not running at ${settings.url} (${health.error}); a plugin starts it when an agent needs it, or start it with \`${startHint(settings.url)}\``
      : `service unreachable at ${settings.url} (${health.error}); start it with \`${startHint(settings.url)}\`${settings.localService ? ', or run `quotemem setup` once so it starts by itself' : ''}`;
    // A service on this computer gets the token only once the program on its
    // port proved it holds it (the plugins' own check), at the address it checked.
    // GET /agent/status needs the token and touches no memory; it goes on the
    // connection the check proved.
    const checked = health.status && settings.token ? await http.checkedGet(settings, '/agent/status') : null;
    // A program that takes the connection and says nothing holds the port too.
    const heard = health.status || health.error !== 'ECONNREFUSED';
    const verdict = checked?.verdict ?? (heard && http.onThisComputer(settings.url)
      ? await http.checkListener(settings) : { ok: true });
    const listener = verdict.refused ? { ok: true } : verdict;
    if (listener.ok) line(health.status >= 200 && health.status < 300 ? true : settings.localService?.autostart ? null : false, health.status ? `service answers /health with ${health.status}` : down);
    if (!listener.ok) {
      const { describeRefusal } = await import(pathToFileURL(path.join(here, '..', 'core', 'listener.mjs')).href);
      line(false, await describeRefusal(settings, listener, { env }));
    } else if (health.status && settings.token) {
      const auth = { status: checked.status, error: checked.error };
      if (auth.status === 401 && settings.localService) {
        // Two people signed in at once share one port: the first one's service refuses the second one's token.
        const { portOwner, userPort } = await import(pathToFileURL(path.join(here, '..', 'core', 'proc.mjs')).href);
        const owner = portOwner(settings.localService.port);
        line(false,
          `the service refused the token: it must equal the service's `
            + `own (its <data-dir>/token), or the service at ${settings.url} is `
            + `another user's QuoteMem `
            + `on this computer${owner && !owner.mine
              ? ` (it runs as ${owner.owner})` : ''} `
            + `(two people signed in at once). Then give this user a port `
            + `of its own: QUOTEMEM_URL=http://127.0.0.1:${userPort(env)} `
            + `in ~/.quotemem/env (its plugins then start its own service there)`);
      } else if (auth.status === 401) line(false, 'the service refused the token (it must equal the service\'s token: the QUOTEMEM_TOKEN it was started with, or its <data-dir>/token)');
      else if (auth.status >= 200 && auth.status < 300) {
        line(true, 'the service accepts the token');
        const waits = waitReason(checked.data);
        if (waits) line(false, `the service does not serve yet. ${waits}`);
        if (checked.data?.multi_user === false
            && folders.asksForMoreUsers(settings.stateDir, env, settings.url)) {
          line(null, 'The service keeps one user, and OpenClaw asked it for one per sender '
            + '(userScope sender), which it cannot save. Set QUOTEMEM_MULTI_USER=1 on the '
            + 'service and restart it, or set userScope to owner in OpenClaw.');
        }
        said = checked.data;
        if (said?.store?.move_notice) line(null, said.store.move_notice);
        used = usedLines(said);
        for (const text of waitingLines(checked.data)) line(null, text);
        for (const [good, text] of scrubLines(checked.body)) line(good, text);
      }
      else line(null, `could not check the token (/agent/status answered ${auth.status || auth.error})`);
    }
  }
  const disk = folders.diskProblem(said, settings.stateDir, env);
  if (disk) line(false, disk);
  const queued = pluginQueue(settings, env, said);
  if (queued) line(null, queued);
  const paths = servicePaths(env);
  for (const text of used.length ? used : startLines(readServiceEnv(env), paths.envFile)) line(null, text);
  const seen = stateFolders(env, envFilePath, parseEnvFile, installs);
  for (const [good, text] of seen.lines) line(good, text);
  // Markers in ~/.quotemem and in every state folder seen, whatever this shell sets.
  const native = [...new Set(seen.dirs.flatMap((dir) => nativeMarkers({ ...env, QUOTEMEM_STATE_DIR: dir ?? '' })))].sort();
  if (native.length > 0) line(true, `agents seen with their own adapter: ${native.join(', ')}`);
  process.stdout.write(`${lines.join('\n')}\n`);
  return ok ? 0 : 1;
}

/**
 * The doctor's line about the QuoteMem desktop app's runtime, when it runs
 * the service (this package runs from the app, or ~/.quotemem/runtime.json
 * records the app of this release), with what the app's bundle.json says
 * (its versions and the digests of the package files it holds); else null.
 */
function appRuntimeLine(env) {
  const app = bundledRuntime();
  const recorded = app ? null : recordedRuntime(env, { release: VERSION });
  if (!app && !recorded) return null;
  const python = app?.python ?? recorded.python;
  let about = '';
  if (app) {
    try {
      const bundle = JSON.parse(fs.readFileSync(path.join(app.root, BUNDLE_FILE), 'utf8'));
      const fields = Object.entries(bundle && typeof bundle === 'object' ? bundle : {})
        .filter(([, value]) => ['string', 'number'].includes(typeof value))
        .slice(0, 12)
        .map(([name, value]) => `${name} ${String(value).slice(0, 80)}`);
      if (fields.length > 0) about = `; ${BUNDLE_FILE}: ${fields.join(', ')}`;
    } catch {
      about = `; ${BUNDLE_FILE} could not be read`;
    }
  }
  return `the QuoteMem app's Python at ${python} runs \`quotemem serve\` and the other service commands (${app ? 'this package runs from the app' : `recorded in ${recorded.file}`})${about}`;
}

/** What /agent/status says of the background scrub and of the store's freed pages. */
function scrubLines(body) {
  let scrub = null;
  try { scrub = JSON.parse(String(body ?? '')).store?.records_scrub ?? null; } catch { /* none */ }
  if (!scrub) return [];
  const out = [];
  if (scrub.pending_scopes > 0) out.push([null, `the records of earlier forgets are still being deleted in the background for ${scrub.pending_scopes} user(s)${scrub.last_error ? ` (last error: ${scrub.last_error}; tried again later)` : ''}`]);
  if (scrub.compact_advised) out.push([null, 'this store holds forgets an earlier version made: pages it freed may still keep their words; stop the service (`quotemem stop`) and run `quotemem doctor --compact` to rewrite the store without them']);
  return out;
}

/**
 * Where the hooks and the MCP servers keep their state. The hooks read
 * QUOTEMEM_STATE_DIR from ~/.quotemem/env (QUOTEMEM_ENV_FILE); an MCP server
 * given another one in its agent's config keeps the forgets it is asked for
 * and finds the hooks' unsent turns less surely.
 * @returns {{lines: Array<[boolean|null, string]>, dirs: Array<string|null>}}
 *   `dirs`: the state folders seen (null: none set).
 */
function stateFolders(env, envFilePath, parseEnvFile, { servers, lines: findings }) {
  const home = homeDir(env);
  const key = (dir) => dir
    ? writableFolder(path.resolve(home, String(dir).replace(/^~(?=$|[\\/])/, home)))
    : null;
  const read = (file) => {
    try { return fs.readFileSync(file, 'utf8'); } catch { return null; }
  };
  const envFile = envFilePath(process.env);
  const fromFile = parseEnvFile(read(envFile) ?? '').QUOTEMEM_STATE_DIR?.trim() || null;
  const fromShell = process.env.QUOTEMEM_STATE_DIR?.trim() || null;
  const hooks = key(fromFile);
  const lines = [];
  const hooksAt = fromFile ? `in ${fromFile}` : 'in their own folders (~/.quotemem/<agent> and the plugins\' data folders)';
  let differs = false;
  for (const [file, value, repair] of servers) {
    if (key(value) === hooks) continue;
    differs = true;
    lines.push([false, `the QuoteMem MCP server in ${file} keeps its state in ${value}, `
      + `the hooks ${hooksAt}: set QUOTEMEM_STATE_DIR only in ${envFile}, then ${repair}`]);
  }
  if (fromShell && key(fromShell) !== hooks) {
    differs = true;
    lines.push([null, `QUOTEMEM_STATE_DIR is set in this shell (${fromShell}), not in ${envFile}: an agent or MCP server started elsewhere keeps its state ${hooksAt}. Set it only in ${envFile}`]);
  }
  if (!differs) {
    lines.push([fromFile && !findings.length ? true : null, fromFile
      ? `state folder ${fromFile} (QUOTEMEM_STATE_DIR in ${envFile})`
      : `state folders: each agent's own. Set QUOTEMEM_STATE_DIR only in ${envFile}`]);
  }
  return { lines, dirs: [...new Set([null, fromFile, fromShell, ...servers.map(([, value]) => value)])] };
}

/** The command that starts a service at `url`: `quotemem serve`, with --port when it is not the default. */
function startHint(url) {
  let port = '';
  try {
    const parsed = new URL(url);
    port = parsed.port || (parsed.protocol === 'https:' ? '443' : '80');
  } catch {
    return 'quotemem serve';
  }
  return port === SERVICE_PORT ? 'quotemem serve' : `quotemem serve --port ${port}`;
}

async function probe(url, init) {
  try {
    const res = await fetch(url, { ...init, signal: AbortSignal.timeout(3000) });
    await res.arrayBuffer().catch(() => null);
    return { status: res.status };
  } catch (error) {
    return { status: 0, error: error?.cause?.code ?? error?.name ?? 'error' };
  }
}

function adapterVersions() {
  const read = (file, pick) => {
    try {
      return pick(fs.readFileSync(integration(...file), 'utf8'));
    } catch {
      return 'missing';
    }
  };
  const fromJson = (text) => JSON.parse(text).version;
  return [
    ['claude-code', read(['claude-code', '.claude-plugin', 'plugin.json'], fromJson)],
    ['codex', read(['codex', '.codex-plugin', 'plugin.json'], fromJson)],
    ['gemini-cli', read(['gemini-cli', 'gemini-extension.json'], fromJson)],
    ['opencode', read(['opencode', 'package.json'], fromJson)],
    ['openclaw', read(['openclaw', 'package.json'], fromJson)],
    ['goose', read(['goose', 'quotemem', 'plugin.json'], fromJson)],
    ['mcp server', read(['dsh', 'server.mjs'], (text) => /const SERVER_VERSION = '([^']+)'/.exec(text)?.[1])],
  ];
}

async function main() {
  const [command, ...argv] = process.argv.slice(2);
  switch (command) {
    case 'update': return cmdUpdate(argv);
    case 'install': return cmdInstall(argv);
    case 'mcp': return cmdMcp(argv).then(() => null);
    case 'hook': return cmdHook(argv);
    case 'doctor':
      // `uvx quotemem compact` rewrites the store; the service must be stopped.
      if (argv.includes('--compact')) return cmdService('compact', argv.filter((arg) => arg !== '--compact'));
      return usageOnly('doctor', argv, DOCTOR_USAGE, () => argv.includes('--delete-album')) ?? cmdDoctor(argv);
    case 'open': {
      const { OPEN_USAGE, cmdOpen } = await import('./open.mjs');
      return usageOnly('open', argv, OPEN_USAGE) ?? cmdOpen(process.env, { release: VERSION });
    }
    case 'start': {
      const { START_USAGE, cmdStart } = await import('./open.mjs');
      return usageOnly('start', argv, START_USAGE) ?? cmdStart(process.env, { release: VERSION });
    }
    case 'setup': {
      if (argv.includes('--ui')) return (await import('./setup-ui.mjs')).cmdSetupUi(argv, { release: VERSION });
      const { flags, rest, problem } = parseArgs(argv, SETUP_OPTIONS);
      if (!flags.help && (problem || rest.length > 0)) return misused('setup', problem ?? 'it takes options and no other words');
      if (!flags.yes && !flags.help) {
        const bridged = setupInGitBash(argv);
        if (bridged !== null) return bridged;
      }
      return cmdSetup(flags, { release: VERSION });
    }
    case 'autostart': return (await import('./desktop.mjs')).cmdAutostart(argv);
    case 'uninstall': return (await import('./desktop.mjs')).cmdUninstall(argv);
    case 'status': return usageOnly('status', argv, STATUS_USAGE) ?? cmdStatus(process.env, { release: VERSION, probe });
    case 'stop': return usageOnly('stop', argv, STOP_USAGE, (arg) => arg.startsWith('--runtime=')) ?? cmdStop(process.env, argv);
    case '--version': case '-v': case 'version':
      process.stdout.write(`${VERSION}\n`);
      return 0;
    case undefined: case '--help': case '-h': case 'help':
      process.stdout.write(USAGE);
      return command === undefined ? 2 : 0;
    default:
      if (SERVICE_COMMANDS.includes(command)) return cmdService(command, argv);
      process.stderr.write(`quotemem: unknown command ${JSON.stringify(command)}\n\n${USAGE}`);
      return 2;
  }
}

/** Why a file or folder was refused, and what to do about it. */
const FILE_PROBLEMS = {
  EILSEQ: 'it is not UTF-8 text. Save it as UTF-8',
  EIO: 'the file operation did not finish. Check the file and its folder',
  ELOOP: 'a link is in its path. Check the linked folder',
  EACCES: 'your user may not read or change it. Give your user the right to it and to its folder',
  EROFS: 'it is on a read-only disk. Choose another place',
  ENOSPC: 'the disk is full. Make room',
  ENOTDIR: 'a part of its path is a file, not a folder. Move that file',
  EISDIR: 'a folder is in its place. Move that folder',
  EBUSY: 'another program has it open. Close that program',
};
FILE_PROBLEMS.EPERM = FILE_PROBLEMS.EACCES;

/** A refused file ends a command with one sentence; any other error is a fault of QuoteMem's and keeps its trace. */
function refusedFile(error) {
  const problem = error?.path && Object.hasOwn(FILE_PROBLEMS, error.code ?? '') ? FILE_PROBLEMS[error.code] : null;
  if (!problem || String(error.syscall).startsWith('spawn')) throw error;
  process.stderr.write(`quotemem: ${error.path} (${error.code}): ${problem}, then run the command again.\n`);
  return 1;
}

if (!await loadEntry('cli/quotemem.mjs', import.meta.url)) {
  const code = await main().catch(refusedFile);
  // The MCP server and the hook programs keep running and exit on their own.
  if (code !== null) process.exitCode = code;
}
