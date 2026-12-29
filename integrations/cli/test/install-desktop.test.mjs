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

import { DEFAULT_URL, EARLIER_DEFAULT_PORT } from '../../core/autostart.mjs';
import { resolveSettings } from '../../core/config.mjs';
import { listStateFolder } from '../../core/folders.mjs';
import {
  TOKEN, WINDOWS_ENV, shortHome, stubServer, tempDir, waitFor,
} from '../../core/test/helpers.mjs';
import { nodePath } from '../../codex/install.mjs';
import { DESKTOP_DESCRIPTION, appFile, inspectInstalls, removeConnected } from '../install.mjs';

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

function quotemem(args, env, cwd = env.HOME) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [CLI, ...args], { env, cwd, stdio: ['ignore', 'pipe', 'pipe'] });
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

const NODE = nodePath();
const OUR_ENTRY = {
  type: 'stdio',
  command: NODE,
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
  assert.deepEqual(result.entry, { command: NODE, args: [CLI, 'mcp'], env: { QUOTEMEM_AUTO: '0' }, description: DESKTOP_DESCRIPTION });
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
  assert.deepEqual([connected.apps[0].tool, connected.apps[0].file, connected.apps[0].command], ['workbuddy', file, NODE]);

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

test('Codex reads marked UTF-8 hooks and preserves the original bytes in the backup', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = path.join(home, '.codex');
  const file = path.join(dir, 'hooks.json');
  const mine = { hooks: { Stop: [{ hooks: [{ type: 'command', command: 'mine' }] }] } };
  const original = '\uFEFF' + JSON.stringify(mine, null, 2).replace(/\n/g, '\r\n') + '\r\n';
  fs.mkdirSync(dir);
  fs.writeFileSync(file, original);
  for (const args of [[], [], ['--remove']]) {
    const result = await quotemem(['install', 'codex', '--write', ...args], env);
    assert.equal(result.code, 0, result.err);
    assert.equal(fs.readFileSync(file + '.quotemem.bak', 'utf8'), original);
  }
  assert.deepEqual(readJson(file), mine);
});

test('install never replaces undecodable settings with replacement characters', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = path.join(home, '.codex');
  const config = path.join(dir, 'config.toml');
  fs.mkdirSync(dir);
  const original = Buffer.from('\uFEFFmodel = "mine"\r\n', 'utf16le');
  fs.writeFileSync(config, original);
  const result = await quotemem(['install', 'codex', '--write'], env);
  assert.equal(result.code, 1);
  assert.ok(result.err.includes(config), result.err);
  assert.match(result.err, /UTF-8/);
  assert.deepEqual(fs.readFileSync(config), original);
  assert.deepEqual(fs.readdirSync(dir), ['config.toml']);
});

test('a bad byte in a JSON string is never replaced during install or removal', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = appDir(home, 'cursor');
  const file = path.join(dir, 'mcp.json');
  fs.mkdirSync(dir);
  const original = Buffer.from('{"theme":"\xff"}', 'latin1');
  fs.writeFileSync(file, original);
  for (const args of [[], ['--remove']]) {
    const result = await quotemem(['install', 'cursor', '--write', ...args], env);
    assert.equal(result.code, 1);
    assert.ok(result.err.includes(file), result.err);
    assert.deepEqual(fs.readFileSync(file), original);
    assert.deepEqual(fs.readdirSync(dir), ['mcp.json']);
  }
});

test('removal without a list reports unreadable entries and leaves other files alone', async () => {
  const home = freshHome();
  const env = envFor(home);
  const run = (...args) => quotemem(['install', ...args, '--write'], env);
  const files = [path.join(home, '.cursor', 'mcp.json'), path.join(home, '.codex', 'config.toml')];
  for (const tool of ['cursor', 'codex', 'goose']) assert.equal((await run(tool)).code, 0);
  fs.unlinkSync(path.join(home, '.quotemem', 'connected.json'));
  for (const file of files) fs.appendFileSync(file, Buffer.from([0xff]));
  const mine = claudeFile(home);
  fs.mkdirSync(path.dirname(mine), { recursive: true });
  fs.writeFileSync(mine, Buffer.from('\uFEFF{}', 'utf16le'));
  const first = await run('--remove', '--all');
  assert.equal(first.code, 1);
  for (const file of files) {
    assert.ok(first.err.includes(file), first.err);
    const bytes = fs.readFileSync(file);
    assert.equal(bytes.at(-1), 0xff);
    fs.writeFileSync(file, bytes.subarray(0, -1));
  }
  assert.ok(!first.err.includes(mine));
  assert.ok(!exists(path.join(home, '.agents', 'plugins', 'quotemem')));
  assert.equal((await run('--remove', '--all')).code, 0);
  assert.ok(files.every((file) => !exists(file)));
});

test('an undecodable connection list keeps custom paths for the next removal', async () => {
  const home = freshHome();
  const env = envFor(home);
  const run = (...args) => quotemem(['install', ...args, '--write'], env);
  const custom = path.join(home, 'custom');
  const hook = path.join(custom, 'UserPromptSubmit');
  const list = path.join(home, '.quotemem', 'connected.json');
  assert.equal((await run('cline', '--dir', custom)).code, 0);
  assert.equal((await run('cursor')).code, 0);
  const first = fs.readFileSync(list);
  const saved = JSON.parse(first);
  saved.apps[0].command = path.join(home, 'caf\xe9', 'node');
  const bytes = Buffer.from(JSON.stringify(saved), 'latin1');
  fs.writeFileSync(list, bytes);
  const install = await run('codex');
  assert.equal(install.code, 1);
  assert.ok(install.err.includes(list));
  assert.ok(!exists(path.join(home, '.codex', 'config.toml')));
  assert.deepEqual(fs.readFileSync(list), bytes);
  const remove = await run('--remove', '--all');
  assert.equal(remove.code, 1);
  assert.ok(remove.err.includes(list));
  assert.ok(!exists(path.join(home, '.cursor', 'mcp.json')));
  assert.ok(exists(hook));
  assert.deepEqual(fs.readFileSync(list), bytes);
  fs.writeFileSync(list, first);
  assert.equal((await run('--remove', '--all')).code, 0);
  assert.ok(!exists(hook));
});

test('removal checks for the original backup without decoding it', async () => {
  const home = freshHome();
  const file = path.join(appDir(home, 'workbuddy'), 'mcp.json');
  fs.mkdirSync(path.dirname(file));
  fs.writeFileSync(file, '{}');
  const run = (...args) => quotemem(['install', 'workbuddy', '--write', ...args], envFor(home));
  assert.equal((await run()).code, 0);
  const backup = file + '.quotemem.bak';
  const saved = Buffer.from('\uFEFF{}', 'utf16le');
  fs.writeFileSync(backup, saved);
  const result = await run('--remove');
  assert.equal(result.code, 0, result.err);
  assert.ok(result.out.includes(backup));
  assert.equal(readJson(file).mcpServers?.quotemem, undefined);
  assert.deepEqual(fs.readFileSync(backup), saved);
});

test('doctor keeps checking after an undecodable entry with a missing Node', async () => {
  const home = freshHome();
  const env = { ...envFor(home), QUOTEMEM_AUTOSTART: '0' };
  const node = path.join(home, 'old', 'node');
  for (const tool of ['workbuddy', 'cursor']) {
    fs.mkdirSync(appDir(home, tool), { recursive: true });
    const result = await quotemem(['install', tool, '--write', '--node', node], env);
    assert.equal(result.code, 0, result.err);
  }
  const file = path.join(appDir(home, 'workbuddy'), 'mcp.json');
  fs.appendFileSync(file, Buffer.from([0xff]));
  const before = fs.readFileSync(file);
  const doctor = await quotemem(['doctor'], env);
  assert.equal(doctor.code, 1);
  assert.ok(doctor.out.includes(file));
  assert.match(doctor.out, /not UTF-8/);
  assert.match(doctor.out, /quotemem install cursor --write/);
  assert.deepEqual(fs.readFileSync(file), before);
});

test('doctor checks the state folder in marked UTF-8 Cursor settings', async () => {
  const home = freshHome();
  const dir = appDir(home, 'cursor');
  fs.mkdirSync(dir);
  const env = { QUOTEMEM_STATE_DIR: path.join(home, 'other') };
  const settings = { mcpServers: { quotemem: { env } } };
  fs.writeFileSync(path.join(dir, 'mcp.json'), '\uFEFF' + JSON.stringify(settings) + '\r\n');
  const options = { ...envFor(home), QUOTEMEM_URL: 'http://127.0.0.1:2' };
  const result = await quotemem(['doctor'], options);
  assert.match(result.out, /keeps its state in/);
});

test('detection distinguishes UTF-16 settings from a separate rule to keep', async () => {
  const home = freshHome();
  const env = envFor(home);
  const rule = path.join(appDir(home, 'workbuddy'), 'rules', 'quotemem.md');
  const config = claudeFile(home);
  fs.mkdirSync(path.dirname(rule), { recursive: true });
  fs.mkdirSync(path.dirname(config), { recursive: true });
  const mine = Buffer.from('\uFEFF# mine\r\n', 'utf16le');
  fs.writeFileSync(rule, mine);
  fs.writeFileSync(config, Buffer.from('\uFEFF{}\r\n', 'utf16le'));
  const found = await quotemem(['install', '--detect', '--json'], env);
  assert.equal(found.code, 0, found.err);
  const { apps } = JSON.parse(found.out);
  assert.equal(apps.find((app) => app.tool === 'workbuddy').rule.state, 'other');
  const desktop = apps.find((app) => app.tool === 'claude-desktop');
  assert.equal(desktop.action, 'snippet');
  assert.match(desktop.problem, /UTF-8/);
  for (const args of [[], ['--remove']]) {
    const result = await quotemem(['install', 'workbuddy', '--write', ...args], env);
    assert.equal(result.code, 0, result.err);
    assert.deepEqual(fs.readFileSync(rule), mine);
  }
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

/** Another copy of QuoteMem that still works: its Node and its two entry programs. */
function otherCopy(home) {
  const dir = path.join(home, 'another copy', 'integrations');
  const files = { node: path.join(home, 'another copy', 'node'), cli: path.join(dir, 'cli', 'quotemem.mjs'), hook: path.join(dir, 'hooks', 'quotemem-hook.mjs') };
  for (const file of Object.values(files)) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, '');
  }
  return files;
}

test('--remove takes out only this copy\'s entries; --remove --all does so in every recorded file', async () => {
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

  // The entry of another copy that still works is kept, and so is its record.
  const other = otherCopy(home);
  const wbFile = path.join(appDir(home, 'workbuddy'), 'mcp.json');
  const wb = readJson(wbFile);
  wb.mcpServers.quotemem.command = other.node;
  wb.mcpServers.quotemem.args[0] = other.cli;
  fs.writeFileSync(wbFile, JSON.stringify(wb));
  const kept = await quotemem(['install', 'workbuddy', '--remove', '--write'], env);
  assert.equal(kept.code, 0, kept.err);
  assert.match(kept.out, /was not written by this QuoteMem \(or was changed since\), so it is kept/);

  // A dry run of --remove --all changes nothing.
  const dry = await quotemem(['install', '--remove', '--all'], env);
  assert.equal(dry.code, 0, dry.err);
  assert.ok(readJson(claudeFile(home)).mcpServers.quotemem);

  const all = await quotemem(['install', '--remove', '--all', '--write'], env);
  assert.equal(all.code, 0, all.err);
  assert.equal(readJson(wbFile).mcpServers.quotemem.command, other.node);
  assert.ok(exists(path.join(appDir(home, 'workbuddy'), 'rules', 'quotemem.md')), 'the rule stays with the entry it is for');
  assert.deepEqual(readJson(claudeFile(home)), { mcpServers: { other: { command: 'other' } } });
  assert.ok(!exists(path.join(appDir(home, 'cursor'), 'mcp.json')), 'a file that held only QuoteMem is deleted');
  const hooks = readJson(path.join(appDir(home, 'cursor'), 'hooks.json'));
  assert.deepEqual(hooks.hooks, { stop: [{ command: './mine.sh' }] }, 'only our hooks are taken out');
  const connectedPath = path.join(home, '.quotemem', 'connected.json');
  assert.deepEqual(readJson(connectedPath).apps.map((a) => a.tool), ['workbuddy']);

  // Once the other copy is gone, its entry starts nothing and goes too.
  for (const file of Object.values(other)) {
    fs.unlinkSync(file);
    assert.ok(!exists(file), file);
  }
  const last = await quotemem(['install', '--remove', '--all', '--write'], env);
  assert.equal(last.code, 0, last.err);
  assert.ok(!exists(wbFile));

  const again = await quotemem(['install', '--remove', '--all', '--write'], env);
  assert.equal(again.code, 0, again.err);
  assert.match(again.out, /nothing to remove/);
});

/** Every file under `dir` with its text, by its path from there. */
function filesUnder(dir) {
  const files = fs.readdirSync(dir, { recursive: true, withFileTypes: true }).filter((e) => e.isFile()).map((e) => path.join(e.parentPath ?? e.path, e.name));
  return Object.fromEntries(files.map((file) => [path.relative(dir, file), fs.readFileSync(file, 'utf8')]));
}

test('each tool that gets files gives them all back: a second --write changes nothing, and --remove --all leaves what was there', async () => {
  const home = freshHome();
  const env = envFor(home);
  const project = path.join(home, 'my project');
  const mine = {
    [path.join(home, '.codex', 'config.toml')]: 'model = "m"\n',
    [path.join(home, '.cursor', 'hooks.json')]: JSON.stringify({ version: 1, hooks: { stop: [{ command: './mine.sh' }] } }, null, 2),
    [path.join(project, '.devin', 'hooks.v1.json')]: JSON.stringify({ Stop: [{ hooks: [{ type: 'command', command: 'say done' }] }] }, null, 2),
    [path.join(home, 'Documents', 'Cline', 'Hooks', 'PreToolUse')]: '#!/bin/sh\n',
  };
  for (const [file, text] of Object.entries(mine)) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
  }
  const before = filesUnder(home);
  const tools = ['codex', 'cursor', 'cline', 'goose', 'devin', 'continue'];
  for (const tool of tools) {
    const written = await quotemem(['install', tool, '--write', '--project', project], env);
    assert.equal(written.code, 0, `${tool}: ${written.err}`);
  }
  const connected = readJson(path.join(home, '.quotemem', 'connected.json')).apps;
  assert.deepEqual(connected.map((a) => a.tool), tools);
  const after = filesUnder(home);
  for (const tool of tools) assert.equal((await quotemem(['install', tool, '--write', '--project', project], env)).code, 0);
  const again = filesUnder(home);
  for (const files of [after, again]) delete files[path.join('.quotemem', 'connected.json')];
  assert.deepEqual(again, after, 'the backups hold the files from before QuoteMem still, and there is no other');
  for (const [name, text] of Object.entries(after)) if (name.endsWith('.quotemem.bak')) assert.equal(text, before[name.slice(0, -'.quotemem.bak'.length)], name);

  const removed = await quotemem(['install', '--remove', '--all', '--write'], env);
  assert.equal(removed.code, 0, removed.err);
  const left = filesUnder(home);
  delete left[path.join('.quotemem', 'connected.json')];
  for (const name of Object.keys(left)) if (name.endsWith('.quotemem.bak')) delete left[name];
  assert.deepEqual(Object.keys(left).sort(), Object.keys(before).sort());
  for (const [name, text] of Object.entries(before)) assert.equal(left[name].trim(), text.trim(), name);
  for (const dir of [path.join(home, '.agents', 'plugins', 'quotemem'), path.join(project, '.continue')]) assert.ok(!exists(dir), dir);
});

test('--remove --all needs no list: it looks in each tool\'s usual place, and leaves what is not QuoteMem\'s', async () => {
  const home = freshHome();
  const project = path.join(home, 'my project');
  fs.mkdirSync(project);
  const env = envFor(home);
  const run = (...args) => quotemem(['install', ...args], env, project);
  const theirs = {
    [path.join(home, '.workbuddy', 'mcp.json')]: '{ // a comment\n  "mcpServers": {} }\n',
    [claudeFile(home)]: JSON.stringify({ mcpServers: { quotemem: { command: 'uvx', args: ['--from', 'quotemem', 'quotemem-mcp'] } } }),
  };
  for (const [file, text] of Object.entries(theirs)) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
  }
  const before = filesUnder(home);
  const list = path.join(home, '.quotemem', 'connected.json');
  const tools = ['codex', 'cursor', 'cline', 'goose', 'devin', 'continue'];
  const { removeFile } = await import('../../core/files.mjs');
  for (const lose of [() => removeFile(list), () => fs.writeFileSync(list, '{"apps": [')]) {
    for (const tool of tools) assert.equal((await run(tool, '--write')).code, 0, tool);
    lose();
    const dry = await run('--remove', '--all');
    assert.equal(dry.code, 0, dry.err);
    assert.deepEqual([...dry.out.matchAll(/^--- ([a-z-]+): /gm)].map(([, tool]) => tool), tools);
    const removed = await run('--remove', '--all', '--write');
    assert.equal(removed.code, 0, removed.err);
    removeFile(list);
    assert.deepEqual(filesUnder(home), before);
    assert.match((await run('--remove', '--all', '--write')).out, /nothing to remove/);
  }
  // A file that cannot be read is said when QuoteMem may be in it, and the others are done.
  assert.equal((await run('codex', '--write')).code, 0);
  assert.equal((await run('goose', '--write')).code, 0);
  const config = path.join(home, '.codex', 'config.toml');
  fs.appendFileSync(config, 'a = "open\n');
  const broken = await run('--remove', '--all', '--write');
  assert.equal(broken.code, 1);
  assert.match(broken.err, /config\.toml is not valid TOML/);
  assert.ok(!exists(path.join(home, '.agents', 'plugins', 'quotemem')));
  assert.ok(exists(path.join(home, '.codex', 'hooks.json')));
});

test('removal checks named, usual and recorded folders once each', async () => {
  const home = freshHome();
  const env = envFor(home);
  const project = path.join(home, 'projet ancien');
  const hooks = path.join(home, 'ganchos');
  const codex = path.join(home, 'codice');
  const untouched = path.join(home, 'other project');
  const add = async (tool, ...options) => {
    const result = await quotemem(['install', tool, '--write', ...options], env);
    assert.equal(result.code, 0, result.err);
  };
  await add('continue', '--project', untouched);
  await add('continue', '--project', project);
  await add('devin', '--project', project);
  await add('cline', '--dir', hooks);
  await add('codex', '--codex-home', codex);
  await add('devin');
  const { removeFile } = await import('../../core/files.mjs');
  removeFile(path.join(home, '.quotemem', 'connected.json'));
  await add('continue', '--project', path.join(home, 'recorded'));
  await add('cline');
  const remove = ['install', '--remove', '--all', '--project', project, '--dir', hooks,
    '--codex-home', codex];
  const before = filesUnder(home);
  const dry = await quotemem(remove, env);
  assert.equal(dry.code, 0, dry.err);
  assert.deepEqual(filesUnder(home), before);
  const tools = (text) => [...text.matchAll(/^--- ([a-z-]+): /gm)].map((m) => m[1]).sort();
  const expected = ['cline', 'cline', 'codex', 'continue', 'continue', 'devin', 'devin'];
  assert.deepEqual(tools(dry.out), expected);
  const applied = await quotemem([...remove, '--write'], env);
  assert.equal(applied.code, 0, applied.err);
  assert.deepEqual(tools(applied.out), expected);
  assert.deepEqual(tools((await quotemem(remove, env)).out), []);
  assert.ok(fs.existsSync(path.join(untouched, '.continue', 'mcpServers', 'quotemem.yaml')));
});

test('--remove --all names each folder outside ~/.quotemem that still holds what a plugin has not sent', async () => {
  const home = freshHome();
  const env = envFor(home);
  const codex = path.join(home, '.codex', 'quotemem');
  const profile = path.join(home, 'a profile', 'quotemem');
  const outside = [codex, profile].sort();
  const named = (out) => [...out.matchAll(/^ {2}(.+)$/gm)].map(([, dir]) => dir).filter((dir) => path.basename(dir) === 'quotemem');
  assert.doesNotMatch((await quotemem(['install', '--remove', '--all'], env)).out, /To remove everything/);
  for (const dir of [...outside, path.join(home, '.quotemem', 'cursor')]) {
    fs.mkdirSync(path.join(dir, 'queue'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'queue', '1.json'), '{"body":{"messages":[{"role":"user","content":"My kite is orange."}]}}');
    listStateFolder(env, dir);
  }
  assert.equal((await quotemem(['install', 'codex', '--write'], env)).code, 0);
  for (const args of [[], ['--write'], []]) { // a dry run, the removal, and when nothing is left to take out
    const removed = await quotemem(['install', '--remove', '--all', ...args], env);
    assert.equal(removed.code, 0, removed.err);
    assert.deepEqual(named(removed.out), outside, removed.out);
    assert.doesNotMatch(removed.out, /kite|\.quotemem[\\/]cursor/);
  }
  for (const dir of outside) assert.ok(exists(path.join(dir, 'queue', '1.json')), 'a removal deletes no message');
});

test('--remove tells where a plugin is removed that the tool installed itself, and changes nothing', async () => {
  const home = freshHome();
  for (const [tool, command] of [['claude-code', /claude plugin uninstall quotemem@quotemem/], ['gemini', /gemini extensions uninstall quotemem/],
    ['openclaw', /openclaw plugins uninstall quotemem/], ['dsh', /dsh plugin --profile quotemem remove quotemem/], ['opencode', /opencode\.jsonc/], ['cherry-studio', /MCP Servers/]]) {
    const result = await quotemem(['install', tool, '--remove', '--write'], envFor(home));
    assert.equal(result.code, 0, result.err);
    assert.match(result.out, command);
  }
  assert.deepEqual(fs.readdirSync(home), []);
});

test('a Node that an update deleted: doctor names the entry, --write mends it and --remove takes it out', async () => {
  const home = freshHome();
  const env = { ...envFor(home), QUOTEMEM_AUTOSTART: '0' };
  fs.mkdirSync(appDir(home, 'cursor'));
  const old = path.join(home, 'node 20', 'node');
  const install = (...args) => quotemem(['install', 'cursor', '--write', ...args], env);
  assert.equal((await install('--node', old)).code, 0);
  const doctor = await quotemem(['doctor'], env);
  assert.equal(doctor.code, 1);
  assert.ok(doctor.out.includes(`FAIL  ${path.join(appDir(home, 'cursor'), 'mcp.json')} starts ${old}, which is gone`), doctor.out);
  assert.match(doctor.out, /run `quotemem install cursor --write` to write it again/);
  assert.equal((await install()).code, 0);
  assert.doesNotMatch((await quotemem(['doctor'], env)).out, /which is gone/);
  assert.equal((await install('--node', old)).code, 0);
  assert.equal((await install('--remove')).code, 0);
  assert.deepEqual(fs.readdirSync(appDir(home, 'cursor')), []);
});

test('the Node written is the link on PATH that leads to it; a Node behind a linked folder is written itself', { skip: process.platform === 'win32' ? 'needs symbolic links' : false }, () => {
  const dir = fs.realpathSync(freshHome());
  const cellar = path.join(dir, 'Cellar', 'node', '24.1.0', 'bin');
  const bin = path.join(dir, 'bin');
  for (const folder of [cellar, bin]) fs.mkdirSync(folder, { recursive: true });
  const exe = path.join(cellar, 'node');
  fs.writeFileSync(exe, '');
  fs.symlinkSync(exe, path.join(bin, 'node'));
  fs.symlinkSync(path.join(dir, 'Cellar', 'node', '24.1.0'), path.join(dir, 'shell-1234'));
  assert.equal(nodePath({ PATH: `/usr/bin:${bin}` }, exe), path.join(bin, 'node'));
  assert.equal(nodePath({ PATH: path.join(dir, 'shell-1234', 'bin') }, exe), exe);
  assert.equal(nodePath({ PATH: '/usr/bin' }, exe), exe);
  assert.equal(nodePath({}, exe), exe);
});

test('a keg-only Node keeps its opt path across upgrades', {
  skip: process.platform === 'win32' ? 'needs symbolic links' : false,
}, () => {
  const root = fs.realpathSync(freshHome());
  const opt = path.join(root, 'opt', 'node@22');
  fs.mkdirSync(path.dirname(opt));
  function upgrade(version) {
    const keg = path.join(root, 'Cellar', 'node@22', version);
    fs.mkdirSync(path.join(keg, 'bin'), { recursive: true });
    const exe = path.join(keg, 'bin', 'node');
    fs.writeFileSync(exe, version);
    fs.symlinkSync(keg, opt);
    return exe;
  }
  const exe = upgrade('22.1.0');
  const bin = path.join(opt, 'bin');
  const written = nodePath({ PATH: bin }, exe);
  assert.equal(written, path.join(bin, 'node'));
  fs.unlinkSync(opt);
  const other = upgrade('22.2.0');
  assert.equal(fs.realpathSync(written), other);
  assert.equal(nodePath({ PATH: bin }, exe), exe);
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
  assert.deepEqual(JSON.parse(json).mcpServers.quotemem, { command: NODE, args: [CLI, 'mcp'], env: { QUOTEMEM_AUTO: '0' }, description: DESKTOP_DESCRIPTION });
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

test('workbuddy --remove names the backup that keeps the file from before QuoteMem changed it', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = appDir(home, 'workbuddy');
  fs.mkdirSync(dir);
  const file = path.join(dir, 'mcp.json');
  fs.writeFileSync(file, JSON.stringify({ mcpServers: { quotemem: { command: 'npx', args: ['-y', 'quotemem', 'mcp'] } } }));
  assert.equal((await quotemem(['install', 'workbuddy', '--write'], env)).code, 0);
  const removed = await quotemem(['install', 'workbuddy', '--remove', '--write'], env);
  assert.equal(removed.code, 0, removed.err);
  assert.ok(removed.out.includes(`${file}.quotemem.bak keeps the file as it was before QuoteMem changed it`), removed.out);
  assert.deepEqual(readJson(`${file}.quotemem.bak`).mcpServers.quotemem.command, 'npx');
});

function leaveInPlace(home, ...paths) {
  const inject = path.join(home, 'leave.cjs');
  fs.writeFileSync(inject, `
    const fs = require('node:fs');
    const kept = new Set(${JSON.stringify(paths)});
    for (const name of ['rmSync', 'unlinkSync', 'rmdirSync']) {
      const original = fs[name];
      fs[name] = (file, ...args) => {
        if (!kept.has(file)) return original(file, ...args);
      };
    }
  `);
  return `--require="${inject.replaceAll('\\', '/')}"`;
}

test('Cursor removal explains how to remove the rule copied by hand in each project', async () => {
  for (const target of ['cursor', '--all']) {
    const home = freshHome();
    const env = envFor(home);
    const project = path.join(home, 'project');
    const rule = path.join(project, '.cursor', 'rules', 'quotemem.mdc');
    fs.mkdirSync(path.dirname(rule), { recursive: true });
    const installed = await quotemem(['install', 'cursor', '--write'], env, project);
    assert.equal(installed.code, 0, installed.err);
    fs.copyFileSync(path.join(INTEGRATIONS, 'cursor', 'rules', 'quotemem.mdc'), rule);
    const original = fs.readFileSync(rule);
    const removed = await quotemem(['install', target, '--remove', '--write'], env, project);
    assert.equal(removed.code, 0, removed.err);
    assert.match(removed.out, /remove .*\.cursor\/rules\/quotemem\.mdc.*each project/i);
    assert.deepEqual(fs.readFileSync(rule), original);
  }
});

test('a silent deletion leaves a named failure and a record for retry', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = appDir(home, 'cursor');
  const record = path.join(home, '.quotemem', 'connected.json');
  const run = (...args) => quotemem(['install', ...args, '--write'], env);
  assert.equal((await run('cursor')).code, 0);
  env.NODE_OPTIONS = leaveInPlace(home, path.join(dir, 'hooks.json'), path.join(dir, 'mcp.json'));
  for (const tool of ['cursor', '--all']) {
    const result = await run(tool, '--remove');
    assert.equal(result.code, 1, result.out);
    for (const name of ['hooks.json', 'mcp.json']) {
      const file = path.join(dir, name);
      assert.ok(exists(file));
      assert.ok(result.err.includes(file), result.err);
    }
    assert.doesNotMatch(result.err, /deleted|taken out/);
    assert.equal(readJson(record).apps[0].tool, 'cursor');
  }
  delete env.NODE_OPTIONS;
  assert.equal((await run('--all', '--remove')).code, 0);
  assert.deepEqual(fs.readdirSync(dir), []);
  assert.deepEqual(readJson(record).apps, []);
});

test('removal leaves link targets outside a plugin alone', {
  skip: process.platform === 'win32' && 'requires file symlinks',
}, async () => {
  const home = freshHome();
  const env = envFor(home);
  const run = (...args) => quotemem(['install', ...args, '--write'], env);
  assert.equal((await run('goose')).code, 0);
  const dir = path.join(home, '.agents', 'plugins', 'quotemem');
  for (const name of ['plugin.json', 'scripts']) {
    const file = path.join(dir, name);
    const outside = path.join(home, name);
    fs.renameSync(file, outside);
    fs.symlinkSync(outside, file);
  }
  const before = filesUnder(path.join(home, 'scripts'));
  const result = await run('goose', '--remove');
  assert.ok(exists(path.join(home, 'plugin.json')));
  assert.deepEqual(filesUnder(path.join(home, 'scripts')), before);
  assert.equal(result.code, 1);
  assert.match(result.err, /scripts/);
});

test('a recorded empty plugin folder is retried after a silent removal', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = path.join(home, '.agents', 'plugins', 'quotemem');
  const run = (...args) => quotemem(['install', ...args, '--write'], env);
  assert.equal((await run('goose')).code, 0);
  env.NODE_OPTIONS = leaveInPlace(home, dir);
  const result = await run('goose', '--remove');
  assert.equal(result.code, 1);
  assert.ok(result.err.includes(dir));
  assert.deepEqual(fs.readdirSync(dir), []);
  delete env.NODE_OPTIONS;
  assert.equal((await run('--all', '--remove')).code, 0);
  assert.equal(exists(dir), false);
  fs.mkdirSync(dir);
  assert.equal((await run('goose', '--remove')).code, 0);
  assert.ok(exists(dir), 'an unrecorded empty directory is not ours');
});

test('a WorkBuddy rule with Windows line endings is checked after deletion', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = appDir(home, 'workbuddy');
  fs.mkdirSync(dir);
  const rule = path.join(dir, 'rules', 'quotemem.md');
  const run = (...args) => quotemem(['install', 'workbuddy', '--write', ...args], env);
  assert.equal((await run()).code, 0);
  const text = fs.readFileSync(rule, 'utf8').replace(/\r?\n/g, '\r\n');
  fs.writeFileSync(rule, text);
  env.NODE_OPTIONS = leaveInPlace(home, rule);
  const result = await run('--remove');
  assert.equal(result.code, 1);
  assert.ok(result.err.includes(rule));
  assert.equal(fs.readFileSync(rule, 'utf8'), text);
  delete env.NODE_OPTIONS;
  assert.equal((await run('--remove')).code, 0);
  assert.equal(exists(rule), false);
});

test('doctor resolves a relative MCP data folder from home', async (t) => {
  const home = freshHome();
  const server = await stubServer({
    '/health': () => ({ body: { status: 'ok' } }),
    '/agent/status': () => ({ body: { service: 'quotemem', phase: 'serving' } }),
  });
  t.after(() => server.close());
  const data = path.join(home, 'store');
  fs.mkdirSync(data);
  fs.writeFileSync(path.join(data, 'token'), TOKEN, { mode: 0o600 });
  const env = { ...envFor(home), QUOTEMEM_URL: server.url, QUOTEMEM_DATA_DIR: data };
  assert.equal((await quotemem(['install', 'cursor', '--write'], env)).code, 0);
  const file = path.join(appDir(home, 'cursor'), 'mcp.json');
  const doc = readJson(file);
  const check = (folder) => {
    doc.mcpServers.quotemem.env = { QUOTEMEM_DATA_DIR: folder };
    fs.writeFileSync(file, JSON.stringify(doc));
    return quotemem(['doctor'], env);
  };
  assert.equal((await check('store')).code, 0);
  const other = await check('another');
  assert.equal(other.code, 1);
  assert.match(other.out, /FAIL .*mcp\.json.*QUOTEMEM_DATA_DIR/);
});

test('doctor compares MCP stores by their Windows disk names', async (t) => {
  const home = freshHome();
  const data = path.join(home, 'store');
  const env = { ...envFor(home), QUOTEMEM_URL: DEFAULT_URL, QUOTEMEM_DATA_DIR: data };
  fs.mkdirSync(data);
  fs.symlinkSync(data, path.join(home, 'otra'), 'junction');
  assert.equal((await quotemem(['install', 'cursor', '--write'], env)).code, 0);
  const file = path.join(appDir(home, 'cursor'), 'mcp.json');
  const doc = readJson(file);
  const saved = process.env;
  t.after(() => { process.env = saved; });
  process.env = env;
  shortHome(t, home);
  const settings = resolveSettings({}, env);
  const disagrees = (folder) => {
    doc.mcpServers.quotemem.env = { QUOTEMEM_DATA_DIR: folder };
    fs.writeFileSync(file, JSON.stringify(doc));
    return inspectInstalls(settings).lines.some(([, text]) => text.includes('QUOTEMEM_DATA_DIR'));
  };
  assert.equal(disagrees('otra'), true);
  assert.equal(disagrees('otro'), true);
  assert.equal(disagrees('store'), false);
  if (!fs.existsSync(path.join(home, 'STORE'))) {
    fs.mkdirSync(path.join(home, 'STORE'));
    assert.equal(disagrees('STORE'), true);
  }
});

test('doctor recognizes a state folder through its pinned parent', async () => {
  const home = freshHome();
  const env = envFor(home);
  const dir = path.join(home, '.quotemem');
  const alias = path.join(home, 'alias');
  fs.mkdirSync(dir);
  fs.symlinkSync(dir, alias, 'junction');
  fs.writeFileSync(path.join(dir, 'env'), 'QUOTEMEM_STATE_DIR=' + path.join(dir, 'etat') + '\n');
  const file = path.join(appDir(home, 'cursor'), 'mcp.json');
  fs.mkdirSync(path.dirname(file));
  const state = { QUOTEMEM_STATE_DIR: path.join(alias, 'etat') };
  fs.writeFileSync(file, JSON.stringify({ mcpServers: { quotemem: { env: state } } }));
  const result = await quotemem(['doctor'], { ...env, QUOTEMEM_URL: 'http://127.0.0.1:2' });
  assert.doesNotMatch(result.out, /keeps its state in/);
  assert.match(result.out, /state folder .*etat/);
});

test('a short profile keeps pinned plugin state inside the home', (t) => {
  const home = freshHome();
  const env = envFor(home);
  const saved = process.env;
  t.after(() => { process.env = saved; });
  process.env = env;
  const inside = path.join(home, '.quotemem', '..local');
  fs.mkdirSync(path.join(inside, 'queue'), { recursive: true });
  shortHome(t, home);
  const pinned = fs.realpathSync.native(inside);
  assert.equal(listStateFolder(env, pinned), true);
  assert.equal(fs.existsSync(path.join(home, '.quotemem', 'folders')), false);
  assert.equal(removeConnected().lines.some(line => line.includes('..local')), false);
});

test('doctor follows the running service and its configured data folder', async () => {
  const home = freshHome();
  const env = { ...envFor(home), QUOTEMEM_URL: DEFAULT_URL };
  assert.equal((await quotemem(['install', 'cursor', '--write'], env)).code, 0);
  const dir = path.join(home, '.quotemem');
  fs.writeFileSync(path.join(dir, 'service.lock'), JSON.stringify({
    url: DEFAULT_URL, pid: process.pid, startedAt: Date.now(),
  }));
  fs.writeFileSync(path.join(dir, 'service.env'),
    'QUOTEMEM_CHAT_API_KEY=fixture\nQUOTEMEM_DATA_DIR=store\n', { mode: 0o600 });
  const file = path.join(appDir(home, 'cursor'), 'mcp.json');
  const doc = readJson(file);
  const extra = {
    QUOTEMEM_URL: 'http://127.0.0.1:' + EARLIER_DEFAULT_PORT, QUOTEMEM_DATA_DIR: 'unused',
  };
  doc.mcpServers.quotemem.env = extra;
  fs.writeFileSync(file, JSON.stringify(doc));
  const saved = process.env;
  try {
    process.env = env;
    const settings = resolveSettings({}, env);
    const actual = resolveSettings({}, { ...env, ...extra });
    assert.equal(actual.url, settings.url);
    assert.equal(actual.localService.dataDir, settings.localService.dataDir);
    const { lines } = inspectInstalls(settings);
    assert.deepEqual(lines.filter(([, text]) => text.includes(file)), []);
  } finally {
    process.env = saved;
  }
});

test('doctor checks every written file, including custom folders, read-only', async () => {
  const home = freshHome();
  const env = { ...envFor(home), QUOTEMEM_URL: 'http://127.0.0.1:2' };
  const project = path.join(home, 'other project');
  const codex = path.join(home, 'other codex');
  const cline = path.join(home, 'other hooks');
  const work = appDir(home, 'workbuddy');
  fs.mkdirSync(work);
  fs.mkdirSync(path.dirname(claudeFile(home)), { recursive: true });
  const tools = [
    ['workbuddy'], ['claude-desktop'], ['cursor'], ['goose'], ['codex', '--codex-home', codex],
    ['cline', '--dir', cline], ['devin', '--project', project], ['continue', '--project', project],
  ];
  for (const args of tools) {
    const result = await quotemem(['install', ...args, '--write'], env);
    assert.equal(result.code, 0, result.err);
  }
  const run = async () => (await quotemem(['doctor'], env)).out;
  assert.doesNotMatch(await run(), /quotemem install .*--write/);
  const hooks = path.join(home, '.cursor', 'hooks.json');
  const cursor = JSON.parse(fs.readFileSync(hooks));
  cursor.hooks.stop.push(cursor.hooks.stop[0]);
  fs.writeFileSync(hooks, JSON.stringify(cursor));
  const buddy = path.join(work, 'mcp.json');
  const settings = JSON.parse(fs.readFileSync(buddy));
  settings.mcpServers.quotemem.env.QUOTEMEM_URL = 'http://localhost:12345';
  settings.mcpServers.quotemem.env.QUOTEMEM_TOKEN = 'private-detail';
  fs.writeFileSync(buddy, JSON.stringify(settings));
  const optional = path.join(work, 'rules', 'quotemem.md');
  fs.unlinkSync(optional);
  const config = path.join(codex, 'config.toml');
  fs.writeFileSync(config, fs.readFileSync(config, 'utf8')
    .replace('env = {', 'env = { QUOTEMEM_STATE_DIR = "elsewhere",'));
  const missing = path.join(cline, 'TaskCancel');
  fs.unlinkSync(missing);
  const stale = path.join(home, '.agents', 'plugins', 'quotemem', 'plugin.json');
  fs.writeFileSync(stale, '{"name": "quotemem", "version": "0.0.1"}');
  const broken = path.join(project, '.devin', 'hooks.v1.json');
  fs.writeFileSync(broken, '{"private-detail":');
  const rule = path.join(project, '.continue', 'rules', 'quotemem.md');
  fs.unlinkSync(rule);
  fs.mkdirSync(rule);
  fs.writeFileSync(claudeFile(home), Buffer.from([255, 254]));
  const out = await run();
  for (const [index, file, reason] of [
    [0, buddy, /QUOTEMEM_URL/], [0, optional, /missing/], [1, claudeFile(home), /UTF-8/],
    [2, hooks, /twice|duplicate/i],
    [3, stale, /old|outdated|different/i], [4, config, /QUOTEMEM_STATE_DIR/],
    [5, missing, /missing/], [6, broken, /JSON/], [7, rule, /read/],
  ]) {
    const line = out.split('\n').find((s) => s.startsWith('FAIL') && s.includes(file));
    assert.ok(line, out);
    assert.match(line, reason);
    const [tool, flag, dir] = tools[index];
    assert.ok(line.includes(`quotemem install ${tool}`) && line.includes('--write'), line);
    if (flag) assert.ok(line.includes(flag) && line.includes(dir), line);
  }
  assert.doesNotMatch(out, /private-detail/);
  assert.equal(fs.readFileSync(broken, 'utf8'), '{"private-detail":');
  assert.ok(!fs.existsSync(missing));
});

test('doctor finds duplicate MCP launches and stale hooks without a record', async () => {
  const home = freshHome();
  const env = { ...envFor(home), QUOTEMEM_URL: 'http://127.0.0.1:2' };
  assert.equal((await quotemem(['install', 'cursor', '--write'], env)).code, 0);
  fs.unlinkSync(path.join(home, '.quotemem', 'connected.json'));
  const dir = appDir(home, 'cursor');
  const file = path.join(dir, 'mcp.json');
  const config = JSON.parse(fs.readFileSync(file));
  config.mcpServers.second = config.mcpServers.quotemem;
  fs.writeFileSync(file, JSON.stringify(config));
  const hooks = path.join(dir, 'hooks.json');
  const old = JSON.parse(fs.readFileSync(hooks));
  old.hooks.stop[0].command = old.hooks.stop[0].command.replace('integrations', 'old');
  fs.writeFileSync(hooks, JSON.stringify(old));
  const { out } = await quotemem(['doctor'], env);
  assert.match(out, /hooks.json.*quotemem install cursor --write/);
  assert.match(out, /mcp.json.*(?:twice|duplicate).*quotemem install cursor --write/);
});

test('doctor recognizes a second Codex launch even under a different table name', async () => {
  const home = freshHome();
  const env = { ...envFor(home), QUOTEMEM_URL: 'http://127.0.0.1:2' };
  assert.equal((await quotemem(['install', 'codex', '--write'], env)).code, 0);
  const file = path.join(home, '.codex', 'config.toml');
  const config = fs.readFileSync(file, 'utf8');
  const alias = config.replace('mcp_servers.quotemem', 'mcp_servers.backup');
  fs.appendFileSync(file, '\n' + alias);
  const { out } = await quotemem(['doctor'], env);
  assert.match(out, /config\.toml.*(?:twice|duplicate).*quotemem install codex/);
  fs.writeFileSync(file, config + '\n' + alias.replace('server.mjs', 'other.mjs'));
  assert.doesNotMatch((await quotemem(['doctor'], env)).out, /config\.toml.*duplicate/);
});

test('doctor explains why it cannot check a recorded custom folder', async () => {
  const home = freshHome();
  const env = { ...envFor(home), QUOTEMEM_URL: 'http://127.0.0.1:2' };
  const dir = path.join(home, '.quotemem');
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, 'connected.json'), '{"private-detail":');
  const { out } = await quotemem(['doctor'], env);
  assert.match(out, /FAIL .*connected\.json.*JSON.*quotemem doctor/);
  assert.doesNotMatch(out, /private-detail/);
});
