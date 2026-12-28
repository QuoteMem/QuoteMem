// Every module a shipped script loads must ship with it.
//
// package.json "files" names the files `npm pack` ships. A script that loads a
// relative module the list leaves out works in the repository, where the
// module exists, and fails once the package is installed
// (ERR_MODULE_NOT_FOUND). `check_package.mjs --pack` and `--install` run this
// check on the file list npm pack reports.
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const SCRIPT = /\.(?:mjs|cjs|js)$/;
const RELATIVE = String.raw`(['"])(\.{1,2}/[^'"\n]+)\1`;
// import ... from './x', export ... from './x', import './x', import('./x')
const IMPORT = new RegExp(String.raw`\b(?:from|import)\s*\(?\s*${RELATIVE}`, 'g');
const REQUIRE = new RegExp(String.raw`\brequire\s*\(\s*${RELATIVE}\s*\)`, 'g');
// new URL('./x.mjs', import.meta.url): a worker or another file the script starts.
const URL_OF = new RegExp(String.raw`\bnew URL\(\s*${RELATIVE}\s*,\s*import\.meta\.url\s*\)`, 'g');
// `here`, the script's own folder, as the CLI scripts define it.
const HERE = /\bconst here = path\.dirname\((fileURLToPath|installedPath)\(import\.meta\.url\)\)/;
const LITERAL = String.raw`'[^'\n]*'|"[^"\n]*"`;
const SEGMENTS = String.raw`((?:\s*,\s*(?:${LITERAL}))*)`;
// import(pathToFileURL(path.join(here, '..', 'core', 'http.mjs')).href)
const IMPORT_JOINED = new RegExp(String.raw`\bimport\(\s*pathToFileURL\(\s*path\.join\(\s*here${SEGMENTS}\s*\)\s*\)\.href\s*\)`, 'g');
// const core = (name) => import(pathToFileURL(path.join(here, '..', 'core', name)).href);
// then core('autostart.mjs').
const LOADER = new RegExp(String.raw`\bconst (\w+) = \(\s*(\w+)\s*\) => import\(\s*pathToFileURL\(\s*path\.join\(\s*here${SEGMENTS}\s*,\s*\2\s*\)\s*\)\.href\s*\)`, 'g');
// A folder fixed relative to the script's own:
// const PACKAGE_DIR = path.resolve(here, '..', '..');
// const ROOT = fileURLToPath(new URL('..', import.meta.url));
const BASE_JOINED = new RegExp(String.raw`\bconst (\w+) = path\.(?:join|resolve)\(\s*here${SEGMENTS}\s*\)`, 'g');
const BASE_URL = new RegExp(String.raw`\bconst (\w+) = fileURLToPath\(\s*new URL\(\s*(${LITERAL})\s*,\s*import\.meta\.url\s*\)\s*\)`, 'g');
// const integration = (...parts) => path.join(PACKAGE_DIR, 'integrations', ...parts);
// then integration('hooks', 'env.mjs'), wherever it stands: in an import, in a
// table of hook scripts, in a command that runs the file.
const PATH_HELPER = new RegExp(String.raw`\bconst (\w+) = \(\s*\.\.\.(\w+)\s*\) => path\.(?:join|resolve)\(\s*(\w+)${SEGMENTS}\s*,\s*\.\.\.\2\s*\)`, 'g');

// CommonJS bundle paths relative to the entry point (scripts and other assets).
const DIRNAME_JOINED = new RegExp(String.raw`\bpath\.join\(\s*__dirname${SEGMENTS}\s*\)`, 'g');

const segments = (text) => [...text.matchAll(new RegExp(LITERAL, 'g'))].map(([part]) => part.slice(1, -1));
const joined = (parts) => (parts[0] === '.' || parts[0] === '..' ? parts.join('/') : `./${parts.join('/')}`);

/**
 * The folders `source` fixes relative to its own, as segments from that folder:
 * `here` itself, each `const X = path.resolve(here, ...)` / `path.join(here, ...)`,
 * and each `const X = fileURLToPath(new URL('..', import.meta.url))`.
 * @param {string} source
 * @returns {Map<string, string[]>}
 */
function baseFolders(source) {
  const bases = new Map();
  if (HERE.test(source)) {
    bases.set('here', []);
    for (const [, name, parts] of source.matchAll(BASE_JOINED)) bases.set(name, segments(parts));
  }
  for (const [, name, url] of source.matchAll(BASE_URL)) {
    // A URL resolves against the script's file, so '..' is the folder above the script's own.
    bases.set(name, segments(url)[0].split('/').filter((part) => part !== '' && part !== '.'));
  }
  return bases;
}

/**
 * Every relative module `source` loads: static and dynamic imports, `require`,
 * `new URL(..., import.meta.url)`, the CLI's `import(pathToFileURL(path.join(here, ...)))`
 * forms, and each script a path helper built on the script's folder names
 * (`integration('hooks', 'env.mjs')`). Each is a path relative to the script's own folder
 * (`./x.mjs`, `../core/y.mjs`), marked `require` when Node resolves it as CommonJS does
 * (extension and index added). CommonJS bundle paths can also name a directory.
 * @param {string} source - the text of a .mjs, .cjs or .js file.
 * @returns {{spec: string, require: boolean, bundlePath?: boolean}[]}
 */
export function loadedModules(source) {
  const found = [];
  for (const [, , spec] of source.matchAll(IMPORT)) found.push({ spec, require: false });
  for (const [, , spec] of source.matchAll(REQUIRE)) found.push({ spec, require: true });
  for (const [, , spec] of source.matchAll(URL_OF)) found.push({ spec, require: false });
  if (HERE.test(source)) {
    for (const [, parts] of source.matchAll(IMPORT_JOINED)) found.push({ spec: joined(segments(parts)), require: false });
    for (const [, name, , parts] of source.matchAll(LOADER)) {
      const call = new RegExp(String.raw`(?<![\w$.])${name}\(\s*(${LITERAL})\s*\)`, 'g');
      for (const [, file] of source.matchAll(call)) found.push({ spec: joined([...segments(parts), ...segments(file)]), require: false });
    }
  }
  for (const [, parts] of source.matchAll(DIRNAME_JOINED)) {
    const files = segments(parts);
    if (files.length > 0) found.push({ spec: joined(files), require: false, bundlePath: true });
  }
  const bases = baseFolders(source);
  for (const [, name, , base, parts] of source.matchAll(PATH_HELPER)) {
    if (!bases.has(base)) continue;
    // Only calls whose every argument is a literal name a fixed file; only a script is loaded.
    const call = new RegExp(String.raw`(?<![\w$.])${name}\(\s*((?:${LITERAL})(?:\s*,\s*(?:${LITERAL}))*)\s*\)`, 'g');
    for (const [, args] of source.matchAll(call)) {
      const file = [...bases.get(base), ...segments(parts), ...segments(args)];
      if (SCRIPT.test(file.at(-1))) found.push({ spec: joined(file), require: false });
    }
  }
  return found;
}

/**
 * One line for each relative module a packed script loads that the pack leaves out.
 * @param {string} dir - the package folder the packed paths are relative to.
 * @param {Iterable<string>} packed - the packed files, as npm pack lists them (`a/b.mjs`).
 * @returns {string[]}
 */
export function unshippedModules(dir, packed) {
  const files = new Set(packed);
  const problems = [];
  for (const file of [...files].sort()) {
    if (!SCRIPT.test(file)) continue;
    for (const { spec, require, bundlePath } of loadedModules(fs.readFileSync(path.join(dir, file), 'utf8'))) {
      const target = path.posix.normalize(path.posix.join(path.posix.dirname(file), spec));
      const candidates = require
        ? [target, `${target}.js`, `${target}.cjs`, `${target}.json`, `${target}/index.js`]
        : [target];
      const packedDirectory = bundlePath && [...files].some((name) => name.startsWith(target + '/'));
      if (!packedDirectory && !candidates.some((name) => files.has(name))) problems.push(`${file} loads ${spec}, which npm pack leaves out`);
    }
  }
  return problems;
}

// npm itself, run by this Node. On Windows `npm` is npm.cmd, which Node runs
// only through a shell; npm's own script is run directly instead: the one
// `npm run` names, else the one installed beside node.
function npmCommand() {
  const beside = path.join(path.dirname(process.execPath), 'node_modules', 'npm', 'bin', 'npm-cli.js');
  const script = [process.env.npm_execpath, beside]
    .find((file) => file && /npm-cli\.c?js$/.test(file) && fs.existsSync(file));
  return script ? [process.execPath, [script]] : ['npm', []];
}

/**
 * Run npm with `args`.
 * @param {string[]} args
 * @param {import('node:child_process').ExecFileSyncOptions} options
 */
export function npm(args, options) {
  const [command, prefix] = npmCommand();
  return execFileSync(command, [...prefix, ...args], options);
}

/**
 * What `npm pack` would ship from `dir`: its `npm pack --dry-run --json` entry
 * (`files[].path`, `entryCount`, `size`, `unpackedSize`).
 * @param {string} dir
 */
export function packList(dir) {
  const out = npm(['pack', '--dry-run', '--json', '--ignore-scripts'], { cwd: dir, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
  return JSON.parse(out)[0];
}
