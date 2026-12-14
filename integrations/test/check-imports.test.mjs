#!/usr/bin/env node
// Every module a shipped script loads ships with it (check_imports.mjs).
//
//   node --test integrations/test/check-imports.test.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadedModules, packList, unshippedModules } from '../check_imports.mjs';
import { TARGETS } from '../core/sync.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

function fakePackage(files, scripts) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'qm-imports-'));
  fs.writeFileSync(path.join(dir, 'package.json'), `${JSON.stringify({ name: 'qm-imports-fake', version: '1.0.0', files })}\n`);
  for (const [name, text] of Object.entries(scripts)) {
    fs.mkdirSync(path.dirname(path.join(dir, name)), { recursive: true });
    fs.writeFileSync(path.join(dir, name), text);
  }
  return dir;
}

const packed = (dir) => packList(dir).files.map((file) => file.path);

test('every form a script loads a relative module by is found', () => {
  const source = [
    "import fs from 'node:fs';",
    "import { a,",
    "  b } from './a.mjs';",
    "export * from '../b.mjs';",
    "import './c.mjs';",
    "const { d } = await import('./d.mjs');",
    "const e = require('./e');",
    "new Worker(new URL('./f.mjs', import.meta.url));",
    'const here = path.dirname(fileURLToPath(import.meta.url));',
    "const core = (name) => import(pathToFileURL(path.join(here, '..', 'core', name)).href);",
    "await core('g.mjs'); await core(\"g2.mjs\"); await score('not-a-load.mjs');",
    "await import(pathToFileURL(path.join(here, '..', 'hooks', 'h.mjs')).href);",
    "const fallback = path.join(here, 'server.mjs');",
  ].join('\n');
  assert.deepEqual(loadedModules(source), [
    { spec: './a.mjs', require: false },
    { spec: '../b.mjs', require: false },
    { spec: './c.mjs', require: false },
    { spec: './d.mjs', require: false },
    { spec: './e', require: true },
    { spec: './f.mjs', require: false },
    { spec: '../hooks/h.mjs', require: false },
    { spec: '../core/g.mjs', require: false },
    { spec: '../core/g2.mjs', require: false },
  ]);
});

test('a path helper built on the script\'s folder names a script wherever it is called with literals', () => {
  const source = [
    'const here = path.dirname(fileURLToPath(import.meta.url));',
    "const PACKAGE_DIR = path.resolve(here, '..', '..');",
    "const integration = (...parts) => path.join(PACKAGE_DIR, 'integrations', ...parts);",
    "const asset = (...parts) => path.join(here, \"assets\", ...parts);",
    'const HOOKS = {',
    "  codex: [integration('codex', 'hook.mjs'), []],",
    "  gemini: [integration('hooks', 'quotemem-hook.mjs'), ['gemini']],",
    '};',
    "const { hostEnv } = await import(pathToFileURL(integration('hooks', 'env.mjs')).href);",
    "const rules = fs.readFileSync(integration('cursor', 'rules', 'quotemem.mdc'), 'utf8');",
    "const dir = integration('opencode');",
    "const chosen = integration(...file); const named = integration('core', name);",
    "const worker = asset(\"worker.js\"); const icon = asset('icon.png');",
    "const other = (...parts) => path.join(elsewhere, 'x', ...parts); other('y.mjs');",
  ].join('\n');
  assert.deepEqual(loadedModules(source), [
    { spec: '../../integrations/codex/hook.mjs', require: false },
    { spec: '../../integrations/hooks/quotemem-hook.mjs', require: false },
    { spec: '../../integrations/hooks/env.mjs', require: false },
    { spec: './assets/worker.js', require: false },
  ]);
  // A folder found from the script's URL serves as well as one joined to `here`.
  const fromUrl = [
    "const ROOT = fileURLToPath(new URL('..', import.meta.url));",
    "const lib = (...parts) => path.resolve(ROOT, 'lib', ...parts);",
    "await import(pathToFileURL(lib('util.mjs')).href);",
  ].join('\n');
  assert.deepEqual(loadedModules(fromUrl), [{ spec: '../lib/util.mjs', require: false }]);
});

test('a hook script the CLI names through its path helper and "files" leaves out is reported', () => {
  const scripts = {
    'integrations/cli/quotemem.mjs': [
      '#!/usr/bin/env node',
      'const here = path.dirname(fileURLToPath(import.meta.url));',
      "const PACKAGE_DIR = path.resolve(here, '..', '..');",
      "const integration = (...parts) => path.join(PACKAGE_DIR, 'integrations', ...parts);",
      "const HOOKS = { codex: [integration('codex', 'hook.mjs'), []] };",
      "const { hostEnv } = await import(pathToFileURL(integration('hooks', 'env.mjs')).href);",
      '',
    ].join('\n'),
    'integrations/codex/hook.mjs': '',
    'integrations/hooks/env.mjs': 'export const hostEnv = {};\n',
  };
  const dir = fakePackage(['integrations/cli', 'integrations/hooks'], scripts);
  try {
    assert.deepEqual(unshippedModules(dir, packed(dir)), [
      'integrations/cli/quotemem.mjs loads ../../integrations/codex/hook.mjs, which npm pack leaves out',
    ]);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('a shipped CLI that imports a module "files" leaves out is reported (the import-offer case)', () => {
  const scripts = {
    'integrations/cli/quotemem.mjs': "#!/usr/bin/env node\nconst { offerImport } = await import('./import-offer.mjs');\n",
    'integrations/cli/import-offer.mjs': 'export const offerImport = () => {};\n',
  };
  const dir = fakePackage(['integrations/cli/quotemem.mjs'], scripts);
  try {
    assert.deepEqual(unshippedModules(dir, packed(dir)), [
      'integrations/cli/quotemem.mjs loads ./import-offer.mjs, which npm pack leaves out',
    ]);
    const fixed = fakePackage(['integrations/cli/quotemem.mjs', 'integrations/cli/import-offer.mjs'], scripts);
    try {
      assert.deepEqual(unshippedModules(fixed, packed(fixed)), []);
    } finally {
      fs.rmSync(fixed, { recursive: true, force: true });
    }
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('require resolves as CommonJS does; a module outside the pack is reported', () => {
  const dir = fakePackage(['index.cjs', 'lib'], {
    'index.cjs': "require('./lib'); require('./lib/util'); require('./missing');\n",
    'lib/index.js': '',
    'lib/util.js': '',
  });
  try {
    assert.deepEqual(unshippedModules(dir, packed(dir)), ['index.cjs loads ./missing, which npm pack leaves out']);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('the quotemem package ships every module its shipped scripts load', () => {
  const files = packed(root);
  assert.ok(files.includes('integrations/cli/import-offer.mjs'));
  // The CLI loads most of its modules and hook scripts through integration(...).
  const cli = loadedModules(fs.readFileSync(path.join(root, 'integrations', 'cli', 'quotemem.mjs'), 'utf8')).map(({ spec }) => spec);
  for (const spec of ['../../integrations/hooks/env.mjs', '../../integrations/dsh/server.mjs', '../../integrations/claude-code/scripts/hook.mjs']) {
    assert.ok(cli.includes(spec), spec);
  }
  const loads = (file) => loadedModules(fs.readFileSync(path.join(root, file), 'utf8')).map(({ spec }) => spec);
  // The disk queue starts its flusher as a detached script, in the core and in every copy of it.
  for (const dir of ['integrations/core', ...TARGETS.map((target) => `integrations/${target}`)]) {
    assert.ok(files.includes(`${dir}/flusher.mjs`), `${dir}/flusher.mjs`);
    assert.ok(loads(`${dir}/diskqueue.mjs`).includes('./flusher.mjs'), `${dir}/diskqueue.mjs`);
  }
  // The Codex installer writes its hook and MCP server into the Codex config.
  assert.deepEqual(loads('integrations/codex/install.mjs').filter((spec) => spec !== './core/proc.mjs'), ['./hook.mjs', './server.mjs']);
  assert.deepEqual(unshippedModules(root, files), []);
});

test('CommonJS bundle entries include their literal __dirname paths', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'quotemem-bundle-paths-'));
  try {
    fs.writeFileSync(path.join(dir, 'index.cjs'), [
      "exports.script = path.join(__dirname, 'scripts', 'server.mjs');",
      "exports.patch = path.join(__dirname, 'cordis.patch.yml');",
      "exports.skills = path.join(__dirname, 'skills');",
      "exports.dynamic = path.join(__dirname, name);",
    ].join('\n'));
    assert.deepEqual(unshippedModules(dir, ['index.cjs', 'skills/example/SKILL.md']), [
      'index.cjs loads ./scripts/server.mjs, which npm pack leaves out',
      'index.cjs loads ./cordis.patch.yml, which npm pack leaves out',
    ]);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
