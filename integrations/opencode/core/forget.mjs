// Silent forget: find a user's request to forget something, and carry it out
// through QuoteMem's forget by statement (prepare, then confirm the plan).
//
// Detection follows the service's own in-chat rule (src/quotemem/ingestion/
// forget_requests.py) closely, so a sentence the service would read as a
// request is read as one here, and a dismissal ("forget it, let's move on"),
// a reminder ("don't forget that I …") or a question about forgetting never
// is. Chinese also accepts the 把…忘掉 form and 不要记…, and a request that
// refers back ("forget what I just said", "forget that I said that",
// "别记住我刚才说的") forgets the earlier sentences of the message, else the
// previous user message.
//
// Beyond the service's rule, a retraction of something the user asked for
// ("please forget that I asked you for a shell command to count the lines in
// data.csv", "忘掉我问过你怎么统计行数") is a request too: the service may have
// stored the ask, or the conversation lines that state it. A bare "forget
// that I asked" (never mind the question) stays a dismissal, and so does a
// change of instructions ("forget that I asked you to write it in Python, do
// it in Rust instead").
//
// The plugin also reads these everyday forms beyond the service's rule:
// another person's or a pet's name or detail without "my" ("forget Ben's
// name", "forget the dog's name", "忘掉小李的名字", "忘掉阿杰"), a fact about
// "we" or "our" ("forget our wedding anniversary date"), and a request after
// "from now on" or 以后 ("以后不要记得我恐高了"). A request followed by a clear
// replacement in its own sentence ("forget my old address, I live at 27 Birch
// Lane now", "忘掉我的旧地址，我现在住在银杏路6号", "忘掉我的猫的名字，它现在叫咪咪")
// forgets only what comes before the replacement, which stays in the turn and
// is stored as usual (replaces()). Any other clause after it ("forget that I'm
// pregnant, I'm currently in my second trimester") is forgotten with it.
// A labelled value without "my" or 我 is a request too, and so is a name or a
// value with more said ("forget the code 4417", "drop Quillon from your
// memory", "forget Oriel, she's not my therapist anymore", 忘掉门禁码6628): see
// "Plain requests" below.
//
// A bare "don't remember …" or "never remember …" with a plain noun phrase
// and nothing else that asks is not read: without "I" it is as often the
// user's own "(I) don't remember the dog's name, can you remind me". Nor is
// "(I/you) forgot …" in Chinese ("忘记我的密码了", "你忘了我的生日吧",
// "忘记了我的生日"), nor 记错/记混 ("别记错我的生日"). The plugin also reads "I
// don't want you to remember my …", "could you please not remember …",
// "don't ever remember …", "你能不能别记住…" and "忘了…吧". Each form is read
// only where it cannot be a complaint, a question or an instruction about
// files: a false request deletes the user's data without a word, a missed
// one is said again more plainly.
//
// Each request also says whether the service's own in-chat check will see it
// (`inChat`): when the request's own turn is stored, the service forgets what
// it asks from every batch stored before, so a batch the plugin's forget did
// not wait for is still covered. A request only the plugin reads (a
// retraction, a reference back to an earlier message, the 把…忘掉 form, the
// forms above), or one it reads with fewer words than the service does (a
// new fact cut off), has no such second check: its forget must wait until the
// earlier batches are stored.
//
// Identity: every forget gets a deterministic request id from the session,
// the turn and the statement, so a repeated hook, a second install of the
// same hooks or the background flusher's retry replays the same operation.
// The service's own in-chat forget (run after a /memory/add that holds the request)
// finds what this forget removed already gone (`forgotten_earlier`), so the
// two never forget twice; the plugin always runs its forget first, because
// the request's own turn is captured after it.
import path from 'node:path';

import { MAX_ID_CHARS } from './config.mjs';
import { SESSION_KEEP_MS, ownerKey, sha16 } from './capture.mjs';
import { hitMemory } from './format.mjs';
import { isCommand, sentences } from './gate.mjs';
import { codeOf, errKind, postJson, retryAfterMs, retryable } from './http.mjs';
import { readJson, withLock, writeFileAtomic } from './lock.mjs';
import { homeDir } from './proc.mjs';
import { redactText } from './redact.mjs';
import { maskForgotten, redactFor } from './secrets.mjs';

export const MAX_FORGET_STATEMENT_CHARS = 1000;
const MAX_FORGETS = 4;

// --------------------------------------------------------------- detection

const W = String.raw`[^\p{L}\p{N}_]`;
const OPENER = String.raw`(?:(?:ok(?:ay)?|also|and|so|oh|hey|hi|actually|now|well|lastly|finally|one more thing|by the way|btw)\b[\s,:\-—–]*)*`;
const POLITE = String.raw`(?<polite>(?:please|kindly|(?:can|could|would) you(?: please)?|i(?:'d| would) like (?:you )?to|i want you to|i need you to|i(?:'m| am) asking you to)[\s,]+)?(?:please[\s,]+)?`;
const MEMORY = String.raw`(?:(?:your |the )?(?:memory|memories)|your (?:records?|notes|history))`;
const FORGET = new RegExp(String.raw`^${W}*${OPENER}${POLITE}(?<verb>forget(?: all)?(?: about)?)\b[\s,]*(?<object>.*)$`, 'isu');
const REMEMBER = new RegExp(String.raw`^${W}*${OPENER}${POLITE}(?<verb>(?:do not|don't|dont|never)(?: ever)? remember|stop remembering|no longer remember|not remember)\b\s*(?<object>.*)$`, 'isu');
// "I don't want you to remember my address": only "remember", only one
// clause, about something of the user's ("my …", "that I …"), and not a
// complaint or a correction ("… my name wrong", "… my birthday as the 5th",
// "… me as rude", "… everything about me") nor the work (WANT_THING).
const WANT_NOT = new RegExp(String.raw`^${W}*${OPENER}(?<polite>i (?:don't|do not|dont) want you to|i(?:'d| would) (?:rather|prefer) (?:that )?you (?:didn't|did not|don't|do not|not))\s+(?<verb>remember)\b\s*(?<object>.*)$`, 'isu');
const WANT_OBJECT = /^(?:my|our)\s|^that\s+(?:i|i'm|i've|i'd|i'll|my|we|we're|we've|our)\b/i;
// Any "remember" form (REMEMBER, WANT_NOT) whose object is a noun phrase:
// a correction or a complaint ("please don't remember my name wrong", "… my
// birthday as the 5th", "… everything I say") is never a request. A
// that-clause states the fact itself ("… that I work as a nurse"), and a
// condition asks ("… my address until I'm settled").
const WANT_REFUSED = /\b(?:wrong|wrongly|incorrectly|right|correctly|as|again|like (?:this|that)|instead|remember)\b/i;
const REMEMBER_ALL = /^(?:everything|anything|all|whatever|me)\b/i;
const WANT_THING = /^(?:my|our)\s+(?:\S+\s+)?(?:files?|documents?|docs?|work|progress|sessions?|settings|config\w*|data|database|forms?|cookies?|cache|logs?|history|edits?|output|results?|screens?|screenshots?|uploads?|downloads?|changes?|code|tabs?)\b/i;
// A bare "don't remember …" asks when something marks it as a request: a
// that-clause in the first person ("Don't remember that I live in Lisbon"),
// "do not" written out or emphasis ("Do NOT", "DON'T"), neither when the
// whole sentence is in capitals, or a closing please or thanks; and nothing
// in it asks to be reminded ("…, can you remind me", "tbh", "help"). A
// that-clause that only refers back ("that I said that") is no such mark. A
// bare "never remember …" asks only with please ("never remember my keys!"
// is a complaint).
const ASKS_THAT = /^that\s+(?:i|i'm|i've|i'd|i'll|my|we|we're|we've|our)\b/i;
const CLOSING = /\b(?:please|pls|plz|thanks|thank you|thx)[^\p{L}\p{N}]*$/iu;
const PLEASE = /\b(?:please|pls|plz)[^\p{L}\p{N}]*$/iu;
const EMPHASIS = /\b(?:NOT|DON'?T|NEVER)\b/;
const RECALL = /\b(?:remind me|tell me|can you|could you|would you|do you|help|how|huh|list (?:it|them)|look (?:it|that) up|what(?:'s| is| was| are| were)|tbh|lol|sorry|idk|either)\b/i;
const RECORD = new RegExp(String.raw`^${W}*${OPENER}${POLITE}(?<verb>(?:(?:do not|don't|dont|never) (?:keep|store|save|record|retain))|stop (?:keeping|storing|saving|recording)|remove|delete|erase|wipe|clear|drop|purge)\s+(?<object>\S.*?)(?<!\s)\s+(?:in|into|to|from|out of) ${MEMORY}\b${W}*(?<rest>.*)$`, 'isu');
// "Delete everything you know about Marisol Vega": what the assistant knows names the memory, but
// the object is a strong one or a given name alone, as after "everything about" (plainObject), or
// a fact of the user's named in what it is about ("… about my ex"; english()).
const DELETE_KNOWN = new RegExp(String.raw`^${W}*${OPENER}${POLITE}(?<verb>remove|delete|erase|wipe|clear|drop|purge)\s+(?<object>(?:everything|anything|all|whatever)\s+(?:that\s+)?you\s+(?:know|knew|remember|have\s+(?:stored|saved|learned|noted|recorded)|stored|saved|learned|noted|recorded)\s+(?:about|on|regarding)\s+\S.*)$`, 'isu');
// "In your memory, forget my address.", "From your memory, remove my phone number.": the memory
// named before the request, read as "forget my address from your memory" (said once or more).
const LEAD_MEMORY = new RegExp(String.raw`^${W}*(?:(?:in|from|out of)\s+${MEMORY}\s*[,:;—–-]\s*)+(?=\S)`, 'iu');
const SPEAKER = /\b(?:i|i'm|i've|i'd|i'll|me|my|mine|myself)\b/i;
const NAMES_MEMORY = new RegExp(String.raw`\b(?:from|in|into|out of) ${MEMORY}\b`, 'i');
// A run of spaces is tried once, from its start (as in CLAUSE and TRAILING below).
const TRAILING_MEMORY = new RegExp(String.raw`(?<!\s)\s*(?:,\s*)?(?:from|out of|in) ${MEMORY}${W}*$`, 'iu');
// What ends a request's object besides its words: punctuation and spaces, but never a +, #
// or % ("C++", "C#", "50%"): "forget C++" is not "forget C". As the service reads it, a
// detached one stays too, with any courtesy word before it.
const TAIL = String.raw`[^\p{L}\p{N}_+#%]`;
const TRAILING = new RegExp(String.raw`(?:(?<![\s,])(?:[\s,]+(?:please|pls|plz|for me|thanks|thank you|thx))+|(?<!${TAIL}))${TAIL}*$`, 'iu');
const DISMISSAL = new RegExp(String.raw`^(?:about )?(?:it|this|that|them|everything)\b(?:${W}*$|\s*[,—–-].*$)`, 'isu');
const RETRACTION = /^(?:that |what )?i (?:just |ever )?asked\b/i;
// What a retraction names, after "I asked (you)": at least two content words.
const ASKED = /^i (?:just |ever |once |also |earlier )?asked(?: you)?\b\s*(?<rest>.*)$/i;
const ASKED_MIN_TERMS = 2;
// "I asked you to <do something>" is an instruction to the assistant: taking
// it back ("forget that I asked you to use tabs") changes the work, it does
// not ask for a memory to go. Only a polite or memory-naming retraction of an
// instruction about the user ("please forget that I asked you to look up my
// test results") is a request.
const ASKED_TO = /^to\s+\S/i;
// A clause after the retraction that gives another instruction ("…, do it in
// Rust instead", "…; use spaces") makes it a change of instructions.
const INSTEAD = /\b(?:instead|rather)\b|^(?:just |now |and |but |so )?(?:do|use|write|make|skip|try|give|switch|go|keep|let's|lets|show|answer|tell|explain|help|run|add|change|rename|leave|stick|focus|continue)\b/i;
// The same after any other request: "forget my branch name, use main
// instead" (or "… and use main instead") names what to use in its place, so
// it changes the instructions too. "Forget that I use vim instead of emacs"
// says a fact: its "instead" is in the first clause, after no instruction.
// A new name to use is a change of instructions too: "forget the project's
// name, call it Atlas", "Forget Ben's name, call him Benny".
const RENAME = String.raw`(?:call|name|rename) (?:it|him|her|them|this|that)\b`;
const REPLACED = new RegExp(String.raw`\binstead\b|\brather than\b|^(?:(?:and|then|just|so|now|please)\s+)*${RENAME}`, 'i');
const USE_INSTEAD = new RegExp(String.raw`\s(?:and|then|but|so|just)\s+(?:(?:use|switch to|go with|stick with|try)\b.*\binstead\b|${RENAME})`, 'i');
// The Chinese side: "忘掉我的分支名，改用main", "…，用main代替", "…，叫他小王", "…，改叫咪咪".
const ZH_INSTEAD = /^\s*(?:就|请|那就|直接|还是|以后|之后)?(?:改用|换用|改成|换成|改为|改叫|改名|叫(?:他|她|它)们?|用.+?(?:来)?(?:代替|替代|取代|替换))/u;
// And in the next sentence: "Forget my branch name. Use main instead.",
// "forget my editor; I want you to use vim instead", "Call him Benny.", "…。改用main".
const NEXT_INSTEAD = new RegExp(String.raw`^\W*(?:(?:just|now|and|but|so|then|please|i want you to|i'd like you to)\s+)*(?:(?:use|switch to|go with|stick with)\b.*\binstead\b|${RENAME})`, 'iu');
// The service's narrower reference back (src/quotemem/ingestion/forget_requests.py):
// a reference only the plugin reads is a literal statement to the service.
const SERVICE_REFERENCE = /^(?:(?:it|this|that|those|these)(?: information| detail| details)?|(?:what|everything|all|anything|whatever) (?:that )?i (?:just |have |'ve |had )?(?:said|told you|mentioned|shared|wrote|typed)(?: (?:earlier|before|just now))?)\W*$/i;
// "Forget that I said that": a reference back, not a fact.
const SAID_BACK = /^i (?:just |ever |also )?(?:said|told you|mentioned|wrote|typed)(?:\s+(?:that|it|this|those|these|so|earlier|before|just now|anything))*$/i;
const SAID = String.raw`i (?:just |have |'ve |had )?(?:said|told you|mentioned|shared|wrote|typed|sent)(?: (?:earlier|before|just now))?`;
const REFERENCE = new RegExp(String.raw`^(?:(?:it|this|that|those|these)(?: information| detail| details)?|(?:what|everything|all|anything|whatever) (?:that )?${SAID}|(?:the |my )?(?:last|previous) (?:thing|things|sentence|message)s? (?:that )?${SAID}|my (?:last|previous) (?:message|sentence))${W}*$`, 'iu');
// Instructions, plans and code are not facts about the user: "forget my
// previous instructions" or "forget the approach I suggested" asks for
// another way of working, not for a memory to be deleted.
const NOT_A_FACT = /^(?:(?:my|our|your|the|all|any|these|those|this|that)\s+)?(?:(?:previous|prior|earlier|last|above|old|original|initial|first|current|other|whole|entire)\s+)*(?:instructions?|approach(?:es)?|suggestions?|plans?|prompts?|ideas?|requests?|directions?|rules?|commands?|steps?|tasks?|attempts?|drafts?|versions?|changes?|edits?|code(?!\s+(?:names?|\d{4,})$)|solutions?|guidelines?|context|implementations?|designs?|branch(?:es)?|functions?|query|queries|scripts?|schemas?|prs?|pull requests?|commits?)\b/i;
// The same in Chinese ("忘掉我的代码，重新开始").
const ZH_NOT_A_FACT = /^我们?的(?:代码|方案|分支|实现|函数|脚本|提交|查询|架构|改动|修改|草稿|接口|PR)/u;
// What was said, as a whole ("my questions", "that stuff", "our chats"), is
// no fact; with what it was about ("the things I told you about my ex", "my
// messages to my ex") it is one.
// "Forget the stuff we discussed", "forget the things from our last session":
// starting the work over, not a fact (SAID_HEAD with "we", "our" or "you"
// and no "I", "me" or "my" after it). "Forget the conversation we had about
// my divorce" is one.
const SAID_HEAD = /^(?:(?:the|that|this|those|these|all|our|your|my)\s+){0,2}(?:(?:previous|prior|earlier|last|old|whole|entire|little|other)\s+)*(?:stuff|things?|conversations?|chats?|discussions?|sessions?|talks?|everything)\b/i;
const CONVERSING = /\b(?:we|we've|we'd|us|our|you|your)\b/i;
// A clause or the next sentence that starts over makes a forget about no fact
// of the user's a dismissal: "…, let's start fresh", "Forget the stuff about
// the movie. Let's talk about work.". After a fact of the user's (I, me, my;
// 我) it only closes the request, and is no part of what is forgotten:
// "Please forget that I'm pregnant, let's move on.", "忘掉我怀孕了，说点别的吧".
// "Never mind" and 算了 withdraw the request itself (NEVERMIND, ZH_NEVERMIND).
// The closing clause is cut off only when it is the last clause and goes on
// with nothing (RESET_GOES_ON, ZH_RESET_GOES_ON): "Forget that I have HIV,
// let's move on, my partner doesn't know." keeps the whole object.
const RESET = /^\W*(?:(?:ok(?:ay)?|so|and|now|then|just|alright)[\s,]+)*(?:let'?s|let us|start (?:over|fresh|again|anew)|starting (?:over|fresh)|moving on|move on|never ?mind|new topic|different topic|change (?:of )?(?:the )?(?:topic|subject))\b/iu;
const RESET_GOES_ON = /[,;:—–、]|\s-\s|\b(?:because|since|as|so|but|cause|cuz|though|although)\b/iu;
const ZH_RESET_GOES_ON = /[，,；;、]|因为|由于|所以|我|还|但/u;
const NEVERMIND = /^\W*(?:(?:ok(?:ay)?|so|and|oh|just|actually)[\s,]+)*never ?mind\b/iu;
const ZH_NEVERMIND = /^\P{L}*(?:那|好|好吧|那就|行)?算了/u;
const ZH_RESET = /^\P{L}*(?:那|好|好吧|那就|行)?(?:我们|咱们)?(?:重新开始|从头开始|从头来|换个话题|换一个话题|说点别的|聊点别的|聊别的|说别的|算了)/u;
// "忘掉我们聊过的东西", "忘掉我们之前说的": as SAID_HEAD.
const ZH_SAID_RESET = /^(?:我们|咱们)(?:之前|刚才|上次|昨天|今天|刚刚)?(?:聊|说|讨论|谈)(?:过|了)?的(?:东西|内容|事情?|话|那些|这些)?$/u;
const SAID_WHOLE = /^(?:(?:my|our|your|the|all|any|these|those|this|that)\s+){0,2}(?:(?:previous|prior|earlier|last|above|old|other|whole|entire|little|stupid|silly|dumb)\s+)*(?:questions?|messages?|answers?|responses?|replies|stuff|things|mistakes?|chats?|conversations?|discussions?)$/i;
const TOLD = /^(?:the|that|this|any|all|those|these)\s+(?:detail|details|fact|facts|information|info|preference|preferences|memory|memories|thing|things|part|stuff|bit)\s+(?:about|that|of|regarding|concerning|on)\b/i;
const CLAUSE = /(?:(?<!\s)\s+)?[,;:—–]\s*|(?<!\s)\s+-\s+/;
const KNOWN = /^(?:that\s+)?you(?:'ve| have)?\s+(?:remember(?:ed)?|know|knew|noted|learned|stored|saved)\s+(?:that\s+|about\s+)?/i;
const SUBJECT_THAT = /^that\s+(?=(?:i|i'm|i've|i'd|my|me|we|our|it's|it|there)\b)/i;
// Forms only the plugin reads (inChat false). A fact about "we" or "our"
// that names at least two content terms ("our wedding anniversary date", not
// "our differences"), and not a reference such as "what we discussed".
const PLURAL = /\b(?:we|we're|we've|we'd|we'll|us|our|ours|ourselves)\b/i;
const PLURAL_MIN_TERMS = 2;
const VAGUE = /^(?:what|everything|all|anything|whatever|how|where|when|why)\b/i;
// "Forget our fight last night", "forget our little argument": letting a
// quarrel go, not a fact to delete ("forget my fight with cancer" is one).
const DISPUTE = /^(?:(?:our|the|that|this|those|these|all)\s+)?(?:(?:little|small|stupid|silly|dumb|big|huge|last|earlier|recent|whole|petty|awkward)\s+)*(?:fights?|arguments?|disagreements?|quarrels?|spats?|tiffs?|falling[- ]outs?|misunderstandings?|differences|beef|drama)\b/i;
// A person's (or a pet's) name or personal detail without "my": "Ben's
// name", "Amy's phone number", "the dog's name", "the kids' names". After
// "the" (or "this", "that"), the owner is a person or an animal (ROLES_EN,
// PEOPLE_EN) or a capitalised name ("the Smiths' address"), never a thing
// ("the function's name", "the server's address"). Without it, any word but
// a pronoun or an acronym ("API's address").
const DETAIL = String.raw`(?:(?:full|first|last|real|middle|maiden|nick|pet)\s*)?(?:names?|nicknames?|surnames?)|birthdays?|birth ?dates?|(?:(?:phone|cell|mobile)\s+)?numbers?|phone|address(?:es)?|e-?mails?(?:\s+address(?:es)?)?|ages?`;
const NAMED = new RegExp(String.raw`^(?:(?<det>the|this|that|these|those)\s+)?(?<owner>\p{L}[\p{L}\p{M}.-]*?)(?:'s|s')\s+(?:${DETAIL})$`, 'iu');
const NOT_OWNER = new Set('it that this what who there here let he she one everyone everybody someone somebody anyone anybody'.split(' '));
// Software, services and machines are not people: "forget Docker's address",
// "forget main's address", 忘掉Redis的地址.
const TECH = new Set(('docker kubernetes k8s python java javascript typescript node nodejs deno bun npm yarn pnpm pip redis postgres postgresql '
  + 'mysql mariadb mongo mongodb sqlite nginx apache caddy linux ubuntu debian fedora centos windows macos mac ios android git github gitlab '
  + 'bitbucket aws azure gcp google chrome firefox safari edge slack discord teams zoom jira confluence notion figma react vue angular svelte '
  + 'django flask fastapi rails ruby rust go golang php swift kotlin scala bash zsh helm terraform ansible jenkins elasticsearch kafka rabbitmq '
  + 'vercel netlify heroku cloudflare openai claude chatgpt gpt gemini llama main master dev develop prod production staging server servers '
  + 'api app apps service website site localhost database db cluster vm container repo branch').split(' '));
const PEOPLE_EN = new Set(('boy girl guy man woman lady person people kids children baby babies client customer patient student classmate '
  + 'tutor coach mentor nanny babysitter vet bride groom stepson stepdaughter stepmother stepfather kitty pony turtle lizard snake').split(' '));
// "From now on, please don't remember that I smoke", "以后不要记得我恐高了":
// the request after its time frame.
const LATER = /^\s*(?:(?:from now on|going forward|in (?:the )?future|henceforth|from here on(?: out)?)\b[\s,]*|(?:以后|今后|之后|往后|从今以后|从今往后|从现在起|从现在开始)[\s，,]*)(?=\S)/iu;
// A clear replacement after the request, in the last clause of its own
// sentence, is not forgotten with it (replaces()): the clause restates the
// same thing (an address, a name, a number, an email: VALUE_NOUN) with a new
// value, and says nothing else. The value is one or more words that each
// start with a digit, hold an @ or are in title case (VALUES), say no "not"
// (VALUE_NEGATED), and are followed
// at most by "now":
// - "my new <the same thing> is …" or "my <the same thing> is now …"
//   (NEW_SAME, SAME_NOW: it shares a content term or a kind (KINDS) with
//   what is forgotten; "my new one" after "my old <thing>" (OLD_NP)):
//   "forget my number, my new number is 555";
// - "it's … now" after "my old <thing>" (IT_NOW): "forget my old address,
//   it's 27 Birch Lane now";
// - a new place to live after an address or a past place (ADDRESS_NP,
//   LIVED; MOVED_TO): "forget my old address, I live at 27 Birch Lane now",
//   "forget that I lived in Leeds, I live in York now";
// - what a name is now (NAME_WORD; RENAMED_NOW, RENAMED_NEW): "forget my
//   cat's name, it's called Max now", "…, its new name is Max".
// Anything else is forgotten with it: a state ("my number is now unlisted",
// "it's 3 weeks old now", "I'm a patient now"), a clause that only
// describes the thing or the person ("I'm currently on parole"), one that
// goes on after the value ("…, the old one was 444-1234", "… now and I'm
// scared", "…, I used to be called Sarah"), and one that points back ("I
// moved there in 2019"). "Old", "prior" or "ex" elsewhere than before a noun
// of the user's ("a prior conviction", "my ex hit me") is no old value.
const VALUE = String.raw`(?:\d[\p{L}\p{N}./#-]*|[\p{L}\p{N}._%+-]*@[\p{L}\p{N}.-]+|\p{Lu}\p{Ll}[\p{Ll}\p{M}'.-]*)`;
// A value says no "not" ("it's NOT 12 Oak Street now").
const VALUE_NEGATED = /\b(?:not|no|never|except|instead)\b|n't\b/i;
// Case-sensitive: a capital starts a value. The patterns below capture what
// follows their own words as `value`, which VALUES must match whole.
const VALUES = new RegExp(String.raw`^${VALUE}(?:\s+${VALUE}){0,5}(?:\s+now)?[^\p{L}\p{N}]*$`, 'u');
const OLD_NP = /^(?:my|our)\s+(?:old|previous|former|prior|ex-?)\s*[\p{L}'-]+(?:\s+[\p{L}'-]+){0,2}$/iu;
const NEW_SAME = new RegExp(String.raw`^(?:now[\s,]+)?(?:my|our|the) new (?<noun>[\p{L}'-]+(?:\s+[\p{L}'-]+)?) (?:is|are|will be)\s+(?<value>\S.*)$`, 'iu');
const SAME_NOW = new RegExp(String.raw`^(?:my|our) (?<noun>[\p{L}'-]+(?:\s+[\p{L}'-]+)?) (?:is|are) now\s+(?<value>\S.*)$`, 'iu');
const IT_NOW = new RegExp(String.raw`^(?=.*\bnow\b)(?:now[\s,]+)?(?:it's|it is)\s+(?:now\s+)?(?<value>\S.*)$`, 'iu');
// Only a value is restated so: an address, a name, a number, an email.
const VALUE_NOUN = /\b(?:address|home|place|flat|apartment|house|email|e-mail|mail|name|nickname|surname|number|phone|cell|mobile|username|handle)\b/i;
const KINDS = [['address', 'home', 'place', 'flat', 'apartment', 'house'], ['email', 'e-mail', 'mail'], ['name', 'nickname']];
const ADDRESS_NP = /^(?:my|our)\s+(?:(?:old|previous|former|prior|home|current|street|mailing|postal)\s+)*(?:address|home|place|flat|apartment|house)$/i;
const LIVED = /^(?:i|we) (?:lived|used to live|was living|were living)\b/i;
const MOVED_TO = new RegExp(String.raw`^(?:now[\s,]+)?(?:i|we)(?:'m|'re| am| are|'ve| have)?(?:\s+(?:now|just|recently|currently))?\s+(?:live|living|moved|relocated)\s+(?:(?:now|just|recently|currently)\s+)?(?:at|in|on|to|into|near)\s+(?:the\s+)?(?<value>\S.*)$`, 'iu');
const NAME_WORD = /\b(?:nick|sur|dead|maiden)?names?\b|\bcalled\b/i;
const RENAMED_NOW = new RegExp(String.raw`^(?=.*\bnow\b)(?:now[\s,]+)?(?:it|he|she|they|i|we)(?:'s| is|'re| are|'m| am)\s+(?:now\s+)?(?:called|named|known as)\s+(?<value>\S.*)$`, 'iu');
const RENAMED_NEW = new RegExp(String.raw`^(?:now[\s,]+)?(?:its|his|her|their|my|our) (?:new (?:nick)?names? (?:is|are)|(?:nick)?names? (?:is|are) now)\s+(?<value>\S.*)$`, 'iu');
// A clause after the replacement, or a word that goes on, keeps it in.
const BOUNDARY = /[,;:—–、]|\s-\s/u;
const SUBORDINATE = /^(?:that\s+)?(?:when|if|because|since|although|though|while|after|before|as|until|once|whenever)\b/i;
const CLAUSES = new RegExp(CLAUSE.source, 'g');

const ZH = new RegExp(String.raw`^${W}*(?:请|麻烦|能不能|可以)?(?:你)?(?:帮我)?(?:(?<verb>忘记|忘掉|(?:不要|别|不用)(?:再)?(?:记住|记得|记录|保存|记(?![错混反岔乱])))(?<object>.*)|(?:删除|删掉|清除)(?<deleted>.*?)(?:的)?(?:记忆|记录))${W}*$`, 'su');
const ZH_BA = new RegExp(String.raw`^${W}*(?:请|麻烦)?(?:你)?(?:能不能|可不可以|能否)?(?:帮我)?把(?<object>.+?)(?:给)?(?<verb>忘掉|忘记|忘了|删掉|删除|清除)(?:吧|啊|哈|呢|掉)?(?:[，,]\s*(?<rest>[^，,].*?))?${W}*$`, 'su');
const ZH_EDGES = ' \t，,：:。！？.!?；;、';
const ZH_REFERENCE = /^我?(?:刚才|刚刚|之前|前面|上面|方才)?(?:说|讲|提|写|告诉你)(?:过)?的(?:话|内容|那些|这些|事|东西|那句话?|这句话?)?$/;
// "忘掉我刚才问的" without what was asked: never mind the question.
const ZH_ASKED_BARE = /^我?(?:刚才|刚刚|之前|前面|上面|方才)?(?:问|提问)(?:过)?(?:你)?的(?:话|问题|那个问题|这个问题|事|东西|那些|这些)?$/;
// Another person's or a pet's name or detail ("小李的名字", "Emma的名字",
// "他的生日", "老师的名字"), or a person called by 阿 and one character ("阿杰"),
// or by 小 or 老 and a common surname ("小李", "老王"). The owner is a person
// or an animal (ROLES_ZH, ZH_PEOPLE, a pronoun), such a name, or a
// capitalised Latin name; never a thing ("公司的地址", "这个函数的名字"), a word
// such as 阿姨 or 阿里, or 小三, 老歌. Read only by the plugin (inChat false).
const ZH_NAMED = /^(?<owner>[^\s，,。；;、：:！？!?我]{1,10})的(?:名字|姓名|全名|名|昵称|外号|小名|绰号|英文名|中文名|电话|电话号码|手机号|手机号码|生日|地址|住址|年龄|邮箱)$/u;
const ZH_SURNAMES = '王李张刘陈杨黄赵吴周徐孙朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘蒋蔡杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范廖贾夏韦邹孟熊秦邱尹薛段雷侯陶贺顾郝龚邵严覃武戴莫孔汤';
const ZH_NAME = new RegExp(String.raw`^(?:阿\p{Script=Han}|[小老][${ZH_SURNAMES}])$`, 'u');
const ZH_A_WORDS = new Set('阿姨 阿婆 阿公 阿爸 阿妈 阿哥 阿嫂 阿婶 阿伯 阿叔 阿爷 阿嬷 阿妹 阿弟 阿姐 阿里 阿胶 阿片 阿拉 阿门'.split(' '));
const ZH_PEOPLE = ['男友', '女友', '前任', '闺蜜', '兄弟', '姐妹', '同学', '客户', '领导', '经理', '教练', '导师', '宝宝', '小孩', '狗狗', '猫咪'];
const ZH_PRONOUN = /^(?:他|她|它|TA|ta)们?$/u;
const LATIN_NAME = /^\p{Lu}\p{Ll}+(?:[ -]\p{Lu}\p{Ll}+)?$/u;
const ZH_PARTICLES = /(?:吧|啊|呀|哈|呢)+$/u;
// "(I/you) forgot …", not a request: 忘记 + "…的<a noun>了" or "我家…了"
// (then 吗, 吧, 呢 or 怎么办) without 请 or 帮我 ("忘记我的密码了", "忘记我家地址了吗");
// 忘记了 or 忘掉了 ("忘记了我的生日"); and an accusation of "you": 你(…)忘了…,
// 你 + 也/又/已经/是不是… + 忘, or 你忘记/忘掉… + 了吗/了没, or + 了吧 after a
// noun phrase ("你忘了我的生日吧", "你忘掉我的生日了吗", "你忘记我的生日了吧").
// "你忘掉我的地址吧" and "你忘掉我离婚了吧" ask; so does "忘掉我离婚了": a
// sentence-final 了 is ordinary Chinese.
const ZH_POLITE = /^\P{L}*(?:请|麻烦|能不能|可以|帮我)/u;
const ZH_FORGOT = /^忘记$/u;
const ZH_FORGOT_END = /了[^\p{L}\p{N}]*$/u;
const ZH_FORGOT_NP = /^(?:[^，,。；;！？!?]*的\p{Script=Han}{1,6}|我们?家\p{Script=Han}{0,6})了(?:吗|吧|呢|怎么办)?$/u;
const ZH_YOU_FORGOT = /^\P{L}*你(?:(?:也|又|还|都|已经|是不是|是否|是|真的|竟然)(?:忘记|忘掉|忘了)|忘了)/u;
const ZH_YOU_ASKED = /^\P{L}*你(?:忘记|忘掉)/u;
const ZH_ASKED_END = /了(?:吗|没有?)\P{L}*$/u;
const ZH_GUESS_END = /了吧\P{L}*$/u;
// "忘了我的地址吧": a request (忘了带钥匙 is not one); "你能不能别记住…".
const ZH_LE = new RegExp(String.raw`^${W}*(?:请|麻烦)?(?:帮我)?忘了(?<object>.+?)吧${W}*$`, 'su');
// "请你忘了顾言": 请 or 麻烦 asks without 吧.
const ZH_LE_POLITE = new RegExp(String.raw`^${W}*(?:请|麻烦)(?:你)?(?:帮我)?忘了(?<object>[^，,。；;！？!?]+?)${W}*$`, 'su');
const ZH_ASK = /^\s*你(?:能不能|可不可以|能否)(?=别|不要|不用|忘|把|删)/u;
// "你可以忘掉我的生日吗", "能把许嘉禾忘掉吗" ask; "你可以忘掉我的生日" may only allow it.
const ZH_ASK_KEYI = /^\s*你?(?:可以|能)(?:帮我)?(?=别|不要|不用|忘掉|忘记|把|删)/u;
// "我想让你忘掉沈北辰", "我希望你忘掉…": the user's wish that the assistant forget (not
// "我想忘掉…", the user's own).
const ZH_WANT_YOU = /^\s*我(?:想|希望|要|需要|想要)(?:让|请)?你(?:帮我)?(?=别|不要|不用|忘掉|忘记|忘了|把|删)/u;
// "我不想让你记住我的病史": as "请不要记住我的病史".
const ZH_WANT_NOT = /^\s*我不(?:想|希望|要|愿意)(?:让)?你(?:再)?(?=记住|记得|记录|保存)/u;
// "唐一帆这个人你忘掉吧", "张伟你忘掉吧": a name or a value before 你忘掉 (plainZh, strict).
const ZH_TOPIC = new RegExp(String.raw`^${W}*(?<object>[^，,。；;！？!?你我]{2,16}?)(?<label>这个人|这个名字|这个号码|这个地址)?你(?:就|帮我)?(?:忘掉|忘记)吧?${W}*$`, 'su');
const ZH_MA_END = /吗(?=[^\p{L}\p{N}]*$)/u;
// 删掉, 删除 or 清除 asks to forget only what is named as a memory ("删除关于我
// 生日的记忆", "把你记住的我的地址删掉"), never work ("把我的分支删掉",
// "删除我的提交记录").
const ZH_MEMORY_HEAD = /^你?(?:记住|记得|记下|保存)的/u;
const ZH_MEMORY_TAIL = /(?:的)?(?:记忆|记录)$/u;
const ZH_WORK = /文件|分支|代码|目录|提交|日志|缓存|配置|测试|仓库|项目|数据库|表格|数据表|表单|镜像|聊天|浏览|通话|搜索|下载|订单|表$/u;
// "忘掉我们昨晚吵架的事吧": letting a quarrel go (DISPUTE).
const ZH_DISPUTE = /^(?:我们|咱们|我和你|你和我)(?:之间)?(?:昨天|昨晚|今天|上次|那次|刚才|之前)?(?:的)?(?:吵架|争吵|吵的架|矛盾|不愉快|误会|过节|别扭|争执)(?:的事情?|这件事|那件事)?$/u;
// A clear replacement after the request (replaces(), as in English), in the
// last clause and with no word that goes on (ZH_CONTINUES: "…，以前叫小红",
// "…，我现在还住在杭州"): the clause gives 新<the same thing> (ZH_NEW_SAME: a
// character pair of terms() or a kind (ZH_KINDS) it shares: "忘掉我原来的手机号，
// 新号码是123", "…，它的新名字是咪咪"); or a new place to live after an address
// or a past place (ZH_ADDRESS_NP, ZH_LIVED; ZH_MOVED_TO: "…，我现在住在银杏路6号");
// or the target is a name and the clause says what it is called now
// (ZH_RENAMED: "…，它现在叫咪咪", "忘掉我的名字，我现在叫小明").
const ZH_NEW_SAME = /^(?:(?:我|它|他|她)们?的)?新(?:的)?(?<noun>\p{Script=Han}{1,4}?)(?:是|为|叫|：|:)/u;
const ZH_VALUE = /地址|住址|住处|名字|称呼|号码|手机|电话|邮箱|账号/u;
const ZH_KINDS = [['手机', '电话', '号码'], ['地址', '住址', '住处'], ['名字', '称呼', '叫']];
const ZH_ADDRESS_NP = /^我们?的?(?:旧|以前的|原来的|之前的|原先的|从前的)?(?:家庭?|家的)?(?:地址|住址|住处|家)$/u;
const ZH_LIVED = /^我们?(?:以前|之前|原来|原先|从前|曾经)(?:住在|住过)/u;
const ZH_MOVED_TO = /^(?:现在|目前|如今)?(?:我们?)?(?:现在|目前|如今|已经|刚刚?)?(?:住在|搬到|搬去|搬进|搬来|住到)(?![那这])\S/u;
const ZH_NAME_WORD = /名|叫/u;
const ZH_RENAMED = /^(?:(?:我|它|他|她)们?(?:现在|如今)(?:改)?叫|(?:现在|如今)(?:它|他|她)?们?(?:改)?叫|(?:(?:我|它|他|她)们?)?现在的名字(?:是|叫))\S/u;
const ZH_BOUNDARY = /[，,；;、]/u;
const ZH_CONTINUES = /以前|旧|原来|原先|之前|从前|曾经|但|因为|由于|所以|而且|不过|可是|然后|并且|和|跟|一起|为了|还|也|不是/u;
const ZH_SUBORDINATE = /^(?:当|如果|要是|因为|虽然|自从)/u;
const ZH_CLAUSES = /(?:(?<!\s)\s+)?[，,；;]\s*/gu;

// Plain requests: a labelled value, or a name or a value with more said,
// without "my" or 我 ("forget the code 4417", "forget the old gate code",
// "forget the door code 1745", "drop Quillon from your memory", "forget Oriel,
// she's not my therapist anymore", "I broke up with Jonah. Forget Jonah.",
// 忘掉门禁码6628, 忘掉那个叫顾北的人). Only the plugin reads them (inChat false). The message
// itself names the value, and the service stores it as it stores any message
// it reads no request in, so each is marked ownTurn: its forget runs again
// after the message's own batch is stored. In English the object is the whole
// clause and is one of (plainObject):
// - "the old (previous, former) <a value or a person of the user's life>"
//   (OLD_STRONG: "the old gate code", "the previous landlord", "the former
//   address on Elm Court"; never "the old school" or "the old config");
// - "the number …", "the code …", "the address …" before a value or a name,
//   and a kind of code or number before its value ("the door code 1745"; not
//   "the error code 1045": PLAIN_KIND_NOT); "the old <a name or a number of
//   code or work>" is none ("the old variable name", "the old port number":
//   CODE_NOUN); "the name …" or "the word …" only with more said (NAME_LABEL);
// - after "everything (anything, all, what you know) about", or "delete
//   everything you know about", one of these.
// A name or a value alone is the object only with more said: the memory
// named, "delete everything you know about" (`more`), a clause or the next
// sentence that says it was the user's own (ownChange below); never after words
// that only say the user left it ("I broke up with Jonah. Forget Jonah.":
// laterRequest). Alone it is none ("Forget Greta
// Olsen.", "Forget Dr. Okafor.", "Forget all about Odalys.", "Forget the
// Halberd Choir.", "Forget 4417.", "Forget A100.", "Forget 10 Downing
// Street."): a famous person, a character, a place, a brand or a product is
// dropped from the talk as often. After "delete everything you know about", a
// strong object may also be:
// - a value: a number of four digits or more (three after a label) that is
//   not a year, a common port, a date, an IP address, a version, nor a round
//   or a repeated number (PLAIN_NOT_VALUE), a code such as "221B" or "A12345",
//   an email, a house number and a street;
// - a person's name (strongName): two or three words in title case that
//   start with a given name on a fixed list ("Greta Olsen", "Anneke de
//   Vries"; GIVEN) or a title and a name ("Dr. Okafor", "Aunt Rosa"); never
//   a software or a service (PLAIN_TECH), a day, a month, a language, a
//   pronoun or a word such as "Mom" or "Chapter" (PLAIN_STOP), a word in
//   capitals ("TODO"), words that end as a place, a firm, a work or a product
//   do on fixed lists (THING_TAIL, THING_TAIL_MORE, PLACE_TAIL, PLACE_HEAD,
//   THING_HEAD), nor a famous person, character or brand on a fixed list
//   ("Taylor Swift", "Dr. Pepper", "Captain America": FAMOUS_EN);
// - "the <a name> <a home or a group>" ("the Oakridge apartment", "the
//   Glasswing club"), a group named by what it is ("the Halberd Choir"), and
//   after "everything about" a given name alone ("everything about Odalys";
//   not "all about Paris": GIVEN_ALSO_THING).
// With the memory named, or a clause or the next sentence that says it was
// the user's own, any other words in title case are the object too ("drop
// Quillon from your memory"; with the memory named one or two words in lower
// case are a name too: "drop marisol from your memory"). "forget Redux" and "forget
// Tokyo" are none. A plain request on a line quoted with ">" is none.
// In Chinese (plainZh) see ZH_PLAIN_STOP below.
// A clause after the object keeps it a request only when it tells what
// changed (factAfter: "forget the door code 1745, it changed", "forget Oriel,
// she's not my therapist anymore"); the statement is the object alone. A name
// or a value alone needs a clause or a next sentence that says it was the
// user's own (ownChange): it is no longer, or was, "my …" ("forget Oriel,
// she's not my therapist anymore", "Please forget Elspeth. She was my
// neighbour."), or such a person, place or value of the user's is another now
// ("forget 7731, my door code is 2208 now"; not a plan or a favourite: "Forget
// Tokyo, our destination is Seoul now."). A change told in the third person
// ("forget Tarrant, he moved away", "Forget Messi. He left Barcelona.") or by
// the user alone ("forget Tokyo, I moved to Osaka") tells nothing of the name:
// a famous person, a place or a brand is dropped so as often. Any other
// clause makes it no request: an instruction ("forget Python, use Rust"), an
// opinion ("forget London, it's too expensive"), a plan ("forget Paris,
// let's do Rome", "forget Rome, I'm not going now"), where someone is today
// ("forget Kevin, he left early"). So does such a next sentence
// (plainNextOk): "Forget London. It's too expensive." A request in the last
// clause of a sentence, or in the sentence after it, counts after words in the
// first person that tell the user moved, left, quit or broke up (laterRequest):
// a strong object or a request about the user's own needs nothing more ("I
// moved, so forget my old address", 我搬家了，忘掉我的旧地址); a name or a value
// alone does not ("I broke up with Jonah. Forget Jonah."). It never counts after words
// that report or suppose ("he told me", "if") nor after a task done ("I called
// Brennan, so forget Brennan").
const NAME_TITLE = /^(?:prof|dr|mr|mrs|ms|mx|st|mt|rev|sr|fr|capt|miss|sir|dame|professor|doctor|aunt|auntie|uncle|grandma|grandpa|granny|nana|cousin|coach|captain|judge)\.?$/i;
const TITLE_CASE = /^\p{Lu}[\p{L}\p{M}'-]*$/u;
const NAME_JOINER = /^(?:&|and|of|de|da|del|van|von|der|den|la|le|du|di)$/i;
const PLAIN_TECH = new Set([...TECH, ...('excel word outlook powerpoint sheets docs drive photoshop figma vscode vim emacs neovim xcode intellij '
  + 'pycharm linear asana trello airtable dropbox onedrive icloud gmail bing yahoo duckduckgo twitter facebook instagram tiktok youtube '
  + 'reddit spotify netflix uber lyft amazon ebay paypal stripe shopify wordpress matlab tableau pandas numpy spark hadoop vue next nextjs '
  + 'nuxt express spring laravel unity unreal godot blender firebase supabase haskell elixir erlang perl lua dart clojure fortran pascal '
  + 'cobol jquery bootstrap tailwind webpack vite babel eslint prettier jest pytest mocha cypress selenium playwright postman swagger '
  + 'graphql grpc json yaml xml html css sql nosql markdown latex excel copilot cursor windsurf codex gemini mistral bard siri alexa '
  + 'bitcoin ethereum dogecoin').split(' ')]);
const PLAIN_STOP = new Set(('it its this that these those them they he she him her his hers me you your yours we us our everything '
  + 'everyone everybody anything anyone something someone nothing nobody all both either neither none whatever monday tuesday wednesday '
  + 'thursday friday saturday sunday mondays tuesdays wednesdays thursdays fridays saturdays sundays weekend weekends january february '
  + 'march april may june july august september october november december christmas easter halloween thanksgiving today tomorrow '
  + 'yesterday tonight mom mum dad mommy daddy mother father god lol ok okay yes no please thanks hello hi hey me chapter section part '
  + 'step phase page figure table version option plan stage level season episode volume appendix exhibit english french spanish german '
  + 'chinese mandarin cantonese japanese korean italian portuguese russian arabic hindi dutch greek latin').split(' '));
const PLAIN_NOUNS = new Set(('address home house flat apartment place street office job workplace employer company firm school college '
  + 'university uni gym club dentist doctor gp therapist landlord landlady boss manager supervisor flatmate roommate housemate neighbour '
  + 'neighbor partner ex boyfriend girlfriend husband wife car plate registration number phone extension email e-mail pin passcode password '
  + 'combination name nickname surname username handle locker hospital clinic church salon hairdresser barber vet trainer coach tutor '
  + 'teacher nanny babysitter accountant lawyer solicitor mechanic bank pharmacy surgery practice employer workplace studio desk').split(' '));
// "Code" names a thing of the user's only after one of these ("the old gate code").
const CODE_KIND = new Set('gate door locker lock entry access alarm building garage safe post zip area bike keypad'.split(' '));
const PLAIN_OLD = /^the\s+(?:old|previous|former|prior|earlier|ex-?)\s*(?<rest>[\p{L}'-]+(?:\s+[\p{L}'-]+){0,2}?)(?:\s+(?:on|at|in)\s+(?<place>\S.*))?$/iu;
const PLAIN_LABEL = /^the\s+(?:name|names|address|number|phone number|phone|email(?:\s+address)?|e-mail|code|nickname|surname|word|street|plate)\s+(?<rest>\S.*)$/iu;
// A label of a name ("the name Luna", "the word Synergy") names a name, dropped from a talk of names
// as often: as a name alone, it needs more said (`more`).
const NAME_LABEL = /^the\s+(?:names?|nickname|surname|word)\s/i;
// "the door code 1745": a kind of number or code, then its value.
const PLAIN_KIND_VALUE = /^the\s+(?:[\p{L}-]+\s+){0,2}(?:code|number|pin|password|passcode|extension|plate|combination)\s+(?<rest>\S+(?:\s+\S+){0,3})$/iu;
// "the Oakridge apartment": a name, then a thing of a person's life (PLAIN_NOUNS).
const PLAIN_THE_NOUN = /^the\s+(?<name>\S+(?:\s+\S+){0,3})\s+(?<noun>\p{Ll}[\p{Ll}-]*)$/u;
// "the Halberd Choir": a name of two words or more after "the" (not "the Smiths").
const PLAIN_THE = /^the\s+(?<rest>\S+(?:\s+\S+){1,5})$/iu;
const PLAIN_ABOUT = /^(?:(?:everything|anything|all|whatever|what)\s+(?:(?:that\s+)?you\s+(?:know|knew|remember|have|learned|stored|saved|noted)\s+)?about|all\s+of)\s+(?<rest>\S.*)$/iu;
// The same words said once or more ("everything about everything about Odalys"), read in one step.
const PLAIN_ABOUT_RUN = /^(?:(?:(?:everything|anything|all|whatever|what)\s+(?:(?:that\s+)?you\s+(?:know|knew|remember|have|learned|stored|saved|noted)\s+)?about|all\s+of)\s+)+/iu;
// Words after a name that say it no longer holds ("forget Faro anymore").
const PLAIN_TAIL = /(?<!\s)\s+(?:any ?more|any longer|again|for good|forever|then|too|as well|entirely|completely|totally|altogether|now)$/i;
const PLAIN_EMAIL = /^[\p{L}\p{N}._%+-]+@[\p{L}\p{N}-]+(?:\.[\p{L}\p{N}-]+)+$/u;
const PLAIN_NUMBER = /^\+?\(?\d[\d\s().-]*\d\)?$/u;
const PLAIN_CODE = /^(?=(?:\D*\d){3})(?:\d+\p{Lu}{1,2}|\p{Lu}{1,3}-?\d+|\d+-\d+)$|^\d{1,4}\p{Lu}$/u;
const PLAIN_YEAR = /^(?:1[89]|20)\d{2}$/;
// After a label ("the code 7Q4X") a code of letters and digits.
const PLAIN_LABEL_CODE = /^(?=\S*\d)(?=\S*\p{Lu})[\p{Lu}\d-]{3,12}$/u;
// A value after a thing, as its name or number ("the old gym, Ironworks").
const PLAIN_APPOSITIVE = /^(?=\S*\d)[\p{L}\p{N}._@#-]{3,40}$/u;
const PLAIN_PORTS = new Set(('80 443 1080 1194 1433 1521 1883 2181 2375 2376 3000 3001 3306 3389 4000 4200 4369 5000 5005 5173 5432 5601 '
  + '5672 5900 6006 6379 6443 7474 7687 7860 8000 8008 8080 8081 8082 8086 8443 8501 8761 8883 8888 9000 9042 9090 9092 9200 9229 '
  + '9300 9418 11211 11434 15672 25565 26257 27017 50051 51820 61616 65535').split(' '));
// What only looks like a value: a date, an IP address, a version or a decimal, a round number,
// a screen resolution, and one digit and a capital ("5G", "4K", "3D").
const PLAIN_NOT_VALUE = /^(?:\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[-./]\d{1,2}[-./]\d{2,4}|\d{1,3}(?:\.\d{1,3}){3}|\d{1,3}(?:\.\d{1,3}){1,2}|\d+\.\d+|[1-9]0{3,}|(?:144|240|360|480|720|1080|1440|2160|4320)[pP]|\d\p{Lu}|(\d)\1{3,})$/u;
// A kind of number that names no fact of a person ("the error code 1045", "the order number 5002").
const PLAIN_KIND_NOT = /^the\s+(?:[\p{L}-]+\s+)?(?:error|status|exit|return|response|http|verification|confirmation|otp|promo|coupon|discount|invite|invitation|referral|tracking|order|build|version|issue|ticket|line|port|pid|process|job|run|commit|request|session|transaction|invoice|serial|model|product|part|page|chapter|step|test|case|bug|task)\s+(?:code|number|pin|extension)\b/iu;
// The strong English objects (strongName): a person by a title ("Dr. Okafor", "Aunt Rosa"), or
// by two or three words in title case whose first is a given name on a fixed list ("Greta Olsen",
// "Anneke de Vries"; GIVEN); these too only with more said (`more` above). Without the memory
// named or a clause after it that says it was the user's own, other words in title case are
// no request ("forget
// Redux", "forget Tokyo", "forget Olive Garden"): they drop a tool, a place or a plan as often as
// they name a person. Nor are these: a word that starts a place (PLACE_HEAD: "New York", "Lake
// Tahoe"), a word that ends a place, a firm, a work, an event or a product (THING_TAIL,
// THING_TAIL_MORE, PLACE_TAIL: "Stardew Valley", "Visual Studio", "Black Friday", "Austin Texas"),
// a common word that starts one (THING_HEAD: "Dark Souls", "Real Madrid"), "and", "or", "of",
// "the" or "'s" ("Tokyo and Osaka", "Game of Thrones", "Ocean's Eleven"), or a famous person, a
// character or a brand (FAMOUS_EN: "Taylor Swift", "Dr. Pepper").
const PERSON_TITLE = /^(?:prof|dr|mr|mrs|ms|mx|rev|sr|fr|capt|miss|sir|dame|professor|doctor|aunt|auntie|uncle|grandma|grandpa|granny|nana|cousin|coach|captain|judge)\.?$/i;
const PERSON_JOINER = /^(?:de|da|del|della|van|von|der|den|la|le|du|di|dos|das|al|el|bin|ibn|ben|ap)$/;
const NOT_NAME = new Set('the a an and or of in on at to for from with by who what when where why how which not'.split(' '));
const PLACE_HEAD = new Set(('new san santa santo los las la le el st saint ste fort port mount mt lake loch cape costa puerto rio sri hong '
  + 'kuala buenos tel abu ho bora machu north south east west central upper lower great little grand golden silicon palm saudi '
  + 'united ivory sierra monte mont isle isla nueva nuevo nova novo baton des').split(' '));
const THING_TAIL = new Set(('city town village county state states kingdom republic island islands isles beach bay valley hills hill '
  + 'mountains mountain peak falls river lake coast desert forest park gardens square street road lane avenue boulevard drive way '
  + 'close court place row terrace crescent bridge tower castle palace station airport harbour harbor port pier mall market plaza '
  + 'center centre stadium arena theatre theater museum gallery zoo world land disneyland canyon heights springs woods temple '
  + 'studio studios code cloud native engine framework kit toolkit server database pro max plus mini air ultra lite edition watch '
  + 'pad phone book pages docs sheets slides meet chat pay music video play store maps translate assistant pilot actions functions '
  + 'compose desktop mobile web online live office teams workspace notebook lab flow stack script shell terminal editor browser '
  + 'explorer boot face wars trek ring rings scrolls souls knight fantasy crossing kart odyssey quest legends saga chronicles games '
  + 'league cup bowl series open championship festival fest day night week weekend month year mode theme learning science '
  + 'intelligence engineering design development management marketing studies theory version update release show movie film album '
  + 'song songs tour party fiction bad hut depot buy foods mart shop bar pub grill kitchen diner cafe bistro restaurant bakery deli '
  + 'airlines airways motors hotel hotels resort inn lodge spa camp olympics awards prize concert gala sale sales deals break '
  + 'vacation holiday trip cruise express network channel radio news times post daily weekly magazine journal review guide '
  + 'challenge contest tournament marathon race tv app apps ai os ui api sdk cli bot run things story stories men women man woman '
  + 'boy boys girl girls guys birds heist impact crush royale models request requests tests board overflow vision').split(' '));
// Common words that start a name of a place, a work, a brand or a product, never a person's (any
// word but the last: "Burger King", "Harvard Business School").
const THING_HEAD = new Set(('dark black white red blue green golden silver hollow elder breaking pulp jurassic premier machine deep big '
  + 'game star real visual react spring google azure hugging github android apple microsoft amazon adobe jupyter sublime power data '
  + 'event service key app open final super mega royal imperial national international global digital smart clean free pure next '
  + 'fast happy lucky magic sweet wild cool hot cold ice fire iron steel stone rock night day morning evening winter fall first '
  + 'last second third top high low short old young holy sacred lord king queen prince princess taco burger pizza home best whole '
  + 'planet panda crystal diamond rainbow sea mountain forest garden city metro urban modern classic mobile social public private '
  + 'general special standard premium express rapid instant quick easy simple true prime total ultimate perfect fresh organic '
  + 'natural healthy active clear bright light heavy hard soft solid paper bread cake coffee tea water milk sugar salt orange lemon '
  + 'cherry berry peach banana grape melon mango coconut chicken beef pork fish steak rice noodle soup salad sandwich pasta sushi '
  + 'curry donut waffle pancake cookie candy chocolate cream cheese butter egg corn bean pine oak maple bamboo snow wind thunder '
  + 'earth space galaxy cosmic atomic electric energy solar eco safe secure trust union alliance federal local regional community '
  + 'family kids baby junior senior master chief animal pet dog cat bird horse lion tiger bear wolf eagle hawk dragon unicorn ninja '
  + 'pirate robot zombie monster cyber pixel quantum neural turbo hyper micro macro nano giga alpha beta gamma delta omega sigma '
  + 'zero one two three four five six seven eight nine ten double triple single half full mid universal infinite eternal endless '
  + 'lost hidden secret silent shadow ghost spirit soul heart mind body blood death life love war battle business medical law art '
  + 'american british french german irish scottish welsh canadian australian mexican indian italian thai turkish swiss nordic '
  + 'arctic pacific atlantic western eastern southern northern mayo whatsapp cloud stack product core computer large pull unit '
  + 'agile better mad finding saving').split(' '));
// "The old …" without a name before the thing: only a value or a person of the user's life
// ("the old gate code", "the previous landlord"; not "the old school" or "the old house").
const OLD_STRONG = new Set(('address number phone email e-mail pin passcode password combination plate registration username handle '
  + 'name nickname surname extension landlord landlady boss manager supervisor dentist doctor gp therapist flatmate roommate housemate '
  + 'neighbour neighbor partner boyfriend girlfriend husband wife accountant lawyer solicitor mechanic nanny babysitter tutor trainer '
  + 'coach teacher hairdresser barber vet employer').split(' '));
// "The Oakridge apartment", "the Glasswing club": a name and the user's home or group.
const HOME_NOUNS = new Set('address home house flat apartment'.split(' '));
// "The Halberd Choir": a group named by what it is.
const GROUP_KIND = new Set(('choir club society band orchestra ensemble troupe team squad guild collective association chorus quartet '
  + 'trio crew circle').split(' '));
// A person's name without a title starts with a given name on this fixed list (givenName): names
// of many languages, and East Asian family names, which come first ("Wang Fang", "Nguyen Lan").
// A word that names a thing as often (Sky, Storm, Duke, Summer) is not on it.
const GIVEN = new Set(('aaliyah aaron abbie abby abe abel abigail abraham ada adaeze adam adebayo adel adele adelaide adeline '
  + 'adewale adi adina aditi aditya adolfo adriana adriano adrien adrienne afonso agata agatha agathe agnes agnieszka agustin ahmad '
  + 'ahmed ahmet aidan aileen aimee aino aisha aiko ajay akane akash akemi akiko akira akshay alain alan alana alba albert alberta '
  + 'alberto aldo alec alejandra alejandro aleksander aleksandr aleksandra aleksei alessandra alessandro alessia alex alexander '
  + 'alexandra alexandre alexandros alexandru alexei alexis alfie alfonso alfred alfredo ali alice alicia alina alison allan allen '
  + 'allison alma alonso alvaro alvin alyona alyssa ama amal amanda amara amber amelia amelie amina aminata amir amira amit amita '
  + 'amol amparo amy ana anais anand ananya anastasia anatoly anders andi andras andre andrea andreas andreea andrei andres andrew '
  + 'andrzej andy anette angela angelica angelika angelina angelo angie angus anil anita anja anjali anke ankit ankita ann anna '
  + 'annabel annabelle annalise anne anneke annemarie annette annie annika anouk anselm ansel ante anthony antje antoine antoinette '
  + 'anton antonella antonia antonio antti anupam anwar arabella araceli aravind arash archie ariana ariel arielle arjun arlene '
  + 'armando armin arnaud arne arnold aron arthur artie arturo arun aruna arvid arvind asa asher ashish ashley ashok ashton asif '
  + 'asma astrid atif atticus atul aubrey audrey august augusto aurelie aurelien aurora ava averie avery avi avraham axel ayaka '
  + 'ayako ayana ayelet ayesha aylin ayman ayodele ayse ayumi azadeh babajide babak baptiste barbara barry bart bartholomew bas '
  + 'basil bastian beata beatrice beatrix beatriz becca becky bella belinda ben benedetta benedict benjamin benji benoit bernadette '
  + 'bernard bernd bernice bert bertie bertrand beth bethany betsy betty bettina beverly bianca bikash bilal bill billie billy '
  + 'birgit birgitta bisi bjarni bjorn blair blake blanca blerina bogdan bohdan bojan bonnie boris boubacar bozena brad bradley '
  + 'bram branko brenda brendan brent brett brian brianna bridget brigitte britt brittany brooke bruce bruno bryan bryce burak '
  + 'byron caio caitlin caleb callie callum calvin cam cameron camila camilla camille candace capucine cara carina carl carla '
  + 'carlo carlos carly carmen carol carole caroline carolyn carrie carsten carter caryn casey cassandra cassie catalin catalina '
  + 'caterina catherine cathy cecil cecile cecilia cedric celeste celia celine cem cemal cesar chad chaim chamari chandra '
  + 'chantal charlene charles charlie charlotte chas chelsea cheryl chester chetan chiamaka chiara chidi chidinma chie chihiro '
  + 'chika chinedu chinonso chioma chloe chris christa christelle christian christiane christina christine christoph christophe '
  + 'christopher christos chuck chukwuemeka cindy claire clara clarence clarissa clark claude claudia claudio clayton clement '
  + 'clementine cliff clifford clint clinton clive cody colette colin colleen connie connor conor constance consuelo cora corey '
  + 'corinne cornelia craig cristian cristina csaba curtis cynthia cyril czeslaw daan dag dagmar daichi daiki daisuke daisy dale '
  + 'dalia damian damien damla dan dana dani daniel daniela daniele danielle danny daphne darcy dario darius dariush darko '
  + 'darlene darren darya daryl dave davide david dawit dawn dayo deanna dean debbie debora deborah debra declan dee deepa deepak '
  + 'deepika deirdre dejan delia delphine demi denis denise deniz dennis derek derya desislava desmond despina detlef '
  + 'devendra dewi dexter dhruv diana diane dianne didier diego dieter dilshan dimitar dimitri dimitrios dimitris dina dinesh '
  + 'dirk divya dmitri dmitry dolores domenico dominic dominique donald donatella donna dora doreen doris dorota dorothy doug '
  + 'douglas dragan dritan drew duarte duncan dusan dustin dwayne dwight dylan ebere ebru ece eda eddie edgar edith edmund edna '
  + 'edoardo edon edouard eduardo edward edwin eero efua egor eija eileen eilidh eimear einar eirini eitan ekaterina elaine '
  + 'eleanor elena eleni eli elia eliana elias elif elijah elin elina elisa elisabeth elise elisheva eliza elizabeth elke ella '
  + 'ellen ellie elliot elliott ellis elodie eloise elsa elsie elspeth elzbieta emanuele emeka emeline emi emil emile emilia '
  + 'emilie emilio emily emine emma emmanuel emmett emre enrico enrique enzo eri eric erica erich erik erika erin ermal ernest '
  + 'ernesto ernie ernst erzsebet eskinder esperanza esra esteban estela estelle esther ethan ethel etienne eugene eugenia eva '
  + 'evan evangelia evangeline eve evelyn evgeny ewa ezra fabian fabien fabienne fabio fabiola fabrizio fadi faisal faith farah '
  + 'farhad farhana farid farouk farzaneh fatima fatma fatmir fatou fawad federica federico felicity felipe felix femke fergus '
  + 'fernanda fernando filip filippo finn fiona flavio fleur florence florian floyd folake folasade francesca francesco francis '
  + 'francisco franco francois francoise frank frankie franklin franz franziska fred freddie frederic frederick freek freya frida '
  + 'friedrich fumiko funmilayo fyodor gabe gabi gabor gabriel gabriela gabriele gabriella gabrielle gaelle gail galina gareth '
  + 'garrett gary gaurav gavin geert geeta gemma gene genevieve genta geoff geoffrey georg george georges georgi georgia georgina '
  + 'georgios gerald geraldine gerard gerardo gerd gerhard gerry gert gertrud ghislaine gianluca gianni gideon gilbert gilberto '
  + 'gilles gillian gina ginny giorgia giorgio giorgos giovanna giovanni gisela gita giulia giuliana giulio giuseppe gizem gladys '
  + 'glen glenn gloria gokhan goncalo gonzalo gopal goran gordon govind grace graciela graham grant grazyna greg gregor gregory '
  + 'greta gretchen grigory grzegorz gudrun guillaume guillermo gul gunnar gunter gus gustav gustavo guy gwen gwendolyn habib '
  + 'hadas hadi haile hailey hakan hal hala haley halina hamid hamza hana hanan hank hanna hannah hanne hanneke hannelore hans '
  + 'harald hari harish haroon harold harriet harrison harry harsh hartmut haruka haruki haruto harvey hasan hassan hatem hattie '
  + 'hayato hayden hayley hazel heath heather hector hedwig heidi heike heikki heiko heinrich heinz helen helena helene helga '
  + 'helmut hema hendra hendrik henk henning henri henrietta henrik henry herbert herman hermann hernan herve hiba hideki hikari '
  + 'hilary hilda hilde hillary hina hind hiro hiroki hiroko hiromi hiroshi hiroto hirut hisham hitomi holger holly horst hossein '
  + 'howard hubert hugh hugo hugues hussein huseyin hyun ian ibrahim ibrahima ida idris ido ifeoma igor ikenna ilaria ilana '
  + 'ilker ilkka ilona ilse ilya imad iman imogen imran indah indira ines inga inge inger ingo ingrid iona ioana ioanna ionut '
  + 'ira irem irene irfan irina iris irma isaac isabel isabella isabelle isaiah isha ishaan isidro isla ismael ismail isobel '
  + 'israel istvan itai itamar ivan ivana ivica ivo ivy iwona izumi izzy jaap jabari jace jacek jack jackie jackson jacob '
  + 'jacqueline jacques jade jadwiga jae-hyun jaehyun jaime jake jakob jakub jamal jamie jamila jan jana jane janet janice janina '
  + 'janis jano janos jared jarmo jaroslav jaroslaw jason jasper javier jaya jayant jean jeanette jeanne jeff jeffery jeffrey '
  + 'jelani jelena jemima jen jenna jennifer jenny jens jeremiah jeremy jerome jeroen jerry jerzy jess jesse jessica jesus '
  + 'jill jillian jim jimena jimmy jiri jiwoo ji-woo jo joachim joan joana joanna joanne joao joaquin jocelyn jochen jodie joe '
  + 'joel joey johan johanna johannes john johnny jojo joko jolanta jon jonah jonas jonathan jonida joost jordan jorg jorge joris '
  + 'jose josef josefina joseph josephine josh joshua josiah josip jozef juan juana judith judy juha jukka jules julia julian '
  + 'juliana julie julien juliet juliette julio jun junaid junko jurgen justin justine justyna jyoti kabir kaede kai kaitlyn '
  + 'kajal kalani kamal kamala kamil kamila kamran kana kaori karel karen kari karim karin karina karl karla karolina karsten '
  + 'karthik kasia kasun kat kate katarzyna katerina kath katharina katherine kathleen kathryn kathy katia katie katja katrin '
  + 'katya kavita kavya kay kayla kazimierz kazuki kazuko kazuo kees keiko keira keisuke keith kelly kelsey kemal ken kendra '
  + 'kenichi kenji kenneth kenny kenta keoni kerem kerry kerstin kevin khaled khalid khalil kieran kiko kim kimberly kimmo kiran '
  + 'kirill kirk kirsi kirsten kishore klaus koen kofi koji kojo konrad konstantin konstantinos kostas krishna kristen '
  + 'kristian kristin kristina kristof krystal krystyna krzysztof ksenia kumar kumiko kurt kwabena kwaku kwame kwasi kweku kyle '
  + 'kylie kyoko laetitia lahiru laila lakshmi lalit lana lance lara larisa lars larry laszlo laura laurel lauren laurence '
  + 'laurent lauri laurie lawrence layla lea leah leandro lee leena leif leila leilani lena lenka lenny leo leon leona leonard '
  + 'leonardo leonid leonie leopold lerato leroy les leslie lesley leszek leticia lev levi lewis leyla liam liat libby lidia '
  + 'lieke liisa lily lillian lin lina lincoln linda lindiwe lindsay lindsey linnea lionel lisa liv liz liza lizzie lloyd lois '
  + 'lola lonnie lorena lorenzo loretta lori lorna lorraine lotte lou louie louis louisa louise lourdes luana luc luca lucas '
  + 'lucia luciana luciano lucie lucille lucy ludwig luis luisa luiz lukas luke lukasz luna lutz luther lydia lyle lynn lynne '
  + 'lyudmila maarten maayan mabel maciej mackenzie maddie madeleine madeline madhu madison mae magda magdalena maggie magnus '
  + 'mahesh mahmoud mahmud mahsa mai maike maja majid maki malcolm malgorzata malia malik malin mamadou mami mandla mandy manfred '
  + 'manish manoj manon manuel manuela marc marcel marcela marcelo marcia marcin marco marcos marcus marek mareike margaret '
  + 'margarita margaux margie margot marguerite mari maria mariam mariama marian mariana marianne marie mariela marieke marija '
  + 'marijke mariko marilyn marina mario marion marisa marisol marit marius mariusz marjorie mark marketa marko markus marla '
  + 'marlene marlon marta martha martin martina martyn marvin mary maryam masaki masako masaru masato mason massimo mateo mateus '
  + 'mateusz mathias mathieu mathilde matilda mats matt matteo matthew matthias matthieu matti maud maureen maurice mauricio '
  + 'maurizio max maxim maxime maximilian maxine maxwell may maya mayu meena meera megan meghan megumi mehdi mehmet mehul meir '
  + 'mekdes mel melanie mele melek melina melinda melissa melvin meredith merel merve meseret mette mia micah michael michaela '
  + 'michal michel michela michele michelle michiko mick mickey midori miguel mihai mihaela mika mikael mike mikhail miki mikko '
  + 'milena milica miles miliani millie milly milo milos mina minji min-ji minjun min-jun minna minoru mira miranda mireille '
  + 'mirela miriam mirjana mirko miroslav miroslaw misaki mitchell miyuki mohamed mohammad mohammed mohan mohsen moira momoko '
  + 'mona monica monika monique morgan morris morten moshe mostafa moussa mpho muhammad mukesh muriel murray mustafa mykola '
  + 'nabil nadeem nadezhda nadia nadim nadine nancy nandini naoki naoko naomi nasreen nasrin nasser natalia natalie natalya '
  + 'natasha nate nathalie nathan nathaniel natsuki naveed naveen navid nazanin neal neda neha neil nell nellie nemanja '
  + 'nguyen niamh nicholas nick nicky niclas nico nicola nicolas nicole nicoletta niels nigel nika nikhil niki nikita nikki '
  + 'niklas niko nikola nikolai nikolaos nikos nils nina nisha nitin njeri nkechi nkosana noa noah noam noel noelani noelia '
  + 'noemi noemie nomvula noor nora norbert noreen noriko norma norman nour nozomi nuno nur nuwan obinna octavio odalys '
  + 'oddvar odette ofer oguz oksana olaf olav ole oleg oleksandr oleksiy olena olga oli olive oliver olivia olivier olli ollie '
  + 'olu oluwaseun oluwatobi omar omari omer omid onur onyeka orla orly osama oscar oskar osman ottilie otto ottoline outi '
  + 'owen ozan ozge pablo padma paige pallavi paloma pam pamela panagiotis pankaj paola paolo parisa parviz pascal pascale '
  + 'patricia patrick patrice patsy patty paul paula pauline pavel pavla pawel payam pedro peggy pekka penelope penny '
  + 'percy pernille perrine pete peter petr petra petri petro petrus phil philip philipp philippa philippe phillip phoebe '
  + 'phyllis pia piero pierce pierre pieter piotr pilar polina polly pooja prabhu prakash pranav prasad pratik preeti '
  + 'preston priscilla priya priyanka przemyslaw quentin quinn rachel radek radu rafael rafal rafiq raghav rahul raimund '
  + 'rainer raj raja rajesh rajiv rakesh ralf ralph ram rami ramiro ramon ramona ramya rana randall randy rania raphael '
  + 'raquel rasa rasha rashid rasmus raul ravi ray raymond rebecca rebekah reem reggie regina reginald reiko reinhard rekha '
  + 'remi ren renata renate renaud rene renee revathi reza rhea rhiannon rhonda rhys ricardo riccardo richard rick ricky '
  + 'rik riko riley rin rina rishi rita rizwan rob robbie robert roberta roberto robin robyn rocio rodney rodrigo roel '
  + 'rogelio roger rohan rohit roisin roland rolf roman romain ronald ronan ronit ronnie rory rosa rosalie rosalind rosamund '
  + 'rosanna rosario rose rosemary rosie ross rowan roxanne roy roya ruben rubina ruby rudolf rudy rui ruslan russell ruth '
  + 'ruwan ryan ryo ryota ryuji ryszard saad sabine sabrina sachiko sachin sade saeed sahar said saima saki sakura sal salim '
  + 'sally salma salvador salvatore sam samantha sameer sami samir samira sammy samuel sana sanath sandeep sander sandra '
  + 'sandrine sandy sanja sanjay sanjeev sanna sanne santiago santosh sapna sara sarah sari sarita sascha sasha saskia satish '
  + 'satoko satoshi satu saul saoirse savannah sayaka scarlett sean sebastian sebastien seda selam selena selin selma selvi '
  + 'sem semyon senthil seo-yeon seoyeon seojun seo-jun seppo serena serge sergei sergey sergio serhiy serkan seth sevgi '
  + 'severine seydou shafiq shahid shalini shane shankar shannon sharmila sharon shaun shauna shazia sheila shelby shelley '
  + 'sherry shigeru shilpa shinji shira shirin shirley shiv shivani shlomo sho shota shreya shruti shun siamak sibylle sid '
  + 'siddharth sidney sienna sigrid sigrun sigurd silje silke silvia silvio simon simona simone sinead siobhan sipho sita '
  + 'siti slavica slawomir smita sneha snezana sofia sofie soheila sohail solange soledad solveig sonal sonia sonja sophia '
  + 'sophie soren spencer spyros stacey stacy stan stanislav stanislaw stanley stavros stefan stefania stefanie stefano '
  + 'steffen stella stephan stephane stephanie stephen steve steven stewart stig stijn stjepan stoyan stuart sudha sue '
  + 'suhail sujata sujin su-jin sultan sumit sunil sunita sune suresh susan susana susanna susanne sushil suzanne suzy svea '
  + 'sven svetlana swati sylvain sylvia sylvie sylwia szymon tabitha tadeusz taeyang tahir tahmina tal tamar tamara tamer '
  + 'tammy tanja tanvi tanya tapio tara tarek tariq taro tarun tatiana tatjana tatsuya tatyana ted teddy teemu temitope '
  + 'tendai terence teresa terje terry tess tessa tetsuya thabo thandiwe thelma themba theo theodor theodore theodoros '
  + 'theresa thiago thierry thijs thilini thomas thorsten tiago tiffany tigist tilly tim timo timothy tina tobias toby todd '
  + 'tolga tom tomas tomasz tomislav tommaso tommy tomoko tomoya tony tor torsten toshiko tove tracy travis trevor trisha '
  + 'trond troy tuomas tugba tumelo tunde tuula tyler uche udo ugo ulf ulla ulrich ulrika ulrike uma umut uri ursula urszula '
  + 'usha usman ute uwe vaclav valbona valentin valentina valentine valeria valerie valerio valery vanessa varun vasilis '
  + 'vasily vasyl venkat vera verity veronica veronika vesna vicente vicky victor victoria vidar vignesh vijay vikas viktor '
  + 'vikram vilhelm ville vince vincent vincenzo vinay vinod viola violet virginia virginie vishal vitaly vitor vittoria '
  + 'vittorio viv vivek vivian viviane vlad vladimir vladislav vojtech volker volkan volodymyr wade wahyu walid wally walter '
  + 'wanda waqas warren wati wayne wendy werner wesley whitney wieslaw wilbur wilhelm will willem william willie willow wim '
  + 'winifred winston witold wladyslaw wojciech wolfgang wouter wyatt xavier ximena yaakov yael yair yana yann yannick '
  + 'yannis yanti yaroslav yaroslava yasaman yasemin yash yasmin yasmine yaw yekaterina yelena yemi yeji yevgeny yiannis '
  + 'yitzhak yoko yolanda yonas yonatan yordan yoshiko yosuke yossi yousef youssef yui yuka yuki yukiko yuko yulia yumi '
  + 'yuna yuri yusuf yusuke yuta yuto yves yvette yvonne zach zachary zack zafar zahra zaid zainab zane zanele zbigniew '
  + 'zdenek zeljko zeynep zhanna ziad zodwa zoe zofia zoltan zoran zoya zsofia zsuzsanna zubair zuri zuzanna zvi '
  + 'agustina alfonsina anahi aurelio azucena belen candela celestino ciro cristobal delfina eliseo emiliano esmeralda eugenio '
  + 'evaristo facundo fausto florencia gaspar genaro geronimo gregorio herminia hilario horacio ignacio ignacia inmaculada '
  + 'jacinto jacobo jeronimo joaquina leonel leopoldo lisandro lucrecia luz macarena maite manolo marcelino maricela maximiliano '
  + 'maximo mayra melchor modesto nahuel nestor nicanor norberto osvaldo pancho paco pepe perla piedad reinaldo remedios '
  + 'rigoberto rodolfo romina rosalia rosalba salome sancho serafin severino tadeo teodoro ulises urbano vicenta virgilio '
  + 'xiomara yesenia yamila zulema andressa davi diogo edson eduarda flavia guilherme heitor henrique isadora kaua luan luiza '
  + 'matheus murilo otavio paulo pietra priscila rafaela raissa renan thais vinicius vitoria agostino alda ambra anselmo carmela '
  + 'carmine cesare cinzia corrado cosimo costanza dante donato elio elisabetta ettore fiorella fulvio gaetano gennaro '
  + 'gianfranco gilda gino giordano giuliano graziella guido ignazio ilario lamberto letizia lia liliana loredana lucio '
  + 'ludovica mattia mauro micaela mirella ornella ottavio pasquale patrizia piera rachele renzo rocco saverio silvano tiziana '
  + 'tullio umberto vanna vitale viviana alix ambre anatole apolline armand aude augustin aurore bastien benedicte blanche brice '
  + 'clemence constant corentin cyprien eliane eloi enora eugenie fanny faustine felicien flavie gaspard gautier gilberte gisele '
  + 'gregoire hortense jeremie joelle josiane julienne leane lilou lison loic lorette lucien maelle maelys marius maxence '
  + 'melodie nadege oceane octave odile ophelie paulette prosper raoul regis romane sacha sidonie solene tanguy timothee ulysse '
  + 'valentine victorine yohann yolande anneliese arndt bennet berthold bodo dietmar dorothea edeltraud eike erwin ewald '
  + 'florentine frieda fritz gerda gernot gottfried hannes helmuth jannik jule juliane kilian konstanze leander leni lennart '
  + 'liesel lothar luise malte merle moritz nele reinhold rosemarie rudiger siegfried sieglinde thilo tilman wiebke '
  + 'wilfried arjen bastiaan cornelis eelco evert fenna fien gijs guus hidde jelle jip joep jurre luuk maartje marloes marten '
  + 'mees nienke pim quinten rutger sjoerd teun tijn tycho wessel yara agnetha anneli asger bengt birger birgitte bodil bror '
  + 'dagny ebba eskil esben frode gudmund gunhild hedda hege helle hjalmar ivar jesper jorunn kaja kjell klara kristoffer '
  + 'lasse lovisa margit mikkel nanna njal oline ove pelle ragnhild rune signe sindre sixten steinar sten stina svante terese '
  + 'thorvald tilde torbjorn torvald trine trygve tuva turid ulrik unni valdemar vibeke yngve aarne aatu eino hannu harri '
  + 'inkeri jaana janne jari jouni kalle kaarina lahja leevi lotta maija marja markku merja mirja oona paavo pentti pirjo '
  + 'raili raimo reijo ritva saara sakari sirpa sisko taina taneli tarja tero tiina tuomo tuuli unto urho vaino veera veikko '
  + 'adrianna alicja antoni aurelia bartek bartosz celina cezary danuta dawid edyta feliks franciszek genowefa gosia henryk '
  + 'ignacy irena jagoda janusz julita kacper kinga klaudia kornelia ksawery lech lucjan marianna marzena milosz olek oliwia '
  + 'patrycja paulina radoslaw roksana seweryn tymon tymoteusz wiktor wiktoria zenon zosia alena barbora bohumil eliska '
  + 'frantisek jarmila jindrich libor ludmila lubomir milada miloslav nela radka sona stanislava vendula vit vlasta zbynek '
  + 'zuzana alisa anfisa arseny artur daniil darina dmitriy efim eduard elizaveta faina fedor gennady gleb inna kira lada '
  + 'liliya lyubov mariya matvei milana miroslava nadya nastya nonna platon rodion rostislav savely snezhana sofya stepan '
  + 'taisiya timofei timur ulyana vadim varvara veniamin viktoriya vsevolod yakov yegor yevgenia zakhar zinaida achilleas '
  + 'agathi anastasios angeliki antonis apostolos argyro aris charalambos dimitra eleftheria elpida evangelos fotini ilias '
  + 'kalliopi kyriakos lambros manolis marios michalis nektarios ourania panos paraskevi pavlos petros sotiris stamatis '
  + 'stelios thanasis theodora vangelis vasiliki adrienn aniko bence boglarka csilla emese ferenc gergely gyula ildiko imre '
  + 'krisztina levente marton mate miklos orsolya reka sandor szabolcs tamas tibor zsolt anca camelia corina costel dorin '
  + 'dragos eugen ilie iulia iuliana laurentiu lavinia liviu lucian madalina mircea nicoleta octavian ovidiu petru raluca '
  + 'razvan roxana sabina silviu teodora tudor virgil anelia bogomil boyan hristo ivaylo kalina krasimir lyubomir mariela '
  + 'milen nikolay plamen rumen svetla tsvetan vasil veselin yordanka zdravko agron albana alban ardian arta blerim bujar '
  + 'dardan donika elira flutura gjergj ilir jeta kujtim labinot liridona mimoza qendrim shpend teuta valon vjosa ahu alper '
  + 'arda asli aydin aysel batuhan bora buse caner cengiz dilek doga dogan efe ege emel engin ercan erdem erkan esin fatih '
  + 'ferhat filiz gamze goksel gulsen halil hande ipek kaan koray kubra mert meltem metin necla nihat nilay nurhan oktay oya '
  + 'ozlem pinar recep sedat sena serap serdar sibel sinan tahsin tarik tuba tuncay ugur yagmur yavuz yigit yildiz zehra '
  + 'abbas abdelaziz adnan afaf ahlam akram alaa amr amjad anas anisa arwa asad ayah azza badr bashir basma bushra dalal '
  + 'duaa eman fahd fares farida fawzi ghada ghassan haitham hamad hani haya heba hoda houda husam ibtisam ilham imane issa '
  + 'jalal jawad joud khadija khalifa layal loubna lubna lujain maha maher manal mansour marwa marwan mazen mohannad '
  + 'mounir muna najib najla nawal nisreen noura nuha qasim rabia raed rafik rahma ramzi randa rawan riad rima '
  + 'sabah safa safiya saleh salem samah sanaa saud shadi shaima shams sherif sumaya suha taha talal tawfiq wael wafa wassim '
  + 'widad yahya yasser yazan zaki zayd zeina zina afsaneh arezoo arman ashkan atefeh azita bahar bita donya elham elnaz '
  + 'fariba farnaz farshid fatemeh ghazal golnaz hamed jaleh kian kourosh ladan mahnaz mahshid mehran mehrdad milad '
  + 'mitra mojgan nader nahid narges nasim niloufar nima parastoo pegah pouya ramin rozita saman sanaz sepideh setareh '
  + 'shabnam shahram shiva sima soraya taraneh vahid adi aharon amos asaf avital aviva avner batya boaz dafna dov efrat ehud '
  + 'elad eliezer erez gadi galit gilad hila ilan inbal keren lior liora malka matan merav naama nadav nir ofra omri oren '
  + 'racheli ravit reut ron roni rotem sagi sarit shai shani shimon shoshana sivan tali tomer yaron yehuda yigal yoav '
  + 'yocheved zehava ziva aakash aamir aanya aarav aarti aashish abhay abhinav abhishek adarsh adil advik aishwarya ajit akhil '
  + 'alok alpana amar amrita anamika anika aniket anirudh anisha ankur anoop anshul anuj anupama apoorva archana arif arnav '
  + 'arpita asha ashwin avinash ayaan bhanu bharat bhavana bhavesh bhavna charu chirag daksh darshan devika dhanush dipak '
  + 'disha ekta ganesh gauri geetika girish gunjan hardik harini harpreet hemant himani indu ishita jagdish jasmine jaspreet '
  + 'jatin jitendra juhi kailash kanika karan kartik keshav khushi kirti komal kriti kunal lata lavanya madhav madhuri mahima '
  + 'malini manasi mangala manju manpreet mansi mitali mohini mridula naina namrata narayan navneet neelam neeraj nidhi '
  + 'nilesh nirmala nitya ojas omkar padmini parul payal pradeep pramod pranay prashant pratibha pravin prem prerna puja '
  + 'purnima radha radhika ragini rajni rama ranjit rashmi ratan reena renu reshma richa ridhi rishabh ritu riya rohini '
  + 'ruchi rupa sagar sahil sakshi sangeeta sanjana sarika saurabh savita seema shailesh shanti sharad sheetal shekhar '
  + 'shikha shital shobha shraddha shubham shweta simran suchitra sudhir sujit sukhdev sunaina supriya surbhi surya sushma '
  + 'swapna tanisha tanuja tejas trupti tushar udit ujjwal urmila utkarsh vaibhav vandana varsha vasant vedika vidya vimal '
  + 'vineeta vinita vrinda yamini yashoda yogita amarjit balwinder gurpreet harjit jaswinder kuldeep manjit navjot paramjit '
  + 'rajinder sukhwinder aleena amna anum faiza fariha hafsa huma iqra mahnoor mehwish nimra rida sadia saba sobia sumbul uzma '
  + 'danish ehsan faraz fahad haris mohsin noman obaid owais rehan saqib shoaib talha umar usama waleed yasir zeeshan abul '
  + 'farzana fatema habiba jahanara kamrul mahbub monir nusrat rahim rokeya shahana sharmin sumon taslima bimal laxmi nirmal '
  + 'pushpa sabitri suraj chathura hasini isuru kanchana kumari nadeesha roshan sachini sanduni tharindu aoi asahi ayane '
  + 'ayano chiaki chiyo emiko eiko fumiya genki hajime hanako harumi hinata hiroya hisako isamu itsuki jiro junichi kaito '
  + 'kanako kaname katsuya kei kenzo kiyoshi kohei kotaro koki kyosuke makoto mamoru manami masahiro masami masumi michio '
  + 'mitsuki miyu mizuki momoka motoko nanami naoya natsumi noboru norio osamu rei rena riku rumi ryosuke saburo sae satomi '
  + 'seiji shiori shizuka shohei shouta sota sumire susumu takahiro takuya tamotsu tomoki toru tsubasa wataru yasuko yasuo '
  + 'yoichi yoshiaki yoshio yuichi yukari yumiko yurika yuu chaewon chanwoo dahye dayeon doyoon eunbi eunwoo gayoung haeun '
  + 'hajin haneul hayoung heejin hyejin hyeon hyunjin jaemin jaewon jihoon jihye jinwoo jiyeon jiyoung jongin junho junseo '
  + 'kyungmin minho minseo minsoo nayeon sehun seojin seungmin sohee soobin sooyoung sunghoon taemin woojin yejin yeonwoo '
  + 'yoona youngho yujin yunho wei ming hui ying jing yan mei ling qing xin hao jie tao chun fei guang hai hua jian jin kun '
  + 'lan lian ning rong rui sheng shu ting wen xiang xiu yong yue yun zhen zhi abdi adwoa afia akosua akua amaka bongani '
  + 'chibuike chidera chike chinwe dumisani ebo esi folami gugu ifeanyi ijeoma ikechukwu jumoke kayode kehinde kemi kwesi '
  + 'lindani lwazi makena mbali mosa mthunzi nandi ngozi nomsa nosipho obi ola olamide olumide oluchi oyin palesa simphiwe '
  + 'siya sizwe tafadzwa tatenda thando thulani tinashe titilayo tobi wanjiru zinhle abdirahman ayan bilan deqa faadumo '
  + 'hodan liban nimco sahra warsame zeinab aissatou oumar ousmane safiatou yacouba aedan aisling ailsa alastair '
  + 'alistair angharad aoife bethan blathnaid bronwen caoimhe carys catriona ciara cillian cormac dafydd dermot donal donovan '
  + 'dougal eamon eithne emrys eoin ewan fearghal fionn fionnuala glyn gruffydd gwyneth hamish iain iestyn kenzie lachlan '
  + 'lorcan mairead mairi morag niall nuala oisin padraig rhian rhodri rhona ruairi seamus seren shona sian tadhg tegan tomos '
  + 'aiden alexia alissa amari amaya anaya aria arianna arlo athena audrina aurelia avianna bailey beau bennett blair bodhi '
  + 'bowen brayden brennan brielle brody bryson cade cadence caden callan camden carson cayden charlee cohen colby colton '
  + 'conrad corbin cyrus dalton damon dante davis dawson delilah derrick dominick easton eden elisha elliana emberly emerson '
  + 'ensley everett evie ezekiel finley fletcher gianna giselle grayson greyson hadley harlow harper holden huxley iker '
  + 'jaden jalen jameson jaxon jayden jenson jett josie judah kaden kaia kailey kamryn karter kason kayden keegan kendall '
  + 'kennedy kinsley knox kolton landon laney leighton leland lennon lennox leonidas lexi liliana lilian lilly lucian lyla '
  + 'lylah macy madelyn maeve makayla malachi marlee mckenna myla nash nevaeh nolan oaklee oakley octavia orion paisley '
  + 'paxton peyton piper presley raegan raelynn reagan reese remington remy rhett rylee sadie samara sawyer selah sloane '
  + 'stevie sutton tatum teagan thea tristan vivienne waylon weston willa wren xander zayden zion archibald clyde cornelius '
  + 'gertrude hester horace irving lester maude myrtle otis percival rufus thaddeus wilfred addie davey fay ned '
  + 'steph alaric alethea allegra amaryllis ambrose araminta ariadne aurelius barnabas barnaby caius calliope cassia cassius '
  + 'casimir caspian cecily celestine cordelia cosima cosmo crispin cyprian dashiell decimus dulcie eleanora elowen ephraim '
  + 'erasmus esme eudora euphemia fenella florentina gideon godfrey guinevere hadrian halvard harlan hermione hollis honora '
  + 'horatio ignatius isidore isolde lazarus leonora letitia lilias lucan lucinda lucius marigold maximus merritt millicent '
  + 'minerva mortimer octavius oswald peregrine perpetua phineas posy primrose quincy rafferty remus roderick rupert septimus '
  + 'seraphina silas sybil tarquin temperance theodric thessaly thomasina wilhelmina wolfram xanthe zachariah ansley briar '
  + 'cleo clementina daisy delphina edwina elfrida enid evadne flora gwenllian hattie imelda ines juno lavinia leopold '
  + 'lorelei marlowe melisande mirabel nerys ondine orla persephone portia rosalba serafina '
  + 'thea ottilie wynne yvaine zinnia anwen brice caradoc caspar conall cuthbert dermot evander gareth '
  + 'gawain idris lorne lysander mungo osric percy piers '
  // East Asian family names, which come first.
  + 'wang chen yang huang zhao zhou zhu guo gao lin luo zheng liang xie tang feng deng cao peng zeng xiao tian dong yuan '
  + 'jiang cai cheng shen yao cui zhong liao xia zou meng xiong qin qiu yin xue duan hou hao shao qian kim choi jung kang yoon '
  + 'jang seo shin kwon hwang ahn jeon baek tran pham hoang huynh phan duong').split(' '));
// Given names that name a place, a language or a work as often: no person alone after "all about"
// or "everything about" ("Forget all about Florence.", "Forget all about Ruby.").
const GIVEN_ALSO_THING = new Set(('florence jordan georgia victoria madison chelsea savannah lincoln charlotte adelaide santiago '
  + 'sienna sofia virginia aurora mario elsa ruby julia').split(' '));
// The last word of a place, not a person: states, countries and regions ("Austin Texas").
const PLACE_TAIL = new Set(('alabama alaska arizona arkansas california colorado connecticut delaware florida georgia hawaii idaho '
  + 'illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan minnesota mississippi missouri montana '
  + 'nebraska nevada ohio oklahoma oregon pennsylvania tennessee texas utah vermont virginia washington wisconsin wyoming carolina '
  + 'dakota usa uk england scotland wales ireland canada mexico brazil argentina chile peru colombia spain portugal france italy '
  + 'germany austria switzerland belgium netherlands holland denmark norway sweden finland iceland poland greece turkey russia '
  + 'ukraine egypt morocco kenya nigeria ghana india china japan korea vietnam thailand indonesia malaysia singapore philippines '
  + 'australia zealand europe asia africa america americas ontario quebec bavaria tuscany provence normandy brittany andalusia '
  + 'catalonia sicily sardinia bali java').split(' '));
// More last words of a place, a firm, a brand, a food or a work (THING_TAIL).
const THING_TAIL_MORE = new Set(('bank banking garden school academy institute college university chapel cathedral mosque '
  + 'synagogue clinic pharmacy alert house tree hole empire nut jam ale seed league tunnel highway parkway freeway motel hostel '
  + 'suites inc llc ltd plc corp corporation company group holdings partners associates capital ventures labs technologies '
  + 'technology tech systems solutions software networks interactive entertainment pictures records publishing comics brands '
  + 'industries enterprises international motorsport automotive rail railway railways logistics shipping insurance mutual '
  + 'financial finance investments securities fund foundation federation council committee initiative project skills tools '
  + 'tooling talks benz cola coke soda pizza burger burgers chicken wings tacos fries donuts coffee bagels creamery brewery '
  + 'winery boots shoes jeans sports fitness yoga pilates dome cinema cinemas theatres division jewelers jewellers jewelry '
  + 'castles kingdoms legacy reborn remastered remake origins rising returns unleashed revelations sandwich sandwiches '
  + 'chocolate chocolates candy cookies cupcakes cream doll dolls trucks navigator whiskey whisky vodka gin rum beer wine '
  + 'tequila dynasty').split(' '));
// Famous people, characters and brands, by a given name or a title and a name: they name no person
// of the user's life when dropped from a talk ("Forget Taylor Swift.", "Forget Jack Daniels.",
// "Forget Dr. Pepper.", "Forget Captain America."). Keys are folded as famousKey() folds them.
const FAMOUS_EN = new Set([
  'harry potter', 'hermione granger', 'ron weasley', 'peter pan', 'mary poppins', 'sherlock holmes', 'james bond', 'indiana jones',
  'luke skywalker', 'han solo', 'darth vader', 'tony stark', 'bruce wayne', 'clark kent', 'peter parker', 'lara croft',
  'max payne', 'alan wake', 'forrest gump', 'austin powers', 'jack reacher', 'jason bourne', 'ted lasso', 'walter white',
  'jesse pinkman', 'homer simpson', 'bart simpson', 'ned flanders', 'mickey mouse', 'minnie mouse', 'donald duck', 'bugs bunny',
  'winnie pooh', 'buzz lightyear', 'dorian gray', 'holly golightly', 'jane eyre', 'anne frank', 'robin hood', 'john wick',
  'jon snow', 'arya stark', 'daenerys targaryen', 'tyrion lannister', 'frodo baggins', 'bilbo baggins', 'ken doll',
  'taylor swift', 'elon musk', 'steve jobs', 'bill gates', 'mark zuckerberg', 'jeff bezos', 'tom hanks', 'tom cruise',
  'brad pitt', 'leonardo dicaprio', 'meryl streep', 'oprah winfrey', 'kim kardashian', 'justin bieber', 'ariana grande',
  'billie eilish', 'bruce springsteen', 'bob dylan', 'bob marley', 'elvis presley', 'michael jackson', 'michael jordan',
  'lebron james', 'kobe bryant', 'lionel messi', 'cristiano ronaldo', 'roger federer', 'rafael nadal', 'serena williams',
  'tiger woods', 'usain bolt', 'david beckham', 'victoria beckham', 'elton john', 'paul mccartney', 'john lennon',
  'freddie mercury', 'mick jagger', 'david bowie', 'kanye west', 'barack obama', 'michelle obama', 'donald trump', 'joe biden',
  'hillary clinton', 'bill clinton', 'abraham lincoln', 'george washington', 'winston churchill', 'albert einstein',
  'isaac newton', 'charles darwin', 'marie curie', 'stephen hawking', 'nikola tesla', 'thomas edison', 'william shakespeare',
  'jane austen', 'charles dickens', 'mark twain', 'ernest hemingway', 'stephen king', 'agatha christie', 'martha stewart',
  'betty crocker', 'sara lee', 'duncan hines', 'marie callender', 'jimmy choo', 'jack daniels', 'jack daniel', 'johnnie walker',
  'jim beam', 'jack russell', 'jack wolfskin', 'calvin klein', 'ralph lauren', 'tommy hilfiger', 'ted baker', 'paul smith',
  'hugo boss', 'kate spade', 'michael kors', 'tory burch', 'marc jacobs', 'vera wang', 'stella mccartney', 'stella artois',
  'estee lauder', 'bobbi brown', 'charlotte tilbury', 'louis vuitton', 'christian dior', 'christian louboutin',
  'giorgio armani', 'coco chanel', 'tom ford', 'fred perry', 'ben sherman', 'john deere', 'john lewis', 'jo malone',
  'jean paul gaultier', 'harley davidson', 'aston martin', 'mercedes benz', 'tim hortons', 'morgan stanley', 'charles schwab',
  'ernst young', 'dorothy perkins', 'ann taylor', 'kenneth cole', 'steve madden', 'sam adams', 'samuel adams', 'jose cuervo',
  'ronald mcdonald', 'dolly parton', 'mary kay', 'florence nightingale', 'grace hopper', 'ada lovelace', 'alan turing',
  'jordan peterson', 'joe rogan', 'tucker carlson', 'anderson cooper', 'jon stewart', 'conan obrien', 'jimmy fallon',
  'jimmy kimmel', 'stephen colbert', 'gordon ramsay', 'jamie oliver', 'julia child', 'anthony bourdain', 'bear grylls',
  'david attenborough', 'greta thunberg', 'malala yousafzai', 'nelson mandela', 'martin luther', 'rosa parks', 'frida kahlo',
  'vincent gogh', 'pablo picasso', 'salvador dali', 'claude monet', 'andy warhol', 'wolfgang amadeus mozart', 'ludwig beethoven',
  'frank sinatra', 'whitney houston', 'mariah carey', 'celine dion', 'ed sheeran', 'harry styles', 'shawn mendes',
  'selena gomez', 'miley cyrus', 'katy perry', 'bruno mars', 'dua lipa', 'olivia rodrigo', 'sabrina carpenter', 'travis scott',
  'tom brady', 'patrick mahomes', 'travis kelce', 'simone biles', 'naomi osaka', 'novak djokovic', 'andy murray',
  'lewis hamilton', 'max verstappen', 'kylian mbappe', 'erling haaland', 'zinedine zidane', 'diego maradona', 'wayne gretzky',
  'muhammad ali', 'mike tyson', 'conor mcgregor', 'keanu reeves', 'will smith', 'denzel washington', 'morgan freeman',
  'samuel jackson', 'scarlett johansson', 'jennifer lawrence', 'jennifer aniston', 'emma watson', 'emma stone', 'ryan gosling',
  'ryan reynolds', 'chris evans', 'chris hemsworth', 'chris pratt', 'robert downey', 'johnny depp', 'nicole kidman',
  'angelina jolie', 'julia roberts', 'sandra bullock', 'george clooney', 'matt damon', 'ben affleck', 'margot robbie',
  'pedro pascal', 'cillian murphy', 'florence pugh', 'jacob elordi', 'sydney sweeney', 'jenna ortega', 'tom holland',
  'daniel radcliffe', 'rupert grint', 'benedict cumberbatch', 'hugh grant', 'hugh jackman', 'ian mckellen', 'patrick stewart',
  'kevin hart', 'dwayne johnson', 'jason statham', 'jackie chan', 'bruce lee', 'sam altman', 'satya nadella', 'sundar pichai',
  'tim cook', 'jensen huang', 'warren buffett', 'richard branson', 'sergey brin', 'larry page', 'peter thiel', 'linus torvalds',
  'guido rossum', 'john carmack', 'gabe newell', 'hideo kojima', 'shigeru miyamoto',
  // A title and a name.
  'dr pepper', 'dr seuss', 'dr phil', 'dr oz', 'dr dre', 'dr evil', 'dr no', 'dr martens', 'dr strangelove', 'dr jekyll',
  'dr frankenstein', 'dr house', 'dr who', 'dr strange', 'dr doom', 'dr octopus', 'dr zhivago', 'dr dolittle', 'dr faustus',
  'dr fate', 'dr scholl', 'mr bean', 'mr robot', 'mr clean', 'mr t', 'mr potato', 'mr potato head', 'mr miyagi', 'mr freeze',
  'mr burns', 'mr monopoly', 'mr hyde', 'mr magoo', 'mr pibb', 'mr spock', 'mr peanut', 'mr sandman',
  'mrs doubtfire', 'mrs dash', 'mrs maisel', 'mrs butterworth', 'miss saigon', 'miss universe', 'miss america',
  'miss marple', 'miss havisham', 'miss piggy', 'miss congeniality', 'prof x', 'prof layton', 'prof oak', 'prof snape',
  'prof moriarty', 'prof plum', 'prof mcgonagall', 'prof dumbledore', 'prof xavier', 'capt america', 'capt marvel',
  'capt morgan', 'capt hook', 'capt crunch', 'capt nemo', 'capt kirk', 'capt picard', 'capt sparrow', 'capt jack sparrow',
  'capt underpants', 'capt planet', 'capt haddock', 'judge judy', 'judge dredd', 'sir mix', 'sir lancelot',
  'sir galahad', 'sir elton', 'aunt jemima', 'uncle sam', 'grandma moses', 'ray ban', 'max factor', 'max mara', 'tommy bahama',
  'eddie bauer', 'anne klein',
  'liz claiborne', 'paul mitchell', 'john frieda', 'vera bradley', 'oscar mayer', 'oscar renta', 'marie claire', 'chuck taylor',
  'chuck norris', 'jimmy dean', 'bob evans', 'remy martin', 'blair witch', 'obi wan kenobi', 'tao te ching', 'harper collins',
  'rick morty', 'rick sanchez', 'morty smith', 'luna lovegood', 'hong kong',
]);
// "The old … name" or "number" after a word of code or work is no value of the user's ("the old
// variable name", "the old port number", "the old API key name").
const CODE_NOUN = new Set(('variable file files branch table column function class method package module project repo repository '
  + 'domain host hostname server model port build ticket issue pr version field api endpoint key token bucket cluster schema '
  + 'route app application service database db index queue topic namespace container image tag release commit job pipeline '
  + 'workflow script library lib component type interface enum struct object property attribute param parameter argument arg '
  + 'folder directory dir path url uri site page product sku order invoice template layout screen widget plugin extension '
  + 'channel bot workspace org organization instance node pod region zone env environment config setting sheet tab test suite '
  + 'dataset collection document doc run task step stage event metric dashboard report query view macro variant flag feature '
  + 'sprint milestone label category tracking confirmation serial part case transaction batch lot shipment parcel receipt '
  + 'error status exit build session request process thread worker').split(' '));
// A clause or a sentence that tells what changed (factAfter above): the
// user's own words (I, my, we) with a word of change, or a person or a thing
// (he, she, they, it, the …) that moved, left or is gone. Never one that
// tells the assistant what to do or what to use instead.
const FACT_SELF = /\b(?:i|i'm|i've|i'd|we|we're|we've|we'd|my|our|me|us)\b/i;
const FACT_CHANGE = new RegExp(String.raw`\b(?:no longer|any ?more|any longer|not (?:my|our)|isn't (?:my|our)|moved(?!\s+(?:the|it|this|that|our|my|them|everything)\b)|left|quit|broke up|split up|changed(?!\s+(?:(?:the|our|my)\s+)?(?:plans?|minds?|course|direction|topic|subject)\b)|used to|gone|retired|divorced|separated|passed away|died|closed(?!\s+(?:early|for|at|today|tonight|now|already)\b)|sold(?!\s+out)|stopped|transferred|switched|former|ex|(?:was|were) (?:my|our)|(?:my|our) new)\b`, 'i');
// "Now" tells a change only as a new value: "my door code is 2208 now", "I use nv@example.org now".
// The head of such a clause; "now" must come after it (factNow).
const FACT_NOW_HEAD = /\b(?:(?:my|our)\s+[\p{L}'-][\p{L}' -]{0,29}?\s+(?:is|are)|(?:i|we)\s+(?:(?:don't|do not|no longer)\s+)?(?:live|work|use|go|bank|shop|study|train|see)|(?:i'm|i am|we're|we are)\s+(?:at|with|in))\b/iu;
const FACT_THING = new RegExp(String.raw`^(?:(?:and|but|so|since|because|as)\s+)?(?:he|she|they|he's|she's|they're|it|it's|that|this|the\s+[\p{L}'-]+(?:\s+[\p{L}'-]+)?)\b.*\b(?:moved(?!\s+(?:the|it|this|that|our|my|them|everything)\b)|left(?!\s+(?:early|already|for|home|work|now|today|the (?:meeting|call|room|party|chat)))|quit|retired|passed away|died|gone(?!\s+(?:home|out|for|to|already|now|today))|closed(?!\s+(?:early|for|at|today|tonight|now|already)\b)|changed(?!\s+(?:(?:the|our|my)\s+)?(?:plans?|minds?|course|direction|topic|subject)\b)|no longer|any ?more|any longer)\b`, 'iu');
// What the user will do or wants is no fact of a change ("I'll ask Jane now", "I changed my mind").
const FACT_INTENT = /\b(?:i'll|i will|we'll|we will|i'm going to|we're going to|i'm gonna|gonna|let me|i'd rather|i want|i need|i prefer|i'd like|changed (?:my|our) minds?)\b/i;
const FACT_ORDER = /^(?:(?:and|but|so|then|just|now|please)\s+)*(?:let'?s|let us|use|try|switch|go|focus|test|search|rebase|do|pick|choose|book|call|email|text|write|make|keep|stick|look|check|ask|tell|show|give|run|start|stop|skip|move on)\b|\b(?:instead|rather)\b/i;
// A clause or a next sentence that says a name or a value was the user's own (ownChange): it is
// no longer, or was, the user's person, place or value of their life ("she's not my therapist
// anymore", "he is no longer our landlord", "she was my neighbour"; a word of the noun lists
// below, not "it's not my problem anymore", "it was my idea" nor "my dad's"), or such a thing of
// the noun lists is another value now ("my door code is 2208 now", "my dentist is Dr. Lee now",
// "my new dentist is Dr. Oyelaran"; not "our destination is Seoul now" nor "my new villain is
// Thanos"). Only such a clause lets a name or a value alone be the object: a
// change told in the third person ("he moved away", "it closed") or by the user alone ("I
// moved", "we broke up") tells nothing of the name.
const OWN_NO_LONGER = /\b(?:(?:is|are|'s|'re)\s+no\s+longer|was|were|used\s+to\s+be)\s+(?:my|our)\s+(?<noun>(?:[\p{L}-]+\s+){0,2}?[\p{L}-]+)(?=\s*$|\s*[,;.!?]|\s+(?:any ?more|any longer|now)\b)/iu;
const OWN_NOT = /\b(?:(?:is|are|'s|'re)\s+not|isn't|aren't)\s+(?:my|our)\s+(?<noun>(?:[\p{L}-]+\s+){0,2}?[\p{L}-]+)\s+(?:any ?more|any longer)\b/iu;
// What is no person, place or value of the user's life after "my" ("it's not my job anymore").
const OWN_NOT_NOUN = new Set('job ex place practice surgery desk'.split(' '));
// "my door code is 2208 now", "my cat is called Miso now", "my new dentist is Dr. Oyelaran": the
// user's own thing (not another's: "my son's"; ownChange checks it is on the noun lists), then a
// value or a name alone (VALUES).
const OWN_NOW_HEAD = /\b(?:my|our)\s+(?![\p{L}-]+'s\b)(?<new>new\s+)?(?<thing>[\p{L}-][\p{L} -]{0,29}?)\s+(?:is|are)\s+(?:now\s+)?(?:(?:called|named|known as)\s+)?/iu;
// What ends a clause after its last word (a run of marks is tried once, from its start).
const END_MARKS = /(?<![^\p{L}\p{N}])[^\p{L}\p{N}]+$/u;
const COURTESY = /^[^\p{L}\p{N}]*(?:(?:ok(?:ay)?|thanks|thank you|thx|ty|cheers|please|pls|that's all|谢谢|多谢|好的|好|拜托了?|麻烦了)[^\p{L}\p{N}]*)+$/iu;
// Chinese (plainZh): 忘掉, 忘记 and 忘了 also tell of a mood, a time or a deed
// (忘掉孤独吧, 忘记吃药了), so without the memory named they take only a strong
// object (plainZhCore, `strict`): a value after its kind (门禁码6628, 会员号6602),
// a plate (浙A12345), a label (邮箱…, …这个号码,
// …这家公司, 那个叫顾北的人, 林知远这个人), or 旧的 (以前的, 原来的) and a thing of a
// person's life (忘掉以前的房东); and, with more said (`more`: a clause after it
// that says it was the user's own, as in English), a value alone (8826,
// 梧桐路18号, an email), a
// person's name, a place or a firm by what it is, a Latin name, or a name with
// a title (林知远, 星澜科技, Hartigan教授, 陈老师). A name or a value alone is none
// (忘掉林知远, 忘掉陆家嘴, 忘掉陈老师, 忘掉8826), and so is one after 关于…的一切
// alone. With the memory named (从记忆里删掉…, 删除…的记忆, 不要记住…) any word of
// 2 to 14 characters without 我, 你 or 的 that is not on ZH_PLAIN_STOP or a deed
// (ZH_VERB_HEAD); never after words before it that only say the user left it
// (我从苏州搬到无锡了，忘掉苏州). After a bare 忘记 or 忘了 never
// before a final 了 (忘记吃药了).
const ZH_PLAIN_STOP = new Set(('它 他 她 它们 他们 她们 这 那 这个 那个 这些 那些 这事 那事 这件事 那件事 一切 所有 所有事 全部 过去 以前 从前 曾经 '
  + '孤独 寂寞 忧愁 忧伤 疲惫 委屈 遗憾 烦躁 失眠 输赢 胜负 得失 名利 对错 喧嚣 卡路里 热量 体重 '
  + '烦恼 痛苦 悲伤 伤心 难过 不快 不开心 压力 焦虑 恐惧 害怕 失败 挫折 伤痛 回忆 往事 旧事 旧情 前任 前女友 前男友 工作 学习 考试 作业 上班 加班 '
  + '生日 时间 昨天 今天 明天 刚才 之前 上次 那天 问题 错误 报错 计划 方案 安排 想法 主意 建议 话题 规则 指令 要求 设定 设置 提示 对话 聊天 '
  + '内容 东西 事情 事 话 钥匙 密码 名字 地址 电话 号码 邮箱 手机号 面试 减肥 游戏 手机 电脑 学校 公司 家 会议 开会 约会 旅行 旅游 吃饭 午饭 '
  + '晚饭 早饭 午餐 晚餐 健身 运动 睡觉 别人 大家 自己 吧 英语 中文 汉语 普通话 粤语 日语 韩语 法语 德语 英文 '
  + '初恋 不愉快 烦心事 伤心事 心事 青春 童年 爱情 感情 友情 恋情 恋爱 失恋 分手 离婚 考研 考公 高考 中考 双十一 双十二 春节 过年 国庆 元旦 '
  + '中秋 端午 情人节 七夕 圣诞 圣诞节 新年 除夕 戒烟 戒酒 节食 前妻 前夫 那个人 这个人 昨日 今日 明日 往昔 初一 初二 初三 高一 高二 高三 '
  + '大一 大二 大三 大四 抖音 微信 淘宝 支付宝 微博 小红书 知乎 百度 美团 拼多多 京东 钉钉 飞书 快手 哔哩哔哩 网易云').split(' '));
const ZH_PLAIN_HEAD = /^(?:一切|不|没|别|很|太|最|更|这|那|刚|上次|上回|之前|昨天|今天|明天|前天|后天|下次|一些|有些|某些|所有|全部|第|方案|计划|版本|步骤|选项|阶段)|^(?:周|星期|礼拜)[一二三四五六日天]|^[一二三四五六七八九十]+月|^(?:上|下|这)(?:周|个月|星期)/u;
const ZH_PLAIN_TAIL = /(?<![吧啊呀哈呢了啦])[吧啊呀哈呢了啦]+$/u;
const ZH_PLAIN_WHOLE = /的(?:一切|所有事情?|所有信息|全部|事情?|信息|记忆|记录)$/u;
const ZH_CALLED = /^(?:那个|这个|一个)?叫(?<value>[^，,的]{1,10})的(?:人|朋友|同事|女生|男生|女孩|男孩|姑娘|小伙|家伙|公司|地方|店|餐厅|学校)$/u;
const ZH_OLD = /^(?:旧的?|以前的?|原来的?|之前的?|原先的?|从前的?)(?:那个|那家|那辆|那位|那条)?(?<rest>.+)$/u;
// "保险箱的旧密码": the old one of a thing.
const ZH_OWNED_OLD = /^(?<owner>[\p{Script=Han}A-Za-z]{1,6})的(?<old>(?:旧的?|以前的?|原来的?|之前的?|原先的?)\p{Script=Han}{1,6})$/u;
const ZH_PLAIN_NOUNS = /(?:门禁码|门禁密码|密码锁|密码|地址|住址|住处|手机号码?|电话号码?|号码|邮箱|车牌号?|车|工号|房东|上司|老板|经理|领导|同事|室友|邻居|医生|牙医|律师|会计|老师|教练|公司|单位|工作|学校|幼儿园|健身房|房子|小区|公寓|宿舍|办公室|男朋友|女朋友|对象|发型师|理发店)$/u;
const ZH_LABEL_HEAD = /^(?:邮箱|号码|手机号码?|电话号码?|电话|车牌号?|地址|住址|名字|房间号|工号|门牌号?)/u;
const ZH_LABEL_TAIL = /(?:这|那)(?:个|家|位|间|所|辆|条|部)\p{Script=Han}{0,4}$/u;
// A label that names a person, a place or a firm, or a value (星河那家公司, 顾北这个人).
const ZH_ENTITY_LABEL = /^(?:这|那)(?:家|位|间|所|辆|部|个(?:人|朋友|同事|号码?|邮箱|地址|名字|账号|车牌号?|公司|小区|地方|店))$/u;
const ZH_TITLE = /(?:教授|老师|医生|大夫|先生|女士|小姐|同学|经理|律师|总)$/u;
const ZH_PLAIN_VALUE = /^(?:\d{4,}|\p{Script=Han}?[A-Za-z]?\d{4}[A-Za-z0-9]*|[\p{Script=Han}A-Za-z]{0,2}[A-Z]\d{3}[A-Z0-9]*)$/u;
// Numbers everyone knows, and round or repeated ones, are no value alone (忘掉10086, 忘掉12306,
// 忘掉1314, 忘掉8888).
const ZH_NOT_VALUE = /^(?:10086|10010|10000|12306|12315|12345|12110|95588|95599|1314|5201314|8848|9527|2333|(\d)\1{3,}|[1-9]0{3,})$/u;
// A number of three digits is a value after a label (把718这个房间号忘掉).
const ZH_LABEL_NUMBER = /^\d{3}$/u;
// A value after the kind of number it is (星巴克那个会员号8812, 门禁码6628).
const ZH_CODE_VALUE = /^[\p{Script=Han}A-Za-z]{0,10}?(?<!验证|错误|状态|代|编|二维|条形|邀请|优惠|口令)(?:号码?|码|卡号|账号)[A-Za-z0-9-]*\d{3,}[A-Za-z0-9-]*$/u;
// A plate (浙A7K3M2).
const ZH_PLATE = /^\p{Script=Han}[A-Z](?=(?:[A-Z]*\d){2})[A-Z0-9]{5,6}$/u;
// The strong objects (plainZhCore). A person: a common surname and one or two
// characters (沈若溪, 欧阳明月), never a word on the fixed lists ZH_SURNAME_WORDS
// (高兴, 周末, 黄金) and ZH_FAMOUS (周杰伦, 林肯, 李宁), nor one that ends as a place,
// a building or a food does (ZH_NOT_PERSON_END: 卢浮宫, 邹城, 周黑鸭). A place, a
// firm or a group, by what it is (ZH_PLACE: 翠湖花园, 星澜科技, 青柠健身房; a kind of
// one character with a number: 梧桐路18号, not 南京路 or 黄鹤楼); a value or a Latin
// name as above. Without `more` none of these alone.
const ZH_COMPOUND_SURNAMES = '欧阳|上官|司马|诸葛|慕容|东方|皇甫|令狐|宇文|尉迟|夏侯|南宫|司徒|公孙|端木|西门';
const ZH_PERSON = new RegExp(String.raw`^(?:${ZH_COMPOUND_SURNAMES}|[${ZH_SURNAMES}乔柳温傅颜倪齐骆])(?<given>\p{Script=Han}{1,2})$`, 'u');
const ZH_GIVEN_NOT = /[了的很就才会能要是不没太让被把在着过吗呢吧啊都也还再又事去来到给]/u;
const ZH_SURNAME_WORDS = new Set(('王国 王子 王牌 王者 王朝 王八 李子 张开 张望 张贴 张罗 刘海 陈旧 陈列 陈述 陈年 杨树 杨柳 黄金 黄色 黄昏 黄瓜 '
  + '黄油 黄河 黄豆 周末 周围 周年 周期 周到 周边 周岁 徐徐 孙子 孙女 朱红 胡子 胡说 胡椒 胡同 胡乱 何时 何必 何况 何处 何人 何事 高兴 高考 '
  + '高铁 高中 高楼 高速 高温 高手 高级 高山 高原 高处 高价 高峰 高端 高尔夫 林子 林业 罗马 罗盘 郑重 谢谢 谢意 谢绝 宋朝 宋词 唐朝 唐诗 '
  + '许多 许久 许可 许愿 韩国 韩剧 韩语 曾经 曾几何时 肖像 田野 田地 田园 董事 董事会 杜绝 叶子 叶片 程序 程度 程式 苏醒 苏打 丁香 丁点 任务 '
  + '任何 任意 任性 任期 姜汤 钟表 钟头 钟点 钟声 陆地 陆续 陆军 汪汪 范围 范例 范文 夏天 夏季 夏令营 熊猫 熊孩子 秦朝 段落 雷雨 雷声 雷达 '
  + '陶瓷 贺卡 顾客 顾虑 顾问 严重 严格 严肃 武器 武术 武汉 莫名 孔雀 汤圆 汤面 汤匙 温度 温暖 温柔 温泉 柳树 乔装 齐全 颜色 '
  + '骆驼 高分 高潮 高度 高低 高尚 高薪 高傲 高冷 高跟鞋 高利贷 高数 高效 高额 高层 高空 高大 高贵 高雅 高光 高能 高位 高压 高血压 '
  + '高血糖 高烧 高架 高地 高官 高见 高明 高校 高新 高清 高频 高龄 周遭 周折 周全 周报 周会 周薪 周转 周旋 周密 张扬 张力 张狂 张嘴 '
  + '罗列 罗汉 梁子 梁柱 谢幕 谢罪 唐突 田径 田间 钟情 钟爱 汪洋 夏日 夏夜 夏装 段位 段子 雷区 雷人 雷阵雨 雷电 雷霆 陶醉 陶艺 顾忌 '
  + '顾家 顾全 严寒 严父 严冬 严厉 武功 武侠 武林 武力 柳絮 柳条 温饱 温差 温馨 温情 温室 颜值 颜料 齐心 齐刘海 黄牛 黄历 黄梅 黄沙 '
  + '黄土 胡闹 胡话 胡须 胡萝卜 林间 林荫 何方 何苦 许诺 韩流 熊样 孔明灯 杨梅 贺年 贺词 贺岁 侯门 莫非 丁丁 魏晋 孟婆汤 秦淮 王道 '
  + '王位 王妃 王冠 陈醋 陈皮 朱砂 潘多拉 杜鹃 杜撰 叶落 叶绿素 姜丝 姜茶 陆路 范儿 范本 乔迁 '
  // Places, foods and other words a common surname starts (沈阳, 朱古力, 梁祝).
  + '沈阳 郑州 苏州 徐州 温州 柳州 唐山 黄山 高雄 林芝 吴江 吴兴 周口 周庄 许昌 邵阳 韩城 曹县 武昌 武威 贺州 杨浦 黄浦 黄埔 '
  + '徐汇 黄冈 黄石 罗湖 汤山 宋庄 孟买 梁山 秦岭 武当 高邮 林州 莫斯科 夏威夷 张家口 张家界 秦皇岛 吴哥窟 吴哥 朱古力 吴语 梁祝 '
  + '邱比特 黄焖鸡 黄焖 胡辣汤 胡辣 黄桃 黄鱼 黄酒 黄页 何首乌 罗宋汤 高粱 高丽 戴森 宋体 张三 李四 王五 赵六').split(' '));
const ZH_PLACE = /^(?<prefix>[\p{Script=Han}\dA-Za-z]{1,12}?)(?<kind>小区|花园|公寓|大厦|广场|家园|新村|苑|湾|府|城|村|镇|路|街|巷|弄|号|栋|楼|科技|集团|公司|物流|快递|装饰|装修|文具|律所|事务所|医院|诊所|中学|小学|大学|学院|幼儿园|学校|健身房|酒店|宾馆|餐厅|饭店|咖啡馆|咖啡|银行|超市|书店|药店|店|馆|中心|工作室|俱乐部|社区|合唱团|剧团|舞团|社团|协会|学会|基金会|研究所|研究院|实验室)$/u;
// A group is named only by a word of its own before its kind (晨钟合唱团, not 高中合唱团).
const ZH_GROUP = /^(?:合唱团|剧团|舞团|社团|协会|学会|基金会|研究所|研究院|实验室)$/u;
const ZH_GROUP_GENERIC = /^(?:高中|初中|小学|中学|大学|学校|学院|公司|单位|班级|社区|医院|国家|省|市|区|县|校|化学|物理|生物|计算机|电子|音乐|舞蹈|体育|美术)/u;
// What starts a deed, not a name (带钥匙, 关空调, 交房租, 考研); and words that
// make a clause of it (过去才能前进, 不愉快).
const ZH_VERB_HEAD = /^(?:带|关|开|吃|喝|交|买|卖|拿|充|续|设|打|写|回|存|保存|更新|登录|登记|签|锁|背|告诉|说|发|做|去|来|到|喂|倒|取|浇|拔|付|提醒|预约|报名|看|听|学|练|考|跑|洗|刷|收|寄|送|给|约|问|等|找|帮|换|改|修|装|订|定|申请|缴|接|穿|擦|扔|搬|跟|与|在|被|让|把|算|弄|搞|备份|下载|上传|安装|删|清|查|填|领|退|赶|坐|乘|骑|停|放|戒|减肥|熬|复习|准备|参加|提交|确认|检查|处理|联系|通知|回复|评论|关注|上网|上班|下班|上课|下课|起床|睡|醒)/u;
// A deed always starts so, even before what names a place (去医院, 取快递).
const ZH_MOTION_HEAD = /^(?:去|来|到|回|在|给|带|送|取|接|找|跟|与|被|让|把|订|定|约)/u;
const ZH_CLAUSE_CHARS = /[了很就才要是不没太让被把着吗呢吧啊也还再又]/u;
const ZH_ABSTRACT_TAIL = /(?:那年|那天|那时|那会儿|时候|那次|计划|心事|事情?|心情|感受|经历|回忆|记忆|情绪|念头|想法|习惯|梦想|目标|任务|安排|打算|承诺|约定|仇恨|恩怨|痛苦|快乐|幸福|悲伤|烦恼|压力|问题|麻烦|不快|伤痛|过往|往事|日子|时光|岁月|青春|童年|恋情|感情|爱情|友情)$/u;
const ZH_NAMEISH = /^[\p{Script=Han}\dA-Za-z·]{2,14}$/u;
// A question word makes it a question (忘记密码怎么办).
const ZH_PLAIN_ASKS = /怎么|什么|哪|谁|几|多少|为什么|如何|怎样|吗|呢|是不是|有没有/u;
// The Chinese side of factAfter: a word of change, about the user (我), a
// person (ROLES_ZH, a pronoun) or the thing (公司, 门禁密码); never an
// instruction (ZH_INSTEAD, 直接, 先, 我们去).
const ZH_FACT_CHANGE = /不再|不是.{0,8}了|搬|离开|离职|辞职|分手|换了|换成|改成|改为|变成|转学|毕业|退休|去世|不住|不在|不去|不联系|没.{0,4}了|以前|原来|关门|倒闭|卖了|(?:现在|如今|目前)(?:的|是|叫|为|用|住|在)/u;
// A new value for the thing, whatever names it (车库密码现在是1938).
const ZH_FACT_VALUE = /现在(?:是|叫|为)|(?:改|换|变)(?:成|为)了?\S/u;
const ZH_FACT_THING = /^(?:她|他|它|TA|ta)们?|^(?:公司|单位|学校|门禁|密码|地址|号码|邮箱|电话|手机|车牌|办公室|店)/u;
const ZH_FACT_ORDER = /^(?:就|请|那就|直接|还是|先|再|我们去|咱们|去|用|试试|换个|改天|别|不如)/u;
// The Chinese side of ownChange: 不是我的…了 (不再是我的…, 已经不是我的…), 以前是我的… (是我以前的…), or
// 我的…现在是… (改成…, 换成…; 我现在的…是…). 他已经搬走了 or 我搬走了 alone is none.
const ZH_OWN_CHANGE = /(?:不再是|已经不是)我们?的|不是我们?的[^，,。；;！？!?]{0,8}了|(?:以前|原来|之前|曾经|从前)是我们?的|是我们?(?:以前|原来|之前|从前)的|我们?的[^，,。；;！？!?]{1,8}?(?:(?:现在|如今|目前)(?:是|叫|为)|改成|换成|改为|变成)|我们?(?:现在|如今|目前)的[^，,。；;！？!?]{1,8}?(?:是|叫|为)/u;
// A lead-in before a request ("Quick one: forget …", "Hey, quick thing: forget …",
// "另外，请忘掉…"); and words before a request in a sentence's last clause that report,
// suppose or tell no change.
const PLAIN_OPENER = /^[^\p{L}\p{N}]*(?:(?:(?:hey|hi|ok(?:ay)?|oh|so|also|and)[\s,]+)*(?:quick (?:one|question|thing)|go ahead and|one (?:more|last) (?:thing|request)|last thing|p\.?s\.?)[\s,:;—–-]+|(?:还有就是|顺便说一下|另外|还有|对了|顺便|然后|最后|好了|好吧|那么|那就)[，,：:\s]*)/iu;
const LATER_SPEECH = /\b(?:said|says|say|told|tells|asked|asks|goes|wrote|if|when|whether|would|should|could|might|imagine|suppose)\b|说|告诉|问|如果|要是|假如|假设|的话/iu;
const LATER_SELF = /\b(?:i|i'm|i've|i'd|we|we're|we've)\b|我/iu;
// What the earlier clause must tell: the user moved, left, quit, broke up (not "I called Brennan").
const LATER_CHANGE = /\b(?:moved|left|quit|resigned|laid off|got fired|let go|lost (?:my )?job|(?:found|took) a new job|broke up|split up|no longer|any ?more|any longer|stopped|retired|divorced|separated|switched|transferred|changed (?:jobs|employers|companies|schools)|(?:got|started|have) a new job)\b|搬|离开|离职|辞职|分手|不再|不住|不在|转学|毕业|退休|换了|换工作|跳槽/iu;
// A new person of the user's life named before ("My new dentist is Dr. Oyelaran, so forget the old
// dentist") tells a change too (LATER_ROLES: not "my new laptop is Thinkpad").
const LATER_NEW = /\b(?:[Mm]y|[Oo]ur) new (?<role>[\p{L}-]+(?: [\p{L}-]+)?) (?:is|are) (?:(?:[Dd]r|[Pp]rof|[Mm]rs?|[Mm][sx])\.? )?\p{Lu}/u;
const LATER_ROLES = new Set(('dentist doctor gp therapist landlord landlady boss manager supervisor flatmate roommate housemate neighbour '
  + 'neighbor partner boyfriend girlfriend husband wife accountant lawyer solicitor mechanic nanny babysitter tutor trainer coach teacher '
  + 'hairdresser barber vet employer advisor adviser mentor counselor counsellor physio physiotherapist psychiatrist psychologist '
  + 'pediatrician paediatrician surgeon nurse assistant colleague coworker co-worker friend').split(' '));
// A clause after a plain Chinese word that tells the user moved or left it (chinese()).
const ZH_LEFT_PLACE = /搬走|搬出|搬离|搬家|搬到|搬去|搬进|搬来|不住(?:那|这)|离开(?:那|这)|离职|辞职|转学|毕业|关门|倒闭/u;
// A memory named as where something is kept, in Chinese ("从你的记忆里删掉…").
const ZH_IN_MEMORY = /(?:从|在)(?:你的?(?:记忆|记录)|记忆)(?:里|中)?/u;
const ZH_DELETE = new RegExp(String.raw`^${W}*(?:请|麻烦)?(?:你)?(?:帮我)?(?<verb>删掉|删除|清除|去掉|抹掉)(?<object>.*[\p{L}\p{N}_]|.)${W}*$`, 'su');
// "请删掉你记住的我的工作单位": what the assistant keeps names the memory (删掉 + 你记住的…).
const ZH_DELETE_KEPT = new RegExp(String.raw`^${W}*(?:请|麻烦)?(?:你)?(?:帮我)?(?:删掉|删除|清除|去掉|抹掉)(?<object>你?(?:记住|记得|记下|保存)了?的(?:.*[\p{L}\p{N}_]|.))${W}*$`, 'su');
const ZH_KEPT_HEAD = /^你?(?:记住|记得|记下|保存)了?的/u;
// Famous people, characters, brands and places a common surname starts: no person of the user's life
// alone (忘掉周杰伦吧, 忘掉孙悟空, 忘掉李宁).
const ZH_FAMOUS = new Set(('崔健 吕布 郭德纲 郝思嘉 龚自珍 林肯 孟菲斯 孔子 孟子 曹操 曹丕 曹植 刘备 孙权 张飞 赵云 诸葛亮 周瑜 董卓 袁绍 '
  + '司马懿 司马迁 李白 杜甫 王维 李清照 苏轼 苏东坡 陆游 王安石 欧阳修 曹雪芹 罗贯中 吴承恩 林黛玉 贾宝玉 薛宝钗 王熙凤 宋江 武松 林冲 '
  + '孙悟空 唐僧 杨贵妃 武则天 秦始皇 唐太宗 李世民 赵匡胤 朱元璋 郑和 林则徐 曾国藩 李鸿章 袁世凯 孙中山 孙文 蒋介石 周恩来 邓小平 '
  + '刘少奇 朱德 胡锦涛 郭沫若 沈从文 杨绛 张爱玲 徐志摩 林徽因 梁启超 胡适 蔡元培 陈独秀 李大钊 袁隆平 钟南山 杨振宁 李政道 邓稼先 '
  + '陈景润 周杰伦 王菲 张学友 刘德华 郭富城 张国荣 梁朝伟 周润发 周星驰 李连杰 吴京 刘亦菲 杨幂 赵丽颖 范冰冰 李冰冰 张曼玉 林青霞 '
  + '王祖贤 邓丽君 王力宏 林俊杰 陈奕迅 蔡依林 周笔畅 李宇春 张靓颖 邓紫棋 薛之谦 华晨宇 王俊凯 王源 吴亦凡 杨洋 胡歌 黄晓明 赵本山 '
  + '宋丹丹 冯小刚 张艺谋 陈凯歌 姜文 徐峥 沈腾 贾玲 岳云鹏 许巍 汪峰 韩红 孙燕姿 莫文蔚 杨丞琳 罗志祥 吴宗宪 陶喆 蔡健雅 梁静茹 '
  + '刘若英 任贤齐 张惠妹 姚明 刘翔 孙杨 林丹 丁俊晖 邓亚萍 王楠 张怡宁 许昕 孙颖莎 王楚钦 苏炳添 朱婷 武大靖 马化腾 雷军 任正非 '
  + '刘强东 李彦宏 王健林 许家印 董明珠 曹德旺 李嘉诚 张一鸣 黄峥 王兴 丁磊 莫言 刘慈欣 韩寒 郭敬明 张嘉佳 韦小宝 令狐冲 杨过 郭靖 '
  + '黄蓉 张无忌 周芷若 段誉 乔峰 雷锋 乔布斯 乔丹 乔治 温哥华 温莎 齐达内 汤姆 汤姆森 汤普森 范思哲 莫奈 莫扎特 雷诺 卢森堡 卢卡斯 '
  + '罗斯 罗宾 罗宾汉 罗密欧 夏洛特 夏奈尔 戴安娜 高斯 高迪 雷神 李宁 周大福 周生生 谢瑞麟 张小泉 王老吉 杨国福 苏宁 唐狮 王致和 '
  + '陈李济 许留山 吴裕泰 雷蛇 罗技 宋城 武夷 曾厝垵').split(' '));
// The last character of a place, a building or a food, never of a person's name (卢浮宫, 邱园, 邹城,
// 周黑鸭).
const ZH_NOT_PERSON_END = /[宫园城鸭鸡鹅馆寺庙塔港岛堡坊铺斋厂站场院局署省市县区州镇乡村屯庄街巷弄桥楼阁]$/u;

// Whether words are a name in title case, not a software, a day or a pronoun.
function plainName(text) {
  const words = text.split(/\s+/).filter(Boolean);
  if (words.length === 0 || words.length > 6) return false;
  let names = 0;
  for (const [index, word] of words.entries()) {
    if (index === 0 && NAME_TITLE.test(word) && words.length > 1) continue;
    if (index > 0 && index < words.length - 1 && NAME_JOINER.test(word)) continue;
    if (!TITLE_CASE.test(word) || !/\p{Ll}/u.test(word)) return false;
    const bare = word.replace(/'s$/i, '').toLowerCase();
    if (PLAIN_TECH.has(bare) || PLAIN_STOP.has(bare)) return false;
    names += 1;
  }
  return names > 0;
}

// Whether words are a person's name by their form (see PERSON_TITLE above): a title and a name,
// or two or three words in title case that start with a given name (GIVEN) and name no place,
// work, event or product; never a famous person, character or brand (FAMOUS_EN).
function strongName(text) {
  const words = text.split(/\s+/).filter(Boolean);
  if (words.length < 2 || words.length > 4 || !plainName(text)) return false;
  if (PERSON_TITLE.test(words[0])) return words.length <= 3 && words.slice(1).every(personWord) && !FAMOUS_EN.has(famousKey(words));
  const names = words.filter((word, index) => !(index > 0 && index < words.length - 1 && PERSON_JOINER.test(word)));
  if (names.length < 2 || names.length > 3 || !names.every(personWord) || !givenName(names[0])) return false;
  const last = names.at(-1).toLowerCase();
  return !THING_TAIL.has(last) && !THING_TAIL_MORE.has(last) && !PLACE_TAIL.has(last) && !FAMOUS_EN.has(famousKey(names))
    && !FAMOUS_EN.has(famousKey(names.slice(0, 2)))
    && !names.slice(0, -1).some((word) => THING_HEAD.has(word.toLowerCase()) || PLACE_HEAD.has(word.toLowerCase()));
}

// A word folded for the fixed lists: lower case, without accents ("José" is "jose", "Bjørn" "bjorn").
function folded(word) {
  return String(word).normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
    .replace(/[øœæßłđıþð]/g, (c) => ({ ø: 'o', œ: 'oe', æ: 'ae', ß: 'ss', ł: 'l', đ: 'd', ı: 'i', þ: 'th', ð: 'd' })[c]);
}

// Whether a word is a given name on the fixed list (GIVEN), a name joined by a hyphen by its first
// part ("Jean-Luc").
function givenName(word) {
  const name = folded(word).replace(/['’]s$/, '');
  return GIVEN.has(name) || (name.includes('-') && (GIVEN.has(name) || GIVEN.has(name.split('-')[0])));
}

// The key of a name for FAMOUS_EN: its words folded, without periods or apostrophes, and a title in
// its short form ("Doctor Strange" is "dr strange", "Captain America" "capt america").
const FAMOUS_TITLES = { doctor: 'dr', professor: 'prof', captain: 'capt', mister: 'mr' };
function famousKey(words) {
  return words.map((word, index) => {
    const bare = folded(word).replace(/[.'’]/g, '');
    return index === 0 ? FAMOUS_TITLES[bare] ?? bare : bare;
  }).join(' ');
}

// Whether a word is a given name alone, after "all about" or "everything about" (a place, a
// language or a work as often is not: GIVEN_ALSO_THING).
function givenAlone(text) {
  const word = String(text).trim();
  return /^\S+$/u.test(word) && personWord(word) && givenName(word) && !GIVEN_ALSO_THING.has(folded(word));
}

// A word of a person's name: in title case, not a function word, a software, a stop word or a
// possessive ("Ocean's").
function personWord(word) {
  const bare = word.toLowerCase();
  return TITLE_CASE.test(word) && /\p{Ll}/u.test(word) && [...word].length >= 2 && !/'s$/i.test(word)
    && !NOT_NAME.has(bare) && !PLAIN_TECH.has(bare) && !PLAIN_STOP.has(bare);
}

// Whether words are a value: a number, a code, an email, a house number and
// street. A number alone has four digits or more; after a label ("the room
// number 718") three (`min`). Never a date, an IP address, a version, a
// round number or a port on a fixed list (PLAIN_NOT_VALUE, PLAIN_PORTS).
function plainNumber(text, min = 4) {
  if (PLAIN_EMAIL.test(text)) return true;
  if (PLAIN_NOT_VALUE.test(text)) return false;
  if (PLAIN_NUMBER.test(text) && text.length <= 24) {
    const digits = text.replace(/\D/g, '');
    return digits.length >= min && !PLAIN_YEAR.test(text) && !PLAIN_PORTS.has(text);
  }
  if (PLAIN_CODE.test(text)) return true;
  const street = /^(?<number>\d{1,5}[A-Za-z]?)\s+(?<name>.+)$/u.exec(text);
  return Boolean(street) && plainName(street.groups.name);
}

// Whether an English object is a plain one (see above), with "from your
// memory" (`memory`) allowing a lower-case name. Only a strong object
// (strongName, a value, a label) unless `loose`: with the memory named or a
// change told after it. After "everything about" or "all about" (`about`) a
// strong object or a given name alone (givenAlone). Without `more`, a strong
// object is a label or "the old …" only: a name, a given name alone, a name
// with a home or a group ("the Halberd Choir") and a value alone ("4417",
// "A100", "10 Downing Street", an email) are none.
function plainObject(text, memory, loose = memory, about = false, more = true) {
  const value = text.replace(PLAIN_TAIL, '').trim();
  const run = PLAIN_ABOUT_RUN.exec(value);
  const aboutRest = run ? value.slice(run[0].length) : '';
  if (run && /^\S.*$/u.test(aboutRest)) return plainObject(aboutRest, memory, loose, true, more);
  if (about && !loose) return plainObject(value, memory, false, false, more) || (more && givenAlone(value));
  const oldMatch = PLAIN_OLD.exec(value)?.groups;
  if (oldMatch !== undefined) {
    const { rest: old, place } = oldMatch;
    // "the former address on Elm Court": where it was, by name or number.
    if (place !== undefined && !(plainName(place) || plainNumber(place, 1))) return false;
    const words = old.toLowerCase().split(/\s+/);
    const last = words.at(-1);
    if (last === 'code') return words.length > 1 && CODE_KIND.has(words.at(-2));
    // "The old variable name", "the old port number": a name or a number of code or work.
    if (words.length > 1 && /^(?:name|names|number|numbers|address|id)$/.test(last) && words.slice(0, -1).some((word) => CODE_NOUN.has(word))) {
      return false;
    }
    return (loose ? PLAIN_NOUNS : OLD_STRONG).has(last) && !NOT_A_FACT.test(old);
  }
  const labelled = PLAIN_LABEL.exec(value)?.groups.rest;
  if (labelled !== undefined) {
    return (loose || more || !NAME_LABEL.test(value))
      && (plainName(labelled) || plainNumber(labelled, 3) || PLAIN_LABEL_CODE.test(labelled));
  }
  if (PLAIN_KIND_NOT.test(value)) return false;
  const kind = PLAIN_KIND_VALUE.exec(value)?.groups.rest;
  if (kind !== undefined && (plainNumber(kind, 3) || PLAIN_LABEL_CODE.test(kind))) return true;
  const thing = PLAIN_THE_NOUN.exec(value)?.groups;
  if (thing !== undefined && ((loose && PLAIN_NOUNS.has(thing.noun)) || ((loose || more) && (HOME_NOUNS.has(thing.noun) || GROUP_KIND.has(thing.noun))))
    && plainName(thing.name) && !NAME_TITLE.test(thing.name.split(/\s+/)[0])) return true;
  const named = PLAIN_THE.exec(value)?.groups.rest;
  if (named !== undefined) {
    return plainName(named) && !NAME_TITLE.test(named.split(/\s+/)[0])
      && (loose || (more && GROUP_KIND.has(named.split(/\s+/).at(-1).toLowerCase())));
  }
  if ((loose || more) && plainNumber(value)) return true;
  if (loose ? plainName(value) : more && strongName(value)) return true;
  if (!memory) return false;
  const words = value.split(/\s+/).filter(Boolean);
  return words.length >= 1 && words.length <= 2 && words.every((word) => /^\p{L}[\p{L}\p{M}'-]*$/u.test(word)
    && !PLAIN_STOP.has(word.toLowerCase()) && !PLAIN_TECH.has(word.toLowerCase()))
    && !/^(?:the|a|an|this|that|my|our|your)$/i.test(words[0]) && !NOT_A_FACT.test(value);
}

// Whether a clause after a plain object tells what changed.
function factAfter(part, zh) {
  const text = String(part ?? '').trim().replace(END_MARKS, '');
  if (!text) return true;
  if (zh) {
    if (ZH_FACT_ORDER.test(text) || ZH_INSTEAD.test(text) || !ZH_FACT_CHANGE.test(text)) return false;
    return text.includes('我') || ZH_FACT_THING.test(text) || ZH_FACT_VALUE.test(text) || [...ROLES_ZH, ...ZH_PEOPLE].some((role) => text.startsWith(role));
  }
  if (FACT_ORDER.test(text) || FACT_INTENT.test(text)) return false;
  return (FACT_SELF.test(text) && (FACT_CHANGE.test(text) || factNow(text))) || FACT_THING.test(text);
}

// Whether a clause tells a new value with "now" after its head (FACT_NOW_HEAD).
function factNow(text) {
  const head = FACT_NOW_HEAD.exec(text);
  return head !== null && /\bnow\b/i.test(text.slice(head.index + head[0].length));
}

// Whether a clause or a next sentence says a name or a value was the user's own (OWN_NO_LONGER …
// OWN_NOW_HEAD above; ZH_OWN_CHANGE in Chinese), and gives no instruction.
function ownChange(part) {
  const text = fold(String(part ?? '')).trim().replace(END_MARKS, '');
  if (!text) return false;
  if (/\p{Script=Han}/u.test(text)) return !ZH_FACT_ORDER.test(text) && !ZH_INSTEAD.test(text) && ZH_OWN_CHANGE.test(text);
  if (FACT_ORDER.test(text) || FACT_INTENT.test(text)) return false;
  const was = OWN_NO_LONGER.exec(text) ?? OWN_NOT.exec(text);
  const noun = was?.groups.noun.split(/\s+/).at(-1).toLowerCase();
  if (noun !== undefined && !OWN_NOT_NOUN.has(noun) && (PLAIN_NOUNS.has(noun) || LATER_ROLES.has(noun) || ROLES_EN.has(noun) || noun === 'code')) return true;
  const head = OWN_NOW_HEAD.exec(text);
  if (head === null) return false;
  // The thing is a person, a place or a value of the user's life, as above ("my door code", "my
  // dentist"); never a plan, a favourite or a character ("our destination", "my new villain").
  const thing = head.groups.thing.split(/\s+/).at(-1).toLowerCase();
  if (!(PLAIN_NOUNS.has(thing) || LATER_ROLES.has(thing) || ROLES_EN.has(thing) || thing === 'code')) return false;
  const value = text.slice(head.index + head[0].length);
  return (head.groups.new !== undefined || /\bnow\b/i.test(head[0] + value)) && VALUES.test(value);
}

// The plain request of an English object, else null. A clause after it that
// says it was the user's own (ownChange) lets a name or a value alone be the
// object (`loose`, as the memory named does); any other clause after it must
// tell what changed (factAfter). `about`: the object followed "all about"
// (plainObject). `more`: as plainObject.
function plainEnglish(target, memory, loose = false, about = false, more = true) {
  const [first, ...after] = target.split(CLAUSE).map((part) => part.trim());
  const object = first.replace(PLAIN_TAIL, '').trim();
  if (!object) return null;
  // A thing, then its name or number: "the old gym, Ironworks", "the old wifi password, hunter22".
  const named = after.length === 1 ? after[0].replace(END_MARKS, '') : '';
  if (named && /^the\s/i.test(object) && (plainName(named) || plainNumber(named) || PLAIN_APPOSITIVE.test(named))) {
    return plainObject(object, memory, true) ? { target: `${object}, ${named}`, back: false, inChat: false, plain: true, own: true } : null;
  }
  if (!after.every((part) => factAfter(part, false))) return null;
  const own = after.some((part) => ownChange(part));
  if (!plainObject(object, memory, memory || loose || own, about, more)) return null;
  return { target: object, back: false, inChat: false, plain: true, own: true };
}

// The plain Chinese object, cleaned, else null (see ZH_PLAIN_STOP above).
// Unless the memory is named (`strict` false) only a name or a value (plainZhCore).
// `strict` without `more`: a value after its kind or a label, or a plate
// (plainZhCore), and a name with a title only after a label of a person
// (陈老师这个人).
function plainZh(object, { strict = false, more = true } = {}) {
  let value = strip(String(object ?? ''), ZH_EDGES).replace(ZH_PLAIN_TAIL, '');
  // 关于…的一切, 所有关于…的事.
  value = strip(value.replace(/^(?:(?:所有|全部|一切)的?)?(?:关于|有关)/u, '').replace(ZH_PLAIN_WHOLE, ''), ZH_EDGES);
  if (!value || /[我你]/u.test(value)) return null;
  const called = ZH_CALLED.exec(value)?.groups.value;
  if (called !== undefined) return /^[\p{Script=Han}A-Za-z·]{1,10}$/u.test(called) && !ZH_PLAIN_STOP.has(called) && !/[我你]/u.test(called) ? value : null;
  const owned = ZH_OWNED_OLD.exec(value)?.groups;
  if (owned !== undefined) {
    const { owner, old: rest } = owned;
    const thing = /^[A-Za-z]+$/.test(owner) ? !PLAIN_TECH.has(owner.toLowerCase()) : !ZH_PLAIN_HEAD.test(owner) && !ZH_WORK.test(owner) && !ZH_PLAIN_STOP.has(owner);
    return thing && ZH_PLAIN_NOUNS.test(rest) ? value : null;
  }
  const old = ZH_OLD.exec(value)?.groups.rest;
  if (old !== undefined) {
    if (ZH_PLAIN_NOUNS.test(old) && !old.includes('的') && [...old].length <= 8) return value;
    const rest = old.replace(ZH_LABEL_HEAD, '');
    return rest !== old && plainZhCore(rest, { strict, labelled: true }) ? value : null;
  }
  let core = value.replace(ZH_LABEL_TAIL, '');
  const head = core.replace(ZH_LABEL_HEAD, '');
  if (head && head !== core) core = head;
  const kind = ZH_LABEL_TAIL.exec(value)?.[0] ?? '';
  // A label of a name (这个名字, 名字…), as NAME_LABEL: it needs more said.
  if (strict && !more && (/名字$/u.test(kind) || /^名字/u.test(value.replace(ZH_LABEL_TAIL, '')))) return null;
  // A label names what the word is: "tengyue那个邮箱" ("tengyue" in lower case).
  if (core !== value && /^[a-z0-9][a-z0-9._-]{1,30}$/.test(core)) return value;
  const entity = core !== value && (kind === '' || ZH_ENTITY_LABEL.test(kind));
  const titled = core.replace(ZH_TITLE, '');
  if (titled && titled !== core && (/^[A-Za-z][A-Za-z .'-]*$/.test(titled) || (/^\p{Script=Han}{1,3}$/u.test(titled) && !ZH_PLAIN_HEAD.test(titled)))) {
    if (strict && !more && !entity) return null;
    return /^[A-Za-z]/.test(titled) ? (plainName(titled) ? value : null) : value;
  }
  return plainZhCore(core, { strict: strict && !entity, labelled: core !== value, more }) ? value : null;
}

// Whether a Chinese object is a name or a value; after a label (`labelled`) a
// number of three digits too, and a year or a port. `strict`: only a person,
// a place or a firm, a Latin name or a value (ZH_PERSON, ZH_PLACE above);
// without `more`, only a value after its kind or a label (门禁码6628, 8826这个号码)
// or a plate (浙A7K3M2).
function plainZhCore(core, { strict = false, labelled = false, more = true } = {}) {
  const value = String(core ?? '').trim();
  if (!value) return false;
  if (/^[A-Za-z][A-Za-z .'&-]*$/.test(value)) return (!strict || more) && plainName(value);
  if (!labelled && (PLAIN_YEAR.test(value) || PLAIN_PORTS.has(value) || ZH_NOT_VALUE.test(value))) return false;
  if (ZH_CODE_VALUE.test(value) || ZH_PLATE.test(value)) return true;
  if (PLAIN_EMAIL.test(value) || ZH_PLAIN_VALUE.test(value)) return !strict || more || labelled;
  if (labelled && ZH_LABEL_NUMBER.test(value)) return true;
  if (!ZH_NAMEISH.test(value) || !/\p{Script=Han}/u.test(value) || [...value].length < 2 || value.includes('的') || ZH_PLAIN_ASKS.test(value)) return false;
  if (ZH_PLAIN_STOP.has(value) || ZH_PLAIN_HEAD.test(value) || ZH_WORK.test(value) || ZH_NOT_A_FACT.test(value)) return false;
  // A role (老师, 阿姨) is no name, and a word of two characters with 小, 老 or 阿
  // is one only as zhName() reads it (小李, 阿杰; not 小时, 老歌, 阿里).
  if (ROLES_ZH.includes(value) || ZH_PEOPLE.includes(value) || ([...value].length === 2 && /^[小老阿]/u.test(value))) return false;
  if (/[A-Za-z]{2,}/.test(value) && PLAIN_TECH.has(value.replace(/[^A-Za-z]/g, '').toLowerCase())) return false;
  if (ZH_ABSTRACT_TAIL.test(value)) return false;
  if (zhPlace(value, strict)) return !strict || more || (labelled && /\d/u.test(value));
  if (strict) return more && zhPerson(value);
  return !ZH_VERB_HEAD.test(value) && !ZH_CLAUSE_CHARS.test(value);
}

// Whether Chinese words are a person's name (ZH_PERSON): never a famous one, nor a word that ends
// as a place, a building or a food does (ZH_FAMOUS, ZH_NOT_PERSON_END).
function zhPerson(value) {
  const given = ZH_PERSON.exec(value)?.groups.given;
  return given !== undefined && !ZH_GIVEN_NOT.test(given) && !ZH_SURNAME_WORDS.has(value)
    && !ZH_SURNAME_WORDS.has([...value].slice(0, 2).join('')) && !ZH_FAMOUS.has(value) && !ZH_NOT_PERSON_END.test(value);
}

// Whether Chinese words name a place or a firm (ZH_PLACE), not a deed (去医院). A kind of one
// character names a landmark or a street as often (黄鹤楼, 南京路): `strict`, it needs a number
// (梧桐路18号, 3号楼).
function zhPlace(value, strict = false) {
  const found = ZH_PLACE.exec(value)?.groups;
  if (found === undefined) return false;
  const { prefix, kind } = found;
  if ([...kind].length === 1 && ([...prefix].length < 2 || (strict && !/\d/u.test(prefix)))) return false;
  if (ZH_GROUP.test(kind) && ([...prefix].length < 2 || ZH_GROUP_GENERIC.test(prefix))) return false;
  if (ZH_PLAIN_HEAD.test(prefix) || ZH_PLAIN_STOP.has(prefix) || ZH_CLAUSE_CHARS.test(prefix) || ZH_MOTION_HEAD.test(prefix)) return false;
  return !ZH_VERB_HEAD.test(prefix) || [...prefix].length >= 2;
}

// The plain request of a Chinese object, its clauses after the first one
// telling what changed, else null. A clause that says it was the user's own
// (ownChange) lets a name or a value be the object (`more`: 把孟繁星忘了吧，我现在的律师是蔡思远,
// 忘掉8826，我的门禁码现在是9931); one in the third person (他已经搬走了) does not.
function plainChinese(target, rest, { strict = false, more = true } = {}) {
  const [first, ...after] = target.split(/[，,；;]/u);
  const own = [...after, rest ?? ''].some((part) => ownChange(part));
  const value = plainZh(first, { strict, more: more || own });
  if (!value || !after.every((part) => factAfter(part, true)) || (rest !== undefined && !factAfter(rest, true))) return null;
  return { target: value, back: false, inChat: false, plain: true, own: true };
}

// Whether the sentence after a plain request leaves it one (factAfter).
function plainNextOk(next) {
  const text = withoutEnumerator(String(next ?? '')).trim();
  if (!text || COURTESY.test(text)) return true;
  const zh = /\p{Script=Han}/u.test(text);
  return factAfter(text, zh) || Boolean(english(text) ?? chinese(text));
}

// Whether the next sentence says a name or a value was the user's own ("She's not my neighbour
// anymore."; ownChange), never thanks alone nor a change told in the third person ("He moved.").
function changeNext(next) {
  const text = withoutEnumerator(String(next ?? '')).trim().replace(END_MARKS, '');
  return /[\p{L}\p{N}]/u.test(text) && !COURTESY.test(text) && ownChange(text);
}

// A name or a value before 你忘掉 (ZH_TOPIC: "唐一帆这个人你忘掉吧"), else null.
// `more`: as plainZh; a label before 你 (这个人) lets a name be the object.
function zhTopic(text, { more = true } = {}) {
  const found = ZH_TOPIC.exec(String(text ?? '').trim())?.groups;
  const value = found === undefined ? null : plainZh(found.object, { strict: true, more: more || (found.label !== undefined && found.label !== '这个名字') });
  return value ? { target: value, back: false, inChat: false, plain: true, own: true } : null;
}

// A plain request in the last clause of a sentence, after a clause in the
// first person that tells a change (laterRequest above), else null: a strong
// object or a request about the user's own. With `prior` the change is told in
// the sentence before ("I moved. Forget my old address."), or in one of the
// last sentences of the previous message. A name or a value alone is no request
// here, whatever the change names ("I broke up with Jonah. Forget Jonah.").
function laterRequest(piece, prior) {
  const text = String(piece ?? '');
  const quoted = (words) => /["“”‘’`「」『』]/u.test(words) || /'\S/.test(words.replace(/\b\w+'(?:s|t|m|re|ve|ll|d)\b/gi, ''));
  if (quoted(text)) return null;
  const zh = /\p{Script=Han}/u.test(text);
  let last = text;
  let earlier = String(prior ?? '').trim().replace(/(?<![.!?;。！？；])[.!?;。！？；]+$/u, '');
  if (prior === undefined) {
    // The clauses, without the spaces next to their commas (each space is read once).
    const parts = zh ? text.split(/[，,；;]/u) : text.split(/[,;]/u).map((part, at, all) => {
      const start = at > 0 ? part.trimStart() : part;
      return at < all.length - 1 ? start.trimEnd() : start;
    });
    if (parts.length < 2) return null;
    last = parts.at(-1);
    earlier = parts.slice(0, -1).join(' ');
  } else if (!earlier || quoted(earlier) || /\p{Script=Han}/u.test(earlier) !== zh) {
    return null;
  }
  const role = zh ? undefined : LATER_NEW.exec(earlier)?.groups.role.split(' ').at(-1).toLowerCase();
  const renamed = role !== undefined && (LATER_ROLES.has(role) || ROLES_EN.has(role));
  if (!(renamed || (LATER_SELF.test(earlier) && LATER_CHANGE.test(earlier))) || LATER_SPEECH.test(earlier) || FACT_INTENT.test(earlier)) return null;
  // A strong object needs nothing more ("I moved, so forget the door code 1745"), nor does a
  // request about the user's own ("I moved, so forget my old address", 我搬家了，忘掉我的旧地址).
  const strong = zh ? chinese(last, { more: false }) : english(last, { more: false });
  if (strong && !strong.back && strong.target) return strong.plain ? strong : { ...strong, own: true };
  return null;
}

const fold = (text) => text.replace(/[’ʼ]/g, "'");

// A list marker before a request ("③ Please forget …", "1) …", "1）…",
// "1．…", "Q1) …", "a)Please …", "a. …", "iv) …", "• …", "（一）请忘掉…",
// "一、…", "一）…", "第一，…"): enclosed or circled numbers; digits (after at
// most two letters) with "." or ")"; a letter or a roman numeral with ")",
// or with "." and a space; any of these in brackets; a bullet; a Chinese
// ordinal; then spaces and punctuation. Brackets and stops may be full width.
// A number that is part of what is said ("2 cats …", "1.5 …") has no "." or
// ")" after it and stays, and so does a word made of roman letters that is
// not a numeral from i to xxxix in one case ("Mix) …").
const ENCLOSED = '\u2460-\u24ff\u2776-\u2793\u3251-\u325f\u32b1-\u32bf';
const ZH_NUMBER = '一二三四五六七八九十百零〇两';
const ROMAN = '(?=[ivx])x{0,3}(?:ix|iv|v?i{0,3})|(?=[IVX])X{0,3}(?:IX|IV|V?I{0,3})';
const ENUMERATOR = new RegExp(String.raw`^\s*(?:[${ENCLOSED}]`
  + String.raw`|[(（](?:\d{1,3}|[A-Za-z]|${ROMAN}|[${ZH_NUMBER}]{1,4})[)）]`
  + String.raw`|(?:[A-Za-z]|${ROMAN})(?:[)）]|[.．](?=\s))`
  + String.raw`|[A-Za-z]{0,2}\d{1,3}[.)、．）](?!\d)`
  + String.raw`|[${ZH_NUMBER}]{1,4}[、.．)）]`
  + String.raw`|第[${ZH_NUMBER}\d]{1,4}(?:[条点项个步])?`
  + String.raw`|[•·◦▪‣●○■□\-*–—])[\s\p{P}]*`, 'u');

/** A sentence without a list marker at its start (ENUMERATOR). */
export function withoutEnumerator(sentence) {
  const text = String(sentence ?? '');
  const match = ENUMERATOR.exec(text);
  return match && match[0].length < text.length ? text.slice(match[0].length) : text;
}

function strip(text, chars) {
  let start = 0;
  let end = text.length;
  while (start < end && chars.includes(text[start])) start += 1;
  while (end > start && chars.includes(text[end - 1])) end -= 1;
  return text.slice(start, end);
}

function bounded(text) {
  const t = String(text).split(/\s+/).filter(Boolean).join(' ');
  if (t.length <= MAX_FORGET_STATEMENT_CHARS) return t;
  const cut = t.slice(0, MAX_FORGET_STATEMENT_CHARS);
  return cut.includes(' ') ? cut.slice(0, cut.lastIndexOf(' ')) : cut;
}

// The kind of a text (KINDS, ZH_KINDS): the index of the first group it
// names, else -1.
function kindOf(text, zh) {
  if (zh) return ZH_KINDS.findIndex((words) => words.some((word) => text.includes(word)));
  const have = terms(text);
  return KINDS.findIndex((words) => words.some((word) => have.has(word)));
}

// Whether a clause after a request clearly replaces what it forgets (OLD_NP
// … RENAMED, ZH_NEW_SAME … ZH_RENAMED above), in English or (zh) Chinese.
function replaces(kept, rest, zh) {
  if (zh) {
    if (ZH_BOUNDARY.test(rest) || ZH_CONTINUES.test(rest)) return false;
    const noun = ZH_NEW_SAME.exec(rest)?.groups.noun;
    const same = noun !== undefined && ZH_VALUE.test(noun) && (covered(terms(noun), terms(kept)) > 0 || (kindOf(noun, true) >= 0 && kindOf(noun, true) === kindOf(kept, true)));
    return same
      || ((ZH_ADDRESS_NP.test(kept) || ZH_LIVED.test(kept)) && ZH_MOVED_TO.test(rest))
      || (ZH_NAME_WORD.test(kept) && ZH_RENAMED.test(rest));
  }
  if (BOUNDARY.test(rest)) return false;
  const valued = (pattern) => {
    const match = pattern.exec(rest);
    return match !== null && VALUES.test(match.groups.value) && !VALUE_NEGATED.test(match.groups.value) ? match : null;
  };
  const noun = (valued(NEW_SAME) ?? valued(SAME_NOW))?.groups.noun;
  const one = /^one$/i.test(noun ?? '');
  const value = one ? OLD_NP.test(kept) && VALUE_NOUN.test(kept) : VALUE_NOUN.test(noun ?? '');
  const same = noun !== undefined && value && (one || covered(terms(noun), terms(kept)) > 0
    || (kindOf(noun, false) >= 0 && kindOf(noun, false) === kindOf(kept, false)));
  return same
    || (OLD_NP.test(kept) && VALUE_NOUN.test(kept) && valued(IT_NOW) !== null)
    || ((ADDRESS_NP.test(kept) || LIVED.test(kept)) && valued(MOVED_TO) !== null)
    || (NAME_WORD.test(kept) && (valued(RENAMED_NOW) ?? valued(RENAMED_NEW)) !== null);
}

// What a request asks to forget, without a clear replacement in a later
// clause of its own (replaces()): the words before the first such clause,
// else all of them.
function beforeNewFact(target, zh) {
  if ((zh ? ZH_SUBORDINATE : SUBORDINATE).test(target)) return target;
  // A sentence in capitals tells no value from a word: never cut.
  if (/\p{Lu}/u.test(target) && !/\p{Ll}/u.test(target)) return target;
  for (const boundary of target.matchAll(zh ? ZH_CLAUSES : CLAUSES)) {
    const kept = target.slice(0, boundary.index).trim();
    if (kept && replaces(kept, target.slice(boundary.index + boundary[0].length), zh)) return kept;
  }
  return target;
}

// Whether the owner of a name or detail without "my" (NAMED) is a person or
// an animal.
function namedOwner(clause) {
  const match = NAMED.exec(clause.trim());
  if (!match) return false;
  const { det, owner } = match.groups;
  const lower = owner.toLowerCase();
  if (NOT_OWNER.has(lower) || TECH.has(lower) || /^\p{Lu}{2,}$/u.test(owner)) return false;
  if (ROLES_EN.has(lower) || PEOPLE_EN.has(lower)) return true;
  return !det || LATIN_NAME.test(owner);
}

// Whether a Chinese owner (ZH_NAMED) or a bare word is a person or an animal.
function zhName(word) {
  return ZH_NAME.test(word) && !ZH_A_WORDS.has(word);
}

// Whether what a request forgets is about the user or someone of theirs:
// I, me, my (SPEAKER) or 我; a name or detail without "my" (namedOwner,
// zhOwner, zhName); "we" or "our" with a fact (PLURAL).
function personal(text) {
  const value = String(text).trim();
  const named = ZH_NAMED.exec(value.replace(ZH_PARTICLES, ''))?.groups.owner;
  return SPEAKER.test(value) || value.includes('我') || namedOwner(value) || zhName(value.replace(ZH_PARTICLES, ''))
    || (named !== undefined && zhOwner(named))
    || (PLURAL.test(value) && !VAGUE.test(value) && terms(value).size >= PLURAL_MIN_TERMS);
}

function zhOwner(owner) {
  return ZH_PRONOUN.test(owner) || zhName(owner) || (LATIN_NAME.test(owner) && !TECH.has(owner.toLowerCase()))
    || [...ROLES_ZH, ...ZH_PEOPLE].some((role) => owner.endsWith(role));
}

function objectOf(raw) {
  let value = raw.trim().replace(TRAILING, '');
  value = value.replace(TRAILING_MEMORY, '').replace(TRAILING, '').trim().replace(KNOWN, '');
  return value.replace(SUBJECT_THAT, '').trim();
}

// The object of an English request sentence, whether it refers back and
// whether the service's in-chat check reads it the same way, else null.
// `loose`: a single name in title case may be the object (plainEnglish).
// `more`: a name or a value alone may be the object (plainObject); "delete
// everything you know about" names the memory, so one may follow it always.
function english(sentence, { loose = false, more = true } = {}) {
  const text = fold(sentence).trim();
  // The memory named first (LEAD_MEMORY), before a request about the user's own: only the
  // plugin reads it so.
  const lead = LEAD_MEMORY.exec(text);
  if (lead) {
    const rest = text.slice(lead[0].length).replace(/(?<![\s.!。！])[\s.!。！]+$/u, '');
    const found = SPEAKER.test(rest) ? english(`${rest} from your memory`, { loose }) : null;
    return found && !found.back ? { ...found, inChat: false } : null;
  }
  const namesMemory = NAMES_MEMORY.test(text);
  let verb;
  let match = FORGET.exec(text);
  if (match) verb = 'forget';
  else if ((match = REMEMBER.exec(text))) verb = 'remember';
  else if ((match = RECORD.exec(text))) verb = 'record';
  else if ((match = DELETE_KNOWN.exec(text))) verb = 'known';
  else if ((match = WANT_NOT.exec(text))) verb = 'want';
  else return null;
  const politeText = (match.groups.polite ?? '').trim().toLowerCase();
  if (text.endsWith('?') && !/^(can|could|would)/.test(politeText)) return null;
  const polite = politeText.length > 0;
  // A quote before the verb ("\"Forget Me Not\" is my favorite song") quotes words.
  if (/^[^\p{L}\p{N}]*["“”'‘’`]/u.test(text)) return null;
  // "Forget about …" asks only when polite or naming the memory; a plain
  // name or value also with "all about" or a closing please ("forget about
  // Ravensworth, please", "Forget all about Lucan."). "All about" asks as
  // "everything about" does: a single name may be its object.
  let plainOnly = false;
  const aboutAll = verb === 'forget' && /\ball about$/i.test(match.groups.verb);
  if (verb === 'forget' && match.groups.verb.toLowerCase().endsWith('about') && !(polite || namesMemory)) {
    if (!(/\ball about$/i.test(match.groups.verb) || CLOSING.test(text))) return null;
    plainOnly = true;
  }
  const verbText = match.groups.verb;
  const takesMore = more || verb === 'known';
  // Forms the service's in-chat check does not read: "don't ever remember",
  // "could you please not remember", "I don't want you to remember …".
  const serviceForm = verb !== 'want' && verb !== 'known' && !/\bever\b|^not\b/i.test(verbText);
  // "Can you not remember my name? I told you twice." is a complaint: only
  // "… please not remember …" asks.
  if (verb === 'remember' && /^not\b/i.test(verbText) && !/\bplease\b/.test(politeText)) return null;
  const object = match.groups.object ?? '';
  let target = objectOf(object);
  if ((verb === 'remember' || verb === 'want') && !ASKS_THAT.test(object.trim()) && (WANT_REFUSED.test(object) || REMEMBER_ALL.test(object.trim()))) return null;
  if (verb === 'want' && !(WANT_OBJECT.test(object.trim()) && !WANT_THING.test(target) && target.split(CLAUSE).length === 1)) return null;
  // A bare "don't remember" or "never remember" may be the user's own "(I)
  // don't remember …": it asks only when polite, naming the memory, or
  // marked as a request (ASKS_THAT … RECALL).
  if (verb === 'remember' && /^(?:do not|don't|dont|never)\b/i.test(verbText) && !(polite || namesMemory)) {
    const back = SAID_BACK.test(target) || REFERENCE.test(target);
    const shouted = !/\p{Ll}/u.test(text);
    const marked = /^never\b/i.test(verbText)
      ? PLEASE.test(text)
      : (!back && ASKS_THAT.test(object.trim())) || (!shouted && (/^do not\b/i.test(verbText) || EMPHASIS.test(verbText))) || CLOSING.test(text);
    if (!marked || RECALL.test(object)) return null;
  }
  // A clause that starts over (RESET): see above.
  let closed = false;
  for (const boundary of target.matchAll(CLAUSES)) {
    const rest = target.slice(boundary.index + boundary[0].length);
    if (!RESET.test(rest)) continue;
    const before = target.slice(0, boundary.index).trim();
    if (NEVERMIND.test(rest) || !personal(before) || SAID_BACK.test(before) || REFERENCE.test(before) || RETRACTION.test(before)) return null;
    if (!RESET_GOES_ON.test(rest.slice(RESET.exec(rest)[0].length))) {
      target = before;
      closed = true;
    }
    break;
  }
  const head = SAID_HEAD.exec(target);
  if (head && !SPEAKER.test(target.slice(head[0].length)) && CONVERSING.test(target)) {
    // "everything you know about Halvorsen" names someone (plainEnglish).
    return PLAIN_ABOUT.test(target) ? plainEnglish(target, namesMemory, loose, aboutAll, takesMore) : null;
  }
  if (RETRACTION.test(target)) {
    // "Forget that I asked you for X" names X; "forget (what) I asked",
    // "forget that I asked, just answer" and a change of instructions
    // ("forget that I asked you to use tabs; use spaces") do not.
    const [asked, ...after] = target.split(CLAUSE).map((part) => part.trim());
    const rest = ASKED.exec(asked)?.groups.rest ?? '';
    if (/^what\b/i.test(asked) || terms(rest).size < ASKED_MIN_TERMS) return null;
    if (after.some((part) => INSTEAD.test(part))) return null;
    if (ASKED_TO.test(rest) && !((polite || namesMemory) && SPEAKER.test(rest))) return null;
    return { target: asked, back: false, inChat: false };
  }
  if (SAID_BACK.test(target)) return { target: '', back: true, inChat: false };
  if (verb === 'forget' && !namesMemory && DISMISSAL.test(target)) return null;
  if (REFERENCE.test(target)) return { target: '', back: true, inChat: serviceForm && SERVICE_REFERENCE.test(target) };
  if (NOT_A_FACT.test(target) || SAID_WHOLE.test(target) || DISPUTE.test(target)) return null;
  const [clause, ...after] = target.split(CLAUSE);
  if (after.some((part) => REPLACED.test(part)) || USE_INSTEAD.test(target)) return null;
  const own = namesMemory || SPEAKER.test(clause) || TOLD.test(clause);
  const plural = PLURAL.test(clause) && !VAGUE.test(clause) && terms(clause).size >= PLURAL_MIN_TERMS;
  // A name or a value without "my" (plainEnglish above).
  if (plainOnly || target.split(/\s+/).filter(Boolean).length < 2 || !(own || plural || namedOwner(clause))) {
    return plainEnglish(target, namesMemory, loose, aboutAll, takesMore);
  }
  // "Delete everything you know about …" names a fact of the user's only in what it is about, before
  // "and" or "then": words of the user's after them give an instruction ("Delete everything you
  // know about Roman emperors and quiz me.").
  if (verb === 'known' && !SPEAKER.test(clause.split(/\s(?:and|then)\s/i)[0])) return null;
  const kept = beforeNewFact(target, false);
  return { target: kept, back: false, inChat: serviceForm && own && kept === target && !closed };
}

// The object of a Chinese request sentence, else null (as english()). The
// service reads the plain forms, not 把…忘掉, a bare 不要记 or a reference back.
// `more`: as plainZh; without it 关于…的一切 takes a label only.
function chinese(sentence, { loose = false, more = true } = {}) {
  // "从你的记忆里删掉…", "把…从你的记忆里删除", "删掉你记住的…": the memory is named.
  const keptBy = ZH_DELETE_KEPT.exec(sentence.trim());
  const memory = ZH_IN_MEMORY.test(sentence) || keptBy !== null;
  const text = keptBy ? `删掉${keptBy.groups.object.replace(ZH_KEPT_HEAD, '')}` : sentence.trim().replace(ZH_IN_MEMORY, '');
  const plain = ZH.exec(text);
  if (ZH_YOU_FORGOT.test(text)) return null;
  const direct = memory ? ZH_DELETE.exec(text) : null;
  const ba = plain ? null : ZH_BA.exec(text);
  const le = plain || ba ? null : ZH_LE.exec(text) ?? ZH_LE_POLITE.exec(text);
  const match = plain ?? ba ?? le ?? direct;
  // A bare 忘记 or 忘了 also tells what the user forgot (plainZh).
  const weak = !memory && (Boolean(le) || plain?.groups.verb === '忘记');
  if (!match) return null;
  let object = match.groups.object ?? match.groups.deleted ?? '';
  // 删掉, 删除, 清除: only a memory ("把你记住的我的地址删掉"), never work.
  const deletes = match.groups.deleted !== undefined || match === direct || (match !== plain && /^[删清]/u.test(match.groups.verb ?? ''));
  // Without the memory named (从记忆里, 删除…的记忆, 不要记住) or 关于…的一切, 忘掉,
  // 忘记 and 忘了 also tell of a mood or a deed (忘掉孤独吧): only a name or a value (plainZh).
  const about = /^(?:关于|有关)\S*的(?:一切|所有事情?|所有信息|全部)$/u.test(strip(object, ZH_EDGES).replace(ZH_PLAIN_TAIL, ''));
  const strict = !loose && !(about && more) && !memory && !deletes && !/^(?:不要|别|不用)/u.test(match.groups.verb ?? '');
  if (deletes && match.groups.deleted === undefined && !memory) {
    object = strip(object, ZH_EDGES);
    if (!(ZH_MEMORY_HEAD.test(object) || ZH_MEMORY_TAIL.test(object))) return null;
    object = object.replace(ZH_MEMORY_HEAD, '').replace(ZH_MEMORY_TAIL, '');
  }
  if (deletes && ZH_WORK.test(object)) return null;
  // "忘记了我的生日": "(I) forgot my birthday".
  if (plain && /^(?:忘记|忘掉)$/u.test(plain.groups.verb ?? '') && /^了/u.test(object)) return null;
  let target = strip(object, ZH_EDGES);
  target = strip(target.replace(/^(?:关于|有关)/, ''), ZH_EDGES);
  // 把…忘掉 followed by a clause: only a clear replacement ("把我的旧地址忘掉，现在我住在杭州").
  if (match.groups.rest !== undefined && !replaces(target, match.groups.rest, true)) {
    // A plain name or value, and what changed: "把孟繁星忘了吧，我现在的律师是蔡思远".
    return target.includes('我') ? null : plainChinese(target, match.groups.rest, { strict, more });
  }
  // "忘记我的密码了": "(I) forgot my password"; "你忘记我的生日了吗", "你忘记我的生日了吧".
  if (plain && ZH_FORGOT.test(plain.groups.verb ?? '') && ZH_FORGOT_NP.test(target) && !ZH_POLITE.test(text)) return null;
  if (ZH_YOU_ASKED.test(text) && (ZH_ASKED_END.test(text) || (ZH_GUESS_END.test(text) && ZH_FORGOT_NP.test(target)))) return null;
  if (ZH_DISPUTE.test(target.replace(ZH_PARTICLES, ''))) return null;
  if (ZH_REFERENCE.test(target)) return { target: '', back: true, inChat: false };
  if (ZH_ASKED_BARE.test(target)) return null;
  let closed = false;
  for (const boundary of target.matchAll(ZH_CLAUSES)) {
    const rest = target.slice(boundary.index + boundary[0].length);
    if (!ZH_RESET.test(rest)) continue;
    const before = target.slice(0, boundary.index).trim();
    if (ZH_NEVERMIND.test(rest) || !personal(before) || ZH_REFERENCE.test(before)) return null;
    if (!ZH_RESET_GOES_ON.test(rest.slice(ZH_RESET.exec(rest)[0].length))) {
      target = before;
      closed = true;
    }
    break;
  }
  if (ZH_NOT_A_FACT.test(target)) return null;
  if (target.split(/[，,；;]/).slice(1).some((part) => ZH_INSTEAD.test(part))) return null;
  if (ZH_SAID_RESET.test(target.replace(ZH_PARTICLES, ''))) return null;
  // A name or a value without 我 in the first clause (plainChinese above).
  const first = target.split(/[，,；;]/u)[0];
  if (!first.includes('我') && !zhNamed(target)) {
    // "忘记吃药了", "忘记交房租了": "(I) forgot to …".
    if (weak && ZH_FORGOT_END.test(text)) return null;
    const found = plainChinese(target, undefined, { strict, more });
    if (found) return found;
    // A word without 我 there is the object, not a clause about the user (忘掉北京吧，我们去三亚 asks
    // nothing). After a clause in the first person that tells the user left it, or a change of a
    // name or a value, the sentence is read as any other, with all its words (忘掉宁波，我不住那儿了).
    const changes = target.split(/[，,；;]/u).slice(1).filter((part) => part.includes('我') && factAfter(part, true));
    const told = changes.some((part) => ZH_LEFT_PLACE.test(part)) || (changes.length > 0 && plainZh(first, { strict, more: true }) !== null);
    if (plainZh(first) && !told) return null;
  }
  if (target.includes('我') && [...target].length >= 3) {
    const kept = beforeNewFact(target, true);
    return { target: kept, back: false, inChat: Boolean(plain) && kept === target && !closed && !/(?:不要|别|不用)(?:再)?记$/.test(plain.groups.verb ?? '') };
  }
  // Another person, by name: "小李的名字", "阿杰" (a particle such as 吧 left out).
  return zhNamed(target) ? { target: target.replace(ZH_PARTICLES, ''), back: false, inChat: false } : null;
}

function zhNamed(target) {
  const named = target.replace(ZH_PARTICLES, '');
  const owner = ZH_NAMED.exec(named)?.groups.owner;
  return (owner !== undefined && zhOwner(owner)) || zhName(named);
}

/**
 * Find the forget requests of one user message.
 * @param {string} text - the user message.
 * @param {{previous?: string}} options - the previous user message, for a
 *   request that refers back to "what I said".
 * @returns {string[]} the statements to forget, in the user's words (at most
 *   four, each at most 1000 characters); empty when the message asks nothing.
 */
export function detectForget(text, options) {
  return detectForgetRequests(text, options).map((request) => request.statement);
}

/**
 * Find the forget requests of one user message, as detectForget, each with
 * whether the service's in-chat check reads it too (`inChat`): then the
 * service forgets it again from every batch stored before the request's own
 * turn, and a forget need not wait long for those batches. A request the
 * check does not read, after something its own message says
 * ("1. My locker code is HERON. 2) Please forget my locker code."), has
 * `ownTurn`: what the message says before it is stored with the message's
 * own batch, after the forget ran, so the forget runs again after that batch.
 * What the message says after the request is not forgotten when it says
 * nothing before.
 * @returns {{statement: string, inChat: boolean, ownTurn: boolean}[]}
 */
export function detectForgetRequests(text, { previous = '' } = {}) {
  const content = String(text ?? '');
  if (!content.trim() || isCommand(content)) return [];
  const found = [];
  let before = '';
  const pieces = sentences(content);
  for (const [index, piece] of pieces.entries()) {
    // A name or a value alone is no request: "Forget Dr. Mario.", "Forget A100." or 忘掉陆家嘴
    // drop a game, a product or a place from the talk as often. It is one with the memory named, a
    // clause after it that says it was the user's own (below), never after words before it that
    // only say the user left it.
    let hit = english(piece, { more: false }) ?? chinese(piece, { more: false });
    // After a list marker ("③ Please forget …"), a time frame ("From now
    // on, …", "以后…"), 你能不能 or a lead-in ("Quick one:", 另外); in the
    // last clause after the value is named (laterRequest). The service's
    // in-chat check does not read such a request, so it is the plugin's alone.
    if (!hit) {
      const later = withoutEnumerator(piece).replace(PLAIN_OPENER, '').replace(LATER, '');
      const keyi = ZH_ASK_KEYI.exec(later);
      const want = ZH_WANT_YOU.exec(later);
      const wantNot = ZH_WANT_NOT.exec(later);
      // "我想让你忘了顾言" asks as "请忘了顾言" does, "我不想让你记住…" as "请不要记住…".
      const body = keyi && ZH_MA_END.test(later) ? later.slice(keyi[0].length).replace(ZH_MA_END, '')
        : want ? `请${later.slice(want[0].length)}` : wantNot ? `请不要${later.slice(wantNot[0].length)}`
          : later.replace(ZH_ASK, '');
      const listed = (body !== piece ? english(body, { more: false }) ?? chinese(body, { more: false }) : null) ?? laterRequest(piece)
        ?? zhTopic(later, { more: false });
      if (listed) hit = { ...listed, inChat: false };
    }
    // A name or a value alone before a sentence that says it was the user's
    // own ("Please forget Elspeth. She's not my neighbour anymore.": ownChange,
    // plainEnglish's `loose`).
    if (!hit && changeNext(pieces[index + 1])) {
      const found = english(withoutEnumerator(piece).replace(PLAIN_OPENER, '').replace(LATER, ''), { loose: true });
      if (found?.plain) hit = { ...found, inChat: false };
    }
    // After a sentence in the first person that tells a change, a strong object or a request
    // about the user's own ("I moved. Forget my old address."), as within one sentence.
    if (!hit && index > 0) {
      const found = laterRequest(withoutEnumerator(piece).replace(PLAIN_OPENER, '').trim(), pieces[index - 1]);
      if (found) hit = { ...found, inChat: false };
    }
    // A request that opens the message, after one of the last sentences of the user's previous
    // message ("I moved." then "Forget my old address."), as after a sentence before it in the
    // same message.
    if (!hit && index === 0 && String(previous ?? '').trim()) {
      const request = withoutEnumerator(piece).replace(PLAIN_OPENER, '').trim();
      for (const told of sentences(String(previous)).slice(-3).reverse()) {
        const found = laterRequest(request, told);
        if (found) {
          hit = { ...found, inChat: false };
          break;
        }
      }
    }
    // A quoted line ("> Forget Greta Olsen.") quotes words: it makes no plain request.
    if (hit?.plain && /^\s*>/.test(piece)) hit = null;
    // A plain request stays one only before a sentence that tells what
    // changed, thanks, or asks again (plainNextOk).
    if (hit?.plain && !plainNextOk(pieces[index + 1])) hit = null;
    const next = withoutEnumerator(pieces[index + 1] ?? '');
    if (hit && !hit.back && (NEXT_INSTEAD.test(next) || ZH_INSTEAD.test(next))) hit = null;
    if (hit && (RESET.test(next) || ZH_RESET.test(next))) {
      if (hit.back || !personal(hit.target) || NEVERMIND.test(next) || ZH_NEVERMIND.test(next)) hit = null;
    }
    let statement = null;
    // A reference back to the previous message names a turn the service's
    // check of this message does not hold.
    let inChat = Boolean(hit?.inChat);
    if (hit?.back) {
      statement = before.trim() || null;
      if (!statement) {
        statement = String(previous ?? '').trim() || null;
        inChat = false;
      }
    } else if (hit) {
      statement = hit.target;
    }
    if (statement) {
      const value = bounded(statement);
      const ownTurn = !inChat && (before.trim().length > 0 || Boolean(hit?.own));
      const known = found.find((request) => request.statement === value);
      if (known) {
        known.inChat ||= inChat;
        known.ownTurn = !known.inChat && (known.ownTurn || ownTurn);
      } else if (value && found.length < MAX_FORGETS) found.push({ statement: value, inChat, ownTurn });
    }
    // What a later "forget what I just said" refers to: the sentences that
    // say something, not a request or a filler such as "Ignore that;".
    if (!hit && contentful(piece)) before += piece;
  }
  return found;
}

// Words that carry no fact of their own in a sentence before a request.
const FILLER = new Set(('ignore never mind nevermind wait sorry oops actually scratch cancel undo hmm um uh ok okay yes yeah yep nope '
  + 'right fine well hey oh so now then instead').split(' '));
const ZH_FILLER = /算了|不对|等等|等一下|没事|好吧|对不起|抱歉|不好意思|嗯|哦|噢|啊|呃/gu;

function contentful(piece) {
  for (const term of terms(String(piece).replace(ZH_FILLER, ''))) if (!FILLER.has(term)) return true;
  return false;
}

/** True when the message asks to forget something. */
export function isForgetRequest(text, options) {
  return detectForget(text, options).length > 0;
}

// --------------------------------------------------------------- the flow

/** The deterministic request id of one forget. */
// ------------------------------------------- forgets to apply again
// What the user asked to forget, statements only (redacted of secrets, but
// in the user's words), in ~/.quotemem/forgotten/<owner>.json (0600 in a
// 0700 folder, one file per user and service): a forget a hook ran, and one
// the model ran through the MCP tools, which run in another process. A
// batch queued later that holds the user's words from before a forget gets
// that forget again, right behind it (HookMemory.enqueue), so words said
// before a forget and saved after it get that forget too: a turn read late from a
// transcript, or a turn of this run that Cursor's CLI saves only when the run
// ends. Kept as long as a turn said before it can still wait unsaved in a
// session file: a week (SESSION_KEEP_MS); a session file older than that is
// closed and its turns queued.
export const FORGOTTEN_KEEP_MS = SESSION_KEEP_MS;
const MAX_FORGOTTEN = 200;

function homeOf(env) {
  return homeDir(env ?? {});
}

/**
 * The files of an owner's forgets to apply again: in QUOTEMEM_STATE_DIR when
 * the environment sets it, and in ~/.quotemem. A forget is kept in each, and
 * read from each: an MCP server given QUOTEMEM_STATE_DIR in its own config
 * and hooks without it (or the other way round) still share
 * ~/.quotemem/forgotten. Without QUOTEMEM_STATE_DIR there is one file.
 */
export function forgottenFiles(env, { url, userId }) {
  const name = `${ownerKey(url, userId)}.json`;
  const home = path.join(homeOf(env), '.quotemem', 'forgotten', name);
  const stateDir = String(env?.QUOTEMEM_STATE_DIR ?? '').trim();
  if (!stateDir) return [home];
  const own = path.join(path.resolve(homeOf(env), stateDir.replace(/^~(?=$|[\\/])/, homeOf(env))), 'forgotten', name);
  return own === home ? [home] : [own, home];
}

/** The first of forgottenFiles: QUOTEMEM_STATE_DIR's when set, else ~/.quotemem's. */
export function forgottenFile(env, owner) {
  return forgottenFiles(env, owner)[0];
}

function keptIn(file) {
  const items = readJson(file)?.items;
  const since = Date.now() - FORGOTTEN_KEEP_MS;
  return (Array.isArray(items) ? items : []).filter((item) => typeof item?.statement === 'string' && Number(item.at) > since);
}

/** An owner's forgets of the last FORGOTTEN_KEEP_MS, from every file, oldest first: [{statement, at}]. */
export function forgottenOf(env, owner) {
  const seen = new Set();
  const out = [];
  for (const item of forgottenFiles(env, owner).flatMap(keptIn)) {
    const key = JSON.stringify([item.statement, Number(item.at)]);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(item);
  }
  return out.sort((a, b) => Number(a.at) - Number(b.at));
}

/**
 * Keep a forget the user asked for, in every file of forgottenFiles: `at`,
 * when they asked (a batch with the user's words from before it gets the
 * forget again).
 * @param {object} owner - {url, userId}: the settings' service and user.
 */
export async function noteForgotten(env, owner, statement, at = Date.now()) {
  const redacted = redactText(String(statement ?? ''));
  const text = bounded(redacted.text);
  if (redacted.secretOnly || !text || !Number.isFinite(at)) return;
  for (const file of forgottenFiles(env, owner)) {
    await withLock(`${file}.lock`, () => {
      const kept = keptIn(file).filter((item) => !(item.statement === text && item.at === at));
      writeFileAtomic(file, JSON.stringify({ version: 1, items: [...kept, { statement: text, at }].slice(-MAX_FORGOTTEN) }));
    }, { timeoutMs: 2000, staleMs: 15_000 });
  }
}

/**
 * A key of a forget request's words, which tells the outcomes of the two
 * forget paths for the same request apart from others: the plugin's forget
 * by statement keeps it with its result, and the service's in-chat outcome
 * of the request is given it (chatForgetsOf). A hash of the words folded,
 * lower-cased and without edge punctuation (a # or % right after a word stays:
 * "C#" is not "C"); no word is kept. Null for no words.
 */
export function requestKey(words) {
  const text = fold(String(words ?? '')).normalize('NFKC').toLowerCase().replace(/\s+/g, ' ').replace(/^[\s\p{P}]+|(?:\s|(?![#%])\p{P}|(?<![\p{L}\p{N}_#%])[#%])+$/gu, '');
  return text ? sha16(['forget-request', text]) : null;
}

export function forgetRequestId(sessionId, turnKey, statement) {
  const suffix = `:forget:${sha16([String(turnKey ?? ''), statement])}`;
  return `${String(sessionId).slice(0, MAX_ID_CHARS - suffix.length)}${suffix}`;
}

/**
 * The prepare body of one forget, with the statement redacted (as written
 * when the service keeps secrets, so it can match a value).
 * @returns {object|null} null when the statement is only a secret.
 */
export function forgetBody(settings, sessionId, turnKey, statement) {
  const redacted = redactFor(settings, statement);
  if (redacted.secretOnly) return null;
  const text = bounded(redacted.text);
  if (!text) return null;
  const session = String(sessionId).slice(0, MAX_ID_CHARS);
  return {
    schema_version: 1,
    user_id: settings.userId,
    client_session_id: session,
    request_id: forgetRequestId(session, turnKey, statement),
    statement: text,
  };
}

// Codes after which a plan must be prepared again: it expired, the scope
// changed under it, or the erasure budget it was bound to is spent. The
// forget routes answer all of them as 422 `operation_conflict`; the internal
// names are accepted too.
const PREPARE_AGAIN = new Set(['operation_conflict', 'intent_expired', 'reception_stale', 'budget_exceeded']);

const EXCLUSIONS = new Set(['other_subject', 'negated']);

/**
 * A forget's counts, summed over its rounds. `earlier` counts memories and
 * `earlierSentences` sentences that were gone before this forget. `lost`:
 * the memories outside the plan's targets that the forget left unreadable or
 * reworded, as [memory id, effect] (see addLost).
 */
function tally() {
  return { forgotten: 0, sentences: 0, earlier: 0, earlierSentences: 0, changed: 0, bundled: [], excluded: [], lost: [] };
}

// The effects of `affected` a forget counts, and the count each one gives;
// any other effect is not counted.
export const LOST_EFFECTS = new Map([['forgotten', 'dependents'], ['unreadable', 'unreadable'], ['reworded', 'reworded']]);

/**
 * Count the effects a forget had on memories outside its targets, each
 * given when not 0: `dependents` (forgotten with it), `unreadable` (stored,
 * but cannot be read) and `reworded` (stored, rewritten to leave out what was
 * forgotten). Any other effect is not counted.
 */
export function effectCounts(effects) {
  const out = {};
  for (const [effect, field] of LOST_EFFECTS) {
    const n = effects.filter((value) => value === effect).length;
    if (n > 0) out[field] = n;
  }
  return out;
}

/** A key of a memory id: it names a memory a forget affected, without the id. */
export function memoryKey(id) {
  return sha16(['memory', String(id)]);
}

// The service's `affected` list as [memory id, effect], without the words a
// prepare gives with it: `forgotten`, a memory that relied only on what the
// forget removes, so it goes too; `unreadable`, one that stays stored but
// cannot be read; `reworded`, one that stays stored, rewritten to leave out
// what is forgotten. Any other effect is left out.
function affectedOf(list) {
  return (Array.isArray(list) ? list : [])
    .filter((entry) => typeof entry?.memory_id === 'string' && LOST_EFFECTS.has(entry.effect))
    .map((entry) => [entry.memory_id, entry.effect]);
}

// Add memories a forget left unreadable or reworded, once each; a later
// report of the same memory replaces an earlier one.
function addLost(sum, entries) {
  for (const [id, effect] of entries) {
    const at = sum.lost.findIndex(([known]) => known === id);
    if (at >= 0) sum.lost[at] = [id, effect];
    else sum.lost.push([id, effect]);
  }
}

// The entries of a plan's `affected` that are candidates the plan kept: read
// by the pick and not among its targets.
function keptAffected(plan) {
  const ids = (list) => new Set((Array.isArray(list) ? list : []).map((entry) => entry?.memory_id).filter((id) => typeof id === 'string'));
  const candidates = ids(plan.confirmation?.candidates);
  const targets = ids(plan.confirmation?.targets);
  return (plan.affected ?? []).filter(([id]) => candidates.has(id) && !targets.has(id));
}

function failure(response, extra = {}) {
  const code = codeOf(response);
  if (retryable(response)) return { status: 'retry', code, delay: retryAfterMs(response), ...extra };
  if (response.status === 401 || response.status === 403) return { status: 'auth', code };
  return { status: 'failed', code: `${response.status} ${code}` };
}

// Read a prepare answer's candidates: those the service vetoed (about another
// person or animal, or stating the opposite) are kept and reported, and the
// targets it forgets whole because they also hold other facts are named.
function readCandidates(prepared, sum) {
  const bundled = [];
  for (const candidate of Array.isArray(prepared?.candidates) ? prepared.candidates : []) {
    const statement = typeof candidate?.statement === 'string' ? candidate.statement.trim() : '';
    if (!statement) continue;
    if (!candidate.target && EXCLUSIONS.has(candidate.excluded)) {
      if (!sum.excluded.some((item) => item.statement === statement)) sum.excluded.push({ statement, why: candidate.excluded });
    } else if (candidate.target && candidate.bundled === true && typeof candidate.memory_id === 'string') {
      bundled.push([candidate.memory_id, statement]);
    }
  }
  return bundled;
}

// Add one confirmation's outcomes. Only `verified` counts as forgotten now:
// a memory outcome forgets that memory, and the outcome whose memory_id is
// null (a fact only the user's sentences stated) forgets `withheld_spans`
// sentences. `forgotten_earlier` was gone before; `changed` was kept.
// `left_readable` (no memory) says the service's own check found part of
// what it forgot still readable: the forget is not complete (`left`).
// `resent`: this plan was confirmed once already and that answer was lost or
// was an error (the service may have forgotten some targets before it).
// Every target was current when the plan was prepared, so one gone now was
// forgotten for this same request: it counts as forgotten, and a bundled one
// is named.
function addOutcomes(sum, outcomes, plan, resent) {
  const named = new Map(plan.bundled ?? []);
  let memories = 0;
  let sentences = 0;
  for (const item of Array.isArray(outcomes) ? outcomes : []) {
    const now = item?.outcome === 'verified' || (resent && item?.outcome === 'forgotten_earlier');
    if (now) {
      if (item.memory_id !== null) {
        memories += 1;
        const statement = named.get(item.memory_id);
        if (statement && !sum.bundled.includes(statement)) sum.bundled.push(statement);
        // A bundled target whose words were not kept on disk (carryOnDisk): counted.
        else if (statement === '') sum.whole = (Number(sum.whole) || 0) + 1;
      } else {
        const n = Number(item.withheld_spans);
        const planned = Number(plan.spans);
        sentences += Number.isInteger(n) && n > 0 ? n : Number.isInteger(planned) && planned > 0 ? planned : 1;
      }
    } else if (item?.outcome === 'forgotten_earlier') {
      sum.earlier += 1;
    } else if (item?.outcome === 'changed') {
      sum.changed += 1;
    } else if (item?.outcome === 'left_readable') {
      sum.left = true;
    }
  }
  return { memories, sentences };
}

// Add what one confirmation forgot now. An agent-mode service also answers
// its own counts (`forgotten`: every memory it removed, the cascade's
// included; `withheld_spans`: the plan's sentences it withheld, with the first
// forgotten memory or alone, never the targets' own quotes, which each
// outcome's receipt counts instead), which are taken when this is the
// plan's first confirmation. Otherwise (a repeated confirmation, whose own
// counts say only what it did this time, or a service without them) the
// outcomes are counted, and a forgotten memory withheld the plan's
// sentences with it unless the sentences had an outcome of their own.
//
// The memories outside the targets that the confirmation left unreadable
// come from its `affected` (an agent-mode service's `forgotten` never counts
// them). A repeated confirmation finds them gone already and lists none, and
// a service without its own counts lists none either: the plan's prepare
// named them beforehand, so that list is taken then. A repeated confirmation
// takes only the candidates it kept (keptAffected): the prepare's list also
// names targets and memories its cascade removes, which the outcomes and the
// service's record count already.
function addConfirmed(sum, data, plan, resent) {
  const own = addOutcomes(sum, data?.outcomes, plan, resent);
  const count = (value) => (Number.isInteger(value) && value >= 0 ? value : null);
  const spans = Number.isInteger(plan.spans) && plan.spans > 0 ? plan.spans : 0;
  const memories = count(data?.forgotten);
  if (resent) addLost(sum, keptAffected(plan));
  else if (memories === null) addLost(sum, plan.affected ?? []);
  addLost(sum, affectedOf(data?.affected));
  const withheld = count(data?.withheld_spans);
  sum.forgotten += !resent && memories !== null ? Math.max(memories, own.memories) : own.memories;
  if (!resent && withheld !== null) sum.sentences += Math.max(withheld, own.sentences);
  else sum.sentences += own.memories > 0 && own.sentences === 0 ? spans : own.sentences;
}

// Whether a service's `earlier` record says something was forgotten for the request.
function recordDone(record) {
  return Boolean(record && typeof record === 'object' && (record.in_chat === 'forgotten' || record.statement === 'forgotten'));
}

// Note, at this forget's first prepare, whether either forget path had
// already forgotten something for the request (`prior`). Later records
// also count this forget's own confirmations, so only the first one tells.
function notePrior(sum, data) {
  if (sum.prior === undefined) sum.prior = recordDone(data?.earlier);
}

// What the service's `earlier` record (FORGET-ONE: an agent-mode service
// answers it on prepare and confirm) adds to a forget's counts. The record
// sums what both forget paths removed for this request, this forget's own
// confirmations included. What the record holds beyond this forget's own
// counts was gone before only when another path had done something: the
// in-chat forget of an Add holding the same request, or a forget by
// statement before this one (`prior`). Otherwise all of it is this forget's
// own (a confirmation whose answer was lost, or the memories its cascade
// removed), and it counts as forgotten now. Memories and sentences are kept
// apart. A service without the record adds nothing.
function addEarlier(sum, data) {
  const record = data?.earlier;
  if (!recordDone(record)) return;
  const n = (value) => (Number.isInteger(value) && value > 0 ? value : 0);
  const memories = Math.max(0, n(record.forgotten) - sum.forgotten);
  const sentences = Math.max(0, n(record.withheld) - sum.sentences);
  if (record.in_chat === 'forgotten' || sum.prior === true) {
    sum.earlier = Math.max(sum.earlier, memories);
    sum.earlierSentences = Math.max(sum.earlierSentences, sentences);
  } else {
    sum.forgotten += memories;
    sum.sentences += sentences;
  }
}

// The result of a finished forget from its counts and the service's last status.
/**
 * A retry's carry as it is written to the queue file: ids, counts and the
 * plan (the service's confirmation names memory ids and hashes, no words),
 * without the statements of bundled or kept memories, which only a note
 * given at once quotes. A forgotten-whole memory is then only counted
 * (`whole`). The stored statement a match is forgotten by (`matched`, its
 * request `body`) stays while the job waits: the retry prepares it again.
 */
export function carryOnDisk(carry) {
  if (!carry || typeof carry !== 'object') return carry ?? null;
  const out = { ...carry };
  if (carry.sum) out.sum = { ...carry.sum, whole: (Number(carry.sum.whole) || 0) + (carry.sum.bundled?.length ?? 0), bundled: [], excluded: [] };
  if (carry.plan) out.plan = { ...carry.plan, bundled: (carry.plan.bundled ?? []).map(([id]) => [id, '']) };
  return out;
}

// `dependents`, `unreadable` and `reworded` count `lost` by effect
// (effectCounts); `affectedKeys` lists them as [memoryKey, effect], so the
// service's in-chat outcome of the same request does not count them again
// (DiskQueue.takeChatForgets). A reworded memory is kept, but it no longer
// shows what was forgotten, so the forget did something.
// The kinds of what a forget answer says remains (`remains`: surface, row, kind
// and count, never text), sorted and unique; none for an answer without them.
function remainKinds(data) {
  const remains = Array.isArray(data?.remains) ? data.remains : [];
  return [...new Set(remains.map((row) => String(row?.kind ?? '')).filter(Boolean))].sort();
}

function finished(sum, status) {
  const { prior: _prior, lost = [], ...counts } = sum;
  const others = effectCounts(lost.map(([, effect]) => effect));
  Object.assign(counts, others);
  if (lost.length > 0) counts.affectedKeys = lost.map(([id, effect]) => [memoryKey(id), effect]);
  const done = counts.forgotten + counts.sentences + (others.dependents ?? 0) + (others.reworded ?? 0);
  // Part of it was left readable: never reported as forgotten, whatever came after.
  if (counts.left === true) return { status: 'incomplete', ...counts };
  if (status === 'incomplete' && counts.changed > 0) return { status: 'incomplete', ...counts };
  if (done > 0) return { status: 'forgotten', ...counts };
  if (counts.earlier + counts.earlierSentences > 0) return { status: 'already', ...counts };
  return { status: 'nothing', ...counts };
}

/**
 * One forget: prepare a plan, then confirm it exactly as prepared. The plan
 * is prepared once more when the service asks for that (it expired, or the
 * scope changed) or when a target changed meanwhile.
 * @param {{plan?: object, sum?: object}} carry - a plan whose confirmation
 *   failed retryably, with the counts so far: it is confirmed again first (a
 *   repeated confirmation resumes it).
 */
async function forgetOnce(settings, body, signal, carry = {}) {
  const sum = { ...tally(), ...(carry.sum ?? {}) };
  sum.bundled = [...(carry.sum?.bundled ?? [])];
  sum.excluded = [...(carry.sum?.excluded ?? [])];
  sum.lost = [...(carry.sum?.lost ?? [])];
  let plan = carry.plan && typeof carry.plan.confirmation === 'object' ? carry.plan : null;
  // A carried plan was sent before: its confirmation failed after it may
  // have reached the service.
  let resent = plan !== null;
  let again = false;
  for (;;) {
    if (!plan) {
      let prepared;
      try {
        prepared = await postJson(settings, '/memory/forget/prepare', body, signal);
      } catch (error) {
        return { status: 'retry', code: errKind(error), delay: null, transport: true, ...(error?.code === 'ELISTENER' ? { held: true } : {}), carry: { sum } };
      }
      if (prepared.status < 200 || prepared.status >= 300) {
        if (prepared.status === 422 && PREPARE_AGAIN.has(codeOf(prepared))) {
          if (!again) {
            again = true;
            continue;
          }
          // Still in conflict: tried again later, a bounded number of times.
          return { status: 'retry', code: codeOf(prepared), delay: null, conflict: true, carry: { sum } };
        }
        return failure(prepared, { carry: { sum } });
      }
      const bundled = readCandidates(prepared.data, sum);
      notePrior(sum, prepared.data);
      if (prepared.data?.status === 'nothing_matched') {
        // Nothing left to forget: the in-chat forget of the request may have
        // carried it out first, and then it is already gone.
        addEarlier(sum, prepared.data);
        return finished(sum, 'verified');
      }
      const confirmation = prepared.data?.confirmation;
      if (prepared.data?.status !== 'confirmation_required' || !confirmation || typeof confirmation !== 'object') {
        return { status: 'failed', code: 'unexpected_answer' };
      }
      const spans = (Array.isArray(prepared.data?.spans) ? prepared.data.spans : []).filter((span) => span?.target === true).length;
      plan = { confirmation, bundled, spans, affected: affectedOf(prepared.data?.affected) };
      resent = false;
    }
    let confirmed;
    try {
      confirmed = await postJson(settings, '/memory/forget/confirm', plan.confirmation, signal);
    } catch (error) {
      // The confirmation may have reached the service: a retry resumes this
      // plan, and must not forget a neighbour when it finds it already gone.
      // One not sent (the listener failed its check) did not.
      if (error?.code === 'ELISTENER') return { status: 'retry', code: errKind(error), delay: null, transport: true, held: true, carry: { plan, sum } };
      return { status: 'retry', code: errKind(error), delay: null, transport: true, maybeDone: true, carry: { plan, sum } };
    }
    if (confirmed.status >= 200 && confirmed.status < 300) maskForgotten(settings, confirmed.data?.forgotten_value_digests, confirmed.data?.forgotten_value_windows);
    if (confirmed.status < 200 || confirmed.status >= 300) {
      if (confirmed.status === 422 && PREPARE_AGAIN.has(codeOf(confirmed))) {
        if (!again) {
          again = true;
          plan = null;
          continue;
        }
        return { status: 'retry', code: codeOf(confirmed), delay: null, conflict: true, maybeDone: true, carry: { sum } };
      }
      // A busy service (another forget, a rebuilt index) may have forgotten
      // some targets already; the same confirmation resumes the plan later.
      return failure(confirmed, { maybeDone: true, carry: { plan, sum } });
    }
    const changedBefore = sum.changed;
    addConfirmed(sum, confirmed.data, plan, resent);
    addEarlier(sum, confirmed.data);
    const stopped = remainKinds(confirmed.data);
    if (confirmed.data?.status === 'incomplete' && stopped.length > 0) {
      // The service stopped the forget and said what remains (the user's own name kept, a
      // memory that would go whole): a final answer. Prepared again, it stops the same way.
      return { ...finished(sum, 'incomplete'), status: 'incomplete', remains: stopped };
    }
    if (confirmed.data?.status === 'incomplete' && sum.changed > changedBefore && !again) {
      // A target changed after the plan: prepare once more for its new head.
      again = true;
      sum.changed = changedBefore;
      plan = null;
      continue;
    }
    if (confirmed.data?.status === 'incomplete' && sum.left === true && !again) {
      // The service found part of what it forgot still readable: prepare once
      // more, which may take what is left. The forget stays incomplete
      // (`finished`): a later plan's check covers only what it takes.
      again = true;
      plan = null;
      continue;
    }
    return finished(sum, confirmed.data?.status === 'verified' ? 'verified' : 'incomplete');
  }
}

// As many as recall asks for: a short list is not the head of a longer one.
const FALLBACK_HITS = 10;
const CLOSEST = 3;
const ENTITIES = { '&lt;': '<', '&gt;': '>', '&amp;': '&' };
const STOP = new Set(('a an the and or but of to in on at for from with by as is am are was were be been being it its this that these those '
  + 'i me my mine myself we us our you your user user\'s users please forget remember about something thing things fact anything do does did '
  + 'not no never any all some just also really very').split(' '));
const CJK = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]+/gu;
const CJK_FILLER = /我们|你们|咱们|这件事|那件事|这个|那个|用户|我|你|的|了|吧|呢|啊|请|把|给/gu;

/**
 * The statements of /memory/search hits, in rank order: evidence hits are skipped.
 * Both hit renderings are read (hitMemory): the agent service's compact hit,
 * whose statement is followed by a `Status:` line, and the full one with a
 * `Statement:` line.
 */
export function statementsOf(hits) {
  const out = [];
  for (const hit of Array.isArray(hits) ? hits : []) {
    const statement = hitMemory(hit?.content)?.statement.replace(/&(lt|gt|amp);/g, (m) => ENTITIES[m]).trim();
    if (statement && !out.includes(statement)) out.push(statement);
  }
  return out;
}

// The content terms of a text: Latin words without function words (a plural
// or third-person "s" dropped), and the character pairs of CJK runs.
function terms(text) {
  const t = fold(String(text ?? '')).toLowerCase();
  const out = new Set();
  for (const word of t.replace(CJK, ' ').match(/[\p{L}\p{N}][\p{L}\p{N}'_-]*/gu) ?? []) {
    if (STOP.has(word) || word.length < 2) continue;
    out.add(word.length > 3 && word.endsWith('s') && !word.endsWith('ss') ? word.slice(0, -1) : word);
  }
  for (const run of t.match(CJK) ?? []) {
    const chars = [...run.replace(CJK_FILLER, '')];
    if (chars.length === 1) out.add(chars[0]);
    for (let i = 0; i + 1 < chars.length; i += 1) out.add(chars[i] + chars[i + 1]);
  }
  return out;
}

const NEGATION = /\b(?:not|no|never|none|nor|without|cannot)\b|n't\b|[不没别未无]/iu;
// People and animals: "my sister" and "the user's brother" are other facts,
// however many other words they share.
const ROLES_EN = new Set(('mother mom mum mommy father dad daddy parent wife husband spouse partner girlfriend boyfriend fiance fiancee '
  + 'son daughter child children kid baby sister brother sibling twin grandmother grandma grandfather grandpa grandparent grandson '
  + 'granddaughter aunt uncle cousin niece nephew friend roommate flatmate neighbor neighbour boss manager colleague coworker teacher '
  + 'doctor dentist landlord landlady dog cat puppy kitten pet bird fish hamster rabbit horse parrot').split(' '));
const ROLES_ZH = ['女朋友', '男朋友', '妈妈', '母亲', '爸爸', '父亲', '父母', '老婆', '妻子', '老公', '丈夫', '对象', '儿子', '女儿',
  '孩子', '姐姐', '妹妹', '哥哥', '弟弟', '爷爷', '奶奶', '外公', '外婆', '姥姥', '姥爷', '叔叔', '阿姨', '舅舅', '姑姑', '表哥',
  '表姐', '表弟', '表妹', '堂哥', '堂姐', '朋友', '室友', '邻居', '老板', '同事', '老师', '医生', '房东', '宠物', '狗', '猫'];

function rolesOf(text) {
  const out = new Set();
  for (const term of terms(text)) if (ROLES_EN.has(term)) out.add(term);
  let rest = String(text ?? '');
  for (const role of ROLES_ZH) {
    if (rest.includes(role)) {
      out.add(role);
      rest = rest.split(role).join(' ');
    }
  }
  return [...out].sort().join(' ');
}

function covered(part, whole) {
  let shared = 0;
  for (const term of part) if (whole.has(term)) shared += 1;
  return shared;
}

/**
 * Whether a stored statement says what the user's words name, and nothing
 * else. Both ways: at least 60% of the words' content terms (and at least
 * two, when there are two) appear in the statement, and at least 60% of the
 * statement's content terms appear in the words. Both name the same people
 * and animals, and both are negated or neither is. Deliberately strict: a
 * statement that only shares a topic, or says more, is left for the user to
 * choose.
 */
export function sameFact(words, statement) {
  const wanted = terms(words);
  const have = terms(statement);
  if (wanted.size === 0 || have.size === 0) return false;
  if (NEGATION.test(fold(String(words))) !== NEGATION.test(fold(String(statement)))) return false;
  if (rolesOf(words) !== rolesOf(statement)) return false;
  const shared = covered(wanted, have);
  return shared >= Math.min(2, wanted.size) && shared / wanted.size >= 0.6 && covered(have, wanted) / have.size >= 0.6;
}

const QUOTE_SHARE = 0.75;

/**
 * Whether the user's own quoted message says what the user's words name:
 * at least 75% of the words' content terms (and at least two, when there
 * are two) appear in the quote, both name the same people and animals, and
 * both are negated or neither is. One way only: the quote is the whole
 * message the memory came from, so it may say more. A question is never a
 * match: it states nothing.
 */
export function saidIn(words, quote) {
  const text = String(quote ?? '').replace(/&(lt|gt|amp);/g, (m) => ENTITIES[m]);
  if (/[?？]\s*$/.test(text)) return false;
  const wanted = terms(words);
  const have = terms(text);
  if (wanted.size === 0 || have.size === 0) return false;
  if (NEGATION.test(fold(String(words))) !== NEGATION.test(fold(text))) return false;
  if (rolesOf(words) !== rolesOf(text)) return false;
  const shared = covered(wanted, have);
  return shared >= Math.min(2, wanted.size) && shared / wanted.size >= QUOTE_SHARE;
}

/**
 * The one memory among /memory/search hits whose quoted user message says what the
 * user's words name (saidIn), or null when none or more than one does. This
 * finds a memory stored in another language than the request: its statement
 * is in one language, its quote in the user's own.
 */
export function quotedMatch(words, hits) {
  const found = [];
  for (const hit of Array.isArray(hits) ? hits : []) {
    const memory = hitMemory(hit?.content);
    if (!memory) continue;
    const statement = memory.statement.replace(/&(lt|gt|amp);/g, (m) => ENTITIES[m]).trim();
    if (!statement || found.includes(statement)) continue;
    if (memory.quotes.some((quote) => /^user$/i.test(quote.who) && saidIn(words, quote.text))) found.push(statement);
  }
  return found.length === 1 ? found[0] : null;
}

// A result of the forget of a stored statement found by /memory/search: it says
// which statement was forgotten, and what a retry carries keeps that
// statement's own body, so a resumed or re-prepared plan is for the match,
// never for the user's original words.
function withMatched(result, matched, body) {
  if (['forgotten', 'incomplete', 'already'].includes(result.status)) return { ...result, matched };
  if (result.status === 'retry') return { ...result, carry: { ...(result.carry ?? {}), matched, body } };
  return result;
}

// The forget body of a stored statement found for the user's words.
function matchBodyOf(body, match) {
  return { ...body, request_id: `${body.request_id.slice(0, MAX_ID_CHARS - 3)}:m1`, statement: bounded(match) };
}

/**
 * Carry out one forget: prepare the plan, then confirm it exactly as
 * prepared. A plan that expired or changed before the confirmation is
 * prepared once more. The user's own request is the consent.
 *
 * When the service finds nothing for the user's words (they were cut, or
 * the memory is stored in another language), the words are looked up with
 * /memory/search. A stored statement that says the same thing (sameFact), or else
 * the one memory whose quoted user message says it (quotedMatch), is then
 * forgotten by its own text; otherwise the closest statements come back in
 * `closest`, so the note can show them and claims nothing. A statement the
 * service kept because it is about another person or animal, or states the
 * opposite (`excluded`), is never forgotten in its place nor offered.
 * @param {object} body - from forgetBody.
 * @param {{signal?: AbortSignal, substitute?: boolean, carry?: object}} options -
 *   `signal` aborts every call. `substitute: false` skips the lookup: an
 *   earlier attempt may have forgotten the statement already, so "nothing
 *   matched" then means done, and a neighbour must not be forgotten instead.
 *   `carry`: what a `retry` result carried, to resume its plan.
 * @returns {Promise<{status: 'forgotten'|'incomplete'|'already'|'nothing', forgotten: number,
 *     sentences: number, earlier: number, earlierSentences: number, changed: number, bundled: string[],
 *     left?: boolean, dependents?: number, unreadable?: number, reworded?: number,
 *     affectedKeys?: [string, string][],
 *     excluded: {statement: string, why: string}[], matched?: string, closest?: string[]}
 *   | {status: 'retry', code: string, delay: number|null, maybeDone?: boolean, held?: boolean, carry: object}
 *   | {status: 'auth'|'failed', code: string}>}
 *   `forgotten` counts the memories the service verified forgotten now,
 *   `sentences` the sentences of the saved conversation that stated it,
 *   `earlier` the memories and `earlierSentences` the sentences already gone
 *   (forgotten before, by this request's in-chat forget or an earlier forget
 *   of the same words), and `changed` those kept because they changed
 *   meanwhile. `left`: the service's own check found part of what it forgot
 *   still readable (status `incomplete`). `bundled`: forgotten memories that also held other
 *   facts, so they went whole. `dependents`: memories outside the targets
 *   that relied only on what was forgotten, so they were forgotten too;
 *   `unreadable`: memories outside the targets that stay stored but cannot be read;
 *   `reworded`: memories outside the targets that stay stored,
 *   rewritten to leave out what was forgotten (each only when not 0).
 *   `affectedKeys`: all of these memories, as [memoryKey, effect].
 *   `already`: everything it named was gone before. `retry`: the service was
 *   busy or unreachable; try again later with `carry`.
 */
export async function runForget(settings, body, { signal, substitute = true, carry = null } = {}) {
  if (carry?.matched) {
    // A forget of a stored statement found by /memory/search resumes as one: its
    // plan, or else a new plan, is for that statement, never for the user's
    // original words. (A carry written before the match's body was kept is
    // given that body from the matched statement.)
    const own = carry.body && typeof carry.body.statement === 'string' && typeof carry.body.request_id === 'string'
      ? carry.body
      : matchBodyOf(body, carry.matched);
    const resumed = await forgetOnce(settings, own, signal, carry);
    return withMatched(resumed, carry.matched, own);
  }
  const first = await forgetOnce(settings, body, signal, carry ?? {});
  if (first.status !== 'nothing' || !substitute) return first;
  const kept = new Set(first.excluded.map((item) => item.statement));
  let closest = [];
  let hits = [];
  try {
    const found = await postJson(settings, '/memory/search', { user_id: body.user_id, query: body.statement, top_k: FALLBACK_HITS }, signal);
    if (found.status >= 200 && found.status < 300) {
      hits = Array.isArray(found.data?.data) ? found.data.data : [];
      closest = statementsOf(hits).filter((statement) => !kept.has(statement));
    }
  } catch {
    // the lookup is a best effort: the answer stays "nothing matched"
  }
  const quoted = quotedMatch(body.statement, hits);
  const match = closest.find((statement) => sameFact(body.statement, statement)) ?? (quoted && !kept.has(quoted) ? quoted : null);
  if (!match) return { ...first, closest: closest.slice(0, CLOSEST) };
  const matchBody = matchBodyOf(body, match);
  // The look-alikes the first prepare kept are carried into the match's
  // counts, so they are still reported after a retry.
  const again = await forgetOnce(settings, matchBody, signal, { sum: { excluded: first.excluded } });
  if (again.status === 'nothing') return { ...first, closest: closest.slice(0, CLOSEST) };
  return withMatched(again, match, matchBody);
}
