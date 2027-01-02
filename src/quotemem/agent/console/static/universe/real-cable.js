/* A detachable lift. One clock drives the cars, their doors and all passengers.
   Distances are horizontal metres along the line. A station faces out along
   the rope, with departures on its right and arrivals on its left. */
const { sin, cos, PI, hypot, min, max } = Math;
const clamp = t => max(0, min(1, t));
const mix = (a, b, t) => a + (b - a) * t;
const mod = (x, n) => x - n * Math.floor(x / n);
const gauge = 3.25, wheel = 3, turn = 24, half = 119, run = half - turn;
const count = 22, interval = 2 * half / count;
const crawl = (2 * wheel + PI * gauge) / turn, slow = 5, ramp = 5;
export const hanger = 6.04;

export function ropeway(line) {
  const { ends, supports, sag } = line;
  const [a, b] = ends;
  const length = hypot(b.x - a.x, b.z - a.z);
  const yaw = Math.atan2(b.x - a.x, b.z - a.z);
  const lead = slow * crawl;
  const spans = [[lead, 0, a.y], ...supports, [length - lead, 0, b.y]];
  const speed = (length - 2 * lead - ramp * crawl) / (run - 2 * slow - ramp);
  const stations = ends.map((p, i) => {
    const angle = yaw + i * PI, dx = sin(angle), dz = cos(angle);
    function at(s, right = 0) {
      return { x: p.x + dx * s - dz * right, z: p.z + dz * s + dx * right };
    }
    return { ...p, angle, at, index: i, platform: at(0, 5.9), exit: at(0, -9.6) };
  });
  function height(s) {
    if (s <= lead) { return a.y; }
    if (s >= length - lead) { return b.y; }
    let i = 0;
    while (s > spans[i + 1][0]) { i++; }
    const u = spans[i], v = spans[i + 1], f = (s - u[0]) / (v[0] - u[0]);
    return mix(u[2], v[2], f) - 4 * sag[i] * f * (1 - f);
  }
  function distance(t) {
    if (t > run / 2) { return length - distance(run - t); }
    const d = max(0, t - slow), r = min(ramp, d);
    return crawl * t + (speed - crawl) * (0.5 * r * r / ramp + d - r);
  }
  function cabin(clock, id) {
    const phase = mod(clock + interval * id, 2 * half);
    const end = +(phase >= half), from = stations[end], to = stations[1 - end];
    const t = phase - end * half;
    let angle = from.angle, s, right = gauge;
    if (t <= run) { s = distance(t); }
    else {
      const d = crawl * (t - run), u = clamp((d - wheel) / (PI * gauge)) * PI;
      s = length + min(d, wheel, turn * crawl - d) + gauge * sin(u);
      right *= cos(u);
      angle += u;
    }
    const along = end ? length - s : s, y = height(along);
    const door = clamp((5 - min(t, half - t, Math.abs(t - run))) / 1.15);
    const slope = (height(along + 2) - height(along - 2)) / 4;
    const change = (height(along + 5) + height(along - 5) - 2 * y) / 5;
    const swing = clamp(min(t, Math.abs(run - t)) - slow);
    return { ...from.at(s, right), y, angle, along, door, t, id, end, slope,
      tilt: swing * (0.009 * sin(1.42 * clock + id) + 0.046 * change * (end ? -1 : 1)),
      roll: swing * 0.008 * sin(1.65 * clock + id), to };
  }
  function dispatch(clock, end) {
    // Reserve the first door that will stay open for the whole crossing.
    let wait = Infinity, id;
    for (let i = 0; i < count; i++) {
      const dt = mod(half * end - clock - i * interval - 2, half * 2);
      if (dt < wait) { wait = dt; id = i; }
    }
    return { id, start: clock + wait + 2 };
  }
  return { stations, supports, spans, height, cabin, dispatch, length, count, run, interval, speed };
}

// A point in a car, or on the extension of its floor on the platform.
export function passenger(c, right, ahead) {
  const dx = sin(c.angle), dz = cos(c.angle);
  return { x: c.x + dx * ahead - dz * right, y: c.y + right * c.roll - ahead * c.tilt,
    z: c.z + dz * ahead + dx * right, angle: c.angle };
}

export function journey(rope, clock, end, start) {
  const { id, start: departure } = rope.dispatch(clock, end);
  const origin = rope.stations[end], destination = rope.stations[1 - end];
  const arrive = departure + rope.run;
  function sample(now) {
    const t = now - departure, left = arrive - now;
    const cabin = rope.cabin(now, id);
    const inCar = t >= 1.6 && left >= 1.6;
    const done = now >= arrive + 2;
    const crossing = !inCar && t >= -1 && left >= -2;
    const p = passenger(cabin, 0.18, 0.55);
    p.ground = 0;
    if (t < -1) {
      const k = clamp((now - clock) / min(1.7, departure - clock - 1));
      p.x = mix(start.x, origin.platform.x, k);
      p.z = mix(start.z, origin.platform.z, k);
      p.y = mix(start.y - 0.07, origin.y, k);
      p.angle = origin.angle + PI / 2;
    } else if (crossing) {
      const out = left < 1.6, stop = out ? destination.exit : origin.platform;
      const k = out ? clamp((1.6 - left) / 3.6) : clamp((1.6 - t) / 2.6);
      const at = passenger(cabin, mix(0.18, 2.75, k), 0.55 * max(0, 1 - 3 * k));
      const blend = out ? clamp(1.9 * k - 0.9) : clamp(3 * k - 2);
      if (out) { p.ground = blend; }
      p.x = mix(at.x, stop.x, blend); p.z = mix(at.z, stop.z, blend);
      p.angle += (out ? -1 : 1) * PI / 2 * clamp(k * 4);
    }
    return { ...p, cabin, done, crossing, inCar, waiting: t < -1, left };
  }
  return { id, sample, departure, arrive, origin, destination };
}

// Traveller coordinates are in world metres. Only the station and rope
// calculations above know the pack axes.
export function takeLift(rope, time, end, walk, start, world, street) {
  const ride = journey(rope, time, end, start);
  const { destination, origin } = ride;
  const mates = street.companions().filter(b => b.guest === "with");
  const slots = [[-0.42, 0.27], [-0.42, -0.42], [0.22, -0.56], [0.67, -0.14],
    [0.68, 0.56], [-0.45, 0.83], [0.02, -0.86]];
  let at = ride.sample(time);
  const landing = stop => world({ ...stop.exit, y: stop.y, angle: stop.exitYaw ?? stop.angle + PI / 2 });
  function safe() { return at.left < rope.run / 2 ? landing(destination) : world({ ...origin.platform, angle: origin.angle }); }
  function finish(interrupted = false) {
    const p = interrupted ? safe() : landing(destination);
    walk.put(p.x, p.z, p.yaw);
    for (const b of mates) { if (b.guest === "with") { street.accompany(b, p); } }
  }
  function step(now, dt, gait) {
    at = ride.sample(now);
    if (at.done) { finish(); return false; }
    const p = world(at);
    const steps = at.crossing || at.waiting ? hypot(p.x - walk.x, p.z - walk.z) : 0;
    walk.x = p.x; walk.z = p.z; walk.yaw = p.yaw;
    if (dt) { walk.legs.step(dt, gait, steps); }
    return true;
  }
  function guest(b) {
    const i = mates.indexOf(b);
    if (i < 0 || !slots[i] || at.waiting || b.guest !== "with") { return null; }
    return world(passenger(at.cabin, ...slots[i]));
  }
  return { id: ride.id, length: rope.length, run: rope.run, safe, finish, step, guest, get position() { return world(at); },
    get state() { return at; }, get toward() { return destination.name; } };
}

// The sound engine owns the bus, the switch and the lifetime of a voice.
// Every source has a short tail even when the view is taken away mid-frame.
export function cableSound() {
  let audio, outlet, until = 0, noise, roller = null, door = false;
  function play(ctx, bus, ride, near, sliding, supports) {
    if (!ride && !near) { door = false; roller = null; return; }
    if (audio !== ctx || outlet !== bus) {
      audio = ctx; outlet = bus; until = 0; roller = null; door = false;
      noise = ctx.createBuffer(1, ctx.sampleRate, ctx.sampleRate);
      const data = noise.getChannelData(0);
      for (let i = 0; i < data.length; i++) { data[i] = Math.random() * 2 - 1; }
    }
    const now = ctx.currentTime;
    function voice(hz, end, gain, duration, hiss = false, delay = 0) {
      const t = now + delay;
      const source = hiss ? ctx.createBufferSource() : ctx.createOscillator();
      const volume = ctx.createGain();
      if (hiss) {
        source.buffer = noise;
        const filter = ctx.createBiquadFilter();
        filter.type = "lowpass"; filter.frequency.value = hz;
        source.connect(filter); filter.connect(volume);
      } else {
        source.frequency.setValueAtTime(hz, t);
        source.frequency.exponentialRampToValueAtTime(end, t + duration);
        source.connect(volume);
      }
      volume.connect(bus);
      const fade = Math.min(0.15, duration * 0.35);
      volume.gain.setValueAtTime(0, t);
      volume.gain.linearRampToValueAtTime(gain, t + fade);
      volume.gain.linearRampToValueAtTime(0, t + duration);
      source.start(t); source.stop(t + duration);
    }
    if (until <= now && (near || ride)) {
      until = now + 0.15;
      if (near) {
        voice(81, 81, near * 0.043, 0.32); voice(163, 163, near * 0.008, 0.32);
      }
      if (ride?.inCar && !near) {
        voice(520 + 120 * sin(now), 0, 0.049, 0.35, true);
        if (sin(1.42 * now) > 0.988) { voice(290, 210, 0.007, 0.23); }
      }
    }
    const tower = ride?.inCar && supports.find(([s]) => Math.abs(s - ride.cabin.along) < 2.1);
    if (tower && tower !== roller) {
      for (let i = 0; i < 4; i++) {
        voice(165, 74, 0.032, 0.09, false, i * 0.084);
        voice(1350, 0, 0.065, 0.056, true, i * 0.084);
      }
    }
    roller = tower;
    if (sliding && !door && near) {
      voice(1450, 0, near * 0.064, 0.74, true);
      voice(247, 120, near * 0.029, 0.09, false, 0.7);
    }
    door = sliding;
  }
  return play;
}
