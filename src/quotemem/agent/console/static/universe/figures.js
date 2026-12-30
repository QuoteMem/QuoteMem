/* QuoteMem memory universe: the figures of people and animals and their voices.

   An animal's species comes from its memories. A choice changes the coat within that species.
   Each look draws one neutral figure for an animal whose species it cannot show.

   A look that draws people has a few figures (FIGURES), and gives each person one of them by its own
   free choice, a hash of the subject's id. That choice stands unless something better is known:

   1. the viewer's own choice for the person in this look (figure-choice.js);
   2. a woman or a man, as the figure the viewer last chose in another look, else as the user's own
      words say (figure-words.js): the free choice stays when it fits, else a hash picks among the
      figures that do, so people still differ;
   3. the free choice.

   createFigures({ data, user, look, drawn }) → figures, kept on the shared state (main.js), with user and
   look as given; drawn() is called once new people have been drawn:
   - preference(id) the person's saved pick and which figures fit a free choice;
   - of(id, free, pref) the figure to draw, given a free choice and optionally that preference;
   - words(id)      true for a woman, false for a man, undefined where the user never said;
   - figures(id)    { count, index, auto }: how many the look has, the one drawn and the one without
                    the viewer's choice; null where this look draws no figure of that subject;
   - hint(id)       { species } for a call or { female } for a greeting (sound-voices.js).
                    A person with no figure follows 2. above.

   The words are read from the listing each time the page loads and kept nowhere, so a forgotten word
   decides nothing. No DOM here. */

import { ADULTS, AVATARS } from "./figure-cast.js";
import { wordsOf } from "./figure-words.js";
import { chosen, lastChosen, PET_COUNTS, PET_FIRST } from "./figure-choice.js";
import { fnv1a, petKind } from "./sound-voices.js";

/* Whom each figure of a look reads as: true a woman, false a man, null either (a ponytail seen from the
   front, a mop of hair), which the words never pick.
   - real   figure-cast.js AVATARS, in its order;
   - isles  the hair or hat (isles-figures.js character): short, long, a bun, a ponytail, a knitted cap,
            a sun hat, then long hair and a dress under each of the two hats and under none;
   - pixel  the hair or hat (pixel.js drawHuman): short, long, a quiff, spikes, a cap, a knitted cap, a
            mop, a wide hat, then, in a dress, long on both sides, a bun, a wide hat over long hair.
   The free choice never takes the last ones of isles and pixel: they came later, so that the women
   there are not all one or two figures. */
export const FIGURES = Object.freeze({
  real: AVATARS.map(a => a.female),
  isles: [false, true, true, null, false, false, true, true, true],
  pixel: [false, true, false, false, false, false, null, false, true, true, true],
});

// Cells in real-figure-previews.webp, in the order used by each look.
const PEOPLE = { real: 0, isles: 22, pixel: 55 };
const ANIMALS = {
  real: { dog: 79, cat: 81, bird: 82, neutral: 83 },
  isles: { dog: 31, cat: 36, bird: 41, rabbit: 46, neutral: 51 },
  pixel: { dog: 66, cat: 69, bird: 72, rabbit: 75, neutral: 78 },
};

export function preview(look, species, index) {
  const animals = ANIMALS[look];
  const pet = species !== undefined;
  const kind = pet ? (animals[species] ? species : "neutral") : "person";
  const cell = (pet ? animals[kind] : PEOPLE[look]) + index;
  const name = !pet ? look : look === "real" || kind === "neutral" ? kind
    : look === "isles" && species === "bird" ? "plumage" : look + "Coat";
  return { position: (cell % 11) * 10 + "% " + Math.floor(cell / 11) * 100 / 7 + "%",
    key: "card.figure." + (name === "real" && AVATARS[index]?.child
      ? AVATARS[index].name : name + index) };
}

export function createFigures({ data, user, look = () => "", drawn = () => {} }) {
  const pets = new Map((data?.entities || []).filter((e) => e.type === "pet")
    .map((e) => [e.id, petKind(e)]));
  const free = new Map(); // subject → the look's free choice
  let telling = false;
  const children = new Set();
  let evidence = null;

  const words = (id) => {
    evidence = evidence || wordsOf(data, children);
    return evidence.get(id);
  };
  /* A woman or a man, as last chosen or else as said; undefined: neither. */
  function known(id) {
    const last = lastChosen(user, id);
    const she = last && Object.hasOwn(FIGURES, last[0]) ? FIGURES[last[0]][last[1]] : null;
    return typeof she === "boolean" ? she : words(id);
  }
  function fitting(id, own, she) {
    const all = FIGURES[look()];
    if (look() === "real") {
      if (children.has(id)) {
        return AVATARS.findIndex(a => a.child && (she === undefined || she === a.female));
      }
      // The street, free picks and the player's card use only adults.
      own %= ADULTS.length;
    }
    if (she === undefined || all[own] === she) { return own; }
    const fit = all.map((f, n) => n).filter(n =>
      all[n] === she && (look() !== "real" || !AVATARS[n].child));
    return fit[fnv1a(`figure|${id}`) % fit.length];
  }
  function countOf(id) {
    return id === "user" && look() === "real" ? ADULTS.length : FIGURES[look()]?.length;
  }
  function preference(id) {
    const own = chosen(user, id, look());
    const pick = own !== null && own < countOf(id) ? own : null;
    if (id === "user") { return { pick }; }
    // A saved pick leaves the free choice for Automatic, which clears every other look.
    const said = words(id);
    const female = pick === null ? known(id) : said;
    return { pick, female, child: look() === "real" && children.has(id) };
  }
  function figures(id, pref) {
    const all = FIGURES[look()];
    if (!all || !free.has(id)) { return null; }
    const base = free.get(id);
    if (pets.has(id)) {
      const species = pets.get(id);
      const single = !species || (look() === "real" && species !== "dog");
      const count = single ? 1 : PET_COUNTS[look()];
      const auto = single ? 0 : base;
      const pick = chosen(user, id, look()) - PET_FIRST;
      return { count, species, index: pick >= 0 && pick < count ? pick : auto, auto };
    }
    const { pick, female, child } = pref ?? preference(id);
    // Each look has its own default for You, independent of words and other looks.
    if (id === "user") {
      const count = countOf(id);
      const auto = base % count;
      return { count, index: pick ?? auto, auto };
    }
    return {
      count: all.length,
      ...(child ? { child } : {}),
      index: pick ?? fitting(id, base, female),
      auto: fitting(id, base, words(id)),
    };
  }
  return {
    user,
    look,
    words,
    preference,
    figures,
    of(id, own, pref) {
      if (!free.has(id) && !telling) { telling = true; queueMicrotask(() => { telling = false; drawn(); }); }
      free.set(id, own);
      const now = figures(id, pref);
      if (pets.has(id)) { return { species: pets.get(id), index: now?.index ?? own }; }
      return now ? now.index : own;
    },
    hint(id) {
      if (pets.has(id)) { return { species: pets.get(id) }; }
      const now = figures(id);
      const she = now ? FIGURES[look()][now.index] : null;
      const female = typeof she === "boolean" ? she : known(id);
      return female === undefined ? null : { female };
    },
  };
}
