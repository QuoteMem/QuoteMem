# Commands and the memory list

Every command explains itself with `--help`. The npm command `quotemem` (or
`npx quotemem`) runs all of them. The Python command does not have the first
three rows. For those it exits 2 and prints
`` that is a plugin command: run `npx quotemem <command>` ``.

| Command | What it does |
|---|---|
| `setup` | Set the models, the keys, the review and the memory name ([Quick start](agents.md)) |
| `start`, `stop`, `status`, `doctor`, `autostart`, `uninstall` | The service in the background and its setup ([Quick start](agents.md)) |
| `install`, `mcp`, `hook` | Connect a tool, or take QuoteMem out of it ([Install matrix](agents.md#install-matrix)) |
| `open` | [Open the memory console](#open-the-memory-console) |
| `memories` | [See what is remembered](#see-what-is-remembered) |
| `forget` | [Review and confirm a forget](#review-and-confirm-a-forget) |
| `import` | Bring in what a tool kept ([Import past conversations](service.md#import-past-conversations)) or [a chat file](chat-file.md) |
| `settings` | [Show and change the settings](#show-and-change-the-settings) |
| `place` | [Places](#manage-parallel-city-places) and [3D models](#build-3d-models-of-places-from-your-photos) of Parallel City |
| `phone` | [Use QuoteMem on your phone](service.md#use-quotemem-on-your-phone) |
| `cloud` | [Keep a cloud copy](#keep-a-cloud-copy) |
| `serve`, `check` | Run the service; check its settings and models ([Run the memory service](service.md#quickstart-quotemem-serve)) |
| `export`, `rebuild` | [Export and rebuild](#export-and-rebuild) |
| `compact` | Clear the stopped store's free pages ([What stays in the store's files](forgetting.md#what-stays-in-the-stores-files)) |
| `remove-kept` | [Remove hidden privacy data for good](#remove-hidden-privacy-data-for-good) |
| `delete-user --user-id ID` | [Erase a user](architecture.md#export-rebuild-and-deleting-a-user) |
| `repair --user-id ID` | [Inspect](service.md#messages-that-wait) with `--inspect` or resume. |
| `report` | [Report a problem](service.md#report-a-problem) |
| `bench` | [Benchmarks](benchmarks.md) |

## Review and confirm a forget

Run one command against the [running service](#reaching-the-service).

```bash
quotemem forget --statement "Forget my cat's name."
quotemem forget --id ID
quotemem forget --conversation HANDLE --user USER
```

Copy an ID from [the memory list](#see-what-is-remembered). Repeat `--id`
for up to 100 distinct memories. For a [conversation](service.md#delete-memories-and-conversations),
use its `conversation` handle from `/memory/sessions`.

If you see numbered choices, enter your selection. Check the plan and type
`yes` to confirm. An empty reply cancels. The command exits 0 for a
`verified` result. Read [the result](forgetting.md#prepare-and-confirm)
before trying again.

## See what is remembered

Ask any agent, for example "what do you remember about me?": it lists the
memories with the `quotemem_memories` tool. In a terminal:

```bash
quotemem memories                           # status, statement, dates and quotes
quotemem memories --status current          # or past, possibly_outdated, all (the default)
quotemem memories --user "dataset:Work"     # a dataset, or another user
quotemem memories --json                    # the /memory/list answer, pages merged, with its source
quotemem memories --html memories.html      # one read-only page with a search box
```

- Each memory shows the tool that saved it by [its own
  name](service.md#name-your-tool) (`saved by claude-code <version>`, or `saved
  by an unknown tool` for an Add that named none). The text output shows
  up to three quotes. JSON and HTML include all the quotes in the listing.
- `--limit` is 50 by default; with `--html` every memory is listed.
- `--html FILE` writes a file that only you can read (mode 0600). It holds no
  token and loads nothing from the network. A file already at `FILE` is replaced.
- Without `--user` it lists the user the agents save under: `QUOTEMEM_USER_ID`,
  else the name `quotemem setup` saved in `~/.quotemem/env`, else your OS user
  name. A running service answers every name with its main user, except a
  dataset's and with several users ([Which user](service.md#which-user)). A
  stopped store is read by exactly the name you give.
- It changes nothing. It asks the running service, or reads the data folder of a
  stopped one ([Reaching the service](#reaching-the-service)), where a quote
  names only the speaker's role. It refuses while another process holds the store,
  and after a crash until the service was started once.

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
  then waits up to 90 seconds until it serves. It says what the service waits
  for, such as a model that does not answer. The first start downloads the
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

## Manage Parallel City places

The waterfront comes with QuoteMem. To use Place Bellecour in Lyon, choose
**Place** in Parallel City and confirm the download, or run the install
command. The download is 50 MB and uses 97 MB on disk. Map data comes
from Métropole de Lyon and IGN, 2018 to 2026.
Listing places makes no network request.

```sh
quotemem place list
quotemem place install lyon-bellecour
quotemem place remove lyon-bellecour
```

The service keeps downloading if you close the page. To resume after a
network interruption, choose **Try again**. If this computer cannot reach
GitHub, copy `lyon-bellecour-2-2.0.zip` from the
[separate map release](https://github.com/QuoteMem/QuoteMem/releases/tag/lyon-bellecour-2-2.0)
to it. Leave the ZIP intact. QuoteMem unpacks it when you run
`quotemem place install lyon-bellecour --file lyon-bellecour-2-2.0.zip`.
Both routes check the ZIP size and SHA-256 before unpacking, then verify
each file against the manifest. Allow room for the download and installed
files together. `quotemem place list` reports both sizes in bytes and shows
`ready` when the place is available.

If you have an earlier map, `quotemem place list` shows **New version, 50 MB**.
Run the install command again to replace it. QuoteMem keeps the old files
until the new map passes verification. You can also remove the old map
without downloading the new one.

Use the service’s `--data-dir` on each command if it uses a custom folder.
The pack and its credits, `ATTRIBUTION.md` and `SOURCES.json`, are under
`<data-dir>/places/lyon-bellecour/<ZIP SHA-256>/`. The files stay on this
computer, outside the memory workspace, cloud copies and journal backups.
Removing the place clears the installed files and any partial download.
Removing the whole data directory also removes the places.

### Build your own place

On a wide screen, you can also choose **Place → Build your own square**
in Parallel City. Check the operator and privacy notice before choosing
**Send and build**. The menu and command share the ten-second wait
between requests for new builds. Only the command accepts a custom server.

After the build finishes, open **Memory web → Parallel City → Place**
on a wide screen. Choose the name you gave the square. If the menu was
already open, close it and open it again. Use the same data directory
for the build and the running service.

Pick a point in an open square or street. Enter latitude, then longitude,
in WGS84 degrees. The radius is half the side of a square, 40 to 350 metres.

The interactive command offers automatic selection (`--operator auto`).
Before you type `yes`, it names the first server it will try.
Press Enter to cancel. To contact just one operator, choose
`--operator geofabrik` for Geofabrik in Germany, `--operator vk` for
VK Maps in Russia or `--operator coffee` for [Private.coffee](https://overpass.private.coffee/)
in Austria. The dialog preselects VK Maps for a mainland China system
time zone and Geofabrik elsewhere.

Automatic selection checks one operator at a time without sending
coordinates. A check reveals your IP address. Only an operator that
answers the check receives a request for the rounded map area. If the
request times out or returns a busy or unusable reply, the command names
the next operator and its country and asks again. Press Enter to stop
there. Each operator may log the area and IP address.
Map requests follow the usual provider proxy settings. QuoteMem tries
the last successful public operator first, otherwise Geofabrik. It saves
only the operator ID in `<data-dir>/places/.operator` for this preference.

With `--yes`, the command prints the notice and skips confirmation.
`--yes` alone contacts only Geofabrik. Use `--yes --operator auto`
to allow automatic switching without a prompt.
[Geofabrik’s free Postpass service](https://postpass.geofabrik.de/)
is for light use, so use your own Overpass server if you expect many builds.

For an authorised custom server, use `--overpass https://HOST/api/interpreter`
with a lowercase hostname and no credentials, port or query. The command
shows the host and marks the country unknown. Check who runs it before
agreeing.

```sh
quotemem place build --name "My square" --center 43.3192176,11.3303514 --radius 45
quotemem place build --name - --center - --radius 100
```

The second form prompts privately. Otherwise your shell history and process
list may show the arguments. Optionally set `--zone Europe/Rome` for local
time (default UTC) and `--bearing 90` to look east or `--bearing 0` for north.
Without a bearing, the command looks toward a visible mapped landmark
within 120 m when possible and faces north otherwise. The view starts
at eye level in daylight. **Light** offers local solar presets and the
current time. The tab forgets the selection and light on reload.

Each map query sends an HTTPS POST with the area rounded out to 0.001
degrees. No account or key is needed. QuoteMem sends no label or exact
anchor. It keeps both in the local pack, outside your memories, and prints
an opaque ID. Use `quotemem place remove ID` to clear the pack. Repeating
a build reuses the installed copy without a prompt or network request,
even if you change the server. QuoteMem also keeps successful Postpass
replies in the private `<data-dir>/places/.postpass/` folder. Changing
the name or direction can reuse the same rounded area offline. Removing
a square clears these replies, so the next build asks for a fresh map.

Automatic selection tries each operator once within a shared two-minute
limit. Waiting for your answer does not count. If none answers with a
usable map, nothing is saved. Try again later or choose one operator. If
your network blocks services abroad, use a proxy or VPN.

When you choose a single server, QuoteMem retries an unusable response
or HTTP 502, 503 or 504 on that server only.
It makes up to two attempts ten seconds apart for Geofabrik or five
attempts two seconds apart for Overpass. HTTP 429 ends attempts on that
server. Wait ten seconds after the last request before a new build.
For a dense area, try a smaller radius.

The same request includes towers, monuments, gates and places of worship.
Building parts can have their own lower and upper heights, colours and roofs.
When heights are missing, QuoteMem uses storeys or estimates by building type.
Churches use mapped colours, materials and roof shapes when available.
Regional styles fill gaps in church fronts, mosque domes and minarets,
and temple roofs. An unmarked cathedral may get a small bell tower within
its estimated height. These details and civic clocks are illustrations.
The map may omit a landmark or give only its outline.
Streets are flat. The starting view may shift up to 16 m to clear a building,
tree or fountain. Check `SOURCES.json` for the source and counts.
Ground materials include [Brick Gravel](https://polyhaven.com/a/brick_gravel)
from Poly Haven ([CC0](https://polyhaven.com/license)).
Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
Private use requires no publication. Before sharing, check for personal
details and follow the licence's attribution and share-alike terms.

## Build 3D models of places from your photos

Take 20 to 200 overlapping photos of one real thing, such as a fountain,
a statue or a facade, walking around it. A short video works too on a Mac.
QuoteMem reconstructs a textured model on this computer and shows it in
Parallel City where you place it. It only builds what your photos show.
It never invents a model from a single picture.

- **macOS** uses Apple Object Capture, built into the app. It needs
  macOS 12 or later on Apple silicon. It also takes iPhone HEIC photos,
  with their depth, and videos (MOV, MP4), from which it keeps sharp frames.
- **Windows and Linux** use COLMAP and OpenMVS on the processor. The first
  time, QuoteMem shows the size and the download source and asks before
  downloading them once. Photos only (JPEG, PNG or WebP).
  This needs a 64-bit Intel or AMD processor and at least 4 GB of memory.
  Windows also needs the Microsoft Visual C++ Redistributable (x64).
  Linux needs glibc 2.38 or later, as in Ubuntu 24.04, Debian 13 or
  Fedora 39 and newer. The download is the pycolmap wheel from the
  Python Package Index and the OpenMVS 2.4.0 release from GitHub: about
  46 MB on Windows and 204 MB on Linux. The COLMAP release archive is
  not needed. The wheel also comes from PyPI mirrors (Aliyun, Tsinghua,
  Tencent) when PyPI is slow, and a download resumes where it stopped.
  You can also fetch a file yourself and give it to QuoteMem
  (`quotemem place model engine --file PATH`). Whatever the source, only
  the pinned SHA-256 is accepted. QuoteMem keeps the files in
  `<data-dir>/engines/colmap_openmvs/` and checks them again before
  every build. With about 24 photos, a `preview` build takes a few
  minutes, and a `medium` build takes from about two minutes on a
  16-core PC to about a quarter of an hour on a 2-core machine.
  A `preview` build uses 1.5 to 4 GB of memory; higher detail needs 6 to
  8 GB. The model has no true size, so set its scale.
- **Import** a model you already have: a GLB anywhere, or a USDZ from an
  iPhone app on a Mac.

Your photos, videos and models never leave this computer. QuoteMem reads
where a photo was taken once, to suggest where the model stands, then keeps
the photos without location data or camera details, encrypted in
`<data-dir>/console/place_models.sqlite3`. The cloud copy
and exports never include them. Deleting a model, its photos, the place or
the user deletes them. A model built from memory photos is hidden while one
of them waits for a forget, and deleted when one of them is removed or
forgotten.

```sh
quotemem place model status
quotemem place model build --place waterfront --name "Fountain" ~/Pictures/fountain --wait
quotemem place model build --place ID --name "Statue" a.jpg b.jpg ... --at 45.7578,4.8327 --heading 90
quotemem place model list
quotemem place model progress JOB_ID --follow
quotemem place model cancel JOB_ID
quotemem place model place MODEL_ID --at 45.7578,4.8327 --heading 30 --scale 1.5
quotemem place model export MODEL_ID statue.glb
quotemem place model delete MODEL_ID
quotemem place model engine --install
quotemem place model engine --file ~/Downloads/OpenMVS_Windows_x64.zip
```

If the download is slow, the console and `quotemem place model engine` show
each file's official address: download it yourself and give it to
`--file` (or the console's file field). QuoteMem accepts it only when its size
and SHA-256 match the pinned release.

Builds run one at a time in the service. A build interrupted by a restart
starts again by itself, at most twice. `--detail` is `preview` (fastest, the
default), `reduced`, `medium` or `full`. Without `--at`, a model stands where
the photos' GPS says, or at the centre of the place; set where it stands,
which way it faces (`--heading`, degrees clockwise from north) and its size
(`--scale`, metres per model unit). Photos without depth give no true size,
so check the scale.

The console uses the same routes under `/console/api/`, each a POST with
a JSON body: `place-models`, `place-model/capture`, `place-model/photo/put`,
`place-model/file/put` (videos and model files, in chunks of at most 4 MiB),
`place-model/photo/add` (memory photos), `place-model/photo/remove`,
`place-model/start`, `place-model/job`, `place-model/cancel`,
`place-model/restart`, `place-model/glb` (the model as `model/gltf-binary`),
`place-model/placement`, `place-model/rename`, `place-model/delete`,
`place-model/engine`, `place-model/engine/install`,
`place-model/engine/cancel` and `place-model/engine/file`. A job is `queued`,
`running` (with `stage` and `percent`), then `done`, `failed` (with a stable `error.code`) or
`cancelled`. The codes of a failed build are `reconstruction_failed`,
`matching_failed`, `densify_failed`, `mesh_failed`, `texture_failed` (the step of
COLMAP or OpenMVS that failed on Windows or Linux), `insufficient_memory`,
`disk_full`, `helper_crashed`, `helper_missing`, `interrupted`, `timeout`,
`model_too_large`, `model_invalid`, `photos_gone`, `place_gone`,
`engine_not_ready` and `too_few_photos`.

## List the memories

`POST /memory/list` returns one page of a user's memories. It takes the same
bearer token as `/memory/search` (`TOKEN_FILE` is set as in the
[quickstart](service.md#quickstart-quotemem-serve)).

```bash
curl -s http://127.0.0.1:28765/memory/list \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
  -H "Content-Type: application/json" \
  -H "x-quotemem-client: my-tool" \
  -d '{"user_id": "u1", "status": "current", "limit": 50}'
```

- The body takes `user_id` (required), `status` (`current`, `past`,
  `possibly_outdated` or `all`, the default), `limit` (1 to 200, default 50),
  `cursor` (the `next_cursor` of the previous page) and `memory_ids` (1 to 200
  ids: only these memories, each exactly as the whole listing shows it; one
  that is not listed is left out). Any other body
  answers 422 `invalid_request`.
- The answer holds `schema_version` (`1`), `memories`, `next_cursor`
  (`null` on the last page) and `counts`: how many memories have each status,
  whatever the filter.
- Each memory has `memory_id`, `statement`, `status`, `kind`,
  `created_at_ms`, `updated_at_ms`, `quotes` (each with `role`, `speaker`,
  `said_at_ms`, `utc_offset_minutes` and `text`; the offset is the sender's, or `null`
  for UTC or none stated, and the text listing shows each quote on the sender's day),
  `supersedes`, `superseded_by` and `source`: the
  tool whose Add saved it, as that tool named itself (`client`, `version`,
  `at_ms`, `action`), or `null` when the service kept no record
  ([Which tool saved a memory](service.md#which-tool-saved-a-memory)).
- Each memory also carries every other stored field a person can read:
  - `subjects`: the user and the people, pets, places and other entities it is
    about, the one its statement is about first (`role` is `primary`) and the
    others as the statement names them (`entity_id`, `entity_type`, `role` and
    `names`, as `/memory/graph` names them, and `tie`: how the memory says each
    is tied to the user, such as `sibling` or `colleague`, or `null`);
  - `time`: when the fact holds (`valid_from_ms`, `valid_to_ms`, `granularity`,
    `anchored_from`, `anchor_time_ms`, `utc_offset_minutes`), and the source's
    time words in `expression` when the statement or a listed quote shows them;
  - `trust`, `origin`, `security_level`, `sensitivity` and `sensitivity_basis`
    (`explicit_source`: the user said it is sensitive; `policy_classification`),
    `importance`, `keywords`, `activation`, `last_confirmed_at_ms` and `versions`;
  - `links`: every link to another listed memory, either way (`supersedes`,
    `superseded_by`, `contradicts`, `contradicted_by`, `corrects_history`,
    `corrected_by`), with that memory's `statement`;
  - `support_groups`: the listed quotes that support the statement together, as
    quote indexes, and `quotes_omitted`, the readable quotes past the four
    listed (History lists them all);
  - for each quote, `source_kind` (the kind of message it quotes) and `trust`.
- The status is the one Search's `Status:` line gives. The newest change
  comes first (`updated_at_ms`, then `memory_id`), so a page boundary stays
  stable while memories are added.
- The list omits memories marked forgotten and withholds removed passages.
  A new user with no memories gets an empty list.

In a terminal, [`quotemem memories`](#see-what-is-remembered) shows the same list.

## Keep a cloud copy

`quotemem cloud` keeps an end-to-end encrypted copy of the store in a folder
you choose: an external disk, a network drive, or a folder a cloud drive
syncs ([Cloud copy](service.md#cloud-copy)). Every command but `restore` asks
the running service, found as the other commands find it (`--data-dir`,
`--url`, `--timeout-seconds`). A failure prints one JSON line on stderr and
exits 1.

| Command | What it does |
|---|---|
| `quotemem cloud setup --invite CODE [--frequency MODE]` | Use a QuoteMem server. Use `--invite -` to enter the invitation privately. Keep the restore locator with your 24 words. |
| `quotemem cloud restore --server 'LOCATOR' [--data-dir NEW] [--no-continue]` | Recover from a server. Unless you choose `--no-continue`, a successful restore removes the previous computer's access. |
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

## Show and change the settings

```console
$ quotemem settings
privacy data: off (the default)
main user: Ana (QUOTEMEM_USER_ID in /home/ana/.quotemem/service.env)
...
chat calls a day at most: no cap (the default)
$ quotemem settings set privacy_data keep
$ quotemem settings set daily_chat_calls 500
$ quotemem settings clear daily_chat_calls
$ quotemem settings clear models
```

`quotemem settings` prints each setting that can be changed while the service runs, with its
value and where it comes from, and every other setting that is not at its default
([Settings](configuration.md#settings)). `set` changes one of the first at once, without a
restart, and `clear` drops your choice, so that the value the service is started with counts
([Changing a setting](configuration.md#changing-a-setting-while-the-service-runs)). Turning
`privacy_data` to `keep` asks you to type `keep`; `--confirm` answers for a script. The models
hold keys, so they are changed in the console or with `npx quotemem setup`; `clear models` goes
back to those the service was started with, after a test call to each. With `--next-start` the
choice is dropped for the next start, and a service that runs keeps it until then. That is
refused when the next start would have a daily budget without the price of a model.

Run it on the computer the service runs on. It asks the running service of the data
directory. When none runs, it changes the data directory itself, and the next start uses the
change. Settings that are locked cannot be changed. A service that listens only on a network
address of this computer has no console page; name it with `--url`, for example
`quotemem settings --url http://<address>:28765 set privacy_data off`.

## Remove hidden privacy data for good

```console
$ quotemem remove-kept
$ quotemem remove-kept --yes-for-good
$ quotemem remove-kept --stop
$ quotemem remove-kept --end
```

With privacy data at `off`, what was kept earlier is hidden and still stored. Without an option
the command counts it, says what waits, and changes nothing. `--yes-for-good` asks you to type
`remove` (`--confirm remove` answers for a script), replaces each value by its mark and follows
the work until every entry and every file was read again
([Remove for good what was kept](configuration.md#remove-for-good-what-was-kept)). It also goes
on with a removal that stopped. `--stop` stops one after its next step, and `--end` gives up
the rest: what is gone stays gone, and what is left stays hidden.

Run it on the computer the service runs on. It asks the running service of the data directory
(`--data-dir`, `--url`). When none runs, it opens the data directory itself with the settings
that `quotemem serve` would use. It exits with 1 when the removal is not finished.

## Export and rebuild

`quotemem export --data-dir <data dir> --out <file>` writes a journal of the
stopped store's messages and forgets. `quotemem rebuild --from <data dir or
journal> --to <new data dir>` replays a store or a journal into a new, empty
folder, for example to change the Add mode, review or embedding model. What
you do not name stays as in the old folder, and the plan (`--dry-run`) lists
what goes along and what does not
([Export and rebuild](architecture.md#export-rebuild-and-deleting-a-user)).

Use the same release to export and rebuild a journal. For other stores,
see [Start fresh](service.md#start-fresh). If you get `erasure_in_progress`,
start the service on the original folder. Let it finish the deletion,
then stop it and try again.

## Reaching the service

The commands that ask the running service (`memories`, `import`, `forget`,
`phone`, `place`, `settings`, `remove-kept`, `cloud`, `repair` and
`delete-user`) find it as the plugins do.

- Use `--url` or `QUOTEMEM_URL` to choose the service address. Without them,
  the command uses the address that the running service of the data directory
  recorded there, at whatever port, else `http://127.0.0.1:28765`.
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
  ([Install matrix](agents.md#install-matrix)). For another data directory
  than the agents' service has, it hands over no address and no token of that
  service: the command finds the service of the directory you name.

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
