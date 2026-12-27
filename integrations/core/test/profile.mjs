// Loaded once in each test process, including files run directly with the shared helpers.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

/** A private temp folder, removed at exit. */
export function tempDir(prefix = 'qm-core-') {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  process.on('exit', () => {
    try {
      fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 });
    } catch { /* A detached writer can leave a temp file for the OS. */ }
  });
  return dir;
}

const home = tempDir('qm-profile-');
for (const key of Object.keys(process.env)) {
  if (key.startsWith('QUOTEMEM_') && key !== 'QUOTEMEM_CODEX_BIN') delete process.env[key];
}
for (const key of [
  'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'CLAUDE_CONFIG_DIR', 'CODEX_HOME',
  'WORKBUDDY_CONFIG_DIR', 'CODEBUDDY_CONFIG_DIR', 'DEVIN_PROJECT_DIR', 'UV_TOOL_BIN_DIR',
]) delete process.env[key];

Object.assign(process.env, { HOME: home, USERPROFILE: home, QUOTEMEM_AUTOSTART: '0' });
if (process.platform === 'win32') {
  process.env.APPDATA = path.join(home, 'AppData', 'Roaming');
  process.env.LOCALAPPDATA = path.join(home, 'AppData', 'Local');
}
