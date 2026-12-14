/* QuoteMem memory universe: the Cloud Isles skin (skin.js ISLES), islands over a sea of clouds.
   A calm low-poly diorama: the Memory web's subjects are small rounded figures on floating
   islands (isles.js), the page's chrome light cream panels (isles.css). This module holds the
   skin's subject colours, links its stylesheet and dresses the guide's button with an "i" and its
   name (the guide itself: guide.js, with isles-icons.js's drawings). It is fetched only when the
   Cloud Isles skin is on, and the other skins load nothing of it. */

import { ISLES } from "./skin.js";
import { t } from "./i18n.js";
import { isleInfoIcon } from "./isles-icons.js";

/* The subject types' colours: soft, clearly apart, the same mapping as the other skins. Amber is
   the user's alone. */
export const ISLES_TYPE = Object.freeze({
  user: "#ffd35a", person: "#e8799a", pet: "#93dfb2", place: "#8796f2", organization: "#f0905e",
  project: "#5ccfcf", group: "#b697ec", activity: "#e2a865", object: "#cfd3dc", event: "#d9566b",
  other: "#7c8398",
});

let styled = false;

/* Mark the page as the Cloud Isles skin's, link its stylesheet once and dress the guide's button. */
export function ensureIslesStyles() {
  if (!ISLES || styled) { return; }
  styled = true;
  document.body.classList.add("skin-isles");
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = new URL("./isles.css", import.meta.url).href;
  document.head.appendChild(link);
  dressInfoButton(document.getElementById("legend-toggle"));
}

/* An element with a class and a translated text that follows the language (applyLang rewrites
   every [data-i18n] node). */
function said(tag, cls, key) {
  const node = document.createElement(tag);
  if (cls) { node.className = cls; }
  node.setAttribute("data-i18n", key);
  node.textContent = t(key);
  return node;
}

/* The guide's button: an "i" in the look's gold with its name written beside it, so the panel is
   easy to find in every view (on a phone the name folds away and the "i" stays). */
function dressInfoButton(btn) {
  if (!btn) { return; }
  btn.classList.add("isl-info");
  const old = btn.querySelector("svg");
  if (old) { old.remove(); }
  btn.prepend(isleInfoIcon());
  btn.appendChild(said("span", "isl-info-label", "isles.legend.open"));
}
