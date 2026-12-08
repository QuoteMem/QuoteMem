# Commands and the memory list

## See what is remembered

Ask any agent, for example "what do you remember about me?": it lists the
memories with the `quotemem_memories` tool. In a terminal,
`quotemem memories` (or `npx quotemem memories`) prints each memory's status,
statement, dates and quotes; `--json` prints the same list as JSON, and
`--status current|past|possibly_outdated|all` and `--user` choose what to list.
`--user` selects an explicit user in either command. Without it, the Python
CLI uses `QUOTEMEM_USER_ID` from its environment, then your OS user name.
The npm wrapper can also read `QUOTEMEM_USER_ID` from the plugins' settings
file (`~/.quotemem/env` by default). If that file sets a different user than
your shell would select, pass the same `--user` to either command.
`quotemem memories --html memories.html` writes one local, read-only page
with a search box: it holds no token, loads nothing from the network and only
you can read it. These only read the memory, from the running service or,
when it is stopped, from its data folder. Forgotten memories never appear.

## Open the memory console

`quotemem open` opens the memory console of the service on this computer: the
memories, the agents using them and what each one did, with buttons to add,
correct and forget memories. It opens in a window without browser bars when
Microsoft Edge, Google Chrome, Chromium or Brave is installed, else in the
default browser. Only when neither can be opened does it print the link: it
works once, for one minute, and is never written to a file.

```bash
quotemem open                 # the service at QUOTEMEM_URL, else the one on this computer
quotemem open --no-window     # Python command only: print the one-time link instead
```

- The npm command (`quotemem open` or `npx quotemem open`) starts the service
  when it is not running and automatic start is allowed (after
  `quotemem setup`, unless `QUOTEMEM_AUTOSTART=0`), the way the plugins do,
  then waits up to 90 seconds until it serves. The first start downloads the
  service and can take longer; run `quotemem open` again once it is up.
- The Python command (`uvx quotemem open`, or `quotemem open` from a `pip`
  install) does not start a service. It finds the service and its token as
  `quotemem memories` does ([Reaching the service](#reaching-the-service)).
- Both ask the service for a one-time sign-in code (`POST
  /agent/console/code`, with the token, after the same listener check as
  every plugin request), and show the [tray icon](configuration.md#tray-icon)
  again if it was hidden.
- The console answers only on this computer's loopback address, so the URL
  must name `localhost`, `127.0.0.1` or `[::1]`. With a `QUOTEMEM_URL` on
  another computer, run `quotemem open` there.

## List the memories

`POST /memory/list` returns one page of a user's memories. It takes the same
bearer token as `/memory/search` (`TOKEN_FILE` is set as in the
[quickstart](service.md#quickstart-quotemem-serve)).

```bash
curl -s http://127.0.0.1:28765/memory/list \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
  -H "Content-Type: application/json" \
  -d '{"user_id": "u1", "status": "current", "limit": 50}'
```

- The body takes `user_id` (required), `status` (`current`, `past`,
  `possibly_outdated` or `all`, the default), `limit` (1 to 200, default 50)
  and `cursor` (the `next_cursor` of the previous page). Any other body
  answers 422 `invalid_request`.
- The answer holds `schema_version` (`1`), `memories`, `next_cursor`
  (`null` on the last page) and `counts`: how many memories have each status,
  whatever the filter.
- Each memory has `memory_id`, `statement`, `status`, `kind`,
  `created_at_ms`, `updated_at_ms`, `quotes` (each with `role`, `speaker`,
  `said_at_ms` and `text`), `supersedes`, `superseded_by` and `source`: the
  tool whose Add saved it, as that tool named itself (`client`, `version`,
  `at_ms`, `action`), or `null` when the service kept no record
  ([Which tool saved a memory](service.md#which-tool-saved-a-memory)).
- The status is the one Search's `Status:` line gives. The newest change
  comes first (`updated_at_ms`, then `memory_id`), so a page boundary stays
  stable while memories are added.
- Nothing forgotten is listed, and withheld words are never shown. A user the
  store has never seen gets an empty list.

`quotemem memories` shows the same list in a terminal:

```bash
quotemem memories --user u1                       # text
quotemem memories --user u1 --json                # the /memory/list answer, pages merged, with its source
quotemem memories --user u1 --html memories.html  # one read-only HTML page
```

- The text shows each memory's status, statement, dates, the tool that saved
  it as that tool named itself (for example `saved by claude-code 0.4.0`, or
  `saved by an unknown tool` for an Add that named none) and up to three
  quotes, then the counts.
- `--user` (default: `QUOTEMEM_USER_ID`, else your OS user name, else `default`;
  pass `--user default` to see what `quotemem serve` stored for requests that
  name no user), `--status` (`all`, `current`, `past` or
  `possibly_outdated`) and `--limit` choose what to list. `--limit` defaults
  to 50; with `--html` every memory is listed.
- It asks the running service, or reads the stopped store read-only
  ([Reaching the service](#reaching-the-service)). It refuses while another
  process holds the store. Read from the store, a quote names only the
  speaker's role.
- `--html FILE` writes one self-contained page with a filter box (mode 0600).
  It holds no token and loads nothing from the network. A file already at
  `FILE` is replaced.

## Keep a cloud copy

`quotemem cloud` keeps an end-to-end encrypted copy of the store in a folder
you choose: an external disk, a network drive, or a folder a cloud drive
syncs ([Cloud copy](service.md#cloud-copy)). Every command but `restore` asks
the running service, found as the other commands find it (`--data-dir`,
`--url`, `--timeout-seconds`). A failure prints one JSON line on stderr and
exits 1.

| Command | What it does |
|---|---|
| `quotemem cloud enable --folder PATH [--frequency MODE]` | Checks the folder, shows your 24-word recovery key once, asks you to type two of the words back, and turns the copy on; the first copy starts at once |
| `quotemem cloud status [--json]` | The state, folder and free space, frequency, last and next copy, key version and anything that needs attention; with the service stopped, what its settings say |
| `quotemem cloud sync [--wait] [--wait-seconds N]` | Copies now (only what changed); while a forget, its cleanup or an Add is under way, the copy starts as soon as it ends. `--wait` follows the copy until it is up to date (at most an hour unless `--wait-seconds` says otherwise) and stops early when the folder is missing or the copy needs attention |
| `quotemem cloud frequency manual\|15min\|hourly\|daily` | How often a copy is made; `manual` copies only when you run `sync` |
| `quotemem cloud pause`, `resume` | Stops and restarts copying; a forget still deletes the copy at once while paused |
| `quotemem cloud verify` | Checks that the 24 words you type open the copy (they are never kept) |
| `quotemem cloud recovery` | Replaces the recovery key; the copy is made again under a new key, and until that copy is finished only the old words open it |
| `quotemem cloud disable [--keep-copy] [--yes]` | Turns the copy off and deletes it from the folder; `--keep-copy` keeps it when the folder is unavailable, another computer keeps it, or the copy cannot be deleted |
| `quotemem cloud reupload` | Makes a new copy in the configured folder when the existing copy is missing or damaged |
| `quotemem cloud restore --folder PATH [--data-dir NEW] [--no-continue]` | Restores the store from the copy into a new data folder, offline, with your 24 words |

Run `enable`, `recovery`, `disable`, `pause`, `resume` and `reupload` in an
interactive terminal. Check the action, folder and reference in the QuoteMem
tray notification or the terminal running `quotemem serve`. Enter the matching
code in the CLI. The console uses the same approval. With `disable --yes`,
the CLI skips the prompt to type “turn off” and still asks for the code. To
change folders, approve turn-off, then approve setup in the new folder.

On a headless Linux machine, run `quotemem serve` in a foreground terminal
with its output attached. Run the cloud command from a second terminal on
that machine. Over SSH, allocate a terminal to the service session and keep
it open while you approve the command. If the service normally runs in the
background without a tray, use its foreground invocation for the approval.
Typed codes and recovery words are entered without echo.

`enable` prints the words like this, then asks for two of them:

```text
Your recovery key. Write these 24 words on paper, in order, and keep it safe:

   1 abandon      2 ability      3 able         4 about
   ...
QuoteMem does not keep these words. Without them nobody can open the copy, not even you.
```

`restore` runs with the service stopped. The target data folder must be
missing or empty (by default the default data folder). It reads the copy's
release first: a copy made by another release is refused with the
`uvx --from quotemem==<version>` and `npx quotemem@<version>` commands that
restore it. Then it asks for your 24 words, writes and checks every file,
moves the store to its new folder and prints the embedding model the service
on this computer must use. When the service starts there, this computer takes
the copy over and the old computer stops copying; `--no-continue` only tests
the copy and leaves it with the old computer. `npx quotemem cloud ...` runs
the same commands.

## Reaching the service

`quotemem memories`, `quotemem repair` and `quotemem delete-user` find the
service as the plugins do.

- The URL is `--url`, else `QUOTEMEM_URL`, else the address the running
  service recorded in `<data-dir>/service.json` when its port is 28765 or
  8765, else `http://127.0.0.1:28765`. `QUOTEMEM_URL=http://127.0.0.1:8765`,
  the earlier default address, gives way to that recorded address.
- The token is `QUOTEMEM_TOKEN` (`QUOTEMEM_HTTP_AUTH_SECRET` also works),
  then the file that `QUOTEMEM_TOKEN_FILE` names. For a service on this
  computer only, it is then `<data-dir>/token` (`--data-dir`, else
  `QUOTEMEM_DATA_DIR`).
- A service is on this computer, for its token file, when its host is
  `localhost`, `127.0.0.1` or `[::1]`. `127.0.0.2`, `0.0.0.0`, `[::]` and
  `localhost.` are not.
- Before the token goes to a URL that reaches this computer (those three
  hosts, any other `127.` address, `0.0.0.0`, `[::]`, `localhost.` and names
  under `localhost`), the program on its port must prove that it holds the
  token (`GET /agent/listener`), and the request goes on the connection the
  check went on; the check itself keeps to `--timeout-seconds` in all.
  Without that proof no request with the token is sent, to a service from
  0.3.2 or older too: see "Two people signed in at once" in
  [agents.md](agents.md).
- A URL is refused with `schema_invalid` exactly when the plugins refuse it.
  After `http://` or `https://` it needs a host of letters, digits and
  `._~-`, or a bracketed IPv6 address. An optional `:port` of digits may
  follow, then `/`, `?`, `#` or the end. So a backslash, a space, `%` or `@`
  in the address is refused: a browser's URL parser and Python's would read
  another host.
- A host that a browser's parser would rewrite is refused too. An IPv4
  address must be four decimal numbers without a final dot (`127.0.0.1.`,
  `127.1` and `2130706433` are refused). An IPv6 address must be in its
  shortest form (`[0:0:0:0:0:0:0:1]` is refused).
- `npx quotemem <command>` hands these commands the plugins' settings
  ([Install matrix](agents.md#install-matrix)).

`quotemem memories` also decides where to read:

- When no service on this computer answers, it reads the stopped store in the
  data directory. A service on another computer that does not answer is
  `service_unreachable`.
- Without a token, it refuses with `authentication_failed` when a service
  answers at the URL, rather than read a store that may not be that
  service's.
- A service on this computer may serve (`/agent/ready`) and refuse the token
  while no process holds the data directory's store. That service serves
  another store, so `memories` reads the stopped one. While what answers
  there is not serving (a service still starting, or not a QuoteMem service),
  the refusal stands.
- The listing always says where it came from: a last `source:` line, and
  `source` in `--json` and in the `--html` report
  (`{"kind": "service", "url": ...}` or `{"kind": "store", "data_dir": ...}`).
