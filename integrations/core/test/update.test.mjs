// A host upgrade with a real listener, a private home and an executable uvx stand-in.
import assert from 'node:assert/strict';
import { execFile, spawn } from 'node:child_process';
import { once } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { promisify } from 'node:util';

import { cmdStop } from '../../cli/service.mjs';
import { SERVICE_RELEASE, ensureService, serviceState, stopService } from '../autostart.mjs';
import { resolveSettings } from '../config.mjs';
import { checkedGet } from '../http.mjs';
import { readJson } from '../lock.mjs';
import { completeRelease, readUpdate } from '../release.mjs';
import { DAY } from '../schedule.mjs';
import { next, stubRegistry } from './registry-stub.mjs';
import { runUpdate } from '../update.mjs';
import { HANG_MS, TOKEN, freePort, stopChild, stopOwn, tempDir, waitFor } from './helpers.mjs';

const OLD = '0.6.8';
const skip = process.platform === 'win32' && 'The executable stub needs a POSIX shebang.';
const STALL_MS = 5000;

// The old listener has no idle route. Trial startup advances only on proved requests.
// "finish" releases the upgrade, or makes it fail before it touches the original store.
const uvx = (previous, legacy) => String.raw`#!/usr/bin/env node
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { createHmac } = require('node:crypto');
const args = process.argv.slice(2);
const version = args[args.indexOf('--from') + 1].split('==')[1];
const file = (name) => path.join(process.env.HOME, name);
const mode = fs.readFileSync(file('mode'), 'utf8');
const record = (what) => fs.appendFileSync(file('events'), what + ' ' + version + '\n');
if (args.includes('--version')) {
  record('probe');
  console.log(version);
} else if (args.includes('format')) {
  if (!args.includes('--json') || args[args.indexOf('--data-dir') + 1] !== file('data')) {
    process.exit(2);
  }
  const marker = file('data/store');
  const undo = args.includes('--undo');
  record(undo ? 'undo' : 'format');
  let store = fs.existsSync(marker) ? fs.readFileSync(marker, 'utf8') : 'older';
  if (store === 'unreadable') process.exit(2);
  if (undo && store === 'pending') {
    fs.unlinkSync(marker);
    store = 'older';
  }
  const old = version === '${previous}';
  const same = fs.existsSync(file('same-form'));
  const current = same || old || store !== 'older';
  console.log(JSON.stringify({
    form: store === 'older' ? 1 : 2, newest: old || same ? 1 : 2,
    state: current ? 'current' : 'older', undo: store === 'pending' || store === 'held',
    needs_bytes: current ? 0 : 4096, free_bytes: mode === 'full' ? 0 : 1e9,
  }));
} else if (args.includes('serve')) {
  record('serve');
  const trial = version !== '${previous}';
  if (mode === 'lost-rollback' && (trial || fs.existsSync(file('fail-once')))) {
    fs.rmSync(file('fail-once'), { force: true });
    if (trial) fs.writeFileSync(file('fail-once'), '');
    process.exit(1);
  }
  if (trial && mode === 'crash') process.exit(1);
  if (trial && ['disk', 'held'].includes(mode)) {
    const code = mode === 'disk' ? 'storage_full' : 'store_file_busy';
    console.error(JSON.stringify({ status: 'failed', code, message: 'Storage unavailable' }));
    process.exit(1);
  }
  const port = Number(args[args.indexOf('--port') + 1]);
  const token = process.env.QUOTEMEM_TOKEN;
  let count = 0;
  const proved = new WeakSet();
  const server = http.createServer(async (req, res) => {
    const reply = (code, body) => {
      res.writeHead(code, { 'content-type': 'application/json' });
      res.end(JSON.stringify(body));
    };
    if (req.url === '/agent/listener' && !req.headers.authorization) {
      const challenge = req.headers['x-quotemem-challenge'];
      const input = ['quotemem-listener-proof', '127.0.0.1', port, challenge].join('\0');
      proved.add(req.socket);
      return reply(200, { proof: createHmac('sha256', token).update(input).digest('hex') });
    }
    if (!proved.delete(req.socket) || req.headers.authorization !== 'Bearer ' + token) {
      return reply(401, {});
    }
    if (!trial && req.url === '/agent/update') {
      let body = '';
      for await (const chunk of req) body += chunk;
      const idle = JSON.parse(body).nonce === process.env.QUOTEMEM_LAUNCH_NONCE
        && !fs.existsSync(file('busy'));
      reply(200, { idle });
      if (idle) server.close();
      return;
    }
    if (req.url !== '/agent/status') return reply(404, {});
    const status = { service: 'quotemem', phase: 'serving', version };
    if (trial || !${legacy}) status.managed = true;
    if (!trial) return reply(200, status);
    if (fs.existsSync(file('kill-trial'))) {
      fs.unlinkSync(file('kill-trial'));
      process.kill(process.pid, 'SIGKILL');
    }
    if (!fs.existsSync(file('finish'))) {
      if (mode !== 'hang') count += 1;
      if (count === 3 || mode === 'hang') fs.writeFileSync(file('observed'), '');
      return reply(200, {
        ...status, phase: 'upgrading', opening_step: 'copy', opening_count: count,
        opening_elapsed_ms: Date.now(),
      });
    }
    if (mode === 'live-busy') {
      console.error(JSON.stringify({
        status: 'failed', code: 'store_file_busy', message: 'Store held',
      }));
      return reply(200, { ...status, phase: 'failed' });
    }
    if (mode === 'refuse') {
      record('upgrade-failed');
      process.exit(1);
    }
    if (mode === 'receipt' && process.env.QUOTEMEM_UPDATE_TRIAL === '1') {
      const nonce = process.env.QUOTEMEM_LAUNCH_NONCE;
      fs.writeFileSync(file('.quotemem/update-served.json'), JSON.stringify({ nonce, version }));
    }
    return reply(200, status);
  }).listen(port, '127.0.0.1');
} else {
  process.exit(2);
}
`;

async function fixture(t, mode, { legacy = true } = {}) {
  const previous = legacy ? OLD : SERVICE_RELEASE;
  const home = tempDir('qm-update-');
  const file = (name) => path.join(home, name);
  const dir = file('.quotemem');
  const env = {
    HOME: home, USERPROFILE: home, PATH: home + path.delimiter + path.dirname(process.execPath),
    QUOTEMEM_URL: 'http://127.0.0.1:' + await freePort(), npm_config_offline: 'true',
  };
  fs.mkdirSync(dir, { mode: 0o700 });
  fs.mkdirSync(file('data'));
  fs.writeFileSync(file('data/original'), 'unchanged');
  fs.writeFileSync(file('mode'), mode);
  fs.writeFileSync(file('uvx'), uvx(previous, legacy), { mode: 0o700 });
  fs.writeFileSync(path.join(dir, 'service.env'), [
    'QUOTEMEM_CHAT_BASE_URL=http://127.0.0.1:2', 'QUOTEMEM_DATA_DIR=' + file('data'),
    'QUOTEMEM_TOKEN=' + TOKEN,
  ].join('\n'), { mode: 0o600 });
  t.after(async () => {
    try { await stopService(env); } finally { stopOwn(file('uvx')); }
  });
  const settings = resolveSettings({}, env);
  const start = ensureService(settings, {
    env, change: { version: previous, epoch: '' }, retryAfterCrash: true,
  });
  assert.equal(start.state, 'started');
  async function serving(version) {
    await waitFor(async () => {
      const { data } = await checkedGet(settings, '/agent/status');
      return data?.phase === 'serving' && data.version === version;
    }, HANG_MS, 'the managed listener for ' + version);
    assert.equal(serviceState(env).record.release, version);
    assert.equal(fs.readFileSync(file('data/original'), 'utf8'), 'unchanged');
  }
  await serving(previous);
  const events = () => fs.readFileSync(file('events'), 'utf8').trim().split('\n');
  const starts = () => events().filter((line) => line.startsWith('serve '));
  const update = () => runUpdate({
    env, start: true, clone: false, pollMs: 40, stallMs: mode === 'hang' ? STALL_MS : HANG_MS,
  });
  async function hold(action, run = update()) {
    let done = false;
    run.then(() => { done = true; }, () => { done = true; });
    try {
      await waitFor(() => done || fs.existsSync(file('observed')), HANG_MS, 'upgrade progress');
      assert.equal(done, false, 'trial must wait for the store');
      const state = readUpdate(dir);
      assert.equal(state.state, 'switching');
      assert.notEqual(state.active, SERVICE_RELEASE);
      await action();
    } finally {
      fs.writeFileSync(file('finish'), '');
      await run;
    }
    return readUpdate(dir);
  }
  return { dir, env, settings, serving, update, hold, events, starts, file };
}

// Move the test clock and uptime together while a service owns the lock.
async function dailyTrials(t, mode = 'crash', offset = 0) {
  const now = Date.now;
  const uptime = os.uptime;
  t.mock.method(Date, 'now', () => now() + offset);
  t.mock.method(os, 'uptime', () => uptime() + offset / 1000);
  const box = await fixture(t, mode, { legacy: false });
  const registry = await stubRegistry(t, box.env.HOME, { archive: true, age: 5 * DAY });
  box.env.npm_config_registry = registry.url;
  box.env.npm_config_offline = 'false';
  const run = (options) => runUpdate({
    env: box.env, clone: false, pollMs: 40, stallMs: HANG_MS, ...options,
  });
  const automatic = () => run({ automatic: true });
  const advance = (ms = DAY) => { offset += ms; };
  const history = () => readJson(box.file('.quotemem/update-failed.json'));
  const trials = () => box.starts().filter((line) => line === 'serve ' + next).length;
  return { ...box, ...registry, automatic, advance, history, trials, run };
}

test('explicit checks and updates work without turning automatic updates on', { skip },
  async (t) => {
    const box = await dailyTrials(t, 'progress');
    fs.writeFileSync(box.file('data/settings.json'), JSON.stringify({
      version: 1, settings: { auto_update: { choice: 'off' } },
    }));
    assert.equal((await box.automatic()).blocked, 'off');
    assert.deepEqual(box.requests, []);
    assert.equal((await box.run({ check: true })).state, 'available');
    assert.deepEqual(box.requests, ['/quotemem']);
    fs.writeFileSync(box.file('finish'), '');
    assert.equal((await box.run()).active, next);
    await box.serving(next);
    box.advance();
    assert.equal((await box.automatic()).blocked, 'off');
    assert.deepEqual(box.requests, ['/quotemem', '/quotemem', '/package.tgz']);
  });

test('a killed copy retries after a reboot and a day without another download', { skip },
  async (t) => {
    const box = await dailyTrials(t, 'progress', -2 * DAY);
    const first = await box.hold(() => fs.writeFileSync(box.file('kill-trial'), ''),
      box.automatic());
    await box.serving(SERVICE_RELEASE);
    assert.equal(first.state, 'failed');
    assert.equal(first.failed.code, 'exited');
    assert.equal(first.failed.version, next);
    assert.equal(box.history()[next].count, 1);
    assert.ok(completeRelease(box.dir, next));
    const wake = readJson(box.file('.quotemem/update-wake.json'));
    assert.ok(wake.after >= first.failed.at + DAY);
    await box.automatic();
    assert.equal(box.trials(), 1);
    assert.equal((await stopService(box.env)).stopped, true);
    box.advance(2 * DAY);
    // A fresh updater after reboot has only the files left by the first one.
    const url = new URL('../update.mjs', import.meta.url).href;
    const code = 'import { runUpdate } from ' + JSON.stringify(url)
      + '; await runUpdate({ automatic: true, clone: false, pollMs: 40 });';
    await promisify(execFile)(process.execPath, ['--input-type=module', '-e', code], {
      env: box.env, cwd: box.dir, timeout: HANG_MS,
    });
    const state = readUpdate(box.dir);
    assert.equal(state.active, next);
    assert.equal(state.failed, null);
    assert.equal(box.history()?.[next], undefined);
    assert.deepEqual(box.requests, ['/quotemem', '/package.tgz', '/quotemem']);
    assert.equal(box.trials(), 2);
    await box.serving(next);
  });

test('two failed trials stop automatic attempts but allow a manual update', { skip }, async (t) => {
  const box = await dailyTrials(t);
  assert.equal((await box.automatic()).state, 'failed');
  box.advance();
  fs.writeFileSync(box.file('busy'), '');
  assert.equal((await box.automatic()).state, 'ready');
  assert.equal(box.trials(), 1);
  fs.unlinkSync(box.file('busy'));
  assert.equal((await box.automatic()).state, 'failed');
  assert.equal(box.trials(), 2);
  assert.equal(box.history()[next].count, 2);
  assert.deepEqual(box.requests, ['/quotemem', '/package.tgz', '/quotemem']);
  await box.serving(SERVICE_RELEASE);
  const before = box.events();
  box.advance();
  assert.equal((await box.automatic()).state, 'failed');
  assert.equal((await box.run({ check: true })).state, 'failed');
  await box.update();
  assert.deepEqual(box.events(), before);
  fs.writeFileSync(box.file('mode'), 'progress');
  fs.writeFileSync(box.file('finish'), '');
  const success = await box.run();
  assert.equal(success.active, next);
  assert.equal(success.failed, null);
  assert.equal(box.history()?.[next], undefined);
  assert.equal(box.trials(), 3);
  await box.serving(next);
});

test('a clock setback neither retries early nor excludes the release forever', { skip },
  async (t) => {
    const box = await dailyTrials(t);
    const first = await box.automatic();
    box.advance(-2 * DAY);
    assert.equal((await box.automatic()).state, 'failed');
    box.advance(DAY / 2);
    assert.deepEqual((await box.automatic()).failed, first.failed);
    assert.equal(box.trials(), 1);
    box.advance(DAY / 2);
    assert.equal((await box.automatic()).state, 'failed');
    assert.equal(box.trials(), 2);
    await box.serving(SERVICE_RELEASE);
  });

test('a failed daily lookup expires a busy offer before the next idle period', { skip },
  async (t) => {
    const box = await dailyTrials(t);
    fs.writeFileSync(box.file('busy'), '');
    assert.equal((await box.automatic()).state, 'ready');
    box.advance();
    box.env.npm_config_offline = 'true';
    await assert.rejects(box.automatic(), { code: 'network' });
    fs.unlinkSync(box.file('busy'));
    box.document.versions[next].deprecated = 'withdrawn';
    box.env.npm_config_offline = 'false';
    await box.automatic();
    assert.equal(box.trials(), 0);
    box.advance();
    assert.equal((await box.automatic()).latest, null);
    await box.serving(SERVICE_RELEASE);
  });

test('a withdrawn release cannot use the retry kept for the next day', { skip }, async (t) => {
  const box = await dailyTrials(t);
  await box.automatic();
  box.document.versions[next].deprecated = 'withdrawn';
  box.advance();
  const result = await box.automatic();
  assert.equal(result.latest, null);
  assert.equal(box.trials(), 1);
  await box.serving(SERVICE_RELEASE);
});

test('a replayed rollback counts once and a manual failure counts again', { skip }, async (t) => {
  const box = await dailyTrials(t);
  const rename = fs.renameSync;
  const crash = t.mock.method(fs, 'renameSync', (source, target) => {
    if (target === box.file('.quotemem/update.json') && box.history()?.[next]) {
      throw new Error('interrupted report');
    }
    return rename(source, target);
  });
  await assert.rejects(box.automatic(), /interrupted report/);
  crash.mock.restore();
  assert.equal(readUpdate(box.dir).state, 'switching');
  assert.equal((await box.automatic()).state, 'failed');
  assert.equal(box.history()[next].count, 1);
  assert.equal(box.trials(), 1);
  assert.equal((await box.run()).state, 'failed');
  assert.equal(box.history()[next].count, 2);
  box.advance();
  await box.automatic();
  assert.equal(box.trials(), 2);
  await box.serving(SERVICE_RELEASE);
});

test('the host pin becomes active only after authenticated serving', { skip }, async (t) => {
  const box = await fixture(t, 'progress');
  const state = await box.hold(() => {});
  assert.equal(state.active, SERVICE_RELEASE);
  assert.equal(state.previous, OLD);
  assert.equal(state.updated.from, OLD);
  assert.equal(state.updated.to, SERVICE_RELEASE);
  assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
  const trial = box.events().filter((line) => line.endsWith(' ' + SERVICE_RELEASE));
  assert.deepEqual(trial.map((line) => line.split(' ')[0]), ['probe', 'format', 'serve']);
  await box.serving(SERVICE_RELEASE);
});

for (const mode of ['crash', 'hang', 'refuse']) {
  test('a failed trial restores the old service and stays failed: ' + mode, { skip }, async (t) => {
    const box = await fixture(t, mode);
    if (mode === 'refuse') await box.hold(() => {});
    else await box.update();
    if (mode === 'hang') assert.ok(fs.existsSync(box.file('observed')));
    if (mode === 'refuse') assert.ok(box.events().includes('upgrade-failed ' + SERVICE_RELEASE));
    const state = readUpdate(box.dir);
    assert.equal(state.state, 'failed');
    assert.equal(state.failed.version, SERVICE_RELEASE);
    assert.equal(state.active, OLD);
    await box.serving(OLD);
    await box.update();
    assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE, 'serve ' + OLD]);
    await box.serving(OLD);
  });
}

for (const mode of ['crash', 'hang', 'refuse']) {
  test('a failed trial on an unchanged current form restores the old pin: ' + mode,
    { skip }, async (t) => {
      const box = await fixture(t, mode);
      fs.writeFileSync(box.file('same-form'), '');
      if (mode === 'refuse') await box.hold(() => {});
      else await box.update();
      assert.equal(readUpdate(box.dir).state, 'failed');
      assert.equal(readUpdate(box.dir).active, OLD);
      await box.serving(OLD);
      assert.deepEqual(box.events().slice(-2), ['format ' + SERVICE_RELEASE, 'serve ' + OLD]);
    });
}

test('insufficient space keeps the same listener running', { skip }, async (t) => {
  const box = await fixture(t, 'full');
  const nonce = serviceState(box.env).record.nonce;
  await box.update();
  assert.equal(readUpdate(box.dir).blocked, 'disk');
  assert.equal(serviceState(box.env).record.nonce, nonce);
  assert.deepEqual(box.starts(), ['serve ' + OLD]);
  await box.serving(OLD);
});

test('running out of space during opening allows a later retry', { skip }, async (t) => {
  const box = await fixture(t, 'disk');
  const state = await box.update();
  await box.serving(OLD);
  assert.equal(state.blocked, 'disk');
  assert.equal(state.failed, null);
  assert.equal(readJson(box.file('.quotemem/update-failed.json')), null);
});

test('a store held by another program defers the trial', { skip }, async (t) => {
  const box = await fixture(t, 'held');
  const state = await box.update();
  await box.serving(OLD);
  assert.equal(state.state, 'ready');
  assert.equal(state.failed, null);
  assert.equal(readJson(box.file('.quotemem/update-failed.json')), null);
});

test('a live failure keeps its local cause through shutdown', { skip }, async (t) => {
  const box = await fixture(t, 'live-busy');
  const state = await box.hold(() => {});
  await box.serving(OLD);
  assert.equal(state.state, 'ready');
  assert.equal(state.failed, null);
});

test('a user stop during upgrade prevents a restart in either direction', { skip }, async (t) => {
  const box = await fixture(t, 'stop');
  await box.hold(async () => assert.equal(await cmdStop(box.env), 0));
  assert.equal(ensureService(box.settings, { env: box.env }).state, 'paused');
  assert.equal(serviceState(box.env).running, false);
  assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
});

// Kill only the updater. The trial remains behind its progress barrier.
async function interrupted(t, mode = 'progress') {
  const box = await fixture(t, mode);
  const module = new URL('../update.mjs', import.meta.url).href;
  const code = `import { runUpdate } from ${JSON.stringify(module)};
    await runUpdate({ start: true, clone: false, pollMs: 40, stallMs: ${HANG_MS} });`;
  const env = { ...box.env, PATH: box.env.PATH + ':/bin:/usr/bin' };
  const child = spawn(process.execPath, ['--input-type=module', '-e', code], {
    env, cwd: box.dir, stdio: 'ignore',
  });
  await once(child, 'spawn');
  const exit = once(child, 'exit');
  try {
    const done = () => child.exitCode !== null || child.signalCode !== null;
    await waitFor(() => done() || fs.existsSync(box.file('observed')), HANG_MS, 'trial progress');
    assert.equal(done(), false, 'the updater exited before the barrier');
  } finally {
    stopChild(child);
    await exit;
  }
  assert.equal(child.signalCode, 'SIGKILL');
  assert.equal(readJson(box.file('.quotemem/update.lock')).pid, child.pid);
  assert.equal(readUpdate(box.dir).state, 'switching');
  const trial = readJson(box.file('.quotemem/update-trial.json'));
  assert.equal(trial.from, OLD);
  assert.equal(trial.form, 1);
  assert.equal(trial.to, SERVICE_RELEASE);
  assert.ok(trial.nonce);
  assert.equal(trial.nonce, serviceState(box.env).record.nonce);
  return { ...box, trial };
}

test('an interrupted updater resumes observing the same trial', { skip }, async (t) => {
  const box = await interrupted(t);
  fs.writeFileSync(box.file('finish'), '');
  await box.update();
  assert.equal(serviceState(box.env).record.nonce, box.trial.nonce);
  assert.equal(readUpdate(box.dir).active, SERVICE_RELEASE);
  assert.equal(fs.existsSync(box.file('.quotemem/update-trial.json')), false);
  assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
  await box.serving(SERVICE_RELEASE);
});

test('an interrupted updater accepts the receipt after the trial exits', { skip }, async (t) => {
  const box = await interrupted(t, 'receipt');
  fs.writeFileSync(box.file('finish'), '');
  await box.serving(SERVICE_RELEASE);
  assert.equal((await stopService(box.env)).stopped, true);
  await box.update();
  const state = readUpdate(box.dir);
  assert.equal(state.active, SERVICE_RELEASE);
  assert.equal(state.previous, OLD);
  assert.equal(state.failed, null);
  assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
});

test('an interrupted trial ignores a stale receipt on the same boot', { skip }, async (t) => {
  const box = await interrupted(t);
  assert.equal((await stopService(box.env)).stopped, true);
  fs.writeFileSync(box.file('.quotemem/update-served.json'), JSON.stringify({
    nonce: 'other-launch', version: SERVICE_RELEASE,
  }));
  await box.update();
  const state = readUpdate(box.dir);
  assert.equal(state.state, 'failed');
  assert.equal(state.active, OLD);
  assert.equal(state.failed.version, SERVICE_RELEASE);
  await box.serving(OLD);
  assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE, 'serve ' + OLD]);
  assert.deepEqual(box.events().slice(-2), ['format ' + SERVICE_RELEASE, 'serve ' + OLD]);
});

for (const stop of [false, true]) {
  for (const store of ['pending', 'accepted', 'unreadable']) {
    const name = 'hard stop with ' + store + ' store' + (stop ? ' and user stop' : '');
    test(name, { skip }, async (t) => {
      const box = await interrupted(t);
      const marker = box.file('data/store');
      const journal = box.file('.quotemem/update-trial.json');
      fs.writeFileSync(marker, store);
      const before = box.events().length;
      if (stop) {
        assert.equal(await cmdStop(box.env), 0);
      } else {
        // The candidate dies between replacing the database and publishing its receipt.
        fs.writeFileSync(box.file('kill-trial'), '');
        await checkedGet(box.settings, '/agent/status');
        await waitFor(() => !serviceState(box.env).running, HANG_MS, 'the trial to exit');
        fs.writeFileSync(box.file('finish'), '');
      }
      assert.equal(readJson(box.file('.quotemem/update-served.json')), null);
      let state = await box.update();
      if (store === 'unreadable') {
        assert.equal(state.state, 'switching');
        assert.equal(state.failed, null);
        assert.equal(readJson(journal).nonce, box.trial.nonce);
        assert.equal(serviceState(box.env).running, false);
        assert.equal(box.starts().length, 2);
        fs.writeFileSync(marker, 'pending');
        state = await box.update();
      }
      assert.equal(readJson(journal), null);
      const events = box.events().slice(before);
      assert.ok(events.includes('format ' + SERVICE_RELEASE));
      if (store === 'accepted') {
        assert.equal(state.active, SERVICE_RELEASE);
        assert.equal(state.previous, OLD);
        assert.equal(state.failed, null);
        assert.ok(!events.includes('serve ' + OLD));
        assert.ok(!events.some((line) => line.startsWith('undo ')));
        assert.equal(fs.readFileSync(marker, 'utf8'), 'accepted');
        if (!stop) {
          await box.serving(SERVICE_RELEASE);
          assert.deepEqual(box.starts(), [
            'serve ' + OLD, 'serve ' + SERVICE_RELEASE, 'serve ' + SERVICE_RELEASE,
          ]);
        }
      } else {
        assert.equal(fs.existsSync(marker), false);
        assert.ok(events.includes('undo ' + SERVICE_RELEASE));
        if (!stop) {
          await box.serving(OLD);
          assert.equal(state.active, OLD);
          assert.ok(events.indexOf('undo ' + SERVICE_RELEASE) < events.indexOf('serve ' + OLD));
        }
      }
      if (stop) {
        assert.equal(state.failed, null);
        assert.equal(serviceState(box.env).running, false);
        assert.equal(ensureService(box.settings, { env: box.env }).state, 'paused');
        assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
      }
    });
  }
}

test('an undo that still reports current does not permit rollback', { skip }, async (t) => {
  const box = await interrupted(t);
  assert.equal((await stopService(box.env)).stopped, true);
  fs.writeFileSync(box.file('data/store'), 'held');
  const state = await box.update();
  assert.equal(state.state, 'switching');
  assert.equal(state.failed, null);
  assert.ok(box.events().includes('undo ' + SERVICE_RELEASE));
  assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
});

test('a clock change cannot replace or quarantine a live trial', { skip }, async (t) => {
  const box = await interrupted(t);
  const lock = box.file('.quotemem/service.lock');
  const original = readJson(lock);
  const boot = box.trial.boot - 86_400_000;
  fs.writeFileSync(lock, JSON.stringify({ ...original, boot }));
  fs.writeFileSync(box.file('.quotemem/update-trial.json'), JSON.stringify({ ...box.trial, boot }));
  try {
    const state = await box.update();
    assert.equal(state.state, 'switching');
    assert.equal(state.failed, null);
    assert.equal(readJson(lock).nonce, box.trial.nonce);
    assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
  } finally {
    fs.writeFileSync(lock, JSON.stringify(original));
  }
});

test('an interrupted trial without a receipt can retry after reboot', { skip }, async (t) => {
  const box = await interrupted(t);
  assert.equal((await stopService(box.env)).stopped, true);
  fs.writeFileSync(box.file('.quotemem/update-trial.json'), JSON.stringify({
    ...box.trial, boot: box.trial.boot - 86_400_000,
  }));
  fs.writeFileSync(box.file('finish'), '');
  await box.update();
  assert.equal(readUpdate(box.dir).active, SERVICE_RELEASE);
  assert.notEqual(serviceState(box.env).record.nonce, box.trial.nonce);
  assert.deepEqual(box.starts(), [
    'serve ' + OLD, 'serve ' + SERVICE_RELEASE, 'serve ' + SERVICE_RELEASE,
  ]);
  await box.serving(SERVICE_RELEASE);
});

for (const receipt of [false, true]) {
  const when = receipt ? 'after serving' : 'before serving';
  test('stop wins during interrupted recovery ' + when, { skip }, async (t) => {
    const box = await interrupted(t, 'receipt');
    if (receipt) {
      fs.writeFileSync(box.file('finish'), '');
      await box.serving(SERVICE_RELEASE);
      assert.deepEqual(readJson(box.file('.quotemem/update-served.json')), {
        nonce: box.trial.nonce, version: SERVICE_RELEASE,
      });
    }
    assert.equal(await cmdStop(box.env), 0);
    await box.update();
    const state = readUpdate(box.dir);
    if (receipt) {
      assert.equal(state.active, SERVICE_RELEASE);
      assert.equal(state.previous, OLD);
    } else {
      assert.notEqual(state.active, SERVICE_RELEASE);
      assert.equal(state.blocked, 'off');
      assert.equal(box.events().at(-1), 'format ' + SERVICE_RELEASE);
    }
    assert.equal(fs.existsSync(box.file('.quotemem/update-trial.json')), false);
    assert.equal(serviceState(box.env).running, false);
    assert.equal(ensureService(box.settings, { env: box.env }).state, 'paused');
    assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
  });
}

test('an exhausted volume frees the reserve before publishing activation', { skip }, async (t) => {
  const box = await fixture(t, 'progress');
  const reserve = box.file('.quotemem/update-space');
  const rename = fs.renameSync;
  const attempts = [];
  const state = await box.hold(() => {
    assert.equal(serviceState(box.env).record.release, SERVICE_RELEASE);
    assert.ok(fs.statSync(reserve).size > 0);
    t.mock.method(fs, 'renameSync', (from, to) => {
      if (to === box.file('.quotemem/update.json') && readUpdate(box.dir).state === 'switching') {
        attempts.push(fs.existsSync(reserve));
        if (fs.existsSync(reserve)) throw Object.assign(new Error('full'), { code: 'ENOSPC' });
      }
      return rename(from, to);
    });
  });
  assert.deepEqual(attempts, [true, false]);
  assert.equal(state.active, SERVICE_RELEASE);
  assert.equal(state.previous, OLD);
  assert.equal(state.failed, null);
  assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
  await box.serving(SERVICE_RELEASE);
});

test('a rollback that exits before serving keeps the original pin for recovery',
  { skip }, async (t) => {
    const box = await fixture(t, 'lost-rollback');
    const pending = await box.update();
    assert.equal(pending.state, 'switching');
    assert.equal(readJson(box.file('.quotemem/update-trial.json')).rollback, 'exited');
    const restored = await box.update();
    assert.equal(restored.state, 'failed');
    assert.equal(restored.active, OLD);
    await box.serving(OLD);
    assert.equal(box.starts().filter((line) => line === 'serve ' + SERVICE_RELEASE).length, 1);
  });

test('disabling updates after a power loss stops an unserved trial',
  { skip }, async (t) => {
    const box = await interrupted(t);
    assert.equal((await stopService(box.env)).stopped, true);
    fs.writeFileSync(box.file('.quotemem/update-trial.json'), JSON.stringify({
      ...box.trial, boot: box.trial.boot - 86_400_000,
    }));
    box.env.QUOTEMEM_AUTO_UPDATE = 'off';
    const state = await box.update();
    assert.equal(state.blocked, 'off');
    assert.equal(serviceState(box.env).running, false);
    assert.deepEqual(box.starts(), ['serve ' + OLD, 'serve ' + SERVICE_RELEASE]);
  });
