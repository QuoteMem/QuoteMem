/* Who is in the shop with the user (real-shop.js), and the list one chooses people from.

   createGuests({ street, seen, doorway, waiting, changed, moved }) → { enter(), ask(body),
   send(body, part), leave(out), step(dt, user), seat(looks), pose(body, spot, reduced), inside,
   members: those and whoever is on the way in, state(body) }.
   Everybody who walks along (real-meet.js) may come to the shop: SEATS of them are in here at a
   time, in the order they were asked, and the others wait on the pavement. They come through the
   door one after the other, look at what is laid out for them or at what is on show, and go on
   to something nearer when the user is far off.
   doorway: where they come in; waiting(n): n places on the pavement; seen(p): p is in the
   picture; changed(): somebody was asked in or out; moved(): somebody has passed the door.
   pose: who tries something on goes to `spot`, turns round once and stands there a while;
   without a spot they go on looking.

   roster(card, rows, { more }): the list. rows: [{ id, name, note, on, run, tick }]. */

import { t } from "./i18n.js";

export const SEATS = 4;
const FIRST_S = 1.3, NEXT_S = 1.1, HIDE_S = 2.5; // s to the door; a watched door holds them
//                                                  back for HIDE_S, all together
const LOOKS_S = 14, NEAR = 5; // s before what is theirs, and m the user goes on without them
const OUT_S = 12, SHORT = 5;  // s to the door and out; rows before "More"
const TURN_S = 3, STAND_S = 5; // s to turn round once in what is tried on, and to stand in it
const gap = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);

export function createGuests({ street, seen, doorway, waiting, changed, moved }) {
  let inside = [], coming = [], going = [], looks = new Map(), open = false, user = null, late = 0;
  let shelves = [];
  const looking = new Map(); // body → {at, left}: before what it looks at, and for how long yet
  const posing = new Map(); // body → {spot, t: turned, s: left to stand, w: waited for}
  const all = () => street.companions(), members = () => [...inside, ...coming.map((c) => c.body)];
  const reset = () => { inside = []; coming = []; going = []; looking.clear(); posing.clear(); };
  const aim = (b, y) => {
    if (b.post) { b.post.yaw = y; b.pause = 4; b.glance = 0; }
    if (b.place) { b.place.yaw = y; }
    (b.walk.goal?.() || b.walk).yaw = y;
  };

  // those on the pavement, each at a place of its own from the door on
  function queue() {
    const out = all().filter((b) => !members().includes(b) && !going.some((g) => g.body === b));
    if (!out.length) { return; }
    const at = waiting(out.length);
    out.forEach((b, i) => { const p = at[i] ?? at.at(-1); if (p) { street.hold(b, p); } });
  }
  function invite(body, wait) {
    street.hold(body); // it waits where it is until the door is free
    coming.push({ body, left: wait });
  }
  function enter() {
    open = true; reset();
    all().slice(0, SEATS).forEach((b, i) => invite(b, FIRST_S + i * NEXT_S));
    queue();
  }
  // One more comes in. With every seat taken the one who has been here longest makes room.
  function ask(body) {
    if (!open || !body || members().includes(body)) { return; }
    const was = going.some((g) => g.body === body);
    going = going.filter((g) => g.body !== body);
    if (members().length >= SEATS) { send(members()[0]); }
    if (was) { inside.push(body); settle(body); }
    else { invite(body, Math.max(0.5, (coming.at(-1)?.left ?? 0) + NEXT_S)); }
    changed();
  }
  // It goes out: to wait there, or (part) that is all for it.
  function send(body, part = false) {
    if (!all().includes(body)) { return; }
    const leaving = going.find((g) => g.body === body);
    if (leaving) { leaving.part ||= part; changed(); return; }
    if (!inside.includes(body)) { // it is out there already
      coming = coming.filter((c) => c.body !== body);
      if (part) { street.part(body); } else { queue(); }
    } else {
      inside = inside.filter((b) => b !== body);
      looking.delete(body); posing.delete(body);
      going.push({ body, part, left: OUT_S });
      street.hold(body, doorway());
    }
    changed();
  }
  function out({ body, part }) {
    moved?.();
    if (!part) { queue(); return; }
    const at = waiting(all().length).at(-1);
    if (at) { street.hold(body, at); }
    street.part(body);
  }
  function settle(body) {
    if (posing.has(body)) { return; }
    const was = looking.get(body), at = looks.get(body.id) ??
      (shelves.includes(was?.at) ? was.at : free(body, body.walk));
    if (at && was?.at !== at) { turn(body, at); }
  }
  function pose(b, spot, reduced) {
    if (!spot) {
      for (const o of b ? [b] : [...posing.keys()]) { if (posing.delete(o) && open && inside.includes(o)) { settle(o); } }
      return;
    }
    if (!open || !inside.includes(b)) { return; }
    looking.delete(b); street.hold(b, spot);
    if (reduced) { b.walk.put?.(spot.x, spot.z, spot.yaw); b.yaw = spot.yaw; b.placed = true; aim(b, spot.yaw); }
    posing.set(b, { spot, t: reduced ? TURN_S : 0, s: STAND_S, w: 0 });
  }
  function turn(body, at) { looking.set(body, { at, left: LOOKS_S }); street.hold(body, at); }
  // a place nobody else has, nearest to `p` and a step off the user
  function free(body, p) {
    const taken = [...looks.values(), user, ...[...looking].map(([b, l]) => b !== body && l.at)];
    return shelves.filter((s) => taken.every((o) => !o || gap(o, s) > 1.2))
      .sort((a, b) => gap(a, p) - gap(b, p))[0];
  }
  // whose piece lies where, and the places before everything else
  function seat(places, others = shelves) {
    looks = places; shelves = others;
    if (open) { inside.forEach(settle); }
  }
  function step(dt, walk) {
    if (!open) { return; }
    user = walk;
    const along = all(), gone = members().filter((b) => !along.includes(b));
    if (gone.length) { // out of the memories shown now
      inside = inside.filter((b) => along.includes(b));
      coming = coming.filter((c) => along.includes(c.body));
      going = going.filter((g) => along.includes(g.body));
      gone.forEach((b) => { looking.delete(b); posing.delete(b); });
    }
    const next = coming.find((c) => c.body.out !== false);
    if (!next) { late = 0; } else if (next.left > 0) {
      for (const c of coming) { if (c.body.out !== false) { c.left -= dt; } }
    } else {
      const at = doorway();
      late += dt;
      if (!seen(at) || late > HIDE_S) { // nobody appears before one's eyes
        coming = coming.filter((c) => c !== next); inside.push(next.body);
        late = 0;
        street.accompany(next.body, at);
        settle(next.body);
        moved?.();
      }
    }
    for (const g of [...going]) {
      g.left -= dt;
      if (g.left <= 0 || gap(g.body.walk, doorway()) < 0.7) {
        going = going.filter((o) => o !== g);
        out(g);
      }
    }
    for (const [b, p] of [...posing]) {
      if (p.t < TURN_S) {
        if ((b.walk.moving || gap(b.walk, p.spot) > 0.35) && (p.w += dt) < 7) { continue; }
        p.t = Math.min(TURN_S, p.t + dt); aim(b, p.spot.yaw + (p.t / TURN_S) * Math.PI * 2);
      } else if ((p.s -= dt) > 0) { aim(b, p.spot.yaw); }
      else { posing.delete(b); settle(b); }
    }
    for (const [body, look] of looking) { // seen: on to something near the user
      if (look.left > 0) { look.left -= body.walk.moving ? 0 : dt; continue; }
      const at = gap(body.walk, user) > NEAR && free(body, user);
      if (at && gap(at, user) + 1 < gap(body.walk, user)) { turn(body, at); }
    }
    if (gone.length) { changed(); }
  }
  // Everybody goes on with the user, who stands in the street again.
  function leave(places) {
    const mine = [...inside, ...going.filter((g) => !g.part).map((g) => g.body)];
    going.filter((g) => g.part).forEach(out);
    for (const b of all()) {
      const at = mine.includes(b) ? places[mine.indexOf(b) % places.length] : null;
      street.accompany(b, at);
    }
    open = false; reset();
  }
  return { enter, ask, send, leave, step, seat, pose,
    get inside() { return [...inside]; },
    get members() { return members(); },
    state: (b) => (inside.includes(b) ? "inside" : members().includes(b) ? "coming"
      : going.some((g) => g.body === b) ? "going" : all().includes(b) ? "waiting" : "") };
}

/* The list: one row for each, a button that says whether it is on. `more` keeps the long list
   open while the card is drawn again. */
export function roster(card, rows, more = { open: false }) {
  const list = document.createElement("div");
  list.className = "leaf-list"; list.setAttribute("role", "group");
  card.append(list);
  const row = ({ id, name, note = "", on, tick, run }) => {
    const el = document.createElement("button"), small = document.createElement("small");
    el.type = "button"; el.className = "leaf-row" + (tick ? " is-tick" : "");
    el.dataset.id = id;
    el.setAttribute("role", tick ? "checkbox" : "radio");
    el.setAttribute("aria-checked", String(Boolean(on)));
    el.append(name, small); small.textContent = note;
    el.addEventListener("click", run);
    list.append(el);
  };
  if (rows[0] && !rows[0].tick) { list.setAttribute("role", "radiogroup"); }
  const long = rows.length > SHORT + 1 && !more.open;
  (long ? rows.slice(0, SHORT) : rows).forEach(row);
  if (long) {
    const el = document.createElement("button");
    el.type = "button"; el.className = "is-quiet leaf-more";
    el.textContent = t("real.shop.more", { n: rows.length - SHORT });
    el.addEventListener("click", () => {
      more.open = true; el.remove();
      rows.slice(SHORT).forEach(row);
      list.children[SHORT]?.focus();
    });
    list.append(el);
  }
  return list;
}
