#!/usr/bin/env node
// `quotemem setup --ui` (the desktop setup page), `quotemem autostart`, and
// the WorkBuddy rule file. This process's HOME is a temp folder named with a
// space and CJK characters, so the page's server, the app detection and the
// app files all stay inside it. The key check, the service start and the
// console are stubs; nothing calls a model.
//
//   node --test integrations/cli/test/setup-ui.test.mjs
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

import { nodePath } from '../../codex/install.mjs';
import * as auto from '../../core/autostart.mjs';
import { listenerProof } from '../../core/listener.mjs';
import {
  HANG_MS, WINDOWS_ENV, barrier, listen, stopChild, tempDir, waitFor,
} from '../../core/test/helpers.mjs';

const INTEGRATIONS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const CLI = path.join(INTEGRATIONS, 'cli', 'quotemem.mjs');
const root = tempDir('qm-setup-ui-');
const HOME = path.join(root, '\u7528\u6237 \u8bbe\u7f6e');
fs.mkdirSync(HOME, { recursive: true });
for (const name of ['HOME', 'USERPROFILE']) process.env[name] = HOME;
process.env.APPDATA = path.join(HOME, 'AppData', 'Roaming');
process.env.LOCALAPPDATA = path.join(HOME, 'AppData', 'Local');
delete process.env.XDG_CONFIG_HOME;
delete process.env.QUOTEMEM_LAUNCHER;
delete process.env.WORKBUDDY_CONFIG_DIR;
delete process.env.CODEBUDDY_CONFIG_DIR;
for (const name of Object.keys(process.env)) if (/^(QUOTEMEM_(CHAT|EMBED)_|DASHSCOPE_API_KEY$|QUOTEMEM_REVIEW$)/.test(name)) delete process.env[name];

const { WORKBUDDY_RULE, workbuddyRuleFile } = await import('../install.mjs');
const {
  NO_WINDOW, checkOutcome, cmdSetupUi, desktopUpdate, formValues, pageState,
  runCheck, saveSetup, startSetupServer,
} = await import('../setup-ui.mjs');
const desktop = await import('../desktop.mjs');

// Not secret-shaped (no sk- prefix): the public-tree leak check would flag it.
const KEY = 'test-key-setup-page-41';
const quotememDir = path.join(HOME, '.quotemem');
const envFile = path.join(quotememDir, 'service.env');
const workbuddyDir = path.join(HOME, '.workbuddy');
const readJson = (file) => JSON.parse(fs.readFileSync(file, 'utf8'));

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

test('desktop updates use the release asset for this computer and no address from disk', () => {
  const home = tempDir('qm-desktop-offer-');
  const env = { HOME: home, USERPROFILE: home };
  const folder = path.join(home, '.quotemem');
  fs.mkdirSync(folder);
  const offer = (latest) => fs.writeFileSync(path.join(folder, 'update.json'), JSON.stringify({
    latest, state: 'available', blocked: 'permission', url: 'https://example.test/other',
  }));
  offer('0.7.0');
  const base = 'https://github.com/QuoteMem/QuoteMem/releases/download/v0.7.0/QuoteMem-0.7.0-';
  assert.equal(desktopUpdate(env, '0.6.9', 'win32', 'x64').url, base + 'windows-x64.zip');
  assert.equal(desktopUpdate(env, '0.6.9', 'darwin', 'arm64').url, base + 'macos-arm64.dmg');
  assert.equal(desktopUpdate(env, '0.6.9', 'darwin', 'x64'), null);
  assert.equal(desktopUpdate(env, '0.7.0', 'win32', 'x64'), null);
  const file = path.join(folder, 'update.json');
  fs.writeFileSync(file, JSON.stringify({ state: 'ready', latest: '0.7.0' }));
  assert.deepEqual(desktopUpdate(env, '0.6.9', 'win32', 'x64'), { version: '0.7.0' });
  fs.writeFileSync(file, JSON.stringify({ updated: { from: '0.6.9', to: '0.7.0' } }));
  assert.deepEqual(desktopUpdate(env, '0.7.0', 'darwin', 'arm64'),
    { version: '0.7.0', from: '0.6.9' });
  offer('../other');
  assert.equal(desktopUpdate(env, '0.6.9', 'win32', 'x64'), null);
});

test('formValues: a preset takes one key for both models; an empty key keeps the saved one; problems name the field', () => {
  const fast = formValues({ preset: 'fast', key: KEY }, {});
  assert.equal(fast.values.QUOTEMEM_CHAT_API_KEY, KEY);
  assert.equal(fast.values.QUOTEMEM_EMBED_API_KEY, KEY);
  assert.equal(fast.values.QUOTEMEM_CHAT_REASONING, 'off');
  assert.equal(fast.values.QUOTEMEM_REVIEW, 'standard');
  assert.deepEqual(formValues({ preset: 'fast', key: '' }, {}).problems, [{ field: 'key', code: 'missing' }]);
  assert.deepEqual(formValues({ preset: 'fast', key: 'two words' }, {}).problems, [{ field: 'key', code: 'invalid' }]);
  const kept = formValues({ preset: 'default', key: '' }, { ...fast.values });
  assert.equal(kept.values.QUOTEMEM_CHAT_API_KEY, KEY, 'the saved key of the same URL is kept');
  assert.equal(kept.values.QUOTEMEM_CHAT_REASONING, 'high');
  assert.deepEqual(formValues({ preset: 'nope' }, {}).problems, [{ field: 'preset', code: 'invalid' }]);
  assert.deepEqual(formValues({ preset: 'fast', key: KEY, review: 'full' }, {}, { fixedReview: 'standard' }).problems, [{ field: 'review', code: 'fixed' }]);
});

test('the page shows and saves the review of the store that the saved settings open', async () => {
  const home = path.join(root, 'another store');
  const store = path.join(home, 'new store');
  const env = { HOME: home, USERPROFILE: home, PATH: process.env.PATH };
  const file = auto.servicePaths(env).envFile;
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, `QUOTEMEM_REVIEW=standard\nQUOTEMEM_DATA_DIR=${store}\n`, { mode: 0o600 });
  const shown = () => {
    const { review, reviewFixed } = pageState(env, { release: 'test', autostart: { launcher: null } }).saved;
    return [review, reviewFixed];
  };
  const save = (review) => saveSetup({ form: { preset: 'fast', key: KEY, review } }, { env, release: 'test', autostart: { launcher: null }, drop: async () => ({}), start: async () => 0 });
  assert.deepEqual(shown(), ['standard', false]);
  fs.mkdirSync(path.join(store, 'workspace'), { recursive: true });
  for (const [providers, review] of [
    [{ add_mode: 'agent' }, 'standard'], [{ add_mode: 'agent', review: 'fast' }, 'fast'], [{ add_mode: 'full' }, 'full'],
    [{ add_mode: 'lean-local' }, 'fast'], [{ add_mode: 'agent', review: 'full' }, 'full'],
  ]) {
    fs.writeFileSync(path.join(store, 'workspace', 'workspace.json'), JSON.stringify({ providers }));
    assert.deepEqual(shown(), [review, true]);
  }
  assert.deepEqual((await save('standard')).problems, [{ field: 'review', code: 'fixed' }]);
  assert.equal((await save()).ok, true);
  assert.equal(auto.readServiceEnv(env).QUOTEMEM_REVIEW, 'full');
});

test('formValues: custom endpoints are checked; the embedding side takes the chat URL and key on the same host', () => {
  const bad = formValues({ preset: 'custom', chatUrl: 'http://example.com/v1', chatModel: '', chatKey: KEY, embedModel: 'e' }, {});
  assert.deepEqual(bad.problems.map((p) => `${p.field}:${p.code}`), ['chatUrl:url', 'chatModel:missing']);
  const good = formValues({ preset: 'custom', chatUrl: 'https://api.example.com/v1/', chatModel: 'm1', structured: 'json_object', reasoning: 'off', embedModel: 'e1', chatKey: KEY }, {});
  assert.deepEqual(good.values, {
    QUOTEMEM_CHAT_BASE_URL: 'https://api.example.com/v1', QUOTEMEM_CHAT_MODEL: 'm1', QUOTEMEM_CHAT_STRUCTURED_OUTPUT: 'json_object',
    QUOTEMEM_CHAT_REASONING: 'off', QUOTEMEM_EMBED_BASE_URL: 'https://api.example.com/v1', QUOTEMEM_EMBED_MODEL: 'e1',
    QUOTEMEM_CHAT_API_KEY: KEY, QUOTEMEM_EMBED_API_KEY: KEY, QUOTEMEM_REVIEW: 'standard',
  });
  const other = formValues({ preset: 'custom', chatUrl: 'https://a.example.com/v1', chatModel: 'm', embedUrl: 'https://b.example.com/v1', embedModel: 'e', chatKey: KEY }, {});
  assert.deepEqual(other.problems, [{ field: 'embedKey', code: 'missing' }], 'another host needs its own key');
  const one = { preset: 'custom', chatUrl: 'https://api.example.com/v1', chatModel: 'm', embedModel: 'e' };
  for (const embedUrl of ['', 'https://api.example.com/v1/embed']) {
    assert.deepEqual(formValues({ ...one, embedUrl }, {}).problems, [{ field: 'chatKey', code: 'missing' }], 'one key serves both: only the chat key is asked for');
    assert.deepEqual(formValues({ ...one, embedUrl, chatKey: 'two words' }, {}).problems, [{ field: 'chatKey', code: 'invalid' }]);
  }
  assert.deepEqual(formValues({ ...one, chatKey: KEY, embedKey: 'two words' }, {}).problems, [{ field: 'embedKey', code: 'invalid' }]);
  assert.deepEqual(formValues({ ...one, embedUrl: 'https://b.example.com/v1' }, {}).problems.map((p) => p.field), ['chatKey', 'embedKey'], 'two hosts: two keys');
});

test('checkOutcome: the provider\'s refusal, an overdue account and a rate limit are told apart', () => {
  assert.deepEqual(checkOutcome(null, 0, 'fast'), { ok: true });
  const key = checkOutcome({ ok: false, role: 'chat', code: 'http_401', provider_code: 'InvalidApiKey' }, 1, 'fast');
  assert.deepEqual([key.kind, key.model, key.what], ['key', 'chat', 'HTTP 401 InvalidApiKey']);
  assert.equal(checkOutcome({ role: 'embedding', code: 'http_400', provider_code: 'Arrearage' }, 1, 'fast').kind, 'arrears');
  assert.equal(checkOutcome({ role: 'chat', code: 'http_429' }, 1, 'fast').kind, 'rate');
  assert.equal(checkOutcome({ status: 'failed', code: 'bad_config', message: 'no' }, 2, null).kind, 'config');
  assert.equal(checkOutcome({ status: 'failed', code: 'provider_unavailable', message: 'no' }, 1, null).kind, 'unavailable');
  for (const report of [{ code: 'http_403' }, { code: 'http_400', provider_code: 'AccessDenied' }]) assert.equal(checkOutcome({ role: 'chat', ...report }, 1, 'fast').kind, 'access');
  assert.equal(checkOutcome({ role: 'chat', code: 'http_403', provider_code: 'InvalidApiKey' }, 1, 'fast').kind, 'key');
  assert.equal(checkOutcome(null, 7, null).what, 'exit 7');
});

// ------------------------------------------------------------- the server

// One request to the page, through http.request so Host and Origin can be set.
function call(page, route, { body, code = page.session ?? page.code, host, origin } = {}) {
  const headers = { 'x-quotemem-setup': code, host: host ?? `127.0.0.1:${page.port}` };
  const data = body === undefined ? null : JSON.stringify(body);
  if (data !== null) {
    headers['content-type'] = 'application/json';
    headers.origin = origin ?? `http://127.0.0.1:${page.port}`;
  }
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port: page.port, path: route, method: data === null ? 'GET' : 'POST', headers }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        resolve({ status: res.statusCode, headers: res.headers, text, json: () => JSON.parse(text) });
      });
    });
    req.on('error', reject);
    req.end(data ?? undefined);
  });
}

test('the page: guarded by Host, the one-time code and Origin; save writes the settings, connects the ticked apps and starts the service', async () => {
  fs.mkdirSync(workbuddyDir, { recursive: true });
  fs.writeFileSync(path.join(workbuddyDir, 'mcp.json'), JSON.stringify({ mcpServers: { other: { command: 'x' } } }));
  const claudeDir = process.platform === 'win32' ? path.join(process.env.APPDATA, 'Claude')
    : process.platform === 'darwin' ? path.join(HOME, 'Library', 'Application Support', 'Claude') : path.join(HOME, '.config', 'Claude');
  fs.mkdirSync(claudeDir, { recursive: true });
  const checks = [];
  const starts = [];
  const opens = [];
  const page = await startSetupServer({
    release: 'test',
    autostart: { launcher: null },
    check: async (values) => { checks.push(values); return { ok: true }; },
    start: async (_env, { out, progress }) => {
      const opening = { en: 'Checking the catalog', zh: '正在核对目录' };
      progress(opening);
      assert.deepEqual((await call(page, '/api/progress')).json().opening, opening);
      starts.push(Date.now());
      out.write('The QuoteMem memory service is running.\n');
      return 0;
    },
    open: async (_env, { out }) => { opens.push(Date.now()); out.write('Opened.\n'); return 0; },
  });
  assert.match(page.url, /^http:\/\/127\.0\.0\.1:\d+\/#k=[0-9a-f]{64}$/);

  const html = await call(page, '/');
  assert.equal(html.status, 200);
  assert.match(html.headers['content-security-policy'], /script-src 'self'/);
  assert.match(html.text, /setup\.js/);
  assert.match(html.text, /src="\/logo\.svg"/);
  const mark = await call(page, '/logo.svg');
  assert.equal(mark.headers['content-type'], 'image/svg+xml');
  assert.match(mark.text, /prefers-color-scheme: dark/);
  assert.equal((await call(page, '/api/state', { code: 'f'.repeat(64) })).status, 403, 'a wrong code is refused');
  assert.equal((await call(page, '/api/state', { host: `localhost:${page.port}` })).status, 421, 'another Host is refused');
  assert.equal((await call(page, '/api/check', { body: {}, origin: 'http://evil.example' })).status, 403, 'another Origin is refused');
  for (const target of ['//', '///', '//[', '/\\\\', '/%', '/../setup.js', '//evil.example/setup.js', 'http://evil.example/']) {
    assert.equal((await call(page, target, { code: '' })).status, 404, `${target} is no page of the setup and ends nothing`);
  }

  const state = (await call(page, '/api/state')).json();
  assert.match(state.session, /^[0-9a-f]{64}$/);
  assert.equal((await call(page, '/api/check', { body: {}, code: page.code })).status, 403, 'the URL code opens only the first /api/state');
  page.session = state.session;
  assert.equal((await call(page, '/api/state', { code: page.code })).status, 403, 'the URL code works once');
  assert.equal(state.configured, false);
  assert.equal(state.saved.preset, null);
  assert.deepEqual(state.apps.map((a) => a.tool), ['workbuddy', 'claude-desktop']);
  assert.deepEqual(state.apps[0].rule, { file: workbuddyRuleFile(path.join(workbuddyDir, 'mcp.json')), state: 'missing' });
  assert.equal(state.autostart.supported, false);

  const problems = (await call(page, '/api/check', { body: { form: { preset: 'fast', key: '' } } })).json();
  assert.deepEqual(problems.problems, [{ field: 'key', code: 'missing' }]);
  assert.deepEqual((await call(page, '/api/check', { body: { form: { preset: 'fast', key: KEY } } })).json(), { ok: true });
  assert.equal(checks.at(-1).QUOTEMEM_CHAT_API_KEY, KEY, 'the check gets the typed key');
  assert.ok(!fs.existsSync(envFile), 'a check saves nothing');

  const saved = await call(page, '/api/save', { body: { form: { preset: 'fast', key: KEY }, apps: { workbuddy: { on: true, rule: true }, 'claude-desktop': { on: false } } } });
  assert.equal(saved.status, 200, saved.text);
  assert.ok(!saved.text.includes(KEY), 'the key is never sent back');
  const result = saved.json();
  assert.equal(result.ok, true);
  assert.deepEqual(result.apps.map((a) => [a.tool, a.done]), [['workbuddy', 'connected']]);
  assert.equal(result.service.code, 0);
  assert.equal(starts.length, 1);
  const env = fs.readFileSync(envFile, 'utf8');
  assert.match(env, new RegExp(`^QUOTEMEM_CHAT_API_KEY=${KEY}$`, 'm'));
  assert.match(env, /^QUOTEMEM_CHAT_REASONING=off$/m);
  if (process.platform !== 'win32') assert.equal(fs.statSync(envFile).mode & 0o777, 0o600);
  const wb = readJson(path.join(workbuddyDir, 'mcp.json'));
  assert.deepEqual(Object.keys(wb.mcpServers), ['other', 'quotemem']);
  assert.equal(wb.mcpServers.quotemem.env.QUOTEMEM_AUTO, '0');
  assert.equal(fs.readFileSync(path.join(workbuddyDir, 'rules', 'quotemem.md'), 'utf8'), WORKBUDDY_RULE);
  assert.ok(!fs.existsSync(path.join(claudeDir, 'claude_desktop_config.json')), 'an unticked app is not written');

  const again = (await call(page, '/api/state')).json();
  assert.equal(again.configured, true);
  assert.deepEqual([again.saved.preset, again.saved.hasKey], ['fast', true]);
  assert.ok(!JSON.stringify(again).includes(KEY));
  assert.deepEqual([again.apps[0].connected, again.apps[0].rule.state], [true, 'ours']);

  // Unticking the rule keeps the app connected and takes the rule out; an empty key keeps the saved one.
  const noRule = (await call(page, '/api/save', { body: { form: { preset: 'fast', key: '' }, apps: { workbuddy: { on: true, rule: false } } } })).json();
  assert.equal(noRule.ok, true);
  assert.ok(!fs.existsSync(path.join(workbuddyDir, 'rules', 'quotemem.md')));
  assert.ok(readJson(path.join(workbuddyDir, 'mcp.json')).mcpServers.quotemem);
  assert.match(fs.readFileSync(envFile, 'utf8'), new RegExp(`^QUOTEMEM_CHAT_API_KEY=${KEY}$`, 'm'));

  // Unticking the app takes QuoteMem out of it.
  const off = (await call(page, '/api/save', { body: { form: { preset: 'fast', key: '' }, apps: { workbuddy: { on: false } } } })).json();
  assert.deepEqual(off.apps.map((a) => [a.tool, a.done]), [['workbuddy', 'removed']]);
  assert.deepEqual(Object.keys(readJson(path.join(workbuddyDir, 'mcp.json')).mcpServers), ['other']);

  const opened = (await call(page, '/api/open', { body: {} })).json();
  assert.equal(opened.code, 0);
  assert.deepEqual(await page.done, { saved: true, uninstalled: false }, 'the page stops once the console opens');
  assert.equal(opens.length, 1);
  await assert.rejects(fetch(`http://127.0.0.1:${page.port}/`), 'nothing listens any more');
});

test('the page stops on Close and after the idle time; closing without saving succeeds', async () => {
  const closing = await startSetupServer({ release: 'test', autostart: { launcher: null } });
  closing.session = (await call(closing, '/api/state')).json().session;
  assert.equal((await call(closing, '/api/close', { body: {} })).status, 200);
  assert.deepEqual(await closing.done, { saved: false, uninstalled: false });
  const idle = await startSetupServer({ release: 'test', autostart: { launcher: null }, idleMs: 50 });
  assert.deepEqual(await idle.done, { saved: false, uninstalled: false });

  // The CLI prints the link with --no-open; the link holds the code only in its fragment.
  const home = path.join(root, '\u65b0 cli');
  fs.mkdirSync(home);
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, APPDATA: path.join(home, 'r'), ...WINDOWS_ENV };
  const child = spawn(process.execPath, [CLI, 'setup', '--ui', '--no-open'], { env, cwd: home, stdio: ['ignore', 'pipe', 'pipe'] });
  let out = '';
  const link = await new Promise((resolve, reject) => {
    child.stdout.on('data', (d) => {
      out += d;
      const match = /(http:\/\/127\.0\.0\.1:(\d+)\/#k=([0-9a-f]{64}))/.exec(out);
      if (match) resolve({ port: Number(match[2]), code: match[3] });
    });
    child.on('exit', (code) => reject(new Error(`exited ${code}: ${out}`)));
  });
  const exited = new Promise((resolve) => { child.on('exit', resolve); });
  const linked = await call(link, '/api/state');
  assert.equal(linked.status, 200);
  link.session = linked.json().session;
  assert.equal((await call(link, '/api/close', { body: {} })).status, 200);
  const code = await exited;
  assert.equal(code, 0);
  const help = await quotemem(['setup', '--ui', '--help'], env);
  assert.equal(help.code, 0);
  assert.ok(help.out.includes(`exits ${code} even if you close it without saving`), help.out);
});

// ------------------------------------------------------------- autostart

test('a check that outlasts the idle time keeps the page, also when the page '
  + 'reloads meanwhile; idle time counts from its answer', async (t) => {
  const begun = barrier(t);
  const answerGate = barrier(t);
  const timer = setTimeout;
  const cancel = clearTimeout;
  let expire;
  const idle = { unref() {} };
  t.mock.method(globalThis, 'setTimeout', (wake, ms, ...args) => {
    if (ms !== 1500) return timer(wake, ms, ...args);
    expire = wake;
    return idle;
  });
  t.mock.method(globalThis, 'clearTimeout', (id) => {
    if (id === idle) expire = null;
    else cancel(id);
  });
  const page = await startSetupServer({
    release: 'test', autostart: { launcher: null }, idleMs: 1500,
    check: async () => {
      begun.release();
      await answerGate.ready;
      return { ok: true };
    },
  });
  let stopped = false;
  void page.done.then(() => { stopped = true; });
  page.session = (await call(page, '/api/state')).json().session;
  const answer = call(page, '/api/check', { body: { form: { preset: 'fast', key: KEY } } });
  await begun.ready;
  assert.equal((await call(page, '/api/state')).status, 200);
  assert.equal(expire, null, 'reloading cannot arm idle expiry during a check');
  answerGate.release();
  assert.deepEqual((await answer).json(), { ok: true }, 'a local model may download for longer than the idle time');
  assert.equal(stopped, false);
  expire();
  assert.deepEqual(await page.done, { saved: false, uninstalled: false }, 'idle time counts again after the answer');
});

// A check as uvx runs it: the program started hands the work to one of its own, which keeps the
// output open and writes its pid to `file`. `ends`: the first one ends by itself with this code.
function nestedCheck(name, { ends = null, says = '' } = {}) {
  const file = path.join(root, `${name}.pid`);
  const worker = `process.on('SIGTERM', () => {}); require('node:fs').writeFileSync(${JSON.stringify(file)}, String(process.pid)); setTimeout(() => {}, 120000);`;
  const first = `require('node:child_process').spawn(process.execPath, ['-e', ${JSON.stringify(worker)}], { stdio: 'inherit' });`
    + (ends === null ? '' : ` const fs = require('node:fs'); const wait = setInterval(() => { if (fs.existsSync(${JSON.stringify(file)})) { clearInterval(wait); console.log(${JSON.stringify(says)}); process.exitCode = ${ends}; process.stdout.write('', () => process.exit()); } }, 20);`);
  return { file, launcher: { kind: 'runtime', command: process.execPath, args: ['-e', first] }, pid: () => Number(fs.readFileSync(file, 'utf8')) };
}
const running = (pid) => {
  try { process.kill(pid, 0); return true; } catch (error) { return error?.code === 'EPERM'; }
};
const started = (nested) => waitFor(() => fs.existsSync(nested.file) && fs.readFileSync(nested.file, 'utf8') !== '', 20_000, 'the nested process');

// Run the checker's periodic download check at a chosen instant.
function checkClock(t) {
  const interval = setInterval;
  let now = 0;
  let tick;
  t.mock.method(performance, 'now', () => now);
  t.mock.method(globalThis, 'setInterval', (wake, ms, ...args) => {
    if (ms !== 1000) return interval(wake, ms, ...args);
    tick = wake;
    return interval(wake, HANG_MS);
  });
  return (ms) => {
    now += ms;
    tick();
  };
}

test('a key check ends at its limit with every process it started, and nothing else', async (t) => {
  const nested = nestedCheck('limit');
  const bystander = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 120000)'], { stdio: 'ignore' });
  try {
    const advance = checkClock(t);
    const pending = runCheck({}, {
      env: { ...process.env }, timeoutMs: 4000, launcher: nested.launcher,
    });
    await started(nested);
    advance(4001);
    const result = await pending;
    assert.deepEqual([result.ok, result.kind, result.what], [false, 'other', 'timeout']);
    await waitFor(() => !running(nested.pid()), 40_000, 'the end of the nested process');
    assert.equal(running(bystander.pid), true, 'a process this check did not start keeps running');
  } finally {
    stopChild(bystander);
  }
});

test('a key check outlives its limit while it downloads the local model', async (t) => {
  const home = path.join(root, 'downloading');
  const file = path.join(home, '.quotemem-models', 'download.json');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const advance = checkClock(t);
  const release = path.join(home, 'release');
  const script = `
    const fs = require('node:fs');
    const waiting = setInterval(() => {
      if (!fs.existsSync(${JSON.stringify(release)})) return;
      clearInterval(waiting);
      console.log(JSON.stringify({ ok: true }));
    }, 20);
  `;
  const pending = runCheck({ QUOTEMEM_EMBED_PROVIDER: 'local' }, {
    env: { ...process.env, HOME: home, USERPROFILE: home }, timeoutMs: 3000,
    launcher: { kind: 'runtime', command: process.execPath, args: ['-e', script] },
  });
  try {
    for (const received of [1, 2, 3]) {
      fs.writeFileSync(file, JSON.stringify({ received }));
      fs.utimesSync(file, received, received);
      advance(2000);
    }
  } finally {
    fs.writeFileSync(release, '');
  }
  assert.deepEqual(await pending, { ok: true });
});

test('a key check that ended answers although a process it started keeps the output open', async () => {
  const nested = nestedCheck('left', { ends: 1, says: JSON.stringify({ ok: false, role: 'chat', code: 'http_401', provider_code: 'InvalidApiKey' }) });
  const result = await runCheck({}, { env: { ...process.env }, timeoutMs: 60_000, launcher: nested.launcher });
  try {
    assert.deepEqual([result.kind, result.model, result.what], ['key', 'chat', 'HTTP 401 InvalidApiKey']);
  } finally {
    // Windows ends it with the process that started it.
    if (running(nested.pid())) process.kill(nested.pid(), 'SIGKILL');
  }
});

test('Close stops the page while a check runs, and the check with it', async () => {
  const nested = nestedCheck('close');
  const page = await startSetupServer({
    release: 'test', autostart: { launcher: null },
    check: (values, options) => runCheck(values, { ...options, launcher: nested.launcher }),
  });
  page.session = (await call(page, '/api/state')).json().session;
  const answer = call(page, '/api/check', { body: { form: { preset: 'fast', key: KEY } } }).catch((error) => error);
  await started(nested);
  assert.equal((await call(page, '/api/save', { body: {} })).status, 409, 'one step at a time');
  assert.equal((await call(page, '/api/close', { body: {} })).status, 200);
  assert.deepEqual(await page.done, { saved: false, uninstalled: false });
  await answer;
  await waitFor(() => !running(nested.pid()), 40_000, 'the end of the nested process');
});

test('Close stops the page while the service starts; the start goes on', async () => {
  const home = path.join(root, 'closing');
  fs.mkdirSync(home);
  let begin;
  const begun = new Promise((resolve) => { begin = resolve; });
  let finish;
  const page = await startSetupServer({
    env: { PATH: process.env.PATH, HOME: home, USERPROFILE: home }, release: 'test', autostart: { launcher: null },
    start: () => new Promise((resolve) => { finish = () => resolve(0); begin(); }),
  });
  page.session = (await call(page, '/api/state')).json().session;
  const answer = call(page, '/api/save', { body: { form: { preset: 'fast', key: KEY } } }).catch((error) => error);
  await begun;
  assert.equal((await call(page, '/api/close', { body: {} })).status, 200);
  await page.done;
  await answer;
  finish();
  assert.match(fs.readFileSync(path.join(home, '.quotemem', 'service.env'), 'utf8'), /QUOTEMEM_CHAT_API_KEY=/);
});

test('saving Settings keeps an enabled sign-in item and points it to this copy', async () => {
  const script = fs.readFileSync(path.join(INTEGRATIONS, 'cli', 'setup-ui', 'setup.js'), 'utf8');
  const checked = (configured, autostart) => {
    const box = {};
    const browser = {
      location: { hash: '' }, history: { replaceState() {} }, navigator: { language: 'en' }, URLSearchParams,
      document: { addEventListener() {}, getElementById: () => box },
    };
    vm.runInNewContext(`${script}\nstate = ${JSON.stringify({ configured, autostart })}; loadAutostart();`, browser);
    return box.checked;
  };
  const env = { HOME: path.join(root, 'repoint sign-in') };
  const old = macApp('old sign-in').launcher;
  const launcher = macApp('new sign-in').launcher;
  const options = { env, platform: 'darwin', launcher };
  assert.equal(desktop.setAutostart(true, { ...options, launcher: old }).ok, true);
  const other = desktop.autostartState(options);
  assert.equal(other.current, false);
  assert.equal(checked(true, other), true);
  const outcome = await saveSetup({ form: { preset: 'fast', key: KEY }, autostart: checked(true, other) }, {
    env, autostart: options, release: 'test', start: async () => 0,
  });
  assert.equal(outcome.ok, true);
  assert.equal(desktop.autostartState(options).target, launcher);
  assert.equal(checked(true, desktop.autostartState(options)), true);
  assert.equal(checked(true, { supported: true, on: false }), false);
  assert.equal(checked(false, { supported: true, on: false }), true);
  assert.equal(checked(false, { supported: false, on: false }), false);
});

test('a save over a store drops the models chosen on the memory console, and starts a service that uses them again', { skip: process.platform === 'win32' && 'POSIX processes' }, async () => {
  const home = path.join(root, 'chosen models');
  fs.mkdirSync(path.join(home, '.local', 'share', 'quotemem', 'workspace'), { recursive: true });
  let source = 'chosen';
  const service = http.createServer((req, res) => {
    const token = 'fake-service-token';
    if (req.url === '/agent/listener') {
      const proof = listenerProof(token, '127.0.0.1', service.address().port, String(req.headers['x-quotemem-challenge']));
      res.setHeader('content-type', 'application/json');
      return res.end(JSON.stringify({ proof }));
    }
    return res.end(JSON.stringify(req.url === '/agent/status' ? { settings: { items: [{ name: 'models', source }], lines: [] } } : {}));
  });
  await listen(service);
  const url = `http://127.0.0.1:${service.address().port}`;
  const env = { HOME: home, USERPROFILE: home, PATH: process.env.PATH, QUOTEMEM_URL: url, QUOTEMEM_TOKEN: 'fake-service-token' };
  // The recorded service: a program that ends when it is told to.
  let child = null;
  const record = () => {
    child = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'quotemem', 'serve'], { stdio: 'ignore' });
    fs.writeFileSync(auto.servicePaths(env).lock, JSON.stringify({ pid: child.pid, url, startedAt: Date.now() }));
  };
  const save = async (stay = false) => {
    const steps = [];
    const outcome = await saveSetup({ form: { preset: 'fast', key: KEY } }, {
      env, release: 'test', autostart: { launcher: null },
      drop: async () => { steps.push(auto.serviceState(env).running ? 'drop while it runs' : 'drop'); return { stay, budget: false }; },
      start: async () => { steps.push('start'); return 0; },
    });
    assert.equal(outcome.ok, true);
    return [...steps, outcome.modelsStay];
  };
  try {
    assert.deepEqual(await save(), ['drop', 'start', false], 'no service runs');
    record();
    assert.deepEqual(await save(), ['drop', 'start', false], 'the same settings, and it uses a choice');
    record();
    source = 'QUOTEMEM_CHAT_MODEL';
    assert.deepEqual(await save(), ['start', false], 'the same settings, and no choice: it goes on');
    assert.equal(auto.serviceState(env).running, true);
    child.kill();
    await once(child, 'exit');
    assert.deepEqual(await save(true), ['drop', 'start', true]);
  } finally {
    child?.kill();
    service.close();
  }
});

test('autostart on macOS: a LaunchAgent that runs the launcher with --autostart; off removes only ours', () => {
  const home = path.join(root, '\u82f9\u679c home');
  fs.mkdirSync(home);
  const env = { HOME: home };
  const launcher = path.join(home, 'Q App', 'QuoteMem.app', 'Contents', 'MacOS', 'QuoteMem');
  const file = desktop.agentFile(env, 'darwin');
  assert.deepEqual(desktop.autostartState({ env, platform: 'darwin', launcher }), { supported: true, on: false, target: null, launcher, current: false });
  const on = desktop.setAutostart(true, { env, platform: 'darwin', launcher });
  assert.equal(on.ok, true);
  const text = fs.readFileSync(file, 'utf8');
  assert.equal(desktop.launcherOfAgent(text), launcher);
  assert.match(text, /<string>--autostart<\/string>/);
  assert.match(text, /<key>RunAtLoad<\/key>\s*<true\/>/);
  assert.match(text, /<key>AbandonProcessGroup<\/key>\s*<true\/>/);
  assert.equal(desktop.autostartState({ env, platform: 'darwin', launcher }).current, true);
  assert.equal(desktop.setAutostart(false, { env, platform: 'darwin', launcher }).ok, true);
  assert.ok(!fs.existsSync(file));
  fs.writeFileSync(file, '<plist><dict><key>Label</key><string>someone.else</string></dict></plist>');
  assert.match(desktop.setAutostart(false, { env, platform: 'darwin', launcher }).message, /is not QuoteMem's, so it is kept/);
  assert.ok(fs.existsSync(file));
  // A path with XML characters survives.
  const odd = path.join(home, 'a&b <c>', 'QuoteMem');
  assert.equal(desktop.launcherOfAgent(desktop.agentPlist(odd)), odd);
});

test('autostart on Windows: the Run value runs the quoted launcher with signin; off keeps a value that is not QuoteMem\'s', () => {
  const store = new Map();
  const registry = { read: () => store.get('v') ?? null, write: (data) => store.set('v', data), remove: () => store.delete('v') };
  const launcher = 'C:\\Users\\\u7528\u6237\\Downloads\\QuoteMem 0.5\\QuoteMem.exe';
  assert.equal(desktop.setAutostart(true, { platform: 'win32', registry, launcher }).ok, true);
  assert.equal(store.get('v'), `"${launcher}" signin`, 'the sign-in command of the zip launcher');
  assert.deepEqual(desktop.autostartState({ platform: 'win32', registry, launcher }), { supported: true, on: true, target: launcher, launcher, current: true });
  assert.equal(desktop.autostartState({ platform: 'win32', registry, launcher: 'D:\\other\\QuoteMem.exe' }).current, false);
  assert.equal(desktop.setAutostart(false, { platform: 'win32', registry, launcher }).ok, true);
  assert.equal(store.has('v'), false);
  store.set('v', '"C:\\tools\\other.exe" --autostart');
  assert.match(desktop.setAutostart(false, { platform: 'win32', registry, launcher }).message, /does not start QuoteMem, so it is kept/);
  assert.equal(store.has('v'), true);
  assert.equal(desktop.launcherOfRunValue('"C:\\x\\QuoteMem.exe" --autostart'), 'C:\\x\\QuoteMem.exe');
  assert.equal(desktop.launcherOfRunValue('C:\\x\\QuoteMem.exe --autostart'), null);
  assert.equal(desktop.setAutostart(true, { platform: 'win32', registry, launcher: null }).ok, false, 'no launcher, no entry');
});

test('desktopLauncher: QUOTEMEM_LAUNCHER, else the launcher beside the app\'s runtime', () => {
  const app = path.join(root, '\u5e94\u7528 zip');
  fs.mkdirSync(app);
  const exe = path.join(app, 'QuoteMem.exe');
  assert.equal(desktop.desktopLauncher({ env: {}, platform: 'win32', bundle: { root: app } }), null);
  fs.writeFileSync(exe, '');
  assert.equal(desktop.desktopLauncher({ env: {}, platform: 'win32', bundle: { root: app } }), exe);
  assert.equal(desktop.desktopLauncher({ env: { QUOTEMEM_LAUNCHER: exe }, platform: process.platform, bundle: null }), exe);
  assert.equal(desktop.desktopLauncher({ env: { QUOTEMEM_LAUNCHER: 'relative\\QuoteMem.exe' }, platform: 'win32', bundle: null }), null);
  const resources = path.join(root, 'QuoteMem.app', 'Contents', 'Resources');
  const macos = path.join(root, 'QuoteMem.app', 'Contents', 'MacOS');
  fs.mkdirSync(resources, { recursive: true });
  fs.mkdirSync(macos, { recursive: true });
  fs.writeFileSync(path.join(macos, 'QuoteMem'), '');
  assert.equal(desktop.desktopLauncher({ env: {}, platform: 'darwin', bundle: { root: resources } }), path.join(macos, 'QuoteMem'));
  assert.equal(desktop.desktopLauncher({ env: {}, platform: 'linux', bundle: { root: resources } }), null);
});

test('quotemem autostart: status without the desktop app, usage errors', async () => {
  const home = path.join(root, 'cli autostart');
  fs.mkdirSync(home);
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, ...WINDOWS_ENV };
  const status = await quotemem(['autostart', 'status'], env);
  assert.equal(status.code, 0, status.err);
  if (process.platform === 'linux') assert.match(status.out, /not available/);
  assert.equal((await quotemem(['autostart', 'maybe'], env)).code, 2);
  // Off changes nothing where there is no start at sign-in to change (Windows would read the real HKCU).
  if (process.platform === 'linux') {
    const off = await quotemem(['autostart', 'off'], env);
    assert.equal(off.code, 0, off.err);
  }
});

// ------------------------------------------------------------- WorkBuddy rule

test('install workbuddy writes its rule file once; --remove takes out only an unchanged rule', async () => {
  const home = path.join(root, '\u5de5\u4f5c home');
  const dir = path.join(home, '.workbuddy');
  fs.mkdirSync(dir, { recursive: true });
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home, APPDATA: path.join(home, 'r'), ...WINDOWS_ENV };
  const rule = path.join(dir, 'rules', 'quotemem.md');
  const dry = await quotemem(['install', 'workbuddy'], env);
  assert.equal(dry.code, 0, dry.err);
  assert.match(dry.out, /alwaysApply: true/);
  assert.ok(!fs.existsSync(rule), 'a dry run writes no rule');
  const written = await quotemem(['install', 'workbuddy', '--write'], env);
  assert.equal(written.code, 0, written.err);
  assert.equal(fs.readFileSync(rule, 'utf8'), WORKBUDDY_RULE);
  assert.match(WORKBUDDY_RULE, /quotemem_search/);
  assert.match(WORKBUDDY_RULE, /quotemem_add/);
  const removed = await quotemem(['install', 'workbuddy', '--remove', '--write'], env);
  assert.equal(removed.code, 0, removed.err);
  assert.ok(!fs.existsSync(rule));
  // A changed rule (or the user's own file of that name) is never overwritten or removed.
  fs.writeFileSync(rule, '# my own rule\n');
  const kept = await quotemem(['install', 'workbuddy', '--write'], env);
  assert.match(kept.out, /was not written by QuoteMem, so it is kept/);
  assert.equal(fs.readFileSync(rule, 'utf8'), '# my own rule\n');
  await quotemem(['install', 'workbuddy', '--remove', '--write'], env);
  assert.equal(fs.readFileSync(rule, 'utf8'), '# my own rule\n');
});

test('a copy that goes away (inside a zip, a disk image, App Translocation) is never written into a sign-in entry', () => {
  const env = { TEMP: 'C:\\Users\\u\\AppData\\Local\\Temp', LOCALAPPDATA: 'C:\\Users\\u\\AppData\\Local' };
  assert.equal(desktop.transientPath('C:\\Users\\u\\AppData\\Local\\Temp\\Temp1_QuoteMem.zip\\QuoteMem\\QuoteMem.exe', { env, platform: 'win32' }), true);
  assert.equal(desktop.transientPath('C:\\Users\\u\\Downloads\\QuoteMem\\QuoteMem.exe', { env, platform: 'win32' }), false);
  assert.equal(desktop.transientPath('/Volumes/QuoteMem/QuoteMem.app/Contents/MacOS/QuoteMem', { platform: 'darwin' }), true);
  assert.equal(desktop.transientPath('/private/var/folders/x/AppTranslocation/1/d/QuoteMem.app/Contents/MacOS/QuoteMem', { platform: 'darwin' }), true);
  assert.equal(desktop.transientPath('/Applications/QuoteMem.app/Contents/MacOS/QuoteMem', { platform: 'darwin' }), false);
  const home = path.join(root, 'translocated home');
  fs.mkdirSync(home);
  const launcher = '/Volumes/QuoteMem/QuoteMem.app/Contents/MacOS/QuoteMem';
  assert.equal(desktop.autostartState({ env: { HOME: home }, platform: 'darwin', launcher }).supported, false);
  assert.equal(desktop.setAutostart(true, { env: { HOME: home }, platform: 'darwin', launcher }).ok, false);
  assert.ok(!fs.existsSync(desktop.agentFile({ HOME: home }, 'darwin')));
});

test('the page shows WorkBuddy\'s entry to paste when WorkBuddy is not found', () => {
  // WorkBuddy kept in a folder that does not exist (WORKBUDDY_CONFIG_DIR): not found.
  process.env.WORKBUDDY_CONFIG_DIR = path.join(root, 'no workbuddy here');
  try {
    const state = pageState(process.env, { release: 'test', autostart: { launcher: null } });
    const [first] = state.apps;
    assert.deepEqual([first.tool, first.action, first.missing, first.file], ['workbuddy', 'snippet', true, null]);
    const entry = JSON.parse(first.snippet).mcpServers.quotemem;
    assert.deepEqual([entry.type, entry.command, entry.args.at(-1), entry.env], ['stdio', nodePath(), 'mcp', { QUOTEMEM_AUTO: '0' }]);
    assert.equal(state.apps.filter((app) => app.tool === 'workbuddy').length, 1);
  } finally {
    delete process.env.WORKBUDDY_CONFIG_DIR;
  }
});

test('setup --ui with no window and no terminal exits NO_WINDOW at once and writes no link', async () => {
  const written = { out: '', err: '' };
  const out = { write: (text) => { written.out += text; } };
  const err = { write: (text) => { written.err += text; } };
  const launched = [];
  const launch = async (argv) => { launched.push(argv); return false; };
  const env = { ...process.env, DISPLAY: ':0' };
  const code = await cmdSetupUi(['--ui'], { env, release: 'test', out, err, launch, platform: 'linux' });
  assert.equal(code, NO_WINDOW);
  assert.equal(NO_WINDOW, 4);
  assert.doesNotMatch(written.out + written.err, /#k=/);
  assert.match(written.err, /No browser window could be opened/);
});

// ------------------------------------------------------------- uninstall

const MACOS = path.join(INTEGRATIONS, '..', 'packaging', 'macos');

test('the macOS launcher accepts a closed setup page from Settings and first launch', { skip: process.platform === 'win32' }, async () => {
  const mac = macApp('launcher setup');
  fs.copyFileSync(path.join(MACOS, 'QuoteMem.sh'), mac.launcher);
  const cli = path.join(mac.app, 'Contents', 'Resources', 'app', 'integrations', 'cli', 'quotemem.mjs');
  fs.mkdirSync(path.dirname(cli), { recursive: true });
  fs.writeFileSync(cli, '');
  fs.writeFileSync(mac.node, '#!/bin/sh\ncase "$2" in start) exit 3;; setup) [ "$3" = --ui ];; *) exit 2;; esac\n');
  for (const args of [['--setup'], []]) {
    const child = spawn('sh', [mac.launcher, ...args], { env: { ...process.env, HOME: mac.folder }, stdio: 'ignore' });
    assert.equal(await new Promise((resolve, reject) => {
      child.on('error', reject);
      child.on('exit', resolve);
    }), 0);
  }
  assert.match(fs.readFileSync(path.join(mac.folder, '.quotemem', 'launch.log'), 'utf8'), /quotemem start\n.*exit 3\n.*quotemem setup --ui\n.*exit 0/);
});

/** QuoteMem.app (with its own Node) and QuoteMem Settings.app in a temp folder (the real Info.plist templates). */
function macApp(name) {
  const folder = path.join(root, name);
  for (const [bundle, plist, program] of [['QuoteMem.app', 'Info.plist', 'QuoteMem'], ['QuoteMem Settings.app', 'Settings.plist', 'QuoteMem Settings']]) {
    fs.mkdirSync(path.join(folder, bundle, 'Contents', 'MacOS'), { recursive: true });
    fs.copyFileSync(path.join(MACOS, plist), path.join(folder, bundle, 'Contents', 'Info.plist'));
    fs.writeFileSync(path.join(folder, bundle, 'Contents', 'MacOS', program), '#!/bin/sh\n', { mode: 0o755 });
  }
  const app = path.join(folder, 'QuoteMem.app');
  const node = path.join(app, 'Contents', 'Resources', 'node', 'bin', 'node');
  fs.mkdirSync(path.dirname(node), { recursive: true });
  fs.writeFileSync(node, '#!/bin/sh\n', { mode: 0o755 });
  return { folder, app, node, settings: path.join(folder, 'QuoteMem Settings.app'), launcher: path.join(app, 'Contents', 'MacOS', 'QuoteMem') };
}

/** A QuoteMem folder of the Windows zip, with Uninstall QuoteMem.exe. */
function windowsFolder(name) {
  const folder = path.join(root, name);
  fs.mkdirSync(folder, { recursive: true });
  for (const exe of ['QuoteMem.exe', 'Uninstall QuoteMem.exe']) fs.writeFileSync(path.join(folder, exe), '');
  return { folder, launcher: path.join(folder, 'QuoteMem.exe'), uninstaller: path.join(folder, 'Uninstall QuoteMem.exe') };
}

const noRegistry = { read: () => null, write() {}, remove() {} };
// The test folders are in the temp folder, where a Windows copy counts as one that goes away
// (inside a zip): this environment names no temp folder.
const notInTemp = { ...process.env, TEMP: '', TMP: '' };

test('the page offers Uninstall only for the desktop app: the apps to trash on a Mac, the uninstaller on Windows', () => {
  const folders = desktop.keptFolders(process.env);
  assert.equal(folders.settingsDir, path.join(HOME, '.quotemem'));
  assert.equal(pageState(process.env, { release: 'test', autostart: { launcher: null } }).uninstall, null, 'npm or uvx: no section');
  const mac = macApp('page mac');
  assert.deepEqual(pageState(process.env, { release: 'test', node: mac.node, autostart: { platform: 'darwin', launcher: mac.launcher } }).uninstall, {
    kind: 'trash', apps: [mac.app, mac.settings], ...folders,
  });
  assert.equal(pageState(process.env, { release: 'test', autostart: { platform: 'darwin', launcher: mac.launcher } }).uninstall, null,
    'a page run by another Node (QUOTEMEM_LAUNCHER naming the app) offers no uninstall');
  const win = windowsFolder('page win');
  assert.deepEqual(pageState(notInTemp, { release: 'test', autostart: { platform: 'win32', launcher: win.launcher, registry: noRegistry } }).uninstall, {
    kind: 'exe', folder: win.folder, ...folders,
  });
  assert.equal(pageState(process.env, { release: 'test', autostart: { platform: 'linux', launcher: mac.launcher } }).uninstall, null);
});

/** A POST without the JSON content type (the shared guard refuses it). */
function postText(page, route) {
  return new Promise((resolve, reject) => {
    const req = http.request({
      host: '127.0.0.1', port: page.port, path: route, method: 'POST',
      headers: { 'x-quotemem-setup': page.session, origin: `http://127.0.0.1:${page.port}`, 'content-type': 'text/plain' },
    }, (res) => { res.resume(); res.on('end', () => resolve(res.statusCode)); });
    req.on('error', reject);
    req.end('{"confirm":true}');
  });
}

test('POST /api/uninstall on a Mac: guarded, confirmed, worked out on the server; the page stops after a removal', async () => {
  const none = await startSetupServer({ release: 'test', autostart: { launcher: null }, uninstall: async () => assert.fail('no app, no uninstall') });
  none.session = (await call(none, '/api/state')).json().session;
  assert.equal((await call(none, '/api/uninstall', { body: { confirm: true } })).status, 409, 'no desktop app');
  none.close();

  const mac = macApp('api mac');
  const other = await startSetupServer({ release: 'test', node: '/n/node', autostart: { platform: 'darwin', launcher: mac.launcher }, uninstall: async () => assert.fail('another Node, no uninstall') });
  other.session = (await call(other, '/api/state')).json().session;
  assert.equal((await call(other, '/api/uninstall', { body: { confirm: true } })).status, 409, 'not the app\'s own Node');
  other.close();

  const runs = [];
  let code = 1;
  const uninstall = async (target) => {
    runs.push(target);
    return { code, steps: [{ step: 'service', ok: code !== 1, kept: null, lines: ['x'] }], trashed: [], left: [], notes: [], settingsDir: 's', dataDir: 'd' };
  };
  const page = await startSetupServer({ release: 'test', node: mac.node, autostart: { platform: 'darwin', launcher: mac.launcher }, uninstall });
  assert.equal((await call(page, '/api/uninstall', { body: { confirm: true } })).status, 403, 'no session code');
  page.session = (await call(page, '/api/state')).json().session;
  assert.equal((await call(page, '/api/uninstall', { body: { confirm: true }, origin: 'http://evil.example' })).status, 403, 'another Origin');
  assert.equal(await postText(page, '/api/uninstall'), 415, 'not JSON');
  assert.equal((await call(page, '/api/uninstall', { body: {} })).status, 400, 'not confirmed');
  assert.equal((await call(page, '/api/uninstall', { body: { confirm: 'yes' } })).status, 400, 'not confirmed');
  assert.deepEqual(runs, []);

  // A failed removal keeps the page open, to try again.
  const failed = await call(page, '/api/uninstall', { body: { confirm: true, app: '/elsewhere/Other.app' } });
  assert.equal(failed.json().code, 1);
  assert.deepEqual(runs, [{ platform: 'darwin', app: mac.app, settings: mac.settings, launcher: mac.launcher, node: mac.node }], 'the target comes from the server');
  assert.equal((await call(page, '/api/state')).status, 200, 'still open');

  code = 5;
  const left = await call(page, '/api/uninstall', { body: { confirm: true } });
  assert.equal(left.json().code, 5, 'the whole report goes in the answer');
  assert.deepEqual(await page.done, { saved: false, uninstalled: true, failed: true });
  await assert.rejects(fetch(`http://127.0.0.1:${page.port}/`), 'nothing listens any more');

  code = 0;
  const done = await startSetupServer({ release: 'test', node: mac.node, autostart: { platform: 'darwin', launcher: mac.launcher }, uninstall });
  done.session = (await call(done, '/api/state')).json().session;
  assert.equal((await call(done, '/api/uninstall', { body: { confirm: true } })).json().code, 0);
  assert.deepEqual(await done.done, { saved: false, uninstalled: true });
});

test('POST /api/uninstall on Windows starts Uninstall QuoteMem.exe and stops the page; one that does not start keeps it', async () => {
  const win = windowsFolder('api win');
  let started = false;
  const launched = [];
  const launch = async (argv) => { launched.push(argv); return started; };
  const autostart = { platform: 'win32', launcher: win.launcher, registry: noRegistry };
  const page = await startSetupServer({ env: notInTemp, release: 'test', autostart, launch, uninstall: async () => assert.fail('Windows hands off') });
  page.session = (await call(page, '/api/state')).json().session;
  assert.deepEqual((await call(page, '/api/uninstall', { body: { confirm: true } })).json(), { handedOff: false, folder: win.folder });
  assert.equal((await call(page, '/api/state')).status, 200, 'still open');
  started = true;
  assert.deepEqual((await call(page, '/api/uninstall', { body: { confirm: true } })).json(), { handedOff: true, folder: win.folder });
  assert.deepEqual(launched, [[win.uninstaller], [win.uninstaller]]);
  assert.deepEqual(await page.done, { saved: false, uninstalled: true });
});

test('the page files: the Uninstall section starts hidden; both languages have the same texts', () => {
  const html = fs.readFileSync(path.join(INTEGRATIONS, 'cli', 'setup-ui', 'index.html'), 'utf8');
  assert.match(html, /<section id="uninstallBox" hidden>/);
  for (const id of ['uninstall', 'uninstallConfirm', 'uninstallGo', 'uninstallCancel', 'uninstallResult']) assert.match(html, new RegExp(`id="${id}"`));
  assert.match(fs.readFileSync(path.join(INTEGRATIONS, 'cli', 'setup-ui', 'setup.css'), 'utf8'), /body \{[^}]*overflow-wrap: anywhere/, 'a long path never widens the page');
  const script = fs.readFileSync(path.join(INTEGRATIONS, 'cli', 'setup-ui', 'setup.js'), 'utf8');
  const browser = {
    location: { hash: '' }, history: { replaceState() {} }, navigator: { language: 'en' },
    document: { addEventListener() {} }, URLSearchParams,
  };
  const TEXT = vm.runInNewContext(`${script}\nTEXT`, browser);
  assert.deepEqual(Object.keys(TEXT.zh).sort(), Object.keys(TEXT.en).sort());
  for (const name of ['uninstallConfirm', 'uninstalled']) {
    for (const lang of ['en', 'zh']) assert.match(TEXT[lang][name], /\{settings\}.*\{data\}/, `${lang}.${name}`);
  }
});

/**
 * The page's script over its own index.html, without a browser: `$` finds an element by its id,
 * and `answer(route, reply)` ends the request the page waits for.
 */
function pageScript(language = 'en', { preset = null } = {}) {
  const read = (name) => fs.readFileSync(path.join(INTEGRATIONS, 'cli', 'setup-ui', name), 'utf8');
  const all = new Set();
  class Node {
    constructor(tag, attrs = {}) {
      Object.assign(this, { tag, id: attrs.id, dataset: attrs['data-t'] ? { t: attrs['data-t'] } : {}, disabled: 'disabled' in attrs, hidden: 'hidden' in attrs, value: '', checked: false, className: '', children: [], text: '' });
      all.add(this);
      const classes = () => new Set(this.className.split(' ').filter(Boolean));
      this.classList = { add: (c) => { this.className = [...classes().add(c)].join(' '); }, remove: (c) => { this.className = [...classes()].filter((x) => x !== c).join(' '); } };
    }
    get textContent() { return this.text + this.children.map((n) => n.textContent ?? n).join('\n'); }
    set textContent(value) { this.text = String(value); this.children = []; }
    setAttribute(name, value) { this[name] = value; }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { for (const n of this.children) all.delete(n); this.text = ''; this.children = nodes; }
    after(node) { this.next = node; }
    remove() { all.delete(this); }
    addEventListener() {}
  }
  for (const [, tag, attrs] of read('index.html').matchAll(/<(\w+)((?:\s[^<>]*)?)>/g)) new Node(tag, Object.fromEntries([...attrs.matchAll(/([\w-]+)(?:="([^"]*)")?/g)].map(([, name, value]) => [name, value ?? ''])));
  const find = {
    '[data-t]': (n) => n.dataset.t, '.wrong': (n) => n.className.split(' ').includes('wrong'), '.why': (n) => n.className.split(' ').includes('why'),
    'input, select, button': (n) => ['input', 'select', 'button'].includes(n.tag),
  };
  const $ = (id) => [...all].find((n) => n.id === id) ?? null;
  const waiting = {};
  const timers = [];
  const page = vm.runInNewContext(`${read('setup.js')}
    api = wait; state = { apps: [], saved: {}, autostart: {}, uninstall: null };
    ({ check, save, uninstall, translate, changePreset, language(name) { lang = name; translate(); } })`, {
    location: { hash: '' }, history: { replaceState() {} }, navigator: { language }, URLSearchParams,
    wait: (route) => new Promise((resolve, reject) => { waiting[route] = { resolve, reject }; }),
    setTimeout: (then) => { timers.push(then); },
    document: {
      documentElement: {}, addEventListener() {}, getElementById: $, createElement: (tag) => new Node(tag),
      querySelector: (selector) => (preset && selector.includes('preset') ? { value: preset } : null), querySelectorAll: (selector) => [...all].filter(find[selector]),
    },
  });
  page.translate();
  const answer = async (route, reply) => {
    waiting[route][reply instanceof Error ? 'reject' : 'resolve'](reply);
    await new Promise((resolve) => { setImmediate(resolve); });
  };
  const tick = () => { for (const then of timers.splice(0)) then(); };
  return { ...page, $, answer, tick, asked: () => Object.keys(waiting), red: () => [...all].filter(find['.wrong']).map((n) => n.id) };
}

/** The error of a request the page's server refused with `code` (setup.js api). */
const refused = (code) => Object.assign(new Error(code), { known: true });

test('the page: while a check or a save runs, nothing the server would refuse can be clicked, and Close can', async () => {
  const page = pageScript();
  const off = () => ['check', 'save', 'uninstall', 'uninstallGo', 'close'].filter((id) => page.$(id).disabled);
  const busy = ['check', 'save', 'uninstall', 'uninstallGo'];
  assert.deepEqual(off(), []);
  page.check();
  assert.deepEqual(off(), busy);
  await page.answer('/api/check', { ok: true });
  assert.deepEqual(off(), []);
  for (const reply of [{ ok: false, problems: [] }, refused('busy'), { ok: true, envFile: 'f', apps: [], service: { code: 1, message: 'no' } }]) {
    page.save();
    assert.deepEqual(off(), busy);
    await page.answer('/api/save', reply);
    assert.deepEqual(off(), []);
  }
  page.save();
  await page.answer('/api/save', { ok: true, envFile: 'f', apps: [], service: { code: 0, message: '' } });
  assert.deepEqual(off(), busy, 'the console opens now');
  for (const reply of [{ code: 1, message: 'no' }, refused('stopped')]) {
    await page.answer('/api/open', reply);
    assert.deepEqual(off(), [], 'the console did not open: the page stays usable');
    page.save();
    await page.answer('/api/save', { ok: true, envFile: 'f', apps: [], service: { code: 0, message: '' } });
  }
  await page.answer('/api/open', { code: 0, message: '' });
  assert.deepEqual(off(), [...busy, 'close']);
});

test('the page: a check with a local model says how far its download is, in the language of the page', async () => {
  for (const [lang, wait, texts] of [
    ['en', 'Preparing the local embedding model. Keep this window open.', [
      'Downloading m.gguf from ModelScope: 160.0 of 640.0 MB (25%), 2.0 MB/s, about 4 min left.',
      'The download of m.gguf from ModelScope stopped. 160.0 of 640.0 MB are kept. Trying again in 20 s.',
      'Downloaded m.gguf. Checking it.']],
    ['zh-CN', '正在准备本机向量模型，请保持窗口打开。', [
      '正在从 ModelScope 下载 m.gguf：160.0 / 640.0 MB（25%），2.0 MB/s，约剩 4 分钟。',
      '从 ModelScope 下载 m.gguf 时中断，已保留 160.0 / 640.0 MB，20 秒后重试。',
      'm.gguf 已下载，正在校验。']],
  ]) {
    const page = pageScript(lang, { preset: 'local' });
    const box = page.$('checkResult');
    page.check();
    assert.equal(box.textContent, wait);
    assert.equal(box['aria-busy'], 'true', 'a screen reader does not read every step');
    const news = { name: 'm.gguf', source: 'ModelScope', received: 160e6, size: 640e6, rate: 2e6, retryIn: null };
    for (const [i, download] of [news, { ...news, retryIn: 19.4 }, { ...news, received: 640e6 }].entries()) {
      await page.answer('/api/progress', { download });
      assert.equal(box.textContent, texts[i]);
      page.tick();
    }
    await page.answer('/api/check', { ok: true });
    const done = box.textContent;
    await page.answer('/api/progress', { download: news });
    assert.equal(box.textContent, done, 'late news does not replace the result');
    assert.equal(box['aria-busy'], 'false');
    page.tick();
  }
  const remote = pageScript();
  remote.check();
  assert.equal(remote.asked().includes('/api/progress'), false, 'nothing is downloaded for a remote model');
});

test('the page shows opening progress during save in either language', async () => {
  const page = pageScript('en');
  page.save();
  const opening = {
    en: 'Checking the catalog · 512 rows · 75 s',
    zh: '正在核对目录 · 512 行 · 75 秒',
  };
  await page.answer('/api/progress', { opening });
  const text = () => page.$('result').children[0].textContent;
  assert.equal(text(), opening.en);
  page.language('zh');
  assert.equal(text(), opening.zh);
  page.tick();
  await page.answer('/api/save', { ok: false, problems: [] });
  const after = text();
  await page.answer('/api/progress', { opening });
  assert.equal(text(), after);
});

test('the page: Close says "without saving" only while nothing was saved', async () => {
  for (const [lang, unsaved, saved] of [['en', 'Close without saving', 'Close'], ['zh-CN', '不保存，关闭', '关闭']]) {
    const page = pageScript(lang);
    const close = page.$('close');
    page.check();
    assert.equal(close.textContent, unsaved);
    await page.answer('/api/check', { ok: true });
    page.save();
    assert.equal(close.textContent, saved, 'the settings may be written already');
    await page.answer('/api/save', { ok: false, problems: [{ field: 'key', code: 'missing' }] });
    assert.equal(close.textContent, unsaved, 'a refused save wrote nothing');
    page.save();
    await page.answer('/api/save', { ok: true, envFile: 'f', apps: [], service: { code: 1, message: 'no' } });
    assert.equal(close.textContent, saved);
    page.translate();
    assert.equal(close.textContent, saved);
    page.save();
    await page.answer('/api/save', { ok: false, problems: [{ field: 'key', code: 'missing' }] });
    assert.equal(close.textContent, saved, 'the first save was written');
  }
});

test('the page: each line of a save that says something failed is red, and no other', async () => {
  const page = pageScript();
  const lines = (cls) => page.$('result').children.filter((n) => n.className === cls).map((n) => n.textContent);
  const red = () => lines('bad');
  const apps = [{ tool: 'cursor', name: 'Cursor', done: 'connected', lines: [] }, { tool: 'workbuddy', name: 'WorkBuddy', done: 'failed', lines: ['read-only'] }];
  page.save();
  await page.answer('/api/save', { ok: true, envFile: 'f', apps, autostart: { ok: false, message: 'no sign-in entry' }, service: { code: 1, message: 'port taken' } });
  assert.deepEqual(red(), ['WorkBuddy: not changed.', 'The start at sign-in could not be changed.', 'The memory service did not start.']);
  assert.deepEqual(lines('raw'), ['read-only', 'no sign-in entry', 'port taken'], 'no code: the original text, smaller');
  page.save();
  await page.answer('/api/save', { ok: true, envFile: 'f', apps: apps.slice(0, 1), autostart: { ok: true, message: 'starts' }, service: { code: 0, message: '' } });
  assert.deepEqual(red(), []);
  await page.answer('/api/open', { code: 1, message: 'no window' });
  assert.deepEqual(red(), ['The console did not open.']);
  const last = () => page.$('result').children.at(-1).textContent;
  assert.match(last(), /icon in the tray or menu bar, or run `quotemem open`/, 'what to do next');
  page.language('zh');
  assert.match(last(), /托盘或菜单栏里的 QuoteMem 图标，或在终端运行 `quotemem open`/);
});

test('specific provider remedies follow the language on check and start', async () => {
  for (const [told, code, en, zh] of [
    ['model_pattern', 'model_mismatch', /pattern.*build-/, /正则.*build-/],
    ['unknown_model', 'http_404', /model name/, /模型名称/],
    ['not_found', 'http_404', /address.*installed/, /地址.*安装/],
    ['program_slow', 'ReadTimeout', /loading.*Try again/, /加载.*再试/],
    ['lookup_failed', 'ConnectError', /host name/, /主机名/],
    ['connection_refused', 'ConnectError', /port/, /端口/],
    ['vector_too_long', 'dimension_mismatch', /shorter/, /更短/],
    ['proxy_failed', 'ProxyError', /proxy/, /代理/],
    ['certificate_invalid', 'ConnectError', /certificate/, /证书/],
    ['certificate_time', 'ConnectError', /clock/, /时间/],
    ['tls_failed', 'ConnectError', /HTTPS/, /HTTPS/],
    ['arrears', 'http_400', /overdue/, /欠费/],
  ]) {
    const page = pageScript('en', { preset: 'custom' });
    const result = checkOutcome({
      role: 'chat', code, told, hint: 'English detail',
      ...(told === 'model_pattern' ? { pattern: 'build-.*' } : {}),
    }, 1);
    page.check();
    await page.answer('/api/check', result);
    page.save();
    const reason = { code: 'slow', seconds: 60, problem: result };
    await page.answer('/api/save', {
      ok: true, envFile: 'file', apps: [], service: { code: 1, reason },
    });
    for (const [language, match] of [['en', en], ['zh', zh]]) {
      page.language(language);
      for (const id of ['checkResult', 'result']) {
        const text = page.$(id).textContent;
        assert.match(text, match, told + ' ' + text);
        assert.doesNotMatch(text, /English detail|Alibaba|阿里云/);
      }
    }
  }
});

test('a refused custom key gets no advice for a preset provider', async () => {
  for (const preset of ['custom', 'fast', 'local', 'default']) {
    const page = pageScript('en', { preset });
    page.check();
    await page.answer('/api/check', {
      ok: false, kind: 'key', model: 'embedding', what: 'HTTP 401',
    });
    const result = () => page.$('checkResult').textContent;
    assert.match(result(), /refused.*embedding model, HTTP 401/);
    assert.equal(result().includes('Model Studio'), preset !== 'custom');
    page.language('zh');
    assert.match(result(), /被拒绝.*向量模型, HTTP 401/);
    assert.equal(result().includes('百炼'), preset !== 'custom');
  }
});

test('setup warns about calibration costs before a key check', async () => {
  const page = pageScript('en', { preset: 'custom' });
  const notice = () => page.$('checkCost')?.textContent ?? '';
  const english = notice();
  assert.match(english, /provider may charge.*calibration.*extra calls/i);
  page.language('zh');
  assert.match(notice(), /收费.*校准.*额外调用/);
  const env = { ...WINDOWS_ENV, HOME, USERPROFILE: HOME, PATH: process.env.PATH };
  const help = await quotemem(['setup', '--help'], env);
  assert.equal(help.code, 0);
  assert.ok(help.out.includes(english));
});

test('the page: a message follows the language, and "fix the fields in red" goes with the last red field', async () => {
  const page = pageScript();
  const text = (id) => page.$(id).textContent;
  const problems = [{ field: 'key', code: 'missing' }];
  page.check();
  assert.equal(text('checkResult'), 'Checking the models...');
  page.language('zh');
  assert.equal(text('checkResult'), '正在检查模型……');
  await page.answer('/api/check', { ok: false, problems });
  page.save();
  await page.answer('/api/save', { ok: false, problems });
  assert.deepEqual([text('checkResult'), text('result'), page.$('key').next.textContent], ['请修改标红的项目。', '请修改标红的项目。', '必填']);
  page.language('en');
  assert.deepEqual([text('checkResult'), text('result'), page.$('key').next.textContent], ['Please fix the fields marked in red.', 'Please fix the fields marked in red.', 'needed']);
  assert.deepEqual(page.red(), ['key']);
  page.changePreset();
  assert.deepEqual([text('checkResult'), text('result'), page.red().length], ['', '', 0]);
  page.save();
  await page.answer('/api/save', { ok: false, problems });
  page.check();
  await page.answer('/api/check', { ok: false, kind: 'key', model: 'chat', what: 'HTTP 401', detail: 'why' });
  assert.equal(text('result'), '', 'no field is red any more');
  page.changePreset();
  page.language('zh');
  assert.match(text('checkResult'), /^Key 被拒绝。.*\(对话模型, HTTP 401\)$/, 'a known kind: no English detail');
  page.save();
  await page.answer('/api/save', { ok: true, envFile: 'f', apps: [{ tool: 'cursor', name: 'Cursor', done: 'connected', lines: [] }], service: { code: 1, message: 'no' } });
  page.language('en');
  assert.equal(text('result'), 'Settings saved to f.\nCursor: connected.\nThe memory service did not start.\nno\nRestart Cursor.');
  page.check();
  await page.answer('/api/check', refused('busy'));
  page.language('zh');
  assert.equal(text('checkResult'), '另一个步骤还在运行。请等它结束再试。');
});

test('the page words what the server reports by its code, in both languages; only an unknown code shows the original text', async () => {
  const page = pageScript('zh-CN');
  const lines = () => page.$('result').children.map((n) => [n.textContent, n.className]);
  const reply = { ok: true, envFile: 'f', apps: [{ tool: 'cursor', name: 'Cursor', done: 'failed', code: 'not-json', lines: ['/x is not plain JSON'] }], autostart: { ok: true, code: 'off', message: 'QuoteMem no longer starts when you sign in.' } };
  page.save();
  await page.answer('/api/save', { ...reply, service: { code: 1, message: 'English', reason: { code: 'slow', seconds: 60, log: '/l/service.log', url: 'http://127.0.0.1:1' } } });
  assert.deepEqual(lines(), [
    ['设置已保存到 f。', ''], ['Cursor：未修改。这个文件不是标准 JSON，可能有注释或多余的逗号。', 'bad'], ['登录时不再自动启动 QuoteMem。', ''],
    ['记忆服务没有启动。启动已持续 60 秒没有新进展。请查看 /l/service.log。', 'bad'],
  ]);
  page.language('en');
  assert.deepEqual(lines().at(-1), [
    'The memory service did not start. No startup progress for 60 seconds. See /l/service.log.',
    'bad',
  ]);
  page.save();
  await page.answer('/api/save', { ...reply, service: { code: 1, message: 'English', reason: { code: 'never-seen' } } });
  assert.deepEqual(lines().slice(-2), [['The memory service did not start.', 'bad'], ['English', 'raw']]);
  // What the service itself says of a wrong setting is shown as it is, after the page's words.
  const why = 'QUOTEMEM_TRAY is on or off. Correct it in ~/.quotemem/service.env.';
  page.save();
  await page.answer('/api/save', { ...reply, service: { code: 1, message: 'English', reason: { code: 'stopped', log: '/l/service.log', reason: why } } });
  assert.deepEqual(lines().slice(-2), [['The memory service did not start. It stopped soon after it started. The log says why: /l/service.log', 'bad'], [why, 'raw']]);
  page.check();
  await page.answer('/api/check', { ok: false, kind: 'other', model: null, what: 'exit 7', detail: 'its own words' });
  assert.equal(page.$('checkResult').textContent, 'The check failed. (exit 7)its own words');
  page.check();
  await page.answer('/api/check', { ok: false, kind: 'other', model: null, what: 'timeout', detail: 'x' });
  assert.equal(page.$('checkResult').textContent, 'The check took too long. Try again.');
  page.check();
  await page.answer('/api/check', new Error('a fault of the page'));
  assert.equal(page.$('checkResult').textContent, 'Something went wrong.a fault of the page', 'not the server\'s');
});

test('every code the setup page can get has its words in both languages', async () => {
  const read = (...name) => fs.readFileSync(path.join(INTEGRATIONS, ...name), 'utf8');
  const { SERVICE_CODES } = await import('../open.mjs');
  const { TEXT, PAGE_CODES, STEP_TEXT } = vm.runInNewContext(`${read('cli', 'setup-ui', 'setup.js')}\n({ TEXT, PAGE_CODES, STEP_TEXT })`, {
    location: { hash: '' }, history: { replaceState() {} }, navigator: { language: 'en' }, document: { addEventListener() {} }, URLSearchParams,
  });
  const found = (text, ...patterns) => [...new Set(patterns.flatMap((p) => [...text.matchAll(p)].map((m) => m[1])))].sort();
  const worded = (name) => { for (const lang of ['en', 'zh']) assert.ok(TEXT[lang][name], `setup.js has no ${lang} text for ${name}`); };

  // A code in the source that its list here or in open.mjs leaves out fails; then each is worded.
  const openText = read('cli', 'open.mjs');
  const startup = openText.slice(openText.indexOf('async function startup('),
    openText.indexOf('export const SERVICE_CODES'));
  const used = [
    ...found(startup, /(?:return|[?:])\s+\['([a-z-]+)',/g),
    ...found(openText, /fail\(\s*'([^']*)',/g, /reportOf\('([^']*)'/g,
      /'ELISTENER' \? '([a-z-]+)' :/g, /'ELISTENER' \? '[a-z-]+' : '([a-z-]+)'/g),
  ];
  const bare = [...openText.matchAll(/\bfail\((?!code,|\s*'[a-z-]+',|stateCode\(|\.\.\.problem\)|error\?\.code)/g)];
  assert.equal(bare.length, 0, 'every failure of start and open names its code');
  // The states of ensureService that started nothing, as its contract lists them.
  const states = found(/@returns \{\{state: ('remote'[^,]*), pid/.exec(read('core', 'autostart.mjs'))[1], /'([^']+)'/g).filter((s) => !['started', 'starting', 'backoff'].includes(s));
  assert.deepEqual([...new Set([...used, ...states])].sort(), [...SERVICE_CODES].sort());
  const autostart = found(read('cli', 'desktop.mjs'), /target: \w+, code: '([^']+)'/g);
  assert.deepEqual(autostart, ['kept', 'no-app', 'off', 'on', 'unsupported']);
  const app = found(read('cli', 'install.mjs'), /\bcode: '([^']+)', problem/g);
  assert.deepEqual(app, ['bad-servers', 'not-found', 'not-json', 'not-object']);
  for (const [group, codes] of [['service', SERVICE_CODES], ['autostart', autostart], ['app', app], ['page', [...Object.values(PAGE_CODES), 'fault']]]) {
    for (const code of codes) worded(`${group}-${code}`);
  }
  // The steps of an uninstall.
  for (const name of found(read('cli', 'desktop.mjs'), /\bstep\('([^']+)'/g, /\bstep: '([^']+)'/g)) {
    assert.ok(STEP_TEXT[name], `setup.js does not name the step ${name}`);
    worded(STEP_TEXT[name]);
  }
  // A known code shows no original text, so its facts are the ones a report carries.
  for (const [name, text] of Object.entries({ ...TEXT.en, ...TEXT.zh })) {
    if (name.startsWith('service-')) for (const [, fact] of text.matchAll(/\{(\w+)\}/g)) assert.ok(['url', 'log', 'seconds'].includes(fact), `${name}: ${fact}`);
  }
});

test('a file the page cannot change is told by a code: on the app\'s card, and for an app ticked meanwhile', async () => {
  const { detectApps, install } = await import('../install.mjs');
  const file = path.join(workbuddyDir, 'mcp.json');
  fs.mkdirSync(workbuddyDir, { recursive: true });
  const before = fs.existsSync(file) ? fs.readFileSync(file) : null;
  try {
    for (const [text, code] of [['{ // a comment\n}', 'not-json'], ['[]', 'not-object'], ['{"mcpServers": []}', 'bad-servers']]) {
      fs.writeFileSync(file, text);
      const app = detectApps().apps.find((item) => item.tool === 'workbuddy');
      assert.deepEqual([app.action, app.code], ['snippet', code]);
      assert.equal(pageState(process.env, { autostart: { launcher: null } }).apps.find((item) => item.tool === 'workbuddy').problemCode, code);
      for (const args of [{}, { remove: true }]) assert.deepEqual([install('workbuddy', { write: true, args }).ok, install('workbuddy', { write: true, args }).code], [false, code]);
      assert.equal(fs.readFileSync(file, 'utf8'), text);
    }
  } finally {
    if (before) fs.writeFileSync(file, before);
    else fs.rmSync(file, { force: true });
  }
});

test('the page\'s confirmation names the apps the server will move to the Trash', () => {
  const script = fs.readFileSync(path.join(INTEGRATIONS, 'cli', 'setup-ui', 'setup.js'), 'utf8');
  /** The confirmation renderUninstall writes for `box` (state.uninstall) in `lang`. */
  const confirmation = (box, lang) => {
    const nodes = {};
    const browser = {
      location: { hash: '' }, history: { replaceState() {} }, navigator: { language: 'en' }, URLSearchParams,
      document: { addEventListener() {}, getElementById: (id) => (nodes[id] ??= { hidden: false, textContent: '' }) },
    };
    vm.runInNewContext(`${script}\nlang = ${JSON.stringify(lang)}; state = { uninstall: ${JSON.stringify(box)} }; renderUninstall();`, browser);
    return nodes.uninstallConfirmText.textContent;
  };
  const folders = { settingsDir: '/home/a/.quotemem', dataDir: '/home/a/.local/share/quotemem' };
  const both = { kind: 'trash', apps: ['/Applications/QuoteMem.app', '/Applications/QuoteMem Settings.app'], ...folders };
  assert.match(confirmation(both, 'en'), /moves QuoteMem and QuoteMem Settings to the Trash\. Your memories and settings stay in \/home\/a\/\.quotemem and /);
  assert.doesNotMatch(confirmation(both, 'en'), /not beside/);
  assert.match(confirmation(both, 'zh'), /并把 QuoteMem 和 QuoteMem Settings 移到废纸篓。/);
  const alone = { ...both, apps: ['/Applications/QuoteMem.app'] };
  assert.match(confirmation(alone, 'en'), /moves QuoteMem to the Trash\..* QuoteMem Settings was not beside QuoteMem/);
  assert.match(confirmation(alone, 'zh'), /并把 QuoteMem 移到废纸篓。.*QuoteMem Settings 不在 QuoteMem 旁边/);
});

test('a failed rule removal on update keeps setup open for retry', async (t) => {
  const home = path.join(root, 'update');
  const dir = path.join(home, '.workbuddy');
  fs.mkdirSync(dir, { recursive: true });
  for (const name of ['HOME', 'USERPROFILE']) {
    const old = process.env[name];
    process.env[name] = home;
    t.after(() => { process.env[name] = old; });
  }
  const page = await startSetupServer({
    release: 'test', autostart: { launcher: null }, start: async () => 0,
  });
  t.after(page.close);
  page.session = (await call(page, '/api/state')).json().session;
  const save = async (rule) => (await call(page, '/api/save', {
    body: { form: { preset: 'fast', key: KEY }, apps: { workbuddy: { on: true, rule } } },
  })).json();
  assert.equal((await save(true)).apps[0].done, 'connected');
  const file = workbuddyRuleFile(path.join(dir, 'mcp.json'));
  for (const name of ['rmSync', 'unlinkSync']) {
    const original = fs[name];
    t.mock.method(fs, name, (at, ...args) => {
      if (at !== file) return original(at, ...args);
    });
  }
  const result = await save(false);
  assert.deepEqual([result.ok, result.saved], [false, true]);
  assert.equal(result.apps[0].done, 'failed');
  assert.ok(result.apps[0].lines.join(' ').includes(file));
  assert.equal(fs.readFileSync(file, 'utf8'), WORKBUDDY_RULE);
  const view = pageScript();
  view.save();
  await view.answer('/api/save', result);
  assert.ok(view.$('result').textContent.includes(file));
  assert.equal(view.$('save').disabled, false);
  page.close();
  assert.equal((await page.done).failed, true);
});

test('setup retries a remaining Cursor hook even after its MCP file is gone', async (t) => {
  const home = path.join(root, 'cursor retry');
  const dir = path.join(home, '.cursor');
  fs.mkdirSync(dir, { recursive: true });
  for (const name of ['HOME', 'USERPROFILE']) {
    const old = process.env[name];
    process.env[name] = home;
    t.after(() => { process.env[name] = old; });
  }
  const save = (on) => saveSetup({
    form: { preset: 'fast', key: KEY }, apps: { cursor: { on } },
  }, { release: 'test', autostart: { launcher: null }, start: async () => 0 });
  assert.equal((await save(true)).apps[0].done, 'connected');
  fs.renameSync(path.join(dir, 'mcp.json'), path.join(home, 'aside'));
  const result = await save(false);
  assert.equal(result.apps[0]?.done, 'removed');
  assert.deepEqual(fs.readdirSync(dir), []);
});
