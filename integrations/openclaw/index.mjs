// QuoteMem for OpenClaw: an in-process plugin that gives every conversation
// long-term memory without any extra step.
//
//   before_prompt_build  silent forget when the user asks to forget, else a
//                        gated recall added as prependContext
//   agent_end            records the final assistant reply; every
//                        `captureEvery` user turns a batch is queued
//   after_compaction     memories shown before may be shown again
//   session_end          queues what is left of the session
//   gateway_stop         starts the background flusher for anything queued
//
// Batches are written to a disk queue and sent by a detached background
// flusher, so a turn never waits for /memory/add and nothing is lost when the
// Gateway stops. Every handler swallows its own errors: a slow or missing
// QuoteMem service only means a turn without memory. The MCP tools come from
// the manifest (openclaw.plugin.json `mcpServers`).
import { checkHistoryAhead, requestHistory } from './core/history.mjs';
import path from 'node:path';

import { FORGET_WAIT_MS, HookMemory, SERVICE_RELEASE, fileSink, homeDir, makeLog, resolveSettings, sha16 } from './core/index.mjs';
import { registerUserScope } from './core/folders.mjs';
import { requireEntry } from './core/entry.mjs';
import { checkedGet } from './core/http.mjs';
import { hostEnv } from './env.mjs';

const HOST = 'openclaw';
// OpenClaw's name for its own screens. Its sender there is a client or a
// connection (`tui --local` makes a new id at each start), and a person only
// where OpenClaw names a signed-in one (operatorProfileId).
const OWN_CHANNEL = 'webchat';
const channelOf = (ctx) => ctx?.channel ?? ctx?.messageProvider
  ?? (ctx?.operatorProfileId ? OWN_CHANNEL : 'channel');
const isOwn = (ctx) => channelOf(ctx) === OWN_CHANNEL;
const MAX_USER_ID_CHARS = 256;
/** The text parts of a message's content (string or content parts); reasoning is skipped. */
export function textOf(content) {
  if (typeof content === 'string') return content;
  if (!Array.isArray(content)) return '';
  return content
    .filter((part) => part && (part.type === 'text' || part.type === 'output_text') && typeof part.text === 'string')
    .map((part) => part.text)
    .join('\n');
}

const hashOf = (message) => sha16(textOf(message.content).trim());

/** The times at which the user said the words with this hash in a chat. */
const timesOf = (messages, hash) => new Set((Array.isArray(messages) ? messages : []).filter((m) => m?.role === 'user' && hashOf(m) === hash).map((m) => m.timestamp));

/**
 * The messages of a run in its chat's: those after its request, which the chat
 * did not hold before (`before`: when the same words were said there), or, where
 * a compaction took the request away, those written since the run began.
 */
function runMessages(messages, { prompts, at, before, runId }) {
  const asks = (m) => m?.role === 'user' && m.__openclaw?.steerTargetRunId !== runId
    && hashOf(m) === prompts[0];
  let asked = messages.findIndex((m) => asks(m) && !before.has(m.timestamp));
  if (asked < 0) asked = messages.findLastIndex(asks);
  return asked < 0 ? messages.filter((m) => !(m?.timestamp < at)) : messages.slice(asked + 1);
}

/** The text of the last message with `role`, or null. */
export function lastText(messages, role) {
  if (!Array.isArray(messages)) return null;
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const message = messages[i];
    if (message?.role !== role) continue;
    const text = textOf(message.content ?? message.text).trim();
    if (text) return text;
  }
  return null;
}

function sessionOf(event, ctx) {
  const value = ctx?.sessionKey ?? ctx?.sessionId ?? event?.sessionKey ?? event?.sessionId;
  return typeof value === 'string' && value.trim() ? value.trim() : null;
}

/**
 * Register QuoteMem's hooks on an OpenClaw plugin API.
 * @param {object} api - the OpenClaw plugin API (`on`, `pluginConfig`, `logger`).
 * @param {{env?: object}} [options] - the environment (default process.env).
 * @returns {{settings: object, memories: Map}|null} null when memory stays off.
 */
export function registerQuoteMem(api, { env = process.env } = {}) {
  const config = api?.pluginConfig && typeof api.pluginConfig === 'object' ? api.pluginConfig : {};
  const { env: full, notes } = hostEnv(env);
  const settings = resolveSettings(config, full, {
    defaultStateDir: path.join(homeDir(full), '.quotemem', HOST),
    configName: 'OpenClaw plugin config (plugins.entries.quotemem.config)',
    client: HOST,
    version: SERVICE_RELEASE,
  });
  const hostLog = makeLog(settings, (line) => api?.logger?.warn?.(line));
  if (notes.length || settings.warnings.length) hostLog.warnOnce('settings');
  if (settings.problem) {
    hostLog.warnOnce('problem', { code: settings.problemCode });
    return null;
  }
  const log = makeLog(settings, fileSink(path.join(settings.stateDir, 'quotemem.log')));
  const perSender = config.userScope === 'sender';
  const scope = perSender
    ? registerUserScope(full, settings, typeof api.lifecycle?.onDispose === 'function')
    : null;
  if (scope) api.lifecycle?.onDispose?.(scope.stop);
  const owners = new Set((Array.isArray(config.ownerSenders) ? config.ownerSenders : []).map((id) => String(id)));
  const memories = new Map();
  const skipped = new Set();

  // One memory per user id: the owner's by default, or each channel sender's.
  // In owner mode a channel message is the owner's only when its sender is
  // listed in ownerSenders (as `<sender id>` or `<channel>:<sender id>`) or
  // the host marks it as the owner's: anyone else in a group or a DM could
  // otherwise read and forget the owner's memories, and add to them.
  const memoryFor = (ctx) => {
    let userId = settings.userId;
    const channel = channelOf(ctx);
    const profile = isOwn(ctx) && typeof ctx.operatorProfileId === 'string'
      ? ctx.operatorProfileId.trim() : '';
    const sender = profile || (ctx?.senderId ?? ctx?.channelContext?.sender?.id);
    const named = sender !== undefined && sender !== null && sender !== '';
    const channelSender = `${channel}:${sender}`;
    if (perSender) {
      if (!named || (isOwn(ctx) && !profile)) return null;
      userId = channelSender.slice(0, MAX_USER_ID_CHARS);
    } else if (named && (!isOwn(ctx) || profile) && ctx?.senderIsOwner !== true
        && !owners.has(String(sender)) && !owners.has(channelSender)) {
      if (!skipped.has(channelSender) && skipped.size < 100) {
        skipped.add(channelSender);
        hostLog.warn('sender');
      }
      return null;
    }
    let memory = memories.get(userId);
    if (!memory) {
      // In a group chat several senders share one session: each sender's
      // turns are collected under its own session id.
      const host = perSender ? `${HOST}-${sha16(userId).slice(0, 8)}` : HOST;
      // OpenClaw keeps no timer for idle chats: the background flusher does
      // (idleWait), so a chat's last turns are saved after the idle time even
      // when no later turn comes, or the gateway stops.
      // Each sender is its own user: a one-user service refuses these requests
      // (403 multi_user_required) instead of merging them into its user.
      memory = new HookMemory({ settings: { ...settings, userId, ...(perSender ? { userScope: 'separate' } : {}) }, log, host, label: 'QuoteMem OpenClaw plugin', env: full, idleWait: true, listFolder: true });
      memories.set(userId, memory);
    }
    return memory;
  };

  // Only the user's own turns are remembered: heartbeat, cron and system
  // runs are not, and messages from another agent session only with
  // includeSubagents.
  const fromUser = (ctx) => {
    const kind = ctx?.inputProvenance?.kind;
    if (kind === 'internal_system') return false;
    if (kind === 'inter_session' && !settings.includeSubagents) return false;
    if (typeof ctx?.trigger === 'string' && ctx.trigger !== 'user') return false;
    return true;
  };

  // A prompt either runs a forget or may wait for a queued one, then recalls.
  const turnBudget = Math.max(settings.forgetTimeoutMs, FORGET_WAIT_MS) + settings.recallTimeoutMs + 2000;
  // What each run began with, so agent_end reaches the same memory (null: the run is not the
  // user's) and turn.
  const runs = new Map();

  api.on('before_prompt_build', async (event, ctx) => {
    try {
      const session = sessionOf(event, ctx);
      if (!session) return undefined;
      // The request itself is currentUserMessage where the harness gives it
      // ('' means no text this turn), as `prompt` may then hold reconstructed
      // history; the embedded runner gives only `prompt`. `messages` is the
      // chat before this turn: its last user message is the one before.
      const text = event?.currentUserMessage ?? event?.prompt;
      if (typeof text !== 'string' || !text.trim()) return undefined;
      const memory = fromUser(ctx) ? memoryFor(ctx) : null;
      const turn = event?.currentUserMessageId ?? ctx?.runId ?? null;
      if (ctx?.runId) {
        // A run built again (OpenClaw goes on, or tries again after a run without an
        // answer) has the same request or a prompt of OpenClaw's own: no new message.
        const known = runs.get(ctx.runId);
        const asked = sha16(text.trim());
        if (known) {
          known.prompts.push(asked);
          return undefined;
        }
        runs.set(ctx.runId, {
          session, memory, turn, runId: ctx.runId, at: Date.now(), prompts: [asked],
          before: timesOf(event?.messages, asked), taken: new Set(),
        });
        if (runs.size > 1000) runs.delete(runs.keys().next().value);
      }
      if (!memory) return undefined;
      scope?.refresh();
      const result = await memory.prompt({ session, turn, text });
      memory.armIdle();
      // After recall: the same check the model request would wait for.
      if (Array.isArray(event?.messages)) checkHistoryAhead(memory.settings, async () => event.messages);
      return result.context ? { prependContext: result.context } : undefined;
    } catch {
      return undefined;
    }
  }, { timeoutMs: turnBudget });

  // OpenClaw gives a message that comes while a run works to that run (its queue
  // mode `steer`) and calls no prompt hook: it stands only among the run's messages,
  // with its sender, or with none where the terminal runs OpenClaw itself. It belongs to the
  // memory of who wrote it, whoever began the run. Each is taken once: a run built again
  // holds it again.
  const steered = (messages, { memory, prompts, taken, runId }, ctx) => {
    const wrote = new Map();
    for (const message of messages) {
      if (message?.role !== 'user' || !fromUser({ inputProvenance: message.provenance })) continue;
      const meta = message.__openclaw;
      const origin = meta?.requesterOrigin;
      const from = origin ? {
        ...origin, senderId: origin.senderId ?? meta.senderId, senderIsOwner: meta.senderIsOwner,
      } : (memory && isOwn(ctx) ? ctx : null);
      const writer = from && memoryFor(from);
      if (!writer) continue;
      const hash = hashOf(message);
      // Another sender's words or a marked steer are never a rebuild of the run's prompt.
      if (writer === memory && meta?.steerTargetRunId !== runId && prompts.includes(hash)) continue;
      const key = `${writer.user}:${message.timestamp}:${hash}`;
      if (taken.has(key)) continue;
      taken.add(key);
      if (!wrote.has(writer)) wrote.set(writer, []);
      wrote.get(writer).push({ text: textOf(message.content), time: message.timestamp });
    }
    return wrote;
  };

  // OpenClaw exposes provider payloads only to explicitly authorized plugins.
  api.on('before_model_request', async (event, ctx) => {
    const known = runs.get(ctx?.runId);
    const memory = known?.memory ?? (fromUser(ctx) && memoryFor(ctx));
    const payload = event?.payload;
    if (!memory || !payload) return undefined;
    for (const key of ['messages', 'contents', 'input']) {
      if (!Array.isArray(payload[key])) continue;
      const filtered = await requestHistory(memory.settings, payload[key]);
      if (filtered !== payload[key]) return { payload: { ...payload, [key]: filtered } };
    }
    return undefined;
  });

  api.on('agent_end', async (event, ctx) => {
    try {
      const runId = event?.runId ?? ctx?.runId;
      const known = runId ? runs.get(runId) : null;
      const session = known?.session ?? sessionOf(event, ctx);
      if (!session) return;
      const memory = known ? known.memory : (fromUser(ctx) ? memoryFor(ctx) : null);
      const completed = event?.success !== false;
      const all = Array.isArray(event?.messages) ? event.messages : [];
      const messages = known ? runMessages(all, known) : all;
      const written = known ? steered(messages, known, ctx) : new Map();
      for (const [writer, wrote] of written) {
        if (writer === memory) continue;
        await writer.reply({ session, completed: false, wrote });
        writer.armIdle();
      }
      if (!memory) return;
      const text = completed ? lastText(messages, 'assistant') : null;
      // No answer (an error of the model, an empty one): OpenClaw may run the request again.
      const wrote = written.get(memory) ?? [];
      if (completed && !text && known) await memory.hold({ session, turn: known.turn, wrote });
      else await memory.reply({ session, text, completed, wrote });
      memory.armIdle();
    } catch {
      // capture is best effort
    }
  }, { timeoutMs: 10_000 });

  api.on('after_compaction', async (event, ctx) => {
    const session = sessionOf(event, ctx);
    if (session) for (const memory of memories.values()) await memory.compacted({ session });
  }, { timeoutMs: 2000 });

  api.on('session_end', async (event, ctx) => {
    try {
      const session = sessionOf(event, ctx);
      if (!session) return;
      for (const memory of memories.values()) await memory.end({ session });
    } catch {
      // the idle sweep of a later turn queues what is left
    }
  }, { timeoutMs: 2000 });

  api.on('gateway_stop', () => {
    scope?.stop();
    for (const memory of memories.values()) {
      try {
        memory.flush({ sync: true });
        memory.armIdle({ sync: true });
      } catch { /* best effort */ }
    }
  }, { timeoutMs: 2000 });

  // Per-sender mode needs a service that keeps several users: a one-user
  // service refuses each sender's requests rather than merge them, and their
  // batches wait on this computer. Say so at once, with the fix.
  const checked = perSender
    ? checkedGet(settings, '/agent/status').then((answer) => {
      if (answer?.data?.multi_user === false) hostLog.warnOnce('multi-user');
    }, () => {})
    : Promise.resolve();
  return { settings, memories, checked };
}

// OpenClaw loads this entry synchronously, including its imports.
export default requireEntry('openclaw/index.mjs')?.default ?? {
  id: 'quotemem',
  name: 'QuoteMem',
  description: 'Auditable long-term memory: silent capture, recall with source quotes, and forget on request.',
  register(api) {
    registerQuoteMem(api);
  },
};
