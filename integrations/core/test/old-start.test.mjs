// An installed plugin can stay loaded while another host changes the active service.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { CORE, HANG_MS, tempDir } from './helpers.mjs';

const refusal = { status: 'failed', code: 'schema_mismatch', message: 'Store is newer.' };

function stamp(file) {
  const { dev, ino, ctimeNs, size } = fs.statSync(file, { bigint: true });
  return [dev, ino, ctimeNs, size].join(':');
}

function install(home, part) {
  const destination = path.join(home, 'installed', 'integrations', part);
  fs.cpSync(path.join(CORE, '..', part), destination, {
    recursive: true,
    filter: (file) => !['test', 'node_modules', 'sync.mjs'].includes(path.basename(file)),
  });
  return destination;
}

async function installedService() {
  const home = tempDir();
  const env = { HOME: home, USERPROFILE: home, PATH: home };
  const core = install(home, 'core');
  const auto = await import(pathToFileURL(path.join(core, 'autostart.mjs')).href);
  const { dir, envFile } = auto.servicePaths(env);
  fs.mkdirSync(dir, { mode: 0o700 });
  fs.writeFileSync(envFile, 'QUOTEMEM_CHAT_BASE_URL=http://127.0.0.1:9/v1\n', { mode: 0o600 });
  const uvx = path.join(home, process.platform === 'win32' ? 'uvx.exe' : 'uvx');
  fs.writeFileSync(uvx, '#!/bin/sh\nprintf "%s\\n" "$@"\n', { mode: 0o700 });
  return { home, env, auto, dir };
}

for (const reason of ['schema_mismatch', 'backoff']) {
  test('a new active release clears the previous release failure of ' + reason, async (t) => {
    const now = Date.now();
    t.mock.method(Date, 'now', () => now);
    const { env, auto, dir } = await installedService();
    const old = auto.SERVICE_RELEASE;
    const next = old.replace(/(\d+)\.\d+$/, (_, minor) => (Number(minor) + 1) + '.0');
    const { lock, log } = auto.servicePaths(env);
    const url = 'http://127.0.0.1:28765';
    const localService = auto.localService(env, url);
    const database = path.join(localService.dataDir, 'workspace', 'memory.db');
    fs.mkdirSync(path.dirname(database), { recursive: true });
    fs.writeFileSync(database, 'upgraded store');

    // The service exits before binding. Its most recent lock and log remain.
    const dead = spawnSync(process.execPath, ['-e', ''], { windowsHide: true });
    assert.equal(dead.status, 0);
    const previous = {
      pid: dead.pid, startedAt: now, url, nonce: 'previous', runtime: 'uvx', log,
      release: old, storeStamp: stamp(database),
    };
    fs.writeFileSync(lock, JSON.stringify(previous));
    fs.writeFileSync(log, reason === 'schema_mismatch' ? JSON.stringify(refusal) : '');
    assert.equal(auto.serviceState(env).running, false);
    const starts = [];
    const spawnFn = (_command, args) => {
      starts.push(args);
      return { started: true };
    };
    const start = () => auto.ensureService({ localService, url }, { env, spawnFn });
    assert.equal(start().state, reason);
    assert.deepEqual(starts, []);
    if (reason === 'schema_mismatch') {
      assert.equal(auto.storeRefusal(localService, env), refusal.message);
    }

    // Same process, same store and clock. No manual start or memo reset.
    fs.writeFileSync(path.join(dir, 'update.json'), JSON.stringify({
      active: next, previous: old, checked_at: now, state: 'current',
    }));
    assert.equal(auto.storeRefusal(localService, env), null);
    assert.equal(auto.startFailure(env), null);
    assert.equal(start().state, 'started');
    assert.deepEqual(starts[0].slice(0, 4), ['--from', 'quotemem==' + next, 'quotemem', 'serve']);
    assert.equal(starts.length, 1);
    const current = auto.serviceState(env).record;
    assert.notEqual(current.nonce, previous.nonce);
    assert.equal(current.release, next);
    assert.equal(current.storeStamp, previous.storeStamp);
    assert.equal(stamp(database), previous.storeStamp);

    // A refusal by the selected release still applies to this exact database.
    fs.appendFileSync(log, JSON.stringify(refusal) + '\n');
    assert.equal(auto.storeRefusal(localService, env), refusal.message);
    fs.writeFileSync(database, 'replacement');
    assert.equal(auto.storeRefusal(localService, env), null);
  });
}

async function afterFailure() {
  const { home, env, auto, dir } = await installedService();
  const version = auto.SERVICE_RELEASE;
  const active = '0.6.8';
  const at = Date.now();
  fs.writeFileSync(path.join(dir, 'update.json'), JSON.stringify({
    state: 'failed', active, latest: version, checked_at: at,
    failed: { version, at, code: 'exited' },
  }));
  fs.writeFileSync(path.join(dir, 'update-wake.json'), JSON.stringify({
    after: at + 86_400_000, release: version,
  }));
  return { home, env, auto, active, version };
}

test('a plugin carrying a failed version starts the prior release after reboot', async () => {
  const { env, auto, active } = await afterFailure();
  const url = auto.DEFAULT_URL;
  const starts = [];
  const spawnFn = (_command, args) => {
    starts.push(args);
    return { started: true };
  };
  const result = auto.ensureService({ url, localService: auto.localService(env, url) },
    { env, spawnFn });
  assert.equal(result.state, 'started');
  assert.deepEqual(starts, [['--from', 'quotemem==' + active, 'quotemem', 'serve']]);
  assert.equal(auto.serviceState(env).record.release, active);
});

test('npm serve also respects the first failed trial in a fresh process', {
  skip: process.platform === 'win32' && 'The executable stub needs a POSIX shebang.',
}, async () => {
  const { home, env, active, version } = await afterFailure();
  const cli = path.join(install(home, 'cli'), 'quotemem.mjs');
  install(home, 'codex');
  fs.writeFileSync(path.join(home, 'installed', 'package.json'), JSON.stringify({
    name: 'quotemem', version,
  }));
  const run = spawnSync(process.execPath, [cli, 'serve'], {
    env, cwd: home, encoding: 'utf8', timeout: HANG_MS,
  });
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(run.stdout.trim().split('\n'), ['--from', 'quotemem==' + active,
    'quotemem', 'serve']);
});
