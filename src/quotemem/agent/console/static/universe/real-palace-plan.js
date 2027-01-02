/* The ground plan of a small palace between court and garden, in its own metres:
   u to the east, v up from the floor of the salon, w to the south, towards the garden. */
const room = (id, u0, u1, w0, w1, height, v0 = 0) => Object.freeze({ id, v0, u0, u1, w0, w1, height });
// side: the wall it is in. at: its middle along that wall (u, or w in the east and west walls).
const opening = (id, place, side, at, width, sill, head, more = {}) =>
  Object.freeze({ id, room: place, v0: 0, side, at, width, sill, head, ...more });
// A doorway between two rooms, its leaves folded back against the wall of the second.
const passage = (from, to, u, w, along, width, head, v0 = 0) =>
  Object.freeze({ from, to, u, w, along, width, head, v0 });

const LOWER = Object.freeze({
  outer: Object.freeze({ u0: -22, u1: 22, w0: -8, w1: 8, bow: Object.freeze({ u0: -6.6, u1: 6.6, w1: 9.4 }) }),
  // Rail centres include hanging height. Local x follows the rod, +z faces the room.
  rails: Object.freeze([
    Object.freeze({ u: -16.09, w: -1.14, turn: 0, length: 3.72, v: 8.04 }),
    Object.freeze({ u: -20.84, w: 5.53, turn: Math.PI / 2, length: 2.58, v: 8.04 }),
  ]),
  dais: Object.freeze({ u: -19.36, w: 0.62, radius: 0.92, v: 6, height: 0.077 }),
  // Heights under the two ends of each flight, including its upper landing.
  flights: Object.freeze([
    Object.freeze({ u: 10.22, w: -2.8, half: 2.38, width: .8, left: 0, right: 3, rise: 1/6 }),
    Object.freeze({ u: 10.22, w: -6.6, half: 2.38, width: .8, left: 6, right: 3, rise: 1/6 }),
  ]),
  wall: 0.6,
  eaves: 10.4,
  plinth: 0.45, // three steps up from the court and from the garden
  rooms: Object.freeze([
    room("vestibule", -6, 6, -7.4, -2, 5),
    room("salon", -6, 6, -1.7, 8.8, 5.6),
    room("music", -13.6, -6.3, -1.7, 7.4, 5),
    room("boudoir", -21.4, -13.9, -1.7, 7.4, 4.6),
    room("tea", 6.3, 13.6, -1.7, 7.4, 5),
    room("bedroom", 13.9, 21.4, -1.7, 7.4, 4.6),
    room("gallery", -21.4, -6.3, -7.4, -2, 5),
    room("stairs", 6.3, 14.1, -7.4, -2, 9.9),
    room("cabinet", 14.4, 21.4, -7.4, -2, 5),
  ]),
  openings: Object.freeze([
    opening("entrance", "vestibule", "north", 0, 2, 0, 3.6, { door: true }),
    opening("hall-w", "vestibule", "north", -3.9, 1.3, 0.5, 3.9),
    opening("hall-e", "vestibule", "north", 3.9, 1.3, 0.5, 3.9),
    opening("garden", "salon", "south", 0, 1.9, 0, 4.6, { door: true, arch: true, curtain: true }),
    opening("salon-w", "salon", "south", -3.7, 1.7, 0, 4.6, { arch: true, curtain: true }),
    opening("salon-e", "salon", "south", 3.7, 1.7, 0, 4.6, { arch: true, curtain: true }),
    ...[["music", -11.75, -8.15], ["boudoir", -19.45, -15.85], ["tea", 8.15, 11.75], ["bedroom", 15.85, 19.45]]
      .flatMap(([id, a, b]) => [opening(id + "-1", id, "south", a, 1.5, 0, 3.9, { curtain: true }),
        opening(id + "-2", id, "south", b, 1.5, 0, 3.9, { curtain: true })]),
    opening("boudoir-3", "boudoir", "west", 2.9, 1.5, 0, 3.9, { curtain: true }),
    opening("bedroom-3", "bedroom", "east", 2.9, 1.5, 0, 3.9, { curtain: true }),
    ...[-19.1, -15.6, -12.1, -8.6].map((at, i) => opening("gallery-" + (i + 1), "gallery", "north", at, 1.4, 0.5, 3.9, { curtain: true })),
    ...[8.6, 12.1, 15.6, 19.1].map((at, i) => opening("cabinet-" + (i + 1),
      i < 2 ? "stairs" : "cabinet", "north", at, 1.4, 0.5, 3.9, { curtain: i >= 2 })),
  ]),
  // All doors stand open, so the rooms make a ring, and from the west window of the boudoir one sees
  // through five rooms to the east window of the bedroom.
  passages: Object.freeze([
    passage("vestibule", "salon", 0, -1.85, "u", 1.8, 3.2),
    passage("vestibule", "gallery", -6.15, -4.7, "w", 1.5, 2.9),
    passage("vestibule", "stairs", 6.15, -4.7, "w", 1.5, 2.9),
    passage("stairs", "cabinet", 14.25, -4.7, "w", 1.3, 2.5),
    passage("salon", "music", -6.15, 2.9, "w", 1.5, 2.9),
    passage("salon", "tea", 6.15, 2.9, "w", 1.5, 2.9),
    passage("music", "boudoir", -13.75, 2.9, "w", 1.5, 2.9),
    passage("tea", "bedroom", 13.75, 2.9, "w", 1.5, 2.9),
    passage("gallery", "boudoir", -19.6, -1.85, "u", 1.5, 2.9),
    passage("cabinet", "bedroom", 19.6, -1.85, "u", 1.5, 2.9),
  ]),
  // Chimney pieces, all on a north wall: the middle of the opening and its width; the flues go straight up.
  hearths: Object.freeze([
    Object.freeze({ room: "salon", u: -3.5, w: -1.7, width: 1.9 }),
    Object.freeze({ room: "music", u: -9.95, w: -1.7, width: 1.5 }),
    Object.freeze({ room: "boudoir", u: -16.3, w: -1.7, width: 1.4 }),
    Object.freeze({ room: "tea", u: 9.95, w: -1.7, width: 1.5 }),
    Object.freeze({ room: "bedroom", u: 16.3, w: -1.7, width: 1.4 }),
  ]),
});

const upper = (id, a, b, c, d) => room(id, a, b, c, d, 3.9, 6);
const door = (from, to, u, w, along, width = 1.5) => passage(from, to, u, w, along, width, 2.7, 6);
const casement = (id, place, side, at, width) =>
  opening(id, place, side, at, width, 0, 3, { v0: 6, curtain: place !== "stairs" && place !== "landing" });
const above = { music: "toilette", boudoir: "wardrobe", tea: "morning", bedroom: "stars", stairs: "stairs" };
export const PALACE_PLAN = Object.freeze({
  ...LOWER,
  dome: Object.freeze({u:0,w:3.55,v:11.6,radius:5,rise:4.7,eye:.8,well:3.9}),
  rooms: Object.freeze([...LOWER.rooms,
    upper("landing", -6, 6, -7.4, -2),
    upper("studio", -13.6, -6.3, -7.4, -2),
    upper("bath", -21.4, -13.9, -7.4, -2),
    upper("toilette", -13.6, -6.3, -1.7, 7.4),
    upper("wardrobe", -21.4, -13.9, -1.7, 7.4),
    upper("morning", 6.3, 13.6, -1.7, 7.4),
    upper("stars", 13.9, 21.4, -1.7, 7.4),
    room("gallery-up", -6, 6, -1.7, 8.8, 4.5, 6),
  ]),
  openings: Object.freeze([...LOWER.openings,
    ...[-3.7,0,3.7].map((at,i) => opening("arch-"+i,"gallery-up","south",at,1.7,.22,3.58,
      {v0:6,arch:true,curtain:true})),
    ...[-3.9, 0, 3.9].map((at,i) => casement("landing-" + i, "landing", "north", at, at ? 1.3 : 2)),
    ...LOWER.openings.filter(o => above[o.room] || o.room === "gallery").map(o =>
      casement("upper-" + o.id, above[o.room] || (o.at < -13.75 ? "bath" : "studio"), o.side, o.at, o.width)),
  ]),
  // Only the facade sees the shuttered bays over the cabinet.
  blind: Object.freeze([15.6, 19.1].map(at => casement("blind-" + at, null, "north", at, 1.4))),
  passages: Object.freeze([...LOWER.passages,
    door("landing", "stairs", 6.15, -6.6, "w", 1.3),
    door("landing", "studio", -6.15, -4.7, "w"),
    door("studio", "bath", -13.75, -4.7, "w"),
    door("studio", "toilette", -7.6, -1.85, "u"),
    door("toilette", "wardrobe", -13.75, 2.9, "w"),
    door("bath", "wardrobe", -19.6, -1.85, "u"),
    door("stairs", "morning", 7.05, -1.85, "u", 1.2),
    door("morning", "stars", 13.75, 2.9, "w"),
    door("landing", "gallery-up", 0, -1.85, "u", 1.8),
    door("landing", "gallery-up", 3.7, -1.85, "u"),
    door("toilette", "gallery-up", -6.15, 4.5, "w", 1.4),
    door("morning", "gallery-up", 6.15, 4.5, "w", 1.4),
  ]),
  hearths: Object.freeze([...LOWER.hearths,
    Object.freeze({ room: "toilette", u: -9.95, w: -1.7, width: 1.5, v0: 6 }),
    Object.freeze({ room: "morning", u: 9.95, w: -1.7, width: 1.5, v0: 6 }),
    Object.freeze({ room: "stars", u: 16.3, w: -1.7, width: 1.4, v0: 6 }),
  ]),
});

// The room a point is in; assign a threshold to the nearest room on this floor.
export function roomAt(plan, u, w, v = 0, margin = 0.16) {
  let best = null, least = margin;
  for (const r of plan.rooms) {
    if (v < r.v0 - .08 || v > r.v0 + r.height + .08) { continue; }
    const d = Math.max(r.u0 - u, u - r.u1, r.w0 - w, w - r.w1);
    if (d < least) { least = d; best = r; }
  }
  return best;
}

// Leave the middle of each painted field clear on the approach from its principal door.
export function suspensionOffset(id) {
  if(id==="salon") return [0,0];
  if(["vestibule","morning","toilette"].includes(id)) return [id==="toilette"?-.92:.92,0];
  return [0,id==="stairs"?-.44:id==="studio"||id==="bath"?.66:-.71];
}
