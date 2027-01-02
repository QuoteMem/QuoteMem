/* The real skin's Memory web (skin.js REAL; fetched only with #skin=real).

   The same web, the same moment, the same layout, picks and time as web.js, drawn as a place:
   an original city waterfront plaza at golden hour, seen through smart glasses.

   - Ground: every subject stands at its layout position on a stone plaza (nearer = closer tie).
     People are rigged human characters that breathe, look around, shift their weight and now and
     then check a phone; pets stand on their own; a project is a work table with a laptop and
     drawings, an organisation a small kiosk with a blank sign, a place the place itself, an event
     a decorated canopy, a group a picnic blanket with chairs, an object the object, anything else
     a signpost. The user stands at the centre with an amber scarf (amber is the user's colour).
   - Memory layer (real-memory.js): arcs of light between subjects who share memories, and their
     stacks of cards. Forgotten memories never appear (web.js never hands them over).
   - Motion is slow: nothing flashes. A new memory's card slides onto its stack, and the people it
     ties glance at their phones. Picking one person only selects it. Everyone picked after that
     forms one group (real-meet.js): they turn, walk to where all of them walk least (the user and
     things stay put, the others gather round them), stop face to face and only then greet in turn
     and talk, while a stack deals through what they share; a newcomer greets and one of them
     answers; whoever leaves the picks walks home and the others close the circle (reduced motion:
     they only turn). How a body walks is real-walk.js: a way round whoever stands between. Its
     legs are real-gait.js, its feet real-feet.js: they hold the ground. How it sits, on a bench or
     at a wheel, is real-seat.js. A pet walks too, lifts its head to whom it meets and wags its tail.

   The scene's files (the people, their clips, the pets, the props, the surfaces, the sky) ship flat
   beside this module as real-*.glb, .webp, .hdr and real-avatars.json; a missing file leaves
   a plain stand-in, never a broken scene. The place itself (the
   sky, sun, ground, water, trees, street furniture and the post-processing) is real-env.js; the
   people's materials, blinking and their shadow and animation budget are real-people.js.

   createRealWorld(stage, opts) → world: world.makeSubject(ent) (a planet for web.js),
   world.setLooks(info), world.frame(dt, elapsed, info), world.pickCard(x, y), world.birth(mm),
   world.dispose(); world.M (world units per metre), world.chestY;
   world.walkOffset(ent, pos) moves a placed subject off its spot while it is out
   walking or in a group; between placements the world moves the ones who walk itself (their ent.pos
   and planet), so nothing else is placed again. opts.meet({id, kind, answer}) says a hello (sound.js
   gives it its voice). While the user is out for a walk (beginWalk … endWalk, real-roam.js) everybody
   walks up from where it stands, or from outside the picture, and walks home afterwards: nobody is
   moved, shown or hidden while the camera sees it. opts.preference(id) gives the saved pick
   and which figures fit. opts.figure(id, n, pref) applies it to a free choice n. opts.open(id)
   opens a memory (a tap on a deck), opts.rehover() refreshes the hover after a flip, opts.subject(id) →
   {name, hue} names a card's subjects in their identity hues. */

import * as THREE from "./three.js";
import { ADULTS, AVATARS } from "./figure-cast.js";
import { childMotion } from "./real-child.js";
import * as SkeletonUtils from "./three-skeleton-utils.js";
import { createAssets, createEnvironment, hash } from "./real-env.js";
import { createVegetation } from "./real-veg.js";
import {
  dressPerson, addScarf, dressAnimal, animalBox, createWardrobe, streetOutfits, createCrowd,
  blinkRig, postureRig, personContact, contactMaterial, SUN_SIDE,
} from "./real-people.js";
import { createMemoryLayer } from "./real-memory.js";
export { createRoam } from "./real-roam.js";
import { createSitter, SEATED } from "./real-seat.js";
import { directions } from "./real-life.js";
import { dressWalker, dressWalkers, procession, streetPoses } from "./real-passers.js";
import { fitEyes } from "./real-eye.js";
import { walkMemory } from "./real-roam.js";
import { STREET_VIEW } from "./real-solid.js";
import { takeVehicle } from "./real-ride.js";
import { createLegs, evenStride, gaitOf, petLegs, strideOf } from "./real-gait.js";
import { createFeet, takeStride } from "./real-feet.js";
import { WHIRL, createFreeWalk, createWalls } from "./real-walk.js";
import { createStreet, createGreetings, squareSpot } from "./real-meet.js";
// the easter egg at the farthest zoom (real-egg.js): handed to web.js with the world
export { createEgg } from "./real-egg.js";
import { canvasRatio, cityRatio, createTierChooser, handheld } from "./real-budget.js";
import { PLACE_PALACES, PLACE_CABLES, choosePlace, placeMenu, watchGraphics } from "./real-places.js";
import { createPlaceModels, placeFrame } from "./real-models.js";
import { placeModels, placeModelGlb } from "./data.js";
import { createDriveState, driveFrame, driveQuiet } from "./sound.js";

// Only a ready choice (or a developer address) needs the real place renderer.
async function twinModule(TWIN_ASKED) {
  return TWIN_ASKED ? await import("./real-twin.js") : null;
}
const NOWHERE = { to: null, path: null };
const initial = await choosePlace();
const unavailable = new Set();
let builtIn = null;
try {
  const module = await twinModule(Boolean(initial.search));
  const twin = module?.twinOf(initial.search);
  if (twin) {
    const edition = await initial.edition?.load();
    // the place stands without its shop too
    const shop = await initial.shop?.load().catch(() => null);
    const cable = await PLACE_CABLES[twin.site.name]?.().catch(() => null);
    const palace = await PLACE_PALACES[twin.site.name]?.();
    builtIn = { ...twin, module, palace, cable, edition, shop: shop && { ...initial.shop, module: shop } };
  }
} catch (error) { initial.notice = "fallback"; }
if (initial.search && !builtIn) { initial.notice = "fallback"; }

export function createPlaces(controls, stage, env, choice = initial, replace) {
  const fallback = (id) => {
    if (id) { unavailable.add(id); }
    replace({ notice: id ? "fallback" : "removed", focus: true });
  };
  const visit = async (row) => {
    const module = await twinModule(true);
    const { site, doc } = row;
    const pack = module.readPack(doc, site.name);
    const files = [...pack.chunks.map((c) => c.file), pack.trees,
      ...pack.keyframes.flatMap((k) => [k.lightmap?.file, k.shadow?.file])];
    if (!pack.anchor || pack.version !== 2 || !pack.keyframes.length ||
        !pack.chunks.some((c) => c.role === "ground") ||
        files.some((file) => !/^[0-9a-f]{64}$/.test(pack.sums.get(file)))) {
      throw new Error("Incomplete place");
    }
    const time = (light) => module.localSun(site, light);
    const light = "morning";
    const twin = { site, pack, at: time(light), module, fallback: () => fallback(site.name) };
    return () => replace({ site, twin, light, time, focus: true });
  };
  return placeMenu(controls, stage.renderer.getContext(), env.twin, choice === initial ? builtIn?.site.name : choice.site?.name,
    choice, env.post.firstPicture, visit, fallback, unavailable);
}
// the automatic quality tier and the canvas's resolution (real-budget.js): handed to the stage by web.js
export function placeQuality(choice = initial) {
  const twin = choice === initial ? builtIn : choice.twin;
  // The street network, its traffic and distant views share a fixed device budget.
  const compact = Boolean(twin?.site.streets?.length && handheld());
  return { compact, tiers: createTierChooser(compact), canvasRatio: compact ? cityRatio : canvasRatio };
}

const AMBER = new THREE.Color(1.0, 0.62, 0.2);
const UP = new THREE.Vector3(0, 1, 0);
const CHEST = 1.32;           // m: the memory lines and picking
const HEAD = 2.05;            // m: names sit just above the head
const SPACING = 3.1;          // m: the median distance from a subject to its nearest neighbour
const NEAR_VIEW = 9;          // m: nobody nearer the default view's camera
const MIN_VIEW = 2.3;          // m: the orbit's closest approach (a face stays under about 15% of the frame height)
// where a subject is anchored (picking, its name) and how tall it stands, in metres
const ANCHOR = (type) => (type === "person" || type === "user" ? CHEST : type === "pet" ? 0.42 : 1.0);
const TOP = (type) => (type === "person" || type === "user" ? HEAD : type === "pet" ? 0.85 : type === "event" ? 3.3 : type === "organization" ? 1.95 : 2.5);

// how far each thing reaches from its middle (m)
const REACH = Object.freeze({ project: 1.0, organization: 1.1, place: 1.25, event: 1.9, group: 1.65, object: 0.5, other: 0.3 });
const FOUNTAIN = 2.45;
const ENTER = [9, 14];        // m from the user: where somebody walks in from outside the picture
const FROM_HOME = 16;         // m: one not in the picture walks up from its own spot when that is this near
const OUT_OF_SIGHT = 45;      // m from the user: so far off nobody walks home from
const FADE_S = 0.5;           // the memories, the things and the passers-by come and go in this time
const NEAR = 35;              // m from the camera for moving shadows and full-rate street poses

// Three.js updates even hidden bones by default.
class FigureGroup extends THREE.Group {
  updateMatrixWorld(force) {
    if (this.visible && this.parent?.visible !== false) { super.updateMatrixWorld(force); }
  }
}

const USER_AVATAR = 4;
// everyone stands in an idle of their own (Rocketbox's own standing idles on the same rig: weight on one
// leg, hands in front, a glance, a scratch), so no two people hold the same pose
const IDLES = Object.freeze([
  ["m_idle_neutral_02", "m_idle_neutral_03", "m_idle_neutral_06", "m_idle_neutral_09", "m_idle_breathe_02", "m_gestic_listen_neutral_01", "m_gestic_listen_relaxed_01", "m_idle_neutral_01"],
  ["f_idle_neutral_02", "f_idle_neutral_03", "f_idle_neutral_05", "f_idle_neutral_09", "f_idle_breathe_02", "f_gestic_listen_neutral_01", "f_gestic_listen_relaxed_01", "f_idle_touch_hair_01"],
]);
const CLIPS = Object.freeze({
  look: ["m_idle_look_around_02", "f_idle_look_around_02"],
  shift: ["m_idle_scratch_head_01", "f_idle_look_around_01"],
  phone: ["m_cell_phone_textmessage", "f_cell_phone_textmessage"],
  talk: ["m_gestic_talk_neutral_01", "f_gestic_talk_neutral_01"],
  wave: ["m_wave_01", "f_wave_01"],
});
// strolling, hurrying and running: played from real-gait.js
const GAITS = Object.freeze([
  ["m_walk_neutral_01", "m_walk_fast_02", "m_run_fast_01"],
  ["f_walk_neutral_01", "f_walk_fast_02", "f_run_fast_01"],
]);
// a phone (in the bone units of the characters: centimetres)
const PHONE_GEO = new THREE.BoxGeometry(14.5, 0.9, 7.2);
const PHONE_MAT = new THREE.MeshStandardMaterial({ color: 0x15171b, roughness: 0.25, metalness: 0.6, emissive: 0x2a4f7a, emissiveIntensity: 0.5 });
const DOGS = Object.freeze([
  { name: "Dog_Beagle_01", height: 0.42 },
  { name: "Dog_GermanShepard_01", height: 0.64 },
]);

const CAT = { name: "Cat_Burmese_01", height: 0.46 };
const BIRD = { name: "Bird_Sparrow_01", height: 0.23 };

// A bronze paw on stone for an animal without a model.
function paw() {
  const group = new THREE.Group();
  const stone = new THREE.MeshStandardMaterial({ color: 0x386365, roughness: 0.72 });
  const bronze = new THREE.MeshStandardMaterial({
    color: 0xe1a961, roughness: 0.4, metalness: 0.48,
  });
  function oval(material, x, y, z, w, h, depth, turn = 0) {
    const part = new THREE.Mesh(new THREE.SphereGeometry(1, 24, 16), material);
    part.position.set(x, y, z);
    part.scale.set(w, h, depth);
    part.rotation.z = turn;
    part.receiveShadow = part.castShadow = true;
    group.add(part);
  }
  oval(stone, 0, 0.075, 0, 0.31, 0.075, 0.26);
  oval(stone, 0, 0.295, 0, 0.26, 0.25, 0.145);
  oval(bronze, 0, 0.243, 0.134, 0.105, 0.074, 0.036);
  for (const s of [-1, 1]) {
    oval(bronze, s * 0.05, 0.394, 0.127, 0.037, 0.059, 0.031, s * -0.15);
    oval(bronze, s * 0.137, 0.333, 0.115, 0.035, 0.053, 0.03, s * -0.52);
  }
  return group;
}

/* Small helpers ---- */
function rng(seed) {
  let a = seed >>> 0;
  return () => { a = (a + 0x6d2b79f5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
function canvas(w, h) { const c = document.createElement("canvas"); c.width = w; c.height = h; return c; }
function canvasTexture(c, srgb = true) {
  const t = new THREE.CanvasTexture(c);
  if (srgb) { t.colorSpace = THREE.SRGBColorSpace; }
  t.anisotropy = 4;
  return t;
}

function ringTexture() {
  const c = canvas(256, 256);
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(128, 128, 40, 128, 128, 126);
  grad.addColorStop(0, "rgba(255,255,255,0)");
  grad.addColorStop(0.72, "rgba(255,255,255,0.0)");
  grad.addColorStop(0.86, "rgba(255,255,255,0.9)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad; g.fillRect(0, 0, 256, 256);
  const t = canvasTexture(c);
  return t;
}

/* The world ---- */
export function createRealWorld(stage, {
  choice = initial, positions = [], people = [], toward = new THREE.Vector3(0, 0, 1),
  open = () => {}, rehover = () => {}, recall = () => [], subject = () => ({}),
  meet = () => {}, preference, figure = (id, n) => n, closeCard = () => {}, user = null,
  shopping = null,
} = {}) {
  const TWIN = choice === initial ? builtIn : choice.twin;
  const { scene, renderer, camera } = stage;
  const offGraphics = TWIN && watchGraphics(stage);
  const assets = createAssets(TWIN?.site.streets?.length ? ["real-drivers.webp"] : [], stage.compact);
  const disposables = [];
  const keep = (x) => { disposables.push(x); return x; };

  // scale: the layout's median nearest-neighbour distance is SPACING metres
  const flat = positions.filter((p) => p && Number.isFinite(p.x)).map((p) => new THREE.Vector2(p.x, p.z));
  const nn = flat.map((a, i) => { let best = Infinity; flat.forEach((b, j) => { if (i !== j) { best = Math.min(best, a.distanceTo(b)); } }); return best; })
    .filter(Number.isFinite).sort((a, b) => a - b);
  const median = nn.length ? nn[Math.floor(nn.length / 2)] : SPACING;
  const clubs = people.filter((p) => p.type === "organization").map((p) => p.id).sort();
  // Scale the crowd before placing kiosks in metres. Leave room for the row on the gravel.
  const scale = Math.min(6, Math.max(0.2, median / SPACING));
  const M = choice.site ? scale : TWIN ? TWIN.module.capScale(scale, flat.reduce((r, p) => Math.max(r, p.length()), 0),
    TWIN.site.maxPlaza - (clubs.length ? 4 * SPACING : 0)).M : scale;
  // The kiosk's counter faces local +z. Give the kiosks a row on the water side of
  // everybody, facing the opening view throughout the day. Use the whole layout, never
  // the current moment or the camera the viewer has turned. The fountain and walkers
  // need these very same places, so reserve them before building the plaza.
  const kiosks = new Map();
  if (clubs.length) {
    const right = new THREE.Vector3().crossVectors(UP, toward).normalize();
    let back = 0;
    positions.forEach((p, i) => {
      if (p && people[i].type !== "organization") { back = Math.max(back, -p.dot(toward) / M); }
    });
    back += SPACING;
    const side = Math.max((clubs.length - 1) * SPACING / 2, (NEAR_VIEW + back) * 0.4);
    clubs.forEach((id, i) => {
      // Looking across Bellecour the statue is on the left. Keep the kiosks on
      // the right, behind the last person, even when only one club is present.
      const x = TWIN ? Math.max(side - (clubs.length - 1) * SPACING, SPACING) + i * SPACING
        : clubs.length === 1 ? side : side * (2 * i / (clubs.length - 1) - 1);
      kiosks.set(id, right.clone().multiplyScalar(x * M).addScaledVector(toward, -back * M));
    });
    flat.length = 0;
    positions.forEach((p, i) => {
      const at = kiosks.get(people[i].id) || p;
      if (at) { flat.push(new THREE.Vector2(at.x, at.z)); }
    });
  }
  let reach = 0;
  for (const p of flat) { reach = Math.max(reach, p.length()); }
  const plazaR = choice.site ? Math.min(choice.site.maxPlaza, Math.max(12, reach / M + 6)) : Math.max(16, reach / M + 6); // metres
  const wardrobe = createWardrobe(people, {
    avatars: AVATARS, userAvatar: USER_AVATAR, preference, figure, hash,
  });

  const root = new THREE.Group();
  root.scale.setScalar(M);
  scene.add(root);
  // the plaza's own frame: local -z is away from the default camera (the quay and the water)
  const site = new THREE.Group();
  site.rotation.y = Math.atan2(toward.x, toward.z);
  root.add(site);
  const awayDir = toward.clone().setY(0).normalize().negate();
  const rightDir = new THREE.Vector3().crossVectors(awayDir, UP).normalize().negate();

  /* the place: sky, sun, ground, water, trees, street furniture and the frame after the scene (real-env.js) */
  const bakeHidden = []; // people, pets and the memory layer: they receive the baked light, they do not shape it
  const env = createEnvironment({
    waterfrontProps: choice.waterfrontProps,
    stage, assets, site, M, plazaR, awayDir, rightDir, flat, keep, disposed: () => disposed, bakeHidden,
    figures: ADULTS, vegetation: createVegetation,
    twin: TWIN ? { ...TWIN, create: TWIN.module.createTwinPlace,
      onFailure: () => { if (!disposed) { TWIN.fallback?.(); } },
    } : null, // a real place instead of the procedural one
  });
  if (env.twin) {
    env.twin.credits(renderer.domElement.parentElement);
    env.twin.guard(stage, streetView);
  }
  /* the user's own 3D models of this place (real-models.js): asked for once the place is in */
  const placeId = TWIN ? TWIN.site.name : "waterfront";
  const models = createPlaceModels({
    place: placeId, site, stage, env, bakeHidden,
    container: renderer.domElement.parentElement, cardHost: document.getElementById("card-panel"), closeOthers: closeCard,
    api: { list: (place, signal) => placeModels(place, user, signal), glb: (id, limit, signal) => placeModelGlb(id, user, limit, signal) },
    whenReady: env.coreReady,
    frame: () => (!TWIN ? placeFrame({ waterfront: true, reach: Math.max(4, plazaR - 2) })
      : env.twin && env.twin.pack && !env.twin.failed ? placeFrame({ site: TWIN.site, pack: env.twin.pack }) : null),
    ground: env.twin ? (point) => env.twin.under(point) : null,
  });
  const contactMats = { body: keep(contactMaterial(choice.site ? 0.68 : 0.42)), foot: keep(contactMaterial(0.55)) };
  const stone = env.stone;
  const crowd = createCrowd(camera, M, NEAR);

  /* subjects ---- */
  const subjects = [];
  const clips = new Map();
  const strides = new Map(); // a clip of GAITS → how far it carries the body, and where its stride begins
  // Leave the first sky and ground requests ahead of the clips and clothes.
  const wardrobeReady = Promise.all([assets.ready, env.skyReady]);
  const clipsReady = wardrobeReady.then(async () => {
    if (disposed) { return; }
    const names = new Set([...Object.values(CLIPS), ...IDLES, ...GAITS, SEATED].flat());
    await Promise.all([...names].map(async (n) => {
      const f = await assets.model(`real-clip-${n}.glb`);
      const clip = f && f.animations && f.animations[0];
      if (!clip) { return; }
      clip.tracks = clip.tracks.filter((t) => !/MotionExtractionHelper|\.scale$/.test(t.name)); // (no recording scales a bone)
      if (GAITS.some((list) => list.includes(n))) { strides.set(n, takeStride(f, clip)); }
      clips.set(n, clip);
    }));
  });
  // what moves a figure's legs: how it goes (real-gait.js), its clips, and their actions once they play
  function stepsOf(g, scale, motion) {
    const names = GAITS[g].filter(n => strides.has(n));
    const walks = names.map(n => motion ? motion.clip(clips.get(n), "walk") : clips.get(n));
    const steps = names.map(n => {
      const stride = strides.get(n);
      return strideOf(motion ? motion.stride(stride) : stride, scale);
    });
    return { walks, steps: [], gait: steps.length ? gaitOf(steps) : null };
  }
  const avatarBase = (i) => wardrobeReady.then(() =>
    disposed ? null : assets.avatar(AVATARS[i].name));
  const motions = (base, i) => {
    const { child, female } = AVATARS[i];
    if (!child || !base) { return null; }
    const list = IDLES[female ? 1 : 0];
    const rest = clips.get(list[4]) || clips.get(list[0]); // breathing, then neutral
    return rest ? childMotion(base, rest) : null;
  };
  const petBase = (pet) => assets.model(`real-pet-${pet.name}.glb`);
  const ringTex = keep(ringTexture());

  // drawn once its pictures and shaders are ready (real-grow.js), so the page never waits for them
  const arriving = [];
  // Lyon can dress people under the finished sky. A local square first needs
  // its occupancy grid, then a checked foothold for each person.
  const start = choice.site ? Promise.all([env.coreReady, env.twin.walkable])
    : env.twin ? env.skyReady : env.coreReady;
  const bring = (o) => env.arrivals.bring(o, 1, env.twin && env.coreReady);
  function arrive(o) { arriving.push(bring(o)); }
  function arriveAfter(o) { o.visible = false; arriving.push(start.then(() => bring(o))); }
  // a plain figure where a character's file did not come
  function standIn(sub, radius, height, y, color, lying = false) {
    const { inner } = sub;
    const m = new THREE.Mesh(new THREE.CapsuleGeometry(radius, height, 4, 10), new THREE.MeshStandardMaterial({ color, roughness: 0.8 }));
    if (lying) { m.rotation.z = Math.PI / 2; }
    m.position.y = y; m.castShadow = true; inner.add(m);
    sub.plain = m;
    tint(sub, [m.material]);
    if (env.twin) { arrive(m); }
  }
  // A thing's own copies of its materials, so that it can fade: hashed alpha, whose shader is the same at
  // every opacity and is ready before the copies are used.
  async function fadeable(sub, thing) {
    const copies = new Map(); const meshes = [];
    thing.traverse((o) => { if (o.isMesh) { meshes.push(o); } });
    for (const { material } of meshes) {
      if (copies.has(material)) { continue; }
      const copy = keep(material.clone()); copy.alphaHash = true;
      copy.onBeforeCompile = material.onBeforeCompile; copy.customProgramCacheKey = material.customProgramCacheKey;
      copies.set(material, copy);
    }
    const trial = meshes.map((o) => { const m = o.clone(false); m.material = copies.get(o.material); return m; });
    await env.arrivals.compile(trial, env.post.sceneRT);
    if (disposed) { return; }
    for (const o of meshes) { o.material = copies.get(o.material); }
    sub.skins = [...copies.values()].map((m) => ({ m, opacity: m.opacity }));
    tint(sub, copies.values());
  }
  // Only the subject's own materials change. The textures and animations remain shared.
  function tint(sub, materials) {
    sub.colors = new Map();
    for (const m of materials) {
      if (m.color && !sub.colors.has(m)) { sub.colors.set(m, m.color.clone()); }
    }
    shade(sub);
  }
  function portraitColors(sub, figure) {
    const materials = [];
    figure.traverse(o => { if (o.isMesh) { materials.push(o.material); } });
    tint(sub, materials.flat());
  }
  function shade(sub) {
    if (!sub.colors) { return; }
    for (const [material, color] of sub.colors) {
      material.color.copy(color).multiplyScalar(sub.ent.muted ? 0.28 : 1);
    }
  }
  // The scarf, unlike the avatar meshes and their maps, belongs to this rig alone.
  let scarfShown = true;
  function removeScarf(sub) {
    const scarf = sub.scarf;
    if (!scarf) { return; }
    scarf.removeFromParent();
    scarf.geometry.dispose();
    scarf.material.map.dispose();
    scarf.material.dispose();
    sub.scarf = null;
  }
  // a person's character taken away before another takes its place (its geometry and pictures are shared)
  function undress(sub) {
    if (!sub.person) { return; }
    if (!disposed) { shop?.undress?.(sub.ent.id); }
    removeScarf(sub);
    sub.mixer?.stopAllAction();
    sub.bones = null;
    const gone = [sub.person, ...(sub.contact?.meshes || [])];
    gone.forEach((o) => sub.inner.remove(o));
    sub.contact?.meshes.forEach((m) => {
      const at = bakeHidden.indexOf(m);
      if (at >= 0) { bakeHidden.splice(at, 1); }
    });
    sub.person.traverse((o) => { if (o.isMesh && o !== sub.phone) { (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => m.dispose()); if (o.skeleton) { o.skeleton.dispose(); } } });
    Object.assign(sub, { person: null, mixer: null, actions: null, posture: null, feet: null, contact: null, blink: null, head: null, hand: null, phone: null, cur: null, until: 0, casting: undefined, sitter: null });
  }
  function makeSubject(ent) {
    const e = ent.e;
    const type = ent.id === "user" ? "user" : e.type;
    const object = new THREE.Group();
    const body = new FigureGroup();
    body.position.y = -ANCHOR(type) * M;
    object.add(body);
    const inner = new THREE.Group();
    inner.scale.setScalar(M);
    body.add(inner);
    if (type === "person" || type === "user" || type === "pet") { inner.userData.user = type === "user"; bakeHidden.push(inner); }
    const h = hash(ent.id);
    const sub = {
      ent, type, object, inner, h, person: null, mixer: null, actions: null, yaw: 0,
      next: 3 + (h % 900) / 100, until: 0, cur: null, rand: rng(h), female: false,
      home: new THREE.Vector3(), body: null, // its own spot (world), and its body on the street (real-meet.js, in metres)
      tie: 1, homing: false, skins: null, // how much of its memories (a thing: of itself) shows, on its way home after a walk, a thing's materials
      bones: null, react: 0, wag: (h % 628) / 100, // a pet: head, tail and leg bones, how much it is spoken to
    };
    // the ground ring: hover, selection and picks
    const ring = new THREE.Mesh(new THREE.PlaneGeometry(1.7, 1.7), new THREE.MeshBasicMaterial({ map: ringTex, transparent: true, depthWrite: false, opacity: 0, color: 0xffffff }));
    ring.rotation.x = -Math.PI / 2; ring.position.y = 0.025; ring.renderOrder = 2; ring.visible = false;
    inner.add(ring);
    sub.ring = ring;
    if (env.twin) {
      // Contact shadows are siblings of the figure. Hide the entire group
      // until the ground is ready. A local square reveals it in stand().
      inner.visible = false;
      if (!choice.site) { env.coreReady.then(() => { inner.visible = true; }); }
    }
    const pet = type === "pet" ? figure(ent.id, h % DOGS.length) : null;
    sub.fixed = type === "pet" && pet.species !== "dog";
    const foothold = choice.site && living(sub)
      ? new Promise((resolve) => { sub.onGround = resolve; }) : start;
    let radius = 0.75;
    if (type === "person" || type === "user") {
      const outfit = wardrobe.place(ent.id);
      const wear = () => {
        const pick = outfit.pick;
        if (pick === sub.avatar) { return; }
        sub.avatar = pick;
        Promise.all([avatarBase(pick), clipsReady, foothold]).then(([base]) => env.arrivals.work(() => {
          if (pick !== sub.avatar || disposed) { return; } // another was chosen meanwhile
          const motion = motions(base, pick);
          if (!base || (AVATARS[pick].child && !motion)) {
            if (!sub.person) { standIn(sub, 0.2, 1.2, 0.82, 0x8c8278); }
            return;
          }
          undress(sub);
          sub.female = AVATARS[pick].female;
          const p = SkeletonUtils.clone(base);
          dressPerson(p, outfit);
          if (type === "user") {
            sub.scarf = addScarf(p);
            if (sub.scarf) { sub.scarf.visible = scarfShown; }
          }
          portraitColors(sub, p);
          p.scale.setScalar(0.01 * (0.93 + ((h >>> 5) % 15) / 100)); // heights vary by about six per cent either way
          inner.add(p);
          arrive(p);
          sub.person = p;
          sub.mixer = new THREE.AnimationMixer(p);
          const g = sub.female ? 1 : 0;
          const action = clip => sub.mixer.clipAction(motion ? motion.clip(clip) : clip);
          sub.actions = {};
          for (const key in CLIPS) {
            if (motion && (key === "phone" || key === "shift")) { continue; }
            const clip = clips.get(CLIPS[key][g]);
            if (clip) { sub.actions[key] = action(clip); }
          }
          Object.assign(sub, stepsOf(g, p.scale.z, motion));
          if (sub.gait) { sub.body.gait = sub.gait; }
          { // this person's own idle (the user keeps a calm one)
            const list = IDLES[g];
            const name = type === "user" ? list[0] : list[(h >>> 9) % list.length];
            const clip = motion?.rest || clips.get(name) || clips.get(list[0]);
            if (clip) { sub.actions.idle = action(clip); }
          }
          sub.posture = motion ? null : postureRig(p, h);
          sub.tread = (foot) => {
            if (!env.twin?.cable?.trip && !inRoom(foot.heel)) { env.twin?.season?.tread(foot, true); }
          };
          sub.feet = createFeet(sub);
          const sit = clips.get(SEATED[g]);
          if (sit && (type === "user" || motion)) {
            const { crown, lap } = AVATARS[pick];
            sub.sitter = createSitter(p, motion ? motion.clip(sit, "sit") : sit,
              crown, { ratio: motion?.ratio, lap });
          }
          sub.contact = personContact(inner, p, contactMats);
          if (choice.site) { sub.contact.meshes[0].scale.multiplyScalar(1.25); }
          bakeHidden.push(...sub.contact.meshes);
          if (sub.actions.idle) {
            sub.actions.idle.play();
            sub.actions.idle.time = ((h >>> 11) % 1000) / 1000 * sub.actions.idle.getClip().duration;
            sub.actions.idle.timeScale = 0.86 + ((h >>> 17) % 100) / 100 * 0.28; // breathing at its own pace: no two in step
            sub.feet.step(0, null, null, null); // stand in the idle pose on the first frame
          }
          p.traverse((o) => {
            if (o.isBone && /Head$/.test(o.name)) { sub.head = o; }
          });
          if (type === "user") {
            const watching = sub.eyes?.active;
            sub.eyes?.release();
            sub.eyes = fitEyes(sub, camera, M);
            sub.eyes.active = Boolean(watching);
          }
          sub.blink = blinkRig(p, h); // eyelids close now and then, at this person's own rhythm
          // a phone in the right hand, shown only while the person looks at it
          p.traverse((o) => { if (o.isBone && /r(ight)?[ _]?hand$/i.test(o.name) && !sub.hand) { sub.hand = o; } });
          if (sub.hand && sub.actions.phone) {
            const phone = new THREE.Mesh(PHONE_GEO, PHONE_MAT);
            phone.position.set(9, 1.5, 3.5); phone.rotation.set(0.2, 0, 1.4);
            phone.visible = false;
            sub.hand.add(phone);
            sub.phone = phone;
          }
        }, 1));
      };
      wear();
      sub.wear = () => { wardrobe.change(ent.id); wear(); };
      radius = 0.85;
    } else if (type === "pet") {
      const wear = (pick) => {
        const model = pick.species === "dog" ? DOGS[pick.index]
          : pick.species === "bird" ? BIRD : pick.species === "cat" ? CAT : null;
        if (sub.model === model) { return; }
        sub.model = model;
        Promise.all([model && petBase(model), foothold]).then(([base]) => env.arrivals.work(
          () => dressPet(model, base), 1));
      };
      function dressPet(model, base) {
        if (disposed || sub.model !== model) { return; }
        undress(sub);
        const p = base ? SkeletonUtils.clone(base) : paw();
        if (base) {
          dressAnimal(p);
          const box = animalBox(p);
          const height = model.height * (sub.fixed ? 1 : 1.25);
          p.scale.setScalar(height / Math.max(1e-3, box.max.y - box.min.y));
          p.position.y = -box.min.y * p.scale.y;
        }
        // The animals that stay home fade with the street when a free walk begins.
        if (sub.fixed) {
          sub.skins = [];
          p.traverse((o) => {
            if (!o.isMesh) { return; }
            for (const m of [o.material].flat()) {
              m.alphaHash = true;
              sub.skins.push({ m: keep(m), opacity: m.opacity });
            }
          });
        }
        inner.add(p);
        arrive(p);
        sub.person = p;
        portraitColors(sub, p);
        if (sub.fixed || !base) { return; }
        // the head, the tail and the legs, to lift, wag and walk (their rest poses kept, so the turns
        // never pile up; the models bring no clips)
        const bone = (re) => { let found = null; p.traverse((o) => { if (!found && o.isBone && re.test(o.name)) { found = o; } }); return found; };
        const head = bone(/(^|_)head$/i); const neck = bone(/(^|_)neck$/i);
        const tail = [/(^|_)tail$/i, /(^|_)tail1$/i, /(^|_)tail2$/i, /(^|_)tail3$/i].map(bone).filter(Boolean);
        if (head && tail.length) {
          const rest = new Map();
          const legs = [[/L_UpperArm$/, /L_Forearm$/], [/R_UpperArm$/, /R_Forearm$/], [/L_Thigh$/, /L_Calf$/], [/R_Thigh$/, /R_Calf$/]].map((two) => two.map(bone));
          [head, neck, ...tail, ...legs.flat()].filter(Boolean).forEach((b) => rest.set(b, b.quaternion.clone()));
          sub.bones = { head, neck, tail, legs: legs.flat().every(Boolean) ? legs : null, rest };
          if (sub.bones.legs) { // a trot at its size: the longer the leg, the longer the step
            const high = Math.max(0.12, (legs[2][0].getWorldPosition(tmpA).y - inner.getWorldPosition(tmpB).y) / M);
            const stride = evenStride(0.75 + 0.6 * high, 0.46 + 0.36 * high);
            // and a gallop where the trot is too slow
            const leap = evenStride((4 * high) / 0.4, 0.4);
            sub.body.gait = gaitOf([stride, leap]); sub.swing = [stride, leap].map((o) => o.length / (4 * high));
            sub.body.gait.quick = 4.6;
          }
        }
      }
      wear(pet);
      sub.wear = () => wear(figure(ent.id, h % DOGS.length));
      radius = 0.45;
    } else {
      const thing = env.makeThing(type, h);
      sub.thing = thing;
      if (type === "organization") {
        thing.scale.setScalar(0.64); // the top of the sign at head height
        sub.yaw = Math.atan2(toward.x, toward.z);
      }
      inner.add(thing);
      arriveAfter(thing);
      arriving[arriving.length - 1].then(() => fadeable(sub, thing));
      radius = 0.95;
    }
    sub.body = street.add({ id: ent.id, type, fixed: sub.fixed,
      reach: REACH[type] ?? REACH.other, look: () => ownYaw(sub) });
    subjects.push(sub);
    subOf.set(ent.id, sub);
    const planet = {
      object, body, get radius() { return radius * M; },
      // The head joint is at the base of the skull. Follow the pose, including
      // a leaning walker. Before the rig arrives use the stand-in's height.
      headPosition(out) {
        if (sub.head) { sub.head.getWorldPosition(out); out.y += 0.09 * M; }
        else {
          out.copy(ent.pos);
          out.y += inner.position.y;
          out.y += ((type === "person" || type === "user" ? 1.65 : TOP(type)) - ANCHOR(type)) * M;
        }
      },
      setRadius() {}, setColor() {}, setRim() {},
      setEmphasis(value, color = null) {
        sub.emphasis = value;
        const c = color ? (color.isColor ? color : new THREE.Color(color)) : (value > 0.9 ? AMBER : new THREE.Color(1, 1, 1));
        ring.material.color.copy(c).multiplyScalar(1.4);
        ring.material.opacity = Math.min(0.85, value * 0.9);
        ring.visible = ring.material.opacity > 0.001;
      },
      setDim() { shade(sub); },
      refigure() { if (sub.wear) { sub.wear(); } }, // another character was chosen for this person
      dispose() { object.traverse((o) => { if (o.isMesh && o.geometry && !o.isSkinnedMesh) { o.geometry.dispose(); } }); },
    };
    return planet;
  }


  /* the memory layer: lines, card decks, flipping (real-memory.js) ---- */
  // where a subject's own deck floats: beside a person's shoulder, over a pet or a thing
  const shoulderY = (type) => (type === "person" || type === "user" ? 1.52 : type === "pet" ? 0.85 : Math.min(2.2, TOP(type) * 0.72));
  const hides = env.twin ? env.twin.hides : () => false;
  // Use the visible pose, including a walking figure away from its home on the web.
  function subjectAt(x, y) {
    const { width, height } = stage.size();
    const ray = new THREE.Raycaster();
    ray.setFromCamera({ x: x * 2 / width - 1, y: 1 - y * 2 / height }, camera);
    let id = null;
    for (const s of subjects) {
      if (!s.object.visible || !s.inner.visible || !s.inner.parent.visible) { continue; }
      const figure = s.person || s.thing || s.plain;
      if (!figure?.visible) { continue; }
      // The hidden head surrounds the ray origin.
      if (s.eyes?.active) { continue; }
      const [hit] = ray.intersectObject(figure);
      if (hit && !hides(hit.point, s.ent.id)) {
        ray.far = hit.distance;
        id = s.ent.id;
      }
    }
    return id;
  }
  SUN_SIDE.value = env.twin ? 1 : 0; // a real sun rims people on its own side only
  const mem = createMemoryLayer({
    stage, post: env.post, hidden: hides, arrive: arriveAfter, M, chestY: CHEST * M, open, rehover, subject, bakeHidden, overlays: env.overlays, // light in the air: no bake, no mirror
    shoulder(k, out) { const sub = subjects.find((s) => s.ent.k === k); return out.copy(E[k].pos).setY(shoulderY(sub ? sub.type : "other") * M + (sub ? sub.inner.position.y : 0)); },
    phone: () => stage.size().width < 700,
  });
  let E = [];
  let userK = -1;
  let pickIds = [];
  let now = 0;
  function setLooks(info) {
    E = info.E; userK = info.userK;
    pickIds = forced || info.picks.filter((id) => E.some((ent) => ent.id === id));
    mem.setLooks(info);
  }

  /* per frame ---- */
  const tmpA = new THREE.Vector3(); const tmpB = new THREE.Vector3();
  // a real square is not level: everyone stands on the ground under their own feet (one is looked up a frame, again once
  // they have moved)
  const spot = new THREE.Vector3(); let asking = false;
  function stand(sub) {
    if (choice.site && !sub.body.homed) { return; }
    sub.inner.parent.getWorldPosition(spot);
    if (!asking && (!sub.stood || spot.distanceTo(sub.stood) > 0.2 * M)) {
      const y = env.twin.under(spot, sub.slope ??= { x: 0, z: 0 }); asking = true;
      if (choice.site && !sub.stood) {
        if (y == null) { noRoom(); return; }
        sub.inner.position.y = y * M;
        sub.inner.visible = true;
        sub.onGround?.();
        sub.onGround = null;
      }
      if (y !== undefined) { sub.stood = spot.clone(); sub.floor = (y || 0) * M; }
    }
    if (sub.stood) { settleFloor(sub, sub.floor + riseAt(sub, sub.stood), 0.3); }
  }
  function act(sub, name, once, fade = 0.8) {
    const a = sub.actions && sub.actions[name];
    if (!a || sub.cur === a) { return; }
    const from = sub.cur || sub.actions.idle;
    a.reset();
    a.setLoop(once ? THREE.LoopOnce : THREE.LoopRepeat, once ? 1 : Infinity);
    a.clampWhenFinished = true;
    a.enabled = true;
    a.play();
    if (from) { from.crossFadeTo(a, fade, false); }
    sub.cur = a;
    sub.until = once ? now + a.getClip().duration - 0.8 : Infinity;
  }
  // The gestures of the talk on legs that stand as they do otherwise: in the recording one
  // foot stands far ahead of the other.
  function sayStanding({ actions, mixer }) {
    const legs = t => /^Bip01(_Pelvis|_Spine|_[LR]_(Thigh|Calf|Foot|Toe\d*))?\./.test(t.name);
    const talk = actions.talk.getClip();
    return mixer.clipAction(new THREE.AnimationClip("say", talk.duration, [
      ...talk.tracks.filter(t => !legs(t)), ...actions.idle.getClip().tracks.filter(legs)]));
  }
  function backToIdle(sub) {
    const idle = sub.actions && sub.actions.idle;
    if (!idle || !sub.cur || sub.cur === idle) { sub.cur = null; return; }
    idle.reset(); idle.enabled = true; idle.setLoop(THREE.LoopRepeat, Infinity); idle.play();
    sub.cur.crossFadeTo(idle, 0.8, false);
    sub.cur = null;
    sub.next = now + 6 + sub.rand() * 10;
  }
  /* everyone's walking together (real-meet.js createStreet): the group of everyone picked, and who
     is out on the way there or home */
  const fountain = new THREE.Vector3();
  const living = (sub) => sub.type === "person" || sub.type === "user"
    || (sub.type === "pet" && !sub.fixed);
  const subOf = new Map();
  const greetings = createGreetings();
  let meetT = 0;           // the group's own clock: it stops with the shots
  let pace = 0;            // the walkers' time step (s), evened out
  let frozen = false;
  let lastReduced = false;
  // The eye is at the anchor. Spread the web in front of it, preserving
  // left/right order where possible. Reuse the same foothold on every frame.
  const homes = new Map();
  // Layout coordinates stay local to the web. Buildings and terrain stay in world space.
  const webOffset = new THREE.Vector3();
  let userYaw = null;
  let groundReady = false;
  if (choice.site) { start.then(() => { groundReady = !disposed && !env.twin.failed; }); }
  function noRoom() {
    groundReady = false;
    queueMicrotask(() => { if (!disposed) { TWIN.fallback(); } });
  }
  const right = new THREE.Vector3().crossVectors(UP, toward);
  const at = new THREE.Vector3();
  const across = (x, d) => at.copy(right).multiplyScalar(x).addScaledVector(toward, -d);
  function clear(x, d, radius) {
    const p = across(x, d);
    return env.twin.clear(p.x, p.z, radius);
  }
  function onSquare(sub, pos) {
    if (!groundReady) { return; }
    if (!homes.has(sub)) {
      const cap = choice.site.maxPlaza;
      const wide = Math.min(0.91, 0.50 * camera.aspect);
      const span = Math.max(1, reach);
      const spot = squareSpot({
        cap, wide, homes, clear,
        radius: living(sub) ? 0.4 : sub.body.reach,
        preferred: pos.dot(right) / span * wide,
        depth: Math.min(cap * 0.80, 9.6) - pos.dot(toward) / span * 2,
      });
      if (!spot) {
        // There is no room left on clear ground. Leave after this frame.
        noRoom();
        return;
      }
      homes.set(sub, spot);
    }
    const home = homes.get(sub);
    const p = across(home.x, home.d);
    pos.x = p.x * M; pos.z = p.z * M;
  }
  const street = (() => {
    if (choice.site) { return createStreet({ clear: env.twin.clear }); }
    if (env.twin) { return createStreet({ fixed: env.twin.season?.fixed }); }
    fountain.set(env.fountainAt.x, 0, env.fountainAt.y).applyAxisAngle(UP, site.rotation.y);
    return createStreet({ fixed: [{ x: fountain.x, z: fountain.z, r: FOUNTAIN + 0.3 }] });
  })();
  const group = () => street.members.map((b) => subOf.get(b.id));
  // the way it looks on its own spot: the user to the view, the others half to the user
  function ownYaw(sub) {
    if (sub.ent.k === userK && userYaw != null) { return userYaw; }
    if (sub.ent.k === userK || sub.type === "organization") { return Math.atan2(toward.x, toward.z); }
    const u = E[userK];
    if (u) { tmpA.copy(subOf.has(u.id) && subOf.get(u.id).body.homed ? subOf.get(u.id).home : u.pos); } else { tmpA.set(0, 0, 0); }
    tmpA.sub(sub.home).setY(0);
    if (tmpA.lengthSq() > 1e-6) { tmpA.normalize(); }
    tmpA.multiplyScalar(0.5).addScaledVector(toward, 0.62);
    return Math.atan2(tmpA.x, tmpA.z) + ((sub.h >>> 6) % 100 - 50) / 400;
  }
  // one who is out in its place in the world: its arcs, name and cards follow ent.pos
  function place(sub) {
    const at = street.spot(sub.body);
    sub.ent.pos.x = at.x * M; sub.ent.pos.z = at.z * M;
    sub.object.position.copy(sub.ent.pos);
  }
  // where one is drawn, for its feet (real-feet.js); none is held where motion is reduced
  function foothold({ object, inner, slope }, reduced) {
    return reduced ? null : {
      x: object.position.x / M, y: inner.position.y / M, z: object.position.z / M,
      yaw: inner.rotation.y, slope, surface: slope ? city?.floor : null,
    };
  }

  /* a pet spoken to: it lifts its head toward its partner and wags its tail (lazily otherwise) */
  const qA = new THREE.Quaternion(); const qP = new THREE.Quaternion(); const axis = new THREE.Vector3(); const side = new THREE.Vector3();
  function turnBone(bone, worldAxis, angle) {
    if (!bone || !bone.parent || Math.abs(angle) < 1e-5) { return; }
    bone.parent.getWorldQuaternion(qP);
    axis.copy(worldAxis).applyQuaternion(qP.invert());
    bone.quaternion.premultiply(qA.setFromAxisAngle(axis, angle));
  }
  function petPose(sub, reduced) {
    const b = sub.bones;
    side.set(1, 0, 0).applyQuaternion(sub.inner.getWorldQuaternion(qA));
    turnBone(b.neck, side, -0.2 * sub.react);
    turnBone(b.head, side, -0.18 * sub.react);
    if (reduced) { return; }
    const { legs } = sub.body.walk;
    if (b.legs && sub.body.out && legs.weight > 0.01) {
      const share = legs.weight;
      petLegs(legs.phase, legs.shares.reduce((sum, k, i) => sum + k * sub.swing[i], 0)).forEach(({ angle, lift }, i) => {
        turnBone(b.legs[i][0], side, -angle); turnBone(b.legs[i][1], side, (i < 2 ? -0.75 : 0.6) * lift * share);
      });
    }
    const w = Math.sin(sub.wag) * (0.08 + 0.4 * sub.react);
    b.tail.forEach((bone, i) => turnBone(bone, UP, w * (0.3 + 0.18 * i)));
  }

  // one step of the subjects' life: who meets whom, walking, turning, their clips, a pet's head, tail and legs
  function simulate(dt, reduced) {
    meetT += dt;
    // the walkers' step: the frames' mean, so a late frame never shows as a jump
    pace = pace > 0 && dt > 0 ? pace + (dt - pace) * 0.2 : dt;
    const out = new Set(subjects.filter((s) => s.body.out));
    for (const s of subjects) { s.body.present = s.ent.present && (living(s) || s.tie > 0); s.body.yaw = s.yaw; }
    street.pick(choice.site && !groundReady ? [] : pickIds, reduced);
    street.step(dt > 0 ? pace : 0, reduced);
    const speaker = greet(reduced);
    bringHome();
    for (const sub of subjects) {
      const { body } = sub;
      if (!sub.ent.present) { // gone from the moment: back on its spot
        if (out.has(sub)) { place(sub); }
        continue;
      }
      if (body.out || out.has(sub)) { place(sub); sub.yaw = body.yaw; } else {
        let dy = ownYaw(sub) - sub.yaw; dy = Math.atan2(Math.sin(dy), Math.cos(dy));
        sub.yaw += reduced ? dy : dy * (1 - Math.exp(-dt * 1.6));
      }
      if (env.twin && !sub.homing) { stand(sub); } else { onFloor(sub, env.twin ? 0.3 : 1); }
      live(sub, dt, reduced, speaker);
    }
  }
  // the town's own floor under its feet, wherever it walks
  function riseAt(sub, from) {
    if (!from || !sub.slope) { return 0; }
    const at = sub.object.position, x = at.x - from.x, z = at.z - from.z;
    if (Math.hypot(x, z) > 0.5 * M) { return 0; }
    return x * sub.slope.x + z * sub.slope.z;
  }
  // Follow the slope immediately. Ease only a change between two samples.
  function settleFloor(sub, target, share) {
    const y = sub.inner.position.y + riseAt(sub, sub.lastFloor);
    sub.inner.position.y = y + share * (target - y);
    if (sub.slope) { (sub.lastFloor ??= new THREE.Vector3()).copy(sub.object.position); }
  }
  function onFloor(sub, share = 1) {
    const at = sub.object.position;
    if (env.twin) { sub.slope ??= { x: 0, z: 0 }; }
    const shoe = sub.body?.guest === "with" ? sub.body.walk.shoe : undefined;
    settleFloor(sub, city.floor(at.x / M, at.z / M, sub.slope, shoe) * M, share);
  }
  // one subject's body for this frame, where it stands: its clips, a pet's head, tail and legs
  function live(sub, dt, reduced, speaker) {
    const { body, ent } = sub;
    const parted = parting?.me === sub ? parting.legs : null; // the user, just back from a walk
    parted?.step(reduced ? 1 : dt, body.gait, 0);
    sub.inner.rotation.y = sub.yaw;
    // clips: on its feet in the group, a wave or a talk when it is its turn, else idling; the walk lies over them
    if (sub.actions) {
      const a = sub.actions;
      if (body.out && (body.walk.moving || !body.place)) {
        if (sub.cur) { backToIdle(sub); }
      } else if (body.out) {
        if (sub.cur === a.wave && now <= sub.until) { /* still waving */ } else if (speaker === ent.id && !reduced) { act(sub, "talk", false); } else if (sub.cur && (!body.guest || sub.until === Infinity)) { backToIdle(sub); }
      }
      if (!body.out || ((body.guest !== "away" && body.guest !== "coming" && body.guest) && speaker !== ent.id && !body.walk.moving)) {
        if (sub.cur && now > sub.until) { backToIdle(sub); }
        if (!sub.cur && now > sub.next && !reduced) {
          const r = sub.rand();
          act(sub, !a.phone || r < 0.42 ? "look" : r < 0.78 ? "shift" : "phone", true);
        }
      }
    }
    if (!sub.inner.parent.visible) { return; }
    if (sub.bones) { for (const [bone, q] of sub.bones.rest) { bone.quaternion.copy(q); } }
    // clips: one who walks steps with its body, a far one on fewer frames (the crowd budget); the posture rig after the clip
    if (sub.mixer) { const near = body.out && !(sub.far && (solo || sub.homing)); const step = reduced ? 0 : near ? (dt > 0 ? pace : 0) : crowd.step(sub, dt); if (step > 0 || reduced) { sub.feet.step(step, parted || (body.out ? body.walk.legs : null), foothold(sub, reduced), floor); } }
    if (sub.bones) {
      const want = body.place && !body.walk.moving ? 1 : 0;
      sub.react += (want - sub.react) * (reduced ? 1 : 1 - Math.exp(-dt * 2.5));
      sub.wag += dt * Math.PI * 2 * (1.2 + 2.2 * sub.react);
      petPose(sub, reduced);
    }
    if (parted && !parted.weight) { parting = null; }
  }
  // what a frame shows on the body after its clips
  function dress(sub, elapsed, reduced) {
    if (!sub.inner.parent.visible) { return; }
    if (sub.contact && !sub.far) { sub.contact.update(); }
    if (sub.type === "pet" && !sub.fixed) {
      const at = foothold(sub);
      if (!inRoom(at)) { env.twin?.season?.paws(sub.trail ??= {}, at); }
    }
    if (sub.blink && !sub.far && !reduced) { sub.blink.update(elapsed); }
    if (sub.phone) { const a = sub.actions && sub.actions.phone; sub.phone.visible = Boolean(a && a.isRunning() && a.getEffectiveWeight() > 0.3); }
  }
  // the group's hellos, once they stand together (a voice: sound.js; a wave), then who talks
  function greet(reduced) {
    const list = street.members.map((b) => ({ id: b.id, type: b.type, here: Boolean(b.place) && b.out && !b.walk.moving && b.walk.off() < 0.3 }));
    for (const said of greetings.step(meetT, list)) {
      const sub = subOf.get(said.id);
      if (!reduced && sub.actions) { act(sub, "wave", true); }
      meet({ id: said.id, kind: sub.type, answer: said.answer });
    }
    return greetings.speaker(meetT, list);
  }
  // Only the user is steered during a walk; the others come along on the street. The web is
  // translated once, on exit.
  const lastWalk = walkMemory(user, placeId);
  let pendingWalk = lastWalk.read();
  let stopped = null;
  let solo = null;
  // Keep the clearance setting of the saved orbit separate from the eye pose.
  function streetView() { return Boolean(env.twin?.cable?.trip || solo?.streetView || solo?.me.eyes?.active); }
  let parting = null; // {me, legs}: the user's last stride easing out after a walk
  /* the picture as the camera has it: nobody in it is ever moved, shown or hidden */
  const frustum = new THREE.Frustum(); const sight = new THREE.Matrix4(); const ball = new THREE.Sphere();
  function look() {
    camera.updateMatrixWorld();
    frustum.setFromProjectionMatrix(sight.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse));
  }
  const inRoom = (p) => {
    if (!env.city || !p) { return false; }
    const q = env.city.local(p.x, p.z);
    return env.city.indoors(q.x, q.z);
  };
  function inPicture({ x, z }, radius = 1.2) {
    if (Boolean(shop?.inside) !== inRoom({ x, z })) { return false; }
    ball.center.set(x * M, (city.floor(x, z) + 0.9) * M, z * M); ball.radius = radius * M;
    return frustum.intersectsSphere(ball);
  }
  const drawn = (s) => s.inner.visible && (s.person ? s.person.visible : Boolean(s.plain));
  const gapOf = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);
  // A place outside the picture that can be walked from: on the side of `to`, some way off from the user.
  let ground = null; // the open ground round the user, looked at again when the user has moved on
  function entrance(user, to) {
    if (!ground || gapOf(ground, user) > 8 || ground.cells.length < 50) { ground = { x: user.x, z: user.z, cells: city.reach(user) }; }
    const side = Math.atan2(to.x - user.x, to.z - user.z);
    const others = subjects.filter((s) => living(s) && s.ent.present && s.object.visible).map((s) => street.spot(s.body));
    let best = null; let least = Infinity;
    for (const p of ground.cells) {
      const d = gapOf(p, user); const turn = Math.atan2(p.x - user.x, p.z - user.z) - side;
      const cost = 4 * Math.abs(Math.atan2(Math.sin(turn), Math.cos(turn))) + 2 * Math.max(0, ENTER[0] - d) + 0.7 * Math.max(0, d - ENTER[1]);
      if (cost >= least || d < 5 || inPicture(p) || city.onRoad(p.x, p.z, 0.8) || others.some((o) => gapOf(o, p) < 0.95)) { continue; }
      least = cost; best = p;
    }
    return best && { x: best.x, z: best.z, yaw: Math.atan2(user.x - best.x, user.z - best.z) };
  }
  function company(me) {
    const guests = subjects.filter((s) => s !== me && living(s) && s.ent.present);
    const people = guests.map(s => {
      const at = street.spot(s.body);
      return city.local(at.x, at.z);
    });
    const things = subjects.filter(s => !living(s) && s.ent.present).map(s => {
      const p = s.object.position;
      return { ...city.local(p.x / M, p.z / M), yaw: 0, w: s.body.reach, d: s.body.reach };
    });
    return { guests, people, things };
  }
  let surveyed = false;
  function warmSquare(me, people, things) {
    if (surveyed || !env.twin?.gridReady) { return; }
    surveyed = true;
    shop?.settle(); // (first: the streets are measured against its walls, and measured once)
    if (!env.twin.ground?.streets?.length) { return; }
    const p = me.object.position;
    const web = people ? { people, things } : company(me);
    env.warmVehicles();
    city.warm({ x: p.x / M, z: p.z / M }, web.people, web.things, mesh => env.arrivals.compile([mesh], env.post.sceneRT));
  }
  function canWalk() {
    if (pendingWalk || (env.twin && !env.twin.gridReady)) { return false; }
    const me = subOf.get("user");
    return Boolean(me?.ent.present && me.body.homed && me.inner.visible && me.person?.visible && me.gait);
  }
  // `face`: which way the user turns once out there.
  function beginWalk(face = null) {
    const me = subOf.get("user"); const reduced = stage.reducedMotion;
    const p = me.object.position;
    const walk = createFreeWalk(p.x / M, p.z / M, me.inner.rotation.y);
    env.twin?.palace?.reflect?.(me.inner, shop?.figures);
    walk.posture.scale = me.person.scale.x * 100;
    if (parting) { walk.legs = parting.legs; parting = null; } // off again before the last stride was over
    if (face !== null) { if (reduced) { walk.yaw = face; } else { walk.look = face; } }
    solo = { me, walk, people: [], waiting: [], held: null, y: me.inner.position.y, ring: me.ring.visible, t: 0, retry: 0 };
    const { guests, people, things } = company(me);
    warmSquare(me, people, things);
    if (city.bodies.changed && !reduced) {
      stage.canvas.animate({ opacity: [0, 1] }, { duration: 240, easing: "ease-out" });
    }
    city.prepare(walk, people, things);
    street.walls(createWalls(city.open, directions), city);
    backToIdle(me);
    me.ring.visible = false;
    ground = null; look();
    const { body } = me;
    street.visit(body);
    for (const s of subjects) { if (!living(s)) { s.body.present = false; } }
    for (const s of guests) {
      s.ring.visible = false; s.homing = false; s.body.present = true; s.body.yaw = s.yaw;
      if (!drawn(s)) { s.object.visible = false; } // it joins once it has loaded
      if (drawn(s) && (reduced || comesFromHere(s))) { join(s); }
      else { solo.waiting.push(s); }
    }
  }
  const comesFromHere = (s) => { const at = street.spot(s.body); return s.object.visible && (gapOf(at, solo.walk) <= FROM_HOME || inPicture(at)); };
  function join(s, at = null) {
    street.invite(s.body, at);
    if (at) { place(s); onFloor(s); s.yaw = at.yaw; }
    s.object.visible = true;
    if (!solo.people.some((o) => o.sub === s)) { solo.people.push({ x: 0, z: 0, kind: s.type, yaw: 0, w: 0.23, d: 0.23, sub: s }); }
  }
  // Whoever is hidden, too far off or without a way walks in from outside the picture, one a frame:
  // one who set out far away in the picture too, once nobody sees it any more.
  function usher() {
    const { waiting, walk, people, t } = solo;
    if (t < solo.retry) { return; }
    const streetAt = city.outside(walk);
    const along = street.companions();
    const asked = waiting.findIndex((s) => along.includes(s.body) && drawn(s));
    // (nobody else sets out while the user is in the shop)
    const i = asked >= 0 || shop?.inside || t < FADE_S + 0.1 ? asked : waiting.findIndex(drawn);
    if (i >= 0) {
      const s = waiting[i];
      const here = stage.reducedMotion || s.body.arrives || comesFromHere(s);
      const at = s.body.arrives || (here ? null : entrance(streetAt, street.spot(s.body)));
      if (here || at) { waiting.splice(i, 1); join(s, at); } else { solo.retry = t + 0.5; }
      return;
    }
    const lost = people.find(({ sub: { body } }) => body.guest !== "away" &&
      !inRoom(body.walk) && (body.walk.lost || (body.guest === "coming" &&
      Math.min(body.far, gapOf(body.walk, streetAt)) > OUT_OF_SIGHT)) &&
      !inPicture(street.spot(body)));
    if (!lost) { return; }
    const { guest, post } = lost.sub.body;
    const at = guest !== "waits" ? entrance(streetAt, street.spot(lost.sub.body))
      : inPicture(post) ? null : post;
    solo.retry = t + (at ? 0 : 0.5);
    if (at) { join(lost.sub, at); }
  }
  // One who finds no way home after a walk, or is still far off, is brought there once nobody sees it, one a frame.
  const stuck = (b) => b.out && !b.place && (b.walk.lost || b.shut > 8);
  function bringHome() {
    const away = solo ? [] : subjects.filter(({ ent, body: b }) => ent.present && (stuck(b) || (b.out && !b.place && gapOf(b.walk, b.home) > OUT_OF_SIGHT)));
    if (!away.length) { return; }
    look();
    const hidden = away.filter((s) => !inPicture(street.spot(s.body)));
    const s = hidden.find((o) => !inPicture(o.body.home)); // else it walks in
    if (s) { street.homeward(s.body, { ...s.body.home, yaw: ownYaw(s) }); } else if (hidden.length) {
      const at = stopped && entrance(stopped, hidden[0].body.home);
      if (at) { street.homeward(hidden[0].body, at); }
    }
  }
  function walkFeet(out) {
    const me = subOf.get("user");
    const w = solo?.walk;
    const offset = w ? (w.follow || 0) - (w.lift || 0) - w.posture.drop : 0;
    return out.copy(me.object.position).setY(me.inner.position.y + offset * M);
  }
  function saveWalk(view) {
    const pose = env.twin?.cable?.trip ? env.twin.cable.trip.safe()
      : shop?.inside ? shop.pavement() : solo?.trip
      ? { ...solo.walk, ...(city.landing(solo.held, solo.people) || solo.before) }
      : solo?.held?.kind === "seat" ? solo.before
      : solo ? city.beside(solo.walk, solo.people) : stopped;
    if (pose) { lastWalk.save(pose, view); }
  }
  const city = env.city;
  const shop = TWIN?.shop && city ? TWIN.shop.module.createShop({
    place: TWIN.shop, city, api: shopping, look: stage,
    world: {
      M, env, site, spec: TWIN.site,
      cast: { base: avatarBase, ready: clipsReady, clips, IDLES, CLIPS, contact: contactMats,
        steps: stepsOf, say: sayStanding },
      get visit() { return solo; },
      name: (id) => subject(id).name,
      // who fits what is made for a child, a dog or a grown-up
      wearer(id) {
        const s = subOf.get(id);
        if (s?.type === "pet") { return DOGS.includes(s.model) ? "dog" : null; }
        return s && living(s) ? AVATARS[s.avatar]?.child ? "child" : "adult" : null;
      },
      worn: (i) => subjects.some((s) => s.avatar === i), // by somebody who is here
      street,
      seen: (p) => inPicture(p),
      body: (id) => subOf.get(id)?.body,
      person: (id) => subOf.get(id)?.person || null,
      dimmed: (id) => Boolean(subOf.get(id)?.ent.muted),
      scarf(on) {
        scarfShown = Boolean(on);
        if (subOf.get("user")?.scarf) { subOf.get("user").scarf.visible = scarfShown; }
      },
      // everybody but the user who is in the memories shown now
      folk: () => subjects.filter((s) => living(s) && s.type !== "user" && s.ent.present).map(({ ent: { id } }) => ({
        id, name: subject(id).name, known: recall(id).length })),
    },
  }) : null;
  const driveReport = createDriveState();
  const floor = env.twin ? null : city?.floor; // the town has kerbs, a mapped place has slopes
  let tokens = 12, boost = 0;
  // Street budget per view: 10 pedestrian rigs, 9 moving shadows, far poses at 12 Hz and
  // far wheels at 15 Hz. Keep positions and collisions at every step.
  const pedestrians = [];
  let passing = null, opacity = 0, streetDt = 0;
  async function loadStreet(walkers, outfits) {
    await clipsReady;
    const map = await assets.texture("real-drivers.webp");
    const figures = await Promise.all(outfits.map(async ({ pick }) => {
      const { name, female } = ADULTS[pick], g = female ? 1 : 0;
      const source = await assets.model(`real-driver-${name}.glb`);
      const { gait, walks } = stepsOf(g, 0.01);
      return { pick, source, gait, idle: clips.get(IDLES[g][0]), walk: walks[0] };
    }));
    if (disposed || !map || figures.some(o => !o.source || !o.idle || !o.walk)) { return; }
    // Baking a whole crowd's strides in one turn holds up the first few steps.
    if (env.twin?.ground?.streets?.length) {
      for (const figure of figures) {
        figure.poses = await env.arrivals.work(() => streetPoses(figure));
        if (disposed) { return; }
      }
    }
    map.flipY = false;
    const batch = procession({ site, camera, map, shadow: contactMats.body, figures,
      walkers, crowd, near: NEAR });
    await bring(batch.group);
    if (disposed) { batch.dispose(); return; }
    passing = batch;
    for (const o of [...city.life.walkers, city.guest]) {
      if (o?.pick !== undefined && !o.batch) { batch.join(o); }
    }
    env.debug.passing = batch;
    site.add(batch.group);
    bakeHidden.push(batch.group);
  }
  // The final camera also covers a render without a simulation step. Leave room for the
  // next stride at the edge. A nearby shadow can fall into view from outside it.
  function onScreen(feet) {
    ball.center.copy(feet);
    ball.center.y += 0.9 * M;
    ball.radius = 2 * M;
    return frustum.intersectsSphere(ball);
  }
  // From a room nobody of the street is seen.
  function here(feet) {
    if (!shop?.inside) { return true; }
    const at = site.worldToLocal(tmpB.copy(feet));
    return city.indoors(at.x, at.z);
  }
  function drawFigures() {
    const shown = shop?.inside ? 0 : opacity;
    if (passing) { passing.draw(streetDt, city.ground, shown, stage.reducedMotion); }
    streetDt = 0;
    look();
    for (const s of subjects) {
      if (!s.object.visible || s.type === "user") { continue; }
      const feet = s.inner.getWorldPosition(tmpA);
      s.inner.parent.visible = here(feet) && (!s.person || s.casting || onScreen(feet));
    }
    for (const rig of pedestrians) {
      if (!rig.who) { rig.body.visible = false; continue; }
      const feet = tmpA.copy(rig.body.position).applyMatrix4(site.matrixWorld);
      rig.far = rig.body.visible && !rig.who.motion &&
        feet.distanceToSquared(camera.position) > (NEAR * M) ** 2;
      rig.body.visible = here(feet) && seatedWell(rig) && (Boolean(rig.who.motion) || onScreen(feet));
      if (!rig.far) { rig.acc = 0; }
    }
  }
  // Whoever sits in a car stands nowhere else, also before the figure has taken the seat.
  const seatedWell = (rig) => !rig.who.away && (!rig.who.seat || rig.sits === rig.who);
  const offFigures = stage.onRender(drawFigures);
  env.debug.drawFigures = drawFigures;
  const streetLimit = stage.compact ? 4 : 10;
  let loadingPeople = false;
  function loadPeople() {
    if (!city?.life || loadingPeople) { return; }
    loadingPeople = true;
    const walkers = city.life.walkers.slice().sort((a, b) => a.far - b.far);
    if (!walkers.length) { return; }
    const neighbours = [solo.me, ...solo.people.map(o => o.sub)]
      .filter(s => s.avatar !== undefined).map(s => {
        const { pick, slot } = wardrobe.place(s.ent.id);
        const distance = s.object.position.distanceTo(solo.me.object.position) / M;
        return { pick, slot, distance };
      });
    const outfits = streetOutfits(neighbours, walkers.length, walkers.length);
    dressWalkers(walkers, outfits);
    loadStreet(walkers, outfits).catch(e => console.warn("real skin: distant walkers", e.message));
  }

  // Keep the same face throughout a crossing. Only a nearby walker needs the full skeleton.
  const loading = new Set(), missing = new Set();
  function fillStreet(wanted, free) {
    for (const who of wanted) {
      if (!free) { break; }
      const { pick, dye } = who;
      const rig = pedestrians.find(r => r.pick === pick && !r.who);
      if (!rig) {
        if (loading.has(pick) || missing.has(pick)) { continue; }
        loading.add(pick);
        const outfit = { pick, top: { value: dye[0] }, legs: { value: dye[1] } };
        loadWalker(outfit).catch(() => null).then(ready => {
          loading.delete(pick);
          if (!ready) { missing.add(pick); }
        });
        continue;
      }
      free--;
      rig.who = who; rig.sits = null;
      who.rig = rig;
      rig.body.visible = true;
      rig.far = false; rig.acc = 0;
      [rig.outfit.top.value, rig.outfit.legs.value] = dye;
      rig.person.scale.setScalar(who.heightScale * 0.01);
      rig.gait = stepsOf(ADULTS[pick].female ? 1 : 0, rig.person.scale.z).gait;
      rig.body.rotation.y = who.facing ?? who.yaw;
      rig.legs.rest(); rig.went = who.distance;
      rig.legs.phase = (rig.went - who.footfall) / rig.gait.strides[0].length % 1;
      if (who.moving && !stage.reducedMotion) {
        rig.legs.shares = rig.gait.shares(who.speed);
        rig.legs.weight = rig.legs.shares.reduce((sum, v) => sum + v, 0);
      }
      // A driver changes places with the street's own copy at once.
      rig.shown = who.seat ? 1 : 0; rig.gone = false;
      for (const m of rig.skins) { m.opacity = rig.shown; }
      rig.shadow.scale.setScalar(rig.shown || 0.01);
    }
  }

  async function loadWalker(outfit) {
    const { pick } = outfit;
    const [base] = await Promise.all([avatarBase(pick), clipsReady]);
    if (!base || disposed) { return; }
    const g = ADULTS[pick].female ? 1 : 0;
    const idle = clips.get(IDLES[g][0]);
    const scale = 0.01;
    const legs = stepsOf(g, scale);
    if (!idle || !legs.gait) { return; }
    const body = new FigureGroup();
    body.visible = false;
    const person = SkeletonUtils.clone(base);
    dressPerson(person, outfit);
    person.scale.setScalar(scale);
    body.add(person);
    const skins = [];
    person.traverse(o => {
      if (!o.isMesh) { return; }
      o.castShadow = false;
      for (const m of Array.isArray(o.material) ? o.material : [o.material]) {
        m.alphaHash = !m.alphaTest; // it can fade
        skins.push(keep(m));
      }
    });
    await bring(person);
    if (disposed) { return; }
    const mixer = new THREE.AnimationMixer(person);
    const rest = mixer.clipAction(idle).play();
    rest.time = pick * 0.65;
    const shadow = new THREE.Mesh(new THREE.PlaneGeometry(0.83, 0.8), contactMats.body);
    shadow.rotation.x = -Math.PI / 2;
    shadow.position.y = 0.012;
    body.add(shadow);
    const rig = {
      body, person, pick, outfit, mixer, actions: { idle: rest }, ...legs,
      legs: createLegs(), went: 0, who: null, skins, shadow, shown: 0, gone: false,
    };
    rig.tread = (foot) => env.twin?.season?.tread(foot);
    rig.feet = createFeet(rig);
    site.add(body);
    bakeHidden.push(body);
    pedestrians.push(rig);
    return rig;
  }
  // A distant figure keeps walking through the change to or from detailed feet.
  function fadeRigs(dt) {
    streetDt += dt;
    opacity = Math.min(1, Math.max(0, opacity + (solo && passing ? dt : -dt) / FADE_S));
    for (const rig of pedestrians) {
      if (!rig.who || (!rig.gone && rig.shown === 1)) { continue; }
      rig.shown = Math.min(1, Math.max(0, rig.shown + (rig.gone ? -dt : dt) / FADE_S));
      for (const m of rig.skins) { m.opacity = rig.shown; }
      rig.shadow.scale.setScalar(Math.max(0.01, rig.shown));
      if (rig.gone && !rig.shown) {
        rig.body.visible = false;
        rig.who.shown = Boolean(passing && solo);
        if (rig.who.stride) {
          rig.who.footfall = rig.who.distance - rig.legs.phase * rig.who.stride;
          rig.who.facing = rig.body.rotation.y;
        }
        rig.who.rig = null;
        rig.who = null;
      }
    }
  }
  // The clothes the street's cars show on their driver (real-seat.js loadDrivers).
  function driverOf(who) {
    if (who.pick === undefined && who.look !== undefined) {
      dressWalker(who, who.look % ADULTS.length, Math.floor(who.look / ADULTS.length));
      passing?.join(who);
    }
    return who;
  }
  let checkStreet = 0;
  function streetFrame(dt) {
    const { walk, held, people } = solo;
    const elapsed = stage.reducedMotion ? 0 : dt;
    const onFoot = solo.trip && !solo.trip.aboard;
    const nearby = city.updateLife(walk, people, onFoot ? null : held, elapsed, !env.twin?.cable?.trip,
      solo.trip?.clearance);
    if (!loadingPeople) { loadPeople(); }
    if (!solo.trodden && city.life && env.twin?.season) {
      solo.trodden = true;
      for (const o of nearby) { if (o.moving && o.far < 45) { env.twin.season.past(o, city.ground); } }
    }
    if (city.bodies.changed && !areaMap.overview && (checkStreet -= dt) <= 0) {
      checkStreet = 1;
      look();
      city.restoreDistant(walk, inPicture);
    }
    const wanted = new Set();
    if (city.guest) { wanted.add(driverOf(city.guest)); }
    for (const who of city.trips?.figures ?? []) { wanted.add(driverOf(who)); } // (real-trips.js)
    if (city.bodies.count) {
      for (const o of nearby) { if (o.motion) { wanted.add(o); } }
    }
    if (held?.kind === "visitor") { wanted.add(held); }
    const detail = stage.quality.name === "low" ? 12 : stage.quality.name === "medium" ? 17 : 23;
    const reach = detail * (camera.userData.walkDetail ?? 1);
    for (const o of nearby) {
      if (wanted.size >= streetLimit) { break; }
      if (passing && o.batch && o.far > reach + (o.rig ? 3 : 0)) { continue; }
      wanted.add(driverOf(o));
    }
    let free = streetLimit;
    for (const rig of pedestrians) {
      if (rig.who) { rig.gone = !wanted.delete(rig.who); free--; }
    }
    fillStreet(wanted, free);
    for (const rig of pedestrians) {
      if (!rig.who) { continue; }
      const { who, body, legs } = rig; const { position, rotation } = body;
      rig.sitter?.stand();
      who.shown = true;
      if (env.twin) { rig.slope ??= { x: 0, z: 0 }; }
      position.set(who.x, city.ground(who.x, who.z, rig.slope), who.z);
      const u = who.motion;
      if (who.seat) { rotation.y = who.yaw; }
      rig.shadow.visible = !who.seat || who.seat.t < 0.45;
      const heading = u ? u.heading : who.yaw;
      const diff = Math.atan2(Math.sin(heading - rotation.y), Math.cos(heading - rotation.y));
      const most = WHIRL * dt;
      rotation.y += stage.reducedMotion ? diff : Math.min(most, Math.max(-most, diff * (1 - Math.exp(-dt * 9))));
      if (stage.reducedMotion || u) { legs.rest(); }
      else { legs.step(elapsed, rig.gait, who.distance - rig.went); }
      rig.went = who.distance;
      if (who.seat?.bike) { // also out of the picture: not shown before it sits (seatedWell)
        const { bike, t } = who.seat;
        rig.sitter?.ride(city.bikeFrame(bike), bike, t < 1 ? who.seat : null);
        rig.sits = who;
        env.twin?.season?.cycle(bike);
        continue;
      }
      if (!body.visible && !u) { continue; }
      const step = u ? elapsed : crowd.step(rig, elapsed);
      if (elapsed && !step) { continue; }
      const at = { x: position.x, y: position.y, z: position.z, yaw: rotation.y,
        slope: rig.slope, surface: rig.slope ? city.ground : null };
      rig.person.position.y = u ? Math.max(0, u.y - position.y) : 0;
      rig.shadow.scale.y = rig.shadow.scale.x * (u?.grounded ? 1.9 : 1);
      rig.feet.step(step, legs, u || who.seat || stage.reducedMotion ? null : at,
        rig.slope ? null : city.ground, u);
    }
    if (passing) { for (const o of city.life.walkers) { o.shown = true; } }
    const staff = shop?.staff;
    street.passing([...nearby.filter(o => o.shown).map(o => city.world(o.x, o.z)), ...(staff ? [staff] : [])]);
    fadeRigs(dt);
  }
  function clearStreet() {
    city?.hideLife();
    if (city?.life) { for (const o of city.life.walkers) { o.shown = false; } }
    for (const rig of pedestrians) { rig.gone = true; }
    street.passing([]);
  }
  function options(goal) {
    if (!city) { return null; }
    const { walk, people, held } = solo;
    const cable = env.twin?.cable?.trip;
    const info = city.navigation(walk, cable ? null : goal, people, Boolean(solo.trip), Boolean(held));
    const pose = walk.posture;
    let obj = held || actionOnFoot(info.action);
    const along = street.companions(); const near = obj?.sub?.body;
    // Who walks along is always near: it is offered once both stand.
    if (obj !== held && near?.guest === "with" && (walk.moving || near.walk.moving)) { obj = null; }
    return { busy: solo.trip?.busy, blocked: solo.trip?.blocked || solo.blocked > 0,
      stance: pose.want, low: pose.active, noRoom: pose.blocked, stuck: solo.trip?.stuck,
      arrived: info.arrived, tip: obj?.tip, metres: info.metres, edge: !cable && info.edge, toward: cable?.toward,
      bearing: info.bearing, kind: obj?.kind, wayOut: info.destination?.kind === "shopOut",
      name: obj?.sub ? subject(obj.sub.ent.id).name : obj?.label?.() || "", words: solo.trip?.words,
      says: shop?.says ?? null, along: held?.sub ? along.includes(held.sub.body) : null, mates: along.map((b) => subject(b.id).name),
      held: Boolean(held), tokens, boost: Math.ceil(boost), speed: Math.round(Math.abs(held?.speed || 0) * 3.6) };
  }
  // What the area map (real-map.js) shows: the place, and in world metres who stands and walks on it.
  // `out` is filled again on each call.
  const areaMap = city && {
    overview: false,
    get personal() { return city.personal; },
    get bicycle() { return city.bicycle; },
    get life() { return city.life; },
    place: placeId, names: TWIN?.site.names, plan: city.plan, angle: city.angle,
    get course() { return shop?.inside ? NOWHERE : city.course; }, // the map shows streets only
    get goals() { return city.goals; },
    heading: (yaw) => (solo ? city.outside({ x: solo.walk.x, z: solo.walk.z, yaw }).yaw : yaw),
    read(out) {
      const { walk, people, held } = solo;
      out.x = walk.x; out.z = walk.z;
      out.yaw = solo.me.eyes?.active ? Math.atan2(stage.controls.target.x - camera.position.x,
        stage.controls.target.z - camera.position.z) : walk.yaw;
      out.driving = held?.kind === "car";
      out.cycling = held?.kind === "bike";
      out.count = people.length;
      people.forEach(({ sub }, i) => {
        const dot = out.people[i] ??= {};
        if (dot.sub !== sub) { Object.assign(dot, subject(sub.ent.id), { sub, id: sub.ent.id, pet: sub.type === "pet" }); }
        dot.x = sub.object.position.x / M;
        dot.z = sub.object.position.z / M;
      });
      if (shop?.inside) { shop.onMap(out); }
    },
  };
  // The user's own figure at the wheel, where the car's fleet has it sit just before every picture
  // (real-cars.js)
  const rider = {
    get saddle() { return solo.me.sitter?.saddle; },
    sit(frame, seat, turn) {
      solo?.me.sitter?.sit(frame, seat, turn, stage.reducedMotion ? 0 : now,
        solo.trip?.transfer);
      if (solo && !solo.me.aboard) { solo.me.contact?.update(); }
    },
    // The full figure of a driver who is asked for the car (real-handover.js).
    host(who) {
      const { rig, pick } = who;
      if (!rig) { return missing.has(pick) ? false : null; }
      const { female, crown } = ADULTS[pick], clip = clips.get(SEATED[female ? 1 : 0]);
      if (!clip) { return false; }
      rig.sitter ??= createSitter(rig.person, clip, crown);
      return { saddle: rig.sitter.saddle, sit(frame, seat, turn) {
        if (who.rig === rig && who.seat) {
          rig.sits = who;
          rig.sitter.sit(frame, seat, turn, stage.reducedMotion ? 0 : now, who.seat);
        }
      } };
    },
  };
  if (city) { city.host = rider.host; }
  // the user turns to whom it speaks to
  function face(o) {
    const { walk } = solo; const p = city.world(o.x, o.z); const yaw = Math.atan2(p.x - walk.x, p.z - walk.z);
    if (stage.reducedMotion) { walk.yaw = yaw; } else { walk.look = yaw; }
  }
  function posture(kind, on) { // whether it could be asked for now
    if (!solo || solo.held || solo.mount || solo.walk.air) { return false; }
    solo.walk.posture.toggle(kind, on);
    return true;
  }
  function actionOnFoot(obj) {
    const { walk } = solo;
    if (walk.air) { return null; }
    if (obj?.kind === "car" || obj?.kind === "bike") { return walk.support ? null : obj; }
    if (walk.posture.active) return null;
    const local = env.twin?.palace?.action();
    if (local?.kind === "keysPlay" && (obj?.kind === "seat" || obj?.sub?.body.guest === "with")) return local;
    return obj ?? local;
  }
  function board(obj) {
    const { walk, people } = solo;
    solo.trip = takeVehicle(city, obj, walk, people, rider, stage.reducedMotion);
    if (solo.trip) { solo.held = obj; } else { solo.blocked = 1.6; }
  }
  function interact(ending = false) {
    if (!city) { return; }
    const { walk, people, held, me } = solo;
    solo.blocked = 0;
    if (env.twin?.cable?.trip) {
      env.twin.cable.leave(ending);
      solo.held = null;
      return;
    }
    if (solo.trip) {
      if (ending) { solo.trip.end(solo.before); }
      else { solo.trip.use(stage.reducedMotion); }
      if (solo.trip.done) { solo.held = solo.trip = null; }
      return;
    }
    if (held) {
      if (held.kind === "seat") {
        walk.put(solo.before.x, solo.before.z, solo.before.yaw);
      } else if (held.sub) { backToIdle(held.sub); }
      solo.held = null;
      if (!ending) { held.after?.(); } // the shop's question is answered
      return;
    }
    if (solo.mount) { return; }
    const obj = actionOnFoot(city.nearby(walk, people).action);
    if (!obj) { return; }
    const { kind } = obj;
    if (kind === "cable") {
      const cable = env.twin.cable;
      cable.board(obj.station, walk, city, street, stage.reducedMotion);
      if (!cable.trip) { return "transfer"; }
      solo.held = obj;
      return;
    }
    if (kind === "coffee") {
      if (tokens < 3 || boost > 0) { return; }
      tokens -= 3;
      boost = 60;
      return;
    }
    if (obj.use) { // a use of its own (real-shop.js): the card it answers with holds the user there
      const card = obj.use();
      if (card?.seat) {
        solo.before = { x: walk.x, z: walk.z, yaw: walk.yaw };
        const p = card.seat(M);
        solo.held = { kind: "seat", height: p.y, hands: p.hands };
        walk.put(p.x, p.z, p.yaw);
      } else if (card) { solo.held = obj; face(obj); }
      return card;
    }
    const prior = city.beside(walk, people);
    solo.before = { x: prior.x, z: prior.z, yaw: walk.yaw };
    if (kind === "car" || kind === "bike") {
      if (walk.posture.active) {
        walk.posture.want = 0;
        solo.mount = obj;
      } else { board(obj); }
      return;
    }
    solo.held = obj;
    if (kind === "seat") {
      const p = city.world(obj.x, obj.z);
      walk.put(p.x, p.z, obj.yaw + city.angle);
    } else {
      if (kind === "visitor") {
        face(obj);
        return [];
      }
      if (obj.sub) {
        street.halt(obj.sub.body);
        face(obj);
        if (!stage.reducedMotion) { act(obj.sub, "talk", false); }
        meet({ id: obj.sub.ent.id, kind: obj.sub.type, answer: true });
      }
      const memories = recall(obj.sub?.ent.id);
      return kind === "clock" ? memories : memories.slice().reverse();
    }
  }
  // The one the user speaks to comes along from here on, or that is all for now.
  function accompany(on) {
    const body = solo?.held?.sub?.body;
    if (body && on) { street.accompany(body); } else if (body && !shop?.part(body)) { street.part(body); }
  }
  // Somebody as the cars know them, in the town's own axes.
  function afoot(s) {
    const { out, walk, home } = s.body; const v = out && walk.walking ? walk.v : 0; const at = out ? walk : home;
    const go = city.local(Math.sin(walk.yaw) * v, Math.cos(walk.yaw) * v);
    return { ...city.local(at.x, at.z), vx: go.x, vz: go.z, who: s.body };
  }
  const folk = () => subjects.filter((s) => living(s) && s.ent.present && s.object.visible).map(afoot);
  // Everybody else's frame during a walk: they come to where the user is now.
  const eye = { x: 0, z: 0, r: 0.8 };
  function neighbours(dt, elapsed, forward) {
    const { me, people, walk, held } = solo; const { body } = me; const reduced = stage.reducedMotion;
    const { x, z } = body.home;
    if (dt > 0) {
      solo.t += dt; pace = pace > 0 ? pace + (dt - pace) * 0.2 : dt;
      const vx = (walk.x - x) / dt; const vz = (walk.z - z) / dt;
      const v = Math.hypot(vx, vz); // set down elsewhere is no speed
      body.drift = v > 0.1 && v < 60 ? { x: vx, z: vz } : null;
    }
    body.home.x = walk.x; body.home.z = walk.z;
    body.wide = solo.trip?.aboard ? (held.kind === "bike" ? 1.02 : 2.9)
      : walk.posture.prone ? walk.posture.reach + 0.32 : 0;
    const { trip } = solo;
    const push = trip?.aboard && !trip.busy ? Math.sign(forward) : 0;
    if (push) { // the ground it is about to take
      const bike = held.kind === "bike"; const far = push * (bike ? 3 : 6);
      body.sweep = { ...city.world(held.x + Math.cos(held.yaw) * far, held.z - Math.sin(held.yaw) * far), w: bike ? 0.85 : 1.65 };
    } else { body.sweep = null; }
    eye.x = camera.position.x / M; eye.z = camera.position.z / M;
    body.rides = Boolean(solo.trip || env.twin?.cable?.trip);
    for (const b of street.companions()) { b.present = subOf.get(b.id).ent.present; }
    body.toward = me.eyes?.active ? walk.yaw + Math.PI
      : Math.atan2(eye.x - walk.x, eye.z - walk.z);
    body.eye = gapOf(eye, walk) < 8 && camera.position.y / M < 3 + me.inner.position.y / M ? eye : null;
    look();
    usher();
    street.talkTo(held?.sub?.body ?? null);
    street.step(dt > 0 ? pace : 0, reduced);
    for (const o of people) {
      const s = o.sub;
      place(s); s.yaw = s.body.yaw;
      onFloor(s, env.twin && !s.body.placed ? 0.3 : 1); s.body.placed = false;
      live(s, dt, reduced, held?.sub === s || s.body.talks ? s.ent.id : null);
      const rider = env.twin?.cable?.trip?.guest(s.body);
      if (rider) {
        s.object.position.x = rider.x * M; s.object.position.z = rider.z * M;
        s.inner.position.y = (rider.y + 0.07) * M; s.inner.rotation.y = rider.yaw;
        s.contact?.meshes.forEach(o => { o.visible = false; });
        s.onLift = true;
      } else {
        if (s.onLift) {
          s.contact?.meshes.forEach(o => { o.visible = true; });
          onFloor(s); s.onLift = false;
        }
        dress(s, elapsed, reduced);
      }
      Object.assign(o, afoot(s));
    }
  }
  // The memory layer lets go of whoever is out, and takes them back once they have (almost) arrived.
  // A thing waits until nobody stands where it goes, nor comes by there on the way home.
  function ties(dt) {
    let any = false;
    city?.furnish?.(dt);
    for (const s of subjects) {
      if (s.homing && (!s.body.out || s.body.place || stuck(s.body) || gapOf(street.spot(s.body), s.body.home) < 1.2)) { s.homing = false; }
      const crowded = !solo && s.tie < 1 && !living(s) && subjects.some((o) => o.body.out && o.body.walk.comes(s.body.home, s.body.reach + 0.5, o.body.home));
      const want = solo || s.homing || crowded ? 0 : 1; const was = s.tie;
      s.tie = want > was ? Math.min(1, was + dt / FADE_S) : Math.max(0, was - (want < was ? dt / FADE_S : 0));
      if (s.tie > 0) { any = true; }
      if (living(s) || (s.tie === was && s.tie === 1)) { continue; }
      if (s.skins) { for (const { m, opacity } of s.skins) { m.opacity = opacity * s.tie; } }
      s.object.visible = s.ent.present && s.tie > 0;
    }
    if (solo && !any) { mem.setVisible(false); }
  }
  function freeFrame(dt, elapsed, across, forward, yaw, brisk, jump = false, braking = false, reading = false) {
    if (dt) { now = elapsed; }
    const { me, walk, people, mount } = solo;
    const depth = walk.posture.depth;
    me.eyes?.release();
    me.eyes?.veil(true);
    me.sitter?.stand();
    if (stage.reducedMotion && city.bodies.count) { city.bodies.settle(); }
    boost = Math.max(0, boost - dt);
    if (solo.blocked > 0) { solo.blocked -= dt; }
    const cable = env.twin?.cable;
    if (cable?.trip) {
      if (stage.reducedMotion) { cable.leave(false); }
      else { cable.carry(dt, me.gait); }
      if (!cable.trip) { solo.held = null; }
    } else if (solo.trip) {
      solo.trip.step(dt, me.gait, across, forward, brisk, stage.reducedMotion);
      if (solo.trip.done) { solo.held = solo.trip = null; }
    } else if (solo.held?.kind !== "seat") {
      const wait = (solo.held && !reading) || mount;
      const push = wait ? { across: 0, forward: 0 }
        : { across, forward, view: yaw, run: brisk, coffee: boost > 0, strafe: me.eyes?.active };
      city.stepWalk(walk, dt, me.gait, push, people, jump && !wait, stage.reducedMotion);
      { // where the user wants to go and does not get on
        const { across: x, forward: y, view: turned } = push;
        const c = Math.cos(turned), s = Math.sin(turned);
        me.body.push = walk.v < 0.6 && (x || y) ? Math.atan2(x * c - y * s, -x * s - y * c) : null;
      }
      // A blocked rise never books a later ride.
      if (mount && (!walk.posture.active || walk.posture.blocked)) {
        solo.mount = null;
        if (!walk.posture.active && city.nearby(walk, people).action === mount) { board(mount); }
      }
    }
    // a word with the driver of a car
    if (Boolean(solo.trip?.talks) !== Boolean(solo.asks)) {
      solo.asks = !solo.asks;
      if (!solo.asks) { backToIdle(me); }
      else if (!stage.reducedMotion && me.actions?.talk) {
        me.actions.say ??= sayStanding(me);
        act(me, "say", false, 0.25);
      }
    }
    if (cable) { camera.userData.carried = Boolean(cable.trip); }
    streetFrame(dt);
    shop?.frame(dt, walk);
    me.object.position.x = walk.x * M;
    me.object.position.z = walk.z * M;
    me.inner.rotation.y = walk.yaw;
    if (cable?.trip) { me.inner.position.y = (cable.trip.position.y + 0.07) * M; }
    else if (!walk.lift) { onFloor(me); }
    else { me.inner.position.y = (city.floor(walk.x, walk.z) + (walk.lift || 0)) * M; }
    neighbours(dt, elapsed, forward);
    ties(dt);
    const { held, trip } = solo;
    const sits = trip?.aboard || held?.kind === "seat";
    const flying = walk.air && !walk.air.planted;
    const at = foothold(me, cable?.trip || sits || flying || (stage.reducedMotion && !walk.posture.depth));
    if (at && walk.support) { at.slope = at.surface = null; }
    me.feet.step(stage.reducedMotion ? 0 : dt, walk.legs, at,
      walk.support || cable?.trip ? null : floor, walk.air, walk);
    if (trip?.aboard && held.kind === "car" && me.eyes?.active) {
      held.body?.seatDriver(dt);
    } else if (trip?.aboard && held.kind === "bike") {
      me.sitter?.ride(city.bikeFrame(held), held, trip.transfer);
      env.twin?.season?.cycle(held);
    } else if (held?.kind === "seat") {
      me.inner.updateWorldMatrix(true, false);
      const top = (held.height ?? 0.44) - me.inner.position.y / M;
      me.sitter?.sit(me.inner.matrixWorld, { top, hands: held.hands }, 0, stage.reducedMotion ? 0 : elapsed);
    }
    // one in a car neither touches the street nor throws a shadow on it; one whose recording of sitting
    // did not come would stand through the roof or the bench, so there it is not drawn
    me.aboard = Boolean(trip?.aboard && held.kind === "car" && (trip.transfer?.t ?? 1) > 0.56);
    me.object.visible = !(cable?.trip && me.eyes?.active) && (Boolean(me.sitter) || !sits);
    me.contact?.meshes.forEach((o) => { o.visible = !me.aboard && !flying && !cable?.trip; });
    me.contact?.update(walk.posture.prone);
    if (me.phone) { me.phone.visible = false; }
    if (!stage.reducedMotion) { me.blink?.update(elapsed); }
    if (!dt) { return; }
    if (!frozen && city) {
      const kind = trip && (held?.kind === "car" || held?.kind === "bike") ? held.kind : "";
      const spd = kind ? (held.speed || 0) : 0;
      driveReport.kind = kind;
      driveReport.design = kind === "car" ? held.design : "";
      driveReport.aboard = Boolean(trip?.aboard);
      driveReport.boarding = Boolean(trip?.busy && !trip?.leaving);
      driveReport.leaving = Boolean(trip?.leaving);
      driveReport.running = Boolean(trip?.running);
      driveReport.door = trip ? trip.door : 0;
      driveReport.speed = spd;
      driveReport.pedal = kind && !trip.busy ? forward : 0;
      driveReport.brake = kind && (braking || trip.leaving || forward * spd < -0.4) ? 1 : 0;
      driveReport.steer = kind && !trip.busy ? across : 0;
      driveReport.fast = Boolean(brisk);
      driveReport.impact = kind === "car"
        ? Math.max(held.hit || 0, held.impact && held.impact.age <= dt + 1e-5 ? Math.abs(held.impact.speed) : 0) : 0;
      if (kind === "car") { held.hit = 0; }
      driveReport.inside = Boolean(me.eyes?.active);
      driveReport.snow = Boolean(env.twin?.season);
      driveReport.dt = dt;
      const fx = stage.controls.target.x - camera.position.x;
      const fz = stage.controls.target.z - camera.position.z;
      driveReport.othersCount = city.nearestCars(
        walk.x, walk.z, fx, fz, held,
        driveReport.othersDist, driveReport.othersPan, driveReport.othersSpeed, undefined, driveReport.othersBike,
      );
      if (cable) { driveReport.soundscape = cable.listen; }
      driveFrame(driveReport);
    } else if (frozen) {
      driveQuiet();
    }
    crowd.update(subjects, dt);
    // A change of stance or a landing moves the shadow even with both feet planted.
    const riding = trip && (!trip.aboard || held.speed);
    const posing = depth !== walk.posture.depth || walk.landing;
    const moving = cable?.trip || (!me.aboard && (walk.moving || walk.air || riding || posing)) ||
      people.some(({ sub }) => sub.casting && sub.body.walk.moving);
    env.frame(dt, stage.reducedMotion ? 0 : elapsed, stage.reducedMotion, Boolean(moving),
      streetView());
  }
  // The saved position is absolute in ground metres. Only the difference from
  // the current home is applied, both on page load and after each walk.
  let placeHome = null;
  function setHome(sub, pos) {
    const b = sub.body;
    if (placeHome) {
      const p = sub.type === "user" ? stopped : placeHome(b, pos.x / M, pos.z / M, living(sub) ? 0.4 : b.reach);
      pos.x = p.x * M; pos.z = p.z * M;
    }
    sub.home.copy(pos);
    b.home = { x: pos.x / M, z: pos.z / M };
    b.homed = true;
  }
  // Whoever is in `walking` keeps its present place and goes to its new home on foot; nobody else is in
  // the picture. With `seen` nobody appears in it either: one whose home is there walks in.
  function moveWeb(me, { x, z, yaw }, walking = [], seen = false) {
    const shift = new THREE.Vector3(x * M - me.home.x, 0, z * M - me.home.z);
    webOffset.add(shift);
    street.rebase(shift.x / M, shift.z / M, walking.map((s) => s.body));
    stopped = { x, z, yaw };
    placeHome = city.footholds(stopped);
    me.inner.rotation.y = me.yaw = userYaw = yaw;
    for (const s of subjects) {
      if (s.body.homed) {
        setHome(s, s.ent.pos.copy(s.layout).add(webOffset));
        s.stood = null;
        s.lastFloor = null;
        if (walking.includes(s)) { place(s); s.homing = true; continue; }
        s.object.position.copy(s.home);
        if (s !== me) { onFloor(s); }
        const at = seen && living(s) && s !== me && s.ent.present && drawn(s) && inPicture(s.body.home) ? entrance(stopped, s.body.home) : null;
        if (at) { street.homeward(s.body, at); place(s); onFloor(s); s.homing = true; s.yaw = at.yaw; }
      }
      s.object.visible = s.ent.present && (living(s) || s.tie > 0);
    }
    return shift;
  }
  function restoreWalk() {
    const me = subOf.get("user");
    if (!pendingWalk || !me?.body.homed || (env.twin && !env.twin.gridReady)) { return null; }
    if (!env.twin && !city.ready && !city.failed && !city.walkable(pendingWalk.x, pendingWalk.z)) { return null; }
    const pose = pendingWalk;
    pendingWalk = null;
    shop?.frame(0);
    city.returnInside(pose);
    if (!city.walkable(pose.x, pose.z, true)) {
      // Parked cars reset on reload. Step beside one if it returned over
      // the saved position, instead of discarding the entire street visit.
      const car = city.nearby(pose, []).action;
      const safe = (car?.kind === "car" || car?.kind === "bike") && city.landing(car);
      if (!safe) { return null; }
      Object.assign(pose, safe);
    }
    const y = me.inner.position.y;
    if (!env.twin) { me.inner.position.y = city.floor(pose.x, pose.z) * M; }
    else {
      const floor = env.twin.under(tmpA.set(pose.x * M, 0, pose.z * M));
      if (floor == null) { return null; }
      me.inner.position.y = floor * M;
    }
    street.walls(createWalls(city.open, directions), city);
    return { pose, shift: moveWeb(me, pose).setY(me.inner.position.y - y) };
  }
  function standClear() {
    const { me, walk } = solo;
    solo.mount = null;
    if (env.twin?.cable?.trip) { interact(true); }
    if (walk.air || walk.support || walk.posture.active) {
      const safe = city.beside(walk, solo.people);
      walk.put(safe.x, safe.z);
      me.inner.position.y = city.floor(walk.x, walk.z) * M;
    }
  }
  function endWalk() {
    driveQuiet();
    shop?.leave?.();
    env.twin?.palace?.leave?.();
    const { me, walk, y, ring } = solo;
    me.eyes?.veil(false);
    standClear();
    clearStreet();
    look();
    // Everybody in sight starts from where they stand.
    const walking = stage.reducedMotion ? [] : subjects.filter((s) => { const at = street.spot(s.body); return s !== me && living(s) && s.ent.present && s.object.visible && drawn(s) && (gapOf(at, walk) < OUT_OF_SIGHT || inPicture(at)); });
    for (const s of walking) { street.homeward(s.body); }
    ground = null;
    const shift = moveWeb(me, walk, walking, !stage.reducedMotion);
    me.ring.visible = ring;
    parting = { me, legs: walk.legs };
    mem.setVisible(true);
    solo = null;
    // Only the camera needs the elevation change. Each subject finds its own ground.
    return shift.setY(me.inner.position.y - y);
  }

  // the cars between walks: whoever waits for them asks in the same steps
  function traffic(dt) {
    if (!city.ready || (env.twin && !city.bodies.count)) { return; }
    const p = stage.controls.target;
    city.updateLife({ x: p.x / M, z: p.z / M }, folk(), null, dt, false);
  }
  function frame(dt, elapsed, { reduced }) {
    now = elapsed;
    asking = false;
    env.frame(dt, reduced ? 0 : elapsed, reduced,
      subjects.some((s) => s.casting && s.body.out && s.body.walk.moving));
    if (!surveyed && env.twin?.gridReady && canWalk()) { warmSquare(subOf.get("user")); }
    traffic(reduced || frozen ? 0 : dt);
    crowd.update(subjects, dt); // shadows from the nearest people, a slower step far away
    // people
    lastReduced = reduced;
    simulate(frozen ? 0 : dt, reduced);
    for (const sub of subjects) {
      if (!sub.ent.present) { continue; }
      dress(sub, elapsed, reduced);
    }
    fadeRigs(dt);
    ties(dt);
    shop?.frame(dt);
  }
  function placeMemories(dt, flat) {
    models.frame(); // their labels over them, once the camera has moved
    mem.frame(dt, { reduced: lastReduced, flat, talkers: pickIds.length > 1 ? pickIds : [], together: group().filter((s) => s.body.place && living(s) && !(s.body.out && s.body.walk.moving)).map((s) => s.ent.k), here: (k) => subOf.get(E[k].id)?.tie ?? 1 });
  }

  // a new memory: its card slides onto its deck, and its people glance at their phones
  function birth(mm) {
    mem.birth(mm);
    for (const k of mm.anchors) {
      const sub = subjects.find((x) => x.ent.k === k);
      if (sub && sub.actions && !sub.body.out && (!sub.cur || sub.cur !== sub.actions.phone)) { act(sub, "phone", true); }
    }
  }

  /* probes for the still shots (no effect on the scene unless called) */
  const pq = {};
  function probe() {
    const rect = renderer.domElement.getBoundingClientRect();
    const walking = solo ? { x: solo.walk.x, z: solo.walk.z, moving: solo.walk.moving } : null;
    const out = { walking, decks: solo ? [] : mem.probe(), subjects: [], ox: rect.left, oy: rect.top, cam: camera.position.toArray(), target: stage.controls.target.toArray(), maxDistance: stage.controls.maxDistance };
    for (const sub of subjects) {
      if (!sub.ent.present) { continue; }
      if (solo && sub !== solo.me) { continue; }
      stage.project(sub.object.position, pq);
      out.subjects.push({ id: sub.ent.id, k: sub.ent.k, type: sub.type, x: pq.x, y: pq.y, w: sub.object.position.toArray(), loaded: Boolean(sub.person), off: +(Math.hypot(sub.ent.pos.x - sub.home.x, sub.ent.pos.z - sub.home.z) / M).toFixed(2), moving: walking ? walking.moving : sub.body.out && sub.body.walk.moving, yaw: +sub.inner.rotation.y.toFixed(2), react: +sub.react.toFixed(2), bones: Boolean(sub.bones), clip: sub.cur ? sub.cur.getClip().name : "" });
    }
    return out;
  }
  // camera moves for the shots: a slow software renderer advances a glide by a tenth of a second a
  // frame, so the shots finish every glide and fly-to at once instead of waiting it out
  let hooks = {};
  function settle() { if (hooks.settle) { hooks.settle(); } }
  // a camera at `from` (world units) looking at `to`: the shot holds it while the stage is not flying
  function shotCamera(from, to) {
    settle();
    stage.setIdleDrift(false);
    stage.controls.target.set(to[0], to[1], to[2]);
    camera.position.set(from[0], from[1], from[2]);
    camera.up.set(0, 1, 0);
    camera.lookAt(stage.controls.target);
    stage.controls.update();
  }
  // run the subjects (walking, turning, clips; and the memory layer, unless `layer` is false) on by
  // `sec` seconds in small steps: the shots freeze the scene and step it so
  function advance(sec, layer = true) {
    const n = Math.max(1, Math.ceil(sec * 30));
    for (let i = 0; i < n; i++) {
      now += frozen ? sec / n : 0;
      traffic(sec / n);
      simulate(sec / n, lastReduced);
    }
    subjects.forEach((s) => { if (s.contact) { s.contact.update(); } });
    subjects.forEach((s) => { if (s.phone) { const a = s.actions && s.actions.phone; s.phone.visible = Boolean(a && a.isRunning() && a.getEffectiveWeight() > 0.3); } });
    if (layer) { mem.advance(sec); }
  }
  // two subjects talk as two picks do (turned to each other, their deck flipping through)
  let forced = null;
  function talk(idA, idB) { forced = idA && idB ? [idA, idB] : null; pickIds = forced || []; }
  function actOn(id, name) { const sub = subjects.find((s) => s.ent.id === id); if (sub) { act(sub, name, true); } return Boolean(sub && sub.actions); }
  // every character, both dogs, a sparrow and the procedural subjects in a row on the quay
  async function lineup() {
    const row = new THREE.Group();
    const loads = [];
    const items = [{ kind: "group" }, { kind: "organization" }, { kind: "project" },
      { kind: "bird" }, ...AVATARS.map((a, i) => ({ kind: "avatar", i })),
      ...DOGS.map((p, i) => ({ kind: "pet", i })), { kind: "place" },
      { kind: "event" }, { kind: "other" }];
    const gap = (it) => (it.kind === "avatar" || it.kind === "pet" || it.kind === "bird" ? 0.9 : 2.4);
    const total = items.reduce((a, it) => a + gap(it), 0);
    let x = -total / 2 + gap(items[0]) / 2;
    const mixers = [];
    for (const it of items) {
      const holder = new THREE.Group();
      holder.position.set(x, 0, 0);
      x += (gap(it) + gap(items[Math.min(items.length - 1, items.indexOf(it) + 1)])) / 2;
      row.add(holder);
      if (it.kind === "avatar") {
        loads.push(Promise.all([avatarBase(it.i), clipsReady]).then(([base]) => {
          if (!base) { return; }
          const p = SkeletonUtils.clone(base); dressPerson(p); p.scale.setScalar(0.01); holder.add(p);
          const motion = motions(base, it.i);
          const list = IDLES[AVATARS[it.i].female ? 1 : 0];
          const clip = motion ? motion.clip(motion.rest)
            : clips.get(list[(it.i * 3 + 1) % list.length]);
          if (clip) {
            const mx = new THREE.AnimationMixer(p);
            mx.clipAction(clip).play();
            mx.setTime(1.7 + 2.3 * it.i);
            mixers.push([mx, motion ? null : postureRig(p, hash("lineup" + it.i))]);
          }
          if (it.i === USER_AVATAR) { holder.userData.user = true; }
        }));
      } else if (it.kind === "pet") {
        loads.push(petBase(DOGS[it.i]).then((base) => {
          if (!base) { return; }
          const p = SkeletonUtils.clone(base); dressAnimal(p);
          const bb = animalBox(p); const tall = Math.max(1e-3, bb.max.y - bb.min.y);
          p.scale.setScalar(DOGS[it.i].height * 1.25 / tall);
          p.position.y = -bb.min.y * p.scale.y; p.rotation.y = 0.9; holder.add(p);
        }));
      } else if (it.kind === "bird") {
        loads.push(petBase(BIRD).then((base) => {
          if (!base) { return; }
          const p = SkeletonUtils.clone(base); dressAnimal(p);
          const bb = animalBox(p); const tall = Math.max(1e-3, bb.max.y - bb.min.y);
          p.scale.setScalar(0.2 / tall); p.position.y = 0.95 - bb.min.y * p.scale.y; p.rotation.y = 0.6; holder.add(p);
          holder.add(env.box(0.36, 0.95, 0.36, stone, 0, 0.475, 0));
        }));
      } else {
        const thing = env.makeThing(it.kind, 7);
        thing.rotation.y = 0.35;
        holder.add(thing);
      }
    }
    await Promise.all(loads);
    const ox = -(plazaR + 50); // along the quay past the park, opposite a block (not a crossing)
    row.position.set(ox, 0, env.quayZ + 3.0);
    site.add(row);
    stage.onFrame(() => { mixers.forEach(([mx, post]) => { mx.update(0); post?.apply(); }); });
    const c = new THREE.Vector3(ox + 0.8, 1.0, env.quayZ + 3.0); site.localToWorld(c);
    const eye = new THREE.Vector3(ox + 0.8, 1.4, env.quayZ + 3.0 + 10.5); site.localToWorld(eye);
    env.lineupLight(c); // its shadows fall on the row
    return { to: [c.x, c.y, c.z], from: [eye.x, eye.y, eye.z], n: items.length };
  }

  let disposed = false;
  function dispose() {
    disposed = true;
    scarfShown = true;
    driveQuiet();
    if (env.twin?.cable) { env.twin.cable.leave(true); delete camera.userData.carried; }
    offGraphics?.();
    offFigures();
    shop?.dispose();
    city?.dispose();
    passing?.dispose();
    for (const rig of pedestrians) {
      rig.mixer.stopAllAction();
      rig.person.traverse(o => o.skeleton?.dispose());
    }
    models.dispose();
    env.dispose();
    subjects.forEach(removeScarf);
    scene.remove(root);
    mem.dispose();
    root.traverse((o) => { if (o.isMesh && o.geometry) { o.geometry.dispose(); } });
    disposables.forEach((x) => x && x.dispose && x.dispose());
  }

  // a readiness probe for the still shots: every character, clip and the sky loaded
  // the default view's distance: the layout's own framing, pushed back until nobody stands nearer
  // than NEAR_VIEW metres to the camera (a near figure filled the frame and hid the plaza)
  function frameDistance(target, dir, d0, fov) {
    const cam = new THREE.Vector3();
    let d = d0;
    // A long row, or a portrait frame: keep both ends in the picture.
    const half = camera.aspect * Math.tan(THREE.MathUtils.degToRad(fov) / 2) * 0.9;
    for (const p of kiosks.values()) {
      d = Math.max(d, p.dot(dir) + (Math.abs(p.dot(rightDir)) + 1.2 * M) / half);
    }
    for (let i = 0; i < 30; i++) {
      cam.copy(target).addScaledVector(dir, d);
      let near = Infinity;
      for (const s of subjects) { if (s.ent.present) { const at = s.body.homed ? s.home : s.ent.pos; near = Math.min(near, Math.hypot(at.x - cam.x, at.z - cam.z)); } }
      if (near >= NEAR_VIEW * M) { break; }
      d *= 1.05;
    }
    env.twin?.season?.opening(d, target.y, fov);
    return d;
  }

  const ready = Promise.all([clipsReady, env.ready]).then(() => Promise.all(arriving)).then(() => new Promise((r) => setTimeout(r, 400)));
  return {
    firstPerson(on) {
      solo.me.eyes.active = on;
      if (!on) { solo.me.eyes.release(); }
      solo.me.eyes.veil(true);
    },
    walkEyes(out, pitch) { return solo.me.eyes.place(out, solo, pitch); },
    get recovering() { return Boolean(solo.held?.recover || solo.walk.air?.recovery); },
    get cable() { return env.twin?.cable?.trip; },
    get seated() { return solo.trip?.aboard || solo.held?.kind === "seat"; },
    get facing() { return solo.walk.yaw; },
    get boarding() { return solo.trip?.busy; },
    get talking() { return Boolean(solo.held?.sub) || solo.held?.kind === "visitor"; },
    get low() { return Boolean(solo?.walk.posture.active); },
    get inCar() {
      const trip = solo?.trip;
      return Boolean(solo?.held?.kind === "car" && trip?.aboard && (trip.transfer?.t ?? 1) > 0.55);
    },
    get onBike() { return solo?.held?.kind === "bike" && solo.trip.aboard; },
    get drivingYaw() { return solo?.trip?.heading ?? null; },
    // the same for a camera behind the user
    get behindYaw() { return solo?.trip?.view ?? null; },
    sight(offset, mode) {
      const { walk, me, people } = solo;
      // The street owns close views. Keep the overview guard for distant orbits.
      if (mode === "walk") { solo.streetView = this.low || offset.length() <= STREET_VIEW * M; }
      const view = mode && solo.streetView && {
        y: stage.controls.target.y / M, dy: offset.y / M, ground: me.inner.position.y / M,
        people, bend: walk.posture.crouch, anticipate: mode === "walk",
      };
      return city.sight(walk.x, walk.z, offset.x / M, offset.z / M, view);
    },
    leafy(offset) { return city.leafy(solo.walk.x + offset.x / M, solo.walk.z + offset.z / M); },
    get fading() { return subjects.some((s) => s.tie > 0); }, // the memories are still to be seen at the start of a walk
    bringVehicle(facing, bike) {
      if (!solo || solo.held || solo.trip || solo.mount || solo.walk.posture.active) { return; }
      return city?.bringVehicle(solo.walk, solo.people, facing, stage.reducedMotion, bike);
    },
    get indoors() { return Boolean(shop?.inside); },
    get doorYaw() { return shop.pavement().yaw; }, // which way one comes out of the room
    goOut: () => Boolean(shop?.leave()), takeView: () => shop?.takeView() ?? env.twin?.palace?.takeView?.() ?? null,
    get beside() { return shop?.inside ? shop.beside : env.twin?.palace?.beside ?? null; },
    get impact() { return driveReport.impact; },
    // A tap may select a distant friend, but only the current action can run here.
    walkHit(x, y) {
      const obj = actionOnFoot(city.nearby(solo.walk, solo.people).action);
      const id = subjectAt(x, y);
      if (id) {
        if (obj?.sub?.ent.id === id) { return { use: true }; }
        return this.walking(id) ? { id, name: subject(id).name } : null;
      }
      if (!obj || obj.sub) { return null; }
      const at = city.world(obj.x, obj.z);
      const p = new THREE.Vector3(at.x, city.floor(at.x, at.z) + 0.8, at.z).multiplyScalar(M).project(camera);
      const { width, height } = stage.size();
      const gap = Math.hypot((p.x + 1) * width / 2 - x, (1 - p.y) * height / 2 - y);
      return p.z <= 1 && gap <= Math.max(28, height * 0.14) ? { use: true } : null;
    },
    options, interact, accompany, posture, standClear, areaMap, subjectAt, canWalk, beginWalk, walkFeet,
    saveWalk, restoreWalk, freeFrame, endWalk, quietDrive: driveQuiet, webOffset,
    pause(on) { if (solo) { solo.paused = Boolean(on); } },
    walking(id) { return solo?.people.some(o => o.sub.ent.id === id) ||
      solo?.waiting.some(s => s.ent.id === id); },
    get resuming() { return Boolean(pendingWalk); },
    get anchored() { return Boolean(stopped); },
    groundReady: start,
    M, chestY: (env.twin?.season?.aim ?? CHEST) * M, placeMemories, plazaR,
    get minView() { return (shop?.inside ? 1.2 : MIN_VIEW) * M; }, // a room has less space
    anchorY(ent) { return ANCHOR(ent.id === "user" ? "user" : ent.e.type) * M; },
    hides, // a place the monument stands before (a real place only)
    labelLiftOf(ent) {
      const type = ent.id === "user" ? "user" : ent.e.type;
      const top = AVATARS[subOf.get(ent.id)?.avatar]?.child ? 1.68 : TOP(type);
      return (top - ANCHOR(type)) * M;
    },
    env, // for the still shots' timing probes only
    holdFrame() { stage.stop(); stage.render(); }, // the still shots: one finished frame, the loop paused while it is captured
    resumeFrames() { stage.start(); },
    setQuality: stage.setQuality, // only reachable through the debug probe
    models, // the place's 3D models: click(x, y) after the subjects and cards, close(), probe()
    makeSubject, setLooks, frame, frameDistance, birth, dispose, ready, probe, shotCamera, settle, actOn, advance, talk, lineup,
    pickCard: mem.pickCard, hoverCard: mem.hoverCard, cardPoint: mem.cardPoint, flip: mem.flip,
    freeze(on) { frozen = Boolean(on); if (frozen) { driveQuiet(); } mem.freeze(on); },
    // web.js places a subject at its spot; one that is out stands off it
    walkOffset(ent, pos) {
      const kiosk = kiosks.get(ent.id);
      if (kiosk) { pos.x = kiosk.x; pos.z = kiosk.z; }
      const sub = subOf.get(ent.id);
      if (!sub) { pos.add(webOffset); return; }
      const b = sub.body;
      if (choice.site) {
        onSquare(sub, pos);
        if (!groundReady) { return; }
      }
      // Keep the original layout separate from corrections at each stop.
      sub.layout ??= new THREE.Vector3();
      sub.layout.copy(pos);
      setHome(sub, pos.add(webOffset));
      if (b.out) { pos.x = b.walk.x * M; pos.z = b.walk.z * M; }
    },
    hooks(h) { hooks = h || {}; },
    loaded() {
      // A local figure outside the current time slice has no foothold yet.
      return subjects.every((s) => !living(s) || (choice.site && !s.ent.present)
        || Boolean(s.person && s.person.visible && s.inner.visible));
    },
    stats() { const info = renderer.info.render; return { calls: info.calls, triangles: info.triangles, env: env.stats(), shadowCasters: subjects.filter((s) => s.casting).length, farAnimated: subjects.filter((s) => s.far).length, subjects: subjects.length, people: subjects.filter((s) => s.person).length, ...mem.stats(), models: models.stats(), M, plazaR, ...(env.twin ? { twin: env.twin.stats() } : {}) }; },
  };
}
