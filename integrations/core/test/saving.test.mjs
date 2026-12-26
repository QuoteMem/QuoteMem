import assert from 'node:assert/strict';
import { test } from 'node:test';

import { HookMemory } from '../hooks.mjs';
import { AUTOMATIC_SAVE, RECALL_HEADER } from '../format.mjs';
import { DOWN_URL, HIT, memoryLog, stubServer, tempDir, testSettings } from './helpers.mjs';

const text = 'I like taking the train on weekends.';

async function chat(url, extra = {}) {
  const settings = await testSettings(url, tempDir('qm-saving-'), {
    captureEvery: 1, recall: 'off', forget: 'off', ...extra,
  });
  return (options = {}) => {
    const memory = new HookMemory({ settings, host: 'embed', log: memoryLog(), ...options });
    memory.flush = () => {};
    return memory;
  };
}

test('an embedded chat learns about automatic capture once and after compaction', async (t) => {
  const server = await stubServer({});
  t.after(() => server.close());
  const open = await chat(server.url, { forget: 'auto', recall: 'gated' });
  const session = 'first';
  const first = await open().prompt({ session, turn: '1', text });
  assert.equal(first.kind, 'saving');
  assert.match(first.context, /saved automatically/i);
  assert.match(first.context, /offer.*write.*QuoteMem.*correct.*forget/i);
  const next = open();
  assert.equal((await next.prompt({ session, turn: '2', text })).context, null);
  await next.compacted({ session });
  assert.equal((await next.prompt({ session, turn: '3', text })).context, first.context);
  assert.equal((await next.prompt({ session: 'second', text })).context, first.context);
  assert.equal((await next.prompt({ session: 'second', text })).context, null);
});

test('an instruction never stands in for recall or displaces a hit', async (t) => {
  let id = 0;
  const server = await stubServer({
    '/memory/search': () => ({ body: { data: [HIT(`m${++id}`, 'The user likes trains.')] } }),
  });
  t.after(() => server.close());
  const open = await chat(server.url, { recall: 'always', maxInjectChars: 2500 });
  for (const mcpInstructions of [true, false]) {
    const memory = open({ mcpInstructions });
    const session = String(mcpInstructions);
    for (const turn of ['1', '2']) {
      const answer = await memory.prompt({ session, turn, text });
      assert.equal(answer.kind, 'recall');
      assert.ok(answer.context.includes(RECALL_HEADER));
      assert.ok(answer.context.length <= memory.settings.maxInjectChars);
      assert.equal(answer.context.split(AUTOMATIC_SAVE).length - 1,
        !mcpInstructions && turn === '1' ? 1 : 0);
    }
  }
});

test('unavailable, paused, disabled and unsaved turns get no saving instruction', async (t) => {
  const server = await stubServer({});
  t.after(() => server.close());
  const open = await chat(server.url);
  const ask = async (memory, words = text) => {
    const reply = await memory.prompt({ session: 'one', turn: words, text: words });
    assert.doesNotMatch(reply.context ?? '', /saved automatically/);
  };
  await ask((await chat(DOWN_URL))());
  await ask((await chat(server.url, { captureEvery: 0 }))());
  await ask(open({ mcpInstructions: true }), 'Write a short story about cats.');
  const paused = open();
  paused.capturePause = () => 1;
  await ask(paused, 'Tell me about trains.');
  for (const words of ['', '/clear', 'ok']) await ask(open(), words);
  assert.equal((await open().prompt({ session: 'one', text })).kind, 'saving');
});

test('overlapping turns share one instruction without an extra service call', async (t) => {
  const server = await stubServer({ '/agent/status': () => ({ body: {} }) });
  t.after(() => server.close());
  const open = await chat(server.url);
  const turns = await Promise.all(['1', '2'].map((turn) =>
    open({ overlap: true }).prompt({ session: 'shared', turn, text })));
  assert.equal(turns.filter((item) => item.kind === 'saving').length, 1);
  assert.equal(server.of('/agent/status').length, 2, 'only the usual privacy checks');
});
