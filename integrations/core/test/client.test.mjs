#!/usr/bin/env node
// The tool a request names (x-quotemem-client) and the desktop variables a
// started service gets.
//
//   node --test integrations/core/test/client.test.mjs
import assert from 'node:assert/strict';
import path from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { CORE, TOKEN, stubServer, tempDir } from './helpers.mjs';

const { CLIENT_HEADER, clientId, publicSettings, resolveSettings } = await import(pathToFileURL(path.join(CORE, 'config.mjs')).href);
const { checkedGet, clientHeaders, postJson } = await import(pathToFileURL(path.join(CORE, 'http.mjs')).href);
const auto = await import(pathToFileURL(path.join(CORE, 'autostart.mjs')).href);
const index = await import(pathToFileURL(path.join(CORE, 'index.mjs')).href);

const root = tempDir('qm-client-');
const servers = new Set();
after(async () => { await Promise.all([...servers].map((s) => s.close())); });

const base = (url) => ({ HOME: root, USERPROFILE: root, QUOTEMEM_URL: url, QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei', QUOTEMEM_STATE_DIR: path.join(root, 'state'), QUOTEMEM_AUTOSTART: '0' });

test('clientId: a plain tool id, with the version when it is a plain version', () => {
  assert.equal(CLIENT_HEADER, 'x-quotemem-client');
  assert.equal(clientId('claude-code', '0.3.5'), 'claude-code/0.3.5');
  assert.equal(clientId('mcp:cursor', '1.0.0-rc.1+b2'), 'mcp:cursor/1.0.0-rc.1+b2');
  assert.equal(clientId('codex'), 'codex');
  assert.equal(clientId('codex', 'not a version'), 'codex', 'a version with a space is left out');
  assert.equal(clientId('codex', 'x'.repeat(33)), 'codex', 'a version longer than 32 characters is left out');
  assert.equal(clientId('a'.repeat(48), '1'), `${'a'.repeat(48)}/1`);
  for (const bad of [undefined, null, '', 'Claude', '-codex', 'a b', 'a/b', 'a'.repeat(49), 'tool\n', 7]) {
    assert.equal(clientId(bad, '1'), null, JSON.stringify(bad));
  }
});

test('resolveSettings: the tool id comes from the host argument, the version defaults to this package\'s', () => {
  const env = base('http://127.0.0.1:9');
  assert.equal(resolveSettings({}, env, { client: 'cursor', version: '9.9.9' }).client, 'cursor/9.9.9');
  assert.equal(resolveSettings({}, env, { client: 'cursor' }).client, `cursor/${auto.SERVICE_RELEASE}`);
  assert.equal(resolveSettings({}, env, {}).client, null, 'no tool named: no header');
  assert.equal(resolveSettings({}, env, { client: 'Not A Tool' }).client, null);
  // Neither the plugin config nor the environment can name the tool.
  assert.equal(resolveSettings({ client: 'console' }, { ...env, QUOTEMEM_CLIENT: 'console' }, { client: 'goose' }).client, `goose/${auto.SERVICE_RELEASE}`);
  // A background sender gets the settings without the token: the tool goes with them.
  assert.equal(publicSettings(resolveSettings({}, env, { client: 'dsh' })).client, `dsh/${auto.SERVICE_RELEASE}`);
  assert.equal(index.clientId, clientId);
  assert.equal(index.clientHeaders, clientHeaders);
});

test('postJson and checkedGet name the tool on every request; without a tool there is no header', async () => {
  const server = await stubServer({
    '/memory/search': () => ({ body: { data: [] } }),
    '/agent/status': () => ({ body: { phase: 'serving' } }),
  });
  servers.add(server);
  const named = resolveSettings({}, base(server.url), { client: 'claude-code', version: '0.3.5' });
  assert.equal((await postJson(named, '/memory/search', { user_id: 'quei', query: 'q' })).status, 200);
  assert.equal((await checkedGet(named, '/agent/status')).status, 200);
  // An extra header of the caller is kept; the token header is the configured one.
  await postJson(named, '/memory/search', { user_id: 'quei', query: 'q' }, undefined, { prefer: 'respond-async' });
  const anonymous = resolveSettings({}, base(server.url), {});
  await postJson(anonymous, '/memory/search', { user_id: 'quei', query: 'q' });
  const [first, second, third] = server.of('/memory/search');
  assert.equal(first.headers['x-quotemem-client'], 'claude-code/0.3.5');
  assert.equal(server.of('/agent/status')[0].headers['x-quotemem-client'], 'claude-code/0.3.5');
  assert.equal(second.headers['x-quotemem-client'], 'claude-code/0.3.5');
  assert.equal(second.headers.prefer, 'respond-async');
  assert.equal(second.headers.authorization, `Bearer ${TOKEN}`);
  assert.equal(third.headers['x-quotemem-client'], undefined, 'no tool: no header');
  assert.equal(third.headers.authorization, `Bearer ${TOKEN}`);
  assert.deepEqual(clientHeaders({}), {});
  assert.deepEqual(clientHeaders(null), {});
});

test('the listener check, which carries no token, names no tool either', async () => {
  const { listenerProof } = await import(pathToFileURL(path.join(CORE, 'listener.mjs')).href);
  let server = null;
  server = await stubServer({
    // A handler of its own: the stub then records the check.
    '/agent/listener': (_body, entry) => ({ body: { proof: listenerProof(TOKEN, '127.0.0.1', server.port, String(entry.headers['x-quotemem-challenge'] ?? '')) } }),
    '/memory/search': () => ({ body: { data: [] } }),
  });
  servers.add(server);
  const settings = resolveSettings({}, base(server.url), { client: 'codex', version: '0.3.5' });
  assert.equal((await postJson(settings, '/memory/search', { user_id: 'quei', query: 'q' })).status, 200);
  const [check] = server.of('/agent/listener');
  assert.ok(check, 'the check was made');
  assert.equal(check.headers['x-quotemem-client'], undefined);
  assert.equal(check.headers.authorization, undefined);
  assert.equal(server.of('/memory/search')[0].headers['x-quotemem-client'], 'codex/0.3.5');
});

test('a service the plugins start gets the desktop session\'s variables, and nothing else of the tool\'s', () => {
  const desktop = {
    DISPLAY: ':0', WAYLAND_DISPLAY: 'wayland-0', XAUTHORITY: '/run/user/1000/xauth', DBUS_SESSION_BUS_ADDRESS: 'unix:path=/run/user/1000/bus',
    XDG_SESSION_TYPE: 'wayland', XDG_CURRENT_DESKTOP: 'GNOME',
  };
  assert.deepEqual([...auto.DESKTOP_NAMES].sort(), Object.keys(desktop).sort());
  const runEnv = auto.serviceEnvironment({ ...desktop, PATH: '/usr/bin', SOME_TOOL_SETTING: 'x', QUOTEMEM_TRAY: 'on' }, {});
  for (const [name, value] of Object.entries(desktop)) assert.equal(runEnv[name], value, name);
  assert.equal(runEnv.SOME_TOOL_SETTING, undefined);
  assert.equal(runEnv.QUOTEMEM_TRAY, undefined, 'the service\'s own settings come from service.env');
  assert.equal(auto.serviceEnvironment({ PATH: '/usr/bin' }, { QUOTEMEM_TRAY: 'off' }).QUOTEMEM_TRAY, 'off');
  assert.equal(auto.serviceEnvironment({ PATH: '/usr/bin' }, {}).DISPLAY, undefined, 'no desktop: none is made up');
  // A display forwarded over SSH is not this computer's desktop; a local one still is.
  const ssh = { DISPLAY: 'localhost:10.0', SSH_CONNECTION: 'client 50000 server 22', PATH: '/usr/bin' };
  assert.equal(auto.serviceEnvironment(ssh, {}).DISPLAY, undefined);
  assert.equal(auto.serviceEnvironment({ ...ssh, SSH_CONNECTION: undefined, SSH_TTY: '/dev/pts/3' }, {}).DISPLAY, undefined);
  assert.equal(auto.serviceEnvironment({ ...ssh, DISPLAY: ':1' }, {}).DISPLAY, ':1');
  assert.equal(auto.serviceEnvironment({ ...ssh, SSH_CONNECTION: undefined }, {}).DISPLAY, 'localhost:10.0', 'no SSH: the display is kept');
});

test('on a Linux desktop the plugins start the service with the tray extra; elsewhere and headless without it', () => {
  const local = { host: '127.0.0.1', port: 28765 };
  const plain = ['--from', `quotemem==${auto.SERVICE_RELEASE}`, 'quotemem', 'serve'];
  const tray = ['--from', `quotemem[tray]==${auto.SERVICE_RELEASE}`, 'quotemem', 'serve'];
  const desktop = auto.serviceEnvironment({ PATH: '/usr/bin', DISPLAY: ':0' }, {});
  assert.deepEqual(auto.serveArgs(local, { env: desktop, platform: 'linux' }), tray);
  assert.deepEqual(auto.serveArgs(local, { env: { WAYLAND_DISPLAY: 'wayland-0' }, platform: 'linux' }), tray);
  for (const platform of ['win32', 'darwin']) assert.deepEqual(auto.serveArgs(local, { env: desktop, platform }), plain, platform);
  assert.deepEqual(auto.serveArgs(local, { env: { PATH: '/usr/bin' }, platform: 'linux' }), plain, 'headless');
  const ssh = auto.serviceEnvironment({ DISPLAY: 'localhost:10.0', SSH_CONNECTION: 'client 50000 server 22' }, {});
  assert.deepEqual(auto.serveArgs(local, { env: ssh, platform: 'linux' }), plain, 'a display forwarded over SSH');
  for (const off of ['off', '0', 'False', 'no']) {
    const env = auto.serviceEnvironment({ DISPLAY: ':0' }, { QUOTEMEM_TRAY: off });
    assert.deepEqual(auto.serveArgs(local, { env, platform: 'linux' }), plain, off);
  }
  assert.deepEqual(auto.serveArgs({ host: '127.0.0.1', port: 9000 }, { env: desktop, platform: 'linux' }), [...tray, '--port', '9000']);
});
