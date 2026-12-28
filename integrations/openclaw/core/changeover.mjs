// One durable transaction covers idle admission, launch, observation and recovery.
import fs from 'node:fs';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

import {
  ensureService, recordedAddress, serviceState, stopService, trialFailure,
} from './autostart.mjs';
import { removeFile } from './files.mjs';
import { authHeaders, checkedGet } from './http.mjs';
import { legacyIdle, retirementStatus } from './legacy-idle.mjs';
import { lifecycleGate, stopRequested } from './lifecycle.mjs';
import { checkListener, listenerConnection, requestOn, sameService } from './listener.mjs';
import { readJson, releaseLock, writeFileAtomic } from './lock.mjs';
import { releaseAction } from './prepare.mjs';
import { bootTime, ownerGone } from './proc.mjs';
import { FAILURE_FILE, isVersion, newer, trialFailed } from './release.mjs';
import { localStore, serviceToken } from './token.mjs';

export const control = (dir) => readJson(path.join(dir, 'lifecycle.json')) ?? {};

export function stopped(dir, epoch) {
  const state = control(dir);
  return state.paused || stopRequested(dir) || (state.epoch ?? '') !== epoch;
}

function diskError(error) {
  return ['disk', 'ENOSPC', 'EDQUOT'].includes(error?.code);
}

export function localBlock(error) {
  if (diskError(error) || error?.code === 'storage_full') return 'disk';
  if (['EACCES', 'EPERM', 'EROFS', 'ELOOP', 'permission'].includes(error?.code)) {
    return 'permission';
  }
  return error?.code === 'no-uv' ? 'no-uv' : null;
}

export function save(dir, file, data) {
  const write = () => writeFileAtomic(path.join(dir, file), JSON.stringify(data) + '\n');
  try { write(); } catch (error) {
    if (!diskError(error) || !fs.existsSync(path.join(dir, 'update-space'))) throw error;
    // A full volume after shutdown must leave room to record the outcome.
    removeFile(path.join(dir, 'update-space'));
    write();
  }
}

export function trialOf(dir) {
  const record = readJson(path.join(dir, 'update-trial.json'));
  if (!record || !newer(record.to, record.from) || typeof record.epoch !== 'string'
      || typeof record.dataDir !== 'string' || typeof record.url !== 'string') return null;
  return record;
}

function served(dir, trial) {
  const receipt = readJson(path.join(dir, 'update-served.json'));
  return Boolean(trial.nonce && receipt?.nonce === trial.nonce && receipt.version === trial.to);
}

// A hand start can use any port of the same store. Do not send credentials to it.
export async function occupied(settings, env) {
  const other = recordedAddress(env, settings.localService.dataDir, null, {
    known: settings.url, freshProof: true,
  });
  return Boolean(other) || !(await checkListener(settings)).refused;
}

// Never use a retrying client here. It could autostart the very service being stopped.
async function reserve(settings, nonce) {
  const connection = listenerConnection(settings.url);
  const signal = AbortSignal.timeout(10_000);
  try {
    const check = await checkListener(settings, { connection, signal });
    if (!check.ok) return false;
    const result = await requestOn(connection, check.url + '/agent/update', {
      method: 'POST', headers: { ...authHeaders(settings), 'content-type': 'application/json' },
      signal, maxBytes: 4096, body: JSON.stringify({ nonce }),
    });
    return result.status === 200 && JSON.parse(result.body).idle === true;
  } catch (error) {
    // A lost answer can follow an accepted stop.
    return error.sent ? null : false;
  } finally {
    connection.close();
  }
}

async function retire(ctx, trial, record) {
  const { settings, env, automatic, dir } = ctx;
  if (!sameService(record.url, settings.url) || record.release !== trial.from
      || !record.nonce || !Number.isInteger(record.pid)) return false;
  const { data } = await retirementStatus(settings, record.release, automatic);
  if (data?.service !== 'quotemem' || data.version !== record.release
      || data.phase !== 'serving' || data.managed === false) return false;
  const legacy = data.managed === undefined && !newer(data.version, '0.6.9');
  if (legacy && automatic && !await legacyIdle(settings, data, env)) return false;
  if (stopped(dir, trial.epoch) || ctx.blocked()) return false;
  const same = () => serviceState(env, { checkCommand: false }).record?.nonce === record.nonce;
  if (!same()) return false;
  if (legacy) {
    if (!automatic) {
      process.stderr.write(`Stopping QuoteMem ${trial.from} to start ${trial.to}.\n`);
    }
    const owner = { ...env, QUOTEMEM_URL: trial.url };
    return (await stopService(owner, { nonce: record.nonce, runtime: null })).stopped;
  }
  if (data.managed !== true) return false;
  const accepted = await reserve(settings, record.nonce);
  if (accepted === false) return false;
  if (accepted === null && same() && serviceState(env).running) {
    const status = await checkedGet(settings, '/agent/status');
    if (status.data?.phase === 'serving') return false;
    if (status.data?.phase !== 'stopping' && serviceState(env).running) return null;
  }
  // Admission is closed. Let the ordinary shutdown finish, even on a slow volume.
  while (same() && serviceState(env, { checkCommand: false }).running) {
    if (stopped(dir, trial.epoch)) return false;
    await sleep(ctx.pollMs);
  }
  return !serviceState(env, { checkCommand: false }).running;
}

async function observe(ctx, trial, rollback = false) {
  const version = rollback ? trial.from : trial.to;
  const nonce = rollback ? serviceState(ctx.env).record?.nonce : trial.nonce;
  const { dir, settings, env, stallMs, pollMs } = ctx;
  let progress;
  let until = performance.now() + stallMs;
  while (performance.now() < until) {
    if (!rollback && served(dir, trial)) return 'served';
    if (stopped(dir, trial.epoch)) return 'stopped';
    const { running, record } = serviceState(env, { checkCommand: false });
    if (!running) return sameBoot(trial) ? 'exited' : 'changed';
    if (!nonce || record.nonce !== nonce) return 'changed';
    settings.token = serviceToken(env, settings.localService) || settings.token;
    const { data, status, body } = await checkedGet(settings, '/agent/status');
    if (serviceState(env, { checkCommand: false }).record?.nonce !== nonce) {
      return 'changed';
    }
    if (status === 503) {
      try {
        const { code } = JSON.parse(body);
        if (code === 'schema_mismatch') return 'refused';
        if (code === 'store_file_busy' || code === 'workspace_locked') return 'busy';
        if (localBlock({ code })) return localBlock({ code });
      } catch { /* The service can still be opening. */ }
    }
    const legacy = rollback && !newer(version, '0.6.9') && data?.managed === undefined;
    if (data?.service === 'quotemem' && data.version === version && (legacy || data.managed)) {
      if (data.phase === 'serving') return 'served';
      if (data.phase === 'failed') return failureCode(data.code, 'refused');
      const next = JSON.stringify([data.phase, data.opening_step, data.opening_count,
        data.upgrade_step, data.upgrade_count]);
      if (next !== progress) {
        progress = next;
        until = performance.now() + stallMs;
      }
    }
    await sleep(pollMs);
  }
  return 'stalled';
}

async function exchange(ctx, trial, action) {
  if (!trial.runtime) return null;
  let gate;
  const cancelled = () => action !== 'restore' && stopped(ctx.dir, trial.epoch);
  while (!(gate = lifecycleGate(ctx.dir))) {
    if (cancelled()) return null;
    await sleep(ctx.pollMs);
  }
  try {
    if (cancelled()) return null;
    if (serviceState(ctx.env).running) throw Object.assign(new Error('busy'), { code: 'busy' });
    // The permanent interpreter can disappear halfway through either rename.
    if (action === 'exchange') trial.exchanging = true;
    else trial.restoring = true;
    save(ctx.dir, 'update-trial.json', trial);
    return await releaseAction(action, { ...trial, dir: ctx.dir, env: ctx.env });
  } finally {
    releaseLock(gate);
  }
}

async function launch(ctx, trial, rollback) {
  const { dir, settings, env } = ctx;
  const runtime = await exchange(ctx, trial, rollback ? 'restore' : 'exchange');
  const change = { epoch: trial.epoch, version: rollback ? trial.from : trial.to, runtime };
  if (!rollback) {
    change.beforeLaunch = (nonce) => {
      trial.nonce = nonce;
      trial.boot = bootTime();
      save(dir, 'update-trial.json', trial);
    };
  }
  for (;;) {
    if (stopped(dir, trial.epoch)) return 'stopped';
    const start = ensureService(settings, { env, change, retryAfterCrash: true });
    if (start.state === 'paused') return 'stopped';
    if (start.state === 'started') return observe(ctx, trial, rollback);
    if (start.state === 'no-uvx') return 'no-uv';
    if (start.state !== 'starting') return localBlock(start) ?? 'launch';
    if (serviceState(env, { checkCommand: false }).running) return 'changed';
    await sleep(ctx.pollMs);
  }
}

export async function cleanup(ctx, trial) {
  const { dir, env } = ctx;
  try {
    if (trial.runtime) await releaseAction('cleanup', { ...trial, dir, env });
    removeFile(path.join(dir, 'update-trial.json'));
    return true;
  } catch {
    // Retain the permanent paths for a later attempt, without undoing activation.
    return false;
  }
}

async function commit(ctx, trial) {
  const { dir, state, failures } = ctx;
  if (failures[trial.to]) {
    delete failures[trial.to];
    save(dir, FAILURE_FILE, failures);
  }
  if (state.failed?.version === trial.to) state.failed = null;
  state.active = trial.to;
  state.previous = trial.from;
  state.updated = { from: trial.from, to: trial.to, at: Date.now() };
  state.blocked = null;
  state.state = 'current';
  save(dir, 'update.json', state);
  await cleanup(ctx, trial);
}

function defer(ctx, blocked = null) {
  const { dir, state } = ctx;
  state.state = 'ready';
  state.blocked = blocked;
  save(dir, 'update.json', state);
  removeFile(path.join(dir, 'update-trial.json'));
}

function sameBoot(trial) {
  return Math.abs(bootTime() - trial.boot) < 120_000;
}

function uncertainOwner(trial, { running, record }) {
  // A clock step can look like a reboot while the trial still owns the store.
  return !running && trial.nonce && record?.nonce === trial.nonce && !sameBoot(trial)
    && Number.isInteger(record.pid)
    && !ownerGone({ ...record, boot: null }, record.pid, 0, { ignoreHost: true, quietMs: 0 });
}

// A structured local failure takes precedence over a process exit or timeout.
function failureCode(code, reason) {
  if (!code || ['schema_mismatch', 'upgrade_failed', 'internal_error'].includes(code)) {
    return reason;
  }
  return localBlock({ code }) ?? 'busy';
}

function restored(ctx, trial, reason) {
  const { dir, state } = ctx;
  state.active = trial.from;
  if (!trialFailed(reason)) {
    return defer(ctx, localBlock({ code: reason }));
  }
  // The attempt number belongs to the journal. Replaying a rollback cannot add a failure.
  const at = Date.now();
  ctx.failures[trial.to] = { count: trial.attempt, at };
  save(dir, FAILURE_FILE, ctx.failures);
  state.blocked = null;
  state.failed = { version: trial.to, code: reason, at };
  state.state = 'failed';
  save(dir, 'update.json', state);
  removeFile(path.join(dir, 'update-trial.json'));
}

// A trial without a nonce never launched. Once restore begins the new app can be
// gone, so the journal records permission to finish that exact desktop restore.
async function canReturn(ctx, trial, blocked) {
  if (!trial.nonce) return true;
  const { dir, env, settings, state } = ctx;
  let result;
  try {
    result = await releaseAction('recover', { ...trial, dir, env });
  } catch (error) {
    state.blocked = blocked ?? localBlock(error);
    return false;
  }
  if (result === 'previous') return true;
  // Acceptance can precede the serving receipt. The old program cannot open this store.
  await commit(ctx, trial);
  if (blocked || stopped(dir, trial.epoch) || ctx.blocked()) return false;
  // A hard stop may have left a recent service.lock. Honour the ordinary crash delay.
  const change = { epoch: trial.epoch, version: trial.to, runtime: trial.runtime };
  const start = () => ensureService(settings, { env, change });
  const attempt = start();
  if (attempt.state === 'backoff') {
    const until = performance.now() + attempt.retryMs;
    while (performance.now() < until) {
      if (stopped(dir, trial.epoch) || serviceState(env, { checkCommand: false }).running) {
        return false;
      }
      await sleep(Math.min(1000, until - performance.now()));
    }
    if (!ctx.blocked() && !await occupied(settings, env)) start();
  }
  return false;
}

// A stop still permits store and app repair, but neither launch.
async function cancel(ctx, trial, blocked = 'off') {
  const { dir, env } = ctx;
  if (served(dir, trial)) return commit(ctx, trial);
  if (trial.nonce || trial.exchanging) {
    while (stopRequested(dir) && serviceState(env, { checkCommand: false }).running) {
      await sleep(ctx.pollMs);
    }
    if (served(dir, trial)) return commit(ctx, trial);
    const current = serviceState(env);
    if (current.running || uncertainOwner(trial, current)) return;
    if (!await canReturn(ctx, trial, blocked)) return;
    if (trial.exchanging) await exchange(ctx, trial, 'restore');
  }
  return defer(ctx, blocked);
}

async function back(ctx, trial, reason) {
  const { dir, env } = ctx;
  if (served(dir, trial)) return commit(ctx, trial);
  if (stopped(dir, trial.epoch)) return cancel(ctx, trial);
  const current = serviceState(env, { checkCommand: false });
  if (uncertainOwner(trial, current)) return;
  if (!trial.rollback && trialFailed(reason)) {
    // stopService removes the lock that identifies this log.
    reason = sameBoot(trial) ? failureCode(trialFailure(env, trial.nonce), reason) : 'changed';
  }
  if (current.running) {
    if (!trial.nonce || current.record.nonce !== trial.nonce) return;
    const owner = { ...env, QUOTEMEM_URL: trial.url };
    await stopService(owner, { nonce: trial.nonce, runtime: null });
    if (served(dir, trial)) return commit(ctx, trial);
    if (serviceState(env, { checkCommand: false }).running) return;
  }
  if (!trial.rollback) {
    trial.rollback = reason;
    save(dir, 'update-trial.json', trial);
  }
  removeFile(path.join(dir, 'update-space'));
  if (!await canReturn(ctx, trial, null)) return;
  const outcome = await launch(ctx, trial, true);
  if (outcome === 'stopped') return cancel(ctx, trial);
  // A process id alone is not a successful rollback. Keep the rollback journal.
  if (outcome === 'served') restored(ctx, trial, trial.rollback);
}

/** Resume the one recorded transaction or start one for a prepared release. */
export async function changeOver(ctx, trial, recovery = false) {
  const { dir, env, state, settings } = ctx;
  const { from, to } = trial;
  if (!isVersion(from) || !newer(to, from)) throw new Error('Invalid trial');
  if (served(dir, trial)) return commit(ctx, trial);
  if (stopped(dir, trial.epoch)) return cancel(ctx, trial);
  if (!sameService(trial.url, settings.url) && trial.followed && settings.urlSource === 'default') {
    // After the previous listener exits there may be no record of its followed address.
    const local = localStore(env, trial.url);
    if (local) Object.assign(settings, { localService: local, url: trial.url });
  }
  if (trial.dataDir !== settings.localService?.dataDir || !sameService(trial.url, settings.url)) {
    return cancel(ctx, trial, 'by-hand');
  }
  const current = serviceState(env);
  if (uncertainOwner(trial, current)) return;
  if (recovery && !current.running) {
    const blocked = ctx.blocked();
    if (blocked) return cancel(ctx, trial, blocked);
  }
  if (!recovery) {
    writeFileAtomic(path.join(dir, 'update-space'), Buffer.alloc(256 * 1024));
    save(dir, 'update-trial.json', trial);
    state.state = 'switching';
    save(dir, 'update.json', state);
    if (trial.runtime) await sleep(1500);
  }
  if (!current.running && await occupied(settings, env)) {
    if (!trial.exchanging && !trial.nonce) defer(ctx, 'by-hand');
    return;
  }
  if (trial.rollback && current.running && current.record.release === from) {
    if (await observe(ctx, trial, true) === 'served') restored(ctx, trial, trial.rollback);
    return;
  }
  if (trial.rollback) return back(ctx, trial, trial.rollback);
  if (current.running && current.record.release === from) {
    const retired = await retire(ctx, trial, current.record);
    if (retired === null) return;
    if (!retired) return defer(ctx, stopped(dir, trial.epoch) ? 'off' : null);
  } else if (current.running && current.record.nonce !== trial.nonce) {
    // A different service has taken over since we last checked.
    if (!trial.exchanging && !trial.nonce) defer(ctx, 'by-hand');
    return;
  }
  let result;
  if (trial.nonce && current.running && current.record.nonce === trial.nonce) {
    result = await observe(ctx, trial);
  } else if (trial.nonce && sameBoot(trial)) {
    result = 'exited';
  } else {
    try {
      result = await launch(ctx, trial, false);
    } catch (error) {
      result = localBlock(error) ?? (error?.code === 'busy' ? 'busy' : 'exchange');
    }
  }
  if (result === 'served') return commit(ctx, trial);
  return back(ctx, trial, result);
}
