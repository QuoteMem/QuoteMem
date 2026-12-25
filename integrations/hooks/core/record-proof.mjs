// A loopback request from the Windows address lookup in autostart.mjs
// (recordProof): it says that it runs, then what the listener answered.
import { createHmac, randomBytes } from 'node:crypto';
import http from 'node:http';
import { workerData } from 'node:worker_threads';

const { codes, nonce, state, url } = workerData;
const say = (code) => {
  Atomics.store(state, 0, code);
  Atomics.notify(state, 0);
};
say(codes.asking);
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
say(matched ? codes.proved : codes.refused);
