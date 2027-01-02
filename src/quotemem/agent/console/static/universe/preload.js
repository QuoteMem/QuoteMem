/* QuoteMem: the files of the memory universe page, asked for ahead of time.

   The page's modules name each other, so a browser that reads them one by one needs a round trip
   for each step of that chain. This script runs first in the universe page's head and names every
   file the address asks for (its view, and the look the address or this viewer's last choice
   names) at once. On the console's own page it only defines QMUniverse.warm(), which fetches the
   same files into the browser's cache while the page is idle or the pointer is over a view's
   link, so the trip there finds them.

   GROUPS is the modules' import graph: "all" for every look and view, then what a view or a look
   adds, and what only a look's own view needs ("real web"). A test reads the modules and fails
   when a list and the graph differ.

   Every page of the console loads this file, so what they all do in one way stands here too: the
   notice of a running forget, the watch over the forget mark, and the reads that a running forget
   holds up. */
(function () {
  "use strict";
  var GROUPS = {
    "all": ["main.js", "early.js", "warm.js", "prefs.js", "skin.js", "i18n.js", "data.js",
      "common.js", "frames.js", "three.js",
      "home.js", "globe.js", "hues.js", "card.js", "people.js", "figures.js",
      "figure-cast.js", "figure-words.js", "figure-choice.js", "portraits.js", "keys.js",
      "sound.js", "sound-voices.js", "sound-drive.js", "assist.js", "assist-float.js", "guide.js", "together.js"],
    "web": ["web.js", "web-kit.js", "gather.js", "recall-query.js", "recall.js", "web.css"],
    "universe": ["universe.js", "universe.css"],
    "transit": ["transit.js", "transit-model.js", "transit.css"],
    "cosmos": [],
    "comic": ["comic.js", "comic.css"],
    "pixel": ["pixel.js", "pixel.css"],
    "isles": ["isles-skin.js", "isles-icons.js", "isles-universe.js", "isles-figures.js", "isles-env.js",
      "isles-layout.js", "isles.js", "isles.css"],
    "real": [],
    "palace": ["real-palace-lyon.js", "real-palace.js", "real-palace-plan.js", "real-palace-house.js",
      "real-palace-garden.js", "real-palace-rooms.js", "real-palace-furniture.js", "real-palace-upstairs.js", "real-palace-vaults.js",
      "real-palace-mood.js", "real-palace-loom.js", "real-palace-trains.js", "real-palace-jewels.js",
      "real-palace-silk.js", "real-palace-gowns.js",
      "real-palace-ornament.js", "real-palace-fresco.js", "real-palace-curtains.js", "real-palace-keys.js"],
    "cable": ["real-cable-lyon.js", "real-cable.js", "real-cable-model.js"],
    "real web": ["real.js", "real-places.js", "real-place-models.js", "photo-gps.js", "real-models.js",
      "place-frame.js", "real-env.js", "real-veg.js", "real-veg-grow.js", "real-people.js",
      "real-memory.js", "real-deck.js", "real-gait.js", "real-feet.js", "real-child.js",
      "real-walk.js", "real-roam.js", "real-eye.js", "real-poses.js", "real-stance.js",
      "real-input.js", "real-screen.js", "real-pad.js", "real-map.js", "real-city.js", "real-edge.js", "real-way.js", "real-way-lyon.js", "real-way-fronts.js", "real-fronts-geo.js", "real-fronts-mesh.js", "real-fronts-glsl.js", "real-fronts-lyon.js", "real-hall.js", "real-hall-lyon.js", "real-solid.js",
      "real-life.js", "real-merge.js",
      "real-boarding.js", "real-handover.js", "real-ride.js", "real-trips.js", "real-bikes.js",
      "real-cycle.js",
      "real-streets.js", "real-roads.js", "real-pickup.js", "real-passers.js",
      "real-bodies.js", "real-trunk.js", "real-cars.js", "real-hyper.js", "real-seat.js", "real-meet.js",
      "real-escort.js",
      "real-egg.js", "real-town.js",
      "real-town-tex.js", "real-town-glsl.js", "real-budget.js", "real-cull.js", "real-grow.js",
      "real-light.js", "real-post.js", "real-shadows.js",
      "three-gltf-loader.js", "three-hdr-loader.js",
      "three-skeleton-utils.js", "three-buffer-geometry-utils.js", "three-sun-light.js",
      "three-sun-light-shadow.js", "three-light-probe-grid-webgl.js",
      "three-light-probe-grid-utils.js"],
  };
  var LOOKS = ["cosmos", "comic", "pixel", "isles", "real"];
  var VIEWS = ["web", "universe", "transit"];
  var script = document.currentScript;
  var base = script.src.replace(/[^/]*$/, "");
  // This script runs before prefs.js. The sample keeps its look in this tab.
  var sample = !!globalThis.document?.documentElement?.hasAttribute?.("data-demo");
  var prefix = sample ? "quotemem.sample." : "";

  /* The look as skin.js reads it: the address, else this viewer's choice, else the default. */
  function lookNow(hash) {
    var asked = hash.get("skin");
    if (LOOKS.indexOf(asked) < 0) {
      try {
        var storage = sample ? window.sessionStorage : window.localStorage;
        asked = storage.getItem(prefix + "quotemem.universe.skin");
      } catch (e) { asked = null; }
    }
    if (LOOKS.indexOf(asked) >= 0) { return asked; }
    return sample ? "real" : "cosmos";
  }

  function files(look, view) {
    return GROUPS.all.concat(GROUPS[look], GROUPS[view], GROUPS[look + " " + view] || []);
  }

  /* Into the browser's cache, one after another and once each, so the page it runs on comes first.
     A versioned address is kept for good; nothing is kept in this page. */
  var asked = {};
  var queue = [];
  var busy = false;
  var paused = false;
  // WebKit can cancel a fetch before pagehide and reject every new request from the
  // departing page. Keep the remaining files for a later hover if the viewer returns.
  function pauseWarm() { paused = true; }
  function next() {
    if (busy || paused || !queue.length) { return; }
    busy = true;
    var done = function () { busy = false; next(); };
    window.fetch(base + queue.shift(), { priority: "low" })
      .then(function (answer) { return answer.arrayBuffer(); }).then(done, done);
  }
  function warm(view) {
    paused = false;
    var look = lookNow(new URLSearchParams(""));
    ["app.css"].concat(files(look, VIEWS.indexOf(view) < 0 ? "web" : view)).forEach(function (name) {
      if (!asked[name]) { asked[name] = true; queue.push(name); }
    });
    next();
  }

  /* The universe page itself: the links go into its head before any module runs. */
  function now() {
    var hash = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    var view = hash.get("view");
    var look = lookNow(hash);
    if (look === "real" && (!view || view === "web")) {
      document.documentElement?.classList?.add("city-entry");
      var sky = document.createElement("link");
      sky.rel = "preload";
      sky.setAttribute("as", "image");
      sky.href = base + "../place-dawn.svg";
      document.head.appendChild(sky);
    }
    files(look, VIEWS.indexOf(view) < 0 ? "web" : view).forEach(function (name) {
      var link = document.createElement("link");
      if (/\.css$/.test(name)) { link.rel = "preload"; link.setAttribute("as", "style"); } else { link.rel = "modulepreload"; }
      link.href = base + name;
      document.head.appendChild(link);
    });
  }

  /* Another look loads the universe page again. Where the browser can, the old picture stands until the
     new one is drawn (at most HOLD_MAX_MS, then the loading screen shows), and fades into it. Here,
     not in main.js: the page is revealed before that module has run when its look's own module is
     still loading. */
  var HOLD_MAX_MS = 2000;
  var HOLD_FADE_MS = 200;
  var switched = false;
  var revealed = null; // the browser's transition into this page
  var dropped = false;
  var drawn = null;
  var picture = new Promise(function (resolve) { drawn = resolve; });
  function holdOldPicture(transition) {
    transition.types.add("look"); // app.css: the old picture on top, neither of the two moving by itself
    transition.ready.then(function () {
      function fade(from, to, duration) {
        return document.documentElement.animate({ opacity: [from, to] },
          { pseudoElement: "::view-transition-old(root)", duration: duration, fill: "both" });
      }
      var held = fade(1, 1, HOLD_MAX_MS);
      Promise.race([picture, held.finished]).then(function () { fade(1, 0, HOLD_FADE_MS); held.cancel(); }, function () { /* already over */ });
    }, function () { /* no transition: the page simply shows itself */ });
  }
  function wireHold() {
    try {
      var key = prefix + "quotemem.universe.switched";
      switched = window.sessionStorage.getItem(key) === "1";
      window.sessionStorage.removeItem(key);
    } catch (e) { switched = false; } // storage may be blocked
    window.addEventListener("pagereveal", function (ev) {
      revealed = ev.viewTransition || null;
      if (!revealed) { return; }
      // A fast second navigation can abort the reveal before the first frame.
      // Observe ready even on ordinary arrivals, where there is no animation to start.
      revealed.ready.catch(function () { /* the page is already visible */ });
      if (dropped) { drop(); } else if (switched && revealed.types) { holdOldPicture(revealed); }
    });
  }
  /* The page is being emptied (a memory was forgotten, main.js clearAndReload): the picture of the
     page before, which may show it too, goes at once, without its fade. */
  function drop() {
    dropped = true;
    if (!revealed) { return; }
    revealed.ready.then(null, function () { /* it had not begun */ });
    revealed.skipTransition();
  }

  var here = script.hasAttribute("data-now");
  if (here) { wireHold(); }
  /* The list and both graph views share this script and the same notice. */
  function pendingForget(page) { return !!page && page.pending_forget === true; }

  /* The forget mark (graph_mark) moves with every forget made anywhere. A visible page looks at it
     every MARK_EVERY_MS, one wait after the last look ended, and at once when it is shown again.
     `look` reads the mark and acts on it. Returns the function that looks now, on a hidden page
     too: a page that reads something while it is hidden needs the mark of that moment. */
  var MARK_EVERY_MS = 5000;
  function watchMark(look) {
    var timer, looking = false, again = false;
    function now() {
      if (looking) { again = true; return; }
      window.clearTimeout(timer);
      looking = true;
      new Promise(function (resolve) { resolve(look()); }).then(next, next);
    }
    function inView() { if (document.visibilityState !== "hidden") { now(); } }
    function next() {
      looking = false;
      if (again) { again = false; now(); return; }
      timer = window.setTimeout(inView, MARK_EVERY_MS);
    }
    document.addEventListener("visibilitychange", inView);
    next();
    return now;
  }

  /* Whether what was read at `held.at`, under `held.mark`, is to be read again after a look that
     answered `now`: when the mark has moved. A running forget moves it with each of its steps, and
     what is read while it runs (`held.during`) already leaves out all it takes: that is read again
     when the forget has ended, or after MARK_STEPS_MS, which also bounds how long a second forget
     made meanwhile stays unseen. */
  var MARK_STEPS_MS = 25000;
  function markStale(held, now) {
    if (held.during && !pendingForget(now)) { return true; }
    return now.mark !== held.mark && (!held.during || Date.now() - held.at >= MARK_STEPS_MS);
  }

  /* Retry a busy read after Retry-After seconds at the earliest. During a forget only
     the mark is cheap to read. Ask for the data again when it ends or after MARK_STEPS_MS.
     A slow read tells the view whether a forget runs. The view can stop it with false. */
  var REFUSED_MOST = 3;
  var REFUSED_WAIT_MS = 800;
  function heldUp(refusal) {
    return refusal.code === "photos_settling" ||
      (refusal.status === 429 && refusal.code !== "provider_unavailable");
  }
  async function delivered(read, look, told) {
    var refused = 0, wait = REFUSED_WAIT_MS;
    function answer() {
      if (!told) { return read(); }
      var here = false, slow = window.setTimeout(async function () {
        var seen = await look?.();
        if (!here) { told(pendingForget(seen)); }
      }, REFUSED_WAIT_MS);
      return read().finally(function () { here = true; window.clearTimeout(slow); });
    }
    async function runs(refusal) {
      var running = pendingForget(await look?.());
      if (told && told(running) === false) { throw refusal; }
      return running;
    }
    for (;;) {
      try { return await answer(); } catch (refusal) {
        if (!heldUp(refusal)) { throw refusal; }
        var since = Date.now(), running = pendingForget(await look?.());
        if (!running && ++refused > REFUSED_MOST) { throw refusal; }
        var remaining = (refusal.retryAfter || 0) * 1000, delay = wait;
        do {
          await new Promise(function (resolve) { window.setTimeout(resolve, delay); });
          remaining -= delay;
          running = await runs(refusal);
          wait = Math.min(2 * wait, MARK_EVERY_MS);
          delay = running && Date.now() - since < MARK_STEPS_MS ? wait : remaining;
        } while (delay > 0);
      }
    }
  }

  window.QMUniverse = { pendingForget: pendingForget, delivered: delivered,
    watchMark: watchMark, markStale: markStale, groups: GROUPS, files: files, warm: warm, pauseWarm: pauseWarm,
    switched: switched, drawn: function () { drawn(); }, drop: drop };
  if (here) { now(); }
})();
