import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { test } from 'node:test';

import { buildJobs } from '../capture.mjs';
import { DiskQueue, runFlusher } from '../diskqueue.mjs';
import { asksForMoreUsers, registerUserScope } from '../folders.mjs';
import { lockHeld, releaseLock, tryLock } from '../lock.mjs';
import { DOWN_URL, memoryLog, stubServer, tempDir, testSettings } from './helpers.mjs';

function clock(t) {
  const home = tempDir();
  const { HOME, USERPROFILE } = process.env;
  Object.assign(process.env, { HOME: home, USERPROFILE: home });
  t.after(() => {
    if (HOME) process.env.HOME = HOME; else delete process.env.HOME;
    if (USERPROFILE) process.env.USERPROFILE = USERPROFILE; else delete process.env.USERPROFILE;
  });
  let now = Date.now();
  let up = os.uptime();
  t.mock.method(Date, 'now', () => now);
  t.mock.method(os, 'uptime', () => up);
  return (seconds, shift = 0) => {
    up += seconds;
    now += 1000 * (seconds + shift);
  };
}

for (const shift of [-3600, 0]) {
  test('a retry keeps its remaining delay across a restart and shift ' + shift, async t => {
    const advance = clock(t);
    const server = await stubServer({
      '/memory/add': () => server.of('/memory/add').length === 1
        ? { status: 429, headers: { 'retry-after': '25' }, body: { code: 'delivery_busy' } }
        : { body: { success: true } },
    });
    t.after(() => server.close());
    const settings = await testSettings(server.url, tempDir());
    const q = new DiskQueue(settings, memoryLog());
    const job = buildJobs(settings, 'test:chat', 1, 1, [
      { role: 'user', content: 'I live in Lisbon.', timestamp: Date.now() },
    ]);
    q.enqueue(job);
    const send = () => runFlusher(settings, memoryLog(), { maxWaitMs: 0 });
    assert.equal(await send(), 'waiting');
    advance(20, shift);
    assert.equal(await send(), 'waiting');
    assert.equal(server.of('/memory/add').length, 1);
    advance(6);
    assert.equal(await send(), 'empty');
    const [original, retry] = server.of('/memory/add');
    assert.deepEqual(retry.body, original.body);
  });

  test('a refused credential waits one interval across shift ' + shift, async t => {
    const advance = clock(t);
    const settings = await testSettings(DOWN_URL, tempDir());
    const q = new DiskQueue(settings, memoryLog());
    q.pause(q.credential);
    const delay = q.pausedUntil() - Date.now();
    advance(3, shift);
    const other = new DiskQueue(settings, memoryLog());
    assert.equal(other.pausedUntil() - Date.now(), delay - 3000);
    assert.equal(new DiskQueue({ ...settings, token: 'different' }, memoryLog()).pausedUntil(), 0);
  });

  test('the live gateway and sender keep their claim across shift ' + shift, {
    skip: !['linux', 'darwin'].includes(process.platform),
  }, async t => {
    const advance = clock(t);
    const root = tempDir();
    const env = { HOME: root, USERPROFILE: root };
    const settings = await testSettings(DOWN_URL, tempDir());
    const q = new DiskQueue(settings, memoryLog());
    const owner = registerUserScope(env, settings, true);
    const asks = () => asksForMoreUsers(settings.stateDir, env, settings.url);
    const lock = tryLock(q.lockFile);
    assert.ok(lock);
    assert.equal(asks(), true);
    advance(3, shift);
    try {
      assert.equal(lockHeld(q.lockFile), true);
      assert.equal(asks(), true);
      const saved = JSON.parse(fs.readFileSync(q.lockFile, 'utf8'));
      if (saved.ticks) {
        fs.writeFileSync(q.lockFile, JSON.stringify({ ...saved, ticks: saved.ticks + 1 }));
        assert.equal(lockHeld(q.lockFile), false);
      }
    } finally {
      releaseLock(lock);
      owner.stop();
    }
    assert.equal(asks(), false);
  });
}

test('a normal process exit retires gateway advice without a host callback', () => {
  const home = tempDir();
  const dir = path.join(home, 'state');
  const env = { HOME: home, USERPROFILE: home };
  const own = registerUserScope(env, { stateDir: dir, url: DOWN_URL }, true);
  const files = () => fs.readdirSync(path.join(dir, 'gateways'));
  const before = files();
  assert.equal(before.length, 1);
  execFileSync(process.execPath, ['--input-type=module', '-e', `
    import { registerUserScope } from ${JSON.stringify(new URL('../folders.mjs', import.meta.url))};
    const settings = ${JSON.stringify({ stateDir: dir, url: DOWN_URL })};
    registerUserScope(process.env, settings, true);
    registerUserScope(process.env, settings, false);
  `], { env: { ...process.env, ...env } });
  try {
    assert.deepEqual(files(), before);
  } finally {
    own.stop();
  }
  assert.deepEqual(files(), []);
});
