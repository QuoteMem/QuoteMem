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

import { t, tn, formatDate, formatDateTime, number } from "./i18n.js";
import { strength, statusAt, typeColor, entityHues } from "./common.js";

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

function entityChip(state, id) {
  const e = state.data.entity(id);
  const b = linkButton(state.data.displayName(id), () => state.select({ kind: "entity", id }), "entity-chip", "ent:" + id);
  const dot = el("span", "dot");
  dot.dataset.type = e ? e.type : "other";
  // the chip wears the entity's identity hue (its rim, label swatch, arcs and strand ends)
  const hue = entityHues(state.data).css.get(id);
  if (hue) { dot.style.backgroundColor = hue; dot.style.boxShadow = `0 0 6px ${hue}`; b.style.borderColor = `${hue}66`; }
  b.prepend(dot);
  return b;
}

function header(panel, kindLabel, chips, onClose) {
  const top = el("div", "card-top");
  top.appendChild(el("span", "card-kind", kindLabel));
  chips.forEach((c) => top.appendChild(c));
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
  const events = [{ at: m.created_at_ms, text: "card.hist.made" }];
  m.quotes.slice(1).forEach((q) => { if (q.said_at_ms !== null) { events.push({ at: q.said_at_ms, text: "card.hist.said" }); } });
  m.status_history.slice(1).forEach((h2) => events.push({ at: h2.from_ms, text: "card.hist." + h2.status }));
  return events.sort((a, b) => a.at - b.at);
}

/* What the memory card says at `at`, as a key: a change means a rebuild. */
function memoryKey(state, m, at) {
  const st = strength(m, at);
  const said = m.quotes.filter((q) => q.said_at_ms !== null && q.said_at_ms <= at).length;
  const events = memoryEvents(m).filter((ev) => ev.at <= at).length;
  const next = m.superseded_by ? state.data.memory(m.superseded_by) : null;
  return `m|${m.id}|${st ? st.status : "-"}|${said}|${events}|${next && next.created_at_ms <= at ? 1 : 0}`;
}

function memoryCard(panel, state, m, onClose) {
  const at = asOf(state);
  const st = strength(m, at);
  const status = statusAt(m, at);
  const anchors = state.data.anchors(m);
  const refs = {};
  header(panel, t(anchors.length > 1 ? "card.shared_memory" : "card.memory"), [
    chip(t("kind." + m.kind), "chip-kind"),
    chip(status ? t("status." + status) : t("status.not_yet"), "chip-status status-" + (status || "not_yet")),
  ], onClose);

  const h = el("h2", "card-title", m.statement);
  h.id = "card-heading";
  panel.appendChild(h);

  // The user's words said by now; the rest under "Later".
  const words = section(panel, t("card.words"));
  const said = m.quotes.filter((q) => q.said_at_ms === null || q.said_at_ms <= at);
  const after = m.quotes.filter((q) => q.said_at_ms !== null && q.said_at_ms > at);
  said.forEach((q) => words.appendChild(quoteBlock(q, false)));
  // "Said N times" counts the user's own messages only (not the assistant's, not another speaker's).
  if (st && m.quotes.some(ownWords)) { words.appendChild(el("p", "card-note", tn("card.said", Math.max(1, said.filter(ownWords).length)))); }
  if (after.length) {
    const box = later(words, after.length, "later-words");
    after.forEach((q) => box.appendChild(quoteBlock(q, true)));
  }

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

  // Back to the console's memory table, with this memory's detail open (same tab: the sign-in stays).
  const actions = el("div", "card-actions");
  actions.appendChild(linkButton(t("card.open_table"), () => {
    window.location.assign("../#memories?memory=" + encodeURIComponent(m.id));
  }, "btn ghost", "table"));
  panel.appendChild(actions);

  // Dates as of now: last confirmed and last changed never look past the scrubbed time.
  const events = memoryEvents(m);
  const past = events.filter((ev) => ev.at <= at);
  const future = events.filter((ev) => ev.at > at);
  const dates = el("dl", "card-dates");
  const row = (k, v) => { dates.appendChild(el("dt", null, k)); const dd = el("dd", null, v); dates.appendChild(dd); return dd; };
  row(t("card.made"), formatDateTime(m.created_at_ms));
  if (st) {
    refs.confirmed = row(t("card.confirmed"), formatDate(st.lastConfirmedMs));
    row(t("card.updated"), formatDate(past.length ? past[past.length - 1].at : m.created_at_ms));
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
    p.appendChild(linkButton(old.statement, () => state.select({ kind: "memory", id }), "", "mem:" + id));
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
  p.appendChild(linkButton(next.statement, () => state.select({ kind: "memory", id: next.id }), "", "mem:" + next.id));
  return p;
}

function entityFacts(state, e, at) {
  const { data } = state;
  const mine = data.memoriesOf(e.id).filter((m) => m.created_at_ms <= at);
  const counts = { current: 0, past: 0, possibly_outdated: 0 };
  mine.forEach((m) => { counts[statusAt(m, at)] += 1; });
  const strongest = mine.map((m) => ({ m, s: strength(m, at).value })).sort((a, b) => b.s - a.s).slice(0, 5);
  const partners = Array.from(data.partners(e.id, at).entries()).sort((a, b) => b[1] - a[1]).slice(0, 12);
  return { mine, counts, strongest, partners };
}

function entityKey(state, e, at) {
  const f = entityFacts(state, e, at);
  return `e|${e.id}|${f.mine.length}|${f.counts.current}|${f.counts.past}|${f.counts.possibly_outdated}|` +
    `${f.strongest.map((x) => x.m.id).join(",")}|${f.partners.map(([id, n]) => id + n).join(",")}`;
}

function entityCard(panel, state, e, onClose) {
  const at = asOf(state);
  const { data } = state;
  header(panel, t("card.entity"), [chip(t("type." + e.type), "chip-type type-" + e.type)], onClose);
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
  panel.appendChild(actions);

  if (!f.mine.length) { panel.appendChild(el("p", "card-note", t("card.none"))); return null; }

  const dates = el("dl", "card-dates");
  dates.appendChild(el("dt", null, t("card.first")));
  dates.appendChild(el("dd", null, formatDate(f.mine[0].created_at_ms)));
  dates.appendChild(el("dt", null, t("card.last")));
  dates.appendChild(el("dd", null, formatDate(f.mine[f.mine.length - 1].created_at_ms)));
  panel.appendChild(dates);

  const strong = section(panel, t("card.strongest"));
  const list = el("ul", "mem-list");
  const fills = [];
  f.strongest.forEach(({ m, s }) => {
    const li = el("li");
    const b = linkButton(m.statement, () => state.select({ kind: "memory", id: m.id }), "mem-link", "mem:" + m.id);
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
    fills.forEach(({ m, fill }) => { const st = strength(m, now); if (st) { fill.style.width = `${Math.round(st.value * 100)}%`; } });
  };
}

/* Render the card for the current selection, or update it in place when only the numbers
   moved. Returns nothing; keeps its own state on the panel. */
const cardState = new WeakMap(); // panel → {key, update}
export function renderCard(panel, state, onClose) {
  const sel = state.selection;
  if (!sel) { clear(panel); cardState.delete(panel); return; }
  const at = asOf(state);
  const m = sel.kind === "memory" ? state.data.memory(sel.id) : null;
  const e = sel.kind === "entity" ? state.data.entity(sel.id) : null;
  if (!m && !e) { clear(panel); cardState.delete(panel); return; }
  const key = `${state.lang}|${state.view}|` + (m ? memoryKey(state, m, at) : entityKey(state, e, at));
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
