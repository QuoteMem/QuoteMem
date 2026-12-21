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
open that memory and decide whether to remove it too.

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
nothing.

- For one memory, you may see the words you would keep, an option to
  leave it alone, or an option to remove it all. Pick one number.
- For separate memories, you can give several numbers together.

If you write about something else, the question ends and the memories it
asked about stay. Ask again if you still want them gone. While the question
is open, they stay visible. A part of the request that was clear can
already be gone. The reply then says so.

### When nobody can answer

An import, a conversation sent as a whole and a message dated more than 30
days from when it arrives have nobody who could answer. QuoteMem then asks
nothing. It reads what is in doubt once more and does what most readings
agree on. Removing a whole memory needs more agreement than taking out a
detail. What still isn't clear stays, and the result names it. For your own
scripts, set `QUOTEMEM_UNATTENDED=1` for the service or send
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
also be after it. It must state the fact directly. The same rule applies when your own
words give a name again. A reviewed repetition in an assistant reply or
tool result can be hidden without hiding the other sentences.

When you [import old chats](service.md#import-past-conversations) or a message
arrives late, QuoteMem removes forgotten details it recognises before sending
the text to a model or saving it. A fact can still come back in other words,
especially in another language. Check Search after import. A fresh folder
has no record of what you forgot in the old one.

During prepare, QuoteMem records the secrets it recognizes and the identifiers it finds in
the text the forget will remove. Identifiers are tokens or groups of digits. A token or group
qualifies if it has at least eight characters after normalization and contains an `@` or at
least four digits.

Only these values enter the repeat filter. QuoteMem masks them in requests to its model
providers and withholds them when they appear again. In the `agent` Add mode, the filter
allows your own messages with a timestamp and receipt time after the forget. Names and
whole sentences follow the name and fact checks above.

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

In chat, a sweep covers values in the text the forget withholds or marks, in the memories
it removes, and in details it takes out when it rewords a memory. A value stays if its
only match is in a memory the forget hides from reads.

The sweep uses both the message time and the time the service received it. If either
comes before the forget, matching values are withheld even when the message is saved later.
A later statement can be kept under the rules above. With kept secrets on, answers carrying
stored text mask long forgotten secrets for eight days and short ones while their sweep runs.
The registry keeps the forgotten value encrypted for eight days and then retains its digest.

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

QuoteMem clears deleted bytes in its SQLite files. A forget schedules a checkpoint if the
write-ahead log is busy. `/agent/status` shows checkpoint and background cleanup progress.
The cleanup removes finished Add records that contain forgotten text. Records that pending
reviews need can stay until those reviews settle.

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

## Four-reader ties

For a linked memory in a broad request, three of four votes normally
authorize whole removal. When two readers choose the whole memory, the
default is to take a smaller supported edit and report what remains.
The edit needs a vote for the detail and a precise match in its source.
If no such edit is available, the disputed memory stays. An independently
approved source passage still has its own decision.

For controlled comparisons, set these environment variables on the service
before starting it. The release defaults require no configuration.

| Variable | Default | Options |
| --- | --- | --- |
| `QUOTEMEM_FORGET_TIE` | `smaller` | `smaller` takes the supported detail, `whole` permits whole removal, `none` grants no change from the tie alone. |
| `QUOTEMEM_FORGET_WHOLE_THRESHOLD` | `3` | `2` makes two votes sufficient for whole removal, so the tie setting has no effect. |

Unknown values fall back to each setting's default. These options leave
existing protections, limits and source checks in force. A prepared request
retains its decision through confirmation.

## Limits

**Look in Memories after a forget.** Rarely, it can take a fact you did not
ask about, or say “forgotten” while another memory still tells the fact.

- If a fact is missing, tell QuoteMem again in a new message. It counts as a
  new fact from you ([how this works](#when-something-is-said-again)).
- If a fact is still there, choose it in **Memories** and remove it.

What you will notice most:

- **It asks back.** QuoteMem often asks although your request seems clear. A
  question shows up to four choices. Ask again to reach the others. Through a
  plugin, an answer in other words than a number counts as a new message.
- **A memory stays.** A memory you named can stay. The reply then says
  `incomplete` or that nothing matched. This happens more often with a whole
  topic or a month, such as “everything about events from August”. QuoteMem
  reads about 60 memories for such a request. Send it again, or remove the
  rest in **Memories**.
- **`incomplete` although all is gone.** This is common, above all with
  thousands of memories. Search for the fact to make sure.
- **Two things in one sentence.** If one sentence names two things, such as
  “Forget my locker number and my shoe size”, QuoteMem often forgets only one
  of them, even when the reply says “forgotten”. Ask for one thing in each
  sentence.
- **One detail of a memory.** QuoteMem may ask for the exact words or offer
  only the whole memory or nothing. Choose nothing to keep the memory.
- **“No longer”.** If you say that something is no longer true and ask to
  forget it, a new memory can stay that says it ended.

Some other things to know:

- If no memory holds what you want to forget, nothing is forgotten. The words
  stay readable in **Original text** and Search, and so does your request.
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
