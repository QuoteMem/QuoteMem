// Read the public npm package document. Nothing from the registry is a command.
import { execFile, spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { gunzipSync } from 'node:zlib';

import { checkParents, readOwn } from './files.mjs';
import { flushFolder, openExclusive } from './lock.mjs';
import { homeDir } from './proc.mjs';
import { isVersion } from './release.mjs';

const MIB = 1024 * 1024;
const MAX_DOWNLOAD = 16 * MIB;
const MAX_ARCHIVE = 64 * MIB;
const MAX_FILE = 4 * MIB;
const MAX_FILES = 2048;
const MAX_REDIRECTS = 3;
const MAX_LOCATION = 16 * 1024;
const TIMEOUT_MS = 120_000;
const tarball = Symbol('tarball');
const keys = ['registry', 'proxy', 'https-proxy', 'noproxy', 'cafile', 'offline'];

function refuse(code = 'package') {
  throw Object.assign(new Error(code), { code });
}

// Desktop installations can have Node alone. Read only the npm settings for
// public downloads. Ambiguous or unreadable settings must not select a default.
function withoutNpm(home, config) {
  const overrides = Object.create(null);
  for (const [name, value] of Object.entries(config)) {
    overrides[name.slice('npm_config_'.length).toLowerCase().replaceAll('_', '-')] = value;
  }
  const settings = Object.assign(Object.create(null), {
    registry: 'https://registry.npmjs.org/', offline: 'false',
  });
  const local = (file) => {
    if (!file || /\$\{/.test(file)) refuse('network');
    return path.resolve(home, file.replace(/^~[/\\]/, ''));
  };
  const user = local(overrides.userconfig ?? '.npmrc');
  const files = [];
  if (overrides.globalconfig !== undefined) files.push(local(overrides.globalconfig));
  if (overrides.userconfig !== undefined || fs.lstatSync(user, { throwIfNoEntry: false })) {
    files.push(user);
  }
  for (const file of files) {
    const stat = fs.statSync(file);
    if (!stat.isFile() || stat.size > 64 * 1024) refuse('network');
    const text = new TextDecoder('utf-8', { fatal: true }).decode(readOwn(file));
    if (text.includes('\0')) refuse('network');
    for (const raw of text.split(/[\r\n]/)) {
      const line = raw.trim();
      if (!line || /^[#;]/.test(line)) continue;
      const match = /^([^\s="'\[\]]+)(\[\])?\s*=\s*(.*)$/.exec(line);
      if (!match) refuse('network');
      const key = match[1].toLowerCase();
      if (!keys.includes(key)) continue;
      if (match[2] && key !== 'noproxy') refuse('network');
      let value = match[3];
      if (value.startsWith('"')) value = JSON.parse(value);
      else if (value.startsWith("'") && value.endsWith("'")) value = value.slice(1, -1);
      else value = value.split(/[;#]/, 1)[0].trim();
      if (match[2] && settings[key]) value = settings[key] + ',' + value;
      settings[key] = value;
    }
  }
  Object.assign(settings, overrides);
  if (settings.cafile !== undefined) settings.cafile = local(settings.cafile);
  return keys.map((key) => {
    const value = settings[key] ?? '';
    if (/\$\{|[\0\r\n]/.test(value)) refuse('network');
    return value;
  });
}

function npmSettings(home, base, config, system) {
  const windows = process.platform === 'win32';
  const command = windows ? 'npm.cmd' : 'npm';
  const dirs = (base.PATH ?? base.Path ?? '').split(path.delimiter);
  const present = dirs.some((dir) => path.isAbsolute(dir)
    && fs.statSync(path.join(dir, command), { throwIfNoEntry: false })?.isFile());
  if (!present) return withoutNpm(home, config);
  const args = ['config', 'get', ...keys, '--global', '--no-update-notifier',
    '--logs-max=0', '--no-timing', '--loglevel=silent'];
  // npm can prune every old log even when creation is off.
  config.npm_config_logs_dir = path.join(home, '.quotemem', '.npm-' + randomUUID());
  // Node cannot start npm.cmd without a shell. Pass only fixed words.
  if (windows) args.unshift('/d', '/v:off', '/c', command);
  const result = spawnSync(windows ? path.join(system, 'cmd.exe') : command, args, {
    env: { ...base, ...config }, cwd: home, windowsHide: true, timeout: 30_000,
    stdio: ['ignore', 'pipe', 'ignore'], encoding: 'utf8', maxBuffer: 64 * 1024,
  });
  if (result.status !== 0) refuse('network');
  const lines = result.stdout.trimEnd().split(/\r?\n/);
  if (lines.length !== keys.length) refuse('network');
  return keys.map((key, i) => {
    if (!lines[i].startsWith(key + '=')) refuse('network');
    const value = lines[i].slice(key.length + 1);
    return value === 'null' ? '' : value;
  });
}

// Read user and global settings outside the agent's project. A project .npmrc
// must never get to choose the program installed for all projects.
function registry(env) {
  const home = homeDir(env);
  const base = Object.fromEntries(Object.entries(env).filter(([name]) =>
    /^(path|systemroot|comspec|pathext|appdata|localappdata|temp|tmp|tmpdir)$/i.test(name)));
  Object.assign(base, { HOME: home, USERPROFILE: home });
  const config = Object.fromEntries(Object.entries(env).filter(([name]) =>
    /^npm_config_(registry|proxy|https[_-]proxy|noproxy|cafile|offline|userconfig|globalconfig)$/i
      .test(name)));
  const windows = process.platform === 'win32';
  const system = path.join(base.SystemRoot || env.SystemRoot || 'C:\\Windows', 'System32');
  const values = npmSettings(home, base, config, system);
  const [address, proxy, secureProxy, noProxy, ca, offline] = values;
  if (offline !== 'false' || !/^https?:\/\/[^\s/\\][^\s\\]*$/i.test(address)) refuse('network');
  const url = new URL(address);
  if (url.username || url.password || url.search || url.hash) refuse('network');
  const local = ['127.0.0.1', '[::1]', 'localhost'].includes(url.hostname);
  if (url.protocol !== 'https:' && !(url.protocol === 'http:' && local)) refuse('network');
  if (!url.pathname.endsWith('/')) url.pathname += '/';
  const common = proxy || env.http_proxy || env.HTTP_PROXY || env.all_proxy || env.ALL_PROXY;
  const via = url.protocol === 'https:'
    ? secureProxy || proxy || env.https_proxy || env.HTTPS_PROXY || common : common;
  const options = { ...base, no_proxy: noProxy || env.no_proxy || env.NO_PROXY || '' };
  if (!local && via && via !== 'false') {
    options.http_proxy = options.https_proxy = via;
  }
  if (ca) options.CURL_CA_BUNDLE = ca;
  const curl = windows ? path.join(system, 'curl.exe') : 'curl';
  return { url, curl, options };
}

// Node 20 has no built-in proxy agent. Give curl only a quoted URL on stdin.
// Inspect each redirect here before curl can send a request with user info.
function throughProxy(url, limit, { curl, options }, signal) {
  const args = ['-q', '--silent', '--fail', '--globoff', '--max-filesize', String(limit),
    '--proto', url.protocol === 'https:' ? '=https' : '=http',
    '--write-out', '\\n%{redirect_url}%{http_code}', '--config', '-'];
  return new Promise((resolve, reject) => {
    const child = execFile(curl, args, {
      env: options, cwd: options.HOME, signal,
      windowsHide: true, encoding: 'buffer', maxBuffer: limit + MAX_LOCATION + 4,
    }, (error, data) => {
      if (error) return reject(new Error('network'));
      const end = data.lastIndexOf(10);
      if (end < 0 || end > limit || data.length - end < 4) return reject(new Error('network'));
      resolve({
        status: Number(data.subarray(-3).toString()),
        location: data.subarray(end + 1, -3).toString(),
        bytes: data.subarray(0, end),
      });
    });
    child.stdin.on('error', () => {}); // The exit and status check report a failed transfer.
    child.stdin.end('url = ' + JSON.stringify(url.href) + '\n');
  });
}

async function direct(url, limit, signal) {
  if (process.env.NODE_TLS_REJECT_UNAUTHORIZED === '0') refuse('network');
  const reply = await fetch(url, { redirect: 'manual', signal });
  if (reply.status !== 200) {
    await reply.body?.cancel();
    return { status: reply.status, location: reply.headers.get('location') };
  }
  if (Number(reply.headers.get('content-length')) > limit) {
    await reply.body?.cancel();
    refuse('network');
  }
  const data = Buffer.allocUnsafe(limit);
  let size = 0;
  for await (const part of reply.body) {
    if (size + part.length > limit) refuse('network');
    data.set(part, size);
    size += part.length;
  }
  return { status: reply.status, bytes: data.subarray(0, size) };
}

async function download(url, limit, route) {
  const signal = AbortSignal.timeout(TIMEOUT_MS);
  const proxy = route.options.http_proxy || route.options.CURL_CA_BUNDLE;
  for (let hops = 0; ; hops++) {
    const { status, location, bytes } = proxy
      ? await throughProxy(url, limit, route, signal) : await direct(url, limit, signal);
    if (status === 200) return bytes;
    if (hops >= MAX_REDIRECTS || ![301, 302, 303, 307, 308].includes(status)
        || !location || location.length > MAX_LOCATION) refuse('network');
    const next = new URL(location, url);
    // Only a registry on loopback can start with HTTP. Keep that exception on its origin.
    const local = next.protocol === 'http:' && next.origin === url.origin;
    if (next.username || next.password || (next.protocol !== 'https:' && !local)) refuse('network');
    limit -= bytes?.length ?? 0;
    if (!limit) refuse('network');
    url = next;
  }
}

/** Look up the latest and installed versions in the same package document. */
export async function registryReleases(env = process.env) {
  let document;
  try {
    const route = registry(env);
    const data = await download(new URL('quotemem', route.url), 4 * MIB, route);
    document = JSON.parse(data.toString('utf8'));
  } catch {
    // Native errors may contain registry or proxy settings.
    refuse('network');
  }
  if (document?.name !== 'quotemem') refuse();
  const get = (version) => releaseRecord(document, version);
  const latest = get(document['dist-tags']?.latest);
  if (!latest) refuse();
  return { latest, get };
}

export async function latestRelease(env = process.env) {
  return (await registryReleases(env)).latest;
}

function releaseRecord(document, version) {
  if (!isVersion(version)) return null;
  const item = document.versions?.[version];
  const date = document.time?.[version];
  const publishedAt = typeof date === 'string'
    && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(date)
    ? Date.parse(date) : NaN;
  if (item?.name !== 'quotemem' || item.version !== version || !Number.isFinite(publishedAt)) {
    return null;
  }
  const release = {
    version, publishedAt, deprecated: Boolean(item.deprecated),
    integrity: typeof item.dist?.integrity === 'string' ? item.dist.integrity : null,
  };
  Object.defineProperty(release, tarball, { value: item.dist?.tarball });
  return release;
}

function octal(header, start, length) {
  const value = header.toString('latin1', start, start + length);
  if (!/^ *[0-7]+[ \0]*$/.test(value)) refuse();
  return Number.parseInt(value, 8);
}

// Accept npm's portable ustar subset only. No links, device files, extension
// headers, alternate path fields or platform-dependent path spellings.
function entries(bytes) {
  const data = gunzipSync(bytes, { maxOutputLength: MAX_ARCHIVE });
  if (data.length % 512) refuse();
  const files = new Map();
  let at = 0;
  while (at < data.length) {
    const header = data.subarray(at, at + 512);
    if (!header.some(Boolean)) break;
    if (files.size >= MAX_FILES || header[156] !== 48
        || header.toString('latin1', 257, 265) !== 'ustar\x0000'
        || header.subarray(157, 257).some(Boolean) || header.subarray(345, 500).some(Boolean)) {
      refuse();
    }
    const sum = header.reduce((n, byte, i) => n + (i >= 148 && i < 156 ? 32 : byte), 0);
    if (sum !== octal(header, 148, 8)) refuse();
    const size = octal(header, 124, 12);
    const mode = octal(header, 100, 8) & 0o111 ? 0o700 : 0o600;
    at += 512;
    if (size > MAX_FILE || at + size > data.length) refuse();
    const name = header.toString('latin1', 0, 100).replace(/\0+$/, '');
    const [root, ...parts] = name.split('/');
    if (root !== 'package' || parts.length < 1 || parts.length > 12) refuse();
    for (const part of parts) {
      if (!/^[a-z0-9_.@-]+$/i.test(part) || part.endsWith('.')
          || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(part)) refuse();
    }
    const key = parts.join('/').toLowerCase();
    if (files.has(key)) refuse();
    files.set(key, { parts, mode, body: data.subarray(at, at + size) });
    at += Math.ceil(size / 512) * 512;
  }
  if (data.length - at < 1024 || data.subarray(at).some(Boolean)) refuse();
  if (files.get('package.json')?.parts[0] !== 'package.json') refuse();
  return files.values();
}

/** Fill a private empty staging directory. The caller publishes it or discards it. */
export async function fetchRelease(release, directory, env = process.env) {
  if (release.deprecated || !isVersion(release.version)) refuse();
  if (!/^sha512-[A-Za-z0-9+/]{86}==$/.test(release.integrity)) refuse('integrity');
  if (typeof release[tarball] !== 'string' || !release[tarball]) refuse();
  let bytes;
  try {
    const route = registry(env);
    const named = new URL(release[tarball], route.url);
    if (named.username || named.password || !['http:', 'https:'].includes(named.protocol)) refuse();
    const url = named.host === route.url.host ? named
      : new URL(`quotemem/-/quotemem-${release.version}.tgz`, route.url);
    if (url.origin !== route.url.origin || !url.pathname.startsWith(route.url.pathname)) refuse();
    bytes = await download(url, MAX_DOWNLOAD, route);
  } catch {
    refuse('network');
  }
  const digest = createHash('sha512').update(bytes).digest('base64');
  if ('sha512-' + digest !== release.integrity) refuse('integrity');
  let files;
  try {
    files = entries(bytes);
  } catch {
    refuse();
  }
  directory = path.resolve(directory);
  checkParents(directory);
  if (!fs.lstatSync(directory).isDirectory() || fs.readdirSync(directory).length) refuse();
  const folders = new Set([directory]);
  for (const { parts, mode, body } of files) {
    const file = path.join(directory, ...parts);
    checkParents(file);
    fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
    const fd = openExclusive(file, mode);
    try {
      fs.writeFileSync(fd, body);
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    for (let dir = path.dirname(file); !folders.has(dir); dir = path.dirname(dir)) {
      folders.add(dir);
    }
  }
  for (const folder of folders) flushFolder(folder);
}
