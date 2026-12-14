/* The guide in the lower left corner ("How to read it", #legend): one short list for the page
   shown, the Memory web or the Memory universe, in the look shown, naming only what that page
   draws there, each row with a key drawn in the look's own style. (The transit map has one look in
   every skin and its own guide, under its panes: transit.js.)

   Rows are i18n keys "guide.<page>.<look>.<row>"; GUIDE lists them in order with the drawing each
   one uses. Parallel City draws the Memory web only: its Memory universe is the Cosmos one, so
   that page shows the Cosmos guide and one line saying so. Cloud Isles' drawings are
   isles-icons.js's, loaded only with that look. */

import { ISLES, REAL, SKIN } from "./skin.js";
import { t } from "./i18n.js";

const { isleLegendArt } = ISLES ? await import("./isles-icons.js") : {};

/* page → look → [row, drawing] */
export const GUIDE = Object.freeze({
  web: {
    cosmos: [["you", "you"], ["planet", "planets"], ["arc", "arc"], ["thread", "thread"], ["knot", "knot"], ["wake", "wake"], ["state", "states"]],
    comic: [["you", "you"], ["planet", "planets"], ["arc", "arc"], ["thread", "thread"], ["knot", "knot"], ["wake", "wake"], ["state", "states"]],
    pixel: [["you", "hero"], ["subject", "isle"], ["coin", "coins"], ["bridge", "bridge"], ["plate", "plate"], ["deck", "deck"], ["state", "states"]],
    isles: [["you", "star"], ["subject", "planet"], ["coin", "coin"], ["bridge", "bridge"], ["kind", "kinds"], ["plaza", "plaza"], ["state", "states"]],
    real: [["you", "person"], ["subject", "people"], ["pair", "pair"], ["own", "own"], ["group", "group"], ["tab", "tab"], ["state", "cards"]],
  },
  universe: {
    cosmos: [["trace", "trace"], ["now", "now"], ["arc", "rib"], ["lane", "lane"], ["stub", "stub"], ["trail", "trail"], ["state", "states"]],
    comic: [["trace", "trace"], ["now", "now"], ["arc", "rib"], ["lane", "lane"], ["stub", "stub"], ["trail", "trail"], ["state", "states"]],
    pixel: [["road", "road"], ["lane", "lane"], ["plank", "plank"], ["coin", "coins"], ["trail", "trail"], ["sign", "sign"], ["state", "states"]],
    isles: [["road", "road"], ["lane", "lane"], ["start", "start"], ["plank", "plank"], ["trail", "trail"], ["sign", "sign"], ["state", "marks"]],
  },
});

/* ---- The drawings: 40 x 20 px each ------------------------------------------------------- */
const NS = "http://www.w3.org/2000/svg";
function node(tag, attrs) {
  const el = document.createElementNS(NS, tag);
  for (const key of Object.keys(attrs)) { el.setAttribute(key, String(attrs[key])); }
  return el;
}
const circle = (cx, cy, r, fill, more = {}) => ["circle", { cx, cy, r, fill, ...more }];
const path = (d, stroke, width, more = {}) => ["path", { d, stroke, "stroke-width": width, fill: "none", "stroke-linecap": "round", ...more }];
const rect = (x, y, width, height, fill, more = {}) => ["rect", { x, y, width, height, fill, ...more }];

/* Cosmos and Comic share their scene and so their drawings; a pen gives them light or ink. */
const COSMOS = {
  sun: [circle(20, 10, 7.6, "none", { stroke: "#6ea5ff", "stroke-width": 1, opacity: 0.55 }), circle(20, 10, 6, "#3d7d94"), circle(18, 8, 2.6, "#9cc7cf")],
  world: (x, y, r, fill) => [circle(x, y, r, fill), circle(x - r * 0.3, y - r * 0.35, r * 0.4, "#e6f2f1", { opacity: 0.6 })],
  line: (d, w = 1.4, more = {}) => [path(d, "#f4f1e8", w * 3, { opacity: 0.16, ...more }), path(d, "#f4f1e8", w, more)],
  lane: "#7fb6c4", lane2: "#cf9bb0", amber: "#f0c879", time: "#8f98cc", dots: "0.1 4", past: 0.4,
};
const COMIC = {
  sun: [["path", { d: "M20 0l2 4 4-3 0 5 5-1-3 4 4 1-4 1 3 4-5-1 0 5-4-3-2 4-2-4-4 3 0-5-5 1 3-4-4-1 4-1-3-4 5 1 0-5 4 3z", fill: "#ff8a1c" }], circle(20, 10, 5.4, "#ffc928", { stroke: "#0a0616", "stroke-width": 1.4 })],
  world: (x, y, r, fill) => [circle(x, y, r + 0.6, fill, { stroke: "#3a0f5e", "stroke-width": 1.6 }), circle(x - r * 0.3, y - r * 0.35, r * 0.28, "#ffffff")],
  line: (d, w = 1.4, more = {}) => [path(d, "#6b2ea0", w + 2.6, more), path(d, "#fff3c4", w + 0.6, more)],
  lane: "#19c7e6", lane2: "#ff3d97", amber: "#ffc928", time: "#18a9c9", dots: "3 3.4", past: 0.45,
};
const space = (p) => ({
  you: () => p.sun,
  planets: () => [...p.world(13, 10, 6, p.lane), ...p.world(30, 11, 3.2, p.lane2)],
  arc: () => [...p.world(20, 11, 3.6, p.lane), ...p.line("M5 14A16 10 0 0 1 35 14")],
  thread: () => [...p.line("M8 10H32"), ...p.world(6, 10, 4, p.lane), ...p.world(34, 10, 4, p.lane2)],
  knot: () => [...p.line("M6 4L20 11L34 4M20 11V17"), ...p.world(5, 4, 3, p.lane), ...p.world(35, 4, 3, p.lane2), ...p.world(20, 17, 2.6, p.lane), circle(20, 11, 2, "#ffffff")],
  wake: () => [circle(5, 12, 0.8, p.time, { opacity: 0.45 }), circle(9, 8, 1, p.time, { opacity: 0.55 }), circle(13, 12, 1.2, p.time, { opacity: 0.7 }), circle(17, 9, 1.4, p.time, { opacity: 0.8 }), circle(21, 12, 1.6, p.time, { opacity: 0.9 }), circle(24, 8, 1.4, p.time), ...p.world(32, 10, 4.4, p.lane)],
  states: () => [path("M2 14V6M6 14V6M10 14V6", p.amber, 2.4), path("M18 14V6M22 14V6", "#f4f1e8", 1.2, { opacity: p.past }), path("M31 14V6M36 14V6", "#f4f1e8", 4, { opacity: 0.3, "stroke-dasharray": p === COMIC ? "0.1 3" : "none" })],
  trace: () => [path("M2 8H38", p.time, 8, { opacity: 0.3 }), path("M4 8H36", p.time, 2.4, { opacity: 0.9 }), path("M8 15V18M20 15V18M32 15V18", "#f4f1e8", 1.2, { opacity: 0.6 })],
  now: () => [path("M2 8H26", p.time, 7, { opacity: 0.35 }), ...p.world(30, 8, 5, p === COMIC ? "#ffc928" : "#3d7d94"), ["path", { d: "M27 15l5 2.4-5 2.4z", fill: p.amber }]],
  rib: () => [path("M2 14H38", p.time, 2.4, { opacity: 0.6 }), ...p.line("M14 17A7 12 0 0 1 28 17", 1.6)],
  lane: () => [path("M2 11H28", p.lane, 1.8), path("M8 11V15M15 11V15M22 11V15", "#f4f1e8", 1.4), ...p.world(32, 11, 4, p.lane)],
  stub: () => [path("M2 7H38", p.lane, 1.4, { opacity: 0.7 }), ...p.line("M20 7V16", 1.8)],
  trail: () => [path("M15 11H38", p.lane, 1.8, { "stroke-dasharray": p.dots }), ...p.world(8, 11, 4, p.lane)],
});

/* Pixel: bitmaps of 20 x 10 art pixels, two CSS px each, in the look's palette (pixel.css). */
const PX = {
  k: "var(--px-ink)", g: "var(--px-moss)", e: "var(--px-earth)", s: "var(--px-sand)", y: "var(--px-gold)", a: "var(--px-amber)",
  p: "#f2c9a0", r: "var(--px-rose)", x: "var(--px-past)", c: "#d9d2bd", w: "#ffffff", b: "var(--px-earth)",
};
const BITMAPS = {
  hero: ["........aaaa........", ".......aaaaaa.......", "....y...pppp........", "...aaa..pkkp........", "..aaaaa.aaaa........", "..wwwww.aaaa........", "..wyweg.kggk.ggggg..", "...gggggggggggggg...", "....eeeeeeeeeeee....", "......eeeeeeee......"],
  isle: ["........eeee........", "........pppp........", "........pkkp........", "........rrrr........", "........rrrr........", "...gggggkggkggggg...", "....ggggggggggggg...", "....eeeeeeeeeeee....", "......eeeeeeee......", "........eeee........"],
  coins: ["....................", "..kkk..........kkk..", ".kccck..kkk...kyyyk.", ".kccck.kccck..kyyyk.", ".kccck.kccck..kyyyk.", "..kkk..kccck...kkk..", "........kkk.........", "....ggggggggggg.....", ".....eeeeeeeee......", ".......eeeee........"],
  bridge: ["....................", "e..................e", "ee................ee", "e.eee..........eee.e", "e....eeeeeeeeee....e", "sskssk............ks", "..kssksskyykssksskss", ".......kyykssksk....", "....................", "...................."],
  plate: ["....................", "......eeeeeeee......", "......ewweewwe......", "......eeweewee......", "......eewewwee......", "......eweeewwe......", "......eeeeeeee......", "ssksskssksskssksskss", "ssksskssksskssksskss", "...................."],
  deck: ["....................", "...ssksskssksskss...", "...kkkkkkkkkkkkkk...", "...ssksskyykssksk...", "...kkkkkkkkkkkkkk...", "...ssksskssksskss...", "....xxxxxxxxxxxx....", "......eeeeeeee......", "........eeee........", "...................."],
  states: ["....................", "yyyyy..xxgxx..sskss.", "yyyyy..xgxxx..skkss.", "yyyyy..xxxgx..sskks.", "....................", ".yyy....xxg....ss...", "yyyyy..xxxxx..ssss..", "yyyyy..gxxxx..sssss.", ".yyy....xxx....sss..", "...................."],
  road: ["...........yy.......", "e..........yy.......", "eeee.......yy.......", "e..........yy.......", "e..........yy.......", "ggggggggg.gyyggg....", "eeeeeeeee.eyyeee....", "..eeeee....eee......", "....e...............", "...................."],
  lane: ["..............eeee..", "..............pppp..", "..............pkkp..", "..............rrrr..", "..............rrrr..", "ssksskssksskskrrrrk.", "...k..k..k..k.gggg..", "...............ee...", "....................", "...................."],
  plank: ["....................", "....................", "........ssss........", "........ssss........", "eeeeeeeessssssseeeee", "kkkkkkkksssskkkkkkkk", "........ssss........", "........ssss........", "....................", "...................."],
  trail: ["..eeee..............", "..pppp..............", "..pkkp..............", "..rrrr..............", "..rrrr..............", "s.rrrr.x..x..x..x..x", "..gggg..............", "...ee...............", "....................", "...................."],
  sign: ["....................", "...........eeeeee...", "...........eeeeeeee.", "...........eeeeee...", ".............ee.....", "sksskss.x.x..ee.....", "..k..k.......ee.....", "............gggg....", "....................", "...................."],
};
function bitmap(rows) {
  const out = [];
  rows.forEach((line, y) => {
    for (let x = 0; x < line.length;) {
      const ch = line[x];
      let n = 1;
      while (line[x + n] === ch) { n += 1; }
      if (PX[ch]) { out.push(rect(x * 2, y * 2, n * 2, 2, PX[ch])); }
      x += n;
    }
  });
  return out;
}

/* Parallel City: people on the plaza, golden arcs, dark glass cards. */
const person = (x, fill) => [circle(x, 5, 2.6, fill), ["path", { d: `M${x - 4} 18v-5a4 4 0 0 1 8 0v5z`, fill }]];
const card = (x, y, edge, more = {}) => rect(x, y, 11, 8, "#1d160a", { rx: 1.4, stroke: edge, "stroke-width": 1.2, ...more });
const GOLD = "#f0be5a";
const CITY = {
  person: () => person(20, "#e0a73a"),
  people: () => [...person(9, "#9fb7bf"), ...person(20, "#e0a73a"), ...person(34, "#7d929a")],
  pair: () => [path("M4 18C6 6 34 6 36 18", GOLD, 1.8), card(16, 2, "#ffe2a0"), card(14, 4, "#ffe2a0")],
  own: () => [...person(12, "#9fb7bf"), card(21, 3, "#f096aa"), card(23, 5, "#f096aa")],
  group: () => [path("M20 9L5 18M20 9V18M20 9L35 18", GOLD, 1.1, { opacity: 0.65 }), card(14, 1, "#ffe2a0")],
  tab: () => [path("M2 18C8 9 32 9 38 18", GOLD, 1.2, { opacity: 0.6 }), card(13, 5, "#ffe2a0", { width: 14 }), ["text", { x: 20, y: 11.6, "text-anchor": "middle", "font-size": 7, "font-weight": 700, fill: "#ffe2a0" }, "12"]],
  cards: () => [card(1, 6, "#ffe2a0"), rect(1.6, 6.6, 2.4, 6.8, "#ff9e30"), card(15, 6, "#8d949b", { opacity: 0.75 }), card(28, 6, "#ffe2a0", { "stroke-dasharray": "2 1.6" })],
};

const ART = { cosmos: space(COSMOS), comic: space(COMIC), real: CITY };
function drawing(look, name) {
  if (look === "isles") { return isleLegendArt(name); }
  const svg = node("svg", { viewBox: "0 0 40 20", width: 40, height: 20, focusable: "false", "aria-hidden": "true", ...(look === "pixel" ? { "shape-rendering": "crispEdges" } : {}) });
  for (const [tag, attrs, text] of look === "pixel" ? bitmap(BITMAPS[name]) : ART[look][name]()) {
    const el = node(tag, attrs);
    if (text) { el.textContent = text; } // a fixed sample number, not data
    svg.appendChild(el);
  }
  return svg;
}

/* ---- The panel ----------------------------------------------------------------------------- */
// a node with a translated text that follows the language (applyLang rewrites every [data-i18n])
function said(tag, cls, key) {
  const el = document.createElement(tag);
  if (cls) { el.className = cls; }
  el.setAttribute("data-i18n", key);
  el.textContent = t(key);
  return el;
}
/* The page and look whose rows a view shows in this look: { page, look } (none on the transit map). */
export function guideFor(view, skin = SKIN, real = REAL) {
  if (!Object.hasOwn(GUIDE, view)) { return null; }
  const look = real ? (view === "web" ? "real" : "cosmos") : skin;
  return { page: view, look: Object.hasOwn(GUIDE[view], look) ? look : "cosmos" };
}
/* Fill the panel for the view shown; called at every view switch. */
export function renderGuide(legend, view) {
  const at = guideFor(view);
  if (!at) { return; }
  const id = `${at.page}.${at.look}`;
  if (legend.dataset.guide === id) { return; }
  legend.dataset.guide = id;
  const list = document.createElement("ul");
  list.className = "legend-list";
  for (const [row, art] of GUIDE[at.page][at.look]) {
    const li = document.createElement("li");
    const key = document.createElement("span");
    key.className = "key";
    key.setAttribute("aria-hidden", "true");
    key.appendChild(drawing(at.look, art));
    li.append(key, said("span", "", `guide.${id}.${row}`));
    list.appendChild(li);
  }
  legend.replaceChildren(said("h2", "legend-title", "legend.title"));
  if (REAL && view === "universe") { legend.append(said("p", "legend-note", "real.legend.universe")); }
  legend.append(list);
  legend.scrollTop = 0;
}
