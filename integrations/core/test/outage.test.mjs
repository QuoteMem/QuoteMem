// Each hook gets a fresh process and its own temporary home.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import { DiskQueue, HookMemory, buildJobs, resolveSettings, runFlusher } from '../index.mjs';
import {
  CORE, TOKEN, WINDOWS_ENV, memoryLog, plan, stubServer, tempDir, waitFor,
} from './helpers.mjs';

const forget = 'Please forget my locker number at work.';
const posix = process.platform === 'win32' ? { skip: 'POSIX signals and file limits' } : {};

async function host(t) {
  const server = await stubServer({
    '/memory/forget/prepare': (body) => ({ body: plan(body) }),
    '/memory/forget/confirm': () => ({
      body: {
        schema_version: 1, status: 'verified', request_digest: 'x', scope_state: 'ready',
        outcomes: [{ memory_id: '01JX00000000000000000000F1', outcome: 'verified' }],
      },
    }),
  });
  t.after(() => server.close());
  const home = tempDir();
  const state = path.join(home, 'state');
  const moim = path.join(state, 'moim.md');
  const env = {
    ...WINDOWS_ENV, PATH: process.env.PATH, HOME: home, USERPROFILE: home,
    QUOTEMEM_URL: server.url, QUOTEMEM_USER_ID: 'test', QUOTEMEM_TOKEN: TOKEN,
    QUOTEMEM_AUTOSTART: '0', QUOTEMEM_IDLE_FLUSH_MS: '0', QUOTEMEM_RECALL: 'off',
    QUOTEMEM_STATE_DIR: state, QUOTEMEM_CAPTURE_EVERY: '3', QUOTEMEM_FORGET_TIMEOUT_MS: '2500',
    GOOSE_MOIM_MESSAGE_FILE: moim,
  };
  const settings = resolveSettings({}, env);
  const queue = new DiskQueue(settings, memoryLog());
  const run = async (body, { kill = false, limit = false, ...extra } = {}) => {
    const source = `
      import fs from 'node:fs';
      import assert from 'node:assert/strict';
      const forget = ${JSON.stringify(forget)};
      ${body}
    `;
    const args = [process.execPath, '--input-type=module', '-e', source];
    if (limit) args.unshift('/bin/bash', '-c', 'trap "" XFSZ; ulimit -f 2; exec "$@"', 'hook');
    const child = spawn(args.shift(), args, {
      cwd: CORE, env: { ...env, ...extra }, stdio: ['ignore', 'ignore', 'pipe'],
    });
    let error = '';
    child.stderr.on('data', (chunk) => { error += chunk; });
    const [code, signal] = await once(child, 'close');
    assert.deepEqual([code, signal], kill ? [null, 'SIGKILL'] : [0, null], error);
  };
  return { env, settings, queue, run, moim, server };
}

// Writes fail until the application gives back at least one allocated data block.
function full(code) {
  const { writeSync, writeFileSync, unlinkSync } = fs;
  const fail = () => { throw Object.assign(new Error('disk full'), { code }); };
  fs.writeSync = fs.writeFileSync = fail;
  fs.unlinkSync = (file) => {
    const bytes = fs.lstatSync(file).size;
    unlinkSync(file);
    if (bytes >= 4096) Object.assign(fs, { writeSync, writeFileSync, unlinkSync });
  };
}

for (const link of [false, true]) {
  test(`a foreign reserve stays untouched, link=${link}`, posix, async (t) => {
    const { run, settings, queue } = await host(t);
    const file = path.join(settings.stateDir, 'capture.reserve');
    const target = link ? path.join(settings.stateDir, 'foreign') : file;
    const bytes = Buffer.alloc(256 * 1024);
    bytes.write(link ? 'QuoteMem capture reserve\n' : 'Somebody else uses this file.');
    fs.writeFileSync(target, bytes);
    if (link) fs.symlinkSync(target, file);
    await run(`
      import { HookMemory, makeLog, resolveSettings } from './index.mjs';
      const settings = resolveSettings({}, process.env);
      const memory = new HookMemory({ settings, log: makeLog(settings), host: 'host' });
      memory.flush = () => false;
      (${full})('ENOSPC');
      const result = await memory.prompt({ session: 'trip', text: 'Preferisco il treno.' });
      assert.equal(result.kind, 'unkept');
    `);
    assert.equal(fs.lstatSync(file).isSymbolicLink(), link);
    assert.deepEqual(fs.readFileSync(target), bytes);
    assert.deepEqual(queue.entries(), []);
  });
}

for (const answer of ['Entendu.', '']) {
  test(`OpenClaw saves a steered message before SIGKILL, answer=${!!answer}`, posix, async (t) => {
    const { env, settings, queue, run } = await host(t);
    await run(`
      import { registerQuoteMem } from '../openclaw/index.mjs';
      import { HookMemory } from '../openclaw/core/index.mjs';
      HookMemory.prototype.flush = HookMemory.prototype.armIdle = () => false;
      const hooks = {};
      registerQuoteMem({ on(name, fn) { hooks[name] = fn; } });
      const ctx = { runId: 'one', sessionId: 'trip', trigger: 'user', channel: 'webchat' };
      const prompt = 'Plan the trip.';
      await hooks.before_prompt_build({ prompt }, ctx);
      (${full})('ENOSPC');
      const messages = [
        { role: 'user', content: prompt },
        { role: 'user', content: 'Prefiero el tren.' },
        { role: 'user', content: 'A private message.', provenance: { kind: 'internal_system' } },
        { role: 'assistant', content: ${JSON.stringify(answer)} },
      ];
      await hooks.agent_end({ messages, success: true }, ctx);
      process.kill(process.pid, 'SIGKILL');
    `, { kill: true });
    const next = new HookMemory({ settings, host: 'openclaw', log: memoryLog(), env });
    next.flush = () => false;
    await next.end({ session: 'trip' });
    await next.end({ session: 'trip' });
    const jobs = queue.entries().map(({ file }) => JSON.parse(fs.readFileSync(file, 'utf8')));
    assert.deepEqual(jobs.map((job) => job.body.messages.map((m) => m.content)), [
      ['Plan the trip.', 'Prefiero el tren.', answer].filter(Boolean),
    ]);
  });
}

test('the Stop hook in another process sends a forget after a quota failure', posix, async (t) => {
  const { env, settings, queue, run } = await host(t);
  await run(`
    import { HookMemory, makeLog, resolveSettings } from './index.mjs';
    const settings = resolveSettings({}, process.env);
    const memory = new HookMemory({ settings, log: makeLog(settings), host: 'host' });
    memory.flush = () => false;
    memory.queue.waitResult = async () => null;
    const read = memory.readRequests.bind(memory);
    memory.readRequests = async (...args) => {
      const result = await read(...args);
      assert.equal(result.status, 'requests');
      (${full})('EDQUOT');
      return result;
    };
    const result = await memory.prompt({ session: 'chat', turn: 'one', text: forget });
    assert.equal(result.kind, 'forget');
    process.kill(process.pid, 'SIGKILL');
  `, { kill: true });
  const next = new HookMemory({ settings, host: 'host', log: memoryLog(), env });
  next.flush = () => false;
  await next.reply({ session: 'chat', turn: 'one' });
  const jobs = queue.entries().map(({ file }) => JSON.parse(fs.readFileSync(file, 'utf8')));
  assert.deepEqual(jobs.filter((job) => !job.kind).map((job) => job.body.messages[0].content),
    [forget]);
});

const goose = `
  import { runHook } from '../hooks/quotemem-hook.mjs';
  const say = async (message, session_id = 'g1') => {
    const event = 'UserPromptSubmit';
    await runHook({ host: 'goose', event, input: { event, message, session_id } });
  };
`;

for (const kill of [false, true]) {
  test(`goose holds a receipt through a failed write, kill=${kill}`, posix, async (t) => {
    const { run, moim, server, queue } = await host(t);
    const say = async (text, chat = 'g1') => {
      await run(`${goose} await say('${text}', '${chat}');`, { QUOTEMEM_CAPTURE_EVERY: 'off' });
      return fs.existsSync(moim) ? fs.readFileSync(moim, 'utf8') : '';
    };
    await run(`${goose}
      const open = fs.openSync;
      fs.openSync = (file, ...args) => {
        if (String(file).startsWith(process.env.GOOSE_MOIM_MESSAGE_FILE + '.')) {
          if (${kill}) process.kill(process.pid, 'SIGKILL');
          throw Object.assign(new Error('full'), { code: 'ENOSPC' });
        }
        return open(file, ...args);
      };
      await say(forget);
    `, { kill, QUOTEMEM_CAPTURE_EVERY: 'off' });
    await waitFor(() => !queue.flusherRunning(), 5000, 'sender exits');
    assert.equal(server.of('/memory/forget/confirm').length, 1);
    assert.doesNotMatch(await say('Autre conversation.', 'g2'), /automatic forget|locker/i);
    const recovered = await say('Sigamos con el viaje.');
    assert.match(recovered, /automatic forget.*1 stored memory/);
    assert.doesNotMatch(recovered, /locker/);
    assert.doesNotMatch(await say('I prefer the morning train.'), /automatic forget/);
    assert.equal(server.of('/memory/forget/confirm').length, 1);
  });
}

test('goose preserves earlier batch receipts across a file size limit', posix, async (t) => {
  const { run, moim, queue } = await host(t);
  await queue.addChatForgets(Array.from({ length: 20 }, (_, i) => ({
    status: 'forgotten', forgotten: i + 1, withheld: 2,
  })));
  await run(`${goose} await say('Buenos días.');`, { limit: true, QUOTEMEM_CAPTURE_EVERY: 'off' });
  assert.equal(fs.existsSync(moim) ? fs.statSync(moim).size : 0, 0);
  await run(`${goose} await say('What time is it?');`, { QUOTEMEM_CAPTURE_EVERY: 'off' });
  const recovered = fs.existsSync(moim) ? fs.readFileSync(moim, 'utf8') : '';
  assert.match(recovered, /20 stored memories/);
  assert.equal(recovered.match(/earlier message,/g)?.length, 20);
  await run(`${goose} await say('Buona sera.');`, { QUOTEMEM_CAPTURE_EVERY: 'off' });
  assert.equal(fs.statSync(moim).size, 0);
});

for (const retry of [false, true]) {
  test(`concurrent hooks publish one forget receipt, retry=${retry}`, posix, async (t) => {
    const { run, queue, server } = await host(t);
    await run(`
      import { HookMemory, makeLog, resolveSettings } from './index.mjs';
      const settings = resolveSettings({}, process.env);
      const entries = [];
      const host = () => new HookMemory({ settings, log: makeLog(settings), host: 'goose' });
      const say = (memory, text, accept = true) => memory.prompt({
        session: 'chat', text,
        publish(note) {
          if (accept) entries.push(note.context);
          return accept;
        },
      });
      if (${retry}) await say(host(), forget, false);
      const first = host();
      const turn = first.promptTurn.bind(first);
      first.promptTurn = async (input) => {
        const answer = await turn(input);
        await say(host(), 'Quel jour sommes-nous ?');
        return answer;
      };
      await say(first, ${retry} ? 'Thanks.' : forget);
      await say(host(), 'Buona sera.');
      assert.equal(entries.filter((note) => /automatic forget.*1 stored memory/.test(note)).length,
        1);
    `, { QUOTEMEM_CAPTURE_EVERY: 'off' });
    await waitFor(() => !queue.flusherRunning(), 5000, 'sender exits');
    assert.equal(server.of('/memory/forget/confirm').length, 1);
  });
}

for (const read of [false, true]) {
  test(`batch receipt survives sender death exactly once, read=${read}`, posix, async (t) => {
    const { run, settings, queue, server } = await host(t);
    server.handlers['/memory/add'] = () => ({
      body: {
        success: true,
        agent: { forgets: [{
          request: 'my locker', status: 'forgotten', forgotten: 1,
          withheld_spans: 0, bundled: 0, earlier: false,
        }] },
      },
    });
    const job = (n) => buildJobs(settings, 'chat', n, n, [{ role: 'user', content: forget }])[0];
    const first = job(1);
    const second = job(2);
    queue.enqueue([first]);
    await run(`
      import { makeLog, resolveSettings, runFlusher } from './index.mjs';
      const unlink = fs.unlinkSync;
      fs.unlinkSync = (file) => {
        if (file === process.env.QM_JOB) process.kill(process.pid, 'SIGKILL');
        unlink(file);
      };
      const settings = resolveSettings({}, process.env);
      await runFlusher(settings, makeLog(settings));
    `, { kill: true, QM_JOB: queue.entries()[0].file });
    const before = read ? await queue.takeChatForgets() : [];
    assert.equal(before.length, Number(read));
    queue.enqueue([second]);
    assert.equal(await runFlusher(settings, memoryLog()), 'empty');
    const after = await queue.takeChatForgets();
    assert.deepEqual([...before, ...after].map((item) => item.forgotten), [1, 1]);
    const sent = server.of('/memory/add').map(({ body }) => body.request_id);
    assert.deepEqual(sent, [first.request_id, second.request_id]);
    assert.deepEqual(await queue.takeChatForgets(), []);
    assert.deepEqual(queue.entries(), []);
  });
}
