// Where the plugin finds the service's token, without the token in an
// agent's environment.
//
// A token exported in the shell that starts an agent is also in the agent's
// own shell tool, where the model can print it (`env`). So the plugin reads
// the token from a file by default. The order:
//
//   QUOTEMEM_TOKEN, then QUOTEMEM_HTTP_AUTH_SECRET
//                         still honoured (the service's own order), never needed
//   QUOTEMEM_TOKEN_FILE   a file holding only the token; `~` and a relative
//                         path are taken from the home folder
//   the service's own   for a service on this computer (a loopback
//   token               QUOTEMEM_URL, the default). When `quotemem setup`
//                         wrote ~/.quotemem/service.env, the plugins start
//                         that service (autostart.mjs) and read the token
//                         where it keeps it: the QUOTEMEM_TOKEN (then
//                         QUOTEMEM_HTTP_AUTH_SECRET) of service.env, else
//                         <its data-dir>/token. Otherwise <data-dir>/token
//                         as `quotemem serve` picks its data folder:
//                         QUOTEMEM_DATA_DIR, else $XDG_DATA_HOME/quotemem,
//                         else ~/.local/share/quotemem
//
// This is the one token reader: the adapters (config.mjs, http.mjs), the
// doctor and the MCP server (integrations/dsh/server.mjs, which loads this
// file from its core folder) all use it. Nothing here throws, and no message
// names the token.
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import { isLoopbackUrl, localService, readEnvFile, serviceDataDir } from './autostart.mjs';
import { readOwn, writableFolder } from './files.mjs';
import { pinnedUrl } from './listener.mjs';
import { createPrivateRecord } from './lock.mjs';
import { homeDir } from './proc.mjs';

const MAX_TOKEN_FILE_BYTES = 4096;

function home(env) {
  return homeDir(env);
}

function fromHome(file, env) {
  return path.resolve(home(env), String(file).trim().replace(/^~(?=$|[\\/])/, home(env)));
}

/** The text of a file that holds only a token, trimmed; '' when it is missing, unreadable or too large. */
export function readTokenFile(file) {
  try {
    const stat = fs.statSync(file);
    if (!stat.isFile() || stat.size > MAX_TOKEN_FILE_BYTES) return '';
    return readOwn(file, 'utf8').trim();
  } catch {
    return '';
  }
}

const printable = (token) => /^[\x21-\x7e]+$/.test(token);

/**
 * The service's own token file on this computer: <data-dir>/token. `local`
 * (autostart.localService) is the service the plugins start, when it is set
 * up: its data folder comes from service.env, not from this environment.
 */
export function serviceTokenFile(env = process.env, local = null) {
  if (local?.configured) return path.join(local.dataDir, 'token');
  const configured = String(env.QUOTEMEM_DATA_DIR ?? '').trim();
  const xdg = String(env.XDG_DATA_HOME ?? '').trim();
  const dir = configured
    ? fromHome(configured, env)
    : path.join(xdg ? fromHome(xdg, env) : path.join(home(env), '.local', 'share'), 'quotemem');
  return path.join(dir, 'token');
}

/**
 * The token of the service on this computer: for the service the plugins
 * start (`local` set up), the one service.env gives it, else the one it
 * created in its data folder; otherwise <data-dir>/token. '' when there is
 * none yet (the service has not started once) or it is not printable.
 */
export function serviceToken(env = process.env, local = null) {
  if (local?.configured) {
    const serviceEnv = readEnvFile(local.envFile);
    const given = serviceEnv?.QUOTEMEM_TOKEN || serviceEnv?.QUOTEMEM_HTTP_AUTH_SECRET || '';
    if (given && printable(given)) return given;
  }
  const token = readTokenFile(serviceTokenFile(env, local));
  return printable(token) ? token : '';
}

/**
 * The token of `settings` read again, for a program that runs on after the
 * service made a new one in its own file. Independent credentials stay fixed.
 */
export function tokenAgain(settings, env = process.env) {
  const local = settings?.localService;
  if (!local) return '';
  if (local.followsStore && settings.tokenSource === 'file') {
    const token = readTokenFile(path.join(local.dataDir, 'token'));
    return printable(token) ? token : '';
  }
  if (!['service', null, undefined].includes(settings.tokenSource)) return '';
  return serviceToken(settings.store ? { QUOTEMEM_DATA_DIR: local.dataDir } : env, local);
}

// The link's own spelling is absent from the target's resolved path.
function linkName(parent, typed, link) {
  if (!link.ino) return typed;
  for (const child of fs.readdirSync(parent, { withFileTypes: true })) {
    if (!child.isSymbolicLink()) continue;
    const name = child.name;
    if (name === typed) return typed;
    const entry = fs.lstatSync(path.join(parent, name), { bigint: true, throwIfNoEntry: false });
    if (entry?.isSymbolicLink() && entry.dev === link.dev && entry.ino === link.ino) return name;
  }
  return typed;
}

// Keep disk names between junctions, including the existing prefix of a new store.
export function storePath(name) {
  if (process.platform !== 'win32') return name;
  let disk = writableFolder(name);
  const tail = [];
  try {
    for (let at = name; at !== disk && at !== path.dirname(at); at = path.dirname(at)) {
      const entry = fs.lstatSync(at, { bigint: true, throwIfNoEntry: false });
      if (entry?.isSymbolicLink()) {
        const parent = path.dirname(at);
        tail.push(linkName(parent, path.basename(at), entry));
        disk = writableFolder(parent);
      } else {
        tail.push(path.basename(disk));
        disk = path.dirname(disk);
      }
    }
    return path.join(disk, ...tail.reverse());
  } catch { return name; }
}

/** The local service with its data folder named as `destination` names it. */
export function localStore(env, url) {
  const local = localService(env, url);
  return local && { ...local, dataDir: storePath(local.dataDir) };
}

const digest = text => createHash('sha256').update(text).digest('hex');

function record(file) {
  const st = fs.lstatSync(file);
  if (!st.isFile() || st.size > 65536 || st.nlink !== 1) return null;
  if (process.platform !== 'win32' && (st.uid !== process.getuid() || (st.mode & 0o077))) {
    return null;
  }
  return JSON.parse(readOwn(file, 'utf8'));
}

// A queue may already hold turns before the first start creates workspace.json.
// Bind it once. Reusing its address gives the next database its own waiting queue.
function queueFor(places, queue, database, reserved) {
  const claims = path.join(places, 'queues');
  try {
    for (;;) {
      if (reserved?.has(queue)) {
        queue = digest(queue);
        continue;
      }
      const file = path.join(claims, queue);
      if (!fs.existsSync(file)) {
        if (!database) return queue;
        try {
          createPrivateRecord(file, JSON.stringify(database));
          return queue;
        } catch (error) {
          if (error.code !== 'EEXIST') throw error;
        }
      }
      const bound = record(file);
      if (bound === database) return queue;
      if (!/^[a-f0-9]{64}$/.test(bound)) break;
      queue = digest(queue);
    }
  } catch { /* An unreadable claim never gives out its queue. */ }
  return digest(JSON.stringify([queue, database]));
}

// Only the service's private receipt on this account can keep the earlier queue.
// A mark copied with a data folder is not sufficient.
function localQueue(folder, dir) {
  const places = path.join(path.dirname(dir), '.local', 'state', 'quotemem');
  let database;
  try {
    const workspace = path.join(folder, 'workspace');
    database = digest(record(path.join(workspace, 'workspace.json')).db_uuid);
    const mark = record(path.join(workspace, 'service-place'));
    if (mark && (mark.restore == null || /^[a-f0-9]{64}$/.test(mark.restore))) {
      const saved = record(path.join(places, database, mark.restore ?? 'route'));
      if (saved?.folder === folder && !saved.pending && saved.mark?.owner === mark.owner
          && saved.mark.generation === mark.generation && /^[a-f0-9]{64}$/.test(saved.queue)) {
        return queueFor(places, saved.queue, database);
      }
    }
  } catch { /* No completed opening here. */ }
  // Match the service's first opening, even if no plugin saw the previous store.
  const queue = digest(folder);
  const reserved = new Set();
  try {
    for (const item of fs.readdirSync(places, { withFileTypes: true })) {
      if (!item.isDirectory() || item.name === database) continue;
      if (!/^[a-f0-9]{64}$/.test(item.name)) continue;
      const route = path.join(places, item.name, 'route');
      if (fs.existsSync(route)) reserved.add(record(route).queue);
    }
  } catch (error) {
    if (error.code !== 'ENOENT') return digest(JSON.stringify([queue, database]));
  }
  return queueFor(places, queue, database, reserved);
}

/** A running sender may outlive its store, even at the same address and with the same token. */
export function currentStore(settings) {
  const local = settings.localService ?? settings.storeLocation;
  if (!settings.store || !local) return true;
  const { dataDir, dir, configured, followsStore } = local;
  if (configured && dir) {
    const home = path.dirname(dir);
    if (storePath(serviceDataDir({ HOME: home, USERPROFILE: home })) !== dataDir) return false;
  }
  return !followsStore || localQueue(dataDir, dir) === settings.store;
}

/**
 * Bind a local sender to the folder supplying its credential, even before first start.
 * A separately supplied credential may address another project. Keep both its address
 * and any explicitly selected data folder in that case.
 */
export function destination(env, url) {
  const local = localService(env, url);
  const found = resolveToken(env, url, local);
  // An alias can reach the same listener without permission to start the service.
  const address = pinnedUrl(url);
  const listener = local ?? (found.token && address !== url ? localService(env, address) : null);
  if (!listener) return { ...found, localService: null };
  const file = serviceTokenFile(env, listener);
  const folder = storePath(path.dirname(file));
  const followsStore = found.source === 'service' || (!found.source && listener.autostart)
    || (found.source === 'file'
      && storePath(fromHome(env.QUOTEMEM_TOKEN_FILE, env)) === storePath(file))
    || (found.source === 'env' && Boolean(env.QUOTEMEM_DATA_DIR)
      && found.token === readTokenFile(file));
  const store = followsStore ? localQueue(folder, listener.dir)
    : listener.configured || env.QUOTEMEM_DATA_DIR
      ? digest(JSON.stringify([folder, address])) : undefined;
  return {
    ...found, localService: local && { ...local, dataDir: folder, followsStore },
    ...(!local && followsStore ? { storeLocation: {
      dir: listener.dir, dataDir: folder, configured: listener.configured, followsStore,
    } } : {}),
    store,
  };
}

/**
 * The token, in the order above.
 * @param {object} env - the environment.
 * @param {string|null} url - the service URL (QUOTEMEM_URL, or the default).
 * @param {object|null} local - autostart.localService(env, url), when known.
 * @returns {{token: string, source: 'env'|'file'|'service'|null, problem: string|null}}
 *   `source`: the environment, QUOTEMEM_TOKEN_FILE or the service's own
 *   file; `problem` when QUOTEMEM_TOKEN_FILE is set but cannot be read.
 */
export function resolveToken(env = process.env, url = null, local = null) {
  const direct = env.QUOTEMEM_TOKEN || env.QUOTEMEM_HTTP_AUTH_SECRET || '';
  if (direct) return { token: direct, source: 'env', problem: null };
  const named = String(env.QUOTEMEM_TOKEN_FILE ?? '').trim();
  if (named) {
    const token = readTokenFile(fromHome(named, env));
    return token
      ? { token, source: 'file', problem: null }
      : { token: '', source: null, problem: 'QUOTEMEM_TOKEN_FILE cannot be read; it must name a file that holds only the service\'s token' };
  }
  if (url && isLoopbackUrl(url)) {
    const token = serviceToken(env, local);
    if (token) return { token, source: 'service', problem: null };
  }
  return { token: '', source: null, problem: null };
}
