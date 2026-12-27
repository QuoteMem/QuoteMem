#!/usr/bin/env node
// Where the adapters take the token and the auth mode from: QUOTEMEM_TOKEN,
// then QUOTEMEM_HTTP_AUTH_SECRET (the service's own order), and
// QUOTEMEM_HTTP_AUTH_MODE. No other names are read.
//
//   node --test integrations/core/test/*.test.mjs   (the shell expands the glob)
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { CORE, DOWN_URL, tempDir } from './helpers.mjs';

const { CAPTURE_BUSY_MAX_WAIT_MS, MAX_ID_CHARS, PLAIN_URL_PROBLEM, osUser, publicSettings, resolveSettings, resolveUser } = await import(pathToFileURL(path.join(CORE, 'config.mjs')).href);
const autostart = await import(pathToFileURL(path.join(CORE, 'autostart.mjs')).href);
const { isLoopbackUrl, plainHttpUrl } = autostart;
const { resolveToken } = await import(pathToFileURL(path.join(CORE, 'token.mjs')).href);
const INTEGRATIONS = path.resolve(CORE, '..');
const hooksEnv = await import(pathToFileURL(path.join(INTEGRATIONS, 'hooks', 'env.mjs')).href);
const opencodeEnv = await import(pathToFileURL(path.join(INTEGRATIONS, 'opencode', 'env.js')).href);

// A temp HOME: a token of a service on this computer is never read from the real one.
const CONFIG_HOME = tempDir('qm-config-home-');
const ADDR = { QUOTEMEM_URL: DOWN_URL, HOME: CONFIG_HOME, USERPROFILE: CONFIG_HOME };

test('Unicode memory names keep every code point up to the service limit', () => {
  const owner = (value) => resolveUser({ ...ADDR, QUOTEMEM_USER_ID: value }).userId;
  const shared = 'dataset:' + '\u{10400}'.repeat(508);
  for (const name of [shared + 'A', shared + 'B', 'dataset:проба', 'work']) {
    assert.equal(owner(name), name);
  }
  for (const last of ['\u{10400}', 'Я', 'a']) {
    const limit = 'x'.repeat(MAX_ID_CHARS - 1) + last;
    assert.equal(owner(limit), limit);
    assert.equal(owner(limit + 'ab'), limit);
  }
});

test('the test helpers isolate settings even without the suite runner', () => {
  const home = tempDir('qm-parent-');
  const folder = path.join(home, '.quotemem');
  fs.mkdirSync(folder, { mode: 0o700 });
  const file = path.join(folder, 'env');
  const contents = 'QUOTEMEM_CAPTURE_EVERY=1\n';
  fs.writeFileSync(file, contents, { mode: 0o600 });
  const script = `
    import { testSettings } from ${JSON.stringify(new URL('./helpers.mjs', import.meta.url))};
    import os from 'node:os';
    import path from 'node:path';
    const home = os.homedir();
    const settings = await testSettings('http://127.0.0.1:2', path.join(home, 'state'));
    if (home === process.argv[1] || process.env.HOME !== home || process.env.USERPROFILE !== home
        || settings.captureEvery === 1) process.exitCode = 1;
  `;
  const child = spawnSync(process.execPath, ['--input-type=module', '-e', script, home], {
    env: { ...process.env, HOME: home, USERPROFILE: home }, encoding: 'utf8',
  });
  assert.equal(child.status, 0, child.stderr);
  assert.deepEqual(fs.readdirSync(folder), ['env']);
  assert.equal(fs.readFileSync(file, 'utf8'), contents);
});

test('token: QUOTEMEM_TOKEN first, then QUOTEMEM_HTTP_AUTH_SECRET; nothing else', () => {
  const both = resolveSettings({}, { ...ADDR, QUOTEMEM_TOKEN: 'from-token', QUOTEMEM_HTTP_AUTH_SECRET: 'from-secret' });
  assert.equal(both.problem, null);
  assert.equal(both.token, 'from-token');
  const secret = resolveSettings({}, { ...ADDR, QUOTEMEM_HTTP_AUTH_SECRET: 'from-secret' });
  assert.equal(secret.problem, null);
  assert.equal(secret.token, 'from-secret');
  const emptyToken = resolveSettings({}, { ...ADDR, QUOTEMEM_TOKEN: '', QUOTEMEM_HTTP_AUTH_SECRET: 'from-secret' });
  assert.equal(emptyToken.token, 'from-secret', 'an empty QUOTEMEM_TOKEN counts as unset');
  const noHome = tempDir('qm-core-nohome-');
  const none = resolveSettings({}, { ...ADDR, HOME: noHome, USERPROFILE: noHome });
  assert.equal(none.token, '');
  assert.match(none.problem, /^no token and no memory service set up\. Open QuoteMem Settings.*`npx quotemem setup`/);
  assert.doesNotMatch(none.problem, /set QUOTEMEM_TOKEN\b|export/, 'never asks for the token in the environment');
  const remote = resolveSettings({}, { ...ADDR, QUOTEMEM_URL: 'https://memory.example.com' });
  assert.match(remote.problem, /^no token; for a service on another computer, copy its token \(`quotemem serve` keeps it in <data-dir>\/token\) into a private file and set QUOTEMEM_TOKEN_FILE to that file$/);
  assert.doesNotMatch(remote.problem, /set QUOTEMEM_TOKEN\b|export/, 'never asks for the token in the environment');
});

test('auth mode: QUOTEMEM_HTTP_AUTH_MODE, default bearer; the old QUOTEMEM_AUTH_MODE is ignored', () => {
  const base = { ...ADDR, QUOTEMEM_TOKEN: 't0k' };
  assert.equal(resolveSettings({}, base).authMode, 'bearer');
  assert.equal(resolveSettings({}, { ...base, QUOTEMEM_HTTP_AUTH_MODE: ' X-API-Key ' }).authMode, 'x-api-key');
  assert.equal(resolveSettings({}, { ...base, QUOTEMEM_HTTP_AUTH_MODE: 'token' }).authMode, 'token');
  assert.equal(resolveSettings({}, { ...base, QUOTEMEM_AUTH_MODE: 'x-api-key' }).authMode, 'bearer');
  const bad = resolveSettings({}, { ...base, QUOTEMEM_HTTP_AUTH_MODE: 'basic' });
  assert.equal(bad.problem, 'QUOTEMEM_HTTP_AUTH_MODE must be bearer, token or x-api-key');
  const row = resolveSettings({ authMode: 'token' }, base);
  assert.equal(row.authMode, 'bearer', 'the host config cannot set the mode');
  assert.match(row.warnings.join('\n'), /QUOTEMEM_HTTP_AUTH_MODE/);
});

for (const [name, env] of [['hooks/env.mjs', hooksEnv], ['opencode/env.js', opencodeEnv]]) {
  test(`${name}: a token in the environment wins over the env file and the token file`, () => {
    const home = tempDir('qm-config-');
    fs.mkdirSync(path.join(home, '.quotemem'), { mode: 0o700 });
    fs.writeFileSync(path.join(home, '.quotemem', 'env'), 'QUOTEMEM_TOKEN=from-file\n', { mode: 0o600 });
    fs.writeFileSync(path.join(home, 'service-token'), 'from-token-file\n', { mode: 0o600 });

    const secret = env.hostEnv({ HOME: home, USERPROFILE: home, QUOTEMEM_HTTP_AUTH_SECRET: 'from-secret' }).env;
    assert.equal(resolveSettings({}, { ...secret, ...ADDR }).token, 'from-secret');
    const token = env.hostEnv({ HOME: home, USERPROFILE: home, QUOTEMEM_TOKEN: 'from-token', QUOTEMEM_HTTP_AUTH_SECRET: 'from-secret' }).env;
    assert.equal(resolveSettings({}, { ...token, ...ADDR }).token, 'from-token');
    const file = env.hostEnv({ HOME: home, USERPROFILE: home }).env;
    assert.equal(resolveSettings({}, { ...file, ...ADDR }).token, 'from-file');

    // The service's own token file, named in the env file.
    fs.writeFileSync(path.join(home, '.quotemem', 'env'), 'QUOTEMEM_TOKEN_FILE=~/service-token\n', { mode: 0o600 });
    const named = env.hostEnv({ HOME: home, USERPROFILE: home }).env;
    assert.equal(resolveSettings({}, { ...ADDR, ...named }).token, 'from-token-file');
  });
}

test('manifests pass the token and mode under the new names only', async () => {
  const { MCP_ENV_VARS } = await import(pathToFileURL(path.join(INTEGRATIONS, 'codex', 'install.mjs')).href);
  const codexMcp = JSON.parse(fs.readFileSync(path.join(INTEGRATIONS, 'codex', '.mcp.json'), 'utf8')).mcpServers.quotemem.env_vars;
  assert.deepEqual(codexMcp, MCP_ENV_VARS, 'the plugin and the installer pass the same variables');
  for (const name of ['QUOTEMEM_TOKEN_FILE', 'QUOTEMEM_DATA_DIR', 'QUOTEMEM_TOKEN', 'QUOTEMEM_HTTP_AUTH_SECRET', 'QUOTEMEM_HTTP_AUTH_MODE']) assert.ok(MCP_ENV_VARS.includes(name), name);
  // XDG_DATA_HOME too: the server finds the service's own token file where the hooks do.
  assert.ok(MCP_ENV_VARS.every((name) => name.startsWith('QUOTEMEM_') || name === 'XDG_DATA_HOME') && !MCP_ENV_VARS.includes('QUOTEMEM_AUTH_MODE'));
  const patch = fs.readFileSync(path.join(INTEGRATIONS, 'dsh', 'cordis.patch.yml'), 'utf8');
  assert.match(patch, /filter\(\(\[k, v\]\) => typeof v === 'string' && k\.startsWith\('QUOTEMEM_'\)\)/, 'DSH passes the QUOTEMEM_* variables only');
});

test('default URL: the port `quotemem serve` listens on (28765) in the core, every MCP server copy and the CLI', () => {
  const home = tempDir('qm-config-default-');
  assert.equal(resolveSettings({}, { QUOTEMEM_TOKEN: 't0k', HOME: home, USERPROFILE: home }).url, 'http://127.0.0.1:28765');
  const { DEFAULT_PORT, DEFAULT_URL } = autostart;
  assert.equal(DEFAULT_URL, `http://127.0.0.1:${DEFAULT_PORT}`);
  assert.equal(DEFAULT_PORT, 28765);
  for (const dir of ['claude-code', 'codex', 'dsh', 'gemini-cli', 'openclaw']) {
    const server = fs.readFileSync(path.join(INTEGRATIONS, dir, 'server.mjs'), 'utf8');
    assert.match(server, /const DEFAULT_URL = 'http:\/\/127\.0\.0\.1:28765';/, `${dir}/server.mjs`);
    assert.match(server, /if \(env\.QUOTEMEM_URL\) return core \? core\.autostart\.setAddress\(env\.QUOTEMEM_URL, env\) : \{ url: env\.QUOTEMEM_URL, source: 'env' \};/, `${dir}/server.mjs`);
  }
  const cli = fs.readFileSync(path.join(INTEGRATIONS, 'cli', 'quotemem.mjs'), 'utf8');
  assert.match(cli, /const SERVICE_PORT = String\(DEFAULT_PORT\);/);
});

test('no shipped plugin file, manifest or guide names the earlier default port, except as the earlier default', () => {
  // The earlier default (8765) may be named only by the constant that keeps
  // a service still on it reachable, and by the guides that explain that.
  const allowed = new Set(['core/autostart.mjs', 'core/capture.mjs']);
  const found = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const file = path.join(dir, entry.name);
      const rel = path.relative(INTEGRATIONS, file).split(path.sep).join('/');
      if (entry.isDirectory()) {
        if (!['node_modules', 'test'].includes(entry.name)) walk(file);
      } else if (/\.(mjs|js|cjs|json|md|toml|yml|yaml|jsonc|sh)$/.test(entry.name) && !allowed.has(rel.replace(/^[^/]+\/core\//, 'core/'))) {
        const text = fs.readFileSync(file, 'utf8');
        if (/(?<![0-9])8765(?![0-9])/.test(text)) found.push(rel);
      }
    }
  };
  walk(INTEGRATIONS);
  assert.deepEqual(found, []);
});

test('capture limits: QUOTEMEM_CAPTURE_BUSY_MAX_WAIT_MS is read from the environment and kept in its range, like the other capture limits', () => {
  const base = { ...ADDR, QUOTEMEM_TOKEN: 't0k' };
  const DAY = 86_400_000;
  assert.equal(CAPTURE_BUSY_MAX_WAIT_MS, 9_000_000, '2.5 hours');
  for (const [key, name, fallback, min, max] of [
    ['captureBusyMaxWaitMs', 'QUOTEMEM_CAPTURE_BUSY_MAX_WAIT_MS', CAPTURE_BUSY_MAX_WAIT_MS, 60_000, 30 * DAY],
    ['captureMaxAgeMs', 'QUOTEMEM_CAPTURE_MAX_AGE_MS', 30 * DAY, 60_000, 30 * DAY],
    ['captureMaxAttempts', 'QUOTEMEM_CAPTURE_MAX_ATTEMPTS', 8, 1, 100],
  ]) {
    const read = (value, cfg = {}) => resolveSettings(cfg, value === undefined ? base : { ...base, [name]: value })[key];
    assert.equal(read(undefined), fallback, `${name}: default`);
    assert.equal(read(` ${min + 7} `), min + 7, `${name}: read from the environment`);
    assert.equal(read(String(min - 1)), min, `${name}: below the range`);
    assert.equal(read(String(max + 1)), max, `${name}: above the range`);
    assert.equal(read(String(max)), max, `${name}: the range includes its end`);
    assert.equal(read('soon'), fallback, `${name}: not a number`);
    assert.equal(read(String(min + 7), { [key]: min + 9 }), min + 9, `${name}: the host config wins`);
  }
  // The detached flusher gets it with the other settings.
  const settings = resolveSettings({}, { ...base, QUOTEMEM_CAPTURE_BUSY_MAX_WAIT_MS: '600000' });
  assert.equal(publicSettings(settings).captureBusyMaxWaitMs, 600_000);
});

// URLs Node reads as the service on this computer (127.0.0.1 or ::1), while
// Python's urlsplit and httpx read another host, or none.
const TWO_READINGS = [
  'http://127.0.0.1\\.evil.example.com',
  'http://127.0.0.1:8765\\.evil.example.com',
  'http://127.0.0.1\\@evil.example.com',
  'http://127.0.0.1\t.evil.example.com',
  'http://127.0.0.1 .evil.example.com',
  'http://127.0.0.1%2e.evil.example.com',
  'http:/127.0.0.1:8765',
  'http:\\\\127.0.0.1:8765',
  'http://[::1]\\.evil.example.com',
  'http://127.0.0.1:8765x',
  // Hosts Node rewrites to 127.0.0.1 or [::1], which Python connects to as written.
  'http://127.0.0.1.:8765',
  'http://127.1.:8765',
  'http://127.1:8765',
  'http://0x7f.0.0.1:8765',
  'http://2130706433:8765',
  'http://0177.0.0.1:8765',
  'http://127.000.000.001:8765',
  'http://[0:0:0:0:0:0:0:1]:8765',
  'http://[::0001]:8765',
];

test('QUOTEMEM_URL explains a port blocked by fetch before looking for a service', () => {
  for (const url of ['http://127.0.0.1:10080', 'https://example.org:06000/path']) {
    const settings = resolveSettings({}, { ...ADDR, QUOTEMEM_URL: url });
    assert.match(settings.problem, /browsers and plugins block.*another port.*QUOTEMEM_URL/i);
    assert.equal(settings.problemCode, 'bad-port');
    assert.ok(!settings.url && !settings.localService);
  }
});

test('QUOTEMEM_URL: an authority with a backslash, a space or another special character is refused, and gets no token', () => {
  const home = tempDir('qm-config-url-');
  fs.mkdirSync(path.join(home, '.local', 'share', 'quotemem'), { recursive: true });
  fs.writeFileSync(path.join(home, '.local', 'share', 'quotemem', 'token'), 'local-service-token\n', { mode: 0o600 });
  for (const url of TWO_READINGS) {
    const settings = resolveSettings({}, { HOME: home, USERPROFILE: home, QUOTEMEM_URL: url });
    assert.match(settings.problem ?? '', /^QUOTEMEM_URL is not a valid URL/, JSON.stringify(url));
    assert.ok(!settings.url && !settings.token && !settings.localService, JSON.stringify(url));
    assert.equal(plainHttpUrl(url), false, JSON.stringify(url));
    assert.equal(isLoopbackUrl(url), false, JSON.stringify(url));
    assert.equal(resolveToken({ HOME: home, USERPROFILE: home }, url).token, '', `${JSON.stringify(url)}: the local service's token is never read for it`);
  }
  assert.equal(resolveSettings({}, { HOME: home, USERPROFILE: home, QUOTEMEM_URL: TWO_READINGS[0] }).problem, PLAIN_URL_PROBLEM);
  // Plain URLs pass; one on this computer still gets the local service's token.
  for (const [url, local] of [['http://127.0.0.1:8765', true], ['http://localhost:8765/', true], ['http://[::1]:8765', true], ['HTTP://LOCALHOST:8765', true],
    ['https://memory.example.com/base/?x=1#y', false], ['http://my_host.example:2', false],
    ['https://Memory.Example.COM', false],
    // Kept as written, and not this computer to either side.
    ['http://localhost.:8765', false], ['http://192.168.1.10:8765', false]]) {
    const settings = resolveSettings({}, { HOME: home, USERPROFILE: home, QUOTEMEM_URL: url });
    assert.ok(settings.url, url);
    assert.doesNotMatch(settings.problem ?? '', /not a valid URL/, url);
    assert.equal(settings.token, local ? 'local-service-token' : '', url);
    assert.equal(isLoopbackUrl(settings.url), local, url);
  }
});

test('homeDir: the one home every part uses, as Python\'s Path.home() finds it', async () => {
  const { homeDir } = await import(pathToFileURL(path.join(CORE, 'proc.mjs')).href);
  // Windows: USERPROFILE, then HOMEDRIVE+HOMEPATH; an MSYS or Git Bash HOME is not it.
  assert.equal(homeDir({ USERPROFILE: 'C:\\Users\\q', HOME: '/c/msys/home/q' }, 'win32'), 'C:\\Users\\q');
  assert.equal(homeDir({ HOME: '/c/msys/home/q', HOMEDRIVE: 'D:', HOMEPATH: '\\Users\\q' }, 'win32'), 'D:\\Users\\q');
  assert.equal(homeDir({ HOME: '/c/msys/home/q' }, 'win32'), os.homedir(), 'MSYS-like, no USERPROFILE: the OS\'s own');
  // Elsewhere: HOME, then the OS's own; USERPROFILE is not read.
  assert.equal(homeDir({ HOME: '/home/q', USERPROFILE: 'C:\\Users\\q' }, 'linux'), '/home/q');
  assert.equal(homeDir({ USERPROFILE: 'C:\\Users\\q' }, 'darwin'), os.homedir());
  // The service's paths and the plugins' files agree.
  const auto = await import(pathToFileURL(path.join(CORE, 'autostart.mjs')).href);
  assert.equal(auto.homeOf({ HOME: '/c/msys/home/q', HOMEDRIVE: 'D:', HOMEPATH: '\\Users\\q' }, 'win32'), 'D:\\Users\\q');
});

test('pinned aliases share a store without gaining automatic setup or token lookup', () => {
  const home = tempDir('qm-pinned-');
  const env = { HOME: home, USERPROFILE: home, QUOTEMEM_DATA_DIR: home };
  fs.writeFileSync(path.join(home, 'token'), 'service', { mode: 0o600 });
  fs.writeFileSync(path.join(home, 'named'), 'independent', { mode: 0o600 });
  const at = (host, file) => resolveSettings({}, {
    ...env, QUOTEMEM_URL: 'http://' + host + ':9123', QUOTEMEM_TOKEN_FILE: file,
  });
  for (const [host, alias] of [['127.0.0.1', '0.0.0.0'], ['[::1]', '[::]']]) {
    const direct = at(host, 'named');
    const other = at(alias, 'named');
    assert.ok(direct.store);
    assert.equal(other.store, direct.store);
    assert.equal(other.localService, null);
    assert.equal(at(alias).tokenSource, null);
    assert.notEqual(at(host).store, other.store);
  }
});

test('a URL that names this computer by a host name explains that it uses loopback', () => {
  const warn = (url) => resolveSettings({}, { QUOTEMEM_URL: url, QUOTEMEM_TOKEN: 'x'.repeat(43), HOME: '/nonexistent', USERPROFILE: '/nonexistent' }).warnings.join('\n');
  for (const url of [`http://${os.hostname()}:8765`, 'http://localhost.localdomain:8765', 'http://ip6-localhost:8765']) {
    assert.match(warn(url), /names this computer by the host name [^;]*; the plugins use its loopback/, url);
  }
  for (const url of ['http://localhost:8765', 'http://127.0.0.1:8765', 'http://localhost.:8765', 'http://app.localhost:8765']) {
    assert.doesNotMatch(warn(url), /names this computer|unencrypted/, url);
  }
  assert.match(warn('http://memory.example:8765'), /unencrypted/);
});

test('user: QUOTEMEM_USER_ID, else the OS account name (not USER, LOGNAME or USERNAME), else default', () => {
  const account = os.userInfo().username;
  assert.equal(osUser(), account || null);
  assert.equal(resolveSettings({}, { QUOTEMEM_USER_ID: 'quei' }, {}).userId, 'quei');
  // The service (quotemem.agent.users) derives the same name: from the OS, never from these variables.
  const other = { USER: 'someone-else', LOGNAME: 'someone-else', USERNAME: 'someone-else' };
  const home = tempDir('qm-user-');
  assert.equal(resolveSettings({}, { ...other, HOME: home, USERPROFILE: home }, {}).userId, account || 'default');
  assert.equal(resolveSettings({}, { HOME: home, USERPROFILE: home }, {}).userId, account || 'default', 'no USERNAME in the environment');
  assert.equal(resolveSettings({}, { QUOTEMEM_USER_ID: 'q'.repeat(MAX_ID_CHARS + 5) }, {}).userId.length, MAX_ID_CHARS);
});

test('user: the name setup saved in the plugins\' settings file wins over the OS name', () => {
  const home = tempDir('qm-saved-user-');
  fs.mkdirSync(path.join(home, '.quotemem'), { recursive: true });
  fs.writeFileSync(path.join(home, '.quotemem', 'env'), '# saved by setup\nexport QUOTEMEM_USER_ID="ana"\n');
  // A hook whose environment names another OS user still stores under the saved name.
  const env = { HOME: home, USERPROFILE: home, USER: 'someone-else', USERNAME: 'someone-else' };
  assert.deepEqual(resolveUser(env), { userId: 'ana', source: 'setup' });
  assert.equal(resolveSettings({}, env, {}).userId, 'ana');
  assert.equal(resolveSettings({}, { ...env, QUOTEMEM_USER_ID: 'bo' }, {}).userSource, 'env', 'the environment still overrides');
  const moved = path.join(home, 'elsewhere.env');
  fs.writeFileSync(moved, 'QUOTEMEM_USER_ID=cy\n');
  assert.equal(resolveUser({ ...env, QUOTEMEM_ENV_FILE: moved }).userId, 'cy');
  const empty = tempDir('qm-no-user-');
  assert.equal(resolveUser({ HOME: empty, USERPROFILE: empty }).source, osUser() ? 'os' : 'default');
});

test('recall floor: a relevance from 0 to below 1 is used; any other value is reported and the default applies', () => {
  // REVISION 10.3: 1 or more kept every hit out, and a negative or non-number value went unreported.
  const at = (value, extra = {}) => resolveSettings({}, {
    QUOTEMEM_URL: DOWN_URL, QUOTEMEM_TOKEN: 'x'.repeat(43),
    HOME: '/nonexistent', USERPROFILE: '/nonexistent',
    QUOTEMEM_RECALL_MIN_SCORE: value, ...extra,
  });
  assert.equal(at('0.35').recallMinScore, 0.35);
  assert.equal(at('0').recallMinScore, 0);
  assert.deepEqual(at('0.35').warnings.filter((w) => /MIN_SCORE/.test(w)), []);
  for (const value of ['1', '1.5', '-0.2', 'high', 'NaN']) {
    const settings = at(value);
    assert.equal(settings.recallMinScore, null, value);
    assert.match(settings.warnings.join('\n'), /QUOTEMEM_RECALL_MIN_SCORE must be a relevance from 0 to below 1; .* is ignored/, value);
  }
  assert.equal(at('2', { QUOTEMEM_RECALL: 'always' }).recallMinScore, 0.3, 'always mode keeps its own floor');
  assert.equal(at('').recallMinScore, null, 'unset: no floor of its own');
  assert.deepEqual(at('').warnings.filter((w) => /MIN_SCORE/.test(w)), []);
});

test('a linked settings folder keeps only the last saved plugin user', async (t) => {
  const { writePluginUser } = await import('../config.mjs');
  const target = tempDir();
  const link = path.join(tempDir(), 'linked');
  fs.symlinkSync(target, link, 'junction');
  const file = path.join(link, 'settings');
  writePluginUser(file, 'first');
  writePluginUser(file, 'next');
  assert.equal(fs.readFileSync(file, 'utf8'), 'QUOTEMEM_USER_ID=next\n');
  t.mock.method(fs, 'renameSync', () => { throw new Error('rename failed'); });
  assert.throws(() => writePluginUser(file, 'last'), /rename failed/);
  assert.equal(fs.readFileSync(file, 'utf8'), 'QUOTEMEM_USER_ID=next\n');
  assert.deepEqual(fs.readdirSync(target), ['settings']);
  assert.ok(fs.lstatSync(link).isSymbolicLink());
});

test('the plugin file supplies every host, keeping unknown entries and reporting no values', async () => {
  const { writePluginUser } = await import('../config.mjs');
  const home = tempDir('qm-settings-');
  const file = path.join(home, 'env');
  const env = { HOME: home, USERPROFILE: home, QUOTEMEM_ENV_FILE: file };
  const hosts = ['codex', 'claude-code', 'dsh', 'opencode', 'gemini-cli', 'cursor',
    'devin', 'openclaw', 'cline', 'goose'];
  for (const client of hosts) {
    const read = () => resolveSettings({}, env, { client });
    fs.rmSync(file, { force: true });
    assert.equal(read().recall, 'gated');
    const future = 'QUOTEMEM_FUTURE=leave-me';
    fs.writeFileSync(file, [future, 'not a line', 'QUOTEMEM_RECALL=off',
      'QUOTEMEM_TOP_K=5oops', 'QUOTEMEM_FORGET=privateword'].join('\n'));
    assert.equal(read().recall, 'off');
    assert.equal(read().forget, 'auto');
    assert.match(read().warnings.join(' '), new RegExp('lines 2.*QUOTEMEM_FUTURE in the plugin '
      + 'settings file is not a setting of the plugins and does nothing.*'
      + 'QUOTEMEM_TOP_K.*QUOTEMEM_FORGET'));
    assert.doesNotMatch(read().warnings.join(' '), /privateword|5oops|leave-me/);
    writePluginUser(file, 'Mark');
    assert.equal(read().userId, 'Mark');
    assert.ok(fs.readFileSync(file, 'utf8').includes(future));
    fs.writeFileSync(file, 'QUOTEMEM_TIMEOUT_MS=1200oops\nQUOTEMEM_AUTO=new-mode');
    const warnings = read().warnings.join(' ');
    assert.match(warnings, /QUOTEMEM_TIMEOUT_MS.*QUOTEMEM_AUTO/);
    assert.doesNotMatch(warnings, /oops|new-mode/);
    fs.writeFileSync(file, Buffer.alloc(65537));
    assert.throws(() => writePluginUser(file, 'Simon'));
    assert.equal(fs.statSync(file).size, 65537);
    assert.match(read().problem, /is larger than 64 KiB/);
  }
});

// The place of a plugin file, and the settings an agent resolves with it.
function pluginFile() {
  const home = tempDir('qm-settings-');
  const file = path.join(home, 'env');
  const env = { HOME: home, USERPROFILE: home, QUOTEMEM_ENV_FILE: file, QUOTEMEM_TOKEN: 'a-token' };
  return { file, env, read: () => resolveSettings({}, env) };
}

test('one byte that is not UTF-8 in the plugin file takes no setting away', async () => {
  const { writePluginUser } = await import('../config.mjs');
  const { file, read } = pluginFile();
  const latin = Buffer.from('# f\xfcr Jos\xe9\r\nQUOTEMEM_CAPTURE_EVERY=off\r\n', 'latin1');
  fs.writeFileSync(file, latin);
  assert.equal(read().captureEvery, 0);
  assert.equal(read().problem, null);
  assert.deepEqual(read().warnings.filter((said) => /UTF-8|Unreadable/.test(said)), []);
  // Setup adds its line and changes no byte of the others.
  writePluginUser(file, 'Jos\u00e9');
  assert.ok(fs.readFileSync(file).includes(latin.subarray(0, 11)));
  assert.equal(read().userId, 'Jos\u00e9');
  assert.equal(read().captureEvery, 0);
  // A value that is not UTF-8 is said by its name, and the others count.
  fs.writeFileSync(file, 'QUOTEMEM_STATE_DIR=/jos\xe9\nQUOTEMEM_CAPTURE_EVERY=off', 'latin1');
  assert.deepEqual([read().problem, read().captureEvery], [null, 0]);
  assert.match(read().warnings.join('\n'),
    /^QUOTEMEM_STATE_DIR in the plugin settings file holds characters that are not UTF-8/m);
});

test('a memory name that is not UTF-8 is nobody\'s name: no memory until it is corrected', () => {
  const { file, env, read } = pluginFile();
  const said = (where) => `QUOTEMEM_USER_ID in ${where} is not UTF-8 text; the agents use no memory until it is`;
  // In Latin-1 and in GBK, as an editor on an older Windows saves it.
  for (const name of [Buffer.from('Jos\xe9', 'latin1'), Buffer.from('d0a1c3f7', 'hex')]) {
    fs.writeFileSync(file, Buffer.concat([Buffer.from('QUOTEMEM_USER_ID='), name, Buffer.from('\n')]));
    assert.deepEqual([read().problem, read().problemCode], [said(`the plugin settings file ${file}`), 'settings-file']);
    // The launcher of a hook host hands the server what the file gave as its environment.
    const handed = { ...env, QUOTEMEM_USER_ID: name.toString('utf8') };
    assert.equal(resolveSettings({}, handed).problem, said(`the plugin settings file ${file}`));
    assert.equal(resolveSettings({}, { ...env, QUOTEMEM_USER_ID: 'ana' }).problem, null, 'the environment has another');
  }
  fs.rmSync(file);
  assert.equal(resolveSettings({}, { ...env, QUOTEMEM_USER_ID: 'Jos\ufffd' }).problem, said('the environment of this program'));
});

test('a plugin file in UTF-16 is read by its byte order mark', async () => {
  const { writePluginUser } = await import('../config.mjs');
  const { file, read } = pluginFile();
  // As Notepad's "Unicode" and an output redirected in Windows PowerShell are written.
  const little = Buffer.from('\ufeff# f\u00fcr mich\r\nQUOTEMEM_CAPTURE_EVERY=off\r\n', 'utf16le');
  for (const bytes of [little, Buffer.from(little).swap16()]) {
    fs.writeFileSync(file, bytes);
    assert.deepEqual([read().problem, read().captureEvery], [null, 0]);
    writePluginUser(file, 'Jos\u00e9');
    assert.equal(fs.readFileSync(file, 'utf8'),
      '# f\u00fcr mich\r\nQUOTEMEM_CAPTURE_EVERY=off\r\nQUOTEMEM_USER_ID=Jos\u00e9\n');
    assert.deepEqual([read().userId, read().captureEvery], ['Jos\u00e9', 0]);
  }
});

test('a plugin file that cannot be read at all turns memory off and says why', async () => {
  const { publicSettings, writePluginUser } = await import('../config.mjs');
  const { file, read } = pluginFile();
  assert.equal(read().problem, null, 'no file');
  const off = 'QUOTEMEM_CAPTURE_EVERY=off\n';
  const ways = [
    ['is larger than 64 KiB', () => fs.writeFileSync(file, `${off}#${'x'.repeat(65_536)}`)],
    ['is not UTF-8 text', () => fs.writeFileSync(file, off, 'utf16le')],
    ['is not a file', () => fs.mkdirSync(file)],
  ];
  if (process.platform !== 'win32' && process.getuid() !== 0) {
    ways.push(['cannot be opened (EACCES)', () => fs.writeFileSync(file, off, { mode: 0 })]);
  }
  for (const [why, write] of ways) {
    fs.rmSync(file, { recursive: true, force: true });
    write();
    const settings = read();
    assert.equal(settings.problem,
      `the plugin settings file ${file} ${why}; the agents use no memory until it can be read`);
    assert.equal(settings.problemCode, 'settings-file');
    assert.ok(!('problemCode' in publicSettings(settings)));
    assert.throws(() => writePluginUser(file, 'Mark'), new RegExp(why.replace(/[()]/g, '.')));
  }
});
