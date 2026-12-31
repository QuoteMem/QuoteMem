/* A parking space within reach of E, in the same local metres as the chassis.
   The caller owns the vehicle and only moves it once all the checks pass. */
import { CAR } from "./real-cars.js";
import { BIKE } from "./real-bikes.js";

export function pickup(here, facing, free, floor, boardable, bike) {
  // Beside a door first, then with the boot towards the walker.
  const spaces = bike ? [[1.2, 1.25], [0.5, 1.1], [2.15, 0]] : [[2, 2.24], [2.8, 1.72], [3.68, 0], [0.6, 1.84],
    [3.8, 1.75], [4.06, 0], [1.6, 2.72]];
  const samples = bike ? [0, -0.55, 0.55, 1.2, 1.9, 2.6] :
    [0, -1.76, -0.88, 0.88, 1.76, 2.7, 3.6, 4.5];
  const [w, d] = bike ? [BIKE.w, BIKE.d] : [CAR.long, CAR.wide];
  for (const [along, side] of spaces) {
    for (const turn of [0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6, 7, -7, 8]) {
      const yaw = facing + turn * Math.PI / 8;
      const c = Math.cos(yaw), s = Math.sin(yaw);
      for (const offset of side ? [side, -side] : [0]) {
        const x = here.x + c * along + s * offset;
        const z = here.z - s * along + c * offset;
        if (!samples.every(a => free(x + c * a, z - s * a, bike ? 0.51 : 1.1))) { continue; }
        const y = floor(x, z);
        if (!Number.isFinite(y)) { continue; }
        // Check both wheel tracks and the first metres ahead for steps and holes.
        const clampGrade = g => Number.isFinite(g) ? Math.max(-0.16, Math.min(0.16, g)) : 0;
        const ga = clampGrade(floor(x + c, z - s) - y);
        const gb = clampGrade(floor(x + s, z + c) - y);
        let level = true;
        for (const b of bike ? [0] : [-0.8, 0.8]) {
          let last;
          for (let a = -w; a < (bike ? 2.7 : 4.6); a += 0.48) {
            const h = floor(x + c * a + s * b, z - s * a + c * b);
            if (!Number.isFinite(h) || Math.abs(h - (y + ga * a + gb * b)) > 0.22 ||
                (last != null && Math.abs(h - last) > 0.085)) { level = false; break; }
            last = h;
          }
        }
        const spot = { x, z, yaw, y, w, d, kind: bike ? "bike" : "car" };
        if (level && boardable(spot)) { return spot; }
      }
    }
  }
  return null;
}
