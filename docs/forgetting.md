# Forgetting

Ask QuoteMem to forget a fact, a name or everything about someone. You can ask in chat,
choose a memory in the console, or prepare and confirm a forget through the API.

QuoteMem checks each memory and sentence separately. It can remove one detail,
ask you to choose or tell you what it left in place. Check the
[result](#limits) before you rely on it.

If two memories share a sentence, forgetting one leaves the other in the
list, in Search and on the map. Open the surviving memory to see its quote.
You may see a shorter quote or a note that the original words were removed
at your request. The statement stays readable even when the quote is gone.

Your chat tool keeps its own transcript. See
[Resuming a chat after a forget](agents.md#resuming-a-chat-after-a-forget).

## Before you confirm

Read the preview in **Memories**. Check which memories will go and
how the others will read. A request in chat can take effect directly.

Suppose your favorite color changed from turquoise to lavender.
Ask to forget turquoise to keep lavender. Ask to forget lavender
alone and turquoise stays in the past. To remove both, name both.
Removing a memory in **Memories** removes its earlier versions too.
A correction to a mistake works differently. Removing the correction
also keeps the mistaken version out of view.

Check the reply for other memories and passages that may still tell the fact.
A question can show a sensitive memory. The result counts it without quoting it.

A request can hide words even if no memory quotes them. For example,
“No memory was forgotten. Words in 1 message are hidden.” means the change
was in **Original text**.

The preview lists [photos](service.md#photos-on-memories) to delete and
photos needing review separately. Forgetting a person deletes the whole
photo from QuoteMem when that person is tagged. Other tags do not keep it.
Separate copies of the picture remain where you saved them.

## Forget one memory by ID

[Prepare by ID](service.md#forget-replies) to remove a memory and block later
copies. By default QuoteMem can ask a model to check related facts. Add
`"local_only": true` to use only stored text and vectors.

Check the result even if the memory is gone. A quote can stay intact if
another memory needs it. Without a model, QuoteMem hides only the words it
can locate safely. Check `remains` for `unchecked` passages. Ask by statement
to check the fact across messages.

To delete the messages themselves, or a whole conversation, see
[Delete memories and conversations](service.md#delete-memories-and-conversations).

## How QuoteMem reads a request

When a sentence looks like a forget request, QuoteMem asks a model whether it is a request
and which words say what to forget. The model must ground its answer in the words it was
given. A forget by statement can use that reading to choose what to look for. Ask for a
specific fact when you want to keep other facts about the same person or thing.

Put each request in its own sentence. QuoteMem can carry out one while it
asks about another. Other facts in the message can still be saved. Check
[each result](service.md#forget-replies) and the save report. The console
assistant takes one request per message.

### Answer a question in chat

Answer in your next message in the same chat, within ten minutes. If
QuoteMem asks for a detail, name it. If it offers numbered choices, read
what each choice does. There are up to four, and one more that changes
nothing. If two choices read alike, look for the sentence they come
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

Only [a live turn](service.md#forget-replies) can get a question during an Add.
For a script that cannot answer, use [unattended mode](configuration.md#settings).
See [how QuoteMem decides](#with-nobody-there) in that case.

## Prepare and confirm

[Prepare](service.md#forget-replies) shows what would change. Review the plan
and confirm within ten minutes. A statement confirmation checks for messages
and memory changes saved since the preview. If the plan grows, review it again.

`verified` means the checks passed. An `incomplete` result with `remains` is
final for that confirmation. Some changes may already have taken effect.
If `account.review_pending` is true, QuoteMem has saved a message check
and will retry it even after restart. Local-only requests skip model checks.
If confirmation is still
in progress or the connection was lost, resend the same confirmation.
A statement receipt expires 24 hours after the verdict. While it lasts,
sending the same confirmation again returns the recorded result.

After a restart, check the result before preparing another plan.
The service resumes confirmed selections and conversation deletions.
It checks for interrupted work every 30 seconds. If a fault persists,
the pause can double from one check to 128 checks.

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

You can name several items in a list. If the items share a word, as in
“red and green socks”, QuoteMem may ask or leave the memory alone.

When you ask for a name, QuoteMem can keep the other facts by referring
to the person as “someone” or the place by its kind, such as “a hospital”.

A name request follows confirmed links to the same person. QuoteMem tries to keep
other people’s facts. It flags unresolved name corrections and similar
spellings in Search, even in messages that produced no memory. If a
spelling might name the same person,
the result is `incomplete`. Check the spellings in `possible_matches`.
To include one, ask again using that spelling, for example “Forget
Maxx's name.” Review the proposed changes before confirming.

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

In the `agent` Add mode, review can treat your own direct statement as a
new fact if it is [dated after the forget](architecture.md#words-used-here).
This includes giving a name again. The earlier messages stay masked.
“Please stop bringing up my swimming lessons” mentions a fact without
teaching it again. An assistant or tool can repeat a fact too. QuoteMem
can hide that sentence and keep the others.

QuoteMem asks readers whether a passage repeats a forgotten fact. This
includes facts the review model flagged as repeats. Two matching answers
decide. If they differ, QuoteMem asks two more readers and, if needed, a
fifth. Without agreement it hides nothing more on that vote. An unresolved
check on a concurrent Add can leave a forget `incomplete`.
[Early Search](architecture.md#reading) has its own checks.

The vote sees only the words of the forgotten fact that also appear in
the passage. A second question can check whether the fact covers the whole
passage. A sentence with news can keep a forgotten detail, as in “The kettle
for 35 pounds broke after a week.” The vote also covers a denial in other
words, such as “I avoid coffee” after “I never drink coffee”.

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

Each vote starts with two model calls. An Add with no possible repeat needs none for this check.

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
allows your own messages [dated after the forget](architecture.md#words-used-here).
Names and whole sentences follow the checks above.

## Forget an address, a number or a key

Write it: “Forget that my work address is dana@mail.example.org”. This works in chat, through
the forget tools of the plugins, with `quotemem forget` and in **Memories**, also while
[privacy data](configuration.md#privacy-data) is off and the value was saved before you turned
it off. Capitalization in an email address and spaces or punctuation in a phone
number do not matter. Keep the same country code.

With privacy data off, QuoteMem checks your messages and memories for the value.
If it finds the value, it uses it for the request. Otherwise it uses the
marker and the other words. It keeps only the marker in the request record.
The preview and reply mask recognized values. See
[The sweep report](#the-sweep-report) for what a preview can show with privacy data on.

- A memory saved while privacy data was off says only `[redacted email]`. QuoteMem cannot tell
  whose address that was. Name such a memory another way, or remove it in **Memories**.
- An address or a number is taken from the memories the forget names. Another memory that holds
  it stays, is named in the answer, and the answer is `incomplete`. A secret can be removed from
  other memories too ([Kept secrets](#kept-secrets)).
- With privacy data off, the local service can match “Forget that” to
  the preceding message in the same chat for ten minutes. It holds the
  value in memory. After a restart it has only the marker. Write the
  value again. See [what the plugin queues](configuration.md#privacy-data).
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
The registry also encrypts the list of other memories the sweep removed.
It clears the list after eight days once cleanup is complete.

### The sweep report

A forget answer hides the full value. A prepare can show its kind and the last four
characters of a value of at least 16 characters. If present,
`secrets.also_forgotten` lists other matching memories. Each entry has
`memory_id`, the masked `statement` and `via: value`.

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

If an earlier [message is waiting](service.md#messages-that-wait),
QuoteMem can keep a sealed copy of your request to check against it.
A request that only points back, such as “Forget that”, leaves no such
copy. Name the fact you want removed.

The store also keeps every saved message sealed until its requests to forget are carried out
and it is checked against what you forgot before. A restart in between goes on with that
work by itself. Then the sealed copy goes.

The store keeps Search records for its own checks. When a user's forget waits or runs, or
they have a forget on record, later Search records omit query and answer-choice text.

For copies outside this store, see [plugin files](agents.md#saving-and-recalling-turns).
A backup, export, host transcript or provider record can still contain the
words. Use an encrypted disk to protect the data folder and its backups.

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

To take a doubtful memory whole, four readers must agree on the whole.
Agreement on one detail takes just that detail. For example, “Forget Thai”
can leave Mexican and vegetarian restaurants in the same list. If the
readers find that the request covers every item, the whole list can go.
A correction such as “The mixer is Oak, not Elm” can go in one piece
when you ask to forget the mixer.

For “my old gym”, the memory itself must show that it is old.
“The user joined Birch Hall gym in May.” stays.

## Limits

**Check Memories and Original text.** A reader can mistake two details for
one and remove both, or miss a copy even when the reply says “forgotten”.
If a fact is missing, you can
[tell it again](#when-something-is-said-again). If a memory still tells
the fact, select it in **Memories**. To reach a match outside a list of
[choices](#answer-a-question-in-chat), ask for it by name.

- **A whole topic can take several requests.** QuoteMem starts with the
  search results and nearby memories, aiming to read at least 60 if there
  are that many. It goes on in groups until two groups in a row name no
  match, it runs out of time, or the readers stop answering. If it stops
  early, the reply gives the counts. If the rest may hold a match, it asks
  you to send the same request again. One plan holds up to 512 proposed changes,
  including changes to messages. A memory can have several proposals.

  Use the same words in the same chat within 24 hours. QuoteMem then goes on
  where it stopped. It reads only what it has not checked, what is new or
  changed, and what stayed because a reader or your answer left it. A request
  in other words, in another chat or after 24 hours starts from the beginning.
  The console page and its assistant count as one chat.
- **Not every place is checked.** Many messages can stand near the fact.
  QuoteMem reads each sentence that has at least half of the fact's words and
  that no memory quotes, up to 512 in one request. Of the others it reads the
  nearest ones, and more while it still finds something. One request hides at
  most 192 such sentences. The reply says how many places it checked and how many
  it did not. The same request reads on, as for a whole topic. Search for the
  fact to make sure.
- **Several requests.** For “Forget my locker number and my shoe size”,
  check that both are gone. If one remains, ask for it separately.
- **One detail of a memory.** QuoteMem may ask for the exact words or offer
  only the whole memory or nothing. Choose nothing to keep the memory. This
  happens with a place or thing right after the verb, such as the trail in
  “I walk the Silver Heron Loop on Sundays”. Check the proposed wording
  before you confirm.
- **“No longer”.** If you say that something is no longer true and ask to
  forget it, a new memory can stay that says it ended.
- A no-match reply can still count hidden replies to the request. Check
  **Original text** and Search for what remains, especially when one
  message contains several requests.
- Check translations and other spellings in **Original text** too.
- A request that only points back, such as “forget that too”, can find
  nothing. Name the thing you mean.
- If you forget one thing and tell a new one in the same sentence, check that
  the new one was saved. The reply to the save reports what was left out.
- If a request in another language needs clarification, use the words
  from the memory.
