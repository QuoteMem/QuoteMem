#!/usr/bin/env node
// `quotemem open` (cli/open.mjs) against a stub QuoteMem service. No browser
// is started: the tests record what would be launched, and give the browser
// lookup a made-up PATH, program folders and app bundles. Every run uses a
// temp HOME.
//
//   node --test integrations/cli/test/open.test.mjs
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import {
  DOWN_URL, TOKEN, freePort, listen, stubServer, tempDir,
} from '../../core/test/helpers.mjs';

const INTEGRATIONS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const CLI = path.join(INTEGRATIONS, 'cli', 'quotemem.mjs');
const VERSION = JSON.parse(fs.readFileSync(path.join(INTEGRATIONS, '..', 'package.json'), 'utf8')).version;
const open = await import(pathToFileURL(path.join(INTEGRATIONS, 'cli', 'open.mjs')).href);

const CODE = 'ab'.repeat(32);
const URL_ = 'http://127.0.0.1:8765/console/#code=00';
const APP_ARGS = (url) => [`--app=${url}`, '--window-size=1240,820'];

const root = tempDir('qm-open-');
const servers = new Set();
after(async () => { await Promise.all([...servers].map((s) => s.close())); });

let seq = 0;
/** A temp HOME, set up (service.env) unless `setUp` is false. */
function freshHome({ setUp = true } = {}) {
  seq += 1;
  const home = path.join(root, `home-${seq}`);
  fs.mkdirSync(path.join(home, '.quotemem'), { recursive: true, mode: 0o700 });
  if (setUp) fs.writeFileSync(path.join(home, '.quotemem', 'service.env'), 'QUOTEMEM_CHAT_MODEL=stub-model\nQUOTEMEM_CHAT_API_KEY=fixture-key\n', { mode: 0o600 });
  return home;
}

function sink() {
  const lines = [];
  return { lines, write: (text) => { lines.push(String(text)); return true; }, text: () => lines.join('') };
}

/** A stub service with a console: /agent/ready answers `ready()`, the code route `code()`. */
async function service({ ready = () => true, code = () => ({ body: { code: CODE, url: 'ignored', expires_in_s: 60 } }) } = {}, port = 0) {
  const server = await stubServer({
    '/agent/ready': () => (ready() ? { body: { ready: true, phase: 'serving' } } : { status: 503, body: { ready: false, phase: 'opening' } }),
    '/agent/console/code': () => code(),
  }, port);
  servers.add(server);
  return server;
}

/** cmdOpen with a recorded launcher and a Linux desktop whose PATH holds `programs`. */
async function openWith(env, { programs = ['/opt/bin/chromium'], launchOk = true, ...options } = {}) {
  const out = sink();
  const err = sink();
  const launched = [];
  const known = new Set(programs);
  const code = await open.cmdOpen({ DISPLAY: ':0', PATH: '/opt/bin:/usr/bin', ...env }, {
    release: VERSION, out, err, platform: 'linux', pollMs: 20,
    launch: async (argv) => { launched.push(argv); return launchOk; },
    browser: { isFile: (file) => known.has(file) },
    ...options,
  });
  return { code, out: out.text(), err: err.text(), launched };
}

const envFor = (server, home, extra = {}) => ({ HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', ...extra });

// ------------------------------------------------------------ browser choice

test('app window: Edge, then Chrome, then Chromium, then Brave, from PATH on Linux', () => {
  const lookup = (files) => open.appWindowCommand(URL_, { platform: 'linux', env: { PATH: '/a:/b' }, isFile: (file) => files.includes(file) });
  assert.deepEqual(lookup(['/b/brave-browser', '/b/chromium', '/a/google-chrome-stable']), { name: 'Google Chrome', argv: ['/a/google-chrome-stable', ...APP_ARGS(URL_)] });
  assert.deepEqual(lookup(['/b/brave-browser', '/b/chromium', '/b/microsoft-edge']).name, 'Microsoft Edge');
  assert.deepEqual(lookup(['/b/brave-browser', '/a/chromium-browser']), { name: 'Chromium', argv: ['/a/chromium-browser', ...APP_ARGS(URL_)] });
  assert.deepEqual(lookup(['/b/brave']).name, 'Brave');
  assert.equal(lookup(['/b/firefox']), null);
  assert.equal(open.appWindowCommand(URL_, { platform: 'linux', env: {}, isFile: () => true }), null, 'no PATH: nothing');
});

test('app window on macOS: an app bundle in /Applications or ~/Applications, opened as a new instance', () => {
  const lookup = (dirs) => open.appWindowCommand(URL_, { platform: 'darwin', env: { HOME: '/home/q' }, isDir: (dir) => dirs.includes(dir), isFile: () => false });
  assert.deepEqual(lookup(['/Applications/Brave Browser.app', '/home/q/Applications/Google Chrome.app']), {
    name: 'Google Chrome', argv: ['open', '-na', '/home/q/Applications/Google Chrome.app', '--args', ...APP_ARGS(URL_)],
  });
  assert.deepEqual(lookup(['/Applications/Microsoft Edge.app']).argv.slice(0, 3), ['open', '-na', '/Applications/Microsoft Edge.app']);
  assert.equal(lookup(['/Applications/Safari.app']), null);
});

test('app window on Windows: the App Paths record, then the program folders; variable names without case', () => {
  const edge = 'C:\\PF86\\Microsoft\\Edge\\Application\\msedge.exe';
  const lookup = (files, records = {}, env = { 'ProgramFiles(x86)': 'C:\\PF86', ProgramFiles: 'C:\\PF', LOCALAPPDATA: 'C:\\Users\\q\\AppData\\Local' }) => open.appWindowCommand(URL_, {
    platform: 'win32', env, isFile: (file) => files.includes(file), appPaths: (name) => records[name] ?? [],
  });
  assert.deepEqual(lookup([edge]), { name: 'Microsoft Edge', argv: [edge, ...APP_ARGS(URL_)] });
  // Chrome installed where its App Paths record says, Edge absent.
  assert.deepEqual(lookup(['D:\\Apps\\Chrome\\chrome.exe'], { 'chrome.exe': ['D:\\Apps\\Chrome\\chrome.exe'] }).argv[0], 'D:\\Apps\\Chrome\\chrome.exe');
  // A record that names another program is not taken.
  assert.equal(lookup(['D:\\Apps\\other.exe'], { 'msedge.exe': ['D:\\Apps\\other.exe'] }), null);
  assert.deepEqual(lookup(['C:\\Users\\q\\AppData\\Local\\Chromium\\Application\\chrome.exe']).name, 'Chromium');
  assert.deepEqual(lookup(['C:\\PF\\BraveSoftware\\Brave-Browser\\Application\\brave.exe']).name, 'Brave');
  assert.equal(lookup([edge], {}, { PROGRAMFILES: 'C:\\PF', 'PROGRAMFILES(X86)': 'C:\\PF86' }).name, 'Microsoft Edge', 'PROGRAMFILES(X86) is ProgramFiles(x86)');
  assert.equal(lookup([]), null);
});

test('Windows browser discovery reports a registry failure and still checks install paths', () => {
  const warnings = [];
  const edge = 'C:\\PF86\\Microsoft\\Edge\\Application\\msedge.exe';
  const app = open.appWindowCommand(URL_, {
    platform: 'win32', env: { 'ProgramFiles(x86)': 'C:\\PF86' },
    appPaths() { throw new Error('registry access denied'); },
    isFile: (file) => file === edge,
    warn: (message) => warnings.push(message),
  });
  assert.equal(app.argv[0], edge);
  assert.match(warnings.join('\n'), /registry access denied/);
});

test('the default browser, and whether a window can be shown', () => {
  assert.deepEqual(open.openerCommand(URL_, { platform: 'darwin' }), ['open', URL_]);
  assert.deepEqual(open.openerCommand(URL_, { platform: 'win32' }), ['explorer.exe', URL_]);
  assert.deepEqual(open.openerCommand(URL_, { platform: 'linux', env: { PATH: '/usr/bin' }, isFile: (f) => f === '/usr/bin/xdg-open' }), ['/usr/bin/xdg-open', URL_]);
  assert.equal(open.openerCommand(URL_, { platform: 'linux', env: { PATH: '/usr/bin' }, isFile: () => false }), null);
  assert.equal(open.canShowWindow('linux', {}), false, 'an SSH session without a display');
  assert.equal(open.canShowWindow('linux', { WAYLAND_DISPLAY: 'wayland-0' }), true);
  assert.equal(open.canShowWindow('win32', {}), true);
  assert.equal(open.canShowWindow('darwin', {}), true);
});

// ------------------------------------------------------------ cmdOpen
test('a settings file without the provider key directs first launch to setup', async () => {
  const home = freshHome({ setUp: false });
  fs.writeFileSync(path.join(home, '.quotemem', 'service.env'), 'QUOTEMEM_CHAT_MODEL=stub-model\n');
  const code = await open.cmdStart({ HOME: home, USERPROFILE: home }, {
    release: VERSION, out: sink(), err: sink(), bundle: null,
    autostart: () => assert.fail('a keyless service cannot start'),
  });
  assert.equal(code, open.NOT_SET_UP);
});

test('start, also used by desktop opening and sign-in, clears a pause when the service is ready', async () => {
  const server = await service();
  const home = freshHome();
  const env = envFor(server, home);
  const { lifecycleDir, shutdownLifecycle, pauseEpoch } = await import('../../core/lifecycle.mjs');
  const dir = lifecycleDir(env);
  await shutdownLifecycle(dir, { release: VERSION, env }, (error) => assert.equal(error, null));
  assert.ok(pauseEpoch(dir, { release: VERSION, env }));
  const code = await open.cmdStart(env, { release: VERSION, out: sink(), err: sink(), bundle: null });
  assert.equal(code, 0);
  assert.equal(pauseEpoch(dir, { release: VERSION, env }), null);
});


// A command spends its quiet interval only between readiness checks.
function openingClock(t, pollMs = 20) {
  let now = 0;
  const timer = setTimeout;
  t.mock.method(performance, 'now', () => now);
  t.mock.method(globalThis, 'setTimeout', (wake, ms, ...args) => {
    if (ms !== pollMs) return timer(wake, ms, ...args);
    now += ms;
    assert.ok(now < 120_000, 'opening did not stop polling');
    return timer(wake, 0, ...args);
  });
}

function opening(step, count) {
  return {
    service: 'quotemem', phase: 'opening', opening_step: step, opening_count: count,
    opening_elapsed_ms: Date.now(),
    opening_text: { en: `Checking ${step} ${count}`, zh: `zh ${step} ${count}` },
  };
}

test('start and open follow step and row changes beyond one quiet interval', async (t) => {
  openingClock(t, 80);
  for (const command of ['start', 'open']) {
    let asks = 0;
    const server = await service({ ready: () => asks >= 12 });
    server.handlers['/agent/status'] = () => {
      asks += 1;
      const body = asks < 8
        ? { ...opening('upgrade_copy', asks), phase: 'upgrading' }
        : opening('catalog_repair', (asks - 8) * 128);
      return { body };
    };
    const env = envFor(server, freshHome(), { QUOTEMEM_LANG: 'zh-CN' });
    const out = sink();
    const news = [];
    const options = {
      progress: (lines) => news.push(lines.zh),
      autostart: () => assert.fail('a service already owns this start'),
      pollMs: 80,
    };
    const result = command === 'open'
      ? await openWith(env, { ...options, readyWaitMs: 600 })
      : { code: await open.cmdStart(env, {
        ...options, waitMs: 600, out, err: sink(), release: VERSION, bundle: null,
      }), out: out.text() };
    assert.equal(result.code, 0, command);
    assert.match(result.out, /zh catalog_repair/);
    assert.ok(news.some((line) => line.includes('upgrade_copy')));
    assert.equal(news.at(-1), 'zh catalog_repair 512');
  }
});

test('elapsed time alone does not keep an opening step alive', async (t) => {
  openingClock(t);
  const server = await service({ ready: () => false });
  server.handlers['/agent/status'] = () => ({ body: opening('catalog_repair', 12) });
  const run = await openWith(envFor(server, freshHome()), { readyWaitMs: 200 });
  assert.equal(run.code, 1);
  assert.match(run.err, /no startup progress/);
  assert.equal(run.launched.length, 0);
});

test('status reports the current opening count in the selected language', async () => {
  const server = await service({ ready: () => false });
  server.handlers['/health'] = () => ({ status: 503, body: { phase: 'opening' } });
  server.handlers['/agent/status'] = () => ({ body: opening('catalog_repair', 2048) });
  for (const [lang, word] of [['en', 'Checking'], ['zh', 'zh']]) {
    const run = await cli(['status'], envFor(server, freshHome(), { QUOTEMEM_LANG: lang }));
    assert.equal(run.code, 1, 'not ready');
    assert.ok(run.out.includes(`${word} catalog_repair 2048`));
  }
});

test('losing the opening service never starts a replacement', async (t) => {
  openingClock(t, 30);
  for (const command of ['start', 'open']) {
    const server = await service({ ready: () => false });
    server.handlers['/agent/status'] = () => ({ body: opening('catalog_repair', 128) });
    const env = envFor(server, freshHome());
    const reports = [];
    const options = {
      autostart: () => assert.fail('do not launch a second process'),
      report: ({ code }) => reports.push(code),
      progress: () => { servers.delete(server); void server.close(); },
      pollMs: 30,
    };
    if (command === 'open') await openWith(env, { ...options, readyWaitMs: 500 });
    else await open.cmdStart(env, {
      ...options, waitMs: 500, out: sink(), err: sink(), release: VERSION, bundle: null,
    });
    assert.deepEqual(reports, ['stopped']);
  }
});

test('start and open wait past their limit while the service downloads the local '
  + 'model', async (t) => {
  openingClock(t, 50);
  const home = freshHome();
  const file = path.join(home, '.quotemem-models', 'download.json');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const options = { release: VERSION, out: sink(), err: sink(), bundle: null, pollMs: 50 };
  for (const run of [
    (env) => open.cmdStart(env, { ...options, waitMs: 500 }),
    async (env) => (await openWith(env, { readyWaitMs: 500, pollMs: 50 })).code,
  ]) {
    let reports = 0;
    const server = await service({ ready: () => {
      const received = ++reports;
      fs.writeFileSync(file, JSON.stringify({ received }));
      fs.utimesSync(file, received, received);
      return received === 31;
    } });
    assert.equal(await run(envFor(server, home)), 0);
    assert.equal(reports, 31, 'progress lasts three quiet intervals');
  }
  const slow = await service({ ready: () => false });
  assert.equal(await open.cmdStart(envFor(slow, home), { ...options, waitMs: 500 }), 1);
  assert.equal(slow.of('/agent/ready').length, 11, 'one quiet interval without progress');
});

test('a report of start and open carries a code and the address, the log file, '
  + 'the seconds and the service\'s reason, nothing else', async (t) => {
  openingClock(t);
  const secret = 'test-provider-placeholder';
  const home = freshHome();
  fs.appendFileSync(path.join(home, '.quotemem', 'service.env'), `QUOTEMEM_EMBED_API_KEY=${secret}\n`);
  const seen = [];
  const report = (given) => {
    seen.push(given.code);
    assert.ok(open.SERVICE_CODES.includes(given.code), given.code);
    assert.deepEqual(Object.keys(given).filter((name) => !['code', 'url', 'log', 'seconds', 'reason'].includes(name)), []);
    const text = JSON.stringify(given);
    for (const word of [secret, TOKEN, CODE, 'user-name', 'a-query']) assert.ok(!text.includes(word), `${given.code} carries ${word}`);
  };
  const start = (env, options = {}) => open.cmdStart(env, { release: VERSION, out: sink(), err: sink(), bundle: null, pollMs: 20, report, ...options });
  const slow = await service({ ready: () => false });
  await start(envFor(slow, home), { waitMs: 600 });
  await start({ ...envFor(slow, home), QUOTEMEM_URL: 'http://user-name:pw@127.0.0.1:1' });
  await start({ ...envFor(slow, home), QUOTEMEM_URL: 'https://example.com' });
  await start({ ...envFor(slow, freshHome({ setUp: false })) });
  assert.deepEqual(seen.splice(0), ['slow', 'settings', 'remote', 'no-setup']);
  const closed = DOWN_URL;
  for (const state of ['failed', 'no-uvx', 'other-url', 'paused', 'backoff', undefined]) await start({ ...envFor(slow, home), QUOTEMEM_URL: closed }, { autostart: () => ({ state }) });
  assert.deepEqual(seen.splice(0), ['failed', 'no-uvx', 'other-url', 'paused', 'stopped', 'failed']);
  const log = path.join(home, '.quotemem', 'service.log');
  fs.writeFileSync(log, `${JSON.stringify({ status: 'failed', code: 'schema_invalid', message: 'QUOTEMEM_TRAY is on or off' })}\n`);
  const reasons = [];
  const why = (given) => { report(given); reasons.push([given.code, given.reason]); };
  await start({ ...envFor(slow, home), QUOTEMEM_URL: closed }, { report: why, autostart: () => ({ state: 'backoff' }) });
  fs.writeFileSync(path.join(home, '.quotemem', 'service.lock'), JSON.stringify({ pid: 2 ** 22 + 1, startedAt: Date.now(), nonce: 'gone' }));
  const gone = await openWith({ ...envFor(slow, home), QUOTEMEM_URL: closed }, { report: why, autostart: () => ({ state: 'started' }) });
  assert.match(gone.err, /stopped while it was starting; see .*service\.log\. It says why: QUOTEMEM_TRAY is on or off\.\n$/);
  assert.deepEqual(reasons, [['stopped', 'QUOTEMEM_TRAY is on or off.'], ['stopped', 'QUOTEMEM_TRAY is on or off.']]);
  assert.deepEqual(seen.splice(0), ['stopped', 'stopped']);
  for (const name of ['service.log', 'service.lock']) fs.rmSync(path.join(home, '.quotemem', name));
  await openWith(envFor(slow, home), { report, readyWaitMs: 600 });
  await openWith({ ...envFor(slow, home), QUOTEMEM_URL: closed }, { report, autostart: () => ({ state: 'no-uvx' }) });
  const server = await service();
  const run = await openWith(envFor(server, home), { report, programs: [] });
  assert.equal(run.code, 0, 'a link was printed');
  assert.deepEqual(seen.splice(0), ['slow', 'no-uvx', 'no-browser']);
  assert.equal((await openWith(envFor(server, home), { report })).code, 0);
  assert.deepEqual(seen, [], 'nothing to report when the console opened');
});

test('a running service: one code request (token, tool, show_tray), then the console in an app window', async () => {
  const server = await service();
  const run = await openWith(envFor(server, freshHome()));
  assert.equal(run.code, 0, run.err);
  const [request] = server.of('/agent/console/code');
  assert.deepEqual(request.body, { show_tray: true });
  assert.equal(request.headers.authorization, `Bearer ${TOKEN}`);
  assert.equal(request.headers['x-quotemem-client'], `quotemem-cli/${VERSION}`);
  assert.equal(server.of('/agent/console/code').length, 1);
  const url = `${server.url}/console/#code=${CODE}`;
  assert.deepEqual(run.launched, [['/opt/bin/chromium', ...APP_ARGS(url)]], 'the link is built on the checked address, not taken from the answer');
  assert.match(run.out, /Opened the QuoteMem console in Chromium\./);
  assert.ok(!run.out.includes(CODE) && !run.err.includes(CODE), 'the link is not printed when a window opened');
  assert.ok(!(run.out + run.err).includes(TOKEN));
  assert.doesNotMatch(run.out, /Starting the memory service/, 'no wait line for a service that serves');
});

test('a service that is starting: one progress line, then the console once it serves', async () => {
  let asked = 0;
  const server = await service({ ready: () => { asked += 1; return asked > 3; } });
  const run = await openWith(envFor(server, freshHome()));
  assert.equal(run.code, 0, run.err);
  assert.equal(run.out.match(/Starting the memory service/g)?.length, 1, run.out);
  assert.ok(asked >= 4);
  assert.equal(run.launched.length, 1);
});

test('start and open say which model a service that does not serve waits for, and '
  + 'start says it at once', async (t) => {
  openingClock(t);
  const probe = { attempts: 1, ok: false, role: 'chat', code: 'http_401', hint: 'The chat provider refused the key; check QUOTEMEM_CHAT_API_KEY', at_ms: 1 };
  const server = await service({ ready: () => false });
  server.handlers['/agent/status'] = () => ({ body: { phase: 'probing', probe } });
  const home = freshHome();
  const waits = 'It waits for the chat model. The chat provider refused the key; check QUOTEMEM_CHAT_API_KEY (http_401). It asks again by itself; '
    + 'after you change its settings, run `quotemem stop`, then `quotemem start`.';
  const [out, err, told] = [sink(), sink(), []];
  assert.equal(await open.cmdStart(envFor(server, home), { release: VERSION, out, err, bundle: null, waitMs: 900, pollMs: 20, report: (given) => told.push(given) }), 1);
  assert.equal(out.text(), `The memory service does not serve yet. ${waits}\n`, 'told once');
  assert.match(err.text(), /no startup progress for 1 s \(see .*service\.log\)/);
  assert.match(err.text(), /It says why: It waits for the chat model\./);
  assert.deepEqual([told[0].code, told[0].reason], ['slow', waits]);
  assert.deepEqual(told[0].problem, { kind: 'key', model: 'chat', what: 'HTTP 401' });
  const run = await openWith(envFor(server, home), { readyWaitMs: 150 });
  assert.ok(run.err.includes(waits), run.err);
  // Once the providers answered, the store is being opened: nothing is waited for.
  server.handlers['/agent/status'] = () => ({ body: { phase: 'opening', probe: { ...probe, ok: true } } });
  assert.doesNotMatch((await openWith(envFor(server, home), { readyWaitMs: 150 })).err, /It says why/);
});

test('a service that does not serve within the wait: no code is asked, nothing is '
  + 'opened', async (t) => {
  openingClock(t);
  const server = await service({ ready: () => false });
  const run = await openWith(envFor(server, freshHome()), { readyWaitMs: 150 });
  assert.equal(run.code, 1);
  assert.match(run.err, /no startup progress for \d+ s/);
  assert.match(run.err, /service\.log.*`quotemem doctor` looks for the reason\n$/);
  assert.equal(server.of('/agent/console/code').length, 0);
  assert.deepEqual(run.launched, []);
});

test('nothing listening and automatic start allowed: the service is started once, then waited for', async () => {
  const port = await freePort();
  const home = freshHome();
  let started = 0;
  let server = null;
  const run = await openWith({ HOME: home, USERPROFILE: home, QUOTEMEM_URL: `http://127.0.0.1:${port}`, QUOTEMEM_TOKEN: TOKEN }, {
    autostart: (settings) => {
      started += 1;
      assert.equal(settings.localService.autostart, true);
      // The service comes up a little later, as a real start does.
      setTimeout(() => { service({}, port).then((s) => { server = s; }); }, 60);
      return { state: 'started', pid: 1 };
    },
  });
  assert.equal(run.code, 0, run.err);
  assert.equal(started, 1);
  assert.equal(run.out.match(/Starting the memory service/g)?.length, 1);
  assert.equal(server.of('/agent/console/code').length, 1);
  assert.equal(run.launched.length, 1);
});

test('nothing listening, automatic start not allowed or not possible: a plain reason, nothing started', async () => {
  const port = await freePort();
  const url = `http://127.0.0.1:${port}`;
  const never = () => { throw new Error('must not start'); };
  const off = freshHome();
  const a = await openWith({ HOME: off, USERPROFILE: off, QUOTEMEM_URL: url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_AUTOSTART: '0' }, { autostart: never });
  assert.equal(a.code, 1);
  assert.match(a.err, /automatic start is off \(QUOTEMEM_AUTOSTART=0\)/);
  const bare = freshHome({ setUp: false });
  const b = await openWith({ HOME: bare, USERPROFILE: bare, QUOTEMEM_URL: url, QUOTEMEM_TOKEN: TOKEN }, { autostart: never });
  assert.equal(b.code, 1);
  assert.match(b.err, /quotemem setup/);
  const noUvx = freshHome();
  const c = await openWith({ HOME: noUvx, USERPROFILE: noUvx, QUOTEMEM_URL: url, QUOTEMEM_TOKEN: TOKEN }, { autostart: () => ({ state: 'no-uvx' }) });
  assert.equal(c.code, 1);
  assert.match(c.err, /uvx is not on PATH/);
  for (const run of [a, b, c]) assert.deepEqual(run.launched, []);
});

test('a service on another computer: the console is not opened from here', async () => {
  const home = freshHome();
  const run = await openWith({ HOME: home, USERPROFILE: home, QUOTEMEM_URL: 'http://memory.example.net:8765', QUOTEMEM_TOKEN: TOKEN }, { autostart: () => { throw new Error('no'); } });
  assert.equal(run.code, 1);
  assert.match(run.err, /only on the computer that runs the memory service/);
  assert.deepEqual(run.launched, []);
});

test('a service without a console, a refused token or a bad answer: the reason, nothing opened', async () => {
  for (const [answer, pattern] of [
    [{ status: 404, body: { code: 'not_found' } }, /has no console/],
    [{ status: 401, body: { code: 'authentication_failed' } }, /refused the token/],
    [{ body: { code: 'not-hex' } }, /answered 200/],
    [{ status: 500, body: { code: 'internal_error' } }, /answered 500 internal_error/],
  ]) {
    const server = await service({ code: () => answer });
    const run = await openWith(envFor(server, freshHome()));
    assert.equal(run.code, 1, JSON.stringify(answer));
    assert.match(run.err, pattern);
    assert.deepEqual(run.launched, []);
  }
});

test('no app window: the default browser; nothing at all: the link is printed, once', async () => {
  const server = await service();
  const opener = await openWith(envFor(server, freshHome()), { programs: ['/usr/bin/xdg-open'] });
  assert.equal(opener.code, 0, opener.err);
  assert.equal(opener.launched.length, 1);
  assert.equal(opener.launched[0][0], '/usr/bin/xdg-open');
  assert.match(opener.out, /in your browser/);
  assert.ok(!opener.out.includes(CODE));

  const failing = await openWith(envFor(server, freshHome()), { programs: ['/opt/bin/chromium', '/usr/bin/xdg-open'], launchOk: false });
  assert.equal(failing.code, 0);
  assert.equal(failing.launched.length, 2, 'the app window, then the default browser');
  assert.equal(failing.out.split(`${server.url}/console/#code=${CODE}`).length - 1, 1, 'the link, printed once');

  const headless = await openWith({ ...envFor(server, freshHome()), DISPLAY: '' });
  assert.deepEqual(headless.launched, [], 'no display: nothing launched');
  assert.match(headless.out, /works once/);
});

test('macOS and Windows: the default browser is given the link itself, as on Linux', async () => {
  // On Linux another user may read the code in the browser's arguments; the
  // service trades it only over a connection of its own user.
  const server = await service();
  for (const platform of ['darwin', 'win32']) {
    const run = await openWith(envFor(server, freshHome()), { platform, browser: { isFile: () => false, isDir: () => false, appPaths: () => [] } });
    assert.equal(run.code, 0, run.err);
    assert.equal(run.launched.length, 1);
    assert.equal(run.launched[0].at(-1), `${server.url}/console/#code=${CODE}`);
  }
});

test('another program on the port: says so at once, starts nothing and opens nothing', async () => {
  // A development server that answers every request with a page.
  const requests = [];
  const squatter = http.createServer((req, res) => {
    requests.push(req.url);
    res.writeHead(200, { 'content-type': 'text/html' });
    res.end('<!doctype html><title>dev server</title>');
  });
  await listen(squatter);
  try {
    const home = freshHome();
    const run = await openWith({ HOME: home, USERPROFILE: home, QUOTEMEM_URL: `http://127.0.0.1:${squatter.address().port}`, QUOTEMEM_TOKEN: TOKEN }, {
      readyWaitMs: 20_000, autostart: () => { throw new Error('must not start'); },
    });
    assert.equal(run.code, 1);
  assert.deepEqual(requests, ['/agent/ready', '/agent/listener']);
    assert.doesNotMatch(run.out, /Starting the memory service/);
    assert.match(run.err, /is not shown to be this user's QuoteMem service|does not answer the check/);
    assert.deepEqual(run.launched, []);
  } finally {
    await new Promise((resolve) => squatter.close(resolve));
  }
});

// ------------------------------------------------------------ the command

function cli(args, env) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [CLI, ...args], { env, stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', reject);
    child.on('exit', (code) => resolve({ code, out, err }));
  });
}

test('quotemem open is listed, has its help, and takes no arguments', async () => {
  const home = freshHome();
  const env = { PATH: process.env.PATH, HOME: home, USERPROFILE: home };
  const help = await cli(['--help'], env);
  assert.match(help.out, /quotemem open {2,}see and manage your memories/);
  const own = await cli(['open', '--help'], env);
  assert.equal(own.code, 0);
  assert.match(own.out, /^usage: quotemem open/);
  const extra = await cli(['open', 'now'], env);
  assert.equal(extra.code, 2);
  assert.match(extra.err, /`quotemem open --help` shows how it is used/);
});
