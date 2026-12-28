// When the service cannot check old messages, the plugin applies the ranges
// it kept from the service's earlier answers, and never keeps the text.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { requestHistory, checkHistoryAhead } from '../history.mjs';
import { GENERATION_HEADER, KEEP_MS, KEPT_FILE, MAX_ENTRIES, WAITING_DIR, dropKeptEverywhere, keepRanges, keptRanges, noteGeneration } from '../history-kept.mjs';
import { HookMemory } from '../hooks.mjs';
import { postJson } from '../http.mjs';
import { releaseLock, tryLock, writeFileAtomic } from '../lock.mjs';
import {
  HANG_MS, barrier, memoryLog, pollClock, stubServer, tempDir, testSettings, waitFor,
} from './helpers.mjs';

const SECRET = 'Nimbus';
const OLD = [
  { role: 'user', content: 'Nimbus is my cat and she sleeps on the piano.' },
  { role: 'assistant', content: [{ type: 'text', text: 'Nimbus, noted.' }] },
  { role: 'assistant', content: 'The weather is mild.' },
];
const TURN = [...OLD, { role: 'user', content: 'Continue' }];
const MASKED = ['██████ is my cat and she sleeps on the piano.', '██████, noted.', 'The weather is mild.'];
const ranges = (texts) => texts.map((text) => (text.startsWith(SECRET) ? [[0, 6]] : []));
const A = 'gen-aaaaaaaa';
const B = 'gen-bbbbbbbb';

const open = [];
after(async () => { await Promise.all(open.map((stub) => stub.close())); });

/** A service whose behaviour a test switches: 'ok', 'slow', 'late', 'cut', 503 or 401. */
async function service(state = { mode: 'ok', generation: A }) {
  const stub = await stubServer({
    '/agent/history': async (body) => {
      if (typeof state.mode === 'number') return { status: state.mode, body: { code: 'refused' } };
      // 'cut': the check ran out of time before it found anything, and says so.
      const found = state.mode === 'cut' ? body.texts.map(() => []) : ranges(body.texts);
      const answer = { body: { ranges: found, ...(state.generation ? { generation: state.generation } : {}),
                               ...(state.mode === 'cut' ? { complete: false } : {}) } };
      if (state.mode === 'slow') return new Promise(() => {});
      if (state.mode === 'late') await state.gate.ready;
      return answer;
    },
    // Any route that completes a forget carries the id after it (here a tagged Add).
    '/memory/add': () => ({ body: { success: true }, headers: { [GENERATION_HEADER]: state.generation } }),
  });
  open.push(stub);
  return { stub, state };
}

const hidden = (out) => [out[0].content, out[1].content[0].text, out[2].content];
const kept = (settings) => JSON.parse(fs.readFileSync(path.join(settings.stateDir, KEPT_FILE), 'utf8'));
const userOf = (settings) => Object.values(kept(settings).users)[0];
const logOf = (settings) => { try { return fs.readFileSync(path.join(settings.stateDir, 'quotemem.log'), 'utf8'); } catch { return ''; } };
const waitingIn = (settings) => { try { return fs.readdirSync(path.join(settings.stateDir, WAITING_DIR)); } catch { return []; } };
const plain = (extra = {}) => ({ token: 'token-for-the-kept-ranges-tests', stateDir: tempDir(), userId: 'quei', ...extra });

function everyFile(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...everyFile(file));
    else out.push(file);
  }
  return out;
}

test('a slow, failing or absent service leaves the last answered ranges in force', async () => {
  const { stub, state } = await service();
  const settings = await testSettings(stub.url, tempDir());
  const good = await requestHistory(settings, TURN);
  assert.deepEqual(hidden(good), MASKED);
  assert.equal(stub.of('/agent/history').length, 1);

  for (const mode of ['slow', 503]) {
    state.mode = mode;
    const out = await requestHistory(settings, TURN);
    assert.deepEqual(hidden(out), MASKED, String(mode));
    assert.equal(out[3].content, 'Continue');
    assert.equal(TURN[0].content, OLD[0].content);
  }
  await stub.close();
  assert.deepEqual(hidden(await requestHistory(settings, TURN)), MASKED);
  // Every old message was covered by an answer of the current generation: nothing to tell.
  assert.equal(userOf(settings).notice, undefined);
  assert.doesNotMatch(logOf(settings), /unchecked/);
});

test('a message never answered for goes as it is; the user hears of each message once, with the real cause', async () => {
  const { stub, state } = await service();
  const settings = await testSettings(stub.url, tempDir());
  await requestHistory(settings, TURN);
  state.mode = 401;
  const grown = [...OLD, { role: 'assistant', content: 'Nimbus chased a moth.' }, TURN[3]];
  // The same unchecked message in three requests is one message.
  for (let i = 0; i < 3; i++) {
    const out = await requestHistory(settings, grown);
    assert.deepEqual(hidden(out), MASKED);
    assert.equal(out[3].content, 'Nimbus chased a moth.');
  }
  // A changed message has another digest: its old ranges are never applied to it.
  const edited = [{ role: 'user', content: 'My cat Nimbus sleeps on the piano.' }, ...OLD.slice(1), TURN[3]];
  const other = await requestHistory(settings, edited);
  assert.equal(other[0].content, 'My cat Nimbus sleeps on the piano.');
  assert.equal(other[1].content[0].text, '██████, noted.');
  const log = logOf(settings);
  assert.match(log, /http_401.*"count":1,"stale":0,"held":3/);
  assert.equal(log.split('\n').filter((line) => line.includes('unchecked')).length, 4);
  assert.doesNotMatch(log, /Nimbus|moth|piano/);
  assert.equal(userOf(settings).notice.unchecked.length, 2);

  const memory = new HookMemory({ settings: { ...settings, recall: 'off', forget: 'off' }, log: memoryLog(), host: 'opencode', env: {} });
  const first = await memory.prompt({ session: 's', turn: 't1', text: 'Hello again' });
  assert.match(first.context, /\[QuoteMem\] Tell the user once in their language: .*refused the check \(HTTP 401\), so 2 earlier message\(s\) went to the model without a check/);
  assert.doesNotMatch(first.context, /did not answer in time|in this chat|Nimbus/);
  const second = await memory.prompt({ session: 's', turn: 't2', text: 'And again' });
  assert.doesNotMatch(second.context ?? '', /without a check/);

  // A service that is too slow is the one case called "did not answer in time".
  state.mode = 'slow';
  await requestHistory(settings, [{ role: 'user', content: 'Another chat.' }, TURN[3]]);
  const third = await memory.prompt({ session: 's', turn: 't3', text: 'Once more' });
  assert.match(third.context, /did not answer in time, so 1 earlier message\(s\) went/);
  await stub.close();
});

test('while the service is away a chat is told of once, however it grows; an answered check begins anew', async () => {
  const { stub, state } = await service({ mode: 503, generation: A });
  const settings = await testSettings(stub.url, tempDir());
  const memory = new HookMemory({ settings: { ...settings, recall: 'off', forget: 'off' }, log: memoryLog(), host: 'opencode', env: {} });
  let turn = 0;
  // One turn as a program sends it: the user's prompt, then a model request with all that was said before.
  const says = async (chat) => {
    turn += 1;
    const { context } = await memory.prompt({ session: chat[0].content, turn: `t${turn}`, text: `Message ${turn}` });
    chat.push({ role: 'user', content: `Message ${turn}` });
    await requestHistory(settings, chat);
    chat.push({ role: 'assistant', content: `Answer ${turn}` });
    return /without a check/.test(context ?? '');
  };
  const one = [{ role: 'user', content: 'Chat one' }];
  const told = [];
  for (let i = 0; i < 6; i++) told.push(await says(one));
  assert.deepEqual(told, [false, true, false, false, false, false]);
  // Another chat is told of, and the first one stays told, also when both go on.
  const two = [{ role: 'user', content: 'Chat two' }];
  assert.deepEqual([await says(two), await says(two), await says(two), await says(one), await says(two)],
    [false, true, false, false, false]);
  // The service answers for the first chat and is away again: that is told of once more.
  state.mode = 'ok';
  assert.equal(await says(one), false);
  assert.equal(userOf(settings).told.keys.length > 0, true);
  state.mode = 503;
  assert.deepEqual([await says(one), await says(one), await says(one)], [false, true, false]);
  state.mode = 'ok';
  await says(one);
  await says(two);
  assert.equal(userOf(settings).told, undefined, 'nothing is kept once every chat was checked');
  await stub.close();
});

test('a forget between checks marks the kept ranges, and the next answer renews them', async () => {
  const { stub, state } = await service();
  const settings = await testSettings(stub.url, tempDir());
  await requestHistory(settings, TURN);
  assert.equal(userOf(settings).generation, A);
  assert.ok(Object.values(userOf(settings).entries).every((entry) => entry.g === A));

  // The forget completes through the plugin's own client: its answer carries the new id.
  state.generation = B;
  const done = await postJson(settings, '/memory/add', { user_id: 'quei', messages: [] }, AbortSignal.timeout(2000));
  assert.equal(done.status, 200);
  assert.equal(userOf(settings).generation, B);
  assert.ok(Object.values(userOf(settings).entries).every((entry) => entry.g === A));

  state.mode = 503;
  const out = await requestHistory(settings, TURN);
  assert.equal(out[0].content, MASKED[0]);
  assert.match(logOf(settings), /"count":0,"stale":3,"held":3/);
  assert.equal(userOf(settings).notice.stale.length, 3);

  state.mode = 'ok';
  await requestHistory(settings, TURN);
  assert.ok(Object.values(userOf(settings).entries).every((entry) => entry.g === B));
  state.mode = 503;
  const lines = logOf(settings).split('\n').length;
  await requestHistory(settings, TURN);
  assert.equal(logOf(settings).split('\n').length, lines, 'renewed ranges are current again');
  await stub.close();
});

test('M3: an answer to a request sent before a forget never makes old ranges '
  + 'current', async (t) => {
  const { stub, state } = await service();
  const settings = await testSettings(stub.url, tempDir());
  await requestHistory(settings, TURN);
  // The check is under way when the forget completes: its answer still says A.
  state.mode = 'late';
  state.gate = barrier(t);
  const timer = setTimeout;
  t.mock.method(globalThis, 'setTimeout', (wake, ms, ...args) =>
    timer(wake, ms === 200 ? HANG_MS : ms, ...args));
  const under = requestHistory(settings, TURN);
  await waitFor(() => stub.of('/agent/history').length === 2, HANG_MS, 'the check in flight');
  state.generation = B;
  await postJson(settings, '/memory/add', { user_id: 'quei', messages: [] }, AbortSignal.timeout(2000));
  state.generation = A;
  state.gate.release();
  assert.deepEqual(hidden(await under), MASKED);
  assert.equal(stub.of('/agent/history').length, 2);
  assert.equal(userOf(settings).generation, B, 'the late answer did not set the generation back');
  assert.ok(Object.values(userOf(settings).entries).every((entry) => entry.g === A));
  state.mode = 503;
  await requestHistory(settings, TURN);
  assert.match(logOf(settings), /"count":0,"stale":3,"held":3/);

  // Without any header: an id that was already replaced is late whenever it arrives,
  // and can only add to what is kept.
  const own = plain();
  const texts = ['Nimbus is here', 'plain'];
  await keepRanges(own, texts, [[[0, 6]], []], { generation: A });
  await keepRanges(own, texts, [[[0, 6], [10, 14]], []], { generation: B });
  await keepRanges(own, texts, [[[0, 3]], []], { generation: A, started: Date.now() + 1000 });
  assert.equal(userOf(own).generation, B);
  assert.deepEqual(keptRanges(own, texts).ranges[0], [[0, 6], [10, 14]]);
  assert.equal(keptRanges(own, texts).stale, 0);
});

test('M3: two processes writing at once lose no entry and no forget', async () => {
  const settings = plain();
  const module = pathToFileURL(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'history-kept.mjs')).href;
  const code = `
    const { keepRanges, noteGeneration } = await import(${JSON.stringify(module)});
    const settings = JSON.parse(process.env.KEPT_SETTINGS);
    const name = process.env.KEPT_NAME;
    for (let i = 0; i < 300; i++) {
      await keepRanges(settings, [name + ' text ' + i], [[[0, 1]]], { generation: 'gen-aaaaaaaa' });
      if (i === 150 && name === 'one') await noteGeneration(settings, 'gen-bbbbbbbb');
    }`;
  const run = (name) => new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['--input-type=module', '-e', code], {
      env: { ...process.env, KEPT_SETTINGS: JSON.stringify(settings), KEPT_NAME: name }, stdio: ['ignore', 'ignore', 'pipe'] });
    let errors = '';
    child.stderr.on('data', (chunk) => { errors += chunk; });
    child.once('close', (status) => (status === 0 ? resolve() : reject(new Error(errors))));
  });
  await Promise.all([run('one'), run('two')]);
  // Read as the plugin reads it, and in the file itself: every change of both
  // processes is there, whether it got the lock or had to wait for a later holder.
  const every = ['one', 'two'].flatMap((name) => Array.from({ length: 300 }, (_, i) => `${name} text ${i}`));
  assert.equal(keptRanges(settings, every).held, 600);
  assert.deepEqual(waitingIn(settings), [], 'each process folded what it had left waiting before it ended');
  const user = userOf(settings);
  assert.equal(Object.keys(user.entries).length, 600);
  assert.equal(user.generation, B, 'the forget noted in the middle survived every later write');
  assert.ok(user.past.includes(A));
  assert.deepEqual(fs.readdirSync(settings.stateDir).filter((name) => name.endsWith('.lock') || name.endsWith('.tmp')), []);
});

test('M2: a check cut short never takes away what an earlier answer gave, under any generation', async () => {
  const { stub, state } = await service();
  const settings = await testSettings(stub.url, tempDir());
  await requestHistory(settings, TURN);
  const before = JSON.stringify(Object.values(userOf(settings).entries).map((entry) => entry.r));
  // Under load the service answers in time but unfinished: the request is
  // still masked from what it said of the same texts a moment ago.
  state.mode = 'cut';
  assert.deepEqual(hidden(await requestHistory(settings, TURN)), MASKED);
  assert.equal(JSON.stringify(Object.values(userOf(settings).entries).map((entry) => entry.r)), before);
  assert.ok(Object.values(userOf(settings).entries).every((entry) => entry.p === undefined));

  // The same with a NEW generation: the shorter answer does not replace the fuller ranges.
  state.generation = B;
  assert.deepEqual(hidden(await requestHistory(settings, TURN)), MASKED);
  const entries = Object.values(userOf(settings).entries);
  assert.equal(JSON.stringify(entries.map((entry) => entry.r)), before);
  assert.ok(entries.every((entry) => entry.g === B && entry.p === 1), 'kept, but not as the full word of generation B');
  state.mode = 503;
  assert.deepEqual(hidden(await requestHistory(settings, TURN)), MASKED);
  assert.match(logOf(settings), /"count":0,"stale":3,"held":3/);

  // An unfinished answer alone is kept as such; the next complete one makes it authoritative.
  const fresh = await testSettings(stub.url, tempDir());
  state.mode = 'cut';
  assert.equal((await requestHistory(fresh, TURN))[0].content, OLD[0].content);
  assert.ok(Object.values(userOf(fresh).entries).every((entry) => entry.p === 1));
  state.mode = 'ok';
  assert.equal((await requestHistory(fresh, TURN))[0].content, MASKED[0]);
  assert.ok(Object.values(userOf(fresh).entries).every((entry) => entry.p === undefined));
  await stub.close();
});

test('M1: room is made from unused and empty entries, never from a mask still in use', async () => {
  const t0 = 1_800_000_000_000;
  const hour = 3600 * 1000;
  const flood = async (settings, count, spans, at, always = []) => {
    for (let from = 0; from < count; from += 300) {
      const texts = Array.from({ length: Math.min(300, count - from) }, (_, i) => `other text ${from + i}`);
      await keepRanges(settings, [...always, ...texts], [...always.map(() => [[0, 6]]), ...texts.map(() => spans)], { generation: A, now: at });
    }
  };
  // Texts with nothing to mask leave first, however new they are.
  const empties = plain();
  await keepRanges(empties, ['Nimbus used once'], [[[0, 6]]], { generation: A, now: t0 });
  await flood(empties, MAX_ENTRIES + 100, [], t0 + hour);
  assert.equal(Object.keys(userOf(empties).entries).length, MAX_ENTRIES);
  assert.deepEqual(keptRanges(empties, ['Nimbus used once']).ranges, [[[0, 6]]]);

  // Among masks, the one used least recently leaves; a use refreshes an entry.
  const used = plain();
  await keepRanges(used, ['Nimbus in use', 'Nimbus idle'], [[[0, 6]], [[0, 6]]], { generation: A, now: t0 });
  await keepRanges(used, ['Nimbus in use'], [[[0, 6]]], { generation: A, now: t0 + hour });
  await flood(used, MAX_ENTRIES - 1, [[0, 1]], t0 + 2 * hour);
  assert.equal(Object.keys(userOf(used).entries).length, MAX_ENTRIES);
  assert.equal(keptRanges(used, ['Nimbus idle']).unchecked, 1);
  assert.deepEqual(keptRanges(used, ['Nimbus in use']).ranges, [[[0, 6]]]);

  // A text of the request at hand is never dropped, even among thousands of newer masks.
  const current = plain();
  await flood(current, MAX_ENTRIES + 400, [[0, 1]], t0, ['Nimbus on every request']);
  assert.deepEqual(keptRanges(current, ['Nimbus on every request']).ranges, [[[0, 6]]]);
  assert.equal(Object.keys(userOf(current).entries).length, MAX_ENTRIES);
});

test('L1: ranges are stored joined, and one malformed text does not unmask the others', async () => {
  const stub = await stubServer({ '/agent/history': (body) => ({ body: { generation: A, ranges: body.texts.map((text) => (
    text.startsWith('Nimbus is') ? [[3, 6], [0, 4]] : text.startsWith('Nimbus,') ? [[0, 999]] : [])) } }) });
  open.push(stub);
  const settings = await testSettings(stub.url, tempDir());
  const out = await requestHistory(settings, TURN);
  assert.deepEqual(hidden(out), [MASKED[0], 'Nimbus, noted.', 'The weather is mild.']);
  const stored = Object.values(userOf(settings).entries).map((entry) => JSON.stringify(entry.r)).sort();
  assert.deepEqual(stored, ['[[0,6]]', '[]']);
  assert.match(logOf(settings), /answer_part.*"count":1/);
  assert.equal(userOf(settings).notice.unchecked.length, 1);
  await stub.close();
});

test('L3: unused entries expire, and the users of an earlier token are dropped', async () => {
  const t0 = 1_800_000_000_000;
  const day = 24 * 3600 * 1000;
  const first = plain();
  await keepRanges(first, ['Nimbus early'], [[[0, 6]]], { generation: A, now: t0 });
  await keepRanges(first, ['Nimbus a week on'], [[[0, 6]]], { generation: A, now: t0 + 7 * day });
  assert.equal(Object.keys(userOf(first).entries).length, 2);
  await keepRanges(first, ['Nimbus later'], [[[0, 6]]], { generation: A, now: t0 + KEEP_MS + day });
  assert.equal(keptRanges(first, ['Nimbus early']).unchecked, 1);
  assert.equal(keptRanges(first, ['Nimbus a week on']).held, 1);

  // The service got a new token: the old token's user can never be matched again.
  const renewed = { ...first, token: 'another-token-after-a-fresh-setup' };
  await keepRanges(renewed, ['Nimbus again'], [[[0, 6]]], { generation: A, now: t0 + KEEP_MS + 2 * day });
  assert.equal(Object.keys(kept(first).users).length, 2);
  await keepRanges(renewed, ['Nimbus again'], [[[0, 6], [8, 9]]], { generation: A, now: t0 + 3 * KEEP_MS });
  assert.equal(Object.keys(kept(first).users).length, 1);
  assert.equal(keptRanges(renewed, ['Nimbus again']).held, 1);
});

test('a damaged entry in the file costs its own text only, and is told', async () => {
  const { stub, state } = await service();
  const settings = await testSettings(stub.url, tempDir());
  await requestHistory(settings, TURN);
  const data = kept(settings);
  const entries = Object.values(data.users)[0].entries;
  const masks = Object.values(entries).filter((entry) => entry.r.length > 0);
  assert.equal(masks.length, 2);
  // One entry now reaches beyond its text ('Nimbus, noted.'), the other overlaps itself.
  const short = masks.find((entry, i) => i === 1);
  short.r = [[0, 999]];
  masks[0].r = [[3, 6], [0, 4]];
  writeFileAtomic(path.join(settings.stateDir, KEPT_FILE), JSON.stringify(data));
  state.mode = 503;
  const out = await requestHistory(settings, TURN);
  const texts = hidden(out);
  assert.equal(texts.filter((text) => text.includes('██████')).length, 1, 'the other mask still applies');
  assert.equal(texts.filter((text) => text.includes(SECRET)).length, 1);
  assert.equal(texts[2], 'The weather is mild.');
  assert.match(logOf(settings), /http_503.*"count":1,"stale":0,"held":2/);
  assert.equal(userOf(settings).notice.unchecked.length, 1);
  await stub.close();
});

test('a change that cannot get the lock waits for the next holder: nothing is '
  + 'lost, nothing is late', async (t) => {
  const settings = plain();
  const texts = ['Nimbus is here again', 'plain'];
  const C = 'gen-cccccccc';
  await keepRanges(settings, texts, [[[0, 6], [15, 20]], []], { generation: A });
  const file = path.join(settings.stateDir, KEPT_FILE);
  const before = fs.readFileSync(file, 'utf8');
  const others = Array.from({ length: 40 }, (_, i) => `waiting text ${i}`);
  const held = tryLock(path.join(settings.stateDir, 'history-ranges.lock'), { staleMs: 60_000 });
  assert.ok(held);
  pollClock(t);
  const started = Date.now();
  try {
    // An unfinished answer under a new generation, while another hook holds the lock:
    // it comes back joined with what is kept, after the bounded wait.
    const cut = await keepRanges(settings, texts, [[[0, 3]], []], { generation: B, complete: false });
    assert.ok(Date.now() - started >= 400, 'the lock stayed held through the wait');
    assert.deepEqual(cut.ranges, [[[0, 6], [15, 20]], []]);
    // Forty more answers that never get the lock, then a forget.
    for (const text of others) {
      assert.deepEqual((await keepRanges(settings, [text], [[[0, 7]]], { generation: B, lockMs: 5 })).ranges, [[[0, 7]]]);
    }
    const noted = Date.now();
    await noteGeneration(settings, C);
    assert.ok(Date.now() - noted >= 300, 'the note waited for the lock');

    // Nothing was written to the file without the lock, and nothing was dropped:
    // each change is a record of its own, holding no text, and already counts.
    assert.equal(fs.readFileSync(file, 'utf8'), before);
    const waiting = waitingIn(settings);
    assert.equal(waiting.length, 42);
    for (const name of waiting) {
      const bytes = fs.readFileSync(path.join(settings.stateDir, WAITING_DIR, name), 'utf8');
      assert.doesNotMatch(bytes, /Nimbus|waiting text|plain|quei/);
    }
    const seen = keptRanges(settings, [...texts, ...others]);
    assert.deepEqual([seen.held, seen.unchecked, seen.stale], [42, 0, 42]);
    assert.deepEqual(seen.ranges[0], [[0, 6], [15, 20]]);
  } finally {
    releaseLock(held);
  }
  // The next holder folds them all into the file.
  await keepRanges(settings, ['one more'], [[]], { generation: C });
  assert.deepEqual(waitingIn(settings), []);
  const user = userOf(settings);
  assert.equal(Object.keys(user.entries).length, 43);
  assert.equal(user.generation, C);
  assert.deepEqual(user.past, [A, B]);
  assert.ok(user.forgetAt >= started);
  assert.equal(keptRanges(settings, [...texts, ...others]).stale, 42);
});

test('uninstall and the deletion of a user remove what is kept in every state folder, never a lock', async () => {
  const home = tempDir();
  const folders = ['opencode', 'openclaw'].map((name) => path.join(home, '.quotemem', name));
  const lock = path.join(folders[0], 'history-ranges.lock');
  for (const stateDir of folders) {
    fs.mkdirSync(path.join(stateDir, 'sessions'), { recursive: true });
    const settings = plain({ stateDir });
    await keepRanges(settings, ['Nimbus kept'], [[[0, 6]]], { generation: A });
  }
  const held = tryLock(lock, { staleMs: 60_000 });
  await keepRanges(plain({ stateDir: folders[0] }), ['Nimbus waiting'], [[[0, 6]]], { generation: A, lockMs: 5 });
  assert.equal(fs.readdirSync(path.join(folders[0], WAITING_DIR)).length, 1);
  const env = { HOME: home, USERPROFILE: home };
  assert.deepEqual(dropKeptEverywhere(path.join(home, '.quotemem'), env), []);
  for (const stateDir of folders) {
    assert.equal(fs.existsSync(path.join(stateDir, KEPT_FILE)), false);
    assert.equal(fs.existsSync(path.join(stateDir, WAITING_DIR)), false);
    assert.equal(keptRanges(plain({ stateDir }), ['Nimbus kept']).unchecked, 1);
  }
  assert.ok(fs.existsSync(lock), 'another worker\'s lock is not removed');
  releaseLock(held);
});

test('an older service without a generation still has its ranges kept', async () => {
  const { stub, state } = await service({ mode: 'ok', generation: null });
  const settings = await testSettings(stub.url, tempDir());
  await requestHistory(settings, TURN);
  assert.equal(userOf(settings).generation, null);
  state.mode = 503;
  assert.equal((await requestHistory(settings, TURN))[0].content, MASKED[0]);
  assert.doesNotMatch(logOf(settings), /unchecked/);
  await stub.close();
});

test('a check made at prompt time is kept too', async () => {
  const { stub, state } = await service();
  const settings = await testSettings(stub.url, tempDir());
  checkHistoryAhead(settings, async () => OLD);
  await waitFor(() => fs.existsSync(path.join(settings.stateDir, KEPT_FILE)));
  await requestHistory(settings, TURN);
  assert.equal(stub.of('/agent/history').length, 1);
  state.mode = 503;
  assert.equal((await requestHistory(settings, TURN))[1].content[0].text, '██████, noted.');
  await stub.close();
});

test('nothing but digests, ranges, times and generation ids is ever written', async () => {
  const { stub, state } = await service();
  const dir = tempDir();
  const settings = await testSettings(stub.url, dir);
  await requestHistory(settings, TURN);
  state.generation = B;
  await postJson(settings, '/memory/add', { user_id: 'quei', messages: [] }, AbortSignal.timeout(2000));
  state.mode = 503;
  await requestHistory(settings, [...OLD, { role: 'assistant', content: 'Nimbus chased a moth.' }, TURN[3]]);
  state.mode = 'cut';
  await requestHistory(settings, TURN);
  state.mode = 'slow';
  await requestHistory(settings, TURN);
  await stub.close();
  await requestHistory(settings, TURN);
  await noteGeneration(settings, A);

  const file = path.join(dir, KEPT_FILE);
  if (process.platform !== 'win32') assert.equal(fs.statSync(file).mode & 0o777, 0o600);
  const data = kept(settings);
  const digestLike = /^[A-Za-z0-9_-]{32}$/;
  const idLike = /^[A-Za-z0-9_-]{8,64}$/;
  assert.deepEqual(Object.keys(data).sort(), ['users', 'v']);
  for (const [name, user] of Object.entries(data.users)) {
    assert.match(name, digestLike);
    assert.deepEqual(Object.keys(user).filter((key) => !['generation', 'entries', 'notice', 'past', 'forgetAt', 'at'].includes(key)), []);
    assert.match(user.generation, idLike);
    assert.ok(user.past.every((id) => idLike.test(id)));
    assert.ok(Number.isInteger(user.at) && Number.isInteger(user.forgetAt));
    for (const [key, entry] of Object.entries(user.entries)) {
      assert.match(key, digestLike);
      assert.deepEqual(Object.keys(entry).filter((field) => field !== 'p').sort(), ['g', 'r', 'u']);
      assert.ok(entry.r.every((span) => span.length === 2 && span.every(Number.isInteger)));
      assert.ok(Number.isInteger(entry.u) && (entry.p === undefined || entry.p === 1));
    }
    assert.deepEqual(Object.keys(user.notice).sort(), ['at', 'stale', 'unchecked', 'why']);
    assert.match(user.notice.why, /^[A-Za-z0-9_-]{1,32}$/);
    assert.ok([...user.notice.unchecked, ...user.notice.stale].every((key) => digestLike.test(key)));
  }
  // Every word of every message, the user id and the token: none on disk, in any file.
  const words = new Set(['quei', settings.token]);
  for (const message of [...TURN, { content: 'Nimbus chased a moth.' }]) {
    const text = typeof message.content === 'string' ? message.content : message.content[0].text;
    for (const word of text.split(/[^A-Za-z]+/)) if (word.length >= 4) words.add(word);
  }
  const files = everyFile(dir);
  assert.ok(files.includes(file));
  for (const each of files) {
    const bytes = fs.readFileSync(each);
    for (const word of words) {
      for (const encoding of ['utf8', 'utf16le']) {
        assert.equal(bytes.includes(Buffer.from(word, encoding)), false, `${word} in ${path.basename(each)}`);
      }
    }
  }
});
