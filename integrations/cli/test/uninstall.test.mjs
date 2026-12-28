#!/usr/bin/env node
// `quotemem uninstall` and the uninstall behind the setup page's button
// (integrations/cli/desktop.mjs): what is found to uninstall, what is
// removed and what is kept, when the apps go to the Trash, and the exits.
// The Mac is played on any system: a temp folder holds QuoteMem.app and
// QuoteMem Settings.app (their real Info.plist templates), and the HOME of
// this process is a temp folder named with a space and CJK characters. The
// service stop, the Trash and Finder are stubs; osascript never runs.
//
//   node --test integrations/cli/test/uninstall.test.mjs
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  DOWN_URL, HANG_MS, ended, memoryLog, stopChild, tempDir, testSettings, waitFor,
} from '../../core/test/helpers.mjs';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const MACOS = path.join(REPO, 'packaging', 'macos');
const root = tempDir('qm-uninstall-');
delete process.env.QUOTEMEM_LAUNCHER;
delete process.env.WORKBUDDY_CONFIG_DIR;
delete process.env.CODEBUDDY_CONFIG_DIR;
delete process.env.XDG_CONFIG_HOME;
delete process.env.XDG_DATA_HOME;
delete process.env.QUOTEMEM_DATA_DIR;

const desktop = await import('../desktop.mjs');
const { ensureService, resetAutostartMemo } = await import('../../core/autostart.mjs');
const { DiskQueue, buildJobs } = await import('../../core/index.mjs');
const { install } = await import('../install.mjs');
const { stopSucceeded } = await import('../service.mjs');

let seq = 0;
/** A fresh HOME (this process's too: the app entries follow it) and a Mac app layout. */
function fresh({ settings = true } = {}) {
  seq += 1;
  const home = path.join(root, `用户 ${seq}`);
  fs.mkdirSync(home, { recursive: true });
  for (const name of ['HOME', 'USERPROFILE']) process.env[name] = home;
  const env = { HOME: home, PATH: process.env.PATH };
  const apps = path.join(root, `Apps ${seq}`);
  const app = makeApp(apps, 'QuoteMem.app', 'Info.plist');
  if (settings) makeApp(apps, 'QuoteMem Settings.app', 'Settings.plist');
  const launcher = path.join(app, 'Contents', 'MacOS', 'QuoteMem');
  const python = path.join(app, 'Contents', 'Resources', 'python', 'bin', 'python3');
  const node = path.join(app, 'Contents', 'Resources', 'node', 'bin', 'node');
  fs.mkdirSync(path.dirname(node), { recursive: true });
  fs.writeFileSync(node, '#!/bin/sh\n', { mode: 0o755 });
  return { home, env, apps, app, launcher, python, node, target: desktop.uninstallTarget({ env, platform: 'darwin', launcher, node }) };
}

function makeApp(folder, name, plist) {
  const app = path.join(folder, name);
  const contents = path.join(app, 'Contents');
  fs.mkdirSync(path.join(contents, 'MacOS'), { recursive: true });
  fs.copyFileSync(path.join(MACOS, plist), path.join(contents, 'Info.plist'));
  fs.writeFileSync(path.join(contents, 'MacOS', name.replace(/\.app$/, '')), '#!/bin/sh\n', { mode: 0o755 });
  const python = path.join(contents, 'Resources', 'python', 'bin', 'python3');
  fs.mkdirSync(path.dirname(python), { recursive: true });
  fs.writeFileSync(python, '#!/bin/sh\n', { mode: 0o755 });
  return app;
}

/** The stubs, recording their calls. */
function stubs({ stop = { stopped: true, message: 'stopped the memory service (pid 4242)' }, failTrash = [] } = {}) {
  const calls = { stop: 0, trash: [], reveal: [] };
  return {
    calls,
    stop: async () => { calls.stop += 1; return stop; },
    trash: (files) => {
      calls.trash.push(files);
      return files.map((file) => {
        if (failTrash.includes(file)) return { file, ok: false, why: 'not permitted' };
        if (fs.existsSync(file)) fs.renameSync(file, file + '.trashed');
        return { file, ok: true };
      });
    },
    reveal: (files) => { calls.reveal.push(files); },
  };
}

const writeJson = (file, value) => {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  fs.writeFileSync(file, `${JSON.stringify(value)}\n`, { mode: 0o600 });
};
const runtimeFile = (home) => path.join(home, '.quotemem', 'runtime.json');

test('desktop uninstall fences plugin starts before stopping the service', async () => {
  const mac = fresh();
  const dir = path.dirname(runtimeFile(mac.home));
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, 'service.env'), 'QUOTEMEM_CHAT_API_KEY=stub\n', { mode: 0o600 });
  resetAutostartMemo();
  const pluginStart = () => ensureService({
    url: 'http://127.0.0.1:24811', localService: { dir, enabled: true, host: '127.0.0.1', port: 24811 },
  }, { env: { ...mac.env, PATH: mac.home }, spawnFn: () => assert.fail('no process may start during uninstall') });
  const s = stubs();
  const report = await desktop.uninstallDesktop(mac.target, { env: mac.env, ...s, stop: async () => {
    assert.equal(pluginStart().state, 'paused', 'a plugin cannot start the service while uninstall stops it');
    return s.stop();
  } });
  assert.equal(report.code, 0);
  assert.equal(pluginStart().state, 'paused', 'installed hooks stay unable to start the removed copy');
});

test('uninstall identifies a worker that will not stop and succeeds after it closes', async () => {
  const mac = fresh();
  const ready = path.join(mac.home, 'worker-ready');
  const source = `import { watchWorker, lifecycleDir } from ${JSON.stringify(new URL('../../core/lifecycle.mjs', import.meta.url).href)};
    import fs from 'node:fs';
    watchWorker(lifecycleDir(), { program: 'Codex background worker' }, () => {});
    fs.writeFileSync(${JSON.stringify(ready)}, 'yes');
    setInterval(() => {}, 1000);`;
  const child = spawn(process.execPath, ['--input-type=module', '-e', source], { env: process.env, stdio: 'ignore' });
  try {
    await waitFor(() => fs.existsSync(ready), 5000, 'registered worker');
    const s = stubs();
    let stopDeadline;
    const report = await desktop.uninstallDesktop(mac.target, { env: mac.env, ...s, waitMs: 250, stop: (_env, { deadline }) => {
      stopDeadline = deadline;
      return s.stop();
    } });
    assert.ok(stopDeadline <= performance.now(), 'the service stop inherits the deadline spent waiting for the worker');
    assert.equal(report.code, 1);
    assert.match(desktop.uninstallSummary(report), /Codex background worker \(PID \d+\) did not stop.*Close the named program/);
    assert.deepEqual(s.calls.trash, []);
    assert.equal(s.calls.stop, 1, 'the service is stopped even when the worker is still closing');
    assert.equal(ended(child), false, 'uninstall does not force-close the host');
    stopChild(child);
    await waitFor(() => ended(child), 5000, 'the test worker to exit');
    // A successful retry includes both Windows process scans.
    const retry = await desktop.uninstallDesktop(mac.target, { env: mac.env, ...s });
    assert.equal(retry.code, 0);
    assert.equal(s.calls.trash.length, 1);
  } finally {
    stopChild(child);
  }
});

test('the shipped Codex flusher exits on uninstall with an unsent turn still saved', async () => {
  const mac = fresh();
  const settings = await testSettings(DOWN_URL, path.join(mac.home, 'codex-state'));
  const queue = new DiskQueue(settings, memoryLog());
  const [job] = buildJobs(settings, 'codex:uninstall', 1, 1, [{ role: 'user', content: 'A turn kept on disk', timestamp: 1 }]);
  job.nextAt = Date.now() + 60_000;
  queue.enqueue([job]);
  const epoch = randomUUID();
  queue.noteCaptureLoss(epoch);
  queue.trimStoppedCapture(epoch);
  const retention = path.join(queue.ownerDir, 'capture-retention.lock');
  assert.equal(fs.existsSync(retention), false);
  const initial = queue.entries().map((entry) => fs.readFileSync(entry.file, 'utf8'));
  assert.equal(initial.length, 1);
  const child = spawn(process.execPath, [fileURLToPath(new URL('../../codex/core/flusher.mjs', import.meta.url))], {
    env: { ...process.env, QUOTEMEM_FLUSHER_SETTINGS: JSON.stringify(settings), QUOTEMEM_TOKEN: settings.token }, stdio: 'ignore',
  });
  try {
    await waitFor(() => queue.flusherRunning() || ended(child), HANG_MS, 'the Codex flusher');
    assert.ok(queue.flusherRunning(), 'the shipped worker acquired its queue before uninstall');
    const s = stubs();
    // Worker shutdown and both Windows process scans share the normal uninstall deadline.
    const report = await desktop.uninstallDesktop(mac.target, {
      env: mac.env, ...s,
      stop: async () => {
        assert.equal(ended(child), true, 'the worker has exited before service stop');
        return s.stop();
      },
    });
    assert.equal(report.code, 0, desktop.uninstallLines(report).join('\n'));
    assert.deepEqual(queue.entries().map((entry) => fs.readFileSync(entry.file, 'utf8')), initial);
    assert.equal(queue.captureLoss(), epoch);
    assert.equal(fs.existsSync(retention), false);
    const dir = path.dirname(runtimeFile(mac.home));
    const state = JSON.parse(fs.readFileSync(path.join(dir, 'lifecycle.json'), 'utf8'));
    assert.equal(state.uninstalled, true);
    assert.equal(state.paused, true);
    assert.equal(fs.existsSync(path.join(dir, 'lifecycle.lock')), false);
    assert.equal(queue.startFlusher({ env: process.env }), false, 'the next hook cannot start a worker');
  } finally {
    stopChild(child);
  }
});

test('uninstallTarget: only a desktop app that is QuoteMem\'s and stays where it is', () => {
  const mac = fresh();
  assert.deepEqual(mac.target, {
    platform: 'darwin', app: mac.app, settings: path.join(mac.apps, 'QuoteMem Settings.app'), launcher: mac.launcher, node: mac.node,
  });
  assert.equal(desktop.uninstallTarget({ env: mac.env, platform: 'darwin', launcher: null, node: mac.node }), null, 'npm or uvx: no app');
  assert.equal(desktop.uninstallTarget({ env: mac.env, platform: 'linux', launcher: mac.launcher, node: mac.node }), null);
  for (const moved of ['/Volumes/QuoteMem/QuoteMem.app/Contents/MacOS/QuoteMem', '/private/var/folders/x/AppTranslocation/1/d/QuoteMem.app/Contents/MacOS/QuoteMem']) {
    assert.equal(desktop.uninstallTarget({ env: mac.env, platform: 'darwin', launcher: moved, node: moved.replace('MacOS/QuoteMem', 'Resources/node/bin/node') }), null, moved);
  }
  // Another Node (the npm package's, with QUOTEMEM_LAUNCHER naming the app) wrote other entries:
  // the app is not uninstalled from it.
  assert.equal(desktop.uninstallTarget({ env: mac.env, platform: 'darwin', launcher: mac.launcher, node: process.execPath }), null);

  // Another bundle id: never trashed. A Settings app of another id is not QuoteMem Settings.
  const other = fresh();
  fs.writeFileSync(path.join(other.app, 'Contents', 'Info.plist'), fs.readFileSync(path.join(MACOS, 'Info.plist'), 'utf8').replace('<string>io.github.quotemem</string>', '<string>com.example.other</string>'));
  assert.equal(desktop.uninstallTarget({ env: other.env, platform: 'darwin', launcher: other.launcher, node: other.node }), null);
  const noSettings = fresh({ settings: false });
  assert.equal(noSettings.target.settings, null);
  makeApp(noSettings.apps, 'QuoteMem Settings.app', 'Info.plist');
  assert.equal(desktop.uninstallTarget({ env: noSettings.env, platform: 'darwin', launcher: noSettings.launcher, node: noSettings.node }).settings, null);

  // Windows: the folder of QuoteMem.exe, only with Uninstall QuoteMem.exe in it.
  const folder = path.join(root, 'win QuoteMem');
  fs.mkdirSync(folder, { recursive: true });
  const exe = path.join(folder, 'QuoteMem.exe');
  fs.writeFileSync(exe, '');
  assert.equal(desktop.uninstallTarget({ env: {}, platform: 'win32', launcher: exe }), null);
  fs.writeFileSync(path.join(folder, desktop.UNINSTALLER), '');
  assert.deepEqual(desktop.uninstallTarget({ env: {}, platform: 'win32', launcher: exe }), {
    platform: 'win32', folder, uninstaller: path.join(folder, desktop.UNINSTALLER),
  });
});

test('uninstallDesktop: takes out sign-in, the apps, the service and its record, then trashes both apps; memories and settings stay', async () => {
  const mac = fresh();
  const replay = path.join(mac.home, '.quotemem', 'forgotten', '0123456789abcdef.json');
  writeJson(replay, { items: [] });
  const downloads = path.join(mac.home, '.quotemem', 'releases');
  writeJson(path.join(downloads, '1.0.0', 'package.json'), { name: 'quotemem' });
  const ranges = path.join(mac.home, '.quotemem', 'history-ranges.json');
  const waitingRanges = path.join(mac.home, '.quotemem', 'history-ranges.d', '000000000000001-1-000000001-aabbccddeeff.json');
  writeJson(ranges, { v: 1, users: {} });
  writeJson(waitingRanges, { v: 1 });
  const workbuddy = path.join(mac.home, '.workbuddy');
  fs.mkdirSync(workbuddy, { recursive: true });
  fs.writeFileSync(path.join(workbuddy, 'mcp.json'), JSON.stringify({ mcpServers: { other: { command: 'x' } } }));
  assert.equal(install('workbuddy', { write: true, node: mac.node, args: { rule: true } }).ok, true);
  assert.ok(fs.existsSync(path.join(workbuddy, 'rules', 'quotemem.md')));
  assert.equal(desktop.setAutostart(true, { env: mac.env, platform: 'darwin', launcher: mac.launcher }).ok, true);
  writeJson(runtimeFile(mac.home), { release: 'x', python: mac.python });
  const kept = {
    [path.join(mac.home, '.quotemem', 'service.env')]: 'QUOTEMEM_CHAT_MODEL=m\n',
    [path.join(mac.home, '.quotemem', 'launch.log')]: 'log\n',
    [path.join(mac.home, '.local', 'share', 'quotemem', 'workspace', 'memory.db')]: 'data',
  };
  for (const [file, text] of Object.entries(kept)) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
  }

  const s = stubs();
  const report = await desktop.uninstallDesktop(mac.target, { env: mac.env, ...s });
  assert.equal(report.code, desktop.UNINSTALLED);
  assert.deepEqual(report.steps.map((item) => [item.step, item.ok, item.kept]), [
    ['autostart', true, null], ['apps', true, null], ['service', true, null], ['runtime', true, null],
  ]);
  assert.ok(!fs.existsSync(replay), 'local forget replay was removed');
  assert.ok(!fs.existsSync(downloads), 'downloaded releases were removed');
  assert.ok(!fs.existsSync(ranges) && !fs.existsSync(path.dirname(waitingRanges)), 'the kept ranges of old chat messages were removed');
  assert.ok(!fs.existsSync(desktop.agentFile(mac.env, 'darwin')), 'the LaunchAgent is gone');
  assert.deepEqual(Object.keys(JSON.parse(fs.readFileSync(path.join(workbuddy, 'mcp.json'), 'utf8')).mcpServers), ['other']);
  assert.ok(!fs.existsSync(path.join(workbuddy, 'rules', 'quotemem.md')), 'the WorkBuddy rule is gone');
  assert.equal(s.calls.stop, 1);
  assert.ok(!fs.existsSync(runtimeFile(mac.home)), 'no plugin starts the service from the Trash');
  assert.deepEqual(s.calls.trash, [[mac.target.settings, mac.app]], 'QuoteMem Settings first, then QuoteMem');
  assert.deepEqual(s.calls.reveal, []);
  assert.deepEqual([report.trashed, report.left, report.notes], [[mac.target.settings, mac.app], [], []]);
  for (const [file, text] of Object.entries(kept)) assert.equal(fs.readFileSync(file, 'utf8'), text, file);
  assert.equal(report.settingsDir, path.join(mac.home, '.quotemem'));
  assert.equal(report.dataDir, path.join(mac.home, '.local', 'share', 'quotemem'));
  assert.match(desktop.uninstallLines(report).join('\n'), /Moved to the Trash: .*QuoteMem\.app\n.*memories and settings stay in /s);
});

test('uninstallDesktop: the sign-in item and the service of another QuoteMem copy that still exists are kept', async () => {
  const mac = fresh();
  const other = fresh();
  process.env.HOME = mac.home;
  process.env.USERPROFILE = mac.home;
  desktop.setAutostart(true, { env: mac.env, platform: 'darwin', launcher: other.launcher });
  writeJson(runtimeFile(mac.home), { release: 'x', python: other.python });
  const s = stubs({ stop: { stopped: false, kept: other.python, message: 'The other service keeps running.' } });
  const report = await desktop.uninstallDesktop(mac.target, { env: mac.env, ...s });
  assert.equal(report.code, 0);
  assert.deepEqual(report.steps.map((item) => [item.step, item.ok, item.kept]), [
    ['autostart', true, other.launcher], ['apps', true, null], ['service', true, other.python],
  ]);
  assert.equal(s.calls.stop, 1, 'service ownership is checked independently of runtime.json');
  // The dialog of `QuoteMem --remove` says what was kept, not that the service stopped.
  const summary = desktop.uninstallSummary(report);
  assert.doesNotMatch(summary, /记忆服务已停止|memory service is stopped|out of sign-in/);
  assert.ok(summary.includes(`The start at sign-in runs another QuoteMem (${other.launcher}); it is kept.`), summary);
  assert.ok(summary.includes(`The memory service runs from another QuoteMem (${other.python}) and keeps running.`), summary);
  assert.ok(summary.includes(`登录时启动的是另一个 QuoteMem（${other.launcher}），保持不变。`), summary);
  assert.ok(summary.includes(`记忆服务由另一个 QuoteMem（${other.python}）运行，仍在运行。`), summary);
  assert.ok(fs.existsSync(desktop.agentFile(mac.env, 'darwin')));
  assert.ok(fs.existsSync(runtimeFile(mac.home)), 'the record names the other copy');

  // The sign-in entry is removed when its launcher is gone.
  fs.rmSync(other.apps, { recursive: true });
  const again = stubs();
  const gone = await desktop.uninstallDesktop(mac.target, { env: mac.env, ...again });
  assert.deepEqual(gone.steps.map((item) => [item.step, item.kept]), [['autostart', null], ['apps', null], ['service', null]]);
  assert.equal(again.calls.stop, 1);
  assert.ok(!fs.existsSync(desktop.agentFile(mac.env, 'darwin')));
});

test('uninstallDesktop: a failed step still tries the others and moves nothing to the Trash', async () => {
  const mac = fresh();
  desktop.setAutostart(true, { env: mac.env, platform: 'darwin', launcher: mac.launcher });
  writeJson(runtimeFile(mac.home), { release: 'x', python: mac.python });
  const s = stubs({ stop: { stopped: false, message: 'the memory service (pid 7) did not stop' } });
  const report = await desktop.uninstallDesktop(mac.target, { env: mac.env, ...s });
  assert.equal(report.code, 1);
  assert.deepEqual(report.steps.map((item) => [item.step, item.ok]), [['autostart', true], ['apps', true], ['service', false], ['runtime', true]]);
  assert.ok(!fs.existsSync(desktop.agentFile(mac.env, 'darwin')), 'the steps after and before still ran');
  assert.deepEqual([s.calls.trash, s.calls.reveal, report.trashed, report.left], [[], [], [], []]);
  assert.match(desktop.uninstallLines(report).join('\n'), /Not finished: service failed, so nothing was moved to the Trash/);
  assert.match(desktop.uninstallSummary(report), /没能完成卸载（未能修改：记忆服务）.*\n\nQuoteMem could not finish uninstalling \(it could not change: service\)/s);
});

test('the Windows uninstall uses the service owner and leaves a different runtime registered', async () => {
  const mac = fresh();
  const folder = path.join(mac.home, 'Windows copy');
  const launcher = path.join(folder, 'QuoteMem.exe');
  const python = path.join(folder, 'python', 'python.exe');
  const node = path.join(folder, 'node', 'node.exe');
  writeJson(runtimeFile(mac.home), { python: mac.python });
  const registry = { read: () => `"${launcher}" signin`, remove() { removed += 1; } };
  let removed = 0;
  const stop = async (_env, options) => {
    assert.equal(options.runtime, python);
    return { stopped: true, message: 'The memory service stopped.' };
  };
  const report = await desktop.uninstallDesktop({ platform: 'win32', folder, launcher, node }, {
    env: { ...mac.env, USERPROFILE: mac.home }, registry, stop,
    trash: () => assert.fail('Windows removes integrations without moving the folder'),
  });
  assert.equal(report.code, 0);
  assert.equal(removed, 1);
  assert.equal(JSON.parse(fs.readFileSync(runtimeFile(mac.home), 'utf8')).python, mac.python);
});

test('Windows uninstall succeeds with the Run value already absent', { skip: process.platform !== 'win32' }, async () => {
  const mac = fresh();
  const folder = path.join(mac.home, 'Windows copy');
  const registry = desktop.windowsRegistry({ valueName: `QuoteMem-test-${randomUUID()}` });
  const target = {
    platform: 'win32', folder, launcher: path.join(folder, 'QuoteMem.exe'),
    node: path.join(folder, 'node', 'node.exe'),
  };
  const report = await desktop.uninstallDesktop(target, { env: mac.env, registry, ...stubs() });
  assert.equal(report.code, 0, JSON.stringify(report.steps));
  assert.ok(report.steps.find((step) => step.step === 'autostart').ok);
});

test('Windows autostart off succeeds with the Run value already absent', { skip: process.platform !== 'win32' }, () => {
  const registry = desktop.windowsRegistry({ valueName: `QuoteMem-test-${randomUUID()}` });
  const errors = [];
  const code = desktop.cmdAutostart(['off'], {
    platform: 'win32', registry, out: { write() {} }, err: { write: (text) => errors.push(text) },
  });
  assert.equal(code, 0, errors.join(''));
  assert.equal(registry.read(), null);
  registry.remove();
});

test('registry read failures remain visible to status and uninstall', async () => {
  const registry = { read() { throw new Error('The registry denied access'); } };
  const errors = [];
  assert.equal(desktop.cmdAutostart(['status'], {
    platform: 'win32', registry, err: { write: (text) => errors.push(text) },
  }), 1);
  assert.match(errors.join(''), /registry denied access/);
  const mac = fresh();
  const report = await desktop.uninstallDesktop({
    platform: 'win32', folder: mac.home, launcher: path.join(mac.home, 'QuoteMem.exe'), node: mac.node,
  }, { env: mac.env, registry, ...stubs() });
  assert.equal(report.code, 1);
  assert.match(report.steps[0].lines[0], /registry denied access/);
  assert.ok(report.steps.find((step) => step.step === 'service').ok);
});

test('macOS autostart off distinguishes a missing LaunchAgent from an unreadable entry', () => {
  const mac = fresh();
  const options = { env: mac.env, platform: 'darwin', launcher: mac.launcher };
  assert.equal(desktop.setAutostart(false, options).ok, true);
  fs.mkdirSync(desktop.agentFile(mac.env, 'darwin'), { recursive: true });
  const result = desktop.setAutostart(false, options);
  assert.equal(result.ok, false);
  assert.match(result.message, /EISDIR/);
});

test('uninstallDesktop: an app entry that cannot be taken out keeps both apps out of the Trash', async () => {
  // Trashed, the app's Node would still be named by that entry.
  const mac = fresh();
  const workbuddy = path.join(mac.home, '.workbuddy');
  fs.mkdirSync(workbuddy, { recursive: true });
  fs.writeFileSync(path.join(workbuddy, 'mcp.json'), '{}');
  assert.equal(install('workbuddy', { write: true, node: mac.node, args: { rule: false } }).ok, true);
  fs.writeFileSync(path.join(workbuddy, 'mcp.json'), '{"mcpServers": {"quotemem": ');
  const s = stubs();
  const report = await desktop.uninstallDesktop(mac.target, { env: mac.env, ...s });
  assert.equal(report.code, 1);
  assert.deepEqual(report.steps.map((item) => [item.step, item.ok]), [['autostart', true], ['apps', false], ['service', true]]);
  assert.match(report.steps[1].lines.join('\n'), /remove the "quotemem" entry by hand/);
  assert.equal(s.calls.stop, 1, 'the other steps still ran');
  assert.deepEqual([s.calls.trash, s.calls.reveal, report.trashed, report.left], [[], [], [], []]);
  assert.ok(fs.existsSync(mac.app) && fs.existsSync(mac.target.settings));
});

test('uninstallDesktop: an app the move took away counts as moved even when the move reported a failure', async () => {
  // The move failed after moving QuoteMem Settings (or its answer was unreadable): every file is
  // reported failed, but only QuoteMem is still there.
  const mac = fresh();
  const bin = path.join(root, `Trash ${seq}`);
  fs.mkdirSync(bin);
  const calls = { trash: [], reveal: [] };
  const trash = (files) => {
    calls.trash.push(files);
    fs.renameSync(files[0], path.join(bin, path.basename(files[0])));
    return files.map((file) => ({ file, ok: false, why: 'execution error' }));
  };
  const reveal = (files) => { calls.reveal.push(files); };
  const report = await desktop.uninstallDesktop(mac.target, { env: mac.env, stop: stubs().stop, trash, reveal });
  assert.equal(report.code, desktop.APPS_LEFT);
  assert.deepEqual([report.trashed, report.left], [[mac.target.settings], [{ path: mac.app, why: 'execution error' }]]);
  assert.deepEqual(calls.reveal, [[mac.app]], 'Finder is shown only what is still there');

  // Both moved and the answer lost: done, and no Finder window.
  const both = fresh();
  const shown = [];
  const moved = await desktop.uninstallDesktop(both.target, {
    env: both.env,
    stop: stubs().stop,
    trash: (files) => {
      for (const file of files) fs.renameSync(file, path.join(bin, `${seq} ${path.basename(file)}`));
      return [];
    },
    reveal: (files) => { shown.push(files); },
  });
  assert.equal(moved.code, desktop.UNINSTALLED);
  assert.deepEqual([moved.trashed, moved.left, shown], [[both.target.settings, both.app], [], []]);
});

test('uninstallDesktop: an app that cannot be moved stays, Finder shows it, and the exit says so', async (t) => {
  const locked = fresh();
  fs.chmodSync(locked.apps, 0o555);
  t.after(() => fs.chmodSync(locked.apps, 0o755));
  let writable = true;
  try { fs.accessSync(locked.apps, fs.constants.W_OK); } catch { writable = false; }
  if (!writable) {
    const s = stubs();
    const report = await desktop.uninstallDesktop(locked.target, { env: locked.env, ...s });
    assert.equal(report.code, desktop.APPS_LEFT);
    assert.deepEqual(s.calls.trash, [], 'a folder this user cannot change is not tried');
    assert.deepEqual(report.left, [{ path: locked.target.settings, why: 'not-writable' }, { path: locked.app, why: 'not-writable' }]);
    assert.deepEqual(s.calls.reveal, [[locked.target.settings, locked.app]]);
  } else t.diagnostic('running as a user who can write anywhere: the not-writable case is not played');

  const refused = fresh();
  const s = stubs({ failTrash: [refused.app] });
  const report = await desktop.uninstallDesktop(refused.target, { env: refused.env, ...s });
  assert.equal(report.code, desktop.APPS_LEFT);
  assert.deepEqual([report.trashed, report.left], [[refused.target.settings], [{ path: refused.app, why: 'not permitted' }]]);
  assert.deepEqual(s.calls.reveal, [[refused.app]]);

  const alone = fresh({ settings: false });
  const only = stubs();
  const single = await desktop.uninstallDesktop(alone.target, { env: alone.env, ...only });
  assert.equal(single.code, 0);
  assert.deepEqual(only.calls.trash, [[alone.app]]);
  assert.deepEqual(single.notes, ['settings-elsewhere']);
  const [zh, en] = desktop.uninstallSummary(single).split('\n\n');
  assert.ok(zh.startsWith('QuoteMem 已卸载：已从登录项和已连接的应用中移除，记忆服务已停止。已移到废纸篓：QuoteMem。QuoteMem Settings 不在 QuoteMem 旁边'), zh);
  assert.ok(en.startsWith('QuoteMem is uninstalled: it is out of sign-in and the connected apps, and the memory service is stopped. Moved to the Trash: QuoteMem. QuoteMem Settings was not beside QuoteMem'), en);
  assert.ok(en.endsWith(`Your memories and settings stay in ${single.settingsDir} and ${single.dataDir}.`), en);

  // An app left in place: the summary names it, not "uninstalled".
  const refusedSummary = desktop.uninstallSummary(report);
  assert.match(refusedSummary, /^QuoteMem 已从登录项和已连接的应用中移除，记忆服务已停止。已移到废纸篓：QuoteMem Settings。没能移到废纸篓：QuoteMem。Finder 窗口里显示了它/);
  assert.match(refusedSummary, /\n\nQuoteMem is out of sign-in and the connected apps, and the memory service is stopped\. Moved to the Trash: QuoteMem Settings\. Not moved to the Trash: QuoteMem\. A Finder window shows it/);
});

test('trashBundles: NSFileManager through osascript, never Finder; a failed osascript fails every file', () => {
  assert.match(desktop.TRASH_SCRIPT, /trashItemAtURLResultingItemURLError/);
  assert.doesNotMatch(desktop.TRASH_SCRIPT, /Finder|tell application/);
  const files = ['/A/QuoteMem Settings.app', '/A/QuoteMem.app'];
  const runs = [];
  const run = (command, args) => {
    runs.push([command, args]);
    return `${JSON.stringify([{ file: files[0], ok: true }, { file: files[1], ok: false, why: 'denied' }])}\n`;
  };
  assert.deepEqual(desktop.trashBundles(files, { run }), [{ file: files[0], ok: true }, { file: files[1], ok: false, why: 'denied' }]);
  assert.deepEqual(runs, [['/usr/bin/osascript', ['-l', 'JavaScript', '-e', desktop.TRASH_SCRIPT, ...files]]]);
  const broken = desktop.trashBundles(files, { run: () => { throw Object.assign(new Error('spawn failed'), { stderr: 'execution error: no\n' }); } });
  assert.deepEqual(broken.map((item) => [item.ok, item.why]), [[false, 'execution error: no'], [false, 'execution error: no']]);
  const reveals = [];
  desktop.revealBundles(files, { run: (command, args) => { reveals.push([command, args]); } });
  assert.deepEqual(reveals, [['/usr/bin/open', ['-R', ...files]]]);
});

/** A writable stream that keeps what is written. */
function collector() {
  const chunks = [];
  return { write(chunk) { chunks.push(String(chunk)); return true; }, text: () => chunks.join('') };
}

test('quotemem uninstall: the desktop app uses its own Node and offers JSON and summary', async () => {
  const run = async (argv, options) => {
    const out = collector();
    const err = collector();
    const code = await desktop.cmdUninstall(argv, { out, err, ...options });
    return { code, out: out.text(), err: err.text() };
  };
  const downloads = path.join(root, '.quotemem', 'releases');
  writeJson(path.join(downloads, '1.0.0', 'package.json'), { name: 'quotemem' });
  const npm = await run([], { env: { HOME: root, USERPROFILE: root }, platform: 'darwin' });
  assert.equal(npm.code, 2);
  assert.ok(!fs.existsSync(downloads), 'npm uninstall guidance clears downloaded releases');
  assert.match(npm.err, /installed QuoteMem desktop app/);
  assert.match(npm.err, /quotemem stop\n +quotemem install --remove --all --write .*\n +npm uninstall -g quotemem\n/, 'and what removes the npm package');
  const windows = await run([], { env: { HOME: root }, platform: 'win32' });
  assert.deepEqual([windows.code, /installed QuoteMem desktop app/.test(windows.err)], [2, true]);
  assert.equal((await run(['--yes'], { env: {}, platform: 'darwin' })).code, 2);
  assert.equal((await run(['--json', '--summary'], { env: {}, platform: 'darwin' })).code, 2);
  assert.match((await run(['--help'], { env: {}, platform: 'darwin' })).out, /^usage: quotemem uninstall/);

  // A Mac's QUOTEMEM_LAUNCHER is a POSIX path: not playable with Windows paths.
  if (process.platform === 'win32') return;
  const mac = fresh();
  const report = { code: desktop.APPS_LEFT, steps: [], trashed: [], left: [{ path: mac.app, why: 'not-writable' }], notes: [], settingsDir: 's', dataDir: 'd' };
  const targets = [];
  const uninstall = async (target) => { targets.push(target); return report; };
  const env = { HOME: mac.home, QUOTEMEM_LAUNCHER: mac.launcher };
  const json = await run(['--json'], { env, platform: 'darwin', node: mac.node, uninstall });
  assert.equal(json.code, desktop.APPS_LEFT);
  assert.deepEqual(JSON.parse(json.out), report);
  assert.deepEqual(targets, [mac.target], 'QUOTEMEM_LAUNCHER names the app');
  const text = await run([], { env, platform: 'darwin', node: mac.node, uninstall });
  assert.match(text.out, /Not moved to the Trash \(you cannot change its folder\): .*QuoteMem\.app\. Finder shows it/);
  const summary = await run(['--summary'], { env, platform: 'darwin', node: mac.node, uninstall });
  assert.equal(summary.code, desktop.APPS_LEFT);
  assert.equal(summary.out, `${desktop.uninstallSummary(report)}\n`, 'the dialog text on stdout');
  assert.match(summary.err, /Not moved to the Trash/, 'the details on stderr');

  // The npm package's Node with QUOTEMEM_LAUNCHER naming the app: its entries are not the app's,
  // so nothing is uninstalled.
  const other = await run([], { env, platform: 'darwin', node: process.execPath, uninstall });
  assert.equal(other.code, 2);
  assert.match(other.err, /installed QuoteMem desktop app/);
  assert.equal(targets.length, 3);
});

test('stopSucceeded: stopped, or nothing was running', () => {
  assert.equal(stopSucceeded({ stopped: true, message: 'stopped the memory service (pid 1)' }), true);
  assert.equal(stopSucceeded({ stopped: false, message: 'the recorded memory service (pid 1) is not running' }), true);
  assert.equal(stopSucceeded({ stopped: false, message: 'no started memory service is recorded (it was not started by a plugin, or it already stopped)' }), true);
  assert.equal(stopSucceeded({ stopped: false, message: 'the memory service (pid 1) did not stop' }), false);
});

test('a silent deletion keeps both apps out of the Trash and names the file', async (t) => {
  const mac = fresh();
  const file = path.join(mac.home, '.quotemem', 'history-ranges.json');
  writeJson(file, { v: 1, users: {} });
  for (const name of ['rmSync', 'unlinkSync']) {
    const original = fs[name];
    t.mock.method(fs, name, (at, ...args) => {
      if (at !== file) return original(at, ...args);
    });
  }
  const s = stubs();
  const report = await desktop.uninstallDesktop(mac.target, { env: mac.env, ...s });
  assert.equal(report.code, 1);
  assert.ok(desktop.uninstallLines(report).join(' ').includes(file));
  assert.ok(desktop.uninstallSummary(report).includes(file));
  assert.deepEqual(s.calls.trash, []);
});

test('a service record that stays blocks uninstall', async (t) => {
  const mac = fresh();
  const file = path.join(mac.home, '.quotemem', 'service.lock');
  writeJson(file, { pid: null, startedAt: 1, nonce: 'old' });
  const unlink = fs.unlinkSync;
  t.mock.method(fs, 'unlinkSync', (at) => {
    if (at !== file) return unlink(at);
  });
  const { stopService } = await import('../../core/autostart.mjs');
  const s = stubs();
  const report = await desktop.uninstallDesktop(mac.target, {
    env: mac.env, ...s, stop: stopService,
  });
  assert.equal(report.code, 1);
  assert.ok(desktop.uninstallLines(report).join(' ').includes(file));
  assert.deepEqual(s.calls.trash, []);
});

test('uninstall names every bundle still present after Trash reports success', async () => {
  const mac = fresh();
  const s = stubs();
  const report = await desktop.uninstallDesktop(mac.target, {
    env: mac.env, ...s, trash: (files) => files.map((file) => ({ file, ok: true })),
  });
  assert.equal(report.code, desktop.APPS_LEFT);
  assert.deepEqual(report.trashed, []);
  assert.deepEqual(report.left.map(({ path }) => path), [mac.target.settings, mac.app]);
  assert.deepEqual(s.calls.reveal, [[mac.target.settings, mac.app]]);
});
