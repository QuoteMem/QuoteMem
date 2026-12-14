// The plugin state folders shared by capture, forget and background shutdown.
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import { readJson, writeFileAtomic } from './lock.mjs';
import { homeDir } from './proc.mjs';

const FOLDER_PARTS = ['queue', 'sessions', 'owners', 'workers'];
const holdsState = (dir) => FOLDER_PARTS.some((part) => fs.existsSync(path.join(dir, part)));

export function namesIn(dir) {
  try { return fs.readdirSync(dir); } catch { return []; }
}

/** List an external state folder without keeping its contents in the home folder. */
export function listStateFolder(env, dir) {
  try {
    const resolved = path.resolve(dir);
    const root = path.join(homeDir(env ?? {}), '.quotemem');
    if (path.dirname(resolved) === root || resolved === root) return true;
    const key = createHash('sha256').update(JSON.stringify(resolved)).digest('hex').slice(0, 16);
    const file = path.join(root, 'folders', `${key}.json`);
    if (!fs.existsSync(file)) writeFileAtomic(file, JSON.stringify({ version: 1, dir: resolved }));
    return true;
  } catch {
    return false;
  }
}

/** The standard plugin folders and state folders hooks have explicitly listed. */
export function stateFolders(own, env) {
  const dirs = new Set([own]);
  const add = (dir) => {
    if (holdsState(dir)) dirs.add(path.resolve(dir));
  };
  const named = String(env?.QUOTEMEM_STATE_DIR ?? '').trim();
  if (named) dirs.add(path.resolve(named));
  const home = homeDir(env ?? {});
  const root = path.join(home, '.quotemem');
  for (const name of namesIn(root)) add(path.join(root, name));
  const codex = String(env?.CODEX_HOME ?? '').trim();
  add(path.join(codex ? path.resolve(codex) : path.join(home, '.codex'), 'quotemem'));
  const claude = String(env?.CLAUDE_CONFIG_DIR ?? '').trim();
  const bases = new Set([path.join(home, '.claude'), ...(claude ? [path.resolve(claude)] : [])]);
  for (const base of bases) {
    const data = path.join(base, 'plugins', 'data');
    for (const name of namesIn(data)) add(path.join(data, name, 'state'));
  }
  const listed = path.join(root, 'folders');
  for (const name of namesIn(listed)) {
    if (name.length !== 21 || !name.endsWith('.json')
        || ![...name.slice(0, 16)].every((character) => '0123456789abcdef'.includes(character))) continue;
    const dir = readJson(path.join(listed, name))?.dir;
    if (typeof dir === 'string' && path.isAbsolute(dir)) add(dir);
  }
  return [...dirs];
}
