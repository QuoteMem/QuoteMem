// The gateway hands messages written during a run to the plugin when the run ends.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { TOKEN, stubServer, tempDir } from '../../core/test/helpers.mjs';
import { HookMemory, readJson } from '../../openclaw/core/index.mjs';
import { registerQuoteMem } from '../../openclaw/index.mjs';

async function gateway(t, pluginConfig) {
  const home = tempDir('qm-gateway-');
  const server = await stubServer({
    '/agent/status': () => ({ body: { multi_user: true } }),
  });
  t.after(() => server.close());
  // Inspect the private queues before delivery.
  t.mock.method(HookMemory.prototype, 'flush', () => false);
  t.mock.method(HookMemory.prototype, 'armIdle', () => false);
  const env = {
    HOME: home, USERPROFILE: home, QUOTEMEM_USER_ID: 'owner',
    QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_URL: server.url,
    QUOTEMEM_RECALL: 'off', QUOTEMEM_FORGET: 'off', QUOTEMEM_CAPTURE_EVERY: '1',
  };
  const hooks = {};
  const on = (name, fn) => { hooks[name] = fn; };
  const { memories, checked } = registerQuoteMem({ on, pluginConfig }, { env });
  await checked;
  t.after(hooks.gateway_stop);
  return {
    async run(ctx, prompt, messages) {
      await hooks.before_prompt_build({ prompt }, ctx);
      await hooks.agent_end({ runId: ctx.runId, messages }, ctx);
    },
    saved: () => Object.fromEntries([...memories].map(([id, { queue }]) => [
      id, queue.entries().flatMap(({ file }) => readJson(file).body.messages.map(m => m.content)),
    ])),
  };
}

const user = (content, timestamp, requesterOrigin, extra) => ({
  role: 'user', content, timestamp,
  __openclaw: { requesterOrigin, senderIsOwner: false, ...extra },
});
const answer = { role: 'assistant', content: 'Noted.' };

test('OpenClaw keeps identical words by distinct senders across a retry', async (t) => {
  const chat = await gateway(t, { userScope: 'sender' });
  const from = senderId => ({ messageProvider: 'telegram', senderId });
  const ctx = { runId: 'r1', sessionId: 'chat', ...from('a') };
  const text = 'Mon vélo est rouge.';
  const more = 'Mein Zug kommt morgen.';
  const at = Date.now();
  const messages = [
    user(text, at, from('a')), user(text, at + 1, from('b')),
    user(more, at + 2, from('b')), user(more, at + 2, from('c')),
  ];
  await chat.run(ctx, text, messages);
  await chat.run(ctx, text, [...messages, answer]);
  assert.deepEqual(chat.saved(), {
    'telegram:a': [text, answer.content], 'telegram:b': [text, more], 'telegram:c': [more],
  });
});

test('OpenClaw checks a signed-in profile before a missing or conflicting client id', async (t) => {
  const chat = await gateway(t, { ownerSenders: ['webchat:alice'] });
  const ctx = { sessionId: 'chat', runId: 'r1', channel: 'webchat' };
  const from = (operatorProfileId, senderId) => ({
    messageProvider: 'webchat', operatorProfileId, senderId,
  });
  const at = Date.now();
  const text = 'Plan my trip.';
  const own = 'Prefiero el tren.';
  await chat.run(ctx, text, [
    user(text, at), user('Private guest message.', at + 1, from('guest')),
    user('Another guest message.', at + 2, from('guest', 'alice')),
    user('A third guest message.', at + 3, { operatorProfileId: 'guest' }),
    user(own, at + 4, from('alice', 'client')), answer,
  ]);
  assert.deepEqual(chat.saved(), { owner: [text, own, answer.content] });
});

test('OpenClaw distinguishes an explicit steer from a repeated prompt', async (t) => {
  const chat = await gateway(t, {});
  const ctx = { sessionId: 'chat', runId: 'r1', channel: 'webchat' };
  const text = 'Continue planning.';
  const at = Date.now();
  await chat.run(ctx, text, [
    user(text, at), user(text, at + 1),
    user(text, at + 2, undefined, { steerTargetRunId: ctx.runId }), answer,
  ]);
  assert.deepEqual(chat.saved(), { owner: [text, text, answer.content] });
});

test('OpenClaw keeps signed-in steers apart without creating users for client ids', async (t) => {
  const chat = await gateway(t, { userScope: 'sender' });
  const ctx = { sessionId: 'chat', runId: 'r1', channel: 'webchat', senderId: 'client' };
  const at = Date.now();
  const text = 'I live in Oslo.';
  await chat.run(ctx, text, [
    user(text, at, { messageProvider: 'webchat', senderId: 'client' }),
    user('I prefer trains.', at + 1, { messageProvider: 'webchat', operatorProfileId: 'guest' }),
    answer,
  ]);
  assert.deepEqual(chat.saved(), { 'webchat:guest': ['I prefer trains.'] });
});
