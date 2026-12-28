// The updater sees an installed CLI, a loopback registry and a private home.
import assert from 'node:assert/strict';
import { execFile, spawn } from 'node:child_process';
import { once } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';
import { promisify } from 'node:util';

import { SERVICE_RELEASE } from '../autostart.mjs';
import { readJson } from '../lock.mjs';
import { collectReleases, completeRelease, pinRelease, readUpdate } from '../release.mjs';
import { DAY } from '../schedule.mjs';
import { next, stubRegistry } from './registry-stub.mjs';
import { runUpdate, updatesOn } from '../update.mjs';
import {
  CORE, HANG_MS, TOKEN, WINDOWS_ENV, formerOwner, freePort, stubServer, tempDir, waitFor,
} from './helpers.mjs';

const skip = process.platform === 'win32' && 'The executable stub needs a POSIX shebang.';
const UVX = String.raw`#!/usr/bin/env node
const fs = require('node:fs');
const path = require('node:path');
const args = process.argv.slice(2);
const home = process.env.HOME;
const index = process.env.UV_INDEX_URL;
const { state } = JSON.parse(fs.readFileSync(path.join(home, '.quotemem/update.json'), 'utf8'));
fs.appendFileSync(path.join(home, 'calls'), JSON.stringify({ args, index, state }) + '\n');
if (process.env.QUOTEMEM_TOKEN) process.exit(2);
if (fs.existsSync(path.join(home, 'index-lag'))) process.exit(1);
if (args.includes('format') && fs.existsSync(path.join(home, 'locked'))) process.exit(2);
if (args.includes('--version')) console.log(args[1].split('==')[1]);
else if (args.includes('format')) console.log(JSON.stringify({
  form: 1, newest: 2, state: 'older', needs_bytes: 4096, free_bytes: 1e9,
}));
else process.exit(2);
`;

async function fixture(t, options) {
  const home = tempDir('qm-discovery-');
  const file = (name) => path.join(home, name);
  const dir = file('.quotemem');
  fs.mkdirSync(dir, { mode: 0o700 });
  fs.mkdirSync(file('data'));
  fs.writeFileSync(file(skip ? 'uvx.exe' : 'uvx'), UVX, { mode: 0o700 });
  fs.writeFileSync(path.join(dir, 'service.env'), [
    // Windows accepts every spelling of one folder. The updater must see the same store.
    'QUOTEMEM_CHAT_BASE_URL=http://127.0.0.1:2',
    'QUOTEMEM_DATA_DIR=' + (skip ? file('data').toUpperCase() : file('data')),
    'QUOTEMEM_TOKEN=' + TOKEN,
  ].join('\n'), { mode: 0o600 });
  const { url, requests, document } = await stubRegistry(t, home, options);
  const env = {
    ...WINDOWS_ENV, HOME: home, USERPROFILE: home,
    PATH: home + path.delimiter + path.dirname(process.execPath),
    QUOTEMEM_URL: 'http://127.0.0.1:' + await freePort(),
    npm_config_registry: url, UV_INDEX_URL: url + '/simple/',
  };
  const automatic = (changes = {}, clone = false) =>
    runUpdate({ env: { ...env, ...changes }, automatic: true, clone });
  function untouched() {
    assert.equal(fs.existsSync(file('calls')), false);
    assert.equal(fs.existsSync(path.join(dir, 'releases')), false);
  }
  return { env, dir, file, requests, automatic, untouched, document };
}

function installedCli(file) {
  const destination = file('installed/integrations');
  for (const name of ['core', 'cli', 'codex', 'codex/core']) {
    const folder = path.join(CORE, '..', path.basename(name));
    fs.mkdirSync(path.join(destination, name), { recursive: true });
    for (const each of fs.readdirSync(folder)) {
      if (/\.(mjs|json)$/.test(each)) fs.copyFileSync(path.join(folder, each), path.join(destination, name, each));
    }
  }
  fs.writeFileSync(file('installed/package.json'), JSON.stringify({
    name: 'quotemem', version: SERVICE_RELEASE,
  }));
  return path.join(destination, 'cli/quotemem.mjs');
}

test('update --check --json reports availability without fetching code', async (t) => {
  const { env, file, dir, requests, untouched } = await fixture(t);
  const args = [installedCli(file), 'update', '--check', '--json'];
  const { stdout, stderr } = await promisify(execFile)(process.execPath, args, {
    cwd: env.HOME, env, encoding: 'utf8', timeout: HANG_MS,
  });
  const result = JSON.parse(stdout);
  assert.equal(stderr, '');
  assert.equal(stdout.includes(env.npm_config_registry), false);
  assert.deepEqual(result, readUpdate(dir));
  assert.equal(result.state, 'available');
  assert.equal(result.latest, next);
  assert.equal(result.blocked, null);
  assert.deepEqual(requests, ['/quotemem']);
  untouched();
});

test('off leaves automatic checks and startup offline', async (t) => {
  const { env, file, requests, untouched } = await fixture(t);
  fs.writeFileSync(file('data/settings.json'), JSON.stringify({
    version: 1, settings: { auto_update: { choice: 'off' } },
  }));
  for (const mode of [{ automatic: true }, { start: true }]) {
    const state = await runUpdate({ env, clone: false, ...mode });
    assert.equal(state.blocked, 'off');
    assert.equal(state.checked_at, 0);
  }
  assert.deepEqual(requests, []);
  untouched();
});

test('manual commands explain why they cannot start the service', async (t) => {
  const { env, file, dir, untouched } = await fixture(t);
  const args = [installedCli(file), 'update'];
  const run = async (extra = {}) => (await promisify(execFile)(process.execPath, args, {
    cwd: env.HOME, env: { ...env, ...extra }, encoding: 'utf8', timeout: HANG_MS,
  })).stdout;
  assert.match(await run({ QUOTEMEM_AUTOSTART: 'off' }), /Enable automatic start/);
  assert.match(await run({ QUOTEMEM_HTTP_AUTH_MODE: 'invalid' }), /quotemem doctor/);
  fs.writeFileSync(path.join(dir, 'lifecycle.json'), JSON.stringify({
    paused: true, epoch: 'stopped', stop: { at: Date.now() },
  }));
  assert.match(await run(), /quotemem start/);
  untouched();
});

test('opting out during discovery prevents the package request', async (t) => {
  let resume;
  const hold = new Promise((resolve) => { resume = resolve; });
  const { automatic, file, requests, untouched } = await fixture(t, { hold, archive: true });
  const checking = automatic();
  try {
    await waitFor(() => requests.length > 0, HANG_MS, 'the registry request');
    fs.writeFileSync(file('data/settings.json'), JSON.stringify({
      version: 1, settings: { auto_update: { choice: 'off' } },
    }));
  } finally {
    resume();
  }
  assert.equal((await checking).blocked, 'off');
  assert.deepEqual(requests, ['/quotemem']);
  untouched();
});

test('automatic checks respect the owner, local settings and stop before discovery', async (t) => {
  const { automatic, dir, requests, untouched } = await fixture(t);
  const manual = await stubServer();
  t.after(manual.close);
  assert.equal((await automatic({}, true)).blocked, 'clone');
  assert.equal((await automatic({ QUOTEMEM_AUTO_UPDATE: 'off' })).blocked, 'off');
  assert.equal((await automatic({ QUOTEMEM_AUTOSTART: 'off' })).blocked, 'off');
  assert.equal((await automatic({ QUOTEMEM_URL: 'https://remote.invalid' })).blocked, 'remote');
  assert.equal((await automatic({ QUOTEMEM_URL: manual.url })).blocked, 'by-hand');
  fs.writeFileSync(path.join(dir, 'lifecycle.json'), JSON.stringify({ paused: true }));
  assert.equal((await automatic()).blocked, 'off');
  assert.deepEqual(requests, []);
  untouched();
});

const unavailable = { young: { age: DAY / 4 }, deprecated: { deprecated: 'withdrawn' } };
for (const [name, options] of Object.entries(unavailable)) {
  test('automatic checks skip a ' + name + ' release and wait another day', async (t) => {
    const { automatic, dir, requests, untouched } = await fixture(t, options);
    const result = await automatic();
    assert.equal(result.state, 'current');
    assert.equal(result.blocked, null);
    assert.equal(result.latest, options.deprecated ? null : next);
    const { after } = readJson(path.join(dir, 'update-wake.json'));
    assert.ok(after >= result.checked_at + DAY && after < result.checked_at + DAY + 3_600_000);
    assert.deepEqual(await automatic(), result);
    assert.deepEqual(requests, ['/quotemem']);
    untouched();
  });
}

test('a busy service keeps the verified release ready after both Python probes', { skip },
  async (t) => {
    const { automatic, dir, env, file, requests } = await fixture(t, { archive: true });
    const status = {
      service: 'quotemem', version: SERVICE_RELEASE, phase: 'serving', managed: true,
    };
    const service = await stubServer({
      '/agent/status': () => ({ body: status }),
      '/agent/update': () => ({ body: { idle: false } }),
    });
    t.after(service.close);
    const owner = spawn(process.execPath, ['-e', 'process.stdin.resume()', 'quotemem', 'serve'], {
      env, cwd: env.HOME, stdio: ['pipe', 'ignore', 'ignore'],
    });
    const closed = once(owner, 'close');
    t.after(async () => {
      owner.stdin.end();
      await closed;
    });
    await once(owner, 'spawn');
    fs.writeFileSync(path.join(dir, 'service.lock'), JSON.stringify({
      pid: owner.pid, nonce: 'busy', url: service.url, release: SERVICE_RELEASE,
      startedAt: Date.now(),
    }));
    const damaged = path.join(dir, 'releases', next);
    fs.mkdirSync(damaged, { recursive: true });
    fs.writeFileSync(path.join(damaged, 'package.json'), '{');
    const result = await automatic({ QUOTEMEM_URL: service.url });
    assert.equal(result.state, 'ready');
    assert.equal(result.blocked, null);
    assert.equal(result.active, null);
    assert.equal(result.latest, next);
    assert.deepEqual(readUpdate(dir), result);
    assert.deepEqual(requests, ['/quotemem', '/package.tgz']);
    assert.deepEqual(fs.readdirSync(path.join(dir, 'releases')), [next]);
    assert.equal(completeRelease(dir, next), true);
    const probes = fs.readFileSync(file('calls'), 'utf8').trim().split('\n');
    const pin = ['--from', 'quotemem==' + next, 'quotemem'];
    const checks = [['--version'], ['format', '--data-dir', file('data'), '--json']];
    assert.deepEqual(probes.map((line) => JSON.parse(line)), checks.map((args) => ({
      args: [...pin, ...args], index: env.UV_INDEX_URL, state: 'available',
    })));
    assert.deepEqual(service.of('/agent/update').map((r) => r.body), [{ nonce: 'busy' }]);
  });

test('a held registry never holds a hook or gets a second automatic look', async (t) => {
  let resume;
  const hold = new Promise((resolve) => { resume = resolve; });
  const { env, dir, file, requests } = await fixture(t, { hold, deprecated: 'withdrawn' });
  installedCli(file);
  const worker = file('installed/integrations/core/schedule.mjs');
  const { scheduleUpdate } = await import(pathToFileURL(worker));
  const settings = { localService: { dir, configured: true } };
  const watch = path.join(dir, 'update-watch.lock');
  try {
    assert.equal(scheduleUpdate(settings, env, { hook: true }), undefined);
    await waitFor(() => requests.length > 0, HANG_MS, 'the detached registry check');
    assert.ok(fs.existsSync(watch));
    for (let i = 0; i < 20; i++) scheduleUpdate(settings, env, { hook: true });
    assert.deepEqual(requests, ['/quotemem']);
  } finally {
    resume();
    await waitFor(() => !fs.existsSync(watch), HANG_MS, 'the detached updater to exit');
  }
  assert.deepEqual(requests, ['/quotemem']);
  assert.equal(readUpdate(dir).state, 'current');
});

test('the saved switch wins until a new start setting or a lock overrides it', async (t) => {
  const { env, file } = await fixture(t);
  const data = file('data');
  const setting = path.join(data, 'settings.json');
  const save = (start) => fs.writeFileSync(setting, JSON.stringify({
    version: 1, settings: { auto_update: { choice: 'off', start } },
  }));
  save('on');
  assert.equal(updatesOn(env, data), false);
  env.QUOTEMEM_AUTO_UPDATE = 'on';
  assert.equal(updatesOn(env, data), false);
  save(null);
  assert.equal(updatesOn(env, data), true);
  save('on');
  fs.appendFileSync(file('.quotemem/service.env'), '\nQUOTEMEM_LOCK_SETTINGS=on\n');
  assert.equal(updatesOn(env, data), true);
  fs.writeFileSync(setting, '{');
  assert.equal(updatesOn(env, data), false);
});

test('the update switch and the lock take the words of every other switch', async (t) => {
  const { env, file } = await fixture(t);
  const data = file('data');
  const setting = path.join(data, 'settings.json');
  for (const [words, on] of [[['on', '1', 'true', 'yes', ' TRUE '], true],
    [['off', '0', 'false', 'no', 'Off', 'maybe', 'constructor'], false]]) {
    for (const word of words) {
      fs.rmSync(setting, { force: true });
      env.QUOTEMEM_AUTO_UPDATE = word;
      assert.equal(updatesOn(env, data), on, word);
    }
  }
  env.QUOTEMEM_AUTO_UPDATE = 'false';
  fs.writeFileSync(setting, JSON.stringify({
    version: 1, settings: { auto_update: { choice: 'on', start: 'off' } },
  }));
  assert.equal(updatesOn(env, data), true);
  for (const word of ['on', '1', 'true', 'yes']) {
    env.QUOTEMEM_LOCK_SETTINGS = word;
    assert.equal(updatesOn(env, data), false, word);
  }
});

test('ten releases keep two downloads and only the current notice', () => {
  const dir = tempDir();
  const root = path.join(dir, 'releases');
  let active;
  for (let i = 0; i < 10; i++) {
    const version = '1.0.' + i;
    fs.mkdirSync(path.join(root, version), { recursive: true, mode: 0o700 });
    fs.writeFileSync(path.join(dir, `updated-${version}.seen`), '');
    collectReleases(dir, [version, active]);
    active = version;
  }
  assert.deepEqual(fs.readdirSync(root).sort(), ['1.0.8', '1.0.9']);
  assert.deepEqual(fs.readdirSync(dir).filter((name) => name.endsWith('.seen')),
    ['updated-1.0.9.seen']);
});

test('a live reader pins a third release until the process exits', () => {
  const dir = tempDir();
  const versions = ['0.7.0', '0.6.9', '0.6.8', '0.6.7', '.stage-abcdef'];
  const root = path.join(dir, 'releases');
  for (const name of versions) {
    fs.mkdirSync(path.join(root, name), { recursive: true, mode: 0o700 });
  }
  pinRelease(dir, versions[2]);
  collectReleases(dir, versions.slice(0, 2));
  assert.deepEqual(fs.readdirSync(root).sort(), versions.slice(0, 3).sort());
  const readers = path.join(dir, 'release-users', versions[2]);
  fs.unlinkSync(path.join(readers, String(process.pid)));
  // A killed reader leaves its record, and a later program can get its pid.
  const left = path.join(readers, String(process.ppid));
  fs.writeFileSync(left, JSON.stringify(formerOwner(process.ppid)), { mode: 0o600 });
  // The record's time can be a little ahead of the clock.
  const ahead = new Date(Date.now() + 5000);
  fs.utimesSync(left, ahead, ahead);
  collectReleases(dir, versions.slice(0, 2));
  assert.deepEqual(fs.readdirSync(root).sort(), versions.slice(0, 2).sort());
});

test('a host upgrade fills the shared release without a second restart', async (t) => {
  const { automatic, dir, requests, file } = await fixture(t, { archive: true });
  fs.writeFileSync(path.join(dir, 'update.json'), JSON.stringify({ active: next }));
  const report = await automatic();
  assert.equal(report.state, 'current');
  assert.deepEqual(requests, ['/quotemem', '/package.tgz']);
  assert.ok(completeRelease(dir, next));
  assert.equal(fs.existsSync(file('calls')), false);
});

test('a damaged active package waits for its reader and heals from one document', async (t) => {
  const { automatic, dir, requests, env, document } = await fixture(t, { archive: true });
  const version = next.replace(/\d+$/, '1');
  document['dist-tags'].latest = version;
  document.versions[version] = { name: 'quotemem', version, deprecated: 'withdrawn' };
  document.time[version] = document.time[next];
  fs.writeFileSync(path.join(dir, 'update.json'), JSON.stringify({ active: next }));
  await automatic();
  const file = path.join(dir, 'releases', next, 'integrations/core/update.mjs');
  fs.unlinkSync(file);
  assert.equal(completeRelease(dir, next), false);
  assert.ok(pinRelease(dir, next));
  const repair = () => runUpdate({ env, clone: false });
  assert.equal((await repair()).failed, null);
  assert.equal(fs.existsSync(file), false);
  assert.ok(fs.existsSync(path.join(dir, 'releases', next, 'package.json')));
  fs.unlinkSync(path.join(dir, 'release-users', next, String(process.pid)));
  const state = await repair();
  assert.equal(state.active, next);
  assert.equal(state.failed, null);
  assert.ok(completeRelease(dir, next));
  assert.deepEqual(requests, ['/quotemem', '/package.tgz', '/quotemem', '/quotemem',
    '/package.tgz']);
});

test('a failed permission repair blocks before discovery', { skip }, async (t) => {
  const { automatic, dir, requests, untouched } = await fixture(t);
  fs.chmodSync(dir, 0o775);
  t.mock.method(fs, 'fchmodSync', () => {
    throw Object.assign(new Error('denied'), { code: 'EPERM' });
  });
  const result = await automatic();
  assert.equal(result.blocked, 'permission');
  assert.equal(result.failed, null);
  assert.deepEqual(requests, []);
  untouched();
});

test('a linked releases folder never grants access to its destination', { skip }, async (t) => {
  const { automatic, dir, requests, file } = await fixture(t);
  const outside = file('outside');
  fs.mkdirSync(outside);
  fs.chmodSync(outside, 0o777);
  fs.symlinkSync(outside, path.join(dir, 'releases'));
  const result = await automatic();
  assert.equal(result.blocked, 'permission');
  assert.equal(result.failed, null);
  assert.deepEqual(requests, []);
  assert.deepEqual(fs.readdirSync(outside), []);
  assert.equal(fs.statSync(outside).mode & 0o777, 0o777);
});

test('local failures before launch never quarantine the candidate', { skip }, async (t) => {
  const { dir, env, file, document } = await fixture(t, { archive: true });
  const update = () => runUpdate({ env, clone: false });
  const check = () => {
    assert.equal(readUpdate(dir).failed, null);
    assert.equal(readJson(path.join(dir, 'update-failed.json')), null);
  };
  const dist = document.versions[next].dist;
  const digest = dist.integrity;
  dist.integrity = 'sha512-' + Buffer.alloc(64).toString('base64');
  await assert.rejects(update(), { code: 'integrity' });
  check();
  dist.integrity = digest;
  fs.writeFileSync(file('index-lag'), '');
  await assert.rejects(update(), { code: 'network' });
  check();
  fs.unlinkSync(file('index-lag'));
  fs.writeFileSync(file('locked'), '');
  await assert.rejects(update(), { code: 'format' });
  check();
  fs.unlinkSync(file('uvx'));
  assert.equal((await update()).blocked, 'no-uv');
  check();
});
