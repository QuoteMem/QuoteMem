# Commands and the memory list

Use `--help` for each command. The npm command `quotemem` (or `npx quotemem`)
runs all of them. The first four rows require the npm command.
For plugin commands, use `npx quotemem <command>` if `quotemem` on your
path is the Python executable.

| Command | What it does |
|---|---|
| `setup` | Set the models, the keys, the review and the memory name ([Quick start](agents.md)) |
| `start`, `stop`, `status`, `doctor`, `autostart`, `uninstall` | The service in the background and its setup ([Quick start](agents.md)) |
| `install`, `mcp`, `hook` | Connect a tool, or take QuoteMem out of it ([Install matrix](agents.md#install-matrix)) |
| `update` | [Check for updates](#check-for-updates) or switch versions |
| `open` | [Open the memory console](#open-the-memory-console) |
| `sample`, `import sample` | [Open demo mode or clear its data](#try-sample-memories) |
| `memories` | [See what is remembered](#see-what-is-remembered) |
| `forget` | [Review and confirm a forget](#review-and-confirm-a-forget) |
| `import` | Bring in what a tool kept ([Import past conversations](service.md#import-past-conversations)) or [a chat file](chat-file.md) |
| `settings` | [Show and change the settings](#show-and-change-the-settings) |
| `place` | [Places](#manage-parallel-city-places) and [3D models](#build-3d-models-of-places-from-your-photos) of Parallel City |
| `phone` | [Use QuoteMem on your phone](service.md#use-quotemem-on-your-phone) |
| `cloud` | [Keep a cloud copy](#keep-a-cloud-copy) |
| `serve`, `check` | Run the service; check its settings and models ([Run the memory service](service.md#quickstart-quotemem-serve)) |
| `export`, `rebuild` | [Export and rebuild](#export-and-rebuild) |
| `format` | [Check a stopped folder](service.md#start-fresh) without changing it |
| `compact` | Clear the stopped store's free pages ([What stays in the store's files](forgetting.md#what-stays-in-the-stores-files)) |
| `remove-kept` | [Remove hidden privacy data for good](#remove-hidden-privacy-data-for-good) |
| `delete-user --user-id ID` | [Erase a user](architecture.md#export-rebuild-and-deleting-a-user) |
| `repair --user-id ID` | [Inspect](service.md#messages-that-wait) with `--inspect` or resume. |
| `report` | [Report a problem](service.md#report-a-problem) |
| `bench` | [Benchmarks](benchmarks.md) |

## Check for updates

On 0.6.9 or earlier, [update once by hand](agents.md#update-quotemem).
From 0.7.0, the npm CLI can ask the shared updater directly.

```bash
quotemem update --check
quotemem update
```

The first command only checks. The second requests the update now without
the usual 24-hour wait after publication. Add `--json` to either for the
last check, versions, state and any reason the update is blocked. Run
`quotemem status` to check the running service.

If a new version does not start, the previous one goes on with your data.
QuoteMem tries that version once more after a day. `quotemem update`
tries it again at any time.

Daily checks ask for the public version number without sending personal
data. Turn off automatic checks and updates with
`quotemem settings set auto_update off`. Turn them back on with
`quotemem settings set auto_update on`. The console has the same switch
under **Settings → Service**. Both update commands still work with the switch
off. They leave it off. If you stopped the service, run `quotemem start`
before updating.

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
- Use `--limit N` with a positive number. The default is 50 for text and
  JSON, or all matching memories for HTML.
- `--html FILE` writes a private file (mode 0600 on macOS and Linux).
  It holds no service token and loads nothing from the network. It can
  replace an existing file. Later forgets cannot change this snapshot.
- Without `--user`, the command checks `QUOTEMEM_USER_ID`, the name
  `quotemem setup` saved in `~/.quotemem/env`, then your OS user name.
  The fallback is `default`. A running service uses the main user unless
  you name a dataset or run in [multi-user mode](service.md#which-user).
  A stopped store first looks for the exact name you give. If it finds none
  and the last service recorded one main user, the same aliases and dataset
  spellings work as when it was running. If the stopped store cannot
  match the name, the text listing says so. Use the exact name with
  `--user` or start the service to use its aliases.
- It changes nothing. It asks the running service, or reads the data folder of a
  stopped one ([Reaching the service](#reaching-the-service)), where a quote
  names only the speaker's role. It refuses while another process holds
  the store or a deletion is unfinished. After a crash or a
  [move](service.md#move-a-data-folder), start the service there once
  before reading the folder offline.
- When the service is stopped, new memories awaiting a saved forget stay
  off the list until you restart the service and it attempts the check.

## Try sample memories

```sh
quotemem sample
quotemem sample --no-window
quotemem sample clear
```

The npm and Python commands open [demo mode](service.md#sample-memories) in
a separate window. `quotemem import sample` does the same. You can also
choose **Open demo** in setup. Connected apps keep using your own memories.
Setup stays open while you use its demo. Its 15-minute idle timer starts
again when the demo stops.

Choose **Look around without a key** to walk in Parallel City, read the
128 memories and open their quotes. For the assistant, paste the address and
key of any service that speaks the OpenAI API and choose one of its models.
A model on this computer works too. The demo keeps the checked settings in its own folder and
opens directly next time without another check. Starting the demo downloads about 667 MB once for
local search. You can explore while it downloads.

The command picks a free loopback port. Use `--port PORT` to choose one.
With `--no-window`, open the one-time link printed in the terminal within
a minute. Keep it private. Press Ctrl+C in the terminal to stop the demo.

Your changes stay in `~/.quotemem-demo`. Use `--data-dir PATH` to choose
an empty folder outside all personal stores and the service settings folder
(normally `~/.quotemem`). Keep personal stores outside the demo too.

To keep a copy, close the demo and set `DEMO_PASSPHRASE` privately in your
environment. Save the passphrase separately. Run
`quotemem export --data-dir ~/.quotemem-demo --out ~/demo.jsonl --passphrase-env DEMO_PASSPHRASE`.
Keep the journal and any `.photos` file together outside the demo.
To remove the demo, including its key and model, run `quotemem sample clear`
with the same data folder. Add `--yes` to skip confirmation. Clear refuses
unexpected files at the top level, nested stores, external links and service
settings. File manager metadata and unfinished downloads are safe to leave.
Move the named item out before trying again.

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
  `quotemem setup`, unless `QUOTEMEM_AUTOSTART=0`). After `quotemem stop`,
  use `npx quotemem start` to allow automatic starts again. The first start
  may download the service. The command keeps waiting while it sees progress.
  When building the search index, QuoteMem reports completed batches of
  source messages and memory versions. The count includes separate checks
  of the same memory.
  After about a minute without progress, it reports what it is waiting for.
  If the service is still starting, try `quotemem open` again once it is up.
- The Python command (`uvx quotemem open`, or `quotemem open` from a `pip`
  install) does not start a service. It finds the service and its token as
  `quotemem memories` does ([Reaching the service](#reaching-the-service)).
- Both ask the service for a one-time sign-in code (`POST
  /agent/console/code`, with the token, after the same listener check as
  every plugin request), and show the [tray icon](configuration.md#tray-icon)
  again if it was hidden. Look for two quotation corners with a short line
  between them.
- The console answers only on this computer's loopback address, so the URL
  must name `localhost`, `127.0.0.1` or `[::1]`. With a `QUOTEMEM_URL` on
  another computer, run `quotemem open` there.

### Find a memory in the web

After `quotemem open`, open **Memory web**. Right-click someone, press and
hold on touch, or press R. Choose names and dates, then choose a memory.
In Parallel City this shows the card or guides you to the person during
**Free walk**. Close the panel to resume walking.

In Parallel City, open a person's card and choose a girl or a boy under
**Figure**. **Automatic** uses any age you stated, counting the years
since you said it. The **You** card offers adults only.

On the same computer, click a person, a pet or **You** and choose **Photo**
to upload, replace or remove the [subject photo](service.md#subject-photos).
The portrait appears beside the figure's name.
Use the pictures under **Figure** to choose how the person looks in the square.

### Correct who a memory is about

Open a person's card in **Memory universe** or **Memory web** at the present
time. The page needs the [complete graph](service.md#memory-graph) and
waits for any pending forget to finish.

Choose **Merge with another person** to bring two spellings together.
Check the memories on both cards. If both have portraits, choose
one before merging.

Choose **Part into two people** to split a card. Select the memories to
move. Use a name that appears in full in a selected memory and its quote.
Pick one that is still current and leave at least one current memory on
the first card. Both people can have the same name.

Choose **Review changes**, then **Confirm merge** or **Confirm split**.
The quotes stay the same. Neither change calls a model. You can undo the
change on the first card while the surviving memories still agree and
both people have at least one memory left. Undo leaves forgotten facts out.

Undo returns a figure that moved with the person. A figure you chose after
the merge stays on the card where you chose it. A photo tag follows the
memory you move to a new card. If you merge those cards again, undoing
that merge restores the separate tags you kept.

You cannot merge or split your own card. Each dataset has its own people.

## Manage Parallel City places

In [Parallel City](service.md#memory-universe-and-memory-web), turn on
**Free walk**. Click in the city and use WASD, even with a Chinese input
method on. On a touch screen, drag the stick to walk or drive. Tap
**Jump** or press Space to jump onto a bench, a low wall or a moving car.
Drag to look around. The view moves in automatically beside walls.
Press V or tap **First person** to switch views on foot or in a vehicle.
Zoom all the way in to enter first person and out one step to return.
The browser remembers which view you chose.
Press M to see the city limit marked with a dashed line on the map.
Tap **Crouch** (C) or **Lie down** (Z) to move low. In the desktop app's
window you can also hold Ctrl to crouch. Tap **Stand up** or
press Space or Shift to get up when there's room.
Press H or tap **Bring car** for a car beside you. Use M to find it on the map.
Press F or tap **Get in** beside a stopped car. Press F or tap **Get out**
to stop and step out on a clear side. Select **Bicycle** on the map and
press H or tap **Bring bike** to bring one. Press F or tap **Ride bicycle**
beside it. Pedal with W, steer with A and D, hold Shift for speed and
brake with S or Space. Press F or tap **Get off** to park it.
Posts and railings stop you on foot and on wheels. Cars can push other
cars. Both vehicles can knock over a passer-by and stop for the people,
pets and things in your memories. People and pets come to greet you, then
stroll about nearby. Press Esc or turn off **Free walk** and
everyone walks or runs back into place.

Automatic quality keeps the city cool and quiet by default. When you
leave the view alone, it holds the last picture. Move the pointer, tap
or use the keyboard to resume. This works in every place.

Place Bellecour in Lyon comes with QuoteMem. The map opens offline from the
installation. Listing places checks the files locally. Once the included map
passes verification, QuoteMem clears its old verified downloads of Lyon.
The **Christmas edition** switch under **Place** uses this same map offline.
It defaults to on from 1 December through 1 February. The browser remembers
a manual choice.

For the full waterfront, choose **Place → Waterfront → Download** or run
the install command. Removing this download leaves the basic waterfront,
your models and your own squares in place.

```sh
quotemem place list
quotemem place install waterfront
quotemem place remove waterfront
```

The service keeps downloading if you close the page. To resume after a
network interruption, choose **Try again**. If this computer cannot reach
GitHub, copy `waterfront-2-1.0.zip` from the
[waterfront release](https://github.com/QuoteMem/QuoteMem/releases/tag/waterfront-2-1.0)
to it. Leave the ZIP intact. QuoteMem unpacks it when you run
`quotemem place install waterfront --file waterfront-2-1.0.zip`.
Both routes check the ZIP size and SHA-256 before unpacking, then verify
each file against the manifest. Allow room for the download and installed
files together. `quotemem place list` reports both sizes in bytes and shows
`ready` when the place is available.

In an editable checkout the waterfront is complete. Run
`quotemem place install lyon-bellecour` to download Lyon there. A distribution
build fetches the ZIP pinned in `src/quotemem/agent/places/preset.json`.
For an offline build, set `QUOTEMEM_PLACE_ARCHIVE` to the path of that ZIP.
The source archive already contains it.

Use the service’s `--data-dir` on each command if it uses a custom folder.
The included map and its credits are in `quotemem/agent/places/preset.zip`
in the installation. A downloaded pack keeps `ATTRIBUTION.md` and
`SOURCES.json` alongside its files in `<data-dir>/places/<place>/<ZIP SHA-256>/`,
outside the memory workspace, cloud copies and journal backups. Removing
a download clears its files and any partial download. Removing the data
directory also removes the squares you built.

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
a statue or a facade, walking around it. Each photo can be up to 12 MiB.
For JPEG, PNG and WebP, each side must be 256 to 8192 pixels.
A short video works too in the console on a Mac (up to 512 MiB).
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
  Fedora 39 and newer. If the engine needs a newer glibc, the page gives
  the minimum version. To use fewer threads, set `OMP_NUM_THREADS` before
  starting the service. A failed OpenMVS step retries once with half as
  many threads, down to one. The download is the pycolmap wheel from the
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
  The time left is a rough estimate. Once the depth maps are ready,
  the console shows only the stage and percentage. The remaining tools
  report when they finish but give no count of work left.
  A `preview` build uses 1.5 to 4 GB of memory; higher detail needs 6 to
  8 GB. The model has no true size, so set its scale.
- **Import** a model in the console. Use a GLB (up to 40 MiB) anywhere,
  or a USDZ (up to 100 MiB) from an iPhone app on a Mac.

QuoteMem builds the model locally. It encrypts the uploaded photos and
keeps their GPS coordinates separately, also encrypted, to suggest where
the model stands. The chosen position is readable. These files stay in
`<data-dir>/console/place_models.sqlite3`, outside cloud copies and journal
exports.

Deleting a model alone leaves the photos. In the console, choose **Also
delete the uploaded photos** to remove them and all models made from them.
Original photos from memories stay with those memories. A model made from
them is hidden while a forget is pending and deleted when one of those
photos is removed or forgotten.

While Parallel City is visible, it checks the list of models for changes
every 30 seconds. It checks again when you return to the tab.

Use the running service for these commands. Give photo files or folders
immediately after `build`.

```sh
quotemem place model status
quotemem place model build ~/Pictures/fountain --place waterfront --name "Fountain" --wait
quotemem place model build *.jpg --place ID --name "Statue" --at 45.7578,4.8327 --heading 90
quotemem place model list
quotemem place model jobs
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
the photos' GPS says, or at the centre of the place. Supply `--at LAT,LON`
to set the position and use `--heading` (degrees clockwise from north)
or `--scale` (metres per model unit) with it. Photos without depth give
no true size, so check the scale.

The console uses the same routes under `/console/api/`, each a POST with
a JSON body: `place-models`, `place-model/capture`, `place-model/photo/put`,
`place-model/file/put` (videos and model files, in chunks of at most 4 MiB),
`place-model/photo/add` (memory photos), `place-model/photo/remove`,
`place-model/start`, `place-model/job`, `place-model/cancel`,
`place-model/restart`, `place-model/glb` (the model as `model/gltf-binary`),
`place-model/placement`, `place-model/rename`, `place-model/delete`,
`place-model/engine`, `place-model/engine/install`,
`place-model/engine/cancel` and `place-model/engine/file`.
If the service refuses a request, the Place menu shows the reason in your
language. A job is `queued`, `running` (with `stage` and `percent`), then
`done`, `failed` (with a stable `error.code`) or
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
  `cursor` (the previous page's `next_cursor`, up to 512 characters)
  and `memory_ids` (1 to 200 IDs of 1 to 64 characters each). Use IDs to
  return just those memories. Missing memories are left out. An invalid
  body returns 422 `invalid_request`.
- The answer holds `schema_version` (`1`), `memories`, `next_cursor`
  (`null` on the last page) and `counts`: how many memories have each status,
  whatever the filter. `pending_forget` tells you whether a forget is
  temporarily hiding memories.
- Each memory has `memory_id`, `revision_id`, `statement`, `status`, `kind`,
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
    is tied to the user, such as `sibling` or `colleague`, or `null`).
    `possible_matches` lists other cards that might be the same person
    when there are any.
  - `time`: when the fact holds (`valid_from_ms`, `valid_to_ms`, `granularity`,
    `anchored_from`, `anchor_time_ms`, `utc_offset_minutes`), and the source's
    time words in `expression` when the statement or a listed quote shows
    them. `expression_kind` is `absolute`, `relative` or `none`.
  - `trust`, `origin`, `security_level`, `sensitivity` and `sensitivity_basis`
    (`explicit_source`: the user said it is sensitive; `policy_classification`),
    `importance`, `keywords`, `activation`, `last_confirmed_at_ms` and `versions`;
  - `links`: every link to another listed memory, either way (`supersedes`,
    `superseded_by`, `contradicts`, `contradicted_by`, `corrects_history`,
    `corrected_by`, `possible_match`), with that memory's `statement`;
  - `support_groups`: the listed quotes that support the statement together, as
    quote indexes, and `quotes_omitted`, the readable quotes past the four
    listed (History lists them all);
  - for each quote, `source_kind` (the kind of message it quotes), `trust`
    and, where available, `diary_date`.
- The status is the one Search's `Status:` line gives. The newest change
  comes first (`updated_at_ms`, then `memory_id`), so a page boundary stays
  stable while memories are added.
- The list omits forgotten memories. When a forget removes words from
  another memory's quotes, that memory has `source_removed: true`. Its
  statement stays and `quotes` may be empty. A new user gets an empty list.

In a terminal, [`quotemem memories`](#see-what-is-remembered) shows the same list.

## Keep a cloud copy

`quotemem cloud` keeps an end-to-end encrypted [copy](service.md#cloud-copy)
of the store on a QuoteMem server or in a folder you choose. You can use
an external disk, a network drive or a folder a cloud drive syncs.
Every command except `restore` asks the running service (`--data-dir`,
`--url`, `--timeout-seconds`). If the service is unavailable, `status`
can read local settings. A failed operation prints a JSON error on stderr
and exits 1.

| Command | What it does |
|---|---|
| `quotemem cloud setup --invite CODE [--frequency MODE]` | Use a QuoteMem server. Use `--invite -` to enter the invitation privately. Keep the restore locator with your 24 words. |
| `quotemem cloud restore --server 'LOCATOR' [--data-dir NEW] [--no-continue]` | Recover from a server. Unless you choose `--no-continue`, a successful restore removes the previous computer's access. |
| `quotemem cloud enable --folder PATH [--frequency MODE]` | Checks the folder, shows your 24-word recovery key once, asks you to type two of the words back, and turns the copy on; the first copy starts at once |
| `quotemem cloud status [--json]` | The state, folder and free space, frequency, last and next copy, key version and anything that needs attention; with the service stopped, what its settings say |
| `quotemem cloud sync [--wait] [--wait-seconds N]` | Copies now (only what changed); while a forget, its cleanup or an Add is under way, the copy starts as soon as it ends. `--wait` follows the copy until it is up to date (at most an hour unless `--wait-seconds` says otherwise) and stops early when the folder is missing or the copy needs attention |
| `quotemem cloud frequency manual\|15min\|hourly\|daily` | Choose how often to copy. The default is hourly. With `manual`, use `sync` for updates. |
| `quotemem cloud pause`, `resume` | Stops and restarts copying; a forget still deletes the copy at once while paused |
| `quotemem cloud verify` | Checks that the 24 words you type open the copy (they are never kept) |
| `quotemem cloud recovery` | Replaces the recovery key; the copy is made again under a new key, and until that copy is finished only the old words open it |
| `quotemem cloud disable [--keep-copy] [--yes]` | Turns copying off and deletes the copy. Use `--keep-copy` when the destination is unavailable, another computer keeps the copy or deletion failed. |
| `quotemem cloud reupload` | Replaces a missing or damaged copy at the same destination |
| `quotemem cloud restore --folder PATH [--data-dir NEW] [--no-continue]` | Restores the store from the copy into a new data folder, offline, with your 24 words |

Run `setup`, `enable`, `recovery`, `disable`, `pause`, `resume` and `reupload` in
an interactive terminal. Check the action, destination and reference in the QuoteMem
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

Stop the service before `restore`. Choose a new or empty data folder with
`--data-dir`. For `--folder`, give the full path to the copy. Keep the two
folders separate, each outside the other. Use the release that made the
copy. A folder restore checks the release before asking for your 24 words
and gives the matching commands if needed. A server restore needs your
words first.

QuoteMem writes and checks the files and tells you which embedding model
to use. Start the service in the new folder. A folder copy passes to this
computer on first start. A server copy changes hands during restore.
For a test, add `--no-continue`. This still writes a restored store but
leaves the old computer in charge of copying. Anything forgotten since
the copy was made can come back. Check the restored memories.

## Show and change the settings

```console
$ quotemem settings
privacy data: off (the default)
automatic updates: on (the default)
main user: Ana (QUOTEMEM_USER_ID in /home/ana/.quotemem/service.env)
...
chat calls a day at most: no cap (the default)
$ quotemem settings set auto_update off
$ quotemem settings set privacy_data keep
$ quotemem settings set daily_chat_calls 500
$ quotemem settings clear daily_chat_calls
$ quotemem settings clear models
```

`quotemem settings` shows [settings](configuration.md#settings) you can
change while the service runs, plus any others that differ from the
defaults. Each line shows where the value came from. Use `set` to change
a value now, or `clear` to [return to the startup
value](configuration.md#changing-a-setting-while-the-service-runs).
Turning `privacy_data` to `keep` asks you to type `keep`. Use `--confirm`
to answer for a script.

Change models in the console or with `npx quotemem setup`.
`quotemem settings clear models` tests the original models before
switching a running service back to them. Add `--next-start` to keep
the current choice until restart. This is refused if the next start
would have a daily budget but lack a model price.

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

With privacy data at `off`, previously kept values stay hidden in the store.
Run `quotemem remove-kept` to count them or check progress. The preview
does not run a pending forget request. **Check for unfinished forgets
before you confirm.** Starting removal can resume an earlier request
and delete the memories it names.

To start [permanent removal](configuration.md#remove-for-good-what-was-kept), add
`--yes-for-good` and type `remove` (`--confirm remove` for a script).
The command replaces recognized values with marks and follows the checks.
If a removal already exists, `--yes-for-good` follows or resumes it
without asking again.

Run the command on the service computer (`--data-dir`, `--url`). If the
service is stopped, the command can open the folder itself using the
settings for `quotemem serve`. With the service running, `--stop` pauses
removal after the next step. Following a removal that stops or fails
returns exit code 1. Use `--end` to abandon the rest of a stopped removal.
What is gone stays gone. The rest stays hidden.

## Export and rebuild

To keep the same store at a new location, [move the data
folder](service.md#move-a-data-folder). You can also export or rebuild
from a stopped copy without first starting the service there.

`quotemem export --data-dir DIR --out FILE` writes a journal of the
stopped store's messages and forgets. `quotemem rebuild --from SOURCE
--to NEW` replays a data folder or journal into a new, empty folder.
Use this to change the Add mode, review or embedding model. The models
read the messages again, so the memories can differ. A journal records
the Add mode and vector size but omits the review, privacy setting and
main user. When rebuilding directly from a folder, use `--privacy-data off`
to leave out hidden privacy data.

Use a new file for the journal and keep it private. Keep any matching
`.photos` file beside it. For sealed entries or photos, pass
`--key-file DIR/journal.key` to `rebuild`, using the folder you exported
from. If you chose `--passphrase-env VAR` on export, use that option
instead, with the same passphrase in the variable.

Add `--dry-run` to write the working files in the new folder and see
[what carries over](architecture.md#export-rebuild-and-deleting-a-user)
before any model calls. If saved messages are still waiting, they are
left out. Let the service finish reading them in the original folder,
stop it, then make a new plan with a fresh destination. Otherwise run
the same command without `--dry-run` to continue.

The journal also carries your decisions about people. If the new memories
cannot be matched, the result lists how many decisions need attention and
why. Once you point the plugins at the new folder, run
`npx quotemem doctor` to see them again with the names available there.

Use the same release to export and rebuild a journal. For other stores,
see [Start fresh](service.md#start-fresh). If you get `erasure_in_progress`,
start the service on the original folder. Let it finish the deletion,
then stop it and try again.

### Rebuild a demo

After clearing, restore the passphrase in the same environment variable and run
`quotemem rebuild --from ~/demo.jsonl --to ./second-demo --passphrase-env DEMO_PASSPHRASE`.
The passphrase is required for all demo exports. It protects the sealed
entries and photos. Keep the journal itself private.

If you still have the original folder, close the demo and name its folder as the
source. Open the result with the same demo command.

```sh
quotemem rebuild --from ~/.quotemem-demo --to ./second-demo
quotemem sample --data-dir ./second-demo
```

The finished sample memories need no model key to rebuild. If you added
chats, run the rebuild in an interactive terminal. After the estimate,
confirm sending those extra messages to a chat service. Then enter its
address and model name, and its key at the hidden prompt. Your provider may
charge for this. The settings last only for this rebuild.
The demo downloads local search files to the new folder if needed. It never
uses your normal provider settings. Use `--dry-run` to stop before the prompt
or any download.

## Reaching the service

The commands that ask the running service (`open`, `memories`, `import`,
`forget`, `phone`, `place model`, `settings`, `remove-kept`, `cloud` except
`restore`, `repair` and `delete-user`) find it as the plugins do.
`import sample` opens the separate demo. Other `place` commands work
directly in the data folder.

- Use `--url` or `QUOTEMEM_URL` to choose the service address. Without them,
  the command uses the address that the running service of the data directory
  recorded there, at whatever port, else `http://127.0.0.1:28765`.
  An old `QUOTEMEM_URL` of `http://127.0.0.1:8765` also gives priority
  to the recorded address. Use `--url` to demand a particular port.
- The token is `QUOTEMEM_TOKEN` (`QUOTEMEM_HTTP_AUTH_SECRET` also works),
  then the file that `QUOTEMEM_TOKEN_FILE` names. For a service on this
  computer only, it is then `<data-dir>/token` (`--data-dir`, else
  `QUOTEMEM_DATA_DIR`).
  When you name a second folder, the command leaves the first folder's
  credentials alone. If the second service uses a token from `service.env`,
  set `QUOTEMEM_TOKEN` in the environment or point `QUOTEMEM_TOKEN_FILE`
  at a private file containing only that service's token.
- For the default token file, the host must normally be `localhost`,
  `127.0.0.1` or `[::1]`. The local commands `settings` and `remove-kept`
  can also use that file for another address of this computer.
- When a command recognizes an address of this computer, it asks the
  program on that port to prove it holds the token (`GET /agent/listener`).
  It sends the token on the same connection only after that check.
  Without that proof no request with the token is sent, to a service from
  0.3.2 or older too: see "Two people signed in at once" in
  [agents.md](agents.md).
- A bad URL gives `schema_invalid`. After `http://` or `https://` use a
  host of letters, digits and `._~-`, or a bracketed IPv6 address. The
  optional `:port` takes one to five digits. Leave credentials, backslashes,
  spaces and `%` out of the host.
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
- Look for the last `source:` line in text, or `source` in the JSON printed
  with `--json` or after writing an HTML file. It shows the service URL
  or the stopped store's data folder.
