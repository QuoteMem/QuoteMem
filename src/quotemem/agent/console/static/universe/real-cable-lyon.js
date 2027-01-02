// Pack metres. The forecourt keeps its northern half for turning traffic.
export const line = {
  ends: [
    { name: "Bellecour", x: -42, z: 6, y: 0.17, exitYaw: 1.8 },
    { name: "Fourvière", x: -817, z: -491, y: 125.75, exitYaw: 1.68 },
  ],
  // Chainage, foot of tower, height of passing cabin floor. Sag is per span.
  supports: [[74, 0.08, 36], [364.5, 1.87, 88], [884, 125.9, 163]],
  terrace: {
    id: "terrace", pedestrian: true,
    rows: [[-815, 125.75, -492, 2, 2, 125, 125], [-817, 125.75, -491, 2, 2, 125, 125]],
    end: { x: -817, z: -491, y: 125.75, r: 11.1 },
  },
  access: "fourviere",
  turning: {
    x: -808.5, z: -507, r: 5.2,
    up: [[-825, -500], [-821, -503.2], [-815, -503.2]],
    down: [[-816, -507.8], [-822, -505.5]],
  },
  sag: [0.65, 4.8, 9.8, 0.75],
};
