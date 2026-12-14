// `quotemem setup`, `status` and `stop`: the memory service on this computer.
//
// QuoteMem runs on the user's own computer. `setup` asks once for the model
// settings and writes them to ~/.quotemem/service.env (mode 0600, in a 0700
// folder); from then on the plugins start the service by themselves when an
// agent needs it (integrations/core/autostart.mjs). Keys are read from
// setup's input (a terminal shows one * per character) or from the
// environment, never from the command line, and are never printed.
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { Writable } from 'node:stream';
import { StringDecoder } from 'node:string_decoder';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { plainHttpUrl } from '../core/autostart.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const core = (name) => import(pathToFileURL(path.join(here, '..', 'core', name)).href);
/** The tool id the npm CLI names in its requests (x-quotemem-client). */
export const CLI_CLIENT = 'quotemem-cli';

export const DASHSCOPE_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1';
/** Where the key of the default and fast presets comes from. */
export const MODEL_STUDIO_CONSOLE = 'https://bailian.console.aliyun.com';

/**
 * The QUOTEMEM_CHAT_REASONING values `setup` writes: `high` asks for
 * thinking at high effort (the service keeps a reasoning reply from being
 * cut off or waiting too long), `off` asks for no thinking, and `none` sends
 * no reasoning parameters, so the provider's default applies. An empty value
 * means `off` to the service. The service owns these names: change them
 * here, and only here, when it does.
 */
export const CHAT_REASONING = Object.freeze({ high: 'high', off: 'off', none: 'none' });

/**
 * The competition configuration: Alibaba Cloud Model Studio (DashScope),
 * one key for both models. The embedding size is the service's default for
 * a new store, 1024, so it is not written.
 */
const COMPETITION = Object.freeze({
  QUOTEMEM_CHAT_BASE_URL: DASHSCOPE_URL,
  QUOTEMEM_CHAT_MODEL: 'deepseek-v4.1-flash-1017',
  QUOTEMEM_CHAT_STRUCTURED_OUTPUT: 'json_object',
  // The model ids replies may report: the name sent, the name without its
  // date, and the gateway's dashed dated snapshots (deepseek-v4-1-flash-261017).
  QUOTEMEM_CHAT_MODEL_PATTERN: 'deepseek-v4\\.1-flash(?:-1017)?|deepseek-v4-1-flash-[0-9]{6}',
  QUOTEMEM_EMBED_BASE_URL: DASHSCOPE_URL,
  QUOTEMEM_EMBED_MODEL: 'qwen3.7-text-embedding',
});

/** The ready-made model settings `setup` offers; `custom` asks for each value instead. */
export const PRESETS = Object.freeze({
  default: Object.freeze({
    label: 'default (recommended): DeepSeek V4.1 Flash (thinking high) + Qwen3.7 embeddings, one Model Studio key',
    values: Object.freeze({ ...COMPETITION, QUOTEMEM_CHAT_REASONING: CHAT_REASONING.high }),
  }),
  fast: Object.freeze({
    label: 'fast: the same models, thinking off; faster and cheaper',
    values: Object.freeze({ ...COMPETITION, QUOTEMEM_CHAT_REASONING: CHAT_REASONING.off }),
  }),
});
export const LOCAL_MODELS = Object.freeze([
  ['Qwen3-Embedding-0.6B', '636 MB'],
  ['bge-small-zh-v1.5', '26 MB'],
  ['Youtu-Embedding-2B', '2.56 GB'],
  ['Qwen3-Embedding-4B', '4.26 GB'],
]);
const local = (v) => v.QUOTEMEM_EMBED_PROVIDER === 'local';

export function useLocal(values, model) {
  values.QUOTEMEM_EMBED_PROVIDER = 'local';
  values.QUOTEMEM_EMBED_MODEL = model;
  delete values.QUOTEMEM_EMBED_BASE_URL;
  delete values.QUOTEMEM_EMBED_API_KEY;
}

export async function prepareLocal(model, { env, release }) {
  if (!LOCAL_MODELS.some(([name]) => name === model)) return false;
  const { child } = await runServiceCommand('prepare-embeddings', [model], { env, release, exact: true, stdio: 'ignore' });
  if (!child) return false;
  return new Promise((resolve) => {
    child.once('error', () => resolve(false));
    child.once('close', (code) => resolve(code === 0));
  });
}

// Refuse to save a model that the running store cannot open.
export function incompatibleStore(dataDir, values, previous) {
  if (!local(values) && !local(previous)) return false;
  try {
    const binding = JSON.parse(fs.readFileSync(path.join(dataDir, 'agent.json'), 'utf8'));
    return binding.embedding_model !== values.QUOTEMEM_EMBED_MODEL ||
      (local(values) && binding.embedding_model === 'Youtu-Embedding-2B' && binding.embedding_dimensions !== 2048);
  } catch (error) { return error.code !== 'ENOENT'; }
}

const PRESET_NAMES = ['default', 'fast', 'custom'];
/** `--chat-reasoning` choices: thinking high, off, or the provider's default (nothing sent). */
const REASONING_CHOICES = { high: CHAT_REASONING.high, off: CHAT_REASONING.off, default: CHAT_REASONING.none };

/**
 * The QUOTEMEM_REVIEW values: how a new store reviews a new memory against
 * the stored ones. The review is frozen into a store when it is created; the
 * service refuses to open a store with another one, and `quotemem rebuild
 * --review` moves a store to another review. The service owns these names:
 * change them here, and only here, when it does.
 */
export const REVIEWS = Object.freeze({
  fast: 'fast: local rules only',
  standard: 'standard (recommended): the model checks memories that may update stored ones',
  full: 'full: the model checks every new memory',
});
export const DEFAULT_REVIEW = 'standard';
const REVIEW = 'QUOTEMEM_REVIEW';
// The memory name: the user every agent on this computer stores under, and the
// service's default user. Saved in service.env and in the plugins' settings file.
const USER = 'QUOTEMEM_USER_ID';
const MAX_USER_CHARS = 1024;
const REVIEW_NAMES = Object.keys(REVIEWS);
const normalReview = (value) => String(value ?? '').trim().toLowerCase();

/**
 * The review service.env gives a new store: `{value, source}`, where source is
 * `service.env` or `default` (unset: the service's standard), and `value` is
 * null for a value the service would refuse.
 */
export function reviewOf(serviceEnv) {
  const saved = normalReview(serviceEnv?.[REVIEW]);
  if (!saved) return { value: DEFAULT_REVIEW, source: 'default' };
  return { value: REVIEW_NAMES.includes(saved) ? saved : null, source: 'service.env' };
}

/** The variables `setup` writes; any other line of service.env is kept as it is. */
export const MANAGED = [
  'QUOTEMEM_CHAT_BASE_URL', 'QUOTEMEM_CHAT_MODEL', 'QUOTEMEM_CHAT_API_KEY', 'QUOTEMEM_CHAT_STRUCTURED_OUTPUT',
  'QUOTEMEM_CHAT_REASONING', 'QUOTEMEM_CHAT_MODEL_PATTERN',
  'QUOTEMEM_EMBED_PROVIDER', 'QUOTEMEM_EMBED_BASE_URL', 'QUOTEMEM_EMBED_MODEL', 'QUOTEMEM_EMBED_API_KEY',
  REVIEW, USER,
];
const KEYS = new Set(['QUOTEMEM_CHAT_API_KEY', 'QUOTEMEM_EMBED_API_KEY']);
const STRUCTURED = new Set(['json_schema', 'json_object']);
/** The options that set one value each, with the variable they set. */
const VALUE_OPTIONS = [
  ['chat-url', 'QUOTEMEM_CHAT_BASE_URL'], ['chat-model', 'QUOTEMEM_CHAT_MODEL'],
  ['chat-structured-output', 'QUOTEMEM_CHAT_STRUCTURED_OUTPUT'], ['chat-model-pattern', 'QUOTEMEM_CHAT_MODEL_PATTERN'],
  ['embed-url', 'QUOTEMEM_EMBED_BASE_URL'], ['embed-model', 'QUOTEMEM_EMBED_MODEL'],
];
const MODEL_OPTIONS = ['chat-url', 'chat-model', 'embed-url', 'embed-model'];

export const SETUP_USAGE = `usage: quotemem setup [options]

Asks which models the memory service calls, saves the settings to
~/.quotemem/service.env (mode 600), and checks them with \`quotemem check\`
(one call to each model). After that the service starts by itself, on this
computer, whenever an agent needs it. On a terminal, a key shows one * per
character as you type it; keys are never taken from the command line.

presets (--preset NAME):
  default   recommended, the competition configuration: chat model
            deepseek-v4.1-flash-1017 with thinking at high effort, embedding
            model qwen3.7-text-embedding (1024 dimensions), both through
            Alibaba Cloud Model Studio (DashScope) with one key. Saving
            memories is slower (a large batch of corrections can take
            minutes), and thinking adds output tokens to the bill.
  fast      the same models with thinking off: memories are saved in
            seconds.
  custom    any OpenAI-compatible chat and embedding endpoints, models and
            keys.
Both presets take a Model Studio API key from ${MODEL_STUDIO_CONSOLE}
(China region). A DeepSeek platform key or an international Model Studio key
is refused there.

review (--review NAME; asked after the models, Enter keeps the saved one,
else standard). It decides whether a new memory repeats, updates or corrects
a stored one, and it is fixed when the memory store is created: to change it
for an existing store, rebuild the store (\`quotemem rebuild --from <data dir>
--to <new data dir> --review NAME\`, then point QUOTEMEM_DATA_DIR at the new one).
  fast      local review rules only, as in the competition submission: no
            review calls, the fastest and cheapest. A change said outright
            ("Hangzhou, not Beijing") retires the old memory.
  standard  the default: the chat model reviews only the new memories that may
            repeat, update or correct a stored one.
  full      the chat model reviews every new memory: the slowest and most
            careful, with the most model calls.

options (each skips its question):
  --preset default|fast|custom   (the fast preset turns thinking off; it is not
               the fast review)
  --review fast|standard|full         written as QUOTEMEM_REVIEW
  --user NAME  the memory name every agent saves under (asked last; Enter keeps
               the saved one, else your OS user name). Written as QUOTEMEM_USER_ID
               to service.env and to ~/.quotemem/env. Use the same name on every
               device that shares one memory.
  --chat-url URL --chat-model NAME --chat-structured-output json_schema|json_object
  --chat-reasoning high|off|default   thinking at high effort, off, or the
               provider's default (QUOTEMEM_CHAT_REASONING=none: no
               reasoning parameters are sent)
  --chat-model-pattern REGEX          model ids the replies may report
  --embed-url URL --embed-model NAME
  --embed-provider local|remote   local downloads the engine and selected weights from
               Haidass_rs on GitHub. Select --embed-model Qwen3-Embedding-0.6B (default),
               bge-small-zh-v1.5, Youtu-Embedding-2B (not intended for use in the EU),
               or Qwen3-Embedding-4B. Chat still uses its configured provider.
  --yes        ask nothing. The values come from the options, then the
               QUOTEMEM_CHAT_*, QUOTEMEM_EMBED_* and QUOTEMEM_REVIEW
               variables of the environment (keys only there; DASHSCOPE_API_KEY also serves
               the default and fast presets), then the preset. Without
               --preset: custom when a model option is given or settings are
               saved (the saved values fill the rest), else default.
  --no-check   do not run \`quotemem check\`

The check ends with "Key works." or with the model that failed, the
provider's error code (such as 401 or Arrearage) and a hint; the settings are
saved either way. \`quotemem check\` prints the full report.

Every value stays editable in ~/.quotemem/service.env; for example
QUOTEMEM_CHAT_REASONING=${CHAT_REASONING.off} turns thinking off. The memory
review's judge uses the chat model unless QUOTEMEM_JUDGE_MODEL (and
QUOTEMEM_JUDGE_BASE_URL, QUOTEMEM_JUDGE_API_KEY) name another. The memory
console's Settings shows the models and changes them, checked and saved here.
`;

export function validUrl(value) {
  if (!plainHttpUrl(value)) return false;
  try {
    const url = new URL(value);
    const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
    return (url.protocol === 'https:' || (url.protocol === 'http:' && loopback)) && !url.username && !url.password;
  } catch {
    return false;
  }
}

function sameHost(a, b) {
  try {
    return new URL(a).host === new URL(b).host;
  } catch {
    return false;
  }
}

const printable = (value) => /^[\x20-\x7e]+$/.test(value) && value.trim() === value;

/** Give native Node a console when Git Bash provides only a POSIX terminal. */
export function setupInGitBash(argv, {
  env = process.env, input = process.stdin, echo = process.stderr,
  platform = process.platform, run = spawnSync,
} = {}) {
  const bridge = 'QUOTEMEM_SETUP_WINPTY';
  if (platform !== 'win32' || input.isTTY || (!env.MSYSTEM && !env[bridge])) return null;
  const unavailable = () => {
    echo.write('QuoteMem cannot hide your key in this Git Bash terminal. Run quotemem setup from PowerShell or use QuoteMem Settings.\n');
    return 2;
  };
  if (env[bridge]) return unavailable();

  // MSYS recognises the terminal behind Node's input pipe. A real pipeline
  // still uses the ordinary line reader and must not be consumed by winpty.
  const terminal = run('stty.exe', ['-g'], {
    env, stdio: ['inherit', 'ignore', 'ignore'], timeout: 2000, windowsHide: true,
  });
  if (terminal.error || terminal.status === null) return unavailable();
  if (terminal.status !== 0) return null;

  const cli = fileURLToPath(new URL('./quotemem.mjs', import.meta.url));
  const setup = run('winpty.exe', [process.execPath, cli, 'setup', ...argv], {
    env: { ...env, [bridge]: '1' }, stdio: 'inherit',
  });
  return setup.error || setup.status === null ? unavailable() : setup.status;
}

/**
 * A question reader on a terminal or on piped lines. Whether the answers come
 * from a terminal decides alone. On a terminal the answers are echoed to
 * `output`, or to `echo` (stderr) when `output` is not a terminal
 * (`setup | tee`); a key shows one `*` per character. Piped answers are not
 * echoed. `ask` throws `EOF` when the input ends and `ABORT` on Ctrl-C.
 */
export function prompter(input, output, echo) {
  if (input.isTTY) {
    const echoTo = output.isTTY ? output : echo?.isTTY ? echo : new Writable({ write(_chunk, _encoding, done) { done(); } });
    return terminalPrompter(input, output, echoTo);
  }
  const rl = readline.createInterface({ input, terminal: false });
  const lines = [];
  const waiting = [];
  let closed = false;
  let warnedAboutSecrets = false;
  rl.on('line', (line) => {
    const next = waiting.shift();
    if (next) next(line);
    else lines.push(line);
  });
  rl.on('close', () => {
    closed = true;
    for (const next of waiting.splice(0)) next(null);
  });
  return {
    async ask(question, { secret = false } = {}) {
      if (secret && !warnedAboutSecrets) {
        warnedAboutSecrets = true;
        (echo ?? output).write('This input cannot hide typing. For a hidden key prompt, use a native terminal or QuoteMem Settings.\n');
      }
      output.write(question);
      const line = lines.length > 0 ? lines.shift() : closed ? null : await new Promise((resolve) => waiting.push(resolve));
      if (line === null) throw endOfInput('EOF');
      return line.trim();
    },
    close() { rl.close(); },
  };
}

const endOfInput = (code) => Object.assign(new Error(code === 'ABORT' ? 'cancelled' : 'no more input'), { code });

/**
 * Answers typed on a terminal, read in raw mode so the terminal echoes
 * nothing itself: a plain answer is echoed as typed, a secret one as one `*`
 * per character (a paste too). Backspace removes the last character and
 * Ctrl-U the whole answer; Enter ends it. Ctrl-C, and Ctrl-D on an empty
 * answer, end the questions; `close` gives the terminal back as it was.
 * Escape sequences (arrow keys, paste brackets) are ignored. Text typed
 * before a question is kept for it.
 */
function terminalPrompter(input, output, echoTo) {
  const decoder = new StringDecoder('utf8');
  let pending = '';
  let current = null;
  let ended = null;
  let afterCr = false;
  const finish = (answer) => {
    const { resolve } = current;
    current = null;
    resolve(answer);
  };
  const fail = (code) => {
    ended = code;
    const { reject } = current;
    current = null;
    reject(endOfInput(code));
  };
  const drain = () => {
    while (current && pending) {
      const c = pending[0];
      if (c === '\x1b') {
        // CSI (ESC [ params final) or SS3 (ESC O x); wait for the rest of a split one.
        const match = /^\x1b(?:\[[0-?]*[ -/]*[@-~]|O[@-~])/.exec(pending);
        if (!match && /^\x1b(?:\[[0-?]*[ -/]*|O)?$/.test(pending) && pending.length < 16) return;
        pending = pending.slice(match?.[0].length ?? 1);
        afterCr = false;
        continue;
      }
      pending = pending.slice(1);
      if (c === '\n' && afterCr) {
        afterCr = false;
        continue;
      }
      afterCr = c === '\r';
      if (c === '\r' || c === '\n') {
        echoTo.write('\n');
        finish(current.chars.join(''));
      } else if (c === '\x03') {
        echoTo.write('\n');
        fail('ABORT');
      } else if (c === '\x04') {
        if (current.chars.length === 0) {
          echoTo.write('\n');
          fail('EOF');
        }
      } else if (c === '\x7f' || c === '\b') {
        if (current.chars.pop() !== undefined) echoTo.write('\b \b');
      } else if (c === '\x15') {
        echoTo.write('\b \b'.repeat(current.chars.length));
        current.chars = [];
      } else if (c >= ' ') {
        current.chars.push(c);
        echoTo.write(current.secret ? '*' : c);
      }
    }
  };
  const onData = (chunk) => {
    pending += typeof chunk === 'string' ? chunk : decoder.write(chunk);
    drain();
  };
  const onEnd = () => {
    if (current) fail('EOF');
    else ended ??= 'EOF';
  };
  input.setRawMode?.(true);
  input.on('data', onData);
  input.on('end', onEnd);
  input.resume();
  return {
    async ask(question, { secret = false } = {}) {
      if (ended === 'ABORT') throw endOfInput(ended);
      output.write(question);
      const answer = new Promise((resolve, reject) => { current = { secret, chars: [], resolve, reject }; });
      drain();
      if (current && ended) fail(ended);
      return (await answer).trim();
    },
    close() {
      input.off('data', onData);
      input.off('end', onEnd);
      input.setRawMode?.(false);
      input.pause();
    },
  };
}

/**
 * A numbered menu; Enter takes option `first` (0-based). An answer is the
 * option's number or its name (`name`, else `value`), in any case. Returns
 * the chosen option's value.
 */
async function menu(ask, out, title, options, first = 0) {
  out.write(`\n${title}\n`);
  options.forEach((option, i) => out.write(`  ${i + 1}) ${option.label}\n`));
  const names = options.map((option) => String(option.name ?? option.value).toLowerCase());
  for (;;) {
    const answer = await ask(`choose [${first + 1}]: `);
    const index = answer === '' ? first : /^[0-9]+$/.test(answer) ? Number(answer) - 1 : names.indexOf(answer.toLowerCase());
    if (index >= 0 && index < options.length) return options[index].value;
    out.write(`  type a number from 1 to ${options.length} or its name\n`);
  }
}

async function askUrl(ask, out, question, fallback) {
  for (;;) {
    const url = await ask(question);
    if (url === '' && fallback) return fallback;
    if (validUrl(url)) return url.replace(/\/+$/, '');
    out.write('  an https URL (or http on this computer) without credentials\n');
  }
}

async function askName(ask, question, fallback) {
  for (;;) {
    const name = await ask(question);
    if (name === '' && fallback) return fallback;
    if (name && printable(name)) return name;
  }
}

async function askKey(ask, label, saved, fallbackLabel, out, where = null) {
  const hint = saved ? 'Enter keeps the saved key' : fallbackLabel ? `Enter uses ${fallbackLabel}` : null;
  const notes = [where, hint].filter(Boolean).join('; ');
  for (;;) {
    const key = await ask(`${label}${notes ? ` (${notes})` : ''}: `, { secret: true });
    if (key === '' && (saved || fallbackLabel)) return null;
    if (key && printable(key) && !/\s/.test(key)) return key;
    out.write(key ? '  a key is printable text without spaces\n' : '  a key is needed\n');
  }
}

/** The preset whose model values `values` holds, keys and the review aside, else null. */
export function presetOf(values) {
  for (const [name, preset] of Object.entries(PRESETS)) {
    const names = new Set([...Object.keys(preset.values), ...MANAGED.filter((n) => !KEYS.has(n) && n !== REVIEW && n !== USER)]);
    if ([...names].every((n) => (values[n] ?? '') === (preset.values[n] ?? ''))) return name;
  }
  return null;
}

export function serialize(values, previous) {
  const preset = presetOf(values);
  const lines = [
    '# QuoteMem memory service settings, written by `quotemem setup`.',
    '# Keys stay in this file (mode 600). The plugins start the service with',
    '# these settings when an agent needs it; run `quotemem setup` to change them,',
    '# or edit a value here (each QUOTEMEM_* line overrides the preset).',
  ];
  if (preset === 'default') lines.push(`# preset: default, the competition configuration; QUOTEMEM_CHAT_REASONING=${CHAT_REASONING.off} saves memories faster.`);
  else if (preset) lines.push(`# preset: ${preset}`);
  else lines.push('# preset: custom');
  for (const name of MANAGED) if (values[name]) lines.push(`${name}=${values[name]}`);
  const kept = Object.entries(previous).filter(([name]) => {
    if (name === 'QUOTEMEM_EMBED_PROVIDER') return !values[name] && !local(previous);
    if (local(values) && name === 'QUOTEMEM_EMBED_MODEL_PATTERN') return false;
    return !MANAGED.includes(name);
  });
  if (kept.length > 0) {
    lines.push('', '# kept from the previous file');
    for (const [name, value] of kept) lines.push(`${name}=${value}`);
  }
  return `${lines.join('\n')}\n`;
}

/** Write service.env with mode 0600 in a 0700 folder (an existing folder is tightened). */
export function writeServiceEnv(paths, text) {
  fs.mkdirSync(paths.dir, { recursive: true, mode: 0o700 });
  if (process.platform !== 'win32') fs.chmodSync(paths.dir, 0o700);
  const tmp = `${paths.envFile}.${process.pid}.tmp`;
  try {
    fs.writeFileSync(tmp, text, { mode: 0o600 });
    if (process.platform !== 'win32') fs.chmodSync(tmp, 0o600);
    fs.renameSync(tmp, paths.envFile);
  } catch (error) {
    try { fs.unlinkSync(tmp); } catch { /* none */ }
    throw error;
  }
}

// The service commands that call the running service; the others work on a
// store or check the model settings on this computer.
export const CLIENT_COMMANDS = new Set(['memories', 'import', 'repair', 'delete-user', 'cloud']);
// The settings the plugins take from the environment (and ~/.quotemem/env)
// only, never from service.env.
const PLUGIN_NAMES = ['QUOTEMEM_URL', 'QUOTEMEM_USER_ID', 'QUOTEMEM_TOKEN_FILE'];
const unset = (value) => value === undefined || value === null || value === '';

/**
 * Where a client command is given the service URL: each `--url` (argparse
 * also takes `--ur`), as {index, prefix, value}: the argument that holds the
 * value, the text before the value in it, and the value. The last one counts.
 */
function urlOptions(argv) {
  const found = [];
  for (const [index, arg] of argv.entries()) {
    const match = /^(--url?)(=|$)/.exec(arg);
    if (!match) continue;
    found.push(match[2] === '=' ? { index, prefix: `${match[1]}=`, value: arg.slice(match[1].length + 1) } : { index: index + 1, prefix: '', value: argv[index + 1] ?? null });
  }
  return found;
}

/**
 * The URL a client command calls, as the service's commands pick it:
 * `--url`, else QUOTEMEM_URL, else the default; an empty value counts as
 * none, and the value is trimmed.
 */
function calledUrl(argv, env) {
  return (urlOptions(argv).at(-1)?.value || env.QUOTEMEM_URL || '').trim();
}

/**
 * The environment and arguments of a client command (CLIENT_COMMANDS), so it
 * reaches the service the agents use. This environment with service.env (the data folder
 * of a service that is not running), completed with the plugins' settings
 * (hooks/env.mjs): QUOTEMEM_URL, QUOTEMEM_USER_ID and QUOTEMEM_TOKEN_FILE as
 * the plugins read them (this environment, then ~/.quotemem/env), other
 * QUOTEMEM_* values of ~/.quotemem/env that neither sets. The token is the
 * one a plugin would send to the URL the command calls (calledUrl): the
 * token of service.env, or of the service's data folder, only for a service
 * on this computer, never for another one. A URL the plugins refuse (not
 * http(s), with credentials, or with an authority that is not plain) gets no
 * token and no token file at all. The command is given the URL exactly as it
 * was checked (QUOTEMEM_URL, and every `--url` value), so it connects to the
 * host the token was chosen for.
 * @returns {Promise<{env: object, argv: string[]}>}
 */
export async function clientEnvironment(env, serviceEnv, argv = []) {
  const { hostEnv } = await import(pathToFileURL(path.join(here, '..', 'hooks', 'env.mjs')).href);
  const { resolveSettings } = await core('config.mjs');
  const plugin = hostEnv(env).env;
  const out = { ...env, ...(serviceEnv ?? {}) };
  for (const [name, value] of Object.entries(plugin)) if (name.startsWith('QUOTEMEM_') && unset(out[name])) out[name] = value;
  for (const name of PLUGIN_NAMES) {
    if (unset(plugin[name])) delete out[name];
    else out[name] = plugin[name];
  }
  // The plugins' settings for the URL the command calls: its token, or none
  // when they refuse that URL.
  const target = resolveSettings({}, { ...plugin, QUOTEMEM_URL: calledUrl(argv, plugin) }, {});
  delete out.QUOTEMEM_TOKEN;
  delete out.QUOTEMEM_HTTP_AUTH_SECRET;
  const args = [...argv];
  if (!target.url) {
    delete out.QUOTEMEM_TOKEN_FILE;
  } else {
    if (target.token) out.QUOTEMEM_TOKEN = target.token;
    out.QUOTEMEM_URL = target.url;
    for (const { index, prefix } of urlOptions(argv)) if (index < args.length) args[index] = `${prefix}${target.url}`;
  }
  return { env: out, argv: args };
}

/**
 * Run a service command with the saved service settings, through what
 * starts the service (serviceLauncher: the desktop app's Python, else uvx).
 * By default this environment, overlaid with service.env (a command typed in
 * a shell sees that shell's settings too), and for a client command the
 * plugins' URL and token (clientEnvironment); `exact`: the environment a
 * plugin starts the service with (`setup` checks what will actually run).
 * `launcherOptions`: serviceLauncher's options (tests).
 */
export async function runServiceCommand(command, argv, { env = process.env, stdio = 'inherit', release, exact = false, launcherOptions = {} } = {}) {
  const { launchEnvironment, readServiceEnv, serviceEnvironment, serviceLauncher } = await core('autostart.mjs');
  const serviceEnv = readServiceEnv(env);
  const client = !exact && CLIENT_COMMANDS.has(command) ? await clientEnvironment(env, serviceEnv, argv) : null;
  const runEnv = exact ? serviceEnvironment(env, serviceEnv) : client?.env ?? { ...env, ...(serviceEnv ?? {}) };
  if (client) argv = client.argv;
  delete runEnv.QUOTEMEM_FLUSHER_SETTINGS;
  const launcher = serviceLauncher(runEnv, { release, extra: command === 'bench' ? 'bench' : null, ...launcherOptions });
  if (!launcher) return { code: 127, uvx: null, launcher: null };
  const child = spawn(launcher.command, [...launcher.args, command, ...argv], { stdio, env: launchEnvironment(launcher, runEnv) });
  return { child, uvx: launcher.kind === 'uvx' ? launcher.command : null, launcher };
}

const embedUrlOf = (values) => values.QUOTEMEM_EMBED_BASE_URL ?? values.QUOTEMEM_CHAT_BASE_URL;
const nonKeys = (values) => Object.fromEntries(MANAGED.filter((name) => !KEYS.has(name) && values[name]).map((name) => [name, values[name]]));

/** Set `name`, or remove it for an empty value (the service's default then applies). */
function put(values, name, value) {
  const text = value === undefined || value === null ? '' : String(value).trim();
  if (text) values[name] = text;
  else delete values[name];
}

/**
 * Apply the value options (and, with `env`, the QUOTEMEM_* variables) over
 * `base`. A pattern of reported model ids belongs to its model: when the chat
 * model or URL changes and no pattern is given, the base's pattern is dropped.
 * @returns {string[]} the variables taken from the environment.
 */
function override(values, base, flags, env) {
  const fromEnv = [];
  const given = (flag, name) => {
    if (flags[flag] !== undefined) return String(flags[flag]);
    if (env?.[name]?.trim()) {
      fromEnv.push(name);
      return env[name];
    }
    return undefined;
  };
  let pattern = false;
  for (const [flag, name] of VALUE_OPTIONS) {
    const value = given(flag, name);
    if (value !== undefined) {
      put(values, name, value);
      if (name === 'QUOTEMEM_CHAT_MODEL_PATTERN') pattern = true;
    }
  }
  if (flags['chat-reasoning'] !== undefined) put(values, 'QUOTEMEM_CHAT_REASONING', REASONING_CHOICES[flags['chat-reasoning']]);
  else {
    const value = given('', 'QUOTEMEM_CHAT_REASONING');
    if (value !== undefined) put(values, 'QUOTEMEM_CHAT_REASONING', value);
  }
  if (!pattern && (values.QUOTEMEM_CHAT_MODEL !== base.QUOTEMEM_CHAT_MODEL || values.QUOTEMEM_CHAT_BASE_URL !== base.QUOTEMEM_CHAT_BASE_URL)) {
    delete values.QUOTEMEM_CHAT_MODEL_PATTERN;
  }
  return fromEnv;
}

/** The saved key of `keyName`, when the saved settings send it to the same URL. */
function savedKey(previous, values, keyName) {
  const url = keyName === 'QUOTEMEM_CHAT_API_KEY' ? (v) => v.QUOTEMEM_CHAT_BASE_URL : embedUrlOf;
  return previous[keyName] && url(previous) === url(values) ? previous[keyName] : '';
}

/** `--yes`: the values from the options, the environment and the preset or saved settings. */
function settingsWithoutQuestions(presetName, flags, env, previous) {
  const preset = PRESETS[presetName];
  const base = preset ? { ...preset.values } : nonKeys(previous);
  const values = { ...base };
  const fromEnv = override(values, base, flags, env);
  // A preset's two models share one key, also when the saved settings are a preset.
  const oneKey = Boolean(preset || presetOf(values)) && sameHost(embedUrlOf(values), values.QUOTEMEM_CHAT_BASE_URL);
  const dashscope = preset ? (env.DASHSCOPE_API_KEY ?? '').trim() : '';
  if (env.QUOTEMEM_CHAT_API_KEY?.trim()) fromEnv.push('QUOTEMEM_CHAT_API_KEY');
  else if (dashscope) fromEnv.push('DASHSCOPE_API_KEY');
  put(values, 'QUOTEMEM_CHAT_API_KEY', env.QUOTEMEM_CHAT_API_KEY?.trim() || dashscope || savedKey(previous, values, 'QUOTEMEM_CHAT_API_KEY'));
  const mode = flags['embed-provider'] ?? env.QUOTEMEM_EMBED_PROVIDER ?? values.QUOTEMEM_EMBED_PROVIDER;
  if (mode === 'local') {
    useLocal(values, flags['embed-model'] ?? env.QUOTEMEM_EMBED_MODEL ?? (local(previous) ? previous.QUOTEMEM_EMBED_MODEL : null) ?? LOCAL_MODELS[0][0]);
    return { values, fromEnv };
  }
  if (mode === 'remote') delete values.QUOTEMEM_EMBED_PROVIDER;
  if (env.QUOTEMEM_EMBED_API_KEY?.trim()) fromEnv.push('QUOTEMEM_EMBED_API_KEY');
  // Without its own key, the embedding endpoint uses the chat key when it is
  // on the same host (written out: the service would otherwise take
  // DASHSCOPE_API_KEY from whichever environment it starts in).
  const sameKey = sameHost(embedUrlOf(values), values.QUOTEMEM_CHAT_BASE_URL) ? values.QUOTEMEM_CHAT_API_KEY : '';
  put(values, 'QUOTEMEM_EMBED_API_KEY', env.QUOTEMEM_EMBED_API_KEY?.trim() || (oneKey ? sameKey : savedKey(previous, values, 'QUOTEMEM_EMBED_API_KEY') || sameKey));
  return { values, fromEnv };
}

/** Ask for the keys of `values`: one for a preset whose two models share a host. */
async function askKeys(ask, out, values, previous, preset) {
  const sharedHost = sameHost(embedUrlOf(values), values.QUOTEMEM_CHAT_BASE_URL);
  const savedChat = savedKey(previous, values, 'QUOTEMEM_CHAT_API_KEY');
  out.write('\n');
  if (local(values)) {
    values.QUOTEMEM_CHAT_API_KEY = (await askKey(ask, 'Chat API key', Boolean(savedChat), null, out)) ?? savedChat;
    return;
  }
  if (preset && sharedHost) {
    // Both models, DeepSeek included, are called through Model Studio with its key.
    const modelStudio = values.QUOTEMEM_CHAT_BASE_URL === DASHSCOPE_URL;
    const where = modelStudio ? `${new URL(MODEL_STUDIO_CONSOLE).host}, China region` : null;
    const label = modelStudio ? 'Model Studio API key' : 'API key for both models';
    const key = (await askKey(ask, label, Boolean(savedChat), null, out, where)) ?? savedChat;
    values.QUOTEMEM_CHAT_API_KEY = key;
    values.QUOTEMEM_EMBED_API_KEY = key;
    return;
  }
  values.QUOTEMEM_CHAT_API_KEY = (await askKey(ask, 'Chat API key', Boolean(savedChat), null, out)) ?? savedChat;
  const savedEmbed = savedKey(previous, values, 'QUOTEMEM_EMBED_API_KEY');
  const embedKey = await askKey(ask, 'Embedding API key', Boolean(savedEmbed), sharedHost ? 'the chat key' : null, out);
  // Enter takes the saved key, else the chat key: written out either way.
  values.QUOTEMEM_EMBED_API_KEY = embedKey ?? (savedEmbed || values.QUOTEMEM_CHAT_API_KEY);
}

/** The custom questions; each option given skips its question. */
async function askCustom(ask, out, flags, previous) {
  const values = {};
  const keep = (name) => (previous[name] ? `; Enter keeps ${previous[name]}` : '');
  out.write('\nChat model (OpenAI-compatible; it picks out and reviews memories):\n');
  put(values, 'QUOTEMEM_CHAT_BASE_URL', flags['chat-url'] ?? await askUrl(ask, out, `  base URL (https://…/v1${keep('QUOTEMEM_CHAT_BASE_URL')}): `, previous.QUOTEMEM_CHAT_BASE_URL));
  put(values, 'QUOTEMEM_CHAT_MODEL', flags['chat-model'] ?? await askName(ask, `  model name${previous.QUOTEMEM_CHAT_MODEL ? ` (Enter keeps ${previous.QUOTEMEM_CHAT_MODEL})` : ''}: `, previous.QUOTEMEM_CHAT_MODEL));
  put(values, 'QUOTEMEM_CHAT_STRUCTURED_OUTPUT', flags['chat-structured-output'] ?? await menu(ask, out, '  structured output:', [
    { label: 'json_schema: strict JSON schemas (OpenAI and most providers)', value: 'json_schema' },
    { label: 'json_object: JSON mode (DeepSeek, Model Studio, others without strict schemas)', value: 'json_object' },
  ]));
  put(values, 'QUOTEMEM_CHAT_REASONING', flags['chat-reasoning'] !== undefined ? REASONING_CHOICES[flags['chat-reasoning']] : await menu(ask, out, '  thinking:', [
    { label: 'the provider\'s default (no thinking parameters are sent)', name: 'default', value: REASONING_CHOICES.default },
    { label: 'off (faster writes)', value: REASONING_CHOICES.off },
    { label: 'high (slower writes, more output tokens)', value: REASONING_CHOICES.high },
  ]));
  // A saved pattern is kept for the same model on the same endpoint.
  const samePlace = previous.QUOTEMEM_CHAT_MODEL === values.QUOTEMEM_CHAT_MODEL && previous.QUOTEMEM_CHAT_BASE_URL === values.QUOTEMEM_CHAT_BASE_URL;
  put(values, 'QUOTEMEM_CHAT_MODEL_PATTERN', flags['chat-model-pattern'] ?? (samePlace ? previous.QUOTEMEM_CHAT_MODEL_PATTERN : ''));

  if (flags['embed-provider'] === 'local') return values;
  out.write('\nEmbedding model (OpenAI-compatible; it searches memories):\n');
  put(values, 'QUOTEMEM_EMBED_BASE_URL', flags['embed-url'] ?? await askUrl(ask, out, '  base URL (Enter uses the chat URL): ', values.QUOTEMEM_CHAT_BASE_URL));
  const savedModel = embedUrlOf(previous) === values.QUOTEMEM_EMBED_BASE_URL ? previous.QUOTEMEM_EMBED_MODEL : undefined;
  put(values, 'QUOTEMEM_EMBED_MODEL', flags['embed-model'] ?? await askName(ask, `  model name${savedModel ? ` (Enter keeps ${savedModel})` : ''}: `, savedModel));
  return values;
}

/**
 * The memory name: one user for every agent on this computer, and for every
 * device that should share one memory (the cloud copy). Enter keeps `fallback`.
 */
async function askUser(ask, out, fallback) {
  out.write(`\nMemory name: every agent on this computer saves under it. Use the same name on your\nother devices to share one memory.\n`);
  // The last question, with a default: input that ends here (answers piped for
  // the earlier questions) keeps the default, as Enter does.
  let answer = '';
  try {
    answer = (await ask(`name [${fallback}]: `)).trim();
  } catch (error) {
    if (error?.code !== 'EOF') throw error;
  }
  return answer || fallback;
}

/** A memory name: one line without control characters, at most MAX_USER_CHARS. */
export function validUser(value) {
  return typeof value === 'string' && value !== '' && value.trim() === value && value.length <= MAX_USER_CHARS
    && !/[\u0000-\u001f\u007f]/.test(value);
}

/**
 * Save the memory name in the plugins' settings file (core/config.mjs
 * pluginEnvFile), so every agent, the Codex hook and the MCP servers included,
 * stores under it. Every other line of the file is kept.
 */
export function writePluginUser(file, user) {
  let lines = [];
  try {
    lines = fs.readFileSync(file, 'utf8').split(/\r?\n/);
  } catch {
    // no file yet
  }
  const ours = /^\s*(?:export\s+)?QUOTEMEM_USER_ID\s*=/;
  const kept = lines.filter((line) => !ours.test(line));
  while (kept.length > 0 && kept.at(-1) === '') kept.pop();
  kept.push(`QUOTEMEM_USER_ID=${user}`);
  // A folder that exists keeps its mode: the file may live anywhere (QUOTEMEM_ENV_FILE).
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  const tmp = `${file}.${process.pid}.tmp`;
  try {
    fs.writeFileSync(tmp, `${kept.join('\n')}\n`, { mode: 0o600 });
    if (process.platform !== 'win32') fs.chmodSync(tmp, 0o600);
    fs.renameSync(tmp, file);
  } catch (error) {
    try { fs.unlinkSync(tmp); } catch { /* none */ }
    throw error;
  }
}

/** Ask the review; Enter keeps the saved one, else standard. */
async function askReview(ask, out, previous) {
  const saved = reviewOf(previous).value ?? DEFAULT_REVIEW;
  const options = REVIEW_NAMES.map((name) => ({ label: REVIEWS[name], value: name }));
  return menu(ask, out, 'Review (fixed when the store is created):', options, REVIEW_NAMES.indexOf(saved));
}

/**
 * `quotemem setup`.
 * @returns {Promise<number>} the exit code.
 */
export async function cmdSetup(flags, { env = process.env, input = process.stdin, output = process.stdout, echo = process.stderr, release }) {
  if (flags.help || flags.h) {
    output.write(SETUP_USAGE);
    return 0;
  }
  if (flags['embed-provider'] !== undefined && !['local', 'remote'].includes(flags['embed-provider'])) {
    echo.write('Choose --embed-provider local or remote.\n');
    return 2;
  }
  if (flags['embed-provider'] === 'local' && flags['embed-url']) {
    echo.write('Remove --embed-url when using local embeddings.\n');
    return 2;
  }
  if (flags.preset !== undefined && !PRESET_NAMES.includes(flags.preset)) {
    process.stderr.write('quotemem setup: --preset is default, fast or custom\n');
    return 2;
  }
  if (flags['chat-reasoning'] !== undefined && !Object.hasOwn(REASONING_CHOICES, flags['chat-reasoning'])) {
    process.stderr.write('quotemem setup: --chat-reasoning is high, off or default\n');
    return 2;
  }
  if (flags.review !== undefined && !REVIEW_NAMES.includes(normalReview(flags.review))) {
    process.stderr.write('quotemem setup: --review is fast, standard or full\n');
    return 2;
  }
  if (flags.user !== undefined && (typeof flags.user !== 'string' || !validUser(flags.user))) {
    process.stderr.write(`quotemem setup: --user is one line of at most ${MAX_USER_CHARS} characters\n`);
    return 2;
  }
  const review = flags.review === undefined ? undefined : normalReview(flags.review);
  const { bundledRuntime, dataDirOf, readServiceEnv, resumeService, serviceEnvironment, servicePaths } = await core('autostart.mjs');
  const paths = servicePaths(env);
  const previous = readServiceEnv(env) ?? {};
  const { pluginEnvFile, resolveUser } = await core('config.mjs');
  // The memory name: the saved one, else the one the agents use now (QUOTEMEM_USER_ID, the
  // plugins' settings file, else the OS user name).
  const savedUser = previous[USER] || resolveUser(env).userId;
  const modelOption = MODEL_OPTIONS.some((flag) => flags[flag] !== undefined && !(flag === 'embed-model' && flags['embed-provider'] === 'local'));
  const dataDir = dataDirOf(serviceEnvironment(env, previous), paths.dir);
  let prepared;
  async function prepare(settings) {
    if (incompatibleStore(dataDir, settings, previous)) {
      echo.write('This store uses a different embedding model. Run quotemem rebuild into a new directory with the new model. Settings unchanged.\n');
      return false;
    }
    if (!local(settings)) return true;
    const model = settings.QUOTEMEM_EMBED_MODEL;
    if (!LOCAL_MODELS.some(([name]) => name === model)) {
      echo.write('Unknown local embedding model. See quotemem setup --help.\n');
      return false;
    }
    if (prepared === model) return true;
    output.write('Downloading or verifying the local engine and ' + model + ' from Haidass_rs…\n');
    if (!await prepareLocal(model, { env, release })) {
      echo.write('Local embedding installation failed. Check the runtime, GitHub access and disk space. Settings unchanged.\n');
      return false;
    }
    prepared = model;
    return true;
  }
  let values;

  if (flags.yes) {
    const saved = Object.keys(nonKeys(previous)).length > 0;
    const presetName = flags.preset ?? (modelOption || saved ? 'custom' : 'default');
    const result = settingsWithoutQuestions(presetName, flags, env, previous);
    values = result.values;
    // The review: --review, then QUOTEMEM_REVIEW of the environment, then the saved one, then standard.
    const envReview = normalReview(env[REVIEW]);
    if (review === undefined && envReview) result.fromEnv.push(REVIEW);
    put(values, REVIEW, review ?? (envReview || normalReview(previous[REVIEW]) || DEFAULT_REVIEW));
    put(values, USER, flags.user ?? savedUser);
    output.write(`preset: ${presetName}${result.fromEnv.length > 0 ? `; from the environment: ${result.fromEnv.join(', ')}` : ''}\n`);
    const missing = ['QUOTEMEM_CHAT_BASE_URL', 'QUOTEMEM_CHAT_MODEL', 'QUOTEMEM_CHAT_API_KEY', 'QUOTEMEM_EMBED_MODEL', 'QUOTEMEM_EMBED_API_KEY'].filter((name) => !values[name] && !(local(values) && name === 'QUOTEMEM_EMBED_API_KEY'));
    if (missing.length > 0) {
      process.stderr.write(`quotemem setup: missing ${missing.join(', ')} (give the options, or set them in the environment; keys only in the environment)\n`);
      return 2;
    }
  } else {
    const ask = prompter(input, output, echo);
    try {
      output.write(`QuoteMem keeps its memory on this computer. Settings go to ${paths.envFile}.\n`);
      let choice = flags.preset ?? (modelOption ? 'custom' : null);
      if (!choice) {
        const options = [
          { label: PRESETS.default.label, value: 'default' },
          { label: PRESETS.fast.label, value: 'fast' },
          { label: 'custom: your own OpenAI-compatible endpoints', value: 'custom' },
        ];
        if (previous.QUOTEMEM_CHAT_BASE_URL && previous.QUOTEMEM_CHAT_MODEL && !(local(previous) && flags['embed-provider'] === 'remote')) {
          const savedPreset = presetOf(nonKeys(previous));
          options.push({ label: `keep the saved settings (${savedPreset ? `preset ${savedPreset}` : `${previous.QUOTEMEM_CHAT_BASE_URL}, ${previous.QUOTEMEM_CHAT_MODEL}`})`, value: 'keep' });
        }
        if (!flags['embed-provider']) options.push({ label: 'local: download embeddings from Haidass and choose a chat provider', value: 'local' });
        choice = await menu(ask.ask, output, 'Models:', options);
      }
      if (choice === 'local') {
        flags = { ...flags, 'embed-provider': 'local' };
        choice = await menu(ask.ask, output, 'Chat:', [
          { label: 'Model Studio (fast)', value: 'fast' },
          { label: 'Model Studio (thinking)', value: 'default' },
          { label: 'Custom OpenAI-compatible chat', value: 'custom' },
        ]);
      }
      let keyPreset = null;
      if (choice === 'keep') {
        values = nonKeys(previous);
        keyPreset = presetOf(values);
      } else if (PRESETS[choice]) {
        const base = { ...PRESETS[choice].values };
        values = { ...base };
        override(values, base, flags, null);
        keyPreset = choice;
      } else {
        values = await askCustom(ask.ask, output, flags, previous);
      }
      if (flags['embed-provider'] === 'local') {
        const model = flags['embed-model'] ?? await menu(ask.ask, output, 'Local embeddings (download on selection):',
          LOCAL_MODELS.map(([name, size]) => ({ label: name + ' · ' + size + (name.startsWith('Youtu') ? ' · not intended for the EU' : ''), value: name })));
        useLocal(values, model);
        if (!await prepare(values)) return 1;
      }
      // The review after the models, then the keys.
      put(values, REVIEW, review ?? await askReview(ask.ask, output, previous));
      await askKeys(ask.ask, output, values, previous, keyPreset);
      // The memory name last: it has a default, Enter keeps it.
      put(values, USER, flags.user ?? await askUser(ask.ask, output, savedUser));
    } catch (error) {
      if (error?.code === 'EOF') {
        process.stderr.write('\nquotemem setup: input ended before every question was answered; nothing was saved\n');
        return 2;
      }
      if (error?.code === 'ABORT') {
        process.stderr.write('quotemem setup: cancelled; nothing was saved\n');
        return 130;
      }
      throw error;
    } finally {
      ask.close();
    }
  }

  for (const name of ['QUOTEMEM_CHAT_BASE_URL', 'QUOTEMEM_EMBED_BASE_URL']) {
    if (values[name] && !validUrl(values[name])) {
      process.stderr.write(`quotemem setup: ${name} must be an https URL (or http on this computer) without credentials\n`);
      return 2;
    }
  }
  if (values.QUOTEMEM_CHAT_STRUCTURED_OUTPUT && !STRUCTURED.has(values.QUOTEMEM_CHAT_STRUCTURED_OUTPUT)) {
    process.stderr.write('quotemem setup: --chat-structured-output is json_schema or json_object\n');
    return 2;
  }
  if (!REVIEW_NAMES.includes(values[REVIEW])) {
    process.stderr.write(`quotemem setup: ${REVIEW} is fast, standard or full\n`);
    return 2;
  }
  if (!validUser(values[USER] ?? '')) {
    process.stderr.write(`quotemem setup: the memory name is one line of at most ${MAX_USER_CHARS} characters\n`);
    return 2;
  }
  for (const [name, value] of Object.entries(values)) {
    if (name !== USER && !printable(String(value))) {
      process.stderr.write(`quotemem setup: ${name} must be one line of printable text\n`);
      return 2;
    }
  }

  if (!await prepare(values)) return 1;
  writeServiceEnv(paths, serialize(values, previous));
  writePluginUser(pluginEnvFile(env), values[USER]);
  if (!resumeService(env, bundledRuntime())) {
    echo.write('QuoteMem is being stopped or this desktop copy was removed. Run setup again from a working copy.\n');
    return 1;
  }
  const preset = presetOf(values);
  output.write(`\nSaved to ${paths.envFile}${preset ? `: preset ${preset}` : ''}, review ${values[REVIEW]}.\n`);
  output.write(`Memory name: ${values[USER]} (saved for the agents in ${pluginEnvFile(env)}).\n`);
  // A store keeps the review it was created with; the service refuses another one.
  const savedReview = reviewOf(previous).value;
  if (savedReview !== values[REVIEW] && fs.existsSync(path.join(dataDir, 'workspace'))) {
    output.write([
      `note: the memory store in ${dataDir} keeps the review it was created with${savedReview ? ` (${savedReview}, as saved before)` : ''}, and the`,
      `service refuses to open it with review ${values[REVIEW]}. To move it: \`quotemem stop\`, then`,
      `\`quotemem rebuild --from ${dataDir} --to <new data dir> --review ${values[REVIEW]}\`, and set QUOTEMEM_DATA_DIR=<new data dir> in ${paths.envFile}.`,
      `To keep the store as it is, run \`quotemem setup --review ${savedReview ?? DEFAULT_REVIEW}\`.`,
    ].join('\n') + '\n');
  }
  if (flags['no-check']) {
    output.write('Not checked (--no-check); `quotemem check` checks the settings.\n');
    return 0;
  }
  const oneKey = local(values) || values.QUOTEMEM_CHAT_API_KEY === values.QUOTEMEM_EMBED_API_KEY;
  output.write(`Checking the ${oneKey ? 'key' : 'keys'} (one call to each model; the first check downloads the service)...\n`);
  // The check's report (one JSON line) and its errors are read, not shown: setup sums them up.
  const { child } = await runServiceCommand('check', [], { env, stdio: ['ignore', 'pipe', 'pipe'], release, exact: true });
  if (!child) {
    output.write('Could not check: uvx is not on PATH. Install uv (https://docs.astral.sh/uv/).\n');
    return 1;
  }
  const read = { stdout: '', stderr: '' };
  for (const stream of ['stdout', 'stderr']) {
    child[stream].on('data', (chunk) => {
      if (read[stream].length < REPORT_CHARS) read[stream] += chunk.toString('utf8');
    });
  }
  const code = await new Promise((resolve) => {
    child.on('error', () => resolve(127));
    child.on('close', (exitCode, signal) => resolve(signal ? 1 : exitCode ?? 1));
  });
  if (code === 0) {
    output.write(`${oneKey ? 'Key works' : 'Keys work'}. The memory service starts by itself when an agent needs it.\n`);
    return 0;
  }
  output.write(`${checkFailure(lastReport(read.stdout) ?? lastReport(read.stderr), code, preset).join('\n')}\n`);
  return 1;
}

/** Characters of the check's output `setup` reads; its report is one short line. */
const REPORT_CHARS = 1 << 16;

/** The last JSON object line of the check's output, else null. */
export function lastReport(text) {
  let found = null;
  for (const line of text.split('\n')) {
    try {
      const value = JSON.parse(line);
      if (value && typeof value === 'object' && !Array.isArray(value)) found = value;
    } catch {
      // not a report line
    }
  }
  return found;
}

/** A word the check report gives (a code), shown only when it is a plain identifier. */
const plainCode = (value) => (typeof value === 'string' && /^[A-Za-z0-9_.-]{1,64}$/.test(value) ? value : null);

/**
 * Two lines for a failed check: what failed (the model, and the HTTP status
 * and the provider's error code when the report has them), then one hint.
 * The report is the check's own (`ok`, `role`, `code`, `provider_code`,
 * `hint`) or a refused configuration (`status: failed`, `code`, `message`).
 */
export function checkFailure(report, exitCode, preset) {
  const modelStudio = preset === 'default' || preset === 'fast';
  const code = plainCode(report?.code);
  if (!report || !code) {
    return [`Check failed: \`quotemem check\` exited with ${exitCode}.`, 'Run `quotemem check` to see why; the settings are saved.'];
  }
  if (report.status === 'failed') {
    const message = typeof report.message === 'string' && printable(report.message) ? report.message : 'Run `quotemem check` to see why.';
    return [`Check failed: ${code}.`, message];
  }
  const model = report.role === 'embedding' ? 'embedding model' : report.role === 'chat' ? 'chat model' : 'model';
  const http = /^http_([0-9]{3})$/.exec(code)?.[1];
  const providerCode = plainCode(report.provider_code);
  const what = [http ? `HTTP ${http}` : code, providerCode].filter(Boolean).join(' ');
  const keyName = report.role === 'embedding' ? 'embedding key' : 'chat key';
  let hint;
  if (/arrear/i.test(providerCode ?? '')) {
    hint = 'The Alibaba Cloud account is overdue: top it up, then run `quotemem check`.';
  } else if (providerCode === 'AccessDenied' || (http === '403' && !/api.?key/i.test(providerCode ?? ''))) {
    hint = 'Check that the model is activated and your account or API key is allowed to use it.';
  } else if (http === '401' || /api.?key/i.test(providerCode ?? '')) {
    hint = modelStudio
      ? `Use a Model Studio key (${new URL(MODEL_STUDIO_CONSOLE).host}, China region), not a DeepSeek key; run \`quotemem setup\` again.`
      : `The ${keyName} was refused. Run \`quotemem setup\` again with a working key.`;
  } else if (http === '429') {
    hint = 'The provider is rate limiting or out of quota; run `quotemem check` later.';
  } else {
    const given = typeof report.hint === 'string' && printable(report.hint) ? report.hint.replace(/\.$/, '') : null;
    hint = `${given ?? 'Run `quotemem check` to see why'}; the settings are saved.`;
  }
  return [`Check failed: ${model}, ${what}.`, hint];
}

/** `quotemem status`: whether the service runs, where, and its log. */
export async function cmdStatus(env = process.env, { release, probe }) {
  const auto = await core('autostart.mjs');
  const { pauseEpoch, STOPPED_MESSAGE } = await core('lifecycle.mjs');
  const { hostEnv } = await import(pathToFileURL(path.join(here, '..', 'hooks', 'env.mjs')).href);
  const { resolveSettings } = await core('config.mjs');
  const settings = resolveSettings({}, hostEnv(env).env, { client: CLI_CLIENT, version: release });
  const paths = auto.servicePaths(env);
  const state = auto.serviceState(env);
  auto.capLog(paths.log);
  const lines = [];
  const { onThisComputer, pinnedUrl } = await core('http.mjs');
  // A service on this computer is reached at one address (`localhost` is 127.0.0.1).
  const health = settings.url ? await probe(`${onThisComputer(settings.url) ? pinnedUrl(settings.url) : settings.url}/health`, { method: 'GET' }) : { status: 0, error: 'no URL' };
  const answering = health.status >= 200 && health.status < 300;
  lines.push(`memory service: ${answering ? 'running' : state.running ? 'starting (not answering yet)' : 'not running'}`);
  lines.push(`url: ${settings.url ?? '(invalid QUOTEMEM_URL)'}${health.status ? ` (/health ${health.status})` : ''}`);
  if (state.record && state.running) {
    lines.push(`pid: ${state.record.pid ?? 'unknown'} (started ${new Date(state.record.startedAt).toISOString()} by a plugin)`);
    lines.push(`version: quotemem==${state.record.release ?? '?'}`);
  } else if (answering) {
    lines.push('pid: not recorded (started by hand, not by a plugin)');
  }
  lines.push(`log: ${paths.log}`);
  lines.push(`settings: ${fs.existsSync(paths.envFile) ? paths.envFile : 'none (run `quotemem setup`)'}`);
  lines.push(`review: ${reviewLine(auto.readServiceEnv(env))}`);
  const local = settings.localService;
  const stopped = local && pauseEpoch(paths.dir, { env, release });
  const runEnv = auto.serviceEnvironment(env, auto.readServiceEnv(env));
  const launcher = local?.autostart ? auto.serviceLauncher(runEnv, { release, extra: auto.wantsTrayExtra(runEnv) ? 'tray' : null }) : null;
  const through = launcher && launcher.kind !== 'uvx' ? `the QuoteMem app's Python, ${launcher.command}` : 'uvx';
  lines.push(`autostart: ${stopped ? STOPPED_MESSAGE : !local ? 'off (QUOTEMEM_URL is not on this computer)' : local.autostart ? `on (quotemem==${release} through ${through})` : !local.configured ? 'off (run `quotemem setup`)' : 'off (QUOTEMEM_AUTOSTART=0)'}`);
  const other = answering && local ? await otherUserNote(settings, env) : null;
  if (other) lines.push(`problem: ${other}`);
  process.stdout.write(`${lines.join('\n')}\n`);
  return answering && !other ? 0 : 1;
}

/**
 * Two people signed in at once share the default port: the service there may
 * be another user's, which refuses this user's token. Null when it is not.
 */
// The user of the program on the service's port (null when it cannot be read).
async function ownerOfPort(settings) {
  const proc = await core('proc.mjs');
  const { OWNER_LOOKUP_MS, listenerAddress } = await core('listener.mjs');
  const parsed = new URL(settings.url);
  return proc.portOwnerAsync(settings.localService.port, listenerAddress(parsed.hostname), { timeoutMs: OWNER_LOOKUP_MS });
}

async function otherUserNote(settings, env) {
  const proc = await core('proc.mjs');
  let owner = null;
  if (settings.token) {
    const { checkedGet } = await core('http.mjs');
    // The token goes only to a listener that proved it holds it (the plugins'
    // own check), at the address it checked, on the connection it proved.
    // The port's owner is read only to explain a refusal (describeRefusal,
    // or a 401 below), once.
    const checked = await checkedGet(settings, '/agent/status');
    if (!checked.verdict.ok) return (await core('listener.mjs')).describeRefusal(settings, checked.verdict, { env });
    if (checked.status !== 401) return null;
    owner = await ownerOfPort(settings);
  } else {
    // No token to check with: only the port's owner can tell.
    owner = await ownerOfPort(settings);
    if (!(owner && !owner.mine)) return null;
  }
  return `the memory service at ${settings.url} ${owner && !owner.mine ? `runs as another user (${owner.owner})` : 'refused this user\'s token'}: it may be another user's QuoteMem on this computer (two people signed in at once). Give this user a port of its own: QUOTEMEM_URL=http://127.0.0.1:${proc.userPort(env)} in ~/.quotemem/env and in the environment Claude Code, Codex and DSH start in (its plugins then start its own service there)`;
}

/**
 * Whether a stopService result leaves no recorded service running: it
 * stopped, or none was running (none recorded, or the recorded one is gone).
 * @param {{stopped: boolean, message: string, kept?: string}} result
 */
export function stopSucceeded(result) {
  return result.stopped || Boolean(result.kept) || /not running|no started/.test(result.message);
}

/** `quotemem stop`: stop the instance a plugin started (only that one). */
export async function cmdStop(env = process.env, argv = []) {
  const { bundledRuntime, recordedRuntime, servicePaths, stopService, SERVICE_RELEASE } = await core('autostart.mjs');
  const { shutdownLifecycle } = await core('lifecycle.mjs');
  const { hostEnv } = await import(pathToFileURL(path.join(here, '..', 'hooks', 'env.mjs')).href);
  const runtime = argv[0]?.slice('--runtime='.length);
  if (argv.length > 0 && (argv.length !== 1 || !argv[0].startsWith('--runtime=') || !path.isAbsolute(runtime))) return 2;
  const full = hostEnv(env).env;
  const bundle = runtime && process.platform === 'win32' ? path.dirname(path.dirname(runtime)) : bundledRuntime()?.root;
  const recorded = recordedRuntime(full)?.python;
  const pythonDir = recorded ? path.dirname(path.dirname(recorded)) : null;
  const desktop = bundle ?? (pythonDir && (process.platform === 'win32' ? pythonDir : path.dirname(pythonDir)));
  const result = await shutdownLifecycle(servicePaths(full).dir, { bundle: desktop, source: desktop ?? here, env: full, release: SERVICE_RELEASE }, async (workers, verify, deadline) => {
    const service = await stopService(full, runtime ? { runtime, release: null, deadline } : { deadline });
    const error = workers ?? (stopSucceeded(service) ? await verify() : service.message);
    return { error, message: service.message };
  });
  if (result.error) {
    process.stderr.write(`${result.error}\n`);
    return 1;
  }
  process.stdout.write(`${result.message}. Run quotemem start when you want memory again.\n`);
  return 0;
}

/** The review of service.env, for `status` and `doctor`. */
function reviewLine(serviceEnv) {
  const review = reviewOf(serviceEnv);
  if (!review.value) return `${REVIEW}=${serviceEnv[REVIEW]} in service.env is not fast, standard or full; the service refuses it (run \`quotemem setup\`)`;
  return `${review.value}${review.source === 'default' ? ' (the default)' : ''}; fixed when a store is created, \`quotemem rebuild --review\` moves a store to another`;
}

// The service's defaults when service.env names no model (src/quotemem/core/model_identity.py).
const DEFAULT_CHAT_MODEL = 'deepseek-v4.1-flash';
const DEFAULT_EMBED_MODEL = 'qwen3.7-text-embedding';

function hostOf(url) {
  try { return new URL(url).host; } catch { return url; }
}

/**
 * The doctor's line about the models service.env configures: each role's model and host,
 * whether the judge follows chat, and whether each key is set (never the key).
 */
export function modelsLine(serviceEnv) {
  const v = (name) => String(serviceEnv?.[name] ?? '').trim();
  const chatUrl = v('QUOTEMEM_CHAT_BASE_URL') || DASHSCOPE_URL;
  const chat = `${v('QUOTEMEM_CHAT_MODEL') || `${DEFAULT_CHAT_MODEL} (default)`} at ${hostOf(chatUrl)}`;
  const judgeSet = ['PROVIDER', 'MODEL', 'BASE_URL', 'MODEL_PATTERN'].some((s) => v(`QUOTEMEM_JUDGE_${s}`));
  const judge = judgeSet
    ? `${v('QUOTEMEM_JUDGE_MODEL') || 'the chat model'} at ${hostOf(v('QUOTEMEM_JUDGE_BASE_URL') || chatUrl)}`
    : 'follows chat';
  const embed = local(serviceEnv ?? {}) ? `${v('QUOTEMEM_EMBED_MODEL')} (local)` : `${v('QUOTEMEM_EMBED_MODEL') || `${DEFAULT_EMBED_MODEL} (default)`} at ${hostOf(v('QUOTEMEM_EMBED_BASE_URL') || chatUrl)}`;
  const key = (name) => (v(name) ? 'set' : 'not set');
  return `models: chat ${chat}; judge ${judge}; embeddings ${embed}; keys: chat ${key('QUOTEMEM_CHAT_API_KEY')}, embeddings ${local(serviceEnv ?? {}) ? 'not required' : key('QUOTEMEM_EMBED_API_KEY')} (not shown; \`quotemem check\` calls each model, and the memory console's Settings changes them)`;
}

/** Doctor lines about the setup and autostart: [good (true/false/null), text]. */
export async function doctorLines(env, settings) {
  const auto = await core('autostart.mjs');
  const { pauseEpoch, STOPPED_MESSAGE } = await core('lifecycle.mjs');
  const paths = auto.servicePaths(env);
  const out = [];
  let stat = null;
  try { stat = fs.statSync(paths.envFile); } catch { /* none */ }
  if (stat) {
    const loose = process.platform !== 'win32' && (stat.mode & 0o077) !== 0;
    out.push([loose ? false : true, loose ? `${paths.envFile} can be read by other users; run chmod 600 on it` : `service settings in ${paths.envFile} (keys not shown)`]);
  } else {
    out.push([null, `no service settings (${paths.envFile}); run \`quotemem setup\` once so the memory service starts by itself`]);
  }
  const serviceEnv = auto.readServiceEnv(env);
  if (serviceEnv) out.push([reviewOf(serviceEnv).value ? true : false, `review: ${reviewLine(serviceEnv)}`]);
  if (serviceEnv) out.push([null, modelsLine(serviceEnv)]);
  const local = settings.localService;
  if (!local) out.push([null, 'autostart: off, QUOTEMEM_URL is not on this computer']);
  else if (pauseEpoch(paths.dir, { env, release: auto.SERVICE_RELEASE })) out.push([null, `autostart: ${STOPPED_MESSAGE}`]);
  else if (local.autostart) out.push([true, `autostart: on; a plugin starts the service when nothing answers at ${settings.url}`]);
  else if (local.configured) out.push([null, 'autostart: off (QUOTEMEM_AUTOSTART=0)']);
  else out.push([null, 'autostart: off until `quotemem setup` is run']);
  for (const line of await addressLines(env, settings, auto)) out.push(line);
  const state = auto.serviceState(env);
  if (state.record && state.running) out.push([true, `started by a plugin: pid ${state.record.pid ?? 'unknown'}, log ${paths.log}`]);
  else if (state.record) out.push([null, `the last started service (pid ${state.record.pid ?? 'unknown'}) is not running; see ${paths.log}`]);
  out.push(...compactionLines(local));
  if (local?.dataDir) {
    const dir = path.join(local.dataDir, 'console');
    if (fs.existsSync(dir)) for (const file of fs.readdirSync(dir, { withFileTypes: true })) {
      if (/^photos-pending-[a-f0-9]{64}$/.test(file.name)) {
        out.push([false, `An unfinished photo deletion has a record at ${path.join(dir, file.name)}. Leave this file in place. If it persists after restart, recover the original record before using this album.`]);
        continue;
      }
      if (!file.isDirectory() || !/^photos-set-aside-[a-z0-9_]{8}$/.test(file.name)) continue;
      out.push([false, `An unreadable photo album was set aside in ${path.join(dir, file.name)}. Later forgets do not reach this copy. After recovery, delete it with quotemem doctor --delete-album ${file.name} --yes.`]);
    }
  }
  // Windows: background processes start through PowerShell, so they hold
  // none of an agent's handles; without it they are started directly.
  const proc = await core('proc.mjs');
  const launcher = proc.launcherCheck({ env });
  if (launcher) {
    out.push(launcher.ok
      ? [true, `background processes start through PowerShell (${launcher.detail}), holding none of an agent's handles`]
      : [false, `PowerShell cannot start background processes here (${launcher.detail}): the plugins start them directly, so a program that reads an agent's output through a pipe may wait until they end`]);
  }
  for (const file of directStartFiles(paths.dir, settings.stateDir, proc.DIRECT_START_FILE)) {
    let record = null;
    try { record = JSON.parse(fs.readFileSync(file, 'utf8')); } catch { continue; }
    const at = Number.isFinite(record?.at) ? new Date(record.at).toISOString() : 'an unknown time';
    out.push([false, `a background process was last started directly at ${at} (PowerShell: ${record?.reason ?? 'unknown'}); see ${file}`]);
  }
  return out;
}

/**
 * Doctor lines about the service's address: where the URL came from, a
 * QUOTEMEM_URL on the earlier default port, a service recorded on a port the
 * plugins do not follow, a program on the earlier default address.
 */
export async function addressLines(env, settings, auto, { probe = answers } = {}) {
  const out = [];
  if (!settings.url) return out;
  const port = (url) => { try { return Number(new URL(url).port); } catch { return 0; } };
  const earlier = `http://127.0.0.1:${auto.EARLIER_DEFAULT_PORT}`;
  const set = String(env.QUOTEMEM_URL ?? '').trim();
  if (set && auto.isEarlierDefaultUrl(set)) {
    out.push([null, `QUOTEMEM_URL=${set} is the default address of earlier releases: it names the service on this computer, so the tools with it use that service where it runs and start it on port ${auto.EARLIER_DEFAULT_PORT} when none runs. To use the current default (${auto.DEFAULT_URL}), remove QUOTEMEM_URL from ~/.quotemem/env and from the environment the agents start in`]);
  }
  if (settings.urlSource === 'env') return out;
  const recorded = auto.recordedAddress(env);
  if (settings.urlSource === 'recorded') out.push([true, `the service runs at ${settings.url}, as it recorded in ${recorded?.file ?? auto.RECORD_FILE}`]);
  if (settings.urlSource === 'started') {
    out.push([null, port(settings.url) === auto.EARLIER_DEFAULT_PORT
      ? `the plugins use the service they started at ${settings.url}, the default address of earlier releases; once it stops (\`quotemem stop\`) the next one starts at ${auto.DEFAULT_URL}`
      : `the plugins use the service they started at ${settings.url}; it records its address in ${auto.RECORD_FILE} in its data folder once its store is open`]);
  }
  if (recorded && recorded.url !== settings.url) {
    out.push([null, `the service of this data folder runs at ${recorded.url} (${recorded.file}); the plugins use it only with QUOTEMEM_URL=${recorded.url} in ~/.quotemem/env and in the environment the agents start in`]);
  }
  if (port(settings.url) !== auto.EARLIER_DEFAULT_PORT && await probe(`${earlier}/health`)) {
    out.push([null, `a program answers at ${earlier}, the default address of earlier releases: if it is a QuoteMem service you started by hand, stop it and start the current release, so the plugins reach it at ${settings.url} (one data folder is open in one service at a time)`]);
  }
  return out;
}

// Whether anything answers HTTP at a URL within a second and a half.
async function answers(url) {
  try {
    await fetch(url, { method: 'GET', signal: AbortSignal.timeout(1500) });
    return true;
  } catch {
    return false;
  }
}

// The new copies of the database files that a stopped `quotemem compact`
// leaves beside the store: they hold its live rows as they were, which later
// forgets do not reach. The service removes them when it next starts, before
// it opens the store; `compacting.json` names the compaction's process while
// it runs.
const COMPACT_COPIES = ['memory.db', 'hb-system.db'].flatMap((name) => ['', '-wal', '-shm', '-journal'].map((log) => `${name}.compact${log}`));

function compactionLines(local) {
  if (!local) return [];
  const workspace = path.join(local.dataDir, 'workspace');
  const copies = COMPACT_COPIES.filter((name) => fs.existsSync(path.join(workspace, name)));
  if (copies.length === 0) return [];
  let marker = null;
  try { marker = JSON.parse(fs.readFileSync(path.join(workspace, 'compacting.json'), 'utf8')); } catch { /* none */ }
  if (Number.isInteger(marker?.pid) && marker.pid > 0 && processAlive(marker.pid)) {
    return [[null, `\`quotemem compact\` (pid ${marker.pid}) is rewriting the store in ${workspace}`]];
  }
  return [[false, `a stopped \`quotemem compact\` left ${copies.join(', ')} in ${workspace}, a copy of the store that later forgets do not reach: the service removes it when it next starts, or run \`quotemem doctor --compact\` again`]];
}

/** Whether a process with this id runs (signal 0 tests and sends nothing). */
function processAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error?.code === 'EPERM';
  }
}

// The direct-start records: ~/.quotemem's, each agent's state folder in it,
// and the state folder in use.
function directStartFiles(dir, stateDir, name) {
  const dirs = new Set([dir, ...(stateDir ? [stateDir] : [])]);
  try {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) if (entry.isDirectory()) dirs.add(path.join(dir, entry.name));
  } catch {
    // none yet
  }
  return [...dirs].map((folder) => path.join(folder, name)).filter((file) => fs.existsSync(file));
}
