/* QuoteMem memory universe: where a lat/lon stands in a Parallel City place, and back (no three.js).

   Every place has one frame, the plaza's own (real.js `site`): metres, +x east-ish, y up, -z the
   default view's direction; the web stands at its origin.
   - The waterfront is invented and has no coordinates: its plaza centre is lat 0, lon 0 (WATERFRONT),
     north is the quay (-z), east +x, on the local tangent plane; a point farther than the plaza
     reaches (`reach`, a real GPS fix) is pulled onto the plaza's edge in its direction. A placement
     without lat/lon (the service's place_center) is the plaza centre in every place.
   - Lyon and a local square use their pack's own frame (`pack.json`'s frame: origin lon0/lat0,
     north_deg, web_anchor; `framePack` reads it) turned so the site's bearing looks along -z
     (siteFrame, which real-twin.js uses for the whole place).

   placeFrame({ waterfront: true, reach }) or placeFrame({ site, pack }) → frame:
   toSite(lat, lon) → [x, z], fromSite(x, z) → { lat, lon }, axes(lat, lon) → { north: [x, z],
   east: [x, z] } (unit vectors there), radius (m: how far the plaza reaches). */

export const WATERFRONT = Object.freeze({ lat: 0, lon: 0 }); // the invented waterfront's plaza centre
export const EARTH_R = 6378137; // m: WGS84 equatorial radius (the local tangent plane's scale)
const RAD = Math.PI / 180;
const finite = (x) => typeof x === "number" && Number.isFinite(x);

/* geoMetres(lat, lon, lat0, lon0) → [east, north]: metres on the local tangent plane at (lat0, lon0) */
export function geoMetres(lat, lon, lat0, lon0) {
  let dl = lon - lon0;
  dl = ((dl + 540) % 360) - 180; // the short way round
  return [dl * RAD * EARTH_R * Math.cos(lat0 * RAD), (lat - lat0) * RAD * EARTH_R];
}

/* framePack(doc) → { origin: { lat, lon }, north_deg, anchor: { e, n } | null } from a pack.json
   document's frame (as real-twin.js readPack reads it), or null when it has no origin */
export function framePack(doc) {
  const f = doc && doc.frame;
  if (!f || !finite(f.lon0) || !finite(f.lat0)) { return null; }
  const a = f.web_anchor;
  return { origin: { lat: f.lat0, lon: f.lon0 }, north_deg: finite(f.north_deg) ? f.north_deg : 0,
    anchor: a && finite(a.e) && finite(a.n) ? { e: a.e, n: a.n } : null };
}

/* siteFrame(site, pack) → { yaw, anchor: [x, z], toSite(e, n) → [x, z], sunSite(azimuth, elevation) →
   [x, y, z] }: the pack's frame placed in the plaza's own frame (real.js `site`: metres, y up, -z the
   default view's direction). The anchor (the pack's own, in its frame's metres; else the site's
   lon/lat in the pack's frame, on a local tangent plane) lands at the origin; the site's bearing
   turns to -z. */
export function siteFrame(site, pack) {
  const north = (pack && Number.isFinite(pack.north_deg) ? pack.north_deg : 0) * RAD;
  const origin = pack && pack.origin ? pack.origin : { lon: site.lon, lat: site.lat };
  let ae; let an;
  if (pack && pack.anchor) {
    ae = pack.anchor.e; an = pack.anchor.n;
  } else { // the anchor in true east/north metres from the frame's origin, then in the frame's own axes
    const te = (site.lon - origin.lon) * RAD * EARTH_R * Math.cos(origin.lat * RAD);
    const tn = (site.lat - origin.lat) * RAD * EARTH_R;
    ae = te * Math.cos(north) - tn * Math.sin(north);
    an = te * Math.sin(north) + tn * Math.cos(north);
  }
  // a frame bearing b (from the frame's north) is the true bearing b + north_deg: turn the true
  // view bearing back into the frame, then that frame direction (sin, 0, -cos) onto -z
  const yaw = site.bearing * RAD - north;
  const c = Math.cos(yaw); const s = Math.sin(yaw);
  const rot = (x, z) => [x * c + z * s, -x * s + z * c];
  const [ax, az] = rot(ae, -an);
  function toSite(e, n) { const [x, z] = rot(e, -n); return [x - ax, z - az]; }
  function sunSite(azimuth, elevation) {
    const a = azimuth * RAD - north; const h = elevation * RAD; // true azimuth into the frame
    const [x, z] = rot(Math.sin(a) * Math.cos(h), -Math.cos(a) * Math.cos(h));
    return [x, Math.sin(h), z];
  }
  return { yaw, anchor: [ax, az], toSite, sunSite };
}

/* placeFrame(opts) → frame (module comment):
   - { waterfront: true, reach }: centre WATERFRONT, north along -z, nothing farther than `reach` m;
   - { site, pack }: a real place (site: its lat, lon, bearing, maxPlaza; pack: framePack's shape). */
export function placeFrame(opts) {
  let toSite;
  let radius;
  if (opts.waterfront) {
    const reach = Math.max(2, opts.reach || 12);
    radius = reach;
    toSite = (lat, lon) => {
      const [e, n] = geoMetres(lat, lon, WATERFRONT.lat, WATERFRONT.lon);
      const d = Math.hypot(e, n);
      const k = d > reach ? reach / d : 1;
      return [e * k, -n * k];
    };
  } else {
    const { site, pack } = opts;
    radius = finite(site.maxPlaza) ? site.maxPlaza : 85;
    const f = siteFrame(site, pack);
    const north = (pack && finite(pack.north_deg) ? pack.north_deg : 0) * RAD;
    const origin = pack && pack.origin ? pack.origin : { lat: site.lat, lon: site.lon };
    toSite = (lat, lon) => {
      const [te, tn] = geoMetres(lat, lon, origin.lat, origin.lon);
      return f.toSite(te * Math.cos(north) - tn * Math.sin(north), te * Math.sin(north) + tn * Math.cos(north));
    };
  }
  // north and east where a point stands (the waterfront's clamp would flatten them: its axes are fixed)
  const unit = (a, b) => { const x = b[0] - a[0]; const z = b[1] - a[1]; const l = Math.hypot(x, z) || 1; return [x / l, z / l]; };
  const axes = opts.waterfront ? () => ({ north: [0, -1], east: [1, 0] }) : (lat, lon) => {
    const d = 1e-5; const here = toSite(lat, lon);
    return { north: unit(here, toSite(lat + d, lon)), east: unit(here, toSite(lat, lon + d)) };
  };
  // the way back, for a point picked on the ground: Newton steps on the local map
  function fromSite(x, z) {
    let lat = opts.waterfront ? WATERFRONT.lat : opts.site.lat; let lon = opts.waterfront ? WATERFRONT.lon : opts.site.lon;
    const d = 1e-5;
    for (let i = 0; i < 4; i++) {
      const [px, pz] = toSite(lat, lon); const [ax, az] = toSite(lat + d, lon); const [bx, bz] = toSite(lat, lon + d);
      const j = [(ax - px) / d, (bx - px) / d, (az - pz) / d, (bz - pz) / d]; const det = j[0] * j[3] - j[1] * j[2];
      if (!det) { break; }
      const ex = x - px; const ez = z - pz;
      lat += (j[3] * ex - j[1] * ez) / det; lon += (-j[2] * ex + j[0] * ez) / det;
    }
    return { lat, lon };
  }
  return { toSite, axes, fromSite, radius };
}

/* The frame the city view draws a place with, once that place is in: the place menu moves its
   points in the same frame (the waterfront's reach depends on the scene's plaza). */
const shown = new Map();
export function shareFrame(place, frame) {
  if (frame) { shown.set(place, frame); } else { shown.delete(place); }
}
export function sharedFrame(place) { return shown.get(place) || null; }
