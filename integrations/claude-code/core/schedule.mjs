// The hook only wakes the updater. All network and service decisions run in the child.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { SERVICE_RELEASE } from './autostart.mjs';
import { readJson } from './lock.mjs';
import { alive, homeDir, spawnDetachedAsync } from './proc.mjs';
import { inClone, newer, readUpdate } from './release.mjs';

const updater = fileURLToPath(new URL('./update.mjs', import.meta.url));
export const DAY = 86_400_000;
export const QUIET = 30 * 60_000;

const node = /^(node(js)?|bun)(\.exe)?$/i.test(path.basename(process.execPath))
  ? process.execPath : null;

export function scheduleUpdate(settings, env = process.env, { hook = false, runtime = node } = {}) {
  if (inClone) return;
  const dir = path.join(homeDir(env), '.quotemem');
  if (!settings?.localService?.configured || settings.localService.dir !== dir) return;
  try {
    const record = readJson(path.join(dir, 'service.lock'));
    const replacing = newer(SERVICE_RELEASE, record?.release);
    if (hook && replacing) {
      fs.writeFileSync(path.join(dir, 'update-hook'), '', { mode: 0o600 });
    }
    if (!runtime) return;
    const wake = readJson(path.join(dir, 'update-wake.json'));
    const now = Date.now();
    const state = readUpdate(dir);
    if (state.state === 'switching') {
      // Leave command line checks and stale lock recovery to the detached child.
      const owner = readJson(path.join(dir, 'update.lock'));
      if (owner?.pid > 0 && alive(owner.pid) && wake?.after > now) return;
    } else if (wake?.after > now && wake.after - now < 2 * DAY
        && !newer(SERVICE_RELEASE, wake.release)) return;
    if (!wake && !replacing && state.checked_at + DAY > now
        && !['ready', 'switching'].includes(state.state)) return;
    const control = readJson(path.join(dir, 'lifecycle.json'));
    if (control?.paused && state.state !== 'switching') return;
    // No hook waits on PowerShell or on an updater. The child claims update.lock.
    const args = [updater, '--background', control?.epoch || '-'];
    const childEnv = { ...env };
    delete childEnv.NODE_OPTIONS;
    spawnDetachedAsync(runtime, args, { env: childEnv, cwd: dir, wait: false })
      .then((child) => {
        child.on?.('error', () => {});
        child.unref?.();
      }).catch(() => {});
  } catch {
    // A later session can try again.
  }
}
