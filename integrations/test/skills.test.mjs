#!/usr/bin/env node
// The root plugin (plugin.json, mcp.json, skills/) starts its server, and the
// skills we ship name only tools which that server lists.
//
//   node --test integrations/test/skills.test.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (...parts) => fs.readFileSync(path.join(root, ...parts), 'utf8');

/** What the server of mcp.json answers when a client starts it in the plugin's folder. */
function rootPlugin() {
  const { command, args } = JSON.parse(read('mcp.json')).mcpServers.quotemem;
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'qm-plugin-'));
  const input = [
    { id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'test', version: '1' } } },
    { method: 'notifications/initialized' },
    { id: 2, method: 'tools/list', params: {} },
  ].map((message) => `${JSON.stringify({ jsonrpc: '2.0', ...message })}\n`).join('');
  try {
    const done = spawnSync(command, args.map((arg) => arg.replaceAll('${PLUGIN_ROOT}', root)), {
      cwd: root,
      input,
      encoding: 'utf8',
      timeout: 30_000,
      env: { PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, HOME: home, USERPROFILE: home, QUOTEMEM_AUTOSTART: '0' },
    });
    const [hello, list] = done.stdout.trim().split('\n').map((line) => JSON.parse(line).result);
    return { version: hello.serverInfo.version, tools: list.tools.map((tool) => tool.name) };
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
}

const plugin = rootPlugin();

test('the root plugin starts the server of its own release', () => {
  assert.equal(plugin.version, JSON.parse(read('plugin.json')).version);
});

test('the root plugin is what a client finds in the marketplace file', () => {
  const { name, plugins } = JSON.parse(read('.github', 'plugin', 'marketplace.json'));
  assert.deepEqual([name, plugins.map((entry) => [entry.name, entry.source])], ['quotemem', [['quotemem', './']]]);
});

for (const folder of ['skills', 'integrations/dsh/skills']) {
  for (const name of fs.readdirSync(path.join(root, folder))) {
    test(`${folder}/${name} is a valid skill for the tools the server has`, () => {
      const [, head, body] = /^---\n(.*?)\n---\n(.*)$/s.exec(read(folder, name, 'SKILL.md'));
      assert.match(head, new RegExp(`^name: ${name}$`, 'm'));
      const description = /^description: >\n((?: {2}.+\n)+)/m.exec(`${head}\n`)[1];
      assert.ok(description.replace(/\s+/g, ' ').trim().length <= 1024);
      const named = [...new Set(body.match(/\bquotemem_\w+/g))];
      assert.ok(named.length > 3);
      assert.deepEqual(named.filter((tool) => !plugin.tools.includes(tool)), []);
    });
  }
}
