// The only writer of update.json. A hook asks a detached process to run this file.
import { randomInt } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

import {
  SERVICE_RELEASE, readServiceEnv, servicePaths, serviceState,
} from './autostart.mjs';
import {
  changeOver, cleanup, control, localBlock, occupied, save, stopped, trialOf,
} from './changeover.mjs';
import { hostEnv, resolveSettings } from './config.mjs';
import { checkParents, removeFile } from './files.mjs';
import { sameService } from './listener.mjs';
import { readJson, releaseLock, tryLock } from './lock.mjs';
import {
  desktopModule, installedApp, packageLauncher, refused, releaseAction, stagePackage,
} from './prepare.mjs';
import { spawnDetached } from './proc.mjs';
import { registryReleases } from './registry.mjs';
import {
  FAILURE_FILE, collectReleases, completeRelease, failureHistory, inClone, isVersion, newer,
  readUpdate, secureReleaseHome,
} from './release.mjs';
import { DAY } from './schedule.mjs';
import { localStore } from './token.mjs';

const RETRY = 60_000;
const STALL = 5 * 60_000;
const higher = (one, other) => !isVersion(one) || newer(other, one) ? other : one;

// The words of a switch, as SWITCH in core.settings_table takes them.
const WORDS = new Map([['', ''], ...['on', '1', 'true', 'yes'].map((word) => [word, 'on']),
  ...['off', '0', 'false', 'no'].map((word) => [word, 'off'])]);
const switched = (text) => WORDS.get(String(text ?? '').trim().toLowerCase());

// Read the same choice and last named start value as core.settings.resolve.
export function updatesOn(env, dataDir) {
  const saved = readServiceEnv(env);
  const start = switched(env.QUOTEMEM_AUTO_UPDATE ?? saved?.QUOTEMEM_AUTO_UPDATE);
  if (start === undefined) return false;
  const file = path.join(dataDir, 'settings.json');
  if (!fs.existsSync(file)) return start !== 'off';
  const values = readJson(file)?.settings;
  if (!values || typeof values !== 'object' || Array.isArray(values)) return false;
  const setting = values.auto_update;
  if (setting !== undefined && (!setting || typeof setting !== 'object'
      || Array.isArray(setting) || (setting.choice != null
        && !['on', 'off'].includes(setting.choice)))) return false;
  const locked = switched(env.QUOTEMEM_LOCK_SETTINGS ?? saved?.QUOTEMEM_LOCK_SETTINGS) === 'on';
  if (!setting?.choice || (start && (locked || setting.start !== start))) return start !== 'off';
  return setting.choice === 'on';
}

export function eligible(release, current, automatic, now = Date.now()) {
  return newer(release.version, current) && !release.deprecated
    && release.publishedAt <= now - (automatic ? DAY : 0);
}

function reason(ctx) {
  const { dir, env, settings, clone, runtime, epoch } = ctx;
  const local = settings.localService;
  if (clone) return 'clone';
  if (!local) return 'remote';
  if ((ctx.automatic || ctx.start) && !updatesOn(env, local.dataDir)) return 'off';
  if (settings.problem || !local.enabled || stopped(dir, epoch)) return 'off';
  const present = localStore(env, settings.url);
  if (!present?.configured || present.dataDir !== local.dataDir) return 'by-hand';
  if (!runtime && !packageLauncher(SERVICE_RELEASE, env)) return 'no-uv';
  const { record, running } = serviceState(env, { checkCommand: false });
  if (running && (!isVersion(record?.release) || !record.url
      || !sameService(settings.url, record.url))) return 'by-hand';
  if (running && record.runtimeCommand && !runtime) return 'permission';
  return null;
}

function wake(ctx, after) {
  save(ctx.dir, 'update-wake.json', { after, release: SERVICE_RELEASE });
}

function report(ctx, blocked = null) {
  const { dir, state } = ctx;
  state.blocked = blocked;
  save(dir, 'update.json', state);
  if (state.state !== 'switching') removeFile(path.join(dir, 'update-space'));
  const previous = readJson(path.join(dir, 'update-wake.json'));
  // A long trial may finish well after discovery. Leave a full day before its retry.
  const failed = ctx.failures[state.latest];
  const since = Math.max(state.checked_at, failed?.count === 1 ? failed.at : 0);
  const soon = !since || blocked || ['ready', 'switching'].includes(state.state);
  wake(ctx, soon ? Date.now() + RETRY
    : Math.max(previous?.after ?? 0, since + DAY + randomInt(3_600_000)));
  return state;
}

async function update(ctx) {
  const { env, dir, settings, state, automatic, start, check, runtime, epoch } = ctx;
  const trial = trialOf(dir);
  if (state.state === 'switching') {
    if (check) return state;
    if (!trial) throw refused('journal');
    if (ctx.clone || !settings.localService) return report(ctx, ctx.clone ? 'clone' : 'remote');
    await changeOver(ctx, trial, true);
    return report(ctx, state.blocked);
  }
  if (trial && !check && trial.to === state.active && !ctx.clone) {
    if (!await cleanup(ctx, trial)) return state;
  }
  if (automatic && stopped(dir, epoch)) return report(ctx, 'off');
  let blocked = reason(ctx);
  if (blocked === 'off' || (automatic && blocked && blocked !== 'no-uv')) {
    return report(ctx, blocked);
  }
  const { record, running } = serviceState(env);
  if (!blocked && !running && await occupied(settings, env)) blocked = 'by-hand';
  if (automatic && blocked === 'by-hand') return report(ctx, blocked);
  const installed = runtime?.release ?? SERVICE_RELEASE;
  const from = running && isVersion(record.release) ? record.release : state.active ?? installed;
  const current = higher(from, state.active);
  const manual = !automatic && !start && !check;
  const { failures } = ctx;
  // A host carrying a failed version must also wait for an eligible registry check.
  let target = newer(installed, current) && (manual || !failures[installed]) ? installed : null;
  if (running && newer(state.active, from)) target = higher(target, state.active);
  let release;
  let registry;
  const elapsed = Date.now() - state.checked_at;
  const due = !start && (!automatic || elapsed >= DAY || elapsed < 0);
  if (due) {
    if (automatic && ctx.blocked() === 'off') return report(ctx, 'off');
    // Record the attempt first so simultaneous sessions and a network outage cannot loop.
    // An expired offer cannot inherit a fresh timestamp if discovery fails or is interrupted.
    const prepared = state.state === 'ready' ? state.latest : null;
    if (prepared) {
      state.state = 'current';
      state.latest = null;
    }
    state.checked_at = Date.now();
    save(dir, 'update.json', state);
    wake(ctx, state.checked_at + DAY + randomInt(3_600_000));
    try {
      registry = await registryReleases(env);
      release = registry.latest;
    } catch (error) {
      if (!target || check) throw error;
    }
    if (release) {
      const allowed = eligible(release, current, automatic || Boolean(runtime && check));
      const found = !release.deprecated && (!runtime || allowed || release.version === current);
      state.latest = found ? release.version : null;
      if (allowed) {
        const failure = failures[release.version];
        if (failure?.count === 1 && failure.at > state.checked_at) {
          // After a clock correction wait a day from this check.
          failure.at = state.checked_at;
          save(dir, FAILURE_FILE, failures);
        }
        const retry = failure?.count === 1 && state.checked_at - failure.at >= DAY;
        if (!failure || manual || retry) target = higher(target, release.version);
        state.state = prepared === release.version ? 'ready' : failure ? 'failed' : 'available';
      } else if (!target) {
        state.state = 'current';
      }
    }
  } else if (!start && state.state === 'ready' && newer(state.latest, current)) {
    target = higher(target, state.latest);
  }
  // A slow registry can outlast the user's choice or the running service.
  blocked ??= ctx.blocked();
  if (check || blocked) return report(ctx, blocked);
  // Repair even if a different version is latest. Reuse the same registry document.
  const active = registry?.get(state.active);
  if (active && !active.deprecated && !failures[active.version]
      && active.publishedAt <= Date.now() - (automatic ? DAY : 0)) {
    try {
      await stagePackage(dir, active, env);
    } catch (error) {
      // A missing old archive must not prevent an independent upgrade.
      if (target === active.version || localBlock(error)
          || (!target && error.code !== 'busy')) throw error;
    }
  }
  if (!target) return report(ctx);
  if ((blocked = ctx.blocked())) return report(ctx, blocked);
  if (running && (!record.nonce || !Number.isInteger(record.pid) || record.release !== from)) {
    return report(ctx, 'by-hand');
  }
  state.latest = target;
  state.state = 'available';
  save(dir, 'update.json', state);
  const candidate = {
    attempt: failures[target] ? 2 : 1,
    followed: ['started', 'recorded'].includes(settings.urlSource),
    from, to: target, epoch, dataDir: settings.localService.dataDir, url: settings.url, runtime,
  };
  if (target !== installed || runtime) {
    if (release?.version === target && target !== state.active) {
      await stagePackage(dir, release, env);
    } else if (!completeRelease(dir, target, { strict: true })) return report(ctx);
  }
  if ((blocked = ctx.blocked())) return report(ctx, blocked);
  candidate.form = await releaseAction('prepare', { ...candidate, dir, env });
  state.state = 'ready';
  save(dir, 'update.json', state);
  if ((blocked = ctx.blocked())) return report(ctx, blocked);
  // Preparation can take minutes. A replacement instance owns its own decision.
  const again = serviceState(env);
  if (again.running !== running || again.record?.nonce !== record?.nonce) return report(ctx);
  await changeOver(ctx, candidate);
  return report(ctx, state.blocked);
}

function outside(runtime) {
  return process.platform === 'win32' && runtime?.node
    && path.resolve(runtime.node).toLowerCase() === path.resolve(process.execPath).toLowerCase();
}

/** Run one foreground command or the detached automatic check. */
export async function runUpdate({
  env = process.env, check = false, start = false, automatic = false,
  clone = inClone, epoch, appRoot, pollMs = 500, stallMs = STALL,
} = {}) {
  const { dir } = servicePaths(env);
  let runtime;
  try {
    secureReleaseHome(dir);
    if (fs.existsSync(dir)) fs.accessSync(dir, fs.constants.W_OK);
    runtime = trialOf(dir)?.runtime ?? installedApp(dir, env, appRoot);
  } catch (error) {
    const blocked = localBlock(error);
    if (!blocked) throw error;
    // An unsafe or read-only home cannot safely store a report.
    return { ...readUpdate(dir), blocked };
  }
  epoch ??= control(dir).epoch ?? '';
  if (!check && outside(runtime)) {
    const { outsideApp } = await desktopModule();
    const { node, script } = await outsideApp({ dir, runtime, env });
    const mode = start ? '--start' : automatic ? '--background' : '--update';
    const args = [script, mode, epoch || '-', runtime.root];
    const child = spawnDetached(node, args, { env, cwd: dir });
    child.on?.('error', () => {});
    child.unref?.();
    return readUpdate(dir);
  }
  const file = path.join(dir, 'update.lock');
  checkParents(file);
  const handle = tryLock(file, { ignoreHost: true });
  if (!handle) return readUpdate(dir);
  try {
    const state = readUpdate(dir);
    const settings = resolveSettings({}, env, { client: 'updater', version: SERVICE_RELEASE });
    const ctx = {
      dir, state, failures: failureHistory(dir, state), env: hostEnv(env).env,
      settings, runtime, check, start, automatic, clone,
      epoch, pollMs, stallMs, blocked: () => reason(ctx),
    };
    let result;
    try {
      result = await update(ctx);
    } catch (error) {
      const blocked = localBlock(error);
      if (blocked) return report(ctx, blocked);
      if (error.code === 'busy') return report(ctx);
      // A local cache, proxy, Python index or store can also fail preparation.
      // No failure before a managed launch proves the version is bad.
      throw error;
    }
    if (!check && !result.blocked && result.state !== 'switching') {
      const keep = [result.active, result.previous];
      if (result.state === 'ready' || ctx.failures[result.latest]?.count === 1) {
        keep.push(result.latest);
      }
      collectReleases(dir, keep);
    }
    return result;
  } finally {
    releaseLock(handle);
  }
}

// A busy service need not wait for the next session. Only one child waits for idle.
// Release update.lock between checks so an explicit command can proceed immediately.
async function background(epoch, appRoot) {
  const { dir } = servicePaths();
  // On Windows the detached helper must own the watch as well as the update lock.
  secureReleaseHome(dir);
  if (outside(trialOf(dir)?.runtime ?? installedApp(dir, process.env, appRoot))) {
    return runUpdate({ automatic: true, epoch, appRoot });
  }
  const watch = tryLock(path.join(dir, 'update-watch.lock'), { ignoreHost: true });
  if (!watch) return;
  try {
    while (!stopped(dir, epoch) || readUpdate(dir).state === 'switching') {
      const state = await runUpdate({ automatic: true, epoch, appRoot });
      if (state.blocked || !['ready', 'switching'].includes(state.state)) return;
      const until = Date.now() + RETRY;
      while (Date.now() < until) {
        await sleep(1000);
        if (stopped(dir, epoch)) return;
        if (!['ready', 'switching'].includes(readUpdate(dir).state)) return;
      }
    }
  } finally {
    releaseLock(watch);
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [, , mode, generation, appRoot] = process.argv;
  const epoch = generation === '-' ? '' : generation;
  try {
    if (mode === '--background') await background(epoch, appRoot);
    else if (mode === '--start' || mode === '--update') {
      await runUpdate({ start: mode === '--start', epoch, appRoot });
    }
  } catch {
    // A failed background check is silent. Neither registry nor uv output is public.
  }
}
