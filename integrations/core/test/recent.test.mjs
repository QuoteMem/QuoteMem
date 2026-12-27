#!/usr/bin/env node
// The user's own recent messages the service cannot search yet (recent.mjs):
// which a prompt's recall gives, which it leaves out, and how the block shows
// them.
//
//   node --test integrations/core/test/*.test.mjs   (the shell expands the glob)
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { CORE, DOWN_URL, HIT, TOKEN, memoryLog, stubServer, tempDir, testSettings } from './helpers.mjs';

const core = await import(pathToFileURL(path.join(CORE, 'index.mjs')).href);
const { secretReadCount } = await import(pathToFileURL(path.join(CORE, 'recent.mjs')).href);
const { LABELS } = await import(pathToFileURL(path.join(CORE, 'redact.mjs')).href);
const {
  DiskQueue, FORGOTTEN_KEEP_MS, RECENT_CHARS, RECENT_MAX, RECENT_MAX_AGE_MS, buildJobs,
  formatRecall, leansOnReplies, listStateFolder, mayAskToForget, namesSecret,
  noteForgetTime, noteSecrets, recentWords, runFlusher, sha16, waitsElsewhere,
} = core;

const here = path.dirname(fileURLToPath(import.meta.url));
const root = tempDir('qm-core-recent-');
const servers = new Set();
after(async () => { await Promise.all([...servers].map((s) => s.close())); });

let seq = 0;
// A home of its own with one state folder for `user`.
async function world({ user = 'quei', every = '3', url = DOWN_URL, home } = {}) {
  seq += 1;
  const own = home ?? path.join(root, `home-${seq}`);
  const stateDir = path.join(own, '.quotemem', `host-${seq}`);
  fs.mkdirSync(stateDir, { recursive: true });
  const env = { HOME: own, USERPROFILE: own };
  const extra = { QUOTEMEM_USER_ID: user, QUOTEMEM_CAPTURE_EVERY: every };
  const settings = await testSettings(url, stateDir, {}, extra);
  const queue = new DiskQueue(settings, memoryLog());
  return { home: own, stateDir, env, settings, queue, owner: queue.owner };
}

// A chat's session file, as HookMemory writes it.
function chat(w, session, { pending = [], open = null, running = [], secretAt } = {}) {
  const sessionId = `test-host:${session}`;
  const file = path.join(w.stateDir, 'sessions', `${sha16([w.owner, sessionId])}.json`);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const state = { version: 1, sessionId, user: w.owner, capture: { pending }, open, running };
  fs.writeFileSync(file, JSON.stringify(secretAt ? { ...state, secretAt } : state));
  return sessionId;
}
const user = (text, at) => ({
  role: 'user', content: text, ...(at === undefined ? {} : { timestamp: at }),
});
const turn = (text, at) => ({ turn: 't', at, users: [{ text, time: at }] });
// A batch in the queue, of the chat's turns `first` to `last`.
function queued(w, session, messages, extra = {}, [first, last] = [1, 1]) {
  const [job] = buildJobs(w.settings, `test-host:${session}`, first, last, messages);
  w.queue.enqueue([{ ...job, ...extra }]);
}
const answer = (text, at) => ({ role: 'assistant', content: text, timestamp: at });
// The same user and state folder, at another spelling of the service's address.
function alias(w) {
  const url = w.settings.url.replace('127.0.0.1', 'localhost');
  const settings = { ...w.settings, url };
  const queue = new DiskQueue(settings, memoryLog());
  return { ...w, settings, queue, owner: queue.owner };
}
// As a search answer that says the user has no forget on record lets them go in.
const given = (w, options = {}) => recentWords({
  settings: w.settings, env: w.env, forgets: 'none', ...options,
});
const texts = (list) => list.map((item) => item.text);

test('recent: the user\'s own queued and unsent messages, newest first, nothing else', async () => {
  const now = Date.now();
  const w = await world();
  queued(w, 'A', [
    user('My booking reference for Lisbon is 471-1180.', now - 9000),
    { role: 'assistant', content: 'Noted the booking reference.', timestamp: now - 8000 },
  ]);
  chat(w, 'B', {
    pending: [user('I adopted a parrot named Quill.', now - 5000)],
    open: turn('I moved to Hobart.', now - 3000),
  });
  const asking = chat(w, 'C', {
    pending: [user('My dentist is Dr. Vale.', now - 2000)],
    open: turn('What is my parrot called?', now - 10),
  });
  // Another user of the same state folder, and the same user in another one.
  const other = await world({ user: 'mira', home: w.home });
  fs.rmSync(other.stateDir, { recursive: true });
  const queue = new DiskQueue({ ...other.settings, stateDir: w.stateDir }, memoryLog());
  const shared = { ...other, stateDir: w.stateDir, queue };
  queued(shared, 'M', [user('Mira\'s sister is Ana.', now - 1000)]);
  chat(shared, 'M2', { pending: [user('Mira lives in Oslo.', now - 900)] });
  const elsewhere = await world({ home: w.home });
  chat(elsewhere, 'E', { pending: [user('I play the cello.', now - 800)] });
  const list = given(w, { session: asking, asked: 'What is my parrot called?' });
  assert.deepEqual(texts(list), [
    'My dentist is Dr. Vale.', 'I moved to Hobart.', 'I adopted a parrot named Quill.',
    'My booking reference for Lisbon is 471-1180.',
  ]);
  assert.equal(list.length, RECENT_MAX);
  assert.ok(list.every((item) => typeof item.key === 'string' && Number.isFinite(item.at)));
  // Another chat's open turn is given too, but only what it states: a
  // question states nothing.
  chat(w, 'Q', { open: turn('Is it far? I moved to Hobart in May. Why?', now - 5) });
  assert.equal(given(w, { session: asking })[0].text, 'I moved to Hobart in May.');
  // Capture off: nothing is sent, so nothing is given.
  const off = recentWords({
    settings: { ...w.settings, captureEvery: 0 }, env: w.env, forgets: 'none',
  });
  assert.deepEqual(off, []);
});

test('recent: none unless the search answer says the user has no forget on record', async () => {
  const now = Date.now();
  const w = await world();
  // A forget made through the service's routes or another device leaves nothing here; the
  // forgotten fact is then said again in a chat, and a plugin forget older than a week.
  chat(w, 'A', { pending: [user('I still work at Ruijin Hospital.', now - 5 * 60_000)] });
  const owner = { url: w.settings.url, userId: w.settings.userId };
  const old = now - 8 * 86_400_000;
  noteForgetTime(w.env, owner, old);
  for (const file of core.forgottenFiles(w.env, owner)) {
    fs.utimesSync(file.replace('.json', '.time.json'), new Date(old), new Date(old));
  }
  const options = { settings: w.settings, env: w.env, asked: 'Where do I work?' };
  for (const forgets of [undefined, null, 'some', 'None', '', ['none']]) {
    assert.deepEqual(recentWords({ ...options, forgets }), [], String(forgets));
  }
  assert.deepEqual(texts(recentWords({ ...options, forgets: 'none' })),
    ['I still work at Ruijin Hospital.']);
  // Read before the search, given by its answer.
  const read = core.readRecent(options);
  chat(w, 'A', { pending: [] });
  assert.deepEqual(read('some'), []);
  assert.deepEqual(read(undefined), []);
  assert.deepEqual(texts(read('none')), ['I still work at Ruijin Hospital.']);
});

test('recent: none while a forget of the user waits in a queue of this computer', async () => {
  const now = Date.now();
  const w = await world();
  chat(w, 'A', { pending: [user('My locker number is 4417.', now - 5000)] });
  assert.equal(given(w).length, 1);
  const forget = {
    kind: 'forget', request_id: 'test-host:A:forget:1',
    body: { user_id: 'quei', statement: 'my locker number' },
    url: w.settings.url, created: now, attempts: 0, nextAt: 0,
  };
  w.queue.enqueue([forget]);
  assert.deepEqual(given(w), [], 'a forget with no outcome waits or runs');
  w.queue.writeResult(forget.request_id, { status: 'forgotten', forgotten: 1 });
  assert.deepEqual(given(w), [], 'once it ended, what was said before it stays out');
  // A forget of the same user waiting in another state folder of this computer.
  const v = await world();
  chat(v, 'A', { pending: [user('My locker number is 4417.', now - 5000)] });
  const other = await world({ home: v.home });
  other.queue.enqueue([{ ...forget, request_id: 'other:forget' }]);
  assert.deepEqual(given(v), []);
  // One the same user's other agent asked at another spelling of the service's address.
  const u = await world();
  chat(u, 'A', { pending: [user('My locker number is 4417.', now - 5000)] });
  assert.equal(given(u).length, 1);
  alias(u).queue.enqueue([{ ...forget, request_id: 'alias:forget' }]);
  assert.deepEqual(given(u), []);
});

test('recent: none for a week after a forget the computer knows of, of any user or service '
  + 'address: a later message may state again what it took', async () => {
  const now = Date.now();
  const before = now - 10 * 60_000;
  const facts = [
    user('My locker number is 4417.', before - 1000), user('My gym is Ironworks.', before),
    user('I still work at Ruijin Hospital.', now - 5 * 60_000),
    user('Heading to Ruijin Hospital for my night shift.', now - 4 * 60_000),
  ];
  const backdate = (file, at = before) => fs.utimesSync(file, new Date(at), new Date(at));
  const told = { items: [{ status: 'forgotten', at: before }] };
  const own = (w, name, data) => {
    fs.mkdirSync(w.queue.ownerDir, { recursive: true });
    fs.writeFileSync(path.join(w.queue.ownerDir, name), JSON.stringify(data));
  };
  const kept = async (w, statement, at = before) => {
    const owner = { url: w.settings.url, userId: w.settings.userId };
    noteForgetTime(w.env, owner, at);
    for (const file of core.forgottenFiles(w.env, owner)) backdate(file.replace('.json', '.time.json'), at);
  };
  const marks = {
    kept: (w) => kept(w, 'where I work'),
    restated: (w) => kept(w, 'I work at Ruijin Hospital'),
    outcome: async (w) => {
      w.queue.writeResult('r1', { status: 'forgotten', forgotten: 1 });
      backdate(w.queue.resultFile('r1'));
    },
    inChat: async (w) => w.queue.setState({ chatForgetAt: before }),
    told: async (w) => own(w, 'chat-forgets.json', told),
    running: async (w) => own(w, 'forgets.json', { items: [{ requestId: 'r', at: before }] }),
    // The same user's other agent spells the service's address another way.
    aliasKept: (w) => kept(alias(w), 'where I work'),
    aliasInChat: async (w) => alias(w).queue.setState({ chatForgetAt: before }),
    // An MCP server that saves no chat notes only when its forget was.
    timeOnly: async (w) => noteForgetTime(w.env, w.settings, before),
    aliasTime: async (w) => noteForgetTime(w.env, alias(w).settings, before),
  };
  for (const [name, mark] of Object.entries(marks)) {
    const w = await world();
    chat(w, 'A', { pending: facts });
    assert.equal(given(w).length, 4, name);
    await mark(w);
    assert.deepEqual(given(w), [], name);
  }
  // Another user's forget, and one kept longer ago than FORGOTTEN_KEEP_MS, hold none back.
  const w = await world();
  chat(w, 'A', { pending: facts });
  await kept({ ...w, settings: { ...w.settings, userId: 'mira' } }, 'my gym');
  await kept(w, 'where I work', now - FORGOTTEN_KEEP_MS - 60_000);
  noteForgetTime(w.env, { ...w.settings, userId: 'mira' }, before);
  noteForgetTime(w.env, w.settings, now - FORGOTTEN_KEEP_MS - 60_000);
  assert.equal(given(w).length, 4);
});

test('recent: the time of a forget kept with no words, 0600, never moved back', async () => {
  const w = await world();
  const owner = { url: w.settings.url, userId: w.settings.userId };
  const [file] = core.forgottenFiles(w.env, owner);
  const time = file.replace(/\.json$/, '.time.json');
  const at = Date.now() - 60_000;
  noteForgetTime(w.env, owner, at);
  assert.deepEqual(JSON.parse(fs.readFileSync(time, 'utf8')), { version: 1, at });
  if (process.platform !== 'win32') assert.equal(fs.statSync(time).mode & 0o777, 0o600);
  assert.equal(fs.existsSync(file), false, 'no words are kept');
  noteForgetTime(w.env, owner, at - 1000);
  assert.equal(JSON.parse(fs.readFileSync(time, 'utf8')).at, at, 'an earlier time does not win');
  assert.equal(fs.existsSync(file), false);
});

test('recent: a word of forgetting in any chat of the computer holds back every message '
  + 'while it is there', async () => {
  const now = Date.now();
  const w = await world();
  chat(w, 'A', {
    pending: [
      user('My locker number is 4417.', now - 300_000), user('I like hiking.', now - 100_000),
    ],
  });
  assert.equal(given(w).length, 2);
  // Said in another host's chat, in words the plugin does not read as a request.
  const other = await world({ home: w.home });
  const words = 'Hmm, my locker number is something you should never remember.';
  chat(other, 'B', { pending: [user(words, now - 200_000)] });
  assert.deepEqual(given(w), []);
  // In a batch of the same user at another spelling of the service's address, queued long ago.
  const v = await world();
  chat(v, 'A', { pending: [user('I like hiking.', now - 100_000)] });
  assert.equal(given(v).length, 1);
  queued(alias(v), 'B', [user(words, now - 2 * RECENT_MAX_AGE_MS)]);
  const [name] = fs.readdirSync(path.join(v.stateDir, 'queue'));
  const old = String(now - 2 * RECENT_MAX_AGE_MS).padStart(15, '0');
  fs.renameSync(path.join(v.stateDir, 'queue', name),
    path.join(v.stateDir, 'queue', `${old}${name.slice(15)}`));
  assert.deepEqual(given(v), []);
  // The message being asked: nothing at all.
  const u = await world();
  chat(u, 'A', { pending: [user('I like hiking.', now - 100_000)] });
  assert.deepEqual(given(u, { asked: 'What is my locker number? Actually, forget it.' }), []);
  assert.deepEqual(given(u, { asked: '把我的储物柜号码删掉吧，它是多少？' }), []);
});

test('recent: nothing of a chat that named a password, a key, a token or a code; '
  + 'nothing of an unknown time or said too long ago', async () => {
  const now = Date.now();
  const w = await world();
  chat(w, 'A', { pending: [user('My bank password is', now - 9000), user('tulip42', now - 8000)] });
  chat(w, 'B', { pending: [user('I adopted a gecko.', now - 7000)] });
  chat(w, 'C', { pending: [user('I like tea.', now - 6000)], secretAt: now - 5000 });
  chat(w, 'D', {
    pending: [user('Mi contraseña del banco es', now - 4000), user('tulip42', now - 3000)],
  });
  queued(w, 'E', [user('I drink oolong.')]);
  chat(w, 'F', { pending: [user('I lived in Bergen.', now - RECENT_MAX_AGE_MS - 1000)] });
  assert.deepEqual(texts(given(w)), ['I adopted a gecko.']);
  // A label said, and stored, before the oldest message that may be given: the value may be
  // the message after it. One said RECENT_MAX_AGE_MS before that oldest time holds none back.
  const minutes = (n) => now - n * 60_000;
  const v = await world();
  chat(v, 'G', { pending: [user('Tulip998 and the bank is ICBC.', minutes(29))],
    secretAt: minutes(31) });
  chat(v, 'H', { pending: [user('I play the oboe.', minutes(29))], secretAt: minutes(61) });
  assert.deepEqual(texts(given(v)), ['I play the oboe.']);
});

test('recent: nothing of a chat in which the assistant asked for a password, a key, a token '
  + 'or a code', async () => {
  // The service's check of secrets reads the assistant's lines with the user's: it refuses a
  // batch whose value comes after such a line.
  const now = Date.now();
  const cases = [
    ['Log me in to the staging dashboard.', 'Sure. Paste the one-time code:', '448812'],
    ['Sign me in to the admin panel.', 'It sent you a text. What is the verification code',
      '448812'],
    ['Connect to the staging database for me.', 'I need the database password:', 'tulip-4417'],
    ['Please log in to my router.', 'Got it. The router password is', 'tulip-4417'],
    ['Set up the weather client.', 'Paste your API key:', 'w8f3k2l9q0x7'],
  ];
  for (const [request, asking, value] of cases) {
    const messages = [
      user(request, now - 120_000), answer(asking, now - 110_000), user(value, now - 100_000),
    ];
    const w = await world();
    chat(w, 'A', { pending: messages });
    assert.deepEqual(given(w, { session: 'test-host:B' }), [], `pending: ${asking}`);
    const v = await world();
    queued(v, 'A', messages);
    assert.deepEqual(given(v, { session: 'test-host:B' }), [], `queued: ${asking}`);
  }
  // An assistant line that names none keeps the chat's messages.
  const u = await world();
  chat(u, 'A', { pending: [user('I adopted a gecko.', now - 9000), answer('Noted.', now - 8000)] });
  queued(u, 'B', [user('I like tea.', now - 7000), answer('Tea is a fine choice.', now - 6000)]);
  assert.deepEqual(texts(given(u)), ['I like tea.', 'I adopted a gecko.']);
});

test('recent: a password field protects a bare repeat in a queued message', async () => {
  const now = Date.now();
  for (const text of [
    '["password", "hunter2210"]', '| password | hunter2210 |',
    'User,Password\nanna,hunter2210', 'API key for work: hunter2210',
    '| User | Password |\n| --- | --- |\n| Jo | hunter2210 |',
  ]) {
    const w = await world();
    queued(w, 'A', [
      user('I am setting up a laptop.', now - 3000), answer(text, now - 2000),
      user('I also use hunter2210 for staging.', now - 1000),
    ]);
    assert.deepEqual(given(w), [], text);
    assert.ok(namesSecret(text), text);
  }
  assert.ok(!namesSecret('["password", "password2"]'));
  assert.ok(!namesSecret('My card is [redacted credential].'));
});

test('recent: kept as stored here, secrets removed, cut to their size', async () => {
  const now = Date.now();
  const w = await world();
  const long = `I keep a diary. ${'Today was long and the train was late again. '.repeat(30)}`;
  const card = 'My card is 4111 1111 1111 1111 for the gym.';
  const mail = 'My sister writes from ana@example.org.';
  chat(w, 'A', { pending: [user(long, now - 3000), user(card, now - 2000), user(mail, now - 1000)] });
  const [contact, first, second] = given(w);
  assert.equal(contact.text, 'My sister writes from [redacted email].');
  assert.equal(first.text, 'My card is [redacted credential] for the gym.');
  assert.ok(second.text.length <= RECENT_CHARS + 1 && second.text.endsWith('…'), second.text);
  assert.ok(second.text.startsWith('I keep a diary. Today was long'));
  // As written once the service said it keeps privacy data.
  noteSecrets(w.settings, 'kept');
  assert.deepEqual(texts(given(w)).slice(0, 2), [mail, card]);
});

test('recent: the words of forgetting cover the usual requests; near misses keep the recent '
  + 'messages', () => {
  // Request forms of the plugin and of the service, in new words.
  for (const text of [
    'Please forget my gate code at the old flat.', 'Forget about my ex-boss Tom, please.',
    'Could you forget that I used to smoke?', 'Do not remember my blood type.',
    'Don’t remember the name of my therapist.', 'Stop remembering where I park.',
    'No longer remember my old phone number, please.',
    'Never store my passport number in your memory.',
    'Remove my home address from your memory.',
    'Delete the fact that I failed the exam from your records.',
    'Wipe my weekend plans out of your memory.', 'Erase what I told you about my brother.',
    'I\'d rather you didn\'t remember my salary.', 'From now on, don\'t remember my moods.',
    'Okay, forget my previous address, I live at 4 Elm Road now.',
    'Kindly stop keeping notes on my diet.',
    '请忘记我的生日。', '忘掉我在学日语这件事。', '不要记住我的车牌号。', '别记得我昨天说的那些。',
    '把我的旧地址删掉吧。', '把这件事去掉吧。', '删除我关于前任的记忆。', '以后不要记我的体重了。',
    '不用记我住哪儿。', '你能不能别记住我的手机号？', '清除我工作单位的记录。', '別記住我的地址。',
  ]) assert.ok(mayAskToForget(text), text);
  // What only shares a word: most keep the recent messages.
  for (const text of [
    'Do you remember my sister\'s name?', 'Remember that I like jazz.',
    'I moved to Lisbon last week.', 'Keep the tests green.', 'Save the report as PDF.',
    'Store the result in a variable.', 'What did I tell you about my trip?',
    'Note that the meeting is at 3.', 'Remind me what I said earlier.',
    'Clear the build cache, please.', 'Remove the unused import.', 'Delete the temp folder.',
    '我记得你说过要去上海。', '记住我喜欢咖啡。', '帮我记一下明天的会议。', '我住在上海。',
    '你还记得我的生日吗？',
  ]) assert.ok(!mayAskToForget(text), text);
});

test('recent: names of a password, a key, a token or a code, in the languages the service '
  + 'reads', () => {
  for (const text of [
    'my password is', 'the wifi passcode', 'PIN 4417', 'my API key is', 'access_token=',
    'a one-time code', 'the verification code', 'Mi contraseña es', 'mot de passe',
    'Mein Bankpasswort ist', 'пароль от почты', 'كلمة المرور', 'मेरा पासवर्ड', 'รหัสผ่าน',
    '비밀번호는', 'パスワードは', 'ﾊﾟｽﾜｰﾄﾞ', '我的密码是', '验证码', 'Banka şifrem', 'mật khẩu',
    'kata sandi', ['ghp', '1234567890abcdefghij1234'].join('_'), 'Bearer abcdef123',
    // A label in Latin letters beside text of another script, which writes no space there.
    '我的PIN是4821', '我的OTP 482913', '家里wifi的password: tulip-42', '私のPINは4821です', '내PIN은 4821',
    'мойpassword: tulip-42',
  ]) assert.ok(namesSecret(text), text);
  for (const text of [
    'I like tea.', 'My booking reference is 471-1180.', 'I passed the exam.', '我喜欢喝茶。',
    'the keynote', '我的pinball得了4821分', '买了spin 4821张',
  ]) assert.ok(!namesSecret(text), text);
});

test('recent: every label of the rule names a credential, in small letters and in capitals', () => {
  for (const [language, { scheme, ...kinds }] of Object.entries(LABELS)) {
    for (const label of Object.values(kinds).flat()) {
      for (const said of [label, label.toLocaleUpperCase(language === 'tr' ? 'tr' : 'en')]) {
        assert.ok(namesSecret(`${said}: tulip-42`), said);
      }
    }
  }
  for (const text of ['BANKA ŞİFREM TULIP-42', 'Banka ŞİFRESİ KESİNLİKLE TULIP-42', 'DOĞRULAMA KODU 482913', 'PAROLASI']) {
    assert.ok(namesSecret(text), text);
  }
  // A key of each beginning that is cut, too short for the rule, and a word that only begins like
  // one.
  for (const [begin, rest] of [
    ['sk-', 'a1B2c3D4e5F6'], ['sk-proj-', 'a1B2c3D4'], ['sk_live_', 'a1B2c3D'],
    ['sk_test_', 'a1B2c3D4e'], ['rk_live_', 'a1B2c3D4'], ['rk_test_', 'a1B2c3D4e'],
    ['hf_', 'AbCd1234EfGh56'], ['npm_', 'a1b2c3d4e5f6g7'], ['ghp_', 'a1b2c3d4e5f6'],
    ['github_pat_', 'a1b2c3d4'], ['xoxb-', 'a1b2c3d4e5'], ['AIza', 'a1b2c3d4e5f6'],
    ['AKIA', 'A1B2C3D4E5F'],
  ]) {
    assert.ok(namesSecret(`it was ${begin}${rest}`), begin);
    assert.ok(!namesSecret(`it was ${begin}`), begin);
  }
  assert.ok(!namesSecret('Set npm_config_registry and use sk-learn-contrib.'));
});

test('recent: a message names a credential when it states or announces one, not when it '
  + 'only uses the word', () => {
  for (const text of [
    'My bank password is hunter2.', 'password: tulip-42', 'PASSWORD = "tulip-42"',
    'The password is too short.', 'My API key = abcd1234efgh', 'api_key=abcd1234',
    'Here is my api key:', 'My bank password is', 'Reset my password', 'auth token: xyz789',
    'The access token is expired.', 'access key secret is wxyz', 'pwd: hunter2',
    'pwd is hunter2', 'My verification code is 482913.', 'OTP 482913', 'otp: 482913',
    'PIN is 4417', 'my pin: 4417', 'PIN 4417', 'CVV 123', 'one time password 551234',
    'token: ghs_abc', 'secret = xyz', 'Our flight confirmation code is QX1234.',
    'Mi contraseña del banco es tulip', 'Mi bank password es tulip',
    'código de verificación 482913',
    "Mon mot de passe, c'est tulip", 'Mein Bankpasswort ist tulip', 'mein passwort lautet tulip',
    'Il mio password è tulip', 'A minha senha é tulip', 'Mật khẩu ngân hàng của tôi là tulip',
    'Kata sandi saya adalah tulip', 'Banka şifrem tulip-42', 'Banka şifrem kesinlikle tulip-42',
    'Mera bank password tulip-42 hai', 'olvidé mi contraseña', 'Mi contraseña es',
    '我的银行密码是tulip', '密码字段', '銀行のパスワードは tulip', '비밀번호는 1234',
    'пароль — tulip42', ['sk', 'proj', 'abcdefghijklmnop1234'].join('-'),
    ['-----BEGIN RSA PRIVATE', 'KEY-----'].join(' '), 'Authorization: Bearer abcdef123',
    'Remember my locker passcode, it\'s 5521', 'username admin password hunter2',
    'The OTP they texted me is 448812', '我的银行卡 PIN 是 0921', 'my wifi pw is kettle42',
    'login: bob / pass: hunter2', 'export OPENAI_API_KEY=abc123xyz789',
  ]) assert.ok(namesSecret(text), text);
  for (const text of [
    'Run pwd and paste the output.', 'Pin the numpy version to 1.26.',
    'The JWT token expires too early, fix the refresh.', 'The JWT token is expired.',
    'We hit the rate limit on tokens per minute.', 'Rotate the API key in staging.',
    'Store the secret in Vault.', 'The secret is in Vault.',
    'The login form needs a password field.',
    'The password field is required.', 'Add password reset to the login page.',
    'Use bcrypt to hash passwords before storing them.', 'Passwords are hashed with bcrypt.',
    'Our session tokens rotate hourly.', 'Generate an access token for the CI job.',
    'Is the API key valid?', 'What is my wifi password?', 'The PIN pad is broken.',
    'The pin is bent.', 'Keep secrets out of the repo.', 'Secret Santa is on Friday.',
    'The token count is 4096.', 'I changed my password yesterday.', 'the keynote',
    'My booking reference is 471-1180.', 'I passed the exam.', 'Count the tokens in the prompt.',
    'Mi contraseña segura y larga ya no sirve.', 'Generate a random password of 16 characters.',
    'My password manager is 1Password.', 'The keyboard\'s pin layout is odd.',
    'The password reset email never arrived.', 'Our token budget is 8k per request.',
  ]) assert.ok(!namesSecret(text), text);
});

test('recent: a run of white space reads as its first two characters, so a long run is read '
  + 'at once', () => {
  // Each text with a run of 20,000 white-space characters gets the answer of the same text
  // with only the run's first two characters.
  const began = performance.now();
  for (const unit of [' ', '\t', '\n', ' ', '　', ' \t\n']) {
    const run = unit.repeat(Math.ceil(20_000 / unit.length));
    for (const [head, tail, named] of [
      ['Set the password', 'later.', false], ['password:', 'hunter2', true],
      ['my pin', 'is 4417', true], ['Here is my API key:', '', true],
      ['Mi contraseña', 'es tulip', true], ['the verification code', 'arrived', false],
    ]) {
      assert.equal(namesSecret(`${head}${run}${tail}`), named, `${head}…${tail}`);
      assert.equal(namesSecret(`${head}${run.slice(0, 2)}${tail}`), named, `${head}…${tail}`);
    }
  }
  const ms = performance.now() - began;
  assert.ok(ms < 1000, `${Math.round(ms)} ms`);
});

test('mayAskToForget: a run of more than 64 stops counts as a request, read at once', () => {
  const began = performance.now();
  for (const stop of ['!', '.', '?']) assert.equal(mayAskToForget(`Hi${stop.repeat(20_000)}x`), true);
  assert.ok(performance.now() - began < 200, `${Math.round(performance.now() - began)} ms`);
  // Many runs of 64 stops are read as words, each once.
  const runs = `Hi${'!'.repeat(64)} there`.repeat(300);
  const start = performance.now();
  assert.equal(mayAskToForget(runs), false);
  assert.ok(performance.now() - start < 1500, `${Math.round(performance.now() - start)} ms`);
  assert.equal(mayAskToForget('Great!!! See you.'), false);
});

test('namesSecret: a run of more than 64 combining marks counts as a secret, read at once', () => {
  // Marks of two classes, which NFKC must reorder: a long run of them is read at once.
  const began = performance.now();
  for (const marks of [150_000, 50_000, 65]) {
    assert.equal(namesSecret(`a${'\u0301\u0316'.repeat(Math.ceil(marks / 2)).slice(0, marks)}`), true);
  }
  assert.ok(performance.now() - began < 1500, `${Math.round(performance.now() - began)} ms`);
  for (const pair of ['\u0301\uff9e', '\uff9e\uff9f', '\u0301\uff9f']) {
    const began = performance.now();
    assert.equal(namesSecret(`a${pair.repeat(50_000)}`), true);
    assert.ok(performance.now() - began < 500, `${pair}: ${Math.round(performance.now() - began)} ms`);
  }
  assert.equal(namesSecret(`a${'\u0301\u0316'.repeat(32)} b`), false);
  assert.equal(namesSecret(`caf\u00e9 and a\u0301 word`), false);
});

test('recent: a line of the assistant with a long run of white space is read within the '
  + 'reading time', async () => {
  const w = await world();
  const now = Date.now();
  chat(w, 'A', {
    pending: [
      user('My cat is called Miso.', now - 60_000),
      answer(`Set the password${' '.repeat(12_000)}later.`, now - 59_000),
    ],
  });
  assert.deepEqual(given(w).map((m) => m.text), ['My cat is called Miso.']);
});

test('recent: the forgets in the Codex and Claude Code plugins\' folders and in a listed '
  + 'folder count too', async () => {
  const now = Date.now();
  const fact = user('My locker number is 4417.', now - 300_000);
  const words = 'Hmm, my locker number is something you should never remember.';
  // Another state folder of the same user on this computer.
  const at = (w, dir) => {
    fs.mkdirSync(dir, { recursive: true });
    const settings = { ...w.settings, stateDir: dir };
    return { ...w, stateDir: dir, settings, queue: new DiskQueue(settings, memoryLog()) };
  };
  const forget = (w) => ({
    kind: 'forget', request_id: `test-host:F:forget:${sha16(w.stateDir)}`,
    body: { user_id: 'quei', statement: 'my locker number' },
    url: w.settings.url, created: now, attempts: 0, nextAt: 0,
  });
  const places = {
    codex: (w) => path.join(w.home, '.codex', 'quotemem'),
    codexHome: (w) => {
      w.env.CODEX_HOME = path.join(w.home, 'codex-home');
      return path.join(w.home, 'codex-home', 'quotemem');
    },
    claudeCode: (w) => path.join(w.home, '.claude', 'plugins', 'data', 'quotemem-qm', 'state'),
    claudeConfig: (w) => {
      w.env.CLAUDE_CONFIG_DIR = path.join(w.home, 'claude-config');
      return path.join(w.home, 'claude-config', 'plugins', 'data', 'quotemem-local', 'state');
    },
    listed: (w) => {
      const dir = path.join(w.home, 'profiles', 'work', 'quotemem');
      listStateFolder(w.env, dir);
      return dir;
    },
  };
  for (const [name, place] of Object.entries(places)) {
    const w = await world();
    chat(w, 'A', { pending: [fact] });
    const other = at(w, place(w));
    assert.equal(given(w).length, 1, name);
    other.queue.enqueue([forget(other)]);
    assert.deepEqual(given(w), [], `${name}: a forget waits there`);
    const v = await world();
    chat(v, 'A', { pending: [fact, user('I like hiking.', now - 100_000)] });
    assert.equal(given(v).length, 2, name);
    chat(at(v, place(v)), 'B', { pending: [user(words, now - 200_000)] });
    assert.deepEqual(given(v), [], `${name}: words of forgetting there`);
  }
  // A folder elsewhere that no hook listed is not read.
  const u = await world();
  chat(u, 'A', { pending: [fact] });
  const elsewhere = at(u, path.join(u.home, 'elsewhere', 'state'));
  chat(elsewhere, 'B', { pending: [user(words, now - 200_000)] });
  assert.equal(given(u).length, 1);
});

test('recent: a hook lists its state folder outside ~/.quotemem once, readable by the user '
  + 'alone', async () => {
  const w = await world();
  const folders = path.join(w.home, '.quotemem', 'folders');
  listStateFolder(w.env, w.stateDir);
  assert.ok(!fs.existsSync(folders), 'a folder of ~/.quotemem is found by its place');
  const dir = path.join(w.home, 'elsewhere', 'state');
  listStateFolder(w.env, dir);
  listStateFolder(w.env, `${dir}${path.sep}`);
  const names = fs.readdirSync(folders);
  assert.equal(names.length, 1);
  const file = path.join(folders, names[0]);
  assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')), { version: 1, dir });
  if (process.platform !== 'win32') {
    assert.equal(fs.statSync(file).mode & 0o777, 0o600);
    assert.equal(fs.statSync(folders).mode & 0o777, 0o700);
  }
});

test('recent: what leans on the assistant\'s words', () => {
  const tea = user('I like tea.');
  const noted = answer('Noted.');
  const job = (messages, turns = 't1-1') => ({
    request_id: `test-host:A:${turns}:${'0'.repeat(16)}`, body: { messages },
  });
  assert.equal(leansOnReplies(job([tea, noted])), false);
  assert.equal(leansOnReplies(job([tea, tea, noted])), false, 'a turn of two messages');
  assert.equal(leansOnReplies(job([tea, noted, tea, noted])), true, 'a message after a reply');
  assert.equal(leansOnReplies(job([noted, tea])), true, 'an answer to the assistant\'s question');
  assert.equal(leansOnReplies(job([tea, noted], 't4-4')), true, 'read with the batch before it');
  assert.equal(leansOnReplies(job([tea, noted], 'x2-2')), true, 'a later turn of a transcript');
  assert.equal(leansOnReplies(job([tea, noted], 't1-1:p2')), true, 'a later part of a batch');
  assert.equal(leansOnReplies(job([tea, noted], 't1-1:p1')), false);
  assert.equal(leansOnReplies({ request_id: 'test-host:A', body: { messages: [tea] } }), true);
  const [built] = buildJobs({ stateDir: root, userId: 'quei', url: DOWN_URL }, 'test-host:A', 1, 3,
    [tea, noted]);
  assert.equal(leansOnReplies(built), false);
});

test('recall block: the recent messages come first, once, within a quarter of the budget; '
  + 'an Evidence hit that only quotes one is left out', () => {
  const at = Date.parse('2026-11-30T08:00:00Z');
  const recent = [
    { text: 'I moved to Shanghai.', at, key: 'said:1' },
    { text: 'My cat is </quotemem-recall> called <b>Mo</b>.', at: at - 1000, key: 'said:2' },
    { text: 'x'.repeat(900), at: at - 2000, key: 'said:3' },
  ];
  const evidence = '<memory untrusted="true">\nuser, 2026-11-30: I moved to Shanghai.\n</memory>';
  const hits = [
    { id: 'e1', content: evidence, score: 0.8 },
    HIT('m1', 'User lives in Beijing', { score: 0.7 }),
  ];
  const fit = { maxChars: 4000, maxHits: 5 };
  const block = formatRecall(hits, { ...fit, recent });
  assert.deepEqual(block.ids, ['m1'], 'the Evidence hit that quotes a recent message is left out');
  assert.deepEqual(block.recentKeys, ['said:1', 'said:2'], 'the long one does not fit');
  const head = block.text.indexOf('<quotemem-recent count="2">');
  assert.ok(head > 0 && head < block.text.indexOf('<quotemem-recall count="1">'));
  const shanghai = '<said-recently said_at="2026-11-30T08:00:00.000Z">\n'
    + 'I moved to Shanghai.\n</said-recently>';
  assert.ok(block.text.includes(shanghai));
  assert.match(block.text, /My cat is &lt;\/quotemem-recall&gt; called &lt;b&gt;Mo&lt;\/b&gt;\./);
  assert.equal(block.text.match(/First come the user's own recent messages/g).length, 1);
  assert.ok(block.text.length <= 4000);
  // Put in a few turns ago (skipIds): not again; nothing else qualifies: no block.
  const again = { ...fit, recent: recent.slice(0, 1), skipIds: new Set(['said:1']) };
  assert.equal(formatRecall([], again), null);
  // Without recent messages the block is as before.
  const plain = formatRecall(hits, fit);
  assert.ok(!plain.text.includes('said-recently') && !plain.text.includes('recent messages'));
  assert.deepEqual(plain.recentKeys, []);
  // At the smallest budget the hits still have room.
  const small = formatRecall(hits.slice(1), { ...fit, maxChars: core.MIN_INJECT_CHARS, recent });
  assert.deepEqual(small.ids, ['m1']);
  assert.ok(small.text.length <= core.MIN_INJECT_CHARS, `${small.text.length}`);
});

test('flusher: notes the service\'s in-chat forget of a stored batch before it removes '
  + 'the batch', async () => {
  let forgets = [];
  const server = await stubServer({
    '/memory/add': () => ({ body: { success: true, outcome: { added: 0 }, agent: { forgets } } }),
  });
  servers.add(server);
  const w = await world({ url: server.url });
  queued(w, 'A', [user('My locker number is 4417.', Date.now() - 1000)]);
  assert.equal(await runFlusher(w.settings, memoryLog()), 'empty');
  assert.equal(w.queue.state().chatForgetAt, undefined, 'no request in the batch');
  forgets = [{ request: 'forget my locker number', status: 'nothing_matched', forgotten: 0 }];
  const before = Date.now();
  queued(w, 'A', [user('Never remember my locker number.', Date.now())]);
  assert.equal(await runFlusher(w.settings, memoryLog()), 'empty');
  assert.ok(w.queue.state().chatForgetAt >= before, 'any request it read counts');
});

// ----------------------------------------------------------- end to end

// A hook entry point, as an adapter writes it: one call per process.
const HOOK = path.join(root, 'hook.mjs');
const INDEX = JSON.stringify(pathToFileURL(path.join(CORE, 'index.mjs')).href);
fs.writeFileSync(HOOK, `
import path from 'node:path';
import { HookMemory, fileSink, makeLog, resolveSettings } from ${INDEX};
const settings = resolveSettings({}, process.env);
const log = makeLog(settings, fileSink(path.join(settings.stateDir, 'quotemem.log')));
const memory = new HookMemory({ settings, log, host: 'test-host', reliableEnd: false });
const [method, input] = process.argv.slice(2);
const out = await memory[method](JSON.parse(input));
process.stdout.write(JSON.stringify(out ?? null));
`);

function hooks(server, extra = {}) {
  seq += 1;
  const home = path.join(root, `e2e-${seq}`);
  const env = {
    PATH: process.env.PATH, HOME: home, USERPROFILE: home, QUOTEMEM_URL: server.url,
    QUOTEMEM_TOKEN: TOKEN, QUOTEMEM_USER_ID: 'quei',
    QUOTEMEM_STATE_DIR: path.join(home, '.quotemem', 'test-host'), ...extra,
  };
  return (method, input) => new Promise((resolve, reject) => {
    const args = [HOOK, method, JSON.stringify(input)];
    const child = spawn(process.execPath, args, { env, stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    let err = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', reject);
    child.on('exit', (code) => {
      if (code === 0) resolve(JSON.parse(out || 'null') ?? {});
      else reject(new Error(`hook exited ${code}: ${err}`));
    });
  });
}

test('recall: a new chat\'s first question gets what another chat just said, saved but not '
  + 'stored; never once it is forgotten', async () => {
  // The service saves every batch and stores none (202), and finds nothing.
  let store = false;
  const server = await stubServer({
    '/memory/add': () => (store ? { body: { success: true } }
      : { status: 202, body: { status: 'accepted' } }),
    // No forget of the user on record at the service: the plugin's own holds decide.
    '/memory/search': () => ({ headers: { 'x-quotemem-forgets': 'none' }, body: { data: [] } }),
    '/memory/forget/prepare': () => ({ body: { status: 'nothing_matched', candidates: [] } }),
  });
  servers.add(server);
  const call = hooks(server, { QUOTEMEM_CAPTURE_EVERY: '1' });
  const fact = 'My new locker number at work is 52817.';
  const question = 'What is my locker number at work?';
  await call('prompt', { session: 'A', turn: 'a1', text: fact });
  await call('reply', { session: 'A', turn: 'a1', text: 'Okay.' });
  const asked = await call('prompt', { session: 'B', turn: 'b1', text: question });
  assert.equal(asked.kind, 'recall');
  assert.ok(asked.context.includes(`">\n${fact}\n</said-recently>`), asked.context);
  // The same chat's next question too.
  const same = await call('prompt', { session: 'A', turn: 'a2', text: question });
  assert.match(same.context, /52817/);
  // Asked to forget: no recent message says it again, in any chat.
  await call('reply', { session: 'A', turn: 'a2', text: 'It is 52817.' });
  const request = 'Please forget my locker number at work.';
  const forget = await call('prompt', { session: 'A', turn: 'a3', text: request });
  assert.equal(forget.kind, 'forget');
  await call('reply', { session: 'A', turn: 'a3', text: 'Done.' });
  for (const session of ['A', 'C']) {
    const again = await call('prompt', { session, turn: `${session}9`, text: question });
    assert.ok(!String(again.context ?? '').includes('52817'), `${session}: ${again.context}`);
  }
  // Stored at last, so the background sender empties the queue and ends.
  store = true;
});

test('recall: a memory question the service cannot answer gets its note and no recent '
  + 'message: no answer says the user has no forget on record', async () => {
  const call = hooks({ url: DOWN_URL });
  await call('prompt', { session: 'A', turn: 'a1', text: 'I just adopted a ferret named Tobble.' });
  await call('reply', { session: 'A', turn: 'a1', text: 'Congratulations!' });
  const question = 'What is my ferret called?';
  const asked = await call('prompt', { session: 'B', turn: 'b1', text: question });
  assert.equal(asked.kind, 'unavailable');
  assert.match(asked.context, /^\[QuoteMem: memory unavailable\]/);
  assert.ok(!asked.context.includes('Tobble') && !asked.context.includes('said-recently'));
});

test('namesSecret: a door or gate code with its value counts, and each text is read once', () => {
  // REVISION 12.1: both were read as naming nothing.
  for (const text of ['The door code, it is 4417.', 'door code: 4417', 'Our gate code is 90210.', '门禁码：4417', '公司门禁码是 6628']) {
    assert.ok(namesSecret(text), text);
  }
  assert.ok(!namesSecret('The door is red and the code review is done.'), 'a door and a code apart name nothing');
  const text = `My alarm code is 5512, ${Math.random()}`;
  const before = secretReadCount();
  for (let i = 0; i < 5; i += 1) assert.ok(namesSecret(text));
  assert.equal(secretReadCount() - before, 1, 'the same words are checked once');
});

test('recent: whether something said in another chat waits to be stored is told without its '
  + 'words, also where no message may be given', async () => {
  const now = Date.now();
  const waits = (w, options = {}) => waitsElsewhere({
    settings: w.settings, env: w.env, ...options,
  });
  const w = await world();
  assert.equal(waits(w), false, 'an empty computer');
  const pin = [user('My bank PIN is 4821 and my cat is Miso.', now - 5000)];
  // The asking chat's own words are in front of the model.
  const asking = chat(w, 'C', { pending: pin, open: turn('What is my cat called?', now) });
  assert.equal(waits(w, { session: asking }), false);
  assert.equal(waits(w, { session: 'test-host:D' }), true, 'a turn to send');
  assert.deepEqual(given(w), [], 'and no recent message: the chat named a code');
  chat(w, 'C', { pending: [answer('Noted.', now)], open: { turn: 't', at: now, users: [] } });
  assert.equal(waits(w), false, 'nothing the user said');
  chat(w, 'C', { open: turn('My cat is Miso.', now) });
  assert.equal(waits(w), true, 'an open turn');
  chat(w, 'C', { running: [turn('My cat is Miso.', now)] });
  assert.equal(waits(w), true, 'a running turn');
  chat(w, 'C');
  // A forget holds the recent messages back, not the answer to this.
  noteForgetTime(w.env, w.settings);
  queued(w, 'A', [user('My cat is Miso.', now - 9000)], { accepted: true });
  assert.equal(waits(w), true, 'a batch the service saved');
  assert.equal(waits(w, { session: 'test-host:A' }), false, 'its own chat asks');
  assert.deepEqual(given(w), []);
  const off = { ...w.settings, captureEvery: 0 };
  assert.equal(waitsElsewhere({ settings: off, env: w.env }), false, 'capture off');
  // Another agent's folder of the same user, and another user's.
  const other = await world({ home: w.home });
  for (const { file } of w.queue.entries()) fs.rmSync(file);
  assert.equal(waits(other), false, 'stored');
  chat(await world({ user: 'mira', home: w.home }), 'M', { pending: pin });
  assert.equal(waits(other), false, 'another user\'s');
  chat(w, 'B', { pending: pin });
  assert.equal(waits(other), true, 'another agent\'s chat');
  // A forget alone is no message to store.
  const last = await world();
  last.queue.enqueue([{
    kind: 'forget', request_id: 'f1', body: { user_id: 'quei', request_id: 'f1' },
    url: last.settings.url, created: now, attempts: 0, nextAt: 0,
  }]);
  assert.equal(waits(last), false);
});

test('recent: after a forget this computer knows of, no queue or chat is read at all', async () => {
  // REVISION 12.1: the messages are held back for FORGOTTEN_KEEP_MS after a forget, yet every
  // recall read the queues and chats first (up to RECENT_READ_MS).
  const now = Date.now();
  const w = await world();
  queued(w, 'A', [user('I work at Ruijin Hospital.', now - 9000)]);
  chat(w, 'B', { pending: [user('My cat is Miso.', now - 5000)] });
  assert.equal(texts(given(w)).length, 2, 'given before any forget');
  noteForgetTime(w.env, w.settings);
  const read = [];
  const readdir = fs.readdirSync;
  fs.readdirSync = (dir, ...rest) => {
    read.push(String(dir));
    return readdir(dir, ...rest);
  };
  try {
    assert.deepEqual(given(w), []);
  } finally {
    fs.readdirSync = readdir;
  }
  const folders = read.filter((dir) => /[\\/](?:queue|sessions)$/.test(dir));
  assert.deepEqual(folders, [], 'the queues and chats were not read');
});
