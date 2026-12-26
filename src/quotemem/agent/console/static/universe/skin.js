import "./prefs.js";
/* QuoteMem memory universe: the skin (how the same scene is drawn).

   - cosmos  the default: deep space, light and bloom, the user a home planet (common.js,
             web-kit.js, home.js)
   - comic   an animated comic-book look (comic.js, comic.css): ink outlines, cel shading,
             halftone dots, print misregistration, posterized colour fields; the scene steps
             "on twos" (12 fps) while the interface keeps its full frame rate.
   - pixel   a bright daytime pixel-art world (pixel.js, pixel.css): every subject a small
             character on a floating island over a meadow far below, shared memories the planks of
             rope bridges, a subject's own memories coins, a fixed palette with ordered dithering;
             the scene steps like the comic.
   - real    Parallel City: the Memory web as a place (real.js), a waterfront plaza at golden hour
             inside a town that runs to the haze, people and things at their layout places, shared
             memories golden arcs with holographic card decks; the Memory universe keeps the cosmos
             look. Its scene files ship flat beside its modules (real-*).
   - isles   Cloud Isles, a calm low-poly diorama (isles-skin.js, isles.css; isles.js and its two
             modules draw the Memory web): every subject a small rounded figure on a floating island
             over a sea of clouds, the memories two subjects share the planks of a rope, timber or
             stone bridge between them; light cream chrome. Its scene runs on the plain clock (no stepped motion).

   The skin is chosen once per page load: the URL hash (#skin=isles, #skin=real, #skin=comic,
   #skin=pixel or #skin=cosmos), else this viewer's last choice (localStorage), else cosmos. A skin
   named in the hash holds for this visit only. #twos=0 turns the stepped motion off;
   reduced motion always does. Every scene module reads COMIC, PIXEL, REAL and ISLES when it is
   imported, so a switch loads the page again (switchSkin), and the old picture stands until the
   new one is drawn (preload.js). A skin's own modules are fetched only when it is on;
   the cosmos skin loads none of them. One switch needs no reload: the real skin's easter egg ends
   in the Cosmos look by building the Cosmos web beside the town and swapping it in (adoptSkin;
   SKIN and REAL are read where they are used). */

const KEY = "quotemem.universe.skin";
export const SKINS = Object.freeze(["cosmos", "comic", "pixel", "isles", "real"]);
export const DEFAULT_SKIN = "cosmos";

const SOFTWARE_GL = /swiftshader|llvmpipe|softpipe|software|basic render/i;
export function softwareGL(gl) {
  try {
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    const name = String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER) || "");
    return SOFTWARE_GL.test(name);
  } catch (err) {
    return false;
  }
}

function hashParams() {
  try { return new URLSearchParams(window.location.hash.replace(/^#/, "")); } catch (e) { return new URLSearchParams(); }
}

function readSkin() {
  const params = hashParams();
  const twos = params.get("twos") !== "0";
  const asked = params.get("skin");
  if (SKINS.includes(asked)) {
    return { skin: asked, twos };
  }
  const kept = QMPrefs.getItem(KEY);
  return { skin: SKINS.includes(kept) ? kept : DEFAULT_SKIN, twos };
}

const chosen = readSkin();
export let SKIN = chosen.skin;
export const COMIC = SKIN === "comic";
export const PIXEL = SKIN === "pixel";
export let REAL = SKIN === "real";
export const ISLES = SKIN === "isles";
/* "On twos": the scene's own motion (shader time) advances in steps: 1/12 s in the comic, 1/10 s
   in the pixel skin (pixel art reads best a little slower). */
export const TWOS = (COMIC || PIXEL) && chosen.twos;
export const TWOS_FPS = PIXEL ? 10 : 12;

/* The stage's shader clock: on twos it holds each value for one step; with #twos=0, under reduced
   motion or in the cosmos skin it is the plain elapsed time. */
export function stageTime(elapsed, reduced) {
  return TWOS && !reduced ? Math.floor(elapsed * TWOS_FPS) / TWOS_FPS : elapsed;
}

/* Switch skins: remember the choice, put it in the hash and load the page again (the scene is built
   for one skin). The address goes through a query of its own, since a browser holds the old picture
   over a change of page but not over a reload; main.js takes the query out again. Choosing the skin
   already shown, or an unknown one, does nothing. */
const SWITCHED_KEY = "quotemem.universe.switched"; // per tab: the page now loading is a switch of the look (preload.js reads it)
export function switchSkin(name) {
  if (!SKINS.includes(name) || name === SKIN) { return false; }
  QMPrefs.setItem(KEY, name);
  const params = hashParams();
  params.set("skin", name);
  return reloadLook(name, params);
}

export function reloadLook(name, params = hashParams()) {
  try { QMPrefs.tab.setItem(SWITCHED_KEY, "1"); } catch (e) { /* the page then arrives as on any visit */ }
  window.location.replace(`?look=${name}#${params.toString()}`);
  return true;
}

/* The real skin's easter egg has swapped the Cosmos web in (main.js prepareLook): from now on the
   look is the Cosmos one for everything that reads it (the words, the address, the next switch),
   kept as the viewer's choice and named in the address as a switch would, without a reload. Only
   real → cosmos: nothing else reads REAL when it loads but web.js, which builds each view for its
   own look. */
export function adoptSkin(name) {
  if (SKIN !== "real" || name !== "cosmos") { return false; }
  QMPrefs.setItem(KEY, name);
  const params = hashParams();
  params.set("skin", name);
  try { window.history.replaceState(window.history.state, "", "#" + params.toString()); } catch (e) { /* the stored choice still holds it */ }
  SKIN = name;
  REAL = false;
  return true;
}
