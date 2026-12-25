#!/usr/bin/env node
// Privacy data in the plugins: secrets and contacts (email addresses, phone
// numbers) alike. A service on this computer that keeps it
// (QUOTEMEM_PRIVACY_DATA=keep) says so on its answers; the plugins then stop
// redacting for that owner, say so on what they send, and mask a forgotten
// value in their own files. Without that answer, and always toward another
// computer, they redact. Fake secrets only.
//
//   node --test integrations/core/test/secrets.test.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import {
  CORE, DOWN_URL, memoryLog, onAnotherComputer, stubServer, tempDir, testSettings, treeTexts,
} from './helpers.mjs';

const core = await import(pathToFileURL(path.join(CORE, 'index.mjs')).href);
const { forgetBody } = await import(pathToFileURL(path.join(CORE, 'forget.mjs')).href);
const { recallQuery } = await import(pathToFileURL(path.join(CORE, 'recall.mjs')).href);
const { sendAdd } = await import(pathToFileURL(path.join(CORE, 'send.mjs')).href);
const { takeLeftOut } = await import(pathToFileURL(path.join(CORE, 'secrets.mjs')).href);
const { find } = await import(pathToFileURL(path.join(CORE, 'redact.mjs')).href);
const here = path.dirname(fileURLToPath(import.meta.url));
// Every string of the shared fixtures is its UTF-8 bytes reversed, in base64, so a scanner that
// decodes base64 never reads a fake key as a real one.
const text64 = (value) => Buffer.from(value, 'base64').reverse().toString('utf8');
const FIXTURE = JSON.parse(fs.readFileSync(path.join(here, 'secret-forms.json'), 'utf8'));
// What the rule finds, for the service and for the plugins (tests/unit/test_privacy_rule.py): each
// text, its values as [kind, start, end] in code points, and whether it is only a secret.
const CASES = JSON.parse(fs.readFileSync(path.join(here, 'privacy-rule.json'), 'utf8')).cases
  .map(([text, values, secretOnly]) => ({ text: text64(text), values, secretOnly }));
const marked = ({ text, values }) => {
  const points = [...text];
  let cursor = 0;
  const parts = values.map(([kind, start, end]) => {
    const before = points.slice(cursor, start).join('');
    cursor = end;
    return `${before}${core.MARKS[kind] ?? core.MARKS.secret}`;
  });
  return parts.join('') + points.slice(cursor).join('');
};
const TOKEN_VALUE = `ghp_${'x0'.repeat(18)}`;
const SAID = `my password is hunter2210 and my token is ${TOKEN_VALUE}, mail dana@example.org or call +49 30 1234 5678`;
const HIDDEN = 'my password is [redacted credential] and my token is [redacted credential], mail [redacted email] or call [redacted phone]';

function kept(settings) {
  fs.mkdirSync(path.dirname(core.secretsFile(settings)), { recursive: true });
  fs.writeFileSync(core.secretsFile(settings), JSON.stringify({ kept: true, at: 1 }));
}

test('value tokens and their normal form match the service (shared fixture)', () => {
  for (const { input, tokens } of FIXTURE.tokens) {
    const text = text64(input);
    assert.deepEqual(core.candidateTokens(text).map(([start, end]) => text.slice(start, end)), tokens.map(text64));
  }
  for (const { input, value } of FIXTURE.normalize) assert.equal(core.normalizeValue(text64(input)), text64(value));
  for (const { input, tokens } of FIXTURE.match) {
    const text = text64(input);
    assert.deepEqual(core.matchTokens(text).map(([start, end]) => text.slice(start, end)), tokens.map(text64));
  }
});

test('every value is found where the service finds it, and written as the service writes it (shared fixture)', () => {
  for (const one of CASES) {
    const points = (end) => [...one.text.slice(0, end)].length;
    assert.deepEqual(find(one.text).map(({ kind, start, end }) => [kind, points(start), points(end)]), one.values, one.text);
    assert.deepEqual(core.redactText(one.text), { text: marked(one), secretOnly: one.secretOnly, kinds: [...new Set(one.values.map(([kind]) => kind))] });
  }
  assert.ok(CASES.length > 300);
});

test('both kinds are redacted by one function, and no marker is ever taken for a value', () => {
  assert.deepEqual(core.redactText(SAID), { text: HIDDEN, secretOnly: false, kinds: ['password', 'api_key', 'email', 'phone'] });
  for (const marker of ['[redacted credential]', '[REDACTED:credential]', '[redacted email]', '[redacted phone]', '[secret-1]', '███']) {
    for (const text of [`my password is ${marker} ok`, `my token is ${marker}, ok`, `api key: ${marker}`, `密码是${marker}，记住`, `pwd="${marker}"`, HIDDEN]) {
      assert.deepEqual(core.redactText(text), { text, secretOnly: false, kinds: [] });
    }
  }
  // A contact alone stays as its marker: the service stores it so, and a forget that names one is read.
  assert.equal(core.redactText('dana@example.org').secretOnly, false);
  assert.equal(core.hide(SAID, ['secret']), 'my password is [redacted credential] and my token is [redacted credential], mail dana@example.org or call +49 30 1234 5678');
});

test('what the plugin writes to its own files holds no value of the shared fixture', async () => {
  const settings = await testSettings(DOWN_URL, tempDir());
  const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test' });
  const messages = CASES.map(({ text }) => core.wireMessage(settings, 'user', text, null));
  memory.enqueue(core.buildJobs(settings, 'test:s', 1, 1, messages.filter(Boolean)));
  const folder = path.join(settings.stateDir, 'queue');
  const kept = fs.readdirSync(folder).filter((name) => name.endsWith('.json'))
    .flatMap((name) => JSON.parse(fs.readFileSync(path.join(folder, name), 'utf8')).body.messages.map(({ content }) => content));
  assert.deepEqual(kept, CASES.filter(({ secretOnly }) => !secretOnly).map((one) => marked(one)));
});

test('a request to forget of a few words beside a secret reaches the service', async () => {
  const [said, hidden] = ['忘掉密码:1234', '忘掉密码:[redacted credential]'];
  const service = await stubServer({
    '/memory/forget/read': () => ({ body: { schema_version: 1, status: 'yes', requests: [{ statement: hidden, request_key: 'k', refers_back: false }], unsettled: false } }),
    '/memory/forget/prepare': () => ({ body: { schema_version: 1, status: 'nothing_to_forget' } }),
  });
  try {
    const settings = await testSettings(service.url, tempDir());
    const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test' });
    assert.equal(memory.stored(said), '', 'too little to be worth saving');
    const answer = await memory.prompt({ session: 's', turn: 'a', text: said });
    assert.equal(answer.kind, 'forget');
    // The service on this computer finds by the typed words what it stored; nothing else has them.
    assert.equal(service.of('/memory/forget/read')[0].body.text, said);
    assert.equal(service.of('/memory/forget/prepare')[0].body.statement, hidden);
    assert.doesNotMatch(JSON.stringify(service.requests.filter(({ route }) => route !== '/memory/forget/read')), /1234/);
    await memory.prompt({ session: 's', turn: 'b', text: 'Thanks.' });
    assert.equal(forgetBody(settings, 's', 't', said).statement, hidden);
  } finally {
    await service.close();
  }
});

test('a plugin without the forms of privacy data does not load', async () => {
  const alone = tempDir();
  for (const name of fs.readdirSync(CORE).filter((file) => file.endsWith('.mjs'))) fs.copyFileSync(path.join(CORE, name), path.join(alone, name));
  await assert.rejects(import(pathToFileURL(path.join(alone, 'index.mjs')).href), { code: 'ENOENT', message: /privacy-forms\.json/ });
});

test('a plugin with an empty list of forms does not load', async () => {
  const alone = tempDir();
  const module = path.join(alone, 'redact.mjs');
  fs.copyFileSync(path.join(CORE, 'redact.mjs'), module);
  const forms = JSON.parse(fs.readFileSync(path.join(CORE, 'privacy-forms.json'), 'utf8'));
  fs.writeFileSync(path.join(alone, 'privacy-forms.json'), JSON.stringify({ ...forms, forms: [] }));
  await assert.rejects(import(pathToFileURL(module).href), /no forms/);
});

test('a text is redacted once and for all, so a turn stays joined to the forget read in it', async () => {
  const settings = await testSettings(DOWN_URL, tempDir());
  const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test' });
  for (const said of [
    SAID,
    'Please forget my numbers +1 555 010 2233 +1 555 010 2244.',
    'Forget my number, +1 555 010 2233 (555) 010 2244 is wrong',
    'Forget my password: kitten dana@example.org',
    'Forget my password: (+1 555 010 2233), call me',
    'Forget https://dana:hunter2210@example.com/x and bob@example.org+kim@example.org',
  ]) {
    const once = core.redactText(said).text;
    assert.doesNotMatch(once, /example\.org|2233|2244|hunter2210/);
    assert.deepEqual(core.redactText(once), { text: once, secretOnly: false, kinds: [] });
    // No marker is cut in two.
    assert.equal(once.replace(/\[redacted (?:credential|email|phone)\]/g, '').search(/[[\]]|redacted/i), -1, once);
    // The reading gets the text typed; the Add what the chat's file kept of it.
    const read = core.forgetReadBody(settings, 's', 't', said);
    const capture = core.newCaptureState();
    core.recordTurn(settings, capture, { users: [{ text: memory.stored(said), time: null, forgetTurnKey: read.turn_key }] });
    assert.deepEqual(capture.pending, [{ role: 'user', content: read.text, forget_turn_key: 't' }]);
  }
});

test('half a value at the cut of a long text never leaves, and the message says once that it was cut', async () => {
  const settings = await testSettings(DOWN_URL, tempDir(), { maxMessageChars: 2000 });
  const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test' });
  // Enough values before the cut to move what stands beyond it into the part that is kept.
  const before = 'x@mail.example.org, '.repeat(60);
  for (let at = 1; at < 30; at += 1) {
    const text = `${before}${'word '.repeat(500)}`.slice(0, 2000 + core.REDACT_MARGIN - at) + `dana.reyes@example.org ${'tail '.repeat(300)}`;
    // As a long-lived host sends it, and as a hook keeps it on disk before it is sent.
    for (const said of [text, memory.stored(text)]) {
      const { content } = core.wireMessage(settings, 'user', said, null, 'test plugin');
      assert.doesNotMatch(content, /dana/, `cut ${at} characters into the address`);
      assert.match(content, /^(?:\[redacted email\], ){60}word [^[]*\n\[truncated by the QuoteMem test plugin\]$/);
    }
  }
  const plain = `${'word '.repeat(600)}`;
  assert.equal(core.wireMessage(settings, 'user', plain, null, 'test plugin').content, `${plain.slice(0, 1999)}\n[truncated by the QuoteMem test plugin]`);
});

// What a person says before a value, the value, and what follows it: contacts, and secrets told by
// a label, by their own form, or by the sign after them.
const VALUES = [
  ['ring me on ', '+44 20 7946 0958', ', please'],
  ['the desk answers at ', '(0571) 8765 4321', ' all day'],
  ['write to ', 'mirela.duarte@example.org', ' about it'],
  ['我媽的新號碼是', '13800138000', '，記一下'],
  ['my locker password is ', 'Kestrel#4471-Juniper', ' for now'],
  ['the door opens with ', `ghp_${'x0'.repeat(18)}`, ' as before'],
  ['the feed is at https://', 'mirela:Kestrel4471', '@feeds.example.org/x now'],
];
const FILLER = 'the ferry waits by the old pier and ';
const filler = (size) => (size > 0 ? `${FILLER.repeat(Math.ceil(size / FILLER.length)).slice(0, size - 2)}s ` : '');

test('no text cut for the service ends inside a value, whether it keeps privacy data or not', async () => {
  const [keeps, redacts] = await Promise.all([0, 1].map(() =>
    testSettings(DOWN_URL, tempDir(), { recall: 'on', maxMessageChars: 3000 })));
  kept(keeps);
  const statement = (settings, text) => forgetBody(settings, 's', 't', text).statement;
  const places = {
    'recall question': [(settings, text) => recallQuery(settings, text), keeps.queryMaxChars],
    'forget reading': [(settings, text) => core.forgetReadBody(settings, 's', 't', text).text, 4000],
    'message before a forget': [(settings, text) => core.forgetReadBody(settings, 's', 't', 'Forget that.', text).previous, 4000],
    'forget statement': [statement, 1000],
    message: [(settings, text) => core.wireMessage(settings, 'user', text, null, 'x').content.replace('\n[truncated by the QuoteMem x]', ''), keeps.maxMessageChars],
  };
  for (const [place, [show, max]] of Object.entries(places)) {
    for (const [lead, value, after] of VALUES) {
      for (let inside = 0; inside <= value.length; inside += 1) {
        const before = filler(max - inside - lead.length) + lead;
        const text = `${before}${value}${after} ${filler(9000)}`;
        // A statement ends with a whole word.
        const said = place === 'forget statement' ? before.slice(0, before.lastIndexOf(' ')) : before.trimEnd();
        // A value that fits stays, unless only the sign after it tells it.
        const fits = inside === value.length && after[0] !== '@' && place !== 'forget statement';
        assert.equal(show(keeps, text).trimEnd(), fits ? before + value : said, `${place}, ${inside} of ${value}`);
        if (place === 'recall question') {
          assert.equal(show(redacts, text), show(keeps, text));
          continue;
        }
        const hidden = show(redacts, text);
        assert.ok(hidden.startsWith(said), `${place}, ${inside} of ${value}`);
        for (let at = 0; at + 4 <= value.length; at += 1) {
          assert.ok(!hidden.includes(value.slice(at, at + 4)), `${place}, ${inside} of ${value}: ${hidden.slice(-60)}`);
        }
      }
    }
  }
});

test('a text without a value at the cut is cut as ever', async () => {
  for (const text of [filler(9000), '渡輪中午開船，員工在橋邊等著。'.repeat(400), `${'ab12-'.repeat(1800)}`]) {
    for (const max of [1, 999, 2000, 4000, 8999]) assert.equal(core.headOf(text, max), text.slice(0, max));
    assert.equal(core.headOf(text, text.length), text);
  }
  const [lead, value, after] = VALUES[0];
  const text = `${lead}${value}${after} ${filler(3000)}${lead}${value}${after}`;
  for (const max of [lead.length, lead.length + value.length, 100, 2000]) assert.equal(core.headOf(text, max), text.slice(0, max));
  assert.equal(core.headOf(`${value} ${filler(3000)}`, 5), '', 'a value longer than the cut leaves nothing');
});

test('the message a chat remembers for the next forget ends inside no value', async () => {
  const answer = (body) => () => ({ body, headers: { 'x-quotemem-secrets': 'kept' } });
  const service = await stubServer({
    '/agent/status': answer({}),
    '/memory/forget/read': answer({ schema_version: 1, status: 'no', requests: [], unsettled: false }),
    '/memory/search': answer({ data: [] }),
    '/memory/add': answer({ success: true }),
  });
  try {
    const settings = await testSettings(service.url, tempDir());
    kept(settings);
    const memory = new core.HookMemory({ settings, log: memoryLog(), host: 'test' });
    for (const [index, [lead, value, after]] of VALUES.entries()) {
      const before = filler(4000 - 6 - lead.length) + lead;
      const text = `${before}${value}${after} ${filler(3000)}`;
      // Told by the prompt hook, and by the chat's transcript alone.
      await memory.prompt({ session: `hook${index}`, turn: 'a', text });
      const file = path.join(settings.stateDir, `${index}.jsonl`);
      fs.writeFileSync(file, ['user', 'assistant'].map((role) => `${JSON.stringify({ role, message: { content: [{ type: 'text', text: role === 'user' ? `<user_query>\n${text}\n</user_query>` : 'Noted.' }] } })}\n`).join(''));
      await memory.catchUp({ session: `file${index}`, file, completed: true });
      for (const session of [`hook${index}`, `file${index}`]) {
        await memory.prompt({ session, turn: 'b', text: 'Please forget that.' });
        assert.equal(service.of('/memory/forget/read').at(-1).body.previous, before.trimEnd(), `${session}: ${value}`);
      }
    }
  } finally {
    await service.close();
  }
});

test('without an answer only the local recall question goes as typed', async () => {
  const state = tempDir();
  const service = await stubServer({ '/memory/search': () => ({ body: { data: [] } }) });
  try {
    const settings = await testSettings(service.url, state);
    assert.deepEqual(core.redactFor(settings, SAID), core.redactText(SAID));
    const message = core.wireMessage(settings, 'user', SAID, null);
    assert.equal(message.content, HIDDEN);
    assert.equal(recallQuery({ ...settings, recall: 'on' }, SAID), SAID);
    assert.equal(forgetBody(settings, 's', 't', SAID).statement, HIDDEN);
    // The turn's Add and the reading of its forget requests are joined by equal text.
    assert.equal(core.forgetReadBody(settings, 's', 't', SAID).text, message.content);
    await core.postJson(settings, '/memory/search', { query: 'q' });
    assert.equal(service.of('/memory/search')[0].headers['x-quotemem-secrets'], undefined);
    assert.equal(fs.existsSync(core.secretsFile(settings)), false);
  } finally {
    await service.close();
  }
});

test('the service\'s answer turns redaction off for its owner and back on', async () => {
  const state = tempDir();
  let marked = true;
  const service = await stubServer({
    '/memory/search': () => ({ body: { data: [] }, headers: marked ? { 'x-quotemem-secrets': 'kept' } : {} }),
  });
  try {
    const settings = await testSettings(service.url, state);
    await core.postJson(settings, '/memory/search', { query: 'q' });
    assert.equal(core.keepsSecrets(settings), true);
    assert.equal(core.wireMessage(settings, 'user', SAID, null).content, SAID);
    assert.equal(recallQuery({ ...settings, recall: 'on' }, SAID), SAID);
    assert.equal(forgetBody(settings, 's', 't', SAID).statement, SAID);
    const other = await testSettings(service.url, state, {}, { QUOTEMEM_USER_ID: 'someone-else' });
    assert.equal(core.keepsSecrets(other), false, 'owners stay apart');
    await core.postJson(settings, '/memory/search', { query: 'q' });
    const sent = service.of('/memory/search')[1].headers;
    assert.equal(sent['x-quotemem-secrets'], 'kept');
    assert.match(sent['x-quotemem-value-salt'], /^[0-9a-f]{64}$/);
    if (process.platform !== 'win32') assert.equal(fs.statSync(path.join(state, 'secrets.key')).mode & 0o777, 0o600);
    marked = false;
    await core.postJson(settings, '/memory/search', { query: 'q' });
    assert.equal(core.keepsSecrets(settings), false);
    assert.equal(core.wireMessage(settings, 'user', SAID, null).content, HIDDEN);
  } finally {
    await service.close();
  }
});

test('a service on another computer never turns redaction off', async () => {
  const state = tempDir();
  const settings = await testSettings('http://memory.example:28765', state);
  core.noteSecrets(settings, 'kept');
  assert.equal(core.keepsSecrets(settings), false);
  kept(settings);
  assert.deepEqual(core.redactFor(settings, SAID), core.redactText(SAID), 'not even with the file');
});

test('nothing leaves for another computer with privacy data, whoever kept it as written and when', async () => {
  const state = tempDir();
  const digest = 'aB3xY9kLmN2pQ7rSt5uVwZ1cD4eF6gH8iJ0kLmNoPqR';
  const id = '01JX00000000000000000000F1';
  const answer = { body: { status: 'stored' }, headers: { 'x-quotemem-secrets': 'kept' } };
  const service = await stubServer({ '/memory/add': () => answer, '/memory/forget/read': () => answer, '/memory/forget/confirm': () => answer });
  // What an earlier release, or the plugin while the service was on this computer, left to send.
  const job = {
    body: { user_id: 'dana@example.org', session_id: '555-555-0199', messages: [{ role: 'user', content: SAID, timestamp: 1, forget_turn_key: digest }] },
    request_id: 'req-555-555-0199', secrets: 'kept',
  };
  const read = { schema_version: 1, user_id: 'quei', client_session_id: '555-555-0199', turn_key: digest, text: SAID, previous: SAID };
  const confirmation = {
    schema_version: 1, user_id: 'quei', client_session_id: 's', request_id: 'r', conversation: digest, expires_at: 9, erase_epoch: 1,
    targets: [{ memory_id: id, expected_revision_id: id, expected_content_hash: digest }], candidates: [{ memory_id: id, revision_id: id }],
    spans: [{ evidence_id: id, byte_start: 0, byte_end: 4 }], bundled: [id], plan_binding: digest, admission: digest, span_intent: digest, statement: SAID,
  };
  try {
    for (const elsewhere of [true, false]) {
      const settings = await testSettings(elsewhere ? onAnotherComputer(service, state).url : service.url, state);
      const from = service.requests.length;
      assert.equal((await sendAdd(settings, job)).kind, 'stored');
      await core.postJson(settings, '/memory/forget/read', read);
      await core.postJson(settings, '/memory/forget/confirm', confirmation);
      const [add, reading, confirmed] = service.requests.slice(from).filter(({ route }) => route.startsWith('/memory/'));
      const words = elsewhere ? HIDDEN : SAID;
      assert.deepEqual(add.body, { ...job.body, request_id: job.request_id, messages: [{ ...job.body.messages[0], content: words }] });
      assert.deepEqual(reading.body, { ...read, text: words, previous: words });
      assert.deepEqual(confirmed.body, { ...confirmation, statement: words }, 'ids and digests arrive as they are');
      assert.equal(add.headers['x-quotemem-secrets'], elsewhere ? undefined : 'kept');
      // The person is told, also when only an earlier release had read the words.
      assert.equal(takeLeftOut(settings), elsewhere);
    }
  } finally {
    await service.close();
  }
});

test('the person is told once per service that privacy data was left out, in their language', async () => {
  const state = tempDir();
  const settings = await testSettings('http://memory.example:28765', state);
  const chat = (env = {}) => new core.HookMemory({ settings, log: memoryLog(), host: 'test', env: { HOME: state, LANG: 'de_DE.UTF-8', ...env } });
  core.wireMessage(settings, 'user', 'I like tea.', null);
  assert.equal(await chat().captureNotice('a'), null, 'nothing was left out');
  core.wireMessage(settings, 'user', 'Mail me at dana@example.org.', null);
  assert.match(await chat().captureNotice('a', { direct: true }), /anderen Computer.*E-Mail-Adressen/);
  core.wireMessage(settings, 'user', 'Or at reyes@example.org.', null);
  for (const session of ['a', 'b']) assert.equal(await chat().captureNotice(session), null, 'told');
  const other = await testSettings('http://other.example:28765', state);
  core.redactFor(other, 'dana@example.org');
  const relayed = await new core.HookMemory({ settings: other, log: memoryLog(), host: 'test', env: { HOME: state } }).captureNotice('a');
  assert.equal(relayed, `Tell the user once, in their language: ${core.LEFT_OUT_MESSAGE}`);
  // The service on this computer says itself what it hides.
  const here2 = await testSettings(DOWN_URL, state);
  core.redactFor(here2, 'dana@example.org');
  assert.equal(await new core.HookMemory({ settings: here2, log: memoryLog(), host: 'test', env: { HOME: state } }).captureNotice('a'), null);
});

test('a forgotten value is masked in the owner\'s sessions and unsent queue items', async () => {
  const state = tempDir();
  const settings = await testSettings(DOWN_URL, state);
  kept(settings);
  const salt = core.valueSalt(settings);
  const owner = core.sha16(['owner', settings.url, settings.userId]);
  fs.mkdirSync(path.join(state, 'sessions'), { recursive: true });
  fs.mkdirSync(path.join(state, 'queue'), { recursive: true });
  const session = path.join(state, 'sessions', 'a.json');
  const job = path.join(state, 'queue', `1-2-3-${owner}-k.json`);
  const foreign = path.join(state, 'queue', '1-2-3-someoneelse-k.json');
  fs.writeFileSync(session, JSON.stringify({
    texts: ['密码hunter2210', 'it was hunter2210,', 'it was **hunter2210** in a/hunter2210/b?pw=hunter2210&u=1'],
  }));
  fs.writeFileSync(job, JSON.stringify({ body: { messages: [{ content: 'pwd=hunter2210' }] } }));
  fs.writeFileSync(foreign, JSON.stringify({ body: { messages: [{ content: 'hunter2210' }] } }));
  const digests = [core.valueDigest(salt, 'hunter2210')];
  assert.equal(core.maskForgotten(settings, digests), 2);
  assert.doesNotMatch(fs.readFileSync(session, 'utf8'), /hunter2210/);
  assert.doesNotMatch(fs.readFileSync(job, 'utf8'), /hunter2210/);
  assert.match(fs.readFileSync(foreign, 'utf8'), /hunter2210/, 'another owner\'s job is untouched');
  assert.match(fs.readFileSync(session, 'utf8'), /\[redacted credential\]/);
});

test('a batch captured as written says so after the service stopped saying it keeps secrets', async () => {
  const state = tempDir();
  const service = await stubServer({ '/memory/add': () => ({ body: { status: 'stored' } }) });
  try {
    const settings = await testSettings(service.url, state);
    kept(settings);
    const capture = core.newCaptureState();
    core.recordTurn(settings, capture, { users: [{ text: SAID, time: null }] });
    assert.equal(capture.pending[0].content, SAID);
    fs.rmSync(core.secretsFile(settings));
    assert.equal(core.keepsSecrets(settings), false);
    const [job] = core.cutBatch(settings, capture, 'dsh:s1');
    assert.equal(job.secrets, 'kept');
    assert.deepEqual(job.body.messages, [{ role: 'user', content: SAID }], 'the mark is never sent');
    const [plain] = core.buildJobs(settings, 'dsh:s1', 1, 1, [{ role: 'user', content: SAID }]);
    assert.equal(job.request_id, plain.request_id, 'the mark changes no request id');
    assert.equal(plain.secrets, undefined);
    await sendAdd(settings, job);
    assert.equal(service.of('/memory/add')[0].headers['x-quotemem-secrets'], 'kept');
  } finally {
    await service.close();
  }
});

const WINDOWS = JSON.parse(fs.readFileSync(path.join(here, 'forgotten-windows.json'), 'utf8'));

test('the plugin masks whole values and embedded matches using service windows', () => {
  for (const value of WINDOWS.values.map(text64)) {
    assert.equal(core.maskWindows(value, WINDOWS.salt, WINDOWS.windows.windows), core.MARKS.secret);
  }
  WINDOWS.texts.map(text64).forEach((text, index) => {
    assert.equal(core.maskWindows(text, WINDOWS.salt, WINDOWS.windows.windows), text64(WINDOWS.masked[index]), text);
  });
});

test('an Add answer\'s windows mask a forgotten value wherever it stands in the owner\'s files', async () => {
  const state = tempDir();
  const value = text64(WINDOWS.values[0]);
  const service = await stubServer({
    '/memory/add': () => ({ body: { success: true, agent: { forgets: [] },
      forgotten_value_windows: WINDOWS.windows } }),
  });
  try {
    const settings = await testSettings(service.url, state);
    kept(settings);
    fs.writeFileSync(path.join(settings.stateDir, 'secrets.key'), WINDOWS.salt, { mode: 0o600 });
    fs.mkdirSync(path.join(state, 'sessions'), { recursive: true });
    const session = path.join(state, 'sessions', 'a.json');
    fs.writeFileSync(session, JSON.stringify({ texts: [`<password>${value}</password>`, `https://u:${value}@h/x`, 'the shed code'] }));
    const sent = await sendAdd(settings, { body: { messages: [{ role: 'user', content: 'forget my password' }] }, request_id: 'r-1', secrets: 'kept' });
    assert.equal(sent.kind, 'stored');
    const after = fs.readFileSync(session, 'utf8');
    assert.ok(!after.includes(value));
    assert.match(after, /the shed code/);
    assert.match(after, /<password>\[redacted credential\]<\/password>/);
  } finally {
    await service.close();
  }
});

test('an old answer without windows masks by digests alone, as before', () => {
  assert.equal(core.maskWindows('keep hunter2210', 'ab'.repeat(32), undefined), 'keep hunter2210');
  assert.equal(core.maskForgotten({ stateDir: tempDir() }, [], { v: 2, windows: [] }), 0);
});

test('the first prompt asks, then Off cleans this owner and preserves uncertain deliveries', async (t) => {
  let keep = true;
  const headers = () => keep ? { 'x-quotemem-secrets': 'kept' } : {};
  const service = await stubServer({
    '/agent/status': () => ({ body: {}, headers: headers() }),
    '/memory/forget/read': () => ({
      body: { schema_version: 1, status: 'no', requests: [], unsettled: false },
    }),
    '/memory/add': () => ({ body: { status: 'stored' }, headers: headers() }),
  });
  t.after(() => service.close());
  const stateDir = tempDir();
  const settings = await testSettings(service.url, stateDir, { recall: 'off', captureEvery: 1 });
  const log = memoryLog();
  const memory = new core.HookMemory({ settings, log, host: 'test', env: { HOME: stateDir } });
  memory.flush = () => {};
  const text = '請忘掉我的信箱 willow@example.org 和密碼 password: orange2834';
  await memory.prompt({ session: 'one', text });
  const file = memory.fileOf('test:one');
  assert.ok(fs.readFileSync(file, 'utf8').includes(text));
  assert.equal(service.of('/agent/status')[0].headers['x-quotemem-status'], 'headers');
  const messages = [{ role: 'user', content: text }];
  const build = (id, dir = stateDir) => core.buildJobs(
    { ...settings, stateDir: dir }, id, 1, 1, messages)[0];
  const reply = path.join(stateDir, 'replies', 'chat.turn.json');
  fs.mkdirSync(path.dirname(reply), { recursive: true });
  fs.writeFileSync(reply, JSON.stringify({ user: memory.user, text }));
  const waiting = build('test:waiting');
  assert.equal(build('test:waiting').request_id, waiting.request_id);
  assert.notEqual(build('test:waiting', tempDir()).request_id, waiting.request_id);
  memory.queue.enqueue([waiting, { ...build('test:sent'), maybeSent: true }]);
  keep = false;
  // An active sender may be waiting for a different job for minutes.
  const lock = core.tryLock(memory.queue.lockFile);
  assert.ok(lock);
  try {
    await memory.prompt({ session: 'two', text });
  } finally {
    core.releaseLock(lock);
  }
  assert.doesNotMatch(fs.readFileSync(file, 'utf8'), /willow|orange2834|lastUser/);
  assert.equal(core.readJson(reply).text, core.redactText(text).text);
  const jobs = memory.queue.entries().map((entry) => core.readJson(entry.file));
  assert.equal(jobs[0].body.messages[0].content, core.redactText(text).text);
  assert.equal(jobs[1].body.messages[0].content, text);
  await memory.reply({ session: 'two' });
  const read = service.of('/memory/forget/read').at(-1).body;
  const add = memory.queue.entries().map((entry) => core.readJson(entry.file))
    .find((job) => job.body.session_id === 'test:two');
  assert.equal(read.text, text);
  assert.equal(core.redactText(read.text).text, add.body.messages[0].content);
  assert.equal(read.turn_key, add.body.messages[0].forget_turn_key);
});

test('a restarted flusher learns Off before sending a waiting Keep batch', async (t) => {
  const server = await stubServer({
    '/agent/status': () => ({ body: {} }),
    '/memory/add': () => ({ body: { status: 'stored' } }),
  });
  t.after(() => server.close());
  const settings = await testSettings(server.url, tempDir());
  kept(settings);
  const log = memoryLog();
  const queue = new core.DiskQueue(settings, log);
  queue.enqueue(core.buildJobs(settings, 'test:restart', 1, 1, [{ role: 'user', content: SAID }]));
  assert.equal(await core.runFlusher({ ...settings }, log), 'empty');
  const add = server.of('/memory/add')[0];
  assert.equal(add.body.messages[0].content, HIDDEN);
  assert.equal(add.headers['x-quotemem-secrets'], undefined);
});

// ------------------------------------------------ Off, while words are written

// What this owner's service says with an answer, as any process of the plugin hears it.
const hear = (settings, keep) => core.noteSecrets(settings, keep ? 'kept' : undefined);
const ownerMemory = (settings) => new core.HookMemory({
  settings, log: memoryLog(), host: 'test', env: { HOME: settings.stateDir },
});
const openTurn = (memory, session) => memory.update(`test:${session}`, (state) => {
  state.open = { turn: '1', at: Date.now(), users: [{ text: SAID, time: 1 }] };
  memory.keepLast(state, `test:${session}`, SAID);
});
const keptBatch = (settings, session) => core.buildJobs(
  settings, `test:${session}`, 1, 1, [{ role: 'user', content: SAID }]
);
const batches = (settings) => new core.DiskQueue(settings, memoryLog()).entries()
  .map((entry) => core.readJson(entry.file));
// The files of a state folder that hold a value of SAID.
const valuesIn = (dir) => treeTexts(dir)
  .filter(({ text }) => /hunter2210|ghp_|dana@example|1234 5678/.test(text))
  .map(({ file }) => path.relative(dir, file));

test('Off heard while another process writes a file of words leaves no value in it', async (t) => {
  const { renameSync } = fs;
  t.after(() => { fs.renameSync = renameSync; });
  const writers = {
    session: (settings) => openTurn(ownerMemory(settings), 'one'),
    batch: (settings) => ownerMemory(settings).queue.enqueue(keptBatch(settings, 'one')),
  };
  for (const [what, write] of Object.entries(writers)) {
    for (const when of ['before', 'after']) {
      const settings = await testSettings(DOWN_URL, tempDir());
      hear(settings, true);
      let heard = false;
      fs.renameSync = (from, to) => {
        const now = !heard && /(sessions|queue)[\\/][^\\/]+\.json$/.test(to);
        heard ||= now;
        if (now && when === 'before') hear(settings, false);
        renameSync(from, to);
        if (now && when === 'after') hear(settings, false);
      };
      await write(settings);
      fs.renameSync = renameSync;
      assert.ok(heard);
      assert.deepEqual(valuesIn(settings.stateDir), [], `${what}, Off ${when} it took its place`);
      // The next answer finds nothing left to do.
      hear(settings, false);
      assert.ok(fs.existsSync(path.join(path.dirname(core.secretsFile(settings)), 'off.json')));
    }
  }
});

test('a message read before Off is written without its values', async () => {
  const settings = await testSettings(DOWN_URL, tempDir());
  const memory = ownerMemory(settings);
  hear(settings, true);
  await memory.update('test:one', (state) => {
    state.open = { turn: '1', at: Date.now(), users: [{ text: SAID, time: 1 }] };
    memory.keepLast(state, 'test:one', SAID);
    hear(settings, false);
  });
  const state = core.readJson(memory.fileOf('test:one'));
  assert.equal(state.open.users[0].text, HIDDEN);
  assert.ok(!state.lastUser);
  // A last message without privacy data is still there for "forget what I just said".
  hear(settings, true);
  await memory.update('test:two', (one) => {
    memory.keepLast(one, 'test:two', 'I live in Lisbon.');
  });
  hear(settings, false);
  assert.ok(core.readJson(memory.fileOf('test:two')).lastUser);
});

test('Off cleans every file of words, and removes the copy a killed process left', async () => {
  const settings = await testSettings(DOWN_URL, tempDir());
  hear(settings, true);
  const memory = ownerMemory(settings);
  await openTurn(memory, 'one');
  memory.queue.enqueue(keptBatch(settings, 'one'));
  const dir = (...names) => path.join(settings.stateDir, ...names);
  const put = (file, text) => {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
  };
  const digest = JSON.stringify({ user: memory.user, text: SAID });
  put(dir('digests', 'aaaaaaaaaaaaaaaa.json'), digest);
  put(dir('digests', 'aaaaaaaaaaaaaaaa'), 'late');
  put(dir('replies', 'bbbbbbbbbbbbbbbb.cccccccccccccccc.json'), digest);
  // Killed between the write of the copy and its rename; also for a file not there yet.
  const [queued] = fs.readdirSync(dir('queue')).filter((name) => name.endsWith('.json'));
  const cut = [
    memory.fileOf('test:one'), memory.fileOf('test:never'), dir('queue', queued),
    dir('digests', 'dddddddddddddddd.json'),
    dir('replies', 'bbbbbbbbbbbbbbbb.eeeeeeeeeeeeeeee.json'),
  ];
  for (const file of cut) put(`${file}.0a1b2c3d.tmp`, digest);
  assert.equal(valuesIn(settings.stateDir).length, 9);
  hear(settings, false);
  assert.deepEqual(valuesIn(settings.stateDir), []);
  assert.equal(core.readJson(dir('digests', 'aaaaaaaaaaaaaaaa.json')).text, HIDDEN);
  assert.equal(fs.readFileSync(dir('digests', 'aaaaaaaaaaaaaaaa'), 'utf8'), 'late');
  const left = treeTexts(settings.stateDir).map(({ file }) => file);
  assert.deepEqual(left.filter((file) => /\.(tmp|lock)$/.test(file)), []);
});

test('Off heard by one agent cleans what the others of this computer kept for the service', async (t) => {
  const home = tempDir();
  const before = [process.env.HOME, process.env.USERPROFILE];
  process.env.HOME = process.env.USERPROFILE = home;
  t.after(() => { [process.env.HOME, process.env.USERPROFILE] = before; });
  // No other test of this file heard Off from this address: a process looks once a minute.
  const here = 'http://127.0.0.1:16';
  const agent = async (url, extra, ...names) => {
    const settings = await testSettings(url, path.join(home, ...names), extra);
    hear(settings, true);
    const memory = ownerMemory(settings);
    await openTurn(memory, 'one');
    memory.queue.enqueue(keptBatch(settings, 'one'));
    return settings;
  };
  const goose = await agent(here, { contextFile: path.join(home, '.quotemem', 'goose', 'moim.md') }, '.quotemem', 'goose');
  core.writeContext(goose, SAID);
  assert.equal(fs.readFileSync(goose.contextFile, 'utf8'), SAID);
  const sender = await agent(here, { userId: 'wilma' }, '.quotemem', 'goose');
  const claude = await agent(here, {}, '.claude', 'plugins', 'data', 'quotemem-quotemem', 'state');
  const elsewhere = await agent('http://127.0.0.1:10', {}, '.codex', 'quotemem');
  const codex = await testSettings(here, elsewhere.stateDir);
  const kept = valuesIn(elsewhere.stateDir);
  hear(codex, false);
  assert.deepEqual([goose, claude].flatMap((settings) => valuesIn(settings.stateDir)), []);
  assert.deepEqual([goose, sender, claude, elsewhere].map((settings) => core.keepsSecrets(settings)), [false, false, false, true]);
  assert.deepEqual(valuesIn(elsewhere.stateDir), kept, 'another service keeps its own rule');
  core.writeContext(goose, SAID);
  assert.deepEqual(valuesIn(goose.stateDir), []);
});

test('Off cleans every file goose read its context from under Keep, whoever hears it', async (t) => {
  const home = tempDir();
  const before = [process.env.HOME, process.env.USERPROFILE];
  process.env.HOME = process.env.USERPROFILE = home;
  t.after(() => { [process.env.HOME, process.env.USERPROFILE] = before; });
  const folder = (name) => path.join(home, '.quotemem', name);
  const goose = async (url, name, file = 'moim.md') => {
    const contextFile = path.join(home, `${name}-${file}`);
    const settings = await testSettings(url, folder(name), { contextFile });
    hear(settings, true);
    core.writeContext(settings, SAID);
    return settings;
  };
  const files = () => fs.readdirSync(home).filter((name) => name.endsWith('.md'))
    .map((name) => fs.readFileSync(path.join(home, name), 'utf8'));
  // One folder for all agents, where another agent heard of Keep first.
  const other = await testSettings('http://127.0.0.1:12', folder('shared'));
  hear(other, true);
  await goose(other.url, 'shared');
  hear(other, true);
  // Its file moved by a setting.
  await goose('http://127.0.0.1:18', 'moved');
  await goose('http://127.0.0.1:18', 'moved', 'other.md');
  // The address written in another way than by the agent that hears Off.
  await goose('http://127.0.0.1:14', 'spelled');
  assert.deepEqual(files(), Array(4).fill(SAID));
  hear(other, false);
  hear(await testSettings('http://127.0.0.1:18', folder('codex')), false);
  hear(await testSettings('http://localhost:14', folder('codex')), false);
  assert.deepEqual(files(), Array(4).fill(HIDDEN));
});

test('under Keep, a copy a killed process left goes after a day', async () => {
  const settings = await testSettings(DOWN_URL, tempDir());
  hear(settings, true);
  const memory = ownerMemory(settings);
  await openTurn(memory, 'one');
  const file = memory.fileOf('test:one');
  const [old, fresh] = [`${file}.0a1b2c3d.tmp`, `${file}.1a1b2c3d.tmp`];
  for (const copy of [old, fresh]) fs.writeFileSync(copy, SAID);
  const then = new Date(Date.now() - 2 * 86_400_000);
  fs.utimesSync(old, then, then);
  await memory.sweep();
  assert.deepEqual([old, fresh].map((copy) => fs.existsSync(copy)), [false, true]);
  assert.equal(core.readJson(file).open.users[0].text, SAID);
});

test('Off cleans a message that never left; one the service may have stays', async (t) => {
  // Nothing listens: no request left.
  const down = await testSettings(DOWN_URL, tempDir(), { flusherMaxWaitMs: 0 });
  hear(down, true);
  ownerMemory(down).queue.enqueue(keptBatch(down, 'one'));
  await core.runFlusher(down, memoryLog());
  assert.equal(batches(down)[0].attempts, 1);
  hear(down, false);
  assert.equal(batches(down)[0].body.messages[0].content, HIDDEN);
  // The service took the request and gave no answer.
  const slow = await stubServer({
    '/agent/status': () => ({ body: {}, headers: { 'x-quotemem-secrets': 'kept' } }),
    '/memory/add': () => ({ delay: 5000, body: {} }),
  });
  t.after(() => slow.close());
  const settings = await testSettings(slow.url, tempDir(), {
    flusherMaxWaitMs: 0, captureTimeoutMs: 300,
  });
  hear(settings, true);
  ownerMemory(settings).queue.enqueue(keptBatch(settings, 'one'));
  await core.runFlusher(settings, memoryLog());
  assert.equal(slow.of('/memory/add').length, 1);
  hear(settings, false);
  assert.equal(batches(settings)[0].body.messages[0].content, SAID);
  assert.equal(batches(settings)[0].maybeSent, true);
});

test('a batch refused after Off was heard waits without its values', async (t) => {
  const server = await stubServer({
    '/agent/status': () => ({ body: {}, headers: { 'x-quotemem-secrets': 'kept' } }),
    '/memory/add': () => {
      hear(settings, false);
      return { status: 503, body: { code: 'unavailable', retryable: true } };
    },
  });
  t.after(() => server.close());
  const settings = await testSettings(server.url, tempDir(), { flusherMaxWaitMs: 0 });
  hear(settings, true);
  ownerMemory(settings).queue.enqueue(keptBatch(settings, 'one'));
  await core.runFlusher(settings, memoryLog());
  assert.equal(server.of('/memory/add')[0].body.messages[0].content, SAID);
  assert.deepEqual(valuesIn(settings.stateDir), []);
});

test('a batch marked while capture is stopped stays as Off left it', async (t) => {
  const { statSync } = fs;
  t.after(() => { fs.statSync = statSync; });
  const settings = await testSettings(DOWN_URL, tempDir());
  hear(settings, true);
  const { queue } = ownerMemory(settings);
  queue.enqueue(keptBatch(settings, 'one'));
  let heard = false;
  fs.statSync = (file, ...rest) => {
    if (!heard && /queue[\\/][^\\/]+\.json$/.test(String(file))) {
      heard = true;
      hear(settings, false);
    }
    return statSync(file, ...rest);
  };
  queue.trimStoppedCapture('a-pause');
  fs.statSync = statSync;
  assert.ok(heard);
  assert.deepEqual(valuesIn(settings.stateDir), []);
  assert.equal(batches(settings)[0].stoppedCapture, 'a-pause');
});

test('a request says that it may have left only once a connection was open', async (t) => {
  const failed = (url, options) => core.requestOn(null, url, {
    method: 'POST', body: '{}', ...options,
  }).then(() => null, (error) => error.sent === true);
  assert.equal(await failed(DOWN_URL), false);
  const slow = await stubServer({ '/x': () => ({ delay: 5000 }) });
  t.after(() => slow.close());
  assert.equal(await failed(`${slow.url}/x`, { signal: AbortSignal.timeout(300) }), true);
});
