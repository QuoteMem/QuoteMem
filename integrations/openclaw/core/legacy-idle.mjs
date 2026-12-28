// Older services cannot close admission. Take the filesystem snapshot last.
import fs from 'node:fs';
import path from 'node:path';
import timers from 'node:timers/promises';

import { isLoopbackUrl } from './autostart.mjs';
import { namesIn, stateFolders } from './folders.mjs';
import { checkedGet, postJson } from './http.mjs';
import { workerRecords } from './lifecycle.mjs';
import { lockHeld, readJson } from './lock.mjs';
import { QUIET } from './schedule.mjs';

// The proved service version selects its published API. A failed request never selects one.
const early = new Set(['0.6.1', '0.6.2', '0.6.4', '0.6.5']);
const withWaiting = new Set(['0.6.6', '0.6.7', '0.6.9']);
const DETAILS_TTL_MS = 5000;
const strict = { strict: true };
const entries = (dir) => namesIn(dir, strict);
const optional = (file) => fs.lstatSync(file, { throwIfNoEntry: false });
const timestamp = (at) => Number.isSafeInteger(at) && at > 0;
const quiet = (at, now) => Number.isFinite(at) && at > 0 && now - at >= QUIET;

function cloudQuiet(cloud) {
  return ['off', 'ok', 'paused', 'attention', 'replaced'].includes(cloud.state)
    && cloud.rotation_pending === false;
}

function serviceQuiet(status, now, older) {
  const { phase, adds, store, cloud, requests } = status;
  // Deferred and refused Adds are cumulative. A retry still has a queue entry.
  if (status.service !== 'quotemem' || status.managed !== undefined || phase !== 'serving'
      || adds.in_flight !== 0 || adds.background !== 0 || adds.completing !== 0
      || 'unavailable' in store || 'disk' in store || store.active_add_owners !== 0
      || store.records_scrub.pending_scopes !== 0 || !cloudQuiet(cloud)) return false;
  // Cached details omit deleting_users. A store without a log reports a null checkpoint.
  if (('deleting_users' in store && store.deleting_users !== 0)
      || (store.log_checkpoint !== null && store.log_checkpoint.pending !== false)) return false;
  if (older) {
    if ('waiting' in adds || 'waiting' in store) return false;
  } else if (adds.waiting !== 0 || !Array.isArray(store.waiting) || store.waiting.length) {
    return false;
  }
  return [requests.add, requests.search].every(({ last_ok_ms: at }) =>
    at === null || (timestamp(at) && quiet(at, now)));
}

function clientsQuiet(dataDir, now, older) {
  const file = path.join(dataDir, 'console', 'clients.json');
  const stat = optional(file);
  if (!stat) return true;
  if (!stat.isFile()) return false;
  const { clients } = readJson(file);
  if (!clients || Array.isArray(clients) || typeof clients !== 'object') return false;
  return Object.entries(clients).every(([name, client]) => {
    const probe = older ? name === 'quotemem-cli' && client.version === 'updater'
      : name === 'updater';
    return (probe && client.last_route === '/agent/status') || quiet(client.last_seen_ms, now);
  });
}

// Early trackers merge unknown clients into "other". Preserve prior CLI activity before probing.
export async function retirementStatus(settings, version, automatic) {
  if (automatic && early.has(version)) {
    try {
      if (!clientsQuiet(settings.localService.dataDir, Date.now(), true)) return {};
    } catch {
      return {};
    }
    settings = { ...settings, client: 'quotemem-cli/updater' };
  }
  return checkedGet(settings, '/agent/status');
}

// A lock can outlive its worker. Never break a lock or discard a queued job here.
function unlocked(file) {
  const stat = optional(file);
  if (!stat) return true;
  return stat.isFile() && Number.isInteger(readJson(file)?.pid) && !lockHeld(file);
}

function folderQuiet(folder, now) {
  if (workerRecords(folder, { strict: true, now, quietMs: 0 }).length) return false;
  const queue = path.join(folder, 'queue');
  for (const name of entries(queue)) {
    if (name.endsWith('.json')) return false;
    if (name.endsWith('.tmp') && !quiet(fs.lstatSync(path.join(queue, name)).mtimeMs, now)) {
      return false;
    }
  }
  const owners = path.join(folder, 'owners');
  for (const id of entries(owners)) {
    if (!unlocked(path.join(owners, id, 'flusher.lock'))) return false;
  }
  for (const part of ['idle', 'sessions', 'replies', 'digests']) {
    const dir = path.join(folder, part);
    for (const name of entries(dir)) {
      const file = path.join(dir, name);
      if (name.endsWith('.lock') && !unlocked(file)) return false;
      // Older hooks leave no update-hook marker. Their session times still count.
      if (part !== 'idle' && !quiet(fs.lstatSync(file).mtimeMs, now)) return false;
    }
  }
  return true;
}

function importQuiet(job, older, now) {
  if (!['done', 'cancelled', 'failed', 'expired', 'paused'].includes(job.state)) return false;
  if (!older) return job.settling === false;
  // A cancelled import can still be reading back an Add. Early jobs omit settling.
  return !('settling' in job) && (job.state !== 'cancelled' || quiet(job.updated_ms, now));
}

async function workFinished(settings, older, now) {
  const imports = await checkedGet(settings, '/agent/import/status');
  const sources = imports.data?.sources;
  if (imports.status !== 200 || !Array.isArray(sources) || !sources.length) return false;
  for (const source of sources) {
    if (!Array.isArray(source.jobs) || !source.jobs.every((job) => importQuiet(job, older, now))) {
      return false;
    }
  }
  // A copy can still be running when its summary says paused or off.
  const cloud = await checkedGet(settings, '/agent/cloud/status');
  if (cloud.status !== 200 || cloud.data?.running !== null || cloud.data.waiting !== null
      || !cloudQuiet(cloud.data)) return false;
  if (older) return true;
  // This status read is a POST. A pending chat upload needs the old process's key.
  const reader = { ...settings, storeLocation: settings.localService, localService: null };
  const signal = AbortSignal.timeout(3000);
  const removal = await postJson(reader, '/agent/remove-kept/status', {}, signal);
  return removal.status === 200 && removal.data?.blocked === null
    && ['idle', 'done', 'stopped', 'incomplete'].includes(removal.data.state);
}

/** Only for a proved, managed local service without the idle route. */
export async function legacyIdle(settings, status, env, now = Date.now()) {
  try {
    const older = early.has(status.version);
    if (!isLoopbackUrl(settings.url) || (!older && !withWaiting.has(status.version))
        || !serviceQuiet(status, now, older)) return false;
    const { dir, dataDir } = settings.localService;
    if (older) {
      // Live Adds count in flight, resumed leases in active_add_owners. A saved Add can
      // still be between recovery and its lease. Sample again beyond the store cache.
      if (!timestamp(status.started_at_ms) || !timestamp(status.store.measured_at_ms)) return false;
      await timers.setTimeout(DETAILS_TTL_MS);
      const { data } = await retirementStatus(settings, status.version, true);
      if (data?.version !== status.version || data.started_at_ms !== status.started_at_ms
          || !serviceQuiet(data, now, older) || !timestamp(data.store.measured_at_ms)
          || data.store.measured_at_ms <= status.store.measured_at_ms) return false;
    }
    if (!await workFinished(settings, older, now)) return false;
    if (!clientsQuiet(dataDir, now, older)) return false;
    const folders = new Set([dir, ...stateFolders(settings.stateDir, env, strict)]);
    for (const folder of folders) if (!folderQuiet(folder, now)) return false;
    const hook = optional(path.join(dir, 'update-hook'));
    return !hook || (hook.isFile() && quiet(hook.mtimeMs, now));
  } catch {
    return false;
  }
}
