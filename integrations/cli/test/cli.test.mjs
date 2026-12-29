#!/usr/bin/env node
// The `quotemem` command and the package-wide defaults, against a stub
// QuoteMem service. Every run uses a temp HOME, so nothing outside the temp
// folder is read or written.
//
//   node --test integrations/cli/test/*.test.mjs   (the shell expands the glob)
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  DOWN_URL, HIT, TOKEN, WINDOWS_ENV, listen, stubServer, tempDir, waitFor,
} from '../../core/test/helpers.mjs';
import { listenerProof } from '../../core/listener.mjs';
import { bootTime } from '../../core/proc.mjs';

const INTEGRATIONS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const CLI = path.join(INTEGRATIONS, 'cli', 'quotemem.mjs');
const OS_USER = os.userInfo().username;
const VERSION = JSON.parse(fs.readFileSync(path.join(INTEGRATIONS, '..', 'package.json'), 'utf8')).version;

const root = tempDir('qm-cli-');
const servers = new Set();
after(async () => { await Promise.all([...servers].map((s) => s.close())); });
async function serve(handlers) {
  const server = await stubServer(handlers);
  servers.add(server);
  return server;
}

let seq = 0;
function freshHome() {
  seq += 1;
  const home = path.join(root, `home-${seq}`);
  fs.mkdirSync(path.join(home, 'project'), { recursive: true });
  return home;
}

/** Run a command with JSON (or nothing) on stdin. */
function run(args, { env, cwd, input = '' }) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, args, { env, cwd, stdio: ['pipe', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', reject);
    child.on('exit', (code) => resolve({ code, out, err }));
    child.stdin.end(input);
  });
}

const quotemem = (args, options) => run([CLI, ...args], options);

test('update --check prints only public state and fetches no code', async () => {
  const home = freshHome();
  const dir = path.join(home, '.quotemem');
  const name = 'quotemem';
  const version = '99.1.2';
  const registry = await serve({
    '/quotemem': () => ({
      body: {
        name, 'dist-tags': { latest: version }, time: { [version]: '2021-01-01T00:00:00Z' },
        versions: {
          [version]: {
            name, version, dist: {
              integrity: 'sha512-' + Buffer.alloc(64).toString('base64'),
              tarball: registry.url + '/quotemem/-/package.tgz',
            },
          },
        },
      },
    }),
  });
  const env = {
    ...WINDOWS_ENV, HOME: home, USERPROFILE: home, PATH: process.env.PATH,
    npm_config_registry: registry.url, QUOTEMEM_URL: DOWN_URL, QUOTEMEM_TOKEN: TOKEN,
  };
  const options = { env, cwd: path.join(home, 'project') };
  const checked = await quotemem(['update', '--check', '--json'], options);
  assert.equal(checked.code, 0, checked.err);
  const state = JSON.parse(checked.out);
  assert.deepEqual(state, JSON.parse(fs.readFileSync(path.join(dir, 'update.json'))));
  assert.equal(state.latest, version);
  assert.equal(state.state, 'available');
  assert.equal(state.active, null);
  assert.ok(state.checked_at > 0);
  assert.ok(!fs.existsSync(path.join(dir, 'releases', version)));
  assert.ok(!(checked.out + checked.err).includes(registry.url));
  assert.deepEqual(registry.requests.map((r) => r.route), ['/quotemem']);
  assert.ok(!JSON.stringify(registry.requests).includes(TOKEN));
  for (const command of ['doctor', 'status']) {
    const result = await quotemem([command], options);
    assert.ok(result.out.includes(`QuoteMem ${version} is available.`), result.out);
  }
  assert.equal(registry.requests.length, 1);
});

test('removal clears downloads and leaves settings and queued messages', async () => {
  const home = freshHome();
  const dir = path.join(home, '.quotemem');
  const releases = path.join(dir, 'releases');
  const queue = path.join(dir, 'queue', 'job.json');
  const env = { HOME: home, USERPROFILE: home, PATH: process.env.PATH, ...WINDOWS_ENV };
  const options = { env, cwd: path.join(home, 'project') };
  fs.mkdirSync(path.dirname(queue), { recursive: true });
  fs.writeFileSync(queue, '{}');
  fs.writeFileSync(path.join(dir, 'env'), 'QUOTEMEM_AUTOSTART=0\n');
  for (const args of [['continue', '--remove'], ['--remove', '--all']]) {
    const receipt = path.join(dir, 'updated-1.0.0.seen');
    const unrelated = path.join(dir, 'updated-other.seen');
    fs.writeFileSync(receipt, '');
    fs.writeFileSync(unrelated, '');
    fs.mkdirSync(path.join(releases, '1.0.0'), { recursive: true, mode: 0o700 });
    assert.equal((await quotemem(['install', ...args], options)).code, 0);
    assert.ok(fs.existsSync(releases));
    const removed = await quotemem(['install', ...args, '--write'], options);
    assert.equal(removed.code, 0, removed.err);
    assert.ok(!fs.existsSync(releases));
    assert.ok(!fs.existsSync(receipt));
    assert.ok(fs.existsSync(unrelated));
    assert.ok(fs.existsSync(path.join(dir, 'env')));
    assert.ok(fs.existsSync(queue));
  }
});

test('stop is visible in status and doctor; only writing a plugin install resumes it', async () => {
  const home = freshHome();
  const env = { ...process.env, HOME: home, USERPROFILE: home, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_URL: 'http://127.0.0.1:29929', QUOTEMEM_AUTOSTART: '0' };
  const options = { env, cwd: path.join(home, 'project') };
  const stop = await quotemem(['stop'], options);
  assert.equal(stop.code, 0, stop.err);
  for (const command of ['status', 'doctor']) {
    const result = await quotemem([command], options);
    assert.match(result.out, /memory is stopped\. Turns are kept on this computer\. Run `quotemem start` to resume/);
  }
  const paused = () => JSON.parse(fs.readFileSync(path.join(home, '.quotemem', 'lifecycle.json'))).paused;
  const dry = await quotemem(['install', 'continue'], options);
  assert.equal(dry.code, 0, dry.err);
  assert.equal(paused(), true);
  const install = await quotemem(['install', 'continue', '--write'], options);
  assert.equal(install.code, 0, install.err);
  assert.equal(paused(), false);
  assert.equal((await quotemem(['stop'], options)).code, 0);
  const setup = await quotemem(['setup', '--yes', '--no-check'], { ...options, env: { ...env, QUOTEMEM_CHAT_API_KEY: 'test-provider-key' } });
  assert.equal(setup.code, 0, setup.err || setup.out);
  assert.equal(paused(), false);
});

test('one memory: every adapter and the MCP server default user_id to the OS user name', async () => {
  const server = await serve({
    '/memory/search': () => ({ body: { data: [HIT('01JX0000000000000000000001', 'I moved to Lisbon last spring.', { score: 0.9 })] } }),
  });
  const home = freshHome();
  const project = path.join(home, 'project');
  // No QUOTEMEM_USER_ID anywhere: not in the environment, not in ~/.quotemem/env.
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, CODEX_HOME: path.join(home, '.codex'), QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN };
  const question = 'Where did I say I live now?';

  // Claude Code, Codex and Gemini CLI hooks, each through `quotemem hook`.
  const claude = await quotemem(['hook', 'claude-code', 'UserPromptSubmit'], {
    env, cwd: project,
    input: JSON.stringify({ hook_event_name: 'UserPromptSubmit', session_id: 'cc-1', prompt_id: 'p1', prompt: question, cwd: project, transcript_path: null }),
  });
  const codex = await quotemem(['hook', 'codex', 'UserPromptSubmit'], {
    env, cwd: project,
    input: JSON.stringify({ hook_event_name: 'UserPromptSubmit', session_id: '019a7c2e-0001-7d4e-9b1a-5c3f2e1d0a9b', turn_id: 'turn-1', prompt: question, cwd: project, transcript_path: null, model: 'gpt-5.1', permission_mode: 'default' }),
  });
  const gemini = await quotemem(['hook', 'gemini', 'BeforeAgent'], {
    env, cwd: project,
    input: JSON.stringify({ hook_event_name: 'BeforeAgent', session_id: 'gm-1', prompt: question }),
  });
  for (const [name, result] of [['claude-code', claude], ['codex', codex], ['gemini', gemini]]) {
    assert.equal(result.code, 0, `${name}: ${result.err}`);
    assert.match(result.out, /Lisbon/, `${name} injected the recall`);
  }

  // The MCP server, started as `quotemem mcp`.
  const mcp = spawn(process.execPath, [CLI, 'mcp'], { env, cwd: project, stdio: ['pipe', 'pipe', 'pipe'] });
  let buffer = '';
  const replies = new Map();
  mcp.stdout.on('data', (d) => {
    buffer += d;
    let i;
    while ((i = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, i);
      buffer = buffer.slice(i + 1);
      if (line.trim()) { const msg = JSON.parse(line); replies.set(msg.id, msg); }
    }
  });
  const send = (msg) => mcp.stdin.write(`${JSON.stringify(msg)}\n`);
  send({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'test', version: '1' } } });
  send({ jsonrpc: '2.0', method: 'notifications/initialized' });
  send({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'quotemem_search', arguments: { query: question } } });
  await waitFor(() => replies.has(2), 8000, 'the MCP search');
  assert.ok(!replies.get(2).result.isError, JSON.stringify(replies.get(2)));
  mcp.stdin.end();
  await new Promise((resolve) => mcp.on('exit', resolve));

  const searches = server.of('/memory/search');
  assert.equal(searches.length, 4, 'one search from each of the four');
  assert.deepEqual(searches.map((s) => s.body.user_id), [OS_USER, OS_USER, OS_USER, OS_USER]);
});

test('install: a dry run writes nothing; --write merges and keeps other entries; reruns do not duplicate; the token is never written', async () => {
  const home = freshHome();
  const project = path.join(home, 'project');
  const canary = 'qm-cli-canary-token-7f1e';
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, CODEX_HOME: path.join(home, '.codex'), QUOTEMEM_TOKEN: canary };
  const cursorDir = path.join(home, '.cursor');
  fs.mkdirSync(cursorDir, { recursive: true });
  fs.writeFileSync(path.join(cursorDir, 'hooks.json'), JSON.stringify({ version: 1, hooks: { stop: [{ command: './my-own-hook.sh' }] } }));
  fs.writeFileSync(path.join(cursorDir, 'mcp.json'), JSON.stringify({ mcpServers: { other: { command: 'other' } } }));
  const before = fs.readFileSync(path.join(cursorDir, 'hooks.json'), 'utf8');

  const dry = await quotemem(['install', 'cursor'], { env, cwd: project });
  assert.equal(dry.code, 0, dry.err);
  assert.match(dry.out, /\[dry run\]/);
  assert.equal(fs.readFileSync(path.join(cursorDir, 'hooks.json'), 'utf8'), before, 'the dry run changed nothing');

  for (let i = 0; i < 2; i += 1) {
    const written = await quotemem(['install', 'cursor', '--write'], { env, cwd: project });
    assert.equal(written.code, 0, written.err);
  }
  const hooks = JSON.parse(fs.readFileSync(path.join(cursorDir, 'hooks.json'), 'utf8'));
  assert.deepEqual(hooks.hooks.stop.map((h) => h.command.includes('quotemem-hook') ? 'quotemem' : h.command), ['./my-own-hook.sh', 'quotemem']);
  const events = [
    'sessionStart', 'beforeSubmitPrompt', 'preCompact', 'afterAgentResponse', 'stop', 'sessionEnd',
  ];
  for (const event of events) {
    assert.equal(hooks.hooks[event].filter((h) => h.command.includes('quotemem-hook')).length, 1, `one ${event} hook`);
    assert.match(hooks.hooks[event].at(-1).command, new RegExp(`cursor ${event}$`));
  }
  const mcp = JSON.parse(fs.readFileSync(path.join(cursorDir, 'mcp.json'), 'utf8'));
  assert.deepEqual(Object.keys(mcp.mcpServers).sort(), ['other', 'quotemem']);
  assert.deepEqual(mcp.mcpServers.quotemem.args.slice(-1), ['mcp']);

  for (const tool of ['devin', 'continue', 'cline', 'goose']) {
    const result = await quotemem(['install', tool, '--write'], { env, cwd: project });
    assert.equal(result.code, 0, `${tool}: ${result.err}`);
    if (tool === 'continue') {
      assert.ok(result.out.includes('cn --mcp ./.continue/mcpServers/quotemem.yaml'));
    }
  }
  const devin = path.join(project, '.devin', 'hooks.v1.json');
  assert.ok(JSON.parse(fs.readFileSync(devin, 'utf8')).PostCompaction);
  assert.ok(fs.existsSync(path.join(project, '.continue', 'mcpServers', 'quotemem.yaml')));
  assert.ok(fs.existsSync(path.join(project, '.continue', 'rules', 'quotemem.md')));
  const clineHook = path.join(home, 'Documents', 'Cline', 'Hooks', 'UserPromptSubmit');
  // Windows has no exec bit; Cline runs the hook through its shell there.
  if (process.platform !== 'win32') assert.ok(fs.statSync(clineHook).mode & 0o100, 'the Cline hook is executable');
  else assert.ok(fs.existsSync(clineHook), 'the Cline hook is written');
  assert.ok(fs.existsSync(path.join(home, '.agents', 'plugins', 'quotemem', 'hooks', 'hooks.json')));

  const codex = await quotemem(['install', 'codex', '--write'], { env, cwd: project });
  assert.equal(codex.code, 0, codex.err);
  assert.match(fs.readFileSync(path.join(home, '.codex', 'config.toml'), 'utf8'), /\[mcp_servers\.quotemem\][\s\S]*QUOTEMEM_AUTO = "1"/);

  // The written Cline hook runs; with QuoteMem down it lets the turn go on.
  // It is a /bin/sh script, which Windows does not start by its #! line.
  if (process.platform !== 'win32') {
    const cline = await new Promise((resolve) => {
      const child = spawn(clineHook, [], {
        env: { ...env, QUOTEMEM_URL: DOWN_URL }, stdio: ['pipe', 'pipe', 'pipe'],
      });
      let out = '';
      child.stdout.on('data', (d) => { out += d; });
      child.on('exit', (code) => resolve({ code, out }));
      child.stdin.end(JSON.stringify({ taskId: 't1', hookName: 'UserPromptSubmit', userPromptSubmit: { prompt: 'hi' } }));
    });
    assert.deepEqual([cline.code, JSON.parse(cline.out)], [0, { cancel: false }]);
  }

  // Never the token: not in a written file, not in the output.
  const walk = (dir) => fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(path.join(dir, e.name)) : [path.join(dir, e.name)]));
  for (const file of walk(home)) assert.ok(!fs.readFileSync(file, 'utf8').includes(canary), `${file} holds the token`);

  // A Cline hook file that is not ours is never replaced.
  fs.writeFileSync(path.join(home, 'Documents', 'Cline', 'Hooks', 'TaskComplete'), '#!/bin/sh\necho mine\n');
  const refused = await quotemem(['install', 'cline', '--write'], { env, cwd: project });
  assert.equal(refused.code, 1);
  assert.match(refused.err, /TaskComplete was not written by QuoteMem; move it first \(nothing was changed\)/);
  assert.equal(fs.readFileSync(path.join(home, 'Documents', 'Cline', 'Hooks', 'TaskComplete'), 'utf8'), '#!/bin/sh\necho mine\n');
});

test('a command says what it does not know and does nothing; --help shows how it is used', async () => {
  const home = freshHome();
  const options = { env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home }, cwd: path.join(home, 'project') };
  const wrong = [
    ['update', '--registry=sk-typed-9d2c'], ['update', 'other'], ['update', '--check=true'],
    ['install', 'codex', '--uninstall', '--write'], ['install', 'cursor', '--wrote'], ['install', 'cursor', 'cline', '--write'],
    ['install', 'cursor', '--remove', '--all', '--write'], ['install', 'devin', '--write', '--project'], ['install', '-w', 'cursor'],
    ['setup', '--nonsense', '--yes'], ['setup', '--yes', 'custom'], ['setup', '--chat-key=sk-typed-9d2c', '--yes'], ['setup', '--yes', '--preset'],
    ['status', '--json'], ['doctor', '--fix'], ['stop', '--now'], ['start', '--fast'], ['open', 'memories'],
  ];
  for (const args of wrong) {
    const result = await quotemem(args, options);
    assert.equal(result.code, 2, `${args.join(' ')}: ${result.out}${result.err}`);
    assert.match(result.err, new RegExp(`^quotemem ${args[0]}: .+ \\(nothing was done\\)\\. \`quotemem ${args[0]} --help\` shows how it is used\\.\\n$`));
    assert.ok(!result.err.includes('sk-typed-9d2c'), 'a key typed by mistake is not shown');
  }
  const commands = [
    'install', 'setup', 'status', 'doctor', 'stop', 'start', 'open', 'autostart', 'uninstall',
    'update',
  ];
  for (const command of commands) {
    const help = await quotemem([command, '--help'], options);
    assert.deepEqual([help.code, help.err], [0, ''], command);
    assert.match(help.out, new RegExp(`^usage: quotemem ${command}`));
  }
  assert.deepEqual(fs.readdirSync(home), ['project']);
});

test('install: a file the user may not write ends in one sentence that names it', { skip: process.platform === 'win32' || process.getuid?.() === 0 ? 'POSIX modes, not as root' : false }, async () => {
  const home = freshHome();
  const options = { env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home }, cwd: path.join(home, 'project') };
  const dir = path.join(home, '.cursor');
  fs.mkdirSync(dir, { mode: 0o500 });
  const result = await quotemem(['install', 'cursor', '--write'], options);
  assert.equal(result.code, 1);
  assert.equal(result.err, `quotemem: ${path.join(dir, 'hooks.json')} (EACCES): your user may not read or change it. Give your user the right to it and to its folder, then run the command again.\n`);
});

test('install cursor: a QUOTEMEM_* setting set only in the shell is named (the CLI\'s MCP server would not see it)', async () => {
  const home = freshHome();
  const project = path.join(home, 'project');
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: 'https://memory.example.org', QUOTEMEM_USER_ID: 'quei', QUOTEMEM_TOKEN: 'qm-shell-token-31c9' };
  const run = await quotemem(['install', 'cursor'], { env, cwd: project });
  assert.equal(run.code, 0, run.err);
  assert.match(run.out, /warning: QUOTEMEM_TOKEN, QUOTEMEM_URL, QUOTEMEM_USER_ID are set in this shell, not in ~\/\.quotemem\/env\. Cursor's CLI\ndoes not pass the shell's environment to the MCP server/);
  assert.ok(!run.out.includes('qm-shell-token-31c9') && !run.out.includes('memory.example.org'), 'names only, never values');
  // The same values in ~/.quotemem/env: nothing to say; another value there is named.
  fs.mkdirSync(path.join(home, '.quotemem'), { recursive: true, mode: 0o700 });
  fs.writeFileSync(path.join(home, '.quotemem', 'env'), 'QUOTEMEM_URL=https://memory.example.org\nQUOTEMEM_USER_ID=someone-else\n', { mode: 0o600 });
  const second = await quotemem(['install', 'cursor'], { env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: 'https://memory.example.org', QUOTEMEM_USER_ID: 'quei' }, cwd: project });
  assert.match(second.out, /warning: QUOTEMEM_USER_ID is set in this shell, not in ~\/\.quotemem\/env\./);
  const same = await quotemem(['install', 'cursor'], { env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: 'https://memory.example.org' }, cwd: project });
  assert.doesNotMatch(same.out, /set in this shell/);
  // The service's model settings and keys are pointed to service.env, never to ~/.quotemem/env.
  const keys = await quotemem(['install', 'cursor'], { env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: 'https://memory.example.org', QUOTEMEM_CHAT_API_KEY: 'sk-shell-key-7f2e', QUOTEMEM_EMBED_MODEL: 'text-embedding-v4' }, cwd: project });
  assert.equal(keys.code, 0, keys.err);
  assert.match(keys.out, /note: QUOTEMEM_CHAT_API_KEY, QUOTEMEM_EMBED_MODEL are set in this shell\. The service's model settings and\nkeys belong in ~\/\.quotemem\/service\.env \(written by `quotemem setup`\), not in ~\/\.quotemem\/env\./);
  assert.doesNotMatch(keys.out, /warning: [^\n]*QUOTEMEM_CHAT_API_KEY/);
  assert.ok(!keys.out.includes('sk-shell-key-7f2e') && !keys.out.includes('text-embedding-v4'), 'names only, never values');
});

test('install: protected files keep their mode, get a backup, and stay symlinks', { skip: process.platform === 'win32' ? 'POSIX modes' : false }, async () => {
  const home = freshHome();
  const project = path.join(home, 'project');
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, CODEX_HOME: path.join(home, '.codex') };
  // ~/.cursor/mcp.json is a link into a dotfiles folder and holds another server's key.
  const dotfiles = path.join(home, 'dotfiles');
  fs.mkdirSync(dotfiles, { recursive: true });
  fs.mkdirSync(path.join(home, '.cursor'), { recursive: true });
  const real = path.join(dotfiles, 'mcp.json');
  const original = JSON.stringify({ mcpServers: { other: { command: 'other', env: { OTHER_KEY: 'k' } } } });
  fs.writeFileSync(real, original, { mode: 0o600 });
  fs.chmodSync(real, 0o600);
  fs.symlinkSync(real, path.join(home, '.cursor', 'mcp.json'));
  const codexHome = path.join(home, '.codex');
  fs.mkdirSync(codexHome, { recursive: true });
  fs.writeFileSync(path.join(codexHome, 'config.toml'), '[mcp_servers.other]\ncommand = "other"\nenv = { OTHER_KEY = "k" }\n', { mode: 0o600 });
  fs.chmodSync(path.join(codexHome, 'config.toml'), 0o600);

  for (const tool of ['cursor', 'codex']) {
    const result = await quotemem(['install', tool, '--write'], { env, cwd: project });
    assert.equal(result.code, 0, `${tool}: ${result.err}`);
    assert.match(result.out, /backup of the old file: /);
  }
  assert.ok(fs.lstatSync(path.join(home, '.cursor', 'mcp.json')).isSymbolicLink(), 'the link is kept');
  assert.ok('quotemem' in JSON.parse(fs.readFileSync(real, 'utf8')).mcpServers, 'written through the link');
  assert.equal(fs.statSync(real).mode & 0o777, 0o600);
  assert.equal(fs.readFileSync(`${real}.quotemem.bak`, 'utf8'), original);
  assert.equal(fs.statSync(`${real}.quotemem.bak`).mode & 0o777, 0o600);
  assert.equal(fs.statSync(path.join(codexHome, 'config.toml')).mode & 0o777, 0o600);
  assert.match(fs.readFileSync(path.join(codexHome, 'config.toml.quotemem.bak'), 'utf8'), /^\[mcp_servers\.other\]/);
  assert.equal(fs.statSync(path.join(codexHome, 'config.toml.quotemem.bak')).mode & 0o777, 0o600);
});

test('install: print-only tools, an unknown tool, and invalid JSON in a config file', async () => {
  const home = freshHome();
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home };
  const cwd = path.join(home, 'project');
  const expected = {
    'claude-code': /claude plugin marketplace add QuoteMem\/QuoteMem[\s\S]*claude plugin install quotemem@quotemem/,
    dsh: /needs Node 24 and pnpm[\s\S]*dsh plugin --profile quotemem add quotemem\n[\s\S]*dsh --profile quotemem/,
    gemini: /gemini extensions install ".*integrations[\\/]gemini-cli"/,
    openclaw: /openclaw plugins install ".*integrations[\\/]openclaw"/,
    opencode: /"plugin": \[[\s\S]*integrations(\/|\\\\)opencode"[\s\S]*"plugins": \[/,
  };
  for (const [tool, pattern] of Object.entries(expected)) {
    const result = await quotemem(['install', tool, '--write'], { env, cwd });
    assert.equal(result.code, 0, `${tool}: ${result.err}`);
    assert.match(result.out, pattern, tool);
    if (tool === 'opencode') {
      const block = result.out.split('--- OpenCode 2.x (@opencode/cli)')[1].trim();
      const config = JSON.parse(block.slice(0, block.lastIndexOf('}') + 1));
      assert.deepEqual(config.plugins, [`quotemem@${VERSION.split('.')[0]}.x`]);
      assert.equal(path.basename(config.mcp.servers.quotemem.command[1]), 'mcp.js');
    }
    if (tool === 'gemini') {
      assert.match(result.out, /gemini extensions update quotemem/);
      const installs = result.out.trim().split(/\r?\n/).map((line) => line.trim())
        .filter((line) => line.startsWith('gemini extensions install '));
      assert.equal(installs.length, 2);
      assert.equal(installs[0],
        'gemini extensions install https://github.com/QuoteMem/QuoteMem --auto-update');
      assert.match(installs[1], expected.gemini);
      assert.doesNotMatch(installs[1], /--auto-update/);
      assert.match(result.out, /gemini extensions uninstall quotemem/);
    }
    if (tool === 'claude-code') assert.match(result.out, /Marketplaces[\s\S]*auto-update/);
    // A printed path is copied into a Windows shell as it is: no doubled backslash.
    if (process.platform === 'win32' && tool !== 'opencode') assert.doesNotMatch(result.out, /\\\\/, tool);
  }
  assert.deepEqual(fs.readdirSync(home), ['project'], 'print-only tools write nothing');
  const unknown = await quotemem(['install', 'vim'], { env, cwd });
  assert.equal(unknown.code, 2);
  fs.mkdirSync(path.join(home, '.cursor'));
  fs.writeFileSync(path.join(home, '.cursor', 'hooks.json'), '{ not json');
  const broken = await quotemem(['install', 'cursor', '--write'], { env, cwd });
  assert.equal(broken.code, 1);
  assert.match(broken.err, /not valid JSON; fix it first/);
});

// /agent/status as the service answers it: 200 with the right credential header, else 401.
const statusRoute = (header, value) => (_body, entry) => (entry.headers[header] === value
  ? { body: { phase: 'serving', multi_user: false } }
  : { status: 401, body: { code: 'authentication_failed' } });

test('doctor: names a one-user service only where OpenClaw asks for more users', async () => {
  const server = await serve({
    '/health': () => ({ body: {} }),
    '/agent/status': statusRoute('authorization', `Bearer ${TOKEN}`),
  });
  const { registerQuoteMem } = await import('../../openclaw/index.mjs');
  const home = freshHome();
  const env = { HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN };
  const start = async (userScope, tracked = true) => {
    const hooks = {};
    const on = (name, run) => { hooks[name] = run; };
    const lifecycle = tracked ? { onDispose(fn) { hooks.dispose = fn; } } : {};
    const api = { on, lifecycle, logger: {}, pluginConfig: { userScope } };
    await registerQuoteMem(api, { env }).checked;
    return hooks;
  };
  const advised = async (url = server.url) => {
    const { out } = await quotemem(['doctor'], {
      env: { PATH: process.env.PATH, ...env, QUOTEMEM_URL: url }, cwd: path.join(home, 'project'),
    });
    assert.match(out, /the service accepts the token/);
    return /one user.*OpenClaw.*userScope sender.*QUOTEMEM_MULTI_USER=1/.test(out);
  };
  await start('owner');
  assert.equal(await advised(), false);
  const first = await start('sender');
  assert.equal(await advised(), true);
  assert.equal(await advised(server.url.replace('127.0.0.1', 'localhost')), true);
  first.gateway_stop();
  assert.equal(await advised(), false);

  // Two registrations can overlap during a reload.
  const older = await start('sender');
  const current = await start('sender');
  older.gateway_stop();
  assert.equal(await advised(), true);
  current.dispose();
  assert.equal(await advised(), false);

  const gateways = path.join(home, '.quotemem', 'openclaw', 'gateways');
  const change = (edit) => {
    const [id] = fs.readdirSync(gateways);
    const file = path.join(gateways, id, 'user-scope.json');
    const noted = JSON.parse(fs.readFileSync(file, 'utf8'));
    fs.writeFileSync(file, JSON.stringify(edit(noted)));
  };
  const weekAgo = record => ({ ...record, at: record.at - 8 * 86_400_000 });
  await start('sender');
  change(weekAgo);
  assert.equal(await advised(), true, 'a quiet gateway');
  change(record => ({
    ...record, boot: record.boot - 3_600_000, bootSession: 'another-boot',
  }));
  assert.equal(await advised(), false, 'the same pid on an earlier boot');

  const hooks = await start('sender', false);
  change(weekAgo);
  assert.equal(await advised(), false);
  const ctx = { sessionId: 's1', channel: 'telegram', senderId: '7' };
  await hooks.before_prompt_build({ prompt: 'Hello.' }, ctx);
  assert.equal(await advised(), true);
  hooks.gateway_stop();
  await start('owner');
  assert.equal(await advised(), false);
});

test('doctor: names what is no setting in ~/.quotemem/env, and an unreadable file', async () => {
  const home = freshHome();
  const file = path.join(home, '.quotemem', 'env');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const env = {
    PATH: process.env.PATH, HOME: home, USERPROFILE: home,
    QUOTEMEM_URL: DOWN_URL, QUOTEMEM_TOKEN: TOKEN,
  };
  const run = () => quotemem(['doctor'], { env, cwd: path.join(home, 'project') });
  fs.writeFileSync(file, 'QUOTEMEM_CAPTURE_EVRY=off\n');
  assert.match((await run()).out,
    /note {2}QUOTEMEM_CAPTURE_EVRY in the plugin settings file is not a setting of the plugins/);
  fs.writeFileSync(file, '\ufeffQUOTEMEM_CAPTURE_EVRY=off\n', 'utf16le');
  assert.match((await run()).out, /note {2}QUOTEMEM_CAPTURE_EVRY in the plugin settings file/);
  fs.writeFileSync(file, 'QUOTEMEM_CAPTURE_EVERY=off\n', 'utf16le');
  const bad = await run();
  assert.equal(bad.code, 1);
  assert.ok(bad.out.includes(`FAIL  the plugin settings file ${file} is not UTF-8 text; `));
});

test('doctor: reports the token check and the shared default owner, never the token', async () => {
  const server = await serve({
    '/health': () => ({ body: {} }),
    '/agent/status': statusRoute('authorization', `Bearer ${TOKEN}`),
    '/memory/search': () => ({ status: 400, body: { code: 'invalid_request' } }),
  });
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const good = await quotemem(['doctor'], { env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN }, cwd });
  assert.equal(good.code, 0, good.out);
  assert.match(good.out, /the service accepts the token/);
  assert.doesNotMatch(good.out, /OpenClaw|MULTI_USER/, 'no agent here asks for more users');
  assert.match(good.out, new RegExp(`memory owner \\(QUOTEMEM_USER_ID\\): ${OS_USER} \\(the OS user name`));
  assert.ok(!good.out.includes(TOKEN));
  const bad = await quotemem(['doctor'], { env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: 'wrong-token-1' }, cwd });
  assert.equal(bad.code, 1);
  // The service on this computer proves another token, so this one is not sent; the port is
  // this user's own (this test process), so the doctor says the tokens differ.
  assert.match(bad.out, /FAIL {2}no token and no memory data were sent to http:\/\/127\.0\.0\.1:\d+: [^\n]*without this user's token/);
  // Where the owner can be read (Linux; macOS and Windows for this user's own), the tokens differ.
  if (process.platform === 'linux') assert.match(bad.out, /It runs as this user, so its token differs from this user's/);
  if (process.platform === 'linux') assert.doesNotMatch(bad.out, /QUOTEMEM_URL=http:\/\/127\.0\.0\.1:2\d{4}/, 'no port advice for the user\'s own service');
  assert.ok(!bad.out.includes('wrong-token-1'));
  // The token is checked with GET /agent/status: no search request reaches the service.
  assert.equal(server.of('/memory/search').length, 0);
  assert.equal(server.of('/agent/status').length, 1, 'only the good token reached it');
  // An exported token is flagged: an agent started from this shell hands it to its shell tool.
  assert.match(good.out, /note {2}the token is exported in this shell: an agent started from it hands it to its own shell tool/);

  // The documented setup: no token in the environment. The service's own
  // token file on this computer is read; the doctor names where, never what.
  const fileHome = freshHome();
  fs.mkdirSync(path.join(fileHome, '.local', 'share', 'quotemem'), { recursive: true });
  fs.writeFileSync(path.join(fileHome, '.local', 'share', 'quotemem', 'token'), `${TOKEN}\n`, { mode: 0o600 });
  const fromFile = await quotemem(['doctor'], { env: { PATH: process.env.PATH, HOME: fileHome, USERPROFILE: fileHome, QUOTEMEM_URL: server.url }, cwd: path.join(fileHome, 'project') });
  assert.equal(fromFile.code, 0, fromFile.out);
  assert.match(fromFile.out, /token found in the service's own token file \(.*\.local[\\/]share[\\/]quotemem[\\/]token\) \(not shown\)/);
  assert.match(fromFile.out, /the service accepts the token/);
  assert.doesNotMatch(fromFile.out, /exported in this shell/);
  assert.ok(!fromFile.out.includes(TOKEN), 'the token is never printed');
  // A token file named by QUOTEMEM_TOKEN_FILE that cannot be read: the
  // doctor says so, and nothing else.
  const missingHome = freshHome();
  const missing = await quotemem(['doctor'], { env: { PATH: process.env.PATH, HOME: missingHome, USERPROFILE: missingHome, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN_FILE: '~/no-such-token' }, cwd });
  assert.equal(missing.code, 1);
  assert.match(missing.out, /FAIL {2}no token: QUOTEMEM_TOKEN_FILE cannot be read/);
});

test('doctor and status say what the running service uses, whatever service.env says', async () => {
  let body;
  const server = await serve({ '/health': () => ({ body: {} }), '/agent/status': () => ({ body: { phase: 'serving', ...body } }) });
  const home = freshHome();
  fs.mkdirSync(path.join(home, '.quotemem'), { recursive: true });
  fs.writeFileSync(path.join(home, '.quotemem', 'service.env'), 'QUOTEMEM_CHAT_MODEL=model-of-the-file\n', { mode: 0o600 });
  const told = async (command, answer) => {
    body = answer;
    const { out } = await quotemem([command], { env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN }, cwd: path.join(home, 'project') });
    return out;
  };
  const lines = ['privacy data: off (chosen on 23 Dec 2026); what was kept earlier is hidden', 'locked at the start (--lock-settings)'];
  const providers = {
    chat: { base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
    embedding: { base_url: 'http://127.0.0.1:8080/v1', model: 'bge-m3' },
  };
  const judge = { base_url: 'https://judge.example/v1', model: 'judge-model' };
  for (const command of ['doctor', 'status']) {
    const said = await told(command, { settings: { revision: 3, locked: true, items: [], lines }, providers });
    for (const text of ['models in use: chat deepseek-chat at api.deepseek.com; the judge follows chat; embeddings bge-m3 at 127.0.0.1:8080', ...lines]) {
      assert.ok(said.includes(text), said);
    }
    assert.doesNotMatch(said, /model-of-the-file|QUOTEMEM_CHAT_MODEL/);
    assert.match(await told(command, { providers: { ...providers, judge } }), /; judge judge-model at judge\.example; /);
    // An answer without them, as another release gives, says nothing of either.
    for (const other of [undefined, null, { items: [] }, { lines: 'off' }, { lines: [7] }]) {
      assert.doesNotMatch(await told(command, { settings: other }), /privacy data:|models in use:/);
    }
  }
});

test('doctor and status say which model a service that does not serve yet waits for', async () => {
  const body = { service: 'quotemem', phase: 'probing', probe: { ok: false, role: 'embedding', code: 'ConnectError', hint: 'Check the network' }, settings: { lines: [] } };
  const server = await serve({ '/health': () => ({ status: 503, body: {} }), '/agent/status': () => ({ body }) });
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN };
  const waits = 'It waits for the embedding model. Check the network (ConnectError). It asks again by itself; ';
  const status = await quotemem(['status'], { env, cwd });
  assert.ok(status.code === 1 && status.out.includes(`why: ${waits}`), status.out);
  const doctor = await quotemem(['doctor'], { env, cwd });
  assert.ok(doctor.code === 1 && doctor.out.includes(`FAIL  the service does not serve yet. ${waits}`), doctor.out);
});

test('status, doctor and start say when the running service is of another release', async () => {
  const server = await serve({ '/agent/ready': () => ({ body: { ready: true, phase: 'serving' } }) });
  const home = freshHome();
  const cwd = path.join(home, 'project');
  fs.mkdirSync(path.join(home, '.quotemem'), { mode: 0o700 });
  fs.writeFileSync(path.join(home, '.quotemem', 'service.env'), 'QUOTEMEM_CHAT_MODEL=stub-model\nQUOTEMEM_CHAT_API_KEY=fixture-key\n', { mode: 0o600 });
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN };
  const service = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'quotemem', 'serve'], { stdio: 'ignore' });
  try {
    for (const release of ['0.0.1', '99.1.2', VERSION]) {
      fs.writeFileSync(path.join(home, '.quotemem', 'service.lock'), JSON.stringify({ pid: service.pid, startedAt: Date.now(), nonce: release, url: server.url, release, boot: bootTime() }), { mode: 0o600 });
      for (const command of ['status', 'doctor', 'start']) {
        const { out, err } = await quotemem([command], { env, cwd });
        const said = `the service runs release ${release} and this QuoteMem is ${VERSION}`;
        assert.equal(out.includes(said), release !== VERSION, `${command}: ${out}${err}`);
        assert.equal(out.includes('Run `quotemem update`'), release === '0.0.1', out);
        assert.doesNotMatch(out, /by a plugin/, 'a plugin or a command may have started it');
      }
    }
  } finally {
    service.kill('SIGKILL');
  }
});

test('doctor: a URL that is no address is the one fault; the token is not called missing', async () => {
  const home = freshHome();
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: 'not a url' };
  const run = await quotemem(['doctor'], { env, cwd: path.join(home, 'project') });
  assert.equal(run.code, 1);
  assert.match(run.out, /FAIL {2}service URL \(invalid\): QUOTEMEM_URL is not a valid URL/);
  assert.doesNotMatch(run.out, /no token/);
});

test('status and doctor explain why a plugin cannot use a blocked port', async () => {
  const home = freshHome();
  const env = {
    PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: 'http://127.0.0.1:10080',
  };
  for (const command of ['status', 'doctor']) {
    const run = await quotemem([command], { env, cwd: path.join(home, 'project') });
    assert.equal(run.code, 1);
    assert.match(run.out, /browsers and plugins block.*another port.*QUOTEMEM_URL/i);
    assert.doesNotMatch(run.out, /not answering|not running|not on this computer/);
  }
});

test('doctor: a program that holds the port and says nothing is named, with the way on', async () => {
  const silent = net.createServer(() => {});
  await listen(silent);
  const home = freshHome();
  const url = `http://127.0.0.1:${silent.address().port}`;
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: url };
  try {
    const { code, out } = await quotemem(['doctor'], { env, cwd: path.join(home, 'project') });
    assert.equal(code, 1, out);
    assert.match(out, /FAIL {2}no token and no memory data were sent to .*it did not answer the check.*give QuoteMem a port of its own: QUOTEMEM_URL=/);
    assert.doesNotMatch(out, /not running|unreachable/);
  } finally {
    silent.close();
  }
});

test('a service.env that cannot be read: each command names it, nothing overwrites it, and a report still comes', async () => {
  const home = freshHome();
  const file = path.join(home, '.quotemem', 'service.env');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, 'QUOTEMEM_CHAT_API_KEY=private-value\n', 'utf16le');
  const kept = fs.readFileSync(file);
  const env = {
    PATH: `${fakeUvx(home)}${path.delimiter}${process.env.PATH}`,
    HOME: home, USERPROFILE: home, QUOTEMEM_URL: DOWN_URL,
    QM_FAKE_UVX_ARGS: path.join(home, 'uvx-args'), QM_FAKE_UVX_STDIN: path.join(home, 'uvx-stdin'),
  };
  const cwd = path.join(home, 'project');
  const why = `the service settings file ${file} is not UTF-8 text; repair it, or move it away and run \`quotemem setup\``;
  const setup = ['setup', '--yes', '--chat-url', 'http://127.0.0.1:9/v1', '--chat-model', 'm', '--no-check'];
  for (const args of [['start'], ['check'], ['memories'], setup, ['setup', '--ui', '--no-open']]) {
    const run = await quotemem(args, { env, cwd });
    assert.equal(run.code, 1, args.join(' '));
    assert.ok(run.err.includes(why), `${args.join(' ')}: ${run.err}`);
  }
  assert.deepEqual(fs.readFileSync(file), kept);
  const doctor = await quotemem(['doctor'], { env, cwd });
  assert.ok(doctor.code === 1 && doctor.out.includes(`FAIL  ${why}`) && !/ ok {2}service settings/.test(doctor.out), doctor.out);
  assert.ok((await quotemem(['status'], { env, cwd })).out.includes(`autostart: off (${why})`));
  if (process.platform !== 'win32') assert.equal((await quotemem(['report'], { env, cwd })).code, 0);
});

test('a saved memory name that is not UTF-8: each command names its place, and only --user corrects it', async () => {
  const home = freshHome();
  const file = path.join(home, '.quotemem', 'env');
  const settings = path.join(home, '.quotemem', 'service.env');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, 'QUOTEMEM_USER_ID=Jos\xe9\nQUOTEMEM_CAPTURE_EVERY=off\n', 'latin1');
  const service = 'QUOTEMEM_CHAT_BASE_URL=http://127.0.0.1:9/v1\nQUOTEMEM_CHAT_MODEL=m\n';
  fs.writeFileSync(settings, service, { mode: 0o600 });
  const env = {
    PATH: `${fakeUvx(home)}${path.delimiter}${process.env.PATH}`,
    HOME: home, USERPROFILE: home, QUOTEMEM_URL: DOWN_URL,
    QM_FAKE_UVX_ARGS: path.join(home, 'uvx-args'), QM_FAKE_UVX_STDIN: path.join(home, 'uvx-stdin'),
  };
  const cwd = path.join(home, 'project');
  const why = `QUOTEMEM_USER_ID in the plugin settings file ${file} is not UTF-8 text; the agents use no memory until it is`;
  const setup = ['setup', '--yes', '--chat-url', 'http://127.0.0.1:9/v1', '--chat-model', 'm', '--embed-model', 'e', '--no-check'];
  for (const args of [['start'], ['open'], ['memories'], ['import', 'codex'], setup]) {
    const run = await quotemem(args, { env, cwd });
    assert.notEqual(run.code, 0, args.join(' '));
    assert.ok(run.err.includes(why), `${args.join(' ')}: ${run.err}`);
  }
  assert.ok(!fs.existsSync(env.QM_FAKE_UVX_ARGS), 'nothing was run for a user of another name');
  assert.equal(fs.readFileSync(settings, 'utf8'), service);
  const doctor = await quotemem(['doctor'], { env, cwd });
  assert.ok(doctor.code === 1 && doctor.out.includes(`FAIL  ${why}\n`) && !doctor.out.includes('memory owner'), doctor.out);
  const named = await quotemem([...setup, '--user', 'Jos\u00e9'], { env, cwd });
  assert.equal(named.code, 0, named.err);
  assert.equal(fs.readFileSync(file, 'utf8'), 'QUOTEMEM_CAPTURE_EVERY=off\nQUOTEMEM_USER_ID=Jos\u00e9\n');
  assert.match(fs.readFileSync(settings, 'utf8'), /^QUOTEMEM_USER_ID=Jos\u00e9$/m);
  assert.match((await quotemem(['doctor'], { env, cwd })).out, / ok {3}memory owner \(QUOTEMEM_USER_ID\): Jos\u00e9$/m);
  // The name in service.env is setup's to keep, too.
  fs.writeFileSync(settings, `${service}QUOTEMEM_USER_ID=Jos\xe9\n`, 'latin1');
  const kept = await quotemem(setup, { env, cwd });
  assert.equal(kept.code, 2);
  assert.ok(kept.err.includes(`QUOTEMEM_USER_ID in ${settings} is not UTF-8 text. Give the name with --user`), kept.err);
});

test('doctor and status send no token to a program on the port that cannot prove it holds it', async () => {
  const server = await serve({
    '/health': () => ({ body: {} }),
    '/agent/listener': () => ({ body: { proof: '0'.repeat(64) } }),
    '/agent/status': () => ({ body: { phase: 'serving' } }),
  });
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN };
  const doctor = await quotemem(['doctor'], { env, cwd });
  assert.equal(doctor.code, 1, doctor.out);
  assert.match(doctor.out, /FAIL {2}no token and no memory data were sent to http:\/\/127\.0\.0\.1:\d+: the program on its port is not shown to be this user's QuoteMem service: it answered the check without this user's token/);
  assert.doesNotMatch(doctor.out, / ok {2}service answers \/health/);
  const status = await quotemem(['status'], { env, cwd });
  assert.equal(status.code, 1, status.out);
  assert.match(status.out, /problem: no token and no memory data were sent to http:\/\/127\.0\.0\.1:\d+: /);
  assert.equal(server.of('/agent/status').length, 0, 'no request with the token');
  assert.ok(!JSON.stringify(server.requests.map((r) => r.headers)).includes(TOKEN), 'the token never reached it');
});

test('doctor and status reach a localhost service at 127.0.0.1 only, where they checked it', async () => {
  const handlers = {
    '/health': () => ({ body: {} }),
    '/agent/status': statusRoute('authorization', `Bearer ${TOKEN}`),
  };
  const server = await serve(handlers);
  const port = new URL(server.url).port;
  handlers['/agent/listener'] = (_body, entry) => ({ body: { proof: listenerProof(TOKEN, '127.0.0.1', Number(port), String(entry.headers['x-quotemem-challenge'])) } });
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: `http://localhost:${port}`, QUOTEMEM_TOKEN: TOKEN };
  const doctor = await quotemem(['doctor'], { env, cwd });
  assert.match(doctor.out, /the service accepts the token/);
  const status = await quotemem(['status'], { env, cwd });
  assert.doesNotMatch(status.out, /problem:/);
  assert.ok(server.of('/agent/listener').length >= 2, 'both checked the listener');
  // The check and the token's request went to one address: 127.0.0.1, not whatever a
  // resolver lists first for localhost (::1 on macOS and Windows).
  assert.ok(server.requests.every((r) => r.headers.host === `127.0.0.1:${port}`), JSON.stringify(server.requests.map((r) => [r.route, r.headers.host])));
});

test('doctor and status say what waits for memories, in the service and in the plugins\' queues', async () => {
  const line = '1 save waits for memories since 2026-12-23 10:00. The model\'s reply could not be used.';
  const handlers = {
    '/health': () => ({ body: {} }),
    '/agent/status': () => ({ body: { phase: 'serving', adds: { waiting: 1 }, store: { waiting: [{ saves: 1, line }] } } }),
  };
  const server = await serve(handlers);
  const port = new URL(server.url).port;
  handlers['/agent/listener'] = (_body, entry) => ({ body: { proof: listenerProof(TOKEN, '127.0.0.1', Number(port), String(entry.headers['x-quotemem-challenge'])) } });
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN };
  const queue = path.join(home, '.quotemem', 'cursor', 'queue');
  fs.mkdirSync(queue, { recursive: true });
  const batch = (n, created, extra = {}) => fs.writeFileSync(path.join(queue, `${String(created).padStart(15, '0')}-1-00000${n}-${'a'.repeat(16)}-${'b'.repeat(16)}.json`), JSON.stringify({
    version: 1, request_id: `r${n}`, created, attempts: 0, nextAt: 0, body: { messages: [{ role: 'user', content: 'My kite is orange.' }] }, ...extra,
  }));
  const hourAgo = Date.now() - 3_600_000;
  batch(1, hourAgo, { lastFailure: 'ECONNREFUSED', unreachableAt: hourAgo });
  batch(2, hourAgo + 1000);
  batch(3, hourAgo - 1000, { accepted: true }); // the service holds it
  batch(4, Date.now()); // on its way
  for (const command of ['doctor', 'status']) {
    const { out } = await quotemem([command], { env, cwd });
    assert.ok(out.includes(line), out);
    assert.ok(out.includes(`2 parts of conversations wait in the plugins' queue since ${new Date(hourAgo).toISOString()}. The service did not answer.`), out);
    assert.doesNotMatch(out, /kite/);
  }
  for (const name of fs.readdirSync(queue)) fs.unlinkSync(path.join(queue, name));
  assert.doesNotMatch((await quotemem(['status'], { env, cwd })).out, /queue since/);
});

test('doctor and status check the token in the configured header mode (x-api-key)', async () => {
  const server = await serve({
    '/health': () => ({ body: {} }),
    '/agent/status': statusRoute('x-api-key', TOKEN),
  });
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_HTTP_AUTH_MODE: 'x-api-key' };
  const doctor = await quotemem(['doctor'], { env, cwd });
  assert.equal(doctor.code, 0, doctor.out);
  assert.match(doctor.out, /the service accepts the token/);
  const checked = server.of('/agent/status').length;
  const status = await quotemem(['status'], { env, cwd });
  assert.equal(status.code, 0, status.out);
  assert.match(status.out, /memory service: running/);
  assert.doesNotMatch(status.out, /problem:/);
  assert.equal(server.of('/agent/status').length, checked + 1, 'status checked the token too');
  assert.ok(server.of('/agent/status').every((r) => r.headers['x-api-key'] === TOKEN && !r.headers.authorization));
  assert.ok(!(doctor.out + status.out).includes(TOKEN));
});

/** `quotemem status` against a program with these handlers, in a home whose last start failed. */
async function statusOf(handlers) {
  const server = await serve(handlers);
  const home = freshHome();
  const folder = path.join(home, '.quotemem');
  fs.mkdirSync(folder, { recursive: true });
  fs.writeFileSync(path.join(folder, 'service.log'), `${JSON.stringify({ status: 'failed', code: 'key_missing', message: 'The key is missing' })}\n`);
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN };
  return quotemem(['status'], { env, cwd: path.join(home, 'project') });
}

const says = (document) => () => ({ body: { service: 'quotemem', ...document } });

test('status says of a service that refuses that it is not ready, and why, not that it is down', async () => {
  const refusing = (status) => ({ '/health': () => ({ status, body: { code: 'service_unhealthy' } }) });
  const busy = await statusOf({ ...refusing(503), '/agent/status': says({ phase: 'serving' }) });
  assert.match(busy.out, /memory service: answers, but is not ready\n/);
  assert.ok(busy.code === 1 && busy.out.includes('(/health 503)') && !/not running|why:|problem:/.test(busy.out), busy.out);
  const probe = { ok: false, role: 'chat', part: 'judge', code: 'http_401', hint: 'Check QUOTEMEM_JUDGE_API_KEY' };
  const waiting = await statusOf({ ...refusing(503), '/agent/status': says({ phase: 'probing', probe }) });
  assert.match(waiting.out, /memory service: starting \(not ready yet\)\n/);
  assert.match(waiting.out, /why: It waits for the judge model\. Check QUOTEMEM_JUDGE_API_KEY \(http_401\)\. /);
});

test('status takes another program on the port for no service of this user, whatever it answers', async () => {
  for (const status of [404, 401, 500, 503]) {
    const said = await statusOf({
      '/health': () => ({ status, body: 'no such page' }), '/agent/listener': () => ({ status: 404, body: '' }),
      '/agent/status': () => ({ status: 404, body: '' }),
    });
    assert.match(said.out, /memory service: not running\n/, said.out);
    assert.match(said.out, /why: The key is missing\.\n/);
    assert.match(said.out, /problem: no token and no memory data were sent/);
    assert.equal(said.code, 1);
  }
});

test('status says that a running service can save nothing for its disk', async () => {
  for (const [store, words] of [[{ disk: 'storage_full' }, /problem: the disk is full: /],
    [{ unavailable: 'storage_failed' }, /problem: the disk with the memories cannot be read/]]) {
    const said = await statusOf({ '/health': () => ({ body: {} }), '/agent/status': says({ phase: 'serving', store }) });
    assert.match(said.out, /memory service: running\n/);
    assert.match(said.out, words);
    assert.equal(said.code, 1);
  }
});

test('status and doctor say that a disk takes nothing new, the service\'s or a plugin\'s', { skip: process.platform === 'win32' ? 'POSIX modes' : false }, async (t) => {
  let store = {};
  const server = await serve({ '/health': () => ({ body: {} }), '/agent/status': () => ({ body: { service: 'quotemem', phase: 'serving', store } }) });
  const home = freshHome();
  const plugin = path.join(home, '.quotemem', 'codex');
  fs.mkdirSync(path.join(plugin, 'sessions'), { recursive: true });
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN };
  const told = (command) => quotemem([command], { env, cwd: path.join(home, 'project') });
  const refuses = /the plugins cannot write in .*codex \(EACCES\): nothing new is saved/;
  for (const command of ['status', 'doctor']) assert.doesNotMatch((await told(command)).out, /cannot write|disk is full/);
  assert.deepEqual(fs.readdirSync(plugin), ['sessions'], 'the look leaves nothing behind');
  store = { disk: 'storage_full' };
  const full = await told('doctor');
  assert.match(full.out, /FAIL {2}the disk is full: nothing new is saved/);
  assert.equal(full.code, 1);
  store = {};
  fs.chmodSync(plugin, 0o500);
  t.after(() => fs.chmodSync(plugin, 0o700));
  assert.match((await told('status')).out, /problem: the plugins cannot write in/);
  assert.match((await told('doctor')).out, refuses);
});

/** A folder with a fake `uvx` that records its arguments and stdin, then exits with QM_FAKE_UVX_EXIT. */
function fakeUvx(home) {
  const bin = path.join(home, 'fake-bin');
  fs.mkdirSync(bin, { recursive: true });
  const script = [
    '#!/bin/sh',
    'printf "%s\\n" "$@" > "$QM_FAKE_UVX_ARGS"',
    'cat > "$QM_FAKE_UVX_STDIN"',
    'echo "fake uvx out"',
    'echo "fake uvx err" >&2',
    'exit "${QM_FAKE_UVX_EXIT:-0}"',
    '',
  ].join('\n');
  fs.writeFileSync(path.join(bin, 'uvx'), script, { mode: 0o755 });
  return bin;
}

for (const command of ['check', 'report']) {
  test(`${command} explains when uv cannot get the service`, {
    skip: process.platform === 'win32' ? 'POSIX shell fake' : false,
  }, async (t) => {
    const home = freshHome();
    fs.writeFileSync(path.join(home, 'uvx'), [
      '#!/bin/sh',
      'printf "%s" "$OUT"',
      'printf "%s" "$ERR" >&2',
      'exit "$CODE"',
      '',
    ].join('\n'), { mode: 0o755 });
    const run = (code, err, out = '') => quotemem([command], {
      cwd: path.join(home, 'project'),
      env: { PATH: home, HOME: home, USERPROFILE: home, CODE: String(code), ERR: err, OUT: out },
    });
    for (const [why, code, err] of [
      ['offline', 2, 'error: Request failed after 3 retries\n  Caused by: Network unreachable\n'],
      ['old Python', 1, '  × Aucune solution\n  ╰─▶ Python 3.10 ne suffit pas, il faut 3.12'],
    ]) {
      await t.test(why, async () => {
        const result = await run(code, err);
        assert.equal(result.code, code);
        assert.equal(result.out, '');
        assert.ok(result.err.startsWith(err.trimEnd() + '\n'), result.err);
        const hint = result.err.slice(err.length).trim();
        assert.ok(hint.startsWith(`quotemem ${command}:`), hint);
        assert.match(hint, /network.*Python 3\.12.*uv python install 3\.12/);
      });
    }
    const failure = '{"status":"failed","message":"Impossible de lire le fichier."}\n';
    for (const [code, err, out] of [
      [1, 'error: local file\n' + failure, ''],
      [2, `usage: quotemem ${command}\nquotemem ${command}: error: unknown flag\n`, ''],
      [1, 'Warnung: Zeitlimit erreicht\n', '{"ok":false}\n'],
      [0, 'error: first attempt failed\n', '{"ok":true}\n'],
    ]) {
      assert.deepEqual(await run(code, err, out), { code, err, out });
    }
  });
}

test('doctor counts unmatched person decisions and asks for their details', {
  skip: process.platform === 'win32' ? 'POSIX shell fake' : false,
}, async () => {
  const home = freshHome();
  const data = path.join(home, 'rebuilt');
  const args = path.join(home, 'uvx-args');
  const env = {
    PATH: `${fakeUvx(home)}${path.delimiter}${process.env.PATH}`, HOME: home, USERPROFILE: home,
    QM_FAKE_UVX_ARGS: args, QM_FAKE_UVX_STDIN: path.join(home, 'uvx-stdin'),
    QUOTEMEM_USER_ID: 'alice', QUOTEMEM_URL: DOWN_URL, QUOTEMEM_DATA_DIR: data,
  };
  fs.mkdirSync(path.join(data, 'rebuild'), { recursive: true });
  for (const [count, words] of [[1, '1 person decision'], [2, '2 person decisions']]) {
    fs.writeFileSync(path.join(data, 'rebuild', 'state.json'),
      JSON.stringify({ missed_people: Array(count).fill({ action: 'merge' }) }));
    const result = await quotemem(['doctor'], { env, cwd: path.join(home, 'project') });
    assert.ok(result.out.includes(`Rebuild could not apply ${words}.`));
    assert.ok(result.out.includes('fake uvx out'));
    assert.deepEqual(fs.readFileSync(args, 'utf8').trim().split('\n').slice(-6),
      ['memories', '--data-dir', data, '--missed-people', '--user', 'alice']);
  }
});

test('a blocked plugin port leaves the user known for an explicit service URL', {
  skip: process.platform === 'win32' ? 'POSIX shell fake' : false,
}, async () => {
  const home = freshHome();
  const args = path.join(home, 'uvx-args');
  const env = {
    PATH: `${fakeUvx(home)}${path.delimiter}${process.env.PATH}`, HOME: home, USERPROFILE: home,
    QM_FAKE_UVX_ARGS: args, QM_FAKE_UVX_STDIN: path.join(home, 'uvx-stdin'),
    QUOTEMEM_USER_ID: 'alice', QUOTEMEM_URL: 'http://127.0.0.1:10080',
  };
  const url = 'https://memory.example.com';
  const run = await quotemem(['memories', '--url', url], { env, cwd: path.join(home, 'project') });
  assert.equal(run.code, 0, run.err);
  assert.deepEqual(fs.readFileSync(args, 'utf8').trim().split('\n').slice(-4),
    ['--url', url, '--user', 'alice']);
});

test('service commands: handed to `uvx --from quotemem==<this version> quotemem` with their arguments, stdio and exit code', { skip: process.platform === 'win32' ? 'POSIX shell fake' : false }, async () => {
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const bin = fakeUvx(home);
  const argsFile = path.join(home, 'uvx-args');
  const stdinFile = path.join(home, 'uvx-stdin');
  const env = { PATH: `${bin}${path.delimiter}${process.env.PATH}`, HOME: home, USERPROFILE: home, QM_FAKE_UVX_ARGS: argsFile, QM_FAKE_UVX_STDIN: stdinFile, QUOTEMEM_USER_ID: 'quei' };
  const cases = [
    ['serve', '--port', '9000', '--data-dir', 'my dir'],
    ['check'],
    ['format', '--data-dir', 'my dir', '--json'],
    ['format', '--undo', '--data-dir', 'my dir', '--json'],
    ['report', '--data-dir', 'my dir', '--out', 'my report.txt'],
    ['memories', '--user', 'alice', '--status', 'all', '--limit', '5', '--json'],
    ['memories', '--data-dir', 'my dir', '--html', 'my memories.html'],
    ['export', '--out', 'journal.jsonl'],
    ['rebuild', '--from', 'old', '--dry-run'],
    ['delete-user', 'alice'],
    ['repair', 'alice', '--inspect'],
    ['bench', 'serve', '--workspace', './ws', '--help'],
    ['cloud', 'status', '--json'],
    ['place', 'model', 'status', '--json'],
    ['place', 'build', '--help'],
    ['phone', 'status'],
    ['forget', '--help'],
    ['compact', '--help'],
    ['settings', 'set', 'privacy_data', 'off'],
    ['remove-kept', '--stop'],
  ];
  for (const [index, args] of cases.entries()) {
    const run = await quotemem(args, { env: { ...env, QM_FAKE_UVX_EXIT: String(index + 3) }, cwd, input: `stdin ${index}\n` });
    assert.equal(run.code, index + 3, `${args[0]}: the exit code is uvx's`);
    // `memories` without --user lists the plugins' user, not the service's `default`.
    const sent = args[0] === 'memories' && !args.includes('--user') ? [...args, '--user', 'quei'] : args;
    const extra = args[0] === 'bench' ? '[bench]' : '';
    const offline = args[0] === 'format' ? ['--offline'] : [];
    assert.deepEqual(fs.readFileSync(argsFile, 'utf8').split('\n').slice(0, -1),
      [...offline, '--from', `quotemem${extra}==${VERSION}`, 'quotemem', ...sent],
      `${args[0]}: pinned to this version with the arguments unchanged`);
    assert.equal(fs.readFileSync(stdinFile, 'utf8'), `stdin ${index}\n`, `${args[0]}: stdin is passed on`);
    assert.equal(run.out, 'fake uvx out\n');
    assert.equal(run.err, 'fake uvx err\n');
  }
  // The plugin's own commands stay here.
  const version = await quotemem(['--version'], { env, cwd });
  assert.equal(version.code, 0);
  assert.ok(!fs.readFileSync(argsFile, 'utf8').includes('--version'));
});

test('doctor --compact hands `quotemem compact` to uvx with the other arguments', { skip: process.platform === 'win32' ? 'POSIX shell fake' : false }, async () => {
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const bin = fakeUvx(home);
  const argsFile = path.join(home, 'uvx-args');
  const env = { PATH: `${bin}${path.delimiter}${process.env.PATH}`, HOME: home, USERPROFILE: home, QM_FAKE_UVX_ARGS: argsFile, QM_FAKE_UVX_STDIN: path.join(home, 'uvx-stdin'), QM_FAKE_UVX_EXIT: '0' };
  const run = await quotemem(['doctor', '--compact', '--data-dir', 'my dir'], { env, cwd, input: '' });
  assert.equal(run.code, 0, run.err);
  assert.deepEqual(fs.readFileSync(argsFile, 'utf8').split('\n').slice(0, -1), ['--from', `quotemem==${VERSION}`, 'quotemem', 'compact', '--data-dir', 'my dir']);
});

test('doctor: says when records of forgets wait and when the store should be compacted', async () => {
  const scrub = { pending_scopes: 2, upgrade_scopes: 1, last_error: 'storage_conflict', compact_advised: true };
  const server = await serve({
    '/health': () => ({ body: {} }),
    '/agent/status': () => ({ body: { phase: 'serving', store: { records_scrub: scrub } } }),
  });
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN };
  const told = await quotemem(['doctor'], { env, cwd });
  assert.match(told.out, /note {2}the records of earlier forgets are still being deleted in the background for 2 user\(s\) \(last error: storage_conflict; tried again later\)/);
  assert.match(told.out, /note {2}this store holds forgets an earlier version made: [^\n]*`quotemem doctor --compact`/);
  Object.assign(scrub, { pending_scopes: 0, last_error: null, compact_advised: false });
  const quiet = await quotemem(['doctor'], { env, cwd });
  assert.doesNotMatch(quiet.out, /earlier forgets|doctor --compact/);
});

test('doctor: names the copy of the store that a stopped compaction left', async () => {
  const server = await serve({ '/health': () => ({ body: {} }) });
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const workspace = path.join(home, '.local', 'share', 'quotemem', 'workspace');
  fs.mkdirSync(workspace, { recursive: true });
  const marker = path.join(workspace, 'compacting.json');
  fs.writeFileSync(path.join(workspace, 'memory.db'), 'the store');
  fs.writeFileSync(path.join(workspace, 'hb-system.db.compact'), 'a copy');
  const ended = spawnSync(process.execPath, ['-e', '']).pid;
  fs.writeFileSync(marker, JSON.stringify({ pid: ended, started_at: 1 }));
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url };
  const stopped = await quotemem(['doctor'], { env, cwd });
  assert.match(stopped.out, /FAIL {2}a stopped `quotemem compact` left hb-system\.db\.compact in [^\n]*workspace, a copy of the store that later forgets do not reach: the service removes it when it next starts/);
  fs.writeFileSync(marker, JSON.stringify({ pid: process.pid, started_at: 1 }));
  const running = await quotemem(['doctor'], { env, cwd });
  assert.match(running.out, new RegExp(`note {2}\`quotemem compact\` \\(pid ${process.pid}\\) is rewriting the store`));
  assert.doesNotMatch(running.out, /a stopped `quotemem compact`/);
  fs.rmSync(path.join(workspace, 'hb-system.db.compact'));
  const clean = await quotemem(['doctor'], { env, cwd });
  assert.doesNotMatch(clean.out, /a stopped `quotemem compact`|is rewriting the store/);
});

/** A fake `uvx` that writes its environment and arguments to files, and exits 0. */
function envUvx(home) {
  const bin = path.join(home, 'env-bin');
  fs.mkdirSync(bin, { recursive: true });
  fs.writeFileSync(path.join(bin, 'uvx'), '#!/bin/sh\nenv > "$QM_FAKE_UVX_ENV"\nprintf "%s\\n" "$@" > "$QM_FAKE_UVX_ARGS"\n', { mode: 0o755 });
  return bin;
}

test('service commands: memories, repair and delete-user get the plugins\' URL and token; service.env\'s token goes only to a service on this computer', { skip: process.platform === 'win32' ? 'POSIX shell fake' : false }, async () => {
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const bin = envUvx(home);
  const envOut = path.join(home, 'uvx-env');
  const argsOut = path.join(home, 'uvx-args');
  const dir = path.join(home, '.quotemem');
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  const write = (file, text) => fs.writeFileSync(file, text, { mode: 0o600 });
  write(path.join(dir, 'service.env'), 'QUOTEMEM_TOKEN=service-env-token\nQUOTEMEM_HTTP_AUTH_SECRET=service-env-secret\nQUOTEMEM_DATA_DIR=~/store\nQUOTEMEM_CHAT_MODEL=m1\nQUOTEMEM_CHAT_API_KEY=fixture-key\n');
  write(path.join(home, 'remote-token'), 'remote-file-token\n');
  const base = { PATH: `${bin}${path.delimiter}${process.env.PATH}`, HOME: home, USERPROFILE: home, QM_FAKE_UVX_ENV: envOut, QM_FAKE_UVX_ARGS: argsOut, QUOTEMEM_AUTOSTART: '0' };
  /** What one command hands to uvx, with `hostFile` as ~/.quotemem/env (none when null). */
  const forwarded = async (args, env = {}, hostFile = null) => {
    fs.rmSync(path.join(dir, 'env'), { force: true });
    if (hostFile !== null) write(path.join(dir, 'env'), hostFile);
    const run = await quotemem(args, { env: { ...base, ...env }, cwd });
    assert.equal(run.code, 0, run.err);
    const text = fs.readFileSync(envOut, 'utf8');
    const vars = Object.fromEntries(text.split('\n').filter((line) => line.includes('=')).map((line) => [line.slice(0, line.indexOf('=')), line.slice(line.indexOf('=') + 1)]));
    assert.equal(`${run.out}${run.err}`, '', 'nothing is printed, no token either');
    return { vars, text, args: fs.readFileSync(argsOut, 'utf8').split('\n').slice(0, -1) };
  };
  const CLIENT = [['memories'], ['repair', '--user-id', 'alice', '--inspect'], ['delete-user', '--user-id', 'alice', '--yes'], ['cloud', 'sync'],
    ['forget', '--conversation', 'c1'], ['phone'], ['place', 'model'], ['settings'], ['remove-kept']];
  const REMOTE = 'QUOTEMEM_URL=https://memory.example.com\nQUOTEMEM_USER_ID=bob\n';
  const leaked = (run) => ['service-env-token', 'service-env-secret'].filter((token) => run.text.includes(token));

  for (const args of CLIENT) {
    // The service on this computer (the default URL): service.env's token,
    // as the plugins send it, and its data folder.
    const local = await forwarded(args);
    assert.equal(local.vars.QUOTEMEM_TOKEN, 'service-env-token', `${args[0]}: the local service's token`);
    assert.equal(local.vars.QUOTEMEM_HTTP_AUTH_SECRET, undefined);
    assert.equal(local.vars.QUOTEMEM_URL, 'http://127.0.0.1:28765', 'the default URL, as checked');
    assert.equal(local.vars.QUOTEMEM_DATA_DIR, '~/store');
    assert.equal(local.vars.QUOTEMEM_CHAT_MODEL, 'm1');
    // A service on another computer, named only in ~/.quotemem/env: its URL
    // and user reach the command, service.env's token never does.
    const remote = await forwarded(args, {}, REMOTE);
    assert.equal(remote.vars.QUOTEMEM_URL, 'https://memory.example.com', `${args[0]}: the URL of ~/.quotemem/env`);
    assert.equal(remote.vars.QUOTEMEM_USER_ID, 'bob');
    assert.deepEqual(leaked(remote), [], `${args[0]}: no local token for a remote service`);
    // Its token file, named only in ~/.quotemem/env.
    const named = await forwarded(args, {}, `${REMOTE}QUOTEMEM_TOKEN_FILE=~/remote-token\n`);
    assert.equal(named.vars.QUOTEMEM_TOKEN, 'remote-file-token', `${args[0]}: the token of QUOTEMEM_TOKEN_FILE`);
    assert.equal(named.vars.QUOTEMEM_TOKEN_FILE, '~/remote-token');
    assert.deepEqual(leaked(named), []);
  }
  const remoteList = await forwarded(['memories'], {}, REMOTE);
  assert.deepEqual(remoteList.args.slice(-2), ['--user', 'bob'], 'memories lists the plugins\' user');

  // The plugins' order: this environment first, then ~/.quotemem/env; other
  // QUOTEMEM_* values of ~/.quotemem/env fill in, and never replace service.env's.
  const shell = await forwarded(['memories'], { QUOTEMEM_URL: 'http://127.0.0.1:9100', QUOTEMEM_USER_ID: 'carol' }, `${REMOTE}QUOTEMEM_DEBUG=1\nQUOTEMEM_CHAT_MODEL=m2\n`);
  assert.equal(shell.vars.QUOTEMEM_URL, 'http://127.0.0.1:9100');
  assert.equal(shell.vars.QUOTEMEM_USER_ID, 'carol');
  assert.deepEqual(shell.args.slice(-2), ['--user', 'carol']);
  assert.equal(shell.vars.QUOTEMEM_TOKEN, 'service-env-token', 'a service on this computer');
  assert.equal(shell.vars.QUOTEMEM_DEBUG, '1');
  assert.equal(shell.vars.QUOTEMEM_CHAT_MODEL, 'm1');
  // A token in this environment wins, for any service, as in the plugins.
  assert.equal((await forwarded(['memories'], { QUOTEMEM_TOKEN: 'shell-token' })).vars.QUOTEMEM_TOKEN, 'shell-token');
  const shellRemote = await forwarded(['repair', '--user-id', 'alice'], { QUOTEMEM_HTTP_AUTH_SECRET: 'shell-secret' }, REMOTE);
  assert.equal(shellRemote.vars.QUOTEMEM_TOKEN, 'shell-secret');
  assert.deepEqual(leaked(shellRemote), []);
  // A token file that cannot be read is passed on, so the command says so.
  const missing = await forwarded(['memories'], {}, `${REMOTE}QUOTEMEM_TOKEN_FILE=~/no-such-token\n`);
  assert.equal(missing.vars.QUOTEMEM_TOKEN, undefined);
  assert.equal(missing.vars.QUOTEMEM_TOKEN_FILE, '~/no-such-token');
  assert.deepEqual(leaked(missing), []);

  // The URL on the command line decides where the token may go.
  for (const args of [['repair', '--user-id', 'alice', '--url', 'https://other.example.com'], ['memories', '--url=https://other.example.com'], ['delete-user', '--user-id', 'alice', '--ur', 'https://other.example.com']]) {
    const other = await forwarded(args);
    assert.deepEqual(leaked(other), [], `${args.join(' ')}: no local token for another computer`);
    assert.equal(other.vars.QUOTEMEM_TOKEN, undefined);
  }
  // --ur= and QUOTEMEM_URL: neither service.env's token nor its secret reaches a remote service.
  for (const [args, env] of [[['memories', '--ur=https://other.example.com'], {}], [['repair', '--user-id', 'alice'], { QUOTEMEM_URL: 'https://other.example.com' }],
    [['delete-user', '--user-id', 'alice', '--url', 'https://other.example.com'], {}]]) {
    const other = await forwarded(args, env);
    assert.deepEqual(leaked(other), [], `${args.join(' ')}`);
    assert.equal(other.vars.QUOTEMEM_TOKEN, undefined);
    assert.equal(other.vars.QUOTEMEM_HTTP_AUTH_SECRET, undefined);
  }
  assert.equal((await forwarded(['memories', '--ur=http://localhost:9200'])).vars.QUOTEMEM_TOKEN, 'service-env-token');
  // A URL Node reads as this computer and the service's commands as another
  // host (a backslash in the host): no token and no token file at all, not
  // even the shell's.
  const BACKSLASH = 'http://127.0.0.1:8765\\.evil.example.com';
  for (const [args, env, hostFile] of [
    [['memories', '--url', BACKSLASH], {}, null],
    [['delete-user', '--user-id', 'alice', `--ur=${BACKSLASH}`], { QUOTEMEM_TOKEN: 'shell-token' }, null],
    [['repair', '--user-id', 'alice'], {}, `QUOTEMEM_URL=${BACKSLASH}
QUOTEMEM_TOKEN_FILE=~/remote-token
`],
    [['memories'], { QUOTEMEM_URL: BACKSLASH, QUOTEMEM_HTTP_AUTH_SECRET: 'shell-secret' }, null],
  ]) {
    const bad = await forwarded(args, env, hostFile);
    assert.deepEqual(leaked(bad), [], args.join(' '));
    assert.ok(!['shell-token', 'shell-secret', 'remote-file-token'].some((token) => bad.text.includes(token)), args.join(' '));
    assert.equal(bad.vars.QUOTEMEM_TOKEN, undefined);
    assert.equal(bad.vars.QUOTEMEM_TOKEN_FILE, undefined);
  }
  // Hosts Node rewrites (to 127.0.0.1 or [::1]) while the service's commands
  // connect to them as written: no token at all, whichever way they come.
  for (const url of ['http://127.0.0.1.:8765', 'http://127.1.:8765', 'http://localhost.:8765', 'http://0x7f.0.0.1:8765', 'http://2130706433:8765', 'http://[0:0:0:0:0:0:0:1]:8765']) {
    for (const [args, env] of [[['memories', '--url', url], {}], [['repair', '--user-id', 'alice', `--ur=${url}`], {}], [['delete-user', '--user-id', 'alice'], { QUOTEMEM_URL: url }]]) {
      const rewritten = await forwarded(args, env);
      assert.deepEqual(leaked(rewritten), [], `${args.join(' ')} ${JSON.stringify(env)}`);
      assert.equal(rewritten.vars.QUOTEMEM_TOKEN, undefined, url);
    }
  }
  // The command gets the URL as it was checked, in QUOTEMEM_URL and in every --url.
  const checked = await forwarded(['memories', '--url', 'HTTP://LOCALHOST:9200/', '--ur=http://localhost:9200']);
  assert.deepEqual(checked.args.slice(3, 7), ['memories', '--url', 'http://localhost:9200', '--ur=http://localhost:9200']);
  assert.equal(checked.vars.QUOTEMEM_URL, 'http://localhost:9200');
  assert.equal(checked.vars.QUOTEMEM_TOKEN, 'service-env-token');
  // Another data folder than the agents' service has: nothing that leads to that service, by
  // whichever way the folder is named. The person and the model settings stay.
  const HOST = 'QUOTEMEM_URL=http://127.0.0.1:9000\nQUOTEMEM_USER_ID=bob\nQUOTEMEM_TOKEN_FILE=~/remote-token\n';
  const two = path.join(home, 'two');
  const otherFolder = async (args, env) => {
    const other = await forwarded(args, env, HOST);
    const found = Object.entries(other.vars).filter(([name]) => /^QUOTEMEM_(?:URL|TOKEN|TOKEN_FILE|HTTP_AUTH_SECRET|DATA_DIR)$/.test(name));
    assert.deepEqual(Object.fromEntries(found), { QUOTEMEM_DATA_DIR: '~/store', ...env }, args.join(' '));
    assert.equal(other.vars.QUOTEMEM_USER_ID, 'bob');
    assert.equal(other.vars.QUOTEMEM_CHAT_MODEL, 'm1');
    assert.deepEqual(other.args.slice(3, 3 + args.length), args, 'the arguments are handed on as typed');
  };
  for (const [args, env] of [
    ...CLIENT.map((command) => [[...command, '--data-dir', two], {}]),
    [['forget', '--data-dir=~/two', '--id', 'x'], {}], [['settings', '--data', '../two'], {}],
    [['settings', '--data-dir', two, '--url', 'http://127.0.0.1:9200/'], {}],
    [['memories', '--data-dir', two], { QUOTEMEM_URL: 'http://127.0.0.1:9200', QUOTEMEM_TOKEN: 'shell-token' }],
  ]) await otherFolder(args, env);
  // The folder of the agents' service, written in another way, is not another one; and the
  // folder in service.env counts before the variable of this shell.
  fs.mkdirSync(path.join(home, 'store'));
  fs.symlinkSync(path.join(home, 'store'), path.join(home, 'linked'));
  for (const [args, env] of [[['forget', '--id', 'x', '--data-dir', path.join(home, 'linked')], {}], [['settings', '--data-dir=~/two/../store'], {}], [['settings'], { QUOTEMEM_DATA_DIR: two }]]) {
    const same = await forwarded(args, env);
    assert.equal(same.vars.QUOTEMEM_TOKEN, 'service-env-token', args.join(' '));
    assert.equal(same.vars.QUOTEMEM_URL, 'http://127.0.0.1:28765');
  }
  const serviceEnv = fs.readFileSync(path.join(dir, 'service.env'), 'utf8');
  write(path.join(dir, 'service.env'), serviceEnv.replace('QUOTEMEM_DATA_DIR=~/store\n', ''));
  await otherFolder(['settings'], { QUOTEMEM_DATA_DIR: two });
  const usual = await forwarded(['settings'], { QUOTEMEM_DATA_DIR: '~/.local/share/quotemem' });
  assert.equal(usual.vars.QUOTEMEM_TOKEN, 'service-env-token', 'the folder the agents\' service has without a setting');
  write(path.join(dir, 'service.env'), serviceEnv);
  // An empty --url= counts as none, as for the service's commands: QUOTEMEM_URL, else the default, decides.
  assert.equal((await forwarded(['memories', '--url='])).vars.QUOTEMEM_TOKEN, 'service-env-token', 'the default URL, on this computer');
  assert.equal((await forwarded(['memories', '--url', '  '])).vars.QUOTEMEM_TOKEN, 'service-env-token', 'a blank one too');
  const emptyRemote = await forwarded(['memories', '--ur='], {}, REMOTE);
  assert.deepEqual(leaked(emptyRemote), []);
  assert.equal(emptyRemote.vars.QUOTEMEM_URL, 'https://memory.example.com');
  assert.equal((await forwarded(['memories', '--url', 'http://localhost:9200'])).vars.QUOTEMEM_TOKEN, 'service-env-token');
  assert.equal((await forwarded(['memories', '--url', 'http://127.0.0.1:9200'], {}, REMOTE)).vars.QUOTEMEM_TOKEN, 'service-env-token', 'a --url on this computer gets its token, whatever QUOTEMEM_URL says');

  // Other service commands keep service.env's settings for the service itself.
  const served = await forwarded(['serve'], {}, REMOTE);
  assert.equal(served.vars.QUOTEMEM_TOKEN, 'service-env-token');
  assert.equal(served.vars.QUOTEMEM_URL, undefined);
});

test('service commands without uvx: one line saying how to get it', async () => {
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const empty = path.join(home, 'empty-bin');
  fs.mkdirSync(empty);
  for (const command of ['serve', 'bench']) {
    const run = await quotemem([command, '--port', '0'], { env: { PATH: empty, HOME: home, USERPROFILE: home }, cwd });
    assert.equal(run.code, 127);
    assert.equal(run.out, '');
    assert.equal(run.err.split('\n').filter(Boolean).length, 1, run.err);
    assert.match(run.err, new RegExp(`^quotemem: \`quotemem ${command}\` runs the Python service through uvx, which is not on PATH; install uv \\(https://docs\\.astral\\.sh/uv/\\) or run \`pipx run --spec 'quotemem${command === 'bench' ? '\\[bench\\]' : ''}==${VERSION.replaceAll('.', '\\.')}' quotemem ${command}\`\\n$`));
  }
});

test('service commands run with the desktop app\'s Python that runtime.json records for this version; bench, which needs its extra, still goes to uvx', { skip: process.platform === 'win32' ? 'POSIX shell fake' : false }, async () => {
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const python = path.join(home, 'QuoteMem 应用', 'python', 'bin', 'python3');
  fs.mkdirSync(path.dirname(python), { recursive: true });
  fs.writeFileSync(python, '#!/bin/sh\nprintf "%s\\n" "$@" > "$QM_FAKE_UVX_ARGS"\nprintf "%s" "$NO_PROXY" > "$QM_FAKE_NO_PROXY"\nexit 4\n', { mode: 0o755 });
  const record = path.join(home, '.quotemem', 'runtime.json');
  fs.mkdirSync(path.dirname(record), { recursive: true, mode: 0o700 });
  fs.writeFileSync(record, JSON.stringify({ release: VERSION, python }), { mode: 0o600 });
  const argsFile = path.join(home, 'args');
  const noProxyFile = path.join(home, 'no-proxy');
  const env = {
    PATH: `${fakeUvx(home)}${path.delimiter}${process.env.PATH}`, HOME: home, USERPROFILE: home,
    QM_FAKE_UVX_ARGS: argsFile, QM_FAKE_UVX_STDIN: path.join(home, 'stdin'), QM_FAKE_NO_PROXY: noProxyFile, HTTPS_PROXY: 'http://proxy.example:8080',
  };
  const sent = () => fs.readFileSync(argsFile, 'utf8').split('\n').slice(0, -1);
  const check = await quotemem(['check'], { env, cwd });
  assert.equal(check.code, 4, 'the exit code is the app Python\'s');
  assert.deepEqual(sent(), ['-I', '-X', 'utf8', '-m', 'quotemem', 'check']);
  assert.equal(fs.readFileSync(noProxyFile, 'utf8'), '127.0.0.1,localhost,::1');
  const served = await quotemem(['serve', '--port', '9000'], { env, cwd });
  assert.equal(served.code, 4);
  assert.deepEqual(sent(), ['-I', '-X', 'utf8', '-m', 'quotemem', 'serve', '--port', '9000']);
  const bench = await quotemem(['bench', '--help'], { env, cwd });
  assert.equal(bench.code, 0, 'the fake uvx');
  assert.deepEqual(sent().slice(0, 4), ['--from', `quotemem[bench]==${VERSION}`, 'quotemem', 'bench']);
  fs.writeFileSync(record, JSON.stringify({ release: '0.0.1', python }), { mode: 0o600 });
  const other = await quotemem(['check'], { env, cwd });
  assert.equal(other.code, 0, 'another release\'s app is not used');
  assert.deepEqual(sent(), ['--from', `quotemem==${VERSION}`, 'quotemem', 'check']);
});

test('start: listed in the help, has its own, takes no arguments, and asks for setup first', async () => {
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home };
  const help = await quotemem(['--help'], { env, cwd });
  assert.match(help.out, /\n {2}quotemem start {2,}start the memory service now and wait until\n {20,}it serves \(the desktop app does at sign-in\)\n/);
  const own = await quotemem(['start', '--help'], { env, cwd });
  assert.equal(own.code, 0);
  assert.match(own.out, /^usage: quotemem start\n/);
  const extra = await quotemem(['start', 'now'], { env, cwd });
  assert.equal(extra.code, 2);
  assert.match(extra.err, /`quotemem start --help` shows how it is used/);
  const notSetUp = await quotemem(['start'], { env, cwd });
  assert.equal(notSetUp.code, 3);
  assert.equal(notSetUp.err, 'quotemem start: QuoteMem is not set up yet: run `quotemem setup` once\n');
  assert.ok(!fs.existsSync(path.join(home, '.quotemem', 'runtime.json')), 'a package outside the desktop app records no runtime');
});

test('help lists the plugin commands and the service commands; doctor reports uvx and the service', { skip: process.platform === 'win32' ? 'POSIX shell fake' : false }, async () => {
  const home = freshHome();
  const cwd = path.join(home, 'project');
  const help = await quotemem(['--help'], { env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home }, cwd });
  assert.equal(help.code, 0);
  assert.match(help.out, /plugin commands:\n {2}quotemem install/);
  assert.match(help.out, /service commands \(run as `uvx quotemem <command> \.\.\.` with the settings of\n~\/\.quotemem\/service\.env; they need uv\):/);
  assert.match(help.out, /quotemem setup +give the memory service its models, keys,\n +thinking and review, once/);
  for (const command of ['setup', 'status', 'stop', 'serve', 'check', 'memories', 'export', 'rebuild', 'delete-user', 'repair', 'bench', 'cloud', 'install', 'mcp', 'hook', 'doctor']) {
    assert.match(help.out, new RegExp(`quotemem ${command}\\b|\\| ${command}\\b`), command);
  }
  assert.match(help.out, /quotemem import FILE +bring in a chat file \(JSON, JSON Lines, CSV or ZIP\)/);

  const server = await serve({
    '/health': () => ({ body: {} }),
    '/agent/status': statusRoute('authorization', `Bearer ${TOKEN}`),
  });
  const bin = fakeUvx(home);
  const withUvx = await quotemem(['doctor'], { env: { PATH: `${bin}${path.delimiter}${process.env.PATH}`, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_HTTP_AUTH_SECRET: TOKEN }, cwd });
  assert.equal(withUvx.code, 0, withUvx.out);
  assert.ok(withUvx.out.includes(` ok   uvx at ${path.join(bin, 'uvx')}`), withUvx.out);
  assert.match(withUvx.out, /service answers \/health with 200/);
  assert.match(withUvx.out, /the service accepts the token/);
  assert.ok(!withUvx.out.includes('token comes from a file'), 'QUOTEMEM_HTTP_AUTH_SECRET is an environment token');
  assert.ok(!withUvx.out.includes(TOKEN));

  const empty = path.join(home, 'empty-bin');
  fs.mkdirSync(empty, { recursive: true });
  const without = await quotemem(['doctor'], { env: { PATH: empty, HOME: home, USERPROFILE: home, QUOTEMEM_URL: DOWN_URL, QUOTEMEM_TOKEN: TOKEN }, cwd });
  assert.equal(without.code, 1, 'an unreachable service fails the check');
  assert.match(without.out, /note {2}uvx not on PATH: `quotemem serve` and the other service commands need uv/);
  assert.ok(without.out.includes(`; start it with \`quotemem serve --port ${new URL(DOWN_URL).port}\``), `a URL off the default port gets --port: ${without.out}`);
  assert.match(help.out, /quotemem serve \[options\] +run the memory service on 127\.0\.0\.1:28765/);
  assert.match(help.out, /quotemem memories \[--user U\] \[--status S\] \[--json \| --html FILE\]\n +list what is remembered \(read-only\)/);
});

// Hold the wrapper's grace period until both signals have reached it or the service exits.
function grace(home) {
  const file = path.join(home, 'grace.cjs');
  fs.writeFileSync(file, `
    const timer = setTimeout;
    let expire;
    let count = 0;
    global.setTimeout = (wake, ms, ...args) => {
      if (ms !== 500) return timer(wake, ms, ...args);
      expire = wake;
      require('node:fs').writeFileSync(${JSON.stringify(path.join(home, 'armed'))}, '');
      return timer(wake, 120_000);
    };
    process.on('SIGINT', () => {
      if (++count === 2) setImmediate(() => expire());
    });
  `);
  return ['--require', file, CLI, 'serve'];
}

function slowUvx(home) {
  const bin = path.join(home, 'slow-bin');
  fs.mkdirSync(bin, { recursive: true });
  const script = [
    `#!${process.execPath}`,
    "const fs = require('node:fs');",
    'let count = 0;',
    "process.on('SIGINT', () => {",
    '  count += 1;',
    "  fs.writeFileSync(process.env.QM_FAKE_UVX_INTS, String(count));",
    '  if (count === 1) setImmediate(() => process.exit(7));',
    '});',
    "fs.writeFileSync(process.env.QM_FAKE_UVX_READY, 'ready');",
    'setInterval(() => {}, 1000);',
    '',
  ].join('\n');
  fs.writeFileSync(path.join(bin, 'uvx'), script, { mode: 0o755 });
  return bin;
}

test('service commands: a SIGINT sent to the wrapper alone reaches the service once', { skip: process.platform === 'win32' ? 'POSIX signals' : false }, async () => {
  const home = freshHome();
  const bin = slowUvx(home);
  const ints = path.join(home, 'uvx-ints');
  const ready = path.join(home, 'uvx-ready');
  const env = { PATH: `${bin}${path.delimiter}${process.env.PATH}`, HOME: home, USERPROFILE: home, QM_FAKE_UVX_INTS: ints, QM_FAKE_UVX_READY: ready };
  const wrapper = spawn(process.execPath, grace(home), {
    env, cwd: path.join(home, 'project'), stdio: ['ignore', 'pipe', 'pipe']
  });
  const exited = new Promise((resolve) => wrapper.on('exit', (code, signal) => resolve({ code, signal })));
  await waitFor(() => fs.existsSync(ready), 8000, 'the fake service started');
  // Only the wrapper is signalled (kill -INT <pid>, a supervisor): twice.
  wrapper.kill('SIGINT');
  await waitFor(() => fs.existsSync(path.join(home, 'armed')), 30_000, 'SIGINT grace');
  wrapper.kill('SIGINT');
  await waitFor(() => fs.existsSync(ints), 8000, 'the SIGINT passed on');
  const { code, signal } = await exited;
  assert.equal(fs.readFileSync(ints, 'utf8'), '1', 'passed on exactly once');
  assert.equal(signal, null);
  assert.equal(code, 7, "the wrapper exits with the service's code");
});

test('service commands: a Ctrl-C the service got itself is not passed on again', { skip: process.platform === 'win32' ? 'POSIX signals' : false }, async () => {
  const home = freshHome();
  const bin = slowUvx(home);
  const ints = path.join(home, 'uvx-ints');
  const ready = path.join(home, 'uvx-ready');
  const env = { PATH: `${bin}${path.delimiter}${process.env.PATH}`, HOME: home, USERPROFILE: home, QM_FAKE_UVX_INTS: ints, QM_FAKE_UVX_READY: ready };
  // Its own process group, like a terminal's foreground job.
  const wrapper = spawn(process.execPath, grace(home), {
    env, cwd: path.join(home, 'project'), stdio: ['ignore', 'pipe', 'pipe'], detached: true
  });
  const exited = new Promise((resolve) => wrapper.on('exit', (code, signal) => resolve({ code, signal })));
  await waitFor(() => fs.existsSync(ready), 8000, 'the fake service started');
  process.kill(-wrapper.pid, 'SIGINT');
  const { code } = await exited;
  assert.equal(code, 7);
  assert.equal(fs.readFileSync(ints, 'utf8'), '1', 'the service drained within the grace, so nothing more was sent');
});

function blockedHistory() {
  const home = freshHome();
  const env = {
    PATH: `${fakeUvx(home)}${path.delimiter}${process.env.PATH}`, HOME: home,
    USERPROFILE: home, QM_FAKE_UVX_ARGS: path.join(home, 'args'),
    QM_FAKE_UVX_STDIN: path.join(home, 'stdin'),
  };
  const root = path.join(home, '.quotemem');
  const file = path.join(root, 'history-ranges.json');
  fs.mkdirSync(file, { recursive: true });
  return { home, env, file };
}

test('delete-user help keeps pending history even when the main file is blocked', {
  skip: process.platform === 'win32' && 'POSIX shell fake',
}, async () => {
  const { home, env, file } = blockedHistory();
  const pending = path.join(path.dirname(file), 'history-ranges.d', 'one.json');
  fs.mkdirSync(path.dirname(pending));
  fs.writeFileSync(pending, '{}');
  for (const flag of ['--help', '-h', '--he']) {
    const args = ['delete-user', '--user-id', 'alice', flag];
    const result = await quotemem(args, { env, cwd: home });
    assert.ok(fs.existsSync(pending), flag);
    assert.equal(result.code, 0, result.err);
    assert.ok(fs.readFileSync(env.QM_FAKE_UVX_ARGS, 'utf8').endsWith(flag + '\n'));
  }
});

test('delete-user names plugin files that could not be cleared', {
  skip: process.platform === 'win32' && 'POSIX shell fake',
}, async () => {
  const { home, env, file } = blockedHistory();
  const result = await quotemem(['delete-user', '--user-id', 'alice', '--yes'], { env, cwd: home });
  assert.equal(result.code, 1);
  assert.ok(result.err.includes(file), result.err);
  assert.ok(fs.statSync(file).isDirectory());
});
