// The download of the local embedding model, as the programs that wait for it see it.
//
// `quotemem check` or the memory service downloads (src/quotemem/agent/model_cache.py) and writes
// every second how far it is to ~/.quotemem-models/download.json, until it ends. It also decides
// when to give up. A wait here only has to go on while that file changes.
import fs from 'node:fs';
import path from 'node:path';

import { homeOf } from '../core/autostart.mjs';

/** A file not written for this long is what a program that was ended left. */
const FRESH_MS = 15_000;
const MAX_BYTES = 4096;

const newsFile = (env) => path.join(homeOf(env), '.quotemem-models', 'download.json');

function changedAt(env) {
  try {
    return fs.statSync(newsFile(env)).mtimeMs;
  } catch {
    return null;
  }
}

/**
 * How far the running download is, or null without one.
 * @returns {{name: string, source: string, received: number, size: number, rate: number|null,
 *   retryIn: number|null, text: string}|null} bytes, bytes per second, and the seconds until the
 *   next try while no source answers; `text` says it in one English line.
 */
export function modelDownload(env) {
  try {
    const file = newsFile(env);
    const stat = fs.statSync(file);
    if (!stat.isFile() || stat.size > MAX_BYTES || Math.abs(Date.now() - stat.mtimeMs) > FRESH_MS) return null;
    const news = JSON.parse(fs.readFileSync(file, 'utf8'));
    const texts = [news.name, news.source, news.text];
    if (!texts.every((value) => typeof value === 'string') || !(news.size > 0) || !(news.received >= 0)) return null;
    const number = (value) => (Number.isFinite(value) ? value : null);
    return { name: news.name, source: news.source, received: news.received, size: news.size, rate: number(news.rate), retryIn: number(news.retry_in), text: news.text };
  } catch {
    return null;
  }
}

/**
 * A wait that begins again on download news or another completed opening step.
 * @returns {{advance: Function, over: (next?: number) => boolean}} Reset the wait or check
 *   whether it ends within `next` milliseconds.
 */
export function downloadWait(env, waitMs) {
  let from = performance.now();
  let seen = changedAt(env);
  return {
    advance() { from = performance.now(); },
    over(next = 0) {
      const at = changedAt(env);
      if (at !== null && at !== seen) {
        seen = at;
        from = performance.now();
      }
      return performance.now() + next > from + waitMs;
    },
  };
}
