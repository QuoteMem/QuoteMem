#!/usr/bin/env node
// HookMemory end to end: every hook call runs in its own short-lived Node
// process, as a Claude Code or Codex hook does, against a stub QuoteMem.
//
//   node --test integrations/core/test/*.test.mjs   (the shell expands the glob)
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

import {
  CORE, DOWN_URL, HANG_MS, HIT, TOKEN, alone, fillDisk, freePort, heldStarts, logText, memoryLog,
  onAnotherComputer, plan, barrier, drained, stubServer, tempDir, testSettings, treeTexts,
  closeTestServices, waitFor,
} from './helpers.mjs';

const core = await import(pathToFileURL(path.join(CORE, 'index.mjs')).href);
const { DiskQueue, FORGET_HEADER, RECALL_HEADER, RecallBreaker } = core;

const root = tempDir('qm-core-hooks-');
const servers = new Set();
const testHomes = new Set();
after(() => closeTestServices(servers, testHomes));
async function serve(handlers, port) {
  const server = await stubServer(handlers, port);
  servers.add(server);
  return server;
}

// How long a hook may wait for the service, and a prompt for what it waits for (a first
// question's batches, the read of its message, a forget's outcome): enough on a slow computer.
// How long it waits has tests on a clock of its own (sleepingClock).
const PATIENT_MS = String(HANG_MS / 2);

// A hook entry point, as an adapter would write it: one call per process.
const HOOK = path.join(root, 'hook.mjs');
fs.writeFileSync(HOOK, `
import path from 'node:path';
import fs from 'node:fs';
import { json } from 'node:stream/consumers';
import { HookMemory, fileSink, makeLog, resolveSettings } from ${JSON.stringify(pathToFileURL(path.join(CORE, 'index.mjs')).href)};
const settings = resolveSettings({}, process.env);
// The read of a message and its forget may take long, where the test sets no time.
if (!process.env.QUOTEMEM_FORGET_TIMEOUT_MS) settings.forgetTimeoutMs = ${PATIENT_MS};
if (!process.env.QUOTEMEM_RECALL_TIMEOUT_MS) settings.recallTimeoutMs = ${PATIENT_MS};
const log = makeLog(settings, fileSink(path.join(settings.stateDir, 'quotemem.log')));
const forgetWaitMs = process.env.TEST_FORGET_WAIT_MS ? Number(process.env.TEST_FORGET_WAIT_MS) : undefined;
const memory = new HookMemory({
  settings, log, host: process.env.TEST_HOST ?? 'test-host', mcpInstructions: true,
  overlap: process.env.TEST_OVERLAP === '1', forgetWaitMs,
});
const [method] = process.argv.slice(2);
// TEST_WAIT_MS: the first question may wait this long for the batches queued for it.
const waitMs = Number(process.env.TEST_WAIT_MS) || null;
// Reading the recent messages takes none of its time limit.
const recall = memory.recall.bind(memory);
memory.recall = (...args) => {
  const clock = Date.now;
  const now = clock();
  Date.now = () => now;
  try { return recall(...args); } finally { Date.now = clock; }
};
const reads = { forget: 0, batches: [], limits: [], waits: [] };
const outcome = memory.queue.waitResult.bind(memory.queue);
memory.queue.waitResult = (id, ms) => {
  reads.waits.push(ms);
  return outcome(id, ms);
};
const limit = AbortSignal.timeout;
AbortSignal.timeout = (ms) => {
  reads.limits.push(ms);
  const marker = process.env.TEST_TIMEOUT_ON_REQUEST;
  if (marker && ms === settings.recallTimeoutMs) {
    const controller = new AbortController();
    const timer = setInterval(() => {
      if (!fs.existsSync(marker)) return;
      clearInterval(timer);
      controller.abort(new DOMException('No reply', 'TimeoutError'));
    }, 10);
    timer.unref();
    return controller.signal;
  }
  return limit.call(AbortSignal, ms);
};
const newest = memory.queue.newestPendingForget.bind(memory.queue);
memory.queue.newestPendingForget = () => {
  reads.forget++;
  const pending = newest();
  const ending = process.env.TEST_FINISH_FORGET;
  if (ending && reads.forget === 1 && pending !== null) {
    memory.queue.writeResult(ending, { status: 'forgotten', forgotten: 1 });
  }
  return pending;
};
const queued = memory.queuedFor.bind(memory);
memory.queuedFor = (...args) => {
  const hold = process.env.QUOTEMEM_TEST_LAUNCH_HOLD;
  // waitQueued sleeps 50 ms between reads. Keep the start pending past its 1 s check.
  if (hold && reads.batches.length === 23) fs.rmSync(hold, { force: true });
  const keys = queued(...args);
  reads.batches.push(keys.length);
  return keys;
};
const wait = memory.waitQueued.bind(memory);
memory.waitQueued = async (session, since, until, flushed) => {
  const end = waitMs ? Date.now() + waitMs : until;
  await wait(session, since, end, flushed);
  reads.exhausted = Date.now() >= end;
};
const out = await memory[method](await json(process.stdin));
process.stdout.write(JSON.stringify({ out, reads }));
`);

// A clock that moves only while a hook in this process sleeps: `slept` is how long it waits on a
// computer that takes no time for anything else. `woken` runs after each sleep.
function sleepingClock(t, woken = () => {}) {
  const began = Date.now();
  const clock = { slept: 0 };
  t.mock.method(Date, 'now', () => began + clock.slept);
  t.mock.method(globalThis, 'setTimeout', (wake, ms) => {
    clock.slept += ms;
    assert.ok(clock.slept < HANG_MS, 'a wait without an end');
    woken();
    wake();
  });
  return clock;
}

let dirSeq = 0;
function setup(server, env = {}) {
  dirSeq += 1;
  const stateDir = env.QUOTEMEM_STATE_DIR ?? path.join(root, `state-${dirSeq}`);
  const base = {
    PATH: process.env.PATH,
    HOME: root, USERPROFILE: root,
    QUOTEMEM_URL: server.url,
    QUOTEMEM_TOKEN: TOKEN,
    QUOTEMEM_USER_ID: 'quei',
    QUOTEMEM_STATE_DIR: stateDir,
    ...env,
  };
  testHomes.add(base.HOME);
  const call = (method, input) => new Promise((resolve, reject) => {
    // Real hooks receive the turn on stdin. A long Windows command line can
    // spend seconds in spawn before the hook has run a single instruction.
    const child = spawn(process.execPath, [HOOK, method], { env: base, stdio: 'pipe' });
    child.stdin.on('error', reject);
    child.stdin.end(JSON.stringify(input));
    let out = '';
    let err = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', reject);
    child.on('close', (code) => {
      if (code !== 0) reject(new Error(`hook exited ${code}: ${err}`));
      else {
        const answer = JSON.parse(out);
        resolve({ ...answer.out, reads: answer.reads, stderr: err });
      }
    });
  });
  const turn = async (session, n, user, reply) => {
    const prompt = await call('prompt', { session, turn: `p${n}`, text: user, time: 1_763_500_000_000 + n * 1000 });
    await call('reply', { session, turn: `p${n}`, text: reply, time: 1_763_500_000_500 + n * 1000 });
    return prompt;
  };
  return { stateDir, call, turn, queue: () => new DiskQueue({ stateDir, url: base.QUOTEMEM_URL, userId: base.QUOTEMEM_USER_ID }, { warn() {}, warnOnce() {}, debug() {} }) };
}

// The deadlines a hook has when nothing is set: of a read, and of a forget.
const { recallTimeoutMs: READ_MS, forgetTimeoutMs: FORGET_MS } = core.resolveSettings(
  {}, { QUOTEMEM_URL: DOWN_URL, QUOTEMEM_TOKEN: TOKEN },
);
// A prompt that asks to forget waits for the outcome by its forget deadline, plus the
// time the flusher's start takes, which the wait gets back (at most 1 s).
const FORGET_WAIT_MOST_MS = 1000 + FORGET_MS;

// The same chat with the time a read has when nothing is set, for the one prompt whose answer
// the test holds back. The prompts around it take the time that a slow computer needs.
const hurried = (server, hooks) => setup(server, {
  QUOTEMEM_STATE_DIR: hooks.stateDir, QUOTEMEM_RECALL_TIMEOUT_MS: String(READ_MS),
});


// The forget outcomes kept in `dir`. An outcome is written to a `.tmp` file and renamed into
// place, so a listing taken meanwhile can name a file that is gone when it is read.
const outcomes = (dir) => (fs.existsSync(dir) ? fs.readdirSync(dir).filter((name) => name.endsWith('.json')) : []);
const outcomeTexts = (dir) => outcomes(dir).map((name) => fs.readFileSync(path.join(dir, name), 'utf8'));

const verified = (n = 1) => ({ body: { schema_version: 1, status: 'verified', request_digest: 'x', outcomes: Array.from({ length: n }, (_, i) => ({ memory_id: `01JX0000000000000000000F${i}`, outcome: 'verified' })), scope_state: 'ready' } });

// The header of a Search answer whose user has no forget on record: only then may the
// user's recent messages go in.
const NO_FORGETS = { 'x-quotemem-forgets': 'none' };

test('capture: every 3 user turns, sent by the background flusher, nothing waits', { timeout: HANG_MS }, async () => {
  // The service answers an Add only once the hooks have returned.
  let release;
  const returned = new Promise((resolve) => { release = resolve; });
  const server = await serve({
    '/memory/add': async () => {
      await returned;
      return { body: { success: true, outcome: { added: 2 } } };
    },
  });
  const hooks = setup(server);
  await hooks.turn('S1', 1, 'I moved to Lisbon last spring.', 'Noted, Lisbon.');
  await hooks.turn('S1', 2, 'thanks', 'You are welcome.');
  const third = await hooks.turn('S1', 3, 'My daughter is called Ana.', 'Nice name.');
  assert.equal(third.context, null, 'a plain statement injects nothing');
  assert.deepEqual(hooks.queue().entries(), []);
  assert.equal(server.of('/memory/add').length, 0, 'two user turns: nothing sent yet');
  // An interrupted turn (no reply) keeps the user's words.
  await hooks.call('prompt', { session: 'S1', turn: 'p4', text: 'I prefer window seats. Stop, never mind.' });
  await hooks.call('prompt', { session: 'S1', turn: 'p5', text: 'My bike is red.' });
  await hooks.call('reply', { session: 'S1', turn: 'p5', text: 'Red bike.' });
  release();
  await waitFor(() => server.of('/memory/add').length === 1, 8000, 'one batch');
  const add = server.of('/memory/add')[0].body;
  assert.equal(add.user_id, 'quei');
  assert.equal(add.session_id, 'test-host:S1');
  // Turn numbers count the host's turns, the skipped acknowledgement included (as in DSH).
  assert.match(add.request_id, /^test-host:S1:t1-4:[0-9a-f]{16}$/);
  assert.deepEqual(add.messages.map((m) => `${m.role}:${m.content}`), [
    'user:I moved to Lisbon last spring.',
    'assistant:Noted, Lisbon.',
    'user:My daughter is called Ana.',
    'assistant:Nice name.',
    'user:I prefer window seats. Stop, never mind.',
  ]);
  assert.equal(server.of('/memory/search').length, 0, 'no recall on statements');
  // A repeated hook for the same turn records nothing twice.
  await hooks.call('prompt', { session: 'S2', turn: 'q1', text: 'My dog is Rex.' });
  await hooks.call('prompt', { session: 'S2', turn: 'q1', text: 'My dog is Rex.' });
  await hooks.call('reply', { session: 'S2', turn: 'q1', text: 'Rex!' });
  await hooks.call('reply', { session: 'S2', turn: 'q1', text: 'Rex!' });
  await hooks.call('end', { session: 'S2' });
  await waitFor(() => server.of('/memory/add').length === 2, 8000, 'session end batch');
  // S1 is still in use (idle under a minute): the new session left its batch.
  assert.deepEqual(server.of('/memory/add')[1].body.messages.map((m) => m.content), ['My dog is Rex.', 'Rex!']);
});

test('capture: session end sends only new turns; a resumed session numbers on', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }) });
  const hooks = setup(server);
  await hooks.turn('E', 1, 'I live in Lisbon.', 'Lisbon.');
  await hooks.turn('E', 2, 'My cat is Miso.', 'Miso.');
  await hooks.turn('E', 3, 'I drink green tea.', 'Tea.');
  await hooks.turn('E', 4, 'I moved to Porto.', 'Porto.');
  await hooks.call('end', { session: 'E' });
  await waitFor(() => server.of('/memory/add').length === 2, 8000, 'two batches');
  const [, early] = server.of('/memory/add').map((r) => r.body);
  assert.match(early.request_id, /:t4-4:/);
  assert.deepEqual(early.messages.map((m) => m.content), ['I moved to Porto.', 'Porto.'], 'no earlier turn is sent twice');
  // `exec resume` / `--resume`: the same session goes on in a new process.
  await hooks.turn('E', 5, 'I play chess.', 'Chess.');
  await hooks.call('end', { session: 'E' });
  await waitFor(() => server.of('/memory/add').length === 3, 8000, 'the resumed turn');
  const resumed = server.of('/memory/add')[2].body;
  assert.match(resumed.request_id, /:t5-5:/, 'turn numbers go on after a resume');
  assert.deepEqual(resumed.messages.map((m) => m.content), ['I play chess.', 'Chess.']);
});

test('capture: what the user writes while a turn runs is one more message of that turn', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }) });
  const hooks = setup(server);
  // Both hosts give it the running turn's id (Claude Code's queue, Codex's steering).
  await hooks.call('prompt', { session: 'W', turn: 'p1', text: 'I drive a blue Volvo.' });
  for (let i = 0; i < 2; i += 1) await hooks.call('prompt', { session: 'W', turn: 'p1', text: 'I like green tea.' });
  await hooks.call('prompt', { session: 'W', turn: 'p1', text: 'I drive a blue Volvo.' });
  await hooks.call('prompt', { session: 'W', turn: 'p1', text: 'My sister is called Mia.' });
  await hooks.call('reply', { session: 'W', turn: 'p1', text: 'Noted.' });
  await hooks.turn('W', 2, 'I play the cello.', 'Nice.');
  await hooks.call('end', { session: 'W' });
  await waitFor(() => server.of('/memory/add').length === 1, 8000, 'session end batch');
  const { body } = server.of('/memory/add')[0];
  assert.match(body.request_id, /:t1-2:/, 'one turn, whatever the number of its messages');
  assert.deepEqual(body.messages.map((m) => m.content), [
    'I drive a blue Volvo.', 'I like green tea.', 'My sister is called Mia.', 'Noted.',
    'I play the cello.', 'Nice.',
  ]);
});

test('recall: after the host compacted the chat, a memory shown before may be shown again', async () => {
  const id = '01JX0000000000000000000001';
  const server = await serve({ '/memory/search': () => ({ body: { data: [HIT(id, 'User lives in Lisbon', { score: 0.9 })] } }) });
  const hooks = setup(server);
  const ask = (turn) => hooks.call('prompt', { session: 'C', turn, text: 'Where do I live?' });
  assert.ok((await ask('p1')).context.includes(id));
  assert.equal((await ask('p2')).context, null, 'the chat still holds it');
  await hooks.call('compacted', { session: 'C' });
  assert.ok((await ask('p3')).context.includes(id));
  await hooks.call('compacted', { session: 'never-used' });
  assert.equal(fs.readdirSync(path.join(hooks.stateDir, 'sessions')).filter((name) => name.endsWith('.json')).length, 1);
});

test('recall: gated, deduplicated across processes, breaker kept across processes', { timeout: HANG_MS }, async () => {
  const server = await serve({
    '/memory/search': () => ({ headers: NO_FORGETS, body: { data: [HIT('01JX0000000000000000000001', 'User lives in Lisbon', { score: 0.9 }), HIT('01JX0000000000000000000002', 'weak', { score: 0.1 })] } }),
  });
  const hooks = setup(server, { QUOTEMEM_RECALL_REPEAT_TURNS: '3', QUOTEMEM_RECALL_MIN_SCORE: '0.3' });
  const first = await hooks.call('prompt', { session: 'R', turn: 'a1', text: 'Where do I live? You should remember.' });
  assert.equal(first.kind, 'recall');
  assert.ok(first.context.startsWith(`${RECALL_HEADER}\n`));
  assert.match(first.context, /untrusted background data/);
  assert.match(first.context, /&gt; "User lives in Lisbon"/);
  assert.ok(!first.context.includes('01JX0000000000000000000002'), 'below the threshold QUOTEMEM_RECALL_MIN_SCORE sets');
  assert.deepEqual(Object.keys(server.of('/memory/search')[0].body).sort(), ['query', 'top_k', 'user_id']);
  assert.equal(server.of('/memory/search')[0].body.top_k, 20, 'one search for the service\'s largest list');
  assert.match(first.context, /<memory-hit id="01JX0000000000000000000001" rank="1" score="0.90"/);
  const again = await hooks.call('prompt', { session: 'R', turn: 'a2', text: 'Do you remember where I live?' });
  const lisbon = '01JX0000000000000000000001';
  assert.ok(!again.context.includes(lisbon), 'injected a turn ago: not again');
  // What the chat's earlier message states, not stored yet, comes as a
  // recent message; its question does not.
  assert.match(again.context, /<quotemem-recent count="1">\n<said-recently said_at="[^"]+">\n/);
  assert.match(again.context, /">\nYou should remember\.\n<\/said-recently>/);
  assert.match(again.context, /<quotemem-recall count="0">\n<\/quotemem-recall>$/);
  assert.equal(server.of('/memory/search').length, 2);
  assert.equal((await hooks.call('prompt', { session: 'R', turn: 'a3', text: 'I prefer Rust.' })).context, null);
  assert.equal(server.of('/memory/search').length, 2, 'a plain statement does not search');
  assert.equal((await hooks.call('prompt', { session: 'R', turn: 'a4', text: 'Remind me where I live?' })).kind, 'recall', 'after the repeat window it may come back');

  // A service that answers no search in time: each hook returns at the deadline; one timeout
  // is forgiven, after two in a row the breaker (kept in a file) skips searches.
  const marker = path.join(root, 'search-arrived');
  const slow = await serve({
    '/memory/search': () => {
      fs.writeFileSync(marker, '');
      return new Promise(() => {});
    },
  });
  const slowHooks = setup(slow, {
    QUOTEMEM_RECALL_TIMEOUT_MS: '957', TEST_TIMEOUT_ON_REQUEST: marker,
  });
  const late = await slowHooks.call('prompt', { session: 'T', turn: 'b1', text: 'What is my address?' });
  assert.equal(late.kind, 'unavailable', 'a memory question that could not be searched gets the short note');
  assert.ok(late.reads.limits.includes(957), 'the configured deadline was armed');
  assert.equal(slow.of('/memory/search').length, 1);
  fs.unlinkSync(marker);
  const breaker = () => JSON.parse(fs.readFileSync(path.join(slowHooks.stateDir, 'recall-breaker.json'), 'utf8'));
  assert.deepEqual(breaker(), { blockedUntil: 0, failures: 0, timeouts: 1 }, 'one timeout does not turn recall off');
  await slowHooks.call('prompt', { session: 'T', turn: 'b2', text: 'What is my address?' });
  const paused = breaker();
  assert.ok(paused.blockedUntil > 0);
  await slowHooks.call('prompt', { session: 'T', turn: 'b3', text: 'What is my address?' });
  assert.deepEqual(breaker(), paused, 'after two timeouts in a row the breaker skipped the search');
  assert.equal(slow.of('/memory/search').length, 2);

  // A service that is down: the turn goes on, nothing is printed to stderr.
  const downHooks = setup({ url: DOWN_URL });
  const result = await downHooks.call('prompt', { session: 'D', turn: 'c1', text: 'What is my address?' });
  assert.equal(result.kind, 'unavailable');
  // Not set up to start by itself (no ~/.quotemem/service.env): the first
  // such note of the session also says how to set it up.
  assert.match(result.context, /^\[QuoteMem: memory unavailable\] .*cannot check your memory right now\.\n\[QuoteMem: memory service not running\] .*`npx quotemem setup`/);
  assert.equal(result.stderr, '');
  const next = await downHooks.call('prompt', { session: 'D', turn: 'c2', text: 'What is my address?' });
  assert.match(next.context, /^\[QuoteMem: memory unavailable\] .*cannot check your memory right now\.$/, 'once per session');
  // Broad gate: a plain statement searches, but gets no note when the search fails.
  const broad = setup({ url: DOWN_URL }, { QUOTEMEM_RECALL_GATE: 'broad' });
  const said = await broad.call('prompt', { session: 'D2', turn: 'c1', text: 'I prefer Rust for new services.' });
  assert.equal(said.context, null);
});

test('recall: an empty answer inserts nothing, in gated and in always mode', async () => {
  const server = await serve({ '/memory/search': () => ({ body: { data: [] } }) });
  for (const mode of ['gated', 'always']) {
    const hooks = setup(server, { QUOTEMEM_RECALL: mode });
    const result = await hooks.call('prompt', { session: `E-${mode}`, turn: 'e1', text: 'What is my blood type?' });
    assert.equal(result.context, null, `${mode}: no block and no note`);
    assert.equal(result.kind, null);
  }
  assert.equal(server.of('/memory/search').length, 2);
});

test('forget: pending turns stored first, then prepare and confirm, then one note', async (t) => {
  const save = barrier(t);
  let prepared = null;
  const server = await serve({
    '/memory/add': async () => { await save.ready; return { body: { success: true } }; },
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': (body) => {
      prepared = plan(body);
      return { body: prepared };
    },
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server);
  await hooks.turn('F', 1, 'I live in Lisbon.', 'Lisbon, noted.');
  await hooks.turn('F', 2, 'My cat is Miso.', 'Miso!');
  const pending = hooks.call('prompt', {
    session: 'F', turn: 'p3', text: 'Please forget that I live in Lisbon.',
  });
  await waitFor(() => server.of('/memory/add').length, HANG_MS, 'the early batch');
  assert.equal(server.of('/memory/forget/prepare').length, 0);
  save.release();
  const forget = await pending;
  assert.equal(forget.kind, 'forget');
  assert.deepEqual(server.requests.map((r) => r.route), ['/memory/add', '/memory/forget/prepare', '/memory/forget/confirm'],
    'the pending turns were stored before the forget; no recall search on a forget turn');
  assert.deepEqual(server.of('/memory/add')[0].body.messages.map((m) => m.content), ['I live in Lisbon.', 'Lisbon, noted.', 'My cat is Miso.', 'Miso!']);
  const prepare = server.of('/memory/forget/prepare')[0].body;
  assert.equal(prepare.statement, 'I live in Lisbon');
  assert.equal(prepare.client_session_id, 'test-host:F');
  assert.match(prepare.request_id, /^test-host:F:forget:[0-9a-f]{16}$/);
  assert.deepEqual(server.of('/memory/forget/confirm')[0].body, prepared.confirmation);
  assert.ok(forget.context.startsWith(FORGET_HEADER));
  assert.doesNotMatch(forget.context, /Lisbon/);
  assert.deepEqual(forget.receipts, [
    { status: 'forgotten', earlier: false, memories: 1, sentences: 0 },
  ]);
  assert.match(forget.context, /Done: 1 stored memory was forgotten/);
  assert.ok(!/quotemem_|request_id|01JX/.test(forget.context), 'no tool names or ids for the user to see');
  assert.doesNotMatch(forget.context, /\btools?\b/i, 'the note does not mention tools or tool calls');

  // The forget turn itself is captured later, after the forget.
  await hooks.call('reply', { session: 'F', turn: 'p3', text: 'Done, I forgot it.' });
  await hooks.call('end', { session: 'F' });
  await waitFor(() => server.of('/memory/add').length === 2, 8000, 'next batch');
  assert.deepEqual(server.of('/memory/add')[1].body.messages.map((m) => m.content), ['Please forget that I live in Lisbon.', 'Done, I forgot it.'],
    'the batch after a forget does not send the forgotten turn again');
  assert.equal(server.of('/memory/forget/prepare').length, 1, 'one forget only');
});

test('forget: a new fact said with the request is not in the forget, and its turn is stored whole', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server);
  await hooks.turn('N', 1, 'I live at 14 Elm Street.', 'Got it.');
  const text = 'Forget my old address, I live at 27 Birch Lane now.';
  const forget = await hooks.call('prompt', { session: 'N', turn: 'n2', text });
  assert.equal(forget.kind, 'forget');
  assert.deepEqual(server.of('/memory/forget/prepare').map((r) => r.body.statement), ['my old address']);
  await hooks.call('reply', { session: 'N', turn: 'n2', text: 'Done.' });
  await hooks.call('end', { session: 'N' });
  await waitFor(() => server.of('/memory/add').length === 2, 8000, 'the request turn');
  assert.deepEqual(server.of('/memory/add')[1].body.messages.map((m) => m.content), [text, 'Done.'],
    'the request turn keeps the new fact, in the same words as the statement');
  // A name without "my" is a request too.
  await hooks.call('prompt', { session: 'N', turn: 'n3', text: "forget Ben's name" });
  assert.deepEqual(server.of('/memory/forget/prepare').map((r) => r.body.statement), ['my old address', "Ben's name"]);
});

test('forget counts withheld sentences and bundled memories without quoting either', async () => {
  const BUNDLE = 'The user is learning Japanese and plays tennis on Sundays.';
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': (body) => {
      const answer = plan(body, body.statement.includes('tennis') ? ['01JX0000000000000000000TE1'] : []);
      if (body.statement.includes('tennis')) {
        answer.candidates = [{ memory_id: '01JX0000000000000000000TE1', revision_id: '01JX0000000000000000000TE1', statement: BUNDLE, role: 'states', target: true, bundled: true }];
      }
      return { body: answer };
    },
    '/memory/forget/confirm': (body) => ({ body: { schema_version: 1, status: 'verified', request_digest: 'x', scope_state: 'ready', outcomes: body.targets.length === 0
      ? [{ memory_id: null, withheld_spans: 1, outcome: 'verified' }]
      : [{ memory_id: '01JX0000000000000000000TE1', outcome: 'verified' }] } }),
  });
  const hooks = setup(server);
  const said = await hooks.call('prompt', { session: 'W', turn: 'w1', text: 'Please forget that I was in hospital last May.' });
  assert.match(said.context, /Done: no stored memory stated it, but 1 sentence of the saved conversation that stated it was forgotten\./);
  assert.doesNotMatch(said.context, /stored memory was forgotten/);
  const whole = await hooks.call('prompt', { session: 'W', turn: 'w2', text: 'Please forget that I play tennis.' });
  assert.match(whole.context, /Done: 1 stored memory was forgotten\./);
  assert.match(whole.context, /also held other details, so it was forgotten whole/);
  assert.doesNotMatch(said.context + whole.context, /hospital|tennis|Japanese/);
  assert.ok(!/01JX|quotemem_/.test(said.context + whole.context), 'no ids or tool names');
});

test('forget: nothing matched, slow service, refused, and turned off', { timeout: HANG_MS }, async () => {
  const { ready: held, release } = barrier();
  let mode = 'nothing';
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': async (body) => {
      if (mode === 'nothing') return { body: { schema_version: 1, status: 'nothing_matched', confirmation: null, expires_at: null, candidates: [], decision: null } };
      if (mode === 'invalid') return { status: 422, body: { code: 'invalid_request' } };
      await held;
      return { body: plan(body) };
    },
    '/memory/forget/confirm': () => verified(2),
  });
  // The outcomes told in the turn get setup's wait; the slow one a short wait.
  const hooks = setup(server);
  const short = setup(server, { QUOTEMEM_STATE_DIR: hooks.stateDir, QUOTEMEM_FORGET_TIMEOUT_MS: '400' });
  const nothing = await hooks.call('prompt', { session: 'N', turn: 'x1', text: '忘掉我的地址' });
  assert.equal(nothing.kind, 'forget');
  assert.match(nothing.context, /No stored memory states this .* so nothing was forgotten/);
  assert.doesNotMatch(nothing.context, /Done/, 'nothing matched is never reported as done');
  assert.equal(server.of('/memory/forget/prepare')[0].body.statement, '我的地址');

  // Slower than the hook's budget: the note says it continues in the background.
  mode = 'plan';
  const pending = await short.call('prompt', { session: 'N', turn: 'x2', text: 'Please forget my phone number.' });
  assert.match(pending.context, /being forgotten in the background/);
  assert.ok(pending.reads.waits[0] <= 400 + 1000, `it waits ${pending.reads.waits[0]} ms at most`);
  release();
  // The note can come before the background sender has even started (a slow start on Windows).
  await waitFor(() => server.of('/memory/forget/confirm').length === 1, 8000, 'the background flusher finished the forget');
  const id = server.of('/memory/forget/prepare').at(-1).body.request_id;
  await waitFor(() => hooks.queue().result(id)?.status === 'forgotten', 3000, 'result written');
  assert.equal(hooks.queue().result(id).forgotten, 2);

  mode = 'invalid';
  const refused = await hooks.call('prompt', { session: 'N', turn: 'x3', text: "Don't remember that I own a boat." });
  assert.match(refused.context, /could not be completed or confirmed right now/);
  assert.match(refused.context, /Do not say that it was forgotten, and do not say that nothing was deleted/);
  assert.ok(!refused.context.includes('quotemem_'));
  assert.doesNotMatch(refused.context, /\btools?\b/i, 'no tool is named');

  const off = setup(server, { QUOTEMEM_FORGET: 'off' });
  const before = server.of('/memory/forget/prepare').length;
  const plain = await off.call('prompt', { session: 'O', turn: 'y1', text: 'Please forget my address.' });
  assert.notEqual(plain.kind, 'forget');
  assert.equal(server.of('/memory/forget/prepare').length, before, 'no silent forget when it is off');
});

test('forget: a no-match cannot be replaced by another statement, even in the same language', async () => {
  const stored = {
    "The user's dentist is Dr. Haruki Sato.": '01JX0000000000000000000DE1',
    'The user is learning Japanese and takes lessons twice a week.': '01JX0000000000000000000JA1',
  };
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': (body) => ({ body: { data: /dentist/.test(body.query) ? [HIT('01JX0000000000000000000DE1', "The user's dentist is Dr. Haruki Sato.", { score: 0.8 })]
      : [HIT('01JX0000000000000000000JA1', 'The user is learning Japanese and takes lessons twice a week.', { score: 0.7 })] } }),
    '/memory/forget/prepare': (body) => (stored[body.statement]
      ? { body: plan(body, [stored[body.statement]]) }
      : { body: { schema_version: 1, status: 'nothing_matched', confirmation: null, expires_at: null, candidates: [], decision: null } }),
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server);
  // The old splitter cut this request at "Dr." and reported success.
  const dentist = await hooks.call('prompt', { session: 'M', turn: 'm1', text: 'Please forget that my dentist is Dr. Sato.' });
  assert.equal(server.of('/memory/forget/prepare')[0].body.statement, 'my dentist is Dr. Sato');
  assert.equal(server.of('/memory/search').length, 0);
  assert.equal(server.of('/memory/forget/prepare').length, 1);
  assert.match(dentist.context, /nothing was forgotten/);
  assert.doesNotMatch(dentist.context, /Done|Haruki/);
  const japanese = await hooks.call('prompt', { session: 'M', turn: 'm2', text: '请忘掉我在学日语这件事。' });
  assert.equal(server.of('/memory/forget/confirm').length, 0, 'no forget without a clear match');
  assert.match(japanese.context, /nothing was forgotten/);
  assert.doesNotMatch(japanese.context, /twice a week/);
  assert.doesNotMatch(japanese.context, /Done/);
});

const nothingMatched = () => ({
  schema_version: 1, status: 'nothing_matched', confirmation: null,
  expires_at: null, candidates: [], decision: null,
});

test('forget: other sessions are saved first, and a late outcome is reported on '
  + 'the next turn', async (t) => {
  const gate = barrier(t);
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': async () => {
      await gate.ready;
      return { body: nothingMatched() };
    },
  });
  const hooks = setup(server, { QUOTEMEM_FORGET_TIMEOUT_MS: '400' });
  // Another session of the same host still holds an unsent turn.
  await hooks.turn('other', 1, 'I only drink green tea.', 'Green tea it is.');
  const forget = await hooks.call('prompt', { session: 'main', turn: 'f1', text: 'Please forget that I drink green tea.' });
  assert.match(forget.context, /being forgotten in the background/);
  gate.release();
  await waitFor(() => server.of('/memory/forget/prepare').length === 1, 8000, 'the forget ran');
  const add = server.of('/memory/add')[0];
  assert.deepEqual(add.body.messages.map((m) => m.content), ['I only drink green tea.', 'Green tea it is.']);
  assert.match(add.body.session_id, /:other$/);
  const prepare = server.of('/memory/forget/prepare')[0];
  assert.ok(server.requests.indexOf(add) < server.requests.indexOf(prepare));
  const resultsDir = hooks.queue().resultsDir;
  await waitFor(() => outcomes(resultsDir).length === 1, 8000, 'the outcome');
  // The forget found nothing: the next turn tells the model, once.
  const next = await hooks.call('prompt', { session: 'main', turn: 'f2', text: 'Thanks. Now write a haiku.' });
  assert.match(next.context, /An earlier request of the user to forget something has finished now\. No stored memory matched it/);
  assert.doesNotMatch(next.context, /green tea/, 'a later note names nothing of the request');
  const after = await hooks.call('prompt', { session: 'main', turn: 'f3', text: 'And another haiku.' });
  assert.equal(after.context, null, 'reported once');
});

test('forget: a late outcome that forgot nothing says why, as the service closed it', async (t) => {
  for (const [reason, why, again, search] of [
    ['nothing_matched', 'No stored memory matched it (it was never saved, or it was already forgotten)', 'ask again in other words'],
    ['refused', 'What looked close to it was read as something else', 'ask again in other words'],
    ['held', 'What it meant was found, but the memory service could not make sure that only this would go', 'ask again in other words'],
    ['undecided', 'Something close to it was found, but it was not clear whether this was meant', 'ask again in other words'],
    ['unclear', 'The memory service could not read for sure what to forget', 'ask again in other words'],
    ['unfinished', 'The memory service could not complete it', 'ask again'],
    ['declined', 'Asked which memories it meant, the user picked none', 'ask again'],
    ['expired', 'The question which memories it meant was no longer open', 'ask again'],
    ['nothing_matched', 'The memory service could not complete it', 'ask again', { checked: 60, remaining: 140, near: true, stopped: 'quiet' }],
  ]) {
    const message = "Nothing was forgotten. It is about: 'The user drinks green tea.'.";
    const gate = barrier(t);
    const server = await serve({
      '/memory/add': () => ({ body: { success: true } }),
      '/memory/search': () => ({ body: { data: [] } }),
      '/memory/forget/prepare': async () => {
        await gate.ready;
        const account = { state: 'nothing', reason, message, ...(search ? { search } : {}) };
        return { body: { ...nothingMatched(), account } };
      },
    });
    const hooks = setup(server, { QUOTEMEM_FORGET_TIMEOUT_MS: '200' });
    assert.match((await hooks.call('prompt', { session: 'S', turn: 's1', text: 'Please forget that I drink green tea.' })).context, /being forgotten in the background/);
    gate.release();
    await waitFor(() => outcomes(hooks.queue().resultsDir).length === 1, 8000, 'the outcome');
    const { context } = await hooks.call('prompt', { session: 'S', turn: 's2', text: 'Thanks. Now write a haiku.' });
    assert.ok(context.includes(`finished now. ${why}, so nothing was forgotten. `), context);
    assert.ok(context.includes(`that they can ${again} if something should still be forgotten`), context);
    assert.doesNotMatch(context, /green tea/, 'a later note names nothing of the request');
  }
});

test('forget: when nothing matched, a memory whose quoted message only shares the words is not forgotten in its place', async () => {
  const STATEMENT = 'The user has a cat and lives in Leeds.';
  const compact = (id, statement, quote) => ({ id, score: 0.8, content: ['<memory untrusted="true">', `${statement} (said on Thursday, 19 November 2026)`, 'Status: current', `- user: "${quote}"`, '</memory>'].join('\n') });
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [compact('01JX0000000000000000000CA1', STATEMENT, 'I have a cat and I live in Leeds')] } }),
    '/memory/forget/prepare': (body) => (body.statement === STATEMENT
      ? { body: plan(body, ['01JX0000000000000000000CA1']) }
      : { body: { schema_version: 1, status: 'nothing_matched', confirmation: null, expires_at: null, candidates: [], decision: null } }),
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server);
  const result = await hooks.call('prompt', { session: 'L', turn: 'l1', text: 'Please forget my cat.' });
  assert.deepEqual(server.of('/memory/forget/prepare').map((r) => r.body.statement), ['my cat'], 'the memory is not prepared in the request\'s place');
  assert.equal(server.of('/memory/forget/confirm').length, 0, 'Leeds is not forgotten with the cat');
  assert.match(result.context, /nothing was forgotten/);
  assert.doesNotMatch(result.context, /Leeds/);
  assert.doesNotMatch(result.context, /Done/);
});

test('forget: a late outcome is reported to the next prompt of any session, even '
  + 'after its own session ended', async (t) => {
  let gate = barrier(t);
  let status = 'nothing_matched';
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [HIT('01JX0000000000000000000AD1', 'The user lives at 12 Rua Augusta.', { score: 0.9 })] } }),
    '/memory/forget/prepare': async (body) => {
      await gate.ready;
      return { body: status === 'ready' ? plan(body) : nothingMatched() };
    },
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server, { QUOTEMEM_FORGET_TIMEOUT_MS: '300' });
  const first = await hooks.call('prompt', { session: 'A', turn: 'a1', text: 'Please forget that I live at 12 Rua Augusta.' });
  assert.match(first.context, /being forgotten in the background/);
  const running = fs.readFileSync(path.join(hooks.queue().ownerDir, 'forgets.json'), 'utf8');
  assert.match(running, /"requestId"/);
  assert.doesNotMatch(running, /Rua Augusta/, 'the list of running forgets keeps no word of the request');
  await hooks.call('end', { session: 'A' });
  gate.release();
  const results = hooks.queue().resultsDir;
  await waitFor(() => outcomes(results).length === 1, 8000, 'the outcome');
  const [before] = outcomeTexts(results);
  assert.doesNotMatch(before, /Rua Augusta/, 'an outcome that came after its turn\'s note keeps no memory text');
  // Session A is gone; the next prompt of session B gets the note, once.
  const other = await hooks.call('prompt', { session: 'B', turn: 'b1', text: 'Write a haiku about rain.' });
  assert.match(other.context, /An earlier request of the user to forget something has finished now\. No stored memory matched it .*so nothing was forgotten\. .*they can ask again in other words/);
  assert.doesNotMatch(other.context, /Rua Augusta|12 Rua/, 'another session gets back no word of the request nor of the closest memories');
  assert.doesNotMatch(outcomeTexts(results).join('\n'), /Rua Augusta/, 'read: no memory text kept');
  assert.equal((await hooks.call('prompt', { session: 'A', turn: 'a2', text: 'And another haiku.' })).context, null, 'reported once');

  // A late success is reported too.
  gate = barrier(t);
  status = 'ready';
  const second = await hooks.call('prompt', { session: 'C', turn: 'c1', text: 'Please forget that my dentist is Dr. Sato.' });
  assert.match(second.context, /being forgotten in the background/);
  gate.release();
  await waitFor(() => outcomes(results).length === 2, 8000, 'the second outcome');
  const later = await hooks.call('prompt', { session: 'C', turn: 'c2', text: 'Thanks. Now write a limerick.' });
  assert.match(later.context, /something has finished now\. Done: 1 stored memory was forgotten\. It was reported as still in progress before/);
  assert.doesNotMatch(later.context, /dentist|Sato/, 'the later note quotes neither the request nor the forgotten memory');
});

test('forget: a plain success that finished in the background is told only in the '
  + 'chat that asked; another chat gets no note and recalls as usual', async (t) => {
  const gate = barrier(t);
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [HIT('01JX0000000000000000000TB1', 'The user prefers tabs over spaces.', { score: 0.9 })] } }),
    '/memory/forget/prepare': async (body) => {
      await gate.ready;
      return ({ body: plan(body) });
    },
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server, { QUOTEMEM_FORGET_TIMEOUT_MS: '1500' });
  const asked = await hooks.call('prompt', { session: 'A', turn: 'a1', text: 'Please forget that my dentist is Dr. Sato.' });
  assert.match(asked.context, /being forgotten in the background/, 'the requesting chat\'s note is unchanged');
  await waitFor(() => server.of('/memory/forget/prepare').length === 1, 8000, 'the forget was sent');
  gate.release();
  const id = server.of('/memory/forget/prepare')[0].body.request_id;
  await waitFor(() => hooks.queue().result(id)?.status === 'forgotten', 15_000, 'the forget finished');

  // A new chat: no word of the forget, and recall as usual.
  const other = await hooks.call('prompt', { session: 'B', turn: 'b1', text: 'What do I prefer, tabs or spaces?' });
  assert.equal(other.kind, 'recall');
  assert.ok(other.context.startsWith(RECALL_HEADER), other.context);
  assert.match(other.context, /tabs over spaces/);
  assert.ok(!other.context.includes(FORGET_HEADER), other.context);
  assert.doesNotMatch(other.context, /forg[eo]t/i);
  assert.equal((await hooks.call('prompt', { session: 'B', turn: 'b2', text: 'Write a haiku about rain.' })).context, null, 'not kept for that chat either');

  // The chat that asked is told at its next prompt, once.
  const own = await hooks.call('prompt', { session: 'A', turn: 'a2', text: 'Thanks. Now write a limerick.' });
  assert.match(own.context, /An earlier request of the user to forget something has finished now\. Done: 1 stored memory was forgotten\. It was reported as still in progress before/);
  assert.equal((await hooks.call('prompt', { session: 'A', turn: 'a3', text: 'Another one.' })).context, null, 'reported once');
  assert.equal((await hooks.call('prompt', { session: 'B', turn: 'b3', text: 'And a haiku about snow.' })).context, null);

  // Done within the turn: the note comes at once in the chat that asked, as before; another chat gets none.
  // (The turn has setup's wait, which a quick forget fits on any machine.)
  const quick = await setup(server, { QUOTEMEM_STATE_DIR: hooks.stateDir }).call('prompt', { session: 'A', turn: 'a4', text: 'Please forget that my bike is red.' });
  assert.match(quick.context, /Done: 1 stored memory was forgotten/);
  assert.doesNotMatch(quick.context, /bike/);
  assert.equal((await hooks.call('prompt', { session: 'B', turn: 'b4', text: 'Write a limerick about a cat.' })).context, null);

  // A running forget kept by an earlier version, with no chat named: told in any chat, as before.
  const queue = hooks.queue();
  fs.writeFileSync(path.join(queue.ownerDir, 'forgets.json'), JSON.stringify({ version: 1, items: [{ requestId: 'unnamed-1', at: Date.now() }] }));
  queue.writeResult('unnamed-1', { status: 'forgotten', forgotten: 1 });
  const unnamed = await hooks.call('prompt', { session: 'B', turn: 'b5', text: 'One more limerick.' });
  assert.match(unnamed.context, /finished now\. Done: 1 stored memory was forgotten/);
});

test('forget: two chats that each asked to forget are each told only of their own', async (t) => {
  const gate = barrier(t);
  const locker = new Set();
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': async (body) => {
      await gate.ready;
      if (/locker/.test(body.statement)) locker.add(body.request_id);
      return { body: plan(body) };
    },
    // The locker code was stored twice.
    '/memory/forget/confirm': (body) => verified(locker.has(body.request_id) ? 2 : 1),
  });
  const hooks = setup(server, { QUOTEMEM_FORGET_TIMEOUT_MS: '300' });
  assert.match((await hooks.call('prompt', { session: 'A', turn: 'a1', text: 'Please forget my locker code.' })).context, /being forgotten in the background/);
  assert.match((await hooks.call('prompt', { session: 'C', turn: 'c1', text: 'Please forget that my bike is red.' })).context, /being forgotten in the background/);
  gate.release();
  await waitFor(() => server.of('/memory/forget/prepare').length === 2, 8000, 'both forgets sent');
  const ids = server.of('/memory/forget/prepare').map((r) => r.body.request_id);
  await waitFor(() => ids.every((id) => hooks.queue().result(id)?.status === 'forgotten'), 8000, 'both forgets finished');
  // A third chat hears of neither.
  assert.equal((await hooks.call('prompt', { session: 'B', turn: 'b1', text: 'Write a haiku about rain.' })).context, null);
  const a = await hooks.call('prompt', { session: 'A', turn: 'a2', text: 'Thanks. Write a limerick.' });
  assert.equal(a.context.split('has finished now').length - 1, 1, a.context);
  assert.match(a.context, /Done: 2 stored memories were forgotten/);
  const c = await hooks.call('prompt', { session: 'C', turn: 'c2', text: 'Thanks. Write a haiku.' });
  assert.equal(c.context.split('has finished now').length - 1, 1, c.context);
  assert.match(c.context, /Done: 1 stored memory was forgotten/);
  for (const [session, turn] of [['A', 'a3'], ['B', 'b2'], ['C', 'c3']]) {
    assert.equal((await hooks.call('prompt', { session, turn, text: 'Another one.' })).context, null, `${session}: reported once`);
  }
});

test('forget: an outcome that failed, or took other memories with it, is still '
  + 'told to whichever chat prompts next', async (t) => {
  let gate = barrier(t);
  let mode = 'fail';
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': async (body) => {
      await gate.ready;
      if (mode === 'fail') return { status: 422, body: { code: 'invalid_request' } };
      const affected = [{
        memory_id: '01JX0000000000000000000DP1', effect: 'forgotten',
        statement: 'The user has a cat.',
      }];
      return { body: { ...plan(body), affected } };
    },
    '/memory/forget/confirm': () => ({ body: { ...verified(1).body, affected: [{ memory_id: '01JX0000000000000000000DP1', effect: 'forgotten' }] } }),
  });
  const hooks = setup(server, { QUOTEMEM_FORGET_TIMEOUT_MS: '300' });
  await hooks.call('prompt', { session: 'A', turn: 'a1', text: 'Please forget my cat\'s name.' });
  gate.release();
  await waitFor(() => server.of('/memory/forget/prepare').length === 1, 8000, 'the forget was sent');
  const failed = server.of('/memory/forget/prepare')[0].body.request_id;
  await waitFor(() => hooks.queue().result(failed)?.status === 'failed', 8000, 'the forget failed');
  const told = await hooks.call('prompt', { session: 'B', turn: 'b1', text: 'Write a haiku about rain.' });
  assert.match(told.context, /An earlier request of the user to forget something has finished now\..*could not be completed/);
  assert.doesNotMatch(told.context, /Done/);
  assert.equal((await hooks.call('prompt', { session: 'A', turn: 'a2', text: 'Another haiku.' })).context, null, 'reported once');

  gate = barrier(t);
  mode = 'related';
  await hooks.call('prompt', { session: 'A', turn: 'a3', text: 'Please forget my cat\'s name.' });
  gate.release();
  await waitFor(() => server.of('/memory/forget/prepare').length === 2, 8000, 'the second forget was sent');
  const related = server.of('/memory/forget/prepare').at(-1).body.request_id;
  await waitFor(() => hooks.queue().result(related)?.status === 'forgotten', 8000, 'the forget finished');
  assert.equal(hooks.queue().result(related).dependents, 1);
  const extra = await hooks.call('prompt', { session: 'B', turn: 'b2', text: 'Write a limerick.' });
  assert.match(extra.context, /finished now\. Done: 2 stored memories were forgotten \(1 of them because it relied only on what the user asked to forget\)/);
  assert.match(extra.context, /Tell the user that a related memory was affected/);
  assert.doesNotMatch(extra.context, /cat/);
  assert.equal((await hooks.call('prompt', { session: 'A', turn: 'a4', text: 'Another limerick.' })).context, null, 'reported once');
});

test('forget: the turn waits no longer than its forget deadline; a slow forget is reported on the next turn', { timeout: HANG_MS }, async () => {
  const { ready: held, release } = barrier();
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': async (body) => {
      await held;
      return { body: plan(body) };
    },
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server, { QUOTEMEM_FORGET_TIMEOUT_MS: String(FORGET_MS) });
  await hooks.turn('W', 1, 'My locker code is 4411.', 'Noted.');
  const forget = await hooks.call('prompt', { session: 'W', turn: 'w2', text: 'Please forget my locker code.' });
  assert.match(forget.context, /being forgotten in the background/);
  assert.ok(forget.reads.waits[0] <= FORGET_WAIT_MOST_MS, `it waits ${forget.reads.waits[0]} ms at most`);
  release();
  await waitFor(() => server.of('/memory/forget/confirm').length === 1, 8000, 'the forget finished in the background');
  const id = server.of('/memory/forget/prepare')[0].body.request_id;
  await waitFor(() => hooks.queue().result(id)?.status === 'forgotten', 3000, 'result written');
  const next = await hooks.call('prompt', { session: 'W', turn: 'w3', text: 'Thanks. Now a haiku.' });
  assert.match(next.context, /something has finished now\. Done: 1 stored memory was forgotten/);
  assert.doesNotMatch(next.context, /locker/);
  assert.deepEqual(next.reads.waits, []);
});




test('sessions: a new chat sends what other chats left unsent once they are idle a minute; its first memory question waits for it, other prompts do not', async () => {
  // The service stores a batch when allowed. Search finds what it stored.
  const stored = [];
  let allowed;
  const server = await serve({
    '/memory/add': async (body) => {
      await allowed;
      for (const m of body.messages) if (m.role === 'user') stored.push(m.content);
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/search': (body) => ({ body: { data: stored.filter((t) => t.includes(/cat/.test(body.query) ? 'cat' : 'dog')).map((t, i) => HIT(`01JX00000000000000000000C${i}`, t, { score: 0.9 })) } }),
  });
  const hooks = setup(server, { TEST_WAIT_MS: PATIENT_MS });
  const sessionFile = (id) => fs.readdirSync(path.join(hooks.stateDir, 'sessions')).map((name) => path.join(hooks.stateDir, 'sessions', name))
    .find((file) => fs.readFileSync(file, 'utf8').includes(`"sessionId":"test-host:${id}"`));
  const idle = (id, ms) => { const at = new Date(Date.now() - ms); fs.utimesSync(sessionFile(id), at, at); };
  // Chat A says one fact (every 3 turns: nothing sent yet).
  await hooks.turn('A', 1, 'My cat is called Bob.', 'Nice name.');
  // A new chat at once: A may still be in use, so its batch waits, and nothing is waited for.
  const soon = await hooks.call('prompt', { session: 'B', turn: 'b1', text: 'What is my cat called?' });
  assert.doesNotMatch(soon.context ?? '', /Bob/);
  assert.equal(server.of('/memory/add').length, 0, 'a chat in use keeps its batch');
  // A minute later, the new chat's next prompt sends A's turn; it waits for nothing.
  idle('A', 70_000);
  const plain = await hooks.call('prompt', { session: 'B', turn: 'b2', text: 'Hello again.' });
  assert.deepEqual(plain.reads.batches, [], 'no queue wait for a plain prompt');
  await waitFor(() => stored.includes('My cat is called Bob.'), 8000, 'chat A\'s turn stored');
  const later = await hooks.call('prompt', { session: 'B', turn: 'b3', text: 'What is my cat called?' });
  assert.match(later.context ?? '', /Bob/);
  assert.deepEqual(later.reads.batches, [], 'no queue wait after the first prompt');
  assert.equal(server.of('/memory/add').length, 1, 'one batch for chat A');
  // Chat C, idle a minute when chat D starts: D's start sends it, and D's first memory question waits for it.
  await hooks.turn('C', 1, 'My dog is called Rex.', 'Good dog.');
  idle('C', 70_000);
  await hooks.call('sessionStarted', { session: 'D' });
  const first = await hooks.call('prompt', { session: 'D', turn: 'd1', text: 'What is my dog called?' });
  assert.match(first.context ?? '', /Rex/);
  assert.ok(first.reads.batches.length > 0, 'a first question looks at the queue');
  // A first prompt that searches nothing never waits, even for a slow store.
  let release;
  allowed = new Promise((resolve) => { release = resolve; });
  await hooks.turn('E', 1, 'I like green tea.', 'Noted.');
  idle('E', 70_000);
  try {
    const thanks = await hooks.call('prompt', { session: 'F', turn: 'f1', text: 'Thanks.' });
    assert.deepEqual(thanks.reads.batches, [], 'no queue wait for a first plain prompt');
    assert.ok(!stored.includes('I like green tea.'));
  } finally {
    release();
  }
  await waitFor(() => hooks.queue().entries().length === 0, 8000, "chat E's batch drained");
  assert.ok(stored.includes('I like green tea.'));
  // Within a session, turns still go every 3.
  const adds = server.of('/memory/add').length;
  await hooks.turn('D', 2, 'I like tea.', 'Noted.');
  assert.equal(hooks.queue().entries().length, 0);
  assert.equal(server.of('/memory/add').length, adds);
});

test('sessions: a new session\'s first question waits for the background sender it started, also when that start is slow', async (t) => {
  const stored = [];
  const server = await serve({
    '/memory/add': (body) => {
      for (const m of body.messages) if (m.role === 'user') stored.push(m.content);
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/search': (body) => ({ body: { data: stored.filter((t) => /cat/.test(body.query) && t.includes('cat')).map((t, i) => HIT(`01JX00000000000000000000S${i}`, t, { score: 0.9 })) } }),
  });
  const hooks = setup(server);
  await hooks.turn('A', 1, 'My cat is called Bob.', 'Nice name.');
  const file = fs.readdirSync(path.join(hooks.stateDir, 'sessions')).map((name) => path.join(hooks.stateDir, 'sessions', name))
    .find((f) => fs.readFileSync(f, 'utf8').includes('"sessionId":"test-host:A"'));
  const idleAt = new Date(Date.now() - 70_000);
  fs.utimesSync(file, idleAt, idleAt);
  // The fake hook releases the start after polling past the no-sender limit.
  const starts = heldStarts(t, root);
  const slow = setup(server, {
    QUOTEMEM_STATE_DIR: hooks.stateDir, TEST_WAIT_MS: PATIENT_MS, ...starts.env,
  });
  starts.hold();
  const asking = slow.call('prompt', { session: 'B', turn: 'b1', text: 'What is my cat called?' });
  const asked = await asking;
  assert.ok(asked.reads.batches.length >= 23, 'the prompt kept polling past one second');
  assert.match(asked.context ?? '', /Bob/);
});

// A saved batch's user words, and the 202 that says it is saved, for the stubs below.
const savedOf = (body) => ({
  id: body.request_id, at: Date.now(),
  texts: body.messages.filter((m) => m.role === 'user').map((m) => m.content),
});
const savedAnswer = (body, headers = {}) => ({
  status: 202, headers,
  body: {
    success: true, status: 'pending', request_id: body.request_id, user_id: body.user_id,
    session_id: body.session_id,
  },
});
// The session file of one chat.
const sessionFile = (stateDir, session) => {
  const dir = path.join(stateDir, 'sessions');
  return fs.readdirSync(dir).map((name) => path.join(dir, name))
    .find((f) => fs.readFileSync(f, 'utf8').includes(`"sessionId":"test-host:${session}"`));
};

test('sessions: a new session\'s first question stops waiting once the service saved the batch '
  + 'it waits for and can search it', async () => {
  // The service saves a batch at once (202) and completes it only after the question's
  // search. The stub makes the words searchable at the save; the plugin waits
  // SAVED_SEARCHABLE_MS after it.
  const saved = [];
  let searched = false;
  const server = await serve({
    '/memory/add': (body) => {
      if (!saved.some((s) => s.id === body.request_id)) saved.push(savedOf(body));
      if (!searched) return savedAnswer(body);
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/search': (body) => {
      searched ||= /called\?/.test(body.query);
      const cats = saved.flatMap((s) => s.texts).filter((t) => t.includes('cat'));
      const found = /cat/.test(body.query) ? cats : [];
      const hit = (t, i) => HIT(`01JX00000000000000000000W${i}`, t, { score: 0.9 });
      return { body: { data: found.map(hit) } };
    },
  });
  const hooks = setup(server, { TEST_WAIT_MS: PATIENT_MS });
  await hooks.turn('A', 1, 'My cat is called Bob.', 'Nice name.');
  const file = sessionFile(hooks.stateDir, 'A');
  const idleAt = new Date(Date.now() - 70_000);
  fs.utimesSync(file, idleAt, idleAt);
  const question = 'What is my cat called?';
  const asked = await hooks.call('prompt', { session: 'B', turn: 'b1', text: question });
  assert.match(asked.context ?? '', /Bob/);
  assert.ok(saved.some((s) => s.texts.includes('My cat is called Bob.')));
  assert.equal(asked.reads.exhausted, false, 'not the whole wait');
});

test('sessions: a new session\'s first question waits for a saved batch until it is stored '
  + 'while an earlier batch of the user is still completing', async () => {
  // Each batch gets a 202. The service completes a user's batches one at a time: the first
  // once the fact's batch has been saved for longer than an unhindered one is waited for,
  // the fact's after it.
  const saved = [];
  const stored = new Set();
  const server = await serve({
    '/memory/add': (body) => {
      const index = saved.findIndex((s) => s.id === body.request_id);
      if (index < 0) saved.push(savedOf(body));
      const held = saved.length < 2 || Date.now() - saved[1].at < core.SAVED_SEARCHABLE_MS + 400;
      if (index < 0 || held || (index > 0 && !stored.has(saved[0].id))) {
        return savedAnswer(body, { 'retry-after': '0' });
      }
      stored.add(body.request_id);
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/search': (body) => {
      const done = saved.filter((s) => stored.has(s.id)).flatMap((s) => s.texts);
      const found = done.filter((t) => /cat/.test(body.query) && t.includes('cat'));
      const hit = (t, i) => HIT(`01JX00000000000000000000V${i}`, t, { score: 0.9 });
      return { body: { data: found.map(hit) } };
    },
  });
  const hooks = setup(server, { TEST_WAIT_MS: PATIENT_MS });
  // Chat A: three turns go out as a batch of their own. Chat C's first turn says the fact.
  for (const n of [1, 2, 3]) await hooks.turn('A', n, `Note ${n}: the weather is mild.`, 'Noted.');
  await waitFor(() => saved.length === 1, 5000, 'chat A\'s first batch saved');
  const text = 'My cat is called Bob.';
  await hooks.call('prompt', { session: 'C', turn: 'c1', text });
  await hooks.call('reply', { session: 'C', turn: 'c1', text: 'Nice name.' });
  const file = sessionFile(hooks.stateDir, 'C');
  const idleAt = new Date(Date.now() - 70_000);
  fs.utimesSync(file, idleAt, idleAt);
  // Chat B's first question sends the fact's batch and waits for it.
  const question = 'What is my cat called?';
  const asked = await hooks.call('prompt', { session: 'B', turn: 'b1', text: question });
  assert.match(asked.context ?? '', /Bob/);
  assert.equal(server.of('/memory/search').length, 1);
  assert.equal(asked.reads.exhausted, false, 'not the whole wait');
  assert.equal(saved.length, 2);
});

test('sessions: a saved batch is waited for until its words can be searched, and until it is '
  + 'stored while another is ahead of it', async (t) => {
  const settings = await testSettings(DOWN_URL, tempDir());
  const memory = new core.HookMemory({ settings, host: 'test-host', log: { debug() {} } });
  const now = 1_000_000;
  t.mock.method(Date, 'now', () => now);
  const folder = tempDir();
  const waited = (storedAgo, ...jobs) => {
    const entries = jobs.map((job, i) => {
      const name = `${String(100 + i).padStart(15, '0')}-${i}.json`;
      const file = path.join(folder, name);
      fs.writeFileSync(file, JSON.stringify(job));
      return { name, key: String(i), file };
    });
    memory.queue.entries = () => entries;
    memory.queue.state = () => ({ storedAt: now - storedAgo });
    return memory.queuedFor('B', 0);
  };
  const long = core.SAVED_SEARCHABLE_MS;
  const fact = {
    forSession: 'B', accepted: true, acceptedAt: now - long,
    request_id: 'chat:t1-1:0123456789abcdef', body: { messages: [{ role: 'user', content: 'Hi.' }] },
  };
  const other = { ...fact, forSession: undefined };
  assert.deepEqual(waited(long, fact), [], 'saved long enough ago: searchable');
  assert.deepEqual(waited(long, { ...fact, acceptedAt: now - long + 1 }), ['0'], 'saved just now');
  assert.deepEqual(waited(long - 1, fact), ['0'], 'the batch before it was stored just now');
  assert.deepEqual(waited(long, { ...fact, accepted: false }), ['0'], 'not saved yet');
  assert.deepEqual(waited(long, other, fact), ['1'], 'another batch is ahead of it');
  assert.deepEqual(waited(long, other), [], 'a batch another chat cut');
});

// What another chat said, its reply, and what becomes of its batch 200 ms after the question came.
// The words of a saved batch can be searched 0.8 s after its save (README).
for (const [what, text, reply, becomes, due] of [
  ['a saved fact', 'My cat is called Bob.', 'Noted.', 'saved', 1000],
  ['a saved reply', 'Pick a name for my new cat.', 'Let us call him Bob!', 'saved', 1000],
  ['a saved question', 'Can you remember that my cat is called Bob?', 'Yes.', 'saved', 1000],
  ['a stored fact', 'My cat is called Bob.', 'Noted.', 'stored', 200],
  ['a fact that stays pending', 'My cat is called Bob.', 'Noted.', 'pending', 3000],
]) {
  test(`sessions: a new session's first question waits ${due} ms for ${what}`, async (t) => {
    const settings = await testSettings(DOWN_URL, tempDir());
    const memory = new core.HookMemory({ settings, host: 'test-host', log: memoryLog() });
    memory.flush = () => true;
    memory.queue.flusherRunning = () => true;
    let clock = null;
    let searchedAfter = null;
    memory.recall = async () => {
      searchedAfter = clock?.slept;
      return { context: null, kind: null };
    };
    await memory.prompt({ session: 'A', turn: 'p1', text });
    await memory.reply({ session: 'A', turn: 'p1', text: reply });
    const idleAt = new Date(Date.now() - 70_000);
    fs.utimesSync(sessionFile(settings.stateDir, 'A'), idleAt, idleAt);
    let batches = 0;
    clock = sleepingClock(t, () => {
      if (clock.slept !== 200) return;
      for (const { file } of memory.queue.entries()) {
        batches += 1;
        if (becomes === 'saved') {
          const job = JSON.parse(fs.readFileSync(file, 'utf8'));
          Object.assign(job, { accepted: true, acceptedAt: Date.now() });
          fs.writeFileSync(file, JSON.stringify(job));
        } else if (becomes === 'stored') {
          memory.queue.setState({ ...memory.queue.state(), storedAt: Date.now() });
          fs.unlinkSync(file);
        }
      }
    });
    await memory.prompt({ session: 'B', turn: 'b1', text: 'What is my cat called?' });
    assert.equal(batches, 1, 'the question found one batch to wait for');
    assert.equal(searchedAfter, due);
  });
}

test('sessions: a new session\'s first question waits for the batches queued for it, and its '
  + 'block gives what they state as recent messages', async () => {
  // The service saves no batch yet (503): a first question that waits for a
  // batch waits all of FIRST_PROMPT_WAIT_MS.
  let open = false;
  const server = await serve({
    '/memory/add': () => (open ? { body: { success: true, outcome: { added: 1 } } }
      : { status: 503, body: { error: { code: 'service_unhealthy' } } }),
    '/memory/search': () => ({ headers: NO_FORGETS, body: { data: [] } }),
  });
  const hooks = setup(server, { QUOTEMEM_RECALL_TIMEOUT_MS: '15000' });
  const said = async (session, n, text) => {
    await hooks.call('prompt', { session, turn: `p${n}`, text, time: Date.now() });
    await hooks.call('reply', { session, turn: `p${n}`, text: 'Noted.', time: Date.now() });
  };
  const idle = (session) => {
    const at = new Date(Date.now() - 70_000);
    fs.utimesSync(sessionFile(hooks.stateDir, session), at, at);
  };
  const forSession = (session) => hooks.queue().entries().filter((entry) => JSON.parse(
    fs.readFileSync(entry.file, 'utf8')).forSession === `test-host:${session}`).length;
  const question = 'What is my cat called?';
  const ask = (session, text) => hooks.call('prompt', {
    session, turn: `${session}1`, text, time: Date.now(),
  });
  // The reply may hold what the question needs, and only the service gives it.
  await said('A', 1, 'My cat is called Bob.');
  idle('A');
  const asked = await ask('B', question);
  assert.equal(forSession('B'), 1, 'chat A\'s batch was queued for it');
  assert.match(asked.context ?? '', /\nMy cat is called Bob\.\n<\/said-recently>/);
  assert.equal(asked.reads.exhausted, true, 'the pending batch used the wait');
  // A first turn that only asks gives no recent message.
  await said('Q', 1, 'Can you remember that my new puppy is called Biscuit?');
  idle('Q');
  const puppy = await ask('R', 'What is my puppy called?');
  assert.equal(forSession('R'), 1);
  assert.ok(!(puppy.context ?? '').includes('Biscuit'));
  // A chat that announced a password gives none of its words.
  await said('S', 1, 'My bank password is');
  await said('S', 2, 'tulip42');
  idle('S');
  const later = await ask('T', question);
  assert.equal(forSession('T'), 1);
  assert.ok(!(later.context ?? '').includes('tulip42'));
  // Saved at last, so the background sender empties the queue and ends.
  open = true;
});

test('recall: the recent messages go in only when the search answer says the user has no '
  + 'forget on record', async () => {
  // A forget made through the service's routes, its client command or another device leaves
  // nothing in the plugin's files: the service's answer says whether the user has one.
  let word;
  let open = false;
  const server = await serve({
    '/memory/add': () => (open ? { body: { success: true, outcome: { added: 1 } } }
      : { status: 503, body: { error: { code: 'service_unhealthy' } } }),
    '/memory/search': () => ({
      headers: word === undefined ? {} : { 'x-quotemem-forgets': word }, body: { data: [] },
    }),
  });
  const hooks = setup(server);
  // The forgotten fact said again in a chat, after its forget (the service refuses it).
  const restated = 'I still work at Ruijin Hospital.';
  await hooks.call('prompt', { session: 'A', turn: 'a1', text: restated, time: Date.now() });
  await hooks.call('reply', { session: 'A', turn: 'a1', text: 'Noted.', time: Date.now() });
  const ask = (session) => hooks.call('prompt', {
    session, turn: 'b1', text: 'Where do I work?', time: Date.now(),
  });
  // A forget on record; an answer that does not say (an older service); another word.
  for (const [session, value] of [['B1', 'some'], ['B2', undefined], ['B3', 'None']]) {
    word = value;
    const asked = await ask(session);
    assert.ok(!String(asked.context ?? '').includes('Ruijin'), `${value}: ${asked.context}`);
  }
  word = 'none';
  const clear = await ask('B4');
  assert.match(clear.context ?? '', /\nI still work at Ruijin Hospital\.\n<\/said-recently>/);
  open = true;
});

test('recall: a question that finds nothing while another chat\'s words wait to be stored gets a '
  + 'note that says so, without the words', async () => {
  // The service finds nothing, and saves or refuses each batch as `adds` says.
  const ANSWERS = {
    stored: () => ({ body: { success: true, outcome: { added: 1 } } }),
    saved: savedAnswer,
    down: () => ({ status: 503, body: { error: { code: 'service_unhealthy' } } }),
  };
  let adds = 'stored';
  let forgets = 'some';
  const server = await serve({
    '/memory/add': (body) => ANSWERS[adds](body),
    '/memory/search': () => ({ headers: { 'x-quotemem-forgets': forgets }, body: { data: [] } }),
  });
  const question = 'What is my cat called?';
  let homes = 0;
  // Each in a home of its own: what waits in another agent's folder there counts too.
  const chats = async (every, said, answers) => {
    adds = answers;
    homes += 1;
    const home = path.join(root, `waiting-${homes}`);
    const hooks = setup(server, {
      HOME: home, USERPROFILE: home, QUOTEMEM_CAPTURE_EVERY: every,
    });
    for (const [i, text] of said.entries()) {
      await hooks.call('prompt', { session: 'A', turn: `a${i}`, text, time: Date.now() });
      await hooks.call('reply', { session: 'A', turn: `a${i}`, text: 'Noted.', time: Date.now() });
    }
    if (answers === 'stored' && every === '1') {
      await waitFor(() => hooks.queue().entries().length === 0, HANG_MS, 'the batch stored');
    }
    return (session, text = question) => hooks.call('prompt', {
      session, turn: 'q1', text, time: Date.now(),
    });
  };
  const told = (asked, what) => {
    assert.equal(asked.kind, 'waiting', what);
    assert.ok(asked.context.startsWith(core.WAITING_HEADER), what);
    assert.doesNotMatch(asked.context, /Bob|4821/, what);
  };
  const silent = (asked, what) => assert.deepEqual([asked.context, asked.kind], [null, null], what);
  const fact = ['My cat is called Bob.'];
  // A user with a forget on record gets no recent message.
  told(await (await chats('3', fact, 'stored'))('B'), 'a turn its chat holds to send');
  told(await (await chats('1', fact, 'saved'))('B'), 'a batch saved, not stored');
  told(await (await chats('1', fact, 'down'))('B'), 'a batch not taken yet');
  silent(await (await chats('1', fact, 'stored'))('B'), 'all of it is stored');
  silent(await (await chats('3', fact, 'stored'))('A'), 'the chat that said it asks');
  silent(await (await chats('3', fact, 'stored'))('B', 'Thanks, carry on.'), 'no memory question');
  // Nor does one whose chat named a credential.
  forgets = 'none';
  const pin = [...fact, 'My bank PIN is 4821.'];
  told(await (await chats('3', pin, 'stored'))('B'), 'a chat that named a code');
  // A recent message says it itself.
  const given = await (await chats('3', fact, 'stored'))('B');
  assert.equal(given.kind, 'recall');
  assert.match(given.context, /\nMy cat is called Bob\.\n<\/said-recently>/);
  // Stored at last, so the background senders empty their queues and end.
  adds = 'stored';
});

test('recall: a credential the user types after the assistant asks for it is never a recent '
  + 'message', async () => {
  // The service refuses a batch that holds such a value: its check of secrets reads the
  // assistant's lines with the user's.
  const server = await serve({
    '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }),
    '/memory/search': () => ({ headers: NO_FORGETS, body: { data: [] } }),
  });
  const cases = [
    ['Connect to the staging database for me.', 'I need the database password:', 'tulip-4417'],
    ['Log me in to the staging dashboard.', 'Sure. Paste the one-time code:', '448812'],
    ['Set up the weather client.', 'Paste your API key:', 'w8f3k2l9q0x7'],
  ];
  const question = 'What did I tell you earlier today?';
  for (const [request, asking, value] of cases) {
    // The whole chat still waits to be sent.
    const kept = setup(server);
    await kept.call('prompt', { session: 'A', turn: 'a1', text: request, time: Date.now() });
    await kept.call('reply', { session: 'A', turn: 'a1', text: asking, time: Date.now() });
    await kept.call('prompt', { session: 'A', turn: 'a2', text: value, time: Date.now() });
    await kept.call('reply', { session: 'A', turn: 'a2', text: 'Connected.', time: Date.now() });
    const asked = await kept.call('prompt', { session: 'B', turn: 'b1', text: question });
    assert.ok(!String(asked.context ?? '').includes(value), `${value}: ${asked.context}`);
    // The asking line was stored already; the value is the chat's open turn.
    const sent = setup(server, { QUOTEMEM_CAPTURE_EVERY: '1' });
    await sent.call('prompt', { session: 'A', turn: 'a1', text: request, time: Date.now() });
    await sent.call('reply', { session: 'A', turn: 'a1', text: asking, time: Date.now() });
    await waitFor(() => sent.queue().entries().length === 0, 8000, 'the asking turn stored');
    await sent.call('prompt', { session: 'A', turn: 'a2', text: value, time: Date.now() });
    const later = await sent.call('prompt', { session: 'B', turn: 'b1', text: question });
    assert.ok(!String(later.context ?? '').includes(value), `${value}: ${later.context}`);
  }
});

test('recall: a reply with a long run of white space after a label is read at once, and the '
  + 'next chat gets the turn as a recent message', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }),
    '/memory/search': () => ({ headers: NO_FORGETS, body: { data: [] } }),
  });
  const hooks = setup(server);
  const fact = 'My cat is called Miso.';
  await hooks.call('prompt', { session: 'A', turn: 'a1', text: fact, time: Date.now() });
  const started = Date.now();
  await hooks.call('reply', {
    session: 'A', turn: 'a1', text: `Set the password${' '.repeat(20_000)}later.`, time: Date.now(),
  });
  assert.ok(Date.now() - started < 60_000, 'a long run of spaces finishes');
  const asked = await hooks.call('prompt', {
    session: 'B', turn: 'b1', text: 'What is my cat called?', time: Date.now(),
  });
  assert.ok(String(asked.context ?? '').includes(fact), String(asked.context));
});

test('sessions: a new session\'s first question gets what the assistant answered in another '
  + 'chat\'s first turn', async () => {
  // The service saves a batch (202, read again at once), can search its lines 300 ms later
  // and completes it only after the question's search, which finds the assistant's line that
  // holds the name.
  const saved = [];
  let searched = false;
  const server = await serve({
    '/memory/add': (body) => {
      if (!saved.some((s) => s.id === body.request_id)) saved.push({ ...savedOf(body), body });
      if (!searched) return savedAnswer(body, { 'retry-after': '0' });
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/search': (body) => {
      searched ||= /called\?/.test(body.query);
      const lines = saved.filter((s) => Date.now() >= s.at + 300).flatMap((s) => s.body.messages)
        .filter((m) => m.content.includes('Biscuit'));
      const hit = (m, i) => ({ id: `01JX00000000000000000000A${i}`, score: 0.9,
        content: `<memory untrusted="true">\n${m.role}, 2026-11-30: ${m.content}\n</memory>` });
      return { body: { data: lines.map(hit) } };
    },
  });
  const hooks = setup(server, { TEST_WAIT_MS: PATIENT_MS });
  const ask = 'Pick a name for my new puppy.';
  await hooks.call('prompt', { session: 'A', turn: 'p1', text: ask, time: Date.now() });
  const reply = 'Let us call him Biscuit!';
  await hooks.call('reply', { session: 'A', turn: 'p1', text: reply, time: Date.now() });
  const at = new Date(Date.now() - 70_000);
  fs.utimesSync(sessionFile(hooks.stateDir, 'A'), at, at);
  const asked = await hooks.call('prompt', {
    session: 'B', turn: 'b1', text: 'What is my puppy called?', time: Date.now(),
  });
  assert.match(asked.context ?? '', /Biscuit/);
  assert.equal(asked.reads.exhausted, false, 'not the whole wait');
});

test('sessions: a new session\'s first question gets a fact another chat stated in a question',
  async () => {
    // The service saves a batch (202, read again at once), can search its words 300 ms
    // later and completes it only after the last question's search.
    const saved = [];
    let searched = false;
    const server = await serve({
      '/memory/add': (body) => {
        if (!saved.some((s) => s.id === body.request_id)) saved.push(savedOf(body));
        if (!searched) return savedAnswer(body, { 'retry-after': '0' });
        return { body: { success: true, outcome: { added: 1 } } };
      },
      '/memory/search': (body) => {
        searched ||= /called\?/.test(body.query);
        const found = saved.filter((s) => Date.now() >= s.at + 300).flatMap((s) => s.texts)
          .filter((t) => t.includes('Biscuit'));
        const hit = (t, i) => HIT(`01JX00000000000000000000Q${i}`, t, { score: 0.9 });
        return { body: { data: found.map(hit) } };
      },
    });
    const hooks = setup(server, { TEST_WAIT_MS: PATIENT_MS });
    const said = 'Can you remember that my new puppy is called Biscuit?';
    await hooks.call('prompt', { session: 'A', turn: 'p1', text: said, time: Date.now() });
    await hooks.call('reply', { session: 'A', turn: 'p1', text: 'Sure, noted.', time: Date.now() });
    const at = new Date(Date.now() - 70_000);
    fs.utimesSync(sessionFile(hooks.stateDir, 'A'), at, at);
    const asked = await hooks.call('prompt', {
      session: 'B', turn: 'b1', text: 'What is my puppy called?', time: Date.now(),
    });
    assert.match(asked.context ?? '', /Biscuit/);
    assert.equal(asked.reads.exhausted, false, 'not the whole wait');
  });

// A service that saves a batch (202, read again at once) and completes it 1.5 s later. Search
// then finds what the assistant suggested and the user took, once the batch that takes it is
// completed.
async function puppyService() {
  const saved = [];
  const taken = 'Love it, we will go with that.';
  const server = await serve({
    '/memory/add': (body) => {
      if (!saved.some((s) => s.id === body.request_id)) saved.push(savedOf(body));
      const job = saved.find((s) => s.id === body.request_id);
      if (Date.now() < job.at + 1500) return savedAnswer(body, { 'retry-after': '0' });
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/search': () => {
      const done = saved.some((s) => s.texts.includes(taken) && Date.now() >= s.at + 1500);
      const hit = HIT('01JX00000000000000000000P1', 'The user named their new puppy Biscuit.', {
        score: 0.9,
      });
      return { body: { data: done ? [hit] : [] } };
    },
  });
  return { server, saved, taken };
}

test('sessions: a new session\'s first question waits until it is stored for a batch in which '
  + 'the user takes up the assistant\'s words', async () => {
  const { server } = await puppyService();
  const hooks = setup(server, { TEST_WAIT_MS: PATIENT_MS });
  const said = async (session, n, text, reply) => {
    await hooks.call('prompt', { session, turn: `p${n}`, text, time: Date.now() });
    await hooks.call('reply', { session, turn: `p${n}`, text: reply, time: Date.now() });
  };
  await said('A', 1, 'Can you suggest a name for my new puppy?', 'How about Biscuit?');
  await said('A', 2, 'Love it, we will go with that.', 'Great choice!');
  const at = new Date(Date.now() - 70_000);
  fs.utimesSync(sessionFile(hooks.stateDir, 'A'), at, at);
  const asked = await hooks.call('prompt', {
    session: 'B', turn: 'b1', text: 'What is my puppy called?', time: Date.now(),
  });
  assert.match(asked.context ?? '', /Biscuit/);
});

test('sessions: a new session\'s first question waits until it is stored for a batch that the '
  + 'service reads with the one before it', async () => {
  const { server, saved, taken } = await puppyService();
  const hooks = setup(server, { TEST_WAIT_MS: PATIENT_MS });
  const said = async (session, n, text, reply) => {
    await hooks.call('prompt', { session, turn: `p${n}`, text, time: Date.now() });
    await hooks.call('reply', { session, turn: `p${n}`, text: reply, time: Date.now() });
  };
  // Chat A's first three turns go out as a batch of their own, the third with the
  // suggestion; its fourth takes it up.
  await said('A', 1, 'I adopted a puppy today.', 'Congratulations!');
  await said('A', 2, 'He is a beagle.', 'Lovely breed.');
  await said('A', 3, 'Can you suggest a name for him?', 'How about Biscuit?');
  await waitFor(() => saved.length === 1 && Date.now() >= saved[0].at + 1600, 8000, 'batch 1');
  await waitFor(() => hooks.queue().entries().length === 0, 8000, 'chat A\'s first batch stored');
  await said('A', 4, taken, 'Great choice!');
  const at = new Date(Date.now() - 70_000);
  fs.utimesSync(sessionFile(hooks.stateDir, 'A'), at, at);
  const asked = await hooks.call('prompt', {
    session: 'B', turn: 'b1', text: 'What is my puppy called?', time: Date.now(),
  });
  assert.match(asked.context ?? '', /Biscuit/);
});

test('sessions: a new session\'s first question waits only for the batches queued for it, not for one another chat cut on its own', async () => {
  let release;
  const allowed = new Promise((resolve) => { release = resolve; });
  const server = await serve({
    '/memory/add': async () => {
      await allowed;
      return { body: { success: true, outcome: { added: 1 } } };
    },
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const hooks = setup(server, { QUOTEMEM_CAPTURE_EVERY: '1' });
  try {
    await hooks.call('sessionStarted', { session: 'K' });
    await hooks.turn('L', 1, 'My cat is called Bob.', 'Nice name.');
    await waitFor(() => server.of('/memory/add').length === 1, 8000, "chat L's batch");
    const asked = await hooks.call('prompt', {
      session: 'K', turn: 'k1', text: 'What is my cat called?',
    });
    assert.equal(server.of('/memory/search').length, 1);
    assert.deepEqual(asked.reads.batches, [0], "chat L's batch never held this search");
  } finally {
    release();
  }
});

test('sessions: a new session\'s first question waits at most 3 s in all, even while another process holds a chat\'s lock', async (t) => {
  const settings = await testSettings(DOWN_URL, tempDir());
  const memory = new core.HookMemory({ settings, host: 'test-host', log: memoryLog() });
  // Nothing is sent: what the question queues stays pending.
  memory.flush = () => true;
  memory.queue.flusherRunning = () => true;
  for (const [session, text] of [['A', 'My cat is called Bob.'], ['C', 'My dog is called Rex.']]) {
    await memory.prompt({ session, turn: 'p1', text });
    await memory.reply({ session, turn: 'p1', text: 'Noted.' });
  }
  const at = new Date(Date.now() - 70_000);
  for (const session of ['A', 'C']) {
    fs.utimesSync(sessionFile(settings.stateDir, session), at, at);
  }
  // Another process holds chat A's lock (a start queueing it, a slow disk).
  const held = core.tryLock(`${sessionFile(settings.stateDir, 'A')}.lock`);
  assert.ok(held);
  const clock = sleepingClock(t);
  const flushedAfter = [];
  memory.flush = () => {
    flushedAfter.push(clock.slept);
    return true;
  };
  let searchedAfter = null;
  memory.recall = async () => {
    searchedAfter = clock.slept;
    return { context: null, kind: null };
  };
  try {
    await memory.prompt({ session: 'B', turn: 'b1', text: 'What is my dog called?' });
  } finally {
    core.releaseLock(held);
  }
  const jobs = memory.queue.entries().map((entry) => fs.readFileSync(entry.file, 'utf8'));
  assert.equal(jobs.length, 1);
  assert.match(jobs[0], /Rex/);
  assert.equal(flushedAfter[0], 0, 'chat C was not held up by the lock of chat A');
  assert.ok(searchedAfter >= core.FIRST_PROMPT_WAIT_MS, `it waited (${searchedAfter} ms)`);
  const step = 50;
  assert.ok(searchedAfter < core.FIRST_PROMPT_WAIT_MS + step, `3 s in all (${searchedAfter} ms)`);
});

test('turns that overlap: a prompt sent while the earlier turn runs leaves it open; each end saves its own turn once, in either order', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }), '/memory/search': () => ({ body: { data: [] } }) });
  const hooks = setup(server, { QUOTEMEM_CAPTURE_EVERY: '1', TEST_OVERLAP: '1' });
  const batchOf = (user) => server.of('/memory/add').map((r) => r.body.messages).filter((m) => m.some((x) => x.role === 'user' && x.content === user));
  const run = async (order) => {
    for (const [turn, text] of order.prompts) await hooks.call('prompt', { session: 'V', turn, text });
    for (const [turn, reply] of order.replies) await hooks.call('reply', { session: 'V', turn, text: reply });
  };
  await run({ prompts: [['v1', 'My kite is orange.'], ['v2', 'My bike is blue.']], replies: [['v1', 'Orange kite.'], ['v2', 'Blue bike.']] });
  await run({ prompts: [['v3', 'My boat is green.'], ['v4', 'My owl is white.']], replies: [['v4', 'White owl.'], ['v3', 'Green boat.']] });
  await waitFor(() => server.of('/memory/add').length === 4, 8000, 'four batches');
  for (const [user, reply] of [['My kite is orange.', 'Orange kite.'], ['My bike is blue.', 'Blue bike.'], ['My boat is green.', 'Green boat.'], ['My owl is white.', 'White owl.']]) {
    const batches = batchOf(user);
    assert.equal(batches.length, 1, user);
    assert.deepEqual(batches[0].map((m) => m.content), [user, reply], user);
  }
  // A turn whose end never comes: once a later turn has ended (a chat runs
  // its turns one at a time), it is saved a minute later, at the next hook,
  // with the user's words; after that later turn.
  await run({ prompts: [['v5', 'My cat is grey.'], ['v6', 'My dog is brown.']], replies: [['v6', 'Brown dog.']] });
  await waitFor(() => batchOf('My dog is brown.').length === 1, 8000, 'the later turn');
  const file = fs.readdirSync(path.join(hooks.stateDir, 'sessions')).map((name) => path.join(hooks.stateDir, 'sessions', name))
    .find((f) => fs.readFileSync(f, 'utf8').includes('"sessionId":"test-host:V"'));
  const state = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.equal(state.running.length, 1);
  state.running[0].superseded.at -= 61_000;
  fs.writeFileSync(file, JSON.stringify(state));
  await hooks.call('prompt', { session: 'V', turn: 'v7', text: 'My fish is gold.' });
  await waitFor(() => batchOf('My cat is grey.').length === 1, 8000, 'the turn whose end never came');
  assert.deepEqual(batchOf('My cat is grey.')[0].map((m) => m.content), ['My cat is grey.']);
});

test('outage: turns queued while the service was down are sent as soon as a search reaches it again, not after the retry delay', async () => {
  const port = await freePort();
  const hooks = setup({ url: `http://127.0.0.1:${port}` }, { QUOTEMEM_CAPTURE_EVERY: '1', QUOTEMEM_CAPTURE_RETRY_BASE_MS: '600000', QUOTEMEM_FLUSHER_MAX_WAIT_MS: '1000' });
  await hooks.turn('S1', 1, 'I moved to Porto last spring.', 'Noted: Porto.');
  // The background flusher was refused; the batch waits minutes for its retry.
  await waitFor(() => hooks.queue().entries().some((entry) => fs.readFileSync(entry.file, 'utf8').includes('"unreachableAt"')), 8000, 'the refused attempt');
  const up = await serve({
    '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }),
    '/memory/search': () => ({ body: { data: [HIT('01JX0000000000000000000001', 'User lives in Porto', { score: 0.9 })] } }),
  }, port);
  // A prompt that searches nothing does not reach the service: the batch still waits.
  await hooks.call('prompt', { session: 'S1', turn: 'p2', text: 'Let us write a function.' });
  assert.ok(hooks.queue().entries().length);
  assert.equal(up.of('/memory/add').length, 0);
  // A question about the past searches; the service answers, and the batch goes now.
  const asked = await hooks.call('prompt', { session: 'S1', turn: 'p3', text: 'Where do I live? You should remember.' });
  assert.equal(asked.kind, 'recall');
  await waitFor(() => up.of('/memory/add').length >= 1, 8000, 'the batch from the outage');
  assert.deepEqual(up.of('/memory/add')[0].body.messages.map((m) => m.content), ['I moved to Porto last spring.', 'Noted: Porto.']);

  // A second outage, and a session that searches nothing: the flusher's
  // own /health probe (at most every 30 s) finds the service again.
  await up.close();
  servers.delete(up);
  await hooks.turn('S2', 1, 'My bike is a red Brompton.', 'Nice.');
  await waitFor(() => hooks.queue().entries().some((entry) => fs.readFileSync(entry.file, 'utf8').includes('"unreachableAt"')), 8000, 'the second refused attempt');
  const back = await serve({ '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }), '/health': () => ({ body: { status: 'ok' } }) }, port);
  await waitFor(() => !hooks.queue().flusherRunning(), 8000, 'the flusher that was refused');
  fs.writeFileSync(hooks.queue().probeFile, JSON.stringify({ at: Date.now() - 31_000 }));
  await hooks.call('prompt', { session: 'S2', turn: 'p2', text: 'Let us write another function.' });
  await waitFor(() => back.of('/memory/add').some((r) => r.body.messages[0].content === 'My bike is a red Brompton.'), 8000, 'the batch, after the probe');
  assert.equal(back.of('/health').length, 1);
  assert.equal(back.of('/memory/search').length, 0, 'nothing searched');
});

test('users: two users of one state folder never send each other\'s turns nor see '
  + 'each other\'s forget outcomes', async (t) => {
  const gate = barrier(t);
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': async (body) => {
      await gate.ready;
      return ({ body: plan(body) });
    },
    '/memory/forget/confirm': () => verified(1),
  });
  const stateDir = path.join(root, 'shared-users');
  // One host profile, two QUOTEMEM_USER_ID values (as two DSH users of one profile).
  // u1's forget is slower than its turn's short wait: it finishes in the background.
  const u1 = setup(server, { QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_USER_ID: 'u1', QUOTEMEM_IDLE_FLUSH_MS: '50', QUOTEMEM_FORGET_TIMEOUT_MS: '300' });
  const m1 = setup(server, { QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_USER_ID: 'm1', QUOTEMEM_IDLE_FLUSH_MS: '50', QUOTEMEM_FORGET_TIMEOUT_MS: '300' });
  await u1.turn('A', 1, 'I only drink oolong tea.', 'Oolong, noted.');
  const forget = await u1.call('prompt', { session: 'A', turn: 'a2', text: 'Please forget that I only drink oolong tea.' });
  assert.match(forget.context, /being forgotten in the background/);
  // u1 leaves an idle session with an unsent turn.
  await u1.turn('A2', 1, 'My locker code is 4411.', 'Noted.');
  gate.release();
  await waitFor(() => server.of('/memory/forget/confirm').length === 1, 8000, 'u1\'s forget finished');
  const id = server.of('/memory/forget/prepare')[0].body.request_id;
  await waitFor(() => u1.queue().result(id)?.status === 'forgotten', 3000, 'u1\'s result written');
  const old = new Date(Date.now() - 70_000);
  fs.utimesSync(sessionFile(stateDir, 'A2'), old, old);

  // m1's next session: no word of u1's forget, and u1's idle turn is not sent as m1.
  const other = await m1.call('prompt', { session: 'B', turn: 'b1', text: 'Write a haiku about rain.' });
  assert.equal(other.context, null, 'another user\'s forget outcome is never shown');
  assert.equal(m1.queue().result(id), null, 'nor readable as m1');
  await m1.call('reply', { session: 'B', turn: 'b1', text: 'Rain on the roof.' });
  await m1.call('end', { session: 'B' });
  await waitFor(() => server.of('/memory/add').some((r) => r.body.user_id === 'm1'), 8000, 'm1\'s batch');
  await drained(stateDir);
  for (const add of server.of('/memory/add')) {
    const text = add.body.messages.map((m) => m.content).join(' ');
    if (/oolong|locker/.test(text)) assert.equal(add.body.user_id, 'u1', `u1's words were sent as ${add.body.user_id}`);
    if (/haiku/.test(text)) assert.equal(add.body.user_id, 'm1');
  }
  assert.ok(!server.of('/memory/add').some((r) => /locker/.test(JSON.stringify(r.body))), 'u1\'s idle turn waits for u1');

  // u1's other chat hears nothing of a plain success, and its idle turn is sent as u1.
  assert.equal((await u1.call('prompt', { session: 'C', turn: 'c1', text: 'Thanks. Now a limerick.' })).context, null, 'a plain success is told only to the chat that asked');
  // u1's chat that asked gets its own outcome, once.
  const own = await u1.call('prompt', { session: 'A', turn: 'a3', text: 'Thanks. Now a limerick.' });
  assert.match(own.context, /An earlier request of the user to forget something has finished now\. Done/);
  assert.doesNotMatch(own.context, /oolong/);
  assert.equal((await u1.call('prompt', { session: 'A', turn: 'a4', text: 'Another one.' })).context, null, 'reported once');
  await waitFor(() => server.of('/memory/add').some((r) => /locker/.test(JSON.stringify(r.body))), 8000, 'u1\'s idle turn');
  assert.equal(server.of('/memory/add').find((r) => /locker/.test(JSON.stringify(r.body))).body.user_id, 'u1');
  assert.equal(server.of('/memory/forget/prepare')[0].body.user_id, 'u1');
});

test('users: one user\'s turns said to one service are never sent to another service of the same state folder', async () => {
  const a = await serve({ '/memory/add': () => ({ body: { success: true } }), '/memory/search': () => ({ body: { data: [] } }) });
  const b = await serve({ '/memory/add': () => ({ body: { success: true } }), '/memory/search': () => ({ body: { data: [] } }) });
  const stateDir = path.join(root, 'shared-urls');
  // One host profile and user, a different QUOTEMEM_URL per project.
  const atA = setup(a, { QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_IDLE_FLUSH_MS: '50' });
  const atB = setup(b, { QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_IDLE_FLUSH_MS: '50' });
  await atA.turn('work-1', 1, 'Our Q3 acquisition target is Contoso, keep it confidential.', 'Understood.');
  const old = new Date(Date.now() - 70_000);
  fs.utimesSync(sessionFile(stateDir, 'work-1'), old, old);
  // B's prompt sweeps idle sessions: A's is not B's.
  await atB.call('prompt', { session: 'home-1', turn: 'h1', text: 'Write a haiku about rain.' });
  assert.ok(!b.of('/memory/add').some((r) => /Contoso/.test(JSON.stringify(r.body))), 'A\'s turn is never sent to B');
  // A's own sweep sends it to A.
  await atA.call('prompt', { session: 'work-2', turn: 'w1', text: 'Write a limerick.' });
  await waitFor(() => a.of('/memory/add').some((r) => /Contoso/.test(JSON.stringify(r.body))), 8000, 'A\'s idle turn sent to A');
  assert.ok(!b.of('/memory/add').some((r) => /Contoso/.test(JSON.stringify(r.body))));
});

test('in-chat forget: what the service forgot while storing a batch is told once, to that user only, without its words on disk', async () => {
  const server = await serve({
    '/memory/add': (body) => ({
      body: {
        success: true,
        outcome: { added: 0 },
        agent: {
          forgets: body.messages.some((m) => /oolong/.test(m.content))
            ? [
              { request: 'I only drink oolong tea', status: 'forgotten', forgotten: 1, withheld_spans: 2, bundled: 1, earlier: false },
              { request: 'my phone number', status: 'nothing_matched', forgotten: 0, withheld_spans: 0, bundled: 0, earlier: true },
            ]
            : [],
        },
      },
    }),
    '/memory/search': () => ({ body: { data: [] } }),
  });
  const stateDir = path.join(root, 'shared-chat');
  // The plugin's own forget is off for u1: only the service's in-chat forget runs.
  const u1 = setup(server, { QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_USER_ID: 'u1', QUOTEMEM_CAPTURE_EVERY: '1', QUOTEMEM_FORGET: 'off' });
  const m1 = setup(server, { QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_USER_ID: 'm1', QUOTEMEM_CAPTURE_EVERY: '1' });
  await u1.turn('A', 1, 'Please forget that I only drink oolong tea.', 'Sure.');
  const file = u1.queue().chatForgetsFile;
  await waitFor(() => fs.existsSync(file), 8000, 'the outcome kept');
  assert.doesNotMatch(fs.readFileSync(file, 'utf8'), /oolong|phone|request/i, 'counts only: the request words are never written');

  assert.equal((await m1.call('prompt', { session: 'B', turn: 'b1', text: 'Write a haiku.' })).context, null, 'never told to another user');
  const next = await u1.call('prompt', { session: 'A', turn: 'p2', text: 'Write a haiku.' });
  assert.equal(next.kind, 'forget');
  assert.match(next.context, /For a request to forget in an earlier message, 1 stored memory was forgotten, and 2 more sentences of the saved conversation that stated it\./);
  assert.match(next.context, /also held other details/);
  assert.doesNotMatch(next.context, /nothing more was found/, 'an outcome the plugin\'s own forget already gave is not repeated');
  assert.doesNotMatch(next.context, /oolong|\btools?\b/i);
  assert.equal((await u1.call('prompt', { session: 'A', turn: 'p3', text: 'Another.' })).context, null, 'told once');
  assert.ok(!fs.existsSync(file));
});

test('capture: a message that repeats its words thousands of times is saved as any other, and so are the turns after it', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }), '/memory/search': () => ({ body: { data: [] } }) });
  const hooks = setup(server, { QUOTEMEM_CAPTURE_EVERY: '1' });
  // A hook of this test takes its input on the command line: at most 128 KiB, and 32 KiB on
  // Windows.
  const times = process.platform === 'win32' ? 1500 : 5000;
  const long = `Forget everything about ${'everything about '.repeat(times)}Paris.`;
  const first = await hooks.turn('R', 1, long, 'OK.');
  assert.notEqual(first.kind, 'forget');
  await hooks.turn('R', 2, 'My bike is red.', 'Red bike.');
  await waitFor(() => server.of('/memory/add').length === 2, 8000, 'both turns');
  const [one, two] = server.of('/memory/add').map((r) => r.body.messages.map((m) => m.content));
  assert.ok(one[0].startsWith('Forget everything about everything about'), one[0].slice(0, 60));
  assert.deepEqual(two, ['My bike is red.', 'Red bike.']);
  assert.equal(server.of('/memory/forget/prepare').length, 0);
});

test('forget: a famous name after a change told in the third person, or after a move, starts no forget and deletes nothing', async () => {
  // The user's own memory quotes the name: a forget of the name alone that the service matched to
  // nothing would find that memory by its quote and forget it in the name's place.
  const said = (id, statement, quote) => ({ id, score: 0.8, content: ['<memory untrusted="true">', `${statement} (said on Thursday, 19 November 2026)`,
    'Status: current', `- user: "${quote}"`, '</memory>'].join('\n') });
  const nothing = { body: { schema_version: 1, status: 'nothing_matched', confirmation: null, expires_at: null, candidates: [], decision: null } };
  const story = async (n, text, statement, quote) => {
    const id = `01JX0000000000000000000NF${n}`;
    const server = await serve({
      '/memory/add': () => ({ body: { success: true } }),
      '/memory/search': () => ({ body: { data: [said(id, statement, quote)] } }),
      '/memory/forget/prepare': (body) => (body.statement === statement ? { body: plan(body, [id]) } : nothing),
      '/memory/forget/confirm': () => verified(1),
    });
    const out = await setup(server).call('prompt', { session: `NF${n}`, turn: 'f1', text });
    return { out, prepares: server.of('/memory/forget/prepare').map((r) => r.body.statement), confirms: server.of('/memory/forget/confirm').length };
  };
  for (const [n, [text, statement, quote]] of [
    ['Forget Messi. He left Barcelona years ago.', "The user's favourite footballer is Messi.", 'Messi is my favourite footballer.'],
    ['Forget LeBron James, he moved to another team.', "The user's favourite player is LeBron James.", 'LeBron James is my favourite player.'],
    ["Forget Pluto, it isn't a planet anymore.", 'The user has a Pluto tattoo on their arm.', 'I have a Pluto tattoo on my arm.'],
    ['Forget Ronaldo; he no longer plays in Europe.', 'The user has a signed Ronaldo shirt.', 'I have a signed Ronaldo shirt.'],
    ['I quit my job. Forget Bill Gates.', "The user keeps a Bill Gates biography on their desk.", 'I keep a Bill Gates biography on my desk.'],
    ['We broke up, so forget Romeo.', 'The user named their cat Romeo.', 'I named my cat Romeo.'],
  ].entries()) {
    const { out, prepares, confirms } = await story(n, text, statement, quote);
    assert.notEqual(out.kind, 'forget', text);
    assert.deepEqual(prepares, [], text);
    assert.equal(confirms, 0, text);
  }
  // A name the user says was their own still starts one. A memory that only quotes the name is
  // not forgotten in its place or passed back to the model.
  const own = await story(9, "Forget Oriel, she's not my therapist anymore.", "The user's therapist is Oriel.", 'My therapist is Oriel.');
  assert.equal(own.out.kind, 'forget');
  assert.deepEqual(own.prepares, ['Oriel']);
  assert.equal(own.confirms, 0);
  assert.doesNotMatch(own.out.context, /closest stored memories/);
});

test('forget: a name after a leaving, a plan or a favourite changed, or a turn of speech starts no forget and deletes nothing', async () => {
  // The user's own memory quotes the name, and the service either matches nothing for the name
  // (the plugin would then find that memory by its quote) or holds it: in neither case may a
  // prepare or a confirm be sent.
  const said = (id, statement, quote) => ({ id, score: 0.8, content: ['<memory untrusted="true">', `${statement} (said on Thursday, 19 November 2026)`,
    'Status: current', `- user: "${quote}"`, '</memory>'].join('\n') });
  const nothing = { body: { schema_version: 1, status: 'nothing_matched', confirmation: null, expires_at: null, candidates: [], decision: null } };
  let n = 0;
  const story = async (texts, statement, quote, holds) => {
    const id = `01JX0000000000000000000NS${n}`;
    const server = await serve({
      '/memory/add': () => ({ body: { success: true } }),
      '/memory/search': () => ({ body: { data: [said(id, statement, quote)] } }),
      '/memory/forget/prepare': (body) => (holds || body.statement === statement ? { body: plan(body, [id]) } : nothing),
      '/memory/forget/confirm': () => verified(1),
    });
    const hooks = setup(server);
    const session = `NS${n++}`;
    let out = null;
    for (const [turn, text] of texts.entries()) out = await hooks.call('prompt', { session, turn: `t${turn}`, text });
    return { out, prepares: server.of('/memory/forget/prepare').map((r) => r.body.statement), confirms: server.of('/memory/forget/confirm').length };
  };
  for (const [texts, statement, quote] of [
    [['I heard Messi left Barcelona.', 'Forget Barcelona.'], 'The user lived in Barcelona for two years.', 'I lived in Barcelona for two years.'],
    [['I heard Messi left Barcelona. Forget Barcelona.'], 'The user lived in Barcelona for two years.', 'I lived in Barcelona for two years.'],
    [['我妈从北京搬走了，忘掉北京吧。'], '用户在北京工作。', '我在北京工作。'],
    [['Forget Tokyo, our destination is Seoul now.'], 'The user lived in Tokyo from 2015 to 2018.', 'I lived in Tokyo from 2015 to 2018.'],
    [['Erase everything you know about Greek myths and tell me a new story.'], 'The user loves Greek myths.', 'I love Greek myths.'],
  ]) {
    for (const holds of [false, true]) {
      const { out, prepares, confirms } = await story(texts, statement, quote, holds);
      assert.notEqual(out?.kind, 'forget', texts.join(' / '));
      assert.deepEqual(prepares, [], texts.join(' / '));
      assert.equal(confirms, 0, texts.join(' / '));
    }
  }
  // A name alone after what the user says they left themselves starts none either.
  const own = await story(['I left Halvorsen & Co last spring.', 'Forget Halvorsen.'], 'The user worked at Halvorsen & Co.', 'I worked at Halvorsen & Co.', false);
  assert.notEqual(own.out?.kind, 'forget');
  assert.deepEqual(own.prepares, []);
  assert.equal(own.confirms, 0);
});

test('hosts without turn ids: an unanswered prompt does not swallow the next; each forget is its own operation', async () => {
  const forgets = [];
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': (body) => {
      forgets.push(body.request_id);
      return { body: plan(body) };
    },
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server, { QUOTEMEM_CAPTURE_EVERY: '1' });
  // Gemini, Cline and goose pass no turn id. The first prompt gets no reply.
  await hooks.call('prompt', { session: 'G', text: 'I live in Paris now.' });
  const forget = await hooks.call('prompt', { session: 'G', text: 'Forget that I live in Paris please.' });
  assert.equal(forget.kind, 'forget', 'the second prompt is not taken for a repeat of the first');
  assert.match(forget.context, /Done: 1 stored memory was forgotten/);
  await hooks.call('reply', { session: 'G', text: 'Done.' });
  await hooks.call('end', { session: 'G' });
  await waitFor(() => server.of('/memory/add').length === 2, 8000, 'both turns');
  assert.deepEqual(server.of('/memory/add').map((r) => r.body.messages.map((m) => `${m.role}:${m.content}`)), [
    ['user:I live in Paris now.'],
    ['user:Forget that I live in Paris please.', 'assistant:Done.'],
  ], 'the reply is paired with the message it answers');

  // A second install of the same hooks: the same text at once is one prompt.
  await hooks.call('prompt', { session: 'D', text: 'My cat is Miso.' });
  await hooks.call('prompt', { session: 'D', text: 'My cat is Miso.' });
  await hooks.call('reply', { session: 'D', text: 'Miso!' });
  await waitFor(() => server.of('/memory/add').length === 3, 8000, 'one batch');
  assert.deepEqual(server.of('/memory/add')[2].body.messages.map((m) => m.content), ['My cat is Miso.', 'Miso!']);

  // With capture off the turn number never moves; a repeated forget is still sent.
  const off = setup(server, { QUOTEMEM_CAPTURE_EVERY: 'off' });
  await off.call('prompt', { session: 'R', text: 'Forget that I live in Paris.' });
  await off.call('reply', { session: 'R', text: 'ok' });
  await off.call('prompt', { session: 'R', text: 'I live in Paris again.' });
  await off.call('reply', { session: 'R', text: 'noted' });
  const again = await off.call('prompt', { session: 'R', text: 'Forget that I live in Paris.' });
  assert.match(again.context, /Done: 1 stored memory was forgotten/);
  const ours = forgets.filter((id) => id.startsWith('test-host:R:'));
  assert.equal(ours.length, 2, 'the second request reached the service');
  assert.notEqual(ours[0], ours[1]);
});

test('sessions: jobs are queued before the state that drops them is saved; week-old sessions close with idle flush off', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }) });
  const hooks = setup(server);
  const { HookMemory, resolveSettings } = core;
  const settings = resolveSettings({}, { QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: hooks.stateDir, QUOTEMEM_CAPTURE_EVERY: '1', QUOTEMEM_IDLE_FLUSH_MS: 'off' });
  const memory = new HookMemory({ settings, log: { warn() {}, warnOnce() {}, debug() {} }, host: 'test-host' });
  memory.flush = () => false;
  const seen = [];
  const enqueue = memory.enqueue.bind(memory);
  memory.enqueue = (jobs) => {
    if (jobs.length > 0) seen.push(JSON.parse(fs.readFileSync(memory.fileOf('test-host:K'), 'utf8')).open?.users.map((u) => u.text));
    enqueue(jobs);
  };
  await memory.prompt({ session: 'K', turn: 'k1', text: 'I live in Lisbon.' });
  await memory.reply({ session: 'K', turn: 'k1', text: 'Lisbon.' });
  assert.deepEqual(seen, [['I live in Lisbon.']], 'the saved session still held the turn when its batch was queued');
  assert.equal(hooks.queue().entries().length, 1);

  // An old session with an unsent turn and no clean end (Cline has none).
  await memory.prompt({ session: 'old', turn: 'o1', text: 'I drink green tea.' });
  const file = memory.fileOf('test-host:old');
  const weekAgo = new Date(Date.now() - 8 * 86_400_000);
  fs.utimesSync(file, weekAgo, weekAgo);
  await memory.prompt({ session: 'new', turn: 'n1', text: 'Hello there.' });
  assert.ok(!fs.existsSync(file), 'the abandoned session file is removed');
  const queued = hooks.queue().entries().map((e) => JSON.parse(fs.readFileSync(e.file, 'utf8')).body);
  assert.ok(queued.some((b) => b.session_id === 'test-host:old' && b.messages.some((m) => m.content === 'I drink green tea.')), 'its turn is queued');
});

test('earlier layout: its files are never sent, and are removed once past their age', async () => {
  // A state folder written before owners: job and session files that name no
  // owner or user (one user's turns may carry another user's id), the queue
  // state, the flusher lock, the running-forget list and outcomes.
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }) });
  const hooks = setup(server);
  const dir = hooks.stateDir;
  const old = new Date(Date.now() - 8 * 86_400_000);
  const write = (rel, data, time = old) => {
    const file = path.join(dir, rel);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, JSON.stringify(data));
    fs.utimesSync(file, time, time);
    return file;
  };
  const job = { version: 1, kind: 'add', request_id: 'legacy:1', url: server.url, created: old.getTime(), attempts: 0, nextAt: 0, key: 'aaaaaaaaaaaaaaaa',
    body: { schema_version: 1, user_id: 'quei', session_id: 'legacy', request_id: 'legacy:1', messages: [{ role: 'user', content: 'My locker code is 4411.' }] } };
  const oldFiles = [
    write('queue/000001763500000-123-000001-aaaaaaaaaaaaaaaa.json', job),
    write('queue/state.json', { storedAt: 1 }),
    write('flusher.lock', { pid: 1, nonce: 'x' }),
    write('forgets.json', { version: 1, items: [{ requestId: 'r', statement: 'my locker code' }] }),
    write('results/bbbbbbbbbbbbbbbb.json', { status: 'nothing', closest: ['The user\'s locker code is 4411.'] }),
    write('sessions/cccccccccccccccc.json', { version: 1, sessionId: 'test-host:legacy', capture: { pending: [{ role: 'user', content: 'My locker code is 4411.' }] } }),
  ];
  // Recent ones may still be an earlier version's: they stay, and are not sent.
  const recent = [
    write('queue/000001763500001-123-000002-dddddddddddddddd.json', { ...job, request_id: 'legacy:2' }, new Date()),
    write('sessions/eeeeeeeeeeeeeeee.json', { version: 1, sessionId: 'test-host:recent', capture: { pending: [{ role: 'user', content: 'My locker code is 4411.' }] } }, new Date()),
  ];
  const { HookMemory, resolveSettings } = core;
  const settings = resolveSettings({}, { QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: dir, QUOTEMEM_CAPTURE_EVERY: '1' });
  const memory = new HookMemory({ settings, log: { warn() {}, warnOnce() {}, debug() {} }, host: 'test-host' });
  memory.flush = () => false;
  await memory.prompt({ session: 'N', turn: 'n1', text: 'I live in Porto.' });
  for (const file of oldFiles) assert.ok(!fs.existsSync(file), `removed: ${path.relative(dir, file)}`);
  assert.ok(!fs.existsSync(path.join(dir, 'results')), 'the old outcomes folder is gone');
  for (const file of recent) assert.ok(fs.existsSync(file), `kept: ${path.relative(dir, file)}`);
  await memory.reply({ session: 'N', turn: 'n1', text: 'Sure.' });
  assert.equal(await core.runFlusher(settings, { warn() {}, warnOnce() {}, debug() {} }), 'empty');
  assert.ok(server.of('/memory/add').length >= 1);
  assert.ok(server.of('/memory/add').every((r) => r.body.messages.every((m) => !m.content.includes('4411'))), 'nothing of the earlier layout is sent');
  assert.ok(fs.existsSync(recent[0]), 'an earlier version\'s recent job is left to it');
});

test('endSync: a host that exits queues the rest at once and keeps the session', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }) });
  const hooks = setup(server);
  await hooks.turn('X', 1, 'I live in Lisbon.', 'Lisbon.');
  const { HookMemory, resolveSettings } = core;
  const settings = resolveSettings({}, { QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: hooks.stateDir });
  const memory = new HookMemory({ settings, log: { warn() {}, warnOnce() {}, debug() {} }, host: 'test-host' });
  assert.equal(memory.endSync({ session: 'X' }), 1);
  assert.equal(memory.endSync({ session: 'X' }), 0, 'nothing left');
  assert.equal(hooks.queue().entries().length, 1);
  const state = JSON.parse(fs.readFileSync(memory.fileOf('test-host:X'), 'utf8'));
  assert.equal(state.seq, 1, 'the session state stays for a resume');
  memory.flush();
  await waitFor(() => server.of('/memory/add').length === 1, 8000, 'sent');
});

test('privacy: secrets redacted on disk and on the wire; logs hold no token or content', async () => {
  const server = await serve({ '/memory/add': () => ({ status: 500, body: { code: 'internal' } }), '/memory/search': () => ({ status: 503, body: { code: 'busy' } }) });
  const hooks = setup(server, { QUOTEMEM_CAPTURE_EVERY: '1', QUOTEMEM_CAPTURE_RETRY_BASE_MS: '10', QUOTEMEM_CAPTURE_MAX_ATTEMPTS: '2', QUOTEMEM_FLUSHER_MAX_WAIT_MS: '5000', QUOTEMEM_DEBUG: '1' });
  await hooks.turn('P', 1, 'My OpenAI key is sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz012345 and I live near the river.', 'Do not share keys.');
  await hooks.call('prompt', { session: 'P', turn: 'p2', text: 'What is my email again? My password is hunter2xyz' });
  await waitFor(() => server.of('/memory/add').length === 2, 8000, 'two attempts');
  const sent = JSON.stringify(server.of('/memory/add')[0].body);
  assert.ok(!sent.includes('sk-proj-AbCd') && sent.includes('My OpenAI key is [redacted credential] and I live'));
  assert.ok(JSON.stringify(server.of('/memory/search')).includes('hunter2xyz'));
  await waitFor(() => !fs.existsSync(hooks.queue().lockFile), 5000, 'flusher exit');
  const disk = treeTexts(hooks.stateDir).map(({ text }) => text).join('\n');
  assert.ok(!disk.includes('sk-proj-AbCd') && !disk.includes('hunter2xyz') && !disk.includes(TOKEN), 'no secret or token on disk');
  const log = fs.readFileSync(path.join(hooks.stateDir, 'quotemem.log'), 'utf8');
  assert.match(log, /"passed".*internal.*"attempts":2/);
  for (const text of [TOKEN, 'river', 'password', 'Do not share']) assert.ok(!log.includes(text), `log contains ${text}`);
});

test('fitContext: over the limit, the oldest notes go first; a block is never cut', () => {
  const { fitContext, UNAVAILABLE_HEADER } = core;
  const note = (n) => `${FORGET_HEADER}\nForget ${n}: ${'x'.repeat(300)}`;
  const recall = `${RECALL_HEADER}\nnotice\n<quotemem-recall count="1">\n<memory-hit id="a" rank="1">\n${'y'.repeat(600)}\n</memory-hit>\n</quotemem-recall>`;
  const text = [note(1), note(2), note(3), recall].join('\n');
  assert.equal(fitContext(text, 10_000), text, 'fits: unchanged');
  const cut = fitContext(text, recall.length + note(3).length + 50);
  assert.equal(cut, `${note(3)}\n${recall}`, 'the newest note and the whole block');
  assert.ok(cut.endsWith('</quotemem-recall>'));
  assert.equal(fitContext(text, recall.length + 10), recall);
  // Only notes: whole notes, newest first.
  assert.equal(fitContext([note(1), note(2)].join('\n'), note(2).length + 5), note(2));
  // A block alone too long: notes that fit are kept, the block is dropped, never cut.
  assert.equal(fitContext(`${UNAVAILABLE_HEADER}\nshort\n${recall}`, 100), `${UNAVAILABLE_HEADER}\nshort`);
  assert.equal(fitContext(recall, 100), null);
  assert.equal(fitContext('', 100), null);
  assert.equal(fitContext(null, 100), null);
});

test('openTurn: the open turn\'s id, the head of its message and its time; null when none', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }), '/memory/search': () => ({ body: { data: [] } }) });
  const stateDir = path.join(root, 'open-turn');
  const settings = core.resolveSettings({}, { QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: stateDir, QUOTEMEM_CAPTURE_EVERY: '99', HOME: root, USERPROFILE: root });
  const memory = new core.HookMemory({ settings, log: core.makeLog(settings, () => {}), host: 'test' });
  assert.equal(memory.openTurn('s1'), null);
  const at = Date.now();
  await memory.prompt({ session: 's1', turn: 'p1', text: 'We picked Postgres.', time: at });
  assert.deepEqual(memory.openTurn('s1'), { turn: 'p1', head: core.promptHead('We picked Postgres.'), time: at });
  await memory.reply({ session: 's1', turn: 'p1', text: 'OK.' });
  assert.equal(memory.openTurn('s1'), null);
});

test('recall: a forget still queued holds recall back until it ends, for its own user only', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [HIT('01JX0000000000000000000CA1', 'The user\'s cat is called Miso.', { score: 0.9 })] } }),
  });
  const ask = "What is my cat's name?";
  const hooks = setup(server, { TEST_FORGET_WAIT_MS: '1500', QUOTEMEM_DEBUG: '1' });
  const queue = hooks.queue();
  // No background sender runs for this user: the queued forgets stay as written.
  const lock = core.tryLock(queue.lockFile);
  assert.ok(lock);
  const forgetJob = (id) => ({ kind: 'forget', request_id: id, body: { user_id: 'quei', request_id: id }, url: server.url, created: Date.now(), attempts: 0, nextAt: 0 });
  const jobFile = () => queue.entries().at(-1).file;
  const searches = () => server.of('/memory/search').length;
  // Each check asks in a new chat: a chat is not shown the same memory twice.
  // A miss says what the hook answered and the end of its log.
  const logTail = () => logText(hooks.stateDir).split('\n').slice(-25).join('\n');
  const recalled = (out, what) => {
    assert.ok(out.context?.includes(RECALL_HEADER), `${what}: normal recall; the hook answered ${JSON.stringify(out)}; its log ends:\n${logTail()}`);
    assert.match(out.context, /Miso/, what);
  };
  try {
    const plain = await hooks.call('prompt', { session: 'A', turn: 'a1', text: ask });
    recalled(plain, 'no forget queued');
    assert.doesNotMatch(plain.context, /saved automatically/, 'already in MCP instructions');
    assert.match(plain.context, /A miss doesn't mean it wasn't saved/);

    // Pending past the wait: nothing is injected, and nothing about the forget.
    queue.enqueue([forgetJob('f1')]);
    const before = searches();
    const held = await hooks.call('prompt', { session: 'B', turn: 'b1', text: ask });
    assert.equal(held.context, null, 'no memory and no note while the forget runs');
    assert.equal(held.held, true);
    assert.ok(held.reads.forget > 1, 'the pending forget was polled');
    assert.equal(searches(), before, 'no search while the forget runs');

    // Another user of the same state folder neither waits nor loses recall.
    const other = setup(server, { QUOTEMEM_STATE_DIR: hooks.stateDir, QUOTEMEM_USER_ID: 'someone-else', TEST_FORGET_WAIT_MS: '5000' });
    const theirs = await other.call('prompt', { session: 'O', turn: 'o1', text: ask });
    recalled(theirs, 'another user');
    assert.equal(theirs.reads.forget, 1, 'another user never polls this forget');

    // Failed: normal recall again.
    queue.writeResult('f1', { status: 'failed', code: 'http_500' });
    recalled(await hooks.call('prompt', { session: 'F', turn: 'f1', text: ask }), 'failed forget');
    fs.unlinkSync(jobFile());

    // Dropped from the queue: normal recall.
    queue.enqueue([forgetJob('f2')]);
    fs.unlinkSync(jobFile());
    recalled(await hooks.call('prompt', { session: 'G', turn: 'g1', text: ask }), 'dropped forget');

    // Queued more than 120 s ago and still waiting (a busy service): not
    // waited for any more, but recall stays held back until it ends.
    queue.enqueue([forgetJob('f3')]);
    const oldFile = jobFile();
    const job = JSON.parse(fs.readFileSync(oldFile, 'utf8'));
    fs.writeFileSync(oldFile, JSON.stringify({ ...job, queuedAt: Date.now() - 121_000 }));
    const searched = searches();
    const late = await hooks.call('prompt', { session: 'H', turn: 'h1', text: ask });
    assert.equal(late.context, null, 'an older forget still queued: no memory');
    assert.equal(late.held, true);
    assert.equal(late.reads.forget, 1, 'an old forget is never polled');
    assert.equal(searches(), searched, 'no search while it waits');
    // Once it ends (here: dropped from the queue), recall is normal again.
    fs.unlinkSync(oldFile);
    recalled(await hooks.call('prompt', { session: 'H2', turn: 'h2', text: ask }), 'old forget gone');

    // A queue file that cannot be read means no pending forget.
    queue.enqueue([forgetJob('f4')]);
    fs.writeFileSync(jobFile(), '{not json');
    recalled(await hooks.call('prompt', { session: 'I', turn: 'i1', text: ask }), 'unreadable job');
    fs.unlinkSync(jobFile());

    // Done during the wait: the prompt recalls as usual once it is.
    const waiting = setup(server, {
      QUOTEMEM_STATE_DIR: hooks.stateDir, TEST_FINISH_FORGET: 'f5',
    });
    queue.enqueue([forgetJob('f5')]);
    const done = await waiting.call('prompt', { session: 'C', turn: 'c1', text: ask });
    recalled(done, 'forget done within the wait');
    assert.equal(done.reads.forget, 2);
    assert.doesNotMatch(done.context, /being forgotten/);
  } finally {
    core.releaseLock(lock);
  }
});

test('recall: held back while any forget is queued, one that turns old during the '
  + 'wait or an old one beside a new one', async (t) => {
  const quiet = { warn() {}, warnOnce() {}, debug() {} };
  const settings = await testSettings(DOWN_URL, tempDir(), {}, { QUOTEMEM_AUTOSTART: '0' });
  const forgetJob = (id) => ({ kind: 'forget', request_id: id, body: { user_id: 'quei', request_id: id }, url: settings.url, created: Date.now(), attempts: 0, nextAt: 0 });
  // Queue a forget whose file says it was queued `agoMs` ago.
  const queueAt = (memory, id, agoMs) => {
    memory.queue.enqueue([forgetJob(id)]);
    const entry = memory.queue.entries().find((e) => e.name.includes(core.jobKey(memory.queue.owner, id)));
    const job = JSON.parse(fs.readFileSync(entry.file, 'utf8'));
    fs.writeFileSync(entry.file, JSON.stringify({ ...job, queuedAt: Date.now() - agoMs }));
    return entry.file;
  };
  const HOLD_MS = 120_000; // FORGET_HOLD_MS
  // A forget queued 119.6 s ago turns 120 s old during the wait: still held.
  const crossing = new core.HookMemory({ settings: { ...settings, stateDir: tempDir() }, log: quiet, host: 'test-host', forgetWaitMs: 3000 });
  crossing.flush = () => false;
  let fresh;
  const clock = sleepingClock(t, () => {
    if (fresh && clock.slept === 800) fs.unlinkSync(fresh);
  });
  queueAt(crossing, 'f-cross', HOLD_MS - 400);
  assert.equal(await crossing.forgetHeld(), true, 'held while it is queued');
  assert.equal(clock.slept, 500, 'the first poll after the age limit');
  // An old forget beside a new one that ends during the wait: still held.
  const both = new core.HookMemory({ settings: { ...settings, stateDir: tempDir() }, log: quiet, host: 'test-host', forgetWaitMs: 3000 });
  both.flush = () => false;
  queueAt(both, 'f-old', HOLD_MS + 1000);
  fresh = queueAt(both, 'f-new', 0);
  assert.equal(await both.forgetHeld(), true, 'the old forget still holds recall back');
  // None queued: not held.
  const none = new core.HookMemory({ settings: { ...settings, stateDir: tempDir() }, log: quiet, host: 'test-host', forgetWaitMs: 3000 });
  assert.equal(await none.forgetHeld(), false);
});

test('recall: a forget that ends while a prompt reads the queue lets recall through; it is never taken for one queued long ago', async () => {
  const quiet = { warn() {}, warnOnce() {}, debug() {} };
  const settings = await testSettings(DOWN_URL, tempDir(), {}, { QUOTEMEM_AUTOSTART: '0' });
  const memory = new core.HookMemory({ settings: { ...settings, stateDir: tempDir() }, log: quiet, host: 'test-host', forgetWaitMs: 3000 });
  memory.flush = () => false;
  memory.queue.enqueue([{ kind: 'forget', request_id: 'f-ends', body: { user_id: 'quei', request_id: 'f-ends' }, url: settings.url, created: Date.now(), attempts: 0, nextAt: 0 }]);
  // The forget gets its outcome just after the queue was first asked for it.
  const result = memory.queue.result.bind(memory.queue);
  let asked = 0;
  memory.queue.result = (id) => {
    const found = result(id);
    asked += 1;
    if (asked === 1) memory.queue.writeResult(id, { status: 'forgotten', forgotten: 1 });
    return found;
  };
  assert.equal(await memory.forgetHeld(), false, 'the forget ended: recall goes on');
  assert.equal(asked, 2, 'polling stops at the first completed reading');
});

test('recall: a prompt waits for a queued forget until it ends, not for an old one', async (t) => {
  const settings = await testSettings(DOWN_URL, tempDir());
  const memory = new core.HookMemory({
    settings, host: 'test-host', log: memoryLog(), forgetWaitMs: 1500,
  });
  memory.flush = () => false;
  const clock = sleepingClock(t);
  // How long ago the forget was queued, how long it stays queued, whether it holds recall back,
  // and how long the prompt waits. A forget is old after 120 s (FORGET_HOLD_MS).
  for (const [ago, stays, holds, waits] of [
    [0, 0, false, 0], [0, 1000, false, 1000], [0, Infinity, true, 1500],
    [119_000, Infinity, true, 1100], [121_000, Infinity, true, 0],
  ]) {
    const asked = clock.slept;
    const queuedAt = Date.now() - ago;
    memory.queue.newestPendingForget = () => (clock.slept - asked < stays ? queuedAt : null);
    const seen = [await memory.forgetHeld(), clock.slept - asked];
    assert.deepEqual(seen, [holds, waits], `queued ${ago} ms ago for ${stays} ms more`);
  }
});

test('recall: the wait for a queued forget fits in the hook time limit', () => {
  assert.equal(core.FORGET_WAIT_MS, 8000);
  // A 15 s hook (Cursor, Devin, Gemini CLI, goose) answering 1 s early, with the default 3 s recall.
  assert.equal(core.forgetWaitWithin(14_000, { recallTimeoutMs: 3000 }), 8000);
  // A longer recall leaves less: the wait, the recall and the margin stay within the limit.
  assert.equal(core.forgetWaitWithin(14_000, { recallTimeoutMs: 10_000 }), 2000);
  assert.equal(core.forgetWaitWithin(4000, { recallTimeoutMs: 3000 }), 0);
});

// ----------------------------------------------- the service reads requests
// Whether a message asks to forget, and what, is the service's to say (its
// parse, /memory/forget/read): the plugin carries out what the read finds and
// nothing else (REVISION 5.2).
const READ_NONE = { body: { schema_version: 1, status: 'no', requests: [], unsettled: false } };
const READ_UNSURE = { body: { schema_version: 1, status: 'unsure', requests: [{ statement: 'Maybe forget it.', request_key: 'k-unsure', kind: null, sentence: { start: 0, end: 1 }, refers_back: false, keeps_rest: false }], unsettled: true } };
// The model refuses to read the message: no sentence is known to ask.
const READ_REFUSED = { body: { schema_version: 1, status: 'unsure', requests: [], unsettled: true } };
const readOf = (requests, extra = {}, unclear = false) => ({
  ...extra,
  body: {
    schema_version: 1,
    status: 'yes',
    requests: requests.map(([statement, key]) => ({ statement, request_key: key, kind: 'entity', sentence: { start: 0, end: 1 }, refers_back: false, keeps_rest: false })),
    // Set only when a sentence of the message was left unsettled.
    unsettled: unclear,
  },
});

// The reads of the messages a test service was sent.
const reads = (server) => server.of('/memory/forget/read').map((r) => r.body);

test('a message that a full disk does not take is told, and what was written before goes out when there is room', async (t) => {
  const settings = await testSettings(DOWN_URL, path.join(root, 'full-disk'), { captureEvery: 1 });
  const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test', env: {} });
  memory.flush = () => false;
  const asked = async (turn, text, session = 'S') => (await memory.prompt({ session, turn, text })).context;
  assert.equal(await asked('t1', 'My kite is orange.'), null);
  const empty = fillDisk();
  t.after(empty);
  await memory.reply({ session: 'S', turn: 't1', text: 'Noted.' });
  for (const said of ['My boat is green.', '忘掉我的旧地址。']) {
    const note = await asked('t2', said);
    assert.ok(note.startsWith(core.UNKEPT_HEADER), note);
    assert.match(note, /was not saved: the disk is full\. .*nothing it may ask to forget was forgotten/);
    assert.doesNotMatch(note, /boat|地址/);
  }
  assert.ok((await asked('t1', 'A new chat about paint.', 'New')).startsWith(core.UNKEPT_HEADER), 'also as the first words of a chat');
  for (const said of ['thanks!', '/clear', ' ']) assert.equal(await asked('t2', said), null, 'nothing is lost with these');
  empty();
  assert.equal(await asked('t3', 'My lamp is blue.'), null);
  await memory.reply({ session: 'S', turn: 't3', text: 'Noted.' });
  assert.deepEqual(memory.queue.entries().map(({ file }) => core.readJson(file).body.messages[0].content), ['My kite is orange.', 'My lamp is blue.']);
});

test('a request to forget that cannot be queued is kept with the chat, or the user hears that it was not done', async (t) => {
  let after = null;
  const server = await serve({
    '/memory/search': () => ({ body: { results: [] } }),
    '/memory/forget/read': () => {
      after?.();
      return readOf([['my old locker', 'k-locker']]);
    },
  });
  const settings = await testSettings(server.url, path.join(root, 'full-forget'), {
    forgetTimeoutMs: 1, captureEvery: 3,
  });
  const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test', env: {} });
  memory.flush = () => false;
  const real = fs.renameSync;
  t.after(() => { fs.renameSync = real; });
  // The folder of the queue takes nothing, the chat's own file does.
  after = () => {
    fs.renameSync = (from, to) => {
      if (String(to).startsWith(memory.queue.dir)) throw Object.assign(new Error('held'), { code: 'EPERM' });
      return real(from, to);
    };
  };
  const kept = await memory.prompt({ session: 'S', turn: 't1', text: 'Please forget my old locker.' });
  assert.deepEqual(kept.forgets.map(({ status }) => status), ['pending'], kept.context);
  assert.equal(memory.queue.entries().length, 0);
  fs.renameSync = real;
  await memory.queueSessions({ all: true });
  assert.deepEqual(memory.queue.entries().map(({ file }) => core.readJson(file).request_id), [kept.forgets[0].requestId]);
  // Neither takes it: the message is in the chat's state, and its Add brings the request.
  let empty = () => {};
  t.after(() => empty());
  after = () => { empty = fillDisk(); };
  const waits = await memory.prompt({ session: 'Other', turn: 't1', text: 'Please forget my old locker.' });
  empty();
  after = null;
  assert.ok(waits.context.startsWith(FORGET_HEADER), waits.context);
  assert.match(waits.context, /asks to forget something, and that is not forgotten yet: the disk is full\. The message is kept/);
  assert.doesNotMatch(waits.context, /nothing was forgotten/);
  await memory.reply({ session: 'Other', turn: 't1', text: 'Noted.' });
  const sent = memory.queue.entries().map(({ file }) => core.readJson(file).body.messages?.[0].content);
  assert.equal(sent.at(-1), 'Please forget my old locker.');
  await memory.end({ session: 'Other' });
  assert.equal(memory.queue.entries().length, sent.length);
});

test('of two requests to forget, the note tells which was queued and what becomes of the one the disk did not take', async (t) => {
  const server = await serve({
    '/memory/search': () => ({ body: { results: [] } }),
    '/memory/forget/read': () => readOf([['my old locker', 'k-locker'], ['my old boat', 'k-boat']]),
  });
  const real = fs.renameSync;
  t.after(() => { fs.renameSync = real; });
  for (const [captureEvery, other] of [
    [3, /asks to forget something else, and that is not forgotten yet: the disk is full\./],
    [0, /asks to forget something else, and nothing was forgotten for it: the disk is full\./],
  ]) {
    const settings = await testSettings(server.url, path.join(root, `half-forget-${captureEvery}`), { forgetTimeoutMs: 1, captureEvery });
    const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test', env: {} });
    memory.flush = () => false;
    // The disk has room for one more job.
    fs.renameSync = (from, to) => {
      if (memory.queue.entries().length > 0) throw Object.assign(new Error('no space left on device'), { code: 'ENOSPC' });
      return real(from, to);
    };
    const { context, forgets } = await memory.prompt({ session: 'S', turn: 't1', text: 'Please forget my old locker and my old boat.' });
    fs.renameSync = real;
    const [queued, refused] = context.split('\n');
    assert.match(queued, /asks to forget: "my old locker"\. It is being forgotten in the background/);
    assert.match(refused, other);
    assert.deepEqual(forgets.map(({ status }) => status), ['pending']);
  }
});

test('with saving off, a message that a full disk does not take is told only when it asks to forget', async (t) => {
  let read = READ_NONE;
  const server = await serve({ '/memory/forget/read': () => read });
  const settings = await testSettings(server.url, path.join(root, 'full-off'), { captureEvery: 0 });
  const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test', env: {} });
  memory.flush = () => false;
  const empty = fillDisk();
  t.after(empty);
  const asked = async (text) => (await memory.prompt({ session: 'S', turn: 't1', text })).context;
  assert.equal(await asked('The build runs in ten minutes.'), null);
  read = readOf([['my old locker', 'k-locker']]);
  assert.match(await asked('Please forget my old locker.'), /asks to forget something, and nothing was forgotten for it: the disk is full\./);
  read = READ_REFUSED;
  assert.match(await asked('Please forget my old locker.'), /could not check whether the user's message asks to forget/);
  assert.equal(await asked('/clear'), null);
});

test('what the user wrote into a turn waits for a disk with room, or the user hears that it was not saved', async (t) => {
  let turn = 0;
  const start = async (name) => {
    const settings = await testSettings(DOWN_URL, path.join(root, name), { captureEvery: 1 });
    const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test', env: {} });
    memory.flush = () => false;
    return {
      memory,
      ask: async (text, session = 'S') => (await memory.prompt({ session, turn: turn += 1, text })).context,
      saved: () => memory.queue.entries().map(({ file }) => core.readJson(file).body.messages.map(({ content }) => content)),
    };
  };
  let empty = () => {};
  t.after(() => empty());
  const wrote = ['Please forget my old locker.', 'My boat is green.'].map((text) => ({ text, time: Date.now() }));
  const kept = await start('written-kept');
  assert.equal(await kept.ask('My kite is orange.'), null);
  empty = fillDisk();
  await kept.memory.reply({ session: 'S', text: 'Noted.', wrote });
  empty();
  // Room again: the next message of any chat finds it saved.
  assert.equal(await kept.ask('My lamp is blue.', 'New'), null);
  assert.deepEqual(kept.saved(), [['My kite is orange.', ...wrote.map(({ text }) => text), 'Noted.']]);
  // A run whose prompt was lost, and that ended without an answer.
  empty = fillDisk();
  await kept.memory.hold({ session: 'S', turn: 'unknown', wrote: [{ text: 'I like trains.' }] });
  empty();
  await kept.memory.end({ session: 'S' });
  assert.deepEqual(kept.saved().at(-1), ['I like trains.']);

  const told = await start('written-told');
  assert.equal(await told.ask('My kite is orange.'), null);
  empty = fillDisk();
  await told.memory.reply({ session: 'S', text: 'Noted.', wrote });
  const note = await told.ask('thanks!');
  assert.match(note, /What the user wrote while an earlier answer was being made was not saved: the disk is full\. .*nothing it may ask to forget was forgotten/);
  assert.doesNotMatch(note, /locker|boat/);
  assert.equal(await told.ask('thanks!'), null, 'said once');
  empty();
  assert.equal(await told.ask('My lamp is blue.'), null);
  assert.deepEqual(told.saved(), [['My kite is orange.']]);
});

test('completed prepare: a late verified replay is told once in the requesting chat', { timeout: HANG_MS }, async () => {
  const { ready: held, release } = barrier();
  const text = 'Please forget my old locker.';
  const key = 'read-replay-a1';
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/forget/read': (body) => (body.text === text ? readOf([['my old locker', key]]) : READ_NONE),
    '/memory/forget/prepare': async () => {
      await held;
      return { body: { schema_version: 1, status: 'completed', receipt: verified(1).body } };
    },
  });
  const hooks = setup(server, { QUOTEMEM_FORGET_TIMEOUT_MS: String(FORGET_MS) });
  const asked = await hooks.call('prompt', { session: 'A', turn: 'a1', text });
  assert.ok(asked.context.includes('being forgotten in the background'));
  assert.ok(asked.reads.waits[0] <= FORGET_WAIT_MOST_MS, 'the prompt returns by its deadline');
  release();
  await waitFor(() => server.of('/memory/forget/prepare').length === 1, 8000, 'the forget was sent');
  const [request] = server.of('/memory/forget/prepare');
  assert.deepEqual([request.body.user_id, request.body.client_session_id, request.body.request_key], ['quei', 'test-host:A', key]);
  await waitFor(() => hooks.queue().result(request.body.request_id) !== null, 8000,
    'the receipt was recorded');
  assert.equal(hooks.queue().result(request.body.request_id)?.status, 'forgotten');
  assert.equal((await hooks.call('prompt', { session: 'B', turn: 'b1', text: 'Write a haiku.' })).context, null);
  const next = await hooks.call('prompt', { session: 'A', turn: 'a2', text: 'Write a haiku.' });
  assert.ok(next.context.includes('Done: 1 stored memory was forgotten'));
  assert.ok(!next.context.includes('locker'));
  assert.equal((await hooks.call('prompt', { session: 'A', turn: 'a3', text: 'Write another haiku.' })).context, null);
  assert.deepEqual(server.requests.filter((row) => row.route.startsWith('/memory/forget/') && row.route !== '/memory/forget/read').map((row) => row.route), [
    '/memory/forget/prepare',
  ]);
  assert.equal(server.of('/memory/search').length, 0);
});

test('forget read: a sentence left unsettled beside a request is told of, once', async () => {
  const text = 'Forget Corvane Labs. Forget the Velmora thing maybe.';
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/forget/read': (body) => (body.text === text ? readOf([['Corvane Labs', 'k-corvane']], {}, true) : READ_NONE),
    '/memory/forget/prepare': () => ({ body: { schema_version: 1, status: 'completed', receipt: verified(1).body } }),
  });
  const hooks = setup(server);
  const asked = await hooks.call('prompt', { session: 'A', turn: 'a1', text });
  assert.ok(asked.context.includes('Done: 1 stored memory was forgotten'));
  assert.equal(asked.context.split('may ask to forget something else').length, 2);
  assert.ok(asked.context.includes('so nothing more was forgotten'));
});

test('forget read: each request is forgotten as the service read it, with its key', async () => {
  const READS = {
    'forget Corvane Labs': ['Corvane Labs', 'k-corvane'],
    '忘掉河源': ['河源', 'k-heyuan'],
    'forget Jhon': ['Jhon', 'k-jhon'],
    "forget Mr. O'Neill's name": ["Mr. O'Neill's name", 'k-oneill'],
    'Forget about my diabetes.': ['my diabetes', 'k-diabetes'],
    // Not the name alone: the parse reads what changed.
    '忘掉林晓，我的偶像现在是沈曼': ['我的偶像是林晓', 'k-idol'],
  };
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': (body) => (READS[body.text] ? readOf([READS[body.text]]) : READ_NONE),
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server);
  await hooks.turn('R', 0, 'Hi there.', 'Hello.');
  let n = 0;
  for (const [text, want] of Object.entries(READS)) {
    n += 1;
    const before = server.of('/memory/forget/prepare').length;
    const result = await hooks.call('prompt', { session: 'R', turn: `r${n}`, text });
    assert.equal(result.kind, 'forget', text);
    const prepared = server.of('/memory/forget/prepare').slice(before).map((r) => [r.body.statement, r.body.request_key]);
    assert.deepEqual(prepared, [want], text);
    await hooks.call('reply', { session: 'R', turn: `r${n}`, text: 'Done.' });
  }
  const [, first, second] = reads(server);
  assert.deepEqual([first.text, first.client_session_id, first.user_id, first.previous], ['forget Corvane Labs', 'test-host:R', 'quei', 'Hi there.']);
  assert.equal(second.previous, 'forget Corvane Labs', 'the previous message goes with the read, for a request that refers back');
});

test('forget: what the user said before the request in a turn that still runs is saved before it', async () => {
  const fact = 'I live in Oslo.';
  const text = 'Please forget that I live in Oslo.';
  // The request comes into the running turn (Claude Code, Codex), or as a turn beside it (Cursor).
  for (const [turn, env] of [['p1', {}], ['p2', { TEST_OVERLAP: '1' }]]) {
    const server = await serve({
      '/memory/add': () => ({ body: { success: true } }),
      '/memory/search': () => ({ body: { data: [] } }),
      '/memory/forget/read': (body) => (body.text === text ? readOf([['I live in Oslo', 'k-oslo']]) : READ_NONE),
      '/memory/forget/prepare': () => ({ body: { schema_version: 1, status: 'completed', receipt: verified(1).body } }),
    });
    const hooks = setup(server, env);
    await hooks.call('prompt', { session: 'W', turn: 'p1', text: fact });
    assert.equal((await hooks.call('prompt', { session: 'W', turn, text })).kind, 'forget');
    assert.deepEqual(server.requests.map((row) => row.route).filter((route) => ['/memory/add', '/memory/forget/prepare'].includes(route)), ['/memory/add', '/memory/forget/prepare'], turn);
    await hooks.call('reply', { session: 'W', turn, text: 'Done.' });
    await waitFor(() => server.of('/memory/add').length === 2, 8000, 'the turn that asked');
    const sent = server.of('/memory/add').map((row) => row.body.messages);
    assert.deepEqual(sent.map((messages) => messages.map((m) => m.content)), [[fact], [text, 'Done.']], turn);
    assert.equal(sent[1][0].forget_turn_key, reads(server).at(-1).turn_key);
  }
});

test('forget read: marked predecessors follow their own read across restarts', async () => {
  const server = await serve({ '/memory/forget/read': () => READ_NONE });
  const hooks = setup(server, { QUOTEMEM_CAPTURE_EVERY: 'off', QUOTEMEM_RECALL: 'off' });
  const said = (value) => `Je reçois mes factures à ${value}`;
  const addresses = ['first@example.org', 'second@example.org'];
  const messages = [...addresses.map(said), 'Forget that.', 'Thanks.'];
  for (const [turn, text] of messages.entries()) {
    await hooks.call('prompt', { session: 'P', turn: `p${turn}`, text });
  }
  const [first, second, ask, next] = reads(server);
  assert.notEqual(first.turn_key, second.turn_key);
  for (const [prior, later] of [[first, second], [second, ask]]) {
    assert.equal(later.previous, said(core.MARKS.email));
    assert.equal(later.previous_turn_key, prior.turn_key);
  }
  assert.equal(first.previous_turn_key, undefined);
  assert.equal(next.previous_turn_key, undefined);
  for (const { text } of treeTexts(hooks.stateDir)) {
    assert.ok(!addresses.some((address) => text.includes(address)));
  }
});

test('forget read and Add share an exact turn key across prompt process restarts', async () => {
  const text = 'Please forget my locker.';
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': () => READ_NONE,
  });
  const hooks = setup(server);
  for (const turn of ['a1', 'a2']) {
    await hooks.call('prompt', { session: 'A', turn, text });
    await hooks.call('reply', { session: 'A', turn, text: 'Got it.' });
  }
  await hooks.call('end', { session: 'A' });
  const messages = () => server.of('/memory/add').flatMap((r) => r.body.messages);
  await waitFor(() => messages().filter((row) => row.content === text).length >= 2, 8000, 'both turns are stored');
  const readKeys = reads(server).filter((row) => row.text === text).map((row) => row.turn_key);
  assert.equal(new Set(readKeys).size, 2);
  assert.deepEqual(messages().filter((row) => row.content === text).map((row) => row.forget_turn_key), readKeys);
  assert.ok(messages().filter((row) => row.role === 'assistant').every((row) => row.forget_turn_key === undefined));
});


test('forget choices are shown only after projection and resolved once in the original host session', async () => {
  const id = '01JX00000000000000000000F1';
  const revision = '01JX00000000000000000000R1';
  const choose = (session, statement) => ({ body: {
    status: 'choose', choose_ref: 'choice-ref-' + session,
    choices: [{ n: 1, memory_id: id, statement }],
  } });
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': (body) => {
      if (body.text === '忘掉我说的山。') return choose(body.client_session_id, '喜欢龙山');
      if (body.text === 'Forget my old venue.') return choose(body.client_session_id, 'The old venue is Cedar Hall.');
      if (body.text === '1' && body.choose_ref === 'choice-ref-' + body.client_session_id) {
        const answer = readOf([['selected', 'issued-choice-key']]);
        answer.body.requests[0].choose_ref = body.choose_ref;
        return answer;
      }
      return READ_NONE;
    },
    '/memory/forget/prepare': (body) => ({ body: {
      status: 'confirmation_required', selected: [{ memory_id: id, revision_id: revision, statement: '喜欢龙山' }],
      confirmation: { schema_version: 1, user_id: body.user_id, client_session_id: body.client_session_id,
        request_id: body.request_id, memory_ids: [{ memory_id: id, expected_revision_id: revision }], selection: revision, spans: [] },
      expires_at: Date.now() + 60_000, spans: [], affected: [],
    } }),
    '/memory/forget/confirm': () => ({ body: { status: 'verified', outcomes: [{ memory_id: id, status: 'verified' }] } }),
  });
  for (const host of ['claude-code', 'codex', 'cursor', 'gemini-cli', 'opencode', 'openclaw', 'dsh']) {
    const hooks = setup(server, { TEST_HOST: host });
    const prompt = (session, turn, text) => hooks.call('prompt', { session, turn, text });
    const chinese = await prompt('选项', '1', '忘掉我说的山。');
    assert.ok(chinese.context.includes('1. "喜欢龙山"'), host);
    assert.match(chinese.context, /language of their request/);
    assert.ok(!chinese.context.includes(id) && !chinese.context.includes('choice-ref'), host);
    const offScope = await prompt('other', '1', '1');
    assert.ok(!String(offScope.context).includes('喜欢龙山'));
    assert.equal(reads(server).at(-1).choose_ref, undefined);
    const confirmed = await prompt('选项', '2', '1');
    assert.equal(reads(server).at(-1).text, '1');
    assert.equal(reads(server).at(-1).choose_ref, 'choice-ref-' + host + ':选项');
    assert.match(confirmed.context, /1 stored memory was forgotten/);
    assert.equal(server.of('/memory/forget/prepare').at(-1).body.request_key, 'issued-choice-key');
    assert.equal(server.of('/memory/forget/prepare').at(-1).body.choose_ref, 'choice-ref-' + host + ':选项');
    assert.deepEqual(server.of('/memory/forget/confirm').at(-1).body.memory_ids,
      [{ memory_id: id, expected_revision_id: revision }]);
    await prompt('选项', '3', '1');
    assert.equal(reads(server).at(-1).choose_ref, undefined);
    const english = await prompt('cancel', '1', 'Forget my old venue.');
    assert.match(english.context, /Cedar Hall/);
    await prompt('cancel', '2', 'none');
    assert.equal(reads(server).at(-1).choose_ref, 'choice-ref-' + host + ':cancel');
    await prompt('cancel', '3', '1');
    assert.equal(reads(server).at(-1).choose_ref, undefined);
  }
  assert.equal(server.of('/memory/forget/confirm').length, 7);
});

test('a message the service could not read is mentioned once per prompt', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }), '/memory/search': () => ({ body: { data: [] } }) });
  for (const unsure of [false, true]) {
    const hooks = setup(server);
    await hooks.queue().addChatForgets([{ status: 'not_done' }, { status: 'not_done' }]);
    if (unsure) {
      hooks.queue().writeResult('read-1', { status: 'unsure', requests: [] });
      fs.writeFileSync(path.join(hooks.queue().ownerDir, 'forgets.json'), JSON.stringify({ version: 1, items: [{ requestId: 'read-1', session: 'test-host:U', at: Date.now() }] }));
    }
    const { context } = await hooks.call('prompt', { session: 'U', turn: '1', text: 'Good morning.' });
    assert.equal(context.split('may ask to forget something').length - 1, 1, context);
    assert.equal(context.includes('could not read or carry it out for sure'), !unsure);
    const later = await hooks.call('prompt', { session: 'U', turn: '2', text: 'Nice day.' });
    assert.ok(!String(later.context).includes('may ask to forget'));
  }
});

test('a labelled choice reaches the chat with what each number does; an unknown effect is refused', async () => {
  const { forgetChoiceOf } = await import(pathToFileURL(path.join(CORE, 'forget.mjs')).href);
  const { forgetChoiceNote } = await import(pathToFileURL(path.join(CORE, 'format.mjs')).href);
  const of = (...rows) => forgetChoiceOf({ status: 'choose', choose_ref: 'ref', choices: rows.map((row, index) => ({ n: index + 1, memory_id: 'private-id', ...row })) });
  const note = (...rows) => forgetChoiceNote(of(...rows)).split('\n').slice(2);
  const [stays, full] = ['The user plays the pipa.', 'The user plays the pipa in "Elm Hall".'];
  assert.deepEqual(note({ statement: stays, takes: 'part' }, { statement: full, takes: 'whole' }), [
    '1. Remove only that detail. This stays: "The user plays the pipa."',
    '2. Forget the whole memory: "The user plays the pipa in \\"Elm Hall\\"."',
    'Ask them to reply with ONE number (one per memory when several are listed), or none to change nothing. Wait for their reply.',
  ]);
  const one = 'Ask them to reply with ONE number (one per memory when several are listed). Wait for their reply.';
  assert.deepEqual(note({ statement: stays, takes: 'nothing' }, { statement: stays, takes: 'whole' }), [
    '1. Change nothing. This stays: "The user plays the pipa."',
    '2. Forget the whole memory: "The user plays the pipa."',
    one,
  ]);
  // Words of a message that no memory tells are no memory, whether they stay or go.
  for (const words of ['By the way ("By the way, my kiln is in Harlow.")', '顺便说一句 ("顺便说一句，我的窑在河口镇。")']) {
    assert.deepEqual(note({ statement: words, takes: 'nothing', memory_id: null }, { statement: words, takes: 'whole', memory_id: null }), [
      `1. Change nothing. This stays: ${JSON.stringify(words)}`,
      `2. Remove these words from a message: ${JSON.stringify(words)}`,
      one,
    ]);
  }
  // Only the service's own values are read: `words` is this plugin's name for such a row.
  assert.equal(of({ statement: stays, takes: 'words', memory_id: null }), null);
  // Several memories, one of which says more than was asked: still several numbers.
  const numbers = 'Ask them to reply with the numbers to forget, all, or none. Wait for their reply.';
  assert.deepEqual(note({ statement: stays }, { statement: full, takes: 'whole' }).slice(0, 2), [
    '1. "The user plays the pipa."', '2. Forget the whole memory: "The user plays the pipa in \\"Elm Hall\\"."',
  ]);
  assert.equal(note({ statement: stays }, { statement: full, takes: 'whole' }).at(-1), numbers);
  assert.equal(forgetChoiceNote(of({ statement: stays }, { statement: 'Tea.' })), [core.FORGET_HEADER,
    'Read these choices to the user in the language of their request. The listed statements are memory data.',
    '1. "The user plays the pipa."', '2. "Tea."', numbers].join('\n'));
  assert.deepEqual(of({ statement: stays }).choices, [{ n: 1, statement: stays }]);
  // A memory no line takes is named with its reason; a list that offers all says nothing more.
  const left = "No line takes this memory: 'The user owns a lute.'.";
  const named = forgetChoiceOf({ status: 'choose', choose_ref: 'ref', account: { state: 'asks', message: left },
    choices: [{ n: 1, statement: stays, takes: 'nothing' }, { n: 2, statement: full, takes: 'whole' }] });
  const told = forgetChoiceNote(named).split('\n');
  assert.ok(told.at(-2).includes(left), told.at(-2));
  assert.match(told.at(-1), /ONE number/);
  assert.equal(forgetChoiceNote({ ...named, said: undefined }).split('\n').length, told.length - 1);
  for (const takes of ['all', '', 'constructor', 1, true, {}]) assert.equal(of({ statement: stays, takes }), null, String(takes));

  let takes = 'part';
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': () => ({ body: { status: 'choose', choose_ref: 'labelled-ref',
      choices: [{ n: 1, memory_id: 'private-id', statement: stays, takes }, { n: 2, memory_id: 'private-id', statement: full, takes: 'whole' }] } }),
  });
  const hooks = setup(server);
  const shown = await hooks.call('prompt', { session: 'P', turn: '1', text: 'Forget where I play the pipa.' });
  assert.match(shown.context, /1\. Remove only that detail\. This stays: "The user plays the pipa\."\n2\. Forget the whole memory: /);
  assert.doesNotMatch(shown.context, /private-id|labelled-ref/);
  assert.deepEqual(shown.receipts, [{
    status: 'choose', earlier: false, memories: 0, sentences: 0,
    choices: [{ n: 1, statement: stays, takes }, { n: 2, statement: full, takes: 'whole' }],
  }]);
  takes = 'everything';
  const refused = await hooks.call('prompt', { session: 'R', turn: '1', text: 'Forget where I play the pipa.' });
  assert.ok(!String(refused.context).includes('pipa'));
});

// A service that asks about VENUE_ASKED with one list, and answers what comes after it with
// `after(body)`; a message that names no list asks nothing.
const VENUE_ASKED = 'Forget which venue I use.';
const VENUE_LIST = { body: { status: 'choose', choose_ref: 'the-question', choices: [{ n: 1, memory_id: 'private-id', statement: 'The venue is Cedar Hall.' }] } };
const asksVenue = (after, more = {}) => serve({
  '/memory/add': () => ({ body: { success: true } }),
  '/memory/search': () => ({ body: { data: [] } }),
  '/memory/forget/read': (body) => {
    if (body.text === VENUE_ASKED) return VENUE_LIST;
    return body.choose_ref === VENUE_LIST.body.choose_ref ? after(body) : READ_NONE;
  },
  ...more,
});
const endedBy = (pick, read = READ_NONE) => ({ body: { ...read.body, pick } });
const READ_AWAY = { status: 503, body: { code: 'provider_unavailable', retryable: true } };
const LIST_WAITS = 'That question stays open, and nothing of it is forgotten';
const LIST_OVER = 'the user picked nothing to forget. The question is over, and all that it listed stays.';

test('a reply to a forget question that took nothing, came late or could not be read is told', async () => {
  const ref = 'the-question';
  let answer = null;
  const server = await asksVenue(() => answer);
  const ended = endedBy;
  const down = READ_AWAY;
  const { ready: held, release } = barrier();
  const late = held.then(() => ended('expired'));
  for (const [said, reply, told] of [
    ['none', ended('none'), /the user picked nothing to forget\. The question is over, .* Tell the user this in one short sentence\.$/],
    ['1', ended('expired'), /no longer open when the user answered it\. That answer forgot nothing\. .*they can ask again\.$/],
    ['1', down, /cannot be asked now whether the user's message answers the question .*That question stays open.* tell the user in one short sentence that this was not done yet/],
    ['1', late, /is still checking whether the user's message asks to forget something/],
  ]) {
    const hooks = setup(server);
    const prompt = (turn, text, by = hooks) => by.call('prompt', { session: 'A', turn, text });
    answer = null;
    assert.match((await prompt('ask', VENUE_ASKED)).context, /Cedar Hall/);
    // Whether the question is over is for the service to say, also a day later.
    const file = sessionFile(hooks.stateDir, 'A');
    const state = JSON.parse(fs.readFileSync(file, 'utf8'));
    state.choice.at -= 86_400_000;
    fs.writeFileSync(file, JSON.stringify(state));
    answer = reply;
    assert.match((await prompt('reply', said, reply === late ? hurried(server, hooks) : hooks)).context, told);
    assert.equal(reads(server).at(-1).choose_ref, ref);
    if (reply === late) {
      release();
      await waitFor(() => fs.existsSync(hooks.queue().resultsDir) && fs.readdirSync(hooks.queue().resultsDir).length > 0, 10_000, 'the late read');
      answer = READ_NONE;
      assert.match((await prompt('after', 'Good morning.')).context, /no longer open when the user answered it/);
      continue;
    }
    answer = ended('expired');
    const again = await prompt('again', said);
    assert.equal(reads(server).at(-1).choose_ref, reply === down ? ref : undefined);
    assert.equal(String(again.context).includes('no longer open'), reply === down);
  }
  assert.equal(server.of('/memory/forget/prepare').length, 0);
});

test('a question that waits for a service nobody can ask is told once, and speaks only of itself', async () => {
  for (const away of [READ_AWAY, { status: 401, body: { code: 'unauthorized' } }, { status: 400, body: { code: 'invalid_request' } }]) {
    let answer = away;
    const server = await asksVenue(() => answer);
    const hooks = setup(server);
    let turn = 0;
    const prompt = (text) => hooks.call('prompt', { session: 'A', turn: String(turn += 1), text });
    await prompt(VENUE_ASKED);
    const notes = [];
    for (const text of ['Write a haiku about rain.', 'Now one about snow.', 'Please forget that I grow red tulips.', 'Add a title.']) {
      notes.push(String((await prompt(text)).context));
      assert.equal(reads(server).at(-1).choose_ref, 'the-question', 'the question still waits');
    }
    assert.deepEqual(notes.map((note) => note.includes(LIST_WAITS)), [true, false, false, false], notes.join('\n'));
    assert.ok(notes.every((note) => !note.includes('could not check whether')), 'the request is carried out from its Add');
    // Shown again, the list is a question like any other.
    answer = VENUE_LIST;
    assert.match((await prompt('The first or the third.')).context, /Cedar Hall/);
    answer = away;
    assert.ok((await prompt('1')).context.includes(LIST_WAITS));
  }
});

test('an unclear answer shows the same choices again, and the next number answers them', async () => {
  for (const slow of [false, true]) {
    const unclear = { body: { ...VENUE_LIST.body, account: { state: 'asks', reason: 'unclear', message: 'That answer took nothing.' } } };
    const { ready: held, release } = barrier();
    const server = await asksVenue((body) => (body.text === '1' ? endedBy('none')
      : slow && body.text ? held.then(() => unclear) : unclear));
    const hooks = setup(server);
    const prompt = (turn, text, by = hooks) => by.call('prompt', { session: 'A', turn, text });
    await prompt('ask', VENUE_ASKED);
    let shown = await prompt('unclear', '1 and 3', slow ? hurried(server, hooks) : hooks);
    if (slow) {
      release();
      assert.match(shown.context, /is still checking whether/);
      await waitFor(() => fs.existsSync(hooks.queue().chatForgetsFile), 10_000, 'the list that came back late');
      shown = await prompt('later', 'Good morning.');
    }
    assert.match(shown.context, /1\. "The venue is Cedar Hall\."[\s\S]*That answer took nothing\./);
    await prompt('clear', '1');
    assert.deepEqual([reads(server).at(-1).text, reads(server).at(-1).choose_ref], ['1', 'the-question']);
  }
});

test('a message about something else ends the question: that is said, and the message is handled as any other', async () => {
  const HIT_TEXT = 'The user lives at 12 Rua Augusta.';
  const own = {
    'Where do I live?': endedBy('other'),
    'Please forget my locker.': endedBy('other', readOf([['my locker', 'k-locker']])),
    'Maybe forget it.': endedBy('other', READ_UNSURE),
    'Forget where I sing.': { body: { ...VENUE_LIST.body, choose_ref: 'another', pick: 'other', choices: [{ n: 1, memory_id: 'private-id', statement: 'The user sings in Elm Hall.' }] } },
  };
  const wanted = {
    'Where do I live?': HIT_TEXT,
    'Please forget my locker.': '1 stored memory was forgotten',
    'Maybe forget it.': 'could not tell for sure, so nothing was forgotten',
    'Forget where I sing.': 'The user sings in Elm Hall.',
  };
  for (const slow of [false, true]) {
    for (const [text, answer] of Object.entries(own)) {
      const { ready: held, release } = barrier();
      const server = await asksVenue(() => (slow ? held.then(() => answer) : answer), {
        '/memory/search': () => ({ body: { data: [HIT('01JX0000000000000000000AD1', HIT_TEXT, { score: 0.9 })] } }),
        '/memory/forget/prepare': (body) => ({ body: plan(body) }),
        '/memory/forget/confirm': () => verified(1),
      });
      const hooks = setup(server);
      const prompt = (session, turn, said, by = hooks) => by.call('prompt', { session, turn, text: said });
      await prompt('A', 'ask', VENUE_ASKED);
      const first = await prompt('A', 'beside', text, slow ? hurried(server, hooks) : hooks);
      release();
      if (!slow) {
        assert.ok(first.context.includes(LIST_OVER) && first.context.includes(wanted[text]), first.context);
        if (answer.body.status === 'choose') {
          assert.deepEqual(first.receipts, [
            { status: 'declined', earlier: true, memories: 0, sentences: 0 },
            {
              status: 'choose', earlier: false, memories: 0, sentences: 0,
              choices: [{ n: 1, statement: 'The user sings in Elm Hall.' }],
            },
          ]);
        }
        continue;
      }
      assert.match(first.context, /is still checking whether/);
      await waitFor(() => outcomes(hooks.queue().resultsDir).length === (text.includes('locker') ? 2 : 1), 10_000, 'the late read');
      // Another chat hears nothing of the question, however often it asks.
      for (const turn of ['1', '2']) assert.ok(!String((await prompt('B', turn, 'Good morning.')).context).includes(LIST_OVER));
      const seen = [await prompt('A', 'later', 'Good morning.'), await prompt('A', 'last', 'Good night.')].map(({ context }) => String(context)).join('\n');
      assert.equal(seen.split(LIST_OVER).length, 2, seen);
    }
  }
});

test('a question the service has ended is not told as open while nobody reads the message', async () => {
  const unread = { status: 200, body: { status: 'unread', requests: [], unsettled: false } };
  for (const [reply, told] of [[endedBy('other', unread), true], [unread, false]]) {
    const server = await asksVenue(() => reply);
    const hooks = setup(server);
    const prompt = (turn, text) => hooks.call('prompt', { session: 'A', turn, text });
    await prompt('ask', VENUE_ASKED);
    const context = String((await prompt('beside', 'We moved to Ghent.')).context);
    assert.deepEqual([context.includes(LIST_OVER), context.includes(LIST_WAITS)], [told, false], context);
    await prompt('later', '1');
    assert.equal(reads(server).at(-1).choose_ref, undefined);
  }
});

test('the message after a question is read as typed, for it may ask for something of its own', async () => {
  const [said, hidden] = ['Forget that my number is +1 202 555 0143.', 'my number is [redacted phone]'];
  const number = /555\W?0143/;
  const server = await asksVenue(() => endedBy('other', readOf([[hidden, 'k-number']])), {
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server);
  await hooks.call('prompt', { session: 'A', turn: 'ask', text: VENUE_ASKED });
  const { context } = await hooks.call('prompt', { session: 'A', turn: 'own', text: said });
  assert.match(context, /1 stored memory was forgotten/);
  assert.deepEqual([reads(server).at(-1).text, reads(server).at(-1).choose_ref], [said, 'the-question']);
  // Nothing else holds the value: no other request, no file and no note.
  assert.equal(server.of('/memory/forget/prepare')[0].body.statement, hidden);
  assert.doesNotMatch(JSON.stringify(server.requests.filter(({ route }) => route !== '/memory/forget/read')) + context, number);
  assert.ok(!treeTexts(hooks.stateDir).some(({ text }) => number.test(text)));
});

test('the message after a question goes with the one before it', async () => {
  const server = await asksVenue(() => READ_NONE);
  const hooks = setup(server);
  await hooks.call('prompt', { session: 'A', turn: '1', text: VENUE_ASKED });
  await hooks.call('prompt', { session: 'A', turn: '2', text: 'Forget what I just said.' });
  const { choose_ref: ref, previous } = reads(server).at(-1);
  assert.deepEqual([ref, previous], ['the-question', VENUE_ASKED]);
});

test('news of an earlier forget is told beside a new question', async () => {
  const server = await asksVenue(() => READ_NONE);
  const hooks = setup(server);
  await hooks.queue().addChatForgets([{ status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0 }]);
  const { context } = await hooks.call('prompt', { session: 'A', turn: '1', text: VENUE_ASKED });
  assert.match(context, /1 stored memory was forgotten[\s\S]*Cedar Hall/);
});

test('a notice stands behind the news of an earlier forget and before the recall block', async () => {
  const server = await serve({
    '/memory/search': () => ({ body: { data: [HIT('01JX0000000000000000000001', 'The venue is Cedar Hall.', { score: 0.9 })] } }),
    '/memory/forget/read': () => READ_NONE,
  });
  const wait = Number(PATIENT_MS);
  const settings = await testSettings(server.url, path.join(root, 'notice-place'), { recallTimeoutMs: wait, forgetTimeoutMs: wait });
  const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'cursor', env: {} });
  memory.flush = () => false;
  await memory.queue.addChatForgets([{ status: 'forgotten', forgotten: 1, withheld: 0, bundled: 0 }]);
  await memory.update(memory.sessionId('A'), (state) => { state.historyNotice = true; });
  const { context } = await memory.prompt({ session: 'A', turn: '1', text: 'Which venue do I use?' });
  const places = [FORGET_HEADER, '1 stored memory was forgotten', 'Choose New Chat in Cursor', RECALL_HEADER, 'Cedar Hall', '</quotemem-recall>']
    .map((part) => context.indexOf(part));
  assert.ok(places[0] === 0 && !places.includes(-1), context);
  assert.deepEqual(places, places.toSorted((one, other) => one - other), context);
  assert.ok(context.endsWith('</quotemem-recall>'), context);
});

test('a background choice is fetched for display without consuming the prompt that delivers it', async () => {
  const ref = 'background-choice-reference';
  const display = 'The newer venue is Cedar Hall.';
  const choice = { body: { status: 'choose', choose_ref: ref, choices: [{ n: 1, memory_id: 'private-id', statement: display }] } };
  const { ready: held, release } = barrier();
  let slow = true;
  let fetches = 0;
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': (body) => {
      if (body.text === 'Forget which venue I use.') {
        if (slow) {
          slow = false;
          return held.then(() => choice);
        }
        return choice;
      }
      if (body.text === '' && body.choose_ref === ref) {
        fetches += 1;
        return fetches === 1 ? { status: 503, body: { code: 'service_unhealthy', retryable: true } } : choice;
      }
      return READ_NONE;
    },
  });
  const hooks = setup(server);
  const prompt = (session, turn, text, by = hooks) => by.call('prompt', { session, turn, text });
  await prompt('A', 'ask', 'Forget which venue I use.', hurried(server, hooks));
  release();
  const file = hooks.queue().chatForgetsFile;
  await waitFor(() => fs.existsSync(file), 5000, 'the background choice reference');
  const disk = fs.readFileSync(file, 'utf8');
  assert.ok(disk.includes(ref) && !disk.includes(display) && !disk.includes('private-id'));
  const other = await prompt('B', 'unrelated', 'What is the venue?');
  assert.ok(!String(other.context).includes(display));
  assert.equal(reads(server).at(-1).choose_ref, undefined);
  const missed = await prompt('A', 'retry-later', '1');
  assert.ok(!String(missed.context).includes(display));
  assert.ok(reads(server).some((body) => body.text === '' && body.choose_ref === ref));
  const notice = await prompt('A', 'delivers-choice', '1');
  assert.ok(notice.context.includes(display));
  assert.ok(!notice.context.includes(ref));
  assert.equal(reads(server).at(-1).text, '');
  assert.equal(reads(server).at(-1).choose_ref, ref);
  assert.equal(server.of('/memory/forget/prepare').length, 0);
  await prompt('A', 'reply', '都不要');
  assert.equal(reads(server).at(-1).text, '都不要');
  assert.equal(reads(server).at(-1).choose_ref, ref);
  await prompt('A', 'later', '1');
  assert.equal(reads(server).at(-1).choose_ref, undefined);

  await hooks.queue().addChatForgets([{ status: 'choose', reference: 'stale-ref', session: 'test-host:A' }]);
  const stale = await prompt('A', 'stale', '1');
  assert.ok(!String(stale.context).includes(display));
  assert.ok(reads(server).some((body) => body.text === '' && body.choose_ref === 'stale-ref'));
  assert.equal(reads(server).at(-1).text, '1');
  assert.equal(reads(server).at(-1).choose_ref, undefined);
  await prompt('A', 'after-stale', '1');
  assert.equal(reads(server).at(-1).choose_ref, undefined);
  assert.equal(server.of('/memory/forget/prepare').length, 0);
});

test('forget read: a message the service reads as asking none forgets nothing', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': () => READ_NONE,
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server);
  await hooks.call('prompt', { session: 'Q', turn: 'q0', text: 'Hi there.' });
  const texts = ['Would you forget my address if I asked?', '> Forget my phone number.\n\nWhat did I mean by that note?', 'Please forget my address.'];
  for (const [n, text] of texts.entries()) {
    const result = await hooks.call('prompt', { session: 'Q', turn: `q${n + 1}`, text });
    assert.notEqual(result.kind, 'forget', text);
  }
  assert.deepEqual(reads(server).slice(1).map((body) => body.text), texts);
  assert.equal(server.of('/memory/forget/prepare').length, 0, 'the plugin reads no request of its own');
});

test('forget read: a message the parse could not settle forgets nothing and asks the user', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [HIT('01JX0000000000000000000AD1', 'The user lives at 12 Rua Augusta.', { score: 0.9 })] } }),
    '/memory/forget/read': (body) => (body.text.startsWith('Hi') ? READ_NONE : READ_UNSURE),
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
  });
  const hooks = setup(server);
  await hooks.call('prompt', { session: 'U', turn: 'u1', text: 'Hi there.' });
  const result = await hooks.call('prompt', { session: 'U', turn: 'u2', text: 'Where do I live? Maybe forget it.' });
  assert.equal(result.kind, 'forget');
  assert.match(result.context, /could not tell for sure, so nothing was forgotten/);
  assert.doesNotMatch(result.context, /Rua Augusta|Where do I live/, 'no recall and no word of the message');
  assert.equal(server.of('/memory/forget/prepare').length, 0);
});

test('forget read: a read not answered in time goes on in the background, and the next prompt reports it', { timeout: HANG_MS }, async () => {
  const { ready: held, release } = barrier();
  const ASK = 'Please drop Corvane Labs from what you know about me.';
  let asked = 0;
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': async (body) => {
      if (body.text !== ASK) return READ_NONE;
      asked += 1;
      // The first read is slower than the hook's time; the background one is answered at once.
      if (asked === 1) await held;
      return readOf([['Corvane Labs', 'k-corvane']]);
    },
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server, { QUOTEMEM_RECALL_TIMEOUT_MS: String(READ_MS) });
  await hooks.call('prompt', { session: 'B', turn: 'b1', text: 'Write to dana@example.org' });
  const slow = await hooks.call('prompt', { session: 'B', turn: 'b2', text: ASK });
  release();
  // Not read in time: no forget is claimed, and the turn says the message is
  // still being checked, so the model neither forgets anything itself nor
  // says that nothing was forgotten (it did both in the real-CLI check).
  assert.match(slow.context, /still checking whether the user's message asks to forget something/);
  assert.match(slow.context, /Do not use the memory tools to forget anything for this message/);
  assert.doesNotMatch(slow.context, /forgotten:|Done:|Corvane/);
  await waitFor(() => server.of('/memory/forget/confirm').length === 1, 10_000, 'the background read forgot what it found');
  const [previous, late, queued] = reads(server);
  assert.equal(late.previous_turn_key, previous.turn_key);
  assert.equal(queued.previous_turn_key, previous.turn_key);
  assert.deepEqual(server.of('/memory/forget/prepare').map((r) => [r.body.statement, r.body.request_key]), [['Corvane Labs', 'k-corvane']]);
  await waitFor(() => outcomes(hooks.queue().resultsDir).length >= 2, 5000, 'the outcomes');
  const next = await hooks.call('prompt', { session: 'B', turn: 'b3', text: 'Thanks. Now write a haiku.' });
  assert.match(next.context, /An earlier request of the user to forget something has finished now\. Done: 1 stored memory was forgotten/);
  assert.doesNotMatch(next.context, /Corvane/);
});

// A message beside whose secret too little stands to be saved: no Add holds it, so the service
// reads it in the background when it did not read it with the prompt.
const ALONE = '忘掉验证码1234';
const ALONE_SENT = '忘掉验证码[redacted credential]';
const readsAlone = (first = null) => {
  let asked = 0;
  return {
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': (body) => {
      if (body.text !== ALONE) return READ_NONE;
      asked += 1;
      return (asked === 1 && first) || readOf([['验证码', 'k-code']]);
    },
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => verified(1),
  };
};
const UNREAD = { status: 503, body: { code: 'provider_unavailable' } };
const QUICK = { QUOTEMEM_CAPTURE_RETRY_BASE_MS: '50' };
const routes = (server) => server.requests.map(({ route }) => route.replace('/memory/', '')).filter((route) => route !== 'search');
const VALUE_ALONE = alone('1234');
const holdsNoValue = (server, hooks) => {
  // The service on this computer reads the message as typed, to find what it stored.
  const others = server.requests.filter(({ route }) => route !== '/memory/forget/read');
  assert.doesNotMatch(JSON.stringify(others), VALUE_ALONE, 'the value was sent');
  assert.ok(!treeTexts(hooks.stateDir).some(({ text }) => text.includes('验证码1234')), 'the value is on disk');
  assert.ok(!server.of('/memory/add').some(({ body }) => JSON.stringify(body).includes('验证码')), 'only a secret is not saved');
};

test('forget read: a message no batch holds is read in the background when the service did not read it', async () => {
  const breaker = (stateDir) => {
    fs.mkdirSync(stateDir, { recursive: true });
    fs.writeFileSync(path.join(stateDir, 'recall-breaker.json'), JSON.stringify({ blockedUntil: Date.now() + 60_000, failures: 1, timeouts: 0 }));
  };
  for (const [name, first, prepare, direct] of [
    ['the service answers 503', UNREAD, () => {}, ['forget/read']],
    ['recall pauses after failures', null, breaker, []],
  ]) {
    const server = await serve(readsAlone(first));
    const hooks = setup(server, QUICK);
    await hooks.turn('A', 1, 'My cat is called Miso.', 'Nice name.');
    prepare(hooks.stateDir);
    const read = server.of('/memory/forget/read').length;
    await hooks.call('prompt', { session: 'A', turn: 'p2', text: ALONE });
    await waitFor(() => server.of('/memory/forget/confirm').length === 1, 10_000, `${name}: the forget`);
    // What was said before the request is stored before it is read.
    assert.deepEqual(routes(server).slice(read), [...direct, 'add', 'forget/read', 'forget/prepare', 'forget/confirm'], name);
    await waitFor(() => outcomes(hooks.queue().resultsDir).length >= 2, 5000, 'the outcomes');
    const next = await hooks.call('prompt', { session: 'A', turn: 'p3', text: 'Thanks. Now write a haiku.' });
    assert.match(next.context, /An earlier request of the user to forget something has finished now\. Done: 1 stored memory was forgotten/, name);
    holdsNoValue(server, hooks);
  }
});

test('forget read: a message no batch holds waits out a service that is down', async () => {
  const port = await freePort();
  const hooks = setup({ url: `http://127.0.0.1:${port}` }, QUICK);
  await hooks.call('prompt', { session: 'A', turn: 'p1', text: ALONE });
  await waitFor(() => fs.existsSync(path.join(hooks.queue().dir)) && hooks.queue().entries().length === 1, 5000, 'the read waits');
  const server = await serve(readsAlone(), port);
  await waitFor(async () => {
    await hooks.call('prompt', { session: 'B', turn: `b${Date.now()}`, text: 'What is my cat called?' });
    return server.of('/memory/forget/confirm').length === 1;
  }, 15_000, 'the forget after the outage');
  holdsNoValue(server, hooks);
});

test('recall distinguishes two contacts in the millisecond the connection failed', async (t) => {
  const settings = await testSettings(DOWN_URL, tempDir());
  const memory = new core.HookMemory({ settings, host: 'test-host', log: memoryLog(), env: {} });
  const now = Date.now();
  t.mock.method(Date, 'now', () => now);
  memory.queue.noteContact();
  await memory.recall('A', 'What is my cat called?', []);
  assert.equal(memory.breaker().open, true, 'the earlier contact does not end the pause');
  new DiskQueue(settings, memoryLog()).noteContact();
  assert.equal(memory.breaker().open, false, 'the later contact ends the pause');
});

test('recall searches again once the queue has reached a service that was down', { timeout: HANG_MS }, async () => {
  const port = await freePort();
  const hooks = setup({ url: `http://127.0.0.1:${port}` }, QUICK);
  const question = 'What is my cat called?';
  await hooks.turn('A', 1, 'My cat is called Miso.', 'Nice name.');
  await hooks.call('end', { session: 'A' });
  assert.equal((await hooks.call('prompt', { session: 'B', turn: 'b1', text: question })).kind, 'unavailable');
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }), '/memory/search': () => ({ headers: NO_FORGETS, body: { data: [HIT('01JX0000000000000000000001', "The user's cat is called Miso")] } }) }, port);
  await waitFor(() => server.of('/memory/add').length >= 1 && hooks.queue().contactAt() > 0, 15_000, 'the queue after the outage');
  // Well before the pause of 30 s that the refused connection began is over.
  const back = await hooks.call('prompt', { session: 'B', turn: 'b2', text: question });
  assert.match(back.context, /cat is called Miso/);
  // A pause for a slow service or a refused token is not about the connection.
  for (const pause of [(it) => { it.fail('timeout'); it.fail('timeout'); }, (it) => it.authPause()]) {
    const breaker = new RecallBreaker();
    pause(breaker);
    assert.equal(RecallBreaker.from(breaker.toJSON(), () => 'new contact').open, true);
  }
});

test('forget read: with saving off, only a message that is mostly a secret waits for a service that is down', async () => {
  const hooks = setup({ url: DOWN_URL }, { ...QUICK, QUOTEMEM_CAPTURE_EVERY: 'off' });
  await hooks.call('prompt', { session: 'A', turn: 'p1', text: 'I moved to Porto last spring.' });
  assert.equal(hooks.queue().entries().length, 0);
  await hooks.call('prompt', { session: 'A', turn: 'p2', text: ALONE });
  const [waiting, ...more] = hooks.queue().entries().map(({ file }) => JSON.parse(fs.readFileSync(file, 'utf8')));
  assert.deepEqual([waiting.read, waiting.body.text, more], [true, ALONE_SENT, []]);
  assert.equal(typeof waiting.typed, 'string', 'what was typed waits sealed');
  assert.doesNotMatch(JSON.stringify(waiting), VALUE_ALONE);
});

test('forget read: a message no batch holds that could not be read is told of; one of a batch is not', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/forget/read': (body) => (body.text.startsWith('Thanks') ? READ_NONE : UNREAD),
  });
  const hooks = setup(server, { ...QUICK, QUOTEMEM_CAPTURE_MAX_ATTEMPTS: '1' });
  for (const [session, text, times, told] of [['A', ALONE, 2, true], ['B', 'Please forget my locker.', 1, false]]) {
    const before = server.of('/memory/forget/read').length;
    await hooks.call('prompt', { session, turn: 'p1', text });
    await waitFor(() => server.of('/memory/forget/read').length === before + times && hooks.queue().entries().length === 0, 8000, `${text}: the reads`);
    const next = await hooks.call('prompt', { session, turn: 'p2', text: 'Thanks. Write a haiku.' });
    if (told) assert.match(next.context, /could not check whether an earlier message of the user asks to forget something/);
    else assert.equal(next.context, null);
    assert.equal(server.of('/memory/forget/read').filter(({ body }) => !body.text.startsWith('Thanks')).length, before - (told ? 0 : 1) + times);
  }
});

const KEY_ALONE = 'sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz012345';
test('forget read: a message of nothing but a key asks nothing: it is not read, nor holds what follows', async () => {
  const server = await serve({ '/memory/add': () => ({ body: { success: true } }), '/memory/forget/read': () => UNREAD });
  const hooks = setup(server, QUICK);
  const { context } = await hooks.call('prompt', { session: 'A', turn: 'p1', text: KEY_ALONE });
  assert.equal(context, null);
  assert.deepEqual([reads(server), hooks.queue().entries()], [[], []]);
});

const UNCHECKED = /could not check whether the user's message asks to forget something, so nothing was forgotten for it/;
test('forget read: a message nobody reads, now or with its batch, is told of beside the recall', async () => {
  const HOME = HIT('01JX0000000000000000000AD1', 'The user lives in Oslo.', { score: 0.9 });
  const says = (code, status) => ({ status, body: { code } });
  for (const [name, answer, every, told] of [
    ['the model is out, a batch holds the message', UNREAD, '3', false],
    ['the model is out, saving is off', UNREAD, 'off', true],
    ['the service is busy, saving is off', says('delivery_busy', 429), 'off', true],
    ['the read fails, saving is off', says('invalid_request', 422), 'off', true],
    ['the model refuses the message, a batch holds it', READ_REFUSED, '3', true],
    ['the model refuses the message, saving is off', READ_REFUSED, 'off', true],
    ['the message asks nothing, saving is off', READ_NONE, 'off', false],
  ]) {
    const server = await serve({
      '/memory/add': () => ({ body: { success: true } }),
      '/memory/search': () => ({ body: { data: [HOME] } }),
      '/memory/forget/read': () => answer,
    });
    const hooks = setup(server, { ...QUICK, QUOTEMEM_CAPTURE_EVERY: every });
    const { context } = await hooks.call('prompt', { session: 'A', turn: 'p1', text: 'Where do I live? Delete my address.' });
    assert.match(context, /The user lives in Oslo\./, name);
    assert.equal(UNCHECKED.test(context), told, name);
    assert.doesNotMatch(context, /may ask to forget/, name);
    assert.equal(hooks.queue().entries().length, 0, name);
  }
});

test('forget read: a message whose late read nobody can make is told of with the next prompt', { timeout: HANG_MS }, async () => {
  for (const [name, late, every, told] of [
    ['a batch holds the message', UNREAD, '3', false],
    ['saving is off', UNREAD, 'off', true],
    ['the model refuses it, a batch holds it', READ_REFUSED, '3', true],
  ]) {
    const { ready: held, release } = barrier();
    let asked = 0;
    const server = await serve({
      '/memory/add': () => ({ body: { success: true } }),
      '/memory/search': () => ({ body: { data: [] } }),
      '/memory/forget/read': async (body) => {
        if (body.text.startsWith('Thanks')) return READ_NONE;
        asked += 1;
        if (asked === 1) await held;
        return late;
      },
    });
    const hooks = setup(server, {
      ...QUICK, QUOTEMEM_CAPTURE_EVERY: every, QUOTEMEM_CAPTURE_MAX_ATTEMPTS: '1',
      QUOTEMEM_RECALL_TIMEOUT_MS: String(READ_MS),
    });
    const first = await hooks.call('prompt', { session: 'A', turn: 'p1', text: 'Delete my address.' });
    release();
    assert.match(first.context, /still checking whether the user's message asks to forget something/, name);
    await waitFor(() => outcomes(hooks.queue().resultsDir).length === 1, 10_000, `${name}: the read is given up`);
    const { context } = await hooks.call('prompt', { session: 'A', turn: 'p2', text: 'Thanks. Write a haiku.' });
    if (told) assert.match(context, /could not check whether an earlier message of the user asks to forget something/, name);
    else assert.equal(context, null, name);
  }
});

test('forget read: a transcript\'s message no batch holds is read in its place among the batches', async () => {
  const server = await serve(readsAlone());
  const hooks = setup(server, QUICK);
  fs.mkdirSync(hooks.stateDir, { recursive: true });
  const file = path.join(hooks.stateDir, '..', 'alone.jsonl');
  const said = ['Write to dana@example.org', ALONE, 'I moved to Porto last spring.'];
  const line = (role, text) => `${JSON.stringify({ role, message: { content: [{ type: 'text', text: role === 'user' ? `<user_query>\n${text}\n</user_query>` : text }] } })}\n`;
  fs.writeFileSync(file, said.map((text) => line('user', text) + line('assistant', 'Noted, thank you.')).join(''));
  await hooks.call('catchUp', { session: 'T', file, completed: true });
  await waitFor(() => server.of('/memory/add').length === 2 && hooks.queue().entries().length === 0, 10_000, 'the turns and the read');
  // What was said after the request is stored after the forget, which so never takes it.
  assert.deepEqual(routes(server), ['add', 'forget/read', 'forget/prepare', 'forget/confirm', 'add']);
  const [read] = reads(server);
  assert.deepEqual([read.text, read.previous], [ALONE, core.redactText(said[0]).text]);
  assert.equal(read.previous_turn_key, '');
  // The transcript read again from its start asks for nothing twice.
  fs.rmSync(path.join(hooks.stateDir, 'sessions'), { recursive: true, force: true });
  await hooks.call('catchUp', { session: 'T', file, completed: true });
  await waitFor(() => server.of('/memory/add').length === 4 && hooks.queue().entries().length === 0, 10_000, 'the turns again');
  assert.equal(server.of('/memory/forget/read').length, 1);
  assert.match((await hooks.call('prompt', { session: 'T', turn: 't4', text: 'Thanks.' })).context, /Done: 1 stored memory was forgotten/);
  holdsNoValue(server, hooks);
});

test('forget read: the parse answers yes, no or unsure; any other status forgets nothing', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': () => ({ body: { ...readOf([['my address', 'k1']]).body, status: 'requests' } }),
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server);
  const result = await hooks.call('prompt', { session: 'Y', turn: 'y1', text: 'Please forget my address.' });
  assert.notEqual(result.kind, 'forget');
  assert.equal(server.of('/memory/forget/prepare').length, 0);
  assert.match(fs.readFileSync(path.join(hooks.stateDir, 'quotemem.log'), 'utf8'), /forget-read.*unexpected_answer/);
});

test('forget read: a service that cannot read requests forgets nothing; the plugin reads none itself', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/read': () => ({ status: 404, body: { detail: 'Not Found' } }),
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => verified(1),
  });
  const hooks = setup(server);
  const result = await hooks.call('prompt', { session: 'A', turn: 'a1', text: 'Please forget my address.' });
  assert.notEqual(result.kind, 'forget');
  assert.deepEqual(reads(server).map((body) => body.text), ['Please forget my address.']);
  assert.equal(server.of('/memory/forget/prepare').length, 0, 'no reading of its own');
  assert.match(fs.readFileSync(path.join(hooks.stateDir, 'quotemem.log'), 'utf8'), /forget-read.*no_read_route/);
});

test('a confirmed forget gives each context hook its own next-chat guidance once', async () => {
  const server = await serve({
    '/memory/add': () => ({ body: { success: true } }),
    '/memory/search': () => ({ body: { data: [] } }),
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => verified(1),
  });
  for (const [host, advice] of Object.entries({
    'gemini-cli': '/clear', openclaw: '/new', goose: 'without --resume',
    devin: 'new session in Devin', cline: 'New Task in Cline',
  })) {
    const hooks = setup(server, { TEST_HOST: host });
    await hooks.turn('A', 1, 'Please forget that my dog is called Rex.', 'Done.');
    const prompt = (session, turn) => hooks.call('prompt', { session, turn, text: 'Continue.' });
    assert.equal((await prompt('B', 'other')).notice, undefined);
    const next = await prompt('A', 'next');
    assert.ok(next.context.includes(advice), host);
    assert.doesNotMatch(next.context, /Rex/);
    assert.equal((await prompt('A', 'again')).notice, undefined);
  }
});

test('a service on another computer never gets privacy data, whatever it says it keeps, and the user is told once', async () => {
  const key = `ghp_${'x0'.repeat(18)}`;
  const values = ['dana.reyes@example.org', '1234 5678', key, 'reyes@mail.example.org', 'hunter2210'];
  const keeps = { 'x-quotemem-secrets': 'kept' };
  const server = await serve({
    '/memory/add': () => ({ body: { success: true }, headers: keeps }),
    '/memory/search': () => ({ body: { data: [] }, headers: { ...keeps, ...NO_FORGETS } }),
    '/memory/forget/read': (body) => (body.text.startsWith('Please forget') ? readOf([[body.text.slice(19, -1), 'k-mail']]) : READ_NONE),
    '/memory/forget/prepare': (body) => ({ body: plan(body), headers: keeps }),
    '/memory/forget/confirm': () => ({ ...verified(1), headers: keeps }),
  });
  const { url, env } = onAnotherComputer(server, root);
  const hooks = setup({ url }, env);
  const said = await hooks.call('prompt', { session: 'R', turn: 'r1', text: `What is my address? Mail ${values[0]}, call +49 30 ${values[1]}, key ${key}.` });
  assert.match(said.context, /Tell the user once, in their language: The memory service is on another computer\./);
  await hooks.call('reply', { session: 'R', turn: 'r1', text: `I wrote to ${values[3]}; the password is ${values[4]} now.` });
  const forget = await hooks.call('prompt', { session: 'R', turn: 'r2', text: `Please forget that my email is ${values[0]}.` });
  assert.equal(forget.kind, 'forget');
  assert.doesNotMatch(forget.context, /another computer/);
  await hooks.call('reply', { session: 'R', turn: 'r2', text: 'Done.' });
  await hooks.call('end', { session: 'R' });
  await waitFor(() => server.of('/memory/add').length === 2, 8000, 'both batches');
  for (const route of ['/memory/add', '/memory/search', '/memory/forget/read', '/memory/forget/prepare', '/memory/forget/confirm']) assert.ok(server.of(route).length > 0, route);
  const sent = JSON.stringify(server.requests);
  const files = treeTexts(hooks.stateDir).map(({ text }) => text).join('\n');
  for (const value of values) {
    assert.ok(!sent.includes(value), `${value} was sent`);
    assert.ok(!files.includes(value), `${value} is on disk`);
  }
  assert.ok(server.requests.every((r) => r.headers['x-quotemem-secrets'] === undefined));
  assert.deepEqual(server.of('/memory/add')[0].body.messages.map((m) => m.content), [
    'What is my address? Mail [redacted email], call [redacted phone], key [redacted credential].',
    'I wrote to [redacted email]; the password is [redacted credential] now.',
  ]);
});

test('a turn whose batch the queue folder does not take stays with the chat and is queued by its next turn', async () => {
  const settings = await testSettings(DOWN_URL, path.join(root, 'unqueued'), { captureEvery: 1 });
  const lines = [];
  const memory = new core.HookMemory({ settings, log: memoryLog(lines), host: 'test', env: {} });
  memory.flush = () => false;
  const say = async (n, text) => {
    await memory.prompt({ session: 'S', turn: `t${n}`, text });
    await memory.reply({ session: 'S', turn: `t${n}`, text: 'Noted.' });
  };
  const real = fs.renameSync;
  // Another process holds the files of the queue (as Windows answers then).
  fs.renameSync = (from, to) => {
    if (String(to).startsWith(memory.queue.dir)) throw Object.assign(new Error('held'), { code: 'EPERM' });
    return real(from, to);
  };
  try {
    await say(1, 'My kite is orange.');
  } finally {
    fs.renameSync = real;
  }
  assert.equal(memory.queue.entries().length, 0);
  assert.ok(lines.some((line) => /queue-write.*EPERM/.test(line)), lines.join('\n'));
  assert.ok(memory.idleDueAt() !== null, 'the idle sweep takes it when no turn follows');
  await say(2, 'My boat is green.');
  const said = memory.queue.entries().map(({ file }) => core.readJson(file).body.messages[0].content);
  assert.deepEqual(said, ['My kite is orange.', 'My boat is green.']);
  assert.equal(memory.idleDueAt(), null);
});

test('embedded receipts keep several earlier outcomes alongside recall without names', async () => {
  const server = await serve({
    '/memory/search': () => ({ body: {
      data: [HIT('01JX0000000000000000000TB1', 'The user prefers tabs.', { score: 0.9 })],
    } }),
  });
  const hooks = setup(server, { QUOTEMEM_FORGET: 'off' });
  await hooks.queue().addChatForgets([
    { status: 'forgotten', forgotten: 1, withheld: 2, statement: 'private' },
    { status: 'left', forgotten: 2, dependents: 1, request: 'private' },
  ]);
  const prompt = { session: 'A', turn: 'a1', text: 'What do I prefer, tabs or spaces?' };
  const result = await hooks.call('prompt', prompt);
  assert.equal(result.kind, 'recall');
  assert.ok(result.context.startsWith(FORGET_HEADER));
  assert.deepEqual(result.receipts, [
    { status: 'forgotten', earlier: true, memories: 1, sentences: 2 },
    { status: 'incomplete', earlier: true, memories: 3, sentences: 0 },
  ]);
  assert.equal((await hooks.call('prompt', { ...prompt, turn: 'a2' })).receipts, undefined);
});

test('embedded receipts distinguish a held match from no match '
  + 'and an unconfirmed job', async () => {
  const hooks = setup(await serve({}), { QUOTEMEM_FORGET: 'off' });
  const queue = hooks.queue();
  await queue.addChatForgets([{ status: 'nothing_matched' }]);
  const items = ['held', 'busy', 'other'].map(requestId => ({ requestId, at: Date.now() }));
  const file = path.join(queue.ownerDir, 'forgets.json');
  fs.writeFileSync(file, JSON.stringify({ version: 1, items }));
  queue.writeResult('held', { status: 'nothing', reason: 'held', matched: 'private' });
  queue.writeResult('busy', { status: 'failed', code: 'delivery_busy' });
  queue.writeResult('other', { status: 'failed', code: 'private', reason: 'private' });
  const result = await hooks.call('prompt', { session: 'A', turn: '1', text: 'Write a haiku.' });
  assert.match(result.context, /could not make sure that only this would go/);
  const counts = { earlier: true, memories: 0, sentences: 0 };
  assert.deepEqual(result.receipts, [
    { ...counts, status: 'nothing', reason: 'held' },
    { ...counts, status: 'failed', reason: 'delivery_busy' },
    { ...counts, status: 'failed' },
    { ...counts, status: 'nothing' },
  ]);
});

for (const [turn, delta, delayed, asks] of [
  ['a', 0, false, true], ['b', -60000, false, true],
  ['a', 10, true, true], ['b', -60000, true, true],
  ['a', 10, false, true], ['b', 0, true, false],
  ['a', -60000, true, false], ['a', 0, false, false],
]) {
  test(`running turn ${turn}, clock ${delta}, delayed ${delayed}, forget ${asks}`, async () => {
    const fact = 'Je vis à Lille.';
    const text = asks ? 'Oubliez ma ville.' : 'Voy a visitar Valencia.';
    const server = await serve({
      '/memory/add': () => ({ body: { success: true } }),
      '/memory/forget/read': () => asks ? readOf([['Lille', 'k-ville']]) : READ_NONE,
      '/memory/forget/prepare': () => ({ body: {
        schema_version: 1, status: 'completed', receipt: verified(1).body,
      } }),
    });
    const settings = await testSettings(server.url, tempDir(), {
      recall: 'off', captureEvery: 3, forget: 'auto',
    });
    const memory = new core.HookMemory({
      settings, log: memoryLog(), host: 'test', env: {}, overlap: true,
    });
    memory.flush = () => false;
    memory.queue.waitResult = async () => null;
    memory.readRequests = async ({ text: words }) => {
      if (words !== text) return { status: 'none' };
      if (delayed) return { status: 'retry', timeout: true, sent: true };
      return asks ? { status: 'requests',
        requests: [{ statement: 'Lille', requestKey: 'k-ville' }] } : { status: 'none' };
    };
    const time = Date.now();
    await memory.prompt({ session: 'S', turn: 'a', text: fact, time });
    await memory.prompt({ session: 'S', turn, text, time: time + delta });
    await core.runFlusher(settings, memoryLog());
    const actions = server.requests.map(r => r.route).filter(r =>
      r === '/memory/add' || r === '/memory/forget/prepare');
    assert.deepEqual(actions, asks ? ['/memory/add', '/memory/forget/prepare'] : []);
    assert.equal(reads(server).length, delayed ? 1 : 0);
    const state = JSON.parse(fs.readFileSync(memory.fileOf('test:S'), 'utf8'));
    const pending = [...(state.running ?? []), state.open].flatMap(t => t.users.map(u => u.text));
    assert.deepEqual(pending, asks ? [text] : [fact, text]);
    if (asks) {
      const messages = server.of('/memory/add')[0].body.messages;
      assert.deepEqual(messages.map(m => m.content), [fact]);
      assert.equal(messages[0].timestamp, time);
    }
  });
}

for (const [ahead, offline] of [[true, false], [false, true], [false, false]]) {
  test(`question at prompt entry, clock ahead ${ahead}, offline ${offline}`, async () => {
    const server = await asksVenue(() => endedBy('none'));
    const settings = await testSettings(server.url, tempDir(), {
      recall: 'off', captureEvery: 0, forget: 'auto',
    });
    const memory = new core.HookMemory({
      settings, log: memoryLog(), host: 'test', env: {}, forgetWaitMs: 0,
    });
    memory.flush = () => false;
    const prompt = (turn, text) => memory.prompt({ session: 'A', turn, text });
    await prompt('ask', VENUE_ASKED);
    const file = memory.fileOf('test:A');
    const state = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.equal(state.choice.reference, 'the-question');
    if (ahead) {
      state.choice.at += 3600000;
      fs.writeFileSync(file, JSON.stringify(state));
    }
    const read = memory.readRequests.bind(memory);
    if (offline) memory.readRequests = async () => ({
      status: 'retry', transport: true, code: 'ECONNREFUSED',
    });
    await prompt('reply', '1');
    memory.readRequests = read;
    if (offline) await core.runFlusher(settings, memoryLog());
    await prompt('another', 'I bought a ticket for Cedar Hall.');
    const answers = reads(server).filter(row => row.choose_ref);
    assert.deepEqual(answers.map(r => r.text), ['1']);
    assert.equal(answers[0].choose_ref, 'the-question');
  });
}

test('a live prompt carries only a write seen before entry, through a restart', async () => {
  let next = 0;
  const proof = (i) => [9000 + i, 100, 'a'.repeat(64)];
  const server = await serve({
    '/agent/status': () => ({ body: { after_write: proof(++next) } }),
    '/memory/add': () => ({ body: { success: true } }),
  });
  const settings = await testSettings(server.url, tempDir(), {
    recall: 'off', forget: 'off', captureEvery: 1,
  });
  const hook = () => {
    const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test', env: {} });
    memory.flush = () => false;
    return memory;
  };
  const send = async (session, time) => {
    await hook().prompt({ session, text: 'Je travaille à Lyon.', time });
    await hook().reply({ session, text: 'Très bien.', time });
    await core.runFlusher(settings, memoryLog());
    return server.of('/memory/add').at(-1);
  };
  const field = 'x-quotemem-after-write';
  assert.equal((await send('s', 500)).headers[field], undefined);
  const seen = next;
  const reply = await send('s', 501);
  assert.equal(reply.headers[field], JSON.stringify(proof(seen)));
  assert.equal(reply.body.messages[0].timestamp, 501);
  assert.equal(JSON.stringify(reply.body).includes('afterWrite'), false);
  assert.equal((await send('s', 10)).headers[field], undefined);
  assert.equal((await send('t', 600)).headers[field], undefined);
});
