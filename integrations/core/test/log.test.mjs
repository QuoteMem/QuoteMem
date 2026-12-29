import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { promisify } from 'node:util';

import { runHook } from '../../hooks/quotemem-hook.mjs';
import { appendPluginReport } from '../../cli/service.mjs';
import { releaseLock, tryLock } from '../lock.mjs';
import { fileSink, makeLog, reportLines } from '../log.mjs';
import { alone, tempDir } from './helpers.mjs';

test('a flood keeps the preceding fault and counts repeats without free text', (t) => {
  const dir = tempDir();
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'quotemem.log');
  const now = Date.now();
  t.mock.method(Date, 'now', () => now);
  const sink = fileSink(file);
  const log = makeLog({}, sink);
  const words = '私人话语 private sentence';
  log.warn('reply', { code: 'EACCES' });
  for (let i = 0; i < 100000; i++) {
    log.warn('drop', { code: words, message: words, status: 403, req: words, why: words });
  }
  log.flush();
  const rows = reportLines([dir]).map(JSON.parse);
  assert.equal(rows[0].code, 'EACCES');
  assert.equal(rows.length, 12);
  assert.equal(rows.at(-1).times, 99990);
  assert.doesNotMatch(fs.readFileSync(file, 'utf8'), /私人|private|sentence/);
  for (const extra of [{ at: ['example'] }, { code: 'example' }, { event: 'example' },
    { status: 'example' }, { req: ['abcdefghij'] }, { job: 'example' }]) {
    const forged = JSON.stringify({ ...rows[0], ...extra });
    sink(forged);
    fs.appendFileSync(file, forged + '\n');
  }
  const out = path.join(dir, 'report.txt');
  fs.writeFileSync(out, 'Service\n');
  appendPluginReport(out, { HOME: dir, USERPROFILE: dir, QUOTEMEM_STATE_DIR: dir });
  const report = fs.readFileSync(out, 'utf8');
  assert.match(report, /Service\n\nPlugin log\n/);
  assert.doesNotMatch(report, /example|私人|private|sentence/);
  assert.equal(reportLines([dir]).length, 12);
});

test('a hook reports a blocked port without recording the address', async (t) => {
  const home = tempDir();
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const env = {
    HOME: home, USERPROFILE: home, QUOTEMEM_URL: 'https://memory.example.com:10080',
  };
  await runHook({
    host: 'gemini', event: 'BeforeAgent', env,
    input: { session_id: 's', hook_event_name: 'BeforeAgent', prompt: 'Hello' },
  });
  // The process id of a row can be any number, also that of the port.
  const rows = reportLines([path.join(home, '.quotemem', 'gemini-cli')])
    .map((line) => ({ ...JSON.parse(line), pid: 0 }));
  assert.doesNotMatch(JSON.stringify(rows), /memory\.example/);
  assert.doesNotMatch(JSON.stringify(rows), alone('10080'));
  const problems = rows.filter((row) => row.event === 'problem');
  assert.deepEqual(problems.map((row) => row.code), ['bad-port']);
});

test('a service that is not reached is told by its cause', (t) => {
  // What Node gives when the name is not found, the certificate is not trusted or of another
  // host, the server speaks no TLS and nobody listens. No service has a line of it.
  const causes = ['EAI_AGAIN', 'ENOTFOUND', 'DEPTH_ZERO_SELF_SIGNED_CERT', 'SELF_SIGNED_CERT_IN_CHAIN',
    'UNABLE_TO_VERIFY_LEAF_SIGNATURE', 'CERT_HAS_EXPIRED', 'ERR_TLS_CERT_ALTNAME_INVALID', 'EPROTO',
    'ECONNREFUSED'];
  const dir = tempDir();
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const log = makeLog({}, fileSink(path.join(dir, 'quotemem.log')));
  for (const code of [...causes, 'ANNELIESE_SMITH']) log.warn('retry', { code });
  const told = reportLines([dir]).map((line) => JSON.parse(line).code);
  assert.deepEqual(told.sort(), [...causes, 'other'].sort());
});

test('rotation failure never permits an unbounded append', (t) => {
  const dir = tempDir();
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'quotemem.log');
  const log = makeLog({ debug: true }, fileSink(file));
  const limit = 256 * 1024;
  for (const [level, own] of [['warn', file], ['debug', path.join(dir, 'quotemem.debug.log')]]) {
    fs.mkdirSync(own + '.1');
    fs.writeFileSync(own, 'x'.repeat(limit));
    for (let i = 0; i < 100; i++) log[level]('queued', { count: i, status: i });
    assert.equal(fs.statSync(own).size, limit);
    fs.rmdirSync(own + '.1');
    log[level]('queued', { count: 1 });
    assert.ok(fs.statSync(own).size < limit);
    assert.equal(fs.statSync(own + '.1').size, limit);
  }
  assert.equal(reportLines([dir]).length, 2);
});

test('debug lines push no fault out, and the report gives both in their order', (t) => {
  const dir = tempDir();
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const log = makeLog({ debug: true }, fileSink(path.join(dir, 'quotemem.log')));
  log.debug('begin');
  log.warn('capture-repair');
  for (let i = 0; i < 5000; i++) log.debug('queued', { count: i });
  const rows = reportLines([dir], 1e6).map(JSON.parse);
  assert.equal(rows.filter((row) => row.level === 'fault').length, 1);
  assert.equal(rows.at(-1).count, 4999);
  assert.deepEqual(rows.map((row) => row.t), rows.map((row) => row.t).sort());
  log.warn('hook');
  assert.equal(JSON.parse(reportLines([dir]).at(-1)).event, 'hook');
});

// A program that logs as a hook does and ends without a flush.
function logger(dir, file) {
  const script = path.join(dir, 'log.mjs');
  const module = new URL('../log.mjs', import.meta.url).href;
  fs.writeFileSync(script, `
    import { fileSink, makeLog } from ${JSON.stringify(module)};
    const log = makeLog({}, fileSink(${JSON.stringify(file)}));
    const [event, count, status] = process.argv.slice(2);
    for (let i = 0; i < Number(count); i++) {
      log.warn(event, status ? { status: Number(status) + i } : {});
    }
  `);
  return (...args) => promisify(execFile)(process.execPath, [script, ...args]);
}

test('a fault at every hook keeps ten lines a day and a count, and pushes none out', async (t) => {
  const dir = tempDir();
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'quotemem.log');
  const read = () => fs.readFileSync(file, 'utf8').trim().split('\n').map(JSON.parse);
  makeLog({}, fileSink(file)).warn('capture-repair');
  // Each process has a logger of its own.
  for (let i = 0; i < 500; i++) makeLog({}, fileSink(file)).warnOnce('settings');
  let rows = read();
  assert.equal(rows[0].event, 'capture-repair');
  assert.deepEqual(rows.slice(1).map((row) => row.times), [...Array(10).fill(undefined), 490]);
  assert.ok(!fs.existsSync(file + '.1'));
  assert.equal(fs.statSync(file).mode & 0o777, process.platform === 'win32' ? 0o666 : 0o600);
  // Another code, or another day, is another fault.
  makeLog({}, fileSink(file)).warn('settings', { code: 'EACCES' });
  const later = Date.now() + 86_400_000;
  t.mock.timers.enable({ apis: ['Date'], now: later });
  makeLog({}, fileSink(file)).warnOnce('settings');
  t.mock.timers.reset();
  assert.equal(read().length, rows.length + 2);
  // A process that ends without a flush has told how often its fault came.
  const run = logger(dir, file);
  await run('drop', '5000');
  rows = read().filter((row) => row.event === 'drop');
  assert.equal(rows.length, 11);
  assert.equal(rows.at(-1).times, 4990);
});

test('a busy log keeps a checked line for the next writer in order', (t) => {
  const dir = tempDir();
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'quotemem.log');
  const lock = tryLock(file + '.lock');
  assert.ok(lock);
  try {
    const log = makeLog({ debug: true }, fileSink(file));
    log.warn('reply', { count: 1, message: '私人话语 private sentence' });
    log.debug('begin');
    assert.equal(fs.existsSync(file), false);
    assert.deepEqual(reportLines([dir]).map((line) => JSON.parse(line).event), ['begin']);
  } finally {
    releaseLock(lock);
  }
  const next = makeLog({}, fileSink(file));
  next.warn('reply', { count: 2 });
  next.warn('reply', { count: 3 });
  const text = fs.readFileSync(file, 'utf8');
  assert.doesNotMatch(text, /私人|private|sentence/);
  assert.deepEqual(text.trim().split('\n').map((line) => JSON.parse(line).count), [1, 2, 3]);
});

test('a busy log gets one last try when the process exits', async (t) => {
  const dir = tempDir();
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'quotemem.log');
  const logModule = new URL('../log.mjs', import.meta.url).href;
  const lockModule = new URL('../lock.mjs', import.meta.url).href;
  const script = `
    import { fileSink, makeLog } from ${JSON.stringify(logModule)};
    import { tryLock, releaseLock } from ${JSON.stringify(lockModule)};
    const file = process.argv[1];
    const lock = tryLock(file + '.lock');
    if (!lock) process.exit(1);
    makeLog({}, fileSink(file)).warn('reply');
    releaseLock(lock);
  `;
  await promisify(execFile)(process.execPath, ['--input-type=module', '-e', script, file]);
  assert.deepEqual(reportLines([dir]).map((line) => JSON.parse(line).event), ['reply']);
});

test('a pending line survives a log lock released during exit', async (t) => {
  const dir = tempDir();
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'quotemem.log');
  const logModule = new URL('../log.mjs', import.meta.url).href;
  const lock = tryLock(file + '.lock');
  assert.ok(lock);
  const script = `
    import fs from 'node:fs';
    process.on('exit', () => fs.writeSync(1, 'exiting'));
    const { fileSink, makeLog } = await import(${JSON.stringify(logModule)});
    makeLog({}, fileSink(process.argv[1])).warn('reply');
  `;
  const done = promisify(execFile)(process.execPath, ['--input-type=module', '-e', script, file]);
  const release = new Promise((resolve) => {
    done.child.stdout.once('data', () => setTimeout(resolve, 50));
  });
  try {
    await Promise.race([release, done]);
  } finally {
    releaseLock(lock);
  }
  await done;
  assert.deepEqual(reportLines([dir]).map((line) => JSON.parse(line).event), ['reply']);
});

test('no line is lost while several processes write to one log', async (t) => {
  const dir = tempDir();
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'quotemem.log');
  const run = logger(dir, file);
  const starts = [1, 2, 3, 4, 5, 6].map((at) => String(1000 * at));
  await Promise.all(starts.map((status) => run('retry', '19', status)));
  assert.equal(new Set(reportLines([dir]).map((line) => JSON.parse(line).status)).size, 6 * 19);
});

test('the report gives every host its part, its faults first', (t) => {
  const [busy, quiet, empty] = [tempDir(), tempDir(), tempDir()];
  t.after(() => {
    for (const dir of [busy, quiet, empty]) fs.rmSync(dir, { recursive: true, force: true });
  });
  const log = (dir) => makeLog({ debug: true }, fileSink(path.join(dir, 'quotemem.log')));
  log(quiet).warn('capture-repair');
  const loud = log(busy);
  loud.warn('forget-held');
  for (let i = 0; i < 1100; i++) loud.debug('queued', { count: i });
  for (const folders of [[busy, quiet, empty], [quiet, empty, busy]]) {
    const rows = reportLines(folders).map(JSON.parse);
    assert.equal(rows.length, 1000);
    for (const event of ['capture-repair', 'forget-held']) {
      assert.equal(rows.filter((row) => row.event === event).length, 1, event);
    }
    assert.equal(rows.findLast((row) => row.event === 'queued').count, 1099, 'the newest');
  }
});
