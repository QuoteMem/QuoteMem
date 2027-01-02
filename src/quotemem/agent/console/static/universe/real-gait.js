/* How a figure moves its legs in the real skin (real.js); plain data, no
   three.js, so it is tested in Node. Everybody who walks or runs there is played from here.

   A figure has a few recordings of itself on the move, the slowest first. The body says how far it
   went; the legs answer which recordings play, in which shares, and how far into a stride: exactly so
   far that the foot on the ground stays where it is. A stride is counted in cycles, the same for every
   recording (0: the left foot stands under the body, 0.5: the right one), so those that play at once
   put the same foot down together.

   strideOf({times, way, start, down}, scale) → stride: {duration (s), length (m), natural (m/s), start,
     down, at(u)}: one recording; `way`: how far it is at each of `times`; `start`: where in it a cycle begins
     (0..1); `down`: [from, to] of the left foot and the right one, the cycles in which it is on the ground
     round the moment it stands under the body; at(u): the metres covered at u, counted in cycles of the
     recording itself
   evenStride(natural, duration) → a stride of one steady speed (a pet's legs, petLegs)
   strideStart(gaps) → `start`, from how far the left foot is before the right one at even moments
   gaitOf(strides) → gait: {strides, natural (of the slowest), shares(v): each one's part at v m/s;
     what is missing to 1 is standing, time(i, phase): where recording i is then (s)}; for feet that
     real-feet.js holds (0 left, 1 right) also stands(shares, phase, foot): whether it is down, and
     lands(shares, phase, foot): the cycles until it comes down next
   createLegs() → legs: {phase, shares, weight (all shares together), step(dt, gait, metres, spin), rest()} */

const TAU = Math.PI * 2;
const SLOW = 0.78;        // the slowest pace of a walk: below it the stride shortens instead
const LIVELY = 1.07;      // a recording plays this much faster than it was made before the next one mixes in
const EASE = 4;           // 1/s: how fast the shares follow the speed
const QUICK = 2.6;        // cycles a second at most (gait.quick: a pet's short legs)
const SHIFT = 0.95;       // the pace of the feet of a pet that turns on the spot (a person's: real-feet.js)
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));

export function strideOf({ times, way, start = 0, down }, scale = 1) {
  const n = times.length; const duration = times[n - 1] - times[0]; const length = (way[n - 1] - way[0]) * scale;
  const at = (u) => {
    const loops = Math.floor(u); const t = times[0] + (u - loops) * duration;
    let i = clamp(Math.ceil((u - loops) * (n - 1)), 1, n - 1); // (its moments lie evenly, or nearly so)
    while (i > 1 && times[i - 1] >= t) { i -= 1; }
    while (i < n - 1 && times[i] < t) { i += 1; }
    const k = clamp((t - times[i - 1]) / Math.max(1e-9, times[i] - times[i - 1]), 0, 1);
    return loops * length + (way[i - 1] + (way[i] - way[i - 1]) * k - way[0]) * scale;
  };
  return { duration, length, natural: length / duration, start, at, down };
}
export function evenStride(natural, duration) {
  const length = natural * duration;
  return { duration, length, natural, start: 0, at: (u) => u * length };
}

/* The feet swing past each other once a step, so the gap between them goes up and down once a cycle.
   A quarter of a cycle after the left one is farthest ahead it stands under the body. */
export function strideStart(gaps) {
  let c = 0; let s = 0;
  gaps.forEach((d, i) => { const a = (i / gaps.length) * TAU; c += d * Math.cos(a); s += d * Math.sin(a); });
  return ((Math.atan2(s, c) / TAU + 1.25) % 1);
}

/* Between the speeds of two recordings both play, mixed so that each keeps its own pace: the stride grows
   with the speed, and the feet never hurry. */
export function gaitOf(strides) {
  const slowest = strides[0].natural * SLOW;
  // A brisk walk can quicken before it turns into a run. Shorten the interval
  // between footfalls first, keeping the recorded stride and its distance intact.
  const beats = strides.map((s, i) => {
    const flight = s.down?.every(([a, b]) => b - a < 0.5);
    return i && s.down && !flight ? Math.min(s.duration, 0.78) : s.duration;
  });
  // cycles since this foot stood under the body (-0.5..0.5), and when it comes down (end 0) or lifts (1) there
  const under = (phase, foot) => { const u = phase - foot / 2 + 0.5; return u - Math.floor(u) - 0.5; };
  const edge = (shares, foot, end) => {
    let all = 0; let sum = 0;
    for (let i = 0; i < shares.length; i++) { all += shares[i]; sum += shares[i] * strides[i].down[foot][end]; }
    return all ? sum / all : strides[0].down[foot][end];
  };
  return {
    strides, natural: strides[0].natural,
    shares(v) {
      const out = strides.map(() => 0); const pace = v / LIVELY;
      let i = 0;
      while (i < strides.length - 1 && pace * beats[i + 1] >= strides[i + 1].length) {
        i += 1;
      }
      const now = strides[i]; const next = strides[i + 1]; const part = clamp(v / slowest, 0, 1);
      const more = next ? Math.max(0, (pace * beats[i] - now.length)
        / (next.length - now.length - pace * (beats[i + 1] - beats[i]))) : 0;
      out[i] = part * (1 - more); if (more) { out[i + 1] = part * more; }
      return out;
    },
    time(i, phase) { const { start, duration } = strides[i]; const u = phase + start; return (u - Math.floor(u)) * duration; },
    holds: Boolean(strides[0].down),
    stands(shares, phase, foot) { const u = under(phase, foot); return u >= edge(shares, foot, 0) && u <= edge(shares, foot, 1); },
    lands(shares, phase, foot) { const u = under(phase, foot) - edge(shares, foot, 0); return u < 0 ? -u : 1 - u; },
  };
}

export function createLegs() {
  const legs = { phase: 0, shares: [], weight: 0 };
  // how far these legs are when `cycles` have gone by from here (m)
  const covers = ({ strides }, cycles) => legs.shares.reduce((sum, k, i) => (k ? sum + k * strides[i].at(legs.phase + strides[i].start + cycles) : sum), 0);
  legs.rest = () => { legs.shares = []; legs.weight = 0; };
  // `metres`: how far the body went in dt seconds; `spin`: how fast it turned (rad/s)
  legs.step = (dt, gait, metres, spin = 0) => {
    if (dt <= 0) { return; }
    const want = gait.shares(metres / dt);
    // one who sets off does it with one foot under the body
    if (gait.holds && metres > 0 && !legs.weight) { legs.phase = (Math.round(legs.phase * 2) / 2) % 1; }
    const shift = gait.holds ? 0 : Math.min(0.3, Math.abs(spin) * 0.16); // a pet that turns on the spot shifts its feet
    const shifts = shift > want.reduce((a, b) => a + b, 0);
    if (shifts) { want.fill(0); want[0] = shift; }
    // all shares go there together, so they never add up to more than one figure
    const far = want.reduce((most, k, i) => Math.max(most, Math.abs(k - (legs.shares[i] || 0))), 0);
    const part = far > EASE * dt ? (EASE * dt) / far : 1;
    legs.shares = want.map((k, i) => { const now = legs.shares[i] || 0; return part === 1 ? k : now + (k - now) * part; });
    legs.weight = legs.shares.reduce((a, b) => a + b, 0);
    let cycles = 0;
    if (metres > 0 && legs.weight > 0) {
      const length = legs.shares.reduce((sum, k, i) => sum + k * gait.strides[i].length, 0);
      const most = (gait.quick ?? QUICK) * dt; const goal = covers(gait, 0) + metres;
      cycles = Math.min(most, metres / length);
      // a recording does not go evenly: each time nearer to the metres really gone
      for (let i = 0; i < 5; i++) { cycles = clamp(cycles + (goal - covers(gait, cycles)) / length, 0, most); }
    }
    if (shifts) { cycles = Math.max(cycles, (SHIFT * dt) / gait.strides[0].duration); }
    legs.phase = (legs.phase + cycles) % 1;
  };
  return legs;
}

/* A pet's legs (its models bring no walk): a trot, each pair of opposite legs in step. phase in
   cycles, `swing` the widest angle at the hip (rad) → [left fore, right fore, left hind, right hind],
   each {angle: forward positive, lift: 0..1}. A foot on the ground goes back evenly, so it holds it. */
export function petLegs(phase, swing) {
  return [0, 0.5, 0.5, 0].map((off) => {
    const p = (((phase + off) % 1) + 1) % 1;
    if (p < 0.5) { return { angle: swing * (1 - 4 * p), lift: 0 }; }
    const u = (p - 0.5) * 2;
    return { angle: -swing * Math.cos(Math.PI * u), lift: Math.sin(Math.PI * u) };
  });
}
