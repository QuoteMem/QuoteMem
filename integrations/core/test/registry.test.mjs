import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { test } from 'node:test';
import { gzipSync } from 'node:zlib';

import { fetchRelease, latestRelease, registryReleases } from '../registry.mjs';
import { sealRelease } from '../release.mjs';
import { listen, tempDir, WINDOWS_ENV } from './helpers.mjs';

const version = '1.0.2';
const registryTarball = `/npm/quotemem/-/quotemem-${version}.tgz`;
const date = '2025-01-03T03:45:00.000Z';
const manifest = JSON.stringify({
  name: 'quotemem', version, scripts: {
    postinstall: 'node -e "require(\'node:fs\').writeFileSync(\'ran\', \'bad\')"',
  },
});

function entry(name, body = '', type = '0') {
  const header = Buffer.alloc(512);
  const content = Buffer.from(body);
  header.write('package/' + name);
  header.write('0000644', 100);
  header.write(content.length.toString(8).padStart(11, '0'), 124);
  header.fill(32, 148, 156);
  header.write(type, 156);
  header.write('ustar\x0000', 257);
  const sum = header.reduce((n, byte) => n + byte, 0);
  header.write(sum.toString(8).padStart(6, '0') + '\0 ', 148);
  return Buffer.concat([header, content, Buffer.alloc((512 - content.length % 512) % 512)]);
}

function archive(...files) {
  return gzipSync(Buffer.concat([entry('package.json', manifest), ...files, Buffer.alloc(1024)]));
}

async function stub(t, transport) {
  const home = tempDir('qm registry ');
  const env = {
    ...WINDOWS_ENV, PATH: process.env.PATH, HOME: home, USERPROFILE: home, APPDATA: home,
    npm_config_userconfig: path.join(home, '.npmrc'),
    npm_config_globalconfig: path.join(home, 'global'),
  };
  if (transport === 'curl') {
    env.npm_config_cafile = env.npm_config_userconfig;
    t.mock.method(globalThis, 'fetch', () => { throw new Error('expected curl'); });
  }
  const requests = [];
  const redirects = new Map();
  const item = { name: 'quotemem', version, dist: { tarball: 'package.tgz' } };
  const document = {
    name: 'quotemem', 'dist-tags': { latest: version },
    time: { [version]: date }, versions: { [version]: item },
  };
  let bytes;
  const server = http.createServer((req, res) => {
    requests.push(req.url);
    assert.equal(req.method, 'GET');
    assert.equal(req.headers.authorization, undefined);
    if (redirects.has(req.url)) {
      res.writeHead(302, { location: redirects.get(req.url) }).end('redirect\n');
    } else if (req.url === '/npm/quotemem' || req.url === '/document') {
      res.end(JSON.stringify(document));
    } else if (req.url === '/npm/package.tgz') res.end(bytes);
    else res.writeHead(404).end();
  });
  const port = await listen(server);
  t.after(() => {
    server.closeAllConnections();
    server.close();
  });
  const url = 'http://127.0.0.1:' + port;
  fs.writeFileSync(env.npm_config_userconfig, 'registry=' + url + '/npm\n');
  function publish(data) {
    bytes = data;
    item.dist.integrity = 'sha512-' + createHash('sha512').update(data).digest('base64');
  }
  publish(archive(entry('integrations/core/index.mjs', 'export const en = true;')));
  return { document, env, home, item, publish, redirects, requests, server, url };
}

test('npm settings select the package document and the verified tar without scripts', async (t) => {
  const { env, home, item, requests } = await stub(t);
  const release = await latestRelease(env);
  assert.deepEqual(release, {
    version, publishedAt: Date.parse(date), deprecated: false, integrity: item.dist.integrity,
  });
  assert.deepEqual(requests, ['/npm/quotemem']);
  const stage = tempDir();
  await fetchRelease(release, stage, env);
  sealRelease(stage, release.version);
  assert.deepEqual(requests, ['/npm/quotemem', '/npm/package.tgz']);
  assert.equal(fs.readFileSync(path.join(stage, 'package.json'), 'utf8'), manifest);
  const core = path.join(stage, 'integrations/core/index.mjs');
  assert.equal(fs.readFileSync(core, 'utf8'), 'export const en = true;');
  for (const dir of [home, stage]) assert.equal(fs.existsSync(path.join(dir, 'ran')), false);
});

test('offline, deprecated and invalid records do not fetch a package', async (t) => {
  const { document, env, item, requests } = await stub(t);
  await assert.rejects(latestRelease({ ...env, npm_config_offline: 'true' }), {
    code: 'network', message: 'network',
  });
  assert.deepEqual(requests, []);
  item.deprecated = 'Withdrawn';
  const release = await latestRelease(env);
  assert.equal(release.deprecated, true);
  await assert.rejects(fetchRelease(release, tempDir(), env), { code: 'package' });
  document.time[version] = '1';
  await assert.rejects(latestRelease(env), { code: 'package' });
  document['dist-tags'].latest = '../new';
  await assert.rejects(latestRelease(env), { code: 'package' });
  assert.ok(requests.every((name) => name === '/npm/quotemem'));
});

test('one document gives separate records for the latest and installed versions', async (t) => {
  const { env, document, item, requests } = await stub(t);
  const newer = '1.0.3';
  document['dist-tags'].latest = newer;
  document.versions[newer] = { ...item, version: newer, deprecated: true };
  document.time[newer] = date;
  document.versions['1.0.1'] = item;
  const { latest, get } = await registryReleases(env);
  assert.equal(latest.version, newer);
  assert.equal(latest.deprecated, true);
  assert.equal(get('1.0.1'), null);
  assert.equal(get('1.0.0'), null);
  const installed = get(version);
  assert.equal(installed.deprecated, false);
  await fetchRelease(installed, tempDir(), env);
  assert.deepEqual(requests, ['/npm/quotemem', '/npm/package.tgz']);
});

test('a configured npm HTTPS proxy receives the request and errors stay private', async (t) => {
  const { env, server, url } = await stub(t);
  const destinations = [];
  server.on('connect', (request, socket) => {
    destinations.push(request.url);
    socket.end('HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n');
  });
  await assert.rejects(latestRelease({
    ...env, npm_config_registry: 'https://registry.invalid/', npm_config_https_proxy: url,
  }), { code: 'network', message: 'network' });
  assert.deepEqual(destinations, ['registry.invalid:443']);
});

test('the first request stays within the unauthenticated registry path', async (t) => {
  const { env, item, requests, url } = await stub(t);
  for (const tarball of ['../outside', url.replace('//', '//user@') + '/npm/package.tgz']) {
    item.dist.tarball = tarball;
    await assert.rejects(fetchRelease(await latestRelease(env), tempDir(), env), {
      code: 'network', message: 'network',
    });
  }
  assert.deepEqual(requests, ['/npm/quotemem', '/npm/quotemem']);
});

for (const transport of ['fetch', 'curl']) {
  test(`${transport} follows the mirror and verifies the redirected bytes`, async (t) => {
    const { env, item, publish, redirects, requests, url } = await stub(t, transport);
    item.dist.tarball = 'https://another.invalid/package.tgz';
    redirects.set('/npm/quotemem', '../document');
    redirects.set(registryTarball, url + '/npm/package.tgz');
    const release = await latestRelease(env);
    const stage = tempDir();
    await fetchRelease(release, stage, env);
    assert.equal(fs.readFileSync(path.join(stage, 'package.json'), 'utf8'), manifest);
    assert.deepEqual(requests, ['/npm/quotemem', '/document', registryTarball, '/npm/package.tgz']);
    publish(archive(entry('untrusted.mjs', 'changed')));
    const empty = tempDir();
    await assert.rejects(fetchRelease(release, empty, env), { code: 'integrity' });
    assert.deepEqual(fs.readdirSync(empty), []);
  });

  test(`${transport} bounds redirects and refuses user info and off-registry HTTP`, async (t) => {
    const { env, redirects, requests, url } = await stub(t, transport);
    redirects.set('/npm/quotemem', '/one');
    redirects.set('/one', '/two');
    redirects.set('/two', '/document');
    assert.equal((await latestRelease(env)).version, version);
    const allowed = ['/npm/quotemem', '/one', '/two', '/document'];
    assert.deepEqual(requests, allowed);
    requests.length = 0;
    redirects.set('/document', '/four');
    await assert.rejects(latestRelease(env), { code: 'network', message: 'network' });
    assert.deepEqual(requests, allowed);
    const other = await stub(t);
    for (const address of [url.replace('//', '//user@'), other.url]) {
      requests.length = 0;
      redirects.set('/one', address + '/document');
      await assert.rejects(latestRelease(env), { code: 'network', message: 'network' });
      // Newer curl leaves user info out of the address it reports, so none can be sent.
      const bare = transport === 'curl' && address !== other.url && requests.length > 2;
      const visited = bare ? ['/npm/quotemem', '/one', '/document', '/four']
        : ['/npm/quotemem', '/one'];
      assert.deepEqual(requests, visited);
      assert.deepEqual(other.requests, []);
    }
  });
}

test('an HTTPS redirect cannot step down to HTTP even on loopback', async (t) => {
  const { env, requests, url } = await stub(t);
  const visited = [];
  t.mock.method(globalThis, 'fetch', (target, options) => {
    visited.push([target.href, options.redirect]);
    const location = visited.length === 1 ? 'https://cdn.invalid/doc' : url + '/document';
    return Response.redirect(location);
  });
  env.npm_config_registry = 'https://registry.invalid/';
  await assert.rejects(latestRelease(env), { code: 'network', message: 'network' });
  assert.deepEqual(visited, [
    ['https://registry.invalid/quotemem', 'manual'], ['https://cdn.invalid/doc', 'manual'],
  ]);
  assert.deepEqual(requests, []);
});

test('a valid digest cannot authorize an unsafe archive', async (t) => {
  const { env, publish } = await stub(t);
  const stage = tempDir();
  const badHeader = entry('abc');
  badHeader[8] ^= 1;
  const cases = [
    entry('../escape'), entry('integrations/../escape'), entry('a\\b'), entry('C:bad'),
    entry('CON.txt'), entry('a./b'), entry('PACKAGE.JSON'), entry('link', '', '2'),
    entry('hard', '', '1'), entry('extended', '', 'x'), badHeader,
    entry('large', Buffer.alloc(4 * 1024 * 1024 + 1)),
    Buffer.concat(Array.from({ length: 2048 }, (_, i) => entry(String(i)))),
  ];
  for (const bad of cases) {
    publish(archive(bad));
    await assert.rejects(fetchRelease(await latestRelease(env), stage, env), { code: 'package' });
    assert.deepEqual(fs.readdirSync(stage), []);
  }
});

test('the staged manifest must match the registry version before publication', async (t) => {
  const { env, publish } = await stub(t);
  const stage = tempDir();
  const pkg = JSON.stringify({ name: 'quotemem', version: '1.0.1' });
  publish(gzipSync(Buffer.concat([entry('package.json', pkg), Buffer.alloc(1024)])));
  const release = await latestRelease(env);
  await fetchRelease(release, stage, env);
  assert.throws(() => sealRelease(stage, release.version));
});

test('without npm the user file and environment select the same local registry', async (t) => {
  const { env, requests, url } = await stub(t);
  env.PATH = tempDir();
  fs.writeFileSync(env.npm_config_globalconfig, 'offline=true\n');
  const file = env.npm_config_userconfig;
  delete env.npm_config_userconfig;
  fs.writeFileSync(file, [
    '# personal settings', 'offline=false', 'registry = "' + url + '/npm/"',
    'noproxy[]=localhost', 'noproxy[]=127.0.0.1', '',
  ].join('\n'));
  const release = await latestRelease(env);
  assert.equal(release.version, version);
  await fetchRelease(release, tempDir(), env);
  fs.writeFileSync(file, 'registry = ' + url + '/different\n');
  await latestRelease({ ...env, NPM_CONFIG_REGISTRY: url + '/npm', NPM_CONFIG_OFFLINE: 'false' });
  await assert.rejects(latestRelease(env), { code: 'network' });
  assert.deepEqual(requests, ['/npm/quotemem', '/npm/package.tgz', '/npm/quotemem']);
});

test('without npm unsafe settings never fall through to another registry', async (t) => {
  const { env } = await stub(t);
  env.PATH = tempDir();
  delete env.npm_config_globalconfig;
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw new Error('unexpected'); });
  const file = env.npm_config_userconfig;
  for (const text of [
    'registry', 'registry=', 'registry[]=https://registry.invalid', 'registry=not a URL',
    'registry=http://registry.invalid/', 'registry="unclosed', 'offline=true',
    'registry=https://registry.invalid\0', 'cafile=', 'registry=${UNSET}',
  ]) {
    fs.writeFileSync(file, text);
    await assert.rejects(latestRelease(env), { code: 'network', message: 'network' });
  }
  await assert.rejects(latestRelease({ ...env, npm_config_userconfig: file + '.missing' }), {
    code: 'network',
  });
  assert.equal(fetch.mock.callCount(), 0);
});

test('without npm a clean profile uses the public package document', async (t) => {
  const { document } = await stub(t);
  const home = tempDir();
  const calls = [];
  t.mock.method(globalThis, 'fetch', (url) => {
    calls.push(url.href);
    return Response.json(document);
  });
  const clean = { ...WINDOWS_ENV, HOME: home, USERPROFILE: home, PATH: tempDir() };
  assert.equal((await latestRelease(clean)).version, version);
  assert.deepEqual(calls, ['https://registry.npmjs.org/quotemem']);
});
