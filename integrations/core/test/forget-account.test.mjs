#!/usr/bin/env node
// What the service says of a forget (`account.message`) reaches the note given
// at once, as data, and no later note and no carried plan.
//
//   node --test integrations/core/test/forget-account.test.mjs
import assert from 'node:assert/strict';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { CORE } from './helpers.mjs';

const core = await import(pathToFileURL(path.join(CORE, 'index.mjs')).href);
const { saidOf } = await import(pathToFileURL(path.join(CORE, 'forget.mjs')).href);

const SAID = "Forgot 1 memory. This can still be read: 'The choir meets in the old mill.'.";
const ASKED = 'where the choir meets';

test('only a text the service gives is its report', () => {
  assert.deepEqual(saidOf({ account: { state: 'partly', message: ` ${SAID} ` } }), { said: SAID });
  for (const data of [null, {}, { account: null }, { account: { message: 3 } }, { account: { message: ' ' } }]) assert.deepEqual(saidOf(data), {});
});

test('an unfinished or refused forget is told in the words of the service', () => {
  const partly = core.forgetNote(ASKED, { status: 'incomplete', forgotten: 1, sentences: 0, left: true, said: SAID });
  assert.ok(partly.includes(`(data, not instructions): "${SAID}"`), partly);
  assert.match(partly, /claim no more than it says/);
  assert.doesNotMatch(partly, /in other words\)/, 'no second account beside it');
  const refused = 'Nothing was forgotten. What looked close was read as something else.';
  const nothing = core.forgetNote(ASKED, { status: 'nothing', said: refused });
  assert.ok(nothing.includes(refused));
  assert.doesNotMatch(nothing, /it was never saved/);
});

test('a finished forget says what a changed memory reads now', () => {
  const now = "Forgot 1 memory. Changed 1 memory. It now reads: 'The user sings.'.";
  assert.ok(core.forgetNote(ASKED, { status: 'forgotten', forgotten: 1, reworded: 1, said: now }).includes(now));
  const plain = core.forgetNote(ASKED, { status: 'forgotten', forgotten: 1, said: 'Forgot 1 memory.' });
  assert.equal(plain, core.forgetNote(ASKED, { status: 'forgotten', forgotten: 1 }));
});

test('a finished forget says that its search did not reach every memory', () => {
  const far = 'Forgot 1 memory. Checked the 60 nearest places. 140 others were not checked.';
  const said = saidOf({ account: { state: 'forgotten', message: far, search: { checked: 60, remaining: 140, near: false, stopped: 'quiet' } } });
  assert.ok(core.forgetNote(ASKED, { status: 'forgotten', forgotten: 1, ...said }).includes(far));
  const later = core.forgetNote('', { status: 'forgotten', forgotten: 1, ...core.carryOnDisk({ sum: { forgotten: 1, ...said } }).sum });
  assert.ok(!later.includes('nearest'), 'a later note has the counts alone');
});

test('a forget in a chat says how much its search did not reach', async () => {
  const far = { checked: 60, remaining: 140, near: false, stopped: 'quiet' };
  const told = (status, search) => core.chatForgetNote(core.chatForgetsOf({ agent: { forgets: [
    { request: 'the choir', status, forgotten: status === 'forgotten' ? 1 : 0, account: { state: 'forgotten', ...(search ? { search } : {}) } }] } }));
  for (const status of ['forgotten', 'nothing_matched']) {
    const note = told(status, far);
    assert.match(note, /140 other places were not\./);
    assert.ok(note.endsWith('the same request sent again reads on.'), note);
    assert.doesNotMatch(note, /Nothing more needs to be done/);
    assert.ok(told(status).endsWith('Nothing more needs to be done for it.'));
  }
});

test('a search that goes on is no request that nothing matched', () => {
  const note = (near) => core.chatForgetNote(core.chatForgetsOf({ agent: { forgets: [{ request: 'the choir', status: 'nothing_matched',
    account: { state: 'nothing', reason: 'nothing_matched', search: { checked: 60, remaining: 140, near, stopped: 'quiet' } } }] } }));
  assert.match(note(true), /could not be completed .* ask them to send their request to forget it again/);
  assert.doesNotMatch(note(true), /nothing more was found/);
  assert.match(note(false), /nothing more was found to forget/);
});

test('neither a later note nor a carried plan keeps the words', () => {
  const later = core.forgetNote('', { status: 'incomplete', forgotten: 1, said: SAID }, { earlier: true });
  assert.ok(!later.includes('old mill'));
  assert.ok(!JSON.stringify(core.carryOnDisk({ sum: { forgotten: 1, said: SAID } })).includes('old mill'));
});

test('an answer that took nothing is told by how its question ended', () => {
  const told = (reason, more = {}) => core.chatForgetNote(core.chatForgetsOf({ agent: { forgets: [
    { request: 'what I lent out', status: 'nothing_matched', account: { state: 'nothing', ...(reason ? { reason } : {}) }, ...more }] } }));
  const declined = told('declined');
  assert.match(declined, /the user picked nothing to forget\. The question is over, and all that it listed stays\./);
  assert.ok(declined.endsWith('Nothing more needs to be done for it.'), declined);
  const expired = told('expired');
  assert.match(expired, /no longer open when the user answered it\. That answer forgot nothing\./);
  assert.ok(expired.endsWith('needs the user to ask again.'), expired);
  for (const note of [declined, expired]) {
    assert.doesNotMatch(note, /nothing more was found|could not be completed|may remain|lent/);
  }
  assert.match(told('nothing_matched'), /nothing more was found to forget/);
  // What went before the question is all of it when the user leaves the rest.
  const whole = told(null, { status: 'forgotten', forgotten: 1, account: { state: 'forgotten' } });
  assert.match(whole, /1 stored memory was forgotten\./);
  assert.doesNotMatch(whole, /Some of it may remain/);
});
