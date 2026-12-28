// Each host keeps its installed script. A newer script runs in the same process,
// with the same command line, input stream and host deadline.
import fs from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { activeEntry } from './release.mjs';

const COMMAND = 'quotemem-command';

function launched() {
  try {
    return process.argv[1] ? fs.realpathSync(process.argv[1]) : null;
  } catch {
    return null;
  }
}

/** A script run directly, through an npm symlink or by an installed copy. */
export function isCommand(source) {
  const url = new URL(source);
  if (url.searchParams.has(COMMAND)) return true;
  try {
    return launched() === fs.realpathSync(fileURLToPath(url));
  } catch {
    return false;
  }
}

/** Permanent hook and MCP definitions must point at the installed package. */
export function installedPath(source, asset = source) {
  const file = fileURLToPath(asset);
  const program = launched();
  if (program?.endsWith(path.sep + path.join('integrations', 'cli', 'quotemem.mjs'))) {
    const adapter = path.basename(path.dirname(file));
    return path.resolve(path.dirname(program), '..', adapter, path.basename(file));
  }
  // The Codex installer can also run directly from its own plugin folder.
  if (program && new URL(source).searchParams.has(COMMAND)) {
    return path.join(path.dirname(program), path.basename(file));
  }
  return file;
}

/** Once a command starts, an error must never cause the installer to run it again. */
export async function loadEntry(name, source) {
  const url = new URL(source);
  if (url.protocol !== 'file:' || url.searchParams.has(COMMAND)) return null;
  const file = activeEntry(`integrations/${name}`);
  if (!file || file === fileURLToPath(url)) return null;
  const target = pathToFileURL(file);
  target.search = url.search;
  if (isCommand(source)) {
    target.searchParams.set(COMMAND, '1');
    return import(target.href);
  }
  return import(target.href).catch(() => null);
}

/** OpenClaw and Cordis register synchronously. Some runtimes cannot require ESM. */
export function requireEntry(name) {
  const file = activeEntry(`integrations/${name}`);
  if (!file) return null;
  try {
    return createRequire(import.meta.url)(file);
  } catch {
    return null;
  }
}
