/* QuoteMem memory universe: which figure a look draws a person as, and whose voice it greets in.

   A look that draws people has a few figures (FIGURES), and gives each person one of them by its own
   free choice, a hash of the subject's id. That choice stands unless something better is known:

   1. the viewer's own choice for the person in this look (figure-choice.js);
   2. a woman or a man, as the figure the viewer last chose in another look, else as the user's own
      words say (figure-words.js): the free choice stays when it fits, else a hash picks among the
      figures that do, so people still differ;
   3. the free choice.

   createFigures({ data, user, look, drawn }) → figures, kept on the shared state (main.js), with user and
   look as given; drawn() is called once new people have been drawn:
   - of(id, free)   the figure to draw, for a look that is drawing a person (free: its own choice);
   - words(id)      true for a woman, false for a man, undefined where the user never said;
   - figures(id)    { count, index, auto }: how many the look has, the one drawn and the one without
                    the viewer's choice; null where this look draws no figure of that subject;
   - hint(id)       { female } for the greeting (sound-voices.js), null where nothing says which. It is
                    the drawn figure's, else 2. above: so a look that draws no people follows the words.

   The words are read from the listing each time the page loads and kept nowhere, so a forgotten word
   decides nothing. No DOM here. */

import { wordsOf } from "./figure-words.js";
import { chosen, lastChosen } from "./figure-choice.js";
import { fnv1a } from "./sound-voices.js";

/* Whom each figure of a look reads as: true a woman, false a man, null either (a ponytail seen from the
   front, a mop of hair), which the words never pick.
   - real   real.js AVATARS, in its order;
   - isles  the hair or hat (isles-figures.js character): short, long, a bun, a ponytail, a knitted cap,
            a sun hat, then long hair and a dress under each of the two hats and under none;
   - pixel  the hair or hat (pixel.js drawHuman): short, long, a quiff, spikes, a cap, a knitted cap, a
            mop, a wide hat, then, in a dress, long on both sides, a bun, a wide hat over long hair.
   The free choice never takes the last ones of isles and pixel: they came later, so that the women
   there are not all one or two figures. */
export const FIGURES = Object.freeze({
  real: [true, true, true, false, false, false],
  isles: [false, true, true, null, false, false, true, true, true],
  pixel: [false, true, false, false, false, false, null, false, true, true, true],
});

export function createFigures({ data, user, look = () => "", drawn = () => {} }) {
  const free = new Map(); // person → the look's free choice
  let telling = false;
  let said = null;

  const words = (id) => {
    said = said || wordsOf(data);
    return said.get(id);
  };
  /* A woman or a man, as last chosen or else as said; undefined: neither. */
  function known(id) {
    const last = lastChosen(user, id);
    const she = last && Object.hasOwn(FIGURES, last[0]) ? FIGURES[last[0]][last[1]] : null;
    return typeof she === "boolean" ? she : words(id);
  }
  function fitting(id, own, she) {
    const all = FIGURES[look()];
    if (she === undefined || all[own] === she) { return own; }
    const fit = all.map((f, n) => n).filter((n) => all[n] === she);
    return fit[fnv1a(`figure|${id}`) % fit.length];
  }
  function figures(id) {
    const all = FIGURES[look()];
    if (!all || !free.has(id)) { return null; }
    const own = chosen(user, id, look());
    const base = free.get(id);
    const picked = own !== null && own < all.length ? own : null;
    // Each look has its own default for You, independent of words and other looks.
    if (id === "user") { return { count: all.length, index: picked ?? base, auto: base }; }
    return {
      count: all.length,
      index: picked ?? fitting(id, base, known(id)),
      auto: fitting(id, base, words(id)),
    };
  }
  return {
    user,
    look,
    words,
    figures,
    of(id, own) {
      if (!free.has(id) && !telling) { telling = true; queueMicrotask(() => { telling = false; drawn(); }); }
      free.set(id, own);
      const now = figures(id);
      return now ? now.index : own;
    },
    hint(id) {
      const now = figures(id);
      const she = now ? FIGURES[look()][now.index] : null;
      const female = typeof she === "boolean" ? she : known(id);
      return female === undefined ? null : { female };
    },
  };
}
