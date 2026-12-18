/* QuoteMem memory universe: the real skin's loading, so that the page never stops (imported by
   real-env.js, real.js and the worker).

   createGrower(count, open, jobs) → grower: run(job, ...args) → Promise of the job's plain data (real-grow-jobs.js, or `jobs`),
     made in one of `count` module workers (two; `open` starts one); where a browser starts none, on the page, a job at a time.
     stop() ends the workers (after the last job; a later run starts them again).
   createArrivals({renderer, scene, camera, target, gone}) → arrivals: bring(objects) → Promise:
     they are in the scene but not drawn until their pictures are decoded and sent to the GPU and their
     shaders are compiled, a little in each task; then they are drawn together. picture(texture) does
     the first half for one picture, compile(objects, into) the second for what draws into `into`. work(fn, rank) runs one piece of
     page work in a task of its own, the highest rank first (the place, then its people, then the rest).
   buffersOf(data) → the array buffers in plain data, each once. slices(total, budget, step) → runs
     step(i) for i in 0..total-1 and returns a promise, yielding whenever `budget` ms have gone. */

export function buffersOf(data, out = new Set()) {
  if (!data || typeof data !== "object") { return [...out]; }
  if (ArrayBuffer.isView(data)) { out.add(data.buffer); } else { for (const v of Array.isArray(data) ? data : Object.values(data)) { if (v && typeof v === "object") { buffersOf(v, out); } } }
  return [...out];
}

const clock = () => performance.now();
// a task of its own: a message, so a busy page comes back to it sooner than to a timer
const breath = () => new Promise((resolve) => { const c = new MessageChannel(); c.port1.onmessage = () => { c.port1.close(); resolve(); }; c.port2.postMessage(0); });

export async function slices(total, budget, step, now = clock, rest = breath) {
  let t = now();
  for (let i = 0; i < total; i++) {
    step(i);
    if (i < total - 1 && now() - t >= budget) { await rest(); t = now(); }
  }
}

export function createGrower(count = 2, open = () => new Worker(new URL("./real-grow-worker.js", import.meta.url), { type: "module" }), jobs = () => import("./real-grow-jobs.js")) {
  let workers = []; let next = 1; let broken = typeof Worker === "undefined"; let turn = Promise.resolve();
  const waiting = new Map(); // id → {resolve, reject, w, again}
  const onPage = (job, args) => { // no worker: the same job here, one a task
    const run = turn.then(breath).then(jobs).then(({ JOBS }) => JOBS[job](...args));
    turn = run.catch(() => {});
    return run;
  };
  function start() {
    for (let i = 0; i < count; i++) {
      const w = { port: open(), load: 0 };
      w.port.onmessage = ({ data }) => {
        const job = waiting.get(data.id);
        if (!job) { return; }
        waiting.delete(data.id); w.load -= 1;
        if (data.error) { job.reject(new Error(data.error)); } else { job.resolve(data.out); }
      };
      // the script did not start (an old browser, a refused worker): every waiting job runs here instead
      w.port.onerror = (e) => { if (e.preventDefault) { e.preventDefault(); } broken = true; stop(); for (const [id, job] of [...waiting]) { waiting.delete(id); job.again(); } };
      workers.push(w);
    }
  }
  function stop() { workers.forEach((w) => w.port.terminate()); workers = []; }
  return {
    run(job, ...args) {
      if (!broken && !workers.length) { try { start(); } catch (e) { broken = true; stop(); } }
      if (broken) { return onPage(job, args); }
      return new Promise((resolve, reject) => {
        const w = workers.reduce((a, b) => (b.load < a.load ? b : a)); const id = next++;
        w.load += 1;
        waiting.set(id, { resolve, reject, again: () => onPage(job, args).then(resolve, reject) });
        w.port.postMessage({ id, job, args });
      });
    },
    stop,
  };
}

// every picture a material draws with, also those in uniforms of its own
function picturesOf(object) {
  const out = new Set();
  object.traverse((o) => {
    for (const m of Array.isArray(o.material) ? o.material : o.material ? [o.material] : []) {
      for (const k in m) { if (m[k] && m[k].isTexture) { out.add(m[k]); } }
      for (const u of Object.values(m.uniforms || {})) { if (u.value && u.value.isTexture) { out.add(u.value); } }
      for (const t of m.userData.pictures || []) { if (t) { out.add(t); } }
    }
  });
  return out;
}

export function createArrivals({ renderer, scene, camera, target, gone = () => false }) {
  const line = []; let running = false; // the pieces of page work waiting, the pressing ones first
  const sent = new WeakMap(); // texture → its promise
  async function drain() {
    running = true;
    while (line.length) {
      await breath();
      let at = 0;
      for (let i = 1; i < line.length; i++) { if (line[i].rank > line[at].rank) { at = i; } }
      const [job] = line.splice(at, 1);
      try { job.resolve(gone() ? undefined : job.fn()); } catch (e) { job.reject(e); }
    }
    running = false;
  }
  function work(fn, rank = 0) {
    return new Promise((resolve, reject) => { line.push({ fn, rank, resolve, reject }); if (!running) { drain(); } });
  }
  // a picture decoded off the page's thread, then sent to the GPU in a task of its own; one still on its
  // way is waited for a while (one that never comes leaves the plain colour)
  function picture(t, rank = 0) { if (!sent.has(t)) { sent.set(t, send(t, rank)); } return sent.get(t); }
  async function send(t, rank) {
    if (t.isRenderTargetTexture) { return; }
    for (let i = 0; i < 200 && !(t.version > 0 && t.image) && !gone(); i++) { await new Promise((r) => setTimeout(r, 40)); }
    if (gone() || !(t.version > 0 && t.image)) { return; }
    if (typeof t.image.decode === "function") { await t.image.decode().catch(() => {}); }
    await work(() => renderer.initTexture(t), rank);
  }
  // the shaders of these objects compiled for what they draw into (`into`: a render target, or null for the
  // canvas), each material in its own task: building a shader's source takes the page a few milliseconds
  async function compile(objects, into, rank = 0, lit = scene) {
    const list = []; const seen = new Set(); const compiled = [];
    objects.forEach((object) => object.traverse((o) => {
      if (!o.material) { return; }
      const key = (Array.isArray(o.material) ? o.material : [o.material]).map((m) => m.uuid).join() + [o.isSkinnedMesh, o.isInstancedMesh, Boolean(o.instanceColor), o.receiveShadow].join();
      if (!seen.has(key)) { seen.add(key); list.push(o); }
    }));
    await Promise.all(list.map((o) => work(() => {
      const was = renderer.getRenderTarget();
      renderer.setRenderTarget(into);
      const kids = o.children; o.children = []; // this one alone, not what hangs under it
      try { compiled.push(renderer.compileAsync(o, camera, lit)); } finally { o.children = kids; renderer.setRenderTarget(was); }
    }, rank)));
    await Promise.all(compiled);
  }
  return {
    work, picture, compile,
    async bring(objects, rank = 0, revealAfter) {
      const all = Array.isArray(objects) ? objects : [objects];
      all.forEach((o) => { o.visible = false; });
      await Promise.all(all.flatMap((o) => [...picturesOf(o)]).map((t) => picture(t, rank)));
      await compile(all, target(), rank);
      if (revealAfter) { await revealAfter; }
      if (!gone()) { all.forEach((o) => { o.visible = true; }); }
    },
  };
}
