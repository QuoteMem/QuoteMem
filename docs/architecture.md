# How QuoteMem works

This page explains what QuoteMem does with a message, where it keeps each
record, and how reads, forgets and rebuilds use those records. The routes are
in [Run the memory service](service.md) and the settings in
[Configuration](configuration.md).

## Words used here

- **Add**: one call of `POST /memory/add`. It saves a chat's new messages and
  learns memories from them.
- **Message part**: a piece of a saved message, at most 1,000 bytes, with its
  byte offsets in the whole message.
- **Memory**: one short statement about the user or about someone or something
  in their life, with an id.
- **Version**: one state of a memory: its statement, quotes, time and vector.
  A memory's newest version is its current one.
- **Quote**: a byte range of a saved message that supports a version.
- **Link**: a relation between two memories, such as "this one replaces that
  one".
- **Review**: the step that compares a new statement with the memories near it
  and returns a verdict.
- **Tombstone**: the record of a forgotten fact that a forget leaves; every
  later Add is checked against it ([Checks before review](#checks-before-review)).
- **Dated after the forget** means the service received the message after
  the cutoff and its `timestamp` is later too. The cutoff is the time of
  the request in a plugin chat, otherwise the time the forget ran. An
  equal timestamp counts only if the service knows when the forget ran
  and first received the message after that. When the clock goes back, a
  console note or a single prompt from a local chat hook can also show
  that the client saw a write after the forget ran. The service verifies
  that write and keeps the original date. A message without a timestamp cannot qualify. The MCP
  tool `quotemem_add` dates its messages with the time of the call.
- **Add mode**: how a store reads the messages of an Add. It is fixed when the
  store is created. `quotemem serve` creates a new store in the `agent` mode
  unless `--add-mode` names another, and the plugins start it that way. In
  this mode a `user` message is the user's own words, and the user's own
  statement of a forgotten fact in a message dated after the forget, when it
  shows no name a forget took, is not refused by its tombstone: review judges
  it as a new fact. The `lean-local` and `full` modes are only there to repeat
  older benchmarks.
  [The last section](#what-the-add-mode-and-the-review-change) compares them.

By default, requests use the main user unless they name a
[dataset](service.md#datasets). In multi-user mode, `user_id` chooses
the user. Memories, people and forgets stay separate for each.

## A message in nine steps

1. An Add saves the messages before processing them in parts of at most
   1,000 bytes, each with byte offsets, a time and a vector. By default
   QuoteMem redacts recognized credentials, email addresses and phone
   numbers and drops tool output ([The standard form](#the-standard-form)).
2. A model reads the new messages, writes short statements and copies the
   words each one rests on. The program, not the model, finds those words in
   the message and records their byte range ([Extraction](#extraction)).
3. A statement that states the same thing as a tombstone is refused, unless,
   in the `agent` mode, it is the user's own words in a message dated after
   the forget and shows no name a forget took; that one goes on to review.
   One that a stored memory already states with the same quote changes
   nothing ([Checks before review](#checks-before-review)).
4. Each other statement is compared with its neighbours: nearby memories,
   nearby tombstones, the messages it quotes, and earlier versions when it
   revises or corrects one. Fixed rules pick them, with no clock and no
   randomness ([Picking neighbours](#picking-neighbours)).
5. Review decides how the statement relates to each neighbour, for example
   the same, a supplement, an update, a correction or a contradiction, and
   whether it restates a forgotten fact. A verdict that would end a current
   memory, or deny a fact as forgotten, is confirmed by more votes
   ([Review](#review)). In the `agent` mode review only names a forgotten
   fact, and a vote of its own decides whether it is told again.
6. An update writes a new memory with a link to the old one. Reads show the
   old memory as `past`, and one history shows the whole chain
   ([Writing](#writing)).
7. Every verdict is stored with the record of the neighbours it saw, and each
   version that a review admitted points to its verdict. So provenance can show why
   a memory was written or ended, and an interrupted Add can reuse saved
   replies ([Records and recovery](#records-and-recovery)).
8. A forget deletes or rewords each memory that states the fact, withholds
   the words that state it in the saved messages, and writes a tombstone
   ([Forgetting](#forgetting)).
9. Search and the list read the read copy in RAM, which holds no tombstone.
   Interactive Search can call a model to embed the query. History and
   provenance read the stored rows ([Reading](#reading)).

## The parts

QuoteMem is one process with one data folder:

- The gateway serves the public routes. It checks the token and puts each Add
  body into one standard form.
- Workers handle one Add at a time per user, usually in arrival order.
  They can [set aside a message](service.md#messages-that-wait) that a
  model cannot read and continue with later ones.
- One writer makes every durable change. Adds, forgets and deletions all
  commit through it.
- Search and the list use a read copy, held in the service's RAM, of each
  user's memories and message parts, with its search indexes. The writer
  replaces the copy after each commit. Search does not wait for an Add.
  History and provenance read the stored rows.
- HeavenBase, the included storage engine, keeps the tables in SQLite.

```mermaid
flowchart TB
  clients["Plugins, MCP clients, HTTP clients"] --> gw["Gateway: token, standard form"]
  gw --> add["Add workers, one Add at a time per user"]
  gw --> forget["Forget: prepare, confirm"]
  gw --> read["Search, list"]
  gw --> rows["History, provenance"]
  add --> models["Chat and embedding models"]
  forget --> models
  read -. "query embedding" .-> models
  add --> writer["Writer"]
  forget --> writer
  writer --> hb["HeavenBase"]
  hb --> files[("memory.db, hb-system.db")]
  rows --> hb
  writer --> copy["Read copy in RAM, with its search indexes"]
  read --> copy
  files -. "tombstones" .-> tlist["Tombstone index in RAM, no read route uses it"]
  tlist --> add
```

## The data folder

```text
<data dir>/                ~/.local/share/quotemem by default
  token                    the HTTP bearer token, unless one is set in the environment
  service.json             the address of the running service; removed when it stops
  main-user                the main user, when the service was first started without a name
  agent.json               the embedding model and dimension of the store's vectors
  calibration.json         test scores of an embedding model or vector size not the default
  spend.json               the day's model calls, tokens and spending
  settings.json            the caps and models chosen while the service ran, with their keys
  kept-secrets.json        the privacy-data switch, and that the folder kept privacy data
  secret-values.sqlite     the privacy data that was kept, encrypted
  kept-removal             a removal of kept privacy data that is not finished, encrypted
  early-fuse.json          users whose messages Search shows only once they are read; ids and times
  journal.key              the journal key, after the first export without a passphrase
  rebuild/                 how far the rebuild that made this folder is
  cloud/                   the cloud copy's keys, choices and progress
  phone/                   the paired phones and the choices on the phone page
  places/                  the places of Parallel City you installed or built
  engines/                 the tools for 3D models, after you download them
  console/
    clients.json           the tools that used the service: names, versions, counts, times
    sources.sqlite3        each memory's source: ids, tools, versions, times and actions; no words
    utterances.sqlite3     hashes of the messages received, so two tools save one message once
    photos.sqlite3         portraits and memory photos, each encrypted under its own key
    photos-pending-<hash>  a forget that still has photos to delete; ids and a count
    photos-set-aside-<id>/ photos whose file was damaged, set aside to start a new one
    photos-exported        says that an export wrote photos; empty
    place_models.sqlite3   3D models of places and their photos, encrypted
    place_models.work/     the files of a 3D model that is being built
    imports.sqlite3        the imports of past conversations: files, ids, times and counts
    chats/                 the chat files of imports that are not finished
    tray-welcome           says that the icon's first notice was shown; empty
  log/
    <day>.jsonl            what the service did and what failed; no words of a user
    <day>.calls.jsonl      the answered requests to a model
    crash-<run>.txt        where the interpreter was if it crashed; empty otherwise
  workspace/
    memory.db              QuoteMem's tables (SQLite)
    hb-system.db           HeavenBase's registry (SQLite)
    workspace.json         the store's identity and its fixed settings
    service-place          the last opening's private account mark and Writer epoch
    tenant.key             the key of the store's keyed digests and encrypted forgotten words
    memory.db.lock         held by the process that has the store open
    .config-write.lock     held while HeavenBase writes its settings
    artifacts/             HeavenBase's module files
    catalog-ledger.bin     start-up records of HeavenBase's catalog
    catalog-proof.json     written at a clean stop, read and removed by the next start
    kept-values.json       says that the folder kept privacy data
    compacting.json        says that `quotemem compact` runs now
    compacted.json         when `quotemem compact` last ran
```

QuoteMem checks [access to the folder](service.md#who-can-open-the-data-folder).
On macOS and Linux it uses mode 0700 for the data folder and `workspace/`
and 0600 for their files. HeavenBase's module files are read-only.
While the service runs, SQLite also keeps `-wal` and `-shm` files beside both
databases.

`memory.db` holds every user's data. `hb-system.db` holds HeavenBase's
registry: its settings, its modules, and the record of the store, which names
`memory.db` as its database. It holds no user data. Each start of a store
checks that the files belong together. Only the service can register a
[moved folder](service.md#move-a-data-folder). It opens the local database without
registering it, ignores the clean shutdown and catalog records, runs recovery,
then registers the new path. Open it once this way before listing memories
offline. [Export and rebuild](#export-rebuild-and-deleting-a-user) can read
a stopped copy directly.

Under `~/.local/state/quotemem` this account locks a record per store id.
It holds the last local folder, a random mark, an opening count, the Writer
epoch and the plugin queue identity. Restoring a backup can repeat a Writer
epoch, so the opening count advances even then. The service checks both
that folder and the registered path.
A plugin can queue messages before the first opening. The `queues` directory
records a hash of the database ID for each queue. A new store at the same
path gets a separate queue.
It refuses a second local copy with `workspace_moved`. The service flushes the
Writer and registry logs to disk before it publishes the mark. A reader can
delay emptying the logs without holding up the opening. An interrupted opening
gets the full check again. A notice stays pending until the service issues
it. A crash just after delivery can repeat the notice on the next start.
An update at the same path keeps the usual
clean start checks even when the store has no mark yet.

To back up a store, stop the service and copy the whole data folder. With the
service stopped, put the copy back at the path it came from. What you saved
or forgot after it was made is not in it, so forgotten things can be back.
If the service recognizes an older copy or a store returning from another
computer, it checks the store in full and warns you. Independent copies on two
computers can drift apart. An explicit cloud restore gets its own record, so
testing a restore leaves the original usable. Export omits the mark. A
rebuild gets a new identity. Forget changes neither.

Some settings are fixed when the store is created. `workspace.json` holds the
Add mode, the review and the vector dimension. A start with other values is
refused with `workspace_binding_mismatch`. `agent.json` holds the embedding
model. A start with another embedding model is refused too, because the
vectors of two models cannot be compared. `quotemem rebuild` moves a store to
other settings ([Rebuild](#export-rebuild-and-deleting-a-user)).

`memory.db` holds twelve QuoteMem tables. In SQLite each table's name is
`agent_memory_` followed by the name below.

- `evidence`, one row per message part: the text, role, speaker, session and
  request ids, byte offsets, the message's own time, the time it was
  received, a vector, and the ranges a forget withheld, with their original
  bytes encrypted once the forget has overwritten them in the text.
- `item`, one row per memory: its state (for example current, replaced or
  corrected; reads show an ended memory as `past`) and its current version.
- `revision`, one row per version: the statement, its quotes (message part and
  byte range), kind (state or event), time, keywords, vector, and, when a
  review admitted it, a pointer to its verdict. An earlier version a forget
  or a privacy erase changed is stored encrypted, its vector as numbers.
- `link`, one row per relation: `supersedes` (an update, correction or
  retraction, with the time an update took effect), `contradicts`,
  `corrects_history` (a memory that corrects one earlier version), and the
  entities a memory is about.
- `candidate`, one row per extracted fact of an Add: its outcome and reason
  code, the memories it touched, and its verdict.
- `entity`, one row per person or thing in a user's memories, with its type,
  state and any decisions to merge or split people.
- `entity_name`, one row per name of an entity: made from the memories that
  give the name.
- `tombstone`, one row per forgotten fact: the forgotten statement,
  encrypted, its digest, keyed with the store's key, its vector, kind, time,
  and the ids of its source messages.
- `control`, one row per setting or counter: the store binding, counters, the
  user id of each user's part, and per-user forget state, among it the
  encrypted request of each Add whose forget work is not done yet.
- `artifact`, one row per record, keyed by its content hash: model replies,
  review calls and verdicts, neighbour records, forget receipts.
- `evolution_run`, one row per run: each Add, forget and start-up task, with
  its status.
- `recall`, one row per Search answer: which stored memories and message parts
  one Search returned (a part shown before it is stored is not recorded).

The other tables in `memory.db` (such as `sys_catalog` and `sys_metaschema`)
and the table in `hb-system.db` belong to HeavenBase.

This is how the main tables point at each other. A label reads from the
table on the left to the table on the right. `artifact` is a store of
records keyed by their content hash: model replies, verdicts, neighbour
records and receipts. Other rows point into it by that hash, and many rows
can share one record.

```mermaid
erDiagram
  item ||--|{ revision : "has versions"
  item |o--|| revision : "points to its current"
  revision }o--o{ evidence : "quotes byte ranges of"
  revision ||--o{ link : "carries"
  link }o--o| item : "supersedes or contradicts"
  link }o--o| revision : "corrects"
  link }o--o| entity : "is about"
  candidate |o--o| revision : "wrote"
  candidate }o--o{ item : "touched"
  candidate }o--o{ artifact : "keeps its reply and verdict in"
  link }o--o| artifact : "cites its verdict in"
  entity_name }o--|| entity : "names"
  entity_name }o--|| revision : "is taken from"
  tombstone }o--o{ evidence : "came from"
  recall }o--o{ item : "returned"
  recall }o--o{ evidence : "returned"
```

Saved messages are in `evidence`. A forget leaves tombstones and a record
in `control`. Add makes the memories, versions, links, names and review
records from the messages, and Search writes `recall`. The read copy, with
its search indexes, and the tombstone index are made from the tables each
time the service starts. [Export and rebuild](#export-rebuild-and-deleting-a-user)
use the messages, forgets and your decisions about people.

**HeavenBase.** HeavenBase is included in the package. QuoteMem declares its
tables to it, and HeavenBase creates and opens the two SQLite files, runs the
queries and keeps its own registry, schemas and catalog. Both files use the
SQLite write-ahead log. Vectors are stored inside `memory.db`, packed as
64-bit floats. QuoteMem ranks search results itself, in the service process.
Every row QuoteMem writes goes through its own writer.

**Start-up.** The service checks its settings and the store binding first;
a missing or malformed setting stops it with exit code 1. It then binds its
port and checks every table against its declared schema. It
audits HeavenBase's catalog, unless the records of a clean stop show that
nothing changed since. A full audit validates each source and catalog row.
Its separate keyword check reads the indexed fields to verify every posting.
It then finishes any Add, forget or deletion a stop
interrupted, and builds the tombstone index and the read copy. Until the
store is ready the memory routes answer 503.

## The log of the service

One module, `core/service_log.py`, writes the log. A line is one JSON object:
when, which run of the service, what happened, and numbers. The module has a
table of its fields and of what each field takes: a number, a word from a
list in the program, an id the module made itself, or the name of a place in
the code. It takes no text, and what is no listed word becomes `other`. So no
memory, message, question, name, address, path or key can get into the log,
and a forget never has to change it.

- A failure leaves the class of its error, the program's own code for it, the
  numbers of the operating system, and the places in the code it came
  through, also for up to four errors behind it. The text of an error is
  never read.
- Each request gets an id, ten random letters. The answer carries it in the
  header `x-quotemem-request`, and the request's line, each failure on its
  way and the line of an Add's background work have it as `req`. Users are
  counted from 1 at each start, in the order they come. A poll that is
  answered as expected leaves no line.
- A request to a model provider leaves one line, its repeats included: what it
  was for, the provider and the model as listed words, the time it took, the
  tokens the provider reported for all its sends, why the sends before the last
  one failed (`earlier`), and why the last one did (`provider_error`,
  `provider_status`). A reply that is cut off, empty or refused is a failure
  here, also when the console's assistant shows what there is of it.
- The `req` of such a line is the Add, forget or other request it was sent
  for, also from the work after the answer and whoever has that work done
  after an outage. When several requests wait for the same work, its lines
  carry the id of the first; each other one has a line with that id as
  `first`. Work that no request since the start asked for has one id of its
  own.
- When a provider fails while memories are made, the user's Adds wait. The
  line of each one says at which stage it failed, how, and the provider's
  status: `paused`, `provider_error` and `provider_status`. An Add already
  answered `202` leaves such a line under its id. A Search that answers from
  keywords alone, because its embedding failed or came too late, leaves a
  failure.
- What does not call the module leaves the same kind of line without its
  text: the records of Python's `logging`, warnings, failed threads, crashes
  of the interpreter and stray prints. A record made while a failure is
  handled names that failure. One of the program's own also gives its numbers
  and the words that are in a list, each under the name it has in the source.
- The tray icon runs in a program of its own. How that program ended and what
  it could not do is in the log. Its own words are only at the terminal.
- The files are kept for 30 days and together stay under 20 MiB. The 30 days count
  from the last day before today that has a file, so a clock that runs ahead for
  one start deletes nothing. The answered requests to a model, most of the lines,
  have files of their own and 4 MiB of that, so they push out no failure and no
  request. A failure that comes more than ten times in a minute is counted, not
  repeated.
- When a service opens the store, it writes how the run before it ended:
  stopped, crashed or killed, and which run that was.
- A store that takes longer than a minute to open leaves a line with the place in
  the code where the opening is, and again each time after twice as long.
- A start that is refused before its data folder is accepted leaves its lines in
  the log that the folder has from before. It makes no folder. A setting it was
  refused for stands there by its name, never with its value (`refused`).
- Lines that a file does not take, because the disk is full or the file or its
  folder cannot be written, wait in memory and are written once it does. One line
  says why (`log_folder`). The answered requests to a model wait by themselves
  and hold up no other line. 200 of each kind wait, and later ones are counted
  (`lost`). The page of the running service shows the lines that wait. A report
  names a file that it could not read.
- The start's line has its settings as listed words. A switch that a person
  turns leaves a line with its name, its value now and who said it (`setting`,
  `value`, `source`).
- Standard output repeats the lines of a start, of a stop, of each failure and
  of each record of the program's own. A terminal that takes no lines, or a
  pipe nobody reads, holds up no request: what it cannot take is only in the
  files.
- The Python command `quotemem report` and the console's Settings page make
  a text file of the latest lines and each start, stop and failure over
  30 days, 1 MiB at most. When that is too little, ten failures of one kind and
  day stand as they came, and one line counts the earlier ones and has the time
  of the first. A refused start that is counted has no other line there. The
  command reads only the log folder, so it also works when no service starts.
  The npm command `npx quotemem report` includes the plugins' logs too.
  Each line is checked against the table again. Nothing sends the file.

What a person should read, such as why a start was refused, goes to the
terminal through `core/terminal.py` and not into the log.

## Adding: from a message to a memory

```mermaid
flowchart LR
  n["Standard form"] --> s["Save message parts"]
  s --> x["Extract statements and quotes"]
  x --> c["Check tombstones and duplicates"]
  c --> p["Pick neighbours"]
  p --> r["Review"]
  r --> w["Write versions and links"]
  w --> a["Answer: counts and reasons"]
```

### The standard form

- A missing `user_id` is the service's user, and a missing `session_id` is
  `default`.
- A missing `request_id` is made from a hash of the user, the session and the
  messages, so a resent capture gets the same id.
- `function` messages are dropped. A `tool` message is dropped unless the Add
  sets `include_tool_output` to true. The service indexes it as untrusted
  evidence and leaves it out of extraction, even as context for later turns.
- Recognised credentials are replaced with `[redacted credential]`, and email addresses
  and phone numbers with `[redacted email]` and `[redacted phone]`, unless
  `QUOTEMEM_PRIVACY_DATA` is `keep` ([Privacy data](configuration.md#privacy-data)).
- Timestamps in seconds or ISO 8601 become milliseconds. A missing timestamp
  stays missing, and such a message is never dated after a forget. The nonzero
  offset of an ISO 8601 timestamp becomes the message's `utc_offset_minutes`,
  unless the message gives one.
- In the `agent` Add mode, a user turn keeps its speaker and participant
  labels only with a named speaker and `source_metadata_version` set to 1.
  The store records attribution even when it drops the labels. The journal
  carries attribution and undated import status so a replayed message cannot
  gain permission to ask for a forget.

### Saving

Each message is split into parts of at most 1,000 bytes, cut at character
boundaries. Offsets always count bytes in the whole message. Each part is
saved with its role, speaker, the message's time and UTC offset, the time it
was received, and a vector.

With `Prefer: respond-async`, the Add answers `202` once the messages are
saved. Their parts and memories may still be waiting for processing.
Sending the same request again returns the stored answer (`202` while the Add
is still running). A request that reuses a `request_id` with a different body
is refused with `operation_conflict`.

### Extraction

The new parts are grouped into units: a unit is a run of new parts that fits
one extraction request. Each unit begins with one extraction call. The model is
shown the earlier messages of the same session, the new messages, the people
and things the user's memories already name, and related memories with their
latest earlier versions.

For each fact the model returns a short statement, its kind (state or event),
its time, who it is about, the memories it revises, and quotes copied from the
messages. The program then finds each quote in the message: exactly after
Unicode normalisation, else with runs of spaces collapsed, else with the first
letter in the other case. It records the byte range it found. A quote it
cannot find is dropped, and a fact with no quote left is not stored.

If a statement has no Latin prose outside its names, QuoteMem asks once
for English. A quoted speaker's display label at the start of the
statement counts as a name even when it serves only as a description.
A Latin label alone cannot make the sentence English. Import marks still
distinguish speakers. If the wording changes a protected name or any other admission
decision, QuoteMem keeps the original statement.

Each fact is then checked on its own:

- A fact about the user needs the user's own words.
- In the `agent` Add mode, a question alone does not support a fact.
  [Chats between people](service.md#import-past-conversations) can use
  the `assistant` role for another speaker's own words.
- A fact that breaks a rule costs only that fact. The rest of the Add goes on.

In the `agent` Add mode, names are read as the user writes them:

- A fact is about everybody it names for themselves, the user included: also
  one the extraction declared and did not list, or could not place, when
  nobody stored bears the name or a near spelling of it. A name that only says
  whose or by whom something is ("Robin's parents", "a friend of Robin", "a
  novel by Marcus") adds nobody.
- When the user's words give someone a name another person bears, the
  relationship can tell them apart. For example, the user has a cousin Luca
  and writes "My classmate is also named Luca, he skates." Even if extraction
  gives the name to the user, the new naming belongs to the classmate. A fact
  about that classmate with the same quote goes on the same card. If the
  activity borrows the cousin's role, the introduction also supplies the
  role in the statement. A correction or an uncertain relationship cannot
  make this distinction.
  An assertion like "Anna is my sister" can give Anna her own card even
  if extraction listed only the user and no other person is known.
  The name can come first, or the speaker can give it explicitly, as in
  "My sister is called Anna." A word after “my sister is” could describe her.
  When the user says "I invited Anna, not my sister Anna", the invitation
  names two people. If a memory identifies the sister, the guest gets a
  separate card. A complete quote can restore the exclusion when the
  extraction kept only the invitation.
- When extraction omits a speaker's identity, their own first-person words
  and a distinct speaker label can give them a card. An anonymous subject
  can take that label when the action matches the speaker's own words.
  A chat mark tells speakers apart but stays out of the statement.
  If extraction uses one display label for two marked speakers, each
  speaker can keep their own statements. The label alone cannot tell
  which person a listener meant.
  A stored person with no name, a similar name or a chat
  identity may be that speaker, even outside the list shown to extraction.
  An unnamed relative such as "my aunt" could be any known person. A pet
  or a place alone no longer prevents saving the relative's fact.
- A city, a month or a brand can bear the same name. Where the extraction
  leaves somebody stored out of a fact, or somebody new whom another fact
  lists, that fact is about them only when it quotes the same mention as one
  that lists them, or when the question below calls the name somebody. "My aunt
  Florence is a nurse. I flew to Florence." gives one fact about Florence.
- A name counts as a whole word. One that is part of a path, a link, a file, a
  hashtag or a longer name ("zc.py", "Anna Karenina") names nobody; in a list
  ("qmz/wqz") it does. Chinese, Japanese, Korean and Thai show no end of a
  word, so there a name also counts inside a longer one, except in a statement
  that is mostly in another writing ("The user met 张三丰.").
- A name in small letters ("zc") is easily taken for a word. When a new
  message of the user holds a word in Latin letters without a capital that no
  stored name writes, that is no common word of English, French, Spanish or
  German and that does not say what somebody is ("my landlord", "a gecko"),
  a small question (`plain-names-v1`) asks what such words name, at most 24
  answers per extraction and short words without a vowel ("zdl") first, at the same
  time as the extraction and without reasoning. A name that is also a common
  word ("rose", "will") is not asked about; in a language other than these
  four most words look like names, so nearly every message asks.
  The answer applies to the user's quoted words. A capital elsewhere or
  another speaker's turn does not inherit it. When a question has two
  sentences that share a candidate name, QuoteMem can ask once per sentence.
  This lets "I met zc" name a friend and "I got a job at zc" name a company.
  If the extraction lists the same new company on both, the different
  answers can still give the friend a separate card.
  If the extraction declares a companion but leaves them off every fact,
  their only mention can still link them to a fact supported entirely by
  that sentence when the reader is unsure or unavailable. A conflicting
  reading blocks that link. So does an explicit use of that name for
  another subject or a place, even on a second fact quoting the same words.
  This split costs one extra call at most per extraction and must fit the
  24 answers. In one sentence or a larger batch, the two uses can still
  share an answer. When the quote identifies one use, a shared answer
  cannot turn a place already identified there into a companion.
  An unresolved description like “my friend dp” can identify the friend
  in a meeting without making every use of “dp” a name for that person.
  A fact naming a person includes them as a subject. For
  someone the extraction left unresolved, the answer can also identify an
  animal or group. Other answers leave the fact as extracted. An extraction that lists
  no fact at all, although the answer found a person of whom the user tells,
  is asked once more. The answers are recorded with the extraction, without
  the names.
- When a fact then writes the name of a person, an animal or a group that is
  stored, or that the same extraction introduced, and does not list them, the
  same question is asked about that name after the extraction, with the
  sentences the fact quotes, when the user writes it in small letters or in a
  writing without capitals ("zc", "小雨"). So "I climbed again with lyh, ljx and
  zdl" is about all three also when the extraction gives only the user. The
  answer links whoever is known by the name when it calls the name what they
  are: "I named my dog zc" is not about the friend zc. A name with a capital is
  not asked about. The extraction recognizes it and lists the friend it names;
  one it leaves out is as a rule a namesake, such as the film "Emma", which the
  answer calls a person as well. Nothing is asked about an owner ("zc's
  sister"), a part of a path or of a longer name, a common word in small letters
  where the name has a capital ("will" and Will), or a name that two known ones
  bear, in full or in part. The same 24 answers cover new and known names.
- A statement keeps the names the extraction wrote. Where the rules below read
  a written name as another spelling of a stored one, it starts with the same
  letter, is not a common given name itself ("Sara" is no spelling of
  "Sarah"), is not the name's form for a man or a woman ("Daniela" is no
  spelling of "Daniel"; nor are two names that end in "o" and "a", or in "a"
  and "e", such as "Antonio" and "Antonia") and differs by a doubled letter in
  a three-letter name ("Maxx"), by one letter added, dropped, changed or
  swapped in a name of four to seven letters ("Jhon", "Bela"), or by up to two
  letters in a longer one ("Cristina"). A name in Latin letters written right
  next to Chinese, Japanese or Korean characters is read as a word of its own.
- A name can differ from one of a stored person's or animal's names by a
  letter or two: they start with the same letter, or with C and K, or Ph and
  F, and differ by one letter added, dropped, changed or swapped in a name of
  up to four letters, two in a longer one. A pet form ("Tommy" for Tom) and
  two common given names ("Alec" and "Alex") differ so too.
- When the model gives a stored person, animal or thing such a name, or its
  statement writes one of their names as another spelling (as the first rule
  reads it), a model check (`name-check-v3`) reads it, 24 checks a call and at
  most 64 in one extraction. A name the store keeps as one they had before
  is not checked when the statement writes it or the model gives it to them as
  a former name again. Nor is a word the statement writes that is a name or a
  former name of another one the fact is about, a name the extraction gives
  another one the fact is about anywhere in the same Add (as a new one's name
  or in a naming), or the name the extraction wrote for someone else the fact
  mentions. A name the extraction gives only someone the fact is not about is
  checked like any other spelling ("Hannah is visiting next week." about a
  friend Hanna alone, when the Add names her sister Hannah). The check
  reads only the user's own sentences the fact quotes, up to two sentences of
  the same message before them and one after, the stored names and the new
  spelling, never the model's statement. Each call is sent twice, as two
  separate calls with the same request and without reasoning, so at most six
  calls in one extraction. Each answers which name that one has now
  (`current`: the stored one, the new spelling, both, or unsure) and then
  `renames`, `also_called`, `past_name`, `other`, `mention` or `unsure`,
  certain or not. A `renames` answer whose current name is not the new
  spelling, and a `past_name` answer whose current name is not the stored
  one, read as `unsure`. An answer counts as certain only when both calls give
  it and both are certain; any other pair reads as `unsure`, and a check
  neither call answered as failed. A `renames` of a spelling the model gave
  as a former name, and a `past_name` of a spelling the model gave as their
  name or a nickname, or beside a stored name the model gave as a former one,
  read as `unsure` too:
  - On a certain `renames`, the name is given as the model gave it, and the
    review still decides whether it replaces the old name.
  - On a certain `also_called`, a nickname the model gave is added; a name it
    gave as their name or a former name is dropped.
  - On a certain `past_name`, a former name the model gave is kept; a name it
    gave as their name or a nickname is dropped.
  - The fact stays with the one who bears the stored name on a certain
    `renames`, on a certain `also_called` of a nickname the model gave, on a
    certain `past_name` of a former name the model gave, and on a certain
    `also_called` or `past_name` of a name the fact only writes, and in the
    case of the next rule. Otherwise the name is dropped, never kept as a
    former name, and an entry of its own takes their place in the fact, held
    apart from them (below), a failed call included, whichever of the people
    or things the fact is about they are. A certain `other` keeps the checked
    name off them: it reads a name the user calls a mistake, one in a record,
    one they almost had, and the name of someone else.
  - A fact that states more than the name and writes one of their names as
    the store holds it stays with them, without the checked name, when both
    calls answer `other`, or both answer `mention`, certain or not, unless the
    model gave them the checked name as their name or a nickname ("The vet's
    form records the user's dog Max's name as Maxx because of a typo.").
  - When a fact stays with them although a name it was checked for is dropped
    or binds nothing, a former name the model gave them that is a name they
    bear now is dropped too.
  - On a certain `mention` or `other`, a fact that states nothing but the name
    as theirs is refused. It is not refused when its naming gives that name
    to another one it is about, when the extraction gives that name to anyone
    else in the same Add, or when the statement gives it to someone tied to
    them by a possessive of one of their current names ("Hanna's sister is named
    Hannah.", "the cat Max's littermate is called Maxx"), not to them; a
    possessive of anyone else ("the user's family's dog") ties the name to no
    one else, except on a certain `other`: then a possessive of anyone but
    the user ties the name to someone else too ("The user's neighbor's kitten
    is named Maxx." beside the cat Max), and such a fact is kept apart, never
    refused. A certain `past_name` never refuses a fact.

  The votes are stored with the extraction reply, so a resumed or replayed
  Add reads them and never asks again; votes an earlier check stored are read
  as no answer. The calls' tokens are counted apart, under the review model.
- A fact about someone the model could not place, when the model wrote their
  name ("Jhon", also in lower case) and one of the people or animals it said
  the fact could be about goes by that name or one a letter or two different
  ("John", as a name of theirs or as the facts stored about them write it), is
  stored on an entry of its own under that name as written, never on them,
  and it ends, repeats and adds to no memory mainly about them or giving them a
  name, whatever review answers. The Add records the name as written and whom
  the fact was held apart from, so a forget of everything about them reaches
  it ([forgetting.md](forgetting.md)). With no such person or animal, the fact is
  refused `identity_unresolved`, as in the other modes. A pronoun, a
  description ("my friend", "Joe's wife", "Uber driver") or a name in Chinese
  is not such a name, and a title or role ("Dr. Lee", "Coach Bela") is not
  part of it; a name set beside a description ("Bela, my coworker") is. When
  the name is, or is a letter or two off, a name a forget took, the fact is
  refused as forgotten.
- The facts one extraction of an Add holds apart from the same people,
  animals or things under one name as written, by the name check or by review
  (below), share one entry of their own ("Jhon called me yesterday. Jhon got a
  new job." beside a brother John). A fact under another spelling has an entry
  of its own ("Jonh got a new job."), so a forget that writes one spelling
  takes the entry of that spelling, not the entries of another spelling.

### People on the same card

The Writer records a [merge or split](cli.md#correct-who-a-memory-is-about)
in the identity field of the person whose card you opened. A merge points
the other id at this one. A split (`part`) gives the
chosen memories a new person id. Both make new versions with the same words,
quotes and vectors. Names come from the resulting versions. A later Add
follows a confirmed link and cannot join the two parts by a spelling check.

The graph supplies the dataset's sequence number. The Writer checks it before
accepting the decision. A repeat of the same request gets the same answer.
After a restart the Writer checks the original request and privacy settings.
A version written by that request proves the decision already took effect.
The graph offers undo only when memories survive on both sides. The Writer
checks those versions again and uses their predecessors to put the people
back. A forget can remove a version permanently. An entity made by splitting
a card stays a person. Only the SDK can change the type of an entity it
created, and only when the type it observed still matches.

An exported Add carries the decisions made after it, in order, if both
sides still have memories. Each side
identifies its memories by the original messages they quote. A statement
digest distinguishes several memories of the same messages. A spelling is
identified by length and digest. Rebuild checks it against the fresh statement
and quote. A decision that cannot be matched goes in the rebuild result
before the next decision changes the cards. On restart the rebuild keeps
those results and finishes each admitted correction under its original id.
The report keeps ids so `npx quotemem doctor` can read the names still visible today.

The encrypted photo file records which merge moved a portrait, figure or
tag. A tag that follows a memory to a separate card keeps that history.
Undo can return the item to its previous owner when the same decisions
succeed on replay, even though the rebuilt cards have new ids. Removing
a tag ends its moves. Tags added separately keep their own owners.
Rebuild saves a portrait and its 3D model in one transaction.

### Checks before review

A fact that states the same thing as a tombstone is refused: the same entity
and the same statement, ignoring case, width, spacing and closing
punctuation. It is refused with `denied_by_forget`, and its new quote is
withheld. In the `agent` mode there is one exception: when the fact rests on
the user's own words in a message dated after the forget and shows no name a
forget took, it goes on to review. A fact that shows such a name is settled
first by the name rule (**Names** under [Forgetting](#forgetting)). A fact
that is close to a tombstone, but not the same, also goes on to review, which
says whether it restates the forgotten fact. In the `agent` mode that only
names the pair for the vote on what is told again, before the Add commits
([forgetting.md](forgetting.md)). In the other modes it refuses the fact.

A fact that a current memory already states, citing the same words, changes
nothing (`restatement_satisfied`). Duplicates within one Add are folded into
one.

### Picking neighbours

Each remaining fact is compared with its neighbours:

- current memories about the same entities;
- memories with a close meaning;
- the memories the fact says it revises;
- earlier versions, when the fact names an earlier version it revises, or
  corrects one;
- other new facts of the same Add;
- tombstones with the same statement, or a close one;
- the messages the fact quotes, and the messages just before them.

Fixed rules pick this set. They read no clock and use no randomness, and ties
are broken by id, so the same inputs always give the same set. The record of
the set keeps ids, ranks and scores, never text.

### Review

The review sees the fact with its quotes, the neighbours, and the messages.
It returns:

- whether the quotes support the fact;
- for each neighbour memory: `independent`, `contradicts`, `same`,
  `supplement`, `update`, `correct`, `retract` or `unclear`;
- for each nearby tombstone, whether the fact restates the forgotten fact;
- a short reason.

When the reviewer supports a single fact but is unsure whether it leaves
anything out, QuoteMem can compare it with the user's entire message.
For a simple self-report, only the subject and verb agreement may change.
The reviewer's links to other memories still stand, including contradictions.

One sentence can name something the user owns, even in a longer message.
When the reviewer confirms the named subject and finds the whole statement
supported and complete, the possessive description identifies the subject.
The name counts as one fact. A separate claim of ownership still needs
its own support.

A name can also identify the other person in a relation. For example,
"Lee is a person I trust" says whom the user trusts. A review that confirms
the person and the complete statement need not count the name twice.
A separate naming memory stays independent.

Who reviews depends on the review mode:

- `fast`: local rules only, with no model call. A near-identical statement is
  the `same`, and a change the user states outright ("Hangzhou, not Beijing")
  is an `update`. When the earlier time names a recurring schedule and
  the change is for one day, both facts stay. For example, a train that
  leaves later today can still leave at its usual time on other days.
- `standard` (the default): local rules review the plain cases. The model
  reviews a fact that:
  - has a very close memory, or a very close new fact in the same Add;
  - announces a change;
  - may carry out a plan;
  - has a sensitive subject;
  - may restate a forgotten fact;
  - is told again by the user after a forget.
- `full`: the model reviews every fact.

A verdict that would end a current memory, or deny a fact as forgotten, is
confirmed. The fact is sent alone again, up to two more times, and the
verdict that two answers share decides. Without a majority, a denial stands
and no memory is ended. In the `agent` Add mode no verdict denies a fact as
forgotten. There review confirms whether the user tells a forgotten fact anew
in a message dated after the forget. If not, the vote on what is told again
decides about that fact too.

When the model's answer names a fact's person or thing in a way that does not
fit what it was asked, the fact is sent again. An answer that only confirms
a person or thing it was not asked about is read without that part. In the
`agent` Add mode, for a fact that could be stored on an entry of its own (one
stored under a name as written, or one about a stored person or thing whose
name its statement or quotes write a letter or two differently), when the
second answer of its first review is faulty only in how it names them, an
"unsure" that names someone and a pick of the one it was asked about are read
as unsure, and any other such answer as unsure of every person or thing
asked. Any other fact with such an answer is left for a later Add to review
again. A confirmation vote does not count such an answer.

In the `agent` Add mode, when review is unsure of whom a fact means and the
fact is one stored under a name as written, or the fact is about the stored
person or thing its extraction named and its statement or quotes write a name
the store holds for that one a letter or two differently (a quote "Cristina
moved to Lisbon" beside a friend named Christina), the fact is stored on an
entry of its own and changes no stored memory. The latter holds when the fact
gives them no name, and when it gives them that other spelling as their name
on a rename both calls of the name check certified. The Add records the one it was
held apart from, so a forget that takes them as a whole or takes their name
reaches it ([forgetting.md](forgetting.md)). Its quotes must still support it
and state it faithfully, as for any fact, with one exception: when review's
reason names the other spelling ("the quote says Maxx" for the cat Max), a
doubt that the statement is faithful to its quotes does not refuse it. Such a
fact is stored on its own entry too when review confirms whom it means but
finds the statement not faithful to its quotes for that reason. Any other fact
whose person or thing review cannot tell, such as one that writes only
someone else's name ("The user's cat has diabetes, according to Bella's
vet."), is left unresolved, as in the other modes.

### Writing

| Verdict | What is written | Reason code |
|---|---|---|
| `same` | the new quote, added to the memory | `merged_support`, `redundant` |
| `supplement` | a new version of the memory | `supplemented` |
| `update` | a new memory; a `supersedes` link ends the old one | `updated` |
| `correct`, `retract` | a new version, or a new linked memory | `corrected`, `retracted` |
| `contradicts` | a new memory with a `contradicts` link | `created_with_contradiction` |
| otherwise | a new memory | `created` |

`redundant` is the code when the new quote adds nothing. A correction or a
retraction writes a new memory, with a `supersedes` link, when the subject
changes.

In the `agent` Add mode, two events about the speaker alone can each
quote a separate part of one user message. If the earlier event has a
stated time and the proposed supplement has none, QuoteMem keeps both
when the English claims each have a topic word and share none. It sets
aside the user's pronouns or the speaker name confirmed by the chat.
For example, coming by train does not replace a move to Bern in May.
This check excludes disputed speakers, naming, revisions and corrections.

A memory that gives someone a name keeps their names when a fact changes it.
In the `agent` Add mode, when review reads a fact as an `update` or a
`correct` of a memory that gives someone a name or a nickname, and the fact
gives them no name or nickname and none of that memory's names as a former
one:

- A memory that states nothing but the names stays, and the fact is written
  as a new memory beside it: "The user's cat Max was called Rex at the
  shelter." keeps "The user's cat is named Max." and adds Rex as a former
  name.
- A memory that states more is changed only when the fact is about every one
  it names and its statement writes every name the memory gives; the new
  version or memory then gives those names as the old one did: "The user's
  sister Anna is a nurse, not a doctor." ends "The user's sister Anna is a
  doctor." and Anna keeps her name. Otherwise the fact is unresolved
  `relation_unclear`, as any fact that would change a memory naming someone
  without naming them.

When review reads a fact that gives someone a new name as an `update` or a
`correct` of a memory that named them, each name and former name that memory
gave them and the fact's statement writes is written as a former name with the
fact: "The user renamed the cat Max to Maxx." keeps Max as a former name of
the cat.

An ended memory stays in the store, with its versions, and reads show it as
`past`. A message older than the memory it would end does not end it. A
statement that repeats a replaced version does not bring that version back.
An update keeps the earlier versions. Forgetting can hide or change them.

### The answer

`POST /memory/add` answers with six counts:

| Count | Example reason codes |
|---|---|
| `added` | `created`, `created_with_contradiction` |
| `corrected` | `updated`, `corrected`, `retracted` |
| `supplemented` | `supplemented`, `merged_support` |
| `unchanged` | `redundant`, `restatement_satisfied`, `duplicate_in_add` |
| `rejected` | `denied_by_forget`, `unsupported_by_source`, `secret_rejected` |
| `unresolved` | `relation_unclear`, `review_unavailable`, `older_than_target` |

The `agent` object of the answer adds:

- `status`: `stored`, `partial` when a fact was rejected or left
  unresolved or a [message waits](service.md#messages-that-wait), or
  `deleted` for a resend of an Add whose user was deleted after
  it: nothing is stored again, every count is 0 and `items` is empty;
- `reasons`: the codes of those facts, with counts;
- `items`: each fact's category and code, in order;
- `added`: how many new memories a read still shows;
- `forgets`: what each forget request in the chat did.

`POST /memory/add-results` lists each fact with its code and the memories it
wrote. An unresolved fact stays pending. Some, such as `relation_unclear` and
`review_unavailable`, are reviewed again on the user's next Add.

### Records and recovery

Each review is stored in one transaction: the call, the verdict, and the
record of the neighbours. Each version that a review admitted points to its
verdict. Extraction replies are stored too. After a crash, the Add goes on from
these records and does not repeat a model call whose answer is stored.

## Reading

This section and the next two describe `quotemem serve`.

Search and the list use a copy of committed data in RAM. Interactive Search
can also show a saved message while the Add is still running. History and
provenance read the stored rows. No read route returns a tombstone.

**Interactive Search** (`POST /memory/search`):

- uses a model only to embed the query. If the embedding fails or is late,
  it can match words alone (`keyword_only`);
- searches the memories and the message parts of the user, including the
  parts of messages it has saved but not yet read for memories (marked
  `Status: not_reviewed`, below);
- leaves out what a forget removed or withheld, the assistant's messages
  unless the query asks about them, and user messages that only ask or
  instruct;
- ranks by meaning and by shared words, and drops hits below a fixed
  relevance floor and hits far below the best one, so a question the store
  knows nothing about usually gets no hit;
- can use spare places for answers from different speakers in one imported
  exchange. Each statement must match a whole part of the question, and
  the statements together must cover all its parts.
- checks for a missing detail when every match answers the same part of
  the question. A second statement about the same subject can fill a
  spare place if it answers a different part. The statements must share
  their leading clue or refer only to the same stored person or thing
  other than the user.
- groups repeated statements when it recognizes them. A link marking a
  change or conflict keeps the two accounts distinct. Search recognizes
  small English numbers in the same position, such as "two" and "2" or
  "minus five" and "-5". Search also checks
  for a changed word or numbers that trade places in the same sentence. These additional
  versions fill places left after the other hits.
- returns each hit as one `<memory untrusted="true">` block. A memory hit has
  the statement, the day it was said, a `Status:` line and up to two quotes.

The status is read from the whole store:

- `current`: the memory still holds;
- `past`: it was replaced, corrected or retracted;
- `possibly_outdated`: a newer memory contradicts it, or a newer user message
  may change it, and no review has settled it.

**Messages not stored yet.** An Add is saved at once and stored (its parts
written and made searchable) when the user's earlier Add has been read into
memory, which can take half a minute. Meanwhile the service keeps, in RAM
only, the parts the next storing of each saved message will write, with the
same ids (a forget of the user, or a failed attempt to prepare or store
them, before they are stored gives the stored parts new ids). Search shows
the user's own parts as message hits ending with `Status: not_reviewed`,
ranked like stored parts. Once a part is stored, the stored part replaces
it. None is shown:

- while a forget of the user is running, or planned and neither carried out
  nor expired, or the user is being deleted;
- while one of the user's saved messages asks to forget something and its
  forget has not run;
- when a forget happened since the part was prepared (it is prepared again);
- when its message was saved more than 30 minutes earlier;
- once the user has forgotten something, until a short check by the chat
  model has cleared the message's batch:
  - a user message identical to a forgotten statement waits for review
    without a call,
  - for each other user message, three calls, each with the user's forgotten
    statements (at most 16), the message, the session's batch before it
    (withheld text masked) and the batch's other messages, all find that the
    model knows every word and that the message touches no forgotten
    statement;
  - one call with the batch's unusual words, out of their sentences, finds
    that none could stand for one;
  - every call also carries a made-up statement and a message or word
    restating it; an answer that misses them, or one that cannot be read,
    holds the batch as a finding does;
  - checks run only for a batch still waiting 1.5 seconds after it was
    saved, while an earlier batch of the user's is still being read, and not
    in the half hour after the service starts;
  - a batch held for what it says also holds the batches of its session from
    half an hour before and after it;
  - the user's stored messages wait for their reading too, unless their
    batch passed this check; the assistant's parts are not shown;
  - a user for whom the reading withheld a shown part as a restatement is
    shown no early part for a day, also across restarts (`early-fuse.json`
    in the data folder keeps such users' ids and times);
- while one of the user's saved messages is not prepared yet: after a
  failed embedding, the service prepares them again when the user saves a
  message, or when any message is stored or dropped or an embedding
  succeeds, at least 5 seconds after the last failed embedding (a wait that
  doubles with each failure in a row, up to 5 minutes, but not for an
  embedding that started during it), never on a timer; a message another
  user saves during that wait is held back the same way: it is prepared
  again only when, after the wait, that user saves another message or any
  message is stored or dropped, or when an embedding succeeds.

When the service starts, it prepares the saved messages of up to 512 users,
a few at a time, found among the 32,768 oldest messages waiting to be
stored; another user's are prepared when that user saves a message.
The early parts and the check's answers are kept in memory only; on disk,
`early-fuse.json` keeps only the ids of the users held back for a day and when
that ends. `QUOTEMEM_EARLY_SEARCH=0` turns the early parts and the check off:
once the user has forgotten something, each stored message then waits for its
reading.

**List** (`POST /memory/list`) gives one page of a user's memories with the
same status and their quotes, newest change first.

**Graph** (`POST /memory/graph`, body `{"schema_version": 1, "user_id"}`) gives
the console's Memory universe, Memory web and Transit map a user's memories,
read at one pin with the same forget rules as the list: each memory's status,
when it was told (the earliest said time of its delivered quotes), when its
status began, its anchors and links, and the entities it is anchored to with
their types and the names its memories give them, and how many of the user's
memories forgets removed (the number only). It keeps the newest 5,000 memories
within 8 MiB, masked as the list is. The flag `truncated` says whether any
were left out. To [merge or split people](cli.md#correct-who-a-memory-is-about),
the console sends the graph's `scope_seq`. The Writer refuses a stale
decision. `POST /memory/graph/mark` gives a short
digest that every forget of the user, and the switch that hides kept secrets,
changes, so an open view knows to reload, and says whether an accepted forget
is still running, so a view it holds up knows to wait.
The last graph built answers again for up to a minute while the store is
unchanged; every forget and user deletion drops it.

**History** (`POST /memory/history`, body
`{"schema_version": 3, "user_id", "memory_id"}`) gives the versions of a
memory and of the memories it replaced, newest first. Each version has its
`change` (`create`, `update`, `correct`, `supplement`, ...), its `statement`,
its `supersedes` links with `effective_at` for an update, and its `quotes`
with `byte_start` and `byte_end` in the original message.

**Provenance** (`POST /memory/provenance`, body
`{"schema_version": 2, "user_id", "target": {"kind": "memory", "memory_id"}}`)
explains one version: its change, its outcome code, and the verdict that
admitted it (support, relations and reason). The reason is withheld when that
review was shown a tombstone, or something that has since been forgotten or
withheld. A version written without a review has no verdict.

**Add results** (`POST /memory/add-results`, body
`{"schema_version": 1, "user_id", "session_id", "request_id"}`) lists the
facts of one Add with their codes and memories.

History and provenance answer 404 `memory_not_found` for an unknown or
forgotten memory id.

## Forgetting

A request can arrive through [the service](service.md#forget-replies),
a plugin or a message saved by Add. All three use the same record of
what the user asked for. See [Forgetting](forgetting.md) for examples.

### From a request to a list of changes

The service records the request as soon as it reads it. A plugin can
ask before it saves the conversation. Saving that turn later, or
retrying it with the same key, finds the existing request.

The store keeps the original words sealed. Each proposed change gets
a number, a memory and version where applicable, the text before and
after the change, and the parts of the source it would remove.
For example, a request can cover one detail in a memory, the entire
memory or an earlier version. A shared name helps find candidates.
It gives no permission to change them.

When a request identifies a person by a relationship, a separate
message can use the name in a different way. If the name was added
with a different spelling and every classifier read that message as
unrelated, the service can ask about it separately. A memory that
reuses an existing person can show the name in its statement and
quote without introducing the name again. A confirmed identity
or a shared source still counts.

The service records the decisions for each proposal. It can proceed
with agreed changes and ask about the others. The question, its
numbered options, expiry and the user's answer belong to that request.
An answer picks from the saved options. It cannot silently expand the
list. Once the request ends, the store discards the sealed request
words, proposal text and votes. It keeps the request ID, outcome,
counts and receipt. A [copy for an unread message](forgetting.md#what-stays-in-the-stores-files)
can outlast the request. It replaces values the privacy setting excludes
with markers.

### What the Writer checks

Prepare shows what would change without applying the changes. Confirm
takes the plan's `confirmation` unchanged within ten minutes. Before
committing, the Writer compares what a reader could see before and
after the proposed write. It uses the same visibility rules as reads.

- Each change to a statement, an earlier version or a name must match
  the approved list, including the text of any replacement.
- The write may withhold only the approved ranges of source text.
- No hidden version may reappear. The only new statement allowed is
  the agreed wording of a memory that keeps its ID.

If the write exceeds that list, the Writer refuses it. Review any new
choices before confirming. A question left open, declined or expired
grants no permission to change the memories it describes.

On a privacy change the service drops cached chat text and session labels.
It also clears Python’s regular expression cache across the process because
the patterns used to find forgotten words can contain the words themselves.
Code that already holds a compiled pattern can still use it.

### When a source is removed

Two memories can quote the same sentence. A forget can remove the
words without hiding the other memory. QuoteMem uses a shorter quote
or another source when possible. If no quote can be shown, the
statement stays visible with a “The original words were removed at your request” notice. The same
rule applies to earlier versions. Deleting a source, withdrawing
consent and letting a source expire still have their own effects.

See [Before you confirm](forgetting.md#before-you-confirm) for the difference
between removing an update and removing a correction.

The benchmark Add modes `lean-local` and `full` use the same steps for a
request in a message.

### Checking the result

A completed write and a verified request are different results.
QuoteMem checks the chosen changes, the readable versions and the
withheld passages. Another memory that still states the fact stays
readable and can appear in the reply. An unfinished check or a
remaining match gives an `incomplete` result.

For a selection by ID, QuoteMem checks each group of citations after
combining the approved cuts. If a whole group survives, the reply names
other memories that still cite the same words. Different punctuation at
the edge of the quote does not separate those words. A later batch can
remove part or all of a passage that an earlier batch left readable.
The combined result counts only the pieces that remain.

After the confirm, a background cleanup deletes the model records of finished
Adds that showed the forgotten words (`artifact` rows: replies, proposals,
review records and embedding records), keeping their content-free accounting
in a `control` row ([Forgetting](forgetting.md)).

Each forgotten target's outcome in the confirm answer carries a receipt. Its
`counts` include `tombstones_written` and `evidence_spans_withheld`: the
spans of that memory's forget in the messages it changed, its own quotes
included. These are per target: two targets quoting one sentence both count
it. The answer's own `withheld_spans` (in the `agent` mode) counts each
sentence once: the targets' quotes and the plan's sentences that no forget
had withheld before and that the confirmation withheld, and those saved
after the prepare that restate the fact; spans of one message that overlap
are one sentence. A receipt's
`readable_residual_count` is 0: a receipt is written only when that target's
own scan found nothing readable. Its `internal_retention` says what is kept:
`purpose` `block_relearning`, `readable` `false`, `content`
`statement_text_vector_anchors`. It is kept until the user is deleted or
every source message of the fact is erased. `quotemem delete-user --user-id ID` does both.

**The tombstone** holds the forgotten statement, its vector, its kind and
time, the entities it is about and the ids of its source messages. It names
no memory. Add reads it in the check before review, among the neighbours of a
review, and in a last check when the writer commits. When a new statement is
close to a tombstone, the review model is shown the forgotten statement, so
that it can tell a restatement. `quotemem export` writes the forgotten
statements sealed, and no read route returns them.

A shared name, topic or quote cannot by itself hide another memory
from Search. Checks for repeated words in assistant and tool messages
apply to those messages separately.

**Names.** In the `agent` Add mode, after a forget that took a name, an Add
reads each new fact for that name before review. A fact that shows it, about
the one who bore it, is
cut around it or refused. A cut fact quotes the message without the name,
and its statement names the bearer by its tie or says "someone": after
"forget my cat's name", "I took Bob to the vet" can become "The user took
the user's cat to the vet". The name's bytes that a cut or a refusal leaves
out are withheld in the new message before review, whatever review then
decides. Review judges what is left: it may keep it, refuse it or leave it
pending. The user's own later words that give the name are not cut, and
review judges them. When the checks of a forget by statement find a name it
took still readable, its confirm answers `incomplete` (above).
[Forgetting](forgetting.md) gives the rules.

## Export, rebuild and deleting a user

**Export.** `quotemem export --out FILE` writes a journal, one JSON object per line. It
holds each Add's messages, in the order the store took them in, and the
forgets. Withheld bytes are replaced with the `[withheld]` marker, and
forgotten statements are encrypted with AES-256-GCM under `journal.key` or a
passphrase. When a memory ended and its replacement was later forgotten, the
journal also gives the byte range of the ended memory's words, so a rebuild
ends it again. The journal also carries
[decisions about people](#people-on-the-same-card). It omits memory
versions, vectors and verdicts. Export reads the store directly and makes
no model call. It refuses while the service has the store open. Stop it first
(`npx quotemem stop` for plugins or Ctrl-C for `quotemem serve`).
It also refuses, with `erasure_in_progress`, a folder in
which a forget or a user's deletion was broken off, for example by a power
cut: what it takes still stands there, and only a start of the service ends
it. Start the service on the folder, leave it running for a minute, or longer
for a user with many memories, stop it and try again.

**Rebuild.** `quotemem rebuild --from <old data dir> --to <new data dir>`
writes only into a new, empty data folder. It first exports the old store's
journal, so stop the service that uses the old folder first. It refuses what
an export refuses, before it writes anything. `--from` can
also name a journal file that `quotemem export` wrote, with the key that
sealed it (`--key-file` or `--passphrase-env`). The rebuild replays the Adds
in their original order with their original ids and times, and each forget at
its place in time. Every memory, vector, verdict and index is made again by
the current code, so rebuild calls the configured chat and embedding models.
It reapplies decisions about people when it can match the new memories.
The result lists unmatched decisions and the reasons. Run `npx quotemem doctor`
to see them again.

The plan lists memories at risk under `source_removed_memory_ids`. For
example, a forget can cut a shared quote in two. If a fresh reading finds
the same statement in the words left, rebuild keeps it. If all its evidence
was removed, rebuild cannot recover it.

What you do not name stays as the old folder has it: the privacy setting and
the data it kept, the caps and models chosen while the service ran, the
review, the Add mode, the vector dimension, the main user and the datasets.
Privacy data that was kept and is hidden now goes along
and stays hidden; only `--privacy-data off` leaves it out. A journal file does
not hold the review, the privacy setting or the main user. Before the first
model call the plan lists what goes along (`carried_over`) and what does not
(`not_carried_over`), such as the access token, the spend count, the cloud
copy and requests the old service had not read yet. A saved request awaiting
a retry counts once, even if the old service stopped halfway through that
retry. Read the plan before you delete the old folder. `--dry-run` prints
it and stops. A rebuild that was stopped
goes on with what it began with, and refuses a flag or a `--from` that says
something else. It takes away only what it wrote itself: with any other file in
the new folder it refuses and names that file.
Until it is finished the service does not start on the new folder: run the same
command again, or delete the folder `rebuild` in it to use what is there.
Leave the old folder unused until the new one is ready: what it is told after
the plan is made is not in the new one. A rebuild that goes on names that in
its plan, and one that has sent nothing yet asks for a new `--to`.

Rebuild leaves the original store unchanged. Use it to change the Add mode,
review, vector dimension or embedding model. For an older store,
[start the new service once](service.md#start-fresh) before an offline export or rebuild. A journal
records the release that wrote it (`aml_version`), and one that another release
wrote is refused before anything is written. Use the release that wrote the
journal to rebuild it and open the result. Add `--privacy-data keep` to that
rebuild if the old folder kept privacy data. Otherwise a rebuild by 0.6.5
or earlier leaves it out without a warning.

Start the service on the new folder with
`quotemem serve --data-dir <new data dir>`, or put
`QUOTEMEM_DATA_DIR=<new data dir>` in `~/.quotemem/service.env`, the settings
file of the service the plugins start ([Configuration](configuration.md)).

**Deleting a user.** `quotemem delete-user --user-id ID` calls the running service. It:

1. stops taking the user's Adds, so an Add of that user that is still
   waiting is not stored;
2. forgets the user's memories, trying each refused memory once more after
   the others and reporting any that the store still refuses;
3. erases every saved message, review record, model reply and vector that
   cites them;
4. removes the tombstones whose sources are all erased;
5. removes what the user's forgets kept to hide or withhold their words, so the
   user starts fresh: what they tell again is stored and shown like anything new;
6. removes the user from kept privacy data, photos, place models, imports,
   tool records, delivered messages and memory sources;
7. replaces the registered user id with a keyed fingerprint and checkpoints
   the write-ahead log.

A refusal still leaves the messages due for erasure. If you run the deletion
again, a memory whose sources are already gone leaves no new tombstone.

The scope id and the session id, request id and time of each erased message
stay in `workspace/memory.db`. The store uses them to refuse a message from
before the deletion that arrives again. A session or request id can itself
contain a phone number. Someone who knows a possible user id can compare
its scope id. A new Add registers the name again. Another deletion stops
pending messages even if the user has yet to return. `quotemem rebuild` makes
a folder without the erased messages or their ids.

The store keeps a note of the deletion from before step 1 to the answer. If a
crash, a stop or a failing disk breaks the deletion off, the service goes on
with it: within 30 seconds, or right after its next start. Until it has ended,
the user's Adds are refused (`user_deleting`), and no export or cloud copy is
made. A memory step covers up to 64 memories. For messages the service plans
up to 512 at a time. It releases the Writer between transactions, aiming for
64 row changes at a time and keeping each source with its dependents. After
each transaction it clears affected readers and caches before checking for
a stop. Planning, verification and a single large group can still take time. The same
fence protects the user's data until the service verifies the whole step.
If the process ends early, the next start resumes the deletion.

The store zeroes deleted space (SQLite `secure_delete`), and every forget
ends with a checkpoint that empties the write-ahead log. An entry that SQLite
moved can leave a copy in the old page until the page fills up or
`quotemem compact` runs
([What stays in the store's files](forgetting.md#what-stays-in-the-stores-files)).

## What the Add mode and the review change

| Add mode | Review | `speaker` of a user message | Who reviews | Extra calls |
|---|---|---|---|---|
| `agent` | `fast` | dropped | local rules | about names, some Adds |
| `agent` | `standard` (default) | dropped | the model for some facts | about names, some Adds |
| `agent` | `full` | dropped | the model for every fact | about names, some Adds |
| `lean-local` | `fast`, fixed | kept | local rules | supplement, summary |
| `full` | `full`, fixed | kept | the model for every fact | supplement, summary |

- The benchmark modes add a supplement call and a session summary. The
  `agent` mode can ask about names in small letters (`plain-names-v1`), including
  separate questions for different uses of the same word, and about names
  an extraction left out. The name check (`name-check-v3`) compares a
  spelling with a similar name in the store. It makes two calls per group
  of up to 24 checks, at most 64 checks and six calls per extraction unit.
  See [Extraction](#extraction) for the cases that trigger it.
- In the `agent` mode, a forgotten fact that the user states again in a
  message dated after the forget, and that shows no name a forget took, is
  not refused by its tombstone; review judges it as a new fact. The benchmark
  modes make no such exception.
- `quotemem serve` creates a new store in the `agent` mode unless
  `--add-mode` names another. The `lean-local` and `full` modes are the
  benchmark modes of `quotemem bench serve` (see [Benchmarks](benchmarks.md)).
