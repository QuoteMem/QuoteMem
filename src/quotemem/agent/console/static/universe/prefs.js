/* The demo service marks its own documents. Its browser state belongs to this tab. */
(function () {
  const sample = !!globalThis.document?.documentElement?.hasAttribute?.("data-demo");
  // The website's trial page: the sample with no service behind it (.github/release/trial.js).
  const trial = globalThis.QMTrial ?? null;
  // Only a paired phone uses the service's TLS listener. It looks and asks; changes that need the
  // computer have no route there (console/phone.py).
  const phone = !!trial || globalThis.location?.protocol === "https:";
  const prefix = "quotemem.sample.";
  const tabKey = key => sample ? prefix + key : key;
  const tab = Object.freeze({
    getItem: function (key) {
      try { return window.sessionStorage.getItem(tabKey(key)); } catch (error) { return null; }
    },
    setItem: function (key, value) {
      try { window.sessionStorage.setItem(tabKey(key), value); } catch (error) { /* unavailable */ }
    },
    removeItem: function (key) {
      try { window.sessionStorage.removeItem(tabKey(key)); } catch (error) { /* unavailable */ }
    }
  });
  globalThis.QMPrefs = Object.freeze({
    sample, phone, trial, tab,
    /* Where a place's files lie, from the page's address. */
    places: trial?.places ?? "../__twin/",
    /* The sign-in's page key (api.js): a computer keeps it for one tab, a phone for its 30 days. */
    pageKey() {
      const key = "quotemem.console.key";
      if (!phone) { return tab.getItem(key); }
      try { return window.localStorage.getItem(key); } catch (error) { return null; }
    },
    demo: () => import("./sample.js"),
    async openDemo(t, call) {
      // Open on the click, before loading the demo controls or starting the local service.
      const page = window.open("about:blank", "_blank");
      if (page) {
        page.opener = null;
        page.document.documentElement.lang = document.documentElement.lang;
        page.document.title = t("sample.name");
        const sheet = document.createElement("link");
        sheet.rel = "stylesheet";
        sheet.href = location.origin + "/console/universe/sample.css";
        page.document.head.appendChild(sheet);
        const message = document.createElement("strong");
        message.textContent = t("sample.opening");
        const progress = document.createElement("progress");
        progress.setAttribute("aria-label", message.textContent);
        page.document.body.className = "sample-opening";
        page.document.body.appendChild(message);
        page.document.body.appendChild(progress);
      }
      try {
        const demo = await this.demo();
        await demo.open(t, call, page);
      } catch (error) {
        if (page && !page.closed) { page.document.body.textContent = t("sample.open_error"); }
      }
    },
    resetSample() {
      try {
        const storage = window.sessionStorage;
        for (let i = storage.length - 1; i >= 0; i--) {
          const key = storage.key(i);
          if (key?.startsWith(prefix)) { storage.removeItem(key); }
        }
      } catch (error) { /* no changes are kept when storage is blocked */ }
    },
    getItem: function (key, fallback) {
      if (sample) {
        const value = tab.getItem(key);
        if (value !== null) { return value; }
        if (key === "quotemem.universe.skin") { return "real"; }
        return null;
      }
      try { return window.localStorage.getItem(key); }
      catch (error) { return fallback ? tab.getItem(key) : null; }
    },
    setItem: function (key, value, fallback) {
      if (sample) {
        if (value === null) { tab.removeItem(key); } else { tab.setItem(key, value); }
        return tab.getItem(key) === value;
      }
      try {
        if (value === null) { window.localStorage.removeItem(key); }
        else { window.localStorage.setItem(key, value); }
        return true;
      } catch (error) {
        if (fallback) { tab.setItem(key, value); }
        return false;
      }
    }
  });
})();
