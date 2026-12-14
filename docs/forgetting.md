# Forgetting

Ask QuoteMem to forget a fact, a name or everything about someone. You can ask in chat,
choose a memory in the console, or prepare and confirm a forget through the API.

A forget removes matching memories from Search, History, Provenance and the memory list.
It also withholds the words that supported them. When a memory can keep its other facts
with a valid quote, QuoteMem can reword it or withhold only the relevant part of the quote.

Your chat tool keeps its own transcript. OpenCode, DSH, Gemini CLI and
OpenClaw can mask matching text on the way to the model when the
[required hooks and permissions](agents.md#resuming-a-chat-after-a-forget)
are available and the local service answers in time. An MCP-only connection
leaves the tool's history in place. Start a new chat to leave it behind.

## Before you confirm

Read the preview, especially when a sentence contains several facts or
names several people. QuoteMem can keep a companion's part of a shared
memory. If other facts have to go too, the answer identifies the affected
memories. Check that a replacement value is still there. If several old
values fit, specify which one you mean.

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

> When you save a message with an Add, a sentence that QuoteMem recognizes as a forget
> request does not become a memory of its own. Facts stated outside that request can
> still be saved. This rule never refuses a fact that gives your own name. New memories
> that quote an unsettled request stay out of recall for up to 30 minutes.

A plugin can recognize "Please forget my cat's name" and send it as a forget by statement.
A question such as "What did I ask you to forget?" is a request to recall information.

## Prepare and confirm

The prepare step shows what the forget would take. It returns `confirmation_required` for
a plan or `nothing_matched` when there is nothing to confirm. The response lists candidates
and other affected memories. An effect can be `forgotten`, `unreadable` or `reworded`.
Prepare leaves the stored memories and messages in place.

Each plan has its own record. Any number of plans can wait at once. Confirm within
10 minutes by sending the plan's `confirmation` unchanged. A statement confirmation
checks messages and memory changes saved between prepare and the start of confirmation.
It can withhold matching text before it returns the result.

A forget returns `verified` when both the checks for the request and the additional scan
for readable copies clear it. An `incomplete` answer with `remains` is a final result.
The entries give a location, a row reference, a kind and a count. They omit the forgotten
words. Some memories may already have been removed when you receive this answer. If a
confirmation is still in progress or the connection was lost, send the same confirmation.
Repeating a completed confirmation for the same request gives the same verdict.

See [Run the memory service](service.md) for the HTTP routes and response versions.

A request covering several hundred memories can stop partway through.
If the console says **Not finished yet**, choose **Continue**. It prepares
a new plan. Read it and confirm again. This differs from an `incomplete`
receipt, which tells you what the finished check found.

## What a forget keeps

QuoteMem protects your own name when you ask to forget other facts. A plan that would
remove all the memories that give one of your names can stop before changing anything
and list it as `protected`. To remove your name, ask to forget the name itself.

When a memory holds the requested fact together with another fact, QuoteMem may need to
remove the whole memory. The result is then `incomplete` with a `bundled` entry. The
entry tells you the memory was removed with its other facts.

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

When you ask to forget a person, QuoteMem also withholds the other words of each sentence that
names them, even if no memory was made from those words. Words that another memory quotes stay.
A sentence that names someone else as well loses only the forgotten person's name. If the rest
may still be about that person, the result is `incomplete` and names the message. Asking to forget
only the name can leave the other words readable.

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

When [Secrets](configuration.md#secrets) are kept, a forget through the API or in chat can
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

Chat plugins use your request's wording for up to a week to cover late messages,
but the words can stay longer in files private to your account in
`~/.quotemem/forgotten` and, if set, `$QUOTEMEM_STATE_DIR/forgotten` until
another forget updates those files or you delete them.

`quotemem delete-user` removes the user's data. A separate backup or export, a host agent's
transcript and a provider's records can still contain copies. Use an encrypted disk when
you need to protect the local data folder and its backups.
