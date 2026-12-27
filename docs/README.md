# QuoteMem documentation

**From 0.6.7 or earlier, [start 0.6.9 with an empty folder](service.md#start-fresh).**
Keep the old folder untouched and use the release that made it to open it.
You can import conversations from the original chat files. Review them first
because earlier forget decisions do not carry over.

QuoteMem is an auditable long-term memory service for conversational agents.
QuoteMem tries to store memories in English. If it cannot verify a
translation, a memory can stay in the original language. Names and quotes
keep their original spelling. Each new memory quotes the words it came
from. When QuoteMem recognizes a change, it marks the old version as
replaced. Ask the agent to forget a fact and QuoteMem looks for matching
memories and passages to hide. It checks later messages for repeats.

## What it does

- **Move a data folder.** Quit connected agents and stop the service.
  [Move the whole folder](service.md#move-a-data-folder) and start QuoteMem
  at the new path. Let it finish checking the store.
- **Correct the people in your memories.** In the Memory web,
  [merge two cards for the same person or split one](cli.md#correct-who-a-memory-is-about)
  that mixes up two people. Preview the change before confirming.
- **Explore Parallel City.** In [Free walk](service.md#memory-universe-and-memory-web),
  use the keyboard or touch controls to walk, drive and jump onto cars.
  Cars can push each other in a collision.
- **Quoted evidence.** Each quote points to the original message by exact
  UTF-8 byte ranges. After a forget, a memory you kept can have a shorter
  quote or a note that the original text was removed.
- **Versioned supersession.** An update or correction writes a new version and
  closes the old one. History stays readable through `/memory/history`.
- **Forgetting with tombstones.** A person asks in chat or confirms a preview.
  An API client prepares a forget and then confirms it. If a request is
  unclear, QuoteMem asks with numbered choices.
  A forgotten fact leaves a record for checking later Adds. The
  review model can compare a new statement with the forgotten one. A
  direct statement by the user after the forget can count as a new fact.
  See [the limits](forgetting.md#limits) of these checks.
- **Recorded review decisions.** Before a new memory is written, a review step
  compares it with the existing memories it may update. Each decision is
  stored with a record of the neighbours it was made against (their ids and
  scores), so it can be audited and replayed. `POST /memory/provenance` shows
  the decision behind any version of a memory.
- **Add modes and reviews.** By default `quotemem serve` creates a new store
  in the `agent` Add mode. In it you choose how strongly it reviews
  (`QUOTEMEM_REVIEW`, see [Review](configuration.md#review)):
  - `standard` (the default) sends a new memory to a judge model when it may
    repeat or change a stored one, or in the other cases
    [Review](architecture.md#review) lists, and reviews the rest with local
    rules;
  - `fast` reviews with local rules only;
  - `full` sends every new memory to a judge model.

  Both services also support `lean-local` (local rules) and `full` (a judge
  model for every candidate). `quotemem bench serve` defaults to `lean-local`.
  The Add mode and the review are fixed when a store is created.

[How QuoteMem works](architecture.md) explains each step of an Add, a read and
a forget, and what each file and table of a store holds.

## Guides

| Page | What it covers |
|---|---|
| [A conversation, step by step](how-it-works.md) | How a move, a correction and a forget change what an agent can recall |
| [How QuoteMem works](architecture.md) | A store's files and tables, an Add, reads, forgets |
| [Run the memory service](service.md) | Install, `quotemem serve`, the HTTP routes, the memory console, the phone, datasets, past chats, the cloud copy, reporting a problem |
| [Configuration](configuration.md) | The review, and every setting of `quotemem serve` and `quotemem bench serve` |
| [Forgetting](forgetting.md) | Questions in chat, prepare and confirm, tombstones, what stays, the limits |
| [Commands and the memory list](cli.md) | Every `quotemem` command, reaching the service, listing memories, places and 3D models |
| [A chat file of your own](chat-file.md) | Import a chat from a file (JSON, JSON Lines, CSV or ZIP), with an AI or between people; how to write one |
| [Use with your agents](agents.md) | Setup, the install matrix, what each agent does |
| [The desktop app](desktop.md) | The Windows zip and the Mac app: no Python or Node; WorkBuddy, Claude Desktop, Cherry Studio |
| [Benchmarks](benchmarks.md) | The AMLB result, the benchmark service and tools |
| [Development](development.md) | Tests, CI and the changelog |

The [demo](../examples/demo/README.md) saves and forgets facts in a short
story. Run it with an empty data folder on a separate port.
