// A local report can supply version numbers, never arbitrary display text or URLs.
import fs from 'node:fs';
import path from 'node:path';

import { homeDir } from './proc.mjs';
import { newer, readUpdate } from './release.mjs';

// Only a native message to the person may take this notice. The console uses the same receipt.
export function takeUpdateNotice(env, words) {
  const dir = path.join(homeDir(env), '.quotemem');
  const { updated: change } = readUpdate(dir);
  if (!change || !newer(change.to, change.from) || !change.at || change.at >= 253402300800000) {
    return null;
  }
  try {
    const seen = path.join(dir, `updated-${change.to}.seen`);
    fs.closeSync(fs.openSync(seen, 'wx', 0o600));
  } catch { return null; }
  const message = words?.updated ?? 'QuoteMem was updated from {from} to {to}. '
    + 'Turn off Automatic updates in Settings under Service.';
  return message.replace('{from}', change.from).replace('{to}', change.to);
}
