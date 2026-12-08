#!/usr/bin/env node
// `quotemem install` for desktop apps without hooks (WorkBuddy, Claude
// Desktop, Cherry Studio) and Cursor: detection, the entry written, removal
// of only our own entry, and ~/.quotemem/connected.json. Every run uses a
// temp HOME, so nothing outside the temp folder is read or written.
//
//   node --test integrations/cli/test/install-desktop.test.mjs
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { WINDOWS_ENV, tempDir, waitFor } from '../../core/test/helpers.mjs';
import { DESKTOP_DESCRIPTION, appFile } from '../install.mjs';

const INTEGRATIONS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const CLI = path.join(INTEGRATIONS, 'cli', 'quotemem.mjs');

// A folder name with a space and CJK characters, as a Windows profile or a
// Chinese user's folder may have.
const root = tempDir('qm-desk-');
let seq = 0;
function freshHome() {
  seq += 1;
  const home = path.join(root, `\u7528\u6237 ${seq}`);
  fs.mkdirSync(home, { recursive: true });
  return home;
}

function envFor(home) {
  // XDG_CONFIG_HOME and APPDATA unset: the apps' folders follow HOME.
  return { PATH: process.env.PATH, HOME: home, USERPROFILE: home, APPDATA: path.join(home, 'AppData', 'Roaming'), ...WINDOWS_ENV };
}

function quotemem(args, env) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [CLI, ...args], { env, cwd: env.HOME, stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', reject);
    child.on('exit', (code) => resolve({ code, out, err }));
  });
}

// Where each app keeps its settings on this system, under `home`.
function appDir(home, tool) {
  const roaming = path.join(home, 'AppData', 'Roaming');
  const support = path.join(home, 'Library', 'Application Support');
  const config = path.join(home, '.config');
  const base = process.platform === 'win32' ? roaming : process.platform === 'darwin' ? support : config;
  return {
    workbuddy: path.join(home, '.workbuddy'),
    'claude-desktop': path.join(base, 'Claude'),
    'cherry-studio': path.join(base, 'CherryStudio'),
    cursor: path.join(home, '.cursor'),
  }[tool];
}
const claudeFile = (home) => path.join(appDir(home, 'claude-desktop'), 'claude_desktop_config.json');
const readJson = (file) => JSON.parse(fs.readFileSync(file, 'utf8'));
const exists = (file) => fs.existsSync(file);

const OUR_ENTRY = {
  type: 'stdio',
  command: process.execPath,
  args: [CLI, 'mcp'],
  env: { QUOTEMEM_AUTO: '0' },
  description: DESKTOP_DESCRIPTION,
};

test('detect: lists only the apps whose folder exists, with the file and entry each would get', async () => {
  const home = freshHome();
  const env = envFor(home);
  const none = await quotemem(['install', '--detect', '--json'], env);
  assert.equal(none.code, 0, none.err);
  assert.deepEqual(JSON.parse(none.out).apps, []);
  const plain = await quotemem(['install', '--detect'], env);
  assert.match(plain.out, /No desktop app with MCP settings was found/);

  for (const tool of ['workbuddy', 'claude-desktop', 'cherry-studio', 'cursor']) fs.mkdirSync(appDir(home, tool), { recursive: true });
  fs.writeFileSync(claudeFile(home), JSON.stringify({ mcpServers: { quotemem: { command: 'npx', args: ['-y', 'quotemem', 'mcp'] } } }));
  const found = await quotemem(['install', '--detect', '--json'], env);
  assert.equal(found.code, 0, found.err);
  const result = JSON.parse(found.out);
  assert.deepEqual(result.entry, { command: process.execPath, args: [CLI, 'mcp'], env: { QUOTEMEM_AUTO: '0' }, description: DESKTOP_DESCRIPTION });
  const byTool = Object.fromEntries(result.apps.map((a) => [a.tool, a]));
  assert.deepEqual(Object.keys(byTool), ['workbuddy', 'claude-desktop', 'cherry-studio', 'cursor']);
  assert.equal(byTool.workbuddy.file, path.join(appDir(home, 'workbuddy'), 'mcp.json'));
  assert.deepEqual([byTool.workbuddy.exists, byTool.workbuddy.action, byTool.workbuddy.connected], [false, 'write', false]);
  assert.deepEqual(byTool.workbuddy.entry, OUR_ENTRY);
  assert.equal(byTool['claude-desktop'].file, claudeFile(home));
  assert.deepEqual([byTool['claude-desktop'].exists, byTool['claude-desktop'].replaces], [true, true], 'an npx entry of the user\'s own would be replaced');
  assert.equal(byTool['claude-desktop'].entry.type, undefined, 'Claude Desktop gets no type field');
  assert.equal(byTool['cherry-studio'].action, 'snippet');
  assert.deepEqual(byTool.cursor.entry.args.slice(-1), ['mcp']);
  // Detection writes nothing, not even ~/.quotemem.
  assert.ok(!exists(path.join(home, '.quotemem')));
  assert.ok(!exists(path.join(appDir(home, 'workbuddy'), 'mcp.json')));
});

test('workbuddy: a dry run writes nothing; --write merges, keeps other servers, records the write and keeps the first backup', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = appDir(home, 'workbuddy');
  fs.mkdirSync(dir);
  const file = path.join(dir, 'mcp.json');
  const original = `\uFEFF${JSON.stringify({ mcpServers: { other: { command: 'other.exe' } }, theme: 'dark' }, null, 4)}`;
  fs.writeFileSync(file, original);

  const dry = await quotemem(['install', 'workbuddy'], env);
  assert.equal(dry.code, 0, dry.err);
  assert.match(dry.out, /\[dry run\]/);
  assert.match(dry.out, /QUOTEMEM_AUTO/);
  assert.equal(fs.readFileSync(file, 'utf8'), original);
  assert.ok(!exists(path.join(home, '.quotemem')), 'a dry run records nothing');

  for (let i = 0; i < 2; i += 1) {
    const written = await quotemem(['install', 'workbuddy', '--write'], env);
    assert.equal(written.code, 0, written.err);
    assert.match(written.out, /click Trust for quotemem/);
  }
  const config = readJson(file);
  assert.deepEqual(config, { mcpServers: { other: { command: 'other.exe' }, quotemem: OUR_ENTRY }, theme: 'dark' });
  assert.equal(fs.readFileSync(`${file}.quotemem.bak`, 'utf8'), original, 'the backup holds the file before QuoteMem first changed it');
  const connected = readJson(path.join(home, '.quotemem', 'connected.json'));
  assert.equal(connected.apps.length, 1, 'a rerun does not add a second record');
  assert.deepEqual([connected.apps[0].tool, connected.apps[0].file, connected.apps[0].command], ['workbuddy', file, process.execPath]);

  const detected = JSON.parse((await quotemem(['install', '--detect', '--json'], env)).out);
  assert.equal(detected.apps[0].connected, true);
});

test('workbuddy: the folder of an earlier release is used when it is the one there; no folder means nothing is created', async () => {
  const home = freshHome();
  const env = envFor(home);
  const missing = await quotemem(['install', 'workbuddy', '--write'], env);
  assert.equal(missing.code, 1);
  assert.match(missing.err, /WorkBuddy was not found on this computer/);
  assert.match(missing.err, /"mcpServers"/, 'the entry to add by hand is shown');
  assert.ok(!exists(path.join(home, '.workbuddy')) && !exists(path.join(home, '.workbuddy-ai')), 'the app folder is never created');
  const dry = await quotemem(['install', 'workbuddy'], env);
  assert.equal(dry.code, 0, 'a dry run only prints');

  const earlier = path.join(home, '.workbuddy-ai');
  fs.mkdirSync(earlier);
  const written = await quotemem(['install', 'workbuddy', '--write'], env);
  assert.equal(written.code, 0, written.err);
  assert.deepEqual(readJson(path.join(earlier, 'mcp.json')).mcpServers.quotemem, OUR_ENTRY);
  // With both folders, the one that holds an mcp.json wins.
  fs.mkdirSync(path.join(home, '.workbuddy'));
  assert.equal(appFile('workbuddy', { env, platform: process.platform }).file, path.join(earlier, 'mcp.json'));
});

test('a file that is not plain JSON is never rewritten: the entry is shown to add by hand', async () => {
  const home = freshHome();
  const env = envFor(home);
  fs.mkdirSync(appDir(home, 'claude-desktop'), { recursive: true });
  const text = '{\n  // my servers\n  "mcpServers": {},\n}\n';
  fs.writeFileSync(claudeFile(home), text);
  const result = await quotemem(['install', 'claude-desktop', '--write'], env);
  assert.equal(result.code, 1);
  assert.match(result.err, /is not plain JSON/);
  assert.match(result.err, /"QUOTEMEM_AUTO": "0"/);
  assert.equal(fs.readFileSync(claudeFile(home), 'utf8'), text);
  const detected = JSON.parse((await quotemem(['install', '--detect', '--json'], env)).out);
  assert.deepEqual([detected.apps[0].action, typeof detected.apps[0].problem], ['snippet', 'string']);

  fs.writeFileSync(claudeFile(home), JSON.stringify({ mcpServers: ['not', 'an', 'object'] }));
  const array = await quotemem(['install', 'claude-desktop', '--write'], env);
  assert.equal(array.code, 1);
  assert.match(array.err, /"mcpServers" that is not an object/);
});

test('--remove takes out only an unchanged entry of ours; --remove --all undoes every recorded write of this QuoteMem', async () => {
  const home = freshHome();
  const env = envFor(home);
  for (const tool of ['workbuddy', 'claude-desktop', 'cursor']) fs.mkdirSync(appDir(home, tool), { recursive: true });
  fs.writeFileSync(claudeFile(home), JSON.stringify({ mcpServers: { other: { command: 'other' } } }));
  fs.writeFileSync(path.join(appDir(home, 'cursor'), 'hooks.json'), JSON.stringify({ version: 1, hooks: { stop: [{ command: './mine.sh' }] } }));
  for (const tool of ['workbuddy', 'claude-desktop', 'cursor']) {
    const result = await quotemem(['install', tool, '--write'], env);
    assert.equal(result.code, 0, `${tool}: ${result.err}`);
  }
  assert.deepEqual(readJson(path.join(home, '.quotemem', 'connected.json')).apps.map((a) => a.tool), ['workbuddy', 'claude-desktop', 'cursor']);

  // A changed entry is kept.
  const wbFile = path.join(appDir(home, 'workbuddy'), 'mcp.json');
  const wb = readJson(wbFile);
  wb.mcpServers.quotemem.command = 'C:\\elsewhere\\node.exe';
  fs.writeFileSync(wbFile, JSON.stringify(wb));
  const kept = await quotemem(['install', 'workbuddy', '--remove', '--write'], env);
  assert.equal(kept.code, 0, kept.err);
  assert.match(kept.out, /was not written by this QuoteMem \(or was changed since\), so it is kept/);
  assert.equal(readJson(wbFile).mcpServers.quotemem.command, 'C:\\elsewhere\\node.exe');

  // Tools that have nothing to take out say so.
  const refused = await quotemem(['install', 'goose', '--remove', '--write'], env);
  assert.equal(refused.code, 1);
  assert.match(refused.err, /--remove works for workbuddy, claude-desktop, cursor/);

  // A dry run of --remove --all changes nothing.
  const dry = await quotemem(['install', '--remove', '--all'], env);
  assert.equal(dry.code, 0, dry.err);
  assert.ok(readJson(claudeFile(home)).mcpServers.quotemem);

  // Another QuoteMem's record (another node) is left alone.
  const connectedPath = path.join(home, '.quotemem', 'connected.json');
  const connected = readJson(connectedPath);
  connected.apps.push({ tool: 'claude-desktop', file: path.join(home, 'other.json'), command: path.join(home, 'other-node'), written: 'x' });
  fs.writeFileSync(connectedPath, JSON.stringify(connected));

  const all = await quotemem(['install', '--remove', '--all', '--write'], env);
  assert.equal(all.code, 0, all.err);
  assert.deepEqual(readJson(claudeFile(home)), { mcpServers: { other: { command: 'other' } } });
  const cursorMcp = readJson(path.join(appDir(home, 'cursor'), 'mcp.json'));
  assert.deepEqual(cursorMcp.mcpServers, {});
  const hooks = readJson(path.join(appDir(home, 'cursor'), 'hooks.json'));
  assert.deepEqual(hooks.hooks, { stop: [{ command: './mine.sh' }] }, 'only our hooks are taken out');
  assert.deepEqual(readJson(connectedPath).apps.map((a) => a.command), [path.join(home, 'other-node')]);

  const again = await quotemem(['install', '--remove', '--all', '--write'], env);
  assert.equal(again.code, 0, again.err);
  assert.match(again.out, /nothing to remove/);
});

test('claude-desktop on Windows: the Microsoft Store copy is used when it holds the file or no other does', () => {
  const home = freshHome();
  const local = path.join(home, 'AppData', 'Local');
  const roaming = path.join(home, 'AppData', 'Roaming');
  const env = { USERPROFILE: home, LOCALAPPDATA: local, APPDATA: roaming };
  assert.equal(appFile('claude-desktop', { env, platform: 'win32' }), null);
  const store = path.join(local, 'Packages', 'Claude_pzs8sxrjxfjjc', 'LocalCache', 'Roaming', 'Claude');
  fs.mkdirSync(store, { recursive: true });
  fs.mkdirSync(path.join(roaming, 'Claude'), { recursive: true });
  assert.equal(appFile('claude-desktop', { env, platform: 'win32' }).file, path.join(store, 'claude_desktop_config.json'));
  fs.writeFileSync(path.join(roaming, 'Claude', 'claude_desktop_config.json'), '{}');
  assert.equal(appFile('claude-desktop', { env, platform: 'win32' }).file, path.join(roaming, 'Claude', 'claude_desktop_config.json'));
  fs.writeFileSync(path.join(store, 'claude_desktop_config.json'), '{}');
  assert.equal(appFile('claude-desktop', { env, platform: 'win32' }).file, path.join(store, 'claude_desktop_config.json'));
  // macOS keeps it under Application Support.
  assert.equal(appFile('claude-desktop', { env: { HOME: home }, platform: 'darwin' }), null);
});

test('cherry-studio prints the entry to import and writes nothing', async () => {
  const home = freshHome();
  const env = envFor(home);
  const result = await quotemem(['install', 'cherry', '--write'], env);
  assert.equal(result.code, 0, result.err);
  assert.match(result.out, /Import from JSON/);
  const json = result.out.slice(result.out.indexOf('{'), result.out.lastIndexOf('}') + 1);
  assert.deepEqual(JSON.parse(json).mcpServers.quotemem, { command: process.execPath, args: [CLI, 'mcp'], env: { QUOTEMEM_AUTO: '0' }, description: DESKTOP_DESCRIPTION });
  assert.deepEqual(fs.readdirSync(home), []);
});

test('the written entry starts the MCP server with quotemem_add listed', async () => {
  const home = freshHome();
  const env = envFor(home);
  fs.mkdirSync(appDir(home, 'workbuddy'));
  assert.equal((await quotemem(['install', 'workbuddy', '--write'], env)).code, 0);
  const entry = readJson(path.join(appDir(home, 'workbuddy'), 'mcp.json')).mcpServers.quotemem;
  // As the app starts it: the entry's command, args and env over the app's own environment.
  const child = spawn(entry.command, entry.args, { env: { ...env, QUOTEMEM_AUTOSTART: '0', ...entry.env }, cwd: home, stdio: ['pipe', 'pipe', 'pipe'] });
  let buffer = '';
  const replies = new Map();
  child.stdout.on('data', (d) => {
    buffer += d;
    let i;
    while ((i = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, i);
      buffer = buffer.slice(i + 1);
      if (line.trim()) { const msg = JSON.parse(line); replies.set(msg.id, msg); }
    }
  });
  const send = (msg) => child.stdin.write(`${JSON.stringify(msg)}\n`);
  send({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'workbuddy-test', version: '1' } } });
  send({ jsonrpc: '2.0', method: 'notifications/initialized' });
  send({ jsonrpc: '2.0', id: 2, method: 'tools/list' });
  await waitFor(() => replies.has(2), 8000, 'tools/list');
  const names = replies.get(2).result.tools.map((t) => t.name);
  assert.ok(names.includes('quotemem_add'), names.join(', '));
  assert.ok(names.includes('quotemem_search'), names.join(', '));
  child.stdin.end();
  await new Promise((resolve) => child.on('exit', resolve));
});

test('workbuddy: WORKBUDDY_CONFIG_DIR, else CODEBUDDY_CONFIG_DIR, is the folder WorkBuddy reads', async () => {
  const home = freshHome();
  fs.mkdirSync(appDir(home, 'workbuddy'));  // the default folder exists, but is not the one in use
  for (const name of ['WORKBUDDY_CONFIG_DIR', 'CODEBUDDY_CONFIG_DIR']) {
    const dir = path.join(home, `kept by ${name}`);
    fs.mkdirSync(dir);
    const detected = JSON.parse((await quotemem(['install', '--detect', '--json'], { ...envFor(home), [name]: dir })).out);
    assert.equal(detected.apps[0].file, path.join(dir, 'mcp.json'), name);
  }
  const gone = JSON.parse((await quotemem(['install', '--detect', '--json'], { ...envFor(home), WORKBUDDY_CONFIG_DIR: path.join(home, 'gone') })).out);
  assert.deepEqual(gone.apps.map((a) => a.tool), [], 'a set folder that does not exist means WorkBuddy is not found');
});

test('workbuddy --remove names the backup that keeps the file from before QuoteMem first changed it', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = appDir(home, 'workbuddy');
  fs.mkdirSync(dir);
  const file = path.join(dir, 'mcp.json');
  fs.writeFileSync(file, JSON.stringify({ mcpServers: { quotemem: { command: 'npx', args: ['-y', 'quotemem', 'mcp'] } } }));
  assert.equal((await quotemem(['install', 'workbuddy', '--write'], env)).code, 0);
  const removed = await quotemem(['install', 'workbuddy', '--remove', '--write'], env);
  assert.equal(removed.code, 0, removed.err);
  assert.ok(removed.out.includes(`${file}.quotemem.bak keeps the file as it was before QuoteMem first changed it`), removed.out);
  assert.deepEqual(readJson(`${file}.quotemem.bak`).mcpServers.quotemem.command, 'npx');
});
