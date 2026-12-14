import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

import { CORE } from './helpers.mjs';

test('the installed-package check accepts a temporary directory inside the checkout', (t) => {
  const root = path.resolve(CORE, '..', '..');
  const tmp = fs.mkdtempSync(path.join(root, '.qm-install-test-'));
  t.after(() => fs.rmSync(tmp, { recursive: true, force: true }));
  const check = spawnSync(process.execPath, ['integrations/check_package.mjs', '--install'], {
    cwd: root,
    env: { ...process.env, TMPDIR: tmp, TMP: tmp, TEMP: tmp, npm_config_cache: path.join(tmp, 'npm') },
    encoding: 'utf8',
    timeout: 180_000,
  });
  assert.ifError(check.error);
  assert.equal(check.status, 0, check.stdout + check.stderr);
  assert.match(check.stdout, /installed tarball: \d+ bin and entry-point checks passed/);
});
