/* QuoteMem memory universe: the memories are asked for at once.

   data.js needs no other module, so this one runs while the rest of the page is still loading;
   main.js takes the answer when it is ready to draw. changedBefore is the console's "something
   changed" stamp as it stood before the graph was asked for: main.js compares it, so a forget
   made in between is not missed.

   It also lights the tab the address names: a look's own module keeps main.js waiting past the
   first picture of the page. */
import { loadGraph } from "./data.js";

function stamp() {
  try { return window.localStorage.getItem("quotemem.console.changed"); } catch (e) { return null; } // storage may be blocked
}
export const changedBefore = stamp();
export const graph = loadGraph();
graph.catch(() => { /* main.js reads the reason when it awaits it */ });

function lightTab() {
  const view = new URLSearchParams(window.location.hash.replace(/^#/, "")).get("view");
  const tabs = [...document.querySelectorAll(".view-tabs [role=tab]")];
  if (!tabs.some((tab) => tab.dataset.view === view)) { return; }
  tabs.forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.view === view)));
}
if (document.readyState === "loading") { document.addEventListener("readystatechange", lightTab, { once: true }); } else { lightTab(); }
