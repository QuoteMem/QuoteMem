/* Where a photo was taken, read in the browser before the photo is drawn again (which drops its
   metadata). Only the EXIF GPS latitude and longitude are read: from a JPEG's APP1 segment or a
   WebP's EXIF chunk. Every offset is checked against the bytes, so a damaged or hostile file
   gives null, never an exception or a guess. Nothing else of the metadata is kept. */

const JPEG_HEAD = 256 * 1024; // the APP1 segment comes before the picture data, in the first 64 KiB
const WEBP_MAX = 16 * 1024 * 1024; // a WebP keeps its EXIF chunk at the end: read the file whole
const GPS_IFD = 0x8825;
const RATIONAL = 5;
const SRATIONAL = 10;
const ASCII = 2;

function view(bytes) {
  const u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  return { u8, dv: new DataView(u8.buffer, u8.byteOffset, u8.byteLength) };
}

/* A TIFF block (the EXIF payload): its GPS IFD's latitude and longitude, or null. */
export function gpsFromTiff(bytes) {
  const { u8, dv } = view(bytes);
  const n = u8.length;
  if (n < 8) { return null; }
  const order = String.fromCharCode(u8[0], u8[1]);
  if (order !== "II" && order !== "MM") { return null; }
  const le = order === "II";
  const u16 = (at) => (at + 2 <= n ? dv.getUint16(at, le) : null);
  const u32 = (at) => (at + 4 <= n ? dv.getUint32(at, le) : null);
  if (u16(2) !== 42) { return null; }
  const entries = (at) => {
    const count = u16(at);
    if (count === null || count > 512 || at + 2 + count * 12 > n) { return null; }
    const out = new Map();
    for (let i = 0; i < count; i++) {
      const e = at + 2 + i * 12;
      out.set(u16(e), { type: u16(e + 2), count: u32(e + 4), at: e + 8 });
    }
    return out;
  };
  const ifd0 = u32(4);
  if (ifd0 === null || ifd0 < 8) { return null; }
  const first = entries(ifd0);
  const pointer = first?.get(GPS_IFD);
  if (!pointer || pointer.count !== 1) { return null; }
  const gpsAt = u32(pointer.at);
  if (gpsAt === null || gpsAt < 8 || gpsAt === ifd0) { return null; }
  const gps = entries(gpsAt);
  if (!gps) { return null; }
  const ref = (tag) => {
    const e = gps.get(tag);
    if (!e || e.type !== ASCII || e.count < 1) { return null; }
    return String.fromCharCode(u8[e.at]).toUpperCase(); // up to 4 bytes sit in the entry itself
  };
  const degrees = (tag) => {
    const e = gps.get(tag);
    if (!e || (e.type !== RATIONAL && e.type !== SRATIONAL) || e.count < 1 || e.count > 3) { return null; }
    const at = u32(e.at); // eight bytes a value: always an offset
    if (at === null || at + e.count * 8 > n) { return null; }
    let value = 0;
    for (let i = 0; i < e.count; i++) {
      const top = e.type === RATIONAL ? dv.getUint32(at + i * 8, le) : dv.getInt32(at + i * 8, le);
      const bottom = e.type === RATIONAL ? dv.getUint32(at + i * 8 + 4, le) : dv.getInt32(at + i * 8 + 4, le);
      if (bottom === 0) { return null; }
      const part = top / bottom;
      if (!Number.isFinite(part) || part < 0) { return null; }
      value += part / 60 ** i;
    }
    return value;
  };
  const latRef = ref(1), lonRef = ref(3);
  const lat = degrees(2), lon = degrees(4);
  if (lat === null || lon === null || !"NS".includes(latRef || "-") || !"EW".includes(lonRef || "-")) { return null; }
  if (lat > 90 || lon > 180 || (lat === 0 && lon === 0)) { return null; } // 0, 0: a camera with no fix
  return { lat: latRef === "S" ? -lat : lat, lon: lonRef === "W" ? -lon : lon };
}

/* The first APP1 "Exif" segment of a JPEG, read as TIFF. */
function fromJpeg(u8) {
  let at = 2;
  while (at + 4 <= u8.length) {
    if (u8[at] !== 0xff) { return null; }
    const marker = u8[at + 1];
    if (marker === 0xff) { at += 1; continue; } // fill bytes
    if (marker === 0xd8 || (marker >= 0xd0 && marker <= 0xd7) || marker === 0x01) { at += 2; continue; }
    if (marker === 0xda || marker === 0xd9) { return null; } // the picture data: no metadata after it
    const size = (u8[at + 2] << 8) | u8[at + 3];
    if (size < 2 || at + 2 + size > u8.length) { return null; }
    const body = at + 4;
    if (marker === 0xe1 && size >= 16 && String.fromCharCode(...u8.subarray(body, body + 6)) === "Exif\0\0") {
      const found = gpsFromTiff(u8.subarray(body + 6, at + 2 + size));
      if (found) { return found; }
    }
    at += 2 + size;
  }
  return null;
}

/* The EXIF chunk of a RIFF WebP (some writers put "Exif\0\0" before the TIFF block). */
function fromWebp(u8) {
  let at = 12;
  while (at + 8 <= u8.length) {
    const id = String.fromCharCode(...u8.subarray(at, at + 4));
    const size = new DataView(u8.buffer, u8.byteOffset + at + 4, 4).getUint32(0, true);
    const body = at + 8;
    if (body + size > u8.length) { return null; }
    if (id === "EXIF") {
      let tiff = u8.subarray(body, body + size);
      if (String.fromCharCode(...tiff.subarray(0, 6)) === "Exif\0\0") { tiff = tiff.subarray(6); }
      return gpsFromTiff(tiff);
    }
    at = body + size + (size & 1);
  }
  return null;
}

/* The latitude and longitude in a JPEG or WebP file's bytes, or null. */
export function gpsFromBytes(bytes) {
  const { u8 } = view(bytes);
  if (u8.length > 4 && u8[0] === 0xff && u8[1] === 0xd8) { return fromJpeg(u8); }
  if (u8.length > 12 && String.fromCharCode(...u8.subarray(0, 4)) === "RIFF"
      && String.fromCharCode(...u8.subarray(8, 12)) === "WEBP") { return fromWebp(u8); }
  return null;
}

/* A picked file's GPS, or null (any other type, or a file that cannot be read). */
export async function readGps(file) {
  try {
    const head = new Uint8Array(await file.slice(0, 12).arrayBuffer());
    const webp = String.fromCharCode(...head.subarray(0, 4)) === "RIFF";
    if (webp && file.size > WEBP_MAX) { return null; }
    const bytes = await (webp ? file : file.slice(0, JPEG_HEAD)).arrayBuffer();
    return gpsFromBytes(bytes);
  } catch (error) { return null; }
}
