// Exercise the app seam with a private runtime, an authenticated listener and a staged package.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { CORE, HANG_MS, TOKEN, freePort, stopOwn, tempDir, waitFor } from './helpers.mjs';
import {
  SERVICE_RELEASE, ensureService, serviceState, stopService, writeRuntimeRecord,
} from '../autostart.mjs';
import { resolveSettings } from '../config.mjs';
import { checkedGet } from '../http.mjs';
import { readJson } from '../lock.mjs';
import { installedApp } from '../prepare.mjs';
import { readUpdate, sealRelease } from '../release.mjs';

const skip = process.platform === 'win32' && 'The executable stub needs a POSIX shebang.';
const from = SERVICE_RELEASE;
const to = from.replace(/(\d+)\.\d+$/, (_, minor) => (Number(minor) + 1) + '.0');

function python(file, version, crash = null) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, String.raw`#!/usr/bin/env node
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { createHmac } = require('node:crypto');
const home = process.env.HOME;
const token = process.env.QUOTEMEM_TOKEN;
const args = process.argv.slice(2);
if (args.splice(0, 5).join(' ') !== '-I -X utf8 -m quotemem') process.exit(2);
const version = '${version}';
const marker = path.join(home, '.quotemem', 'form');
let form = fs.existsSync(marker) ? fs.readFileSync(marker, 'utf8') : 'older';
const action = args.includes('--undo') ? 'undo' : args[0];
fs.appendFileSync(path.join(home, 'events'), action + ' ' + version + '\n');
if (args[0] === '--version' && !token) {
  console.log(version);
} else if (args[0] === 'format' && !token && args.includes('--json')
    && args[args.indexOf('--data-dir') + 1] === path.join(home, 'data')) {
  if (version !== '${to}' || form === 'unreadable') process.exit(2);
  if (action === 'undo') {
    if (form !== 'pending') process.exit(2);
    form = 'older';
    fs.writeFileSync(marker, form);
  }
  console.log(JSON.stringify({
    state: form === 'older' ? 'older' : 'current', form: form === 'older' ? 2 : 3, newest: 3,
    undo: form === 'pending', needs_bytes: 0, free_bytes: 1e9,
  }));
} else if (args[0] === 'serve' && token) {
  if (${JSON.stringify(crash)} && !fs.existsSync(marker)) {
    fs.writeFileSync(marker, ${JSON.stringify(crash)});
    process.exit(1);
  }
  const port = Number(args[args.indexOf('--port') + 1]);
  const server = http.createServer(async (req, res) => {
    const answer = (value) => res.end(JSON.stringify(value));
    if (req.url === '/agent/listener') {
      const challenge = req.headers['x-quotemem-challenge'];
      const text = ['quotemem-listener-proof', '127.0.0.1', port, challenge].join('\0');
      return answer({ proof: createHmac('sha256', token).update(text).digest('hex') });
    }
    if (req.headers.authorization !== 'Bearer ' + token) return res.writeHead(401).end();
    if (req.url === '/agent/status') {
      return answer({ service: 'quotemem', version, managed: true, phase: 'serving' });
    }
    if (req.url !== '/agent/update' || req.method !== 'POST') return res.writeHead(404).end();
    let body = '';
    for await (const chunk of req) body += chunk;
    const state = JSON.parse(fs.readFileSync(path.join(home, '.quotemem', 'update.json')));
    const idle = JSON.parse(body).nonce === process.env.QUOTEMEM_LAUNCH_NONCE
      && state.state === 'switching';
    answer({ idle });
    if (idle) server.close();
  }).listen(port, '127.0.0.1');
} else process.exit(2);
`, { mode: 0o700 });
}

async function desktop(t, { busy = false, crash = null, interruptRestore } = {}) {
  const home = tempDir('qm-app-');
  const dir = path.join(home, '.quotemem');
  const dataDir = path.join(home, 'data');
  const env = {
    HOME: home, USERPROFILE: home, PATH: path.dirname(process.execPath),
    QUOTEMEM_URL: 'http://127.0.0.1:' + await freePort(), npm_config_offline: 'true',
  };
  const root = path.join(home, 'QuoteMem App');
  const runtime = {
    root, python: path.join(root, 'python', 'bin', 'python3'),
    node: path.join(root, 'node', 'bin', 'node'),
    cli: path.join(root, 'app', 'integrations', 'cli', 'quotemem.mjs'),
  };
  const file = (name) => path.join(dir, name);
  const read = (name) => readJson(file(name));
  const packageDir = file(path.join('releases', to));
  fs.mkdirSync(packageDir, { recursive: true, mode: 0o700 });
  fs.writeFileSync(path.join(packageDir, 'package.json'),
    JSON.stringify({ name: 'quotemem', version: to }), { mode: 0o600 });
  sealRelease(packageDir, to);
  fs.writeFileSync(file('update.json'), JSON.stringify({
    active: from, latest: to, state: 'ready', checked_at: Date.now(),
  }));
  fs.mkdirSync(dataDir);
  fs.writeFileSync(file('service.env'), [
    'QUOTEMEM_CHAT_BASE_URL=http://127.0.0.1:2', 'QUOTEMEM_DATA_DIR=' + dataDir,
    'QUOTEMEM_TOKEN=' + TOKEN,
  ].join('\n'), { mode: 0o600 });
  python(runtime.python, from);
  writeRuntimeRecord(runtime, env, from);
  t.after(async () => {
    try { await stopService(env); } finally { stopOwn(runtime.python); }
  });

  const core = path.join(home, 'core');
  fs.cpSync(CORE, core, {
    recursive: true, filter: (name) => path.basename(name) !== 'test',
  });
  const load = (name) => import(pathToFileURL(path.join(core, name)).href);
  fs.writeFileSync(path.join(core, 'desktop-update.mjs'), `
    export let desktopUpdate;
    export function use(handler) { desktopUpdate = handler; }
  `);
  const calls = [];
  const { use } = await load('desktop-update.mjs');
  use(async (action, context) => {
    const guarded = ['exchange', 'restore'].includes(action);
    const state = readUpdate(dir);
    const running = serviceState(env).running;
    calls.push(action);
    assert.equal(context.env.HOME, home);
    assert.deepEqual([context.dir, context.dataDir, context.packageDir],
      [dir, dataDir, packageDir]);
    assert.deepEqual([context.from, context.to], [from, to]);
    assert.deepEqual(context.runtime, { ...runtime, release: from });
    assert.equal(read('update.lock')?.pid, process.pid);
    assert.equal(read('lifecycle.lock')?.pid === process.pid, guarded);
    if (!crash || action !== 'cleanup') assert.equal(running, !guarded);
    if (guarded) assert.equal(state.state, 'switching');
    if (action === 'prepare') {
      const staged = file('staged/python3');
      python(staged, to);
      return { python: staged };
    }
    if (action === 'cleanup') assert.equal(state.active, to);
    if (busy && calls.filter((item) => item === action).length === 1
        && ['exchange', 'cleanup'].includes(action)) {
      throw Object.assign(new Error('app in use'), { code: 'busy' });
    }
    if (action === 'cleanup') return;
    if (action === 'exchange') python(runtime.python, to, crash);
    else if (action === 'restore') {
      if (interruptRestore && calls.filter((item) => item === 'restore').length === 1) {
        if (interruptRestore === 'moved') fs.renameSync(runtime.python, runtime.python + '.aside');
        throw Object.assign(new Error('interrupted restore'), { code: 'busy' });
      }
      if (crash) assert.equal(fs.readFileSync(file('form'), 'utf8'), 'older');
      python(runtime.python, from);
    } else assert.fail(action);
    return runtime;
  });
  const { runUpdate } = await load('update.mjs');
  const update = () => runUpdate({ automatic: true, env, pollMs: 40, stallMs: HANG_MS });
  const settings = resolveSettings({}, env);
  const change = { version: from, epoch: '', runtime };
  assert.equal(ensureService(settings, { env, change }).state, 'started');
  async function serving(version) {
    await waitFor(async () => {
      const { data } = await checkedGet(settings, '/agent/status');
      return data?.version === version && data.phase === 'serving';
    }, HANG_MS, 'the desktop service for ' + version);
    assert.equal(read('runtime.json').release, version);
    assert.equal(serviceState(env).record.runtimeCommand, runtime.python);
    assert.equal(serviceState(env).record.release, version);
    assert.equal(readUpdate(dir).active, version);
  }
  await serving(from);
  const events = () => fs.readFileSync(path.join(home, 'events'), 'utf8').trim().split('\n');
  return { calls, update, serving, read, events, env, file, runtime, dir, dataDir };
}

test('a busy app defers exchange and retries cleanup after serving', { skip }, async (t) => {
  const app = await desktop(t, { busy: true });
  const deferred = await app.update();
  assert.equal(deferred.state, 'ready');
  assert.equal(deferred.failed, null);
  assert.deepEqual(app.calls, ['prepare', 'exchange', 'restore']);
  await app.serving(from);
  assert.deepEqual(app.events(), ['serve ' + from, '--version ' + to, 'format ' + to,
    'serve ' + from]);
  await app.update().catch((error) => assert.equal(error.code, 'busy'));
  await app.serving(to);
  assert.ok(app.read('update-trial.json'));
  const current = await app.update();
  assert.equal(current.state, 'current');
  assert.equal(current.previous, from);
  assert.deepEqual(app.calls.slice(3), ['prepare', 'exchange', 'cleanup', 'cleanup']);
  assert.equal(app.read('update-trial.json'), null);
  await app.serving(to);
});

for (const crash of ['older', 'pending']) {
  test('a failed desktop trial restores the previous app on ' + crash, { skip }, async (t) => {
    const app = await desktop(t, { crash });
    const failed = await app.update();
    assert.equal(failed.state, 'failed');
    assert.equal(failed.failed.version, to);
    assert.deepEqual(app.calls, ['prepare', 'exchange', 'restore']);
    await app.serving(from);
    const recovery = ['serve ' + to, '--version ' + to, 'format ' + to];
    if (crash === 'pending') recovery.push('undo ' + to, 'format ' + to);
    recovery.push('serve ' + from);
    assert.deepEqual(app.events().slice(-recovery.length), recovery);
  });
}

test('an accepted desktop store keeps the new app without a receipt', { skip }, async (t) => {
  const app = await desktop(t, { crash: 'accepted' });
  const state = await app.update();
  assert.equal(app.read('update-served.json'), null);
  assert.equal(app.read('update-trial.json'), null);
  assert.equal(state.state, 'current');
  assert.equal(state.active, to);
  assert.equal(state.failed, null);
  assert.equal(app.read('runtime.json').release, to);
  assert.deepEqual(app.calls, ['prepare', 'exchange', 'cleanup']);
  assert.deepEqual(app.events().filter((line) => line === 'serve ' + from), ['serve ' + from]);
});

for (const form of ['older', 'pending', 'accepted']) {
  test('stop while desktop format is unavailable and then ' + form, { skip }, async (t) => {
    const app = await desktop(t, { crash: 'unreadable' });
    assert.equal((await app.update()).state, 'switching');
    fs.writeFileSync(app.file('lifecycle.json'), JSON.stringify({
      epoch: 'a-stop', paused: true, duringUpdate: true,
    }));
    const waiting = await app.update();
    assert.equal(waiting.state, 'switching');
    assert.ok(app.read('update-trial.json'));
    assert.deepEqual(app.calls, ['prepare', 'exchange']);
    fs.writeFileSync(app.file('form'), form);
    const state = await app.update();
    const accepted = form === 'accepted';
    assert.deepEqual(app.calls, ['prepare', 'exchange', accepted ? 'cleanup' : 'restore']);
    assert.equal(state.active, accepted ? to : from);
    assert.equal(state.failed, null);
    assert.equal(app.read('runtime.json').release, state.active);
    assert.equal(app.read('update-trial.json'), null);
    assert.equal(app.read('lifecycle.json').paused, true);
    assert.equal(serviceState(app.env).running, false);
    assert.deepEqual(app.events().filter((line) => line.startsWith('serve ')),
      ['serve ' + from, 'serve ' + to]);
  });
}

test('a user stop wins during the ordinary delay after acceptance', { skip }, async (t) => {
  const app = await desktop(t, { crash: 'accepted' });
  const run = app.update();
  await waitFor(() => readUpdate(app.dir).active === to, HANG_MS, 'accepted desktop pin');
  fs.writeFileSync(app.file('lifecycle.json'), JSON.stringify({ epoch: 'stop', paused: true }));
  await run;
  assert.equal(serviceState(app.env).running, false);
  assert.deepEqual(app.events().filter((line) => line.startsWith('serve ')),
    ['serve ' + from, 'serve ' + to]);
});

for (const interruptRestore of ['busy', 'moved']) {
  test('resume a desktop restore after ' + interruptRestore, { skip }, async (t) => {
    const app = await desktop(t, { crash: 'older', interruptRestore });
    const pending = await app.update();
    assert.equal(pending.state, 'switching');
    assert.equal(app.read('update-trial.json').restoring, true);
    if (interruptRestore === 'busy') {
      fs.writeFileSync(app.file('form'), 'pending');
    }
    const state = await app.update();
    await app.serving(from);
    assert.equal(state.failed.version, to);
    assert.equal(app.events().includes('undo ' + to), interruptRestore === 'busy');
  });
}

test('a stop during an interrupted app rename repairs the app without starting it',
  { skip }, async (t) => {
    const { calls, read, update, env, file, runtime, dir, dataDir, events } = await desktop(t);
    assert.equal((await stopService(env)).stopped, true);
    fs.renameSync(runtime.python, runtime.python + '.old');
    const write = (name, data) => fs.writeFileSync(file(name), JSON.stringify(data));
    write('update.json', { ...readUpdate(dir), state: 'switching' });
    write('update-trial.json', {
      epoch: '', runtime: { ...runtime, release: from }, from, to, dataDir,
      url: env.QUOTEMEM_URL, exchanging: true,
    });
    write('lifecycle.json', { epoch: 'a-stop', paused: true, duringUpdate: true });
    const state = await update();
    assert.deepEqual(calls, ['restore']);
    assert.ok(fs.existsSync(runtime.python));
    assert.equal(state.blocked, 'off');
    assert.equal(state.active, from);
    assert.equal(read('lifecycle.json').paused, true);
    assert.equal(read('update-trial.json'), null);
    assert.deepEqual(events(), ['serve ' + from]);
  });

test('an outside worker keeps the app identity even before the first runtime record', () => {
  const home = tempDir('qm-worker-');
  const dir = path.join(home, '.quotemem');
  const env = { HOME: home, USERPROFILE: home };
  const root = path.join(home, 'First launch');
  const windows = process.platform === 'win32';
  const python = path.join(root, windows ? 'python/python.exe' : 'python/bin/python3');
  const node = path.join(root, windows ? 'node/node.exe' : 'node/bin/node');
  const cli = path.join(root, 'app/integrations/cli/quotemem.mjs');
  for (const file of [python, node, cli, path.join(root, 'bundle.json')]) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, '', { mode: 0o700 });
  }
  assert.deepEqual(installedApp(dir, env, root), { python, node, cli, root });
  fs.renameSync(root, root + '.old');
  assert.throws(() => installedApp(dir, env, root), { code: 'permission' });
});
