// A loopback request from the Windows address lookup in autostart.mjs.
import { createHmac, randomBytes } from 'node:crypto';
import http from 'node:http';
import { workerData } from 'node:worker_threads';

const { nonce, result, url } = workerData;
const challenge = randomBytes(16).toString('hex');
const want = createHmac('sha256', nonce).update('quotemem-address-proof\0' + challenge).digest('hex');
const matched = await new Promise((resolve) => {
  const request = http.get(url + '/agent/listener', {
    agent: false,
    headers: { 'x-quotemem-challenge': challenge },
  }, (response) => {
    resolve(response.statusCode === 200 && response.headers['x-quotemem-address-proof'] === want);
    response.destroy();
  });
  request.on('error', () => resolve(false));
});
Atomics.store(result, 0, matched ? 1 : -1);
Atomics.notify(result, 0);
