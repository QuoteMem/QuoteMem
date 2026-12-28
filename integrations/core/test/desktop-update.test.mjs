import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { desktopUpdate } from '../desktop-update.mjs';
import { removeReleases } from '../release.mjs';

const from = '0.6.9';
const to = '0.7.0';
const settingsName = 'QuoteMem Settings.app';
const here = path.dirname(fileURLToPath(import.meta.url));
const load = (file) => JSON.parse(fs.readFileSync(file, 'utf8'));

function put(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  fs.writeFileSync(file, text);
}

function paths(app, mac) {
  const root = mac ? path.join(app, 'Contents/Resources') : app;
  return {
    root, python: path.join(root, mac ? 'python/bin/python3' : 'python/python.exe'),
    node: path.join(root, mac ? 'node/bin/node' : 'node/node.exe'),
    cli: path.join(root, 'app/integrations/cli/quotemem.mjs'),
  };
}

function writeApp(app, mac, version) {
  const runtime = paths(app, mac);
  for (const file of [runtime.python, runtime.node, runtime.cli]) put(file, version);
  put(path.join(runtime.root, 'bundle.json'), JSON.stringify({
    name: 'quotemem', version, format: 1, platform: mac ? 'macos-arm64' : 'windows-x64',
  }));
  if (mac) {
    for (const [file, suffix] of [[app, ''], [path.join(path.dirname(app), settingsName),
      '.settings']]) {
      put(path.join(file, 'Contents/Info.plist'),
        '<key>CFBundleIdentifier</key><string>io.github.quotemem' + suffix + '</string>');
      put(path.join(file, 'version'), version);
    }
  } else {
    put(path.join(app, 'QuoteMem.exe'), version);
    put(path.join(app, 'files.json'), '{}');
  }
}

function fixture(root, mac, stop = '') {
  const dir = path.join(root, 'home/.quotemem');
  const dataDir = path.join(root, 'private');
  const app = path.join(root, mac ? 'My Copy.app' : 'Renamed folder');
  const runtime = paths(app, mac);
  const context = { dir, dataDir, env: {}, runtime, from, to, packageDir: path.join(dir, to) };
  const journal = () => path.join(dir, fs.readdirSync(dir).find((p) => p.startsWith('desktop-')));
  const check = (version) => {
    assert.equal(fs.readFileSync(runtime.python, 'utf8'), version);
    assert.equal(fs.readFileSync(path.join(dataDir, 'kept'), 'utf8'), 'personal');
    assert.equal(fs.readFileSync(path.join(dir, 'login'), 'utf8'), app);
    if (mac) assert.equal(fs.readFileSync(path.join(root, settingsName, 'version'), 'utf8'),
      version);
  };
  let count = 0;
  const crash = (point) => { if (point === stop) process.exit(73); };
  const system = {
    platform: mac ? 'darwin' : 'win32',
    probe(tx) { tx.state.plain = !mac; },
    stage(action, { next, pairs, work, local, state }, ...args) {
      assert.equal(local, path.join(dir, state.name));
      assert.equal(work, path.join(root, state.name));
      assert.ok(fs.statSync(local).isDirectory());
      assert.ok(!fs.existsSync(path.join(work, 'cache')));
      if (action === 'prepare') {
        fs.rmSync(next, { force: true, recursive: true });
        writeApp(pairs[0][1], mac, to);
        crash('stage');
      } else if (action === 'verify' && mac) {
        const [settings] = args;
        assert.equal(fs.readFileSync(path.join(settings, 'version'), 'utf8'), to);
      } else if (action === 'retire') {
        assert.ok(!mac);
        assert.deepEqual(args, [app, fs.realpathSync(dataDir), state.retiring]);
        crash('preserving');
        fs.rmSync(pairs[0][1], { recursive: true });
        crash('removed');
      }
      return 'ok';
    },
    swap(live, candidate) {
      const kept = path.join(path.dirname(candidate), 'kept');
      count++;
      crash('before' + count);
      fs.renameSync(live, kept);
      if (!mac) crash('gap');
      fs.renameSync(candidate, live);
      if (!mac) crash('placed');
      fs.renameSync(kept, candidate);
      crash('after' + count);
    },
  };
  const run = (action) => desktopUpdate(action, context, system);
  return { dir, app, runtime, dataDir, context, run, journal, check, system };
}

function setup(t, mac) {
  // The temporary folder can be a link or a short Windows name. An app there is refused.
  const root = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'desktop-')));
  t.after(() => fs.rmSync(root, { force: true, recursive: true }));
  const inst = fixture(root, mac);
  writeApp(inst.app, mac, from);
  put(path.join(inst.dir, 'login'), inst.app);
  put(path.join(inst.dataDir, 'kept'), 'personal');
  return { ...inst, root };
}

function interrupt(root, mac, action, at) {
  const child = spawnSync(process.execPath, [
    fileURLToPath(import.meta.url), '--interrupt', root, String(mac), action, at,
  ], { encoding: 'utf8', timeout: 60_000 });
  assert.equal(child.status, 73, child.stderr);
}

if (process.argv[2] === '--interrupt') {
  const [, , , root, mac, action, at] = process.argv;
  await fixture(root, mac === 'true', at).run(action);
  process.exit(1);
}

for (const mac of [true, false]) {
  const name = mac ? 'macOS' : 'Windows';
  test(name + ' interrupted preparation, replay, commit and cleanup', async (t) => {
    const { root, dir, run, runtime, journal, check } = setup(t, mac);
    interrupt(root, mac, 'prepare', 'stage');
    check(from);
    const { python } = await run('prepare');
    assert.equal(fs.readFileSync(python, 'utf8'), to);
    assert.equal((await run('prepare')).python, python);
    const saved = journal();
    const state = load(saved);
    assert.deepEqual(await run('exchange'), runtime);
    assert.deepEqual(await run('exchange'), runtime);
    check(to);
    // Interruption after the forward-only marker, during deletion of the kept app.
    put(saved, JSON.stringify({ ...state, retiring: 'old' }));
    const work = path.join(root, state.name);
    fs.rmSync(path.join(work, 'next', mac ? 'QuoteMem.app' : 'QuoteMem'), { recursive: true });
    await assert.rejects(run('restore'));
    await run('cleanup');
    await run('cleanup');
    assert.ok(!fs.existsSync(work) && !fs.existsSync(saved));
    assert.ok(!fs.existsSync(path.join(dir, state.name)));
    check(to);
  });

  for (const action of ['exchange', 'restore']) {
    const points = mac ? ['before1', 'after1', 'before2', 'after2']
      : ['before1', 'gap', 'placed', 'after1'];
    for (const at of points) {
      test([name, action, 'crash', at].join(' '), async (t) => {
        const { root, app, check, run, journal } = setup(t, mac);
        await run('prepare');
        const work = path.join(root, load(journal()).name);
        if (action === 'restore') await run('exchange');
        interrupt(root, mac, action, at);
        assert.equal(fs.existsSync(app), at !== 'gap');
        await run(action);
        check(action === 'exchange' ? to : from);
        await run('restore');
        await run('restore');
        check(from);
        assert.ok(!fs.existsSync(work));
      });
    }
  }
}

for (const marker of ['QuoteMem.exe', 'files.json']) {
  test('Windows needs its own ' + marker + ' before either move', async (t) => {
    const { app, root, run, check } = setup(t, false);
    const file = path.join(app, marker);
    fs.unlinkSync(file);
    await assert.rejects(run('prepare'), { code: 'permission' });
    put(file, 'owned');
    await run('prepare');
    fs.unlinkSync(file);
    fs.symlinkSync(path.join(root, 'private'), file, 'junction');
    await assert.rejects(run('exchange'), { code: 'permission' });
    check(from);
  });
}

test('a Windows runtime cannot pass through an internal junction', async (t) => {
  const { app, root, run } = setup(t, false);
  const node = path.join(app, 'node');
  const other = path.join(root, 'elsewhere');
  fs.renameSync(node, other);
  fs.symlinkSync(other, node, 'junction');
  await assert.rejects(run('prepare'), { code: 'permission' });
  assert.equal(fs.readFileSync(path.join(other, 'node.exe'), 'utf8'), from);
});

for (const mac of [true, false]) {
  test((mac ? 'Mac' : 'Windows') + ' rollback returns the exact damaged folder', async (t) => {
    const { app, root, run, check } = setup(t, mac);
    const original = fs.statSync(app).ino;
    const note = path.join(app, 'note');
    const altered = path.join(app, 'changed');
    put(note, 'mine');
    put(altered, 'edited');
    if (mac) put(path.join(root, settingsName, 'custom icon'), 'old');
    await run('prepare');
    await run('exchange');
    check(to);
    assert.ok(!fs.existsSync(note));
    await run('restore');
    check(from);
    assert.equal(fs.statSync(app).ino, original);
    assert.equal(fs.readFileSync(note, 'utf8'), 'mine');
    assert.equal(fs.readFileSync(altered, 'utf8'), 'edited');
    if (mac) assert.ok(fs.existsSync(path.join(root, settingsName, 'custom icon')));
  });
}

for (const at of ['preserving', 'removed']) {
  test('cleanup resumes after interruption while ' + at, async (t) => {
    const { root, run, journal, check } = setup(t, false);
    await run('prepare');
    await run('exchange');
    const saved = journal();
    interrupt(root, false, 'cleanup', at);
    assert.equal(load(saved).retiring, 'old');
    await run('cleanup');
    check(to);
    assert.ok(!fs.existsSync(saved));
  });
}

for (const action of ['cleanup', 'restore']) {
  test(action + ' can retry a locked retired tree without another swap', async (t) => {
    const { system, run, journal, check } = setup(t, false);
    const stage = system.stage;
    await run('prepare');
    await run('exchange');
    const saved = journal();
    system.stage = (command) => {
      assert.equal(command, 'retire');
      throw Object.assign(new Error(), { code: 'permission' });
    };
    for (let attempt = 0; attempt < 2; attempt++) {
      if (action === 'cleanup') {
        await assert.rejects(run(action), { code: 'busy' });
        check(to);
      } else {
        await run(action);
        check(from);
      }
      assert.ok(fs.existsSync(saved));
    }
    system.stage = stage;
    await run(action);
    assert.ok(!fs.existsSync(saved));
  });
}

test('both Mac programs retain their own access in a group-writable folder', async (t) => {
  if (process.platform === 'win32') return t.skip('POSIX modes');
  const { app, root, run, check, dir, journal } = setup(t, true);
  const settings = path.join(root, settingsName);
  fs.chmodSync(root, 0o775);
  fs.chmodSync(app, 0o775);
  fs.chmodSync(settings, 0o750);
  await run('prepare');
  const local = path.join(dir, load(journal()).name);
  assert.equal(fs.statSync(local).mode & 0o777, 0o700);
  await run('exchange');
  check(to);
  assert.equal(fs.statSync(app).mode & 0o777, 0o775);
  assert.equal(fs.statSync(settings).mode & 0o777, 0o750);
  await run('cleanup');
  assert.ok(!fs.existsSync(local));
});

test('App Management can deny the second move and still restore Settings', async (t) => {
  const { app, run, system, check } = setup(t, true);
  await run('prepare');
  const swap = system.swap;
  system.swap = (live, candidate) => {
    if (live === app) throw Object.assign(new Error(), { code: 'EPERM' });
    swap(live, candidate);
  };
  await assert.rejects(run('exchange'), { code: 'permission' });
  await run('restore');
  check(from);
});

test('a replaced private cache cannot redirect cleanup', async (t) => {
  const { dir, run, journal, check } = setup(t, false);
  await run('prepare');
  await run('exchange');
  const local = path.join(dir, load(journal()).name);
  fs.renameSync(local, local + '-original');
  put(path.join(local, 'unrelated'), 'untouched');
  await assert.rejects(run('cleanup'), { code: 'permission' });
  assert.ok(fs.existsSync(path.join(local, 'unrelated')));
  check(to);
});

test('cleanup can resume after either transaction folder disappears', async (t) => {
  const { dir, root, run, journal, check } = setup(t, false);
  await run('prepare');
  await run('exchange');
  const saved = journal();
  const state = load(saved);
  put(saved, JSON.stringify({ ...state, retiring: 'old' }));
  fs.rmSync(path.join(root, state.name), { recursive: true });
  fs.rmSync(path.join(dir, state.name), { recursive: true });
  await run('cleanup');
  assert.ok(!fs.existsSync(saved));
  check(to);
});

test('a held file defers exchange and a changed directory is never deleted', async (t) => {
  const { app, root, journal, check, run, system } = setup(t, false);
  await run('prepare');
  const swap = system.swap;
  let calls = 0;
  system.swap = (...args) => {
    if (++calls === 1) throw Object.assign(new Error(), { code: 'busy' });
    swap(...args);
  };
  await run('exchange');
  assert.equal(calls, 2);
  check(to);
  const old = path.join(root, load(journal()).name, 'next/QuoteMem');
  fs.renameSync(old, old + '-original');
  put(path.join(old, 'not ours'), 'leave');
  for (const action of ['cleanup', 'restore']) {
    await assert.rejects(run(action), { code: 'permission' });
  }
  assert.ok(fs.existsSync(path.join(old, 'not ours')) && fs.existsSync(app));
});

test('a new target can replace a staged but inactive one', async (t) => {
  const { run, context, journal, root, check } = setup(t, false);
  await run('prepare');
  const old = path.join(root, load(journal()).name);
  context.to = '3.0.0';
  await assert.rejects(run('prepare'), { code: 'package' });
  assert.ok(!fs.existsSync(old));
  check(from);
});

test('installation and data must be separate, including a linked data folder', async (t) => {
  const { context, root, app, run, check } = setup(t, true);
  context.dataDir = path.join(app, 'memories');
  await assert.rejects(run('prepare'), { code: 'permission' });
  context.dataDir = path.join(root, 'alias');
  fs.symlinkSync(app, context.dataDir, 'junction');
  await assert.rejects(run('prepare'), { code: 'permission' });
  check(from);
});

test('temporary folders, mismatched runtimes and disk limits', async (t) => {
  const { context, runtime, system, run, check, app } = setup(t, false);
  context.env.TEMP = path.dirname(app);
  await assert.rejects(run('prepare'), { code: 'permission' });
  delete context.env.TEMP;
  context.runtime = { ...runtime, node: runtime.python };
  await assert.rejects(run('prepare'), { code: 'permission' });
  context.runtime = runtime;
  system.probe = () => { throw Object.assign(new Error('private text'), { code: 'ENOSPC' }); };
  await assert.rejects(run('prepare'), { code: 'disk', message: 'disk' });
  check(from);
});

test('a changed candidate is rejected before exchanging the live app', async (t) => {
  const { check, run, system } = setup(t, false);
  await run('prepare');
  const stage = system.stage;
  system.stage = (action, ...args) => action === 'verify' ? 'different' : stage(action, ...args);
  await assert.rejects(run('exchange'), { code: 'package' });
  await run('restore');
  check(from);
});

test('the worker runs outside the bundle and reuses only exact copies', async (t) => {
  const { dir, runtime, root } = setup(t, false);
  const core = path.join(root, 'core');
  fs.mkdirSync(core);
  for (const name of ['desktop-update.mjs', 'proc.mjs', 'files.mjs', 'lock.mjs']) {
    fs.copyFileSync(path.join(here, '..', name), path.join(core, name));
  }
  put(path.join(core, 'update.mjs'), 'export default true;');
  fs.mkdirSync(path.join(core, 'notes.json'));
  fs.symlinkSync(dir, path.join(core, 'links.mjs'), 'junction');
  const { outsideApp } = await import(pathToFileURL(path.join(core, 'desktop-update.mjs')));
  const first = await outsideApp({ dir, runtime });
  assert.ok(first.node.startsWith(dir) && first.script.startsWith(dir));
  assert.ok(!fs.existsSync(path.join(path.dirname(first.script), 'links.mjs')));
  assert.deepEqual(await outsideApp({ dir, runtime }), first);
  fs.writeFileSync(first.script, 'changed');
  await assert.rejects(outsideApp({ dir, runtime }), { code: 'permission' });
});

test('worker collection leaves active copies and unknown folders alone', async (t) => {
  const { dir, runtime, root } = setup(t, false);
  const core = path.join(root, 'worker-core');
  fs.mkdirSync(core);
  for (const file of ['desktop-update.mjs', 'proc.mjs', 'files.mjs', 'lock.mjs']) {
    fs.copyFileSync(path.join(here, '..', file), path.join(core, file));
  }
  const entry = path.join(core, 'update.mjs');
  put(entry, 'export default 1;');
  const { outsideApp } = await import(pathToFileURL(path.join(core, 'desktop-update.mjs')));
  const detached = () => outsideApp({ dir, runtime });
  const old = await detached();
  put(entry, 'export default 2;');
  const current = await detached();
  assert.ok(fs.existsSync(old.script));
  fs.utimesSync(old.node, 1, 1);
  const unrelated = path.join(dir, '.desktop-worker-' + 'a'.repeat(64), 'node.exe');
  put(unrelated, 'unrelated');
  fs.utimesSync(unrelated, 1, 1);
  assert.deepEqual(await detached(), current);
  assert.ok(!fs.existsSync(old.node) && fs.existsSync(unrelated));
  put(path.join(dir, 'update.json'), '{}');
  await removeReleases(dir);
  assert.ok(!fs.existsSync(current.node) && fs.existsSync(unrelated));
});

test('Windows archive preview and Mac disk images can never update', async (t) => {
  const { context, system, run, check } = setup(t, true);
  context.runtime = paths('/Volumes/QuoteMem/QuoteMem.app', true);
  await assert.rejects(run('prepare'), { code: 'permission' });
  context.runtime = paths('/private/AppTranslocation/token/QuoteMem.app', true);
  await assert.rejects(run('prepare'), { code: 'permission' });
  system.platform = 'win32';
  context.runtime = paths('/profiles/example/TEMP/zip', false);
  context.env.LOCALAPPDATA = '/profiles/example';
  await assert.rejects(run('prepare'), { code: 'permission' });
  check(from);
});

test('a stale stage that changed after its first probe cannot run', async (t) => {
  const { system, run, check } = setup(t, true);
  await run('prepare');
  system.stage = () => 'bad';
  await assert.rejects(run('prepare'), { code: 'package' });
  check(from);
});

test('superseding a partial download waits for the staging lock', async (t) => {
  const { system, run, context, check, root, journal } = setup(t, true);
  system.stage = (action) => {
    throw Object.assign(new Error(), { code: action === 'discard' ? 'busy' : 'network' });
  };
  await assert.rejects(run('prepare'), { code: 'network' });
  const work = path.join(root, load(journal()).name);
  context.to = '0.7.1';
  await assert.rejects(run('prepare'), { code: 'busy' });
  assert.ok(fs.existsSync(work));
  check(from);
});
