#!/usr/bin/env node
// Each adapter names its tool in x-quotemem-client: the hook runner for each
// of its hosts, the Claude Code and Codex hooks (each run as its host runs
// it, against a stub QuoteMem), and the OpenClaw, OpenCode and DSH plugins
// (loaded in process).
//
//   node --test integrations/hooks/test/client.test.mjs
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { HIT, TOKEN, WINDOWS_ENV, stubServer, tempDir } from '../../core/test/helpers.mjs';
import { SERVICE_RELEASE } from '../../core/index.mjs';

const INTEGRATIONS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const QUESTION = 'Where do I live? Do you remember?';
const root = tempDir('qm-clients-');
const servers = new Set();
after(async () => { await Promise.all([...servers].map((s) => s.close())); });

async function memoryServer() {
  const server = await stubServer({
    '/memory/add': () => ({ body: { success: true, outcome: { added: 1 } } }),
    '/memory/search': () => ({ body: { data: [HIT('01JX0000000000000000000001', 'User lives in Lisbon', { score: 0.9 })] } }),
  });
  servers.add(server);
  return server;
}

let seq = 0;
function newHome() {
  seq += 1;
  const home = path.join(root, `home-${seq}`);
  fs.mkdirSync(home, { recursive: true, mode: 0o700 });
  return home;
}

function baseEnv(server, home, extra = {}) {
  return {
    ...WINDOWS_ENV,
    PATH: process.env.PATH, HOME: home, USERPROFILE: home,
    QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei',
    // No flusher waits for idle chats beyond a test.
    QUOTEMEM_IDLE_FLUSH_MS: '0',
    ...extra,
  };
}

/** Run a hook program as a host does: its own process, the payload on stdin. */
function run(script, args, payload, env, cwd = root) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [script, ...args], { env, cwd, stdio: ['pipe', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', reject);
    child.on('exit', (code) => resolve({ code, out, err }));
    child.stdin.on('error', () => {});
    child.stdin.end(JSON.stringify(payload));
  });
}

/** Every search the hook made names `tool` and this package's version. */
function namedBy(server, tool, result) {
  assert.equal(result.code, 0, result.err);
  const searches = server.of('/memory/search');
  assert.ok(searches.length > 0, `${tool}: a memory question searches`);
  for (const search of searches) assert.equal(search.headers['x-quotemem-client'], `${tool}/${SERVICE_RELEASE}`, tool);
}

const HOOK_HOSTS = [
  ['gemini', 'gemini-cli', 'BeforeAgent', { session_id: 'g-1', hook_event_name: 'BeforeAgent', prompt: QUESTION }],
  ['cursor', 'cursor', 'beforeSubmitPrompt', { conversation_id: 'c-1', generation_id: 'gen-1', hook_event_name: 'beforeSubmitPrompt', prompt: QUESTION, cursor_version: '3.20.17' }],
  ['cline', 'cline', 'UserPromptSubmit', { taskId: 't-1', hookName: 'UserPromptSubmit', userPromptSubmit: { prompt: QUESTION } }],
  ['goose', 'goose', 'UserPromptSubmit', { session_id: 's-1', event: 'UserPromptSubmit', message: QUESTION }],
  ['devin', 'devin', 'UserPromptSubmit', { session_id: 'd-1', hook_event_name: 'UserPromptSubmit', prompt_id: 'p-1', prompt: QUESTION }],
];

for (const [host, tool, event, payload] of HOOK_HOSTS) {
  test(`hook runner: ${host} names itself ${tool}`, async () => {
    const server = await memoryServer();
    const result = await run(path.join(INTEGRATIONS, 'hooks', 'quotemem-hook.mjs'), [host, event], payload, baseEnv(server, newHome()));
    namedBy(server, tool, result);
  });
}

test('the Gemini CLI extension\'s own copy of the hook runner names itself gemini-cli', async () => {
  const server = await memoryServer();
  const result = await run(path.join(INTEGRATIONS, 'gemini-cli', 'quotemem-hook.mjs'), ['gemini', 'BeforeAgent'], HOOK_HOSTS[0][3], baseEnv(server, newHome()));
  namedBy(server, 'gemini-cli', result);
});

test('Claude Code: the plugin hook names itself claude-code', async () => {
  const server = await memoryServer();
  const home = newHome();
  const project = path.join(home, 'project');
  fs.mkdirSync(project, { recursive: true });
  const env = baseEnv(server, home, {
    CLAUDE_PROJECT_DIR: project,
    CLAUDE_PLUGIN_ROOT: path.join(INTEGRATIONS, 'claude-code'),
    CLAUDE_PLUGIN_DATA: path.join(home, '.claude', 'plugins', 'data', 'quotemem-quotemem'),
  });
  const payload = { hook_event_name: 'UserPromptSubmit', session_id: 'sess-1', prompt_id: 'prompt-1', transcript_path: path.join(home, 'none.jsonl'), cwd: project, permission_mode: 'default', prompt: QUESTION };
  const result = await run(path.join(INTEGRATIONS, 'claude-code', 'scripts', 'hook.mjs'), ['UserPromptSubmit'], payload, env, project);
  namedBy(server, 'claude-code', result);
});

test('Codex: the hook names itself codex', async () => {
  const server = await memoryServer();
  const home = newHome();
  const codexHome = path.join(home, '.codex');
  fs.mkdirSync(codexHome, { recursive: true });
  const payload = { session_id: '019a7c2e-0001-7d4e-9b1a-5c3f2e1d0a9b', transcript_path: null, cwd: root, hook_event_name: 'UserPromptSubmit', model: 'gpt-5.1', permission_mode: 'default', turn_id: 'turn-1', prompt: QUESTION };
  const result = await run(path.join(INTEGRATIONS, 'codex', 'hook.mjs'), ['UserPromptSubmit'], payload, baseEnv(server, home, { CODEX_HOME: codexHome }));
  namedBy(server, 'codex', result);
});

test('OpenClaw, OpenCode and DSH plugins name themselves openclaw, opencode and dsh', async () => {
  const server = await memoryServer();
  const home = newHome();
  const env = baseEnv(server, home, { QUOTEMEM_STATE_DIR: path.join(home, 'state'), QUOTEMEM_AUTOSTART: '0' });

  const openclaw = await import(pathToFileURL(path.join(INTEGRATIONS, 'openclaw', 'index.mjs')).href);
  const handlers = {};
  const api = { pluginConfig: {}, logger: { warn() {}, info() {}, debug() {} }, on(name, handler) { handlers[name] = handler; } };
  const registered = openclaw.registerQuoteMem(api, { env });
  assert.equal(registered.settings.client, `openclaw/${SERVICE_RELEASE}`);
  await handlers.gateway_stop?.({}, {});

  const opencode = await import(pathToFileURL(path.join(INTEGRATIONS, 'opencode', 'adapter.js')).href);
  const adapter = opencode.createAdapter({}, env, { runtime: null, watchExit: false });
  assert.equal(adapter.settings.client, `opencode/${SERVICE_RELEASE}`);
  await adapter.dispose();

  const dsh = await import(pathToFileURL(path.join(INTEGRATIONS, 'dsh', 'automem.mjs')).href);
  assert.equal(dsh.resolveSettings({}, env, {}).client, `dsh/${SERVICE_RELEASE}`);
});
