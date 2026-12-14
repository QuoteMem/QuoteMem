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
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

import { WINDOWS_ENV, tempDir } from '../../core/test/helpers.mjs';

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
const { NO_WINDOW, checkOutcome, cmdSetupUi, formValues, pageState, saveSetup, startSetupServer } = await import('../setup-ui.mjs');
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
  assert.deepEqual(formValues({ preset: 'fast', key: KEY, review: 'full' }, {}, { storeReview: 'standard' }).problems, [{ field: 'review', code: 'fixed' }]);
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
});

test('checkOutcome: the provider\'s refusal, an overdue account and a rate limit are told apart', () => {
  assert.deepEqual(checkOutcome(null, 0, 'fast'), { ok: true });
  const key = checkOutcome({ ok: false, role: 'chat', code: 'http_401', provider_code: 'InvalidApiKey' }, 1, 'fast');
  assert.deepEqual([key.kind, key.model, key.what], ['key', 'chat', 'HTTP 401 InvalidApiKey']);
  assert.equal(checkOutcome({ role: 'embedding', code: 'http_400', provider_code: 'Arrearage' }, 1, 'fast').kind, 'arrears');
  assert.equal(checkOutcome({ role: 'chat', code: 'http_429' }, 1, 'fast').kind, 'rate');
  assert.equal(checkOutcome({ status: 'failed', code: 'bad_config', message: 'no' }, 2, null).kind, 'config');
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
    start: async (_env, { out }) => { starts.push(Date.now()); out.write('The QuoteMem memory service is running.\n'); return 0; },
    open: async (_env, { out }) => { opens.push(Date.now()); out.write('Opened.\n'); return 0; },
  });
  assert.match(page.url, /^http:\/\/127\.0\.0\.1:\d+\/#k=[0-9a-f]{64}$/);

  const html = await call(page, '/');
  assert.equal(html.status, 200);
  assert.match(html.headers['content-security-policy'], /script-src 'self'/);
  assert.match(html.text, /setup\.js/);
  assert.equal((await call(page, '/api/state', { code: 'f'.repeat(64) })).status, 403, 'a wrong code is refused');
  assert.equal((await call(page, '/api/state', { host: `localhost:${page.port}` })).status, 421, 'another Host is refused');
  assert.equal((await call(page, '/api/check', { body: {}, origin: 'http://evil.example' })).status, 403, 'another Origin is refused');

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
    assert.deepEqual([entry.type, entry.command, entry.args.at(-1), entry.env], ['stdio', process.execPath, 'mcp', { QUOTEMEM_AUTO: '0' }]);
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
  assert.deepEqual(await page.done, { saved: false, uninstalled: true });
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

test('local setup keeps chat independent and never reuses an embedding key or URL', () => {
  for (const preset of ['fast', 'default', 'custom']) {
    const result = formValues({
      preset, key: KEY, chatKey: KEY, chatUrl: 'https://example.org/v1', chatModel: 'chat',
      localModel: 'bge-small-zh-v1.5', embedKey: 'ignored', embedUrl: 'bad value',
    }, { QUOTEMEM_EMBED_API_KEY: 'old' });
    assert.equal(result.values.QUOTEMEM_CHAT_API_KEY, KEY);
    assert.equal(result.values.QUOTEMEM_EMBED_PROVIDER, 'local');
    assert.equal(result.values.QUOTEMEM_EMBED_MODEL, 'bge-small-zh-v1.5');
    assert.equal(result.values.QUOTEMEM_EMBED_API_KEY, undefined);
    assert.equal(result.values.QUOTEMEM_EMBED_BASE_URL, undefined);
  }
  assert.equal(formValues({ preset: 'fast', key: KEY, localModel: '../path' }, {}).problems[0].field, 'localModel');
});
