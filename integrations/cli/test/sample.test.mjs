// Enter demo mode without starting the regular service.
import { tempDir } from '../../core/test/profile.mjs';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

import { fitsStore } from '../service.mjs';
import { startSetupServer } from '../setup-ui.mjs';

test('setup refuses a personal store below a demo, even before the store exists', () => {
  const root = fs.mkdtempSync(process.env.HOME + '/demo-');
  fs.writeFileSync(root + '/quotemem-demo', 'QuoteMem demo 1 ' + 'a'.repeat(32));
  assert.equal(fitsStore(root, {}, {}), false);
  assert.equal(fitsStore(root + '/other/mine', {}, {}), false);
  const other = fs.mkdtempSync(process.env.HOME + '/stores-');
  fs.mkdirSync(other + '/quotemem-demo');
  assert.equal(fitsStore(other + '/mine', {}, {}), true);
  fs.symlinkSync(root, other + '/preview', process.platform === 'win32' ? 'junction' : 'dir');
  assert.equal(fitsStore(other + '/preview/new/mine', {}, {}), false);
});

test('import sample starts the standalone demo command', () => {
  const cli = fileURLToPath(new URL('../quotemem.mjs', import.meta.url));
  const env = { ...process.env, UV_OFFLINE: 'true' };
  for (const key of Object.keys(env)) if (key.toUpperCase() === 'PATH') env[key] = env.HOME;
  const run = (...args) => spawnSync(process.execPath, [cli, ...args], {
    env, encoding: 'utf8', windowsHide: true, timeout: 10000,
  });
  const help = run('--help');
  assert.equal(help.status, 0);
  assert.match(help.stdout, /quotemem import sample/);
  for (const args of [['sample'], ['import', 'sample']]) {
    const result = run(...args, '--help');
    assert.equal(result.status, 127);
    assert.match(result.stderr, /quotemem sample/);
  }
});

test('only a signed-in setup page can open a sample, without submitting its form', async (t) => {
  const starts = [];
  const page = await startSetupServer({
    release: 'test', autostart: { platform: 'linux', launcher: null },
    sample: async (demo) => { starts.push(demo); return 'preview'; },
    start: () => assert.fail('started the memory service'),
    check: () => assert.fail('checked a provider'),
  });
  t.after(page.close);
  const origin = new URL(page.url).origin;
  const start = (key, body = {}, from = origin) => fetch(origin + '/api/sample', {
    method: 'POST',
    headers: { 'x-quotemem-setup': key, 'content-type': 'application/json', origin: from },
    body: JSON.stringify(body),
  });
  assert.equal((await start(page.code)).status, 403);
  const state = await fetch(origin + '/api/state', { headers: { 'x-quotemem-setup': page.code } });
  const { session } = await state.json();
  assert.equal((await start(session, {}, 'https://example.org')).status, 403);
  assert.equal((await start(session, { form: {} })).status, 400);
  assert.equal(starts.length, 0);
  assert.deepEqual(await (await start(session)).json(), { url: 'preview' });
  assert.equal(starts[0].signal.aborted, false);
  assert.equal((await start(session)).status, 200);
  assert.equal(starts[0].signal.aborted, true);
  starts[0].onClose(); // the first demo finishes after its replacement has started
  page.close();
  assert.equal(starts[1].signal.aborted, true);
  assert.deepEqual(await page.done, { saved: false, uninstalled: false });
});

test('setup counts idle time only after its demo exits', {
  skip: process.platform === 'win32', // the stand-in for uvx is a script
  timeout: 10000,
}, async (t) => {
  const home = tempDir('qm-demo-');
  const stop = path.join(home, 'stop');
  fs.writeFileSync(path.join(home, 'uvx'), `#!/usr/bin/env node
    const fs = require('node:fs');
    process.stdin.resume();
    process.stdin.on('end', () => process.exit());
    setInterval(() => { if (fs.existsSync(${JSON.stringify(stop)})) process.exit(); }, 20);
    console.log('http://127.0.0.1:12345/console/#city&code=' + 'a'.repeat(64));
  `, { mode: 0o700 });
  const idleMs = 300;
  const page = await startSetupServer({
    env: { HOME: home, PATH: home + path.delimiter + path.dirname(process.execPath) },
    release: 'test', autostart: { platform: 'linux', launcher: null }, idleMs,
  });
  t.after(page.close);
  const origin = new URL(page.url).origin;
  const state = await fetch(origin + '/api/state', { headers: { 'x-quotemem-setup': page.code } });
  const { session } = await state.json();
  const result = await fetch(origin + '/api/sample', {
    method: 'POST', body: '{}',
    headers: { 'x-quotemem-setup': session, 'content-type': 'application/json', origin },
  });
  assert.equal(result.status, 200);
  assert.equal((await fetch(origin + '/api/state', {
    headers: { 'x-quotemem-setup': session },
  })).status, 200);
  assert.equal(await Promise.race([page.done.then(() => true), delay(2 * idleMs, false)]), false);
  fs.writeFileSync(stop, '');
  assert.deepEqual(await page.done, { saved: false, uninstalled: false });
});

test('the sample opens separately in the chosen language, keeping the setup form', async () => {
  const read = (file) => fs.readFileSync(new URL('../setup-ui/' + file, import.meta.url), 'utf8');
  const html = read('index.html');
  assert.ok(html.includes('id="sample"') && html.indexOf('id="sample"') < html.indexOf('id="key"'));
  const nodes = { key: { value: 'unfinished' } };
  const document = {
    documentElement: {}, addEventListener() {}, head: { append() {} }, body: { append() {} },
    createElement() { return { setAttribute() {} }; },
    getElementById(name) { return nodes[name] ??= {}; },
  };
  for (const lang of ['en', 'zh']) {
    let destination = null;
    const page = { document, location: { replace(url) { destination = url; } } };
    const visit = vm.runInNewContext(`${read('setup.js')}
      state = {};
      api = ask;
      visitSample`, {
      document, history: { replaceState() {} }, location: { hash: '' },
      navigator: { language: lang },
      URLSearchParams, window: { open: () => page },
      async ask(route, body) {
        assert.equal(route, '/api/sample');
        assert.deepEqual(Object.keys(body), []);
        return { url: 'preview' };
      },
    });
    await visit();
    assert.equal(destination, 'preview&from=setup&lang=' + lang);
    assert.equal(page.opener, null);
    assert.equal(nodes.key.value, 'unfinished');
    assert.equal(nodes.sample.disabled, false);
  }
});
