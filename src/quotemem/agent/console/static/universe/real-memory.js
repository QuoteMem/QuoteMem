/* The real skin's memory layer (imported by real.js only).

   What smart glasses would add to the plaza, a hologram layer kept calm and readable:
   - Arcs: a soft golden arc of light rises from chest to chest between two subjects who share
     memories, over their heads, brighter and wider with a stronger tie, a slow bead of light
     running along it. Only the strongest and nearest ties keep their arc, so the plaza never
     becomes a web.
   - Decks: the memories of one tie are one stack of hologram cards (real-deck.js). Two subjects:
     the stack rides above the apex of their arc on a thin beam, gold and white. One subject (what
     is remembered about it alone): a stack beside its shoulder, rose. Three or more: a stack over
     the middle of the group with a fainter arc down to each member. A card is dark glass with a
     glowing rim and faint scan lines: a compact header (the date, the kind, its place in the
     stack, 1 = the oldest), the memory's statement as the main text, the words said as one small
     quiet line only while the stack is in focus, and the subjects along the bottom as chips in
     their identity hues with a glyph for their type; the cards behind it show as outlines; it
     floats gently and a band of light crosses it now and then. A deal is a small move inside the
     card's footprint: the front card lifts a touch and slides back to the last place, fading,
     while the next card, in time order, steps forward; going back runs it backwards; light catches
     the moving card. Hovering a stack and turning the wheel deals through it (down: the next card),
     a swipe does the same on a touch screen, and the arrow keys while a stack is hovered or holds
     the selected memory. A click opens the shown memory.
   - Left alone, a readable deck leafs slowly through its memories in time order, oldest to
     newest, one card every few seconds, holds the newest a little longer and starts again; each
     deck keeps its own pace and place, so neighbours show different cards and never turn
     together. The user's hand stops it, and it carries on from there a few seconds later; far
     tabs, a hidden page and reduced motion (the newest in front, no beads, bands or float) keep
     it still.
   - A statement longer than its box scrolls slowly up on a card read at its size (a teleprompter:
     a hold at the start, a calm pace, a hold at the end, a fade back to the start), and the deck
     turns only once it has been read; far cards keep the "…"; under reduced motion nothing
     scrolls and a card in focus shows the whole statement, smaller.
   - Every card shows its memory's state: the user's own words with an amber rule and mark; past
     grey and fainter; possibly outdated with a dashed rim. Forgotten memories never reach the
     layer.
   - Distance declutters: only the hovered, the selected and the nearest few decks show a card;
     every other deck is a small hologram tab with its count, sitting on its arc.
   - The people picked talk: a deck of what they share comes forward over the group and flips
     slowly, a light sweeping along its arc; the group's other decks wait as tabs in a row under
     it, over their heads, so nothing piles up where they stand together. During time play a new memory's card slides onto its deck
     (its people glance at their phones: real.js).

   createMemoryLayer(ctx) → layer: setLooks(info), frame(dt, view), pickCard(x, y), hoverCard(d),
   cardPoint(id, out), birth(mm), flip(key, steps), freeze(on), advance(sec), probe(), dispose(). */

import * as THREE from "./three.js";
import { buildDecks, cardState, reindex, flipTo, wheelSteps, wheelRoute, saidBy, position, declutter, autoPace, autoStart, autoStep, RESUME_S, wrapText, deal, cardFields, stackSlot, dealPose, scrollPlan, boardPlace, touches } from "./real-deck.js";
import { t as say, getLang, memoryDate } from "./i18n.js";
import { labelBoxes } from "./web-kit.js";
import { GRADE_GLSL } from "./real-post.js";

const CARD_PX = [640, 400];   // a card's canvas: the card itself and a margin for its glow
const PAD = 24;
const ASPECT = CARD_PX[1] / CARD_PX[0];
const TAB_PX = [148, 100];
const FULL = 3;               // decks that show a card besides the ones that must (pairs and groups)
const FLOOR = 0.4;            // with no deck near enough to read, the best one still shows a card down to this share
const FULL_PHONE = 2;
const TABS = 12;              // decks shown as a tab, with their arc, at most (the strongest and nearest)
const TABS_PHONE = 7;
const CARD_PX_W = 168;        // a shown card's width on screen (px), hovered or talking wider
const CARD_PX_HOT = 228;
const ROW_UP = 0.85;          // m over the chests: the row of decks over people who stand together ...
const ROW_PX = 34;            // ... and this many pixels more, so their names fit under it
const ROW = 5;                // decks to a line of it
const CARD_PX_MIN = 150;      // never narrower on screen, so its smallest text stays readable (phones: 136)
const TAB_PX_W = 44;          // a tab's width on screen (px)
const FLIP_S = 0.5;           // one card moved by hand (s); quicker while more are queued
const TALK_EVERY = 2.6;       // s between the flips of a talking pair's deck
const AUTO_TURN = 2.4;        // a deck turning on its own moves its card this many times slower
const BIRTH_S = 1.2;
const FACES = 12;             // card faces drawn at once at most (a pool of canvases)
const LINE_H = 54;            // a statement line on a card (canvas px)
const STRIP_LINES = 12;       // a scrolling statement shows at most this many lines (then "…")
const DECK_CAP = 90;
const BEAM = 0.32;            // m: the light beam between an arc's apex and its deck's card
const FONT = 'system-ui, -apple-system, "Segoe UI", "Noto Sans CJK SC", "Droid Sans Fallback", sans-serif';

// hologram tones: gold-and-white for what is shared (matching the arcs), rose for a subject's own
// deck, grey for the past; each with its light (the arcs and beams, linear)
const HOLO = Object.freeze({
  gold: { edge: [236, 212, 164], glow: [226, 160, 78], head: [232, 202, 150], body0: [22, 18, 12], body1: [7, 6, 5], text: [244, 238, 226], light: [0.78, 0.56, 0.3] },
  rose: { edge: [255, 194, 224], glow: [255, 100, 170], head: [255, 180, 214], body0: [34, 10, 26], body1: [10, 3, 8], text: [255, 247, 251], light: [1.0, 0.42, 0.66] },
  past: { edge: [210, 212, 218], glow: [150, 158, 172], head: [196, 200, 210], body0: [36, 36, 40], body1: [16, 16, 20], text: [228, 230, 236], light: [0.6, 0.6, 0.62] },
});
const rgba = (c, a = 1) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;

function canvas(w, h) { const c = document.createElement("canvas"); c.width = w; c.height = h; return c; }
// the cards are drawn after the tone curve (their own pass), so their pixels are taken as they are
function texture(c) { const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.NoColorSpace; t.anisotropy = 4; return t; }

function dateOf(ms) {
  const d = new Date(ms);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function rounded(g, x, y, w, h, r) { g.beginPath(); g.roundRect(x, y, w, h, r); }
// thin corner brackets just inside a frame, as on a heads-up display
function brackets(g, x, y, w, h, len, color) {
  g.strokeStyle = color; g.lineWidth = 2;
  for (const [cx, cy, sx, sy] of [[x, y, 1, 1], [x + w, y, -1, 1], [x, y + h, 1, -1], [x + w, y + h, -1, -1]]) {
    g.beginPath(); g.moveTo(cx + sx * len, cy); g.lineTo(cx, cy); g.lineTo(cx, cy + sy * len); g.stroke();
  }
}

// a subject's type as a tiny glyph in its hue (no words: a person's head and shoulders, a paw, a
// pin, a building, a folder, three dots, a play mark, a cube, a star, a diamond)
function glyph(g, type, cx, cy, r, color) {
  g.save(); g.fillStyle = color; g.strokeStyle = color; g.lineWidth = r * 0.28;
  const dot = (x, y, rr) => { g.beginPath(); g.arc(x, y, rr, 0, Math.PI * 2); g.fill(); };
  if (type === "user") { dot(cx, cy, r * 0.55); g.beginPath(); g.arc(cx, cy, r * 0.92, 0, Math.PI * 2); g.stroke(); }
  else if (type === "person") { dot(cx, cy - r * 0.38, r * 0.38); g.beginPath(); g.arc(cx, cy + r * 0.85, r * 0.72, Math.PI, 0); g.fill(); }
  else if (type === "pet") { dot(cx, cy + r * 0.3, r * 0.42); [-0.62, -0.2, 0.2, 0.62].forEach((dx, i) => dot(cx + dx * r, cy - (i === 0 || i === 3 ? 0.2 : 0.55) * r, r * 0.2)); }
  else if (type === "place") { g.beginPath(); g.arc(cx, cy - r * 0.25, r * 0.55, Math.PI * 0.85, Math.PI * 2.15); g.lineTo(cx, cy + r); g.closePath(); g.fill(); }
  else if (type === "organization") { g.fillRect(cx - r * 0.7, cy - r * 0.8, r * 1.4, r * 1.7); }
  else if (type === "project") { g.beginPath(); g.moveTo(cx - r * 0.85, cy - r * 0.6); g.lineTo(cx - r * 0.2, cy - r * 0.6); g.lineTo(cx, cy - r * 0.35); g.lineTo(cx + r * 0.85, cy - r * 0.35); g.lineTo(cx + r * 0.85, cy + r * 0.7); g.lineTo(cx - r * 0.85, cy + r * 0.7); g.closePath(); g.fill(); }
  else if (type === "group") { dot(cx - r * 0.55, cy + r * 0.25, r * 0.32); dot(cx + r * 0.55, cy + r * 0.25, r * 0.32); dot(cx, cy - r * 0.4, r * 0.32); }
  else if (type === "activity") { g.beginPath(); g.moveTo(cx - r * 0.55, cy - r * 0.8); g.lineTo(cx + r * 0.8, cy); g.lineTo(cx - r * 0.55, cy + r * 0.8); g.closePath(); g.fill(); }
  else if (type === "object") { g.beginPath(); g.moveTo(cx, cy - r); g.lineTo(cx + r * 0.85, cy - r * 0.45); g.lineTo(cx + r * 0.85, cy + r * 0.5); g.lineTo(cx, cy + r); g.lineTo(cx - r * 0.85, cy + r * 0.5); g.lineTo(cx - r * 0.85, cy - r * 0.45); g.closePath(); g.fill(); }
  else if (type === "event") { g.beginPath(); for (let i = 0; i < 8; i++) { const a = (i * Math.PI) / 4 - Math.PI / 2; const rr = i % 2 ? r * 0.38 : r; g.lineTo(cx + Math.cos(a) * rr, cy + Math.sin(a) * rr); } g.closePath(); g.fill(); }
  else { g.beginPath(); g.moveTo(cx, cy - r); g.lineTo(cx + r * 0.8, cy); g.lineTo(cx, cy + r); g.lineTo(cx - r * 0.8, cy); g.closePath(); g.fill(); }
  g.restore();
}

// one card: a hologram of dark glass with a glowing rim and faint scan lines. A compact header (the
// date, the kind, the place in the deck: 1 = the oldest), the memory's statement as the main text,
// the words said as one small quiet line only while the deck is in focus, and the subjects as chips
// in their identity hues along the bottom; its state on the rim (the user's own words: an amber rule
// and mark; past: grey; possibly outdated: dashed)
function drawFace(c, f) {
  const g = c.getContext("2d");
  const [W, H] = CARD_PX;
  g.clearRect(0, 0, W, H);
  const t = HOLO[f.past ? "past" : f.warm ? "rose" : "gold"];
  const x = PAD; const y = PAD; const w = W - 2 * PAD; const h = H - 2 * PAD; const r = 22;
  const left = x + 28; const right = x + w - 28;
  const body = g.createLinearGradient(0, y, 0, y + h);
  body.addColorStop(0, rgba(t.body0, f.past ? 0.4 : 0.48)); body.addColorStop(1, rgba(t.body1, f.past ? 0.48 : 0.6));
  g.save(); g.shadowColor = rgba(t.glow, f.past ? 0.25 : f.hot ? 0.55 : 0.36); g.shadowBlur = f.hot ? 18 : 12;
  rounded(g, x, y, w, h, r); g.fillStyle = body; g.fill(); g.restore();
  g.save(); rounded(g, x, y, w, h, r); g.clip();
  const light = g.createLinearGradient(0, y, 0, y + h * 0.6);
  light.addColorStop(0, rgba(t.glow, 0.07)); light.addColorStop(1, rgba(t.glow, 0));
  g.fillStyle = light; g.fillRect(x, y, w, h);
  g.fillStyle = rgba(t.edge, 0.03);
  for (let sy = y + 3; sy < y + h; sy += 5) { g.fillRect(x, sy, w, 1.6); }
  g.restore();
  // the rim: a faint colour fringe either side, then the bright line (dashed when possibly outdated)
  g.lineWidth = 2;
  g.strokeStyle = "rgba(110,225,255,0.16)"; rounded(g, x - 2, y - 0.5, w, h, r); g.stroke();
  g.strokeStyle = "rgba(255,110,190,0.13)"; rounded(g, x + 2, y + 0.5, w, h, r); g.stroke();
  g.save();
  if (f.outdated) { g.setLineDash([22, 13]); }
  g.shadowColor = rgba(t.glow, 0.5); g.shadowBlur = 8;
  g.lineWidth = f.hot ? 4.5 : 3.5; g.strokeStyle = rgba(t.edge, f.past ? 0.62 : f.hot ? 0.9 : 0.78);
  rounded(g, x, y, w, h, r); g.stroke();
  g.restore();
  if (f.own) {
    g.save(); g.shadowColor = "rgba(255,140,30,0.95)"; g.shadowBlur = 14;
    g.lineWidth = 5; g.strokeStyle = f.past ? "rgba(225,160,90,0.85)" : "rgba(255,158,48,1)";
    rounded(g, x + 8, y + 8, w - 16, h - 16, r - 6); g.stroke(); g.restore();
  }
  brackets(g, x + 12, y + 12, w - 24, h - 24, 18, rgba(t.edge, 0.36));
  // the header: the date · the kind (and the user's own words mark) ... the place in the deck
  g.textBaseline = "middle";
  const hy = y + 40;
  g.save(); g.shadowColor = rgba(t.glow, 0.45); g.shadowBlur = 5;
  let pillW = 0;
  if (f.count > 1) {
    const label = f.flipping ? position(f.index, f.count) : String(f.count);
    g.font = `700 33px ${FONT}`;
    pillW = g.measureText(label).width + 26;
    const bx = right - pillW;
    rounded(g, bx, hy - 20, pillW, 40, 20); g.fillStyle = rgba(t.glow, 0.14); g.fill();
    g.lineWidth = 1.6; g.strokeStyle = rgba(t.edge, 0.6); g.stroke();
    g.fillStyle = rgba(t.text, 0.98); g.fillText(label, bx + 13, hy + 1);
  }
  g.font = `600 34px ${FONT}`; g.fillStyle = rgba(t.head, 0.88);
  const head = wrapText((s) => g.measureText(s).width, `${f.when} · ${f.kindLabel}`, right - left - pillW - (f.own ? 52 : 14), 1)[0] || "";
  g.fillText(head, left, hy + 1);
  if (f.own) { g.fillStyle = "rgba(255,170,70,1)"; g.font = `700 40px ${FONT}`; g.fillText("❝", left + g.measureText(head).width + 12, hy + 3); }
  g.restore();
  g.fillStyle = rgba(t.edge, 0.24); g.fillRect(left, y + 70, right - left, 1.8);
  // the memory itself: the statement, the card's main text (three lines; two when the words said
  // show under it). A longer one ends in "…", unless f.mode says otherwise: "strip" leaves it to a
  // strip that scrolls in the box (the readable front card, drawStrip and scrollFace), "fit" sets it
  // smaller until it all fits (reduced motion, in focus)
  const boxLines = f.quote && f.focus ? 2 : 3;
  const box = { x: left, y: y + 88, w: right - left, lines: boxLines, over: 0, all: null, text: t.text, glow: t.glow, past: f.past };
  g.textBaseline = "top";
  g.font = `500 46px ${FONT}`;
  const measure = (s) => g.measureText(s).width;
  const all = wrapText(measure, f.main, box.w, STRIP_LINES);
  let main = all.length > boxLines ? wrapText(measure, f.main, box.w, boxLines) : all;
  let lh = LINE_H;
  if (all.length > boxLines && f.mode === "strip") { box.all = all; box.over = all.length - boxLines; main = []; }
  if (all.length > boxLines && f.mode === "fit") {
    for (let size = 42; size >= 24; size -= 3) {
      g.font = `500 ${size}px ${FONT}`;
      lh = Math.round(size * 1.17);
      main = wrapText(measure, f.main, box.w, Math.floor((boxLines * LINE_H) / lh));
      if (wrapText(measure, f.main, box.w, STRIP_LINES).length <= main.length) { break; }
    }
  }
  g.save(); g.shadowColor = rgba(t.glow, 0.3); g.shadowBlur = 6;
  g.fillStyle = rgba(t.text, f.past ? 0.8 : 0.93);
  main.forEach((ln, i) => g.fillText(ln, left, box.y + i * lh));
  g.restore();
  // the words said: only on a deck in focus (hovered, talking, or holding the selected memory),
  // one short, small and quiet line
  if (f.quote && f.focus) {
    g.font = `italic 400 30px ${FONT}`;
    const q = wrapText((s) => g.measureText(s).width, "“" + f.quote + "”", right - left, 1)[0] || "";
    g.fillStyle = rgba(t.head, f.past ? 0.4 : 0.52);
    g.fillText(q, left, box.y + (box.all ? boxLines * LINE_H + 14 : Math.min(main.length * lh, boxLines * LINE_H) + 6));
  }
  // the subjects along the bottom: a chip each in its hue, with its type's glyph; the rest counted
  g.textBaseline = "middle";
  let cx = left;
  const cy = y + h - 62;
  g.font = `500 34px ${FONT}`;
  const chipEnd = right - 70;
  let drawn = 0;
  for (const s of f.chips) {
    const hue = s.hue || "#e8dcc0";
    let name = s.name;
    const room = chipEnd - cx - 76;
    if (room < 60) { break; }
    if (g.measureText(name).width > room) { name = wrapText((q) => g.measureText(q).width, name, room, 1)[0] || ""; if (!name.endsWith("…")) { name += "…"; } }
    const cw = g.measureText(name).width + 76;
    rounded(g, cx, cy - 25, cw, 50, 25);
    g.fillStyle = hue + "2e"; g.fill(); g.lineWidth = 2; g.strokeStyle = hue + "b0"; g.stroke();
    g.save(); g.shadowColor = hue; g.shadowBlur = 8; glyph(g, s.type, cx + 30, cy, 13, hue); g.restore();
    g.fillStyle = rgba(t.text, 0.97); g.fillText(name, cx + 54, cy + 1);
    cx += cw + 12; drawn += 1;
  }
  const more = f.more + f.chips.length - drawn;
  if (more > 0) { g.fillStyle = rgba(t.head, 0.9); g.fillText(`+${more}`, cx + 4, cy + 1); }
  // where the shown card sits in the deck, oldest at the left: a thin track along the bottom
  if (f.count > 1) {
    const ty = y + h - 20;
    g.fillStyle = rgba(t.edge, 0.18); g.fillRect(left, ty, right - left, 3);
    const seg = Math.max(16, (right - left) / f.count);
    const at = (f.count - 1 - f.index) / Math.max(1, f.count - 1);
    g.save(); g.shadowColor = rgba(t.glow, 0.5); g.shadowBlur = 5;
    g.fillStyle = rgba(t.edge, 0.85); g.fillRect(left + (right - left - seg) * at, ty - 1.5, seg, 6); g.restore();
  }
  return box;
}

// a long statement's lines in one strip, drawn once; scrollFace shows a window of it in the box
const SP = 10; // the strip's margin (the text's glow), and the soft edge where text runs on
function drawStrip(c, box) {
  const w = box.w + 2 * SP; const h = box.all.length * LINE_H + 2 * SP;
  const s = c && c.width === w && c.height >= h ? c : canvas(w, Math.max(h, c ? c.height : 0));
  const g = s.getContext("2d");
  g.clearRect(0, 0, s.width, s.height);
  g.textBaseline = "top"; g.font = `500 46px ${FONT}`;
  g.save(); g.shadowColor = rgba(box.glow, 0.3); g.shadowBlur = 6;
  g.fillStyle = rgba(box.text, box.past ? 0.8 : 0.93);
  box.all.forEach((ln, i) => g.fillText(ln, SP, SP + i * LINE_H));
  g.restore();
  return s;
}
// the card with its statement scrolled up by `y` lines, at `a` (its fade back to the start): the
// face without the statement, then the window of the strip, soft where more text runs on
const win = canvas(8, 8);
function scrollFace(face, y, a) {
  const b = face.box;
  const g = face.c.getContext("2d");
  g.clearRect(0, 0, CARD_PX[0], CARD_PX[1]);
  g.drawImage(face.base, 0, 0);
  const w = b.w + 2 * SP; const h = b.lines * LINE_H + 2 * SP;
  if (win.width !== w || win.height !== h) { win.width = w; win.height = h; }
  const sg = win.getContext("2d");
  sg.globalCompositeOperation = "source-over";
  sg.clearRect(0, 0, w, h);
  sg.drawImage(face.strip, 0, -y * LINE_H);
  sg.globalCompositeOperation = "destination-in";
  const m = sg.createLinearGradient(0, 0, 0, h);
  const e = (2 * SP) / h;
  m.addColorStop(0, y > 0.02 ? "rgba(0,0,0,0)" : "rgba(0,0,0,1)"); m.addColorStop(e, "rgba(0,0,0,1)");
  m.addColorStop(1 - e, "rgba(0,0,0,1)"); m.addColorStop(1, y < b.over - 0.02 ? "rgba(0,0,0,0)" : "rgba(0,0,0,1)");
  sg.fillStyle = m; sg.fillRect(0, 0, w, h);
  sg.globalCompositeOperation = "source-over";
  g.globalAlpha = Math.max(0, Math.min(1, a));
  g.drawImage(win, b.x - SP, b.y - SP);
  g.globalAlpha = 1;
  face.tex.needsUpdate = true;
}

// a deck seen from afar: a small hologram pill with its count (a group: dots under it)
function drawTab(c, { count, warm, members }) {
  const g = c.getContext("2d");
  const [W, H] = TAB_PX;
  g.clearRect(0, 0, W, H);
  const t = HOLO[warm ? "rose" : "gold"];
  const x = 16; const y = 20; const w = W - 32; const h = H - 40;
  g.save(); g.shadowColor = rgba(t.glow, 0.45); g.shadowBlur = 10;
  rounded(g, x, y, w, h, h / 2); g.fillStyle = rgba(t.body1, 0.66); g.fill();
  g.lineWidth = 2.2; g.strokeStyle = rgba(t.edge, 0.78); g.stroke(); g.restore();
  g.save(); g.shadowColor = rgba(t.glow, 0.5); g.shadowBlur = 6;
  g.fillStyle = rgba(t.text, 0.92);
  g.font = `700 ${count > 99 ? 28 : 33}px ${FONT}`;
  g.textAlign = "center"; g.textBaseline = "middle";
  g.fillText(String(count), W / 2, members > 2 ? H / 2 - 4 : H / 2 + 1);
  if (members > 2) {
    g.fillStyle = rgba(t.head, 0.9);
    const n = Math.min(5, members);
    for (let i = 0; i < n; i++) { g.beginPath(); g.arc(W / 2 + (i - (n - 1) / 2) * 9, H / 2 + 17, 2.6, 0, Math.PI * 2); g.fill(); }
  }
  g.restore();
}

// the cards behind the front one (and the back of a turning page): a faint hologram outline
function drawGhost(c, warm) {
  const g = c.getContext("2d");
  const [W, H] = CARD_PX;
  const t = HOLO[warm ? "rose" : "gold"];
  g.clearRect(0, 0, W, H);
  g.save(); g.shadowColor = rgba(t.glow, 0.42); g.shadowBlur = 9;
  rounded(g, PAD, PAD, W - 2 * PAD, H - 2 * PAD, 18); g.fillStyle = rgba(t.body0, 0.1); g.fill();
  g.lineWidth = 2; g.strokeStyle = rgba(t.edge, 0.5); g.stroke(); g.restore();
  g.fillStyle = rgba(t.edge, 0.05);
  for (let sy = PAD + 3; sy < H - PAD; sy += 4) { g.fillRect(PAD + 2, sy, W - 2 * PAD - 4, 1.4); }
}

/* The card material: the drawn hologram, a band of light that sweeps across it now and then, and a
   glint when a turning page catches the light; drawn in the cards' own pass */
const HOLO_VERT = `
  varying vec2 vUv;
  void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;
const HOLO_FRAG = `
  ${GRADE_GLSL}
  uniform sampler2D uMap; uniform float uAlpha; uniform float uGlint; uniform float uSweep; uniform vec3 uTint;
  varying vec2 vUv;
  void main() {
    vec4 c = texture2D(uMap, vUv);
    float body = smoothstep(0.35, 0.6, c.a);
    float bx = (vUv.x * 0.6 + vUv.y * 0.4 - uSweep) * 10.0; // (squares as products: pow() of a negative is undefined)
    float band = uSweep < -0.5 ? 0.0 : exp(-bx * bx);
    vec3 col = c.rgb * (1.0 + 0.5 * uGlint) + uTint * body * (band * 0.16 + uGlint * 0.3);
    gl_FragColor = vec4(qmGrade(min(col, vec3(1.0)), gl_FragCoord.xy / uPx), c.a * uAlpha);
  }`;
function holoMaterial(grade, map, side = THREE.DoubleSide) {
  return new THREE.ShaderMaterial({
    uniforms: { uMap: { value: map }, uAlpha: { value: 1 }, uGlint: { value: 0 }, uSweep: { value: -1 }, uTint: { value: new THREE.Color(1, 0.85, 0.6) }, ...grade },
    vertexShader: HOLO_VERT, fragmentShader: HOLO_FRAG, transparent: true, depthWrite: false, depthTest: false, side,
  });
}

/* Arcs and beams: a soft strip of light along a rising curve, a few pixels wide at least, brighter
   in its core, with a slow bead of light running along it; additive, in the scene, so the people
   hide it and the bloom softens it ---- */
const SEG = 40;
const arcGeometry = (() => {
  const g = new THREE.BufferGeometry();
  const t = []; const s = []; const idx = [];
  for (let i = 0; i <= SEG; i++) { t.push(i / SEG, i / SEG); s.push(-1, 1); }
  for (let i = 0; i < SEG; i++) { const a = i * 2; idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2); }
  g.setAttribute("position", new THREE.Float32BufferAttribute(new Array(t.length * 3).fill(0), 3));
  g.setAttribute("aT", new THREE.Float32BufferAttribute(t, 1));
  g.setAttribute("aSide", new THREE.Float32BufferAttribute(s, 1));
  g.setIndex(idx);
  return g;
})();
const ARC_VERT = `
  attribute float aT; attribute float aSide;
  uniform vec3 uA; uniform vec3 uB; uniform float uArch; uniform float uWidth; uniform float uMinPx; uniform float uPxK; uniform float uTexel; uniform float uNear;
  varying float vT; varying float vSide; varying float vPx; varying float vNear;
  void main() {
    float s = sin(3.14159265 * aT);
    vec3 p = mix(uA, uB, aT) + vec3(0.0, uArch * s, 0.0);
    vec3 dir = uB - uA + vec3(0.0, uArch * 3.14159265 * cos(3.14159265 * aT), 0.0);
    float dl = length(dir);
    vec3 tang = dl > 1e-6 ? dir / dl : vec3(1.0, 0.0, 0.0);
    vec3 toCam = cameraPosition - p;
    float d = length(toCam);
    toCam = d > 1e-6 ? toCam / d : vec3(0.0, 0.0, 1.0);
    vec3 side = cross(tang, toCam);
    float sl = length(side);
    side = sl > 1e-5 ? side / sl : vec3(0.0, 1.0, 0.0);
    float w = max(uWidth, uMinPx * 0.5 * d * uPxK);
    float px = d * uTexel; float wide = w + 1.25 * px; // room for the light a pixel spreads past the strip
    p += side * aSide * wide;
    vT = aT; vSide = aSide * wide / w; vPx = px / w;
    vNear = smoothstep(uNear * 0.35, uNear, d);
    gl_Position = projectionMatrix * viewMatrix * vec4(p, 1.0);
  }`;
const ARC_FRAG = `
  uniform vec3 uColor; uniform float uGain; uniform float uTime; uniform float uSpeed; uniform float uSeed; uniform float uFlow; uniform float uSweep;
  varying float vT; varying float vSide; varying float vPx; varying float vNear;
  // exp(-k side^2) as a pixel sees it: spread over the pixel, its light kept, so a thread far thinner than
  // a pixel is an even line and never a row of dots
  float strand(float k) { float v = 1.0 + 0.5 * k * vPx * vPx; return exp(-k * vSide * vSide / v) / sqrt(v); }
  void main() {
    float core = strand(4.0);
    float thread = strand(40.0);
    float ends = smoothstep(0.0, 0.06, vT) * (1.0 - smoothstep(0.94, 1.0, vT));
    float flow = 1.0 - uFlow * (0.12 + 0.12 * sin(vT * 22.0 - uTime * 0.6));
    float bd = (vT - fract(uTime * uSpeed + uSeed)) * 13.0; // (squares as products: pow() of a negative is undefined)
    float bead = uFlow * exp(-bd * bd) * 1.4;
    float sd = (vT - uSweep) * 8.0;
    float sweep = uSweep < 0.0 ? 0.0 : exp(-sd * sd) * 1.6;
    vec3 c = uColor * (core * 0.55 + thread * 1.1) * flow * (1.0 + bead + sweep);
    gl_FragColor = vec4(c * ends * uGain * vNear, 1.0);
  }`;
function createArc() {
  const u = {
    uA: { value: new THREE.Vector3() }, uB: { value: new THREE.Vector3(0, 1e-3, 0) }, uArch: { value: 0 }, uWidth: { value: 0.01 }, uMinPx: { value: 1.2 },
    uPxK: { value: 0.001 }, uTexel: { value: 0.001 }, uNear: { value: 1 }, uColor: { value: new THREE.Color() }, uGain: { value: 0 }, uTime: { value: 0 }, uSpeed: { value: 0.08 },
    uSeed: { value: 0 }, uFlow: { value: 1 }, uSweep: { value: -1 },
  };
  const mesh = new THREE.Mesh(arcGeometry, new THREE.ShaderMaterial({
    uniforms: u, vertexShader: ARC_VERT, fragmentShader: ARC_FRAG, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
  }));
  mesh.frustumCulled = false;
  mesh.renderOrder = 4;
  mesh.visible = false; // until its ends are placed
  return { mesh, u };
}

/* The layer ---- */
export function createMemoryLayer({ stage, post, hidden = () => false, arrive = () => {}, M, chestY, shoulder, open = () => {}, rehover = () => {}, phone = () => false, subject = () => ({}), bakeHidden = [], overlays = [] }) {
  const { camera } = stage;
  const host = stage.canvas.parentElement || stage.canvas;
  // arcs and beams: in the scene (the people hide them, the bloom softens them); cards and tabs: in
  // their own pass right after the tone curve, so the glass keeps its colours whatever the exposure
  const lineLayer = new THREE.Group();
  stage.scene.add(lineLayer);
  bakeHidden.push(lineLayer); overlays.push(lineLayer); // light in the air: no baked light, no mirror image
  let linesIn = false; // the arcs appear once their shader is ready
  const layer = new THREE.Scene();
  // the cards over the finished frame, at the canvas's own resolution and through the same grade
  const offOverlay = post.overlay(layer);
  const unitCard = new THREE.PlaneGeometry(1, ASPECT);
  const turnCard = new THREE.PlaneGeometry(1, ASPECT).translate(0, -ASPECT / 2, 0); // hinged at its top edge
  const unitTab = new THREE.PlaneGeometry(1, TAB_PX[1] / TAB_PX[0]);
  const ghosts = { gold: canvas(...CARD_PX), rose: canvas(...CARD_PX) };
  drawGhost(ghosts.gold, false); drawGhost(ghosts.rose, true);
  const ghostTex = { gold: texture(ghosts.gold), rose: texture(ghosts.rose) };
  // the pool of card faces (canvas + texture), lent to the decks that show a card
  const pool = Array.from({ length: FACES }, () => { const c = canvas(...CARD_PX); return { c, tex: texture(c), sig: "", owner: null, box: null, base: null, strip: null, plan: null, sy: NaN, sa: NaN }; });
  function lend(owner) {
    const f = pool.find((x) => !x.owner);
    if (f) { f.owner = owner; f.sig = ""; }
    return f || null;
  }
  function giveBack(f) { if (f) { f.owner = null; f.sig = ""; } }
  const setAlpha = (mesh, a) => { mesh.material.uniforms.uAlpha.value = a; };
  const setMap = (mesh, t) => { mesh.material.uniforms.uMap.value = t; };

  const decks = new Map();
  const lines = new Map();
  let E = [];
  let userK = -1;
  let focusK = new Set();
  let matches = null;
  let selId = null;
  let shownAt = Infinity;
  let hovered = null;
  let lastKey = "";
  let mt = 0;               // the layer's own clock (s): frozen for the still shots
  let frozen = false;
  const births = new Map(); // memory id → the layer time it was told
  let talkDeck = null;

  function makeDeck(b) {
    const holder = new THREE.Group();
    const warm = b.kind === "self";
    const tone = warm ? "rose" : "gold";
    // the cards behind the front one: hologram outlines a little up, to the right and back
    const plateMeshes = [0, 1, 2].map((i) => {
      const m = new THREE.Mesh(unitCard, holoMaterial(post.uniforms, ghostTex[tone]));
      m.position.set(0.022 * (i + 1), 0.026 * (i + 1), -0.002 * (i + 1));
      holder.add(m);
      return m;
    });
    const front = new THREE.Mesh(unitCard, holoMaterial(post.uniforms, null));
    holder.add(front);
    const hinge = new THREE.Group(); hinge.position.y = ASPECT / 2;
    const turn = new THREE.Mesh(turnCard, holoMaterial(post.uniforms, null, THREE.FrontSide));
    turn.position.z = 0.002;
    const back = new THREE.Mesh(turnCard, holoMaterial(post.uniforms, ghostTex[tone], THREE.BackSide)); // a turned page shows plain glass
    back.position.z = 0.002;
    hinge.add(back);
    hinge.add(turn);
    holder.add(hinge);
    const tc = canvas(...TAB_PX);
    const tab = new THREE.Mesh(unitTab, holoMaterial(post.uniforms, texture(tc)));
    const stem = createArc(); // the light beam from the arc's apex (or the shoulder) to the card
    lineLayer.add(stem.mesh);
    layer.add(holder, tab);
    return {
      key: b.key, kind: b.kind, warm, tone, ks: b.ks, items: [], ids: [], idx: 0, target: 0, holder, plates: plateMeshes, front, hinge, turn, back, tab, stem, tc, tabSig: "",
      face: null, turnFace: null, anim: null, lod: 0, acc: 0, world: new THREE.Vector3(), tabAt: new THREE.Vector3(), widthW: 1, tabW: 1,
      px: 0, dist: 0, flipped: 0, manualAt: -Infinity, pace: null, autoLeft: 0, slow: false, autoActive: false, born: -1, bornAt: -1, bornId: null, pulse: -1, alpha: 0, visible: false, rect: null, scrollOk: false, scrollKey: "", scrollT0: 0, reading: false, scrollKeep: null,
      tabFade: 0, arch: 0,
      get rep() { return this.items[Math.min(this.idx, this.items.length - 1)]; },
    };
  }
  function dropDeck(d) {
    layer.remove(d.holder, d.tab);
    lineLayer.remove(d.stem.mesh); d.stem.mesh.material.dispose();
    giveBack(d.face); giveBack(d.turnFace);
    [d.front, d.turn, d.back, d.tab, ...d.plates].forEach((m) => m.material.dispose());
    d.tab.material.uniforms.uMap.value.dispose();
    if (hovered === d) { hovered = null; }
  }

  function rebuild(list) {
    const present = k => Boolean(E[k]?.present);
    const built = buildDecks(list, present, userK, matches, selId).slice(0, DECK_CAP);
    const want = new Set(built.map((b) => b.key));
    for (const [key, d] of decks) { if (!want.has(key)) { dropDeck(d); decks.delete(key); } }
    for (const b of built) {
      let d = decks.get(b.key);
      if (!d) { d = makeDeck(b); decks.set(b.key, d); }
      const oldIds = d.ids;
      d.match = b.match;
      if (d.anim && (oldIds[d.anim.from] !== b.ids[d.anim.from] ||
          oldIds[d.anim.to] !== b.ids[d.anim.to])) { d.anim = null; }
      d.idx = reindex(oldIds, d.idx, b.ids);
      d.target = reindex(oldIds, d.target, b.ids);
      d.items = b.items; d.ids = b.ids; d.weight = b.weight; d.user = b.user;
      if (!d.pace) { // a new deck starts at its own place in its slow cycle (the newest under reduced motion)
        d.pace = autoPace(d.key);
        const s = autoStart(d.ids.length, d.pace, stage.reducedMotion);
        d.idx = d.target = s.index; d.autoLeft = s.left;
      }
    }
    const lineWant = new Set();
    for (const d of decks.values()) {
      if (d.kind === "pair") { lineWant.add(d.key); } else if (d.kind === "group") { d.ks.forEach((k) => lineWant.add(d.key + ">" + k)); }
    }
    for (const [key, l] of lines) { if (!lineWant.has(key)) { lineLayer.remove(l.mesh); l.mesh.material.dispose(); lines.delete(key); } }
    for (const key of lineWant) { if (!lines.has(key)) { const l = createArc(); lineLayer.add(l.mesh); lines.set(key, l); } }
    if (!linesIn && lineLayer.children.length) { linesIn = true; arrive(lineLayer); }
  }

  // memories just told: each one's card slides onto the front of its deck (or its tab pulses)
  function consumeBirths() {
    if (!births.size) { return; }
    for (const d of decks.values()) {
      const fresh = d.ids.find((id) => births.has(id));
      if (!fresh) { continue; }
      d.ids.forEach((id) => births.delete(id));
      const handled = d === hovered || Boolean(selId && d.ids.includes(selId)) || mt - d.manualAt < RESUME_S;
      if (d.ids[0] === fresh && !handled) { d.idx = 0; d.target = 0; d.anim = null; d.born = mt; d.bornId = fresh; d.autoLeft = d.pace ? d.pace.hold : 0; }
      d.pulse = mt; d.bornAt = mt;
    }
    births.clear(); // a memory without a deck (a hidden tie) has nothing to show
  }

  function setLooks(info) {
    E = info.E; userK = info.userK; focusK = info.focusK; selId = info.selId;
    shownAt = Number.isFinite(info.at) ? info.at : Infinity; // the shown moment: a card quotes only what was said by then
    let key = "";
    for (const mm of info.M) { if (mm.st) { key += mm.m.id.slice(-4) + mm.st.status[0] + (mm.own ? 1 : 0); } }
    for (const ent of E) { key += ent.present ? 1 : 0; }
    if (key !== lastKey || matches !== info.matches ||
        (selId && ![...decks.values()].some(d => d.ids.includes(selId)))) {
      matches = info.matches;
      lastKey = key;
      rebuild(info.M);
    }
    consumeBirths();
    // a selected memory comes to the front of its deck
    if (selId) {
      for (const d of decks.values()) {
        const at = d.ids.indexOf(selId);
        if (at >= 0 && d.ids[d.target] !== selId) { flipBy(d, at - d.target, true); }
      }
    }
  }

  // flip `steps` (positive: toward older, back to the front; negative: toward newer, a deal to the
  // back); `jump` moves straight to the target in one go; `auto`: the slow turning of its own (a
  // slower move, always a deal, and not the user's hand)
  function flipBy(d, steps, jump = false, auto = false) {
    const to = flipTo(d.target, steps, d.ids.length);
    if (to === d.target) { return false; }
    d.target = to;
    d.slow = auto;
    d.dealing = auto || steps < 0;
    if (!auto) { d.flipped = mt; d.manualAt = mt; }
    if (jump && !d.anim) { startAnim(d, to); }
    return true;
  }
  function startAnim(d, to) {
    const from = d.idx;
    const queued = Math.abs(d.target - from);
    d.anim = { from, to, t: 0, dur: d.slow ? FLIP_S * AUTO_TURN : queued > 1 ? FLIP_S * 0.55 : FLIP_S, deal: d.dealing };
  }
  function stepAnims(d, dt) {
    if (!d.anim && d.target !== d.idx) { startAnim(d, d.idx + Math.sign(d.target - d.idx)); }
    if (d.anim) {
      d.anim.t += dt / d.anim.dur;
      if (d.anim.t >= 1) { d.idx = d.anim.to; d.anim = null; if (d.target !== d.idx) { startAnim(d, d.idx + Math.sign(d.target - d.idx)); } }
    }
  }

  // the slow turning of its own (real-deck.js autoStep): the user's hand on a deck (hover, a selected
  // memory, a talking pair) holds it, and RESUME_S after; a card sliding on holds it while it lands
  function autoTick(d, h, reduced, hidden, busy) {
    if (!d.pace) { return 0; }
    if (d === hovered || d === talkDeck || (selId && d.ids.includes(selId))) { d.manualAt = mt; }
    const held = (d.bornAt >= 0 && mt - d.bornAt < 3.2) || d.born >= 0 || Boolean(d.anim && !d.slow);
    const r = autoStep(d.target, d.autoLeft, h, d.ids.length, d.pace, { reduced, hidden, active: d.autoActive, held, idle: mt - d.manualAt, busy, reading: d.reading });
    d.autoLeft = r.left;
    if (r.index === d.target) { return 0; }
    if (!r.turned) { d.idx = d.target = r.index; d.anim = null; return 0; } // reduced motion: straight back to the newest
    flipBy(d, r.index - d.target, true, true);
    return 1;
  }
  function autoAll(h, reduced) {
    const hidden = typeof document !== "undefined" && document.hidden;
    let busy = 0;
    decks.forEach((d) => { if (d.anim) { busy += 1; } });
    decks.forEach((d) => { busy += autoTick(d, h, reduced, hidden, busy); });
  }

  // a memory's subjects as chips: name, identity hue and type (the user first)
  function subjectsOf(mm) {
    const ks = [...new Set(mm.anchors)].filter((k) => E[k]).sort((a, b) => (a === userK ? -1 : b === userK ? 1 : a - b));
    return ks.map((k) => {
      const ent = E[k];
      const s = subject(ent.id) || {};
      return { id: ent.id, name: String(s.name || ent.id), hue: s.hue || null, type: ent.id === "user" ? "user" : (ent.e && ent.e.type) || "other" };
    });
  }
  function faceSig(mm, d, index, hot) {
    const st = cardState(mm);
    return [mm.m.id, index, d.ids.length, st.own ? 1 : 0, st.past ? 1 : 0, st.outdated ? 1 : 0, hot ? 1 : 0, d.focus ? 1 : 0, d.flipping ? 1 : 0, getLang(), mm.anchors.join("."), saidBy(mm.m, shownAt).length].join("|");
  }
  // a card's face; opts.mode "strip" (with opts.t, the seconds it has been in front) scrolls a long
  // statement in its box and returns where the scroll is ({done}: read to the end), "fit" sets it
  // smaller to fit
  function paint(face, d, index, hot, opts = null) {
    const mm = d.items[index];
    if (!mm) { return null; }
    const mode = opts ? opts.mode : "";
    const sig = faceSig(mm, d, index, hot) + "|" + mode;
    if (face.sig !== sig) {
      face.sig = sig;
      const st = cardState(mm);
      const f = cardFields(mm.m, subjectsOf(mm), 3, shownAt);
      const box = drawFace(face.c, {
        ...f, kindLabel: say("kind." + f.kind), when: mm.m.granularity ? memoryDate(mm.m) : dateOf(mm.m.created_at_ms), count: d.ids.length, index, flipping: d.flipping,
        own: st.own, past: st.past, outdated: st.outdated, warm: d.warm, hot, focus: d.focus, mode,
      });
      face.box = box.over > 0 ? box : null;
      if (face.box) {
        face.base = face.base || canvas(...CARD_PX);
        const bg = face.base.getContext("2d");
        bg.clearRect(0, 0, CARD_PX[0], CARD_PX[1]); bg.drawImage(face.c, 0, 0);
        face.strip = drawStrip(face.strip, box);
        face.plan = scrollPlan(box.over);
        face.sy = NaN; face.sa = NaN;
      }
      face.tex.needsUpdate = true;
    }
    if (!face.box || !opts || opts.t == null) { return null; }
    const p = face.plan.at(opts.t);
    const y = Math.round(p.y * LINE_H * 2) / (LINE_H * 2); // half a canvas pixel at a time
    if (y !== face.sy || Math.abs(p.a - face.sa) > 0.02) { scrollFace(face, y, p.a); face.sy = y; face.sa = p.a; }
    return p;
  }

  /* per frame ---- */
  const tA = new THREE.Vector3(); const tB = new THREE.Vector3();
  const camRight = new THREE.Vector3(); const camUp = new THREE.Vector3();
  const mid = new THREE.Vector3(); // over the middle of the people who stand together
  const pp = {};
  function chest(k, out) { return out.copy(E[k].pos).setY(chestY); }
  // how high an arc rises over the middle of two chests `len` apart: over the heads, not to the sky
  const archOf = (len) => THREE.MathUtils.clamp(0.16 * len / M, 0.55, 1.3) * M;
  const smooth = (x) => x * x * (3 - 2 * x);

  function frame(dt, { reduced, flat, talkers = [], together = [], here = () => 1 }) { // here(k): how much of a subject's memories shows (0..1)
    if (!frozen) { mt += reduced ? 0 : dt; }
    const step = frozen ? 0 : reduced ? 1 : dt;
    camRight.setFromMatrixColumn(camera.matrixWorld, 0);
    camUp.setFromMatrixColumn(camera.matrixWorld, 1);
    const viewH = 2 * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2); // at distance 1
    const pxK = viewH / Math.max(1, stage.size().height); // a CSS pixel there
    const texel = viewH / Math.max(1, post.sceneRT.height); // and a pixel of the scene, which a large window enlarges
    const focusing = Boolean(matches || focusK.size);
    const onPhone = phone();
    // the deck the group talks over: what most of them share, the strongest of those
    talkDeck = null;
    if (talkers.length > 1) {
      const ks = new Set(talkers.map((id) => E.findIndex((x) => x.id === id)));
      for (const d of decks.values()) {
        if (d.kind === "self" || !d.ks.every((k) => ks.has(k))) { continue; }
        if (!talkDeck || d.ks.length > talkDeck.ks.length || (d.ks.length === talkDeck.ks.length && d.weight > talkDeck.weight)) { talkDeck = d; }
      }
    }
    // the decks of those who already stand together: one row of tabs over their heads
    const close = new Set(together.length > 1 ? together : []);
    const inRow = [...decks.values()].filter((d) => close.size && d.ks.every((k) => close.has(k))).sort((a, b) => (a === talkDeck ? -1 : b === talkDeck ? 1 : 0) || b.weight - a.weight);
    if (close.size) { mid.set(0, 0, 0); close.forEach((k) => mid.add(chest(k, tA))); mid.multiplyScalar(1 / close.size); }
    const perPx = close.size ? Math.min(0.05 * M, 1 / Math.max(stage.pxPerUnit(mid), 1e-6)) : 0; // one pixel there, in world units
    const rowStep = (TAB_PX_W * (onPhone ? 0.9 : 1) + 8) * perPx;
    const rowMax = M / Math.max(perPx, 1e-6) < 70 ? ROW : 3 * ROW; // from afar one line of them
    const rows = Math.ceil(Math.min(inRow.length, rowMax) / ROW);
    mid.y += ROW_UP * M; mid.addScaledVector(camUp, ROW_PX * perPx + Math.max(0, rows - 1) * rowStep * 0.7); // clear of their heads, and of their names from afar
    // places: a pair at the apex of its arc, a group over the middle of its members, a single
    // subject beside its shoulder
    const info = [];
    for (const d of decks.values()) {
      const pres = Math.min(...d.ks.map((k) => (E[k] ? E[k].presence * here(k) : 0)));
      if (d.kind === "pair") {
        chest(d.ks[0], tA); chest(d.ks[1], tB);
        d.arch = archOf(tA.distanceTo(tB));
        d.tabAt.lerpVectors(tA, tB, 0.5).y += d.arch;
      } else if (d.kind === "group") {
        d.tabAt.set(0, 0, 0);
        for (const k of d.ks) { d.tabAt.add(chest(k, tA)); }
        d.tabAt.multiplyScalar(1 / d.ks.length).y += 1.25 * M;
      } else {
        shoulder(d.ks[0], d.tabAt);
        d.tabAt.addScaledVector(camRight, 0.34 * M);
      }
      const row = inRow.indexOf(d);
      d.row = d.row || 0; d.row += ((row >= 0 ? 1 : 0) - d.row) * (reduced ? 1 : 1 - Math.exp(-dt * 4));
      if (row >= 0) { // its place in the row: the deck they talk over in the middle, then left and right of it, ROW to a line
        const line = Math.floor(row / ROW); const n = row % ROW; const side = n % 2 ? -Math.ceil(n / 2) : n / 2;
        d.rowAt = (d.rowAt || new THREE.Vector3()).copy(mid).addScaledVector(camRight, side * rowStep).addScaledVector(camUp, -line * rowStep * 0.7);
      }
      if (d.row > 0.002 && d.rowAt) { d.tabAt.lerp(d.rowAt, smooth(Math.min(1, d.row))); }
      const ppu = stage.pxPerUnit(d.tabAt);
      stage.project(d.tabAt, pp);
      d.visible = pp.visible && pres > 0.02;
      d.dist = camera.position.distanceTo(d.tabAt);
      d.ppu = ppu;
      d.px = 0.58 * M * ppu * (flat ? 2.2 : 1);
      d.rank = d.dist / (1 + 1.2 * Math.log2(1 + d.ids.length)); // nearer, and fuller decks first
      d.pres = pres;
      const isTalk = d === talkDeck;
      const isSel = Boolean(selId && d.ids.includes(selId));
      d.must = d.visible && (d === hovered || isSel || isTalk || (d.flipped && mt - d.flipped < 4));
      d.hot = d === hovered || isTalk;
      d.focus = d.hot || isSel; // in focus: its card also shows the words said
      info.push(d);
    }
    // a new card comes forward on its deck: the two nearest such decks at most (time play tells many)
    info.filter((d) => d.visible && d.bornAt >= 0 && mt - d.bornAt < 3.2 && d.dist < 30 * M).sort((a, b) => a.dist - b.dist).slice(0, 2).forEach((d) => { d.must = true; });
    // which decks show a card: the ones that must, then the nearest pairs and groups (a subject's own
    // deck also appears by default for the viewer); a crowded deck waits a moment
    const inFocus = d => matches ? d.match : d.ks.some(k => focusK.has(k));
    const readPx = (onPhone ? 32 : 55) * stage.size().height / 900;
    const shown = declutter(info.filter((d) => d.visible && (d.must || ((!focusing || inFocus(d)) && (d.kind !== "self" || d.user || inFocus(d)) && !inRow.includes(d) && !(d.crowded && mt - d.crowded < 3)))), onPhone ? FULL_PHONE : FULL, readPx, readPx * FLOOR); // near enough to read, at any window height; the best one at least, unless far off
    // which decks keep a tab: the strongest and nearest (and every one in focus); the rest keep their line
    const tabbed = new Set(info.filter((d) => d.visible && (d.must || inFocus(d))).map((d) => d.key));
    info.filter((d) => d.visible && !tabbed.has(d.key)).map((d) => ({ d, s: (d.weight + 1) * (d.kind === "self" ? 0.5 : 1) / Math.max(1, d.dist / (6 * M)) }))
      .sort((a, b) => b.s - a.s).slice(0, onPhone ? TABS_PHONE : TABS).forEach((x) => tabbed.add(x.d.key));
    inRow.slice(rowMax).forEach((d) => { if (!d.must) { tabbed.delete(d.key); } });
    // talking: the deck flips on its own, newest to oldest, then back to the newest in one turn
    if (talkDeck && !reduced && talkDeck.ids.length > 1) {
      talkDeck.talkT = (talkDeck.talkT || 0) + step;
      if (talkDeck.talkT > TALK_EVERY && !talkDeck.anim) {
        talkDeck.talkT = 0;
        const to = deal(talkDeck.target, talkDeck.ids.length, 1); // the next card in time order, dealt to the back
        flipBy(talkDeck, to - talkDeck.target, true, false); talkDeck.dealing = true; if (talkDeck.anim) { talkDeck.anim.deal = true; }
      }
    }
    autoAll(step, reduced); // every readable deck turns slowly through its memories, out of step
    // cards: size on screen, place, the page turn, fade between card and tab; a gentle float, a band
    // of light now and then (none under reduced motion)
    const cards = [];
    for (const d of decks.values()) {
      const focusDim = focusing && !inFocus(d);
      const want = shown.has(d.key);
      d.lod += ((want ? 1 : 0) - d.lod) * (reduced ? 1 : 1 - Math.exp(-dt * 7));
      if (want && !d.face) { d.face = lend(d); if (!d.face) { d.lod = 0; } }
      if (!want && d.lod < 0.02 && d.face) { giveBack(d.face); d.face = null; d.lod = 0; }
      stepAnims(d, frozen ? 0 : dt); // reduced motion: a short crossfade (drawDeck)
      d.flipping = d.ids.length > 1 && (!reduced || d.hot || d.idx > 0 || d.anim !== null || (d.flipped && mt - d.flipped < 6));
      d.veil = (d.veil || 0) + ((hidden(d.tabAt, "deck:" + d.key) ? 1 : 0) - (d.veil || 0)) * (reduced ? 1 : 1 - Math.exp(-dt * 9)); // its place behind the monument (the twin)
      let alpha = d.pres * (focusDim ? 0.28 : 1) * (d.veil < 0.01 ? 1 : 1 - d.veil);
      if (!d.visible) { alpha = 0; }
      d.alpha = alpha;
      const phase = d.pace ? d.pace.start * 6.283 : 0;
      // the card
      const targetPx = (d.hot || d === talkDeck ? CARD_PX_HOT : CARD_PX_W) * (onPhone ? 0.9 : 1);
      d.widthW = THREE.MathUtils.clamp(targetPx / Math.max(d.ppu, 1e-6), 0.32 * M, 3.2 * M);
      d.widthW = Math.max(d.widthW, (onPhone ? 136 : CARD_PX_MIN) / Math.max(d.ppu, 1e-6)); // far: never too small to read
      d.scrollOk = !reduced && d.widthW * d.ppu >= (onPhone ? 140 : 160); // read at its size: a long statement scrolls
      const k = smooth(Math.min(1, Math.max(0, d.lod)));
      const hW = d.widthW * ASPECT;
      d.world.copy(d.tabAt);
      // a card rides above its arc's apex on a short beam; a subject's beside and above its head
      if (d.kind === "self") { d.world.addScaledVector(camRight, d.widthW * 0.5 * k).addScaledVector(camUp, (hW * 0.5 + 0.42 * M) * k); }
      else { d.world.addScaledVector(camUp, (hW * 0.42 + (d.kind === "pair" ? BEAM : 0.12) * M) * k); }
      const float = reduced ? 0 : Math.sin(mt * 0.8 + phase) * 0.025 * M;
      d.holder.position.copy(d.world).addScaledVector(camUp, float);
      d.holder.quaternion.copy(camera.quaternion);
      d.holder.scale.setScalar(d.widthW * (0.55 + 0.45 * k));
      d.holder.visible = k > 0.01 && alpha > 0.01 && Boolean(d.face);
      d.autoActive = d.holder.visible && d.lod > 0.5; // only a card that can be read turns on its own
      if (!d.holder.visible) { d.reading = false; d.scrollKey = ""; }
      if (d.holder.visible) {
        cards.push(d);
        const sweep = reduced ? -1 : ((mt / 7 + d.pace.start) % 1) * 2.4 - 0.6;
        d.front.material.uniforms.uSweep.value = sweep;
        d.front.material.uniforms.uTint.value.setRGB(...HOLO[d.tone].light);
        drawDeck(d, alpha * k, reduced);
      }
      // the light beam from the arc's apex (or the shoulder) up to the card
      d.stem.mesh.visible = d.holder.visible && d.kind !== "group";
      if (d.stem.mesh.visible) {
        const u = d.stem.u;
        u.uA.value.copy(d.tabAt);
        u.uArch.value = 0; u.uWidth.value = 0.006 * M; u.uMinPx.value = 1.2; u.uPxK.value = pxK; u.uTexel.value = texel; u.uNear.value = 1.2 * M;
        u.uColor.value.setRGB(...HOLO[d.tone].light).multiplyScalar(0.62);
        u.uGain.value = alpha * k; u.uTime.value = reduced ? 0 : mt; u.uSpeed.value = 0.45; u.uSeed.value = d.pace.start; u.uFlow.value = reduced ? 0 : 1;
      }
      // the tab: a small hologram on the arc's apex
      d.tabW = (TAB_PX_W * (onPhone ? 0.9 : 1)) / Math.max(d.ppu, 1e-6);
      let pulse = 1;
      if (d.pulse >= 0) { const a = mt - d.pulse; if (a < 1.2) { pulse = 1 + 0.35 * Math.sin(Math.PI * a / 1.2); } else { d.pulse = -1; } }
      d.tab.position.copy(d.tabAt);
      d.tab.quaternion.copy(camera.quaternion);
      d.tab.scale.setScalar(d.tabW * pulse);
      d.tabFade += ((tabbed.has(d.key) ? 1 : 0) - d.tabFade) * (reduced ? 1 : 1 - Math.exp(-dt * 4));
      const tabA = alpha * (1 - k) * d.tabFade * (focusDim ? 0.8 : 0.95);
      setAlpha(d.tab, tabA);
      d.tab.visible = tabA > 0.01;
      d.tab.renderOrder = 30;
      const sig = d.ids.length + "|" + d.tone + "|" + d.ks.length;
      if (sig !== d.tabSig) { d.tabSig = sig; drawTab(d.tc, { count: d.ids.length, warm: d.warm, members: d.ks.length }); d.tab.material.uniforms.uMap.value.needsUpdate = true; }
    }
    // Names have their places for this frame. Move the actual board and
    // its hit target together, then drop count pills that run into either.
    const lb = labelBoxes(host);
    const blocked = lb.boxes.slice(0, lb.n).concat(lb.avoid.slice(0, lb.avoidN));
    for (const p of lb.heads) {
      blocked.push({ x: p.x - p.r, y: p.y - p.r, w: 2 * p.r, h: 2 * p.r });
    }
    cards.sort((a, b) => Number(b.must) - Number(a.must) || a.dist - b.dist);
    for (const d of cards) {
      stage.project(d.holder.position, pp);
      // Camera-facing planes project by depth, even far off the optical axis.
      const unit = pxK * pp.depth;
      const w = d.holder.scale.x / unit; const h = w * ASPECT;
      const box = boardPlace(pp.x, pp.y, w, h, stage.size().width, blocked);
      if (!box) {
        d.holder.visible = d.stem.mesh.visible = d.autoActive = false;
        d.rect = null;
        if (!d.must) { d.crowded = mt; }
        continue;
      }
      blocked.push(box);
      lb.boxes[lb.n++] = box; // the selection and hover HUDs also avoid the board
      d.rect = { x: box.x + w / 2, y: box.y + h / 2, w, h };
      d.world.copy(d.holder.position).addScaledVector(camRight, (d.rect.x - pp.x) * unit).addScaledVector(camUp, (pp.y - d.rect.y) * unit);
      d.holder.position.copy(d.world);
      const end = d.stem.u.uB.value.copy(d.world).addScaledVector(camUp, -d.holder.scale.x * ASPECT / 2);
      if (d.kind === "self") { end.addScaledVector(camRight, -d.holder.scale.x * 0.42); }
    }
    cards.forEach((d, i) => { const o = 400 - i * 10; d.front.renderOrder = o; d.turn.renderOrder = d.turnTop ? o + 1 : o - 6; d.back.renderOrder = o - 6; d.plates.forEach((p, j) => { p.renderOrder = o - 2 - j; }); });
    for (const d of decks.values()) {
      if (!d.tab.visible) { continue; }
      stage.project(d.tabAt, pp);
      const w = d.tab.scale.x / (pxK * pp.depth);
      const h = w * TAB_PX[1] / TAB_PX[0];
      const box = { x: pp.x - w / 2, y: pp.y - h / 2, w, h };
      if (blocked.some((b) => touches(box, b))) { d.tab.visible = false; }
      else { blocked.push(box); }
    }
    // arcs: golden, rising from chest to chest, brighter and wider with a stronger tie, a slow bead of
    // light running along each; only the decks that keep a tab (or show a card) keep their arc, so the
    // plaza never becomes a web; a group's deck sends a fainter arc down to each member
    for (const [key, l] of lines) {
      const [dk, kk] = key.split(">");
      const d = decks.get(dk);
      if (!d) { l.mesh.visible = false; continue; }
      const u = l.u;
      const dim = focusing && !inFocus(d);
      const w = Math.min(1, d.weight / 4);
      const lit = Math.max(d.tabFade, d.lod);
      u.uColor.value.setRGB(...HOLO.gold.light).multiplyScalar(0.3 + 0.7 * w);
      u.uPxK.value = pxK; u.uTexel.value = texel; u.uNear.value = 2.4 * M;
      u.uTime.value = reduced ? 0 : mt; u.uFlow.value = reduced ? 0 : 1; u.uSeed.value = d.pace ? d.pace.start : 0;
      if (d.kind === "pair") {
        chest(d.ks[0], u.uA.value); chest(d.ks[1], u.uB.value);
        u.uArch.value = d.arch;
        u.uWidth.value = (0.008 + 0.018 * w) * M * (flat ? 1.8 : 1); u.uMinPx.value = 1.4;
        u.uSpeed.value = d === talkDeck ? 0.22 : 0.07 + 0.03 * (d.pace ? d.pace.start : 0);
        u.uGain.value = d.pres * lit * (dim ? 0.25 : 1) * (d === talkDeck || d === hovered ? 1.35 : 1);
        u.uSweep.value = d === talkDeck && !reduced ? ((mt * 0.3) % 1.3) - 0.15 : -1;
      } else {
        const k = Number(kk);
        u.uA.value.copy(d.tabAt); chest(k, u.uB.value);
        u.uArch.value = 0.04 * u.uA.value.distanceTo(u.uB.value);
        u.uWidth.value = 0.005 * M; u.uMinPx.value = 1.0;
        u.uSpeed.value = 0.12;
        u.uGain.value = d.pres * lit * 0.5 * (dim ? 0.25 : 1);
        u.uSweep.value = -1;
      }
      l.mesh.visible = u.uGain.value > 0.003;
    }
  }

  // the stack's places and a deal's small move inside the card's footprint: real-deck.js
  function place(mesh, p) { mesh.position.set(p.x, p.y, p.z); mesh.scale.setScalar(p.s); }
  function placeTurn(d, p) { d.hinge.rotation.set(0, 0, 0); d.hinge.position.set(p.x, p.y + (ASPECT / 2) * p.s, p.z); d.hinge.scale.setScalar(p.s); }

  function drawDeck(d, alpha, reduced) {
    const behind = Math.min(3, d.ids.length - 1);
    d.plates.forEach((p, i) => { p.visible = behind > i; place(p, stackSlot(i + 1)); setAlpha(p, alpha * (0.5 - i * 0.14)); });
    d.back.visible = false;
    const a = d.anim;
    let born = 0;
    if (d.born >= 0) { born = (mt - d.born) / BIRTH_S; if (born >= 1) { d.born = -1; born = 0; } }
    // the front mesh: the card arriving on a deal (or leaving the front on a move back), else the shown one;
    // the moving mesh: the card on its way (dealt to the back, or coming forward from it)
    const under = a ? (a.deal ? a.to : a.from) : born > 0 ? Math.min(1, d.ids.length - 1) : d.idx;
    // the readable front card scrolls a long statement (from the start each time it comes to the
    // front); under reduced motion one in focus shows it all, smaller
    const sc = d.scrollOk && !a && !(born > 0);
    const sk = sc ? `${under}|${d.ids[under]}|${d.focus ? 1 : 0}` : "";
    if (sk !== d.scrollKey) { d.scrollKey = sk; d.scrollT0 = mt; }
    // the card leaving the front keeps the place its text had scrolled to (a deal: the moving card;
    // a move back: the front one)
    const kept = (i) => (d.scrollKeep && d.ids[i] === d.scrollKeep.id ? { mode: "strip", t: d.scrollKeep.t } : null);
    if (sc) { d.scrollKeep = { id: d.ids[under], t: mt - d.scrollT0 }; }
    const p = paint(d.face, d, under, d.hot && !a, sc ? { mode: "strip", t: mt - d.scrollT0 } : reduced && d.focus ? { mode: "fit" } : a && !a.deal ? kept(under) : null);
    d.reading = Boolean(p && !p.done);
    setMap(d.front, d.face.tex);
    place(d.front, stackSlot(0));
    setAlpha(d.front, alpha * (born > 0 && d.ids.length === 1 ? 0 : 1));
    d.front.visible = true;
    d.turn.material.uniforms.uGlint.value = 0;
    d.turnTop = true;
    if (a || born > 0) {
      if (!d.turnFace) { d.turnFace = lend(d); }
      if (d.turnFace) {
        const over = a ? (a.deal ? a.from : a.to) : 0;
        paint(d.turnFace, d, over, false, a && a.deal ? kept(over) : null);
        setMap(d.turn, d.turnFace.tex);
        d.turn.visible = true;
        d.turn.material.uniforms.uTint.value.setRGB(...HOLO[d.tone].light);
        if (a && reduced) {
          // reduced motion: the two cards crossfade where they are
          const e = Math.min(1, a.t);
          placeTurn(d, stackSlot(0));
          setAlpha(d.front, alpha * (a.deal ? e : 1 - e)); setAlpha(d.turn, alpha * (a.deal ? 1 - e : e));
        } else if (a) {
          const e = smooth(Math.min(1, a.t));
          // a deal: the front card lifts a touch and slides back to the last place, fading, while the
          // next card steps forward; going back runs the same small path backwards
          const pose = dealPose(a.deal ? e : 1 - e, behind);
          placeTurn(d, pose.mover);
          place(d.front, pose.under);
          d.turnTop = pose.mover.top;
          setAlpha(d.turn, alpha * pose.mover.a);
          setAlpha(d.front, alpha * pose.under.a);
          d.turn.material.uniforms.uGlint.value = 0.6 * Math.sin(Math.PI * e); // light catches the moving card
        } else {
          // a new card slides down onto the deck
          const e = smooth(Math.min(1, born));
          placeTurn(d, { x: 0, y: (1 - e) * ASPECT * 0.9, z: 0.004, s: 1 });
          d.turn.material.uniforms.uGlint.value = reduced ? 0 : 0.6 * (1 - e);
          setAlpha(d.turn, alpha * e);
        }
      } else { d.turn.visible = false; }
    } else {
      d.turn.visible = false;
      if (d.turnFace) { giveBack(d.turnFace); d.turnFace = null; }
    }
  }

  /* pointer, wheel, keys, touch ---- */
  function pickCard(x, y) {
    if (!layer.visible) { return null; }
    let best = null; let bestD = Infinity;
    for (const d of decks.values()) {
      if (d.alpha < 0.1) { continue; }
      let hit = false;
      if (d.holder.visible && d.lod > 0.5 && d.rect) {
        const r = d.rect;
        hit = Math.abs(x - r.x) < r.w / 2 && Math.abs(y - r.y) < r.h * 0.56;
      } else if (d.tab.visible) {
        stage.project(d.tabAt, pp);
        const w = d.tab.scale.x * d.ppu; const h = w * (TAB_PX[1] / TAB_PX[0]);
        hit = Math.abs(x - pp.x) < w / 2 + 4 && Math.abs(y - pp.y) < h / 2 + 4;
      }
      if (hit && d.dist < bestD) { best = d; bestD = d.dist; }
    }
    return best;
  }
  function hoverCard(d) { hovered = d || null; }
  function cardPoint(id, out, aim = false) {
    // a shown card: just over its top edge, so the selection label sits above the card, not across it
    for (const d of decks.values()) {
      if (!d.ids.includes(id)) { continue; }
      if (aim) { out.copy(d.tabAt); return true; }
      if (!d.visible) { continue; }
      if (d.lod > 0.5) { out.copy(d.world).addScaledVector(camUp, d.holder.scale.x * ASPECT * 0.5 + 0.08 * M); } else { out.copy(d.tabAt); }
      return true;
    }
    return false;
  }
  function birth(mm) { births.set(mm.m.id, mt); }
  function flip(key, steps) { const d = decks.get(key); return d ? flipBy(d, steps) : false; }

  const local = (ev) => { const r = stage.canvas.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
  // the wheel turns the shown card under the pointer, otherwise it zooms (real-deck.js wheelRoute)
  let zoomedAt = -Infinity;
  function onWheel(ev) {
    if (ev.target !== stage.canvas) { return; }
    const now = performance.now();
    if (ev.ctrlKey) { zoomedAt = now; return; } // a pinch on a trackpad: the zoom
    const [x, y] = local(ev);
    const d = pickCard(x, y);
    const c = stage.controls;
    const atLimit = Boolean(c) && camera.position.distanceTo(c.target) >= c.maxDistance * 0.97;
    const down = Math.sign(ev.deltaY); // down: the next card in time order (toward the newest)
    const route = wheelRoute({ card: Boolean(d && d.lod > 0.5), count: d ? d.ids.length : 0, canFlip: Boolean(d) && flipTo(d.target, -down, d.ids.length) !== d.target, now, zoomedAt, atLimit, deltaY: ev.deltaY });
    if (route === "zoom") { if (d) { d.acc = 0; } zoomedAt = now; return; }
    const w = wheelSteps(d.acc, ev.deltaY, ev.deltaMode);
    d.acc = w.acc;
    if (w.steps && !flipBy(d, -w.steps)) { d.acc = 0; zoomedAt = now; return; } // the deck's end: the zoom goes on
    ev.preventDefault();
    ev.stopPropagation();
    if (w.steps) { setTimeout(rehover, 0); }
  }
  function activeDeck() {
    if (hovered && decks.has(hovered.key)) { return hovered; }
    if (selId) { for (const d of decks.values()) { if (d.ids.includes(selId)) { return d; } } }
    return null;
  }
  function onKey(ev) {
    if (!layer.visible) { return; }
    if (ev.metaKey || ev.ctrlKey || ev.altKey) { return; }
    const dir = ev.key === "ArrowRight" || ev.key === "PageDown" ? -1 : ev.key === "ArrowLeft" || ev.key === "PageUp" ? 1 : 0; // right: the next card in time order
    if (!dir) { return; }
    const d = activeDeck();
    if (!d || d.ids.length < 2) { return; }
    ev.preventDefault();
    ev.stopPropagation();
    if (flipBy(d, dir)) {
      // a selected memory follows the deck
      if (selId && d.ids.includes(selId)) { open(d.ids[d.target]); } else { setTimeout(rehover, 0); }
    }
  }
  let swipe = null;
  function onDown(ev) {
    if (ev.pointerType !== "touch" || ev.target !== stage.canvas) { return; }
    const [x, y] = local(ev);
    const d = pickCard(x, y);
    if (!d) { return; }
    ev.stopPropagation();
    swipe = { id: ev.pointerId, d, x0: x, x, y0: y, at: performance.now(), moved: 0 };
  }
  function onMove(ev) {
    if (!swipe || ev.pointerId !== swipe.id) { return; }
    ev.stopPropagation();
    const [x, y] = local(ev);
    swipe.moved = Math.max(swipe.moved, Math.hypot(x - swipe.x0, y - swipe.y0));
    const dx = x - swipe.x;
    if (Math.abs(dx) > 42) { flipBy(swipe.d, dx < 0 ? -1 : 1); swipe.x = x; } // a swipe to the left: the next card in time order
  }
  function onUp(ev) {
    if (!swipe || ev.pointerId !== swipe.id) { return; }
    ev.stopPropagation();
    const tap = ev.type === "pointerup" && swipe.moved < 10 && performance.now() - swipe.at < 600;
    const d = swipe.d;
    swipe = null;
    if (tap && d.rep) { open(d.rep.m.id); }
  }
  host.addEventListener("wheel", onWheel, { capture: true, passive: false });
  host.addEventListener("keydown", onKey);
  host.addEventListener("pointerdown", onDown, true);
  host.addEventListener("pointermove", onMove, true);
  host.addEventListener("pointerup", onUp, true);
  host.addEventListener("pointercancel", onUp, true);

  /* probes for the still shots ---- */
  function probe() {
    const out = [];
    for (const d of decks.values()) {
      if (!d.visible) { continue; }
      stage.project(d.lod > 0.5 ? d.world : d.tabAt, pp);
      out.push({ key: d.key, kind: d.kind, ks: d.ks.slice(), count: d.ids.length, idx: d.idx, target: d.target, card: d.holder.visible && d.lod > 0.5, px: d.px, user: d.user, x: pp.x, y: pp.y, depth: pp.depth, dist: d.dist, w: [d.tabAt.x, d.tabAt.y, d.tabAt.z], own: d.items.some((mm) => cardState(mm).own), past: d.items.filter((mm) => cardState(mm).past).length, outdated: d.items.filter((mm) => cardState(mm).outdated).length, ids: d.ids.slice(), states: d.items.slice(0, 40).map((mm) => { const s = cardState(mm); return s.own ? "o" : s.outdated ? "d" : s.past ? "p" : "-"; }).join(""), newest: d.items[0] ? d.items[0].m.created_at_ms : 0, pos: position(d.idx, d.ids.length), pace: d.pace ? +d.pace.dwell.toFixed(2) : 0, born: d.born >= 0 ? mt - d.born : -1, anim: d.anim ? d.anim.t : -1, rect: d.rect, scroll: d.face && d.face.box ? { over: d.face.box.over, y: d.face.sy, a: d.face.sa, reading: d.reading, t: mt - d.scrollT0 } : null, lens: d.items.slice(0, 40).map((mm) => String(mm.m.statement || "").length) });
    }
    return out;
  }

  function dispose() {
    host.removeEventListener("wheel", onWheel, { capture: true });
    host.removeEventListener("keydown", onKey);
    host.removeEventListener("pointerdown", onDown, true);
    host.removeEventListener("pointermove", onMove, true);
    host.removeEventListener("pointerup", onUp, true);
    host.removeEventListener("pointercancel", onUp, true);
    for (const d of decks.values()) { dropDeck(d); }
    for (const l of lines.values()) { l.mesh.material.dispose(); }
    pool.forEach((f) => f.tex.dispose());
    Object.values(ghostTex).forEach((t) => t.dispose());
    [unitCard, turnCard, unitTab].forEach((g) => g.dispose());
    stage.scene.remove(lineLayer);
    offOverlay();
  }

  return {
    setVisible(on) { layer.visible = on; lineLayer.visible = on; swipe = null; },
    setLooks, frame, pickCard, hoverCard, cardPoint, birth, flip, probe, dispose,
    freeze(on) { frozen = Boolean(on); },
    advance(sec) { const n = Math.ceil(sec * 30); for (let i = 0; i < n; i++) { mt += sec / n; autoAll(sec / n, stage.reducedMotion); decks.forEach((d) => stepAnims(d, sec / n)); } },
    get time() { return mt; },
    stats() { let cards = 0; let tabs = 0; decks.forEach((d) => { if (d.holder.visible) { cards += 1; } else if (d.tab.visible) { tabs += 1; } }); return { decks: decks.size, cards, tabs, lines: lines.size }; },
  };
}
