#!/usr/bin/env node
// The shared transcript fixture (transcript-turns.json): the turns the
// plugins' reader gives for each case. The service's past-history import
// reads the same fixture with its Python port (tests/unit/test_history_import.py),
// so both readers agree.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { turnsFromLines } from '../index.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const FIXTURE = JSON.parse(fs.readFileSync(path.join(here, 'transcript-turns.json'), 'utf8'));

test('each shared case reads as the fixture records', () => {
  assert.ok(FIXTURE.cases.length >= 3);
  for (const entry of FIXTURE.cases) assert.deepEqual(turnsFromLines(entry.lines), entry.turns, entry.name);
});
