import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

/**
 * The stdio server paired with embedded hooks. The caller supplies the same
 * isolated environment as HookMemory and keeps one client per chat.
 */
export function hookToolServer(env, session) {
  const server = ['../server.mjs', '../dsh/server.mjs']
    .map(name => fileURLToPath(new URL(name, import.meta.url)))
    .find(file => existsSync(file));
  if (!server) return null;
  return {
    command: process.execPath,
    args: [server],
    env: { ...env, QUOTEMEM_AUTO: '1', QUOTEMEM_SESSION_ID: session },
  };
}
