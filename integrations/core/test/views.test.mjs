#!/usr/bin/env node
// The forget views in JavaScript give the service's outputs: every digest in the
// views corpus (when the checkout has it) and a few forms by name.
//
//   node --test integrations/core/test/views.test.mjs
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

import { CORE } from './helpers.mjs';

const views = await import(pathToFileURL(path.join(CORE, 'views.mjs')).href);
const CORPUS = path.resolve(CORE, '..', '..', 'tests', 'fixtures', 'kernel_views', 'golden.jsonl');

const digest = (view) => crypto.createHash('sha256')
  .update([view.text, view.starts.join(','), view.ends.join(',')].join('\u0001'), 'utf8')
  .digest('hex').slice(0, 16);

const byName = (text) => Object.fromEntries(views.applyViews(text).map((view) => [view.name, view.text]));

test('eight views, in order', () => {
  assert.deepEqual(views.VIEW_NAMES, ['raw', 'fold', 'skeleton', 'decoded', 'b64', 'digits', 'hanfold', 'numeric']);
  assert.deepEqual(views.applyViews('x').map((view) => view.name), views.VIEW_NAMES);
});

test('the forms each view reads', () => {
  assert.equal(byName('O\u2019Neill').skeleton, byName("O'Neill").skeleton);
  assert.equal(byName('hunter\\$22').skeleton, 'hunter22');
  assert.equal(byName('pass%20word&amp;\\u0041').decoded, 'pass word&a');
  assert.equal(byName('tokaGVsbG8gd29ybGQ=').b64, 'hello world');
  assert.equal(byName('call 47-21').digits, '4721');
  assert.equal(byName('\u9b91\u52c3').hanfold, '\u9c8d\u52c3');
  assert.equal(byName('\u623f\u79df\u4e09\u5343').numeric, '3000');
  assert.equal(byName('3 November 2015').numeric, '11-03\u00002015-11-03');
  assert.equal(views.fold('A\u200bB\u3000\u00a0C'), 'ab c');
});

test('the corpus digests', { skip: !fs.existsSync(CORPUS) && 'no views corpus in this tree' }, () => {
  const differs = [];
  let count = 0;
  for (const line of fs.readFileSync(CORPUS, 'utf8').split('\n')) {
    if (!line) continue;
    count += 1;
    const { text, views: wanted } = JSON.parse(line);
    for (const view of views.applyViews(text)) {
      if (digest(view) !== wanted[view.name]) differs.push(`${view.name}: ${JSON.stringify(text)}`);
    }
  }
  assert.equal(count, 10000);
  assert.deepEqual(differs.slice(0, 20), []);
});
