/* QuoteMem memory universe: the skin (how the same scene is drawn).

   - cosmos  the default: deep space, light and bloom (common.js, web-kit.js, sun.js as they are)
   - comic   an animated comic-book look (comic.js, comic.css): ink outlines, cel shading,
             halftone dots, print misregistration, posterized colour fields; the scene steps
             "on twos" (12 fps) while the interface keeps its full frame rate.

   The skin is chosen once per page load: the URL hash (#skin=comic or #skin=cosmos), else this
   viewer's last choice (localStorage), else cosmos. A skin named in the hash is also kept as the
   viewer's choice. #twos=0 turns the stepped motion off; reduced motion always does. Every scene
   module reads COMIC when it is imported, so a switch reloads the page. The comic modules are
   fetched only when COMIC is on; the cosmos skin loads none of them. */

const KEY = "quotemem.universe.skin";
export const SKINS = Object.freeze(["cosmos", "comic"]);
export const DEFAULT_SKIN = "cosmos";

function hashParams() {
  try { return new URLSearchParams(window.location.hash.replace(/^#/, "")); } catch (e) { return new URLSearchParams(); }
}

function readSkin() {
  const params = hashParams();
  const twos = params.get("twos") !== "0";
  const asked = params.get("skin");
  if (SKINS.includes(asked)) {
    try { window.localStorage.setItem(KEY, asked); } catch (e) { /* storage may be blocked: the hash still holds it */ }
    return { skin: asked, twos };
  }
  let kept = null;
  try { kept = window.localStorage.getItem(KEY); } catch (e) { kept = null; }
  return { skin: SKINS.includes(kept) ? kept : DEFAULT_SKIN, twos };
}

const chosen = readSkin();
export const SKIN = chosen.skin;
export const COMIC = SKIN === "comic";
/* "On twos": the scene's own motion (shader time) advances in 1/12 s steps. */
export const TWOS = COMIC && chosen.twos;
export const TWOS_FPS = 12;

/* The stage's shader clock: on twos it holds each value for 1/12 s; with #twos=0, under reduced
   motion or in the cosmos skin it is the plain elapsed time. */
export function stageTime(elapsed, reduced) {
  return TWOS && !reduced ? Math.floor(elapsed * TWOS_FPS) / TWOS_FPS : elapsed;
}

/* Switch skins: remember the choice, put it in the hash and reload (the scene is built for one
   skin). Choosing the skin already shown, or an unknown one, does nothing. */
export function switchSkin(name) {
  if (!SKINS.includes(name) || name === SKIN) { return false; }
  try { window.localStorage.setItem(KEY, name); } catch (e) { /* storage may be blocked: the hash carries it */ }
  const params = hashParams();
  params.set("skin", name);
  window.location.hash = "#" + params.toString();
  window.location.reload();
  return true;
}
