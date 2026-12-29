# Forgetting

Ask QuoteMem to forget a fact, a name or everything about someone. You can ask in chat,
choose a memory in the console, or prepare and confirm a forget through the API.

QuoteMem looks for matching memories and sentences. It can remove one detail,
ask you to choose or tell you what it left in place. Even a verified change
covers only the matches it checked. Check **Memories** and **Original text**
for [other copies](#limits).

If two memories share a sentence, QuoteMem can remove one and keep the
other. Open the surviving memory in **Memories**. You may see a shorter
quote or a note that the original words were removed at your request.
The statement stays readable even when the quote is gone.

If you and your cousin both drive the school van, forgetting who else
drives it can leave your own words about driving it intact. If both
checks of a memory find it outside your request, a matching detail
alone cannot change it. A shared verb or object can still make it hard
to tell two facts apart.

A Chinese word spelled separately in a memory can show where the word
starts. If the first character also looks like a particle, it can stay
visible when the memory gives only a translation or the word runs into
other words without a break.

When you forget both memories together, QuoteMem can hide words that
belong to both. A name and a description can also share one memory.
When you ask to forget the whole subject, QuoteMem checks whether the
assistant copied both into its reply. If it finds a copy and leaves
the words readable, the result points to the reply. A reply that gives
the same name to someone else’s belongings can stay readable.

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

If you say an activity ended and ask to forget it, a short quote of the
activity alone need not keep the old memory. The news that you stopped
can stay. If you add a different fact in the same sentence, QuoteMem
can keep it when it has its own quote and the readers agree it should stay.

Check the reply for other memories and passages that may still tell the fact.
After you pick a line, a passage that only shares words with it counts
as unchecked. Review those passages in **Original text**.
A question can show a sensitive memory. The result counts it without quoting it.
If you meant that memory, you can select it in **Memories**.
When you reopen a result or choose **Forget this too**, QuoteMem looks up the
other listed memories again. It shows their current wording and counts any
that are now sensitive without showing their text. If the lookup fails,
reopen the result to try again. The result keeps only the IDs for that lookup.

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

For a single ID, the model can also check earlier messages that use different
words. After word matches, the first 40 places can include up to 10 sentences
from short messages that state one fact close to the selected memory. The model must
still find a repeat.

Check the result even if the memory is gone. A quote can stay intact if
another memory needs it. When both memories cite the same words, even
with different punctuation at the edge, check the reply for the memory
that keeps them readable. If a remaining clause names a past relationship
or says someone else performed the action, QuoteMem can ask readers
whether the surviving text still supports the memory.

Without a model, QuoteMem hides only the words it
can locate safely. Check `remains` for `unchecked` passages. Ask by statement
to check the fact across messages.

To delete the messages themselves, or a whole conversation, see
[Delete memories and conversations](service.md#delete-memories-and-conversations).

## How QuoteMem reads a request

When a sentence looks like a forget request, QuoteMem asks a model whether it is a request
and which words say what to forget. The model must ground its answer in the words it was
given. A forget by statement can use that reading to choose what to look for. Ask for a
specific fact when you want to keep other facts about the same person or thing.

When the reader sees a mask, its quote must include the complete mask and
enough visible context to locate it once. Spaces and punctuation alone
give no context. A block of mask signs typed into the message cannot
identify a hidden value.

You can list examples after a whole subject. “Forget everything about my boat,
including its name and color” asks to forget the boat. “Forget the color of my
boat” asks to remove only the color. Naming the boat and its builder
separately can give you two results. A second sentence like “Forget all
of it” can still get a separate answer if the readers disagree. Ask once
and check the result before asking again.

Put each request in its own sentence. QuoteMem can carry out one while it
asks about another. Other facts in the message can still be saved. Check
[each result](service.md#forget-replies) and the save report. The console
assistant takes one request per message.

When two people share a sentence about something that ended, standard and
full review can check the whole statement against the news alone. Fast
review can leave it out when the change is only implied.

### Answer a question in chat

Answer in your next message in the same chat, within ten minutes. If
QuoteMem asks for a detail, name it. If it offers numbered choices, read
what each choice does. There are up to four, and one more that changes
nothing. If two choices read alike, look for the sentence they come
from. If that too is the same, look for the date. For two messages on
the same day, the time can tell them apart.

- For one memory, you may see the words you would keep, an option to
  leave it alone, or an option to remove it all. Pick one number.
- For separate memories, you can give several numbers together.
- You can say in words which choice you mean, such as “the one I gave
  Ines”. It then does what the number of that choice does.

If your answer is unclear, the same choices come back. If the model cannot
read your answer, the question stays open. Try again or give a number. A
number needs no model to tell which choice you mean. The ten minutes
still count from the first question.

If a plugin cannot reach the service, it queues your answer with the question.
Your next message can then start a different topic. The time limit still applies.

If time runs out or a choice can no longer be shown, the question ends.
Writing about something else ends it too. The memories you were asked
about stay. Ask again if you still want them gone.

The reply says if part of your request is already done. If it asks which
of several memories you mean, they all wait for your answer.

### When nobody can answer

Only [a live turn](service.md#forget-replies) can get a question during an Add.
A rebuild keeps the same rule. A number sent by a plugin with its own turn
key, a versioned source or an unattended batch cannot select a chat choice.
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

A sentence can also support a memory you keep. If the remaining words
only describe a past relationship, QuoteMem needs a reader to check
whether they still support a current one.

If one memory contains both the detail you named and a fact you want
to keep, check the proposed wording. Choose the whole memory only
if you want both facts removed.

You can name several items in a list to remove or keep. For example, try
“Forget the herbs I grow, keep mint and chives.” Readers must agree on
each item to remove and leave the named items alone. For two items
separated by a comma, QuoteMem can check whether the original message
lists them with “and”. If items share a word, as in “red and green socks”,
QuoteMem may ask or leave the memory alone.

The words of a message can be in a different order from their translation.
For example, a distance can come after the place in the message and before
it in the memory. QuoteMem can remove the distance from both when readers
match the phrases. If you asked to keep the place and the words cannot be
separated, the memory can stay.

When you ask to forget a name, QuoteMem can keep the other facts by referring
to the person as “someone” or the place by its kind, such as “a hospital”.
For example, “Forget which hospital I work at” can leave “The user works
at a hospital in Bristol.” If the hospital name has its own quote and
the readers say to keep the city, the whole memory can stay when they
cannot agree on a shorter version.
When a sentence gives the person's relationship to you alongside the
name, QuoteMem can keep that relationship and what the person did.
This can also work for lowercase initials when the same message introduces
the person by their relationship and uses those initials again as the
subject of a complete sentence.
In a later memory, “Dr. Lee” can become “someone” without the title.

When you ask to forget both names of a pet, a second pet mentioned
later in the same sentence can keep its own name. If either name
appears again in that part of the sentence, QuoteMem may leave the
memory unchanged. A place next to the nickname can still go with it.

A memory that only gives a name can go with the only fact that uses it
when readers agree on both. If the name has separate choices for earlier
versions or belongs to a correction, those choices stay together.

After you [merge two cards](cli.md#correct-who-a-memory-is-about), asking
to forget the whole person covers both spellings. If you split a card into
two people with the same name, check the details in any question before
choosing one. Undo cannot bring back a forgotten fact or name. Forgetting
the whole person ends the option to undo.

A name request follows confirmed links to the same person. QuoteMem tries to keep
other people’s facts. It flags unresolved name corrections and similar
spellings in Search, even in messages that produced no memory. If a
spelling might name the same person,
the result is `incomplete`. Check the spellings in `possible_matches`.
To include one, ask again using that spelling, for example “Forget
Maxx's name.” Review the proposed changes before confirming.

Deleting the message that introduced a name can still leave that name in another
memory. For instance, “My partner May teaches singing” and “May is my partner”
can each keep May as the name of the same partner. A date such as “in May”
cannot establish that.

## What verification checks

A verified change covers the memories and passages selected for removal. Other
wording can escape the search. If the reply mentions sentences outside the review,
check **Original text**. A request that changed nothing can itself remain readable.

When you remove a memory by ID, a reply can mention both an activity and
its location without saying who took part. If QuoteMem finds that overlap,
it keeps the reply and links to it in the result for you to check.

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

When you confirm a conversation forget, QuoteMem can mark unsent turns of
that conversation as skipped even in a paused import. It checks before
sending a batch and again when a refused batch returns to the queue.
If you forget a fact, the import checks for it as it reads
each conversation. It does not open waiting files to look for the fact.

Later Adds still go through QuoteMem's rules for forgotten facts. A close restatement can
go to review. The model that reviews an Add can receive the forgotten
statement for comparison, with recognised private values masked. After a name forget, QuoteMem can
withhold the name and keep the rest of a new fact, or leave the fact out if it needs the name.

In the `agent` Add mode, review can treat your own direct statement as a
new fact if it is [dated after the forget](architecture.md#words-used-here).
QuoteMem checks both the message date and when it arrived. Importing an
older message today does not give it today's date. You can also give a name
again. The earlier messages stay masked.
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
passage. When separate sentences each support the same repeated fact,
both can go to **Waiting for your decision**, even in different languages.
A vote can mistake another person's action for yours. When the source
clearly gives them the action, QuoteMem can keep their sentence even if
it rejects a memory that says you did it. For example, after you forget
a purchase, another buyer's price can stay with their item. If you
bought it together or the sentence leaves out who bought it, the vote
can still hide it. A name at the start of a sentence can also go to
**Waiting for your decision** if nothing else identifies the buyer.
If the first word could be a name or describe how someone acted,
a copied price can stay in the next sentence. Check **Original text**
after a late import.

A sentence with news can still keep a forgotten detail.
The vote also covers a denial in other
words, such as “I avoid coffee” after “I never drink coffee”.

If the provider refuses these questions again and again while it answers others, the words decide.
A value in another message cannot supply a missing value in this one.
Two direct statements of the same field with different numbers of the
same length can stay apart without a vote. Both quotes must name the
field as the memory does. A different number elsewhere in a sentence
cannot rule out a repeat. A translation can still need review.
A text that says half of the forgotten words, or shows the forgotten value, or that the review
took for the forgotten fact, is hidden and waits
under [**Waiting for your decision**](service.md#review-held-items) in **Memories**.
The others stay.

If you only named a thing ("Forget my job."), there is no fact to compare. The readings alone
decide whether a text tells something about it, for a message and for a memory. QuoteMem asks
only when the text shares a word with the name that you gave. What you say after the forget is new:
"I still have debts from the casino." stays after "Forget my gambling debts." It is asked about
only when it says most of the name again.

Each vote starts with two model calls. QuoteMem can skip a whole group of passages
when all of them clearly refer to someone else or contradict the forgotten fact.
It still asks about a group if the review model flagged a repeat or any passage
needs a vote. When one passage needs a second check against several forgotten facts,
the readers can answer together in each call. Each fact keeps its own vote.
An Add with no possible repeat needs no such calls.

A memory goes with the last words that show it, and comes back with them if you decide to keep
these. QuoteMem does not ask about them again unless you forget something else later.

Messages in an imported chat between people cannot request a forget. Neither
can a message that stays undated. Both rules still apply when you rebuild.
In an AI chat, your words can request a forget if they have a date, including
one [supplied with `--day`](chat-file.md#times) or taken from another message.

When you [import old chats](service.md#import-past-conversations) or a message arrives
late, QuoteMem looks for the words, names and codes it forgot. It masks
matches before sending the text to a model or saving it. An item and price copied
from the purchase can lose just the price. For example, after forgetting
“I bought a kettle for 35 pounds on Tuesday”, an older message can read
“The kettle for [withheld] broke after a week.” Writing “£35” or
“35.00 pounds” for the same item can count as the same price. With a
different spelling, QuoteMem looks for a past tense such as “broke” or
“failed” after the amount. It can leave “£35 leaks” readable because an
ending in “s” could also indicate a payment schedule such as “£35 instalments”.
An ambiguous amount or a different currency does not match. If your message about
the break is dated after your request, it can keep the price even when
both messages arrive in an import. The price also stays when the preceding
text identifies the same item as someone else’s purchase. A plan or a
question about buying it does not establish a new owner. The same checks
apply after a rebuild.

The journal keeps a sealed record of whether the source confirmed the price.
A copy of the original purchase
still follows the rules for [telling a fact again](architecture.md#words-used-here).

If you named something of your own (“my job”), QuoteMem can hide a whole
clause that names it. For a person, place or thing (“Dana”, “my dog”), it
can hide a clause of yours that starts with the name. If you forget Dana,
the rent can stay in “Dana moved in and the rent is 900 euros.” Without
“the” before “rent”, QuoteMem can hide the whole sentence. In a question
or elsewhere in the clause it can hide just the name, as in “I live in Leeds
with [withheld].” You can restore a clause from your own messages under
**Waiting for your decision**. That option is unavailable for an assistant's
reply.

A sentence that tells the fact in other words can reach your chat and
embedding providers. QuoteMem can ask readers to check a sentence with
enough words in common or a similar meaning. They can miss a match,
especially in another language. Check **Original text** and Search after
import. If you forget something while an import still runs, QuoteMem checks
the waiting conversations when their turn comes.

[Moving the whole data folder](service.md#move-a-data-folder) keeps the
record of what you forgot. A fresh store or a user whose memories were
all erased has no such record. Restoring an older backup can bring back
a forgotten fact.

During prepare, QuoteMem records the secrets it recognizes and the identifiers it finds in
the text the forget will remove. Identifiers are tokens or groups of digits. A token or group
qualifies if it has at least eight characters after normalization and contains an `@` or at
least four digits.

Only these values enter the repeat filter. QuoteMem masks them in requests to its model
providers and withholds them when they appear again. In the `agent` Add mode, the filter
allows your own messages [dated after the forget](architecture.md#words-used-here).
Names and whole sentences follow the checks above.

## Forget an address, a number or a key

Name the value, for example “Forget that my work address is dana@mail.example.org”.
You can do this in chat, through a plugin's forget tool, with
[`quotemem forget --statement`](cli.md#review-and-confirm-a-forget) or in
**Memories**. Your shell can keep command arguments in its history. Use
**Memories** for a secret. QuoteMem can find a value saved before you
turned [privacy data](configuration.md#privacy-data) off. Capitalization in
an email address and spaces or punctuation in a phone number do not matter.
Keep the same country code.

With privacy data off, QuoteMem checks your messages and memories for the value.
If it finds the value, it uses it for the request. Otherwise it uses the
marker and the other words. The request text shows only the marker.
The preview and reply mask recognized values. See
[The sweep report](#the-sweep-report) for what a preview can show with privacy data on.

- A memory saved while privacy data was off says only `[redacted email]`. QuoteMem cannot tell
  whose address that was. Name such a memory another way, or remove it in **Memories**.
- An address or a number is taken from the memories the forget names. Another memory that holds
  it stays, is named in the answer, and the answer is `incomplete`. A secret can be removed from
  other memories too ([Kept secrets](#kept-secrets)).
- With privacy data off, the local service can match “Forget that” to a
  value in the preceding message even after a restart. It keeps keyed
  fingerprints of that message and its values for the chat and the request.
  It can find two values in separate messages. It checks only messages and
  memories that survive from the first reading. If it cannot match the whole
  message, it uses the marker. Write the value again if the result is unclear.
  See [what the plugin queues](configuration.md#privacy-data).
- A program that sends your message with `/memory/add` alone, without `/memory/forget/read`
  before it, has it saved with the marker first. That forget goes by meaning.
- A plugin masks values it recognizes before sending them to
  [a service on another computer](configuration.md#a-service-on-another-computer).
  That service cannot match the value from the marker. Name the memory another way.

## Kept secrets

A memory may call a password by another name. If QuoteMem removes words
from its source and the readers leave the memory in place, check the
reply for it. If part of a recognized value stays readable, the reply
can flag the remaining pieces. A nearby label alone cannot authorize
removal. Other changes in the same request can have their own sources.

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
A later statement can be kept under the rules above. With kept secrets on,
answers carrying stored text mask the values while their sweep runs. Long
values also stay masked for eight days from the time they were marked.
To take every kept value out at once and keep the memories, turn the setting off and
[remove it for good](configuration.md#remove-for-good-what-was-kept).
After eight days, registry cleanup removes the encrypted value and retains
its digest. It clears the encrypted list of other memories the sweep removed
once the sweep has finished and its record is over eight days old.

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

When you remove all kept values, QuoteMem checks unused space even after a
rewrite. A value in a live entry, such as digits in an order number, cannot
explain a second copy in unused space.

A forget schedules a checkpoint if the
write-ahead log is busy. `/agent/status` shows checkpoint and background cleanup progress.
The cleanup removes finished Add records that contain forgotten text. Records that pending
reviews need can stay until those reviews settle.

If an earlier [message is waiting](service.md#messages-that-wait),
QuoteMem can keep a sealed copy of your request to check against it.
A request that only points back, such as “Forget that”, leaves no such
copy. Name the fact you want removed.

New memories from those unread passages wait for the first check of the
saved request. If that check fails, they can appear while QuoteMem retries.

The store also keeps every saved message sealed until its requests to forget are carried out
and it is checked against what you forgot before. A restart in between goes on with that
work by itself. If a forget interrupts a waiting save, the service keeps the
same sealed request until it can check the messages again. Deleting the user
removes it. Once the checks finish, the sealed copy goes.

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

For example, “Forget who I pick berries with” repeats the activity.
When the memory and your original words both put “berries” before the
phrase naming your companion, readers can vote on that phrase alone.

If the provider goes offline after QuoteMem saves a chat message with a
forget request, QuoteMem retries the request in the background. You can
leave the chat. A question still needs your answer.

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
Even then the memory can stay if it is unclear which fact you meant.
Agreement on one detail can remove just that detail. For example, “Forget Thai”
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
  you to send the same request again. If more than 512 changes are approved,
  QuoteMem makes them in batches, including changes to messages.

  If you typed the request in **Memories**, select **Continue search**
  before closing the dialog. It prepares a new preview. Check the proposed
  changes and confirm them separately.

  Otherwise use the same words in the same chat within 24 hours. QuoteMem goes on
  where it stopped. It reads only what it has not checked, what is new or
  changed, and what stayed because a reader or your answer left it. A request
  in other words, in another chat or after 24 hours starts from the beginning.
  The console page and its assistant count as one chat.
- **Not every place is checked.** Many messages can stand near the fact.
  QuoteMem reads each sentence that has at least half of the fact's words and
  that no memory quotes, up to 512 in one request. Of the others it reads the
  nearest ones, and more while it still finds something.
  The reply counts places left on later pages and unquoted sentences that
  the search skipped. It counts a sentence skipped both ways once.
  A check of new messages at confirmation cannot close a gap in the preview.
  The same request reads on, as for a whole topic. Search for the
  fact to make sure.
- **Several requests.** For “Forget my locker number and my shoe size”,
  check that both are gone. The reply warns when it cannot link some words
  to a decision. If it missed an item, ask for it separately.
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
- When QuoteMem understands “Forget that” as a request about the previous
  message, it uses the words you referred to when checking what to remove.
  If you get no reply or nothing matches, name the thing you mean.
- If you forget one thing and tell a new one in the same sentence, check that
  the new one was saved. The reply to the save reports what was left out.
- If a request in another language needs clarification, use the words
  from the memory.
