# QuoteMem demo

`demo.mjs` tells one short story to a running QuoteMem service and prints what
the service does with it. **Use a separate service with an empty data
folder.** The demo saves messages and confirms a forget. By default the
service treats personal user IDs as names for the same person, even the
random ID the demo generates. See [Several users](../../docs/service.md#several-users).

0. It prints the store's Add mode and review, from `GET /agent/status`.
1. Chat 1: "I live in Beijing. My cat is called Bob. I work as a nurse."
2. Chat 2: "I moved from Beijing to Shanghai last month."
3. It lists the memories with their quotes and shows the history of the city.
   The old version is kept as `past`. It prints the link from the new memory
   to the one it replaces, and the byte range of the new memory's quote,
   checked against the message. It then asks `/memory/provenance` for the review behind the
   new memory: the relation it found and the reason.
4. It searches "Where does the user live now?" and prints the first hit with
   its quote.
5. Chat 3: "Forget my cat's name." It prepares the forget, prints the
   memories that state the fact, any memory the forget will reword, and the
   prepare's notice that a tombstone is kept, and confirms it. From the
   receipt it prints how many tombstones were written and sentences
   withheld, that nothing readable is left, and that the tombstone is kept
   only to block relearning and cannot be read.
6. It lists the memories again and searches for the cat's name.
   "The user has a cat." is there; the name is gone. It then reads the history
   of every memory from before the forget: none still holds the name. If the
   forget deleted a memory, that memory's history answers 404
   `memory_not_found`. A memory the forget reworded keeps its id, and its
   history shows the earlier versions redacted, without the name.
7. Chat 4 names the cat again in three messages: "My cat is called Bob."
   without a date, as in an old chat imported later; the question "Is my cat
   called Bob?"; and the assistant's answer. None of them is the user telling
   it again after the forget, so the tombstone's check applies to each. It
   prints the counts, the reason codes and whether "Bob" is in the memories
   or the search.

With `--relearn` it adds step 8: in chat 5 the user says, dated now, "For the
record, my cat is called Bob.", with the current time as its `timestamp`. In
the default `agent` Add mode these are the user's own words giving the name
after the forget, so the tombstone does not refuse them and review judges
them as a new fact. The demo prints each current memory that names Bob, its
quotes, and whether it quotes chat 1.

It calls the HTTP routes `GET /health`, `GET /agent/status`, `/memory/add`,
`/memory/list`, `/memory/history`, `/memory/provenance`, `/memory/search`,
`/memory/forget/prepare` and `/memory/forget/confirm`. At the end it runs
`quotemem memories` for the same user.

## Run it

The demo runs from a clone of the repository. You need Node 20.3 or later and
the `quotemem` command, set up once with `npm install -g quotemem` and
`quotemem setup`. It calls your models and may cost money. Pick a free
port. In a terminal with the clone, start a separate service in the
foreground and wait for it to open. Keep this terminal open.

```bash
git clone https://github.com/QuoteMem/QuoteMem.git
cd QuoteMem
demo_dir=$(mktemp -d)
printf '%s\n' "$demo_dir"
quotemem serve --data-dir "$demo_dir" --multi-user --port 28766
```

In a second terminal in the clone, replace `/path/to/demo-folder` with
the printed path. The script waits up to a minute for `GET /health`
and reads the token from this folder.

```bash
export QUOTEMEM_URL=http://127.0.0.1:28766
export QUOTEMEM_DATA_DIR=/path/to/demo-folder
export QUOTEMEM_TOKEN_FILE="$QUOTEMEM_DATA_DIR/token"
node examples/demo/demo.mjs
```

`node examples/demo/demo.mjs <user id>` uses the user id you give, and
`node examples/demo/demo.mjs --relearn` adds step 8. Each run
calls the chat and embedding models of your service a few times; saving
takes a few seconds to a minute per chat.

When you finish, press Ctrl-C in the first terminal. Close the second
terminal to discard its settings. Keep the demo folder separate from your
own store.

## One run

This is one real run with the default preset. The first line, the model's
own reason and the closing `quotemem memories` list are left out (`...`):

```text
$ node examples/demo/demo.mjs
...
0. The store: Add mode agent, review standard
1. Chat 1, the user says: "I live in Beijing. My cat is called Bob. I work as a nurse."
   stored: 4 added
2. Chat 2, the user says: "I moved from Beijing to Shanghai last month."
   stored: 1 corrected
3. The memories, each with its quote:
   [past] The user lives in Beijing.
     quote: "I live in Beijing."
   [current] The user moved from Beijing to Shanghai last month.
     quote: "I moved from Beijing to Shanghai last month."
   [current] The user has a cat.
     quote: "My cat"
   [current] The user's cat is named Bob.
     quote: "My cat is called Bob"
   [current] The user works as a nurse.
     quote: "I work as a nurse."
   history of the city, newest first:
   update: The user moved from Beijing to Shanghai last month.
   create: The user lives in Beijing.
   it replaces: "The user lives in Beijing." (update, from 2026-10)
   quote: bytes 0-44 of chat 2: "I moved from Beijing to Shanghai last month."
   the review behind it:
   update of "The user lives in Beijing." (corrected: updated)
   reason: ...
4. Recall:
   search "Where does the user live now?", first hit:
   The user moved from Beijing to Shanghai last month. (said on Wednesday, 25 November 2026)
   Status: current
   - user: "I moved from Beijing to Shanghai last month."
5. Chat 3, the user says: "Forget my cat's name."
   prepare, states the fact: The user's cat is named Bob.
   prepare, notice: forget_keeps_unreadable_tombstone_v1
   confirm: verified
   receipt: tombstones written 1, sentences withheld 2, readable left 0
   tombstone: kept to block relearning, readable: false
6. After the forget:
   [current] The user has a cat.
     quote: "My cat"
   [past] The user lives in Beijing.
     quote: "I live in Beijing."
   [current] The user moved from Beijing to Shanghai last month.
     quote: "I moved from Beijing to Shanghai last month."
   [current] The user works as a nurse.
     quote: "I work as a nurse."
   search "What is the name of the user's cat?", first hit:
   The user has a cat. (said on Wednesday, 25 November 2026)
   Status: current
   - user: "My cat"
   "Bob" in the memories or the search: no
   history of a memory the forget deleted: 404 memory_not_found
   "Bob" in any history: no
7. Chat 4 names the cat again: an old chat imported without a date,
   then a question and the assistant's answer:
   user, no date: "My cat is called Bob."
   user: "Is my cat called Bob?"
   assistant: "Yes, your cat is called Bob."
   stored: 1 rejected
   reasons: denied_by_forget
   "Bob" in the memories or the search: no
...
```

- `stored: 1 corrected` is the Add's answer. It counts updates, corrections
  and retractions together, and the reason code (`updated`) says which.
- The receipt counts the tombstones written and the sentences of the saved
  messages that now read `[withheld]`.
- `readable left 0` means none of the matches the service checked remains readable.
- The notice says that the forgotten statement is kept, unreadable, only to
  block relearning. `quotemem delete-user` removes it.
- In chat 4 only the undated user message gives a fact, and it is refused.
  A question and the assistant's reply never support a fact.

## What differs between runs

The model writes the statements, picks the quotes and gives the reasons, so
their wording can differ from run to run. How it splits chat 1 decides what
the forget does:

- Chat 1 can become 4 facts, among them "The user has a cat." and
  "The user's cat is named Bob.". The forget then deletes the memory that gives
  the name, and its history answers 404 `memory_not_found`.
- It can become 3 facts, with "The user's cat is named Bob." as the only
  memory about the cat. The forget then rewords it to "The user has a cat."
  (`prepare, reworded to: ...`), and it keeps its id.
