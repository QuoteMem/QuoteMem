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

import { writeFileAtomic } from '../core/lock.mjs';
import { installedPath } from '../core/entry.mjs';
import {
  isLoopbackUrl, plainHttpUrl, recordedAddress, serviceDataDir, serviceEnvProblem, uvFailure,
} from '../core/autostart.mjs';
import { homeDir } from '../core/proc.mjs';
import { newer, readUpdate } from '../core/release.mjs';
import { control } from '../core/changeover.mjs';
import { updatesOn } from '../core/update.mjs';
import {
  MAX_ID_CHARS as MAX_USER_CHARS, blockedPort, datasetName, flag, hostEnv, limitedUser,
  resolveSettings,
} from '../core/config.mjs';
import { storePath } from '../core/token.mjs';
import { queueReport, wakeQueues } from '../core/diskqueue.mjs';
import { fileSink, makeLog, reportLines } from '../core/log.mjs';
import { diskProblem, queuedLine, stateFolders } from '../core/folders.mjs';
import { modelDownload } from './local-model.mjs';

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
 * cut off or waiting too long). `off` asks for no thinking immediately.
 * `none` waits until a reply shows thinking before asking. An empty value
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

/** The name a store has for the local model that QuoteMem downloads (agent/model_cache.py). */
export const LOCAL_MODEL = 'quotemem-qwen3-0.6b-q8-v1';

/** The service names the local model itself: the downloaded one, or the file QUOTEMEM_LOCAL_MODEL gives. */
export function useLocal(values) {
  delete values.QUOTEMEM_EMBED_BASE_URL;
  delete values.QUOTEMEM_EMBED_API_KEY;
  delete values.QUOTEMEM_EMBED_MODEL;
  values.QUOTEMEM_EMBED_PROVIDER = 'local';
  return values;
}

/** Whether a provider at `url` is called with a key: a server on this computer may have none. */
export const needsKey = (url) => !isLoopbackUrl(url ?? '');

// Do this before saving even if the user skips the online check.
export function fitsStore(dataDir, values, previous) {
  // Setup can save without running the service check. Respect its folder marker here too.
  try {
    let folder = path.resolve(dataDir);
    const optional = { throwIfNoEntry: false };
    while (path.dirname(folder) !== folder && !fs.lstatSync(folder, optional)) {
      folder = path.dirname(folder);
    }
    for (let dir = fs.realpathSync(folder); ; dir = path.dirname(dir)) {
      if (fs.statSync(path.join(dir, 'quotemem-demo'), optional)?.isFile()) return false;
      if (path.dirname(dir) === dir) break;
    }
  } catch {
    return false;
  }
  const local = values.QUOTEMEM_EMBED_PROVIDER === 'local';
  if (!local && word(previous.QUOTEMEM_EMBED_PROVIDER) !== 'local') return true;
  if (local && (word(previous.QUOTEMEM_EMBED_COMMAND) || !flag(previous.QUOTEMEM_EMBED_SEND_DIMENSIONS, true))) return false;
  // Only the service can name another model file: it compares that one with the store.
  if (local && previous.QUOTEMEM_LOCAL_MODEL) return true;
  try {
    const binding = JSON.parse(fs.readFileSync(path.join(dataDir, 'agent.json'), 'utf8'));
    return binding.embedding_model === (local ? LOCAL_MODEL : values.QUOTEMEM_EMBED_MODEL);
  } catch (error) {
    return error.code === 'ENOENT';
  }
}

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
  local: Object.freeze({
    label: 'local embeddings (Qwen3 0.6B, about 665 MB download) with DeepSeek chat on Model Studio',
    values: Object.freeze(useLocal({ ...COMPETITION, QUOTEMEM_CHAT_REASONING: CHAT_REASONING.off })),
  }),
});
const PRESET_NAMES = ['default', 'fast', 'custom', 'local'];
/** The default choice starts with no thinking parameter. */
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
const REVIEW_NAMES = Object.keys(REVIEWS);
/** A word of the settings as the service reads it: in any letter case, and '' for an empty line. */
const word = (value) => String(value ?? '').trim().toLowerCase();

/** The review service.env gives a new store; null for a value the service would refuse. */
export function reviewOf(serviceEnv) {
  const saved = word(serviceEnv?.[REVIEW]) || DEFAULT_REVIEW;
  return REVIEW_NAMES.includes(saved) ? saved : null;
}

/** The review of the store in `dataDir`, by the store's own file; null when there is none to read. */
export function storeReview(dataDir) {
  try {
    const { add_mode: mode, review } = JSON.parse(fs.readFileSync(path.join(dataDir, 'workspace', 'workspace.json'), 'utf8')).providers;
    return review ?? { agent: DEFAULT_REVIEW, full: 'full' }[mode] ?? 'fast';
  } catch {
    return null;
  }
}

/** The variables `setup` writes; any other line of service.env is kept as it is. */
export const MANAGED = [
  'QUOTEMEM_CHAT_BASE_URL', 'QUOTEMEM_CHAT_MODEL', 'QUOTEMEM_CHAT_API_KEY', 'QUOTEMEM_CHAT_STRUCTURED_OUTPUT',
  'QUOTEMEM_CHAT_REASONING', 'QUOTEMEM_CHAT_MODEL_PATTERN',
  'QUOTEMEM_EMBED_PROVIDER', 'QUOTEMEM_EMBED_BASE_URL', 'QUOTEMEM_EMBED_MODEL', 'QUOTEMEM_EMBED_API_KEY',
  REVIEW, USER,
];
const KEYS = new Set(['QUOTEMEM_CHAT_API_KEY', 'QUOTEMEM_EMBED_API_KEY']);
/** Those that take one of a few words: setup compares and writes them in their one spelling. */
const WORDS = new Set(['QUOTEMEM_CHAT_STRUCTURED_OUTPUT', 'QUOTEMEM_CHAT_REASONING', 'QUOTEMEM_EMBED_PROVIDER', REVIEW]);
const BUDGET = 'QUOTEMEM_DAILY_BUDGET_USD';
const STRUCTURED = new Set(['json_schema', 'json_object']);
/** The options that set one value each, with the variable they set. */
const VALUE_OPTIONS = [
  ['chat-url', 'QUOTEMEM_CHAT_BASE_URL'], ['chat-model', 'QUOTEMEM_CHAT_MODEL'],
  ['chat-structured-output', 'QUOTEMEM_CHAT_STRUCTURED_OUTPUT'], ['chat-model-pattern', 'QUOTEMEM_CHAT_MODEL_PATTERN'],
  ['embed-url', 'QUOTEMEM_EMBED_BASE_URL'], ['embed-model', 'QUOTEMEM_EMBED_MODEL'],
];
const MODEL_OPTIONS = ['chat-url', 'chat-model', 'embed-url', 'embed-model'];

const CHECK_COST =
  'Your provider may charge for checks. Embedding calibration may need extra calls.';

export const SETUP_USAGE = `usage: quotemem setup [options]

Asks which models the memory service calls, saves the settings to
~/.quotemem/service.env (mode 600), and checks them with \`quotemem check\`.
${CHECK_COST}
After that the service starts on this computer whenever an agent needs it.
The terminal shows one * per character as you type a key. Setup never
takes keys from the command line.

presets (--preset NAME):
  default   recommended, the competition configuration: chat model
            deepseek-v4.1-flash-1017 with thinking at high effort, embedding
            model qwen3.7-text-embedding (1024 dimensions), both through
            Alibaba Cloud Model Studio (DashScope) with one key. Saving
            memories is slower (a large batch of corrections can take
            minutes), and thinking adds output tokens to the bill.
  fast      the same models with thinking off: memories are saved in
            seconds.
  local     fast chat through Model Studio and Qwen3 embeddings on
            this computer (about 665 MB on first use).
  custom    any OpenAI-compatible chat and embedding endpoints, models and
            keys. A server on this computer (http://127.0.0.1:...) needs no key.
Default, fast and local take a Model Studio API key from ${MODEL_STUDIO_CONSOLE}
(China region). A DeepSeek platform key or an international Model Studio key
is refused there.

review (--review NAME; asked after the models, Enter keeps the saved one,
else standard). It decides whether a new memory repeats, updates or corrects
a stored one, and it is fixed when the memory store is created: to change it,
rebuild the store with this release (\`quotemem rebuild --from <data dir>
--to <new data dir> --review NAME\`, then point QUOTEMEM_DATA_DIR at the new one).
  fast      local review rules only, as in the competition submission: no
            review calls, the fastest and cheapest. A change said outright
            ("Hangzhou, not Beijing") retires the old memory.
  standard  the default: the chat model reviews only the new memories that may
            repeat, update or correct a stored one.
  full      the chat model reviews every new memory: the slowest and most
            careful, with the most model calls.

options (each skips its question):
  --local-embeddings             Qwen3 0.6B on this computer (about 665 MB on first use), or
               the GGUF embedding model QUOTEMEM_LOCAL_MODEL names in service.env
  --preset default|fast|custom|local   (the fast preset turns thinking off; it is not
               the fast review)
  --review fast|standard|full         written as QUOTEMEM_REVIEW
  --user NAME  the memory name every agent saves under (asked last; Enter keeps
               the saved one, else your OS user name). Written as QUOTEMEM_USER_ID
               to service.env and to ~/.quotemem/env. Use the same name on every
               device that shares one memory.
  --chat-url URL --chat-model NAME --chat-structured-output json_schema|json_object
  --chat-reasoning high|off|default   high effort, ask for no thinking
               immediately, or start without a parameter and ask for no
               thinking if a reply shows it (QUOTEMEM_CHAT_REASONING=none)
  --chat-model-pattern REGEX          model ids the replies may report
  --embed-url URL --embed-model NAME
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
QUOTEMEM_CHAT_REASONING=${CHAT_REASONING.off} asks for no thinking. The memory
review's judge uses the chat model unless QUOTEMEM_JUDGE_MODEL (and
QUOTEMEM_JUDGE_BASE_URL, QUOTEMEM_JUDGE_API_KEY) name another. The memory
console's Settings page changes the models of the running service; that choice
counts before this file until you run setup again.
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

export function sameHost(a, b) {
  try {
    return new URL(a).host === new URL(b).host;
  } catch {
    return false;
  }
}

/** What `addressOf` says of the model on this computer. */
const LOCAL = 'local';

/**
 * Where the service asks a part of the models (CHAT, JUDGE or EMBED) under these lines, as
 * core/model_identity.py resolves it: its own address, else that of the provider it names, else
 * where chat is asked.
 */
export function addressOf(lines, part) {
  const provider = word(lines[`QUOTEMEM_${part}_PROVIDER`]);
  if (provider === LOCAL) return LOCAL;
  const own = lines[`QUOTEMEM_${part}_BASE_URL`];
  if (!own && !provider && part !== 'CHAT') return addressOf(lines, 'CHAT');
  return (own || lines.DASHSCOPE_BASE_URL || DASHSCOPE_URL).replace(/\/+$/, '');
}

/** The saved key of a part, when the new `values` ask it at the address the key was saved for. */
export function savedKey(previous, values, part) {
  const key = previous[`QUOTEMEM_${part}_API_KEY`];
  return key && addressOf(previous, part) === addressOf({ ...others(previous), ...values }, part) ? key : '';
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

  const cli = installedPath(import.meta.url, new URL('./quotemem.mjs', import.meta.url));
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

async function askKey(ask, label, saved, fallbackLabel, out, where = null, needed = true) {
  const hint = saved ? 'Enter keeps the saved key' : fallbackLabel ? `Enter uses ${fallbackLabel}` : needed ? null : 'Enter for none';
  const notes = [where, hint].filter(Boolean).join('; ');
  for (;;) {
    const key = await ask(`${label}${notes ? ` (${notes})` : ''}: `, { secret: true });
    if (key === '' && (saved || fallbackLabel || !needed)) return null;
    if (key && printable(key) && !/\s/.test(key)) return key;
    out.write(key ? '  a key is printable text without spaces\n' : '  a key is needed\n');
  }
}

/** The preset whose model values `values` holds, keys and the review aside, else null. */
export function presetOf(values) {
  if (values.QUOTEMEM_EMBED_PROVIDER === 'local') values = useLocal({ ...values });
  for (const [name, preset] of Object.entries(PRESETS)) {
    const names = new Set([...Object.keys(preset.values), ...MANAGED.filter((n) => !KEYS.has(n) && n !== REVIEW && n !== USER)]);
    if ([...names].every((n) => (values[n] ?? '') === (preset.values[n] ?? ''))) return name;
  }
  return null;
}

/** The lines of service.env that setup asks nothing about. */
const others = (lines) => Object.fromEntries(Object.entries(lines).filter(([name]) => !MANAGED.includes(name)));

/** The address and the model a part of the models is asked at; a judge without its own is chat. */
function askedAt(lines, part) {
  const own = (name) => lines[`QUOTEMEM_${part}_${name}`];
  const address = addressOf(lines, part);
  if (address === LOCAL) return LOCAL;
  const follows = part === 'JUDGE' && !own('PROVIDER') && !own('MODEL') && !own('BASE_URL');
  return `${address} ${(follows ? lines.QUOTEMEM_CHAT_MODEL : own('MODEL')) || ''}`;
}

/**
 * The lines of service.env that setup asks nothing about, as they go with new `values`. A key
 * goes only to the address it was given for: where chat moves, a judge with a key and no address
 * stays at chat's earlier one, and a judge at another address keeps the key it had from chat. A
 * price goes with its model and address, and a daily budget with the prices it counts by.
 */
export function keptLines(previous, values) {
  const kept = others(previous);
  const now = () => ({ ...kept, ...values });
  const had = (part) => previous[`QUOTEMEM_CHAT_${part}`];
  const judged = addressOf(previous, 'JUDGE');
  const itsProviders = kept.DASHSCOPE_API_KEY && word(kept.QUOTEMEM_JUDGE_PROVIDER) !== 'custom';
  if (kept.QUOTEMEM_JUDGE_API_KEY && addressOf(now(), 'JUDGE') !== judged) {
    kept.QUOTEMEM_JUDGE_BASE_URL = judged;
    if (!kept.QUOTEMEM_JUDGE_MODEL && had('MODEL')) kept.QUOTEMEM_JUDGE_MODEL = had('MODEL');
  } else if (addressOf(now(), 'JUDGE') !== addressOf(now(), 'CHAT') && needsKey(judged) && had('API_KEY')
      && !kept.QUOTEMEM_JUDGE_API_KEY && !itsProviders) {
    kept.QUOTEMEM_JUDGE_API_KEY = had('API_KEY');
  }
  for (const part of ['CHAT', 'JUDGE', 'EMBED']) {
    if (askedAt(now(), part) === askedAt(previous, part)) continue;
    for (const name of Object.keys(kept)) if (name.startsWith(`QUOTEMEM_${part}_PRICE_`)) delete kept[name];
  }
  // Prices chosen on the memory console do not count: setup drops that choice.
  if (!priced(now())) delete kept[BUDGET];
  return kept;
}

/**
 * Whether the lines hold the prices a daily budget needs, as agent/spend.py asks for them: a
 * judge without a price is counted at chat's, and embeddings made on this computer cost nothing.
 */
function priced(lines) {
  const here = word(lines.QUOTEMEM_EMBED_COMMAND) !== '' || addressOf(lines, 'EMBED') === LOCAL;
  return ['CHAT_PRICE_INPUT', 'CHAT_PRICE_OUTPUT', ...(here ? [] : ['EMBED_PRICE'])].every((name) => !unset(lines[`QUOTEMEM_${name}_PER_MTOK`]));
}

/** Whether a daily budget of service.env goes with the prices it counted by. */
export const losesBudget = (previous, values) => Number.isFinite(Number.parseFloat(previous[BUDGET])) && !keptLines(previous, values)[BUDGET];

/** What setup says when a choice of models may still stand, and when a daily budget is gone. */
const MODELS_STAY = 'If you chose models on the memory console, they still count before these. Undo the choice on its Settings page, or run `quotemem settings clear models`.';
const BUDGET_GONE = 'note: there is no daily budget any more. It needs the price of each model, and the prices belonged to the earlier models. Set the prices and the budget on the Settings page of the memory console.';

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
  const kept = Object.entries(keptLines(previous, values));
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
  writeFileAtomic(paths.envFile, text, { mode: process.platform === 'win32' ? undefined : 0o600 });
}

// The service commands that call the running service; the others work on a
// store or check the model settings on this computer.
export const CLIENT_COMMANDS = new Set(['memories', 'import', 'repair', 'delete-user', 'cloud', 'forget', 'phone', 'place', 'settings', 'remove-kept']);
const unset = (value) => value === undefined || value === null || value === '';

/**
 * Where a command is given the option `name` (argparse also takes the start
 * of it, `--ur` for `--url`), as {index, prefix, value}: the argument that
 * holds the value, the text before the value in it, and the value. The last
 * one counts.
 */
function optionValues(argv, name) {
  const found = [];
  for (const [index, arg] of argv.entries()) {
    const option = arg.split('=', 1)[0];
    if (option.length < 3 || !name.startsWith(option)) continue;
    found.push(arg !== option ? { index, prefix: `${option}=`, value: arg.slice(option.length + 1) } : { index: index + 1, prefix: '', value: argv[index + 1] ?? null });
  }
  return found;
}

/**
 * The URL a client command calls, as the service's commands pick it:
 * `--url`, else QUOTEMEM_URL, else the default; an empty value counts as
 * none, and the value is trimmed.
 */
function calledUrl(argv, env) {
  return (optionValues(argv, '--url').at(-1)?.value || env.QUOTEMEM_URL || '').trim();
}

/**
 * Whether a client command names another data folder than the one of the
 * agents' service: with `--data-dir`, else with this environment's
 * QUOTEMEM_DATA_DIR where service.env has no such line (it counts first).
 */
async function namesAnotherFolder(argv, env, serviceEnv) {
  const named = optionValues(argv, '--data-dir').at(-1)?.value || (unset(serviceEnv?.QUOTEMEM_DATA_DIR) ? env.QUOTEMEM_DATA_DIR : '');
  if (!named?.trim()) return false;
  const { dataDirOf, serviceEnvironment, servicePaths } = await core('autostart.mjs');
  const real = (dir) => {
    if (process.platform === 'win32') return storePath(dir);
    try {
      return fs.realpathSync.native(dir);
    } catch {
      return dir;
    }
  };
  const requested = dataDirOf({ ...env, QUOTEMEM_DATA_DIR: named });
  const configured = dataDirOf(serviceEnvironment(env, serviceEnv), servicePaths(env).dir);
  return real(requested) !== real(configured);
}

/**
 * A command using the store's credential can follow its own listener on a
 * custom port. Credentials alone cannot distinguish two copies of a folder.
 */
function clientAddress(env, target) {
  const local = target.localService;
  if (target.urlSource !== 'default' || !local?.followsStore || !target.token
      || target.tokenSource === 'env' || local.dataDir !== storePath(serviceDataDir(env))) {
    return target.url;
  }
  const record = recordedAddress(env, local.dataDir, null, {
    known: target.url, freshProof: true,
  });
  if (!record || blockedPort(Number(new URL(record.url).port))) return target.url;
  return record.url;
}

/**
 * The environment and arguments of a client command (CLIENT_COMMANDS), so it
 * reaches the service the agents use, or the one of another data folder it
 * names. This environment with service.env (the data folder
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
 *
 * For another folder (namesAnotherFolder) the URL and the token of
 * ~/.quotemem/env and service.env are the wrong service's: only those this
 * environment sets are given, and the command itself finds the folder's own
 * (src/quotemem/agent/client.py).
 * @returns {Promise<{env: object, argv: string[]}>}
 */
export async function clientEnvironment(env, serviceEnv, argv = []) {
  const { hostEnv } = await import(pathToFileURL(path.join(here, '..', 'hooks', 'env.mjs')).href);
  const { resolveSettings } = await core('config.mjs');
  const { env: plugin, problem, savedUser } = hostEnv(env);
  const out = { ...env, ...(serviceEnv ?? {}) };
  for (const [name, value] of Object.entries(plugin)) if (name.startsWith('QUOTEMEM_') && unset(out[name])) out[name] = value;
  const take = (from, ...names) => {
    for (const name of names) {
      if (unset(from[name])) delete out[name];
      else out[name] = from[name];
    }
  };
  take(plugin, 'QUOTEMEM_USER_ID');
  // A saved name that is no name: the command reads the file too, and says what is wrong in it.
  if (problem && savedUser) delete out.QUOTEMEM_USER_ID;
  if (await namesAnotherFolder(argv, env, serviceEnv)) {
    take(env, 'QUOTEMEM_URL', 'QUOTEMEM_TOKEN_FILE', 'QUOTEMEM_TOKEN', 'QUOTEMEM_HTTP_AUTH_SECRET');
    return { env: out, argv };
  }
  take(plugin, 'QUOTEMEM_URL', 'QUOTEMEM_TOKEN_FILE');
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
    out.QUOTEMEM_URL = clientAddress(env, target);
    for (const { index, prefix } of optionValues(argv, '--url')) {
      if (index < args.length) args[index] = `${prefix}${out.QUOTEMEM_URL}`;
    }
  }
  return { env: out, argv: args };
}

/** Python also exits successfully for help, including abbreviated long options. */
export function serviceHelp(argv) {
  return argv.some((arg) => /^-h+$/.test(arg)) || optionValues(argv, '--help').length > 0;
}

// Resolve the output once so the writer and the collector agree across midnight.
function reportTarget(argv, env) {
  if (serviceHelp(argv)) return null;
  let target;
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--out') target = argv[++i];
    else if (argv[i].startsWith('--out=')) target = argv[i].slice(6);
  }
  target ??= 'quotemem-report-' + new Date().toISOString().slice(0, 10) + '.txt';
  if (target.startsWith('~/')) target = path.join(homeDir(env), target.slice(2));
  return target;
}

export function appendPluginReport(target, env) {
  const root = path.join(homeDir(env), '.quotemem');
  const plugin = hostEnv(env).env;
  const lines = reportLines(stateFolders(root, plugin));
  const pending = queueReport(resolveSettings({}, plugin), plugin);
  if (pending) lines.unshift('Plugin queue: ' + pending);
  if (!lines.length) return;
  const text = '\nPlugin log\n' + lines.join('\n') + '\n';
  if (target === '-') process.stdout.write(text);
  else if (fs.lstatSync(target).isFile()) fs.appendFileSync(target, text);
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
  const {
    dataDirOf, launchEnvironment, namingFile, readServiceEnv, serviceEnvironment,
    serviceLauncher, servicePaths,
  } = await core('autostart.mjs');
  const standalone = command === 'sample';
  const serviceEnv = readServiceEnv(env);
  const client = !exact && CLIENT_COMMANDS.has(command) ? await clientEnvironment(env, serviceEnv, argv) : null;
  // Supply only the exclusion path, never the personal service's provider settings.
  const runEnv = standalone ? {
    ...serviceEnvironment(env, {}),
    QUOTEMEM_DATA_DIR: unset(serviceEnv?.QUOTEMEM_DATA_DIR)
      ? dataDirOf(env) : dataDirOf(serviceEnvironment(env, serviceEnv), servicePaths(env).dir),
  } : namingFile(
    exact ? serviceEnvironment(env, serviceEnv) : client?.env ?? { ...env, ...(serviceEnv ?? {}) },
    servicePaths(env).envFile);
  if (client) argv = client.argv;
  delete runEnv.QUOTEMEM_FLUSHER_SETTINGS;
  const launcher = serviceLauncher(runEnv, { release, extra: command === 'bench' ? 'bench' : null, ...launcherOptions });
  if (!launcher) return { code: 127, uvx: null, launcher: null };
  const target = command === 'report' ? reportTarget(argv, env) : null;
  if (target && !argv.some((arg) => arg === '--out' || arg.startsWith('--out='))) {
    argv = [...argv, '--out', target];
  }
  const explain = stdio === 'inherit' && launcher.kind === 'uvx'
    && (command === 'check' || command === 'report');
  const offline = command === 'format' && launcher.kind === 'uvx' ? ['--offline'] : [];
  const child = spawn(launcher.command, [...offline, ...launcher.args, command, ...argv], {
    stdio: explain ? ['inherit', 'inherit', 'pipe'] : stdio,
    windowsHide: standalone,
    env: launchEnvironment(launcher, runEnv),
  });
  if (explain) {
    // Forward progress at once. Only the last lines can explain a failed launch.
    const decoder = new StringDecoder('utf8');
    let tail = '';
    child.stderr.pipe(process.stderr, { end: false });
    child.stderr.on('data', (chunk) => {
      tail = (tail + decoder.write(chunk)).slice(-REPORT_CHARS);
    });
    child.once('close', (code) => {
      if (!code || lastReport(tail) || !uvFailure(tail)) return;
      const newline = tail.endsWith('\n') ? '' : '\n';
      process.stderr.write(`${newline}quotemem ${command}: To get this release, uv needs the `
        + 'network once and Python 3.12 or later. Run `uv python install 3.12` if needed, '
        + 'then try again.\n');
    });
  }
  if (target) child.once('exit', (code) => {
    if (code !== 0) return;
    try { appendPluginReport(target, env); } catch { /* The service report is complete. */ }
  });
  return { child, uvx: launcher.kind === 'uvx' ? launcher.command : null, launcher };
}

/** The saved settings that setup asks about, without the keys. */
export function nonKeys(lines) {
  const values = {};
  for (const name of MANAGED) if (!KEYS.has(name) && lines[name]) put(values, name, lines[name]);
  return values;
}

/** Set `name`, or remove it for an empty value (the service's default then applies). */
function put(values, name, value) {
  const text = WORDS.has(name) ? word(value) : String(value ?? '').trim();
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
    if (name.startsWith('QUOTEMEM_EMBED_') && (flags['local-embeddings'] || base.QUOTEMEM_EMBED_PROVIDER === 'local')) return undefined;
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

/** `--yes`: the values from the options, the environment and the preset or saved settings. */
function settingsWithoutQuestions(presetName, flags, env, previous) {
  const preset = PRESETS[presetName];
  const base = preset ? { ...preset.values } : nonKeys(previous);
  const values = { ...base };
  const fromEnv = override(values, base, flags, env);
  // A preset's two models share one key, also when the saved settings are a preset.
  const embedUrl = addressOf({ ...others(previous), ...values }, 'EMBED');
  const oneKey = Boolean(preset || presetOf(values)) && sameHost(embedUrl, values.QUOTEMEM_CHAT_BASE_URL);
  const dashscope = preset ? (env.DASHSCOPE_API_KEY ?? '').trim() : '';
  if (env.QUOTEMEM_CHAT_API_KEY?.trim()) fromEnv.push('QUOTEMEM_CHAT_API_KEY');
  else if (dashscope) fromEnv.push('DASHSCOPE_API_KEY');
  put(values, 'QUOTEMEM_CHAT_API_KEY', env.QUOTEMEM_CHAT_API_KEY?.trim() || dashscope || savedKey(previous, values, 'CHAT'));
  if (flags['local-embeddings'] || values.QUOTEMEM_EMBED_PROVIDER === 'local' || word(env.QUOTEMEM_EMBED_PROVIDER) === 'local') {
    return { values: useLocal(values), fromEnv };
  }
  if (env.QUOTEMEM_EMBED_API_KEY?.trim()) fromEnv.push('QUOTEMEM_EMBED_API_KEY');
  // Without its own key, the embedding endpoint uses the chat key when it is
  // on the same host (written out: the service would otherwise take
  // DASHSCOPE_API_KEY from whichever environment it starts in).
  const sameKey = sameHost(embedUrl, values.QUOTEMEM_CHAT_BASE_URL) ? values.QUOTEMEM_CHAT_API_KEY : '';
  put(values, 'QUOTEMEM_EMBED_API_KEY', env.QUOTEMEM_EMBED_API_KEY?.trim() || (oneKey ? sameKey : savedKey(previous, values, 'EMBED') || sameKey));
  return { values, fromEnv };
}

/** Ask for the keys of `values`: one for a preset whose two models share a host. */
async function askKeys(ask, out, values, previous, preset) {
  const embedUrl = addressOf({ ...others(previous), ...values }, 'EMBED');
  const sharedHost = sameHost(embedUrl, values.QUOTEMEM_CHAT_BASE_URL);
  const savedChat = savedKey(previous, values, 'CHAT');
  const askChat = async () => {
    const key = await askKey(ask, 'Chat API key', Boolean(savedChat), null, out, null, needsKey(values.QUOTEMEM_CHAT_BASE_URL));
    put(values, 'QUOTEMEM_CHAT_API_KEY', key ?? savedChat);
  };
  out.write('\n');
  if (values.QUOTEMEM_EMBED_PROVIDER === 'local') return askChat();
  if (preset && sharedHost) {
    // Both models, DeepSeek included, are called through Model Studio with its key.
    const modelStudio = values.QUOTEMEM_CHAT_BASE_URL === DASHSCOPE_URL;
    const where = modelStudio ? `${new URL(MODEL_STUDIO_CONSOLE).host}, China region` : null;
    const label = modelStudio ? 'Model Studio API key' : 'API key for both models';
    const key = (await askKey(ask, label, Boolean(savedChat), null, out, where)) ?? savedChat;
    values.QUOTEMEM_CHAT_API_KEY = key;
    values.QUOTEMEM_EMBED_API_KEY = key;
    return undefined;
  }
  await askChat();
  const savedEmbed = savedKey(previous, values, 'EMBED');
  const chatKey = sharedHost ? values.QUOTEMEM_CHAT_API_KEY : '';
  const embedKey = await askKey(ask, 'Embedding API key', Boolean(savedEmbed), chatKey ? 'the chat key' : null, out, null, needsKey(embedUrl));
  // Enter takes the saved key, else the chat key on the same host: written out either way.
  put(values, 'QUOTEMEM_EMBED_API_KEY', embedKey ?? (savedEmbed || chatKey));
  return undefined;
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
    { label: 'default (ask for no thinking only if a reply shows it)',
      name: 'default', value: REASONING_CHOICES.default },
    { label: 'off (ask from the first call)', value: REASONING_CHOICES.off },
    { label: 'high (slower writes, more output tokens)', value: REASONING_CHOICES.high },
  ]));
  // A saved pattern is kept for the same model on the same endpoint.
  const samePlace = previous.QUOTEMEM_CHAT_MODEL === values.QUOTEMEM_CHAT_MODEL && previous.QUOTEMEM_CHAT_BASE_URL === values.QUOTEMEM_CHAT_BASE_URL;
  put(values, 'QUOTEMEM_CHAT_MODEL_PATTERN', flags['chat-model-pattern'] ?? (samePlace ? previous.QUOTEMEM_CHAT_MODEL_PATTERN : ''));

  if (flags['local-embeddings']) return useLocal(values);
  out.write('\nEmbedding model (OpenAI-compatible; it searches memories):\n');
  put(values, 'QUOTEMEM_EMBED_BASE_URL', flags['embed-url'] ?? await askUrl(ask, out, '  base URL (Enter uses the chat URL): ', values.QUOTEMEM_CHAT_BASE_URL));
  const savedModel = addressOf(previous, 'EMBED') === addressOf(values, 'EMBED') ? previous.QUOTEMEM_EMBED_MODEL : undefined;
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

/** Setup needs the name every agent saves under. */
function refusedDataset(user) {
  if (datasetName(user) === null) return false;
  process.stderr.write('quotemem setup: a name that begins with dataset: is a dataset, not the name every agent saves under. Give your own name with --user\n');
  return true;
}

/** A memory name: one line without control characters, at most MAX_USER_CHARS. */
export function validUser(value) {
  return typeof value === 'string' && value !== '' && value.trim() === value
    && limitedUser(value) === value && !/[\u0000-\u001f\u007f\u0085\u2028\u2029\ufffd]/.test(value);
}

export { writePluginUser } from '../core/config.mjs';

/** Ask the review; Enter keeps the saved one, else standard. */
async function askReview(ask, out, previous) {
  const saved = reviewOf(previous) ?? DEFAULT_REVIEW;
  const options = REVIEW_NAMES.map((name) => ({ label: REVIEWS[name], value: name }));
  return menu(ask, out, 'Review (fixed when the store is created):', options, REVIEW_NAMES.indexOf(saved));
}

/**
 * `quotemem setup`.
 * @returns {Promise<number>} the exit code.
 */
export async function cmdSetup(flags, { env = process.env, input = process.stdin, output = process.stdout, echo = process.stderr, release }) {
  if (flags.help) {
    output.write(SETUP_USAGE);
    return 0;
  }
  if (flags.preset !== undefined && !PRESET_NAMES.includes(flags.preset)) {
    process.stderr.write('quotemem setup: --preset is default, fast, local or custom\n');
    return 2;
  }
  if ((flags['local-embeddings'] || flags.preset === 'local') && (flags['embed-url'] || flags['embed-model'])) {
    process.stderr.write('Choose local embeddings or an embedding URL and model.\n');
    return 2;
  }
  if (flags['chat-reasoning'] !== undefined && !Object.hasOwn(REASONING_CHOICES, flags['chat-reasoning'])) {
    process.stderr.write('quotemem setup: --chat-reasoning is high, off or default\n');
    return 2;
  }
  if (flags.review !== undefined && !REVIEW_NAMES.includes(word(flags.review))) {
    process.stderr.write('quotemem setup: --review is fast, standard or full\n');
    return 2;
  }
  if (flags.user !== undefined && (typeof flags.user !== 'string' || !validUser(flags.user))) {
    process.stderr.write(`quotemem setup: --user is one line of at most ${MAX_USER_CHARS} characters\n`);
    return 2;
  }
  const unread = serviceEnvProblem(env);
  if (unread) {
    process.stderr.write(`quotemem setup: ${unread}\n`);
    return 1;
  }
  const review = flags.review === undefined ? undefined : word(flags.review);
  const { bundledRuntime, dataDirOf, readServiceEnv, resumeService, serviceEnvironment, servicePaths } = await core('autostart.mjs');
  const paths = servicePaths(env);
  const previous = readServiceEnv(env) ?? {};
  const { hostEnv, pluginEnvFile, resolveUser, writePluginUser } = await core('config.mjs');
  // The memory name: the saved one, else the one the agents use now (QUOTEMEM_USER_ID, the
  // plugins' settings file, else the OS user name).
  const savedUser = previous[USER] || resolveUser(env).userId;
  if (flags.user === undefined && savedUser.includes('\ufffd')) {
    const why = previous[USER] ? `${USER} in ${paths.envFile} is not UTF-8 text` : hostEnv(env).problem;
    process.stderr.write(`quotemem setup: ${why}. Give the name with --user\n`);
    return 2;
  }
  if (refusedDataset(flags.user ?? savedUser)) return 2;
  const modelOption = MODEL_OPTIONS.some((flag) => flags[flag] !== undefined);
  let values;

  if (flags.yes) {
    const saved = Object.keys(nonKeys(previous)).length > 0;
    const presetName = flags.preset ?? (modelOption || saved ? 'custom' : 'default');
    const result = settingsWithoutQuestions(presetName, flags, env, previous);
    values = result.values;
    // The review: --review, then QUOTEMEM_REVIEW of the environment, then the saved one, then standard.
    const envReview = word(env[REVIEW]);
    if (review === undefined && envReview) result.fromEnv.push(REVIEW);
    put(values, REVIEW, review ?? (envReview || word(previous[REVIEW]) || DEFAULT_REVIEW));
    put(values, USER, flags.user ?? savedUser);
    output.write(`preset: ${presetName}${result.fromEnv.length > 0 ? `; from the environment: ${result.fromEnv.join(', ')}` : ''}\n`);
    const needed = ['QUOTEMEM_CHAT_BASE_URL', 'QUOTEMEM_CHAT_MODEL'];
    if (needsKey(values.QUOTEMEM_CHAT_BASE_URL)) needed.push('QUOTEMEM_CHAT_API_KEY');
    if (values.QUOTEMEM_EMBED_PROVIDER !== 'local') {
      needed.push('QUOTEMEM_EMBED_MODEL');
      if (needsKey(addressOf({ ...others(previous), ...values }, 'EMBED'))) needed.push('QUOTEMEM_EMBED_API_KEY');
    }
    const missing = needed.filter((name) => !values[name]);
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
        if (previous.QUOTEMEM_CHAT_BASE_URL && previous.QUOTEMEM_CHAT_MODEL) {
          const savedPreset = presetOf(nonKeys(previous));
          options.push({ label: `keep the saved settings (${savedPreset ? `preset ${savedPreset}` : `${previous.QUOTEMEM_CHAT_BASE_URL}, ${previous.QUOTEMEM_CHAT_MODEL}`})`, value: 'keep' });
        }
        options.push({ label: PRESETS.local.label, value: 'local' });
        // Enter keeps what is saved, as at every other question.
        choice = await menu(ask.ask, output, 'Models:', options, Math.max(0, options.findIndex((option) => option.value === 'keep')));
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
      if (flags['local-embeddings']) useLocal(values);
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
  if (refusedDataset(values[USER])) return 2;
  for (const [name, value] of Object.entries(values)) {
    if (name !== USER && !printable(String(value))) {
      process.stderr.write(`quotemem setup: ${name} must be one line of printable text\n`);
      return 2;
    }
  }

  const storeDir = dataDirOf(serviceEnvironment(env, previous), paths.dir);
  if (!fitsStore(storeDir, values, previous)) {
    echo.write(`Settings unchanged. Choose a personal store outside the demo folder. If ${storeDir} uses another embedding model, move it with \`quotemem rebuild\`, or set QUOTEMEM_DATA_DIR to a new folder. A local model also needs QUOTEMEM_EMBED_COMMAND and QUOTEMEM_EMBED_SEND_DIMENSIONS removed.\n`);
    return 2;
  }
  const local = values.QUOTEMEM_EMBED_PROVIDER === 'local';
  if (local) output.write('The local embedding model is downloaded on first use (about 665 MB). Chat still uses the configured provider.\n');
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
  const dataDir = dataDirOf(serviceEnvironment(env, { ...previous, ...values }), paths.dir);
  const kept = storeReview(dataDir);
  if (kept && kept !== values[REVIEW]) {
    output.write([
      `note: the memory store in ${dataDir} keeps the review it was created with (${kept}), and the`,
      `service refuses to open it with review ${values[REVIEW]}. To change it, run \`quotemem stop\`, then`,
      `\`quotemem rebuild --from ${dataDir} --to <new data dir> --review ${values[REVIEW]}\`, and set QUOTEMEM_DATA_DIR=<new data dir> in ${paths.envFile}.`,
      `To keep the store as it is, run \`quotemem setup --review ${kept}\`.`,
    ].join('\n') + '\n');
  }
  const dropped = fs.existsSync(path.join(dataDir, 'workspace')) ? await dropModels(env, { release }) : {};
  if (dropped.stay) output.write(`${MODELS_STAY}\n`);
  if (dropped.budget || losesBudget(previous, values)) output.write(`${BUDGET_GONE}\n`);
  if (await serviceRuns(env)) {
    output.write('The running service keeps its settings until you start it again. Run `quotemem stop`, then `quotemem start`.\n');
  }
  if (flags['no-check']) {
    output.write('Not checked (--no-check); `quotemem check` checks the settings.\n');
    return 0;
  }
  const oneKey = local || values.QUOTEMEM_CHAT_API_KEY === values.QUOTEMEM_EMBED_API_KEY;
  const checked = values.QUOTEMEM_CHAT_API_KEY || values.QUOTEMEM_EMBED_API_KEY ? (oneKey ? 'key' : 'keys') : 'models';
  if (local) output.write('Preparing the local embedding model. QuoteMem tries again by itself when a download stops. If you interrupt it, `quotemem check` goes on from the bytes received.\n');
  output.write(`Checking the ${checked}... The first check downloads the service.\n`);
  output.write(`${CHECK_COST}\n`);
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
  const news = setInterval(() => {
    const download = modelDownload(env);
    if (download) output.write(`${download.text}\n`);
  }, NEWS_MS);
  const code = await new Promise((resolve) => {
    child.on('error', () => resolve(127));
    child.on('close', (exitCode, signal) => resolve(signal ? 1 : exitCode ?? 1));
  });
  clearInterval(news);
  if (code === 0) {
    output.write(`${{ key: 'Key works', keys: 'Keys work', models: 'Both models answer' }[checked]}. The memory service starts by itself when an agent needs it.\n`);
    return 0;
  }
  output.write(`${checkFailure(lastReport(read.stdout) ?? lastReport(read.stderr), code, preset, read.stderr).join('\n')}\n`);
  return 1;
}

/** Whether a service runs on this computer: one a plugin started, or one that answers. */
async function serviceRuns(env) {
  const { serviceState } = await core('autostart.mjs');
  const { resolveSettings } = await core('config.mjs');
  const settings = resolveSettings({}, env);
  return serviceState(env).running || Boolean(settings.localService && settings.url && await answers(`${settings.url}/health`));
}

/** How long setup waits for `quotemem settings` (uv may fetch the service first). */
const DROP_MS = 300_000;

/** Drop a choice made on the memory console for the next start. Returns why not (a code), else null. */
async function dropChoice(name, env, { release, launcherOptions }) {
  const { child } = await runServiceCommand('settings', ['clear', name, '--next-start'], {
    env, stdio: ['ignore', 'ignore', 'pipe'], release, exact: true, launcherOptions,
  });
  let said = '';
  const code = child ? await new Promise((resolve) => {
    const late = setTimeout(() => child.kill(), DROP_MS);
    child.stderr.on('data', (chunk) => { if (said.length < REPORT_CHARS) said += chunk.toString('utf8'); });
    child.on('error', () => resolve(127));
    child.on('close', (exitCode) => { clearTimeout(late); resolve(exitCode ?? 1); });
  }) : 127;
  return code === 0 ? null : lastReport(said)?.code ?? 'failed';
}

/**
 * Drop the models chosen on the memory console, so that those setup has just saved count from
 * the next start; a running service goes on with its own until then. Their prices go with them,
 * and a daily budget chosen there that has no price left to count by goes too: no service
 * starts with one.
 * @returns {Promise<{stay: boolean, budget: boolean}>} stay: a choice of models may still
 *   stand; budget: the chosen daily budget is gone.
 */
export async function dropModels(env, { release, launcherOptions } = {}) {
  const drop = (name) => dropChoice(name, env, { release, launcherOptions });
  let why = await drop('models');
  let budget = false;
  if (why === 'price_needed') {
    budget = await drop('daily_budget_usd') === null;
    why = await drop('models');
  }
  // Where the settings are locked, what a start is given counts before any choice.
  return { stay: why !== null && why !== 'settings_locked', budget };
}

/** How often `setup` says how far a download is. */
const NEWS_MS = 10_000;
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

/** One line of text in any language, without control or direction marks. */
const oneLine = (value) => typeof value === 'string' && value.trim() !== '' && !/[\p{C}\p{Zl}\p{Zp}]/u.test(value);

/** A word the check report gives (a code), shown only when it is a plain identifier. */
const plainCode = (value) => (typeof value === 'string' && /^[A-Za-z0-9_.-]{1,64}$/.test(value) ? value : null);

/** A failed check or startup probe, for the terminal and the setup page. */
export function checkProblem(report, exitCode) {
  const part = report?.part ?? report?.role;
  const model = ['chat', 'embedding', 'judge'].includes(part) ? part : null;
  const code = plainCode(report?.code);
  const http = /^http_([0-9]{3})$/.exec(code)?.[1];
  const provider = plainCode(report?.provider_code);
  const what = [http ? `HTTP ${http}` : code, provider].filter(Boolean).join(' ')
    || `exit ${exitCode}`;
  let kind = plainCode(report?.told) ?? 'other';
  if (report?.status === 'failed') {
    kind = code === 'provider_unavailable' ? 'unavailable' : 'config';
  } else if (provider === 'Arrearage') kind = 'arrears';
  else if (provider === 'AccessDenied') kind = 'access';
  else if (http === '401' || /api.?key/i.test(provider ?? '')) kind = 'key';
  else if (http === '403') kind = 'access';
  else if (http === '429') kind = 'rate';
  const pattern = kind === 'model_pattern' && oneLine(report.pattern) ? report.pattern : null;
  return { kind, model, what, ...(pattern ? { pattern } : {}) };
}

/**
 * Two lines for a failed check: what failed (the model, and the HTTP status
 * and the provider's error code when the report has them), then one hint.
 * The report is the check's own (`ok`, `role`, `code`, `provider_code`,
 * `hint`) or a refused configuration (`status: failed`, `code`, `message`);
 * without one, `said` (the check's stderr) may hold uv's words (uvFailure).
 */
export function checkFailure(report, exitCode, preset, said = '') {
  const modelStudio = preset === 'default' || preset === 'fast';
  const code = plainCode(report?.code);
  if (!report || !code) {
    const uv = uvFailure(said);
    return [`Check failed: \`quotemem check\` exited with ${exitCode}.`,
      uv ? `${uv} The settings are saved.` : 'Run `quotemem check` to see why; the settings are saved.'];
  }
  if (code === 'schema_mismatch' && typeof report.upgrade === 'string' && printable(report.upgrade)) {
    return [`Check failed: ${code}.`, report.upgrade];
  }
  if (report.status === 'failed') {
    const message = oneLine(report.message) ? report.message : 'Run `quotemem check` to see why.';
    return [`Check failed: ${code}.`, message];
  }
  const { kind, model, what } = checkProblem(report, exitCode);
  const keyName = model ? `${model} key` : 'key';
  let hint;
  if (kind === 'arrears') {
    hint = modelStudio
      ? 'The Alibaba Cloud account is overdue: top it up, then run `quotemem check`.'
      : 'The provider account is overdue. Top it up, then run `quotemem check`.';
  } else if (kind === 'access') {
    hint = 'Check that the model is activated and your account or API key is allowed to use it.';
  } else if (kind === 'key') {
    hint = modelStudio
      ? `Use a Model Studio key (${new URL(MODEL_STUDIO_CONSOLE).host}, China region), not a DeepSeek key; run \`quotemem setup\` again.`
      : `The ${keyName} was refused. Run \`quotemem setup\` again with a working key.`;
  } else if (kind === 'rate') {
    hint = 'The provider is rate limiting or out of quota; run `quotemem check` later.';
  } else {
    const given = typeof report.hint === 'string' && printable(report.hint) ? report.hint.replace(/\.$/, '') : null;
    hint = `${given ?? 'Run `quotemem check` to see why'}; the settings are saved.`;
  }
  return [`Check failed: ${model ? model + ' ' : ''}model, ${what}.`, hint];
}

/** A running service can collect jobs even after the last host was removed. */
export function pluginQueue(settings, env, status) {
  const pending = queueReport(settings, env);
  if (pending && status?.phase === 'serving') {
    const log = makeLog(settings, fileSink(path.join(settings.stateDir, 'quotemem.log')));
    wakeQueues(settings, env, log, { sync: true });
  }
  return [queuedLine(settings.stateDir, env), pending].filter(Boolean).join(' ');
}

/** The same local update report for update, status and doctor. */
export function updateLine({ active, latest, state, blocked, failed }, env = process.env) {
  const { localService: local, problem } = resolveSettings({}, env);
  const off = local && !updatesOn(hostEnv(env).env, local.dataDir);
  const paused = local && control(local.dir).paused;
  const reason = {
    off: paused ? 'The service is stopped. Run `quotemem start` when ready.'
      : local && !local.enabled ? 'Enable automatic start before updating.'
      : problem ? 'Check the settings with `quotemem doctor`.'
      : off ? null : 'The last check paused. Run `quotemem update` to try again.',
    permission: 'This installation cannot be replaced here.',
    'no-uv': 'Install uv to update.',
    'by-hand': 'Start the service through QuoteMem to update.',
    remote: 'Update on the service computer.',
    disk: 'Free disk space to update.',
    clone: 'Update the source checkout by hand.',
  }[blocked];
  const target = latest ? `QuoteMem ${latest}` : 'The update';
  const report = {
    current: latest ? `The latest release is ${latest}.` : 'No update information yet.',
    available: `${target} is available.`,
    ready: off || blocked ? `${target} is ready. Run \`quotemem update\` when idle.`
      : `${target} is ready and waiting for the service to be idle.`,
    switching: latest ? `Switching to QuoteMem ${latest}.` : 'Switching releases.',
    failed: failed?.version ? `Update to ${failed.version} failed.` : 'Update failed.',
  }[state];
  return [active && `QuoteMem ${active} is active.`, report, reason,
    off && 'Automatic updates are off.'].filter(Boolean).join(' ');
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
  const said = health.status > 0 ? await serviceSays(settings, env) : {};
  // Any other answer is this user's service only by its own word: another program can hold the port.
  const own = !answering && said.status?.service === 'quotemem' ? said.status : null;
  const opening = ['probing', 'opening', 'upgrading'].includes(own?.phase);
  const status = !settings.url ? 'invalid address' : answering ? 'running'
    : opening ? 'starting (not ready yet)' : own ? 'answers, but is not ready'
      : state.running ? 'starting (not answering yet)' : 'not running';
  lines.push(`memory service: ${status}`);
  lines.push(updateLine(readUpdate(paths.dir), env));
  const progress = openingProgress(own, env);
  if (progress?.line) lines.push(progress.line);
  const response = health.status ? ` (/health ${health.status})` : '';
  lines.push(`url: ${settings.url ?? settings.problem}${response}`);
  if (state.record && state.running) {
    lines.push(`pid: ${state.record.pid ?? 'unknown'} (started ${new Date(state.record.startedAt).toISOString()})`);
    lines.push(`version: quotemem==${state.record.release ?? '?'}`);
    const other = otherRelease(state, release);
    if (other) lines.push(`update: ${other}`);
  } else if (answering || own) {
    lines.push('pid: not recorded (started by hand, for example with `quotemem serve`)');
  }
  const failure = waitReason(own) ?? (answering || own || state.running ? null : auto.startFailure(env));
  if (failure) lines.push(`why: ${failure}`);
  lines.push(`log: ${paths.log} (for an issue: \`quotemem report\`)`);
  lines.push(`settings: ${fs.existsSync(paths.envFile) ? paths.envFile : 'none (run `quotemem setup`)'}`);
  const used = usedLines(said.status);
  const problem = said.problem ?? diskProblem(said.status, settings.stateDir, env);
  const local = settings.localService;
  const stopped = local && pauseEpoch(paths.dir, { env, release });
  const serviceEnv = auto.readServiceEnv(env);
  const runEnv = auto.serviceEnvironment(env, serviceEnv);
  const launcher = local?.autostart ? auto.serviceLauncher(runEnv, { release, extra: auto.wantsTrayExtra(runEnv) ? 'tray' : null }) : null;
  const through = launcher && launcher.kind !== 'uvx' ? `the QuoteMem app's Python, ${launcher.command}` : 'uvx';
  const start = !settings.url ? 'off (invalid QUOTEMEM_URL)' : stopped ? STOPPED_MESSAGE
    : !local ? 'off (QUOTEMEM_URL is not on this computer)'
      : local.autostart ? `on (quotemem==${release} through ${through})`
        : local.problem ? `off (${local.problem})`
          : !local.configured ? 'off (run `quotemem setup`)' : 'off (QUOTEMEM_AUTOSTART=0)';
  lines.push(`autostart: ${start}`);
  lines.push(...(used.length || problem ? used : startLines(serviceEnv, paths.envFile)));
  if (problem) lines.push(`problem: ${problem}`);
  const queued = pluginQueue(settings, env, said.status);
  for (const text of [...waitingLines(said.status), ...(queued ? [queued] : [])]) lines.push(`waiting: ${text}`);
  process.stdout.write(`${lines.join('\n')}\n`);
  return answering && !problem ? 0 : 1;
}

/** The sentences of /agent/status about saves whose memories are not made yet. */
export function waitingLines(status) {
  const waiting = status?.store?.waiting;
  return Array.isArray(waiting) ? waiting.map((entry) => entry?.line).filter((text) => typeof text === 'string') : [];
}

/** What to do when the running service (serviceState) is of another release than this QuoteMem, or null. */
export function otherRelease({ running, record }, release) {
  if (!running || !record?.release || record.release === release) return null;
  const note = `the service runs release ${record.release} and this QuoteMem is ${release}`;
  return newer(release, record.release)
    ? `${note}. Run \`quotemem update\` to check for updates` : note;
}

/**
 * Why a service that answers does not serve yet, when it waits for a model's provider, or null.
 * @param {object} [status] - its GET /agent/status document.
 */
export function waitReason(status) {
  const probe = status?.probe;
  if (status?.phase === 'serving' || probe?.ok !== false) return null;
  const model = { embedding: 'embedding', judge: 'judge' }[probe.part ?? probe.role] ?? 'chat';
  const hint = oneLine(probe.hint) ? probe.hint.replace(/\.$/, '') : `The ${model} provider does not answer`;
  const code = plainCode(probe.code);
  return `It waits for the ${model} model. ${hint}${code ? ` (${code})` : ''}. It asks again by itself; `
    + 'after you change its settings, run `quotemem stop`, then `quotemem start`.';
}

/** waitReason of `status`, with the failed probe in parts for the setup page. */
export function waitsFor(status) {
  const reason = waitReason(status);
  return { reason, problem: reason ? checkProblem(status.probe) : null };
}

/** The authenticated service's opening position and its two display lines. */
export function openingProgress(status, env) {
  if (status?.service !== 'quotemem' || !['opening', 'upgrading'].includes(status.phase)) {
    return null;
  }
  const step = plainCode(status.opening_step);
  if (!step) return null;
  const count = Number.isSafeInteger(status.opening_count) ? status.opening_count : 0;
  const { en, zh } = status.opening_text ?? {};
  const text = oneLine(en) && oneLine(zh) ? { en, zh } : null;
  const locale = env.QUOTEMEM_LANG || env.LC_ALL || env.LC_MESSAGES || env.LANG ||
    Intl.DateTimeFormat().resolvedOptions().locale;
  return { step, count, text, line: text?.[/^zh/i.test(locale) ? 'zh' : 'en'] };
}

// The user of the program on the service's port (null when it cannot be read).
async function ownerOfPort(settings) {
  const proc = await core('proc.mjs');
  const { OWNER_LOOKUP_MS, listenerAddress } = await core('listener.mjs');
  const parsed = new URL(settings.url);
  return proc.portOwnerAsync(settings.localService.port, listenerAddress(parsed.hostname), { timeoutMs: OWNER_LOOKUP_MS });
}

/**
 * What the service that answers says of itself (`status`, GET /agent/status), or the
 * `problem`: two people signed in at once share the default port, and the service there may be
 * another user's, which refuses this user's token.
 * @returns {Promise<{status?: object, problem?: string}>}
 */
export async function serviceSays(settings, env) {
  const proc = await core('proc.mjs');
  let owner = null;
  if (settings.token) {
    const { checkedGet } = await core('http.mjs');
    // The token goes only to a listener that proved it holds it (the plugins'
    // own check), at the address it checked, on the connection it proved.
    // The port's owner is read only to explain a refusal (describeRefusal,
    // or a 401 below), once.
    const checked = await checkedGet(settings, '/agent/status');
    if (!checked.verdict.ok) return { problem: await (await core('listener.mjs')).describeRefusal(settings, checked.verdict, { env }) };
    if (checked.status !== 401 || !settings.localService) return { status: checked.data };
    owner = await ownerOfPort(settings);
  } else {
    // No token to check with: only the port's owner can tell.
    owner = settings.localService ? await ownerOfPort(settings) : null;
    if (!(owner && !owner.mine)) return {};
  }
  const reason = owner && !owner.mine
    ? `runs as another user (${owner.owner})`
    : 'refused this user\'s token';
  return { problem: `the memory service at ${settings.url} ${reason}: it may be `
    + `another user's QuoteMem on this computer (two people signed in at once). `
    + `Give this user a port of its own: `
    + `QUOTEMEM_URL=http://127.0.0.1:${proc.userPort(env)} in ~/.quotemem/env `
    + `(its plugins then start its own service there)` };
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

/** A model of the running service in words: its name, and the host it is asked at. */
function modelAt(endpoint) {
  let host = endpoint?.base_url;
  try { host = new URL(host).host; } catch { /* as it is */ }
  return `${endpoint?.model} at ${host}`;
}

/**
 * What the running service says it uses (its answer to GET /agent/status): the models it
 * asks, then its settings in its own words. Nothing for a service that says neither.
 */
export function usedLines(status) {
  const models = status?.providers;
  const lines = Array.isArray(status?.settings?.lines) ? status.settings.lines.filter((text) => typeof text === 'string') : [];
  if (!models?.chat || !models.embedding) return lines;
  const judge = models.judge ? `judge ${modelAt(models.judge)}` : 'the judge follows chat';
  return [`models in use: chat ${modelAt(models.chat)}; ${judge}; embeddings ${modelAt(models.embedding)}`, ...lines];
}

/** Without an answer of the service: which settings service.env gives its next start. */
export function startLines(serviceEnv, file) {
  const names = Object.keys(serviceEnv ?? {}).filter((name) => serviceEnv[name] !== '');
  if (!names.length) return [];
  return [`the service does not say what it uses. ${file} gives its next start ${names.join(', ')}; \`quotemem settings\` shows the values, and what you chose on the memory console, which counts first`];
}

function hasStore(local) {
  return local?.dataDir && fs.existsSync(path.join(local.dataDir, 'workspace', 'memory.db'));
}

/** The current store's refusal, from its startup record or an offline check. */
export function checkStore(env, local, auto) {
  if (!hasStore(local)) return null;
  const known = auto.storeRefusal(local, env);
  if (known) return known;
  const runEnv = auto.serviceEnvironment(env, {});
  const launcher = auto.serviceLauncher(runEnv);
  if (!launcher) return null;
  const args = [...launcher.args, 'check', '--store-only', '--data-dir', local.dataDir];
  if (launcher.kind === 'uvx') args.unshift('--offline');
  const result = spawnSync(launcher.command, args, {
    env: runEnv, timeout: 30_000, windowsHide: true, maxBuffer: REPORT_CHARS, encoding: 'utf8',
  });
  if (result.error || result.status === 0) return null;
  const failure = auto.serviceFailure(`${result.stdout}\n${result.stderr}`, env);
  return failure?.code === 'schema_mismatch' ? failure.reason : null;
}

/** Doctor lines about setup and automatic start, with a refusal code when applicable. */
export async function doctorLines(env, settings) {
  const auto = await core('autostart.mjs');
  const { pauseEpoch, STOPPED_MESSAGE } = await core('lifecycle.mjs');
  const paths = auto.servicePaths(env);
  const out = [[null, updateLine(readUpdate(paths.dir), env)]];
  let stat = null;
  try { stat = fs.statSync(paths.envFile); } catch { /* none */ }
  const problem = serviceEnvProblem(env);
  if (problem) {
    out.push([false, problem]);
  } else if (stat) {
    const loose = process.platform !== 'win32' && (stat.mode & 0o077) !== 0;
    out.push([loose ? false : true, loose ? `${paths.envFile} can be read by other users; run chmod 600 on it` : `service settings in ${paths.envFile} (keys not shown)`]);
  } else {
    out.push([null, `no service settings (${paths.envFile}); run \`quotemem setup\` once so the memory service starts by itself`]);
  }
  const local = settings.localService;
  const state = auto.serviceState(env);
  const failure = state.running ? null : auto.startFailure(env);
  const down = !state.running && (failure || hasStore(local))
    && !(settings.url && await answers(`${settings.url}/health`));
  const refusal = down && checkStore(env, local, auto);
  if (!settings.url) {
    out.push([null, 'agents start the service: off (invalid QUOTEMEM_URL)']);
  } else if (!local) {
    out.push([null, 'agents start the service: off, QUOTEMEM_URL is not on this computer']);
  } else if (pauseEpoch(paths.dir, { env, release: auto.SERVICE_RELEASE })) {
    out.push([null, `agents start the service: ${STOPPED_MESSAGE}`]);
  } else if (local.autostart && !refusal) {
    out.push([true, `agents start the service: on; `
      + `a plugin starts the service when nothing answers at ${settings.url}`]);
  } else if (local.configured && !local.enabled) {
    out.push([null, 'agents start the service: off (QUOTEMEM_AUTOSTART=0)']);
  } else if (!local.configured) {
    out.push([null, `agents start the service: off until ${local.problem ? 'its settings can be read' : '`quotemem setup` is run'}`]);
  }
  for (const line of await addressLines(env, settings, auto)) out.push(line);
  const other = otherRelease(state, auto.SERVICE_RELEASE);
  if (other) out.push([null, other]);
  if (state.record && state.running) out.push([true, `started by QuoteMem: pid ${state.record.pid ?? 'unknown'}, log ${paths.log}`]);
  else if (state.record) out.push([null, `the last started service (pid ${state.record.pid ?? 'unknown'}) is not running; see ${paths.log}, or run \`quotemem report\` for a file to attach to an issue`]);
  if (refusal) out.push([false, refusal, 'schema_mismatch']);
  else if (down && failure) {
    out.push([false, `the memory service did not start. It says why: ${failure}`]);
  }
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
  if (settings.urlSource === 'recorded' || recorded?.url === settings.url) {
    const file = recorded?.file ?? auto.RECORD_FILE;
    out.push([true, `the service runs at ${settings.url}, as it recorded in ${file}`]);
  } else if (settings.urlSource === 'started') {
    out.push([null, port(settings.url) === auto.EARLIER_DEFAULT_PORT
      ? `the plugins use the service they started at ${settings.url}, the default address of earlier releases; once it stops (\`quotemem stop\`) the next one starts at ${auto.DEFAULT_URL}`
      : `the plugins use the service they started at ${settings.url}; it records its address in ${auto.RECORD_FILE} in its data folder once its store is open`]);
  }
  if (recorded && recorded.url !== settings.url) {
    out.push([null,
      `the service of this data folder runs at ${recorded.url} (${recorded.file}); `
        + `the plugins use it only with QUOTEMEM_URL=${recorded.url} in ~/.quotemem/env`
    ]);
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
