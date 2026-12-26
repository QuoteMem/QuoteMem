# Forgetting

Ask QuoteMem to forget a fact, a name or everything about someone. You can ask in chat,
choose a memory in the console, or prepare and confirm a forget through the API.

QuoteMem decides about each memory and each sentence by itself. It takes
what you clearly asked for. If it isn't sure, it asks you or leaves the
memory and names it. This is the same in chat, in the console and through a
plugin, with every [review](configuration.md#review).

If two memories share a sentence, forgetting one leaves the other in the
list, in Search and on the map. Open the surviving memory to see its quote.
You may see a shorter quote or a note that the original words were removed
at your request. The statement stays readable even when the quote is gone.

Read [the limits](#limits) for what can go wrong
and what you can do then.

Your chat tool keeps its own transcript. OpenCode, DSH, Gemini CLI and
OpenClaw can mask matching text on the way to the model when the
[required hooks and permissions](agents.md#resuming-a-chat-after-a-forget)
are available and the local service answers in time. An MCP-only connection
leaves the tool's history in place. Start a new chat to leave it behind.

## Before you confirm

Read the preview in **Memories**. Check which memories will go and
how the others will read. A request in chat can take effect directly.

Suppose your favorite color changed from turquoise to lavender.
Ask to forget turquoise to keep lavender. Ask to forget lavender
alone and turquoise stays in the past. To remove both, name both.
Removing a memory in **Memories** removes its earlier versions too.
A correction to a mistake works differently. Removing the correction
also keeps the mistaken version out of view.

If another memory still gives the answer, the reply shows it. You can
open that memory and decide whether to remove it too. If words in **Original
text** can still tell it, the reply says in how many places. A memory marked
sensitive is counted and not quoted.

The preview lists [photos](service.md#photos-on-memories) to delete and
photos needing review separately. Forgetting a person deletes the whole
photo from QuoteMem when that person is tagged. Other tags do not keep it.
Separate copies of the picture remain where you saved them.

## Forget one memory by ID

Send `memory_id` and `expected_revision_id` to `POST /memory/forget/prepare`.
With `"local_only": true`, QuoteMem uses stored text and vectors without asking a
model. Review the affected memories and send the returned `confirmation` unchanged
to `POST /memory/forget/confirm`. The selected memory and its supporting words are
removed from view. The tombstone remains in force for later Adds.

Read `status` even when there is a receipt. If a possible repetition needs review,
`incomplete` lists the surfaces and row IDs in `remains`. Use a forget by statement
to check the fact across other messages. For the full check from the outset, omit
`local_only` or set it to `false`. This can call the model to judge related facts.

To delete the messages themselves, or a whole conversation, see
[Delete memories and conversations](service.md#delete-memories-and-conversations).

## How QuoteMem reads a request

When a sentence looks like a forget request, QuoteMem asks a model whether it is a request
and which words say what to forget. The model must ground its answer in the words it was
given. A forget by statement can use that reading to choose what to look for. Ask for a
specific fact when you want to keep other facts about the same person or thing.

You can ask to forget several things in one message. Put each in a sentence
of its own. QuoteMem gives each request its own result. It can carry out one while it asks about
another. The words asking it to forget do not become a new memory.
Other facts in the message can still be saved. If a request cannot be
carried out, the reply says so, and the message is saved all the same. The
assistant in the console takes one request per message and tells you if it
finds more.

A plugin can recognize "Please forget my cat's name" and send it as a forget by statement.
A question such as "What did I ask you to forget?" is a request to recall information.

### Answer a question in chat

Answer in your next message in the same chat, within ten minutes. If
QuoteMem asks for a detail, name it. If it offers numbered choices, read
what each choice does. There are up to four, and one more that changes
nothing. A choice can show the words of a memory even if it is marked
sensitive. If two choices read alike, look for the sentence they come
from. If that too is the same, look for the date.

- For one memory, you may see the words you would keep, an option to
  leave it alone, or an option to remove it all. Pick one number.
- For separate memories, you can give several numbers together.
- You can say in words which choice you mean, such as “the one I gave
  Ines”. It then does what the number of that choice does.

If your answer is unclear, the same choices come back. If the model cannot
read your answer, the question stays open. Try again or give a number. A
number needs no model to tell which choice you mean. The ten minutes
still count from the first question.

If time runs out or a choice can no longer be shown, the question ends.
Writing about something else ends it too. The memories you were asked
about stay. Ask again if you still want them gone.

The reply says if part of your request is already done. If it asks which
of several memories you mean, they all wait for your answer.

### When nobody can answer

QuoteMem asks no question in an import or when an Add holds several user
messages. It can ask about a single user message only if it counts as
[a live turn](service.md#forget-replies). It reads doubtful matches again
and names what it leaves in place. For your own scripts, set
`QUOTEMEM_UNATTENDED=1` for the service or send
`"unattended": true` with an Add or a prepare. The benchmark service
(`quotemem bench serve`) works this way unless you set it to `0`.

## Prepare and confirm

Prepare leaves memories and messages in place. A plan returns
`confirmation_required` with the candidates and any other affected
memories. A question asks you to narrow the request or choose from
a list. `nothing_matched` means there is nothing to confirm.

Each plan has its own record. Any number of plans can wait at once. Confirm within
10 minutes by sending the plan's `confirmation` unchanged. A statement confirmation
checks messages and memory changes saved between prepare and the start of confirmation.
If the proposed changes grow, review the new choices.

A forget returns `verified` when both the checks for the request and the additional scan
for readable copies clear it. An `incomplete` answer with `remains` is a final result.
Each entry gives a location, a row reference, a kind and a count.
The reply can separately show a current memory that still mentions the
fact. Some memories may already have been removed when you receive this answer. If a
confirmation is still in progress or the connection was lost, send the same confirmation.
Repeating a completed confirmation for the same request gives the same verdict.
If the service is stopped in the middle of a forget, the next start finishes it or
leaves everything as it was. A preview you had not confirmed may need a new one.
A confirmed forget of several memories or of a conversation can also break off on an error, for
example when the model provider does not answer. The service then goes on with it by itself,
after half a minute first and after longer pauses later, about an hour at most.

See [Forget replies](service.md#forget-replies) for the fields a client can display.

A request covering several hundred memories can stop partway through.
If the console says **Not finished yet**, choose **Continue**. It prepares
a new plan. Read it and confirm again. This differs from an `incomplete`
receipt, which tells you what the finished check found.

## What a forget keeps

QuoteMem protects your own name when you ask to forget other facts. A plan that would
remove all the memories that give one of your names can stop before changing anything
and list it as `protected`. To remove your name, ask to forget the name itself.

If one memory contains both the detail you named and a fact you want
to keep, check the proposed wording. Choose the whole memory only
if you want both facts removed.

Of a list, the items you named go together, also ones that stand apart. The others stay. If
another item needs a word of the one you named, as in “red and green socks”, QuoteMem asks
or leaves the memory as it is.

Asking for a name keeps the facts told with it. A person with no known tie to you becomes
“someone”. A place can be told by its kind, such as “at a hospital”.

A name request follows confirmed links to the same person. QuoteMem tries to keep
other people’s facts. It flags unresolved name corrections and similar
spellings in Search, even in messages that produced no memory. If a
spelling might name the same person,
the result is `incomplete`. Check the spellings in `possible_matches`.
To include one, ask again using that spelling, for example “Forget
Maxx's name.” Review the proposed changes before confirming.

When one message asks for several forgets, Add reports each result in
`agent.forgets`. The combined `agent.forget_status` is `verified` only when
every request succeeded. A request that matched nothing leaves the
combined result `incomplete`. The Add's own status describes storage.

Forgetting a person can also withhold words in messages that produced
no memory. Asking to forget only the name can leave the other words
readable. If QuoteMem finds a possible match it cannot settle, review
the message named in the result.

## What verification checks

QuoteMem scans readable memory statements, keywords and names, and the versions shown in
History. It checks saved message text, names of people and things, facts waiting for review,
available early Search messages, Search results and stored Search queries. The scan joins
the stored parts of a message before checking its text.

The scan compares the written text and recognized forms, including changes in case,
spacing, character width and punctuation. It can recognize escaped text, Base64, digit
groups, alternate forms of Chinese characters and supported number and date forms.

The scan checks withheld passages of at least 24 characters after normalization.
It also checks recognized secrets and qualifying identifiers. Short names and common
words can belong to other facts. QuoteMem uses the request's name and fact checks for those.

## When something is said again

Later Adds still go through QuoteMem's rules for forgotten facts. A close restatement can
go to review. The model that reviews an Add can receive the forgotten
statement for comparison, with recognised private values masked. After a name forget, QuoteMem can
withhold the name and keep the rest of a new fact, or leave the fact out if it needs the name.

In the `agent` Add mode, review can treat your own later statement as a new fact. The
service must have received the message after the forget, and the message's timestamp must
also be after it. In a plugin's chat, a message with the same timestamp as your request counts
too if it arrives once the forget has run. It must state the fact directly. The same rule applies
when your own words give a name again. A later message can mention the fact without telling it
anew ("Please stop bringing up my swimming lessons."). Review names such a mention, and the
readings below decide whether it is hidden. A reviewed repetition in an assistant reply or
tool result can be hidden without hiding the other sentences.

With each Add, the model reads what may repeat a forgotten fact in other words, and what the
review of a new statement took for one. These readings alone decide, before anything of the
message shows. The first two
readings decide if they agree. Otherwise two more are asked, and a fifth if those four leave no
majority. If three do not agree, nothing more is hidden. The same check covers what other Adds save while a forget runs, and there an undecided
text makes the answer `incomplete`.

The model does not see the words of the forgotten fact that the text leaves out. Its answer
about such a text can rest on what it does not see. Then it is asked a second time: does the
forgotten fact say everything that the text says? If not, the text tells something else, such as
another price or another thing, and stays. So a sentence that repeats a part of the fact and adds
something of its own can stay readable after a yes, with the price, the name or the matter that
you had forgotten in it ("The kettle for 35 pounds broke after a week."). A sentence that denies
the fact is no repeat, and can stay with the forgotten word in it ("I live in Wuxi, not Suzhou.").
A denial that you had forgotten can return in other words ("I avoid coffee." after "I never drink
coffee."). When review names it as the forgotten fact, the readings alone decide.

If the provider refuses these questions again and again while it answers others, the words decide.
A text that says half of the forgotten words, or shows the forgotten value, or that the review
took for the forgotten fact, is hidden and waits
under [**Waiting for your decision**](service.md#review-held-items) in **Memories**.
The others stay.

If you only named a thing ("Forget my job."), there is no fact to compare. The readings alone
decide whether a text tells something about it, for a message and for a memory. QuoteMem asks
only when the text shares a word with the name that you gave. What you say after the forget is new:
"I still have debts from the casino." stays after "Forget my gambling debts." It is asked about
only when it says most of the name again.

Each question is a call to the model, two for each forgotten fact or thing that a text of the Add
may repeat. An Add that shares no word with what you forgot and lies far from it makes none.

A memory goes with the last words that show it, and comes back with them if you decide to keep
these. QuoteMem does not ask about them again unless you forget something else later.

Messages in an imported chat between people cannot request a forget. Neither can a
message imported without a date. Both rules still apply when you rebuild the store.

When you [import old chats](service.md#import-past-conversations) or a message arrives
late, QuoteMem removes the forgotten words themselves, and forgotten names and codes,
before sending the text to a model or saving it. If you named something of your own ("my job"),
every clause that names it goes whole. If you named a person, a place or another thing ("Dana",
"my dog"), a clause of yours that begins with it goes whole, and everywhere else only the name
goes ("I live in Leeds with [withheld]."). The other clauses of the sentence stay. In a question
only the name goes. You can take a clause of your own messages back under
**Waiting for your decision**. What goes out of an assistant's reply is not offered there.
A sentence that tells the fact in other words is sent to the model and to the embedding
service as it is, and the readings above decide about it.
They are asked about a sentence that shares enough words with the fact, or whose embedding is
close to it. A fact can still come back when neither is so or when they miss it, especially in
another language. Check Search after import. If you forget something while an import still
runs, the conversations that wait are not searched for it then. What you forgot is taken
out of them when their turn comes. A fresh folder has no record of what you forgot in the
old one, and neither has a user whose memories were all erased.

During prepare, QuoteMem records the secrets it recognizes and the identifiers it finds in
the text the forget will remove. Identifiers are tokens or groups of digits. A token or group
qualifies if it has at least eight characters after normalization and contains an `@` or at
least four digits.

Only these values enter the repeat filter. QuoteMem masks them in requests to its model
providers and withholds them when they appear again. In the `agent` Add mode, the filter
allows your own messages with a timestamp and receipt time after the forget. Names and
whole sentences follow the name and fact checks above.

## Forget an address, a number or a key

Write it: “Forget that my work address is dana@mail.example.org”. This works in chat, through
the forget tools of the plugins, with `quotemem forget` and in **Memories**, also while
[privacy data](configuration.md#privacy-data) is off and the value was saved before you turned
it off. You can write it another way than it was saved: capitals in an address and the spaces
and signs in a number make no difference, also between a message and its memory. The preview
and the answer show
`[redacted email]`, `[redacted phone]` or `[redacted credential]`, never the value.

With privacy data off, QuoteMem looks whether your messages or memories still hold the value.
If they do, the forget is prepared with what you wrote; if not, with the marker, by the meaning
of the other words. What the forget keeps of your words holds the marker for good. With privacy
data on it keeps your words, because a tool that says a forgotten value again is recognized by
the value.

- A memory saved while privacy data was off says only `[redacted email]`. QuoteMem cannot tell
  whose address that was. Name such a memory another way, or remove it in **Memories**.
- An address or a number is taken from the memories the forget names. Another memory that holds
  it stays, is named in the answer, and the answer is `incomplete`. Only a key is taken out of
  your other memories too ([Kept secrets](#kept-secrets)).
- “Forget that” right after a message that held the value finds the value in that message, for
  ten minutes. No plugin keeps the value for it: the service on this computer remembers the
  message, in no file.
- If the service is started again between your message and the forget, a chat request is
  prepared with the marker. Send the message again.
- A program that sends your message with `/memory/add` alone, without `/memory/forget/read`
  before it, has it saved with the marker first. That forget goes by meaning.
- Through a plugin whose service runs on another computer the value never leaves this one, so
  it cannot be found there. Name the memory another way.

## Kept secrets

When [secrets](configuration.md#privacy-data) are kept, a forget through the API or in chat can
sweep the values it took. The sweep removes other current memories holding those values
and withholds matching text in the user's earlier messages. It reads each message whole,
including values that cross the boundaries between stored parts.

The sweep can find a value inside a longer string or in text that uses percent escapes,
HTML character references, JSON escapes, or decomposed Unicode characters. It also checks
combinations of these forms and can withhold an HTTP `Basic` token carrying the value.
Digit strings of at least 12 digits can match when written in groups separated by spaces,
dots, dashes, or slashes. Short values match where a label of the same kind gives the value.
A short value can also match a memory grounded in a message with that label. Short values
include those under eight characters, shorter digit strings, and ordinary words.
The sweep also follows related registered values, such as a longer value containing the
forgotten one or the password from a link.

In chat, a sweep covers values in the text the forget withholds or marks, in text you asked
for that it leaves because a kept memory needs it, in the text of the memories it removes, and
in details it takes out when it rewords a memory. A value that stands beside such a memory's
words, in the same message, stays if the forget leaves it there. A value also stays if its only
match is in a memory the forget hides from reads.

The sweep uses both the message time and the time the service received it. If either
comes before the forget, matching values are withheld even when the message is saved later.
A later statement can be kept under the rules above. With kept secrets on, answers carrying
stored text mask long forgotten secrets for eight days and short ones while their sweep runs.
To take every kept value out at once and keep the memories, turn the setting off and
[remove it for good](configuration.md#remove-for-good-what-was-kept).
The registry keeps the forgotten value encrypted for eight days and then retains its digest.
The memories that the sweep report lists are encrypted there too, and go after eight days.

### The sweep report

A forget answer hides the full value. A prepare can show its kind and the last four
characters of a value of at least 16 characters. Its `secrets.also_forgotten` lists other
matching memories.

A confirmation or an Add that carries a sweep reports `swept`, `memories`, `sentences`, and
`kept_said_after`. That last field counts places where the value was said after the forget.
The report can also list the other memories it removed in `also_forgotten`.

- `swept: true` means the sweep found no remaining copies from before the forget and no
  remaining copies of long values in the associated model records. Read the confirmation
  `status` for the overall verdict.
- `pending: true` means the sweep or related record cleanup continues in the background.
  A response waits up to one minute. Sweep progress is saved and resumes after a restart.
- `unlabeled_copies_possible: true` means the text of a short value may still appear
  outside the places where it was labeled. The report gives `swept: false`.
- `unresolved_values` counts values kept only as a digest. QuoteMem can check a digest
  against a whole token. The report gives `swept: false`.

A plugin that supplies its salt can use value digests and fingerprints to mask matches in
its own session files and unsent queue. Exports record where the forget withheld a kept
value, including long values with a sweep in progress. Host-agent transcripts, model
contexts that already received the value, and copies exported before the forget can still
contain it.

## What stays in the store's files

QuoteMem overwrites withheld text and seals its original bytes. It seals forgotten
statements and replaced memory versions where a forget needs to retain them for checks,
History or export. Those sealed records require the store's key. Vectors and some
keyed digests also stay in the store for later checks.

QuoteMem has SQLite overwrite the bytes it deletes. When SQLite moves an entry to another
page of its file, a copy of it can stay in the unused part of the old page until that page
fills up again. No read shows the copy. If it must go too, stop QuoteMem and run
`quotemem compact`: it writes the files anew with nothing but their entries.

A forget schedules a checkpoint if the
write-ahead log is busy. `/agent/status` shows checkpoint and background cleanup progress.
The cleanup removes finished Add records that contain forgotten text. Records that pending
reviews need can stay until those reviews settle.

A message that could not be read yet
([Messages that wait](service.md#messages-that-wait)) can tell what you asked to forget
after it. Until it is read, the store keeps the words of your request sealed. When it is
read, the store carries the request out on what the message tells, and drops the words.

The store also keeps every saved message sealed until its requests to forget are carried out
and it is checked against what you forgot before. A restart in between goes on with that
work by itself. Then the sealed copy goes.

The store keeps Search records for its own checks. When a user's forget waits or runs, or
they have a forget on record, later Search records omit query and answer-choice text.

Chat plugins keep keyed hashes of your request for a week to recognize late
messages. While earlier turns can still arrive, they also keep an encrypted copy
of the request. The files are private to your account, in `~/.quotemem/forgotten`
and, if set, `$QUOTEMEM_STATE_DIR/forgotten`
([more on these files](agents.md#saving-and-recalling-turns)).

`quotemem delete-user` removes the user's data. A separate backup or export, a host agent's
transcript and a provider's records can still contain copies. Use an encrypted disk when
you need to protect the local data folder and its backups.

## When readers disagree

QuoteMem usually asks two readers first. If they disagree, it asks two
more, then a fifth if one more vote can settle the question. When you
say what to keep, two votes to take a whole memory need a second check.

- **Three alike decide.** If all five vote and no three agree, the middle
  answer on the scale “nothing”, “a part”, “all of it” decides.
- **A part needs its own votes.** If a reader says “a part”, the whole
  memory usually stays. For a whole topic, one such vote can be outweighed
  when all the other readers ask for the whole memory.

When a forget resumes, QuoteMem reuses the votes it saved. After a
restart it can ask again for a reading it kept only in memory.

For controlled comparisons, see `QUOTEMEM_FORGET_TIE` and
`QUOTEMEM_FORGET_WHOLE_THRESHOLD` in [Settings](configuration.md#settings).
They apply to votes on whole memories in broad requests. A prepared
request keeps its decision through confirmation.

### When QuoteMem asks you

QuoteMem may still ask a question, for example when

- too few readers answered to decide,
- they agree on taking a part but cannot agree on which part,
- two memories fit equally well, or two names may be the same person's,
- the change might also take something you asked to keep, or
- you ask for “my old address” and nothing says whether the only address
  on record is the old one.

### With nobody there

When a match would need a question, QuoteMem first tries the smallest
change the readers agree on. A later vote to leave the memory alone
counts against that change too.

Taking the whole memory needs all four readers to agree. If they ask
for a detail, they must also want what would be left without it, unless
nothing would be left. If they refuse a detail, the whole memory usually
stays. For a whole topic, four votes for the rest can outweigh that
refusal. An item you asked to keep in a list stays.

For “my old gym”, the memory itself must show that it is old.
“The user joined Birch Hall gym in May.” stays.

## Limits

**Look in Memories after a forget.** Rarely, it can take a fact you did not
ask about, or say “forgotten” while another memory still tells the fact.

- If a fact is missing, tell QuoteMem again in a new message. It counts as a
  new fact from you ([how this works](#when-something-is-said-again)).
- If a fact is still there, choose it in **Memories** and remove it.

What you will notice most:

- **It asks back.** QuoteMem often asks although your request seems clear. A
  question shows up to four choices. Ask again to reach the others.
- **A memory stays.** A memory you named can stay. The reply then says
  `incomplete` or that nothing matched. This happens more often with a whole
  topic or a month, such as “everything about events from August”.
- **A whole topic can take several requests.** QuoteMem starts with the
  search results and nearby memories, aiming to read at least 60 if there
  are that many. It goes on in groups until two groups in a row name no
  match, it runs out of time, or the readers stop answering. If it stops
  early, the reply gives the counts. If the rest may hold a match, it asks
  you to send the same request again. One request takes at most 512 memories
  and sentences. The reply names what is left, and the same request takes the
  next ones.

  Use the same words in the same chat within 24 hours. QuoteMem then goes on
  where it stopped. It reads only what it has not checked, what is new or
  changed, and what stayed because a reader or your answer left it. A request
  in other words, in another chat or after 24 hours starts from the beginning.
  The console, its page and its assistant, counts as one chat.
- **Not every place is checked.** Many messages can stand near the fact.
  QuoteMem reads each sentence that has at least half of the fact's words and
  that no memory quotes, up to 512 in one request. Of the others it reads the
  nearest ones, and more while it still finds something. One request hides at
  most 192 such sentences. The reply says how many places it checked and how many
  it did not. The same request reads on, as for a whole topic. Search for the
  fact to make sure.
- **`incomplete` although all is gone.** This happens when a reader gave no
  answer or the time ran out. Search for the fact to make sure.
- **Two things in one sentence.** If one sentence names two things, such as
  “Forget my locker number and my shoe size”, QuoteMem often forgets only one
  of them, even when the reply says “forgotten”. Ask for one thing in each
  sentence.
- **One detail of a memory.** QuoteMem may ask for the exact words or offer
  only the whole memory or nothing. Choose nothing to keep the memory. This
  happens with a place or thing right after the verb, such as the trail in
  “I walk the Silver Heron Loop on Sundays”.
  If most readers take two details for one, both go: “Forget what I paid” can
  take all of “I paid Ana 720 euros”.
- **“No longer”.** If you say that something is no longer true and ask to
  forget it, a new memory can stay that says it ended.

Some other things to know:

- If no memory holds what you want to forget, nothing is forgotten. The words
  stay readable in **Original text** and Search, and so does your request. The
  same goes for a request that QuoteMem does not carry out. If one message asks
  for several things, only the words of those that were forgotten are hidden.
- Another wording or a translation of the fact can stay in an earlier
  message without being named. Check **Original text**.
- Words next to the forgotten ones can be hidden in **Original text** too,
  also single words in old messages that you import after a forget.
- A request that only points back, such as “forget that too”, can find
  nothing. Name the thing you mean.
- If you forget one thing and tell a new one in the same sentence, check that
  the new one was saved. The reply to the save reports what was left out.
- QuoteMem is made mainly for English. Most everyday requests in Chinese work,
  but it asks back or leaves a memory in place more often.
- With more than a thousand memories, saving a message that asks to forget
  something can take two to four minutes.
- When you resume or import a chat, an unfamiliar wording or translation can
  still reach a model. Tools connected only through MCP keep their own
  history. Start a new chat to leave it behind.
