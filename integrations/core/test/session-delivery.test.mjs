// A forget through MCP asks the plugins to queue the turns that came before it.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import {
  HookMemory, listStateFolder, queueOwnerSessions, recordTurn, resolveSettings, settleLaunches,
} from '../index.mjs';
import { TOKEN, WINDOWS_ENV, memoryLog, stubServer, tempDir, waitFor } from './helpers.mjs';

async function pending(t, { separate = false, local = false } = {}) {
  const home = tempDir('qm-pending-');
  const server = await stubServer({ '/memory/add': () => ({ body: { success: true } }) });
  t.after(() => server.close());
  const env = {
    ...WINDOWS_ENV, PATH: process.env.PATH, HOME: home, USERPROFILE: home,
    QUOTEMEM_URL: server.url, QUOTEMEM_USER_ID: 'channel:alice', QUOTEMEM_AUTOSTART: '0',
    QUOTEMEM_STATE_DIR: path.join(home, 'second'),
  };
  const origin = {
    ...env, QUOTEMEM_STATE_DIR: path.join(home, 'first'), QUOTEMEM_CAPTURE_MAX_AGE_MS: '60000',
  };
  if (local) {
    env.QUOTEMEM_DATA_DIR = origin.QUOTEMEM_DATA_DIR = path.join(home, 'store');
    fs.mkdirSync(env.QUOTEMEM_DATA_DIR);
    fs.writeFileSync(path.join(env.QUOTEMEM_DATA_DIR, 'token'), 'original', { mode: 0o600 });
    origin.QUOTEMEM_URL = 'http://127.0.0.1:2';
  } else {
    env.QUOTEMEM_TOKEN = TOKEN;
    origin.QUOTEMEM_TOKEN = separate ? TOKEN : 'independent';
  }
  const settings = resolveSettings({}, origin);
  if (separate) settings.userScope = 'separate';
  const first = new HookMemory({ settings, host: 'first', env: origin, log: memoryLog() });
  listStateFolder(origin, settings.stateDir);
  const session = first.sessionId('one');
  await first.update(session, state => {
    recordTurn(settings, state.capture, {
      users: [{ text: 'I grow apples.', time: Date.now() }], turn: 1,
    });
  });
  return { first, env, server, session };
}

for (const separate of [false, true]) {
  const rule = separate ? 'user scope' : 'credential';
  test('an MCP forget respects the original ' + rule + ' of a listed session', async (t) => {
    const { first, env, server, session } = await pending(t, { separate });
    const file = first.fileOf(session);
    const before = fs.readFileSync(file);
    const queued = await queueOwnerSessions(env);
    await settleLaunches(3000);
    if (queued) {
      await waitFor(() => !first.queue.entries().length && !first.queue.flusherRunning(),
        4000, 'delivery');
    }
    assert.equal(server.of('/memory/add').length, 0);
    assert.equal(queued, 0);
    assert.deepEqual(fs.readFileSync(file), before);
    assert.equal(await first.queueSessions({ all: true }), 1);
    assert.equal(first.queue.entries().length, 1);
  });
}

test('a pending turn queued by a different plugin keeps its original age limit', async (t) => {
  const { first, env, server } = await pending(t, { local: true });
  fs.writeFileSync(path.join(env.QUOTEMEM_DATA_DIR, 'token'), TOKEN);
  server.handlers['/memory/add'] = () => ({
    status: 503, headers: { 'retry-after': '5' }, body: { code: 'delivery_busy' },
  });
  const queued = await queueOwnerSessions({ ...env, QUOTEMEM_FLUSHER_MAX_WAIT_MS: '0' });
  await settleLaunches(3000);
  assert.equal(queued, 1);
  const adds = () => server.of('/memory/add');
  await waitFor(() => adds().length && !first.queue.flusherRunning(), 4000, 'busy');
  const [{ file }] = first.queue.entries();
  const job = JSON.parse(fs.readFileSync(file));
  assert.equal(job.maxAgeMs, first.settings.captureMaxAgeMs);
  assert.equal(job.attempts, 0);
  assert.equal(job.request_id, adds()[0].body.request_id);
});

test('a pending turn from a removed plugin follows its store to a new listener once', async (t) => {
  const { first, env, server } = await pending(t, { local: true });
  fs.writeFileSync(path.join(env.QUOTEMEM_DATA_DIR, 'token'), TOKEN);
  assert.equal(await queueOwnerSessions(env), 1);
  await settleLaunches(3000);
  await waitFor(() => !first.queue.entries().length && !first.queue.flusherRunning(),
    4000, 'delivery');
  assert.equal(await queueOwnerSessions(env), 0);
  assert.deepEqual(server.of('/memory/add').map(r => r.body.session_id), ['first:one']);
});

for (const local of [true, false]) {
  const sent = local ? 1 : 0;
  test('a chat that names no sender ' + (local ? 'goes out with the token of the service'
    : 'waits when another credential asks'), async (t) => {
    const { first, env, server, session } = await pending(t, { local });
    const file = first.fileOf(session);
    const { delivery, ...saved } = JSON.parse(fs.readFileSync(file));
    assert.ok(delivery);
    fs.writeFileSync(file, JSON.stringify(saved));
    if (local) fs.writeFileSync(path.join(env.QUOTEMEM_DATA_DIR, 'token'), TOKEN);
    assert.equal(await queueOwnerSessions(env), sent);
    await settleLaunches(3000);
    await waitFor(() => server.of('/memory/add').length === sent
      && !first.queue.flusherRunning(), 4000, 'delivery');
  });
}
