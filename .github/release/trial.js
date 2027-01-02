/* The website's trial page: Parallel City with the sample memories, and no service behind it.

   trial_page.py puts this script first in the page. What the sample's own service answered then
   is kept beside it in trial.json, each answer under its route and its request. Nothing the page
   does can change a memory, and it sends nothing anywhere. */
(function () {
  const beside = new URL("trial.json", document.currentScript.src);
  const phone = matchMedia("(pointer: coarse)").matches; // as real-budget.js handheld()
  const words = {
    en: { get: "Get QuoteMem", short: "Download", site: "../" },
    zh: { get: "下载 QuoteMem", short: "下载", site: "../zh/" }
  };

  let kept = null;
  function answers() {
    kept ??= fetch(beside).then((file) => {
      if (!file.ok) { throw new Error("trial"); }
      return file.json();
    });
    kept.catch(() => { kept = null; }); // the next read asks again
    return kept;
  }

  /* The name of an answer: trial_page.py writes the same. */
  const nameOf = (route, body) =>
    route + (body ? " " + JSON.stringify(body, Object.keys(body).sort()) : "");

  globalThis.QMTrial = Object.freeze({
    /* Where a place's files lie: a phone has its own, smaller ones (trial_places.py). */
    places: phone ? "places/phone/" : "places/full/",

    async answer(route, body) {
      const found = (await answers())[nameOf(route, body)];
      // Whatever needs a service has none here. A figure's choice then stays in this tab.
      return new Response(JSON.stringify(found ?? { code: "trial" }),
        { status: found ? 200 : 501 });
    },

    /* The console's links lead to the website here. */
    mount(onLang, getLang) {
      const label = () => {
        const word = words[getLang()] || words.en;
        for (const a of document.querySelectorAll(".brand, #tab-list, #screen-link")) {
          a.href = word.site;
          for (const name of ["i18nAria", "i18nTitle"]) { delete a.dataset[name]; }
          a.title = word.get;
          a.setAttribute("aria-label", word.get);
        }
        for (const text of document.querySelectorAll("#tab-list span, #screen-link")) {
          delete text.dataset.i18n;
          text.textContent = text.closest("#tab-list") ? word.short : word.get;
        }
      };
      label();
      onLang(label);
    }
  });
})();
