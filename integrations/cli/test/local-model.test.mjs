import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { tempDir } from '../../core/test/helpers.mjs';
import { localService } from '../../core/autostart.mjs';
import { downloadWait, modelDownload } from '../local-model.mjs';
import { cmdSetup, fitsStore, keptLines, LOCAL_MODEL, losesBudget, presetOf, savedKey, serialize } from '../service.mjs';
import { formValues, pageState, saveSetup } from '../setup-ui.mjs';

/** A home whose model folder says `news`, as the program that downloads writes it. */
function downloading(news, { age = 0 } = {}) {
  const home = tempDir('qm-download-');
  const file = path.join(home, '.quotemem-models', 'download.json');
  fs.mkdirSync(path.dirname(file));
  const write = (value, seconds) => {
    fs.writeFileSync(file, typeof value === 'string' ? value : JSON.stringify(value));
    const at = Date.now() / 1000 - seconds;
    fs.utimesSync(file, at, at);
  };
  write(news, age);
  return { env: { HOME: home, USERPROFILE: home }, write, end: () => fs.unlinkSync(file) };
}
const NEWS = { name: 'model.gguf', source: 'ModelScope', received: 5, size: 20, rate: 2.5, retry_in: null, text: 'Downloading.' };

test('a download is told while its file is fresh, and nothing else is taken for one', () => {
  const told = { name: 'model.gguf', source: 'ModelScope', received: 5, size: 20, rate: 2.5, retryIn: null, text: 'Downloading.' };
  const fresh = downloading(NEWS);
  assert.deepEqual(modelDownload(fresh.env), told);
  fresh.end();
  assert.equal(modelDownload(fresh.env), null);
  assert.equal(modelDownload(downloading(NEWS, { age: 60 }).env), null, 'left by a program that was ended');
  for (const bad of ['', '[]', '{', '{"name": 1}', JSON.stringify({ ...NEWS, size: 0 }), JSON.stringify({ ...NEWS, text: 'x'.repeat(5000) })]) {
    assert.equal(modelDownload(downloading(bad).env), null, bad.slice(0, 20));
  }
});

test('a wait goes on while the download has news, and counts anew after the last', async () => {
  const home = downloading(NEWS, { age: 9 });
  const wait = downloadWait(home.env, 200);
  assert.equal(wait.over(), false);
  assert.equal(wait.over(1000), true, 'asked for a later moment');
  const from = Date.now();
  for (let i = 1; i <= 8; i += 1) {
    await new Promise((resolve) => { setTimeout(resolve, 60); });
    home.write({ ...NEWS, received: 5 + i }, 9 - i);
    assert.equal(wait.over(), false, `news ${i}`);
  }
  assert.ok(Date.now() - from > 400, 'far longer than one wait');
  home.end();
  assert.equal(wait.over(), false, 'the time after the download is a whole wait');
  await new Promise((resolve) => { setTimeout(resolve, 230); });
  assert.equal(wait.over(), true);
});

test('a provider on this computer needs no key, one elsewhere does', async () => {
  const form = { preset: 'custom', chatUrl: 'http://127.0.0.1:8080/v1', chatModel: 'chat', embedUrl: 'http://localhost:11434/v1', embedModel: 'bge-m3' };
  const { values, problems } = formValues(form, {});
  assert.equal(problems, undefined);
  assert.equal(values.QUOTEMEM_CHAT_API_KEY ?? values.QUOTEMEM_EMBED_API_KEY, undefined);

  const remote = formValues({ ...form, chatUrl: 'https://chat.example/v1', chatKey: 'stub' }, {});
  assert.equal(remote.values.QUOTEMEM_EMBED_API_KEY, undefined, 'the chat key is not given to another server');
  assert.deepEqual(formValues({ ...form, embedUrl: 'https://embed.example/v1' }, {}).problems, [{ field: 'embedKey', code: 'missing' }]);

  const dir = tempDir('qm-keyless-');
  const env = { HOME: dir, USERPROFILE: dir };
  const output = { write() {} };
  const flags = { yes: true, preset: 'custom', 'no-check': true, user: 'example', 'chat-url': form.chatUrl, 'chat-model': 'chat', 'embed-url': form.embedUrl, 'embed-model': 'bge-m3' };
  assert.equal(await cmdSetup(flags, { env, output, echo: output }), 0);
  assert.equal(localService(env, 'http://127.0.0.1:8600').configured, true, 'the plugins may start it');
});

test('desktop local choice keeps chat settings and removes obsolete remote embedding fields', () => {
  const remote = formValues({ preset: 'fast', key: 'stub' }, {}).values;
  const local = formValues({ preset: 'local', key: '' }, remote).values;
  assert.equal(presetOf(local), 'local');
  assert.equal(local.QUOTEMEM_CHAT_API_KEY, 'stub');
  assert.equal(local.QUOTEMEM_EMBED_MODEL, undefined, 'the service names the model');
  assert.equal(presetOf({ ...local, QUOTEMEM_EMBED_MODEL: LOCAL_MODEL }), 'local', 'saved by an earlier release');
  assert.equal(local.QUOTEMEM_EMBED_PROVIDER, 'local');
  const text = serialize(local, remote);
  assert.doesNotMatch(text, /QUOTEMEM_EMBED_(BASE_URL|API_KEY)=/);

  assert.doesNotMatch(serialize(remote, local), /EMBED_PROVIDER=local/);
  const custom = formValues({ preset: 'custom', chatUrl: 'https://example.org/v1',
    chatModel: 'custom-chat', chatKey: 'stub', local: true }, {}).values;
  assert.equal(custom.QUOTEMEM_EMBED_PROVIDER, 'local');
  assert.equal(custom.QUOTEMEM_EMBED_API_KEY, undefined);
});

test('a judge that shares half of chat keeps that half when setup moves chat, so no key goes to another address', () => {
  const at = (host, key) => ({ QUOTEMEM_CHAT_BASE_URL: `https://${host}/v1`, QUOTEMEM_CHAT_MODEL: `model-${host}`, QUOTEMEM_CHAT_API_KEY: key });
  const before = at('old.example', 'fake-old'), moved = at('new.example', 'fake-new');
  const judge = (lines, now = moved) => Object.fromEntries(Object.entries(keptLines({ ...before, ...lines }, now)).map(([name, value]) => [name.replace('QUOTEMEM_JUDGE_', ''), value]));
  // A key without an address: it was used where chat was.
  assert.deepEqual(judge({ QUOTEMEM_JUDGE_API_KEY: 'fake-judge' }), { API_KEY: 'fake-judge', BASE_URL: 'https://old.example/v1', MODEL: 'model-old.example' });
  // An address without a key: it got chat's earlier key, not the one typed for the new address.
  assert.deepEqual(judge({ QUOTEMEM_JUDGE_BASE_URL: 'https://judge.example/v1' }), { BASE_URL: 'https://judge.example/v1', API_KEY: 'fake-old' });
  assert.deepEqual(judge({ QUOTEMEM_JUDGE_PROVIDER: 'dashscope' }), { PROVIDER: 'dashscope', API_KEY: 'fake-old' });
  // Nothing is shared, or chat stays where it is: the lines stay as they are.
  const own = { QUOTEMEM_JUDGE_BASE_URL: 'https://judge.example/v1', QUOTEMEM_JUDGE_API_KEY: 'fake-judge' };
  assert.deepEqual(keptLines({ ...before, ...own }, moved), own);
  assert.deepEqual(judge({ QUOTEMEM_JUDGE_MODEL: 'judge-b' }), { MODEL: 'judge-b' });
  assert.deepEqual(judge({ QUOTEMEM_JUDGE_BASE_URL: 'http://127.0.0.1:9/v1' }), { BASE_URL: 'http://127.0.0.1:9/v1' });
  assert.deepEqual(judge({ QUOTEMEM_JUDGE_API_KEY: 'fake-judge' }, at('old.example', 'fake-new')), { API_KEY: 'fake-judge' });
  assert.match(serialize(moved, { ...before, QUOTEMEM_JUDGE_API_KEY: 'fake-judge' }), /^QUOTEMEM_JUDGE_BASE_URL=https:\/\/old\.example\/v1$/m);
});

test('setup reads where a part is asked as the service does, so no typed key goes to another address', () => {
  const standard = 'https://dashscope.aliyuncs.com/compatible-mode/v1', elsewhere = 'https://intl.example/v1';
  const before = { QUOTEMEM_CHAT_BASE_URL: elsewhere, QUOTEMEM_CHAT_MODEL: 'chat-a', QUOTEMEM_CHAT_API_KEY: 'fake-one', DASHSCOPE_BASE_URL: elsewhere };
  const judge = { QUOTEMEM_JUDGE_PROVIDER: 'dashscope', QUOTEMEM_JUDGE_MODEL: 'judge-a' };
  const moved = { QUOTEMEM_CHAT_BASE_URL: standard, QUOTEMEM_CHAT_MODEL: 'chat-a', QUOTEMEM_CHAT_API_KEY: 'fake-two' };
  // A judge that names only its provider is asked at the provider's address, which a line can move.
  assert.equal(keptLines({ ...before, ...judge }, moved).QUOTEMEM_JUDGE_API_KEY, 'fake-one');
  assert.equal(keptLines({ ...before, ...judge }, { ...moved, QUOTEMEM_CHAT_BASE_URL: elsewhere }).QUOTEMEM_JUDGE_API_KEY, undefined, 'at the same address chat\'s new key serves both');
  // The key of the provider is not used for a judge at an address of its own kind.
  const custom = { QUOTEMEM_JUDGE_PROVIDER: 'custom', QUOTEMEM_JUDGE_MODEL: 'judge-a', QUOTEMEM_JUDGE_BASE_URL: 'https://judge.example/v1', DASHSCOPE_API_KEY: 'fake-studio' };
  assert.equal(keptLines({ ...before, ...custom }, moved).QUOTEMEM_JUDGE_API_KEY, 'fake-one');
  assert.equal(keptLines({ ...before, ...custom, QUOTEMEM_JUDGE_PROVIDER: 'dashscope' }, moved).QUOTEMEM_JUDGE_API_KEY, undefined);
  // The saved key of embeddings that name only their provider was used there, not where chat is.
  const embeds = { ...before, DASHSCOPE_BASE_URL: standard, QUOTEMEM_EMBED_PROVIDER: 'dashscope', QUOTEMEM_EMBED_API_KEY: 'fake-embed' };
  assert.equal(savedKey(embeds, { QUOTEMEM_CHAT_BASE_URL: elsewhere, QUOTEMEM_EMBED_BASE_URL: elsewhere }, 'EMBED'), '');
  assert.equal(savedKey(embeds, { QUOTEMEM_CHAT_BASE_URL: elsewhere, QUOTEMEM_EMBED_BASE_URL: `${standard}/` }, 'EMBED'), 'fake-embed');
});

const MODELS = {
  QUOTEMEM_CHAT_BASE_URL: 'https://chat.example/v1', QUOTEMEM_CHAT_MODEL: 'cheap', QUOTEMEM_CHAT_API_KEY: 'fake-one',
  QUOTEMEM_EMBED_BASE_URL: 'https://chat.example/v1', QUOTEMEM_EMBED_MODEL: 'vectors', QUOTEMEM_EMBED_API_KEY: 'fake-one',
};
const PRICES = {
  QUOTEMEM_CHAT_PRICE_INPUT_PER_MTOK: '1', QUOTEMEM_CHAT_PRICE_OUTPUT_PER_MTOK: '2', QUOTEMEM_EMBED_PRICE_PER_MTOK: '0.1',
};

test('a price stays with the model and address it is for, and a daily budget with its prices', () => {
  const before = { ...MODELS, ...PRICES, QUOTEMEM_DAILY_BUDGET_USD: '5', QUOTEMEM_DAILY_CHAT_CALLS: '900' };
  const left = (values, lines = {}) => Object.keys(keptLines({ ...before, ...lines }, { ...MODELS, ...values })).map((name) => name.replace('QUOTEMEM_', '')).sort();
  const all = ['CHAT_PRICE_INPUT_PER_MTOK', 'CHAT_PRICE_OUTPUT_PER_MTOK', 'DAILY_BUDGET_USD', 'DAILY_CHAT_CALLS', 'EMBED_PRICE_PER_MTOK'];
  assert.deepEqual(left({ QUOTEMEM_CHAT_API_KEY: 'fake-two', QUOTEMEM_CHAT_BASE_URL: 'https://chat.example/v1/' }), all, 'another key of the same models');
  assert.deepEqual(left({ QUOTEMEM_CHAT_MODEL: 'dear' }), ['DAILY_CHAT_CALLS', 'EMBED_PRICE_PER_MTOK']);
  assert.deepEqual(left({ QUOTEMEM_EMBED_BASE_URL: 'https://embed.example/v1' }), ['CHAT_PRICE_INPUT_PER_MTOK', 'CHAT_PRICE_OUTPUT_PER_MTOK', 'DAILY_CHAT_CALLS']);
  assert.deepEqual(left({ QUOTEMEM_EMBED_BASE_URL: undefined, QUOTEMEM_EMBED_MODEL: undefined, QUOTEMEM_EMBED_PROVIDER: 'local' }),
    ['CHAT_PRICE_INPUT_PER_MTOK', 'CHAT_PRICE_OUTPUT_PER_MTOK', 'DAILY_BUDGET_USD', 'DAILY_CHAT_CALLS'], 'a model on this computer costs nothing');
  // The prices of a judge go only when the judge moves.
  const own = { QUOTEMEM_JUDGE_MODEL: 'judge', QUOTEMEM_JUDGE_PRICE_INPUT_PER_MTOK: '10' };
  assert.ok(left({ QUOTEMEM_CHAT_MODEL: 'dear' }, own).includes('JUDGE_PRICE_INPUT_PER_MTOK'));
  assert.ok(!left({ QUOTEMEM_CHAT_BASE_URL: 'https://new.example/v1' }, own).includes('JUDGE_PRICE_INPUT_PER_MTOK'));
  // Prices chosen on the console are none of these lines, and embeddings of a command cost nothing.
  const { QUOTEMEM_EMBED_PRICE_PER_MTOK: _, ...unpriced } = before;
  assert.equal(keptLines(unpriced, MODELS).QUOTEMEM_DAILY_BUDGET_USD, undefined);
  assert.equal(keptLines({ ...unpriced, QUOTEMEM_EMBED_COMMAND: 'embed' }, MODELS).QUOTEMEM_DAILY_BUDGET_USD, '5');
  assert.equal(keptLines({ ...unpriced, QUOTEMEM_EMBED_COMMAND: '' }, MODELS).QUOTEMEM_DAILY_BUDGET_USD, undefined, 'an empty line names no command');
  assert.equal(losesBudget(before, { ...MODELS, QUOTEMEM_CHAT_MODEL: 'dear' }), true);
  assert.equal(losesBudget(before, MODELS), false);
  assert.equal(losesBudget({ ...before, QUOTEMEM_DAILY_BUDGET_USD: 'none' }, { ...MODELS, QUOTEMEM_CHAT_MODEL: 'dear' }), false);
});

test('setup takes away a daily budget that the new models have no price for, and says so', { skip: process.platform === 'win32' ? 'POSIX shell fake' : false }, async () => {
  const dir = tempDir('qm-budget-');
  const env = { HOME: dir, USERPROFILE: dir, PATH: `${dir}${path.delimiter}${process.env.PATH}`, QUOTEMEM_CHAT_API_KEY: 'fake-one', QUOTEMEM_EMBED_API_KEY: 'fake-one' };
  const file = path.join(dir, '.quotemem', 'service.env'), calls = path.join(dir, 'calls'), budget = path.join(dir, 'budget');
  // The service's command: it refuses to drop the models while a budget needs their prices.
  fs.writeFileSync(path.join(dir, 'uvx'), `#!/bin/sh
shift 3
echo "$*" >> '${calls}'
case "$*" in
  *'clear daily_budget_usd'*) rm -f '${budget}' ;;
  *'clear models'*) if [ -e '${budget}' ] || [ -n "$QUOTEMEM_DAILY_BUDGET_USD" ]; then echo '{"status": "failed", "code": "price_needed", "message": "-"}' >&2; exit 1; fi ;;
esac
`, { mode: 0o755 });
  fs.mkdirSync(path.join(dir, '.local', 'share', 'quotemem', 'workspace'), { recursive: true });
  const setup = async (model) => {
    let said = '';
    const output = { write(chunk) { said += chunk; } };
    fs.rmSync(calls, { force: true });
    const flags = { yes: true, 'no-check': true, user: 'example', 'chat-url': MODELS.QUOTEMEM_CHAT_BASE_URL, 'chat-model': model, 'embed-url': MODELS.QUOTEMEM_CHAT_BASE_URL, 'embed-model': 'vectors' };
    assert.equal(await cmdSetup(flags, { env, output, echo: output, release: 'test' }), 0);
    return [said.includes('there is no daily budget any more'), fs.readFileSync(calls, 'utf8').trim().split('\n')];
  };
  const once = ['settings clear models --next-start'], again = [...once, 'settings clear daily_budget_usd --next-start', ...once];
  assert.deepEqual(await setup('cheap'), [false, once]);
  fs.writeFileSync(budget, '');
  assert.deepEqual(await setup('cheap'), [true, again], 'a budget chosen on the console');
  fs.appendFileSync(file, 'QUOTEMEM_DAILY_BUDGET_USD=5\nQUOTEMEM_DAILY_CHAT_CALLS=9\n');
  assert.deepEqual(await setup('cheap'), [true, once], 'a budget of service.env whose prices were chosen');
  assert.doesNotMatch(fs.readFileSync(file, 'utf8'), /BUDGET/);
  assert.match(fs.readFileSync(file, 'utf8'), /^QUOTEMEM_DAILY_CHAT_CALLS=9$/m);
  fs.appendFileSync(file, 'QUOTEMEM_CHAT_PRICE_INPUT_PER_MTOK=1\nQUOTEMEM_DAILY_BUDGET_USD=5\n');
  assert.deepEqual(await setup('dear'), [true, once], 'a budget whose prices stood beside it');
  // The setup page does the same.
  fs.writeFileSync(budget, '');
  const form = { preset: 'custom', chatUrl: MODELS.QUOTEMEM_CHAT_BASE_URL, chatModel: 'other', embedUrl: MODELS.QUOTEMEM_CHAT_BASE_URL, embedModel: 'vectors', chatKey: 'fake-one', embedKey: 'fake-one' };
  const saved = await saveSetup({ form }, { env, release: 'test', autostart: { launcher: null }, start: async () => 0 });
  assert.deepEqual([saved.ok, saved.modelsStay, saved.budgetGone], [true, false, true]);
});

test('setup reads the words of service.env in any letter case, as the service does', async () => {
  const dir = tempDir('qm-words-');
  const env = { HOME: dir, USERPROFILE: dir };
  const file = path.join(dir, '.quotemem', 'service.env');
  let said = '';
  const output = { write(chunk) { said += chunk; } };
  const saved = (lines) => {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, `QUOTEMEM_CHAT_BASE_URL=http://127.0.0.1:9/v1\nQUOTEMEM_CHAT_MODEL=m\n${lines}\n`, { mode: 0o600 });
    return fs.readFileSync(file, 'utf8');
  };
  const setup = (flags) => cmdSetup({ yes: true, 'no-check': true, user: 'example', ...flags }, { env, output, echo: output });
  // Embeddings on this computer ask for no model and no key.
  saved('QUOTEMEM_EMBED_PROVIDER=Local\nQUOTEMEM_CHAT_STRUCTURED_OUTPUT=JSON_Object\nQUOTEMEM_CHAT_REASONING=OFF');
  assert.equal(pageState(env).saved.local, true);
  assert.equal(pageState(env).saved.structured, 'json_object');
  assert.equal(pageState(env).saved.reasoning, 'off');
  assert.equal(await setup({}), 0);
  assert.match(fs.readFileSync(file, 'utf8'), /^QUOTEMEM_EMBED_PROVIDER=local$/m);
  // The model on this computer needs the vector size sent: an off is one in each spelling.
  for (const off of ['0', 'false', 'off', 'no', 'OFF', 'False']) {
    const before = saved(`QUOTEMEM_EMBED_SEND_DIMENSIONS=${off}`);
    said = '';
    assert.equal(await setup({ 'local-embeddings': true }), 2, off);
    assert.match(said, /needs QUOTEMEM_EMBED_COMMAND and QUOTEMEM_EMBED_SEND_DIMENSIONS removed/);
    assert.equal(fs.readFileSync(file, 'utf8'), before);
  }
  saved('QUOTEMEM_EMBED_SEND_DIMENSIONS=On\nQUOTEMEM_EMBED_COMMAND=');
  assert.equal(await setup({ 'local-embeddings': true }), 0);
  // A store of this computer's model is not left for another one either.
  const store = path.join(dir, '.local', 'share', 'quotemem');
  fs.mkdirSync(store, { recursive: true });
  fs.writeFileSync(path.join(store, 'agent.json'), JSON.stringify({ embedding_model: LOCAL_MODEL }));
  assert.equal(fitsStore(store, MODELS, { QUOTEMEM_EMBED_PROVIDER: 'LOCAL' }), false);
});

test('terminal local choice needs only chat credentials and respects the existing binding', async () => {
  const dir = tempDir('qm-local-');
  const env = { HOME: dir, USERPROFILE: dir, DASHSCOPE_API_KEY: 'stub' };
  const flags = { yes: true, preset: 'local', 'no-check': true, user: 'example' };
  const output = { write() {} };
  assert.equal(await cmdSetup(flags, { env, output, echo: output }), 0);
  const file = path.join(dir, '.quotemem', 'service.env');
  const before = fs.readFileSync(file, 'utf8');
  assert.match(before, /QUOTEMEM_EMBED_PROVIDER=local/);
  assert.doesNotMatch(before, /QUOTEMEM_EMBED_API_KEY=/);
  const store = path.join(dir, '.local', 'share', 'quotemem');
  fs.mkdirSync(store, { recursive: true });
  const binding = path.join(store, 'agent.json');
  fs.writeFileSync(binding, JSON.stringify({ embedding_model: 'other', embedding_dimensions: 1024 }));
  assert.equal(await cmdSetup({ ...flags, user: 'new' }, { env, output, echo: output }), 2);
  assert.equal(fs.readFileSync(file, 'utf8'), before);
  const { values } = formValues({ preset: 'local', key: 'stub' }, {});
  assert.ok(fitsStore(store, values, { QUOTEMEM_LOCAL_MODEL: '/models/other.gguf' }), 'the service compares another file');
  for (const size of [1024, 2048]) {
    fs.writeFileSync(binding, JSON.stringify({ embedding_model: LOCAL_MODEL, embedding_dimensions: size }));
    assert.ok(fitsStore(store, values, {}));
  }
});
