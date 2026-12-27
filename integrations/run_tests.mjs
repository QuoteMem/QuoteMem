#!/usr/bin/env node
// `npm test`: Node's test runner on every `*.test.mjs` file under the
// folders that hold tests (TEST_ROOTS: the plugins and the examples), named
// one by one. Node's own default would also run every other script in a
// `test` folder as a test file (core/test/helpers.mjs, the module the tests
// share). Options are passed on to `node --test`
// (`npm test -- --test-concurrency=2`); file arguments run only those files.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

/** The top-level folders whose test files `npm test` runs. */
export const TEST_ROOTS = ['integrations', 'examples'];

/** Every `*.test.mjs` file under `dirs`, as a path relative to ROOT, in a stable order. */
export function testFiles(dirs = TEST_ROOTS.map((name) => path.join(ROOT, name))) {
  const out = [];
  const walk = (folder) => {
    for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
      if (entry.name.startsWith('.') || entry.name === 'node_modules') continue;
      const file = path.join(folder, entry.name);
      if (entry.isDirectory()) walk(file);
      else if (entry.isFile() && entry.name.endsWith('.test.mjs')) {
        out.push(path.relative(ROOT, file));
      }
    }
  };
  for (const dir of [dirs].flat()) if (fs.existsSync(dir)) walk(dir);
  return out.sort();
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  // A script path names a test file; anything else is an option or its value.
  const named = args.filter((arg) => /\.[cm]?js$/.test(arg));
  const options = args.filter((arg) => !named.includes(arg));
  const files = named.length > 0 ? named : testFiles();
  const profile = new URL('./core/test/profile.mjs', import.meta.url);
  await import(profile.href);
  const run = spawnSync(process.execPath, ['--test', `--import=${profile}`, ...options, ...files], {
    cwd: ROOT, stdio: 'inherit',
  });
  if (run.error) {
    console.error(`could not run the tests: ${run.error.message}`);
    process.exit(1);
  }
  process.exit(run.status ?? 1);
}
