import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import { test } from 'node:test';

import { DiskQueue, jobKey } from '../diskqueue.mjs';
import { requestKey } from '../forget.mjs';
import { DOWN_URL, memoryLog, tempDir, testSettings } from './helpers.mjs';

const queueAt = async () => new DiskQueue(await testSettings(DOWN_URL, tempDir()), memoryLog());
const rows = (q) => q.entries().map(({ file }) => JSON.parse(fs.readFileSync(file, 'utf8')));

test('a restarted sender orders a forget after a save across clock rollback', async () => {
  const queue = await queueAt();
  const { stateDir, userId, url } = queue.settings;
  const add = { request_id: 'one', body: { user_id: userId, messages: [
    { role: 'user', content: 'Vivo en Madrid.', timestamp: 100 },
  ] } };
  const forget = { kind: 'forget', request_id: 'two',
    body: { user_id: userId, statement: 'Madrid' } };
  const child = (job, time) => execFileSync(process.execPath, ['--input-type=module', '-e', `
    import { DiskQueue } from ${JSON.stringify(new URL('../diskqueue.mjs', import.meta.url))};
    const q = new DiskQueue(${JSON.stringify({ stateDir, userId, url })}, console);
    Date.now = () => ${time};
    q.enqueue([{ ...${JSON.stringify(job)}, created: Date.now() }]);
  `]);
  const now = Date.now();
  child(add, now);
  child(forget, now - 3600_000);
  child(add, now + 3600_000);
  assert.deepEqual(rows(queue).map(job => job.request_id), ['one', 'two']);
  assert.equal(queue.newestPendingForget(), now - 3600_000);
  assert.deepEqual(rows(queue)[0].body, add.body);
  assert.equal(queue.entries()[0].key, jobKey(queue.owner, 'one'));
});

test('read replacement preserves service order before the next save across restart', async () => {
  const q = await queueAt();
  const save = (id) => ({ request_id: id, created: Date.now(),
    body: { user_id: q.settings.userId, messages: [] } });
  q.enqueue([save('read'), save('later')]);
  const [read] = q.entries();
  const replaces = { number: read.number, job: rows(q)[0] };
  const children = ['Lille', 'Oslo', 'Madrid', 'Paris']
    .sort((a, b) => jobKey(q.owner, b).localeCompare(jobKey(q.owner, a))).map(save);
  q.enqueue(children.slice(0, 2), { replaces });
  const next = new DiskQueue(q.settings, memoryLog());
  assert.equal(next.enqueue(children, { replaces }), 2);
  fs.unlinkSync(read.file);
  assert.deepEqual(rows(next).map(job => job.request_id),
    [...children.map(job => job.request_id), 'later']);
});

for (const delta of [0, -1000, 1000]) {
  test('a newer forget retires earlier quoted details at clock change ' + delta, async (t) => {
    const q = await queueAt();
    let now = Date.now();
    t.mock.method(Date, 'now', () => now);
    const still = [{ key: 'a', statement: 'J’habite à Lille.' }];
    const row = { status: 'forgotten', forgotten: 1, still };
    q.writeResult('old', row);
    assert.deepEqual(q.result('old').still, still);
    now += delta;
    await q.addChatForgets([{ status: 'forgotten', forgotten: 1 }]);
    assert.equal((await q.takeChatForgets()).length, 1);
    assert.equal(new DiskQueue(q.settings, memoryLog()).result('old').still, undefined);
    assert.equal(q.result('old').forgotten, 1);
    q.writeResult('fresh', row);
    assert.deepEqual(q.result('fresh').still, still);
  });
}

for (const [memories, sentences] of [[2, 0], [1, 1], [1, 0]]) {
  test('a shared forget reports counts of ' + memories + ' and ' + sentences,
    async (t) => {
      const q = await queueAt();
      const created = Date.now();
      t.mock.method(Date, 'now', () => created);
      const key = requestKey('mon adresse');
      const still = [{ key: 'y', statement: 'Mon adresse est à Lille.' }];
      const receipt = { status: 'forgotten', created, forgotten: 1, key, still, stillMore: 1 };
      const report = { status: 'forgotten', forgotten: memories, withheld: sentences,
        bundled: 0, earlier: true, key };
      const more = memories > 1 || sentences > 0;
      const check = (queue, id, quoted) => {
        const result = queue.result(id);
        assert.equal(result.forgotten, 1);
        assert.deepEqual(result.still, quoted ? still : undefined);
        assert.equal(result.stillMore, quoted ? 1 : undefined);
      };
      assert.equal(q.writeResult('old', receipt), null);
      assert.equal(await q.addChatForgets([report]), null);
      const restart = new DiskQueue(q.settings, memoryLog());
      check(restart, 'old', !more);
      assert.deepEqual(await restart.takeChatForgets(() => false), []);
      check(restart, 'old', !more);
      const extra = await restart.takeChatForgets();
      assert.deepEqual(extra.map(x => [x.forgotten, x.withheld]),
        more ? [[memories - 1, sentences]] : []);
      check(q, 'old', !more);
      assert.equal(restart.writeResult('fresh', receipt), null);
      await q.addChatForgets([{ ...report, forgotten: 1, withheld: 0 }]);
      assert.deepEqual(await q.takeChatForgets(), []);
      check(q, 'fresh', true);
    });
}

test('a new receipt with the same total survives a pending notice', async (t) => {
  const q = await queueAt();
  const created = Date.now();
  t.mock.method(Date, 'now', () => created);
  const key = requestKey('my city');
  const still = [{ key: 's', statement: 'I live in Bristol.' }];
  const receipt = { status: 'forgotten', created, forgotten: 1, key };
  const report = { status: 'forgotten', key, earlier: true, forgotten: 2, withheld: 0 };
  q.writeResult('old', receipt);
  await q.addChatForgets([report]);
  q.writeResult('new', { ...receipt, forgotten: 2, still });
  await q.addChatForgets([report]);
  assert.deepEqual(q.result('new').still, still);
  assert.deepEqual((await q.takeChatForgets()).map(row => row.forgotten), [1]);
  assert.deepEqual(q.result('new').still, still);
});

for (const consumed of [false, true]) {
  test('repeated cumulative counts preserve newer words, consumed=' + consumed, async () => {
    const q = await queueAt();
    const key = requestKey('mi ciudad');
    const still = [{ key: 's', statement: 'Vivo en Sevilla.' }];
    const receipt = { status: 'forgotten', created: Date.now(), forgotten: 1, key };
    const report = { ...receipt, earlier: true, forgotten: 2, withheld: 0, bundled: 0 };
    q.writeResult('old', receipt);
    await q.addChatForgets([report]);
    if (consumed) assert.equal((await q.takeChatForgets()).length, 1);
    q.writeResult('other', { ...receipt, key: requestKey('mi calle'), still });
    await q.addChatForgets([report]);
    assert.deepEqual(q.result('other').still, still);
    assert.equal((await q.takeChatForgets()).length, consumed ? 0 : 1);
    assert.deepEqual(q.result('other').still, still);
  });
}

test('a shared forget retires quotes again when its cumulative count grows', async () => {
  const q = await queueAt();
  const key = requestKey('my old home');
  const receipt = { status: 'forgotten', created: Date.now(), forgotten: 1, key };
  const report = { ...receipt, earlier: true, forgotten: 2, withheld: 0, bundled: 0 };
  q.writeResult('old', receipt);
  await q.addChatForgets([report, report]);
  q.writeResult('other', { ...receipt, key: requestKey('my move'),
    still: [{ key: 's', statement: 'I lived in York.' }] });
  await q.addChatForgets([{ ...report, forgotten: 3 }]);
  assert.deepEqual((await q.takeChatForgets()).map(row => row.forgotten), [1, 1]);
  assert.equal(q.result('other').still, undefined);
});

test('a later question wins after rollback only in its own chat', async (t) => {
  const q = await queueAt();
  let now = Date.now();
  t.mock.method(Date, 'now', () => now);
  const ask = (reference, session) => ({ status: 'choose', session, reference });
  await q.addChatForgets([ask('a', 'one'), ask('b', 'two')]);
  now -= 1000;
  await q.addChatForgets([ask('new', 'one')]);
  assert.equal(q.takeChoice('one').reference, 'new');
  assert.equal(q.takeChoice('one'), null);
  assert.equal(q.takeChoice('two').reference, 'b');
});

test('two identical requests made together each get their own additional count', async (t) => {
  const q = await queueAt();
  const now = Date.now();
  t.mock.method(Date, 'now', () => now);
  const key = requestKey('my house');
  for (const id of ['one', 'two']) {
    q.writeResult(id, { status: 'forgotten', forgotten: 1, created: now, key });
    await q.addChatForgets([{ status: 'forgotten', forgotten: 2, withheld: 0,
      bundled: 0, earlier: true, key }]);
    assert.deepEqual((await q.takeChatForgets()).map(item => item.forgotten), [1]);
    assert.deepEqual(await q.takeChatForgets(), []);
  }
});

test('children keep the full position of a queued read across an upgrade', async () => {
  const q = await queueAt();
  const add = id => ({ request_id: id, created: Date.now(),
    body: { user_id: q.settings.userId, messages: [] } });
  const children = ['Berlin', 'Nantes', 'Lima'].sort(
    (a, b) => jobKey(q.owner, b).localeCompare(jobKey(q.owner, a))).map(add);
  fs.mkdirSync(q.dir, { recursive: true, mode: 0o700 });
  const previous = (id, index) => {
    const number = '001798000000000-718-' + String(index).padStart(6, '0');
    const key = jobKey(q.owner, id);
    const file = q.dir + '/' + number + '-' + q.owner + '-' + key + '.json';
    const job = { ...add(id), key, version: 1 };
    fs.writeFileSync(file, JSON.stringify(job), { mode: 0o600 });
    return { number, file, job };
  };
  previous('first', 8);
  const read = previous('read', 9);
  previous('next', 10);
  q.enqueue(children.slice(0, 2), { replaces: read });
  const restart = new DiskQueue(q.settings, memoryLog());
  assert.equal(restart.enqueue(children, { replaces: read }), 1);
  fs.unlinkSync(read.file);
  restart.enqueue([add('new')]);
  assert.deepEqual(rows(restart).map(job => job.request_id),
    ['first', ...children.map(job => job.request_id), 'next', 'new']);
});
