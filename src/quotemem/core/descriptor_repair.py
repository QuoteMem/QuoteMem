"""Descriptor rewording: a corrected value reworded in the heads it outdated.

A correction keeps the value it replaces ("Mochi, Avery's pet, is a hamster,
not a guinea pig."). When a stored head's own fact is something else and the corrected
value only describes one of its entities, the judge finds that the correction makes the
head's description untrue and judges the pair ``contradicts``: the
name in "Avery's guinea pig is named Mochi.", the ownership in "Avery has a guinea
pig." and the activity in "Avery's guinea pig Mochi has been great." stay true, so
retiring the head would lose them, and before the rewording each such head stayed current
with the obsolete descriptor beside the correction (6 of 6 live naming heads).

The head's fact is unchanged, so the new version rewords it rather than corrects it:
only the identifying description changes, and it changes to wording that
states neither the replaced nor the new value, so the head's own quotes still support it
and it never depends on the correction. This module is the pure text step.
`descriptor_change` reads the replaced and the new value from the correction's own
statement, only in a closed repairing form: one copular assertion that ends
"NEW, not OLD" (or "rather than" / "instead of"), "is named NEW, not OLD" for a name, or
the possessive "has a NEW, not a OLD" (``has``, ``had`` or ``owns``). When the
extraction writes a correction as a plain kind assertion without the replaced value
("Avery's pet Mochi is a hamster."), `kind_assertion` reads its new kind and
`named_kinds` the kind words by which the heads the judge related ``contradicts`` name
the same pet ("Avery's guinea pig is named Mochi."); `kind_change` takes the replaced
kind from them only when they agree on exactly one value under the same value rules.
`repaired_statement` rewords the head's one whole-word occurrence of the replaced value:
a kind takes the entity's generic descriptor (`generic_descriptor`: "Avery's pet is
named Mochi."), and a name is dropped after the possessive descriptor that precedes it
("The user's cat sleeps on the windowsill all day.") or else becomes "the" and that
descriptor ("The cat's bowl is blue."). Given the possessive description the correction
gives a renamed entity (`relational_descriptor`: "the user's coworker" of "The user's
coworker is named Priyanka, not Priya."), the name becomes that description only where it
reads as the person or the animal: as the subject that starts the statement ("Priya is
moving to the design team." becomes "The user's coworker is moving to the design team."),
in a list with the user ("Priya and the user"), right after "with" or a verb whose object is
a person or an animal ("The user rode Thunder at the farm." becomes "The user rode the
user's horse at the farm."), or before a possessive that gives a person or an animal tied
to them by a word that ends its phrase ("Priya's husband", "Priya's boss", unlike "Priya's
kids' school"). The description stands for no name elsewhere: after another word
("moved to Austin", "is in June"), before a possessive of anything else ("Joe's Pizza", "at
Joe's", "Joe's car"), or after a title ("Dr. Joe"). Everything else is no
rewording: a report or a quotation, a value with a number, a negation, a conjunction or a
preposition (a phrase like "on Monday" is no parallel of "Tuesday"), a value that occurs
twice or not at all, a kind without a usable descriptor, a name that is part of a business's
or a place's name its capitalized words give ("Joe's Pizza", "at Joe's Gym") or of a longer
name ("Joe Smith"), one of the names of a list a plural description heads ("the user's
friends Joe and Anna"), a name a description of someone else precedes ("the user's son's
friend Leo"), a name a noun phrase holds ("the user's soccer teammate Joe", "little Leo"), a
name a bracket, a dash or an apostrophe without "s" follows ("Leo (the user's son)", "Chris'
car"), and any edit that would touch a name the head gives (a naming head keeps every name
byte for byte).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Final

from quotemem.core.forget_match import TIES, tied_name, ties, word_ties
from quotemem.core.statement import (
    MAX_KEYWORD_CHARS,
    canonical_statement,
    folded,
    is_name,
    name_norm,
    token_contained,
    token_seq,
    token_spans,
)

MAX_VALUE_TOKENS: Final = 6
"""The most tokens a replaced or new value may have: a descriptor phrase, never a clause."""

_COPULAR: Final = re.compile(
    r"^(?P<subject>.+?)\s+(?:is|are|was|were)\s+(?:(?P<naming>named|called)\s+)?"
    r"(?P<new>[^,;:]+?),?\s+(?:not|rather than|instead of)\s+(?P<old>[^,;:]+?)\s*[.!]?$",
    re.IGNORECASE,
)
"""The repairing form: ``<subject> is [named] NEW, not OLD``, ending the statement."""
_POSSESSIVE: Final = re.compile(
    r"^(?P<subject>.+?)\s+(?:has|had|owns)\s+an?\s+(?P<new>[^,;:]+?),?\s+"
    r"(?:not|rather than|instead of)\s+an?\s+(?P<old>[^,;:]+?)\s*[.!]?$",
    re.IGNORECASE,
)
"""The possessive repairing form ``<owner> has|had|owns a NEW, not a OLD``: a kind
change of the thing the owner has, never a name."""
_KIND_ASSERTION: Final = re.compile(
    r"^(?P<subject>.+?)\s+(?:is|are|was|were)\s+an?\s+(?P<new>[^,;:]+?)\s*[.!]?$",
    re.IGNORECASE,
)
"""A plain kind assertion ``<subject> is a|an NEW`` ending the statement: the form of a
correction whose extraction left out the replaced value ("Turns out Mochi is a hamster")."""
_NEGATION: Final = re.compile(
    r"(?:\b(?:not|no|never|nor|rather than|instead of|no longer)\b|n['’]t\b)", re.IGNORECASE)
"""A negated or contrasted assertion is no plain kind assertion (``descriptor_change``)."""
_KIND_WORDS: Final = r"(?P<kind>[a-z][a-z-]*(?:\s+[a-z][a-z-]*){0,2})"
_POSSESSOR: Final = r"(?:['’]s|\b(?:his|her|their|its|my|your|our))"
_NAMED_KIND_FORMS: Final = (
    _POSSESSOR + r"\s+" + _KIND_WORDS + r"\s+{name}(?![\w-])",
    _POSSESSOR + r"\s+" + _KIND_WORDS + r"\s+(?:is|was)\s+(?:named|called)\s+{name}(?![\w-])",
    r"\b(?:has|had|owns|owned|adopted|got)\s+an?\s+" + _KIND_WORDS
    + r"\s+(?:named|called)\s+{name}(?![\w-])",
    r"(?<![\w-]){name}\s+(?:is|was)\s+(?:an?\s+|\S+['’]s\s+)" + _KIND_WORDS + r"\s*[.!]?$",
    r"(?<![\w-]){name},\s+(?:an?\s+|\S+['’]s\s+)" + _KIND_WORDS + r",",
)
"""How a head names a pet with a kind word: right before the name after a possessive
("Avery's guinea pig Mochi"), as the possessed noun its name is given to ("Avery's
guinea pig is named Mochi.", "Avery has a guinea pig named Mochi."), or as what the
named pet is ("Mochi is Avery's guinea pig.", "Mochi, Avery's guinea pig, ...")."""

_REPORT: Final = re.compile(
    r"\b(?:says?|said|tells?|told|reports?|reported|relays?|relayed|claims?|claimed|thinks?|"
    r"thought|believes?|believed|asks?|asked|wonders?|wondered|quotes?|quoted|writes?|wrote|"
    r"hears?|heard|according|mentions?|mentioned|suggests?|suggested|guess(?:es|ed)?|"
    r"insists?|insisted|that|if|whether)\b",
    re.IGNORECASE,
)
"""Words that make the subject a report or a clause, which asserts nothing about the head."""

_QUOTES: Final = frozenset("\"“”«»「」")
_LEADING: Final = re.compile(
    r"^(?:(?:now|actually|really|in fact|indeed|still|just|truly|a|an|the)\s+)+", re.IGNORECASE)
_TRAILING: Final = re.compile(r"(?:\s+(?:now|actually|really|instead|after all|too))+$",
                              re.IGNORECASE)
_EXCLUDED: Final = frozenset({
    "not", "no", "never", "none", "nor", "and", "or", "but", "nt",
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
    "eighty", "ninety", "hundred", "thousand", "million", "billion", "dozen", "half",
    "first", "second", "third", "once", "twice",
    "about", "across", "after", "at", "before", "between", "by", "during", "for", "from",
    "in", "into", "near", "of", "on", "onto", "over", "since", "through", "to", "under",
    "until", "via", "with", "within", "without", "been", "being", "named", "called",
})
"""Tokens no repaired value may hold: negations, conjunctions and numbers, which are
correctable values of a fact, never an identifying descriptor; prepositions, whose phrase
is no parallel of the other value; and verb parts a mis-read clause leaves behind."""
_ARTICLE: Final = re.compile(r"(?:^|(?<=\s))(?P<article>an?|An?)\s+$")
_NAMING_VERB: Final = re.compile(
    r"\b(?:named|called|nicknamed|renamed|known\s+as)\s+$", re.IGNORECASE)
"""A replaced name right after a naming verb states the name itself ("used to be called
Juno"): that is the judge's to correct, never a rewording's."""
_VOWELS: Final = frozenset("aeiouAEIOU")
_MODIFIERS: Final = (
    "other|new|old|older|younger|little|big|first|second|third|pet|baby|best|dear|late|"
    "former|adopted|rescue|family"
)
_DESCRIBED: Final = re.compile(
    r"(?:['’]s|\b(?:his|her|their|its))\s+(?:(?:" + _MODIFIERS + r")\s+)?"
    r"(?P<word>[a-z][a-z-]*)(?P<gap>,?\s+)$",
)
"""A possessive descriptor right before a name ("the user's cat ", "Blair's other cat, "):
one word, or one of a closed set of modifiers and one word, so a verb ("Blair's dog
chases ") never counts. The name only identifies what the descriptor describes."""
_PLURALS: Final = frozenset({
    "children", "grandchildren", "stepchildren", "godchildren", "people", "men", "women",
    "gentlemen", "folk", "wives", "geese", "mice", "sheep", "deer", "fish", "cattle", "oxen",
})
"""Plural person and animal words without a final "s", and words that are their own plural."""
_ADJECTIVES: Final = frozenset(_MODIFIERS.split("|")) | {
    "poor", "sweet", "young", "darling", "beloved", "tiny", "lovely", "brave"}
"""Words right before a name that describe it as part of one noun phrase ("little Leo")."""
_SLOTS: Final = frozenset({
    "about", "above", "across", "after", "against", "along", "among", "around", "as", "at",
    "before", "behind", "below", "beside", "besides", "between", "beyond", "by", "despite",
    "during", "except", "for", "from", "in", "including", "inside", "into", "like", "near",
    "of", "off", "on", "onto", "opposite", "outside", "over", "past", "plus", "since", "than",
    "through", "to", "toward", "towards", "under", "unlike", "until", "upon", "via", "with",
    "within", "without", "and", "or", "but", "nor", "both", "either", "neither",
})
"""Prepositions and conjunctions, after which a noun phrase of its own can stand."""
_VERBS: Final = frozenset({
    "met", "saw", "took", "gave", "told", "drove", "rode", "taught", "bought", "brought",
    "caught", "left", "found", "made", "sent", "kept", "heard", "held", "fed", "led", "hit",
    "let", "beat", "bit", "threw", "knew", "paid", "sold", "shot", "won", "wrote", "got",
    "forgot", "forgave", "chose", "hid", "lost", "woke", "ran", "meet", "see", "visit", "help",
    "love", "like", "hate", "adore", "miss", "know", "trust", "invite", "thank", "hug", "join",
})
"""Verbs without a verb ending that often come right before a name ("met Joe")."""
_POSSESSED: Final = re.compile(
    r"(?:['’]s|s['’]|\b(?:his|her|their|its|my|your|our|two|three|four|five|six|seven|eight|"
    r"nine|ten|several|many))\s+(?:[a-z][a-z-]*\s+){0,2}$")
"""A possessive or a number and up to two words, right before a word of its description."""
_DETERMINED: Final = re.compile(
    r"\b(?:the(?! user\b)|an?)\s+(?:[a-z][a-z-]*\s+){0,2}$", re.IGNORECASE)
"""An article and up to two words, right before a word of its description."""
_LAST_WORD: Final = re.compile(r"(?P<word>[A-Za-z][a-z-]*),?\s+$")
"""The word, an optional comma and the space right before a name."""
_STARTS_LIST: Final = re.compile(r"^\s*(?:,\s*\S|,?\s*(?:and|or|&)\s)")
"""Text after a name that goes on with a list ("Joe and Anna", "Joe, Anna")."""
_NAME_WORD: Final = r"(?:[A-Z][\w’'-]*|[\u4e00-\u9fff]+)"
_LIST_BEFORE: Final = re.compile(
    r"(?<![\w’'-])(?P<word>[A-Za-z][a-z-]*),?\s+(?:" + _NAME_WORD + r"(?:\s+" + _NAME_WORD
    + r")?(?:,\s+(?:(?:and|or|&)\s+)?|\s+(?:and|or|&)\s+))+$")
"""A word and the names of a list before a name ("friends Anna and ", "kids Mia, Sam, ")."""
_OWNER: Final = re.compile(
    r"(?P<owner>[\w-]+)(?P<mark>['’]s|s['’])\s+(?:[a-z][a-z-]*\s+){0,2}$")
"""The possessive right before a description and up to two words of it ("user's oldest ")."""
_LEADING_APPOSITION: Final = re.compile(
    r"^(?P<appositive>(?:the|a|an)\s[^,]+|[^,]*['’]s\s[^,]+),\s+(?P<rest>\S.*)$",
    re.IGNORECASE,
)
"""After a leading name, the appositive that can stand for it ("Juno, the user's cat,
sleeps" gives "The user's cat sleeps")."""
_STANDS_ALONE: Final = re.compile(
    r"(?:^|\b(?:with|to|for|of|on|at|by|from|about|near|beside|behind|toward|towards|"
    r"around|like)\s+)$",
    re.IGNORECASE,
)
"""Where "the" and a descriptor can stand for a name: the start of the statement or
right after a preposition, never after a verb or another word of a noun phrase."""
_DETERMINER: Final = (
    r"(?i:\b(?:a|an|the|this|that|these|those|my|your|his|her|its|our|their|am|is|are"
    r"|was|were|be|been|being))|['’]s")
DETERMINED: Final = re.compile(rf"(?:{_DETERMINER})\s+$")
"""An article, a determiner, a possessive or a copula right before a word: the word says what
somebody or something is ("the user's landlord", "a hamster"), and is no name on its own."""
_IN_PHRASE: Final = re.compile(rf"(?:{_DETERMINER}|\b[A-Z][\w.’'-]*)\s+$")
"""Words a name right after is part of another noun phrase or what something is: an
article, a determiner or possessive ("a Luna toy"), a copula ("The manager is Tom."), or
a capitalized word ("Mrs. Green"); a possessive description never stands for it there."""
_COPULA_AFTER: Final = re.compile(r"^\s+(?:is|was|are|were)\s+(?P<rest>[^.;!?]*)")
_RELATING: Final = re.compile(r"['’]s\b|\b(?:his|her|their|its|my|your|our)\b")
_NAMING_BEFORE: Final = re.compile(
    r"\b(?:named|called|nicknamed|renamed|known\s+as)\b", re.IGNORECASE)
"""A naming verb anywhere before a name: the name is what something was named ("The user
named the puppy Biscuit.")."""
_TITLE: Final = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+$")
"""A title right before a name, which goes with it ("Mrs. Green")."""
_LATER_NAME: Final = re.compile(r"^\s+[A-Z]")
"""A capitalized word right after a name: the name is part of a longer one ("Tom Smith")."""
_BUSINESS_HEADS: Final = (
    "Pizza|Pizzeria|Bakery|Bakeshop|Diner|Cafe|Café|Coffee|Bar|Grill|Pub|Kitchen|Deli|"
    "Restaurant|Bistro|Tavern|Inn|Shop|Shack|Store|Market|Garage|Salon|Barbershop|Pharmacy|"
    "Books|Bookstore|Burgers|Tacos|Bagels|Donuts|Steakhouse|Brewery|Eatery|Place|Gym|Fitness|"
    "BBQ|Barbecue|Smokehouse|Seafood|Sushi|Ramen|Noodles|Wings|Chicken|Grocery|Hardware|"
    "Cleaners|Laundromat|Studio|Auto|Motors|Repair|Cantina|Taqueria|Trattoria|Creamery|Lounge|"
    "Saloon|Rental|Rentals|Tires|Plumbing|Catering|Liquor|Liquors|Electronics|Furniture|"
    "Jewelers|Jewelry|Florist|Pawn|Outfitters|Emporium|Boutique|Tailors|Supply|Supplies|Outlet|"
    "Warehouse|Depot|Mart|Spa|[A-Z][a-z]+(?:store|shop|mart)"
)
_OWN_THINGS: Final = (
    "jobs?|shifts?|appointments?|interviews?|gigs?|internships?|exams?|party|parties|"
    "meetings?|stalls?|stands?|booths?"
)
"""Words after a business's name that make the whole a person's own thing there ("Joe's
Bakery job", "Kim's Salon appointment")."""
_BUSINESS: Final = re.compile(
    r"^['’]s(?:\s+[A-Z][\w’'-]*)*?\s+(?:" + _BUSINESS_HEADS + r")(?:['’]s)?(?![\w’'-])"
    r"(?!\s+[A-Z])(?!\s+(?:" + _OWN_THINGS + r")\b)")
"""A possessive and capitalized words that end in a word for a business or a place ("'s
Pizza", "'s Corner Cafe"): with the name before it, the name of that business."""
_EATERIES: Final = (
    "restaurants?|diner|eatery|bistro|joint|buffet|pizzeria|takeout|cafe|café|bakery|deli|pub|"
    "tavern|steakhouse|cantina|taqueria|trattoria"
)
_CLOSING: Final = (
    "about|across|after|against|along|around|as|at|before|behind|beside|between|by|during|"
    "for|from|in|inside|into|like|near|next|of|off|on|onto|opposite|outside|over|past|since|"
    "than|through|till|to|toward|towards|under|until|up|via|with|within|without|and|or|but|"
    "nor|so|because|while|when|where|which|who|whose|that|if|though|although|once|is|are|was|"
    "were|be|been|has|have|had|will|would|can|could|should|may|might|must|does|do|did|a|an|"
    "the|this|these|those|every|each|all|some|most|many|several|few|one|two|three|four|five|"
    "six|seven|eight|nine|ten|twice|again|often|always|usually|sometimes|daily|weekly|"
    "monthly|yearly|regularly|today|tonight|yesterday|tomorrow|now|then|recently|lately|"
    "already|still|last|ago|early|late|later|soon|together|alone|too|also|downtown|uptown|"
    "nearby|instead|anymore|there|here|almost|nearly|just|only|even|first"
)
"""Words that can follow a place's name without being part of it."""
_SERVED: Final = re.compile(
    r"^['’]s(?:\s+[A-Z][\w&-]*)+(?:\s+(?:" + _EATERIES + r")(?![\w’'-])"
    r"(?!\s+(?:" + _OWN_THINGS + r")\b)|\s+(?:is|was)\s+(?:(?:(?:the\s+user|[\w-]+)['’]s|a|an|"
    r"the|this|that|my|his|her|their|its|our|your)\s+)?(?:(?!(?:" + _CLOSING + r")\b)[\w-]+\s+)"
    r"{0,2}(?:" + _EATERIES + r"|bar|gym|shop|store|salon|spa|clinic|studio|market|supermarket|"
    r"grocery|brewery|spot|business|company|chain|franchise)(?![\w’'-])(?:\s*(?:$|[.,;:!?])|"
    r"\s+(?:" + _CLOSING + r")\b))")
"""A possessive and capitalized words that an eatery's word follows ("'s Thai restaurant"),
or that a copula says is a business ("'s Pho is the user's favorite restaurant")."""
_TITLED: Final = re.compile(r"^['’]s(?P<words>(?:\s+[A-Z][\w&-]*)+)(?P<rest>.*)$", re.DOTALL)
"""A possessive, the capitalized words after it and the rest of the text."""
_PHRASE_END: Final = re.compile(
    r"^(?:\s*$|['’]s(?![\w’'-])|\s*[.,;:!?)&\"”]|\s+(?:\d|(?:" + _CLOSING + r")(?![\w’'-])))")
"""What ends a name: the end of the text, a possessive, a mark, a number or a closing word."""
_NUMBER: Final = (
    r"\d[\w.,:/-]*|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|"
    r"seventy|eighty|ninety|hundred|thousand|dozen"
)
"""A number in digits or in words."""
_AUXILIARY: Final = re.compile(
    r"^\s+(?:is|are|was|were|has|have|had|will|would|can|could|should|may|might|must|does|"
    r"do|did|isn['’]t|aren['’]t|wasn['’]t|weren['’]t|hasn['’]t|haven['’]t|hadn['’]t|won['’]t|"
    r"wouldn['’]t|can['’]t|cannot|couldn['’]t|shouldn['’]t|doesn['’]t|don['’]t|didn['’]t)"
    r"(?![\w’'-])")
"""A copula or an auxiliary right after a subject ("Tom is", "Joe has", "Joe can't")."""
_PLACE_BEFORE: Final = re.compile(
    r"\b(?:at|from|to|near|past|outside|toward|towards|opposite)\s+$", re.IGNORECASE)
"""A preposition that puts what follows at a place, unlike "in", "on" or "by", which also
take a car, a device or someone who did something."""
_OWN_NAMED: Final = re.compile(
    r"Mitzvah|Christening|Baptism|Communion|Confirmation|Graduation|Wedding|Birthday|"
    r"Anniversary|Recital|Funeral|Party|Shower|Reunion|Thanksgiving|Christmas|Easter|"
    r"Halloween|Hanukkah|Quinceañera|Quinceanera|Game|Match|Meet|Tournament|Concert|Play|"
    r"Ceremony|Fair|Practice|Rehearsal|Housewarming|Sale|Conference|Dinner|Lunch|Brunch|"
    r"Luncheon|Banquet|Celebration|Gala|Reception|Premiere|Performance|Competition|Contest|"
    r"Race|Marathon|Commencement|Orientation|Memorial|Exhibit|Exhibition|Hometown|University|"
    r"College|Instagram|Facebook|TikTok|YouTube|Twitter|"
    r"LinkedIn|Pinterest|Snapchat|WhatsApp|WeChat|Weibo|Gmail|Outlook|Spotify|Netflix|Venmo|"
    r"PayPal|Discord|Reddit|Telegram|Dropbox|Slack|Zoom")
"""Capitalized words for a person's own occasion, event, school, hometown or account ("Ed's
Bar Mitzvah", "Leo's Soccer Game", "Leo's College", "Kim's Gmail"), never a place's or a
business's last word."""
_FIRM_PRACTICE: Final = re.compile(
    r"\b(?:Dental|Medical|Family|Law|Legal|Veterinary|Vet|Chiropractic|Pediatric|Therapy|"
    r"Counseling|Nursing|Eye|Group|Private|Accounting)\s+Practice$")
"""A practice that is a business ("Joe's Dental Practice"), unlike "Leo's Football Practice"."""
_QUALIFIED: Final = re.compile(r"Dinner|Lunch|Brunch|Luncheon|Banquet|Practice|Sale|Fair|Meet|"
                               r"Match|Game|Play")
"""Words for an event that alone may also name a business ("Joe's Lunch"): they name the
person's own event only after another capitalized word ("Leo's Soccer Game")."""
_APPOSED: Final = re.compile(r"^(?:\s*[(\[–—-]|['’](?!s(?![\w’'-])))")
"""A bracket, a dash or an apostrophe without "s" right after a name ("Leo (the user's son)",
"Chris' car"), whose words a possessive description in the name's place would repeat or
break."""
_CHAIN: Final = re.compile(r"(?:[\w-]+['’]s\s+)+(?:[a-z][a-z-]*\s+)?[a-z][a-z-]*,?\s+$")
"""The possessives and the words of a description right before a name ("user's son's friend
")."""
_KIN_VARIANT: Final = re.compile(r"\b(?:grand|great-|step-?|half-)[a-z]+|\b[a-z]+-in-law\b")
"""A kin word that, unless it is a tie word itself ("grandma"), names someone other than its
plain form does ("granddaughter", "sister-in-law")."""
_LISTED: Final = re.compile(r"^\s*,\s+(?:[A-Z][\w’'-]*|the user)(?:,|\s+(?:and|or)\s)")
"""A comma and a name or the user that a comma, "and" or "or" follows: the name starts a
list ("Leo, Mia and the user"), which says nothing about who the name is."""
_RELATIONAL_SUBJECT: Final = re.compile(
    r"^(?P<subject>(?:[Tt]he user|[A-Z][\w-]*)['’]s(?:\s+[a-z][a-z-]*){1,3})"
    r"\s+(?:is|was)\s+(?:(?:named|called)\s+)?\S")
"""A naming correction's possessive subject: "The user's coworker is named ...",
"Avery's guinea pig is ..."."""
_RELATIONAL_OBJECT: Final = re.compile(
    r"^[^,;:]+?\s+(?:is|was)\s+(?P<subject>(?:the user|[A-Z][\w-]*)['’]s(?:\s+[a-z][a-z-]*)"
    r"{1,3})\.$")
"""A naming head that identifies a name by a possessive description: "Priya is the user's
coworker."."""
_PERSON_VERBS: Final = frozenset({
    "met", "meet", "meets", "rode", "ride", "rides", "drove", "drive", "drives", "fed", "feed",
    "feeds", "walked", "walk", "walks", "brushed", "brush", "brushes", "hugged", "hug", "hugs",
    "kissed", "kiss", "kisses", "married", "marry", "marries", "invited", "invite", "invites",
    "texted", "text", "texts", "thanked", "thank", "helped", "help", "helps", "babysat",
    "babysit", "babysits", "hired", "hire", "hires"})
"""Verbs whose object is a person or an animal ("met Joe", "rode Thunder", "fed Luna")."""
_OBJECT_OF: Final = re.compile(r"(?<![\w’'-])(?P<verb>[a-z]+)\s+$")
"""The lowercase word right before a name."""
_WITH_BEFORE: Final = re.compile(r"\bwith\s+$", re.IGNORECASE)
_USER_AND: Final = re.compile(r"^\s*the user\s+(?:and|&)\s+$", re.IGNORECASE)
"""The user and a name, starting the statement ("The user and Tom play chess.")."""
_CO_AGENTS: Final = re.compile(
    r"^(?:\s*,\s+(?:[A-Z][\w’'-]*|[\u4e00-\u9fff]+|the user(?!['’])))*,?\s+(?:and|or)\s+"
    r"(?:[A-Z][\w’'-]*|[\u4e00-\u9fff]+|the user(?!['’]))(?![\w’'-])")
"""The other names of a list that a name starts ("Joe and the user", "Leo, Mia and the user");
the list counts only when the user is one of them."""
_SUBJECT_WORDS: Final = re.compile(r"^\s+(?P<word>[a-z][a-z-]*)(?![\w-])(?P<rest>.*)$", re.DOTALL)
"""The lowercase word right after a name and the rest of the text."""
_BRANDED: Final = re.compile(r"^\s*&|^\s+(?:and|&)\s+[A-Z][\w’'-]*['’]s(?![\w’'-])")
"""An ampersand, or "and" and another possessive name, right after a name ("Ben & Jerry's",
"Ben and Jerry's"): the name is part of a business's or a brand's name."""
_PHRASE_DONE: Final = re.compile(
    r"^(?:\s*$|\s*[.,;:!?)]|\s+(?:" + _CLOSING + r")(?![\w’'-]))")
"""What ends a noun phrase: the end, a mark or a closing word."""
_KIN_DONE: Final = re.compile(
    r"^(?:\s*$|\s*[.,;:!?)]|['’]s?(?![\w’'-])|\s+[A-Z\u4e00-\u9fff]|\s+(?:" + _CLOSING
    + r")(?![\w’'-]))")
"""What ends a relative's or an animal's noun phrase: the end, a mark, a possessive, a name
("Joe's dog Rex") or a closing word."""
_PLURAL_OWNER: Final = re.compile(
    r"^['’]\s+(?!(?:" + _CLOSING + r")(?![\w’'-]))[a-z]")
"""A plural possessive and a lowercase word other than a closing word right after a relative's
or an animal's word ("kids' school"): its noun phrase goes on."""
_OWNED: Final = re.compile(
    r"^['’]s\s+(?P<first>[a-z][a-z-]*|\d[\w-]*)(?![\w-])(?P<rest>.*)$", re.DOTALL)
"""A possessive, the word after it and the rest of the text."""


@dataclass(frozen=True, slots=True)
class HeadRepairV1:
    """One planned rewording of a head a committing correction outdated.

    The commit writes it as the head's next version in the correction's own transaction:
    op ``revise``, reason ``rewording``, no candidate, the correction's verdict. Every
    field the rewording does not list is the head's own, its support included: the new
    wording states less than the old one, so the head's own quotes still support it.

    Attributes:
        memory_id: The head's memory.
        statement_digest: The digest of the head statement the repair was planned from;
            the commit repairs only a head that still states it, so a support-only move
            of the head (re-binding) keeps the repair and any other move drops it.
        statement: The repaired statement.
        keywords: The repaired keywords.
        embedding: The repaired statement's vector, from the owner's embedding journal.
        embedding_space: The vector's space.
        embedding_input_digest: ``sha256`` of the repaired statement's UTF-8 bytes.
        replaced: For a name change of the ``agent`` release, the old name: the commit
            also cuts it out of the head's quotes, and a wording that states the renamed
            entity's possessive description is written only on quotes that show it.
        description: The possessive description the wording states for the renamed
            entity, which its quotes must show; None when it states none.
    """

    memory_id: str
    statement_digest: str
    statement: str
    keywords: tuple[str, ...]
    embedding: tuple[float, ...]
    embedding_space: str
    embedding_input_digest: str
    replaced: str | None = None
    description: str | None = None


@dataclass(frozen=True, slots=True)
class DescriptorChangeV1:
    """The replaced and the new value a correction's statement names.

    Attributes:
        old: The replaced value as the statement writes it, without an article.
        new: Its replacement, likewise.
        naming: The statement corrects a name (``is named NEW, not OLD``); a naming
            head that gives the old name is never edited, since the correction
            corrects that head itself. The possessive form is never a name change.
    """

    old: str
    new: str
    naming: bool


def _value(text: str) -> str | None:
    """A replaced or new value without its leading article or adverbs, if it is one."""
    value = _TRAILING.sub("", _LEADING.sub("", text.strip())).strip()
    tokens = token_seq(value)
    if not tokens or len(tokens) > MAX_VALUE_TOKENS or any(
        token in _EXCLUDED or any(char.isdigit() for char in token) for token in tokens
    ):
        return None
    return value


def descriptor_change(statement: str) -> DescriptorChangeV1 | None:
    """Read the value a correction's statement replaces and its replacement.

    Only one assertion in a closed repairing form is read, ending the statement:
    a subject, a copula (``is``, ``are``, ``was`` or ``were``), optionally ``named`` or
    ``called``, the new value, then ``not``, ``rather than`` or ``instead of`` and the
    replaced value; or an owner, ``has``, ``had`` or ``owns``, ``a``/``an`` and
    the new value, then ``not``, ``rather than`` or ``instead of``, ``a``/``an`` and the
    replaced value ("Avery has a hamster, not a guinea pig."), always a kind.
    A subject that reports or quotes (``Blair said that ...``), a statement with a
    quotation mark, and a value that is not a short descriptor or name give no change.

    Args:
        statement (str): The accepted correction's statement.

    Returns:
        DescriptorChangeV1 | None: The replaced and the new value, or None when the
            statement does not name both in one of those forms.
    """
    if any(char in _QUOTES for char in statement):
        return None
    text = statement.strip()
    match = _COPULAR.match(text) or _POSSESSIVE.match(text)
    if match is None or _REPORT.search(match["subject"]):
        return None
    old, new = _value(match["old"]), _value(match["new"])
    if old is None or new is None or name_norm(old) == name_norm(new):
        return None
    naming = match.re is _COPULAR and match["naming"] is not None
    if naming and not (is_name(old) and is_name(new)):
        return None
    return DescriptorChangeV1(old=old, new=new, naming=naming)


def kind_assertion(statement: str) -> tuple[str, str] | None:
    """The subject and the new kind of a plain kind assertion.

    The statement is one assertion ``<subject> is|are|was|were a|an NEW``, ending it, with
    no negation or contrast, no quotation mark and no reporting subject; the new kind is
    a value under the same rules as `descriptor_change`'s ("Avery's pet Mochi is a
    hamster." gives ``("Avery's pet Mochi", "hamster")``).

    Args:
        statement (str): The accepted correction's statement.

    Returns:
        tuple[str, str] | None: The subject and the new kind, or None.
    """
    if any(char in _QUOTES for char in statement) or _NEGATION.search(statement):
        return None
    match = _KIND_ASSERTION.match(statement.strip())
    if match is None or _REPORT.search(match["subject"]):
        return None
    new = _value(match["new"])
    return None if new is None else (match["subject"], new)


def named_kinds(statement: str, names: Collection[str]) -> tuple[str, ...]:
    """The kind words by which a head names a pet with one of ``names``.

    The kind is one to three lowercase words in one of `_NAMED_KIND_FORMS` and a value
    under `descriptor_change`'s rules; a head that only mentions a kind without naming
    the pet ("Avery has a guinea pig.") names none.

    Args:
        statement (str): The head's statement.
        names (Collection[str]): The pet's names.

    Returns:
        tuple[str, ...]: The distinct kind words, in the order found.
    """
    found: dict[str, str] = {}
    for name in names:
        if not name.strip():
            continue
        for form in _NAMED_KIND_FORMS:
            pattern = form.replace("{name}", re.escape(name))
            for match in re.finditer(pattern, statement):
                value = _value(match["kind"])
                if value is not None and not token_contained(name, value):
                    found.setdefault(name_norm(value), value)
    return tuple(found.values())


def kind_change(statement: str, kinds: Collection[str]) -> DescriptorChangeV1 | None:
    """The kind change of a plain kind assertion, its replaced kind read from the heads.

    ``kinds`` are the kind words by which the heads the judge related ``contradicts``
    name the same pet (`named_kinds`), without the new kind and the pet's own broad
    type. They must agree on exactly one value, under ``name_norm``, which the
    correction's statement does not hold; that value is the replaced kind ("Avery's pet Mochi is
    a hamster." beside "Avery's guinea pig is named Mochi." replaces "guinea pig").

    Args:
        statement (str): The accepted correction's statement.
        kinds (Collection[str]): The heads' kind words for the pet.

    Returns:
        DescriptorChangeV1 | None: The kind change, or None.
    """
    assertion = kind_assertion(statement)
    if assertion is None:
        return None
    new = assertion[1]
    values = {name_norm(kind): kind for kind in kinds if name_norm(kind) != name_norm(new)}
    if len(values) != 1:
        return None
    (old,) = values.values()
    if _value(old) != old or _occurrences(statement, old):
        return None
    return DescriptorChangeV1(old=old, new=new, naming=False)


def exact_name_spans(name: str, text: str) -> tuple[tuple[int, int], ...]:
    """Find the admitted spelling at token boundaries, including in unspaced scripts. A sign at
    an end of the name is no part of a token ("J.B.", "Robert Downey Jr.").

    Args:
        name: An admitted name to locate.
        text: The original source text.

    Returns:
        Half-open character offsets into the original text. Token boundaries use
        folded coordinates, so their offsets are never used to slice the source.
    """
    start = text.find(name)
    own = token_spans(name, original=True) if start >= 0 else []
    if not own:
        return ()
    lead, trail = own[0][1], len(name) - own[-1][2]
    tokens = token_spans(text)
    starts = {start for _, start, _ in tokens}
    ends = {end for _, _, end in tokens}
    found: list[tuple[int, int]] = []
    while start >= 0:
        end = start + len(name)
        if (len(folded(text[:start + lead])) in starts
                and len(folded(text[:end - trail])) in ends):
            found.append((start, end))
        start = text.find(name, start + 1)
    return tuple(found)


def _occurrences(text: str, value: str) -> list[re.Match[str]]:
    """Whole-word, case-insensitive occurrences of a value; a possessive may follow."""
    return list(re.finditer(r"(?<![\w-])" + re.escape(value) + r"(?![\w-])", text,
                            re.IGNORECASE))


def _described(before: str, after: str, descriptor: str) -> str:
    """A kind replaced by its generic descriptor; an ``a``/``an`` before it follows suit."""
    new = descriptor
    if not before.strip():
        new = new[:1].upper() + new[1:]
    article = _ARTICLE.search(before)
    if article is not None:
        chosen = "an" if new[:1] in _VOWELS else "a"
        if article["article"][:1].isupper():
            chosen = chosen.capitalize()
        before = before[:article.start("article")] + chosen + " "
    return before + new + after


def _identified(after: str) -> bool:
    """Whether what follows a name says who the name is: an apposition ("Tom, the user's
    manager, ..."), or a copula whose complement relates it to someone, by a possessive or
    a person or animal word ("Raj is the user's friend.", "Tom was a classmate of the
    user."), unlike one that describes it ("Sarah is a chef.", "Tom is very strict.")."""
    if after.lstrip().startswith(","):
        return not _LISTED.match(after)
    copula = _COPULA_AFTER.match(after)
    return copula is not None and bool(
        _RELATING.search(copula["rest"]) or ties(copula["rest"]))


def _own_event(words: Sequence[str]) -> bool:
    """Whether a name's capitalized words name the person's own relative, occasion, event,
    college, hometown or account by their last word, unless they name a practice of a
    profession ("Joe's Dental Practice")."""
    last = words[-1]
    event = _OWN_NAMED.fullmatch(last) is not None and (
        len(words) > 1 or _QUALIFIED.fullmatch(last) is None)
    return bool(ties(last) or event) and not _FIRM_PRACTICE.search(" ".join(words))


def _named_place(before: str, after: str) -> bool:
    """Whether a name is part of a business's or a place's name a dropped name keeps too:
    capitalized words after its possessive that end in a word for a business or a place
    ("Joe's Pizza"), that an eatery's word or a copula saying it is a business follows ("Joe's
    Thai restaurant"), or that end the name after a place preposition ("at Dan's Gym before
    work") and name no own relative, occasion, event, college, hometown or account."""
    if _BUSINESS.match(after) is not None or _SERVED.match(after) is not None:
        return True
    titled = _TITLED.match(after)
    if titled is None or not _PLACE_BEFORE.search(before):
        return False
    return not _own_event(titled["words"].split()) and _PHRASE_END.match(
        titled["rest"]) is not None


def _reads_as_verb(word: str) -> bool:
    """Whether a lowercase word reads as a verb: one of `_VERBS`, a word of five letters or
    more ending in "ed", or a word ending in "s" (`_plural`: "barks", "loves")."""
    return word in _VERBS or (len(word) >= 5 and word.endswith("ed")) or _plural(word)


def _kin_ends(rest: str, placed: bool) -> bool:
    """Whether a relative's or an animal's word after a possessive ends its noun phrase (the
    text after it is ``rest``): the end, a mark, a possessive, a name or a closing word
    (`_KIN_DONE`: "Joe's wife is", "Joe's dog Rex", "Joe's mom's car", "Joe's parents' for a
    week") or, unless a place preposition comes before the name (``placed``), a word that
    reads as a verb ("Joe's dog barks"); never a noun it describes ("Joe's pet store", "Joe's
    sister company"), nor a plural possessive that a lowercase word other than a closing word
    follows (`_PLURAL_OWNER`: "Joe's kids' school", "Joe's parents' house")."""
    if _PLURAL_OWNER.match(rest) is not None:
        return False
    if _KIN_DONE.match(rest) is not None:
        return True
    following = _SUBJECT_WORDS.match(rest)
    return not placed and following is not None and _reads_as_verb(following["word"])


def _possessed_kin(before: str, after: str) -> bool:
    """Whether the possessive after a name gives a person or an animal tied to the person:
    "'s", then a person or animal word (`_person_word`), after a modifier or a number or not,
    that ends its noun phrase (`_kin_ends`: "Joe's wife", "Joe's little brother", "Joe's two
    kids")."""
    owned = _OWNED.match(after)
    if owned is None:
        return False
    placed = _PLACE_BEFORE.search(before) is not None
    first, rest = owned["first"], owned["rest"]
    if _person_word(first) and _kin_ends(rest, placed):
        return True
    if first not in _ADJECTIVES and re.fullmatch(_NUMBER, first) is None:
        return False
    second = _SUBJECT_WORDS.match(rest)
    return second is not None and _person_word(second["word"]) and _kin_ends(
        second["rest"], placed)


def _person_position(before: str, after: str) -> bool:
    """Whether a name stands where it reads as a person or an animal, so a possessive
    description may stand for it: before a possessive that gives a person or an animal tied
    to them (`_possessed_kin`); as the subject that starts the statement, in a list with the user
    ("Joe and the user", "Leo, Mia and the user") or before a copula, an auxiliary or a word
    that reads as a verb and no copula or auxiliary after it ("Tom is very strict.", "Joe
    moved to Seattle.", unlike "Jordan sneakers are comfortable."); right after "The user and"
    at the start; after "with" where its phrase ends ("went bowling with Joe."); or after a
    verb whose object is a person or an animal (`_PERSON_VERBS`: "met Joe", "rode Thunder").
    Never before "&" or "and" and another possessive name ("Ben & Jerry's")."""
    if _BRANDED.match(after) is not None:
        return False
    if re.match(r"^['’]s(?![\w’'-])", after) is not None:
        return _possessed_kin(before, after)
    if not before.strip():
        listed = _CO_AGENTS.match(after)
        if listed is not None and re.search(r"\bthe user\b", listed.group(0)) is not None:
            return True
        if _AUXILIARY.match(after) is not None:
            return True
        subject = _SUBJECT_WORDS.match(after)
        return (subject is not None and _reads_as_verb(subject["word"])
                and _AUXILIARY.match(subject["rest"]) is None)
    if _USER_AND.match(before) is not None:
        return True
    if _WITH_BEFORE.search(before) is not None:
        return _PHRASE_DONE.match(after) is not None
    verb = _OBJECT_OF.search(before)
    return verb is not None and verb["verb"] in _PERSON_VERBS


def _other_tie(before: str, relational: str) -> bool:
    """Whether the description right before a name names its holder by a person or animal
    word that is not the renamed entity's own ("the user's son's friend" or "the user's
    sister-in-law" beside "the user's son" or "the user's sister"): the name is someone
    else's there."""
    chain = _CHAIN.search(before)
    if chain is None:
        return False
    words = chain.group(0)
    if any(TIES.get(variant.group(0)) is None and variant.group(0) not in relational
           for variant in _KIN_VARIANT.finditer(words)):
        return True
    own = ties(relational)
    return any(not found & own for found in word_ties(words))


def _plural(word: str) -> bool:
    """Whether a word is plural: one of `_PLURALS`, or ending in "s" but not in "ss", "us"
    or "is" ("friends", "kids", unlike "boss" or "octopus")."""
    return word in _PLURALS or (word.endswith("s") and not word.endswith(("ss", "us", "is")))


def _person_word(word: str) -> bool:
    """Whether a lowercase word names a person or an animal by a tie, in the singular or the
    plural ("coach", "kids", "daughters", "puppies"), or is a plural of `_PLURALS`."""
    if word in TIES or word in _PLURALS:
        return True
    singulars = (word[:-3] + "y" if word.endswith("ies") else "",
                 word[:-2] if word.endswith("es") else "", word[:-1] if word.endswith("s") else "")
    return any(singular in TIES for singular in singulars if singular)


def _verb_like(word: str, listed: bool) -> bool:
    """Whether a lowercase word reads as a verb: one of `_VERBS`, a word ending in "ed" or
    "ing", or, unless a list of names follows, in "s" ("loves"), which a plural noun heading
    the list also ends in ("teammates Joe and Sam")."""
    return word in _VERBS or word.endswith(("ed", "ing")) or (not listed and _plural(word))


def _noun_head(prefix: str, word: str, listed: bool) -> bool:
    """Whether the word right before a name ends a noun phrase the name stands in: a person
    or animal word or a modifier ("coach Joe", "kids Leo", "little Leo"), or a word of a
    possessive's or a number's description that is no verb ("the user's soccer teammate
    Joe"), unlike a preposition, a conjunction or a verb ("with Joe", "the user's mom loves
    Joe"). ``prefix`` is the text before the word."""
    lower = word.lower()
    if lower in _SLOTS:
        return False
    if _person_word(lower) or lower in _ADJECTIVES:
        return True
    return _POSSESSED.search(prefix) is not None and not _verb_like(lower, listed)


def _stands(before: str, after: str) -> bool:
    """Whether a noun phrase of its own can stand where a name is: at the start of the
    statement, or after a word and a space that ends no noun phrase the name stands in
    (`_noun_head`), never right after a bracket, a dash or another mark."""
    if not before.strip():
        return True
    last = _LAST_WORD.search(before)
    return last is not None and not _noun_head(
        before[:last.start()], last["word"], _STARTS_LIST.match(after) is not None)


def takes_a_pronoun(text: str, start: int, end: int) -> bool:
    """Whether "someone" can stand for the name at ``start``: where a noun phrase of its own
    can (`_stands`), beside no article, title, copula or other part of a name, and after no
    noun that says what the one named is ("the plumber Joe", unlike "the dog bit Joe")."""
    before, after = text[:start], text[end:]
    if (_IN_PHRASE.search(before) or _LATER_NAME.match(after) or _APPOSED.match(after)
            or _in_list(before) or _named_place(before, after)):
        return False
    last = _LAST_WORD.search(before)
    if last is None:
        return not before.strip() or before.rstrip().endswith(",")  # "In 2020, Elio moved."
    return _stands(before, after) and (
        last["word"].lower() in _SLOTS or _DETERMINED.search(before[:last.start()]) is None
        or _verb_like(last["word"].lower(), _STARTS_LIST.match(after) is not None))


def _in_list(before: str) -> bool:
    """Whether a name follows other names of a list that a plural description heads ("the
    user's friends Anna and ", "the user's kids Mia, Sam and "): the description is all of
    theirs, so no wording of one of them alone fits it."""
    found = _LIST_BEFORE.search(before)
    return found is not None and _plural(found["word"].lower()) and _noun_head(
        before[:found.start("word")], found["word"], True)


def _same_owner(prefix: str, relational: str) -> bool:
    """Whether the possessive right before a description of a name is the renamed entity's
    own owner ("The user's oldest " before "son" for "the user's son"), unlike another
    owner's ("The user's friends' " before "son")."""
    found = _OWNER.search(prefix)
    owner = re.match(r"^(?:the\s+)?(?P<owner>[\w-]+)['’]s\s", relational, re.IGNORECASE)
    return (found is not None and owner is not None and found["mark"] != "s'"
            and found["mark"] != "s’" and found["owner"].lower() == owner["owner"].lower())


def _nameless(before: str, after: str, descriptor: str | None,
              relational: str | None = None, *, titled: bool = False) -> str | None:
    """A name taken out of a head: dropped after a possessive descriptor or before a
    leading appositive (with ``relational``, one naming the renamed one's tie or a possessive
    description with no other tie), else the
    possessive description ``relational`` where a noun phrase of its own can stand, the name
    reads as the person or the animal (`_person_position`) and no bracket, dash or bare
    apostrophe follows it, else "the" and the descriptor where a noun phrase can; never a
    name that is part of a business's or a place's name (`_named_place`), part of a longer
    name, one of the names a plural description heads, or a name a description of someone
    else gives. After a title (``titled``: "Mrs. Green") the name is only dropped after a
    description."""
    if _named_place(before, after) or _LATER_NAME.match(after) or _in_list(before):
        return None
    described = _DESCRIBED.search(before)
    if described is not None and (_plural(described["word"]) or (
            relational is not None and _other_tie(before, relational))):
        return None
    if described is None and relational is not None:
        # The name right after the description's own words only identifies what they
        # describe ("The user's piano teacher Mrs. Green gave ...").
        tail = re.split(r"['’]s\s+", relational, maxsplit=1)[-1]
        described = re.search(r"(?<![\w-])" + re.escape(tail) + r"(?P<gap>,?\s+)$", before)
        if described is not None and not _same_owner(before[:described.start()], relational):
            return None
    if described is not None:
        gap = described["gap"]
        if "," in gap:
            if not after.startswith(","):
                return None
            after = after[1:]
        return before[:len(before) - len(gap)] + after
    if titled:
        return None
    listed = relational is not None and _LISTED.match(after) is not None
    if not before.strip() and after.startswith(",") and not listed:
        apposition = _LEADING_APPOSITION.match(after[1:].strip())
        if apposition is None:
            return None
        appositive = apposition["appositive"]
        own = ties(appositive)
        if relational is not None and ((own and not own & ties(relational)) or (
                not own and not _RELATING.search(appositive))):
            # The apposition describes someone else ("Tom, the neighbor, ...") or says what
            # the name does ("Joe, a chef, ..."), which no wording without the name keeps.
            return None
        return f"{appositive[:1].upper()}{appositive[1:]} {apposition['rest']}"
    if relational is not None and (_identified(after) or _NAMING_BEFORE.search(before)):
        return None
    if (relational is not None and not _IN_PHRASE.search(before) and _stands(before, after)
            and not _APPOSED.match(after) and _person_position(before, after)):
        new = relational
    elif descriptor is not None and _STANDS_ALONE.search(before):
        new = f"the {descriptor}"
    else:
        return None
    if not before.strip():
        new = new[:1].upper() + new[1:]
    return before + new + after


def repaired_statement(
    statement: str, change: DescriptorChangeV1, *, names: Collection[str],
    descriptor: str | None, relational: str | None = None,
) -> str | None:
    """Reword a head's one occurrence of the replaced value without either value.

    The head must hold the replaced value exactly once as whole words, outside every
    name it gives; under a name change a naming head that gives the replaced name is
    never edited, nor a replaced name right after a naming verb, which states the name
    itself. A kind takes ``descriptor`` ("Avery's pet is named Mochi."), with an
    article ``a``/``an`` before it following its first letter. A name that is part of a
    business's or a place's name its capitalized words give ("Joe's Pizza", "at Joe's Gym"),
    part of a longer name ("Joe Smith"), or one of the names of a list a plural description
    heads ("the user's friends Joe and Anna", "the user's kids Mia and Leo") is not reworded.
    A name is dropped, with a title before it ("Mrs. Green"), when a singular possessive
    descriptor precedes it ("The user's cat sleeps on the windowsill all day.", also "the
    user's cat, Juno, sleeps"), unless with ``relational`` that description names its holder
    by a person or animal word ``relational`` does not ("the user's son's friend Leo") or
    belongs to another owner ("the user's friends' son Leo"), or when a leading appositive
    can stand for it ("Juno, the user's cat, sleeps" gives "The user's cat sleeps"), which
    with ``relational`` must name the renamed one's tie or be a possessive description with
    no other tie ("Joe, a chef, cooked" and "Tom, the user's neighbor, waved" are not
    reworded); otherwise, with ``relational`` and no title before the name, it becomes that
    possessive description where the name reads as the person or the animal
    (`_person_position`): as the subject that starts the statement ("Tom is very strict.",
    "Joe moved to Seattle.", "Joe and the user went fishing."), right after "The user and",
    after "with" where its phrase ends ("went bowling with Joe."), after a verb whose object
    is a person or an animal ("met Joe", "rode Thunder"), or before a possessive that gives a
    person or an animal tied to them by a word that ends its phrase ("Joe's wife", "Joe's two
    kids", unlike "Joe's kids' school"); never right after an article, a
    determiner, a copula, a capitalized word, a mark or a word that ends a noun phrase the
    name stands in ("the user's soccer teammate Joe", "little Leo"), before a bracket, a dash
    or an apostrophe without "s" ("Leo (the user's son)", "Chris' car"), and never where a
    copula or an apposition identifies the name ("Raj is the user's friend.", which is then
    not reworded at all). So the description stands for no name in "moved to Austin", "is in
    June", "Joe's Pizza", "at Joe's", "Joe's never disappoints" or "Joe's car". Otherwise
    the name becomes "the" and
    ``descriptor`` at the start of the statement or right after a preposition ("The pet's
    bowl is blue.", "plays with the pet"); and anywhere else the head is not reworded. A
    value starting the statement keeps its capital. The result is canonical, differs from
    the head, still contains every name the head gives and holds neither value.

    Args:
        statement (str): The head's statement.
        change (DescriptorChangeV1): The correction's replaced and new value.
        names (Collection[str]): The names the head's naming annotations give.
        descriptor (str | None): The corrected entity's generic descriptor
            (`generic_descriptor`), or None when it has none.
        relational (str | None): The renamed entity's possessive description
            (`relational_descriptor`), for a name change only.

    Returns:
        str | None: The reworded statement, or None when the head cannot be reworded
            by this substitution alone.
    """
    if descriptor is not None and generic_descriptor(descriptor, change) != descriptor:
        return None
    if change.naming and any(name_norm(name) == name_norm(change.old) for name in names):
        return None
    found = _occurrences(statement, change.old)
    if len(found) != 1:
        return None
    start, end = found[0].span()
    before, after = statement[:start], statement[end:]
    title = _TITLE.search(before) if change.naming else None
    if title is not None:
        before = before[:title.start()]
    if change.naming and _NAMING_VERB.search(before):
        return None
    for name in names:
        if any(match.start() < end and start < match.end()
               for match in _occurrences(statement, name)):
            return None
    # A possessive description stands only for the name as written: "mark" is no "Mark".
    exact = found[0].group(0) == change.old
    text = _nameless(before, after, descriptor, relational if exact else None,
                     titled=title is not None) if change.naming else (
        None if descriptor is None else _described(before, after, descriptor))
    if text is None:
        return None
    try:
        result = canonical_statement(text)
    except ValueError:
        return None
    if (result == statement or not all(token_contained(name, result) for name in names)
            or _occurrences(result, change.old) or _occurrences(result, change.new)):
        return None
    return result


def repaired_keywords(keywords: Sequence[str], change: DescriptorChangeV1, *,
                      descriptor: str | None) -> tuple[str, ...]:
    """Reword the replaced value in a head's keywords, keeping their order.

    A keyword that holds the replaced value as whole words takes the head's new wording
    instead: ``descriptor`` for a kind, nothing for a name. A keyword left empty is
    dropped, one that would grow past its bound or still hold the value is dropped, and
    a repeat of an earlier one is dropped, so the head is never found by either value.

    Args:
        keywords (Sequence[str]): The head's keywords.
        change (DescriptorChangeV1): The correction's replaced and new value.
        descriptor (str | None): The kind's generic descriptor; unused for a name.

    Returns:
        tuple[str, ...]: The reworded keywords, unique under ``name_norm``.
    """
    new = "" if change.naming else (descriptor or "")
    repaired: list[str] = []
    seen: set[str] = set()
    for keyword in keywords:
        value = keyword
        for match in reversed(_occurrences(keyword, change.old)):
            value = value[:match.start()] + new + value[match.end():]
        value = " ".join(value.split())
        key = name_norm(value)
        if (not key or key in seen or len(value) > MAX_KEYWORD_CHARS
                or _occurrences(value, change.old) or _occurrences(value, change.new)):
            continue
        seen.add(key)
        repaired.append(value)
    return tuple(repaired)


_GENERIC: Final = re.compile(r"^[a-z]+(?: [a-z]+){0,2}$")
_NOT_GENERIC: Final = frozenset({"person", "user", "participant", "people", "thing", "entity"})
"""Entity types that read wrongly as a possessive descriptor ("Avery's person")."""


def generic_descriptor(entity_type: str, change: DescriptorChangeV1) -> str | None:
    """The descriptor that stands for a corrected kind or a renamed entity's name.

    A head reworded with the new kind restates the correction itself ("Avery's hamster
    is named Mochi." beside "Avery's pet Mochi is a hamster, not a guinea pig."), keeps
    a kind the next correction must change again and needs the correction's quotes, so it
    takes the entity's own broad type instead ("Avery's pet is named Mochi."), which
    the head's own quotes support ("my guinea pig Mochi"); a renamed entity's name becomes
    "the" and this descriptor where no descriptor precedes it ("The pet's bowl is blue.").
    It is the free-text type the extraction declared for the entity, used only when
    it is one to three lowercase words, not a person, and shares no word with the
    replaced or the new value.

    Args:
        entity_type (str): The named entity's free-text type.
        change (DescriptorChangeV1): The correction's replaced and new value.

    Returns:
        str | None: The descriptor, or None when the type is no usable descriptor.
    """
    value = entity_type.strip()
    if not _GENERIC.fullmatch(value) or value in _NOT_GENERIC:
        return None
    words = set(token_seq(value))
    if words & (set(token_seq(change.old)) | set(token_seq(change.new))):
        return None
    return value


def qualified_role(statement: str, name: str) -> str | None:
    """Read a role with a capitalized subject area, as in “Lin is the user's Go teacher.”

    Only the modifier can change case for the naming grammar. Keep the original
    words for the description, and require an actual relationship as the head.
    """
    pieces = statement.rsplit(" ", 2)
    if len(pieces) != 3 or not statement.startswith(name + " "):
        return None
    before, modifier, role = pieces
    if not ties(role) or token_contained(name, modifier):
        return None
    found = tied_name(" ".join((before, modifier.lower(), role)))
    if found is None or found[1] != name:
        return None
    description = " ".join((modifier, role)).rstrip(".")
    if found[0] != description.lower():
        return None
    return statement[len(name):].strip().partition(" ")[2].rstrip(".")


def relational_descriptor(statements: Sequence[str], change: DescriptorChangeV1) -> str | None:
    """The possessive description a renamed entity is identified by, for a name.

    The first of ``statements`` that gives one: a naming correction's subject ("the user's
    coworker" of "The user's coworker is named Priyanka, not Priya.", "the user's manager"
    of "The user's manager is Jim, not Tom."), or the description a naming head identifies
    the name by ("Priya is the user's coworker."). It is "the user's" or a capitalized
    owner's possessive and one to three lowercase words, and holds neither value.

    Args:
        statements (Sequence[str]): The correction's statement, then the naming heads it
            changes.
        change (DescriptorChangeV1): The name change.

    Returns:
        str | None: The description, starting in lowercase, or None.
    """
    for statement in statements:
        # The correction can repeat the old spelling after the role. Read
        # only the role, leaving the actual statement and its quotes intact.
        prefix = None
        if change.naming and len(spans := exact_name_spans(change.old, statement)) == 2:
            if descriptor_change(statement) != change:
                continue
            start, end = spans[0]
            prefix = statement[:start].rstrip()
            statement = prefix + statement[end:]
        match = _RELATIONAL_SUBJECT.match(statement) or _RELATIONAL_OBJECT.match(statement)
        if match is None:
            subject = qualified_role(statement, change.old)
            if subject is None:
                continue
        else:
            subject = match["subject"]
        if prefix is not None and subject != prefix:
            continue
        if token_contained(change.old, subject) or token_contained(change.new, subject):
            continue
        return subject[:1].lower() + subject[1:] if subject.startswith("The ") else subject
    return None


__all__ = [
    "MAX_VALUE_TOKENS",
    "DescriptorChangeV1",
    "HeadRepairV1",
    "descriptor_change",
    "exact_name_spans",
    "generic_descriptor",
    "relational_descriptor",
    "kind_assertion",
    "kind_change",
    "named_kinds",
    "qualified_role",
    "repaired_keywords",
    "repaired_statement",
]
