/* QuoteMem memory universe: the right-hand card for a selected memory or entity.
   Built with createElement and textContent only; the user's own words get the console's
   amber rule. Everything is read "as of" the shell's current time (state.time; the moment's
   `at` in the Web view): nothing after it is shown as if it had happened. Quotes and history
   after that time sit in a collapsed "Later" section, and the counts and dates are those of
   the scrubbed time.

   The card is rebuilt only when what it says changes (the selection, the language, or a time
   step that changes its status, quotes, history or list); otherwise a time step updates the
   strength meter and the dates in place. A rebuild keeps the scroll position and the keyboard
   focus, so the card stays usable while time plays. */

import { t, tn, formatDate, formatDateTime, memoryDate, number } from "./i18n.js";
import { strength, statusAt, typeColor, entityHues, ownAt } from "./common.js";
import { personActions } from "./people.js";
import { openAssistant } from "./assist.js";
import { ISLES, REAL } from "./skin.js";
import { choose, chosen, lastChosen, PET_FIRST } from "./figure-choice.js";
import { preview } from "./figures.js";
import { photoIndex, photoShape, photoThumbs, toConsole } from "./data.js";

// the Cloud Isles skin: the subjects' type icons on their chips, as on the name plates (isles-icons.js)
const ISLE_ICONS = ISLES ? await import("./isles-icons.js") : null;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) { cls.split(" ").forEach((c) => c && node.classList.add(c)); }
  if (text !== undefined && text !== null) { node.textContent = String(text); }
  return node;
}

function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }

function asOf(state) { return state.view === "web" ? state.moment.at : state.time; }

function chip(text, cls) { return el("span", "chip " + (cls || ""), text); }

function linkButton(text, onClick, cls, fkey) {
  const b = el("button", "link-btn " + (cls || ""), text);
  b.type = "button";
  if (fkey) { b.dataset.fkey = fkey; }
  b.addEventListener("click", onClick);
  return b;
}

/* The card's back stack: the subjects and memories the card showed before a link inside it
   moved it on. A link in the card goes through history.go (the card it leaves is pushed);
   any other change of the selection (a planet, the entity picker, a pick, a station, Esc or
   the close button) empties it. history.back() reopens the last one exactly as clicking it
   would: through state.select, so the card and the view's focus follow as usual. The history
   follows the selection on its own subscription, so create it before anything else listens
   to "select" (the card reads it while it renders). */
export const BACK_DEPTH = 30;
const histories = new WeakMap(); // state → its card history

export function createCardHistory(state, depth = BACK_DEPTH) {
  const stack = [];
  let inCard = false; // the selection is changing because of the card itself
  const sameAs = (a, b) => Boolean(a && b && a.kind === b.kind && a.id === b.id);
  function move(target) {
    inCard = true;
    try { state.select(target); } finally { inCard = false; }
  }
  state.on("select", (sel) => { if (!inCard || !sel) { stack.length = 0; } });
  const history = {
    get depth() { return stack.length; },
    peek() { return stack.length ? stack[stack.length - 1] : null; },
    go(target) {
      const from = state.selection;
      if (!target || sameAs(from, target)) { return; }
      if (from) { stack.push({ kind: from.kind, id: from.id }); }
      move(target);
      // a target the data does not know leaves the selection as it was: forget the push
      if (from && sameAs(state.selection, from)) { stack.pop(); return; }
      if (stack.length > depth) { stack.splice(0, stack.length - depth); }
    },
    back() {
      while (stack.length) {
        const prev = stack.pop();
        move(prev);
        if (sameAs(state.selection, prev)) { return true; } // else it is gone from the data: try the one before
      }
      return false;
    },
  };
  histories.set(state, history);
  return history;
}

/* Move the card from inside it: through the back stack when the page keeps one. */
function go(state, target) {
  const history = histories.get(state);
  if (history) { history.go(target); } else { state.select(target); }
}

function entityChip(state, id) {
  const e = state.data.entity(id);
  const b = linkButton(state.data.displayName(id), () => go(state, { kind: "entity", id }), "entity-chip", "ent:" + id);
  const dot = el("span", "dot");
  dot.dataset.type = e ? e.type : "other";
  if (ISLE_ICONS) { b.prepend(ISLE_ICONS.isleIcon(e ? e.type : "other", "isl-icon isl-chip-icon")); }
  // the chip wears the entity's identity hue (its rim, label swatch, arcs and strand ends)
  const hue = entityHues(state.data).css.get(id);
  if (hue) { dot.style.backgroundColor = hue; dot.style.boxShadow = `0 0 6px ${hue}`; b.style.borderColor = `${hue}66`; }
  b.prepend(dot);
  return b;
}

/* What the back arrow names: a subject's name, or a memory's statement cut short. */
export function backName(state, target) {
  if (target.kind === "entity") { return state.data.displayName(target.id); }
  const m = state.data.memory(target.id);
  const text = m ? m.statement : "";
  return text.length > 28 ? text.slice(0, 27).trimEnd() + "…" : text;
}

/* The back arrow, at the head of the card's top row while the back stack holds something. */
function backButton(state) {
  const history = histories.get(state);
  const target = history ? history.peek() : null;
  if (!target) { return null; }
  const label = t("card.back", { name: backName(state, target) });
  const b = el("button", "icon-btn card-back");
  b.type = "button";
  b.dataset.fkey = "back";
  b.title = label;
  b.setAttribute("aria-label", label);
  b.appendChild(el("span", "back-mark", "←"));
  b.addEventListener("click", () => history.back());
  return b;
}

function header(panel, state, kindLabel, chips, onClose) {
  const top = el("div", "card-top");
  const back = backButton(state);
  if (back) { top.appendChild(back); }
  const labels = el("div", "card-labels");
  labels.append(el("span", "card-kind", kindLabel), ...chips);
  top.appendChild(labels);
  // Phones: the card opens as a half-height sheet; this expands it (hidden on wide screens).
  const grow = el("button", "icon-btn card-grow");
  grow.type = "button";
  grow.dataset.fkey = "grow";
  const expanded = panel.classList.contains("is-expanded");
  grow.setAttribute("aria-expanded", String(expanded));
  grow.setAttribute("aria-label", t(expanded ? "card.collapse" : "card.expand"));
  grow.appendChild(el("span", "grow-mark", expanded ? "▾" : "▴"));
  grow.addEventListener("click", () => {
    const on = !panel.classList.contains("is-expanded");
    panel.classList.toggle("is-expanded", on);
    grow.setAttribute("aria-expanded", String(on));
    grow.setAttribute("aria-label", t(on ? "card.collapse" : "card.expand"));
    grow.firstChild.textContent = on ? "▾" : "▴";
  });
  top.appendChild(grow);
  const close = el("button", "icon-btn card-close");
  close.type = "button";
  close.dataset.fkey = "close";
  close.setAttribute("aria-label", t("card.close"));
  close.appendChild(el("span", "close-x", "×"));
  close.addEventListener("click", onClose);
  top.appendChild(close);
  panel.appendChild(top);
}

function section(panel, title) {
  const box = el("section", "card-section");
  box.appendChild(el("h3", "card-h", title));
  panel.appendChild(box);
  return box;
}

/* A collapsed "Later" section: what happens after the scrubbed time. */
function later(parent, count, fkey) {
  const box = el("details", "card-later");
  const sum = el("summary", "card-later-sum", `${t("card.later")} · ${tn("card.later_n", count)}`);
  sum.dataset.fkey = fkey;
  box.appendChild(sum);
  parent.appendChild(box);
  return box;
}

/* Who said a quote: a named speaker (another person in a pasted conversation) first, else the
   assistant, else the user. */
function speakerOf(q) {
  if (q.speaker) { return q.speaker; }
  return q.role === "assistant" ? t("card.assistant") : t("entity.you");
}

/* The user's own words: a user (or unknown) role and no other speaker. */
function ownWords(q) { return (q.role === "user" || q.role === null || q.role === undefined) && !q.speaker; }

function quoteBlock(q, future) {
  const fig = el("figure", "quote" + (future ? " is-future" : ""));
  // whose words these are, for a skin that draws them apart (the comic: a balloon or a narration box)
  fig.dataset.voice = ownWords(q) ? "own" : q.role === "assistant" && !q.speaker ? "assistant" : "other";
  fig.appendChild(el("blockquote", "quote-text", q.text));
  const meta = el("figcaption", "quote-meta");
  meta.appendChild(el("span", "quote-who", speakerOf(q)));
  if (q.said_at_ms !== null) { meta.appendChild(el("span", null, formatDateTime(q.said_at_ms))); }
  fig.appendChild(meta);
  return fig;
}

function meter(value) {
  const bar = el("div", "meter");
  bar.setAttribute("role", "img");
  const fill = el("div", "meter-fill");
  bar.appendChild(fill);
  setMeter(bar, value);
  return bar;
}
function setMeter(bar, value) {
  const pct = Math.round(value * 100);
  bar.setAttribute("aria-label", `${pct}%`);
  bar.firstChild.style.width = `${pct}%`; // CSSOM, allowed by the CSP
}

function memoryEvents(m) {
  const events = [{ at: m.told_at_ms, text: "card.hist.made" }];
  m.quotes.slice(1).forEach((q) => { if (q.said_at_ms !== null) { events.push({ at: q.said_at_ms, text: "card.hist.said" }); } });
  m.status_history.slice(1).forEach((h2) => events.push({ at: h2.from_ms, text: "card.hist." + h2.status }));
  return events.sort((a, b) => a.at - b.at);
}

/* The Cloud Isles skin: a plank or plaza tile holding several memories (state.bucket, set by the
   Memory web when one is clicked) lists them, oldest first, each with its date and its state's
   plank colour; a row selects that memory and the list stays while one of its memories is shown. */
function isleBucketIds(state, m) {
  const b = ISLES ? state.bucket : null;
  return b && Array.isArray(b.ids) && b.ids.length > 1 && b.ids.includes(m.id) ? b : null;
}

function isleBucketList(panel, state, b, at) {
  const box = el("section", "isl-bucket");
  const shown = b.ids.map((id) => state.data.memory(id)).filter((mm) => mm && mm.created_at_ms <= at);
  box.appendChild(el("p", "isl-bucket-title",
    tn(b.plaza ? "isles.bucket.tile" : "isles.bucket.plank", shown.length)));
  const list = el("ol", "isl-bucket-list");
  shown.forEach((mm) => {
    const status = statusAt(mm, at);
    const li = el("li");
    const row = el("button", "isl-bucket-item");
    row.type = "button";
    row.dataset.fkey = "bucket:" + mm.id;
    row.dataset.state = status === "past" ? "past" : status === "possibly_outdated" ? "outdated"
      : ownAt(mm, at) ? "own" : "current"; // the planks' own-words rule (common.js), as of the time shown
    if (mm.id === state.selection.id) { row.setAttribute("aria-current", "true"); }
    row.appendChild(el("span", "isl-bucket-date", memoryDate(mm)));
    row.appendChild(el("span", null, mm.statement));
    row.addEventListener("click", () => go(state, { kind: "memory", id: mm.id }));
    li.appendChild(row);
    list.appendChild(li);
  });
  box.appendChild(list);
  panel.appendChild(box);
}

/* What the memory card says at `at`, as a key: a change means a rebuild. */
function memoryKey(state, m, at) {
  const st = strength(m, at);
  const said = m.quotes.filter((q) => q.said_at_ms !== null && q.said_at_ms <= at).length;
  const events = memoryEvents(m).filter((ev) => ev.at <= at).length;
  const next = m.superseded_by ? state.data.memory(m.superseded_by) : null;
  const bucket = isleBucketIds(state, m);
  return `m|${m.id}|${st ? st.status : "-"}|${said}|${events}|${next && next.created_at_ms <= at ? 1 : 0}`
    + (bucket ? `|${bucket.ids.join(",")}` : "") + `|tg:${togetherOf(state, m).join(",")}`;
}

/* The other memories the selected one's message formed, once its neighbourhood answer came
   (together.js); none before, and none when the message formed only this one. */
function togetherOf(state, m) {
  const tg = state.together;
  return tg && tg.id === m.id ? tg.ids.filter((id) => state.data.memory(id)) : [];
}

/* One line under the title: how many more memories the same message formed. A click moves the
   card on to the next of them (round the message), through the card's back stack. */
function togetherLine(panel, state, m) {
  const n = togetherOf(state, m).length;
  if (!n) { return; }
  const p = el("p", "card-together");
  p.appendChild(linkButton(tn("card.together", n), () => {
    const id = state.together && state.together.id === m.id ? state.together.next() : null;
    if (id) { go(state, { kind: "memory", id }); }
  }, "together-link", "together"));
  panel.appendChild(p);
}

function memoryCard(panel, state, m, onClose) {
  const at = asOf(state);
  const st = strength(m, at);
  const status = statusAt(m, at);
  const anchors = state.data.anchors(m);
  const refs = {};
  header(panel, state, t(anchors.length > 1 ? "card.shared_memory" : "card.memory"), [
    chip(t("kind." + m.kind), "chip-kind"),
    chip(status ? t("status." + status) : t("status.not_yet"), "chip-status status-" + (status || "not_yet")),
  ], onClose);

  const h = el("h2", "card-title", m.statement);
  h.id = "card-heading";
  panel.appendChild(h);
  togetherLine(panel, state, m);
  const bucket = isleBucketIds(state, m);
  if (bucket) { isleBucketList(panel, state, bucket, at); }

  // The user's words said by now; the rest under "Later".
  const words = section(panel, t("card.words"));
  const said = m.quotes.filter((q) => q.said_at_ms === null || q.said_at_ms <= at);
  const after = m.quotes.filter((q) => q.said_at_ms !== null && q.said_at_ms > at);
  said.forEach((q) => words.appendChild(quoteBlock(q, false)));
  if (m.source_removed && !m.quotes.length) { words.appendChild(el("p", "card-note", t("card.source_removed"))); }
  // "Said N times" counts the user's own messages only (not the assistant's, not another speaker's).
  const count = said.filter(ownWords).length;
  if (st && count) { words.appendChild(el("p", "card-note", tn("card.said", count))); }
  if (after.length) {
    const box = later(words, after.length, "later-words");
    after.forEach((q) => box.appendChild(quoteBlock(q, true)));
  }
  photoStrip(panel, state);

  if (st) {
    const s = section(panel, t("card.strength"));
    const row = el("div", "strength-row");
    refs.meter = meter(st.value);
    row.appendChild(refs.meter);
    refs.num = el("span", "strength-num", number(Math.round(st.value * 100) / 100));
    row.appendChild(refs.num);
    s.appendChild(row);
    refs.parts = el("p", "card-note", "");
    s.appendChild(refs.parts);
  } else {
    panel.appendChild(el("p", "card-note", t("card.not_yet")));
  }

  const about = section(panel, t("card.about"));
  const chips = el("div", "chip-row");
  anchors.forEach((id) => chips.appendChild(entityChip(state, id)));
  about.appendChild(chips);

  // Back to the console's memory table, with this memory's detail open (same tab: the sign-in stays;
  // framed over the console, the console closes the frame and opens it, data.js toConsole).
  const actions = el("div", "card-actions");
  if (!QMPrefs.trial) { // no table and no assistant behind the trial page
    actions.appendChild(linkButton(t("card.open_table"), () => openMemory(m), "btn ghost", "table"));
    // Ask the assistant about this memory, here: its panel opens beside the view (assist.js).
    actions.appendChild(linkButton(t("card.ask"), () => {
      openAssistant({ memoryId: m.id, label: m.statement, saidMs: m.told_at_ms, title: t("card.ask") });
    }, "btn card-ask", "ask"));
    panel.appendChild(actions);
  }

  // Dates as of now: last confirmed and last changed never look past the scrubbed time.
  const events = memoryEvents(m);
  const past = events.filter((ev) => ev.at <= at);
  const future = events.filter((ev) => ev.at > at);
  const dates = el("dl", "card-dates");
  const row = (k, v) => { dates.appendChild(el("dt", null, k)); const dd = el("dd", null, v); dates.appendChild(dd); return dd; };
  if (m.event_granularity) {
    row(t("card.when"), m.event_granularity === "hour" ? formatDateTime(m.event_at_ms) : formatDate(m.event_at_ms, m.event_granularity));
  }
  if (m.told_at_ms <= at) { row(t("card.made"), formatDateTime(m.told_at_ms)); }
  if (st && m.told_at_ms <= at) {
    refs.confirmed = row(t("card.confirmed"), formatDate(st.lastConfirmedMs));
    row(t("card.updated"), formatDate(past[past.length - 1].at));
  }
  panel.appendChild(dates);

  const hist = section(panel, t("card.history"));
  const list = el("ol", "history");
  past.forEach((ev) => {
    const li = el("li");
    li.appendChild(el("span", "history-date", formatDate(ev.at)));
    li.appendChild(el("span", null, t(ev.text)));
    list.appendChild(li);
  });
  hist.appendChild(list);
  m.supersedes.forEach((id) => {
    const old = state.data.memory(id);
    if (!old) { return; }
    const p = el("p", "card-link");
    p.appendChild(el("span", "card-link-label", `${t("card.replaces")} (${t("card.relation." + (m.relation || "update"))})`));
    p.appendChild(linkButton(old.statement, () => go(state, { kind: "memory", id }), "", "mem:" + id));
    hist.appendChild(p);
  });
  const next = m.superseded_by ? state.data.memory(m.superseded_by) : null;
  const nextLater = next && next.created_at_ms > at;
  if (future.length || nextLater) {
    const box = later(hist, future.length + (nextLater ? 1 : 0), "later-history");
    const flist = el("ol", "history");
    future.forEach((ev) => {
      const li = el("li", "is-future");
      li.appendChild(el("span", "history-date", formatDate(ev.at)));
      li.appendChild(el("span", null, t(ev.text)));
      flist.appendChild(li);
    });
    box.appendChild(flist);
    if (nextLater) { box.appendChild(replacedBy(state, next)); }
  }
  if (next && !nextLater) { hist.appendChild(replacedBy(state, next)); }

  const update = (s2) => {
    const now = asOf(s2);
    const cur = strength(m, now);
    if (!cur || !refs.meter) { return; }
    setMeter(refs.meter, cur.value);
    refs.num.textContent = number(Math.round(cur.value * 100) / 100);
    refs.parts.textContent = t("card.strength_parts", {
      quotes: number(Math.round(cur.fQuotes * 100) / 100),
      recency: number(Math.round(cur.fRecency * 100) / 100),
      status: number(cur.weight),
    });
    if (refs.confirmed) { refs.confirmed.textContent = formatDate(cur.lastConfirmedMs); }
  };
  update(state);
  return update;
}

function replacedBy(state, next) {
  const p = el("p", "card-link");
  p.appendChild(el("span", "card-link-label", `${t("card.replaced_by")} (${t("card.relation." + (next.relation || "update"))})`));
  p.appendChild(linkButton(next.statement, () => go(state, { kind: "memory", id: next.id }), "", "mem:" + next.id));
  return p;
}

function entityFacts(state, e, at) {
  const { data } = state;
  const mine = data.memoriesOf(e.id).filter((m) => m.created_at_ms <= at);
  const counts = { current: 0, past: 0, possibly_outdated: 0 };
  mine.forEach((m) => { counts[statusAt(m, at)] += 1; });
  const strongest = mine.map((m) => ({ m, s: strength(m, at).value })).sort((a, b) => b.s - a.s).slice(0, 5);
  const partners = Array.from(data.partners(e.id, at).entries()).sort((a, b) => b[1] - a[1]).slice(0, 12);
  const decisions = e.type === "person" && e.id !== "user" && state.figures?.user
    && mine.length > 0 && at >= data.now && Number.isSafeInteger(data.raw.scope_seq);
  return { mine, counts, strongest, partners, decisions };
}

function entityKey(state, e, at) {
  const f = entityFacts(state, e, at);
  return `e|${e.id}|${f.mine.length}|${f.counts.current}|${f.counts.past}|${f.counts.possibly_outdated}|` +
    `${f.strongest.map((x) => x.m.id).join(",")}|${f.partners.map(([id, n]) => id + n).join(",")}|` +
    `${figuresOf(state, e) ? 1 : 0}|${f.decisions ? 1 : 0}`;
}

/* The figures the look has for the person on the card (figures.js), where the view shown draws people:
   { count, index, auto }, or null. Parallel City draws them in the Memory web only. */
function figuresOf(state, e) {
  if (!state.figures || !["user", "person", "pet"].includes(e.type)) { return null; }
  if (state.view !== "web" && (state.view !== "universe" || REAL)) { return null; }
  const now = state.figures.figures(e.id);
  return now && (now.count > 1 || e.type === "pet") ? now : null;
}

/* Keep the buttons and status in place when the figure changes. */
function figureRow(panel, state, e) {
  const row = el("div", "card-figure");
  row.setAttribute("role", "group");
  row.setAttribute("aria-label", t("card.figure"));
  const count = el("span", "figure-n");
  const note = el("span", "figure-note", t("card.figure.random"));
  note.id = "figure-note";
  note.setAttribute("aria-hidden", "true"); // read once, as the group's description
  const said = el("span", "sr-only"); // speaks after a press only
  said.setAttribute("role", "status");
  const pet = e.type === "pet";
  const look = state.figures.look();
  const initial = figuresOf(state, e);
  const set = (n) => {
    choose(state.figures.user, e.id, look, n === null || !pet ? n : PET_FIRST + n);
    const now = figuresOf(state, e);
    if (!now) { return; }
    update();
    const status = t(n === null ? "card.figure.auto_now" : "card.figure.now",
      { n: number(now.index + 1), count: number(now.count) });
    said.textContent = pet ? status + " · " + picks[now.index].title : status;
  };
  const step = (by, mark, key) => {
    const b = el("button", "icon-btn");
    b.type = "button";
    b.dataset.fkey = key;
    b.title = t("card." + key);
    b.setAttribute("aria-label", b.title);
    b.appendChild(el("span", "figure-mark", mark));
    b.addEventListener("click", () => {
      const now = figuresOf(state, e);
      if (now) { set((now.index + by + now.count) % now.count); }
    });
    return b;
  };
  const auto = el("button", "chip figure-auto", t("card.figure.auto"));
  auto.type = "button";
  auto.dataset.fkey = "figure.auto";
  auto.addEventListener("click", () => set(null));
  const pictures = el("div", "figure-pictures");
  const named = pet && look === "real";
  if (named) { pictures.classList.add("figure-named"); }
  const columns = Math.min(initial.count, look === "real" && !pet ? 5 : 6);
  pictures.style.gridTemplateColumns = "repeat(" + columns + ", minmax(0, 1fr))";
  const picks = Array.from({ length: initial.count }, (_, index) => {
    const { key, position } = preview(look, initial.species, index);
    const b = el("button", "figure-pick");
    b.type = "button";
    b.dataset.fkey = "figure.pick-" + index;
    b.title = t(key);
    b.setAttribute("aria-label", b.title);
    const picture = el("span", "figure-picture");
    picture.style.backgroundPosition = position;
    b.appendChild(picture);
    if (named) { b.appendChild(el("span", "figure-name", b.title)); }
    b.addEventListener("click", () => set(index));
    pictures.appendChild(b);
    return b;
  });
  function update() {
    const now = figuresOf(state, e);
    if (!now) { return; }
    count.textContent = `${number(now.index + 1)} / ${number(now.count)}`;
    const automatic = e.id === "user"
      ? chosen(state.figures.user, e.id, state.figures.look()) === null
      : lastChosen(state.figures.user, e.id) === null;
    auto.setAttribute("aria-pressed", String(automatic));
    picks.forEach((b, i) => b.setAttribute("aria-pressed", String(now.index === i)));
    const random = e.type === "person" && automatic && state.figures.words(e.id) === undefined
      && !now.child;
    if (random && !note.parentNode) {
      row.appendChild(note);
      row.setAttribute("aria-describedby", note.id);
    } else if (!random && note.parentNode) {
      row.removeAttribute("aria-describedby");
      row.removeChild(note);
    }
  }
  row.appendChild(el("span", "figure-label", t("card.figure")));
  if (initial.count > 1) {
    row.append(step(-1, "‹", "figure.prev"), count, step(1, "›", "figure.next"));
  }
  row.append(auto, said, pictures);
  update();
  panel.appendChild(row);
  return update;
}

function entityCard(panel, state, e, onClose) {
  const at = asOf(state);
  const { data } = state;
  const typeChip = chip(t("type." + e.type), "chip-type type-" + e.type);
  if (ISLE_ICONS) { typeChip.prepend(ISLE_ICONS.isleIcon(e.type, "isl-icon isl-chip-icon")); }
  header(panel, state, t("card.entity"), [typeChip], onClose);
  const h = el("h2", "card-title card-title-entity", data.fullName(e.id)); // the full name: labels are cut
  h.id = "card-heading";
  const swatch = el("span", "swatch");
  swatch.dataset.type = e.type;
  h.prepend(swatch);
  panel.appendChild(h);

  const primary = e.id === "user" ? null : data.primaryText(e);
  const others = e.names.filter((n) => n.name !== primary);
  if (others.length) {
    const p = el("p", "card-names");
    p.appendChild(el("span", "card-names-label", t("card.names") + " "));
    others.forEach((n, i) => {
      if (i) { p.appendChild(document.createTextNode(" · ")); }
      p.appendChild(el("span", n.kind === "former" ? "name-former" : "", n.kind === "former" ? `${n.name} (${t("card.former")})` : n.name));
    });
    panel.appendChild(p);
  }

  const f = entityFacts(state, e, at);
  panel.appendChild(el("p", "card-note", t("card.counts", {
    current: number(f.counts.current), past: number(f.counts.past), outdated: number(f.counts.possibly_outdated),
  })));

  const actions = el("div", "card-actions");
  actions.appendChild(linkButton(t("card.open_trace"), () => { state.setEntity(e.id); state.setView("universe"); }, "btn", "trace"));
  actions.appendChild(linkButton(t("card.show_web"), () => { state.setEntity(e.id); state.setView("web"); }, "btn ghost", "web"));
  // On phones the sheet takes the floating button's place. Use its current subject selection.
  if (!QMPrefs.trial) {
    actions.appendChild(linkButton(t("card.ask"), () => openAssistant({ title: t("card.ask") }),
      "btn card-ask subject-ask", "ask"));
  }
  panel.appendChild(actions);

  if (f.decisions && !QMPrefs.phone) {
    personActions(panel, data, e, state.figures.user, el, linkButton);
  }
  const figure = (e.id === "user" || f.mine.length) && figuresOf(state, e) ? figureRow(panel, state, e) : null;
  if (e.id === "user" || f.mine.length) {
    state.portraits?.card(panel, { subject_id: e.id, type: e.type, name: data.fullName(e.id) });
  }
  if (!f.mine.length) { panel.appendChild(el("p", "card-note", t("card.none"))); return figure; }

  const dates = el("dl", "card-dates");
  dates.appendChild(el("dt", null, t("card.first")));
  dates.appendChild(el("dd", null, memoryDate(f.mine[0])));
  dates.appendChild(el("dt", null, t("card.last")));
  dates.appendChild(el("dd", null, memoryDate(f.mine[f.mine.length - 1])));
  panel.appendChild(dates);
  photoStrip(panel, state);

  const strong = section(panel, t("card.strongest"));
  const list = el("ul", "mem-list");
  const fills = [];
  f.strongest.forEach(({ m, s }) => {
    const li = el("li");
    const b = linkButton(m.statement, () => go(state, { kind: "memory", id: m.id }), "mem-link", "mem:" + m.id);
    const bar = el("span", "mini-meter");
    const fill = el("span", "mini-fill");
    fill.style.width = `${Math.round(s * 100)}%`;
    bar.appendChild(fill);
    fills.push({ m, fill });
    li.append(bar, b);
    list.appendChild(li);
  });
  strong.appendChild(list);

  if (f.partners.length) {
    const shared = section(panel, t("card.shared_with"));
    const row = el("div", "chip-row");
    f.partners.forEach(([id, n]) => {
      const c = entityChip(state, id);
      c.appendChild(el("span", "chip-count", tn("card.shared_n", n)));
      row.appendChild(c);
    });
    shared.appendChild(row);
  }
  return (s2) => {
    const now = asOf(s2);
    if (figure) { figure(); }
    fills.forEach(({ m, fill }) => { const st = strength(m, now); if (st) { fill.style.width = `${Math.round(st.value * 100)}%`; } });
  };
}

/* Render the card for the current selection, or update it in place when only the numbers
   moved. Returns nothing; keeps its own state on the panel. */
const cardState = new WeakMap(); // panel → {key, update}
export function openMemory(m) {
  toConsole("../#memories?memory=" + encodeURIComponent(m.id));
}

export function renderCard(panel, state, onClose) {
  const sel = state.selection;
  if (!sel) { clear(panel); cardState.delete(panel); return; }
  const at = asOf(state);
  const m = sel.kind === "memory" ? state.data.memory(sel.id) : null;
  const e = sel.kind === "entity" ? state.data.entity(sel.id) : null;
  if (!m && !e) { clear(panel); cardState.delete(panel); return; }
  const history = histories.get(state);
  const back = history ? history.peek() : null; // the back arrow and what it names
  const key = `${state.lang}|${state.view}|${back ? back.kind + ":" + back.id : "-"}|` +
    (m ? memoryKey(state, m, at) : entityKey(state, e, at));
  const prev = cardState.get(panel);
  if (prev && prev.key === key) { if (prev.update) { prev.update(state); } return; }

  // Rebuild, keeping the scroll position (same selection) and the keyboard focus.
  const same = prev && prev.sel === `${sel.kind}:${sel.id}`;
  const scroll = same ? panel.scrollTop : 0;
  const active = document.activeElement;
  const focusKey = active && panel.contains(active) && active.dataset ? active.dataset.fkey : null;
  const openLater = same ? Array.from(panel.querySelectorAll("details[open] > summary")).map((s) => s.dataset.fkey) : [];
  if (!same) { panel.classList.remove("is-expanded"); }
  clear(panel);
  const update = m ? memoryCard(panel, state, m, onClose) : entityCard(panel, state, e, onClose);
  cardState.set(panel, { key, update, sel: `${sel.kind}:${sel.id}` });
  openLater.forEach((k) => { const s = panel.querySelector(`summary[data-fkey="${k}"]`); if (s) { s.parentNode.open = true; } });
  if (same) { panel.scrollTop = scroll; }
  if (focusKey) {
    const target = panel.querySelector(`[data-fkey="${CSS.escape(focusKey)}"]`);
    if (target) { target.focus({ preventScroll: true }); } else { panel.focus({ preventScroll: true }); }
  }
}

export { typeColor };

/* The photos of a memory or a subject. One or two keep their own shape at one height; more are
   squares, three to a row, at most two rows: the last frame then says how many more there are.
   A memory's frames stand empty before its answer comes (countPhotos, data.js), so nothing under
   them moves; each is filled only by its own photo. */
const FRAMES = 6;
async function photoStrip(panel, state) {
  if (QMPrefs.phone) { return; } // photos have no route there
  const { photoUser, selection } = state;
  const memory = selection.kind === "memory";
  const strip = el("section", "card-section card-photos");
  panel.appendChild(strip);
  const draw = (shapes, hidden) => {
    clear(strip);
    if (!shapes.length && !hidden) { return []; }
    strip.appendChild(el("h3", "card-h", t("card.photos")));
    const frames = el("ul", "photo-frames" + (shapes.length < 3 ? " is-few" : ""));
    const full = shapes.length > FRAMES ? FRAMES - 1 : shapes.length;
    shapes.slice(0, full).forEach((shape) => {
      const frame = el("li", "photo-frame");
      frame.style.setProperty("--shape", String(shape));
      frames.appendChild(frame);
    });
    const drawn = Array.from(frames.children);
    if (full < shapes.length) {
      frames.appendChild(el("li", "photo-frame photo-more", t("card.more_photos", { n: number(shapes.length - full) })));
    }
    if (shapes.length) { strip.appendChild(frames); }
    if (hidden) { strip.appendChild(el("p", "card-note photo-held", tn("card.hidden_photo", hidden))); }
    return drawn;
  };
  const known = memory ? state.data.memory(selection.id)?.photos : null;
  if (known) { draw(known.shapes, known.hidden); }
  try {
    const data = await photoIndex(photoUser, memory ? [selection.id] : [], memory ? undefined : selection.id);
    if (!strip.isConnected) { return; }
    const photos = memory ? data.memories[selection.id] || [] : data.tagged;
    const shown = photos.filter((p) => p.state === "shown");
    const frames = draw(shown.map(photoShape), photos.length - shown.length);
    if (!frames.length) { return; }
    const ids = shown.slice(0, frames.length).map((p) => p.item_id);
    const batch = await photoThumbs(photoUser, ids);
    if (!strip.isConnected) { return; }
    for (const item of batch) {
      const at = ids.indexOf(item.item_id);
      if (at < 0 || shown[at].rev !== item.rev) { continue; }
      const image = el("img");
      image.src = item.thumb;
      image.alt = t("card.photo_alt", { n: number(at + 1), total: number(shown.length) });
      frames[at].replaceChildren(image);
    }
  } catch (error) {
    clear(strip);
    strip.appendChild(el("p", "card-note", t("card.photos_unavailable")));
  }
}
