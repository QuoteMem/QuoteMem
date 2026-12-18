import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { tempDir } from '../../core/test/helpers.mjs';
import { cmdSetup, fitsStore, LOCAL_MODEL, modelsLine, presetOf, serialize } from '../service.mjs';
import { formValues } from '../setup-ui.mjs';

test('desktop local choice keeps chat settings and removes obsolete remote embedding fields', () => {
  const remote = formValues({ preset: 'fast', key: 'stub' }, {}).values;
  const local = formValues({ preset: 'local', key: '' }, remote).values;
  assert.equal(presetOf(local), 'local');
  assert.equal(local.QUOTEMEM_CHAT_API_KEY, 'stub');
  assert.equal(local.QUOTEMEM_EMBED_MODEL, LOCAL_MODEL);
  assert.equal(local.QUOTEMEM_EMBED_PROVIDER, 'local');
  const text = serialize(local, remote);
  assert.doesNotMatch(text, /QUOTEMEM_EMBED_(BASE_URL|API_KEY)=/);
  assert.match(modelsLine(local), /on this computer/);
  assert.doesNotMatch(serialize(remote, local), /EMBED_PROVIDER=local/);
  const custom = formValues({ preset: 'custom', chatUrl: 'https://example.org/v1',
    chatModel: 'custom-chat', chatKey: 'stub', local: true }, {}).values;
  assert.equal(custom.QUOTEMEM_EMBED_PROVIDER, 'local');
  assert.equal(custom.QUOTEMEM_EMBED_API_KEY, undefined);
});

test('terminal local choice needs only chat credentials and respects the existing binding', async () => {
  const dir = tempDir('qm-local-');
  const env = { HOME: dir, USERPROFILE: dir, DASHSCOPE_API_KEY: 'stub' };
  const flags = { yes: true, preset: 'local', 'no-check': true, user: 'example' };
  const output = { write() {} };
  assert.equal(await cmdSetup(flags, { env, output, echo: output }), 0);
  const file = path.join(dir, '.quotemem', 'service.env');
  const before = fs.readFileSync(file, 'utf8');
  assert.match(before, /QUOTEMEM_EMBED_PROVIDER=local/);
  assert.doesNotMatch(before, /QUOTEMEM_EMBED_API_KEY=/);
  const store = path.join(dir, '.local', 'share', 'quotemem');
  fs.mkdirSync(store, { recursive: true });
  const binding = path.join(store, 'agent.json');
  for (const [model, size] of [['other', 1024], [LOCAL_MODEL, 2048]]) {
    fs.writeFileSync(binding, JSON.stringify({ embedding_model: model, embedding_dimensions: size }));
    assert.equal(await cmdSetup({ ...flags, user: 'new' }, { env, output, echo: output }), 2);
    assert.equal(fs.readFileSync(file, 'utf8'), before);
  }
  fs.writeFileSync(binding, JSON.stringify({ embedding_model: LOCAL_MODEL, embedding_dimensions: 1024 }));
  assert.ok(fitsStore(store, formValues({ preset: 'local', key: 'stub' }, {}).values, {}));
});
