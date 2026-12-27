// Settings shared by every QuoteMem adapter.
//
// Order of precedence: the host's own plugin config (behaviour settings only),
// then QUOTEMEM_* environment variables, the plugin file, then defaults. The service
// URL, user id, auth mode and token come from the environment (the token
// also from a file, see token.mjs) only, so the automatic layer and the MCP
// tools always act on the same memory. Nothing here throws: out-of-range
// numbers are clamped and a fatal problem is reported in `problem`.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { writableFolder } from './files.mjs';
import { writeFileAtomic } from './lock.mjs';
import {
  MAX_ENV_BYTES, SERVICE_RELEASE, plainHttpUrl, readLines, serviceUrl, setAddress, settingsFile,
  setupNote,
} from './autostart.mjs';
import { thisComputerByName } from './listener.mjs';
import { homeDir } from './proc.mjs';
import { destination } from './token.mjs';

export const MAX_ID_CHARS = 1024;
// Fetch rejects these ports before dispatch, even for a loopback address.
const BLOCKED_PORTS = new Set([
  1, 7, 9, 11, 13, 15, 17, 19, 20, 21, 22, 23, 25, 37, 42, 43, 53, 69, 77, 79, 87, 95,
  101, 102, 103, 104, 109, 110, 111, 113, 115, 117, 119, 123, 135, 137, 139, 143, 161, 179,
  389, 427, 465, 512, 513, 514, 515, 526, 530, 531, 532, 540, 548, 554, 556, 563, 587, 601,
  636, 989, 990, 993, 995, 1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060, 5061, 6000,
  6566, 6665, 6666, 6667, 6668, 6669, 6679, 6697, 10080,
]);

export function blockedPort(port) {
  return BLOCKED_PORTS.has(port);
}

export const BLOCKED_PORT_PROBLEM = 'Browsers and plugins block this port. '
  + 'Choose another port for the service';

// A QUOTEMEM_URL whose authority is not plain (autostart.mjs PLAIN_HTTP_URL).
export const PLAIN_URL_PROBLEM = 'QUOTEMEM_URL is not a valid URL: after http:// or https:// it needs a plain host name or address, written in full (no trailing dot on an address, no shortened or hex address), and an optional :port, with no backslash, space or other special character';
// How long a forget may keep waiting while the service answers
// `429 delivery_busy`. The service holds a job back so for several reasons;
// the longest is a session's new batch held while an earlier one completes
// after a forget, which can take about two hours.
export const CAPTURE_BUSY_MAX_WAIT_MS = 9_000_000;
// The longest wait of a queued job the background sender stays for: more than
// the longest backoff, so a queue goes on without another chat.
export const FLUSHER_MAX_WAIT_MS = 600_000;
const AUTH_MODES = new Set(['bearer', 'token', 'x-api-key']);

export const OFF = new Set(['0', 'off', 'false', 'no', 'none', 'disabled']);
export const ON = new Set(['1', 'on', 'true', 'yes', 'enabled']);
/** The relevance `always` recall asks of a hit by default (see resolveSettings). */
const ALWAYS_MIN_SCORE = 0.3;
// The smallest recall budget: the block's own text (its header, notice, both
// status notes and the room it keeps) takes about 2,000 characters, so a
// smaller budget could leave no room for a hit and turn recall off.
export const MIN_INJECT_CHARS = 2500;

// The header that names the tool a request comes from (the memory console
// shows which agents use the memory): `<tool>[/<version>]`.
export const CLIENT_HEADER = 'x-quotemem-client';
const CLIENT_TOOL = /^(?:[a-z0-9][a-z0-9._:-]{0,47}|mcp:[\w.!~*'()%-]+)$/;
const CLIENT_VERSION = /^[0-9A-Za-z._+-]{1,32}$/;

/**
 * The client id a tool sends in CLIENT_HEADER: `tool/version`, `tool` when
 * the version is not a plain version string, null when the tool id is not a
 * plain id (lower-case letters, digits and `._:-`, at most 48 characters) and
 * not `mcp:` with the name an MCP client gave, percent-encoded.
 */
export function clientId(tool, version) {
  const name = typeof tool === 'string' ? tool : '';
  if (!CLIENT_TOOL.test(name)) return null;
  return typeof version === 'string' && CLIENT_VERSION.test(version) ? `${name}/${version}` : name;
}

export function present(value) {
  return value !== undefined && value !== null && value !== '';
}

export function integer(value, fallback, min, max) {
  const n = typeof value === 'number' ? value : Number.parseInt(String(value ?? '').trim(), 10);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, Math.trunc(n)));
}

export function flag(value, fallback) {
  if (typeof value === 'boolean') return value;
  const text = String(value ?? '').trim().toLowerCase();
  if (ON.has(text)) return true;
  if (OFF.has(text)) return false;
  return fallback;
}

/** User IDs count Unicode code points, each at most two UTF-16 code units. */
export function limitedUser(value) {
  if (value.length <= MAX_ID_CHARS) return value;
  return [...value.slice(0, 2 * MAX_ID_CHARS)].slice(0, MAX_ID_CHARS).join('');
}

// Python str.strip() preserves U+FEFF and also strips the ASCII information separators.
const NAME_SPACE = /[\p{White_Space}\u001c-\u001f]/u;

function trimName(value) {
  let first = 0;
  let end = value.length;
  while (first < end && NAME_SPACE.test(value[first])) first += 1;
  while (end > first && NAME_SPACE.test(value[end - 1])) end -= 1;
  return value.slice(first, end);
}

/** The service normalizes only the reserved prefix (agent/users.py dataset_name). */
export function datasetName(value, { allowBare = false } = {}) {
  if (typeof value !== 'string') return null;
  let name = allowBare ? value : null;
  const colon = limitedUser(value).search(/[:\ufe13\ufe55\uff1a]/u);
  if (colon >= 0) {
    const word = value.slice(0, colon).normalize('NFKC')
      .replace(/[\p{Cf}\p{Default_Ignorable_Code_Point}\u2800]/gu, '');
    if (trimName(word).toLowerCase() === 'dataset') name = value.slice(colon + 1);
  }
  return name === null ? null : trimName(name);
}

export function osUser() {
  try {
    const user = os.userInfo().username;
    return typeof user === 'string' && user && limitedUser(user) === user ? user : null;
  } catch {
    return null;
  }
}

const loaded = new WeakMap();
// The names the plugins, their tools and their commands read from an agent's
// environment or from the plugin file. The service's own settings are not
// among them: it does not read this file (src/quotemem/core/settings_table.py
// lists every name, and tests/unit/test_settings_docs.py compares the two).
const PLUGIN_SETTINGS = new Set(`
  URL TOKEN TOKEN_FILE HTTP_AUTH_SECRET HTTP_AUTH_MODE USER_ID SESSION_ID TIMEOUT_MS
  AUTO AUTOSTART DATA_DIR ENV_FILE STATE_DIR DEBUG NODE HOOK MCP_SERVER SKILL_ROOT
  CAPTURE_EVERY CAPTURE_ASSISTANT CAPTURE_TIMEOUT_MS CAPTURE_MAX_ATTEMPTS
  CAPTURE_MAX_AGE_MS CAPTURE_BUSY_MAX_WAIT_MS CAPTURE_QUEUE_MAX CAPTURE_RETRY_BASE_MS
  FLUSHER_MAX_WAIT_MS IDLE_FLUSH_MS INCLUDE_SUBAGENTS MAX_MESSAGE_CHARS
  RECALL RECALL_GATE RECALL_MIN_CHARS RECALL_MIN_SCORE RECALL_REPEAT_TURNS
  RECALL_TIMEOUT_MS TOP_K MAX_INJECT_CHARS QUERY_MAX_CHARS SEARCH_OPTIONS
  FORGET FORGET_TIMEOUT_MS CURSOR_PROMPT_CONTEXT SESSION_DIGEST GOOSE_MOIM_FILE
`.trim().split(/\s+/).map((name) => 'QUOTEMEM_' + name));

export function pluginEnvFile(env = process.env) {
  return env.QUOTEMEM_ENV_FILE || path.join(homeDir(env), '.quotemem', 'env');
}

export function parseEnvFile(text, notes = []) {
  const { values, unread } = readLines(text, { plugin: true });
  if (unread.length) notes.push('Unreadable plugin settings on lines ' + unread.join(', '));
  const said = Object.entries(values).filter(([name]) => /^QUOTEMEM_[A-Z0-9_]{1,64}$/.test(name));
  for (const [name, value] of said) {
    if (!PLUGIN_SETTINGS.has(name)) {
      notes.push(name + ' in the plugin settings file is not a setting of the plugins '
        + 'and does nothing');
    } else if (value.includes('\ufffd')) {
      notes.push(name + ' in the plugin settings file holds characters that are not UTF-8. '
        + 'Save the file as UTF-8');
    }
  }
  return Object.fromEntries(said);
}

/**
 * Setup replaces only its own entry: every other line keeps its text. An
 * unreadable file stays untouched.
 */
export function writePluginUser(file, user) {
  file = path.join(writableFolder(path.dirname(file)), path.basename(file));
  const lines = (settingsFile(file)?.bytes ?? Buffer.alloc(0)).toString('latin1').split('\n')
    .filter((line) => !/^\s*(?:export\s+)?QUOTEMEM_USER_ID\s*=/.test(line));
  while (lines.at(-1)?.trim() === '') lines.pop();
  const text = Buffer.concat([
    Buffer.from(lines.map((line) => line + '\n').join(''), 'latin1'),
    Buffer.from('QUOTEMEM_USER_ID=' + user + '\n'),
  ]);
  if (text.length > MAX_ENV_BYTES || /[\r\n\0]/.test(user)
      || parseEnvFile(text.toString()).QUOTEMEM_USER_ID !== user) {
    throw new Error('Cannot save the memory name in the plugin settings file');
  }
  writeFileAtomic(file, text);
}

/**
 * Host options and environment win. The file fills only missing settings.
 * `notes` says what in it does not count. `problem` is set when nothing of it
 * can be read: what it turns off is then not known, so memory stays off. It is
 * also set when the memory name that counts is not UTF-8, wherever it stands:
 * the text it reads as is another name, and nobody's memory is kept under it.
 */
export function hostEnv(base = process.env) {
  if (loaded.has(base)) return loaded.get(base);
  const env = { ...base };
  const notes = [];
  let file = { bytes: Buffer.alloc(0), mode: 0 };
  let problem = null;
  try {
    file = settingsFile(pluginEnvFile(base)) ?? file;
  } catch (error) {
    const reason = error.reason ?? 'cannot be read';
    problem = `the plugin settings file ${pluginEnvFile(base)} ${reason}; `
      + 'the agents use no memory until it can be read';
  }
  const values = parseEnvFile(new TextDecoder().decode(file.bytes), notes);
  if ((values.QUOTEMEM_TOKEN || values.QUOTEMEM_HTTP_AUTH_SECRET)
      && (file.mode & 0o077) !== 0 && process.platform !== 'win32') {
    notes.push('Other users can read the plugin token file. Run chmod 600 on it');
  }
  const auth = ['QUOTEMEM_TOKEN', 'QUOTEMEM_HTTP_AUTH_SECRET', 'QUOTEMEM_TOKEN_FILE'];
  const configured = auth.some((name) => present(base[name]));
  for (const [name, value] of Object.entries(values)) {
    if (!present(env[name]) && present(value) && !(configured && auth.includes(name))) {
      env[name] = value;
    }
  }
  if (!auth.some((name) => present(env[name])) && base.GEMINI_CLI_QUOTEMEM_TOKEN) {
    env.QUOTEMEM_TOKEN = base.GEMINI_CLI_QUOTEMEM_TOKEN;
  }
  const timeout = String(env.QUOTEMEM_TIMEOUT_MS ?? '').trim();
  if (timeout && (!/^\d+$/.test(timeout) || Number(timeout) < 1000
      || Number(timeout) > 2147483647)) {
    notes.push('QUOTEMEM_TIMEOUT_MS needs milliseconds from 1000 to 2147483647. Using 1800000');
    delete env.QUOTEMEM_TIMEOUT_MS;
  }
  if (present(env.QUOTEMEM_AUTO) && !['0', '1'].includes(env.QUOTEMEM_AUTO)) {
    notes.push('QUOTEMEM_AUTO needs 0 or 1. Using 0');
    delete env.QUOTEMEM_AUTO;
  }
  const savedUser = !base.QUOTEMEM_USER_ID && !!env.QUOTEMEM_USER_ID;
  if (!problem && env.QUOTEMEM_USER_ID?.includes('\ufffd')) {
    // A launcher hands the server what the file gave as its environment.
    const where = env.QUOTEMEM_USER_ID === values.QUOTEMEM_USER_ID
      ? `the plugin settings file ${pluginEnvFile(base)}` : 'the environment of this program';
    problem = `QUOTEMEM_USER_ID in ${where} is not UTF-8 text; `
      + 'the agents use no memory until it is';
  }
  const result = { env, notes, problem, savedUser };
  loaded.set(env, result);
  return result;
}

export function resolveUser(base = process.env) {
  const { env, savedUser } = hostEnv(base);
  let userId = env.QUOTEMEM_USER_ID;
  let source = savedUser ? 'setup' : 'env';
  if (!userId) { userId = osUser(); source = 'os'; }
  if (!userId) { userId = 'default'; source = 'default'; }
  return { userId: limitedUser(String(userId)), source };
}

/**
 * Resolve the adapter settings.
 * @param {object} config - the host's plugin config (all fields optional).
 * @param {object} env - the process environment.
 * @param {{defaultStateDir?: string, configName?: string, client?: string, version?: string}} host -
 *   the folder used when QUOTEMEM_STATE_DIR is unset (default
 *   `~/.quotemem/default`), how warnings name the host config (default
 *   "plugin config"), and the tool id (`claude-code`, `codex`, ...) and
 *   version every request names in CLIENT_HEADER (`settings.client`, see
 *   clientId; the version defaults to this package's, SERVICE_RELEASE).
 * @returns {object} settings; `problem` is set when automatic memory must stay off,
 *   `problemCode` names a reason safe to log. Only a problem from hostEnv
 *   means the plugin does not know whose memory it is.
 */
export function resolveSettings(config = {}, env = process.env, host = {}) {
  const input = hostEnv(env);
  env = input.env;
  const cfg = config && typeof config === 'object' ? config : {};
  const configName = host.configName || 'plugin config';
  const pick = (key, envName) => (present(cfg[key]) ? cfg[key] : present(env[envName]) ? env[envName] : undefined);
  const out = { problem: null, warnings: [...input.notes] };
  const word = (key, name, choices, fallback) => {
    const value = String(pick(key, name) ?? fallback).trim().toLowerCase();
    if (choices.includes(value)) return value;
    out.warnings.push(name + ' has an unknown value. Using ' + fallback);
    return fallback;
  };
  const number = (key, name, fallback, min, max, off = false) => {
    const value = pick(key, name);
    if (!present(value)) return fallback;
    if (off && OFF.has(String(value).trim().toLowerCase())) return 0;
    if (!/^[+-]?\d+$/.test(String(value).trim())) {
      out.warnings.push(name + ' needs an integer. Using ' + fallback);
      return fallback;
    }
    return integer(value, fallback, min, max);
  };
  word(null, 'QUOTEMEM_AUTOSTART', [...ON, ...OFF], 'on');
  const envOnly = ['url', 'userId', 'authMode', 'token'].filter((key) => present(cfg[key]));
  if (envOnly.length > 0) {
    out.warnings.push(`${configName} ${envOnly.join(', ')} ignored; set QUOTEMEM_URL, QUOTEMEM_USER_ID and QUOTEMEM_HTTP_AUTH_MODE in the environment, and QUOTEMEM_TOKEN_FILE for a token file, so the memory tools use the same values`);
  }

  // QUOTEMEM_URL (on the earlier default address it follows the service on
  // this computer: autostart.mjs setAddress), else where the running service
  // on this computer is (serviceUrl), else the default address.
  const found = present(env.QUOTEMEM_URL) ? setAddress(env.QUOTEMEM_URL, env) : serviceUrl(env);
  out.urlSource = found.source;
  const rawUrl = String(found.url).trim();
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      out.problem = 'QUOTEMEM_URL must be an http:// or https:// URL';
    } else if (parsed.username || parsed.password) {
      out.problem = 'QUOTEMEM_URL must not contain credentials; put the token in the file QUOTEMEM_TOKEN_FILE names instead';
    } else if (!plainHttpUrl(rawUrl)) {
      out.problem = PLAIN_URL_PROBLEM;
    } else if (blockedPort(Number(parsed.port))) {
      out.problem = BLOCKED_PORT_PROBLEM + ' and update QUOTEMEM_URL';
      out.problemCode = 'bad-port';
    } else {
      out.url = parsed.href.replace(/\/+$/, '');
      const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(parsed.hostname) || /^(?:[a-z0-9_-]+\.)*localhost\.?$/.test(parsed.hostname);
      if (thisComputerByName(parsed.hostname)) {
        out.warnings.push(`QUOTEMEM_URL names this computer by the host name ${parsed.hostname}; the plugins use its loopback address for the listener check and requests`);
      } else if (parsed.protocol === 'http:' && !loopback) {
        out.warnings.push('QUOTEMEM_URL uses plain http to a non-loopback host; the token is sent unencrypted');
      }
    }
  } catch {
    out.problem = 'QUOTEMEM_URL is not a valid URL';
  }

  // The token never comes from the host config: QUOTEMEM_TOKEN, then
  // QUOTEMEM_HTTP_AUTH_SECRET, then the file QUOTEMEM_TOKEN_FILE names, then
  // the service's own token for a service on this computer (token.mjs). So
  // it need not be exported where an agent starts. Once the service was set
  // up with `quotemem setup`, a token that does not exist yet is read after
  // the service, started on demand, creates it (`localService`, autostart.mjs).
  const token = destination(env, out.problem ? null : out.url);
  out.localService = token.localService;
  out.token = token.token;
  out.tokenSource = token.source;
  out.store = token.store;
  if (token.storeLocation) out.storeLocation = token.storeLocation;
  if (!out.problem && token.problem) {
    out.problem = token.problem;
  } else if (!out.problem && !out.token && !out.localService?.autostart) {
    out.problem = out.localService?.configured
      ? 'no token: the memory service has not created its token yet, and QUOTEMEM_AUTOSTART is off; start it once with `quotemem serve`'
      : out.localService
      ? out.localService.problem ?? `no token and no memory service set up. ${setupNote('no-setup')}`
      : 'no token; for a service on another computer, copy its token (`quotemem serve` keeps it in <data-dir>/token) into a private file and set QUOTEMEM_TOKEN_FILE to that file';
  } else if (!out.problem && !out.token) {
    // set up and not started yet: the token is read once the service exists
  } else if (!out.problem && !/^[\x21-\x7e]+$/.test(out.token)) {
    out.problem = 'the token must be printable ASCII without spaces';
  }
  out.authMode = String(env.QUOTEMEM_HTTP_AUTH_MODE || 'bearer').trim().toLowerCase();
  if (!out.problem && !AUTH_MODES.has(out.authMode)) out.problem = 'QUOTEMEM_HTTP_AUTH_MODE must be bearer, token or x-api-key';

  const user = resolveUser(env);
  out.userId = user.userId;
  out.userSource = user.source;

  const recall = word('recall', 'QUOTEMEM_RECALL', ['always', 'gated', ...OFF], 'gated');
  out.recall = recall === 'always' ? 'always' : OFF.has(recall) ? 'off' : 'gated';
  // The agent service answers at most 20 hits (its own default is 10); recall
  // inserts 5, so the injected block stays small.
  out.topK = number('topK', 'QUOTEMEM_TOP_K', 5, 1, 20);
  out.maxInjectChars = number(
    'maxInjectChars', 'QUOTEMEM_MAX_INJECT_CHARS', 4000, MIN_INJECT_CHARS, 50_000
  );
  out.recallTimeoutMs = number('recallTimeoutMs', 'QUOTEMEM_RECALL_TIMEOUT_MS', 3000, 100, 15_000);
  const minScoreSet = pick('recallMinScore', 'QUOTEMEM_RECALL_MIN_SCORE');
  const minScore = Number(minScoreSet);
  // The agent service's score is a relevance in [0, 1), not scaled to the
  // best hit, and the service delivers no hit below 0.25:
  // gated mode adds no threshold of its own (null). `always` mode searches
  // on every message, coding requests included, and asks for 0.3, a step
  // above the service's floor, so fewer hits that only share a topic go in.
  // A number from 0 to below 1 is used as given; any other value is reported
  // and the default applies (1 or more would keep every hit out). A hit
  // without a score passes only in gated mode.
  const minScoreOk = present(minScoreSet) && Number.isFinite(minScore)
    && minScore >= 0 && minScore < 1;
  if (present(minScoreSet) && !minScoreOk) {
    out.warnings.push(
      `QUOTEMEM_RECALL_MIN_SCORE must be a relevance from 0 to below 1; the value is ignored`
    );
  }
  out.recallMinScore = minScoreOk ? minScore : out.recall === 'always' ? ALWAYS_MIN_SCORE : null;
  // `questions`: a plain first-person statement ("I prefer Rust") does not
  // trigger a search unless the message asks something; `broad` also
  // searches on such statements.
  out.recallGate = word('recallGate', 'QUOTEMEM_RECALL_GATE', ['questions', 'broad'], 'questions');
  out.recallRepeatTurns = number(
    'recallRepeatTurns', 'QUOTEMEM_RECALL_REPEAT_TURNS', 10, 1, 10_000
  );
  out.recallMinChars = number(null, 'QUOTEMEM_RECALL_MIN_CHARS', 2, 1, 1000);
  out.queryMaxChars = number(null, 'QUOTEMEM_QUERY_MAX_CHARS', 2000, 100, 100_000);
  const options = pick('searchOptions', 'QUOTEMEM_SEARCH_OPTIONS');
  out.searchOptions = (Array.isArray(options) ? options : String(options ?? '').split(','))
    .map((option) => String(option).trim())
    .filter(Boolean);

  out.captureEvery = number('captureEvery', 'QUOTEMEM_CAPTURE_EVERY', 3, 0, 1000, true);
  const envEvery = String(env.QUOTEMEM_CAPTURE_EVERY ?? '').trim().toLowerCase();
  if (out.captureEvery === 0 && !(OFF.has(envEvery))) {
    // The MCP server sees only the environment: it keeps quotemem_add hidden.
    out.warnings.push(`capture is off through the ${configName}, so quotemem_add stays hidden; set QUOTEMEM_CAPTURE_EVERY=off instead`);
  }
  out.idleFlushMs = number('idleFlushMs', 'QUOTEMEM_IDLE_FLUSH_MS', 300_000, 0, 86_400_000, true);
  out.captureAssistant = word(
    'captureAssistant', 'QUOTEMEM_CAPTURE_ASSISTANT', ['none', 'final'], 'final'
  );
  out.maxMessageChars = number(
    'maxMessageChars', 'QUOTEMEM_MAX_MESSAGE_CHARS', 12_000, 200, 500_000
  );
  out.captureTimeoutMs = number(
    'captureTimeoutMs', 'QUOTEMEM_CAPTURE_TIMEOUT_MS', 1_860_000, 1000, 7_200_000
  );
  out.captureMaxAttempts = number('captureMaxAttempts', 'QUOTEMEM_CAPTURE_MAX_ATTEMPTS', 8, 1, 100);
  out.captureMaxAgeMs = number(
    'captureMaxAgeMs', 'QUOTEMEM_CAPTURE_MAX_AGE_MS', 30 * 86_400_000, 60_000, 30 * 86_400_000
  );
  out.captureBusyMaxWaitMs = number(
    'captureBusyMaxWaitMs', 'QUOTEMEM_CAPTURE_BUSY_MAX_WAIT_MS',
    CAPTURE_BUSY_MAX_WAIT_MS, 60_000, 30 * 86_400_000
  );
  out.captureQueueMax = number('captureQueueMax', 'QUOTEMEM_CAPTURE_QUEUE_MAX', 10_000, 1, 10_000);
  out.retryBaseMs = number('retryBaseMs', 'QUOTEMEM_CAPTURE_RETRY_BASE_MS', 5000, 10, 600_000);
  out.includeSubagents = ON.has(word(
    'includeSubagents', 'QUOTEMEM_INCLUDE_SUBAGENTS', [...ON, ...OFF], 'off'
  ));
  // Whether a Cursor prompt hook adds recall and forget notes to the turn:
  // `auto` on Cursor versions known to read it (native.mjs), `on`, `off`.
  const cursorContext = word(
    'cursorPromptContext', 'QUOTEMEM_CURSOR_PROMPT_CONTEXT', ['auto', ...ON, ...OFF], 'auto'
  );
  out.cursorPromptContext = ON.has(cursorContext) ? 'on' : OFF.has(cursorContext) ? 'off' : 'auto';
  out.debug = ON.has(word(null, 'QUOTEMEM_DEBUG', [...ON, ...OFF], 'off'));

  // Silent forget: a user message that asks to forget something is carried
  // out through forget by statement (`auto`), or the plugin starts none (`off`).
  const forget = word('forget', 'QUOTEMEM_FORGET', ['auto', ...OFF], 'auto');
  out.forget = OFF.has(forget) ? 'off' : 'auto';
  // How long the user's turn waits for its silent forget, from the moment
  // the message arrived. A forget asks the service's model (about 1 to 5 s),
  // so the wait stays well under a host's 3 s hook budget: a forget not done
  // by then finishes in the background, and the next turn says how it ended.
  out.forgetTimeoutMs = number('forgetTimeoutMs', 'QUOTEMEM_FORGET_TIMEOUT_MS', 1800, 200, 2500);
  // How long a background flusher waits for a batch's next retry before it
  // exits; a later hook starts a new one.
  out.flusherMaxWaitMs = number(
    'flusherMaxWaitMs', 'QUOTEMEM_FLUSHER_MAX_WAIT_MS', FLUSHER_MAX_WAIT_MS, 0, 3_600_000
  );

  const stateDir = pick('stateDir', 'QUOTEMEM_STATE_DIR');
  out.stateDir = writableFolder(present(stateDir)
    ? String(stateDir)
    : host.defaultStateDir || path.join(homeDir(env), '.quotemem', 'default'));
  out.client = clientId(host.client, host.version ?? SERVICE_RELEASE);
  if (input.problem) {
    out.problem = input.problem;
    out.problemCode = 'settings-file';
  }
  return out;
}

/** The settings without the token, warnings or problem: safe to hand to a child process. */
export function publicSettings(settings) {
  const {
    token: _token, warnings: _warnings, problem: _problem, problemCode: _code, ...rest
  } = settings;
  return rest;
}
