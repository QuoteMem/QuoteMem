#!/usr/bin/env node
// The MCP server names its tool in x-quotemem-client: `mcp`, or
// `mcp:<name>` once the MCP client named itself in `initialize`.
//
//   node --test integrations/dsh/test/client.test.mjs
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { TOKEN, WINDOWS_ENV, stubServer, tempDir, waitFor } from '../../core/test/helpers.mjs';

const INTEGRATIONS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SERVER = path.join(INTEGRATIONS, 'dsh', 'server.mjs');
const VERSION = /const SERVER_VERSION = '([^']+)'/.exec(fs.readFileSync(SERVER, 'utf8'))[1];
const HOME = tempDir('qm-mcp-client-');
const servers = new Set();
after(async () => { await Promise.all([...servers].map((s) => s.close())); });

function start(server, file = SERVER) {
  const child = spawn(process.execPath, [file], {
    env: { ...WINDOWS_ENV, PATH: process.env.PATH, HOME, USERPROFILE: HOME, QUOTEMEM_URL: server.url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_AUTOSTART: '0' },
    cwd: HOME,
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', () => {});
  const send = (message) => child.stdin.write(`${JSON.stringify(message)}\n`);
  const reply = async (id) => {
    await waitFor(() => out.split('\n').some((line) => line.includes(`"id":${id},`)), 8000, `reply ${id}`);
    return JSON.parse(out.split('\n').find((line) => line.includes(`"id":${id},`)));
  };
  const stop = async () => {
    if (child.exitCode !== null || child.signalCode !== null) return;
    const exited = new Promise((resolve) => child.once('exit', resolve));
    child.stdin.end();
    await exited;
  };
  return { send, reply, stop };
}

/** The x-quotemem-client of a search made after `initialize` with `clientInfo` (none: no initialize). */
async function clientOf(clientInfo, file = SERVER) {
  const server = await stubServer({ '/memory/search': () => ({ body: { data: [] } }) });
  servers.add(server);
  const mcp = start(server, file);
  try {
    if (clientInfo !== undefined) {
      mcp.send({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, ...(clientInfo === null ? {} : { clientInfo }) } });
      await mcp.reply(1);
    }
    mcp.send({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'quotemem_search', arguments: { query: 'where do I live' } } });
    const result = (await mcp.reply(2)).result;
    assert.equal(result.isError, false, result.content?.[0]?.text);
  } finally {
    await mcp.stop();
  }
  const [search] = server.of('/memory/search');
  assert.ok(search, 'the search reached the service');
  return search.headers['x-quotemem-client'];
}

test('MCP server: mcp until the client names itself, then mcp:<its name, made a plain id>', async () => {
  assert.equal(await clientOf(undefined), `mcp/${VERSION}`, 'no initialize');
  assert.equal(await clientOf(null), `mcp/${VERSION}`, 'initialize without clientInfo');
  assert.equal(await clientOf({ name: 'cursor', version: '1' }), `mcp:cursor/${VERSION}`);
  assert.equal(await clientOf({ name: 'claude-code', version: '2.0.0' }), `mcp:claude-code/${VERSION}`);
  assert.equal(await clientOf({ name: 'Cursor Agent (beta)!', version: '1' }), `mcp:cursor-agent-beta/${VERSION}`);
  assert.equal(await clientOf({ name: 'a:b/c\\d', version: '1' }), `mcp:a-b-c-d/${VERSION}`, 'no second colon, no slash');
  assert.equal(await clientOf({ name: '  --Zed.Editor--  ', version: '1' }), `mcp:zed.editor/${VERSION}`);
  assert.equal(await clientOf({ name: '客户端', version: '1' }), `mcp/${VERSION}`, 'nothing plain left: mcp');
  assert.equal(await clientOf({ name: 42, version: '1' }), `mcp/${VERSION}`);
  const long = await clientOf({ name: 'x'.repeat(200), version: '1' });
  assert.equal(long, `mcp:${'x'.repeat(44)}/${VERSION}`, 'the tool id stays within 48 characters');
  const tool = long.split('/')[0];
  assert.match(tool, /^[a-z0-9][a-z0-9._:-]{0,47}$/);
});

test('the MCP server copies the plugins ship name themselves the same way', async () => {
  for (const copy of ['claude-code/server.mjs', 'codex/server.mjs']) {
    assert.equal(await clientOf({ name: 'codex-mcp-client', version: '1' }, path.join(INTEGRATIONS, copy)), `mcp:codex-mcp-client/${VERSION}`, copy);
  }
});
