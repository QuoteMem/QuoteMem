/* QuoteMem memory universe: the Cloud Isles skin's small drawings, built as inline SVG.

   - type icons  one simple line icon per kind of subject (a house for you, a person, a paw, a
                 building, tools, a pin, a tent, a flame, a box, a star, a signpost), drawn before
                 every name plate
   - keys        the guide's drawings (guide.js), in the colours the islands paint things (isles.js):
                 figures and islands, a coin, a bridge and its three kinds, a plaza, the planks'
                 states, the road, a path, a trail, a signpost

   Every drawing is made with createElementNS from fixed shapes (no markup strings, no data text),
   aria-hidden: the words next to it say what it is. Loaded only when the Cloud Isles skin is on. */

const NS = "http://www.w3.org/2000/svg";

/* The kinds; any other type is drawn as "other". */
export const ISLE_ICON_KINDS = Object.freeze([
  "user", "person", "pet", "organization", "project", "place", "group", "activity", "object", "event", "other",
]);

/* Each icon on a 24 x 24 grid, stroked in the current colour (2 px, round ends); a shape marked
   `fill` is filled instead. */
const ICONS = Object.freeze({
  user: [ // home: a cottage
    ["path", { d: "M3.5 11.5 12 4.5l8.5 7" }],
    ["path", { d: "M6 9.8v9.7h12V9.8" }],
    ["path", { d: "M10.2 19.5v-5h3.6v5" }],
  ],
  person: [
    ["circle", { cx: 12, cy: 7.8, r: 3.6 }],
    ["path", { d: "M4.8 20.2c.4-4.2 3.3-6.8 7.2-6.8s6.8 2.6 7.2 6.8" }],
  ],
  pet: [ // a paw print
    ["ellipse", { cx: 12, cy: 15.6, rx: 4.3, ry: 3.7, fill: true }],
    ["circle", { cx: 5.6, cy: 10.6, r: 1.9, fill: true }],
    ["circle", { cx: 9.4, cy: 6.6, r: 1.9, fill: true }],
    ["circle", { cx: 14.6, cy: 6.6, r: 1.9, fill: true }],
    ["circle", { cx: 18.4, cy: 10.6, r: 1.9, fill: true }],
  ],
  organization: [ // a building with windows
    ["path", { d: "M5 20.5v-16h9v16M14 9.5h5v11M3 20.5h18" }],
    ["path", { d: "M8 8h3M8 11.5h3M8 15h3M16.5 13h.5M16.5 16.5h.5" }],
  ],
  project: [ // tools: a hammer across a wrench
    ["path", { d: "M5 19 13.5 10.5" }],
    ["path", { d: "M11.2 5.8 14.6 2.4l6.9 6.9-3.4 3.4z" }],
    ["path", { d: "M19 19 9.8 9.8M7.6 3.6a3.4 3.4 0 0 0-4 4l2.3.1 1.8-1.8z" }],
  ],
  place: [ // a map pin
    ["path", { d: "M12 21.2s-6.6-6.1-6.6-11.1a6.6 6.6 0 0 1 13.2 0c0 5-6.6 11.1-6.6 11.1z" }],
    ["circle", { cx: 12, cy: 10, r: 2.4 }],
  ],
  group: [ // a tent
    ["path", { d: "M2.8 19.8h18.4M4.8 19.8 12 6.2l7.2 13.6M12 6.2 10.6 3.6M12 6.2l1.4-2.6" }],
    ["path", { d: "M9.6 19.8 12 14.4l2.4 5.4" }],
  ],
  activity: [ // a campfire: a flame over two logs
    ["path", { d: "M12 3.2c.8 2.8 4.2 4.5 4.2 8.3a4.2 4.2 0 0 1-8.4 0c0-1.9 1-3.1 1.9-4.1.3 1.4.9 2.2 1.6 2.4-.3-2.3-.1-4.5.7-6.6z" }],
    ["path", { d: "M4.5 20.6 19.5 17M4.5 17l15 3.6" }],
  ],
  object: [ // a box
    ["path", { d: "M3.8 7.8 12 3.8l8.2 4v8.6l-8.2 4-8.2-4z" }],
    ["path", { d: "M3.8 7.8 12 11.8l8.2-4M12 11.8v8.6" }],
  ],
  event: [ // a star
    ["path", { d: "M12 3.2l2.7 5.6 6 .8-4.4 4.2 1.1 6-5.4-2.9-5.4 2.9 1.1-6-4.4-4.2 6-.8z" }],
  ],
  other: [ // a signpost
    ["path", { d: "M12 3v18M8.5 21h7" }],
    ["path", { d: "M12 5.2h6.6l2 2.3-2 2.3H12zM12 12.4H5.4l-2 2.3 2 2.3H12" }],
  ],
});

/* The kind an icon is drawn for: the type itself when it has one, else "other". */
export function isleIconKind(type) {
  return Object.prototype.hasOwnProperty.call(ICONS, type) ? type : "other";
}

function node(tag, attrs) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) { el.setAttribute(k, String(v)); }
  return el;
}

function svg(cls, w, h) {
  const el = node("svg", { viewBox: `0 0 ${w} ${h}`, width: w, height: h, "aria-hidden": "true", focusable: "false" });
  el.setAttribute("class", cls);
  return el;
}

/* The type's icon as an <svg class="isl-icon" data-kind=…>, 24 x 24 (CSS sizes it). */
export function isleIcon(type, cls = "isl-icon") {
  const kind = isleIconKind(type);
  const el = svg(cls, 24, 24);
  el.setAttribute("data-kind", kind);
  for (const [tag, a] of ICONS[kind]) {
    const attrs = Object.assign({}, a);
    const filled = attrs.fill === true;
    delete attrs.fill;
    const shape = node(tag, attrs);
    shape.setAttribute("class", filled ? "isl-icon-fill" : "isl-icon-line");
    el.appendChild(shape);
  }
  return el;
}

/* A name plate's icon: a small disc in the type's colour with the icon on it, put first in the
   plate's main line (before the pick badge). `prev` is the plate's last icon, replaced when the
   kind changes; null removes it. The colour comes from the skin's table (isles-skin.js). */
export function placeIsleIcon(main, prev, type, hue) {
  if (prev) { prev.remove(); }
  if (type === null || type === undefined) { return null; }
  const chip = document.createElement("span");
  chip.className = "isl-kind";
  chip.setAttribute("aria-hidden", "true");
  if (hue) { chip.style.setProperty("--isl-kind", hue); } // CSSOM: allowed by the page's CSP
  chip.appendChild(isleIcon(type));
  main.insertBefore(chip, main.firstChild);
  return chip;
}

/* ---- The guide's keys ------------------------------------------------------------------- */

/* The colours isles.js paints planks and coins in, by state (keep the two in step). */
export const ISLE_SWATCH = Object.freeze({
  wood: "#b87a44", woodLight: "#c98f55", woodDark: "#6e4426",
  amber: "#ffbf4a", glow: "#ffd27a",
  past: "#97a184", pastMoss: "#7fa65a",
  cracked: "#8a6440",
  mark: "#a3622f", road: "#ecd3a0", // the Memory universe's planks and road (isles-universe.js)
  coin: "#fff0cc", coinRim: "#c9a96a",
  gold: "#ffc63d", goldRim: "#b97f12",
  grass: "#6cc24a", grassRim: "#93d862", earth: "#a2703f", earthDark: "#84552f", rock: "#8f919c",
  rope: "#d9b77c", stone: "#bcb7ab", ink: "#1f1a30", plate: "#5a3a22", plateText: "#fff7e2",
});

const S = ISLE_SWATCH;

/* A plank seen a little from above: its top face, a darker front edge, two grain lines. */
function plank(g, x, y, w, top, edge, grain) {
  g.appendChild(node("rect", { x, y: y + 6, width: w, height: 3.4, rx: 1, fill: edge }));
  g.appendChild(node("rect", { x, y, width: w, height: 7, rx: 1.4, fill: top }));
  g.appendChild(node("path", { d: `M${x + 3} ${y + 2.2}h${w * 0.45}M${x + w * 0.35} ${y + 4.6}h${w * 0.5}`, stroke: grain, "stroke-width": 0.8, "stroke-linecap": "round", fill: "none" }));
}

/* A coin standing a little tilted: its rim below, its face above. */
function coin(g, cx, cy, face, rim) {
  g.appendChild(node("ellipse", { cx, cy: cy + 1.6, rx: 7, ry: 7, fill: rim }));
  g.appendChild(node("ellipse", { cx, cy, rx: 7, ry: 7, fill: face }));
  g.appendChild(node("ellipse", { cx, cy, rx: 4.4, ry: 4.4, fill: "none", stroke: rim, "stroke-width": 1 }));
}

/* The shared plank in one of its states: current | own | past | outdated. */
function statePlank(g, x, y, w, state) {
  if (state === "own") {
    g.appendChild(node("rect", { x: x - 1.5, y: y - 1.5, width: w + 3, height: 12, rx: 4, fill: S.glow, opacity: 0.5 }));
    plank(g, x, y, w, S.amber, "#d9952a", "#fff1c8");
  } else if (state === "past") {
    plank(g, x, y, w, S.past, "#6f7a5e", "#c3c9b4");
    g.appendChild(node("path", { d: `M${x + 2} ${y + 0.4}c1.6-1.4 3.4-1.2 4.8 0`, stroke: S.pastMoss, "stroke-width": 1.8, "stroke-linecap": "round", fill: "none" }));
  } else if (state === "outdated") {
    plank(g, x, y, w, S.cracked, "#5e4328", "#a8845c");
    g.appendChild(node("path", { d: `M${x + w * 0.4} ${y}l2.2 2.4-1.6 1.6 2.4 2.6-1 1.4`, stroke: S.ink, "stroke-width": 1.1, "stroke-linejoin": "round", "stroke-linecap": "round", fill: "none" }));
  } else {
    plank(g, x, y, w, S.wood, S.woodDark, S.woodLight);
  }
}

/* A small floating island: grass cap, an earth cone in two bands, a loose stone. */
function island(g, cx, top, w) {
  const h = w * 0.62;
  g.appendChild(node("path", { d: `M${cx - w / 2} ${top + 2}L${cx} ${top + h}L${cx + w / 2} ${top + 2}z`, fill: S.earth }));
  g.appendChild(node("path", { d: `M${cx - w * 0.3} ${top + h * 0.38}L${cx} ${top + h}L${cx + w * 0.3} ${top + h * 0.38}z`, fill: S.earthDark }));
  g.appendChild(node("ellipse", { cx, cy: top + 1.6, rx: w / 2 + 0.8, ry: 2.6, fill: S.grass }));
  g.appendChild(node("ellipse", { cx, cy: top + 0.9, rx: w / 2 - 1.5, ry: 1.5, fill: S.grassRim }));
}

/* A small figure (its feet at y) in a type's colour. */
function figure(g, x, y, fill) {
  g.appendChild(node("rect", { x: x - 2.2, y: y - 6.4, width: 4.4, height: 6.4, rx: 1.8, fill }));
  g.appendChild(node("circle", { cx: x, cy: y - 8, r: 2.4, fill: "#f2c9a0" }));
}
const line = (g, d, stroke, width, more = {}) => g.appendChild(node("path", { d, stroke, "stroke-width": width, fill: "none", "stroke-linecap": "round", ...more }));
const ROSE = "#e8799a"; // a person's colour
const HUE = "#7fa6ec"; // a lane's own hue
// a lane of the Memory universe from x0 to x1, and one memory on its near half
function path(g, x0, x1) { line(g, `M${x0} 14H${x1}`, HUE, 4.6, { "stroke-linecap": "butt" }); line(g, `M${x0} 17H${x1}`, "#587cc0", 1.4, { "stroke-linecap": "butt" }); }
function mark(g, x, y, fill, big = 1) { g.appendChild(node("rect", { x, y: y - 1.6 * big, width: 3.2 * big, height: 3.4 * big, rx: 0.5, fill })); }

/* The guide's keys (guide.js), by name: each drawn as the islands draw it. */
const ART = Object.freeze({
  star(g) { // you: the amber figure by the cottage
    island(g, 20, 13, 30);
    g.appendChild(node("path", { d: "M23 13V8.6l4.5-3.6 4.5 3.6V13z", fill: "#f4e3c1", stroke: S.woodDark, "stroke-width": 0.8 }));
    line(g, "M22.2 9 27.5 4.6 32.8 9", "#b0533c", 1.6);
    figure(g, 15, 13, "#e0a73a");
  },
  planet(g) { island(g, 20, 13, 26); figure(g, 20, 13, ROSE); },
  coin(g) { island(g, 20, 15, 24); coin(g, 7, 9, S.coin, S.coinRim); coin(g, 33, 8, S.gold, S.goldRim); },
  bridge(g) { // planks on a rope bridge, its number on a plate
    line(g, "M2 10q18 9 36 0", S.rope, 1.2);
    for (let i = 0; i < 7; i++) {
      const y = 13 + Math.sin((i / 6) * Math.PI) * 3.4;
      g.appendChild(node("rect", { x: 4 + i * 5, y, width: 3.8, height: 5, rx: 0.8, fill: i === 5 ? S.amber : i === 1 ? S.past : S.wood }));
    }
    g.appendChild(node("rect", { x: 13.5, y: 1, width: 13, height: 9.6, rx: 2, fill: S.plate }));
    const t = node("text", { x: 20, y: 8.6, "text-anchor": "middle", "font-size": 8, "font-weight": 700, fill: S.plateText });
    t.textContent = "12"; // a fixed sample number, not data
    g.appendChild(t);
  },
  kinds(g) { // rope, timber, stone
    line(g, "M1 7q18 4 38 0M1 3q18 4 38 0", S.rope, 1.2);
    line(g, "M1 14.5H39M1 11H39M6 11V14.5M15 11V14.5M25 11V14.5M34 11V14.5", S.wood, 1.5);
    g.appendChild(node("path", { d: "M1 23q4-5 19-5t19 5h-6q-4-3-13-3t-13 3z", fill: S.stone }));
  },
  plaza(g) {
    for (const [cx, cy, rx] of [[2.2, 4.4, 1.3], [5.8, 6.4, 1.7], [37.8, 4.4, 1.3], [34.2, 6.4, 1.7]]) { g.appendChild(node("ellipse", { cx, cy, rx, ry: rx * 0.65, fill: S.stone })); } // stepping stones toward its members
    g.appendChild(node("ellipse", { cx: 20, cy: 13.6, rx: 11, ry: 6, fill: "#8f8a7f" }));
    g.appendChild(node("ellipse", { cx: 20, cy: 12, rx: 11, ry: 6, fill: S.stone }));
    [[15.5, 9.6], [20.6, 9.6], [15.5, 12.8], [20.6, 12.8]].forEach(([x, y], i) => g.appendChild(node("rect", { x, y, width: 4.2, height: 2.5, rx: 0.5, fill: i === 3 ? S.amber : S.wood })));
  },
  states(g) { statePlank(g, 1.5, 7, 10, "own"); statePlank(g, 15, 7, 10, "past"); statePlank(g, 28.5, 7, 10, "outdated"); },
  // the Memory universe: the wooden road on its islands, the lanes in their partners' hues
  road(g) {
    island(g, 11, 14, 12); island(g, 30, 14, 12);
    line(g, "M2 11.5H38", S.road, 5); line(g, "M2 14H38", "#c9a565", 1);
    for (let i = 0; i < 4; i++) { mark(g, 6 + i * 8, 11.4, i === 2 ? S.amber : S.mark); }
  },
  lane(g) { path(g, 2, 27); for (let i = 0; i < 3; i++) { mark(g, 5 + i * 7, 14.4, S.mark); } island(g, 32, 14, 12); figure(g, 32, 15, ROSE); },
  start(g) { path(g, 10, 38); g.appendChild(node("ellipse", { cx: 10, cy: 14, rx: 6.4, ry: 4, fill: HUE })); g.appendChild(node("ellipse", { cx: 10, cy: 13.6, rx: 3, ry: 1.8, fill: "#fff6df" })); },
  plank(g) { path(g, 2, 38); mark(g, 17, 14.4, S.mark, 1.7); },
  trail(g) { island(g, 8, 14, 12); figure(g, 8, 15, ROSE); line(g, "M16 14H38", HUE, 1.6, { "stroke-dasharray": "3 3.4" }); },
  sign(g) {
    path(g, 2, 24);
    g.appendChild(node("rect", { x: 29, y: 5, width: 2, height: 13, fill: S.woodDark }));
    g.appendChild(node("rect", { x: 25.5, y: 4, width: 12, height: 5.6, rx: 0.8, fill: HUE }));
  },
  marks(g) { path(g, 1, 39); mark(g, 6, 14.4, S.amber, 1.5); mark(g, 18, 14.4, S.past, 1.5); mark(g, 30, 14.4, S.cracked, 1.5); line(g, "M33 13.2l1 1.8-1 1.4 1 1.6", S.ink, 0.9); },
});
export function isleLegendArt(name) {
  const el = svg("isl-swatch", 40, 24);
  const g = node("g", {});
  el.appendChild(g);
  ART[name](g);
  return el;
}

/* The "i" of the info button, stroked like the page's other icons. */
export function isleInfoIcon() {
  const el = svg("icon isl-info-icon", 24, 24);
  el.appendChild(node("circle", { cx: 12, cy: 12, r: 9 }));
  el.appendChild(node("path", { d: "M12 10.8v6" }));
  el.appendChild(node("circle", { class: "dot", cx: 12, cy: 7.4, r: 0.6 }));
  return el;
}
