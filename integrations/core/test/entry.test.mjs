import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { WINDOWS_ENV, tempDir } from './helpers.mjs';
import { SERVICE_RELEASE } from '../autostart.mjs';
import { sealRelease } from '../release.mjs';

const source = fileURLToPath(new URL('../../', import.meta.url));
const cli = 'cli/quotemem.mjs';
const next = SERVICE_RELEASE.replace(/(\d+)\.\d+$/, (_, minor) => (Number(minor) + 1) + '.0');

function installed() {
  const home = tempDir('qm #%-');
  const dir = path.join(home, '.quotemem');
  const root = path.join(home, 'installed');
  const release = path.join(dir, 'releases', next);
  const entry = (name) => path.join(root, 'integrations', name);
  const active = (name) => path.join(release, 'integrations', name);
  const options = {
    cwd: home, encoding: 'utf8', timeout: 60_000,
    env: {
      ...WINDOWS_ENV, HOME: home, USERPROFILE: home, QUOTEMEM_AUTOSTART: '0',
      PATH: process.env.PATH, CODEX_HOME: path.join(home, '.codex'),
    },
  };
  const run = (name, args, input = '') =>
    execFileSync(process.execPath, [entry(name), ...args], { ...options, input }).trim();
  const probe = (script) =>
    execFileSync(process.execPath, ['--input-type=module', '-e', script], options).trim();
  fs.mkdirSync(root);
  fs.mkdirSync(release, { recursive: true, mode: 0o700 });
  const hosts = ['core', 'cli', 'codex', 'hooks', 'claude-code', 'gemini-cli',
    'opencode', 'openclaw', 'dsh'];
  for (const host of hosts) {
    fs.cpSync(path.join(source, host), entry(host), {
      recursive: true,
      filter: (file) => !['test', 'node_modules', 'sync.mjs'].includes(path.basename(file)),
    });
  }
  fs.writeFileSync(path.join(root, 'package.json'),
    JSON.stringify({ name: 'quotemem', version: SERVICE_RELEASE }));
  fs.cpSync(root, release, { recursive: true });
  fs.writeFileSync(path.join(release, 'package.json'),
    JSON.stringify({ name: 'quotemem', version: next }));
  for (const host of hosts) {
    for (const name of ['core/autostart.mjs', 'server.mjs']) {
      const file = active(`${host}/${name}`);
      if (fs.existsSync(file)) {
        fs.writeFileSync(file, fs.readFileSync(file, 'utf8').replace(SERVICE_RELEASE, next));
      }
    }
  }
  const core = active('core/autostart.mjs');
  fs.writeFileSync(core, fs.readFileSync(core, 'utf8').replace(SERVICE_RELEASE, next));
  function activate() {
    for (const file of fs.readdirSync(release, { recursive: true })) {
      const target = path.join(release, file);
      fs.chmodSync(target, fs.statSync(target).isDirectory() ? 0o700 : 0o600);
    }
    sealRelease(release, next);
    fs.writeFileSync(path.join(dir, 'update.json'), JSON.stringify({ active: next }));
  }
  return { activate, active, run, entry, probe, release };
}

test('an owned group-writable home can hand off to a verified release', {
  skip: process.platform === 'win32',
}, () => {
  const { activate, active, run, release } = installed();
  activate();
  const dir = path.dirname(path.dirname(release));
  const folders = [dir, path.dirname(release), release, path.dirname(active(cli))];
  for (const folder of folders) fs.chmodSync(folder, 0o775);
  fs.chmodSync(active(cli), 0o666);
  assert.equal(run(cli, ['--version']), next);
  for (const folder of folders) assert.equal(fs.statSync(folder).mode & 0o777, 0o755);
  assert.equal(fs.statSync(active(cli)).mode & 0o777, 0o644);
});

test('a host does not hand over to its own version or an older version', () => {
  const { active, activate, entry, run } = installed();
  fs.writeFileSync(active(cli), 'throw Error("unexpected handoff");');
  activate();
  const file = entry('core/autostart.mjs');
  const original = fs.readFileSync(file, 'utf8');
  const newer = next.replace(/\d+$/, (patch) => String(Number(patch) + 1));
  for (const version of [next, newer]) {
    fs.writeFileSync(file, original.replace(SERVICE_RELEASE, version));
    fs.writeFileSync(entry('../package.json'), JSON.stringify({ name: 'quotemem', version }));
    assert.equal(run(cli, ['--version']), version);
  }
});

test('a newer hook receives its arguments and stdin once, including notify', () => {
  const { active, activate, run } = installed();
  const echo = `import fs from 'node:fs';
    export async function main() {
      console.log(JSON.stringify([...process.argv.slice(2), fs.readFileSync(0, 'utf8')]));
    }`;
  for (const host of ['codex', 'hooks']) fs.writeFileSync(active(`${host}/runner.mjs`), echo);
  fs.writeFileSync(active('claude-code/scripts/adapter.mjs'), `
    export function armIdle() {}
    export function runHook(event, input) { return JSON.stringify([event, input]); }
  `);
  activate();
  const input = '{"sample":"words"}';
  const event = 'UserPromptSubmit';
  for (const [file, args] of [
    ['codex/hook.mjs', [event]], ['codex/hook.mjs', ['notify', input]],
    ['hooks/quotemem-hook.mjs', ['cursor', 'stop']],
    ['gemini-cli/quotemem-hook.mjs', ['gemini', 'AfterAgent']],
  ]) {
    assert.deepEqual(JSON.parse(run(file, args, input)), [...args, input]);
  }
  assert.deepEqual(JSON.parse(run('claude-code/scripts/hook.mjs', [event], input)),
    [event, JSON.parse(input)]);
  assert.deepEqual(JSON.parse(run(cli, ['hook', 'codex', event], input)), [event, input]);
});

test('a persistent MCP connection wakes the daily checker on later tool calls', () => {
  const { entry, run } = installed();
  const wake = entry('../wakes');
  fs.writeFileSync(entry('core/schedule.mjs'), `
    import fs from 'node:fs';
    export const DAY = 86400000, QUIET = 1800000;
    export function scheduleUpdate() { fs.appendFileSync(${JSON.stringify(wake)}, 'x'); }
  `);
  const input = [
    { method: 'initialize' },
    { method: 'tools/call', params: { name: 'quotemem_health', arguments: {} } },
  ].map((call, id) => JSON.stringify({ jsonrpc: '2.0', id, ...call })).join('\n');
  const replies = run('dsh/server.mjs', [], input + '\n').split('\n');
  assert.equal(replies.length, 2);
  assert.equal(fs.readFileSync(wake, 'utf8'), 'xx');
});

test('CLI and MCP use the active release while hook definitions keep their installed path', () => {
  const { active, activate, run, release } = installed();
  const codex = ['codex/install.mjs', ['--notify']];
  const install = [cli, ['install', 'codex']];
  const before = [run(...codex), run(...install)];
  assert.match(before[0], /hook\.mjs/);
  activate();
  assert.deepEqual([run(...codex), run(...install)], before);
  for (const file of [cli, 'dsh/server.mjs', 'codex/server.mjs', 'claude-code/scripts/mcp.mjs',
    'hooks/mcp.mjs', 'gemini-cli/mcp.mjs', 'opencode/mcp.js', 'openclaw/mcp.mjs']) {
    assert.equal(run(file, ['--version']), next, file);
  }
  const input = '{"jsonrpc":"2.0","id":1,"method":"initialize"}\n';
  const response = JSON.parse(run('codex/server.mjs', [], input));
  assert.equal(response.result.serverInfo.version, next);
  fs.writeFileSync(active('core/autostart.mjs'), 'throw Error("bad");');
  assert.equal(run(cli, ['--version']), SERVICE_RELEASE);
  assert.equal(run('codex/server.mjs', ['--version']), SERVICE_RELEASE);
  fs.renameSync(release, `${release}-gone`);
  assert.equal(run(cli, ['--version']), SERVICE_RELEASE);
});

test('module hosts use a newer plugin at registration if their loader supports it', () => {
  const { active, activate, probe, entry } = installed();
  fs.writeFileSync(active('opencode/index.js'),
    'export default { server() { return 1; }, setup() { return 2; } };');
  fs.writeFileSync(active('openclaw/index.mjs'), 'export default { register() { return 3; } };');
  fs.writeFileSync(active('dsh/automem.mjs'), 'export function apply() { return 4; }');
  fs.writeFileSync(active('dsh/index.cjs'), 'module.exports = { name: 5 };');
  activate();
  const spec = (name) => JSON.stringify(pathToFileURL(entry(name)).href);
  assert.equal(probe(`
    import plugin from ${spec('opencode/index.js')};
    console.log(await plugin.server(), await plugin.setup());
  `), '1 2');
  const output = probe(`
    import claw from ${spec('openclaw/index.mjs')};
    import { apply } from ${spec('dsh/automem.mjs')};
    import bundle from ${spec('dsh/index.cjs')};
    if (process.features.require_module) console.log(claw.register(), apply(), bundle.name);
    else console.log(claw.id, typeof apply, bundle.name);
  `);
  assert.equal(output, process.features.require_module ? '3 4 5' : 'quotemem function quotemem');
});
