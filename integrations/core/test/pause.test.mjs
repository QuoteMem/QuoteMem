import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import { runHook as claudeHook } from '../../claude-code/scripts/adapter.mjs';
import { handle as codexHook } from '../../codex/hook.mjs';
import { runHook } from '../../hooks/quotemem-hook.mjs';
import { registerQuoteMem } from '../../openclaw/index.mjs';
import { createAdapter } from '../../opencode/adapter.js';
import { ensureService, resumeService, SERVICE_RELEASE } from '../autostart.mjs';
import { buildJobs } from '../capture.mjs';
import { DiskQueue, runFlusher, STOPPED_CAPTURE_AGE_MS, STOPPED_CAPTURE_BYTES } from '../diskqueue.mjs';
import { checkHistoryAhead, requestHistory } from '../history.mjs';
import { KEPT_FILE } from '../history-kept.mjs';
import { HookMemory } from '../hooks.mjs';
import {
  beginWorker, lifecycleDir, lifecycleGate, pauseEpoch, watchWorker,
} from '../lifecycle.mjs';
import { releaseLock, writeFileAtomic } from '../lock.mjs';
import { ownerRecord, processIdentity } from '../proc.mjs';
import {
  HANG_MS, TOKEN, ended, formerOwner, heldStarts, memoryLog, stopChild, stopMemory, stubServer,
  tempDir, testSettings, waitFor,
} from './helpers.mjs';

const command = process.platform === 'win32' ? 'quotemem.exe' : 'quotemem';

async function workspace({ lang = 'en_US', url = 'http://127.0.0.1:29939', ...overrides } = {}) {
  const home = tempDir('qm-pause-');
  const bin = path.join(home, 'bin');
  fs.mkdirSync(bin);
  const env = { ...process.env, HOME: home, USERPROFILE: home, LANG: lang, LC_ALL: lang,
    PATH: bin, UV_TOOL_BIN_DIR: bin, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_URL: url,
    QUOTEMEM_RECALL: 'off', QUOTEMEM_FORGET: 'off', QUOTEMEM_AUTOSTART: '0', QUOTEMEM_CAPTURE_EVERY: '1',
    QUOTEMEM_STATE_DIR: path.join(home, 'plugin'), QUOTEMEM_DATA_DIR: path.join(home, 'store') };
  const dir = lifecycleDir(env);
  const log = memoryLog();
  const settings = await testSettings(url, env.QUOTEMEM_STATE_DIR, overrides, env);
  return {
    home, bin, dir, env, log, settings,
    memory: new HookMemory({ settings, log, host: 'test', env }),
    stop: (extra = {}) => stopMemory(dir, { env, release: SERVICE_RELEASE, ...extra }),
    epoch: (release = SERVICE_RELEASE) => pauseEpoch(dir, { env, release }),
  };
}

test('stop is shared, captured turns stay on disk, and notices are once per chat for each stop', async () => {
  const w = await workspace({ lang: 'zh_CN' });
  await w.stop();
  assert.ok(w.epoch());
  assert.match(await w.memory.captureNotice('first', { direct: true }), /记忆已停止/);
  assert.equal(await w.memory.captureNotice('first'), null);
  assert.match((await w.memory.prompt({ session: 'another', text: 'What shall we work on?' })).context, /Tell the user once, in their language.*quotemem start/);
  await w.memory.reply({ session: 'another', text: 'Let us start.', completed: true });
  assert.equal(w.memory.queue.entries().length, 1);
  assert.equal(w.memory.flush(), false);
  assert.equal(ensureService(w.settings, { env: w.env }).state, 'paused');
  await w.stop();
  assert.match(await w.memory.captureNotice('first'), /memory is stopped/);
});

test('a stop waits for a live sender, not for a later program with the pid of a finished one', async (t) => {
  const w = await workspace();
  const other = spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore' });
  t.after(() => stopChild(other));
  await once(other, 'spawn');
  const file = path.join(w.settings.stateDir, 'workers', `${randomUUID()}.json`);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const live = { ...ownerRecord({ at: Date.now() - 3_600_000, program: 'Sender' }), pid: other.pid };
  fs.writeFileSync(file, JSON.stringify({ ...live, ...processIdentity(other.pid) }));
  await assert.rejects(w.stop({ waitMs: 0 }), new RegExp(`Sender \\(PID ${other.pid}\\) did not stop`));
  fs.writeFileSync(file, JSON.stringify(formerOwner(other.pid, { program: 'Sender' })));
  await w.stop({ waitMs: HANG_MS });
  assert.equal(ended(other), false);
});

test('only one native hook announces an update and no model gets it', async () => {
  const w = await workspace();
  const dir = path.join(w.home, '.quotemem');
  fs.mkdirSync(dir, { recursive: true });
  const report = (to) => fs.writeFileSync(path.join(dir, 'update.json'), JSON.stringify({
    updated: { from: '0.6.9', to, at: 1700000000000 },
  }));
  const start = { session_id: 'first', hook_event_name: 'SessionStart' };
  report('0.7.0');
  assert.equal(await w.memory.captureNotice('first'), null);
  const messages = await Promise.all([
    claudeHook('SessionStart', start, w.env),
    codexHook('SessionStart', start, { env: w.env }),
    runHook({ host: 'gemini', input: start, env: w.env }),
  ]);
  const notes = messages.map((s) => JSON.parse(s || '{}')).filter((obj) => obj.systemMessage);
  assert.equal(notes.length, 1);
  assert.match(notes[0].systemMessage, /QuoteMem was updated from 0.6.9 to 0.7.0.*Settings/);
  assert.equal(notes[0].hookSpecificOutput?.additionalContext, undefined);
  assert.equal(await w.memory.captureNotice('second', { direct: true }), null);
  report('0.7.1');
  fs.writeFileSync(path.join(dir, 'updated-0.7.1.seen'), '');
  assert.equal(await w.memory.captureNotice('third', { direct: true }), null);
  report('0.7.2');
  assert.match(await w.memory.captureNotice('fourth', { direct: true }), /0.7.2/);
  report('0.07.3');
  assert.equal(await w.memory.captureNotice('fifth', { direct: true }), null);
});

test('native hooks post a localized stopped message once in each chat', async (t) => {
  const cases = {
    'Claude Code': (input, env) => claudeHook(input.hook_event_name, input, env),
    Codex: (input, env) => codexHook(input.hook_event_name, input, { env }),
    'Gemini CLI': (input, env) => runHook({ host: 'gemini', input, env }),
  };
  for (const [host, invoke] of Object.entries(cases)) await t.test(host, async () => {
    const w = await workspace({ lang: 'fr_FR' });
    await w.stop();
    const start = (session_id) => invoke({ session_id, hook_event_name: 'SessionStart' }, w.env);
    assert.match(JSON.parse(await start('one')).systemMessage, /mémoire de QuoteMem est arrêtée.*quotemem start/);
    assert.equal(JSON.parse((await start('one')) || '{}').systemMessage, undefined);
    assert.ok(JSON.parse(await start('two')).systemMessage);
  });
  const w = await workspace({ lang: 'hi_IN' });
  await w.stop();
  assert.equal(await codexHook('SessionStart', { session_id: 'hindi' }, { env: w.env }), '');
  const prompt = await codexHook('UserPromptSubmit', { session_id: 'hindi', turn_id: 'one', prompt: 'Hello' }, { env: w.env });
  assert.match(JSON.parse(prompt).hookSpecificOutput.additionalContext, /Tell the user once, in their language/);
});

test('the stopped notice and the new-chat advice both reach the next prompt once', async (t) => {
  const cases = {
    codex: (input, env) => codexHook(input.hook_event_name, input, { env }),
    'claude-code': (input, env) => claudeHook(input.hook_event_name, input, env),
    devin: (input, env) => runHook({ host: 'devin', input, env }),
  };
  for (const [host, invoke] of Object.entries(cases)) await t.test(host, async () => {
    const w = await workspace();
    await w.stop();
    const memory = new HookMemory({ settings: w.settings, log: w.log, host, env: w.env });
    await memory.update(memory.sessionId('one'), (state) => { state.historyNotice = true; });
    const submit = (id, prompt) => invoke({
      hook_event_name: 'UserPromptSubmit', session_id: 'one', turn_id: id, prompt_id: id, prompt,
    }, w.env);
    const first = await submit('first', 'What is next?');
    assert.match(first, /memory is stopped.*quotemem start/);
    assert.match(first, /can still show the model something you asked QuoteMem to forget/);
    const next = await submit('next', 'Let us carry on.');
    assert.doesNotMatch(next, /memory is stopped|can still show the model/);
  });
});

test('checking old messages skips a paused service and resumes after an explicit start', async (t) => {
  const service = await stubServer({ '/agent/history': () => ({ body: { ranges: [[[0, 6]]] } }) });
  t.after(() => service.close());
  const w = await workspace({ url: service.url });
  const messages = [{ role: 'assistant', content: 'Nimbus' }, { role: 'user', content: 'Continue' }];
  await w.stop();
  assert.equal(await requestHistory(w.settings, messages), messages);
  assert.equal(service.requests.length, 0);
  assert.ok(w.epoch());
  assert.equal(resumeService(w.env), true);
  const result = await requestHistory(w.settings, messages);
  assert.equal(result[0].content, '██████');
  assert.equal(messages[0].content, 'Nimbus');
  assert.equal(service.of('/agent/history').length, 1);
});

test('context-only hooks ask the agent to relay the message in the user’s language', async (t) => {
  const cases = {
    cursor: { hook_event_name: 'sessionStart', conversation_id: 'one' },
    cline: { hookName: 'UserPromptSubmit', taskId: 'one', userPromptSubmit: { prompt: 'Hello' } },
    devin: { hook_event_name: 'UserPromptSubmit', session_id: 'one', prompt: 'Hello' },
    goose: { event: 'UserPromptSubmit', session_id: 'one', message: 'Hello' },
  };
  for (const [host, input] of Object.entries(cases)) await t.test(host, async () => {
    const w = await workspace();
    await w.stop();
    const file = path.join(w.settings.stateDir, 'moim.md');
    w.env.GOOSE_MOIM_MESSAGE_FILE = file;
    const invoke = async () => {
      const out = await runHook({ host, input, env: w.env });
      return host === 'goose' ? fs.readFileSync(file, 'utf8') : out;
    };
    assert.match(await invoke(), /Tell the user once, in their language/);
    assert.doesNotMatch(await invoke(), /memory is stopped/);
  });
});

test('stopping drains the in-process OpenCode worker without closing OpenCode', async (t) => {
  const service = await stubServer({ '/memory/add': () => new Promise(() => {}) });
  t.after(() => service.close());
  const w = await workspace({ url: service.url });
  const adapter = createAdapter({}, w.env, { runtime: null, watchExit: false });
  t.after(() => adapter.dispose());
  await adapter.userMessage({ sessionID: 'open', messageID: 'one', text: 'Here is the first turn.' });
  await adapter.turnEnd('open');
  await waitFor(() => service.of('/memory/add').length === 1, 6000, 'the OpenCode worker started sending');
  await w.stop();
  assert.equal(adapter.pump, null, 'stop waited for the sender to leave');
  assert.equal(adapter.closed, false);
  const next = await adapter.userMessage({ sessionID: 'open', messageID: 'two', text: 'Here is the next turn.' });
  assert.match(next.context, /memory is stopped.*quotemem start/);
  await adapter.turnEnd('open');
  assert.equal(adapter.memory.queue.entries().length, 2);
  assert.equal(adapter.pump, null);
});

test('OpenClaw relays the pause through its normal prompt context once', async () => {
  const w = await workspace();
  await w.stop();
  const handlers = new Map();
  const api = { pluginConfig: {}, on: (name, handler) => handlers.set(name, handler) };
  assert.ok(registerQuoteMem(api, { env: w.env }));
  const prompt = (runId) => handlers.get('before_prompt_build')({ currentUserMessage: 'Hello' }, {
    sessionKey: 'agent:main:main', sessionId: 'one', runId, trigger: 'user', inputProvenance: { kind: 'external_user' },
  });
  assert.match((await prompt('first')).prependContext, /Tell the user once, in their language.*quotemem start/);
  assert.equal(await prompt('second'), undefined);
});

test('legacy stops, newer releases, upgraded ZIPs and removed bundles expire; uninstall does not', async () => {
  const w = await workspace();
  const bundle = path.join(w.home, 'QuoteMem');
  fs.mkdirSync(bundle);
  const file = path.join(w.dir, 'lifecycle.json');
  writeFileAtomic(file, JSON.stringify({ paused: true, epoch: 'old' }));
  assert.equal(w.epoch(), null);
  await w.stop({ bundle });
  assert.ok(w.epoch());
  assert.equal(w.epoch('99.0.0'), null);
  // ZIP extraction can preserve the archive's mtime. Replacing a file still changes ctime.
  const record = JSON.parse(fs.readFileSync(file, 'utf8'));
  record.stop.at -= 60_000;
  writeFileAtomic(file, JSON.stringify(record));
  fs.writeFileSync(path.join(bundle, 'bundle.json'), '{}');
  fs.utimesSync(path.join(bundle, 'bundle.json'), new Date(0), new Date(0));
  assert.equal(w.epoch(), null);
  await w.stop({ bundle });
  fs.rmSync(bundle, { recursive: true });
  assert.equal(w.epoch(), null);
  const source = path.join(w.home, 'old-npm-package');
  fs.mkdirSync(source);
  await w.stop({ source });
  assert.ok(w.epoch());
  fs.rmdirSync(source);
  assert.equal(w.epoch(), null);
  await w.stop({ retire: true });
  assert.ok(w.epoch('99.0.0'));
  assert.equal(beginWorker(w.dir, w.settings.stateDir, w.env, 'test worker', '99.0.0'), null);
});

test('a worker\'s start waits for the gate another start holds, and says when it stays held', async (t) => {
  const w = await workspace();
  const begin = () => beginWorker(w.dir, w.settings.stateDir, w.env, 'test worker', SERVICE_RELEASE);
  const gate = lifecycleGate(w.dir);
  assert.throws(begin, { code: 'EBUSY' });
  t.mock.method(Atomics, 'wait', () => { releaseLock(gate); return 'timed-out'; });
  assert.ok(begin()?.id);
});

test('a sender whose start met a held gate is started once the gate is free, with no further turn', async (t) => {
  const service = await stubServer({ '/memory/add': () => ({ body: { success: true } }) });
  t.after(() => service.close());
  const w = await workspace({ url: service.url });
  await w.memory.prompt({ session: 'gate', text: 'My canoe is yellow.' });
  const gate = lifecycleGate(w.dir);
  await w.memory.reply({ session: 'gate', text: 'A yellow canoe.', completed: true });
  assert.equal(w.memory.flush(), false);
  assert.equal(service.of('/memory/add').length, 0);
  releaseLock(gate);
  await waitFor(() => service.of('/memory/add').length === 1, HANG_MS, 'the queued turn');
});

test('a worker goes on while the stop record cannot be read, and ends once it names a stop', async (t) => {
  const w = await workspace();
  const file = path.join(w.dir, 'lifecycle.json');
  fs.mkdirSync(w.dir, { recursive: true });
  writeFileAtomic(file, JSON.stringify({ epoch: 'now' }));
  let ended = false;
  let looks = 0;
  const done = watchWorker(w.dir, { epoch: 'now', program: 'test worker', stateDir: w.settings.stateDir, env: w.env }, () => { ended = true; });
  t.after(done);
  const read = fs.readFileSync;
  const held = t.mock.method(fs, 'readFileSync', (name, ...rest) => {
    if (name !== file) return read(name, ...rest);
    looks += 1;
    throw Object.assign(new Error('held'), { code: 'EPERM' });
  });
  await waitFor(() => looks > 1, HANG_MS, 'two looks');
  assert.equal(ended, false);
  held.mock.restore();
  writeFileAtomic(file, JSON.stringify({ epoch: 'later' }));
  await waitFor(() => ended, HANG_MS, 'the stop');
});

test('a same-version replacement of the wheel or npm launcher resumes on the next saved turn', async (t) => {
  const service = await stubServer({ '/memory/add': () => ({ body: { success: true } }) });
  t.after(() => service.close());
  const w = await workspace({ url: service.url });
  const save = async (turn, text) => {
    await w.memory.prompt({ session: 'upgrade', turn, text });
    await w.memory.reply({ session: 'upgrade', turn, text: 'Acknowledged.', completed: true });
  };
  await w.stop();
  await save('before', 'A turn saved during stop.');
  assert.equal(service.of('/memory/add').length, 0);
  // Spreading process.env into a host environment loses Windows's case folding.
  w.env.Path = w.env.PATH;
  delete w.env.PATH;
  w.env.UV_TOOL_BIN_DIR = path.join(w.home, 'other-bin');
  fs.writeFileSync(path.join(w.bin, command), 'replacement launcher');
  assert.equal(w.epoch(), null);
  // Simulate a slow start without waiting for the system clock.
  const starts = heldStarts(t, w.home);
  Object.assign(w.env, starts.env);
  starts.hold();
  await save('after', 'The turn after the upgrade.');
  const { queue } = w.memory;
  const jobs = queue.entries();
  assert.equal(jobs.length, 2);
  for (const { file } of jobs) {
    const turn = JSON.parse(fs.readFileSync(file, 'utf8'));
    turn.created -= 10_000;
    writeFileAtomic(file, JSON.stringify(turn));
  }
  starts.release();
  await waitFor(() => !queue.flusherStarting(0) && !queue.flusherRunning()
    && queue.entries().length === 0, HANG_MS, 'the sender to drain the queue and leave');
  assert.deepEqual(service.of('/memory/add').map(({ body }) => body.messages[0].content),
    ['A turn saved during stop.', 'The turn after the upgrade.']);
  assert.equal(JSON.parse(fs.readFileSync(path.join(w.dir, 'lifecycle.json'))).paused, false);
});

test('only unacknowledged capture counts toward the paused cap, and loss is reported after resume', async (t) => {
  const service = await stubServer({ '/memory/add': () => ({ body: { success: true } }) });
  t.after(() => service.close());
  const w = await workspace({ url: service.url, captureQueueMax: 1, captureMaxAgeMs: 60_000 });
  await w.stop();
  const add = (turn, created = Date.now()) => buildJobs(w.settings, 'test:quota', turn, turn,
    [{ role: 'user', content: `turn ${turn}`, timestamp: 1_763_500_000_000 }], created)[0];
  const queue = new DiskQueue(w.settings, w.log);
  const forget = { kind: 'forget', request_id: 'privacy', body: { user_id: 'quei' }, url: w.settings.url, created: Date.now() };
  queue.enqueue([{ ...add(1), accepted: true }, forget, add(2, Date.now() - STOPPED_CAPTURE_AGE_MS - 1000), add(3), add(4)], { stopped: w.epoch() });
  assert.equal(queue.entries().length, 3);
  assert.ok(queue.has(forget.request_id));
  assert.ok(queue.has(add(1).request_id));
  assert.ok(queue.has(add(4).request_id));
  assert.match(await w.memory.captureNotice('quota'), /dropped older turn batches/);
  assert.equal(await w.memory.captureNotice('quota'), null);
  assert.equal(STOPPED_CAPTURE_BYTES, 64 * 1024 * 1024);
  queue.trimStoppedCapture(w.epoch(), 1);
  assert.equal(queue.entries().length, 2, 'the byte ceiling also leaves forget and accepted jobs alone');
  assert.equal(await w.memory.captureNotice('quota'), null, 'the same chat is warned only once per pause');
  for (const entry of queue.entries()) fs.unlinkSync(entry.file);
  queue.enqueue([add(5, Date.now() - STOPPED_CAPTURE_AGE_MS + 60_000)], { stopped: w.epoch() });
  assert.equal(resumeService(w.env), true);
  assert.equal(await runFlusher(w.settings, w.log), 'empty');
  assert.deepEqual(service.of('/memory/add').map(({ body }) => body.messages[0].content), ['turn 5']);
});

test('a check made at prompt time answers the next model request without another wait', async (t) => {
  const seen = [];
  const service = await stubServer({ '/agent/history': (body) => {
    const { texts } = body;
    seen.push(texts);
    return { body: { ranges: texts.map((text) => (text.startsWith('Nimbus') ? [[0, 6]] : [])) } };
  } });
  t.after(() => service.close());
  const w = await workspace({ url: service.url });
  const session = [
    { info: { role: 'user' }, parts: [{ type: 'text', text: 'Nimbus is my cat' }] },
    { info: { role: 'assistant' }, parts: [{ type: 'text', text: 'Nimbus, noted.' }] },
  ];
  const turn = [...session, { info: { role: 'user' }, parts: [{ type: 'text', text: 'Continue' }] }];

  checkHistoryAhead(w.settings, async () => session);
  await waitFor(() => seen.length === 1);
  assert.deepEqual(seen[0], ['Nimbus is my cat', 'Nimbus, noted.']);
  await waitFor(() => fs.existsSync(path.join(w.settings.stateDir, KEPT_FILE)),
    HANG_MS, 'the prepared answer');
  // Settled before any timer or socket can run: the answer was already there.
  let settled = false;
  const first = requestHistory(w.settings, turn).then((value) => { settled = true; return value; });
  await new Promise((resolve) => process.nextTick(resolve));
  await Promise.resolve();
  assert.equal(settled, true);
  const result = await first;
  assert.equal(result[0].parts[0].text, '██████ is my cat');
  assert.equal(result[1].parts[0].text, '██████, noted.');
  assert.equal(result[2].parts[0].text, 'Continue');
  assert.equal(session[0].parts[0].text, 'Nimbus is my cat');
  assert.equal(seen.length, 1);

  // One use. The next step of the turn asks the service itself.
  const again = await requestHistory(w.settings, turn);
  assert.equal(again[0].parts[0].text, '██████ is my cat');
  assert.equal(seen.length, 2);

  // A message the earlier check never saw sends the whole request to the service.
  checkHistoryAhead(w.settings, async () => session);
  await waitFor(() => seen.length === 3);
  const grown = [...session, { info: { role: 'assistant' }, parts: [{ type: 'text', text: 'Nimbus sleeps.' }] }, turn[2]];
  const later = await requestHistory(w.settings, grown);
  assert.equal(later[2].parts[0].text, '██████ sleeps.');
  assert.deepEqual(seen[3], ['Nimbus is my cat', 'Nimbus, noted.', 'Nimbus sleeps.']);

  // A paused service is asked nothing, ahead or at the request. What it
  // answered before the stop stays masked, from the ranges kept of it.
  await w.stop();
  checkHistoryAhead(w.settings, async () => { throw new Error('not read while paused'); });
  const stopped = await requestHistory(w.settings, turn);
  assert.equal(stopped[0].parts[0].text, '██████ is my cat');
  assert.equal(stopped[1].parts[0].text, '██████, noted.');
  assert.equal(turn[0].parts[0].text, 'Nimbus is my cat');
  assert.equal(seen.length, 4);
});

test('a check made ahead that fails or is still running leaves the request checked as before', async (t) => {
  let hold = null;
  const seen = [];
  const service = await stubServer({ '/agent/history': async (body) => {
    const { texts } = body;
    seen.push(texts);
    if (hold) await hold;
    return { body: { ranges: texts.map((text) => (text === 'Nimbus' ? [[0, 6]] : [])) } };
  } });
  t.after(() => service.close());
  const w = await workspace({ url: service.url });
  const messages = [{ role: 'assistant', content: 'Nimbus' }, { role: 'user', content: 'Continue' }];

  checkHistoryAhead(w.settings, async () => { throw new Error('host refused'); });
  const result = await requestHistory(w.settings, messages);
  assert.equal(result[0].content, '██████');
  assert.equal(seen.length, 1);

  // Still running when the request arrives: its answer is used once it comes.
  let release;
  hold = new Promise((resolve) => { release = resolve; });
  checkHistoryAhead(w.settings, async () => messages);
  await waitFor(() => seen.length === 2);
  const pending = requestHistory(w.settings, messages);
  release();
  assert.equal((await pending)[0].content, '██████');
  assert.equal(seen.length, 2);
});
