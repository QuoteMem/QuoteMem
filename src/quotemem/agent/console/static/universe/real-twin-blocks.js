/* A real place's pictures made small for the graphics card, in a worker
   (real-twin-worker.js runs these jobs for real-twin.js).

   A facade atlas is 16 million pixels: 89 MB as plain colours with its smaller levels, an eighth of
   that in the 4 x 4 blocks every desktop card reads directly (BC1: two colours and sixteen steps
   between them), and quicker to sample.

   encodeBlocks(rgba, width, height) → Uint8Array: one level in BC1 blocks (an edge that is no multiple
     of four repeats its last pixels)
   halve(rgba, width, height) → { data, width, height }: the next smaller level, two by two averaged
   JOBS: blocks(bytes, type) → { width, height, levels: [{ data, width, height }] } a picture's file to
     all its levels in blocks; red(bytes, type) → { width, height, data } its red channel alone */

export function encodeBlocks(px, width, height) {
  const bw = Math.max(1, Math.ceil(width / 4)); const bh = Math.max(1, Math.ceil(height / 4));
  const out = new Uint8Array(bw * bh * 8); const R = new Int32Array(16); const G = new Int32Array(16); const B = new Int32Array(16);
  let o = 0;
  for (let by = 0; by < bh; by++) {
    for (let bx = 0; bx < bw; bx++) {
      let r0 = 255; let g0 = 255; let b0 = 255; let r1 = 0; let g1 = 0; let b1 = 0; let sr = 0; let sg = 0; let sb = 0;
      for (let j = 0, k = 0; j < 4; j++) {
        const y = Math.min(height - 1, by * 4 + j) * width;
        for (let i = 0; i < 4; i++, k++) {
          const p = (y + Math.min(width - 1, bx * 4 + i)) * 4; const r = px[p]; const g = px[p + 1]; const b = px[p + 2];
          R[k] = r; G[k] = g; B[k] = b; sr += r; sg += g; sb += b;
          if (r < r0) { r0 = r; } if (r > r1) { r1 = r; } if (g < g0) { g0 = g; } if (g > g1) { g1 = g; } if (b < b0) { b0 = b; } if (b > b1) { b1 = b; }
        }
      }
      // the box's diagonal that runs the way the colours do: red and blue against green
      let cr = 0; let cb = 0;
      for (let k = 0; k < 16; k++) { const dg = 16 * G[k] - sg; cr += (16 * R[k] - sr) * dg; cb += (16 * B[k] - sb) * dg; }
      let ar = r1; let br = r0; let ab = b1; let bb = b0;
      if (cr < 0) { ar = r0; br = r1; } if (cb < 0) { ab = b0; bb = b1; }
      // drawn in a sixteenth, so the two colours between fall nearer the pixels
      const ir = (ar - br) >> 4; const ig = (g1 - g0) >> 4; const ib = (ab - bb) >> 4;
      const hi = (((ar - ir) * 31 + 127) / 255 << 11) | (((g1 - ig) * 63 + 127) / 255 << 5) | (((ab - ib) * 31 + 127) / 255 | 0);
      const lo = (((br + ir) * 31 + 127) / 255 << 11) | (((g0 + ig) * 63 + 127) / 255 << 5) | (((bb + ib) * 31 + 127) / 255 | 0);
      let c0 = hi; let c1 = lo; let bits = 0;
      if (c0 !== c1) {
        const flip = c0 < c1; if (flip) { c0 = lo; c1 = hi; } // the first must be the greater, or the block means something else
        const xr = ((c0 >> 11) * 255 + 15) / 31 | 0; const xg = (((c0 >> 5) & 63) * 255 + 31) / 63 | 0; const xb = ((c0 & 31) * 255 + 15) / 31 | 0;
        const yr = ((c1 >> 11) * 255 + 15) / 31 | 0; const yg = (((c1 >> 5) & 63) * 255 + 31) / 63 | 0; const yb = ((c1 & 31) * 255 + 15) / 31 | 0;
        const dr = xr - yr; const dg = xg - yg; const db = xb - yb; const d = dr * dr + dg * dg + db * db; const base = yr * dr + yg * dg + yb * db;
        for (let k = 15; k >= 0; k--) {
          const t = (R[k] * dr + G[k] * dg + B[k] * db - base) * 6; // sixths of the way from the second colour to the first
          bits = (bits << 2) | (t >= 5 * d ? 0 : t >= 3 * d ? 2 : t >= d ? 3 : 1);
        }
      }
      out[o] = c0 & 255; out[o + 1] = c0 >> 8; out[o + 2] = c1 & 255; out[o + 3] = c1 >> 8;
      out[o + 4] = bits & 255; out[o + 5] = (bits >> 8) & 255; out[o + 6] = (bits >> 16) & 255; out[o + 7] = (bits >>> 24) & 255; o += 8;
    }
  }
  return out;
}

export function halve(px, width, height) {
  const w = Math.max(1, width >> 1); const h = Math.max(1, height >> 1); const data = new Uint8ClampedArray(w * h * 4);
  for (let y = 0; y < h; y++) {
    const a = Math.min(height - 1, y * 2) * width; const b = Math.min(height - 1, y * 2 + 1) * width;
    for (let x = 0; x < w; x++) {
      const l = Math.min(width - 1, x * 2); const r = Math.min(width - 1, x * 2 + 1); const o = (y * w + x) * 4; const p = (a + l) * 4; const q = (a + r) * 4; const s = (b + l) * 4; const t = (b + r) * 4;
      data[o] = (px[p] + px[q] + px[s] + px[t] + 2) >> 2; data[o + 1] = (px[p + 1] + px[q + 1] + px[s + 1] + px[t + 1] + 2) >> 2; data[o + 2] = (px[p + 2] + px[q + 2] + px[s + 2] + px[t + 2] + 2) >> 2; data[o + 3] = 255;
    }
  }
  return { data, width: w, height: h };
}

// a picture's file as its pixels, as they are stored (no colour conversion)
async function pixels(bytes, type, limit) {
  const bitmap = await createImageBitmap(new Blob([bytes], { type }), { premultiplyAlpha: "none", colorSpaceConversion: "none" });
  const scale = limit ? Math.min(1, limit / Math.max(bitmap.width, bitmap.height)) : 1;
  // BC1 stores complete four-pixel blocks at the base level.
  const side = n => scale < 1 ? Math.max(4, 4 * Math.round(n * scale / 4)) : n;
  const width = side(bitmap.width), height = side(bitmap.height);
  const g = new OffscreenCanvas(width, height).getContext("2d", { willReadFrequently: true });
  g.globalCompositeOperation = "copy"; g.drawImage(bitmap, 0, 0, width, height); bitmap.close();
  return { data: g.getImageData(0, 0, width, height, { colorSpace: "srgb" }).data, width, height };
}

export const JOBS = Object.freeze({
  async blocks(bytes, type, limit) {
    let level = await pixels(bytes, type, limit); const { width, height } = level; const levels = [];
    for (;;) {
      levels.push({ data: encodeBlocks(level.data, level.width, level.height), width: level.width, height: level.height });
      if (level.width === 1 && level.height === 1) { break; }
      level = halve(level.data, level.width, level.height);
    }
    return { width, height, levels };
  },
  async red(bytes, type, limit) {
    const { data, width, height } = await pixels(bytes, type, limit); const out = new Uint8Array(width * height);
    for (let i = 0; i < out.length; i++) { out[i] = data[i * 4]; }
    return { width, height, data: out };
  },
});
