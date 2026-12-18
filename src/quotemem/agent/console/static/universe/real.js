/* QuoteMem memory universe: the real skin's Memory web (skin.js REAL; fetched only with #skin=real).

   The same web, the same moment, the same layout, picks and time as web.js, drawn as a place:
   an original city waterfront plaza at golden hour, seen through smart glasses.

   - Ground: every subject stands at its layout position on a stone plaza (nearer = closer tie).
     People are rigged human characters that breathe, look around, shift their weight and now and
     then check a phone; pets stand on their own; a project is a work table with a laptop and
     drawings, an organisation a small kiosk with a blank sign, a place the place itself, an event
     a decorated canopy, a group a picnic blanket with chairs, an object the object, anything else
     a signpost. The user stands at the centre with an amber scarf (amber is the user's colour).
   - Memory layer (real-memory.js): golden arcs of light rise over the heads of subjects who share
     memories, and each tie has one stack of hologram cards riding its arc (a subject's own stack, in
     rose, beside its shoulder); the stacks deal their cards slowly in time order, and the wheel, a
     swipe or the arrow keys deal them by hand; far stacks are small tabs with their count.
     Forgotten memories never appear (web.js never hands them over).
   - Motion is slow: nothing flashes. A new memory's card slides onto its stack, and the people it
     ties glance at their phones. Picking one person only selects it. Everyone picked after that
     forms one group (real-meet.js): they turn, walk to where all of them walk least (the user and
     things stay put, the others gather round them), stop face to face and only then greet in turn
     and talk, while a stack deals through what they share; a newcomer greets and one of them
     answers; whoever leaves the picks walks home and the others close the circle (reduced motion:
     they only turn). How a body walks is real-walk.js: feet that hold the ground, and a way round
     whoever stands between. A pet walks too, lifts its head to whom it meets and wags its tail.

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
   gives it its voice). opts.words(id): a woman (true) or a man (false) where the user said so;
   opts.figure(id, n): the character to draw, n being this look's own choice (figures.js). opts.open(id)
   opens a memory (a tap on a deck), opts.rehover() refreshes the hover after a flip, opts.subject(id) →
   {name, hue} names a card's subjects in their identity hues. */

import * as THREE from "./three.js";
import * as SkeletonUtils from "./three-skeleton-utils.js";
import { createAssets, createEnvironment, hash } from "./real-env.js";
import { createVegetation } from "./real-veg.js";
import { dressPerson, addScarf, dressAnimal, animalBox, createWardrobe, createCrowd, blinkRig, postureRig, personContact, contactMaterial, SUN_SIDE } from "./real-people.js";
import { createMemoryLayer } from "./real-memory.js";
import { strideOf, evenStride, petLegs } from "./real-walk.js";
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
  walk: ["m_walk_neutral_01", "f_walk_neutral_01"],
});
// a phone (in the bone units of the characters: centimetres)
const PHONE_GEO = new THREE.BoxGeometry(14.5, 0.9, 7.2);
const PHONE_MAT = new THREE.MeshStandardMaterial({ color: 0x15171b, roughness: 0.25, metalness: 0.6, emissive: 0x2a4f7a, emissiveIntensity: 0.5 });
const PETS = Object.freeze([
  { name: "Dog_Beagle_01", height: 0.42 },
  { name: "Dog_GermanShepard_01", height: 0.64 },
]);

/* Small helpers ---------------------------------------------------------------------------- */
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

/* The world ------------------------------------------------------------------------------------ */
export function createRealWorld(stage, { choice = initial, positions = [], people = [], toward = new THREE.Vector3(0, 0, 1), open = () => {}, rehover = () => {}, subject = () => ({}), meet = () => {}, words = () => undefined, figure = (id, n) => n, closeCard = () => {}, user = null } = {}) {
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
    vegetation: createVegetation, // the plants grown in code (real-veg.js), for the place's trees and lawn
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
  const models = createPlaceModels({
    place: TWIN ? TWIN.site.name : "waterfront", site, stage, env, bakeHidden,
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

  /* subjects ------------------------------------------------------------------------------- */
  const subjects = [];
  const clips = new Map();
  const strides = new Map(); // a walk clip → how far it carries the body at each moment
  const clipsReady = assets.ready.then(async () => {
    const names = new Set(); Object.values(CLIPS).forEach((pair) => pair.forEach((n) => names.add(n))); IDLES.forEach((list) => list.forEach((n) => names.add(n)));
    await Promise.all([...names].map(async (n) => {
      const f = await assets.model(`real-clip-${n}.glb`);
      const clip = f && f.animations && f.animations[0];
      if (!clip) { return; }
      clip.tracks = clip.tracks.filter((t) => !/MotionExtractionHelper/.test(t.name));
      if (/_walk_/.test(n)) { // the clip's own way forward goes to the body (real-walk.js strideOf): left in, the figure runs ahead of its place and jumps back with every loop
        const root = clip.tracks.find((t) => t.name === "Bip01.position");
        if (root) { strides.set(n, [Array.from(root.times), Array.from(root.times, (_, i) => root.values[i * 3 + 2])]); for (let i = 2; i < root.values.length; i += 3) { root.values[i] = 0; } }
      }
      clips.set(n, clip);
    }));
  });
  const avatarBase = (i) => assets.ready.then(() => assets.fbx(`real-avatar-${AVATARS[i].name}.fbx`));
  const petBase = (i) => assets.model(`real-pet-${PETS[i].name}.glb`);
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
  function standIn(inner, radius, height, y, color, lying = false) {
    const m = new THREE.Mesh(new THREE.CapsuleGeometry(radius, height, 4, 10), new THREE.MeshStandardMaterial({ color, roughness: 0.8 }));
    if (lying) { m.rotation.z = Math.PI / 2; }
    m.position.y = y; m.castShadow = true; inner.add(m);
    if (env.twin) { arrive(m); }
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
    sub.mixer.stopAllAction();
    const gone = [sub.person, ...sub.contact.meshes];
    gone.forEach((o) => sub.inner.remove(o));
    sub.contact.meshes.forEach((m) => { const at = bakeHidden.indexOf(m); if (at >= 0) { bakeHidden.splice(at, 1); } });
    sub.person.traverse((o) => { if (o.isMesh && o !== sub.phone) { (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => m.dispose()); if (o.skeleton) { o.skeleton.dispose(); } } });
    Object.assign(sub, { person: null, mixer: null, actions: null, posture: null, contact: null, blink: null, head: null, hand: null, phone: null, cur: null, until: 0, casting: undefined });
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
          if (!base) { if (!sub.person) { standIn(inner, 0.2, 1.2, 0.82, 0x8c8278); } return; }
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
          const way = strides.get(CLIPS.walk[g]);
          if (way) { sub.body.stride = strideOf(way[0], way[1], p.scale.z); }
          { // this person's own idle (the user keeps a calm one)
            const list = IDLES[g]; const name = type === "user" ? list[0] : list[(h >>> 9) % list.length];
            const clip = clips.get(name) || clips.get(list[0]);
            if (clip) { sub.actions.idle = sub.mixer.clipAction(clip); }
          }
          sub.posture = postureRig(p, h);
          sub.contact = personContact(inner, p, contactMats);
          if (choice.site) { sub.contact.meshes[0].scale.multiplyScalar(1.25); }
          bakeHidden.push(...sub.contact.meshes);
          if (sub.actions.idle) {
            sub.actions.idle.play();
            sub.actions.idle.time = ((h >>> 11) % 1000) / 1000 * sub.actions.idle.getClip().duration;
            sub.actions.idle.timeScale = 0.86 + ((h >>> 17) % 100) / 100 * 0.28; // breathing at its own pace: no two in step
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
      const pick = h % PETS.length;
      Promise.all([petBase(pick), foothold]).then(([base]) => env.arrivals.work(() => {
        if (!base) { standIn(inner, 0.13, 0.4, 0.3, 0x8a6f55, true); return; }
        const p = SkeletonUtils.clone(base);
        dressAnimal(p);
        const box = animalBox(p);
        const tall = Math.max(1e-3, box.max.y - box.min.y);
        p.scale.setScalar(PETS[pick].height * 1.25 / tall);
        p.position.y = -box.min.y * p.scale.y;
        inner.add(p);
        arrive(p);
        sub.person = p;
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
            sub.body.stride = evenStride(0.75 + 0.6 * high, 0.46 + 0.36 * high); sub.swing = sub.body.stride.length / (4 * high);
          }
        }
      }, 1));
      radius = 0.45;
    } else {
      const thing = env.makeThing(type, h);
      if (type === "organization") {
        thing.scale.setScalar(0.64); // the top of the sign at head height
        sub.yaw = Math.atan2(toward.x, toward.z);
      }
      inner.add(thing);
      arriveAfter(thing);
      radius = 0.95;
    }
    sub.body = street.add({ id: ent.id, type, reach: REACH[type] ?? REACH.other, look: () => ownYaw(sub) });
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


  /* the memory layer: lines, card decks, flipping (real-memory.js) ------------------------------- */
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

  /* per frame ----------------------------------------------------------------------------------- */
  const tmpA = new THREE.Vector3(); const tmpB = new THREE.Vector3();
  // a real square is not level: everyone stands on the ground under their own feet (one is looked up a frame, again once
  // they have moved)
  const spot = new THREE.Vector3(); let asking = false;
  function stand(sub) {
    if (choice.site && !sub.body.homed) { return; }
    sub.inner.parent.getWorldPosition(spot);
    if (!asking && (!sub.stood || spot.distanceTo(sub.stood) > 0.2 * M)) {
      const y = env.twin.under(spot); asking = true;
      if (choice.site && !sub.stood) {
        if (y == null) { noRoom(); return; }
        sub.inner.position.y = y * M;
        sub.inner.visible = true;
        sub.onGround?.();
        sub.onGround = null;
      }
      if (y !== undefined) { sub.stood = spot.clone(); sub.floor = (y || 0) * M; }
    }
    sub.inner.position.y += ((sub.floor || 0) - sub.inner.position.y) * 0.3;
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
  const tmpP = new THREE.Vector3();
  const living = (sub) => sub.type === "person" || sub.type === "pet" || sub.type === "user";
  const subOf = new Map();
  const greetings = createGreetings();
  let meetT = 0;           // the group's own clock: it stops with the shots
  let pace = 0;            // the walkers' time step (s), evened out
  let frozen = false;
  let lastReduced = false;
  // The eye is at the anchor. Spread the web in front of it, preserving
  // left/right order where possible. Reuse the same foothold on every frame.
  const homes = new Map();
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
    tmpP.set(env.fountainAt.x, 0, env.fountainAt.y).applyAxisAngle(UP, site.rotation.y);
    return createStreet({ fixed: [{ x: tmpP.x, z: tmpP.z, r: FOUNTAIN + 0.3 }] });
  })();
  const group = () => street.members.map((b) => subOf.get(b.id));
  // the way it looks on its own spot: the user to the view, the others half to the user
  function ownYaw(sub) {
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
  // the walk clip over whatever else plays, in the share and at the moment its feet need
  function stepLegs(sub) {
    const walk = sub.actions.walk; const share = sub.body.out && walk ? sub.body.walk.weight : 0;
    if (!walk || (share < 0.002 && !walk.isRunning())) { return; }
    for (const key in sub.actions) { if (sub.actions[key] !== walk) { sub.actions[key].weight = 1 - share; } }
    if (share < 0.002) { walk.stop(); return; }
    if (!walk.isRunning()) { walk.reset(); walk.setLoop(THREE.LoopRepeat, Infinity); walk.play(); }
    walk.timeScale = 0; walk.weight = share; walk.time = sub.body.walk.time % walk.getClip().duration;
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
    if (b.legs && sub.body.out && sub.body.walk.weight > 0.01) {
      const share = sub.body.walk.weight;
      petLegs(sub.body.walk.time / sub.body.stride.duration, sub.swing * share).forEach(({ angle, lift }, i) => {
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
    for (const s of subjects) { s.body.present = s.ent.present; s.body.yaw = s.yaw; }
    street.pick(choice.site && !groundReady ? [] : pickIds, reduced);
    street.step(dt > 0 ? pace : 0, reduced);
    const speaker = greet(reduced);
    for (const sub of subjects) {
      const { body } = sub;
      const ent = sub.ent;
      if (!ent.present) { // gone from the moment: back on its spot
        if (out.has(sub)) { place(sub); }
        continue;
      }
      if (body.out || out.has(sub)) { place(sub); sub.yaw = body.yaw; } else {
        let dy = ownYaw(sub) - sub.yaw; dy = Math.atan2(Math.sin(dy), Math.cos(dy));
        sub.yaw += reduced ? dy : dy * (1 - Math.exp(-dt * 1.6));
      }
      sub.inner.rotation.y = sub.yaw;
      if (env.twin) { stand(sub); }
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
        stepLegs(sub);
      }
      if (sub.bones) { for (const [bone, q] of sub.bones.rest) { bone.quaternion.copy(q); } }
      // clips: one who walks steps with its body, a far one on fewer frames (the crowd budget); the posture rig after the clip
      if (sub.mixer) { const step = reduced ? 0 : body.out ? (dt > 0 ? pace : 0) : crowd.step(sub, dt); if (step > 0 || reduced) { sub.mixer.update(step); if (sub.posture) { sub.posture.apply(); } } }
      if (sub.bones) {
        const want = body.place && !body.walk.moving ? 1 : 0;
        sub.react += (want - sub.react) * (reduced ? 1 : 1 - Math.exp(-dt * 2.5));
        sub.wag += dt * Math.PI * 2 * (1.2 + 2.2 * sub.react);
        petPose(sub, reduced);
      }
    }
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
  function frame(dt, elapsed, { reduced }) {
    now = elapsed;
    asking = false;
    env.frame(dt, reduced ? 0 : elapsed, reduced, subjects.some((s) => s.body.out && s.body.walk.moving)); // fog, water and the fountain
    crowd.update(subjects, dt); // shadows from the nearest people, a slower step far away
    // people
    lastReduced = reduced;
    simulate(frozen ? 0 : dt, reduced);
    for (const sub of subjects) {
      if (!sub.ent.present) { continue; }
      if (sub.contact && !sub.far) { sub.contact.update(); }
      if (sub.blink && !sub.far && !reduced) { sub.blink.update(elapsed); }
      if (sub.phone) { const a = sub.actions && sub.actions.phone; sub.phone.visible = Boolean(a && a.isRunning() && a.getEffectiveWeight() > 0.3); }
    }
  }
  function placeMemories(dt, flat) {
    models.frame(); // their labels over them, once the camera has moved
    mem.frame(dt, { reduced: lastReduced, flat, talkers: pickIds.length > 1 ? pickIds : [], together: group().filter((s) => s.body.place && living(s) && !(s.body.out && s.body.walk.moving)).map((s) => s.ent.k) });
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
    const out = { decks: mem.probe(), subjects: [], ox: rect.left, oy: rect.top, cam: camera.position.toArray(), target: stage.controls.target.toArray(), maxDistance: stage.controls.maxDistance };
    for (const sub of subjects) {
      if (!sub.ent.present) { continue; }
      stage.project(sub.ent.pos, pq);
      out.subjects.push({ id: sub.ent.id, k: sub.ent.k, type: sub.type, x: pq.x, y: pq.y, w: [sub.ent.pos.x, sub.ent.pos.y, sub.ent.pos.z], loaded: Boolean(sub.person), off: +(Math.hypot(sub.ent.pos.x - sub.home.x, sub.ent.pos.z - sub.home.z) / M).toFixed(2), moving: sub.body.out && sub.body.walk.moving, yaw: +sub.yaw.toFixed(2), react: +sub.react.toFixed(2), bones: Boolean(sub.bones), clip: sub.cur ? sub.cur.getClip().name : "" });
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
    for (let i = 0; i < n; i++) { now += frozen ? sec / n : 0; simulate(sec / n, lastReduced); }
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
    const items = [{ kind: "group" }, { kind: "organization" }, { kind: "project" }, { kind: "bird" }, ...AVATARS.map((a, i) => ({ kind: "avatar", i })), ...PETS.map((p, i) => ({ kind: "pet", i })), { kind: "place" }, { kind: "event" }, { kind: "other" }];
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
        loads.push(petBase(it.i).then((base) => {
          if (!base) { return; }
          const p = SkeletonUtils.clone(base); dressAnimal(p);
          const bb = animalBox(p); const tall = Math.max(1e-3, bb.max.y - bb.min.y);
          p.scale.setScalar(PETS[it.i].height * 1.25 / tall); p.position.y = -bb.min.y * p.scale.y; p.rotation.y = 0.9; holder.add(p);
        }));
      } else if (it.kind === "bird") {
        loads.push(assets.model("real-pet-Bird_Sparrow_01.glb").then((base) => {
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
      if (!sub) { return; }
      const b = sub.body;
      if (choice.site) {
        onSquare(sub, pos);
        if (!groundReady) { return; }
      }
      sub.home.copy(pos); b.home = { x: pos.x / M, z: pos.z / M }; b.homed = true;
      if (b.out) { pos.x = b.walk.x * M; pos.z = b.walk.z * M; }
    },
    hooks(h) { hooks = h || {}; },
    camNow() { return { at: camera.position.toArray(), to: stage.controls.target.toArray(), fov: camera.fov }; },
    loaded() {
      // A local figure outside the current time slice has no foothold yet.
      return subjects.every((s) => !living(s) || (choice.site && !s.ent.present)
        || Boolean(s.person && s.person.visible && s.inner.visible));
    },
    stats() { const info = renderer.info.render; return { calls: info.calls, triangles: info.triangles, env: env.stats(), shadowCasters: subjects.filter((s) => s.casting).length, farAnimated: subjects.filter((s) => s.far).length, subjects: subjects.length, people: subjects.filter((s) => s.person).length, ...mem.stats(), models: models.stats(), M, plazaR, ...(env.twin ? { twin: env.twin.stats() } : {}) }; },
  };
}
