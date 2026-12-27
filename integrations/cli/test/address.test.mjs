// `quotemem doctor` says which service address is used and why; it and
// `quotemem install` note a QUOTEMEM_URL on the default address of earlier
// releases, which names the service on this computer and is kept as written.
import assert from 'node:assert/strict';
import { execFile, spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { promisify } from 'node:util';

import {
  HANG_MS, TOKEN, WINDOWS_ENV, freePort, shortHome, stopChild,
} from '../../core/test/helpers.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const CORE = path.join(here, '..', '..', 'core');
const { addressLines, clientEnvironment } = await import(
  pathToFileURL(path.join(here, '..', 'service.mjs')).href);
const { earlierDefaultNote, install } = await import(pathToFileURL(path.join(here, '..', 'install.mjs')).href);
const auto = await import(pathToFileURL(path.join(CORE, 'autostart.mjs')).href);
const { resolveSettings } = await import(pathToFileURL(path.join(CORE, 'config.mjs')).href);
const { bootTime } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);

const root = fs.mkdtempSync(path.join(os.tmpdir(), 'qm-cli-address-'));
process.on('exit', () => fs.rmSync(root, { recursive: true, force: true }));
let seq = 0;

function home({ envFile = null } = {}) {
  seq += 1;
  const dir = path.join(root, `home-${seq}`);
  const dataDir = path.join(dir, 'data');
  fs.mkdirSync(path.join(dir, '.quotemem'), { recursive: true, mode: 0o700 });
  fs.mkdirSync(dataDir, { recursive: true, mode: 0o700 });
  fs.writeFileSync(path.join(dir, '.quotemem', 'service.env'), `QUOTEMEM_DATA_DIR=${dataDir}\n`, { mode: 0o600 });
  if (envFile !== null) fs.writeFileSync(path.join(dir, '.quotemem', 'env'), envFile, { mode: 0o600 });
  return { dir, dataDir, env: { HOME: dir, USERPROFILE: dir, QUOTEMEM_USER_ID: 'quei' } };
}

function clientStore(t, selected) {
  const { dir, dataDir, env } = home();
  const service = {
    QUOTEMEM_DATA_DIR: path.join(dir, selected), QUOTEMEM_TOKEN: TOKEN,
    QUOTEMEM_CHAT_BASE_URL: 'http://127.0.0.1:2',
  };
  fs.writeFileSync(path.join(dir, '.quotemem', 'service.env'),
    Object.entries(service).map(([key, value]) => key + '=' + value).join('\n') + '\n');
  const disk = shortHome(t, dir);
  const inherits = async (data) => {
    const client = await clientEnvironment(env, service, ['settings', '--data-dir', data]);
    return client.env.QUOTEMEM_TOKEN === TOKEN;
  };
  return { dir, dataDir, disk, inherits };
}

test('client credentials follow a missing folder below a short Windows name', async (t) => {
  const { dir, disk, inherits } = clientStore(t, 'Futuro');
  assert.equal(await inherits(path.join(dir, 'Futuro')), true);
  assert.equal(await inherits(path.join(disk, 'Futuro')), true);
  assert.equal(await inherits(path.join(dir, 'Altro')), false);
});

test('client credentials stay with the selected Windows junction', async (t) => {
  const { dir, dataDir, inherits } = clientStore(t, 'Uno');
  const one = path.join(dir, 'Uno');
  const two = path.join(dir, 'Dos');
  for (const link of [one, two]) fs.symlinkSync(dataDir, link, 'junction');
  assert.equal(await inherits(one), true);
  assert.equal(await inherits(two), false);
  assert.equal(await inherits(dataDir), false);
});

const never = async () => false;
const texts = (lines) => lines.map(([good, text]) => `${good === null ? 'note' : good ? 'ok' : 'FAIL'} ${text}`);

test('install notes a QUOTEMEM_URL on the earlier default address in ~/.quotemem/env, and changes nothing', () => {
  const old = home({ envFile: 'QUOTEMEM_URL=http://127.0.0.1:8765\n' });
  const note = earlierDefaultNote(old.env).join('\n');
  assert.match(note, /QUOTEMEM_URL=http:\/\/127\.0\.0\.1:8765, the default address of earlier releases;\nit names the memory service on this computer, so the agents with it use that service\nwhere it runs and start it on port 8765 when none runs\. To use the current\ndefault \(http:\/\/127\.0\.0\.1:28765\)/);
  assert.match(earlierDefaultNote(home({ envFile: 'QUOTEMEM_URL=http://localhost:8765\n' }).env).join('\n'), /QUOTEMEM_URL=http:\/\/localhost:8765,/);
  for (const envFile of ['QUOTEMEM_URL=http://127.0.0.1:28765\n', 'QUOTEMEM_URL=https://memory.example.com:8765\n', 'QUOTEMEM_URL=http://127.0.0.1:8765/v1\n', 'QUOTEMEM_USER_ID=quei\n']) {
    assert.deepEqual(earlierDefaultNote(home({ envFile }).env), [], envFile);
  }
  assert.deepEqual(earlierDefaultNote(home().env), [], 'no env file');
  const before = fs.readFileSync(path.join(old.dir, '.quotemem', 'env'), 'utf8');
  const saved = { HOME: process.env.HOME, USERPROFILE: process.env.USERPROFILE };
  Object.assign(process.env, { HOME: old.dir, USERPROFILE: old.dir });
  try {
    const planned = install('opencode', { node: process.execPath, project: old.dir });
    assert.ok(planned.lines.join('\n').includes('the default address of earlier'), planned.lines.join('\n'));
  } finally {
    for (const [name, value] of Object.entries(saved)) if (value === undefined) delete process.env[name]; else process.env[name] = value;
  }
  assert.equal(fs.readFileSync(path.join(old.dir, '.quotemem', 'env'), 'utf8'), before, 'the setting is kept');
});

test('doctor: a QUOTEMEM_URL on the earlier default address is noted; the default and a recorded address say where they come from', async () => {
  const box = home();
  const set = { ...box.env, QUOTEMEM_URL: 'http://127.0.0.1:8765' };
  const explicit = resolveSettings({}, set, {});
  const note = /^note QUOTEMEM_URL=http:\/\/127\.0\.0\.1:8765 is the default address of earlier releases: it names the service on this computer, so the tools with it use that service where it runs and start it on port 8765 when none runs\. To use the current default \(http:\/\/127\.0\.0\.1:28765\)/m;
  assert.match(texts(await addressLines(set, explicit, auto, { probe: never })).join('\n'), note);
  const nine = { ...box.env, QUOTEMEM_URL: 'http://127.0.0.1:9000' };
  assert.deepEqual(await addressLines(nine, resolveSettings({}, nine, {}), auto, { probe: never }), []);
  const plain = resolveSettings({}, box.env, {});
  assert.deepEqual(await addressLines(box.env, plain, auto, { probe: never }), []);
  // On Windows a recorded address counts only when its listener proves the record's nonce
  // (autostart.mjs recordProof): the next test checks that, and these lines are checked on POSIX.
  if (process.platform === 'win32') return;
  const file = path.join(box.dataDir, 'service.json');
  fs.writeFileSync(file, JSON.stringify({ url: 'http://127.0.0.1:8765', pid: process.pid }), { mode: 0o600 });
  const recorded = resolveSettings({}, box.env, {});
  assert.deepEqual(texts(await addressLines(box.env, recorded, auto, { probe: never })),
    [`ok the service runs at http://127.0.0.1:8765, as it recorded in ${file}`]);
  // The tool with the earlier default address uses a service recorded on 28765, and says so.
  fs.writeFileSync(file, JSON.stringify({ url: 'http://127.0.0.1:28765', pid: process.pid }), { mode: 0o600 });
  const followed = resolveSettings({}, set, {});
  assert.equal(followed.url, 'http://127.0.0.1:28765');
  const lines = texts(await addressLines(set, followed, auto, { probe: never })).join('\n');
  assert.match(lines, note);
  assert.match(lines, /^ok the service runs at http:\/\/127\.0\.0\.1:28765, as it recorded in /m);
  fs.writeFileSync(file, JSON.stringify({ url: 'http://127.0.0.1:9000', pid: process.pid }), { mode: 0o600 });
  const other = await addressLines(box.env, resolveSettings({}, box.env, {}), auto, { probe: never });
  assert.match(texts(other).join('\n'), /^note the service of this data folder runs at http:\/\/127\.0\.0\.1:9000 .*the plugins use it only with QUOTEMEM_URL=http:\/\/127\.0\.0\.1:9000/m);
});

test('doctor: an address used without its record is still said to be recorded there', async () => {
  // On Windows the lookup asks no proof for the default address or a started one (autostart.mjs
  // serviceUrl), so its source is not `recorded`; doctor asks for the record itself.
  const box = home();
  const url = auto.DEFAULT_URL;
  const recorded = { ...auto, recordedAddress: () => ({ url, pid: 1, release: null, file: 'F' }) };
  for (const urlSource of ['default', 'started', 'recorded']) {
    const lines = await addressLines(box.env, { url, urlSource }, recorded, { probe: never });
    const line = `ok the service runs at ${url}, as it recorded in F`;
    assert.deepEqual(texts(lines), [line], urlSource);
  }
});

// A listener that answers the address proof for one nonce, as the service does at
// /agent/listener; it prints its port. It runs in its own process, because the
// settings lookup waits for the proof synchronously.
const PROVING = `
const { createHmac } = require('node:crypto');
const http = require('node:http');
const nonce = process.argv[1];
const server = http.createServer((request, response) => {
  const challenge = request.headers['x-quotemem-challenge'];
  if (request.url !== '/agent/listener' || typeof challenge !== 'string') {
    response.writeHead(404);
    response.end();
    return;
  }
  const proof = createHmac('sha256', nonce).update('quotemem-address-proof\\0' + challenge).digest('hex');
  response.writeHead(200, { 'x-quotemem-address-proof': proof });
  response.end();
});
server.listen(Number(process.argv[2]) || 0, '127.0.0.1', () => console.log(server.address().port));
`;

function firstLine(stream) {
  return new Promise((resolve, reject) => {
    let text = '';
    stream.setEncoding('utf8');
    stream.on('data', (chunk) => {
      text += chunk;
      if (text.includes('\n')) resolve(text.split('\n')[0].trim());
    });
    stream.on('end', () => reject(new Error(`no line: ${text}`)));
  });
}

test('npm clients follow a custom port only for the selected store and its listener', async (t) => {
  const box = home();
  const settings = path.join(box.dir, '.quotemem', 'service.env');
  fs.appendFileSync(settings, 'QUOTEMEM_CHAT_BASE_URL=http://127.0.0.1:9000/v1\n');
  const service = auto.readServiceEnv(box.env);
  const named = path.join(box.dataDir, 'token');
  const other = path.join(box.dir, 'autre');
  fs.mkdirSync(other);
  const independent = path.join(other, 'token');
  for (const file of [named, independent]) fs.writeFileSync(file, TOKEN, { mode: 0o600 });
  const nonce = randomBytes(16).toString('hex');
  const listener = spawn(process.execPath, ['-e', PROVING, nonce, String(await freePort())],
    { stdio: ['ignore', 'pipe', 'inherit'] });
  t.after(() => stopChild(listener));
  const url = `http://127.0.0.1:${Number(await firstLine(listener.stdout))}`;
  const record = (fields) => fs.writeFileSync(path.join(box.dataDir, auto.RECORD_FILE),
    JSON.stringify({ url, pid: listener.pid, nonce, ...fields }), { mode: 0o600 });
  const command = async (extra = {}, args = []) =>
    (await clientEnvironment({ ...box.env, ...extra }, service, args)).env;
  const address = async (...args) => (await command(...args)).QUOTEMEM_URL;
  record({ boot_ms: bootTime() - 86_400_000 });
  assert.equal(await address(), auto.DEFAULT_URL);
  record({ nonce: randomBytes(16).toString('hex') });
  assert.equal(await address(), auto.DEFAULT_URL, 'a different listener');
  record({});
  const explicit = 'http://127.0.0.1:9001';
  assert.equal(await address({ QUOTEMEM_URL: explicit }), explicit);
  assert.equal(await address({}, ['--url', explicit]), explicit);
  assert.equal(await address({ QUOTEMEM_TOKEN: TOKEN }), auto.DEFAULT_URL);
  assert.equal(await address({ QUOTEMEM_TOKEN_FILE: independent }), auto.DEFAULT_URL);
  const elsewhere = await command({}, ['--data-dir', other]);
  assert.equal(elsewhere.QUOTEMEM_URL, undefined);
  assert.equal(elsewhere.QUOTEMEM_TOKEN, undefined);
  assert.equal(await address(), url);
  assert.equal(await address({ QUOTEMEM_TOKEN_FILE: named }), url);
});

test('npm stop uses its own lock on a custom port with unreadable settings', async (t) => {
  const box = home();
  const dir = path.join(box.dir, '.quotemem');
  fs.mkdirSync(path.join(dir, 'env'));
  const child = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'quotemem', 'serve'],
    { detached: true, stdio: 'ignore', windowsHide: true });
  t.after(() => stopChild(child));
  const lock = path.join(dir, 'service.lock');
  fs.writeFileSync(lock, JSON.stringify({
    pid: child.pid, url: 'http://127.0.0.1:31009', nonce: 'local', startedAt: Date.now(),
    release: auto.SERVICE_RELEASE, boot: bootTime(),
  }), { mode: 0o600 });
  const cli = path.join(here, '..', 'quotemem.mjs');
  const stop = async (extra) => (await promisify(execFile)(process.execPath, [cli, 'stop'], {
    env: { ...WINDOWS_ENV, PATH: process.env.PATH, ...box.env, ...extra }, timeout: HANG_MS,
  })).stdout;
  assert.match(await stop({ QUOTEMEM_URL: auto.DEFAULT_URL }), /keeps running/);
  assert.ok(fs.existsSync(lock));
  assert.match(await stop({}), /stopped the memory service/);
  assert.equal(fs.existsSync(lock), false);
});

test('a recorded address counts when its listener proves the record\'s nonce on Windows, and by its process on POSIX', async () => {
  const box = home();
  const nonce = randomBytes(16).toString('hex');
  // A hang limit for each part of the proof, whatever the computer's load.
  const patient = { startMs: HANG_MS, proofMs: HANG_MS };
  const address = () => auto.recordedAddress(box.env, undefined, undefined, patient);
  const listener = spawn(process.execPath, ['-e', PROVING, nonce], { stdio: ['ignore', 'pipe', 'inherit'] });
  try {
    const url = `http://127.0.0.1:${Number(await firstLine(listener.stdout))}`;
    const file = path.join(box.dataDir, 'service.json');
    fs.writeFileSync(file, JSON.stringify({ url, pid: process.pid, nonce }), { mode: 0o600 });
    assert.deepEqual(address(), { url, pid: process.pid, release: null, file });
    fs.writeFileSync(file, JSON.stringify({ url, pid: process.pid, nonce: 'f'.repeat(32) }), { mode: 0o600 });
    const other = address();
    if (process.platform === 'win32') assert.equal(other, null, 'a nonce the listener does not hold');
    else assert.equal(other?.url, url, 'POSIX reads the process, not the listener');
  } finally {
    listener.kill();
  }
});

test('doctor: a service the plugins of an earlier release started on 8765, and a program on 8765, are named', async () => {
  const box = home();
  const asked = [];
  const answering = async (url) => { asked.push(url); return true; };
  const lines = await addressLines(box.env, resolveSettings({}, box.env, {}), auto, { probe: answering });
  assert.deepEqual(asked, ['http://127.0.0.1:8765/health']);
  assert.match(texts(lines).join('\n'), /^note a program answers at http:\/\/127\.0\.0\.1:8765, the default address of earlier releases: if it is a QuoteMem service you started by hand, stop it/m);
  const service = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'quotemem', 'serve'], { stdio: 'ignore' });
  try {
    fs.writeFileSync(path.join(box.dir, '.quotemem', 'service.lock'), JSON.stringify({ pid: service.pid, startedAt: Date.now(), nonce: 'old', url: 'http://127.0.0.1:8765', release: '0.3.5', boot: bootTime() }), { mode: 0o600 });
    const started = resolveSettings({}, box.env, {});
    assert.equal(started.urlSource, 'started');
    const out = texts(await addressLines(box.env, started, auto, { probe: answering })).join('\n');
    assert.match(out, /^note the plugins use the service they started at http:\/\/127\.0\.0\.1:8765, the default address of earlier releases; once it stops \(`quotemem stop`\) the next one starts at http:\/\/127\.0\.0\.1:28765$/m);
    assert.doesNotMatch(out, /a program answers/, 'the service the plugins use is not reported as another program');
  } finally {
    service.kill('SIGKILL');
  }
});

test('doctor: a service the plugins started on 28765 that has not recorded its address yet is not called an earlier default', async () => {
  const box = home();
  const service = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'quotemem', 'serve'], { stdio: 'ignore' });
  try {
    fs.writeFileSync(path.join(box.dir, '.quotemem', 'service.lock'), JSON.stringify({ pid: service.pid, startedAt: Date.now(), nonce: 'new', url: 'http://127.0.0.1:28765', release: auto.SERVICE_RELEASE, boot: bootTime() }), { mode: 0o600 });
    const started = resolveSettings({}, box.env, {});
    assert.equal(started.urlSource, 'started');
    assert.equal(started.url, 'http://127.0.0.1:28765');
    const out = texts(await addressLines(box.env, started, auto, { probe: never })).join('\n');
    assert.match(out, /^note the plugins use the service they started at http:\/\/127\.0\.0\.1:28765; it records its address in service\.json in its data folder once its store is open$/m);
    assert.doesNotMatch(out, /earlier releases/);
  } finally {
    service.kill('SIGKILL');
  }
});
