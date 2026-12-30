/* QuoteMem memory universe: what the user's words say about a person's figure.

   The looks draw a person as one of a few figures, and the greeting speaks in a voice of its own
   (figure-choice.js, sound-voices.js). Which one is a free choice, except where the user has said it:
   a cousin called "she" should not stand there as an old man. This module reads only that, from what
   the page was given to show, and says nothing whenever it could be wrong:

   - a relation or title tied to the person, in English or Chinese: "my sister Lily", "Lily is my
     sister", "Ms Chen", or a name that is one ("my mother", "Aunt May"). It must stand beside the
     name: "my sister's friend Tom" says nothing of Tom, nor "Mike's sister" of Mike;
   - a pronoun in a memory about this person and nobody else, at least two thirds of all such
     memories. Half a vote for "they", which is also the plural; a full one for the Chinese "TA". The
     Chinese "he" is often generic, so one "she" outweighs it. "they/them", said outright, leaves the
     person undecided.

   A relation outranks pronouns; two relations that contradict each other decide nothing. A name by
   itself never says anything, in any language, nor does a job, a hobby or a subject's type; nor the
   assistant's words, another speaker's, the statement the model wrote, or a memory later corrected.

   wordsOf(data, children) returns a map from person id to true for a woman or false for a man.
   The optional set collects ids still under thirteen. Both read the entire listing afresh,
   so moving the time line changes nobody. */

/* Each kind of word becomes one mark, so that a pattern reads the same in both languages. */
const SHE = "♀"; // a woman's relation or title
const HE = "♂"; // a man's
const ONE = "☺"; // somebody, not said which
const WHO = "●"; // the person asked about, by name
const ELSE = "○"; // another listed person or pet, by name
const MARKS = /[♀♂☺●○]/g;

const WORDS = {
  [SHE]: "sister mother mom mum mommy mummy daughter aunt auntie niece grandma granny wife girlfriend "
    + "姐姐 妹妹 大姐 二姐 表姐 表妹 堂姐 堂妹 嫂子 妈妈 母亲 女儿 孙女 侄女 外甥女 奶奶 外婆 姥姥 婆婆 岳母 "
    + "阿姨 大姨 小姨 姨妈 姑姑 姑妈 大姑 小姑 舅妈 婶婶 伯母 妻子 老婆 太太 女朋友 女友 女士",
  [HE]: "brother father dad daddy son uncle nephew grandpa husband boyfriend "
    + "哥哥 弟弟 大哥 二哥 表哥 表弟 堂哥 堂弟 姐夫 妹夫 爸爸 父亲 儿子 女婿 孙子 侄子 外甥 爷爷 外公 姥爷 公公 岳父 "
    + "叔叔 二叔 小叔 伯伯 大伯 舅舅 大舅 小舅 姑父 姑丈 姨父 姨夫 姨丈 丈夫 老公 男朋友 男友 先生",
  [ONE]: "friend boss teacher doctor nurse colleague coworker co-worker neighbor neighbour cousin partner "
    + "roommate classmate student manager coach tutor client kid child baby parent girl boy woman man lady "
    + "guy someone somebody dog cat puppy kitten "
    + "姐妹 兄弟 兄妹 姐弟 父母 爸妈 朋友 同事 老师 医生 护士 教练 老板 经理 邻居 同学 室友 闺蜜 客户 学生 孩子 宝宝 "
    + "男生 女生 男孩 女孩 男人 女人",
};
const MARK_OF = new Map(Object.entries(WORDS).flatMap(([mark, list]) => list.split(" ").map((w) => [w, mark])));
const listed = (han) => [...MARK_OF.keys()].filter((w) => /\p{Script=Han}/u.test(w) === han)
  .sort((a, b) => b.length - a.length).join("|"); // the longest first: a Chinese word is often the start of another
// "stepmother", "grandfather", "ex-wife", "mother-in-law"; a plural keeps its s
const EN_WORD = new RegExp(`(?<![\\p{Script=Latin}\\p{N}-])(?:(?:step|god|half|grand|great|ex)[- ]?)*(${listed(false)})(?:[- ]in[- ]law)?(?=s?(?![\\p{Script=Latin}\\p{N}]))`, "giu");
const ZH_WORD = new RegExp(`(${listed(true)})`, "gu");
const ZH_SHORT = /(?<=[我你他她家])([姐妹姨姑妈])|(?<=[我你他她家])[哥弟叔伯舅爸]/gu; // "my mum", "my brother" said short
const TITLE = /(?<![\p{L}\p{N}])(Mrs?|Ms)(?![\p{L}\p{N}])\.?/gu;

// the small words the patterns name, at the start of a sentence too
const SMALL = /(?<!\p{L})(?:My|Our|His|Her|Their|The|An?|And|But|So|Because|Since|Told|Asked)(?!\p{L})/gu;

function marked(text) {
  return text
    .replace(SMALL, (w) => w.toLowerCase())
    .replace(TITLE, (w, title) => (title === "Mr" ? HE : SHE))
    .replace(EN_WORD, (w, word) => (word === "Son" ? w : MARK_OF.get(word.toLowerCase()))) // Son is also a family name
    .replace(ZH_WORD, (w) => MARK_OF.get(w))
    .replace(ZH_SHORT, (w, she) => (she ? SHE : HE))
    .replace(/(?<=[\p{Script=Han}♀♂☺●○]) +(?=\p{Script=Han})|(?<=\p{Script=Han}) +(?=[\p{Script=Han}♀♂☺●○])/gu, "");
}

/* ---- A relation or title tied to the person ---------------------------------------------------- */
const OLD = "(?:(?:little|big|older|elder|younger|youngest|oldest|eldest|twin|only|late|dear|beloved|future|former|new) )*";
const MY = `(?:(?:my|our|his|her|their|the|a|an|[\\p{L}●○☺♀♂]+['’]s) )${OLD}`;
// where a clause may begin: "the girl who married Tom is my sister" says nothing of Tom
const START = "(?<=(?:^|[.!?;:,，。！？；：…\\n]|\\b(?:and|but|so|because|since|that|know)|因为|但是?|所以|其实|而且|知道)\\s*)";
const END = "(?=\\s*(?:$|[.!?;)，。！？；）…\\n]|,(?! (?:and|or|\\p{Lu}|○))))"; // a list goes on: "my brother, Anna, and I"
const ENDS = "(?![sS]?['’]|s\\b| ?○| \\p{Lu})"; // not "my sister's friend", not "my sister Anna's boyfriend"
const TIES = [
  // "my sister Lily", "Uncle Bob", "Mr. Lee",; not "I told my sister Tom is late"
  `(?<!(?:told|tell|telling|asked|ask|texted|reminded|informed|warned|promised|showed) (?:\\S+ ){0,3})(?<!(?:告诉|问|通知|提醒|答应)[^，。,.]{0,3})(?<![♀♂]s? and )([♀♂])s?(?:,? named)? ?●`,
  `${START}${MY}([♀♂]), ●${END}`, // "my sister, Lily, is here"
  "([♀♂]) ?[(（]●[)）]", // "my sister (Lily)"
  `●, (?:my|our) ${OLD}([♀♂])${END}`, // "Lily, my sister, is here"
  `● ?(?:[(（](?:my |our |我们?的?)${OLD}|，我们?的?)([♀♂])(?=[)），。])`, // "Lily (my sister)", and the same in Chinese
  `${START}●(?: (?:is|was|became)|['’]s) ${MY}([♀♂])${ENDS}`, // "Lily is my sister", "Lily is Tom's sister"
  `${START}(?:${MY})?([♀♂])(?:['’]s name)? (?:is|was) (?:called |named )?●(?!['’]| ?[♀♂☺])`, // "my sister's name is Lily"
  `${START}●(?:其实|也|就|曾经?)?是(?:(?:我们?家?|你|他|她|[○A-Za-z]+)的?|[^，。,.的是]{1,4}的)?(?:亲|双胞胎|最小的|最大的|前)?([♀♂])(?=$|[^\\p{Script=Han}♀♂☺●○、]|[了啊呀呢吧哦嘛])`, // the Chinese "Lily is my sister"
  `${START}[^，。,.!?！？是叫]{0,8}([♀♂])(?:的?名字)?(?:叫|是|名叫)●(?=$|[，。,.!?！？；;…)）])`, // the Chinese "my mum is called Ada"; not "my mum calls Tom to dinner", the same verb
].map((source) => new RegExp(source, "gu"));
const AFTER_NAME = /●(?:(女士)|先生)/gu; // a Chinese title follows the name; no other word does, since "Lily mum" there is Lily's mother

// a whole name that is one: "my mother", "Mike's sister", "Aunt May", and the same in Chinese
const NAME_EN = new RegExp(`^(?:(?:.*['’]s|my|our|his|her|their|the|a) )?${OLD}([♀♂])(?: (?:●|\\p{Lu}[\\p{L}.]*))*$`, "u");
const NAME_ZH = /(?:^|\p{Script=Han})([♀♂])(?: ?(?:[A-Z][\p{L} .]*|●))?$/u;

/* ---- Pronouns ------------------------------------------------------------------------------------ */
const EN_SHE = /(?<!\p{L})(?:she|her|hers|herself)(?!\p{L})/iu;
const EN_HE = /(?<!\p{L})(?:he|him|his|himself)(?!\p{L})/iu;
const EN_THEY = /(?<!\p{L})(?:they|their|theirs|themself)(?!\p{L})/iu; // not "them": mostly things
// where "he" and "her" are other words: Spanish "he visto", Danish "her er"
const OTHER_TONGUE = /[áíóúñ¿¡äöüßåøæ]|(?<!\p{L})(?:que|una?|el|och|og|er|jag|ich|und|jeg|det|he (?:visto|hecho|dicho|\p{L}+[ai]do))(?!\p{L})/iu;
const ZH_SHE = /她(?!们)/u;
const ZH_HE = /(?<![其吉维])他(?!们|人|乡|国|妈的)/u; // not in "other", "guitar", "vitamin", "others"
const ZH_TA = /(?<![A-Za-z])T[Aa](?![A-Za-z们])/u;
const OUTRIGHT = /\bthey ?\/|\/ ?they\b|\bpronouns?\b[^.!?]{0,20}\bthey\b|\bgoes by they\b/i;
// beside the name itself: "her name is Emma", "they named him Tim"
const BESIDE = /(?<!\p{L})(?:(he|him|his)|she|her)(?:(?: name)?(?:['’]s| is| was)(?: called| named)?|(?<=\b(?:named?|calls?|called) (?:him|her))) ●(?!['’])|(?:(他)|她)(?:的名字)?[叫是]●(?=$|[，。,.!?！？；;…])/iu;

/* What the pronouns of one quote say of the person: { she, he, weak, they }. */
function pronouns(text) {
  const out = {};
  const beside = BESIDE.exec(text);
  if (beside) { out[beside[1] ? "he" : beside[2] ? "weak" : "she"] = true; return out; }
  if (text.includes(ELSE)) { return out; } // someone else is named: whose pronoun is it?
  // somebody described as the person is the person: "my cousin ●", "● is a good friend"
  let t = text.replace(/☺ ?●/gu, WHO)
    .replace(/●(?:,? (?:is|was|became|works as)(?: (?!and|but|with|to)[\p{L}'’-]+){0,4} |, (?:my|our|a) |是[^，。,.]{0,6}|[，(（]我的?)☺(?!['’]|的)/gu, WHO);
  const named = t.indexOf(WHO);
  if (named >= 0 && t.slice(0, named).includes(ONE)) { return out; } // "My boss shouted at Emma. He is awful."
  if (named >= 0) { t = t.slice(named); } // before the name a pronoun is somebody else's
  // from the next other person on, a pronoun may be theirs
  const other = t.search(named >= 0 ? ONE : /☺(?:['’]s|的)|(?<=(?:\b(?:her|his|their)\b|[她他]的?) ?)☺/u);
  if (other >= 0) { t = t.slice(0, other); }
  // "Emma married him", "Emma asked her to come": not Emma; "Emma loves her job": Emma
  t = t.replace(/(●(?: (?!and|but|so|because|when|that|who|if|or|while)[\p{L}'’-]+){0,4}) (?:him|her(?=\s*(?:$|[.,;!?])| (?:to|the|a|an|that|about|for|if|when|and|with|at|in|on|my|some|something|why|how|what|where|again|today|yesterday)(?!\p{L})))(?!\p{L})/giu, "$1");
  const english = !OTHER_TONGUE.test(t);
  // an untied "my sister" in the quote may be the "she" in it
  if (!text.includes(SHE)) { out.she = ZH_SHE.test(t) || (english && EN_SHE.test(t)); }
  if (!text.includes(HE)) {
    out.he = english && EN_HE.test(t);
    out.weak = ZH_HE.test(t);
  }
  out.they = ZH_TA.test(t) ? 2 : english && EN_THEY.test(t) ? 1 : 0;
  return out;
}

/* ---- Names in a text ----------------------------------------------------------------------------- */
// what would make a name part of a longer one ("Ann" in "Anna"); Chinese writes no spaces
const joins = (ch) => Boolean(ch) && /[\p{L}\p{N}-]/u.test(ch) && !/\p{Script=Han}/u.test(ch);

/* names: [{ text, id }] → find(text, label): the text with every name in it replaced by label(ids). */
function nameFinder(names) {
  const byFirst = new Map();
  const owners = new Map();
  for (const { text, id } of names) {
    if (!owners.has(text)) {
      owners.set(text, new Set());
      const first = text[0];
      if (!byFirst.has(first)) { byFirst.set(first, []); }
      byFirst.get(first).push(text);
    }
    owners.get(text).add(id);
  }
  byFirst.forEach((list) => list.sort((a, b) => b.length - a.length));
  return (text, label) => {
    let out = "";
    for (let i = 0; i < text.length;) {
      const hit = (byFirst.get(text[i]) || []).find((name) => text.startsWith(name, i)
        && !(joins(name[0]) && joins(text[i - 1])) && !(joins(name[name.length - 1]) && joins(text[i + name.length])));
      out += hit ? label(owners.get(hit)) : text[i];
      i += hit ? hit.length : 1;
    }
    return out;
  };
}

/* A stated age belongs to the name next to it, or a lone subject's pronoun. */
const YEARS = "zero one two three four five six seven eight nine ten eleven twelve".split(" ");
const DIGITS = "零一二三四五六七八九十";
const AGE = "(\\d{1,3}|" + YEARS.join("|") + ")";
const TURN = new RegExp("● (?:just )?turned " + AGE
  + "(?=\\s*(?:$|[.,!?;]|(?:today|yesterday|this|at)\\b))", "giu");
const IS = new RegExp("●(?: is|['’]s) (?:now )?" + AGE + " years? old\\b", "giu");
const ONLY = new RegExp("^(?:my|our|her|his|their) " + AGE
  + "-year-old(?: ([♀♂]))?(?=\\s*(?:$|[.,!?;]|(?:is|has|was|went|came)\\b))", "iu");
const AFTER = new RegExp("●(?:,| is) (?:my|our|her|his|their|a|an) " + AGE
  + "-year-old(?=\\s*(?:$|[.,!?;]))", "giu");
const FAMILY = new RegExp("^(?:my|our) ([♀♂])(?= (?:just )?(?:is|turned) (?:now )?" + AGE
  + "(?: years? old)?(?:[.,!?;]|$))", "iu");
const BEFORE = new RegExp("(?<![\\p{L}\\d-])" + AGE + "[- ]years?[- ]old ●", "giu");
const ZH_AGE = /●(?:今年|现在)?(?:刚刚?|才|已经)?(?:满|过了)?([0-9]{1,3}|十[一二]|[零一二两三四五六七八九十])岁/gu;
const ZH_BEFORE = /(?<![\d一二三四五六七八九十百])([0-9]{1,3}|十[一二]|[一二两三四五六七八九十])岁的?●/gu;

function years(value) {
  if (/^\d/.test(value)) { return Number(value); }
  if (value === "两") { return 2; }
  if (value.length === 1) { return DIGITS.indexOf(value); }
  if (value.startsWith("十")) { return 10 + DIGITS.indexOf(value[1]); }
  return YEARS.indexOf(value.toLowerCase());
}

// Read calendar days in UTC, like the anniversary below. Reject dates JS would roll forward.
const MONTHS = ("january february march april may june july august september october november "
  + "december").split(" ");
const MONTH = "(?:" + MONTHS.join("|") + ")";
const MONTH_NAME = new RegExp(MONTH);
const DAY = "\\d{1,2}(?:st|nd|rd|th)?";
const CALENDAR = new RegExp(
  "(?:\\b(?:on|in)\\s+|[在于])?(?<!\\d)(" +
  "\\d{4}(?:-\\d{1,2}-\\d{1,2}|/\\d{1,2}/\\d{1,2}|年\\d{1,2}月\\d{1,2}[日号]?)|" +
  "\\b(?:" + MONTH + " " + DAY + "|" + DAY + " " + MONTH + "),? \\d{4}" +
  ")(?!\\d)", "giu");

function calendarDay(words) {
  const [a, b, c] = words.match(/\d+/g).map(Number);
  const name = words.toLowerCase().match(MONTH_NAME)?.[0];
  const [year, month, day] = name ? [b, MONTHS.indexOf(name) + 1, a] : [a, b, c];
  const date = new Date(Date.UTC(year, month - 1, day));
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1
    && date.getUTCDate() === day ? date.getTime() : NaN;
}

// Only a current statement can borrow the date of the quote. A time clause or an
// incomplete past date gives no starting day, even if the words were spoken today.
const EN_PAST = /\b(?:when|while|then|ago|last|formerly|previously|once|back in|\d{4}s?)\b/iu;
const ZH_PAST = /[那当彼上去前旧\d]个?(?:时|年|天|月|世纪)|[年月天周代]前|岁(?:的?时|那)|曾经|以前|过去/u;

function readAge(text, date, now, vote) {
  if (!Number.isFinite(date) || !Number.isFinite(now) || date > now) { return; }
  if (!text.includes(WHO)) { return; }
  for (const clause of text.split(/[.!?;。！？；…\n]|\b(?:and|but)\b/iu)) {
    if (!clause.includes(WHO)) { continue; }
    const dates = [...clause.matchAll(CALENDAR)];
    if (dates.length > 1) { continue; }
    let at = date;
    if (dates.length) {
      at = calendarDay(dates[0][1]);
      if (!Number.isFinite(at) || at > date) { continue; }
    } else if (EN_PAST.test(clause) || ZH_PAST.test(clause)) {
      continue;
    } else if (/\byesterday\b|昨天/iu.test(clause)) {
      at -= 86400000;
    }
    readStatement(clause.replace(CALENDAR, ""), at, now, vote);
  }
}

function readStatement(text, date, now, vote) {
  for (const pattern of [TURN, IS, BEFORE, ZH_AGE, ZH_BEFORE]) {
    for (const match of text.matchAll(pattern)) {
      if (/\b(?:if|whether|unless) $/iu.test(text.slice(0, match.index))) { continue; }
      const age = years(match[1]);
      const birthday = new Date(date);
      birthday.setUTCFullYear(birthday.getUTCFullYear() + 13 - age);
      if (age >= 13 || birthday.getTime() <= now) { vote.older = true; }
      else { vote.young = true; }
    }
  }
}

/* ---- The decision -------------------------------------------------------------------------------- */
const ownWords = (q) => q.role === "user" && !q.speaker;

/* data: { entities, memories } as data.js adapts them (or main.js indexes them). */
export function wordsOf({ entities, memories, now_ms, now = now_ms }, children = new Set()) {
  const kind = new Map(entities.map((e) => [e.id, e.type]));
  const living = (id) => kind.get(id) === "person" || kind.get(id) === "pet";
  const proper = (e) => e.names.filter((n) => n.kind !== "descriptive").map((n) => n.name.trim()).filter(Boolean);
  const find = nameFinder(entities.filter((e) => living(e.id)).flatMap((e) => proper(e).map((text) => ({ text, id: e.id }))));
  const said = new Map(); // person id → what was found
  const of = (id) => {
    if (!said.has(id)) { said.set(id, { ties: new Set(), she: 0, he: 0, weak: 0, they: 0, outright: false }); }
    return said.get(id);
  };

  for (const e of entities) {
    if (e.type !== "person") { continue; }
    const own = proper(e);
    for (const { name } of e.names) {
      // "my sister Lily" of one also called Lily: the name inside is a mark of its own
      const inner = own.filter((n) => n !== name && name.endsWith(n)).sort((a, b) => b.length - a.length)[0];
      const text = marked((inner ? name.slice(0, -inner.length) + WHO : name).trim());
      const hit = NAME_EN.exec(text) || NAME_ZH.exec(text);
      if (hit) { of(e.id).ties.add(hit[1]); }
    }
  }

  const relationOf = new Map(memories.map((m) => [m.id, m.relation]));
  for (const m of memories) {
    const next = m.superseded_by ? relationOf.get(m.superseded_by) : null;
    if (next === "correct" || next === "retract") { continue; } // taken back by the user
    const anchors = new Set([m.entity_id, ...m.about_entity_ids]);
    const here = [...anchors].filter(living);
    const quotes = m.quotes.filter(ownWords);
    for (const id of here) {
      if (kind.get(id) !== "person") { continue; }
      const mine = (ids) => (ids.has(id) && !here.some((o) => o !== id && ids.has(o)) ? WHO : ELSE);
      const vote = { she: false, he: false, weak: false, they: 0 };
      for (const q of quotes) {
        let text = find(q.text.replace(MARKS, " "), mine);
        // An age beside a named boy or girl identifies both, in either language.
        text = text.replace(/(?<=-year-old )(girl|boy)(?= ●)|(?<=岁的?)(女孩|男孩)(?=●)/giu,
          (_, en, zh) => /^(girl|女孩)$/iu.test(en || zh) ? SHE : HE);
        text = marked(text.replace(AFTER_NAME, (w, she) => { of(id).ties.add(she ? SHE : HE); return WHO; }));
        for (const tie of TIES) {
          text = text.replace(tie, (w, sex) => { of(id).ties.add(sex); return WHO; });
        }
        if (here.length === 1 && !/[●○]/u.test(text)) {
          // In "her nine-year-old son", "her" describes the parent.
          text = text.replace(ONLY, (_, age, sex) => {
            if (sex) { of(id).ties.add(sex); }
            return age + "-year-old ●";
          }).replace(FAMILY, (_, sex) => { of(id).ties.add(sex); return WHO; });
        }
        text = text.replace(AFTER, "$1-year-old ●");
        let subject = text;
        if (here.length === 1 && !/[♀♂☺○]/u.test(text)) {
          subject = text.replace(/(^|[.!?。！？]\s*)(?:she\b|he\b|她|他)/giu, "$1●");
        }
        readAge(subject, q.said_at_ms ?? m.told_at_ms, now, of(id));
        if (here.length > 1) { continue; }
        if (OUTRIGHT.test(text)) { of(id).outright = true; }
        const p = pronouns(text);
        vote.she ||= Boolean(p.she); vote.he ||= Boolean(p.he); vote.weak ||= Boolean(p.weak);
        vote.they = Math.max(vote.they, p.they || 0);
      }
      const v = of(id); // one memory, one vote; two for a full one, so that "they" can be half
      if (vote.she && (vote.he || vote.weak)) { continue; }
      if (vote.she) { v.she += 2; } else if (vote.he) { v.he += 2; } else if (vote.weak) { v.weak += 2; } else { v.they += vote.they; }
    }
  }

  const out = new Map();
  said.forEach((v, id) => {
    if (v.young && !v.older) { children.add(id); }
    if (v.outright) { return; }
    if (v.ties.size) { if (v.ties.size === 1) { out.set(id, v.ties.has(SHE)); } return; }
    const he = v.he + (v.she ? 0 : v.weak);
    const all = v.she + he + v.they;
    if (all && v.she * 3 >= all * 2) { out.set(id, true); } else if (all && he * 3 >= all * 2) { out.set(id, false); }
  });
  return out;
}
