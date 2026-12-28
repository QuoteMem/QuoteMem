// The old agent exposes status reads but cannot reserve a quiet moment for a restart.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import timers from 'node:timers/promises';

import { listStateFolder } from '../folders.mjs';
import { legacyIdle, retirementStatus } from '../legacy-idle.mjs';
import { ownerRecord } from '../proc.mjs';
import { QUIET } from '../schedule.mjs';
import { TOKEN, formerOwner, stubServer, tempDir } from './helpers.mjs';

function put(file, data = '') {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, typeof data === 'string' ? data : JSON.stringify(data));
  return file;
}

// Fields read from AgentGateway.status_document, AgentStore.details and the three job reports.
async function setup(t, version = '0.6.9', waiting = true) {
  const home = tempDir();
  const dir = path.join(home, '.quotemem');
  const dataDir = path.join(home, 'data');
  const stateDir = path.join(dir, 'default');
  const env = { HOME: home, USERPROFILE: home };
  const now = Date.now();
  const status = {
    service: 'quotemem', version, started_at_ms: now - QUIET, phase: 'serving',
    cloud: { state: 'off', rotation_pending: false },
    adds: { in_flight: 0, background: 0, completing: 0, deferred: 2 },
    store: {
      measured_at_ms: now, active_add_owners: 0, deleting_users: 0,
      records_scrub: { pending_scopes: 0 }, log_checkpoint: { pending: false, truncations: 1 },
    },
    requests: { add: { last_ok_ms: now - QUIET }, search: { last_ok_ms: null } },
  };
  const jobs = [];
  const cloud = { ...status.cloud, running: null, waiting: null };
  const removal = { state: 'idle', blocked: null };
  const handlers = {
    '/agent/import/status': () => ({ body: { sources: [{ host: 'codex', jobs }] } }),
    '/agent/cloud/status': () => ({ body: cloud }),
  };
  if (waiting) {
    status.adds.waiting = 0;
    status.store.waiting = [];
    handlers['/agent/remove-kept/status'] = () => ({ body: removal });
  } else {
    let measured = now;
    t.mock.method(timers, 'setTimeout', async (ms) => { measured += ms; });
    handlers['/agent/status'] = () => ({
      body: { ...status, store: { ...status.store, measured_at_ms: measured } },
    });
  }
  const server = await stubServer(handlers);
  t.after(() => server.close());
  const settings = {
    stateDir, url: server.url, token: TOKEN, client: 'updater/0.7.0',
    localService: { dir, dataDir },
  };
  const idle = () => legacyIdle(settings, status, env, now);
  return { dir, dataDir, stateDir, env, now, status, jobs, cloud, removal, server, settings, idle };
}

test('only the three authenticated status reads are needed', async (t) => {
  const { idle, server, jobs } = await setup(t);
  jobs.push({ state: 'paused', settling: false }, { state: 'done', settling: false });
  assert.equal(await idle(), true);
  assert.deepEqual(server.requests.map(({ route, body }) => [route, body]), [
    ['/agent/import/status', null],
    ['/agent/cloud/status', null],
    ['/agent/remove-kept/status', {}],
  ]);
  assert.ok(server.requests.every(({ headers }) => headers.authorization === 'Bearer ' + TOKEN));
  server.setToken('other');
  assert.equal(await idle(), false);
  assert.equal(server.requests.length, 3);
});

for (const [version, waiting] of [
  ['0.6.1', false], ['0.6.2', false], ['0.6.4', false], ['0.6.5', false],
  ['0.6.6', true], ['0.6.7', true], ['0.6.9', true],
]) {
  test(version + ' requires quiet reports for every supported kind of work', async (t) => {
    const box = await setup(t, version, waiting);
    const { status, now, idle, jobs, cloud, removal, server } = box;
    const { adds, store, requests } = status;
    const job = { state: 'cancelled', updated_ms: now - QUIET };
    if (waiting) job.settling = false;
    jobs.push(job);
    assert.equal(await idle(), true);
    const routes = ['/agent/import/status', '/agent/cloud/status'];
    if (waiting) routes.push('/agent/remove-kept/status');
    else routes.unshift('/agent/status');
    assert.deepEqual(server.requests.map((request) => request.route), routes);
    assert.ok(server.requests.every(({ headers }) => headers.authorization === 'Bearer ' + TOKEN));

    const busy = [
      [status, 'phase', 'opening'], [status.cloud, 'state', 'syncing'],
      [status.cloud, 'rotation_pending', true], [requests.search, 'last_ok_ms', now],
      [requests.add, 'last_ok_ms', now + 1], [requests.add, 'last_ok_ms', 'old'],
      [store, 'deleting_users', 1], [store, 'active_add_owners', 1],
      [store.records_scrub, 'pending_scopes', 1], [store, 'log_checkpoint', { pending: true }],
      [store, 'unavailable', 'busy'], [store, 'disk', 'storage_full'],
      [adds, 'in_flight', 1], [adds, 'background', 1], [adds, 'completing', 1],
      [job, 'state', 'running'], [job, 'state', 'previewed'], [job, 'state', 'unknown'],
      [cloud, 'running', { kind: 'turn_off' }], [cloud, 'waiting', { kind: 'copy' }],
      [cloud, 'state', 'syncing'], [cloud, 'rotation_pending', true],
      [cloud, 'rotation_pending', null], [cloud, 'running', undefined],
    ];
    if (waiting) {
      busy.push([adds, 'waiting', 1], [adds, 'waiting', undefined], [store, 'waiting', {}],
        [store, 'waiting', [{ saves: 1 }]], [job, 'settling', true], [job, 'settling', undefined],
        [removal, 'blocked', 'import'], [removal, 'blocked', 'rebuild'],
        [removal, 'state', 'looking'], [removal, 'state', 'looked'],
        [removal, 'state', 'removing']);
    } else {
      busy.push([job, 'updated_ms', now], [job, 'settling', true], [adds, 'waiting', 1]);
    }
    for (const [section, key, value] of busy) {
      const old = { ...section };
      section[key] = value;
      assert.equal(await idle(), false, key + '=' + JSON.stringify(value));
      if (Object.hasOwn(old, key)) section[key] = old[key];
      else delete section[key];
    }
    // A cached store report can omit deleting_users. A store without a log has no checkpoint.
    delete store.deleting_users;
    store.log_checkpoint = null;
    assert.equal(await idle(), true);

    for (const route of routes) {
      const handler = server.handlers[route];
      for (const code of [404, 503, 200]) {
        server.handlers[route] = () => ({ status: code, body: {} });
        assert.equal(await idle(), false, route + ' ' + code);
      }
      server.handlers[route] = handler;
    }
  });
}

test('early services must report a fresh quiet store from the same run', async (t) => {
  const { status, idle, server } = await setup(t, '0.6.1', false);
  const next = structuredClone(status);
  server.handlers['/agent/status'] = () => ({ body: next });
  assert.equal(await idle(), false);
  next.store.measured_at_ms += 5000;
  next.store.active_add_owners = 1;
  assert.equal(await idle(), false);
  next.store.active_add_owners = 0;
  next.adds.in_flight = 1;
  assert.equal(await idle(), false);
  next.adds.in_flight = 0;
  next.started_at_ms++;
  assert.equal(await idle(), false);
  next.started_at_ms--;
  next.version = '0.6.5';
  assert.equal(await idle(), false);
  next.version = status.version;
  assert.equal(await idle(), true);
});

test('early tracker preserves the probe without hiding another client', async (t) => {
  const { dataDir, settings, status, server, idle, now } = await setup(t, '0.6.5', false);
  const file = path.join(dataDir, 'console', 'clients.json');
  const probe = () => retirementStatus(settings, status.version, true);
  const client = { last_seen_ms: now, last_route: '/agent/status', version: '0.6.5' };
  put(file, { clients: { 'quotemem-cli': client } });
  assert.equal((await probe()).data, undefined);
  put(file, { clients: { other: { ...client, version: null } } });
  assert.equal((await probe()).data, undefined);
  assert.equal(server.requests.length, 0);
  fs.unlinkSync(file);
  assert.equal((await probe()).data.version, status.version);
  const label = server.requests[0].headers['x-quotemem-client'];
  assert.equal(label, 'quotemem-cli/updater');
  client.version = 'updater';
  put(file, { clients: { 'quotemem-cli': client } });
  assert.equal(await idle(), true);
  assert.equal(server.requests[1].headers['x-quotemem-client'], label);
  client.last_route = '/memory/add';
  put(file, { clients: { 'quotemem-cli': client } });
  assert.equal(await idle(), false);
});

test('a missing or unknown release cannot opt out of checks', async (t) => {
  const { idle, status, server } = await setup(t);
  for (status.version of [undefined, '0.6.0', '0.6.9-pre', '0.7.0']) {
    assert.equal(await idle(), false);
  }
  assert.equal(server.requests.length, 0);
});

test('the last half hour includes old plugin sessions and clients', async (t) => {
  const { dataDir, idle, now, stateDir } = await setup(t);
  const session = put(path.join(stateDir, 'sessions', 'chat.json'));
  assert.equal(await idle(), false);
  const old = new Date(now - QUIET - 1000);
  fs.utimesSync(session, old, old);
  const client = { last_seen_ms: now, last_route: '/agent/status' };
  const file = put(path.join(dataDir, 'console', 'clients.json'), { clients: { codex: client } });
  assert.equal(await idle(), false);
  put(file, { clients: { updater: client } });
  assert.equal(await idle(), true);
  put(file, '{');
  assert.equal(await idle(), false);
});

test('a new hook during the service reads wins', async (t) => {
  const { dir, idle, server, removal, now } = await setup(t);
  server.handlers['/agent/remove-kept/status'] = () => {
    put(path.join(dir, 'update-hook'));
    return { body: removal };
  };
  assert.equal(await idle(), false);
  server.handlers['/agent/remove-kept/status'] = () => ({ body: removal });
  const old = new Date(now - QUIET - 1000);
  fs.utimesSync(path.join(dir, 'update-hook'), old, old);
  assert.equal(await idle(), true);
});

test('all folders count, including a queue that another plugin registered', async (t) => {
  const { env, idle, now, stateDir } = await setup(t);
  const external = tempDir();
  assert.ok(listStateFolder(env, external));
  const queued = put(path.join(external, 'queue', 'job.json'), { accepted: true });
  assert.equal(await idle(), false);
  fs.unlinkSync(queued);
  const worker = ownerRecord({ at: now });
  const launch = put(path.join(external, 'workers', randomUUID() + '.launch'), { at: now });
  assert.equal(await idle(), false);
  put(launch, { at: now - QUIET });
  assert.equal(await idle(), true);
  for (const parts of [
    ['owners', 'owner', 'flusher.lock'],
    ['idle', 'waiting.lock'],
    ['workers', randomUUID() + '.json'],
  ]) {
    const file = put(path.join(external, ...parts), worker);
    assert.equal(await idle(), false);
    assert.ok(fs.existsSync(file));
    fs.unlinkSync(file);
  }
  // The pid of a finished sender now belongs to the program that started this one.
  const left = put(path.join(external, 'workers', randomUUID() + '.json'), formerOwner(process.ppid));
  assert.equal(await idle(), true);
  fs.unlinkSync(left);
  put(path.join(stateDir, 'queue'), 'not a directory');
  assert.equal(await idle(), false);
});
