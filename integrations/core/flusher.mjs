#!/usr/bin/env node
// The background flusher: a detached process that drains one state folder's
// disk queue and exits when it is idle. Started by DiskQueue.startFlusher,
// which passes the settings (without the token) in QUOTEMEM_FLUSHER_SETTINGS
// and the token in QUOTEMEM_TOKEN. It writes nothing to stdout or stderr;
// warnings go to <stateDir>/quotemem.log. A hook host's flusher
// (settings.idleWait) then stays while chats wait for their idle time, and
// saves their last turns (runIdleWaiter). Started directly (PowerShell could
// not start it on Windows), it holds the hook's handles, so a program that
// reads the agent's output through a pipe waits for it: it then only sends
// the queue and exits, and leaves idle chats to the next hook.
import path from 'node:path';

import { bundledRuntime, capLog } from './autostart.mjs';
import { DiskQueue, runFlusher } from './diskqueue.mjs';
import { runIdleWaiter } from './hooks.mjs';
import { lifecycleDir, watchWorker, workerProgram } from './lifecycle.mjs';
import { adoptLock, releaseLock, whileFilesBusy } from './lock.mjs';
import { fileSink, makeLog } from './log.mjs';
import { STARTED_DIRECTLY_VAR } from './proc.mjs';

// How long one started directly waits for a batch or a file: a program waits for it.
const DIRECT_WAIT_MS = 120_000;

let settings;
try {
  settings = { ...JSON.parse(process.env.QUOTEMEM_FLUSHER_SETTINGS || 'null'), token: process.env.QUOTEMEM_TOKEN || '' };
} catch {
  settings = null;
}
// Without a token only a service on this computer can be used: it was set
// up to start on demand, and its token is read once it exists.
if (!settings || typeof settings.stateDir !== 'string' || typeof settings.url !== 'string' || !(settings.token || settings.localService)) process.exit(0);

const log = makeLog(settings, fileSink(path.join(settings.stateDir, 'quotemem.log')));
Object.defineProperty(settings, 'autostartLog', { value: log, enumerable: false });
const stop = new AbortController();
for (const name of ['SIGTERM', 'SIGINT', 'SIGHUP']) {
  try { process.on(name, () => stop.abort()); } catch { /* not on this platform */ }
}
const direct = process.env[STARTED_DIRECTLY_VAR] === '1';
if (direct) settings.flusherMaxWaitMs = Math.min(settings.flusherMaxWaitMs, DIRECT_WAIT_MS);
if (direct && settings.idleWait === true) {
  // The lock the hook took for a waiting flusher goes back: a later hook may
  // start one through PowerShell.
  releaseLock(adoptLock(new DiskQueue(settings, log).idleLockFile, process.env.QUOTEMEM_IDLE_LOCK));
  log.debug('flusher-direct');
}
let done;
try {
  const run = () => {
    done ??= watchWorker(lifecycleDir(), {
      id: process.env.QUOTEMEM_WORKER_ID, epoch: process.env.QUOTEMEM_WORKER_EPOCH,
      program: workerProgram(import.meta.url), stateDir: settings.stateDir, runtime: bundledRuntime()?.python,
    }, () => stop.abort());
    if (stop.signal.aborted) return 'stopped';
    // A service started on demand appends to its log for as long as it runs.
    if (settings.localService?.dir) capLog(path.join(settings.localService.dir, 'service.log'));
    return settings.idleWait === true && !direct
      ? runIdleWaiter(settings, log, { signal: stop.signal, env: process.env })
      : runFlusher(settings, log, { signal: stop.signal });
  };
  // On Windows another program (a virus scanner) can hold a file of the queue for a while.
  const outcome = await whileFilesBusy(run, {
    signal: stop.signal, held: (error) => log.warnOnce('file-held', { code: error.code }),
    ...(direct ? { limitMs: DIRECT_WAIT_MS } : {}),
  });
  const code = outcome.endsWith(', no idle chat left') ? 'idle-empty'
    : outcome === 'idle life over, handed over' ? 'handed-over'
    : outcome === 'idle life over' ? 'idle-limit' : outcome;
  log.debug('flusher-exit', { code });
  log.flush();
} catch (error) {
  log.warnOnce('flusher', { code: error?.code });
} finally {
  done?.();
}
process.exit(0);
