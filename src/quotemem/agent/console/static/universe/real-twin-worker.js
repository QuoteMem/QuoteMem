/* QuoteMem memory universe: the worker that makes a real place's pictures small (real-twin.js starts it
   through real-grow.js's createGrower; the jobs are real-twin-blocks.js). A message {id, job, args} is
   answered by {id, out} with its arrays handed over, not copied, or by {id, error}. */

import { JOBS } from "./real-twin-blocks.js";
import { buffersOf } from "./real-grow.js";

self.onmessage = async ({ data: { id, job, args } }) => {
  try {
    const out = await JOBS[job](...args);
    self.postMessage({ id, out }, buffersOf(out));
  } catch (e) { self.postMessage({ id, error: String((e && e.stack) || e) }); }
};
self.postMessage({ ready: true });
