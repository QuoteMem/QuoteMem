#!/usr/bin/env node
// The question, when a tool is connected, of how much past history to import:
// asked once per tool, the last month preselected; a choice runs the import
// for that range, which previews and asks again; never without a terminal or
// with --yes unless --import-history[=RANGE] is given.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

import { ASKED_FILE, offerImport, rangeArgs } from '../import-offer.mjs';

function io(dir, answers, { interactive = true } = {}) {
  const asked = [];
  const runs = [];
  const lines = [];
  return {
    asked, runs, lines,
    dir, interactive,
    ask: async (question) => { asked.push(question); return answers.shift() ?? ''; },
    run: async (argv) => { runs.push(argv); return 0; },
    write: (line) => lines.push(line),
    now: 1_796_000_000_000,
  };
}

const tempDir = () => fs.mkdtempSync(path.join(os.tmpdir(), 'qm-offer-'));

test('the ranges read as the import command takes them', () => {
  assert.deepEqual(rangeArgs(''), ['--range', '30d']);
  assert.deepEqual(rangeArgs('1m'), ['--range', '30d']);
  assert.deepEqual(rangeArgs('3m'), ['--range', '90d']);
  assert.deepEqual(rangeArgs('all'), ['--range', 'all']);
  assert.deepEqual(rangeArgs('2026-10-01..2026-11-30'), ['--since', '2026-10-01', '--until', '2026-11-30']);
  assert.deepEqual(rangeArgs('2026-10-01..'), ['--since', '2026-10-01']);
  assert.equal(rangeArgs('7d'), null);
  assert.equal(rangeArgs('2026-10-01..soon'), null);
});

test('the last month is the default, and the question comes once per tool', async () => {
  const dir = tempDir();
  const first = io(dir, ['']);
  assert.deepEqual(await offerImport('claude-code', {}, first), { asked: true, imported: true, code: 0 });
  assert.deepEqual(first.runs, [['claude-code', '--range', '30d']], 'the import previews and asks again');
  assert.ok(first.lines.some((line) => /1\) the last month \(default\)/.test(line)));
  const again = io(dir, ['4']);
  assert.deepEqual(await offerImport('claude-code', {}, again), { asked: false, imported: false, code: 0 });
  assert.deepEqual([again.asked, again.runs], [[], []], 'asked once per tool');
  const codex = io(dir, ['2']);
  await offerImport('codex', {}, codex);
  assert.deepEqual(codex.runs, [['codex', '--range', '90d']]);
  const cursor = io(dir, ['3', '2026-10-01', '2026-11-30']);
  await offerImport('cursor', {}, cursor);
  assert.deepEqual(cursor.runs, [['cursor', '--since', '2026-10-01', '--until', '2026-11-30']]);
  const noted = JSON.parse(fs.readFileSync(path.join(dir, ASKED_FILE), 'utf8'));
  assert.deepEqual(Object.keys(noted.hosts).sort(), ['claude-code', 'codex', 'cursor']);
  if (process.platform !== 'win32') assert.equal(fs.statSync(path.join(dir, ASKED_FILE)).mode & 0o777, 0o600);
});

test('none, or dates that are not dates, import nothing', async () => {
  for (const answers of [['5'], ['none'], ['3', 'soon', '']]) {
    const quiet = io(tempDir(), answers);
    assert.deepEqual(await offerImport('codex', {}, quiet), { asked: true, imported: false, code: 0 });
    assert.deepEqual(quiet.runs, []);
  }
  const everything = io(tempDir(), ['4']);
  await offerImport('codex', {}, everything);
  assert.deepEqual(everything.runs, [['codex', '--range', 'all']]);
});

test('--yes or no terminal never imports unless --import-history is given', async () => {
  const dir = tempDir();
  for (const [flags, interactive] of [[{ yes: true }, true], [{}, false]]) {
    const quiet = io(dir, ['1'], { interactive });
    assert.deepEqual(await offerImport('cursor', flags, quiet), { asked: false, imported: false, code: 0 });
    assert.deepEqual([quiet.asked, quiet.runs], [[], []]);
    assert.match(quiet.lines[0], /quotemem import cursor/);
  }
  const chosen = io(dir, []);
  assert.deepEqual(await offerImport('cursor', { yes: true, 'import-history': true }, chosen), { asked: false, imported: true, code: 0 });
  assert.deepEqual(chosen.runs, [['cursor', '--range', '30d', '--yes']], 'one month by default');
  const ranged = io(dir, []);
  await offerImport('cursor', { yes: true, 'import-history': '3m' }, ranged);
  assert.deepEqual(ranged.runs, [['cursor', '--range', '90d', '--yes']]);
  const headless = io(dir, [], { interactive: false });
  await offerImport('cursor', { 'import-history': '1m' }, headless);
  assert.deepEqual(headless.runs, [['cursor', '--range', '30d', '--yes']], 'asked for on the command line');
  const bad = io(dir, []);
  assert.deepEqual(await offerImport('cursor', { yes: true, 'import-history': 'soon' }, bad), { asked: false, imported: false, code: 2 });
  assert.deepEqual(bad.runs, []);
  const other = io(dir, ['1']);
  assert.deepEqual(await offerImport('gemini', {}, other), { asked: false, imported: false, code: 0 });
});
