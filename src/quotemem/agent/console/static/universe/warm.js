/* QuoteMem memory universe: a scene's shaders, ready before its first frame.

   A first frame compiles every shader of its scene one after another while the page stands still:
   over a second on a laptop that has not drawn this look before. readyShaders(stage) asks for them
   all at once instead and waits while the browser compiles them side by side, so the page stays
   alive and the first frame only draws.

   One frame is run with the draw calls of its passes held back, which notes exactly what it would
   draw and where to (a shader depends on the target, the lights and the tone mapping, not on the
   material alone); the renderer compiles those, and the frame that follows finds them. What the
   frame's own functions draw (a sky's texture, baked once) is drawn as ever. It never fails a
   view: without the extension, or past WAIT_MAX_MS, the first frame compiles what is missing. */
import * as THREE from "./three.js";

const WAIT_MAX_MS = 6000;
const ASK_EVERY_MS = 8;

/* What the passes of one frame would draw: [{scene, camera, target, toneMapping, object, material}],
   each kind of object with a material once. */
function heldFrame(stage) {
  const { renderer } = stage;
  const drawn = [];
  const seen = new Set();
  const draw = renderer.renderBufferDirect;
  let holding = false; // from the end of the frame functions on: this one runs last
  const off = stage.onFrame(() => { holding = true; });
  renderer.renderBufferDirect = (camera, scene, geometry, material, object, group) => {
    if (!holding) { draw.call(renderer, camera, scene, geometry, material, object, group); return; }
    const target = renderer.getRenderTarget();
    const key = [material.id, material.side, scene ? scene.id : 0, target ? target.texture.id : 0,
      object.type, object.isInstancedMesh, Boolean(object.instanceColor), object.isSkinnedMesh, object.receiveShadow,
      Object.keys(geometry.attributes).join()].join();
    if (seen.has(key)) { return; }
    seen.add(key);
    drawn.push({ scene, camera, target, toneMapping: renderer.toneMapping, object, material });
  };
  try { stage.render(); } finally { renderer.renderBufferDirect = draw; off(); }
  renderer.shadowMap.needsUpdate = true; // the held frame drew no shadow
  return drawn;
}

/* Ask for the shaders of `drawn`, each group under its own scene, target and tone mapping. */
function compileHeld(renderer, drawn) {
  const target = renderer.getRenderTarget();
  const tone = renderer.toneMapping;
  const empty = new THREE.Scene();
  const groups = [];
  for (const d of drawn) {
    let g = groups.find((x) => x.scene === d.scene && x.target === d.target && x.toneMapping === d.toneMapping);
    if (!g) { g = { scene: d.scene, camera: d.camera, target: d.target, toneMapping: d.toneMapping, items: [] }; groups.push(g); }
    g.items.push(Object.create(d.object, { material: { value: d.material } })); // the object as it is, with the material it is drawn with
  }
  try {
    for (const g of groups) {
      renderer.setRenderTarget(g.target);
      renderer.toneMapping = g.toneMapping;
      renderer.compile({ traverse: (fn) => g.items.forEach(fn), traverseVisible: () => {} }, g.camera, g.scene || empty);
    }
  } finally {
    renderer.setRenderTarget(target);
    renderer.toneMapping = tone;
  }
}

/* Resolves to true once the shaders of the stage's next frame are compiled, to false when they are
   left to that frame. */
export async function readyShaders(stage, debug) {
  const { renderer } = stage;
  // three.js reads every shader's log back when it is first used, and each read waits for the graphics
  // card: a fifth of a second over a scene. The logs are for developers.
  renderer.debug.checkShaderErrors = Boolean(debug);
  const gl = renderer.getContext();
  if (!gl.getExtension("KHR_parallel_shader_compile")) { return false; }
  let programs;
  try {
    compileHeld(renderer, heldFrame(stage));
    programs = renderer.info.programs.slice();
  } catch (err) { console.warn("The first frame compiles the shaders", err); return false; }
  const until = performance.now() + WAIT_MAX_MS;
  // Ask about every pending program on each turn. Some drivers defer work until the
  // first status query, so stopping at the first unfinished one serializes compilation.
  while (!gl.isContextLost()) {
    programs = programs.filter((p) => !p.isReady());
    if (!programs.length) { return true; }
    if (performance.now() > until) { return false; }
    await new Promise((resolve) => { setTimeout(resolve, ASK_EVERY_MS); });
  }
  return false;
}
