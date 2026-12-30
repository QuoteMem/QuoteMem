/* Fir sprays, glass, parcels and illuminations. All distances in metres. */
import * as THREE from "./three.js";

const { sin, cos, PI, min } = Math;
const TAU = 2 * PI;
const vector = (x, y, z) => new THREE.Vector3(x, y, z);
const polar = (a, r, y) => vector(sin(a) * r, y, cos(a) * r);

// A full spray, with fine needles at the tips and pockets of snow caught
// between adjacent twigs. The mip chain keeps the silhouette quiet at distance.
function needles(rand) {
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 384;
  const ctx = canvas.getContext("2d");
  ctx.lineCap = "round";
  function stroke(x, y, u, v, size, colour) {
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(u, v);
    ctx.strokeStyle = colour;
    ctx.lineWidth = size;
    ctx.stroke();
  }
  stroke(0, 192, 484, 192, 7, "#453831");
  const greens = ["#0e2615", "#19321c", "#264124", "#36603b", "#668457"];
  const caps = [];
  for (let i = 0; i < 56; i++) {
    const t = (i + rand()) / 56;
    const sy = i % 2 ? 1 : -1;
    const x = 422 * t, w = (1 - t * t) * (106 + 42 * rand());
    const a = sy * (0.58 + rand() * 0.4);
    const dx = 56 + cos(a) * w, dy = sin(a) * w;
    stroke(x, 192, x + dx, 192 + dy, 7, "#173c32");
    const drift = rand() * 0.99;
    if (drift > 0.53 - t * 0.18) {
      caps.push([x, dx, dy, 0.36 + 0.58 * drift]);
    }
    for (let j = 0; j < 30; j++) {
      const k = j / 30;
      const u = x + dx * k, v = 192 + dy * k * (1.13 - 0.13 * k);
      const b = a * (0.85 - 0.5 * k) + (j % 2 ? 1 : -1) * (0.4 + rand());
      const l = (10 + 27 * rand()) * (1 - 0.5 * k);
      const frosted = k < drift && rand() > 0.14;
      stroke(u, v, u + cos(b) * l, v + sin(b) * l, 4, "#214836");
      for (let n = 0; n < 18; n++) {
        const q = b + (n % 2 ? 1 : -1) * (0.35 + rand() * 0.9);
        const m = u + cos(b) * l * n / 18, h = v + sin(b) * l * n / 18;
        const len = 5 + rand() * 12;
        stroke(m, h, m + cos(q) * len, h + sin(q) * len, 1 + rand() * 2,
          greens[Math.floor(rand() * 5)]);
      }
      if (frosted) {
        stroke(u, v, u + cos(b) * l * 0.8, v + sin(b) * l * 0.8, 12, "#93aab7");
        stroke(u, v - 4, u + cos(b) * l * 0.7, v + sin(b) * l * 0.7, 9, "#e8f2fa");
      }
    }
  }
  // A rounded lip overhangs the shaded edge of each little shelf.
  for (const [x, dx, dy, reach] of caps) {
    const end = x + dx * reach, edge = 192 + dy * reach;
    stroke(x, 194, end, edge + 5, 23, "#8e9eb3");
    stroke(x, 190, end, edge - 3, 21, "#e2efff");
    stroke(x + 8, 185, end, edge - 8, 12, "#fafcff");
  }
  const map = new THREE.CanvasTexture(canvas);
  map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = 4;
  return map;
}

function branches(root, keep, rand) {
  const sprays = [];
  function spray(base, angle, length, drop, roll, shade) {
    const end = base.clone().add(polar(angle, length, -drop));
    const along = end.clone().sub(base);
    const side = polar(angle + PI / 2, 1, 0).applyAxisAngle(along.clone().normalize(), roll);
    const up = along.clone().cross(side).normalize().multiplyScalar(length * 0.1);
    const matrix = new THREE.Matrix4().makeBasis(along, side.multiplyScalar(length * 0.69), up);
    matrix.setPosition(base.clone().lerp(end, 0.5));
    sprays.push({ matrix, shade });
  }
  const tiers = 27;
  for (let j = 0; j < tiers; j++) {
    const t = j / tiers, y = 2.76 + t * 13.56;
    const reach = 4.15 * (1 - t) ** 0.84 + 0.15;
    const count = Math.round(7 + 11 * (1 - t));
    for (let k = 0; k < count; k++) {
      const a = (k + rand() * 0.54) * TAU / count + j * 2.4;
      const r = reach * (0.79 + rand() * 0.24);
      const fall = r * (0.23 + rand() * 0.14) - t ** 3 * 0.34;
      const height = y + rand() * 0.38;
      const base = vector(0, height, 0);
      spray(base, a, r, fall, 0.3 * rand(), 0.41);
      spray(base, a, r, fall, 1.45, 0.3);
      for (let n = 1; n <= 6; n++) {
        const f = 0.23 + n * 0.102;
        const at = polar(a, r * f, height - fall * f * f);
        for (const sign of [-1, 1]) {
          const len = min(1.45, r * (1.14 - f)) * (0.54 + rand() * 0.52);
          const b = a + sign * (0.37 + rand() * 0.63);
          const sag = len * (0.18 + 0.72 * rand()) - t * 0.16;
          const tint = (0.52 + 0.71 * f) * (0.65 + 0.42 * rand());
          spray(at, b, len, sag, sign * (0.12 + rand() * 0.65), tint);
          spray(at, b, len * 0.92, sag + len * 0.23, sign * 1.42, tint * 0.52);
        }
      }
    }
  }
  const material = keep(new THREE.MeshBasicMaterial({
    map: keep(needles(rand)), side: THREE.DoubleSide, alphaTest: 0.32,
    alphaToCoverage: true, color: 0xdce9ff,
  }));
  const sprayMesh = keep(new THREE.PlaneGeometry(1, 1, 1, 2));
  for (const i of [2, 3]) { sprayMesh.attributes.position.setZ(i, 1); }
  const tree = new THREE.InstancedMesh(sprayMesh, material, sprays.length);
  sprays.forEach(({ matrix, shade }, i) => {
    tree.setMatrixAt(i, matrix);
    tree.setColorAt(i, new THREE.Color(shade, shade, shade));
  });
  root.add(keep(tree));
}

// Join solid decorations once, including the stand's timber slats and brass bands.
function baseAndStar(root, keep, rand, bulbs) {
  const xyz = [], rgb = [];
  const box = new THREE.BoxGeometry();
  const v = vector(), colour = new THREE.Color();
  function block(x, y, z, w, h, d, yaw, tint) {
    colour.setHex(tint);
    const rot = new THREE.Matrix4().makeRotationY(yaw);
    for (const i of box.index.array) {
      v.fromBufferAttribute(box.attributes.position, i);
      const normal = box.attributes.normal;
      const shade = 0.52 + 0.48 * normal.getY(i) + 0.2 * normal.getX(i);
      v.multiply(vector(w, h, d)).applyMatrix4(rot);
      xyz.push(x + v.x, y + v.y, z + v.z);
      rgb.push(colour.r * shade, colour.g * shade, colour.b * shade);
    }
  }
  block(0, 7.65, 0, 0.41, 15.3, 0.41, 0, 0x513527);
  block(0, 16.07, 0, 0.08, 1.65, 0.08, 0, 0x976720);
  for (let i = 0; i < 80; i++) {
    const a = TAU * i / 80;
    const { x, z } = polar(a, 4.46, 0);
    block(x, 0.12, z, 0.346, 0.58, 0.12, a, i % 2 ? 0x762523 : 0x90322e);
    block(x, 0.4, z, 0.37, 0.07, 0.18, a, 0xc39247);
    block(x, 0.45, z, 0.363, 0.05, 0.17, a, 0xd2e3f6);
    bulbs.push([x, 0.52, z, 0.36]);
  }
  const papers = [0x972329, 0x185458, 0xc28c43, 0x862637, 0xe1c9aa];
  for (let i = 0; i < 27; i++) {
    const a = TAU * i / 27;
    const { x, z } = polar(a, 3.62 + 0.16 * rand(), 0);
    const h = 0.43 + rand() * 0.68, w = 0.5 + rand() * 0.24;
    const ribbon = i % 3 ? 0xfadc91 : 0x9e2033;
    block(x, h / 2, z, w, h, w, a, papers[i % papers.length]);
    block(x, h, z, w + 0.04, 0.1, w + 0.04, a, papers[i % papers.length]);
    for (const turn of [a, a + PI / 2]) {
      block(x, h / 2 + 0.03, z, 0.095, h + 0.07, w + 0.055, turn, ribbon);
      for (const sign of [-1, 1]) {
        const bow = polar(turn, sign * w * 0.14, 0);
        block(x + bow.x, h + 0.11, z + bow.z, 0.08, 0.085, w * 0.23, turn, ribbon);
      }
    }
  }
  box.dispose();
  const point = k => {
    const r = k % 2 ? 0.28 : 0.78, a = k * PI / 5;
    return [r * sin(a), 16.92 + r * cos(a), 0];
  };
  for (const side of [-1, 1]) {
    for (let i = 0; i < 10; i++) {
      xyz.push(...point(i), ...point(i + 1), 0, 16.92, 0.27 * side);
      const gain = i % 2 ? 2.4 : 9;
      for (let n = 0; n < 3; n++) { rgb.push(gain, gain * 0.57, gain * 0.13); }
    }
  }
  bulbs.push([0, 16.92, 0.32, 3.7], [0, 16.92, -0.32, 3.7]);
  const geo = keep(new THREE.BufferGeometry());
  geo.setAttribute("position", new THREE.Float32BufferAttribute(xyz, 3));
  geo.setAttribute("color", new THREE.Float32BufferAttribute(rgb, 3));
  root.add(new THREE.Mesh(geo, keep(new THREE.MeshBasicMaterial({
    vertexColors: true, side: THREE.DoubleSide,
  }))));
}

export function dressFir(root, keep, rand, bulbs) {
  branches(root, keep, rand);
  baseAndStar(root, keep, rand, bulbs);
  const balls = keep(new THREE.InstancedMesh(keep(new THREE.SphereGeometry(1, 10, 8)),
    keep(new THREE.MeshStandardMaterial({
      roughness: 0.18, metalness: 0.48, envMapIntensity: 1.6,
    })), 230));
  const palette = [0xae1931, 0xc38232, 0x921622, 0xe1c390];
  const matrix = new THREE.Matrix4();
  for (let i = 0; i < balls.count; i++) {
    const t = (i + 0.5) / balls.count;
    const a = i * 2.4 + rand() * 0.4;
    const r = 3.98 * (1 - t) ** 0.83 + 0.01;
    const size = (0.115 + 0.09 * rand()) * (1 - 0.43 * t);
    const p = polar(a, r, 1.45 + 14.33 * t);
    balls.setMatrixAt(i, matrix.makeScale(size, size, size).setPosition(p));
    balls.setColorAt(i, new THREE.Color(palette[i % 4]));
  }
  balls.material.onBeforeCompile = sh => {
    sh.fragmentShader = sh.fragmentShader.replace("#include <opaque_fragment>", `
      vec3 ray = reflect(-normalize(vViewPosition),normal);
      float glint = pow(max(0.0,dot(ray,normalize(vec3(-0.55,0.6,0.7)))),38.0);
      float strip = pow(max(0.0,1.0-abs(ray.y+0.35)),12.0);
      outgoingLight += vec3(1.0,0.82,0.54)*(3.0*glint+0.11*strip)
        + diffuseColor.rgb*mix(0.03,0.34,smoothstep(-0.3,1.0,ray.y));
      #include <opaque_fragment>`);
  };
  root.add(balls);
  for (let i = 0; i < 1180; i++) {
    const t = 1 - (1 - i / 1180) ** 0.66;
    const a = TAU * t * 12.4;
    const r = 4.06 * (1 - t) ** 0.84 + 0.05 + 0.18 * cos(a * 6.8) + rand() * 0.13;
    const y = 1.58 + 14.93 * t - 0.27 * cos(a * 4.7) + 0.08 * sin(a * 13.1);
    bulbs.push([...polar(a, r, y).toArray(), 0.26 + rand() * 0.24]);
  }
}
