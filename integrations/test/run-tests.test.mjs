#!/usr/bin/env node
// `npm test` runs the test files by name (run_tests.mjs).
//
//   node --test integrations/test/run-tests.test.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { TEST_ROOTS, testFiles } from '../run_tests.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const slash = (file) => file.split(path.sep).join('/');

test('plugin tests judge order instead of short elapsed times', () => {
  const clock = String.raw`(?:Date|performance)\.now\(\)\s*-\s*\w+`;
  const duration = String.raw`\b(?:elapsed|took|ms|\w+Ms)`;
  const limit = new RegExp(String.raw`(?:${clock}|${duration})\s*<=?\s*([\d_]+)`, 'g');
  const found = [];
  for (const name of testFiles().map(slash)) {
    if (!/^integrations\/[^/]+\/test\//.test(name)) continue;
    const source = fs.readFileSync(path.join(root, name), 'utf8');
    for (const [check] of source.matchAll(/\bassert(?:\.\w+)?\s*\((?:(?!=>)[^;])+/g)) {
      for (const [text, ms] of check.matchAll(limit)) {
        if (Number(ms.replaceAll('_', '')) < 30_000) found.push(name + ' ' + text);
      }
    }
  }
  assert.deepEqual(found, [], 'wait for an event or use a controlled clock');
});

// A script name that Node's own default takes for a test file.
const TEST_NAME = /(^|[.\-_])test\.[cm]?js$|^test-.*\.[cm]?js$/;

// What Node's own default would run: every script with a test file's name
// in the public tree (outside dot folders and node_modules), and every
// script in a `test` folder. Private developer tools have their own checks.
function everyTestScript(folder = root, out = []) {
  for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
    if (entry.name.startsWith('.') || entry.name === 'node_modules') continue;
    if (folder === root && entry.name === 'private') continue;
    const file = path.join(folder, entry.name);
    if (entry.isDirectory()) everyTestScript(file, out);
    else if (entry.isFile() && /\.[cm]?js$/.test(entry.name)) {
      const name = slash(path.relative(root, file));
      if (TEST_NAME.test(entry.name) || /(^|\/)test\//.test(name)) out.push(name);
    }
  }
  return out;
}

test('npm test runs every test file, and no shared test module as a test file', () => {
  const names = testFiles().map(slash);
  assert.ok(names.length > 10, names.join(', '));
  assert.ok(names.every((name) => name.endsWith('.test.mjs')), names.join(', '));
  assert.ok(names.every((name) => TEST_ROOTS.includes(name.split('/')[0])), names.join(', '));
  const expected = [
    'integrations/core/test/hooks.test.mjs',
    'integrations/hooks/test/hosts.test.mjs',
    'integrations/test/run-tests.test.mjs',
    'examples/demo/test/demo.test.mjs',
  ];
  for (const name of expected) assert.ok(names.includes(name), name);
  assert.ok(fs.existsSync(path.join(root, 'integrations', 'core', 'test', 'helpers.mjs')));
  const helpers = names.filter((name) => name.endsWith('/helpers.mjs'));
  assert.deepEqual(helpers, [], 'the shared helpers are not a test file');
  assert.equal(new Set(names).size, names.length);
  const script = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8')).scripts.test;
  assert.match(script, /node integrations\/run_tests\.mjs$/);
});

test('npm test runs every test file Node would find on its own, not shared modules', () => {
  const names = new Set(testFiles().map(slash));
  const left = everyTestScript().filter((name) => !names.has(name));
  const missed = left.filter((name) => TEST_NAME.test(path.basename(name)));
  assert.deepEqual(missed, [], 'every test file is run');
  assert.ok(left.includes('integrations/core/test/helpers.mjs'), left.join(', '));
});
