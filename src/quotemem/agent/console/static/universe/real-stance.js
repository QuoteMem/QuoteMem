/* The free walker's silhouette in metres. Keep an unfulfilled request while
   walking out from under cover or turning to make room for the legs. */
import { HEAD } from "./real-solid.js";

const smooth = t => t * t * (3 - 2 * t);
const bend = depth => smooth(Math.min(1, depth));
const stretch = depth => smooth(Math.max(0, depth - 1));

export function createStance() {
  const pose = {
    scale: 1, depth: 0, want: 0, phase: 0, motion: 0, blocked: false, safe: null,
    get active() { return Boolean(this.want || this.depth); },
    get crouch() { return bend(this.depth); },
    get prone() { return stretch(this.depth); },
    get drop() { return 0.39 * this.crouch + 0.44 * this.prone; },
    get reach() { return this.scale * 0.78 * this.prone; },
    get standing() { return HEAD * this.scale; },
    get speed() { return this.scale * (1.12 - 0.68 * this.prone); },
    // `on`: a key held down asks for it outright. Let go, it takes back only what it asked for.
    toggle(kind, on) {
      const to = kind === "prone" ? 2 : 1;
      if (on === false && this.want !== to) { return; }
      this.want = (on ?? this.want !== to) ? to : 0;
      this.blocked = false;
    },
    reset() {
      this.depth = this.want = this.phase = this.motion = 0;
      this.blocked = false;
      this.safe = null;
    },
    settle(dt, reduced, fits) {
      this.still = reduced;
      if (reduced) { this.motion = 0; }
      const { want, depth } = this;
      // Reserve the full space before starting to unfold.
      this.blocked = depth !== want && !fits(want);
      if (this.blocked || depth === want) { return; }
      const up = want < depth;
      const seconds = (up ? depth > 1 : depth >= 1) ? 0.53 : 0.32;
      this.depth = reduced ? want : up ? Math.max(want, depth - dt / seconds)
        : Math.min(want, depth + dt / seconds);
    },
    stride(dt, distance, spin) {
      if (this.still) { return; }
      const stride = (0.98 - 0.4 * this.prone) * this.scale;
      this.phase = (1 + this.phase + (distance + Math.abs(spin) * dt * 0.19) / stride) % 1;
      const speed = Math.min(1, (Math.abs(distance) / dt + Math.abs(spin) * 0.25) / this.speed);
      this.motion += (speed - this.motion) * (1 - Math.exp(-dt * 19));
    },
    fits(x, z, yaw, clear, depth = this.depth) {
      const flat = stretch(depth);
      const height = this.standing - (0.42 * bend(depth) + 0.86 * flat) * this.scale;
      const width = 0.32 + flat * 0.16 * this.scale;
      if (!clear(x, z, height, width)) { return false; }
      if (!flat) { return true; }
      const r = flat * this.scale * 0.39;
      const dx = Math.sin(yaw) * r, dz = Math.cos(yaw) * r;
      for (const i of [-2, -1, 1, 2]) {
        if (!clear(x + i * dx, z + i * dz, height, Math.abs(i) === 1 ? width : 0.32)) {
          return false;
        }
      }
      return true;
    },
  };
  return pose;
}
