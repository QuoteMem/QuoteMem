import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import { removeDirectory, removeFile, removeTree } from '../files.mjs';
import { diskProblem, queuedLine } from '../folders.mjs';
import { writeFileAtomic } from '../lock.mjs';
import { buildJobs, DiskQueue, releaseLock, runFlusher, tryLock } from '../index.mjs';
import { memoryLog, stubServer, tempDir, testSettings } from './helpers.mjs';

test('atomic saves keep the old file if flushing the replacement fails', (t) => {
  const dir = tempDir();
  const file = path.join(dir, 'settings');
  fs.writeFileSync(file, 'old');
  t.mock.method(fs, 'fsyncSync', () => {
    throw Object.assign(new Error('file flush refused'), { code: 'EINVAL' });
  });
  assert.throws(() => writeFileAtomic(file, 'new'), { code: 'EINVAL' });
  assert.equal(fs.readFileSync(file, 'utf8'), 'old');
  assert.deepEqual(fs.readdirSync(dir), ['settings']);
});

test('Windows: a mark that cannot be replaced is written in place; a saved file keeps its old text', (t) => {
  const dir = tempDir();
  const file = path.join(dir, 'mark');
  const platform = Object.getOwnPropertyDescriptor(process, 'platform');
  Object.defineProperty(process, 'platform', { ...platform, value: 'win32' });
  t.after(() => Object.defineProperty(process, 'platform', platform));
  fs.writeFileSync(file, JSON.stringify({ old: 'x'.repeat(200) }));
  t.mock.method(fs, 'renameSync', () => {
    throw Object.assign(new Error('held'), { code: 'EPERM' });
  });
  for (const text of ['{"at":1}', JSON.stringify({ at: 'é'.repeat(300) })]) {
    writeFileAtomic(file, text, { flush: false });
    assert.equal(fs.readFileSync(file, 'utf8'), text);
    assert.throws(() => writeFileAtomic(file, 'new'), { code: 'EPERM' });
    assert.equal(fs.readFileSync(file, 'utf8'), text);
  }
  assert.throws(() => writeFileAtomic(path.join(dir, 'none'), 'new', { flush: false }), { code: 'EPERM' });
  assert.deepEqual(fs.readdirSync(dir), ['mark']);
});

test('atomic saves succeed when the folder cannot be flushed after rename', (t) => {
  const file = path.join(tempDir(), 'settings');
  const { fsyncSync } = fs;
  const flushed = [];
  let refusal;
  t.mock.method(fs, 'fsyncSync', (fd) => {
    if (fs.fstatSync(fd).isDirectory()) {
      assert.equal(fs.readFileSync(file, 'utf8'), refusal);
      throw Object.assign(new Error('folder flush refused'), { code: refusal });
    }
    fsyncSync(fd);
    flushed.push(refusal);
  });
  const errors = ['EINVAL', 'ENOTSUP', 'EPERM', 'EISDIR'];
  for (refusal of errors) {
    writeFileAtomic(file, refusal, { flush: true });
    assert.equal(fs.readFileSync(file, 'utf8'), refusal);
  }
  assert.deepEqual(flushed, errors);
});

test('a linked state folder releases its locks and retires each stored job once', async (t) => {
  const dir = tempDir();
  const linked = path.join(dir, 'state');
  const target = tempDir();
  fs.symlinkSync(target, linked, 'junction');
  let saves = 0;
  const server = await stubServer({
    '/memory/add': () => {
      saves++;
      return { body: { success: true, outcome: { added: 1 } } };
    },
  });
  t.after(() => server.close());
  const state = path.join(linked, 'new', 'queue-owner');
  const settings = await testSettings(server.url, state, {}, { HOME: dir, USERPROFILE: dir });
  const lock = path.join(linked, 'turn.lock');
  for (let i = 0; i < 3; i++) {
    const handle = tryLock(lock);
    assert.ok(handle);
    releaseLock(handle);
    assert.deepEqual(fs.readdirSync(target), []);
  }
  const log = memoryLog();
  const queue = new DiskQueue(settings, log);
  queue.enqueue(buildJobs(settings, 'test:S', 1, 1, [
    { role: 'user', content: 'I cycle to work.', timestamp: 1_763_500_000_000 },
  ]));
  assert.equal(await runFlusher(settings, log, { maxLifetimeMs: 5000 }), 'empty');
  assert.equal(queue.entries().length, 0);
  assert.equal(saves, 1);
  assert.ok(fs.lstatSync(linked).isSymbolicLink());
});

test('a disk check leaves no probe and counts a linked queue only once', () => {
  const home = tempDir();
  const linked = path.join(home, 'state');
  const target = tempDir();
  fs.symlinkSync(target, linked, 'junction');
  const env = { HOME: home, USERPROFILE: home, QUOTEMEM_STATE_DIR: linked };
  assert.equal(diskProblem(null, linked, env), null);
  assert.deepEqual(fs.readdirSync(target), []);
  fs.mkdirSync(path.join(target, 'queue'));
  const job = { body: { messages: [{}] }, created: Date.now() - 600_000 };
  fs.writeFileSync(path.join(target, 'queue', 'one.json'), JSON.stringify(job));
  assert.match(queuedLine(target, env), /^1 part /);
  assert.ok(fs.lstatSync(linked).isSymbolicLink());
});

test('deletion verifies the name, accepts absence and never removes a replacement', () => {
  const file = path.join(tempDir(), '\u7528\u6237.json');
  fs.writeFileSync(file, 'first');
  assert.throws(() => removeFile(file, { unlink() {} }), { code: 'EIO', path: file });
  const replace = () => {
    fs.renameSync(file, file + '.old');
    fs.writeFileSync(file, 'second', { flag: 'wx' });
  };
  assert.throws(() => removeFile(file, { unlink: replace }), { code: 'EIO', path: file });
  assert.equal(fs.readFileSync(file, 'utf8'), 'second');
  removeFile(file);
  removeFile(file);
  assert.equal(fs.existsSync(file), false);
});

test('an empty folder that stays is reported and a nonempty one is protected', (t) => {
  const dir = tempDir();
  const file = path.join(dir, 'other');
  fs.writeFileSync(file, '');
  assert.throws(() => removeDirectory(dir));
  assert.ok(fs.existsSync(file));
  removeFile(file);
  t.mock.method(fs, 'rmdirSync', () => {});
  assert.throws(() => removeDirectory(dir), { path: dir, code: 'EIO' });
});

test('private trees stop at a link, including a dangling link', () => {
  const outside = tempDir();
  const root = tempDir();
  const file = path.join(outside, 'keep');
  fs.writeFileSync(file, 'kept');
  const link = path.join(root, 'link');
  fs.symlinkSync(outside, link, 'junction');
  assert.throws(() => removeFile(path.join(link, 'keep')), { code: 'ELOOP' });
  if (process.platform !== 'win32') {
    const missing = path.join(root, 'missing');
    fs.symlinkSync(path.join(outside, 'missing'), missing);
    assert.throws(() => removeFile(missing, { unlink() {} }), { path: missing });
  }
  removeTree(root);
  removeTree(root);
  assert.equal(fs.existsSync(root), false);
  assert.equal(fs.readFileSync(file, 'utf8'), 'kept');
});

test('a trailing separator does not turn a directory link into a tree', () => {
  const outside = tempDir();
  const link = path.join(tempDir(), 'link');
  fs.symlinkSync(outside, link, 'junction');
  removeTree(link + path.sep);
  assert.ok(!fs.existsSync(link));
  assert.ok(fs.existsSync(outside));
});
