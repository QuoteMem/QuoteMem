#!/usr/bin/env node
// A service that keeps secrets (QUOTEMEM_PRIVACY_DATA=keep) says so on its
// answers; the plugins then stop redacting for that owner, say so on what they
// send, and mask a forgotten value in their own files. Without that answer
// they redact exactly as before. Fake secrets only.
//
//   node --test integrations/core/test/secrets.test.mjs
import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { CORE, stubServer, tempDir, testSettings } from './helpers.mjs';

const core = await import(pathToFileURL(path.join(CORE, 'index.mjs')).href);
const { forgetBody } = await import(pathToFileURL(path.join(CORE, 'forget.mjs')).href);
const { recallQuery } = await import(pathToFileURL(path.join(CORE, 'recall.mjs')).href);
const { sendAdd } = await import(pathToFileURL(path.join(CORE, 'send.mjs')).href);
const here = path.dirname(fileURLToPath(import.meta.url));
// Every string of the shared fixture is its UTF-8 bytes reversed, in base64, so a scanner that
// decodes base64 never reads a fake key as a real one.
const text64 = (value) => Buffer.from(value, 'base64').reverse().toString('utf8');
const FIXTURE = JSON.parse(fs.readFileSync(path.join(here, 'secret-forms.json'), 'utf8'));
const TOKEN_VALUE = `ghp_${'x0'.repeat(18)}`;
const SAID = `my password is hunter2210 and my token is ${TOKEN_VALUE}`;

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
  for (const { input, text, secretOnly, kinds } of FIXTURE.redact) {
    assert.deepEqual(core.redactText(text64(input)), { text: text64(text), secretOnly, kinds });
  }
});

test('without the answer every site redacts as before and sends no new header', async () => {
  const state = tempDir();
  const service = await stubServer({ '/memory/search': () => ({ body: { data: [] } }) });
  try {
    const settings = await testSettings(service.url, state);
    assert.deepEqual(core.redactFor(settings, SAID), core.redactText(SAID));
    const message = core.wireMessage(settings, 'user', SAID, null);
    assert.equal(message.content, core.redactText(SAID).text);
    assert.equal(recallQuery({ ...settings, recall: 'on' }, SAID), core.redactText(SAID).text);
    assert.equal(forgetBody(settings, 's', 't', SAID).statement, core.redactText(SAID).text);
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
    assert.equal(core.wireMessage(settings, 'user', SAID, null).content, core.redactText(SAID).text);
  } finally {
    await service.close();
  }
});

test('a service on another computer never turns redaction off', async () => {
  const state = tempDir();
  const settings = await testSettings('http://memory.example:28765', state);
  core.noteSecrets(settings, 'kept');
  assert.equal(core.keepsSecrets(settings), false);
  assert.deepEqual(core.redactFor(settings, SAID), core.redactText(SAID));
});

test('a forgotten value is masked in the owner\'s sessions and unsent queue items', async () => {
  const state = tempDir();
  const settings = await testSettings('http://127.0.0.1:9', state);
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
  assert.match(fs.readFileSync(session, 'utf8'), /\[REDACTED:credential\]/);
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

test('the windows of a forgotten value hash and mask as the service computes them', () => {
  const values = WINDOWS.values.map(text64);
  const fingerprints = values.map((value) => core.windowFingerprint(value)).sort();
  assert.deepEqual(fingerprints, WINDOWS.windows.windows.filter((window) => values.some((value) => [...value.normalize('NFC')].length === window.length)).map((window) => window.fp).sort());
  WINDOWS.texts.map(text64).forEach((text, index) => {
    assert.equal(core.maskWindows(text, WINDOWS.salt, WINDOWS.windows.windows), text64(WINDOWS.masked[index]), text);
  });
});

test('an Add answer\'s windows mask a forgotten value wherever it stands in the owner\'s files', async () => {
  const state = tempDir();
  const value = `Fake${'Zq9'.repeat(6)}!w`;
  let windows;
  const service = await stubServer({
    '/memory/add': () => ({ body: { success: true, agent: { forgets: [] }, forgotten_value_windows: windows } }),
  });
  try {
    const settings = await testSettings(service.url, state);
    kept(settings);
    const salt = core.valueSalt(settings);
    const digest = createHmac('sha256', Buffer.from(salt, 'hex')).update(value, 'utf8').digest('hex');
    windows = { v: 1, windows: [{ length: value.length, fp: core.windowFingerprint(value), digest }] };
    fs.mkdirSync(path.join(state, 'sessions'), { recursive: true });
    const session = path.join(state, 'sessions', 'a.json');
    fs.writeFileSync(session, JSON.stringify({ texts: [`<password>${value}</password>`, `https://u:${value}@h/x`, 'the shed code'] }));
    const sent = await sendAdd(settings, { body: { messages: [{ role: 'user', content: 'forget my password' }] }, request_id: 'r-1', secrets: 'kept' });
    assert.equal(sent.kind, 'stored');
    const after = fs.readFileSync(session, 'utf8');
    assert.ok(!after.includes(value));
    assert.match(after, /the shed code/);
    assert.match(after, /<password>\[REDACTED:credential\]<\/password>/);
  } finally {
    await service.close();
  }
});

test('an old answer without windows masks by digests alone, as before', () => {
  assert.equal(core.maskWindows('keep hunter2210', 'ab'.repeat(32), undefined), 'keep hunter2210');
  assert.equal(core.maskForgotten({ stateDir: tempDir() }, [], { v: 2, windows: [] }), 0);
});
