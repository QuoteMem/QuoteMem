#!/usr/bin/env node
// A saved message carries the time it was said and this machine's UTC offset
// then (capture.mjs), so the service reads "tomorrow" on the user's calendar.
// This file sets its own time zone; Node's test runner gives each file its own
// process.
//
//   node --test integrations/core/test/capture.test.mjs
import assert from 'node:assert/strict';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { CORE } from './helpers.mjs';

const { buildJobs, localOffset, wireMessage } = await import(pathToFileURL(path.join(CORE, 'index.mjs')).href);

import { tempDir } from './helpers.mjs';
const settings = { stateDir: tempDir(), maxMessageChars: 4000, userId: 'quei', url: 'http://127.0.0.1:9' };
const SAID = Date.UTC(2026, 10, 27, 23, 30); // Saturday 07:30 in Shanghai

function inZone(zone, body) {
  const before = process.env.TZ;
  process.env.TZ = zone;
  try { return body(); } finally {
    if (before === undefined) delete process.env.TZ; else process.env.TZ = before;
  }
}

test('a timed message carries the local UTC offset at the time it was said', () => {
  inZone('Asia/Shanghai', () => {
    assert.equal(localOffset(SAID), 480);
    assert.deepEqual(wireMessage(settings, 'user', 'I fly tomorrow.', SAID),
      { role: 'user', content: 'I fly tomorrow.', timestamp: SAID, utc_offset_minutes: 480 });
  });
  inZone('America/New_York', () => {
    // The offset of the moment said: summer time in July, standard time in November.
    assert.equal(localOffset(Date.UTC(2026, 6, 1, 12)), -240);
    assert.equal(wireMessage(settings, 'user', 'hi there', SAID).utc_offset_minutes, -300);
  });
  inZone('Asia/Kolkata', () => {
    assert.equal(wireMessage(settings, 'user', 'hi there', '2026-11-28T02:00:00+05:30').utc_offset_minutes, 330);
  });
});

test('a message in UTC or without a time carries no offset, as before', () => {
  inZone('UTC', () => {
    assert.deepEqual(wireMessage(settings, 'user', 'I fly tomorrow.', SAID),
      { role: 'user', content: 'I fly tomorrow.', timestamp: SAID });
    assert.equal(Object.is(localOffset(SAID), -0), false);
  });
  inZone('Asia/Shanghai', () => {
    assert.deepEqual(wireMessage(settings, 'user', 'I fly tomorrow.', null),
      { role: 'user', content: 'I fly tomorrow.' });
  });
});

test('the offset is part of the batch, and untimed ids still come from the words alone', () => {
  const [east] = inZone('Asia/Shanghai', () => buildJobs(settings, 'test:z', 1, 1, [wireMessage(settings, 'user', 'I fly tomorrow.', SAID)]));
  const [utc] = inZone('UTC', () => buildJobs(settings, 'test:z', 1, 1, [wireMessage(settings, 'user', 'I fly tomorrow.', SAID)]));
  assert.equal(east.body.messages[0].utc_offset_minutes, 480);
  assert.notEqual(east.request_id, utc.request_id);
  const words = (zone) => inZone(zone, () => buildJobs(settings, 'test:z', 1, 1, [wireMessage(settings, 'user', 'I fly tomorrow.', SAID)], 0, { untimed: true })[0].request_id);
  assert.equal(words('Asia/Shanghai'), words('UTC'));
});

test('a witnessed write does not identify a batch or order another prompt', () => {
  const note = wireMessage(settings, 'user', 'Ich wohne in Bern.', SAID);
  const afterWrite = [SAID + 200, SAID - 10, 'signature'];
  const watched = { ...note, afterWrite };
  const batch = (messages, untimed = false) =>
    buildJobs(settings, 'test:z', 1, 1, messages, 0, { untimed })[0];
  const plain = batch([note]);
  const ordered = batch([watched]);
  assert.equal(ordered.request_id, plain.request_id);
  assert.deepEqual(ordered.body, plain.body);
  assert.deepEqual(ordered.afterWrite, afterWrite);
  assert.deepEqual(batch([watched, note]), batch([note, note]));
  assert.deepEqual(batch([watched], true), batch([note], true));
});
