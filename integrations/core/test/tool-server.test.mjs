import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { test } from 'node:test';

import * as core from '../index.mjs';
import { DOWN_URL, tempDir } from './helpers.mjs';

test('embedded hooks expose the server tools for one chat without duplicate capture', () => {
  const home = tempDir('qm-embedded-');
  const env = {
    HOME: home, USERPROFILE: home, QUOTEMEM_URL: DOWN_URL, QUOTEMEM_AUTOSTART: '0',
    QUOTEMEM_USER_ID: 'example', QUOTEMEM_CAPTURE_EVERY: '1',
  };
  const server = core.hookToolServer(env, 'chat-1');
  assert.equal(server.env.QUOTEMEM_SESSION_ID, 'chat-1');
  assert.equal(server.env.QUOTEMEM_USER_ID, 'example');
  assert.equal(env.QUOTEMEM_SESSION_ID, undefined);
  const result = spawnSync(server.command, server.args, {
    env: server.env, encoding: 'utf8', timeout: 10000,
    input: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }) + '\n',
  });
  assert.equal(result.status, 0, result.stderr);
  const { tools } = JSON.parse(result.stdout).result;
  assert.ok(tools.some(tool => tool.name === 'quotemem_search'));
  assert.ok(tools.some(tool => tool.name === 'quotemem_forget_confirm'));
  assert.ok(tools.every(tool => !('user_id' in tool.inputSchema.properties)));
  assert.ok(!tools.some(tool => tool.name === 'quotemem_add'));
});
