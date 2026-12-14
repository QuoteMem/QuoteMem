/* QuoteMem memory universe: where the islands of the Cloud Isles Memory web stand (numbers only: no
   drawing, no three.js).

   One plan for the whole store and every moment, in 3D and in 2D: an island has one place, one
   height and one line to each island it shares a bridge with. Nothing moves while time plays, so no
   bridge swings and no two islands come near each other at some date; islands and bridges only
   appear and grow. The user stands in the middle, the others around, nearer the more they share.

   What always holds, whatever the store (a crowded one only spreads wider until it does):
   - two islands keep GAP of the smaller one's radius between their rims, seen from above;
   - the straight line between two islands that share a bridge passes no third island.
   What it seeks: in the view the page opens with, air between the grass of any two islands (only a crowd
   may go without here and there); few bridges crossing, bridges of one island leaving it apart from each
   other, short bridges, the members of a shared plaza near each other, and in that view no name plate over
   another island or its figure. Where two bridges do cross, the islands' heights and how far a rope bridge
   hangs or a stone one arches put one deck CLEAR over the other.

   The plan is worked out from what the store holds (who shares how many memories with whom), not from
   the moment shown or the clock, with a fixed sequence of trials (first who sits next to whom, then
   the places themselves): the same store gives the same places on every visit. */

export const GAP = 0.6; // between two islands' rims, as a share of the smaller one's radius
export const CLEAR = 0.6; // the height one bridge keeps over another where they cross
const SPARE = 0.15; // ... and a little more where it can be had
const ROOM = 0.35; // between a bridge's side and an island it passes
const RING = 4.2; // between the rings a crowd stands in round the user
const HOME_RIM = 3.4; // from the user's rim to the nearest island's: a short bridge, its planks still apart
const LOW = -1; // the islands' heights: between LOW and HIGH (the user's: HOME_Y)
const HIGH = 0.9;
const HOME_Y = 0.95;
// a deck's own curve by kind (rope hangs, timber is level, stone rises), as a share of its length: the
// first is its look, the others are for a crossing that needs the room (always the same way)
export const CURVES = Object.freeze([[0.045, 0.03, 0.06, 0.08, 0.1], [0], [-0.025, -0.015, -0.04, -0.055, -0.07]]);
const CROWD = 30; // more islands than this: a crowd
const MEETS = 3; // ... in which a bridge between two others crosses, or leaves an island close beside, this many at the most
const HEAT = 1.2; // how readily the search first keeps a worse place
const STARTS = 4; // short searches from different first places
const AIR = 0.35; // between the grass of two islands on the opening view, in world units: side by side ...
const RISE = 0.9; // ... and one over the other (the farther one's rock shows between)
const HARD = 14; // a broken rule against one of the wishes below
const WISH = Object.freeze({ air: 10, cross: 4, crossHome: 2.6, fan: 5, far: 0.05, near: 0.06, push: 9, plate: 4, plates: 3, hide: 2 });
const WORK = 2.5e6; // pair tests of the search at the most, whatever the store's size
const LAST = 0.35; // the share of them for the longer search at the end

function lottery(seed) { // numbers from 0 to 1, the same sequence each time
  let s = seed >>> 0;
  return () => { s = (s + 0x6d2b79f5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
const growth = (n) => Math.log2(1 + Math.max(0, n));
// a point's distance to a line between two points
function offLine(ax, ay, bx, by, x, y) {
  const dx = bx - ax; const dy = by - ay;
  const q = ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy || 1e-9);
  const t = q < 0 ? 0 : q > 1 ? 1 : q;
  const ex = ax + t * dx - x; const ey = ay + t * dy - y;
  return Math.sqrt(ex * ex + ey * ey);
}

/* opts:
     nodes    [{r: the widest its grass gets, least: the narrowest, y: the height it would like, share: memories it shares with the
              user, plate: its name plate's width in px}]
     home     the user's index, or -1
     links    [{a, b, n: memories, width, kind, plaza: the radius of the plaza it would have instead}]: the
              pairs; keyOf(a, b): the key of that plaza
     groups   [{key, members, n: memories, r: the plaza's radius}]: the sets of three or more
     deep     how much deeper than wide the islands spread
     tilt, figure   the opening view's angle above the horizon (radians), a figure's height
     view     the window the opening view is worked out for: {w, h: px, tan: of half the lens's angle,
              side, top, bottom: what the islands may fill of it (as fitIsles of web.js), plateH: px}
   Places are in the plane: x to the right of the opening view, z away from it.
   → {x, z, y (per node), curve(a, b): a bridge's curve (undefined: no clear line, its memories lie on a
     plaza), plaza(key) → {x, y, z}, extend({nodes, links, groups}), stats} */
export function planIsles(opts) {
  const { home } = opts;
  const deep = opts.deep || 1;
  const sinT = Math.sin(opts.tilt || 0.38); const cosT = Math.cos(opts.tilt || 0.38);
  const figure = opts.figure || 1.7;
  const view = { w: 1280, h: 672, tan: 0.424, side: 0.95, top: 0.84, bottom: -0.9, plateH: 28, ...opts.view };
  const nodes = [...opts.nodes];
  const n0 = nodes.length;
  const room = n0 + 64; // (islands that join later)
  const X = new Float64Array(room); const Z = new Float64Array(room); const Y = nodes.map((p) => p.y);
  const stats = { islands: n0, links: opts.links.length, spread: 1, over: 0, near: 0, meet: 0, crossings: 0, low: 0, crowd: false };
  let links = [];
  let linksOf = [];
  function setLinks(list) {
    links = list.map((l) => ({ ...l, home: l.a === home || l.b === home }));
    linksOf = nodes.map(() => []);
    links.forEach((l, i) => { linksOf[l.a].push(i); linksOf[l.b].push(i); });
  }
  setLinks(opts.links);
  if (home >= 0) { Y[home] = HOME_Y; }
  const gapOf = (i, j) => nodes[i].r + nodes[j].r + Math.max(0.9, (GAP + 0.1) * Math.min(nodes[i].r, nodes[j].r));
  const lengthOf = (l) => Math.hypot(X[l.b] - X[l.a], Z[l.b] - Z[l.a]);
  const roomOf = (l, k) => nodes[k].r + l.width / 2 + ROOM;

  /* The search --------------------------------------------------------------------------------- */
  // how much two islands want to be near each other: their own bridge, and the plazas both belong to
  const pull = new Float64Array(n0 * n0);
  const tie = (i, j, w) => { pull[i * n0 + j] += w; pull[j * n0 + i] += w; };
  for (const l of links) { if (!l.home) { tie(l.a, l.b, 1 + growth(l.n)); } }
  for (const g of opts.groups) {
    const others = g.members.filter((k) => k !== home);
    for (let i = 0; i < others.length; i++) { for (let j = i + 1; j < others.length; j++) { tie(others[i], others[j], (0.6 * growth(g.n)) / Math.max(1, others.length - 1)); } }
  }
  for (let i = 0; i < pull.length; i++) { pull[i] = Math.min(6, pull[i]); }
  const ring = nodes.map((_, k) => k).filter((k) => k !== home);
  const most = Math.max(1, ...ring.map((k) => nodes[k].share));
  const homeR = home >= 0 ? nodes[home].r : 0;
  // how far from the user each would like to stand: nearer the more they share
  const first = homeR + HOME_RIM;
  const span = 3.5 + 1.7 * Math.sqrt(ring.length);
  const rank = new Map([...ring].sort((a, b) => nodes[b].share - nodes[a].share || a - b).map((k, i) => [k, i / Math.max(1, ring.length - 1)]));
  const want = Float64Array.from(nodes, (p, k) => first + p.r + span * (0.6 * (1 - growth(p.share) / growth(most)) ** 0.8 + 0.4 * (rank.get(k) || 0)));
  const fanMin = Math.min(0.3, (0.75 * 2 * Math.PI) / Math.max(6, home >= 0 ? linksOf[home].length : 6)); // the least angle between two bridges of one island

  // the search reads numbers only: per island, per pair of islands, per line and island
  const R = new Float64Array(room); const plate = new Float64Array(room);
  const size = (k) => { R[k] = nodes[k].r; plate[k] = nodes[k].plate / 2; };
  nodes.forEach((_, k) => size(k));
  const gaps = new Float64Array(n0 * n0); // the least distance of two islands
  for (let i = 0; i < n0; i++) { for (let j = 0; j < n0; j++) { gaps[i * n0 + j] = i === j ? 0 : gapOf(i, j); } }
  const N = links.length;
  const A = Int32Array.from(links, (l) => l.a); const B = Int32Array.from(links, (l) => l.b);
  const atHome = Uint8Array.from(links, (l) => (l.home ? 1 : 0));
  // a line given up (its memories on a small plaza instead). In a crowd the search looks at the user's own
  // bridges only; afterwards each bridge between two others that has a clear line and crosses few is laid
  const crowd = ring.length > CROWD;
  stats.crowd = crowd;
  const gone = Uint8Array.from(links, (l) => (crowd && !l.home ? 1 : 0));
  const reachOf = (s, k) => (k === links[s].a || k === links[s].b ? 0 : roomOf(links[s], k));
  const rooms = new Float64Array(N * n0); // the least distance of a line from an island that is not its end (0 for its two)
  for (let s = 0; s < N; s++) { for (let k = 0; k < n0; k++) { rooms[s * n0 + k] = gone[s] ? 0 : reachOf(s, k); } }
  const farW = Float64Array.from(nodes, (p) => WISH.far * (1 + 0.5 * growth(p.share)));

  /* The opening view: where each island is on it, in px of the window it is worked out for (up is
     more). eye() stands the camera where web.js fitIsles would for the places as they are; look(k) works
     out one island: its grass (an ellipse: centre, half width, half height), its figure and its plate. */
  const eye = { d: 60, x: 0, u: 0 }; // the distance, and the target across and up the view
  const px = view.h / 2 / view.tan; // px of one unit across at a distance of one
  const gx = new Float64Array(room); const gy = new Float64Array(room); const gw = new Float64Array(room); const gh = new Float64Array(room);
  const unit = new Float64Array(room); const feet = new Float64Array(room); const head = new Float64Array(room); const tag = new Float64Array(room);
  const bulk = new Float64Array(room); // how far from its centre anything of an island reaches
  function look(k) {
    const up = Z[k] * sinT + Y[k] * cosT - eye.u; const d = Math.max(1, eye.d + Z[k] * cosT - Y[k] * sinT);
    const r = R[k];
    const back = (up + r * sinT) / (d + r * cosT); const front = (up - r * sinT) / Math.max(1, d - r * cosT);
    const s = px / d;
    unit[k] = s; gx[k] = (X[k] - eye.x) * s; gw[k] = r * s;
    gy[k] = ((back + front) / 2) * px; gh[k] = ((back - front) / 2) * px;
    feet[k] = up * s; head[k] = figure * s * cosT;
    tag[k] = feet[k] - (r * 1.12 + 0.25) * s; // its plate hangs from here
    bulk[k] = Math.max(gw[k], plate[k], head[k], feet[k] - tag[k] + view.plateH) + RISE * s;
  }
  function lookAll() {
    const aspect = view.w / view.h;
    const rim = (2 * view.plateH) / view.h;
    const at = (f, c) => f / (view.tan * c);
    eye.x = 0; eye.u = 0;
    for (let pass = 0; pass < 3; pass++) {
      let d = 6;
      for (let k = 0; k < nodes.length; k++) {
        const r = R[k] * 1.1; const away = Z[k] * cosT - Y[k] * sinT; const up = Z[k] * sinT + Y[k] * cosT - eye.u;
        d = Math.max(d, at(Math.abs(X[k] - eye.x) + r, view.side * aspect) - away, at(up + figure * cosT, view.top - rim) - away + figure * sinT, at(r * 1.05 * cosT - up, -view.bottom - rim) - away - r * 1.05 * sinT);
      }
      let x0 = Infinity; let x1 = -Infinity; let y0 = Infinity; let y1 = -Infinity;
      for (let k = 0; k < nodes.length; k++) {
        const r = R[k] * 1.1; const away = d + Z[k] * cosT - Y[k] * sinT; const up = Z[k] * sinT + Y[k] * cosT - eye.u;
        x0 = Math.min(x0, (X[k] - eye.x - r) / away); x1 = Math.max(x1, (X[k] - eye.x + r) / away);
        y0 = Math.min(y0, (up - r * 1.05 * cosT) / (away + r * 1.05 * sinT) - rim * view.tan); y1 = Math.max(y1, (up + figure * cosT) / (away - figure * sinT) + rim * view.tan);
      }
      eye.d = d;
      eye.x += ((x0 + x1) / 2) * d; eye.u += ((y0 + y1) / 2 - ((view.top + view.bottom) / 2) * view.tan) * d;
    }
    for (let k = 0; k < nodes.length; k++) { look(k); }
  }
  // how far into each other the grass of two islands is on the opening view, its AIR with it (0: apart; 1: one on the other)
  function meeting(i, j) {
    const s = Math.min(unit[i], unit[j]);
    const dx = (gx[i] - gx[j]) / (gw[i] + gw[j] + AIR * s); const dy = (gy[i] - gy[j]) / (gh[i] + gh[j] + RISE * s);
    const q = dx * dx + dy * dy;
    return q < 1 ? 1 - Math.sqrt(q) : 0;
  }
  // a's name plate over b: its figure, or the plate's middle part on its grass
  function tagged(a, b, wide) {
    const top = tag[a]; const low = top - view.plateH;
    if (wide < plate[a] + Math.max(12, 0.4 * head[b]) && low < feet[b] + head[b] && top > feet[b]) { return true; }
    const dx = Math.max(0, wide - 0.6 * plate[a]) / gw[b]; const dy = ((top + low) / 2 - gy[b]) / gh[b];
    return dx * dx + dy * dy < 1;
  }
  let air = WISH.air; // (more and more where the places found still need it)
  function viewCost(i, j) {
    const wide = Math.abs(gx[i] - gx[j]);
    const reach = bulk[i] + bulk[j];
    if (wide > reach || Math.abs(feet[i] - feet[j]) > reach) { return 0; }
    let c = 0;
    const m = meeting(i, j);
    if (m > 0) { c += air * (1 + 2 * m); }
    if (tagged(i, j, wide)) { c += WISH.plate; }
    if (tagged(j, i, wide)) { c += WISH.plate; }
    if (wide < plate[i] + plate[j] + 4 && Math.abs(tag[i] - tag[j]) < view.plateH + 2) { c += WISH.plates; } // one plate on the other
    const a = unit[i] <= unit[j] ? i : j; const b = a === i ? j : i; // a: the farther one
    if (wide < 0.7 * gw[a] + 0.4 * head[b] && feet[b] + head[b] > gy[a] - 0.7 * gh[a] && feet[b] < gy[a]) { c += WISH.hide; } // b's figure before a's island
    return c;
  }
  function pairCost(i, j) {
    const dx = X[i] - X[j]; const dz = Z[i] - Z[j];
    const d = Math.sqrt(dx * dx + dz * dz) + 1e-3;
    const need = gaps[i * n0 + j];
    let c = WISH.push / d + WISH.near * pull[i * n0 + j] * d;
    if (d < need) { c += HARD * (1 + (2 * (need - d)) / need); }
    return c + viewCost(i, j);
  }
  function overCost(s, k) { // a line over an island that is not one of its two
    const need = rooms[s * n0 + k];
    const a = A[s]; const b = B[s];
    const ax = X[a] - X[k]; const bx = X[b] - X[k];
    if ((ax > need && bx > need) || (ax < -need && bx < -need)) { return 0; }
    const az = Z[a] - Z[k]; const bz = Z[b] - Z[k];
    if ((az > need && bz > need) || (az < -need && bz < -need) || need === 0) { return 0; }
    const dx = bx - ax; const dz = bz - az;
    const l2 = dx * dx + dz * dz + 1e-9;
    let t = -(ax * dx + az * dz) / l2;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    const ex = ax + t * dx; const ez = az + t * dz;
    const d2 = ex * ex + ez * ez;
    return d2 < need * need ? HARD * (2 - Math.sqrt(d2) / need) : 0;
  }
  function linkCost(s, t) {
    if (gone[s] || gone[t]) { return 0; }
    const a = A[s]; const b = B[s]; const c = A[t]; const d = B[t];
    let at = -1; let p = 0; let q = 0;
    if (a === c) { at = a; p = b; q = d; } else if (a === d) { at = a; p = b; q = c; } else if (b === c) { at = b; p = a; q = d; } else if (b === d) { at = b; p = a; q = c; }
    if (at >= 0) { // two bridges of one island: apart by an angle
      const ux = X[p] - X[at]; const uz = Z[p] - Z[at]; const vx = X[q] - X[at]; const vz = Z[q] - Z[at];
      if (ux * vx + uz * vz <= 0) { return 0; }
      const area = ux * vz - uz * vx;
      const sin2 = (area * area) / ((ux * ux + uz * uz) * (vx * vx + vz * vz) + 1e-9);
      return sin2 < fanMin * fanMin ? WISH.fan * (1 - Math.sqrt(sin2) / fanMin) : 0;
    }
    const ax = X[a]; const az = Z[a]; const rx = X[b] - ax; const rz = Z[b] - az;
    const cx = X[c]; const cz = Z[c]; const dx = X[d]; const dz = Z[d];
    if ((rx * (cz - az) - rz * (cx - ax)) * (rx * (dz - az) - rz * (dx - ax)) >= 0) { return 0; }
    const sx = dx - cx; const sz = dz - cz;
    if ((sx * (az - cz) - sz * (ax - cx)) * (sx * (Z[b] - cz) - sz * (X[b] - cx)) >= 0) { return 0; }
    return atHome[s] || atHome[t] ? WISH.crossHome : WISH.cross;
  }
  const mark = new Int32Array(Math.max(1, links.length));
  let stamp = 0;
  // everything island i takes part in; Infinity as soon as it is more than `most` (a trial that fails)
  function costOf(i, most = Infinity) {
    look(i);
    const mine = linesOf[i];
    stamp += 1;
    for (let m = 0; m < mine.length; m++) { mark[mine[m]] = stamp; }
    const x = X[i]; const z = Z[i] / (Z[i] < 0 ? deep * 0.88 : deep * 1.08); // (the near side, seen larger, a little shallower)
    const d = Math.sqrt(x * x + z * z) - want[i];
    let c = farW[i] * d * d;
    for (let j = 0; j < n0; j++) { if (j !== i) { c += pairCost(i, j); } }
    if (c > most) { return Infinity; }
    for (let q = 0; q < lines.length; q++) { const t = lines[q]; if (mark[t] !== stamp) { c += overCost(t, i); } }
    if (c > most) { return Infinity; }
    for (let m = 0; m < mine.length; m++) {
      const s = mine[m];
      for (let j = 0; j < n0; j++) { c += overCost(s, j); }
      if (c > most) { return Infinity; }
      for (let q = 0; q < lines.length; q++) { const t = lines[q]; if (mark[t] !== stamp || t > s) { c += linkCost(s, t); } }
      if (c > most) { return Infinity; }
    }
    return c;
  }
  // who sits next to whom round the user: two change seats, or one moves to another, while that brings those
  // who share bridges and plazas closer (now and then while it does not, less and less)
  function seat(around, draw) {
    const n = around.length;
    if (n < 4) { return; }
    const cost = (at) => { // of one seat: how far its friends sit
      let c = 0;
      const row = around[at] * n0;
      for (let p = 0; p < n; p++) { const steps = p < at ? at - p : p - at; c += pull[row + around[p]] * (steps * 2 > n ? n - steps : steps); }
      return c;
    };
    const TRIES = 150 * n;
    for (let t = 0; t < TRIES; t++) {
      const heat = 4 * (1 - t / TRIES) ** 2;
      const a = Math.floor(draw() * n); const b = Math.floor(draw() * n);
      const near = draw() < 0.5 ? (a + 1) % n : b; // a neighbour, or anyone
      if (near === a) { continue; }
      const was = cost(a) + cost(near);
      const k = around[a]; around[a] = around[near]; around[near] = k;
      if (cost(a) + cost(near) - was > -heat * Math.log(draw() + 1e-12)) { around[near] = around[a]; around[a] = k; }
    }
  }
  // the first places: round the user, islands that share bridges and plazas next to each other
  function start(order, turn) {
    const around = [];
    for (const k of order) {
      let best = 0; let bestC = Infinity;
      for (let at = 0; at <= around.length; at++) {
        let c = 0;
        const size = around.length + 1;
        for (let p = 0; p < around.length; p++) {
          const steps = Math.abs((p < at ? p : p + 1) - at);
          c += pull[k * n0 + around[p]] * Math.min(steps, size - steps);
        }
        if (c < bestC - 1e-9) { bestC = c; best = at; }
      }
      around.splice(best, 0, k);
    }
    if (crowd) { spokes(around, turn); return; }
    seat(around, lottery(0x5ea7 + turn * 1000));
    around.forEach((k, i) => {
      const a = turn + (i / around.length) * Math.PI * 2;
      X[k] = Math.cos(a) * want[k]; Z[k] = Math.sin(a) * want[k] * deep;
    });
  }
  // a crowd's first places: three rings round the user, four in a row standing near, middle, far, middle (the
  // one who shares the most nearest), each turned just far enough from the one before that the bridge to
  // the farther of the two clears the nearer's island; the rings widen until all fit round the circle
  function spokes(around, turn) {
    const wide = new Float64Array(n0);
    for (const l of links) { if (l.home) { wide[l.a === home ? l.b : l.a] = l.width; } }
    const at = []; // each one's ring
    for (let g = 0; g < around.length; g += 4) {
      const four = around.slice(g, g + 4).sort((a, b) => nodes[b].share - nodes[a].share || a - b);
      [0, 1, 3, 2].slice(0, four.length).forEach((slot, i) => { around[g + Math.min(slot, four.length - 1)] = four[i]; });
      four.forEach((_, i) => at.push([0, 1, 2, 1][i]));
    }
    const squeeze = 1 / Math.min(1, deep); // (a plan shallower than wide is wider by as much)
    const far = (i) => inner + nodes[around[i]].r + at[i] * RING;
    const step = (i, j) => { // the turn from one to the next
      const [near, other] = far(i) <= far(j) ? [i, j] : [j, i];
      const k = around[near];
      const clearBy = R[k] + wide[around[other]] / 2 + ROOM + 0.05;
      const apart = gaps[k * n0 + around[other]]; // and the two islands themselves
      const da = far(near); const db = far(other);
      const cos = (da * da + db * db - apart * apart) / (2 * da * db);
      return Math.max(Math.asin(Math.min(1, clearBy / da)), cos >= 1 ? 0 : Math.acos(Math.max(-1, cos)));
    };
    let inner = homeR + HOME_RIM;
    let all = Infinity;
    for (; inner < 400; inner += 0.5) {
      all = 0;
      for (let i = 0; i < around.length; i++) { all += step(i, (i + 1) % around.length); }
      if (all <= Math.PI * 2) { break; }
    }
    let a = turn;
    around.forEach((k, i) => {
      want[k] = far(i) * 0.97; // (the search draws them in where it can)
      X[k] = Math.cos(a) * far(i) * squeeze; Z[k] = Math.sin(a) * far(i) * squeeze * deep;
      a += step(i, (i + 1) % around.length) + (Math.PI * 2 - all) / around.length;
    });
  }
  // trials: islands moved about, change places or try a place beside one they share with; a worse place
  // is kept now and then while the search is hot, never at the end
  const friends = nodes.map((_, i) => ring.filter((j) => pull[i * n0 + j] > 0));
  const lines = links.map((_, s) => s).filter((s) => !gone[s]); // the lines the search looks at
  const linesOf = linksOf.map((list) => list.filter((s) => !gone[s]));
  const once = Math.max(1, ring.reduce((c, k) => c + (linesOf[k].length + 1) * (n0 + lines.length), 0)) * 2.3; // a sweep's work
  function search(seed, budget, hot) {
    const draw = lottery(seed);
    const known = new Float64Array(n0).fill(-1); // an island's cost while nothing has moved since it was worked out
    const sweeps = Math.max(10, Math.min(1500, Math.floor(budget / once)));
    for (let sweep = 0; sweep < sweeps; sweep++) {
      if (sweep % 8 === 0) { lookAll(); known.fill(-1); } // (the camera follows the places)
      const left = 1 - sweep / sweeps;
      const heat = hot * left * left * left;
      const reach = 0.25 + 4 * left * Math.min(1, hot / 4);
      for (const i of ring) {
        const x = X[i]; const z = Z[i];
        const kind = draw();
        if (known[i] < 0) { known[i] = costOf(i); }
        const was = known[i];
        const worse = -heat * Math.log(draw() + 1e-12); // how much worse a place may be this time
        if (kind < 0.15 * left && !crowd) { // two islands change places
          const j = ring[Math.floor(draw() * ring.length)];
          if (j === i) { continue; }
          if (known[j] < 0) { known[j] = costOf(j); }
          const both = was + known[j];
          X[i] = X[j]; Z[i] = Z[j]; X[j] = x; Z[j] = z;
          look(j);
          const now = costOf(i, both + worse);
          if (now + (now === Infinity ? 0 : costOf(j, both + worse - now)) > both + worse) { X[j] = X[i]; Z[j] = Z[i]; X[i] = x; Z[i] = z; look(i); look(j); } else { known.fill(-1); }
          continue;
        }
        if (kind < 0.3 * left && !crowd && friends[i].length) { // beside one it shares with
          const j = friends[i][Math.floor(draw() * friends[i].length)];
          const a = draw() * Math.PI * 2; const d = gaps[i * n0 + j] * (1.05 + 0.5 * draw());
          X[i] = X[j] + Math.cos(a) * d; Z[i] = Z[j] + Math.sin(a) * d;
        } else if (kind < 0.42 * left + 0.04 && !crowd) { // somewhere else round the user
          const a = draw() * Math.PI * 2; const d = want[i] * (0.85 + 0.5 * draw());
          X[i] = Math.cos(a) * d; Z[i] = Math.sin(a) * d * deep;
        } else { X[i] = x + (draw() - 0.5) * 2 * reach; Z[i] = z + (draw() - 0.5) * 2 * reach * deep; }
        const now = costOf(i, was + worse);
        if (now > was + worse) { X[i] = x; Z[i] = z; look(i); } else { known.fill(-1); known[i] = now; }
      }
    }
  }
  function total() { let c = 0; for (const i of ring) { c += costOf(i); } return c; }
  // the islands that break a rule (too near another, under a line, or at the end of a line over another)
  function broken(seen = false) { // (seen: and those whose grass meets on the opening view)
    const bad = new Set();
    stats.over = 0; stats.near = 0; stats.meet = 0;
    for (let i = 0; i < n0; i++) {
      for (let j = i + 1; j < n0; j++) {
        if (Math.hypot(X[i] - X[j], Z[i] - Z[j]) < gapOf(i, j) - 1e-6) { stats.near += 1; bad.add(i); bad.add(j); }
        if (meeting(i, j) > 0) { stats.meet += 1; if (seen) { bad.add(i); bad.add(j); } }
      }
      for (let s = 0; s < N; s++) { if (overCost(s, i) > 0) { stats.over += 1; bad.add(i); bad.add(A[s]); bad.add(B[s]); } }
    }
    bad.delete(home);
    return [...bad];
  }
  // those islands try the places round them
  function mend(bad, round) {
    for (const i of bad) {
      const x = X[i]; const z = Z[i];
      let bx = x; let bz = z; let bc = costOf(i);
      for (const r of [0.5, 1.2, 2.4, 4.5]) {
        for (let a = 0; a < 8; a++) {
          const t = ((a + (round % 3) / 3) / 8) * Math.PI * 2;
          X[i] = x + Math.cos(t) * r; Z[i] = z + Math.sin(t) * r;
          const c = costOf(i);
          if (c < bc - 1e-6) { bc = c; bx = X[i]; bz = Z[i]; }
        }
      }
      X[i] = bx; Z[i] = bz;
      look(i);
    }
  }
  if (ring.length) {
    const order = [...ring].sort((a, b) => nodes[b].share - nodes[a].share || a - b);
    // several short searches from different first places, then a longer one from the best of them
    const starts = crowd ? 1 : Math.max(1, Math.min(STARTS, Math.floor((WORK * (1 - LAST)) / (once * 60))));
    let best = null;
    const keep = () => { lookAll(); const c = total() + 100 * broken().length + 40 * stats.meet; if (!best || c < best.c - 1e-9) { best = { c, X: X.slice(), Z: Z.slice() }; } };
    for (let s = 0; s < starts; s++) {
      start(order, 0.4 + (s * Math.PI * 2) / starts);
      search(0x51ab + s * 977, (WORK * (1 - LAST)) / starts, crowd ? 0.8 : HEAT);
      keep();
    }
    X.set(best.X); Z.set(best.Z);
    search(0x7e57, WORK * LAST, HEAT * 0.3);
    keep();
    for (let k = 0; k < n0; k++) { X[k] = best.X[k]; Z[k] = best.Z[k]; }
    // any rule still broken, or grass meeting on the opening view: those islands try the places round them; then the lightest bridges between
    // two others that still have no clear line give way to a small plaza; then all a little farther apart
    for (let round = 0; round < 60; round++) {
      lookAll();
      let bad = broken(round < (crowd ? 6 : 20));
      if (!bad.length) { break; }
      if (round < 20) { air = WISH.air * (1 + round / 2); }
      if (round >= 8 && stats.over) {
        const blocked = [];
        for (let s = 0; s < N; s++) { if (!atHome[s] && !gone[s]) { for (let k = 0; k < n0; k++) { if (overCost(s, k) > 0) { blocked.push(s); break; } } } }
        blocked.sort((a, b) => links[a].n - links[b].n || a - b);
        for (const s of blocked.slice(0, Math.max(1, Math.ceil(blocked.length / 4)))) { gone[s] = 1; for (let k = 0; k < n0; k++) { rooms[s * n0 + k] = 0; } }
        bad = broken();
      }
      if (round >= 20) { stats.spread *= 1.04; for (let k = 0; k < n0; k++) { X[k] *= 1.04; Z[k] *= 1.04; want[k] *= 1.04; } lookAll(); }
      mend(bad, round);
    }
    air = WISH.air;
    // the strongest first: a line given up that has a clear way after all, and in a crowd crosses few others
    for (const s of [...links.keys()].filter((i) => gone[i]).sort((a, b) => links[b].n - links[a].n || lengthOf(links[a]) - lengthOf(links[b]) || a - b)) {
      for (let k = 0; k < n0; k++) { rooms[s * n0 + k] = reachOf(s, k); }
      let free = true;
      for (let k = 0; k < n0 && free; k++) { free = overCost(s, k) === 0; }
      gone[s] = 0;
      let met = 0;
      for (let t = 0; t < N && free && crowd; t++) { if (t !== s && linkCost(s, t) > 0) { met += 1; free = met <= MEETS; } }
      if (!free) { gone[s] = 1; for (let k = 0; k < n0; k++) { rooms[s * n0 + k] = 0; } }
    }
    broken();
  }

  /* Heights: where two lines cross, one deck clearly over the other ----------------------------- */
  const pairKey = (a, b) => (a < b ? `${a} ${b}` : `${b} ${a}`);
  // the pairs whose memories lie on a small plaza instead of a bridge
  const giveUp = (list) => list.map((l) => ({ key: opts.keyOf(l.a, l.b), members: [l.a, l.b], n: l.n, r: l.plaza }));
  const instead = giveUp(links.filter((_, s) => gone[s]));
  setLinks(links.filter((_, s) => !gone[s]));
  const curves = new Map(); // a pair of islands -> its bridge's curve (CURVES)
  const side = (ax, az, bx, bz, x, z) => (bx - ax) * (z - az) - (bz - az) * (x - ax);
  function meets(l, m) { // two lines crossing, no island in common
    const ax = X[l.a]; const az = Z[l.a]; const bx = X[l.b]; const bz = Z[l.b];
    const cx = X[m.a]; const cz = Z[m.a]; const dx = X[m.b]; const dz = Z[m.b];
    return side(ax, az, bx, bz, cx, cz) * side(ax, az, bx, bz, dx, dz) < 0 && side(cx, cz, dx, dz, ax, az) * side(cx, cz, dx, dz, bx, bz) < 0;
  }
  // where two lines cross, as a share of each line's length
  function crossingsOf(list) {
    const found = [];
    for (let s = 0; s < list.length; s++) {
      for (let t = s + 1; t < list.length; t++) {
        const l = list[s]; const m = list[t];
        if (l.a === m.a || l.a === m.b || l.b === m.a || l.b === m.b || !meets(l, m)) { continue; }
        const rx = X[l.b] - X[l.a]; const rz = Z[l.b] - Z[l.a]; const sx = X[m.b] - X[m.a]; const sz = Z[m.b] - Z[m.a];
        const den = rx * sz - rz * sx || 1e-9;
        const u = ((X[m.a] - X[l.a]) * sz - (Z[m.a] - Z[l.a]) * sx) / den;
        const w = ((X[m.a] - X[l.a]) * rz - (Z[m.a] - Z[l.a]) * rx) / den;
        found.push({ l, m, u, w });
      }
    }
    return found;
  }
  function deckY(l, t, rim) { // a deck's height there, from rim to rim, with the islands full-grown (rim "r") or as small as they start ("least")
    const d = lengthOf(l); const from = ((nodes[l.a][rim] ?? nodes[l.a].r) * 0.95) / d; const to = 1 - ((nodes[l.b][rim] ?? nodes[l.b].r) * 0.95) / d;
    const q = Math.max(0, Math.min(1, (t - from) / Math.max(1e-3, to - from)));
    return Y[l.a] + (Y[l.b] - Y[l.a]) * q - l.curve * Math.max(0, to - from) * d * 4 * q * (1 - q);
  }
  // the height between the decks at a crossing, at every size of the islands
  function between(c) {
    const grown = deckY(c.l, c.u, "r") - deckY(c.m, c.w, "r"); const small = deckY(c.l, c.u, "least") - deckY(c.m, c.w, "least");
    return grown * small <= 0 ? 0 : Math.min(Math.abs(grown), Math.abs(small));
  }
  let settled = false;
  function level(fresh) { // fresh: the links whose curve is still free; the islands' heights only at first
    for (const l of fresh) { l.curve = CURVES[l.kind][0]; }
    lookAll();
    const meet = crossingsOf(links);
    const seen = (k) => { look(k); let c = 0; for (let j = 0; j < nodes.length; j++) { if (j !== k && meeting(k, j) > 0) { c += 3; } } return c; };
    const ofNode = nodes.map(() => []); const ofLink = new Map(links.map((l) => [l, []]));
    for (const c of meet) { for (const k of new Set([c.l.a, c.l.b, c.m.a, c.m.b])) { ofNode[k].push(c); } ofLink.get(c.l).push(c); ofLink.get(c.m).push(c); }
    const short = (list) => { let s = 0; for (const c of list) { const d = CLEAR + SPARE - between(c); if (d > 0) { s += 2 + 20 * d * d; } } return s; };
    for (let pass = 0; pass < 8; pass++) {
      let moved = false;
      if (!settled) {
        for (let k = 0; k < nodes.length; k++) {
          if (k === home || !ofNode[k].length) { continue; }
          const was = Y[k];
          let by = was; let bc = short(ofNode[k]) + seen(k) + 0.3 * (was - nodes[k].y) ** 2;
          for (let y = LOW; y <= HIGH + 1e-9; y += 0.1) { Y[k] = y; const c = short(ofNode[k]) + seen(k) + 0.3 * (y - nodes[k].y) ** 2; if (c < bc - 1e-6) { bc = c; by = y; } }
          Y[k] = by;
          look(k);
          if (by !== was) { moved = true; }
        }
      }
      for (const l of fresh) {
        if (!ofLink.get(l).length) { continue; }
        const was = l.curve;
        let best = was; let bc = Infinity;
        CURVES[l.kind].forEach((v, i) => { l.curve = v; const c = short(ofLink.get(l)) + 0.05 * i; if (c < bc - 1e-6) { bc = c; best = v; } });
        l.curve = best;
        if (best !== was) { moved = true; }
      }
      if (!moved) { break; }
    }
    settled = true;
    for (const l of links) { curves.set(pairKey(l.a, l.b), l.curve); }
    stats.crossings = meet.length;
    stats.low = meet.filter((c) => between(c) < CLEAR).length;
  }
  level(links);
  // heights that clear a crossing may bring two islands together on the opening view: those try the places round them again
  for (let round = 0; !crowd && round < 12; round++) {
    const bad = broken(true);
    if (!bad.length) { break; }
    air = WISH.air * (1 + round / 2);
    mend(bad, round);
    settled = false;
    level(links);
  }
  // in a crowd, a bridge between two others that still passes another too closely gives way too
  for (let round = 0; crowd && stats.low && round < 20; round++) {
    const close = crossingsOf(links).filter((c) => between(c) < CLEAR);
    const out = close.map((c) => (c.m.home || (!c.l.home && c.l.n <= c.m.n) ? c.l : c.m));
    instead.push(...giveUp(links.filter((l) => out.includes(l))));
    setLinks(links.filter((l) => !out.includes(l)));
    for (const l of out) { curves.delete(pairKey(l.a, l.b)); }
    settled = false;
    level(links);
  }
  lookAll();
  broken();
  stats.links = links.length;
  stats.plazaPairs = instead.length;

  /* Plazas: small, near their members, clear of islands, bridges and each other ------------------- */
  const plazas = new Map();
  function setPlaza(g) {
    const others = g.members.filter((k) => k !== home);
    const withHome = others.length < g.members.length;
    let cx = 0; let cz = 0; let cy = 0;
    for (const k of others) { cx += X[k]; cz += Z[k]; cy += Y[k]; }
    cx /= others.length; cz /= others.length; cy /= others.length;
    if (withHome) { cx *= 0.9; cz *= 0.9; }
    // what lies within reach of the places tried
    const REACH = 12;
    const nodesBy = []; const linksBy = []; const plazasBy = [];
    for (let k = 0; k < nodes.length; k++) { if (Math.hypot(X[k] - cx, Z[k] - cz) < REACH + nodes[k].r + g.r + 0.4) { nodesBy.push(k); } }
    for (const l of links) { if (offLine(X[l.a], Z[l.a], X[l.b], Z[l.b], cx, cz) < REACH + l.width / 2 + g.r + 0.2) { linksBy.push(l); } }
    for (const p of plazas.values()) { if (Math.hypot(p.x - cx, p.z - cz) < REACH + p.r + g.r + 0.7) { plazasBy.push(p); } }
    const ways = g.members.map((k) => nodes.map((_, j) => j).filter((j) => !g.members.includes(j) && offLine(X[k], Z[k], cx, cz, X[j], Z[j]) < REACH + nodes[j].r + 0.2));
    let best = null;
    const spot = (x, z) => { // the cost of a place; Infinity once it is worse than the best so far
      const most = best ? best.c : Infinity;
      let c = withHome && home >= 0 ? 0.2 * Math.hypot(x - X[home], z - Z[home]) : 0;
      for (const k of others) { const dx = X[k] - x; const dz = Z[k] - z; c += Math.sqrt(dx * dx + dz * dz) / others.length; }
      if (c >= most) { return Infinity; }
      for (const k of nodesBy) {
        const dx = X[k] - x; const dz = Z[k] - z; const need = nodes[k].r + g.r + 0.4;
        if (dx * dx + dz * dz < need * need) { c += 60 + 40 * (need - Math.sqrt(dx * dx + dz * dz)); }
      }
      if (c >= most) { return Infinity; }
      for (const p of plazasBy) { const dx = p.x - x; const dz = p.z - z; const need = p.r + g.r + 0.7; if (dx * dx + dz * dz < need * need) { c += 40 + 20 * (need - Math.sqrt(dx * dx + dz * dz)); } }
      if (c >= most) { return Infinity; }
      for (const l of linksBy) { const d = offLine(X[l.a], Z[l.a], X[l.b], Z[l.b], x, z) - l.width / 2 - g.r; if (d < 0.2) { c += 8 + 6 * (0.2 - d); } }
      if (c >= most) { return Infinity; }
      g.members.forEach((k, m) => { for (const j of ways[m]) { if (offLine(X[k], Z[k], x, z, X[j], Z[j]) < nodes[j].r + 0.2) { c += 2.5; } } }); // its walkways pass no other island
      return c;
    };
    for (let turn = 0; turn * 0.5 < REACH; turn++) {
      const steps = turn ? Math.min(30, 5 + turn * 3) : 1;
      for (let a = 0; a < steps; a++) {
        const t = (a / steps) * Math.PI * 2 + turn;
        const x = cx + Math.cos(t) * turn * 0.5; const z = cz + Math.sin(t) * turn * 0.5;
        const c = spot(x, z);
        if (!best || c < best.c - 1e-9) { best = { c, x, z, turn }; }
      }
      if (best.c < 40 && turn > best.turn + 3) { break; } // a free place, and nothing better round it
    }
    plazas.set(g.key, { x: best.x, y: Math.min(cy, 0.4) - 0.35, z: best.z, r: g.r });
  }
  const byWeight = (a, b) => b.n - a.n || (a.key < b.key ? -1 : 1);
  [...opts.groups, ...instead].sort(byWeight).forEach(setPlaza);

  /* An island that joins later (someone a person turns to, outside the ones laid out): the nearest free
     place to the user that keeps the rules, and with a clear way for its bridge to the user where one is
     left (a full crowd may have none: then those memories lie on a plaza); nothing placed before moves. */
  const under = (l, k) => k !== l.a && k !== l.b && offLine(X[l.a], Z[l.a], X[l.b], Z[l.b], X[k], Z[k]) < roomOf(l, k);
  const clear = (l) => { for (let j = 0; j < nodes.length; j++) { if (under(l, j)) { return false; } } return true; };
  function extend(more) {
    for (let k = nodes.length; k < more.nodes.length; k++) {
      nodes.push(more.nodes[k]);
      size(k); Y[k] = nodes[k].y;
      const mine = more.links.filter((l) => (l.a === k && l.b < k) || (l.b === k && l.a < k));
      const toHome = mine.filter((l) => l.a === home || l.b === home);
      const rest = mine.filter((l) => !toHome.includes(l));
      let best = null;
      let edge = 0;
      for (let j = 0; j < k; j++) { edge = Math.max(edge, Math.hypot(X[j], Z[j] / deep)); }
      const d0 = homeR + HOME_RIM + nodes[k].r;
      for (let d = d0, way = true; !best; d += 0.8) {
        if (way && d > edge + 12) { way = false; d = d0; }
        const steps = Math.max(12, Math.floor((2 * Math.PI * d) / 1.2));
        for (let a = 0; a < steps; a++) {
          const t = (a / steps) * Math.PI * 2;
          X[k] = Math.cos(t) * d; Z[k] = Math.sin(t) * d * deep;
          let free = true;
          for (let j = 0; j < k && free; j++) { free = Math.hypot(X[j] - X[k], Z[j] - Z[k]) >= gapOf(j, k); }
          for (let s = 0; s < links.length && free; s++) { free = !under(links[s], k); }
          for (const p of plazas.values()) { if (Math.hypot(p.x - X[k], p.z - Z[k]) < nodes[k].r + p.r + 0.4) { free = false; break; } }
          if (!free || (way && !toHome.every(clear))) { continue; }
          let c = 0;
          for (const l of way ? rest : mine) { c += clear(l) ? lengthOf(l) : 40; }
          if (best && c >= best.c) { continue; }
          look(k);
          for (let j = 0; j < k; j++) { c += viewCost(j, k); }
          if (!best || c < best.c) { best = { c, x: X[k], z: Z[k] }; }
        }
      }
      X[k] = best.x; Z[k] = best.z; look(k);
    }
    const lost = [];
    const kept = [];
    for (const l of more.links) {
      const was = curves.get(pairKey(l.a, l.b));
      if (was !== undefined) { kept.push({ ...l, curve: was }); } else if (!plazas.has(opts.keyOf(l.a, l.b))) { if (clear(l)) { kept.push(l); } else { lost.push(l); } }
    }
    setLinks(kept);
    level(links.filter((l) => l.curve === undefined));
    [...more.groups, ...giveUp(lost)].filter((g) => !plazas.has(g.key)).sort(byWeight).forEach(setPlaza);
  }

  return {
    x: X, y: Y, z: Z, stats, extend,
    curve: (a, b) => curves.get(pairKey(a, b)),
    plaza: (key) => plazas.get(key) || null,
  };
}
