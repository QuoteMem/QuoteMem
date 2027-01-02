/* Architectural mesh builder placing drawn windows, trim, and doors on measured facade grids.
   Coordinates are pack metres: x east, y up, z south. */
import { PART, packRgb15 } from "./real-fronts-glsl.js";

const clamp = (x, lo, hi) => (x < lo ? lo : x > hi ? hi : x);
const lerp = (a, b, t) => a + (b - a) * t;
const srgbToLin = (c) => {
  const s = clamp(c / 255, 0, 1);
  return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
};
const hexLin = (hex) => [
  srgbToLin((hex >> 16) & 255),
  srgbToLin((hex >> 8) & 255),
  srgbToLin(hex & 255),
];
const hexSrgb01 = (hex) => [
  ((hex >> 16) & 255) / 255,
  ((hex >> 8) & 255) / 255,
  (hex & 255) / 255,
];

const SHUTTER_HEX = [
  0x4b6850, 0x556a78, 0x6c715d, 0x613831, 0x456360, 0x79877c, 0x6b5d4f, 0x364a3e,
];
const FRAME_HEX = [0xebe6dc, 0xe2d8c3, 0xc8c2b6, 0x523c2c, 0x4f5d54, 0xd8d1c3];
const SHOP_HEX = [0x263f32, 0x24344d, 0x592325, 0x4a3222, 0x2c2f33, 0x5c4228, 0x38453e];
const DOOR_HEX = [0x4b3122, 0x2f4335, 0x592824, 0x2b3545, 0x3b2a1e, 0x63452b];
const AWNING_PAIRS = [
  [0x8c2922, 0xe8dec8], [0x8c2922, 0x8c2922], [0x2b5438, 0xe6dfd0],
  [0x243856, 0xe5decb], [0x9c5a2b, 0xeadfc9], [0x68222c, 0x68222c],
];

function rngOf(seed) {
  let a = ((seed | 0) * 2654435761 + 0x9e3779b9) >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function addArchOpening(geo, f, cu, y0, w, h, wOff, stoneCol, seed01, subStyle, revDepth, col2Pack) {
  const pad = 0.22;
  const u0 = cu - w * 0.5 - pad, u1 = cu + w * 0.5 + pad, y1 = y0 + h + pad;
  geo.setMeta(PART.ARCH, w, h, seed01, subStyle, revDepth, col2Pack);
  geo.quad(
    geo.pt(f, u0, y0, wOff), geo.pt(f, u1, y0, wOff),
    geo.pt(f, u1, y1, wOff), geo.pt(f, u0, y1, wOff),
    [f.nx, 0, f.nz], stoneCol, [-pad, 0], [w + pad, 0], [w + pad, h + pad], [-pad, h + pad],
    0.86, 0.86, 0.96, 0.96,
  );
}

function addUpperWindow(geo, f, cu, y0, ww, wh, o) {
  const u0 = cu - ww * 0.5, u1 = cu + ww * 0.5, y1 = y0 + wh;
  const isClosed = o.hasShutters && ((Math.sin(o.wSeed * 1024 * 37.7 * 78.233 + 1.7) * 43758.5453) % 1 + 1) % 1 < 0.08;
  geo.setMeta(PART.WINDOW, ww, wh, o.wSeed, o.glazeStyle, o.revDepth, isClosed ? o.shutterPack : o.framePack);
  geo.quad(
    geo.pt(f, u0, y0, 0.020), geo.pt(f, u1, y0, 0.020), geo.pt(f, u1, y1, 0.020), geo.pt(f, u0, y1, 0.020),
    [f.nx, 0, f.nz], o.stoneCol, [0, 0], [ww, 0], [ww, wh], [0, wh], 0.92, 0.92, 0.98, 0.98,
  );

  geo.setMeta(PART.STONE, ww + 0.24, 0.10, o.wSeed, 0, 0, 0);
  if (!o.french) {
    geo.box(f, u0 - 0.11, u1 + 0.11, y0 - 0.09, y0, 0, 0.095, o.stoneCol, 31, 0.86, 1.0);
  } else if (o.juliet) {
    geo.balcony(f, u0 - 0.08, u1 + 0.08, y0, 0.22, o.stoneCol, o.railStyle, o.wSeed);
  }

  const fw = o.hasStoneSurround ? 0.13 : 0.07;
  const fOut = o.hasStoneSurround ? 0.042 : 0.028;
  geo.box(f, u0 - fw, u0, y0, y1, 0, fOut, o.stoneCol, 1 | 2 | 4, 0.92, 0.99);
  geo.box(f, u1, u1 + fw, y0, y1, 0, fOut, o.stoneCol, 1 | 2 | 4, 0.92, 0.99);
  geo.box(f, u0 - fw, u1 + fw, y1, y1 + fw, 0, fOut, o.stoneCol, 1 | 2 | 4 | 8 | 16, 0.90, 1.0);
  if (o.headCol) {
    geo.box(f, u0 - fw - 0.08, u1 + fw + 0.08, y1 + fw, y1 + fw + 0.10, 0, 0.12, o.headCol, 31, 0.86, 1.0);
  }

  const shW = ww * 0.46;
  if (o.hasShutters && !isClosed && o.bayRoom >= 2 * (shW + fw + 0.03)) {
    geo.setMeta(PART.SHUTTER, shW, wh, o.wSeed, 0, 0, 0);
    geo.box(f, u0 - fw - 0.02 - shW, u0 - fw - 0.02, y0 + 0.02, y1 - 0.02, 0.01, 0.048, o.shutterCol, 1 | 2 | 4 | 8, 0.88, 0.96);
    geo.box(f, u1 + fw + 0.02, u1 + fw + 0.02 + shW, y0 + 0.02, y1 - 0.02, 0.01, 0.048, o.shutterCol, 1 | 2 | 4 | 8, 0.88, 0.96);
  }
}

function synthesizeGrid(f, cornLo, r) {
  const L = f.len;
  const yFootMid = f.y0Mid;
  const Hm = Math.max(2.0, cornLo - yFootMid);
  const pitchTarget = 2.48 + 0.44 * r();
  let bays = Math.max(1, Math.round((L - 0.45) / pitchTarget));
  let pitch = bays > 1 ? clamp((L - 0.50) / bays, 2.40, 3.00) : L;
  while (bays > 1 && (bays - 1) * pitch + 1.48 > L) { bays -= 1; }
  const u0 = bays > 1 ? 0.5 * (L - (bays - 1) * pitch) : 0.5 * L;
  const winW = clamp(1.12 + 0.12 * r(), 1.10, Math.min(1.25, L - 0.36));

  const st = Math.max(1, Math.min(8, f.storeys));
  const bands = [];
  if (st === 1) {
    const wh = clamp(Hm * 0.60, 1.0, 2.35);
    const s0 = clamp(0.75, 0.20, Math.max(0.22, Hm - wh - 0.12));
    bands.push([s0, s0 + wh]);
  } else {
    const unitH = Hm / (st - 0.20);
    const winH = clamp(2.14 + 0.32 * r(), 2.10, Math.max(1.25, unitH - 0.82));
    const gHead = Math.min(Hm - 0.2, Math.max(2.40, unitH - 0.36));
    bands.push([f.kind === "shop" || f.kind === "quay" ? 0.08 : Math.min(0.80, gHead - 1.40), gHead]);
    for (let s = 1; s < st; s++) {
      const isTop = s === st - 1 && st >= 3;
      const thisH = isTop ? unitH * 0.78 : unitH;
      const whS = clamp(winH * (isTop ? 0.72 : 1.0), 1.15, Math.max(1.20, thisH - 0.68));
      const sillY = s * unitH + clamp((thisH - whS) * 0.52, 0.30, 0.85);
      const headY = Math.min(Hm - 0.12, sillY + whS);
      if (headY - sillY >= 0.85) { bands.push([sillY, headY]); }
    }
  }
  return {
    bays, u0, pitch, winW, bands,
    groundDiff: f.kind === "shop" ? 2 : (f.kind === "quay" ? 1 : 0),
    flags: (f.kind === "house" || f.kind === "hill" ? 1 : 0) | (f.kind === "shop" && r() < 0.25 ? 2 : 0),
  };
}

export function buildDetailedFront(geo, f) {
  const r = rngOf(f.seed * 4099 + f.kindCode * 131);
  const L = f.len;
  const nF = [f.nx, 0, f.nz];
  geo.setHouse(Math.atan2(f.uz, f.ux), f.index);

  const houseSeed = r();
  const wallCol = [
    clamp(f.color[0], 0.05, 0.92),
    clamp(f.color[1], 0.05, 0.90),
    clamp(f.color[2], 0.04, 0.88),
  ];
  const wallLuma = 0.2126 * wallCol[0] + 0.7152 * wallCol[1] + 0.0722 * wallCol[2];

  // Surrounds, sills, belts, and quoins stand out as lighter warm limestone on tinted render.
  const warmStone = [0.69, 0.64, 0.55];
  const mixStone = [
    warmStone[0] * 0.68 + wallCol[0] * 0.32,
    warmStone[1] * 0.68 + wallCol[1] * 0.32,
    warmStone[2] * 0.68 + wallCol[2] * 0.32,
  ];
  const mixLuma = 0.2126 * mixStone[0] + 0.7152 * mixStone[1] + 0.0722 * mixStone[2];
  const targetStoneLuma = clamp(Math.max(wallLuma * 1.25 + 0.065, 0.48), 0.48, 0.86);
  const stoneGain = targetStoneLuma / Math.max(mixLuma, 0.05);
  const stoneCol = [
    clamp(mixStone[0] * stoneGain, 0.32, 0.90),
    clamp(mixStone[1] * stoneGain, 0.30, 0.88),
    clamp(mixStone[2] * stoneGain, 0.25, 0.84),
  ];
  const darkLintelCol = [stoneCol[0] * 0.46, stoneCol[1] * 0.43, stoneCol[2] * 0.39];
  const plinthCol = [stoneCol[0] * 0.78, stoneCol[1] * 0.77, stoneCol[2] * 0.75];

  const shutterHex = SHUTTER_HEX[Math.floor(r() * SHUTTER_HEX.length)];
  const shutterCol = hexLin(shutterHex);
  const shutterPack = packRgb15(...hexSrgb01(shutterHex));
  const framePack = packRgb15(...hexSrgb01(FRAME_HEX[Math.floor(r() * FRAME_HEX.length)]));
  const shopPack = packRgb15(...hexSrgb01(SHOP_HEX[Math.floor(r() * SHOP_HEX.length)]));
  const doorPack = packRgb15(...hexSrgb01(DOOR_HEX[Math.floor(r() * DOOR_HEX.length)]));
  const railStyle = Math.floor(r() * 3);

  const yFootAt = (u) => lerp(f.y0a, f.y0b, clamp(u / L, 0, 1));
  const skirtA = f.y0a - 0.80, skirtB = f.y0b - 0.80;

  const mainWallPart = f.kind === "wall" ? PART.MASONRY : f.kind === "church" ? PART.STONE : PART.PLASTER;
  const mainBaseCol = f.kind === "church" ? stoneCol : wallCol;
  geo.setMeta(mainWallPart, 0.06, f.y1 - Math.min(skirtA, skirtB), houseSeed, 0, 0, 0);
  if (!f.miterL) {
    geo.quad(
      geo.pt(f, 0, skirtA, -0.05), geo.pt(f, 0, skirtA, 0), geo.pt(f, 0, f.y1, 0), geo.pt(f, 0, f.y1, -0.05),
      [-f.ux, 0, -f.uz], mainBaseCol, [0, skirtA], [0.05, skirtA], [0.05, f.y1], [0, f.y1], 0.90, 0.96, 1.0, 0.96,
    );
  }
  if (!f.miterR) {
    geo.quad(
      geo.pt(f, L, skirtB, 0), geo.pt(f, L, skirtB, -0.05), geo.pt(f, L, f.y1, -0.05), geo.pt(f, L, f.y1, 0),
      [f.ux, 0, f.uz], mainBaseCol, [0, skirtB], [0.05, skirtB], [0.05, f.y1], [0, f.y1], 0.96, 0.90, 0.96, 1.0,
    );
  }

  if (f.kind === "wall") {
    const plA = Math.min(f.y1 - 0.25, f.y0a + 0.36), plB = Math.min(f.y1 - 0.25, f.y0b + 0.36);
    const copLo = Math.max(Math.max(plA, plB) + 0.15, f.y1 - 0.18);
    geo.setMeta(PART.MASONRY, L, copLo - Math.min(plA, plB), houseSeed, 0, 0, 0);
    geo.quad(
      geo.pt(f, 0, plA, 0), geo.pt(f, L, plB, 0), geo.pt(f, L, copLo, 0), geo.pt(f, 0, copLo, 0),
      nF, wallCol, [0, plA], [L, plB], [L, copLo], [0, copLo], 0.96, 0.96, 1.0, 1.0,
    );
    geo.setMeta(PART.STONE, L, 0.4, houseSeed, 0, 0, 0);
    geo.band(f, skirtA, skirtB, plA, plB, 0.04, plinthCol, 0.80, 0.94);
    geo.band(f, copLo, copLo, f.y1 + 0.02, f.y1 + 0.02, 0.095, stoneCol, 0.92, 1.0);

    const nPiers = Math.floor(L / 5.8);
    for (let k = 1; k <= nPiers; k++) {
      const pu = (L * k) / (nPiers + 1);
      if (L >= 6.2 && k === Math.ceil(nPiers / 2)) { continue; }
      const py0 = yFootAt(pu) + 0.34;
      if (copLo - py0 > 0.8) {
        geo.box(f, pu - 0.20, pu + 0.20, py0, copLo, 0, 0.045, stoneCol, 1 | 2 | 4, 0.90, 0.98);
      }
    }
    if (L >= 5.8) {
      const gu = L * 0.5, gw = 1.24, gy0 = yFootAt(gu) + 0.04;
      if (copLo - gy0 >= 2.22) {
        const gh = Math.min(2.35, copLo - gy0 - 0.16);
        geo.setMeta(PART.STONE, gw + 0.36, gh + 0.22, houseSeed, 0, 0, 0);
        geo.box(f, gu - gw * 0.5 - 0.16, gu + gw * 0.5 + 0.16, gy0 - 0.08, gy0 + 0.04, 0, 0.09, plinthCol, 31, 0.82, 0.94);
        addArchOpening(geo, f, gu, gy0, gw, gh, 0.020, stoneCol, houseSeed + 0.13, 2, 0.18, doorPack);
      }
    }
    return;
  }

  if (f.kind === "church") {
    const plA = Math.min(f.y1 - 0.5, f.y0a + 0.82), plB = Math.min(f.y1 - 0.5, f.y0b + 0.82);
    const cornLo = Math.max(Math.max(plA, plB) + 0.6, f.y1 - 0.42);
    geo.setMeta(PART.STONE, L, cornLo - Math.min(plA, plB), houseSeed, 0, 0, 0);
    geo.quad(
      geo.pt(f, 0, plA, 0), geo.pt(f, L, plB, 0), geo.pt(f, L, cornLo, 0), geo.pt(f, 0, cornLo, 0),
      nF, stoneCol, [0, plA], [L, plB], [L, cornLo], [0, cornLo], 0.92, 0.92, 1.0, 1.0,
    );
    geo.band(f, skirtA, skirtB, plA, plB, 0.06, plinthCol, 0.80, 0.92);
    geo.band(f, cornLo, cornLo, cornLo + 0.14, cornLo + 0.14, 0.10, stoneCol, 0.88, 0.96);
    geo.band(f, cornLo + 0.14, cornLo + 0.14, f.y1 + 0.02, f.y1 + 0.02, 0.24, stoneCol, 0.92, 1.0);

    const nBays = Math.max(1, Math.round((L - 1.2) / 3.8));
    const bayW = L / nBays;
    const portalBay = nBays >= 3 && Math.abs(f.y0a - f.y0b) < 1.6 ? Math.floor(nBays / 2) : -1;
    for (let b = 0; b <= nBays; b++) {
      const pu = clamp(b * bayW, 0.24, L - 0.24), py0 = yFootAt(pu) + 0.80;
      if (cornLo - py0 > 2.5) {
        geo.box(f, pu - 0.22, pu + 0.22, py0, cornLo, 0, 0.11, stoneCol, 1 | 2 | 4, 0.88, 0.98);
      }
    }
    for (let b = 0; b < nBays; b++) {
      const cu = (b + 0.5) * bayW, yf = yFootAt(cu);
      if (b === portalBay && cornLo - yf > 5.2) {
        const pw = Math.min(2.2, bayW - 0.9), ph = Math.min(3.8, (cornLo - yf) * 0.45);
        geo.box(f, cu - pw * 0.5 - 0.22, cu + pw * 0.5 + 0.22, yf - 0.05, yf + 0.10, 0, 0.16, plinthCol, 31, 0.82, 0.94);
        addArchOpening(geo, f, cu, yf + 0.10, pw, ph, 0.022, stoneCol, houseSeed + b * 0.17, 2, 0.22, doorPack);
      }
      const winLo = b === portalBay ? yf + 4.4 : yf + Math.min(3.2, (cornLo - yf) * 0.26);
      const winHi = cornLo - 0.85, ww = Math.min(1.45, bayW - 1.15);
      if (winHi - winLo >= 2.0 && ww >= 0.7) {
        geo.setMeta(PART.STONE, ww + 0.24, 0.12, houseSeed, 0, 0, 0);
        geo.box(f, cu - ww * 0.5 - 0.22, cu + ww * 0.5 + 0.22, winLo - 0.11, winLo, 0, 0.11, stoneCol, 31, 0.88, 1.0);
        addArchOpening(geo, f, cu, winLo, ww, winHi - winLo, 0.022, stoneCol, houseSeed + b * 0.23, 3, 0.22, framePack);
      }
    }
    return;
  }

  const isQuay = f.kind === "quay";
  const isOld = f.kind === "house" || f.kind === "shop";
  const isInst = f.kind === "convent" || f.kind === "school";

  const plinthH = isQuay ? 0.62 : isInst ? 0.58 : 0.48;
  const plA = Math.min(f.y1 - 0.45, f.y0a + plinthH), plB = Math.min(f.y1 - 0.45, f.y0b + plinthH);
  const corniceH = isQuay ? 0.36 : isInst ? 0.32 : isOld ? 0.28 : 0.24;
  const cornLo = Math.max(Math.max(plA, plB) + 0.4, f.y1 - corniceH);
  const yFootMid = f.y0Mid;

  const gr = f.bands && f.bands.length ? f : synthesizeGrid(f, cornLo, r);
  const bands = gr.bands;
  const storeys = bands.length;
  const nBays = clamp(gr.bays, 1, 24);
  const bayW = nBays > 1 ? gr.pitch : L;
  const uStart = gr.u0;
  const wwBase = clamp(gr.winW, 0.68, Math.min(2.15, nBays > 1 ? bayW - 0.26 : L - 0.32));
  const gDiff = gr.groundDiff | 0;
  const flags = gr.flags | 0;

  let yFloor1 = cornLo;
  if (storeys >= 2) {
    const midBreak = yFootMid + 0.5 * (bands[0][1] + bands[1][0]);
    yFloor1 = clamp(midBreak, Math.max(plA, plB) + 0.25, cornLo - 0.45);
  }

  const groundRusticated = (isQuay || gDiff === 3 || (isOld && gDiff === 1 && r() < 0.45)) && storeys >= 3 ? 1 : 0;
  if (storeys >= 2 && yFloor1 > Math.max(plA, plB) + 0.15) {
    geo.setMeta(PART.PLASTER, L, yFloor1 - Math.min(plA, plB), houseSeed, groundRusticated, 0, 0);
    geo.quad(
      geo.pt(f, 0, plA, 0), geo.pt(f, L, plB, 0), geo.pt(f, L, yFloor1, 0), geo.pt(f, 0, yFloor1, 0),
      nF, wallCol, [0, plA], [L, plB], [L, yFloor1], [0, yFloor1], 0.96, 0.96, 1.0, 1.0,
    );
    geo.setMeta(PART.PLASTER, L, cornLo - yFloor1, houseSeed, 0, 0, 0);
    geo.quad(
      geo.pt(f, 0, yFloor1, 0), geo.pt(f, L, yFloor1, 0), geo.pt(f, L, cornLo, 0), geo.pt(f, 0, cornLo, 0),
      nF, wallCol, [0, yFloor1], [L, yFloor1], [L, cornLo], [0, cornLo], 1.0, 1.0, 0.98, 0.98,
    );
  } else {
    geo.setMeta(PART.PLASTER, L, cornLo - Math.min(plA, plB), houseSeed, 0, 0, 0);
    geo.quad(
      geo.pt(f, 0, plA, 0), geo.pt(f, L, plB, 0), geo.pt(f, L, cornLo, 0), geo.pt(f, 0, cornLo, 0),
      nF, wallCol, [0, plA], [L, plB], [L, cornLo], [0, cornLo], 0.96, 0.96, 1.0, 1.0,
    );
  }

  geo.setMeta(PART.STONE, L, plinthH + 0.8, houseSeed, 0, 0, 0);
  geo.band(f, skirtA, skirtB, plA, plB, 0.042, plinthCol, 0.80, 0.94);
  if (storeys >= 2 && yFootMid + bands[1][0] - (yFootMid + bands[0][1]) >= 0.34) {
    geo.band(f, yFloor1 - 0.06, yFloor1 - 0.06, yFloor1 + 0.08, yFloor1 + 0.08, 0.085, stoneCol, 0.90, 1.0);
  }
  if (storeys >= 5 && (isOld || isQuay || isInst)) {
    const topBreak = yFootMid + 0.5 * (bands[storeys - 2][1] + bands[storeys - 1][0]);
    if (bands[storeys - 1][0] - bands[storeys - 2][1] >= 0.38 && topBreak < cornLo - 0.35) {
      geo.band(f, topBreak - 0.04, topBreak - 0.04, topBreak + 0.06, topBreak + 0.06, 0.065, stoneCol, 0.92, 1.0);
    }
  }

  const friezeTop = cornLo + corniceH * 0.42;
  geo.band(f, cornLo, cornLo, friezeTop, friezeTop, corniceH * 0.32, stoneCol, 0.86, 0.96);
  geo.band(f, friezeTop, friezeTop, f.y1 + 0.02, f.y1 + 0.02, isQuay ? 0.24 : isOld || isInst ? 0.19 : 0.14, stoneCol, 0.92, 1.0);
  if ((isQuay || isOld || isInst) && L >= 3.4) {
    const nMod = Math.max(3, Math.min(22, Math.round(L / 0.90)));
    for (let m = 0; m < nMod; m++) {
      const mu = ((m + 0.5) / nMod) * L;
      geo.box(f, mu - 0.055, mu + 0.055, cornLo + 0.02, friezeTop, 0.04, isQuay ? 0.20 : 0.15, stoneCol, 1 | 2 | 4 | 16, 0.82, 0.94);
    }
  }

  const leftMargin = uStart - wwBase * 0.5;
  const rightMargin = L - (uStart + (nBays - 1) * bayW + wwBase * 0.5);
  const hasQuoins = (isQuay || isInst || (isOld && r() < 0.58)) && L >= 4.8 && leftMargin >= 0.44 && rightMargin >= 0.44;
  if (hasQuoins) {
    const qStep = 0.62;
    for (const side of [0, 1]) {
      const yStart = (side === 0 ? plA : plB) + 0.04;
      const faces = side === 0 ? (f.miterL ? (1 | 4 | 8) : (1 | 2 | 4 | 8)) : (f.miterR ? (1 | 2 | 8) : (1 | 2 | 4 | 8));
      let rowIdx = 0;
      for (let yq = yStart; yq + 0.48 < cornLo - 0.08; yq += qStep, rowIdx++) {
        const qw = Math.min(side === 0 ? leftMargin - 0.08 : rightMargin - 0.08, rowIdx % 2 === 0 ? 0.44 : 0.28);
        if (qw < 0.18) { continue; }
        const u0 = side === 0 ? 0.0 : L - qw;
        geo.box(f, u0, u0 + qw, yq, yq + 0.50, 0, 0.030, stoneCol, faces, 0.92, 1.0);
      }
    }
  }

  const hasShutters = Boolean(flags & 1);
  const withAwning = Boolean(flags & 2);
  const hasDarkLintel = Boolean(flags & 4);
  const hasStoneSurround = true;
  const hasPedimentNobile = !hasDarkLintel && ((isQuay && r() < 0.60) || (isOld && storeys >= 4 && r() < 0.24));
  const glazeStyle = Math.floor(r() * 4) + (hasShutters ? 4 : 0);
  const revDepth = isOld || isQuay ? (0.16 + 0.04 * r()) : (0.14 + 0.03 * r());

  const runBalconyStoreys = new Set();
  if (isQuay && storeys >= 3) {
    runBalconyStoreys.add(1);
    if (storeys >= 5 && r() < 0.72) { runBalconyStoreys.add(storeys - 2); }
  }
  const julietStorey = (!runBalconyStoreys.has(1) && (isQuay || (isOld && r() < 0.34)) && storeys >= 3 && (bands[1][1] - bands[1][0] >= 1.85)) ? 1 : -1;
  for (const bs of runBalconyStoreys) {
    if (bs < storeys) {
      const uBal0 = Math.max(0.16, uStart - wwBase * 0.5 - 0.24);
      const uBal1 = Math.min(L - 0.16, uStart + (nBays - 1) * bayW + wwBase * 0.5 + 0.24);
      geo.balcony(f, uBal0, uBal1, yFootMid + bands[bs][0], 0.48, stoneCol, railStyle, houseSeed + bs * 0.11);
    }
  }

  // Ground floor (band 0 when multi-storey, or sole band when tall ground-level front).
  if (storeys >= 2 || (yFootMid + bands[0][0] - Math.min(f.y0a, f.y0b) < 1.25)) {
    const [gSill, gHead] = bands[0];
    const gCeilLim = storeys >= 2 ? yFloor1 - 0.10 : cornLo - 0.14;
    const doorBay = nBays === 1 ? 0
      : isInst ? Math.floor(nBays / 2)
        : (nBays % 2 === 1 && r() < 0.55 ? Math.floor(nBays / 2) : (r() < 0.5 ? 0 : nBays - 1));
    const awningPair = AWNING_PAIRS[Math.floor(r() * AWNING_PAIRS.length)];

    for (let b = 0; b < nBays; b++) {
      const cu = clamp(uStart + b * bayW, 0.18 + wwBase * 0.5, L - 0.18 - wwBase * 0.5);
      const yf = yFootAt(cu);
      const gTop = Math.min(gCeilLim, Math.max(yf + 1.95, yFootMid + gHead));
      const roomH = gTop - yf;

      if (gDiff === 3 && b !== doorBay) {
        continue;
      }

      if ((b === doorBay && (gDiff !== 2 || nBays >= 3) && roomH >= 2.10) || (gDiff === 3 && b === doorBay && roomH >= 2.00)) {
        const dw = clamp(wwBase * 1.12, 1.00, Math.min(1.80, (nBays > 1 ? bayW - 0.34 : L - 0.36)));
        const dh = clamp(roomH - 0.12, 2.00, 3.25);
        const yStep = yf + 0.05;
        geo.setMeta(PART.STONE, dw + 0.40, 0.15, houseSeed + b * 0.13, 0, 0, 0);
        geo.box(f, cu - dw * 0.5 - 0.20, cu + dw * 0.5 + 0.20, yf - 0.10, yStep, 0, 0.12, plinthCol, 31, 0.80, 0.94);
        addArchOpening(geo, f, cu, yStep, dw, dh, 0.020, stoneCol, (houseSeed + b * 0.29) % 1, 2, 0.20, doorPack);
      } else if (gDiff === 2 && roomH >= 2.10) {
        const sw = clamp(nBays > 1 ? bayW * 0.72 : L * 0.65, wwBase, Math.min(2.40, (nBays > 1 ? bayW - 0.26 : L - 0.36)));
        const sh = clamp(roomH - 0.12, 2.05, 3.25), yBase = yf + 0.04;
        const wSeed = (houseSeed + b * 0.37 + 0.11) % 1;
        geo.setMeta(PART.STONE, sw + 0.40, 0.14, houseSeed + b * 0.17, 0, 0, 0);
        geo.box(f, cu - sw * 0.5 - 0.20, cu + sw * 0.5 + 0.20, yf - 0.08, yBase + 0.02, 0, 0.08, plinthCol, 31, 0.82, 0.94);
        addArchOpening(geo, f, cu, yBase, sw, sh, 0.020, stoneCol, wSeed, 0, 0.19, shopPack);
        if (withAwning) {
          geo.awning(f, cu - sw * 0.5 - 0.10, cu + sw * 0.5 + 0.10, Math.min(gCeilLim, yBase + sh + 0.18), wSeed, awningPair);
        }
      } else if (gDiff === 1 && roomH >= 2.05) {
        const sw = clamp(wwBase * 1.06, 0.90, Math.min(1.95, (nBays > 1 ? bayW - 0.30 : L - 0.36)));
        const yBase = Math.max(yf + 0.05, Math.min(yf + 0.55, yFootMid + gSill));
        const sh = gTop - yBase;
        if (sh >= 1.75) {
          const wSeed = (houseSeed + b * 0.33 + 0.09) % 1;
          addArchOpening(geo, f, cu, yBase, sw, sh, 0.020, stoneCol, wSeed, 0, 0.19, shopPack);
        }
      } else {
        const ySill = Math.max(yf + plinthH + 0.08, yFootMid + gSill);
        const yHead = Math.min(gCeilLim, yFootMid + gHead);
        const gh = yHead - ySill;
        if (gh >= 0.72) {
          addUpperWindow(geo, f, cu, ySill, wwBase, gh, {
            stoneCol, shutterCol, framePack, shutterPack,
            hasStoneSurround,
            hasShutters: hasShutters && !isInst && gh >= 1.25,
            headCol: hasDarkLintel ? darkLintelCol : null,
            french: false, juliet: false, railStyle,
            revDepth, glazeStyle: glazeStyle % 4,
            wSeed: (houseSeed + b * 0.41 + 0.05) % 1,
            bayRoom: (nBays > 1 ? bayW : L) - wwBase,
          });
        }
      }
    }
  }

  // Upper storeys (sitting directly on each measured [sill_s, head_s] band).
  const firstUpper = (storeys >= 2 || (yFootMid + bands[0][0] - Math.min(f.y0a, f.y0b) < 1.25)) ? 1 : 0;
  for (let s = firstUpper; s < storeys; s++) {
    const [sillS, headS] = bands[s];
    const onRunBal = runBalconyStoreys.has(s);
    const isJuliet = s === julietStorey;
    const french = onRunBal || isJuliet;
    const yWin0 = yFootMid + sillS;
    const yWin1 = Math.min(cornLo - 0.12, yFootMid + headS);
    const wh = yWin1 - yWin0;
    if (wh < 0.72) { continue; }

    const headCol = hasDarkLintel ? darkLintelCol : (s === 1 && hasPedimentNobile ? stoneCol : null);
    for (let bi = 0; bi < nBays; bi++) {
      const cu = clamp(uStart + bi * bayW, 0.16 + wwBase * 0.5, L - 0.16 - wwBase * 0.5);
      const minY = yFootAt(cu) + 0.42;
      if (yWin1 - minY < 0.72) { continue; }
      const y0Clamped = Math.max(yWin0, minY);
      const wSeed = ((houseSeed * 17.3 + s * 3.71 + bi * 0.613) % 1 + 1) % 1;
      addUpperWindow(geo, f, cu, y0Clamped, wwBase, yWin1 - y0Clamped, {
        stoneCol, shutterCol, framePack, shutterPack,
        hasStoneSurround,
        hasShutters: hasShutters && !onRunBal,
        headCol,
        french: french && y0Clamped <= yWin0 + 0.05,
        juliet: isJuliet && y0Clamped <= yWin0 + 0.05,
        railStyle, revDepth, glazeStyle, wSeed,
        bayRoom: (nBays > 1 ? bayW : L) - wwBase,
      });
    }
  }
}
