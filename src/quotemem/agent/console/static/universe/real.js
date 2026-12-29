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
   beside this module as real-*.fbx, .glb, .webp, .hdr and real-avatars.json; a missing file leaves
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
   moved, shown or hidden while the camera sees it. opts.words(id): a woman (true) or a man (false) where the user said so;
   opts.figure(id, n): the character to draw, n being this look's own choice (figures.js). opts.open(id)
   opens a memory (a tap on a deck), opts.rehover() refreshes the hover after a flip, opts.subject(id) →
   {name, hue} names a card's subjects in their identity hues. */

import * as THREE from "./three.js";
import * as SkeletonUtils from "./three-skeleton-utils.js";
import { createAssets, createEnvironment, hash } from "./real-env.js";
import { createVegetation } from "./real-veg.js";
import { dressPerson, addScarf, dressAnimal, animalBox, createWardrobe, createCrowd, blinkRig, postureRig, personContact, contactMaterial, SUN_SIDE } from "./real-people.js";
import { createMemoryLayer } from "./real-memory.js";
export { createRoam } from "./real-roam.js";
import { createSitter, SEATED } from "./real-seat.js";
import { directions } from "./real-life.js";
import { walkMemory } from "./real-roam.js";
import { createLegs, evenStride, gaitOf, petLegs, strideOf } from "./real-gait.js";
import { createFeet, takeStride } from "./real-feet.js";
import { WHIRL, createFreeWalk, createWalls } from "./real-walk.js";
import { createStreet, createGreetings, squareSpot } from "./real-meet.js";
// the easter egg at the farthest zoom (real-egg.js): handed to web.js with the world
export { createEgg } from "./real-egg.js";
import { choosePlace, placeMenu, waterfront } from "./real-places.js";
import { createPlaceModels, placeFrame } from "./real-models.js";
import { placeModels, placeModelGlb } from "./data.js";

// Only a ready choice (or a developer address) needs the real place renderer.
async function twinModule(TWIN_ASKED) {
  return TWIN_ASKED ? await import("./real-twin.js") : null;
}
const initial = await choosePlace();
const unavailable = new Set();
let builtIn = null;
try {
  const module = await twinModule(Boolean(initial.search));
  const twin = module?.twinOf(initial.search);
  if (twin) { builtIn = { ...twin, module }; }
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
export { createTierChooser, canvasRatio } from "./real-budget.js";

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

// (figures.js FIGURES.real says the same of each, in this order)
const AVATARS = Object.freeze([
  { name: "Female_Adult_01", female: true },
  { name: "Female_Adult_11", female: true },
  { name: "Female_Adult_14", female: true },
  { name: "Male_Adult_03", female: false },
  { name: "Male_Adult_12", female: false },
  { name: "Male_Adult_17", female: false },
]);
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
export function createRealWorld(stage, { choice = initial, positions = [], people = [], toward = new THREE.Vector3(0, 0, 1), open = () => {}, rehover = () => {}, recall = () => [], subject = () => ({}), meet = () => {}, words = () => undefined, figure = (id, n) => n, closeCard = () => {}, user = null } = {}) {
  const TWIN = choice === initial ? builtIn : choice.twin;
  const { scene, renderer, camera } = stage;
  const assets = createAssets();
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
  const wardrobe = createWardrobe(people, { avatars: AVATARS, userAvatar: USER_AVATAR, words, figure, hash });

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
    stage, assets, site, M, plazaR, awayDir, rightDir, flat, keep, disposed: () => disposed, bakeHidden,
    figures: AVATARS, vegetation: createVegetation, // the plants grown in code (real-veg.js), for the place's trees and lawn
    twin: TWIN ? { ...TWIN, create: TWIN.module.createTwinPlace,
      onFailure: () => { if (!disposed) { TWIN.fallback?.(); } },
    } : null, // a real place instead of the procedural one
  });
  if (env.twin) {
    env.twin.credits(renderer.domElement.parentElement);
    env.twin.guard(stage);
    env.twin.ready.then(() => {
      if (!disposed && !choice.site && env.twin.failed) { waterfront("fallback"); }
    });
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
  const crowd = createCrowd(camera, M, env.twin ? 160 : Infinity); // the twin's shadow cascades reach no farther

  /* subjects ---- */
  const subjects = [];
  const clips = new Map();
  const strides = new Map(); // a clip of GAITS → how far it carries the body, and where its stride begins
  const clipsReady = assets.ready.then(async () => {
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
  function stepsOf(g, scale) {
    const walks = GAITS[g].filter((n) => strides.get(n));
    return { walks: walks.map((n) => clips.get(n)), steps: [], gait: walks.length ? gaitOf(walks.map((n) => strideOf(strides.get(n), scale))) : null };
  }
  const avatarBase = (i) => assets.ready.then(() => assets.fbx(`real-avatar-${AVATARS[i].name}.fbx`));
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
    const { inner } = sub; sub.plain = true;
    const m = new THREE.Mesh(new THREE.CapsuleGeometry(radius, height, 4, 10), new THREE.MeshStandardMaterial({ color, roughness: 0.8 }));
    if (lying) { m.rotation.z = Math.PI / 2; }
    m.position.y = y; m.castShadow = true; inner.add(m);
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
  }
  // The scarf, unlike the avatar meshes and their maps, belongs to this rig alone.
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
    const body = new THREE.Group();
    body.position.y = -ANCHOR(type) * M;
    object.add(body);
    const inner = new THREE.Group();
    inner.scale.setScalar(M);
    body.add(inner);
    if (type === "person" || type === "user" || type === "pet") { bakeHidden.push(inner); }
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
          if (!base) { if (!sub.person) { standIn(sub, 0.2, 1.2, 0.82, 0x8c8278); } return; }
          undress(sub);
          sub.female = AVATARS[pick].female;
          const p = SkeletonUtils.clone(base);
          dressPerson(p, outfit);
          if (type === "user") { sub.scarf = addScarf(p); }
          p.scale.setScalar(0.01 * (0.93 + ((h >>> 5) % 15) / 100)); // heights vary by about six per cent either way
          inner.add(p);
          arrive(p);
          sub.person = p;
          sub.mixer = new THREE.AnimationMixer(p);
          const g = sub.female ? 1 : 0;
          sub.actions = {};
          for (const key in CLIPS) {
            const clip = clips.get(CLIPS[key][g]);
            if (clip) { sub.actions[key] = sub.mixer.clipAction(clip); }
          }
          Object.assign(sub, stepsOf(g, p.scale.z));
          if (sub.gait) { sub.body.gait = sub.gait; }
          { // this person's own idle (the user keeps a calm one)
            const list = IDLES[g]; const name = type === "user" ? list[0] : list[(h >>> 9) % list.length];
            const clip = clips.get(name) || clips.get(list[0]);
            if (clip) { sub.actions.idle = sub.mixer.clipAction(clip); }
          }
          sub.posture = postureRig(p, h); sub.feet = createFeet(sub);
          if (type === "user" && clips.has(SEATED[g])) { sub.sitter = createSitter(p, clips.get(SEATED[g])); }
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
          sub.blink = blinkRig(p, h); // eyelids close now and then, at this person's own rhythm
          // a phone in the right hand, shown only while the person looks at it
          p.traverse((o) => { if (o.isBone && /r(ight)?[ _]?hand$/i.test(o.name) && !sub.hand) { sub.hand = o; } });
          if (sub.hand) {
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
            sub.body.gait = gaitOf([stride]); sub.swing = stride.length / (4 * high);
          }
        }
      }
      wear(pet);
      sub.wear = () => wear(figure(ent.id, h % DOGS.length));
      radius = 0.45;
    } else {
      const thing = env.makeThing(type, h);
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
      setDim(value) { sub.dim = value; },
      refigure() { if (sub.wear) { sub.wear(); } }, // another character was chosen for this person
      dispose() { object.traverse((o) => { if (o.isMesh && o.geometry && !o.isSkinnedMesh) { o.geometry.dispose(); } }); },
    };
    return planet;
  }


  /* the memory layer: lines, card decks, flipping (real-memory.js) ---- */
  // where a subject's own deck floats: beside a person's shoulder, over a pet or a thing
  const shoulderY = (type) => (type === "person" || type === "user" ? 1.52 : type === "pet" ? 0.85 : Math.min(2.2, TOP(type) * 0.72));
  const hides = env.twin ? env.twin.hides : () => false;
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
  function act(sub, name, once) {
    const a = sub.actions && sub.actions[name];
    if (!a || sub.cur === a) { return; }
    const from = sub.cur || sub.actions.idle;
    a.reset();
    a.setLoop(once ? THREE.LoopOnce : THREE.LoopRepeat, once ? 1 : Infinity);
    a.clampWhenFinished = true;
    a.enabled = true;
    a.play();
    if (from) { from.crossFadeTo(a, 0.8, false); }
    sub.cur = a;
    sub.until = once ? now + a.getClip().duration - 0.8 : Infinity;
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
    if (env.twin) { return createStreet(); } // only the waterfront plaza has a fountain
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
      petLegs(legs.phase, sub.swing * share).forEach(({ angle, lift }, i) => {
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
    settleFloor(sub, city.floor(at.x / M, at.z / M, sub.slope) * M, share);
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
        if (sub.cur === a.wave && now <= sub.until) { /* still waving */ } else if (speaker === ent.id && !reduced) { act(sub, "talk", false); } else if (sub.cur) { backToIdle(sub); }
      } else {
        if (sub.cur && now > sub.until) { backToIdle(sub); }
        if (!sub.cur && now > sub.next && !reduced) {
          const r = sub.rand();
          act(sub, r < 0.42 ? "look" : r < 0.78 ? "shift" : "phone", true);
        }
      }
    }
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
    if (sub.contact && !sub.far) { sub.contact.update(); }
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
  let parting = null; // {me, legs}: the user's last stride easing out after a walk
  /* the picture as the camera has it: nobody in it is ever moved, shown or hidden */
  const frustum = new THREE.Frustum(); const sight = new THREE.Matrix4(); const ball = new THREE.Sphere();
  function look() {
    camera.updateMatrixWorld();
    frustum.setFromProjectionMatrix(sight.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse));
  }
  function inPicture({ x, z }, radius = 1.2) {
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
    if (parting) { walk.legs = parting.legs; parting = null; } // off again before the last stride was over
    if (face !== null) { if (reduced) { walk.yaw = face; } else { walk.look = face; } }
    solo = { me, walk, people: [], waiting: [], held: null, y: me.inner.position.y, ring: me.ring.visible, t: 0, retry: 0 };
    const guests = subjects.filter((s) => s !== me && living(s) && s.ent.present);
    const things = subjects.filter(s => !living(s) && s.ent.present).map(s => {
      const p = s.object.position;
      return { ...city.local(p.x / M, p.z / M), yaw: 0, w: s.body.reach, d: s.body.reach };
    });
    if (city.bodies.changed && !reduced) {
      stage.canvas.animate({ opacity: [0, 1] }, { duration: 240, easing: "ease-out" });
    }
    city.prepare(walk, guests.map(s => {
      const at = street.spot(s.body);
      return city.local(at.x, at.z);
    }), things);
    street.walls(createWalls(city.open, directions), city);
    loadPeople();
    backToIdle(me);
    me.ring.visible = false;
    ground = null; look();
    const { body } = me;
    street.visit(body);
    for (const s of subjects) { if (!living(s)) { s.body.present = false; } }
    // They set off one after the other, always in the same order.
    guests.sort((a, b) => a.h - b.h || (a.ent.id < b.ent.id ? -1 : 1)).forEach((s, i) => {
      s.ring.visible = false; s.homing = false; s.body.present = true; s.body.yaw = s.yaw;
      const after = reduced ? 0 : 2 * i / Math.max(6, guests.length);
      if (!drawn(s)) { s.object.visible = false; } // it joins once it has loaded
      if (drawn(s) && (reduced || comesFromHere(s))) { join(s, { after }); }
      else { solo.waiting.push({ s, at: Math.max(after, FADE_S + 0.1) }); }
    });
  }
  const comesFromHere = (s) => { const at = street.spot(s.body); return s.object.visible && (gapOf(at, solo.walk) <= FROM_HOME || inPicture(at)); };
  function join(s, how) {
    street.invite(s.body, how);
    if (how.at) { place(s); onFloor(s); s.yaw = how.at.yaw; }
    s.object.visible = true;
    if (!solo.people.some((o) => o.sub === s)) { solo.people.push({ x: 0, z: 0, kind: s.type === "person" ? "person" : null, yaw: 0, w: 0.23, d: 0.23, sub: s }); }
  }
  // Whoever is hidden, too far off or without a way walks in from outside the picture, one a frame:
  // one who set out far away in the picture too, once nobody sees it any more.
  function usher() {
    const { waiting, walk, people, t } = solo;
    if (t < solo.retry) { return; }
    const i = waiting.findIndex((o) => o.at <= t && drawn(o.s));
    if (i >= 0) {
      const { s } = waiting[i]; const here = stage.reducedMotion || comesFromHere(s);
      const at = here ? null : entrance(walk, street.spot(s.body));
      if (here || at) { waiting.splice(i, 1); join(s, { at }); } else { solo.retry = t + 0.5; }
      return;
    }
    const lost = people.find(({ sub: { body } }) => (body.walk.lost || (body.guest === "coming" && Math.min(body.far, gapOf(body.walk, walk)) > OUT_OF_SIGHT)) && !inPicture(street.spot(body)));
    if (!lost) { return; }
    const at = entrance(walk, street.spot(lost.sub.body));
    solo.retry = t + (at ? 0 : 0.5);
    if (at) { join(lost.sub, { at }); }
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
    const offset = w ? (w.follow || 0) - (w.lift || 0) : 0;
    return out.copy(me.object.position).setY(me.inner.position.y + offset * M);
  }
  function saveWalk(view) {
    const pose = solo?.held?.kind === "car" ? { ...solo.walk, ...(city.landing(solo.held, solo.people) || solo.before) }
      : solo?.held?.kind === "seat" ? solo.before
      : solo ? city.beside(solo.walk, solo.people) : stopped;
    if (pose) { lastWalk.save(pose, view); }
  }
  const city = env.city;
  const floor = env.twin ? null : city?.floor; // the town has kerbs, a mapped place has slopes
  let tokens = 12, boost = 0;
  // Reuse a bounded set of animated rigs for the closest passers-by. They
  // live under the site, outside the graph's subjects, layout and picking.
  const pedestrians = [];
  let loadingPeople = false;
  function loadPeople() {
    if (!city || loadingPeople) { return; }
    loadingPeople = true;
    const outfits = [1, 3, 0, 5, 2, 1, 3, 0, 5, 2];
    const rack = createWardrobe([], { avatars: AVATARS, userAvatar: USER_AVATAR,
      words: () => undefined, figure: (id, auto) => outfits[Number(id)] ?? auto, hash });
    outfits.forEach(async (pick, i) => {
      const [base] = await Promise.all([avatarBase(pick), clipsReady]);
      if (!base || disposed) { return; }
      const g = AVATARS[pick].female ? 1 : 0;
      const idle = clips.get(IDLES[g][0]);
      if (!idle) { return; }
      const body = new THREE.Group();
      body.visible = false;
      site.add(body);
      bakeHidden.push(body);
      const person = SkeletonUtils.clone(base);
      dressPerson(person, rack.place(String(i)));
      person.scale.setScalar(0.0095 + (i * 7 % 10) * 0.0001);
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
      rest.time = i * 0.65;
      const legs = stepsOf(g, person.scale.z);
      if (!legs.gait) { return; }
      const shadow = new THREE.Mesh(new THREE.PlaneGeometry(0.83, 0.8), contactMats.body);
      shadow.rotation.x = -Math.PI / 2;
      shadow.position.y = 0.012;
      body.add(shadow);
      const rig = { body, person, mixer, actions: { idle: rest }, ...legs, legs: createLegs(), went: 0, who: null, skins, shadow, shown: 0, gone: false };
      rig.feet = createFeet(rig); pedestrians.push(rig);
    });
  }
  // A passer-by comes and goes gently: another only takes the figure over once it has faded.
  function fadeRigs(dt) {
    for (const rig of pedestrians) {
      if (!rig.who || rig.shown === (rig.gone ? 0 : 1)) { continue; }
      rig.shown = Math.min(1, Math.max(0, rig.shown + (rig.gone ? -dt : dt) / FADE_S));
      for (const m of rig.skins) { m.opacity = rig.shown; }
      rig.shadow.scale.setScalar(Math.max(0.01, rig.shown));
      if (rig.gone && !rig.shown) { rig.body.visible = rig.who.shown = false; rig.who = null; }
    }
  }
  let checkStreet = 0;
  function streetFrame(dt) {
    const { walk, held, people } = solo;
    const elapsed = stage.reducedMotion ? 0 : dt;
    const nearby = city.updateLife(walk, people, held, elapsed);
    if (city.bodies.changed && (checkStreet -= dt) <= 0) {
      checkStreet = 1;
      look();
      city.restoreDistant(walk, inPicture);
    }
    const wanted = new Set();
    if (city.bodies.count) {
      for (const o of nearby) { if (o.motion) { wanted.add(o); } }
    }
    for (const o of nearby) {
      if (wanted.size >= pedestrians.length) { break; }
      wanted.add(o);
    }
    if (held?.kind === "visitor") { wanted.add(held); }
    for (const rig of pedestrians) {
      if (rig.who) { rig.gone = !wanted.delete(rig.who); }
    }
    for (const rig of pedestrians) {
      if (!rig.who) {
        rig.who = wanted.values().next().value;
        if (!rig.who) { continue; }
        wanted.delete(rig.who);
        rig.body.rotation.y = rig.who.yaw;
        rig.legs.rest(); rig.went = rig.who.distance;
        rig.shown = 0; rig.gone = false;
        for (const m of rig.skins) { m.opacity = 0; }
        rig.shadow.scale.setScalar(0.01);
      }
      const { who, body, legs } = rig; const { position, rotation } = body;
      body.visible = who.shown = true;
      if (env.twin) { rig.slope ??= { x: 0, z: 0 }; }
      position.set(who.x, city.ground(who.x, who.z, rig.slope), who.z);
      const u = who.motion;
      const heading = u ? u.heading : who.yaw;
      const diff = Math.atan2(Math.sin(heading - rotation.y), Math.cos(heading - rotation.y));
      const most = WHIRL * dt;
      rotation.y += stage.reducedMotion ? diff : Math.min(most, Math.max(-most, diff * (1 - Math.exp(-dt * 9))));
      if (stage.reducedMotion || u) { legs.rest(); }
      else { legs.step(elapsed, rig.gait, who.distance - rig.went); }
      rig.went = who.distance;
      const at = { x: position.x, y: position.y, z: position.z, yaw: rotation.y,
        slope: rig.slope, surface: rig.slope ? city.ground : null };
      rig.person.position.y = u ? Math.max(0, u.y - position.y) : 0;
      rig.shadow.scale.y = rig.shadow.scale.x * (u?.grounded ? 1.9 : 1);
      rig.feet.step(elapsed, legs, u || stage.reducedMotion ? null : at,
        rig.slope ? null : city.ground, u);
    }
    street.passing(pedestrians.filter((rig) => rig.who && !rig.gone).map((rig) => city.world(rig.who.x, rig.who.z)));
    fadeRigs(dt);
  }
  function clearStreet() {
    city?.hideLife();
    for (const rig of pedestrians) { rig.gone = true; }
    street.passing([]);
  }
  function options(goal) {
    if (!city) { return null; }
    const { walk, people, held } = solo;
    const info = city.navigation(walk, goal, people, held?.kind === "car", Boolean(held));
    const obj = held || info.action;
    return { arrived: info.arrived, tip: obj?.tip, metres: info.metres, edge: info.edge, bearing: info.bearing, kind: obj?.kind, name: obj?.sub ? subject(obj.sub.ent.id).name : "",
      held: Boolean(held), tokens, boost: Math.ceil(boost), speed: Math.round(Math.abs(held?.speed || 0) * 3.6) };
  }
  // What the area map (real-map.js) shows: the place, and in world metres who stands and walks on it.
  // `out` is filled again on each call.
  const areaMap = city && {
    place: placeId, names: TWIN?.site.names, plan: city.plan, angle: city.angle, course: city.course,
    get goals() { return city.goals; },
    read(out) {
      const { walk, people, held } = solo;
      out.x = walk.x; out.z = walk.z; out.yaw = walk.yaw;
      out.driving = held?.kind === "car";
      out.count = people.length;
      people.forEach(({ sub }, i) => {
        const dot = out.people[i] ??= {};
        if (dot.sub !== sub) { Object.assign(dot, subject(sub.ent.id), { sub, id: sub.ent.id, pet: sub.type === "pet" }); }
        dot.x = sub.object.position.x / M;
        dot.z = sub.object.position.z / M;
      });
    },
  };
  // The user's own figure at the wheel, where the car's fleet has it sit just before every picture
  // (real-cars.js)
  const rider = { sit(frame, seat, turn) { subOf.get("user").sitter?.sit(frame, seat, turn, stage.reducedMotion ? 0 : now); } };
  // the user turns to whom it speaks to
  function face(o) {
    const { walk } = solo; const p = city.world(o.x, o.z); const yaw = Math.atan2(p.x - walk.x, p.z - walk.z);
    if (stage.reducedMotion) { walk.yaw = yaw; } else { walk.look = yaw; }
  }
  function interact() {
    if (!city) { return; }
    const { walk, people, held, me } = solo;
    if (held) {
      if (held.kind === "car") {
        const p = city.landing(held, people) || solo.before;
        city.park(held);
        walk.put(p.x, p.z, p.yaw);
      } else if (held.kind === "seat") {
        walk.put(solo.before.x, solo.before.z, solo.before.yaw);
      } else if (held.sub) { backToIdle(held.sub); }
      solo.held = null;
      return;
    }
    if (walk.air) { return; }
    const obj = city.nearby(walk, people).action;
    if (!obj) { return; }
    const { kind } = obj;
    if (kind === "coffee") {
      if (tokens < 3 || boost > 0) { return; }
      tokens -= 3;
      boost = 60;
      return;
    }
    const prior = city.beside(walk, people);
    solo.before = { x: prior.x, z: prior.z, yaw: walk.yaw };
    solo.held = obj;
    if (kind === "car") {
      city.board(obj, rider);
      walk.put(walk.x, walk.z);
      city.drive(obj, walk, 0, 0, 0, false, people);
    } else if (kind === "seat") {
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
        meet({ id: obj.sub.ent.id, kind: "person", answer: true });
      }
      const memories = recall(obj.sub?.ent.id);
      return kind === "clock" ? memories : memories.slice().reverse();
    }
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
  function neighbours(dt, elapsed) {
    const { me, people, walk, held } = solo; const { body } = me; const reduced = stage.reducedMotion;
    const { x, z } = body.home;
    if (dt > 0) {
      solo.t += dt; pace = pace > 0 ? pace + (dt - pace) * 0.2 : dt;
      const vx = (walk.x - x) / dt; const vz = (walk.z - z) / dt;
      body.drift = Math.hypot(vx, vz) > 0.1 ? { x: vx, z: vz } : null;
    }
    body.home.x = walk.x; body.home.z = walk.z;
    body.wide = held?.kind === "car" ? 2.9 : 0;
    eye.x = camera.position.x / M; eye.z = camera.position.z / M;
    body.toward = Math.atan2(eye.x - walk.x, eye.z - walk.z);
    body.eye = gapOf(eye, walk) < 8 && camera.position.y / M < 3 + me.inner.position.y / M ? eye : null;
    look();
    usher();
    street.step(dt > 0 ? pace : 0, reduced);
    for (const o of people) {
      const s = o.sub;
      place(s); s.yaw = s.body.yaw;
      onFloor(s, env.twin ? 0.3 : 1);
      live(s, dt, reduced, held?.sub?.ent.id);
      dress(s, elapsed, reduced);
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
  function freeFrame(dt, elapsed, across, forward, yaw, brisk, jump = false) {
    if (dt) { now = elapsed; }
    const { me, walk, held, people } = solo;
    me.sitter?.stand();
    if (stage.reducedMotion && city.bodies.count) { city.bodies.settle(); }
    boost = Math.max(0, boost - dt);
    if (held?.kind === "car") {
      city.drive(held, walk, dt, across, forward, brisk, people, stage.reducedMotion);
    } else if (held?.kind !== "seat") {
      const push = held ? { across: 0, forward: 0 } : { across, forward, view: yaw, run: brisk, coffee: boost > 0 };
      city.stepWalk(walk, dt, me.gait, push, people, jump && !held, stage.reducedMotion);
    }
    streetFrame(dt);
    me.object.position.x = walk.x * M;
    me.object.position.z = walk.z * M;
    me.inner.rotation.y = walk.yaw;
    if (!walk.lift) { onFloor(me); }
    else { me.inner.position.y = (city.floor(walk.x, walk.z) + (walk.lift || 0)) * M; }
    neighbours(dt, elapsed);
    ties(dt);
    const sits = held?.kind === "car" || held?.kind === "seat";
    me.feet.step(stage.reducedMotion ? 0 : dt, walk.legs,
      foothold(me, sits || walk.air || walk.support || stage.reducedMotion), floor, walk.air);
    if (held?.kind === "seat") {
      me.inner.updateWorldMatrix(true, false);
      me.sitter?.sit(me.inner.matrixWorld, { top: (held.height ?? 0.44) - me.inner.position.y / M }, 0, stage.reducedMotion ? 0 : elapsed);
    }
    // one in a car neither touches the street nor throws a shadow on it; one whose recording of sitting
    // did not come would stand through the roof or the bench, so there it is not drawn
    me.aboard = held?.kind === "car";
    me.object.visible = Boolean(me.sitter) || !(me.aboard || held?.kind === "seat");
    me.contact?.meshes.forEach((o) => { o.visible = !me.aboard && !walk.air; });
    me.contact?.update();
    if (me.phone) { me.phone.visible = false; }
    if (!stage.reducedMotion) { me.blink?.update(elapsed); }
    if (!dt) { return; }
    crowd.update(subjects, dt);
    env.frame(dt, stage.reducedMotion ? 0 : elapsed, stage.reducedMotion, walk.moving || people.some((o) => o.sub.body.walk.moving));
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
    if (!city.walkable(pose.x, pose.z, true)) {
      // Parked cars reset on reload. Step beside one if it returned over
      // the saved position, instead of discarding the entire street visit.
      const car = city.nearby(pose, []).action;
      const safe = car?.kind === "car" && city.landing(car);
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
  function endWalk() {
    const { me, walk, y, ring } = solo;
    if (walk.air || walk.support) {
      const safe = city.beside(walk, solo.people);
      walk.put(safe.x, safe.z);
      me.inner.position.y = city.floor(walk.x, walk.z) * M;
    }
    clearStreet();
    look();
    // Everybody turns and goes from where it stands, the farthest first; one too far off to be seen is home at once.
    const walking = stage.reducedMotion ? [] : subjects.filter((s) => { const at = street.spot(s.body); return s !== me && living(s) && s.ent.present && s.object.visible && drawn(s) && (gapOf(at, walk) < OUT_OF_SIGHT || inPicture(at)); });
    walking.sort((a, b) => gapOf(street.spot(b.body), walk) - gapOf(street.spot(a.body), walk) || a.h - b.h)
      .forEach((s, i) => street.homeward(s.body, null, 0.7 * i / Math.max(4, walking.length)));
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
    env.frame(dt, reduced ? 0 : elapsed, reduced, subjects.some((s) => s.body.out && s.body.walk.moving)); // fog, water and the fountain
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
          const clip = clips.get(IDLES[AVATARS[it.i].female ? 1 : 0][(it.i * 3 + 1) % IDLES[0].length]);
          if (clip) { const mx = new THREE.AnimationMixer(p); mx.clipAction(clip).play(); mx.setTime(1.7 + 2.3 * it.i); mixers.push([mx, postureRig(p, hash("lineup" + it.i))]); }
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
    stage.onFrame(() => { mixers.forEach(([mx, post]) => { mx.update(0); post.apply(); }); });
    const c = new THREE.Vector3(ox + 0.8, 1.0, env.quayZ + 3.0); site.localToWorld(c);
    const eye = new THREE.Vector3(ox + 0.8, 1.4, env.quayZ + 3.0 + 10.5); site.localToWorld(eye);
    env.lineupLight(c); // its shadows fall on the row
    return { to: [c.x, c.y, c.z], from: [eye.x, eye.y, eye.z], n: items.length };
  }

  let disposed = false;
  function dispose() {
    disposed = true;
    city?.dispose();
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
    return d;
  }

  const ready = Promise.all([clipsReady, env.ready]).then(() => Promise.all(arriving)).then(() => new Promise((r) => setTimeout(r, 400)));
  return {
    get inCar() { return solo.held?.kind === "car"; },
    get drivingYaw() { return this.inCar && solo.held.speed > 0.3 ? solo.walk.yaw : null; },
    sight(offset) {
      return city.sight(solo.walk.x, solo.walk.z, offset.x / M, offset.z / M);
    },
    leafy(offset) { return city.leafy(solo.walk.x + offset.x / M, solo.walk.z + offset.z / M); },
    get fading() { return subjects.some((s) => s.tie > 0); }, // the memories are still to be seen at the start of a walk
    options, interact, areaMap, canWalk, beginWalk, walkFeet, saveWalk, restoreWalk, freeFrame, endWalk, webOffset,
    get resuming() { return Boolean(pendingWalk); },
    get anchored() { return Boolean(stopped); },
    groundReady: start,
    M, chestY: CHEST * M, placeMemories, plazaR, minView: MIN_VIEW * M,
    anchorY(ent) { return ANCHOR(ent.id === "user" ? "user" : ent.e.type) * M; },
    hides, // a place the monument stands before (a real place only)
    labelLiftOf(ent) { const type = ent.id === "user" ? "user" : ent.e.type; return (TOP(type) - ANCHOR(type)) * M; },
    env, // for the still shots' timing probes only
    holdFrame() { stage.stop(); stage.render(); }, // the still shots: one finished frame, the loop paused while it is captured
    resumeFrames() { stage.start(); },
    setQuality: stage.setQuality, // only reachable through the debug probe
    models, // the place's 3D models: click(x, y) after the subjects and cards, close(), probe()
    makeSubject, setLooks, frame, frameDistance, birth, dispose, ready, probe, shotCamera, settle, actOn, advance, talk, lineup,
    pickCard: mem.pickCard, hoverCard: mem.hoverCard, cardPoint: mem.cardPoint, flip: mem.flip,
    freeze(on) { frozen = Boolean(on); mem.freeze(on); },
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
