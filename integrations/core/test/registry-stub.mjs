import { createHash } from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';

import { npm } from '../../check_imports.mjs';
import { SERVICE_RELEASE } from '../autostart.mjs';
import { DAY } from '../schedule.mjs';
import { HANG_MS, WINDOWS_ENV, listen } from './helpers.mjs';

export const next = SERVICE_RELEASE.replace(
  /(\d+)\.\d+$/, (_, minor) => (Number(minor) + 1) + '.0');

function pack(home) {
  const cwd = path.join(home, 'source');
  const core = path.join(cwd, 'integrations/core');
  fs.mkdirSync(core, { recursive: true });
  fs.writeFileSync(path.join(cwd, 'package.json'), JSON.stringify({
    name: 'quotemem', version: next,
  }));
  for (const name of ['autostart', 'release', 'update']) {
    fs.writeFileSync(path.join(core, name + '.mjs'), 'export {};\n');
  }
  npm(['pack', '--ignore-scripts', '--offline', '--silent'], {
    cwd, timeout: HANG_MS, stdio: ['ignore', 'pipe', 'pipe'],
    env: {
      ...WINDOWS_ENV, HOME: home, USERPROFILE: home, PATH: process.env.PATH,
      npm_config_cache: path.join(home, 'npm-cache'), npm_config_update_notifier: 'false',
    },
  });
  return fs.readFileSync(path.join(cwd, 'quotemem-' + next + '.tgz'));
}

export async function stubRegistry(t, home, {
  archive = false, age = 2 * DAY, deprecated, hold,
} = {}) {
  const bytes = archive ? pack(home) : null;
  const dist = { tarball: 'package.tgz' };
  if (bytes) dist.integrity = 'sha512-' + createHash('sha512').update(bytes).digest('base64');
  const document = {
    name: 'quotemem', 'dist-tags': { latest: next },
    versions: { [next]: { name: 'quotemem', version: next, deprecated, dist } },
    time: { [next]: new Date(Date.now() - age).toISOString() },
  };
  const requests = [];
  const registry = http.createServer(async (req, res) => {
    requests.push(req.url);
    await hold;
    if (req.url === '/quotemem') res.end(JSON.stringify(document));
    else if (req.url === '/package.tgz' && bytes) res.end(bytes);
    else res.writeHead(404).end();
  });
  const url = 'http://127.0.0.1:' + await listen(registry);
  t.after(() => new Promise((resolve) => {
    registry.closeAllConnections();
    registry.close(resolve);
  }));
  return { url, requests, document };
}
