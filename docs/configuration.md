# Configuration

## Review

The review decides whether a new memory repeats, updates or corrects a stored
one. Set `QUOTEMEM_REVIEW` (or pass `--review`) to choose it for a new store:

| Review | What decides | Judge calls for fact review |
|---|---|---|
| `fast` | Local rules only. A change of state that the user says outright ("Hangzhou, not Beijing") retires the old memory. | none |
| `standard` (default) | The judge model reviews a new memory that may change a stored one ([which](architecture.md#review)); local rules review the rest. | usually one per review round, plus votes |
| `full` | The judge model reviews every new memory. | about one per four new memories, plus votes |

- A judge verdict that would end a current memory, or deny a new memory as
  a forgotten fact, is confirmed by votes: that memory is sent alone again,
  up to two more times, and the verdict that two answers share decides.
- Whatever the review, an Add whose extraction gives a stored person, animal
  or thing a name close to one of theirs, or writes one of their names
  another way, also sends the judge model a name check, twice as two votes.
  A name the model gives and a spelling the statement writes are compared by
  different rules; [Extraction](architecture.md#extraction) gives both.
- Every review keeps the other rules of the `agent` Add mode: forgetting,
  history and status work the same.
- Only the `agent` Add mode lets you choose. The `lean-local` Add mode always
  reviews `fast`, and the `full` Add mode always reviews `full`. In those
  modes, a new store given any other `--review` or `QUOTEMEM_REVIEW` value is
  refused with `schema_invalid`. Both are only there to repeat older
  benchmarks. For your own memory, keep `agent` and choose the review.
- The review is fixed per store. Starting an existing store, in any Add mode,
  with another review is refused with `workspace_binding_mismatch`, which
  names the store's review.
  Leave `QUOTEMEM_REVIEW` unset (or set it to the store's review) to keep it.
- To switch, stop the service and [rebuild](cli.md#export-and-rebuild)
  into a new data directory with the review you want. For example, run
  `quotemem rebuild --from <old data dir> --to <new data dir> --review full`.
  When rebuilding a folder in the same Add mode, `--review` takes priority
  over `QUOTEMEM_REVIEW`. Without either, the old review carries over.
  The models read the messages again, so the memories can differ.
  Point the service at the new folder and use the matching review.
  For the plugins, set `QUOTEMEM_DATA_DIR` in `~/.quotemem/service.env`
  and run `npx quotemem setup --review full` for this example.
- `GET /agent/status` and `quotemem check` report the store's review as
  `store.review`.

Give provider keys through the environment or the private
[settings](#settings) files. The service flags and the optional
`--provider-config` file of `quotemem bench serve` take no keys.

## `quotemem serve`

### Models and providers

QuoteMem calls models in three roles:

| Role | Used for | Default |
|---|---|---|
| `chat` | Extraction, source labels, forget and Search calls | `deepseek-v4.1-flash` on `dashscope` |
| `judge` | The review of new memories | the chat role's settings |
| `embed` | Embeddings of memories and queries | `qwen3.7-text-embedding` on `dashscope` |

Each role reads five variables, `QUOTEMEM_CHAT_*`, `QUOTEMEM_JUDGE_*` or
`QUOTEMEM_EMBED_*`:

| Variable | Meaning |
|---|---|
| `..._PROVIDER` | `dashscope` (Alibaba Cloud Model Studio, the default) or `custom` (an OpenAI-compatible service with a base URL and model). Embeddings also accept `local` for [a model on this computer](#embeddings-on-this-computer) |
| `..._MODEL` | A model QuoteMem knows (`deepseek-v4.1-flash`, `qwen3.7-flash`, `qwen3.7-plus`, `qwen3.7-text-embedding`, or an alias such as `ds-flash`), or the provider's own model name |
| `..._BASE_URL` | The service root, `https`, or `http` on loopback; `DASHSCOPE_BASE_URL` moves the Model Studio provider |
| `..._API_KEY` | The key; else the provider's own (`DASHSCOPE_API_KEY`), else the chat key. A server on this computer needs none. It gets only the role's own key, `DASHSCOPE_API_KEY` if you name `dashscope` or set `DASHSCOPE_BASE_URL` for it, or the chat key if chat is on this computer too |
| `..._MODEL_PATTERN` | A regular expression that the model id of every reply must fully match; by default the model's own names (for `deepseek-v4.1-flash` also the gateway's dated snapshots), else the model, optionally with a date suffix |

Nothing is guessed for `custom`. A judge or embedding role that names no
provider and no base URL uses the chat role's when chat names one. The store
records which model wrote each reply. To change the embedding model, set
the new model and [rebuild the store](cli.md#export-and-rebuild). To keep
the model and [move the data folder](service.md#move-a-data-folder),
you can use the same store.

These variables are what the service starts with. The memory console's Settings
[changes the models of a running service](#models).

The judge shares chat's output format and thinking settings even when it uses
another model. Both `quotemem check` and `GET /agent/status` show those settings
under `providers.chat` and, for a separate judge, `providers.judge`. Each reports
`thinking_unavailable` if its calls found no way to turn thinking off. A check
learns only from its own probes. A running service also learns from later calls.

### Launch from a desktop host

Pass these settings in the child environment of both `quotemem check` and
`quotemem serve`. Start the gateway and the embedding server first.

```text
QUOTEMEM_HOST_BASE_URL=http://127.0.0.1:9000/v1
QUOTEMEM_HOST_MODEL=desktop-alias
QUOTEMEM_EMBED_BASE_URL=http://127.0.0.1:8080/v1
QUOTEMEM_EMBED_MODEL=qwen-local
```

The host may also set `QUOTEMEM_HOST_TOKEN` in memory for this launch.
Keep it out of command lines, files and logs. QuoteMem sends it as a bearer
token only to the chat gateway. Omit it for a gateway without authentication.
The service's own listener token is separate.

Any of these `QUOTEMEM_HOST_*` settings selects this mode, even an empty
variable. If either required setting is missing, the error lists the
variables that selected host mode. Unset them all to leave it. Supply both
the loopback URL (`127.0.0.1`, `::1` or `localhost`) and the exact chat alias. The judge uses
the same connection. QuoteMem ignores other chat and judge connection settings,
provider credentials and proxy variables. Change providers by restarting from
the host. The usual structured output and reasoning options apply. If the
gateway reports a different model ID, set `QUOTEMEM_HOST_MODEL_PATTERN` to a
regular expression matching the alias and the reported ID.

The host need not prepare the data folder. QuoteMem makes it, or closes the one
the host made to other accounts. A start that refuses the folder says why in
`reason`, `path` and `message` of its JSON line on standard error ([Who can open
the data folder](service.md#who-can-open-the-data-folder)).

For local HTTP embeddings, point `QUOTEMEM_EMBED_BASE_URL` at the root before
`/embeddings` on an OpenAI-compatible server such as llama.cpp, and give the
model a stable name. Its vectors may have [another
size](#vectors-of-another-size) than the store. In host mode only `QUOTEMEM_EMBED_API_KEY` authenticates embeddings. It is optional
on loopback and required for a remote HTTPS endpoint. With ordinary chat
settings, the key defaults in the table above still apply.

### Embeddings on this computer

Remote embeddings are the default. There are three ways to embed on this
computer. Chat and review can still send text to your chat provider.

| You have | Set |
|---|---|
| Nothing yet, or a GGUF embedding model | `QUOTEMEM_EMBED_PROVIDER=local`: QuoteMem runs the model |
| An OpenAI-compatible server (llama.cpp, Ollama, LM Studio, vLLM) | `QUOTEMEM_EMBED_BASE_URL` (for example `http://127.0.0.1:11434/v1`) and `QUOTEMEM_EMBED_MODEL` |
| A program that reads JSON and writes JSON | [`QUOTEMEM_EMBED_COMMAND`](#run-a-local-embedding-executable) |

The model must tell related English and Chinese texts apart from unrelated
ones. When calibration is needed, `quotemem check` and the first start of
a store each embed 370 sample texts. The service saves the result for later
starts. A failed calibration can mean the model handles only one language.

**With `local`**, choose **Local** in setup or run `quotemem setup --preset
local` for DeepSeek chat on Model Studio. To choose your own chat endpoint, run
`quotemem setup --preset custom --local-embeddings` or select the local
checkbox under Custom. Or replace the `QUOTEMEM_EMBED_*` settings in
`~/.quotemem/service.env` with this one line and restart the service:

```text
QUOTEMEM_EMBED_PROVIDER=local
```

Without anything else this is Qwen3 Embedding 0.6B (Q8_0, 1,024 numbers,
`quotemem-qwen3-0.6b-q8-v1` in the store). The first check or start downloads
about 665 MB: the llama.cpp b13304 server from GitHub, and the weights from
Hugging Face, or from ModelScope when Hugging Face does not answer or is slow.
Allow 1 GB of free disk space. On minimal Ubuntu, ask an administrator to
install `libgomp1` if the server reports that `libgomp.so.1` is missing.
To use only ModelScope for the weights, set
`QUOTEMEM_LOCAL_MODEL_SOURCE=modelscope` (default `huggingface`). See `NOTICE`
for the upstream licences.

Setup shows how far a download is and waits as long as it moves. After an
interruption QuoteMem keeps the bytes it received and tries again after 5, 10,
20, then 40 seconds, then once a minute. It gives up when no source has sent a
new byte for 5 minutes; `quotemem check` or the next start goes on from there.
QuoteMem checks the size and SHA-256 of both files in `~/.quotemem-models`
before each launch. A complete cache works offline, and a damaged file is
downloaded again.

**Another model.** Add the full path of any GGUF embedding model. This one has
[longer vectors](#vectors-of-another-size) than the store:

```text
QUOTEMEM_EMBED_PROVIDER=local
QUOTEMEM_LOCAL_MODEL=/models/Qwen3-Embedding-4B-Q4_K_M.gguf
QUOTEMEM_EMBED_SHORTEN=true
```

The file itself says how the model pools and how much it reads. A chat or
reranking model is refused. The store is bound to the model's bytes: you may
rename or move the file, but another file needs a rebuild. The store calls it by
the model's own name and the start of its SHA-256. If the file changes while the
service runs, QuoteMem does not load the new one under the old name: embedding
stops, and the service's log says why.

**Another server.** The pinned server needs a processor and system that
llama.cpp publishes a CPU build for: Apple silicon, Windows x64, or Linux x64 or
arm64 with glibc 2.38 or newer (Ubuntu 24.04, Debian 13, Fedora 39). On an older
Linux such as Ubuntu 22.04, QuoteMem says so before it downloads anything.
Install llama.cpp another way that [its
documentation](https://github.com/ggml-org/llama.cpp/blob/master/docs/install.md)
names, or build it from source, and give QuoteMem the program:

```text
QUOTEMEM_LOCAL_SERVER=/home/me/llama.cpp/build/bin/llama-server
```

QuoteMem starts the server on IPv4 loopback with a fresh key and stops it when
the service exits. Embedding requests stay local even when a download fails. A
local model reads the first 2,048 tokens of a text, or fewer if it was made for
fewer. Saved sentences are far shorter; only a very long search text is cut.

**To change the model of a store**, stop the service, keep the source folder
and choose a new folder. Save a private copy of the old settings. For the
plugins, set the new model in `~/.quotemem/service.env` and run
`npx quotemem rebuild --from <source> --to <new folder>`. The Python
command reads the model from your environment. Check the
[rebuild](cli.md#export-and-rebuild) result before pointing
`QUOTEMEM_DATA_DIR` at the new folder. The memory console can select the
local provider for a store that already uses that model.

#### Vectors of another size

A store keeps vectors of 1,024 numbers, or of 2,048 when it is created with
`--embedding-dimensions 2048`. The size stays fixed.

- A shorter vector (384 or 768 numbers) is filled up with zeros, which changes
  no similarity.
- A vector of 1,025 to 2,048 numbers needs a store of 2,048.
- A longer vector is refused, unless the model was trained so that the first
  numbers of a vector work alone (Matryoshka, as Qwen3-Embedding and
  `text-embedding-3`). For such a model, set `QUOTEMEM_EMBED_SHORTEN=true`.
  QuoteMem then keeps the first 1,024 or 2,048 numbers.
- Set `QUOTEMEM_EMBED_SEND_DIMENSIONS=false` for a server that refuses the
  `dimensions` parameter.

### Run a local embedding executable

With either chat configuration, set `QUOTEMEM_EMBED_COMMAND` instead of
`QUOTEMEM_EMBED_BASE_URL`. Use a JSON array of strings starting with the
absolute path of a trusted executable. QuoteMem runs it directly without a
shell. Install the program and weights separately. For example, with
[Haidass](https://github.com/Haidass/Haidass_rs#text-embeddings) INT8, pass
these two environment values on launch.

```text
QUOTEMEM_EMBED_MODEL=qwen3-embedding-4b-int8
QUOTEMEM_EMBED_COMMAND=["/opt/haidass-embed","embed","--model-dir","/models/qwen","--precision","int8","--int8-file","/models/qwen/model.himg"]
```

For BF16, use `qwen3-embedding-4b-bf16`, change `int8` to `bf16` and omit
`--int8-file` and its path. Use a separate store for each precision. Choose
`--embedding-dimensions 1024` (default) or `2048` when creating a store.
Both the embedding model and the dimension stay fixed. A different model
or dimension needs a new store.

Each process reads one UTF-8 JSON object from stdin through EOF.
It contains `model`, an `input` array of texts, `dimensions` and
`encoding_format` set to `float`. Write one OpenAI-compatible JSON object to
stdout and exit with code zero. Return the exact requested `model` and one
`data` entry per input, with its zero-based `index` and a finite, nonzero
`embedding` of the requested length. Optional `usage` gives `prompt_tokens`
and `total_tokens`. QuoteMem discards stderr and keeps provider credentials
out of the child environment.

`QUOTEMEM_EMBED_TIMEOUT_SECONDS` sets the time allowed for a batch, including
model loading (0.01 to 900 seconds, default 30). The service limits each
runtime attempt to 300 seconds. Shorter request deadlines still apply.
By default, interactive Search waits up to 1.5 seconds for the query vector. If it
takes longer, Search uses keywords while the vector finishes in the
background. Repeating the same query can then use the cached vector.

For a command that needs 6 to 11 seconds to load the model, run
`quotemem serve --search-deadline-seconds 20 --search-embedding-seconds 12`
to wait for a vector even on the first Search. The wait uses at most 60% of
the Search deadline so ranking and delivery have time left. Give the client
time to wait too. Plugins wait 3 seconds by default and can wait up to 15
seconds with `QUOTEMEM_RECALL_TIMEOUT_MS=15000` if the host allows it.

If one text fits the deadline but a batch takes too long, set
`QUOTEMEM_EMBED_WORKERS` (1 to 20, default 1). QuoteMem divides a batch
among at most that many processes. A normal request has up to 20 texts,
and a calibration request can have 32. All workers share one deadline.
Each process loads the model, so allow enough RAM and limit threads per
process. For example, on a large CPU server running Haidass BF16, use
`--threads 1` in the command with 20 workers and a 300-second timeout.
On a smaller computer, try INT8 or a local server that keeps the model loaded.

Run `quotemem check` with the same data directory and dimension as `serve`.
Look for `"ok": true`. With calibration, the check embeds about 370 texts
and the first start about 400 before `/agent/ready` returns HTTP 200.
Qwen3-Embedding-4B on 16 to 32 cores of a busy server took 4 to 13 minutes for
the check, and a 32-text batch over a minute with BF16: raise the timeout
first. If a probe fails, check the executable path, arguments, weights and
output.

### Settings

The Python service reads command-line flags first, then environment
variables. A switch can stand alone (`--multi-user`). Use `--multi-user off`
to turn off what a variable turns on.

For the desktop app and plugins, use `~/.quotemem/service.env`, one
`NAME=value` per line. For `npx quotemem serve` a value in that file
takes priority over the same variable in your shell. Automatic starts,
`npx quotemem start` and the setup page get model settings, the data
folder and the access token from the file. They can inherit the user
name, paths, proxy settings, locale and desktop session from the
starting app.

`on` and `off` can also be written `1`, `0`, `true`, `false`, `yes` and `no`, everywhere, and
words are read in any letter case. A value a setting does not have, or one that is not UTF-8,
stops `quotemem serve` and `quotemem check` with `schema_invalid` before anything is written,
also when nothing would use the setting. (Whether a file or a program is there is looked at when
it is used.) The message names the setting, what it takes and where it stands (the command
line, the environment, or the path of `service.env`), and never the value. A comment needs a
line of its own. After a value it counts as part of the value. An empty variable usually
counts as unset, with the [host mode](#launch-from-a-desktop-host) exception above.
An empty flag (`--data-dir ""`) is a wrong value. A wrong word for the icon or its language stops
nothing: a line says so, and the default counts.

A name that begins with `QUOTEMEM_` and is no setting, a line of `service.env` that is no
`NAME=value`, and a value that does nothing beside the others, such as the embedding key beside
`QUOTEMEM_EMBED_COMMAND` or a chat model beside `QUOTEMEM_HOST_BASE_URL`, get a line each.
`quotemem serve` at its start, `GET /agent/status`, `quotemem check` and `quotemem settings`
show these lines, the switches, and every setting of the service that is not at its default, with
where its value comes from; a key or a token only as `set`. In a name, an address or a path, what
reads as a key or is the value of one is `[redacted credential]`, for a key can stand in the wrong
line. The line of the start, which the log keeps, names none of these texts: each is only `set`.

In the console, **Settings → Service** shows nondefault settings for multiple
users, searching messages still being saved, and model reasoning when making
memories. It also shows unattended mode, forget votes and how much the model
can think about what to forget. Each row names the variable or flag to change.
Restart the service to apply a change.

A service the plugins started in the background says why it stopped in
`~/.quotemem/service.log`. The plugins tell you once in a chat, and `quotemem start`,
`quotemem open`, `quotemem status`, `quotemem doctor` and the setup page repeat it, until
`service.env` is changed.

<!-- settings: written by python -m quotemem.core.settings --table -->
#### What you may want to set

| Name | Meaning | Values | Default |
|---|---|---|---|
| `--privacy-data`, `QUOTEMEM_PRIVACY_DATA` | Keep the passwords, keys, ID and card numbers, email addresses and phone numbers a message holds (keep), or redact the ones it recognizes before it is stored (off). | `keep`, `off` | `off` |
| `QUOTEMEM_AUTO_UPDATE` | Check the public version number daily and update the service, desktop app and plugins when idle. The check sends none of your messages or memories. | `on`, `off` | `on` |
| `--user-id`, `QUOTEMEM_USER_ID` | The main user: every request that names no dataset uses it, and with several users those that name none. | a name | the name `quotemem setup` saved, else the one the first start chose: your OS account name, else `default` |
| `--review`, `QUOTEMEM_REVIEW` | The review of a new store: local rules only (fast), the judge for what needs it (standard) or for every new memory (full). | `fast`, `standard`, `full` | `standard` |
| `DASHSCOPE_API_KEY` | The key of Alibaba Cloud Model Studio, for each model it serves that has no key of its own. | a key of visible ASCII characters without blanks | none |
| `DASHSCOPE_BASE_URL` | Another address of Model Studio, such as its international one. | an https URL (or http on this computer) without credentials | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `QUOTEMEM_CHAT_PROVIDER` | Who serves extraction, labels, forgetting and Search. | `dashscope`, `custom` | `dashscope` |
| `QUOTEMEM_CHAT_MODEL` | The model that serves extraction, labels, forgetting and Search, by the provider's name for it. | a model name | `deepseek-v4.1-flash` |
| `QUOTEMEM_CHAT_BASE_URL` | The address of the service that serves extraction, labels, forgetting and Search. | an https URL (or http on this computer) without credentials | the provider's; `DASHSCOPE_BASE_URL` changes it |
| `QUOTEMEM_CHAT_API_KEY` | The key for extraction, labels, forgetting and Search. | a key of visible ASCII characters without blanks | `DASHSCOPE_API_KEY` |
| `QUOTEMEM_CHAT_MODEL_PATTERN` | What a reply may name as its model, matched against the whole name. | a regular expression | the model's name, or the name and a date |
| `QUOTEMEM_CHAT_STRUCTURED_OUTPUT` | Ask for replies by a strict schema (json_schema) or in JSON mode (json_object). | `json_schema`, `json_object` | `json_schema` |
| `QUOTEMEM_CHAT_REASONING` | Ask for no thinking from the first call (off) or only after a reply shows thinking (none). Ask for high effort except on small checks (high), send only reasoning_effort (effort) or keep the original parameters (passthrough). | `off`, `high`, `none`, `effort`, `passthrough` | `off` |
| `QUOTEMEM_JUDGE_PROVIDER` | Who serves the review of new memories. | `dashscope`, `custom` | as chat |
| `QUOTEMEM_JUDGE_MODEL` | The model that serves the review of new memories, by the provider's name for it. | a model name | as chat |
| `QUOTEMEM_JUDGE_BASE_URL` | The address of the service that serves the review of new memories. | an https URL (or http on this computer) without credentials | as chat |
| `QUOTEMEM_JUDGE_API_KEY` | The key for the review of new memories. | a key of visible ASCII characters without blanks | as chat |
| `QUOTEMEM_JUDGE_MODEL_PATTERN` | What a reply may name as its model, matched against the whole name. | a regular expression | the model's name, or the name and a date |
| `QUOTEMEM_EMBED_PROVIDER` | Who serves the vectors of memories and searches. | `dashscope`, `custom`, `local` | as chat |
| `QUOTEMEM_EMBED_MODEL` | The model that serves the vectors of memories and searches, by the provider's name for it. | a model name | `qwen3.7-text-embedding` |
| `QUOTEMEM_EMBED_BASE_URL` | The address of the service that serves the vectors of memories and searches. | an https URL (or http on this computer) without credentials | as chat |
| `QUOTEMEM_EMBED_API_KEY` | The key for the vectors of memories and searches. | a key of visible ASCII characters without blanks | as chat |
| `QUOTEMEM_EMBED_MODEL_PATTERN` | What a reply may name as its model, matched against the whole name. | a regular expression | the model's name, or the name and a date |
| `QUOTEMEM_EMBED_SEND_DIMENSIONS` | Send the size of a vector with each request; off for a server that refuses it. | `on`, `off` | `on` |
| `QUOTEMEM_EMBED_SHORTEN` | Keep only the first numbers of a vector longer than the store's, for a model trained so that they stand alone. | `on`, `off` | `off` |
| `QUOTEMEM_LOCAL_MODEL` | Your own GGUF embedding model for embeddings on this computer. | the full path of a GGUF file | Qwen3 Embedding 0.6B, downloaded once |
| `QUOTEMEM_LOCAL_SERVER` | Your own llama-server for embeddings on this computer. | the full path of a llama-server program | the pinned llama.cpp build, downloaded once |
| `QUOTEMEM_LOCAL_MODEL_SOURCE` | The site the local embedding model is downloaded from first. | `huggingface`, `modelscope` | `huggingface` |
| `QUOTEMEM_DAILY_BUDGET_USD` | The most one UTC day may spend on provider calls; it needs the prices of the chat model and of embeddings. | a number of 0 or more, or none | no cap |
| `QUOTEMEM_DAILY_CHAT_CALLS` | The most chat calls in one UTC day. | a whole number of 0 or more, or none | no cap |
| `QUOTEMEM_DAILY_EMBED_CALLS` | The most embedding calls in one UTC day. | a whole number of 0 or more, or none | no cap |
| `QUOTEMEM_CHAT_PRICE_INPUT_PER_MTOK` | US dollars for a million tokens sent to the chat model. | a number of 0 or more | not known |
| `QUOTEMEM_CHAT_PRICE_OUTPUT_PER_MTOK` | US dollars for a million tokens the chat model answers with. | a number of 0 or more | not known |
| `QUOTEMEM_JUDGE_PRICE_INPUT_PER_MTOK` | US dollars for a million tokens sent to the judge. | a number of 0 or more | as chat |
| `QUOTEMEM_JUDGE_PRICE_OUTPUT_PER_MTOK` | US dollars for a million tokens the judge answers with. | a number of 0 or more | as chat |
| `QUOTEMEM_EMBED_PRICE_PER_MTOK` | US dollars for a million embedded tokens. | a number of 0 or more | not known |
| `QUOTEMEM_TRAY` | Show the icon in a desktop session (auto), never (off), or try it everywhere (on). | `auto`, `on`, `off` | `auto` |
| `QUOTEMEM_LANG` | The language of the icon's menu and notices. | `en`, `zh` | the system's language, else `en` |

#### Running a service

| Name | Meaning | Values | Default |
|---|---|---|---|
| `QUOTEMEM_CHAT_REASONING_TOKENS` | The tokens added to each call's output bound for its thinking. | a whole number from 1024 to 131072 | `24576` |
| `QUOTEMEM_CHAT_REASONING_SECONDS` | The longest wait for one reply with thinking. | a number from 10 to 900 | `120` |
| `QUOTEMEM_EMBED_COMMAND` | A program on this computer that makes the vectors, in place of an address. | a JSON array that begins with an absolute path | none |
| `QUOTEMEM_EMBED_WORKERS` | How many processes of the embedding command share one batch. | a whole number from 1 to 20 | `1` |
| `QUOTEMEM_EMBED_TIMEOUT_SECONDS` | The time one batch may take, loading the model included. | a number from 0.01 to 900 | 30 with a command, 120 with a local model |
| `--lock-settings`, `QUOTEMEM_LOCK_SETTINGS` | Lock every switch for this run: what the start says counts, and nobody can change a setting while the service runs. | `on`, `off` | `off` |
| `--data-dir`, `QUOTEMEM_DATA_DIR` | The folder that holds the memories, the token and the log. | a path | `$XDG_DATA_HOME/quotemem`, else `~/.local/share/quotemem` |
| `--host` | The address the service listens on; one that other computers reach needs --allow-remote. | an address of this computer | `127.0.0.1` |
| `--port` | The port the service listens on; 0 picks a free one and prints it. | a whole number from 0 to 65535 | `28765` |
| `--allow-remote` | Let --host name an address that other computers reach. | `on`, `off` | `off` |
| `QUOTEMEM_TOKEN`, `QUOTEMEM_HTTP_AUTH_SECRET` | What a program must send with each request. | a random text of at least 24 visible ASCII characters without blanks | made once, in `<data-dir>/token` |
| `--multi-user`, `QUOTEMEM_MULTI_USER` | Keep every user_id a user of its own; off, the service has one main user. | `on`, `off` | `off` |
| `QUOTEMEM_UNATTENDED` | Say that nobody reads this service's answers (an experiment, a batch): a forget request is decided and never ends in a question. | `on`, `off` | `off` |
| `--embedding-dimensions` | How many numbers a vector of a new store has. | `1024`, `2048` | `1024` |
| `--default-top-k` | How many results a Search gives that names no number; the interactive profile gives at most 20. | a whole number from 1 to 100 | `10` |
| `--request-timeout-seconds` | The time one Add or Search may take. | a number above 0, at most 1740 | `600` |
| `--search-deadline-seconds` | The time a Search of the interactive profile may take. | a number above 0, at most 1740 | `2.5` |
| `--search-embedding-seconds` | Wait for a query vector. | a number above 0, at most 1740 | `1.5` |

#### Experiments

| Name | Meaning | Values | Default |
|---|---|---|---|
| `QUOTEMEM_EARLY_SEARCH` | Let Search find what the user said before it is stored. | `on`, `off` | `on` |
| `QUOTEMEM_FORGET_TIE` | What a forget request takes when its votes are even: the smaller change, the whole memory, or nothing. | `smaller`, `whole`, `none` | `smaller` |
| `QUOTEMEM_FORGET_WHOLE_THRESHOLD` | How many votes take a memory whole. | `2`, `3` | `3` |
| `QUOTEMEM_FORGET_THINKING` | How a forget request thinks: as the other chat calls (off), or with the paper's room and waits (paper). The paper's effort goes with it only where QUOTEMEM_CHAT_REASONING is effort or passthrough. | `off`, `paper` | `off` |
| `QUOTEMEM_EXTRACT_REQUEST_EFFORT` | Send the extraction of memories a lower reasoning effort (low) or none (none). | `low`, `none` | as the extraction asks |
| `--add-mode` | How a new store makes memories. | `full`, `lean-local`, `agent` | `agent` |
| `--search-profile` | How Search answers: no model call besides the query's vector, short results and a time limit (interactive), or the benchmark's Search (bench). | `interactive`, `bench` | `interactive` |
| `--concurrency` | Search never waits for an Add (interactive), or the benchmark's order (bench). | `interactive`, `bench` | `interactive` |

#### A desktop program that starts the service

| Name | Meaning | Values | Default |
|---|---|---|---|
| `QUOTEMEM_HOST_BASE_URL` | The address of the desktop program's chat service, on this computer. | an https URL (or http on this computer) without credentials | none |
| `QUOTEMEM_HOST_MODEL` | The model of that service. | a model name | none |
| `QUOTEMEM_HOST_TOKEN` | The key for that service. | a key of visible ASCII characters without blanks | none |
| `QUOTEMEM_HOST_MODEL_PATTERN` | What a reply of that service may name as its model. | a regular expression | the model's name, or the name and a date |

#### Read by the agents' plugins and the commands

| Name | Meaning |
|---|---|
| `QUOTEMEM_URL` | The address of the service. |
| `QUOTEMEM_TOKEN_FILE` | A private file that holds only the service's token. |
| `QUOTEMEM_AUTOSTART` | `0` keeps the plugins from starting the service. |
| `QUOTEMEM_ENV_FILE` | The plugins' settings file, in place of `~/.quotemem/env`. |
| `QUOTEMEM_STATE_DIR` | Where a plugin keeps its queue and session files. |
| `QUOTEMEM_AUTO` | `1` hides `quotemem_add`, because an adapter saves each conversation. |
| `QUOTEMEM_CAPTURE_EVERY` | How many user turns are saved together; `off` saves none. |
| `QUOTEMEM_CAPTURE_ASSISTANT` | Save the agent's `final` reply of a turn, or `none`. |
| `QUOTEMEM_MAX_MESSAGE_CHARS` | Longer messages are cut before they are saved. |
| `QUOTEMEM_IDLE_FLUSH_MS` | Idle time before the last turns are saved. |
| `QUOTEMEM_INCLUDE_SUBAGENTS` | Also save and recall in subagent sessions. |
| `QUOTEMEM_CAPTURE_TIMEOUT_MS` | The time one save may take. |
| `QUOTEMEM_CAPTURE_MAX_ATTEMPTS` | Failed tries before a save lets the others go on. |
| `QUOTEMEM_CAPTURE_MAX_AGE_MS` | An older save that never got through is given up. |
| `QUOTEMEM_CAPTURE_BUSY_MAX_WAIT_MS` | How long a forget waits for a busy service. |
| `QUOTEMEM_CAPTURE_QUEUE_MAX` | How many saves wait at most. |
| `QUOTEMEM_CAPTURE_RETRY_BASE_MS` | The first wait before a save is tried again. |
| `QUOTEMEM_FLUSHER_MAX_WAIT_MS` | The longest wait the background sender sleeps through. |
| `QUOTEMEM_RECALL` | Search before a turn: `gated`, `always` or `off`. |
| `QUOTEMEM_RECALL_GATE` | What `gated` searches for: `questions` or `broad`. |
| `QUOTEMEM_RECALL_MIN_CHARS` | A shorter message is not searched for. |
| `QUOTEMEM_RECALL_MIN_SCORE` | Results below this relevance are left out. |
| `QUOTEMEM_RECALL_REPEAT_TURNS` | Turns before the same memory is inserted again. |
| `QUOTEMEM_RECALL_TIMEOUT_MS` | The time the search before a turn may take. |
| `QUOTEMEM_TOP_K` | How many memories are inserted at most. |
| `QUOTEMEM_MAX_INJECT_CHARS` | The size of the inserted memories at most. |
| `QUOTEMEM_QUERY_MAX_CHARS` | A longer message is cut for the search. |
| `QUOTEMEM_SEARCH_OPTIONS` | Options sent with each search before a turn. |
| `QUOTEMEM_FORGET` | `off`: a plugin starts no forget. What a saved chat asks is still done. |
| `QUOTEMEM_FORGET_TIMEOUT_MS` | How long a turn waits for a forget to finish. |
| `QUOTEMEM_CURSOR_PROMPT_CONTEXT` | Whether a hook in Cursor adds notes to a prompt. |
| `QUOTEMEM_TIMEOUT_MS` | The time one tool call may take. |
| `QUOTEMEM_SESSION_ID` | The session of what `quotemem_add` saves. |
| `QUOTEMEM_DEBUG` | Lines for finding a fault: counts and ids only. |
| `QUOTEMEM_NODE` | The Node.js program that runs the tools in DSH. |
| `QUOTEMEM_MCP_SERVER` | The program of the tools in DSH. |
| `QUOTEMEM_SKILL_ROOT` | The folder of the skills in DSH. |
| `QUOTEMEM_GOOSE_MOIM_FILE` | The file through which goose reads the notes of a hook. |
| `QUOTEMEM_HOOK` | The program Cline's hooks run. |

#### Read by the benchmark service

| Name | Meaning |
|---|---|
| `QUOTEMEM_HTTP_AUTH_MODE` | How a program sends the token: `bearer`, `token` or `x-api-key`. The plugins read it too. |
| `QUOTEMEM_JOB_ID` | The name of the deployment. |
| `QUOTEMEM_BENCH_TOKEN` | The key that `replay` of the benchmark tools sends. |

#### Names of other programs that the service follows

| Name | Meaning |
|---|---|
| `HTTPS_PROXY` | The proxy for requests to providers; also `HTTP_PROXY`, `ALL_PROXY` and `NO_PROXY`. |
| `XDG_DATA_HOME` | The folder that holds the data folder. |
| `MALLOC_ARENA_MAX` | How glibc shares memory between threads; the service sets it. |
<!-- settings: end -->

- **Data folder.** To [move your data](service.md#move-a-data-folder),
  stop the service, move the whole folder and set `QUOTEMEM_DATA_DIR`
  to its new full path before restarting. Keep `~/.quotemem` in place.
- **Main user.** It cannot be a [dataset](service.md#datasets) ([Which
  user](service.md#which-user)). OpenClaw's `userScope: sender` needs several users.
- **Privacy data** and the lock: [Privacy data](#privacy-data), [Changing a
  setting](#changing-a-setting-while-the-service-runs). A start that names no value for
  privacy data leaves it as it was in the last run.
- **Review** and the way of saving are fixed when a store is made ([Review](#review)), and so
  are the embedding model and the vector size. Starting an existing store with another
  embedding model is refused; use a new data directory or `quotemem rebuild`.
- **Nobody answers** (`QUOTEMEM_UNATTENDED`). See
  [which calls can ask a question](service.md#forget-replies).
- **Votes on a whole memory.** In a broad request, a threshold of `2` allows two of the
  first four votes to take the whole memory. The tie setting then has no effect. With
  the default threshold it applies only to an unresolved split with half the votes for
  the whole. A smaller change still needs its own votes ([Forgetting](forgetting.md#when-readers-disagree)).
- **Early search.** Search usually finds what the user said about a second after it is saved,
  marked `Status: not_reviewed`; for a user who has forgotten something, only after a short
  check by the chat model ([service](service.md)), and otherwise once read into memory. With
  `off`, a saved message shows only once it is stored (after the user's earlier Adds are read
  into memory), and one of a user who has forgotten something only once it has itself been
  read into memory and checked against what was forgotten.

As a rough guide, a short message with `fast` or `standard` review can take
two chat requests, two embeddings and about 7,000 input tokens. With `full`
it can take three chat requests and about 11,000 tokens. Checking names
or deciding whether a memory has changed can add calls. With 200 memories
stored, allow about 500 to 1,700 more input tokens per message. A request
to forget in chat can take about ten chat requests and 14,000 tokens.

The check that shows a recent message early for a user who has forgotten
something counts toward `QUOTEMEM_DAILY_CHAT_CALLS` and
`QUOTEMEM_DAILY_BUDGET_USD`. It uses at most a tenth of either and stops while
less than a quarter of either is left. A batch with one user message costs at
most four calls. With a dozen forgotten statements, each call sends about 800
tokens and gets about 50 back.

Thinking (`QUOTEMEM_CHAT_REASONING`):

- `off` asks for no thinking from the first call. `none` starts without a
  thinking parameter and asks only after a reply shows reasoning.
- QuoteMem learns from the startup probe and ordinary replies. It tries one
  parameter at a time. If the provider rejects that parameter, QuoteMem
  retries the same call with the next one. If the reply still shows thinking,
  QuoteMem uses the answer and tries the next parameter on the next call.
  It keeps the first that works until the service stops or you change the
  endpoint, model or thinking setting. If none works, ordinary calls continue
  without the parameter. See `thinking_unavailable` in `/agent/status`.
- `high` sends `thinking: {"type": "enabled"}` and
  `reasoning_effort: "high"` on the calls that may think, first of all the one
  that extracts memories. Thinking counts toward the output bound, so
  `QUOTEMEM_CHAT_REASONING_TOKENS` is added to it. Most of the others are small
  checks that QuoteMem itself sends without thinking, and they go as under
  `off`. With `QUOTEMEM_FORGET_THINKING=paper` those of a forget request may
  think too.
- If the provider rejects `thinking` under `high`, calls that may think
  still ask for high effort. Calls without thinking use the learned parameter.
- Under `high`, a reasoning reply that its bound cuts off, or that takes longer
  than `QUOTEMEM_CHAT_REASONING_SECONDS`, is asked again without thinking.
  A cut-off or slow reasoning reply is never used.
- A reasoning attempt also waits at most half of the call's remaining time,
  and leaves at least 30 seconds for the resend. A call with too little time
  for that goes without thinking.

The service listens on `127.0.0.1:28765` by default. It records its address in
`<data-dir>/service.json` while it runs. Clients check the listener on this computer
before they send the service token.

Use `--url` where a command takes it, or set `QUOTEMEM_URL`, to choose the client
address. With the default settings, clients discover a running local service or use
`http://127.0.0.1:28765`.

A port the service cannot bind stops it with `port_in_use`, naming the program
that holds the port when the system tells, or Windows's reserved port ranges;
start it with `--port <port>` and set `QUOTEMEM_URL=http://127.0.0.1:<port>`
in `~/.quotemem/env`.

## Phone access

Phone access starts off. [Pair from the computer](service.md#use-quotemem-on-your-phone)
or use `quotemem phone on`. The main service keeps its own bind address.
Phone uses a separate HTTPS socket on one selected address in the private IPv4
ranges (`10/8`, `172.16/12`, `192.168/16`) or `fd00::/8`. The OS assigns the port on
activation. Restarting preserves the setting, port and unexpired pairings.

The service checks local interface information and rejects known public,
hotspot or portal signals. Detection depends on the OS and cannot establish
that a network is safe. Turn Phone off before leaving a trusted network.
The network identity combines the interface, its subnet, the gateway's hardware
address and the network name where the OS gives one. macOS does not give the
Wi-Fi name, so name-based public or guest detection does not apply there. If the
address or identity changes, or the identity cannot be read, access pauses. It
resumes on its own only on the same known network. **Turn on** in Settings or
`quotemem phone on` resumes it by hand on the current network and keeps the
paired phones. Only phones on the selected address's own subnet can connect. No
other adapter takes over.

The private `phone/` folder inside the data directory holds the P-256 key
(`key.pem`), self-signed certificate (`cert.pem`) and `settings.json`.
Settings contain the selected endpoint, a network identifier digest and up
to 32 device records including credential digests and timestamps. New devices
displace the oldest when full. Pairing codes are never saved. Off clears
the device records and keeps the installation key. A new address or expiring
certificate changes the fingerprint. Keep this folder private.

## Changing a setting while the service runs

You can change automatic updates, privacy data, daily caps and models with their
prices on the computer running the service. Settings in the console and
[`quotemem settings`](cli.md#show-and-change-the-settings) save your choice in the
data folder. Privacy changes apply to the next request, caps and models to the
next model call. Change models in the console to keep keys off the command line.

From 0.7.0, **Automatic updates** is on by default. QuoteMem checks the public
version number daily and sends none of your messages or memories. When memory is idle it can
switch the service, desktop app and plugin code to the new version. To stop
automatic checks and updates, open **Settings → Service** or run
`quotemem settings set auto_update off`. To start with checks off, set
`QUOTEMEM_AUTO_UPDATE=off`. The switch works without a restart. You can
still run `quotemem update --check` and `quotemem update`. See
[Update QuoteMem](agents.md#update-quotemem) for the one manual update from
0.6.9 or earlier and the separate copies installed by your tools.

The last word counts. A start value (the variable or the flag) and your own choice are both
remembered:

- Your choice holds across restarts, also when the service is started again with the same
  start value as before.
- A start that names another value than the last start value that was given replaces your
  choice; so does the first start that names one, when it differs from your choice. The start
  line says so.
- A start that names no value leaves privacy data as it was in the last run. A cap or a model
  that nobody chose is then at its default.
- `quotemem settings clear privacy_data` drops your choice, so that the start value counts.

`GET /agent/status`, `quotemem check`, `quotemem settings`, `quotemem doctor` and the console
show the value and where it comes from: the default, the variable or the flag, your choice
with its day, or the last run.

A command on the data directory of a stopped service, such as `quotemem memories` or
`quotemem export`, follows the same rules as a start in that shell. After a run with locked
settings it shows what that run showed, unless its shell names your choice.

### Models

Chat, the judge and the embeddings are one setting with three parts. Each part has a provider, a
model, an address, a key, prices and options (what a reply may name as its model, thinking, the
form of a reply). They are given, chosen and saved together: a choice in the console holds every
part, and a start whose variables name other models than the last start replaces all of it.

The console hides recognized credentials in model names, addresses and reply patterns.
It also hides a key that fills a path component or query value if the settings
still hold that key, even in a model choice the start overrode.
Leaving a hidden field alone keeps its original value. To change it, enter the full new
value. A key in a model name can go only to an address you gave that key for.

QuoteMem tests the proposed settings before saving. The check can take
several calls, especially if the embedding model needs calibration.
If the check fails, your settings stay as they were.
The next call after a successful change uses the new models, including for
messages that were waiting. A call that is on
its way ends with the model it began with, and what is stored stays as it is. The embedding model
itself is fixed by the data directory; its address, key and options can change.

A saved key goes only to the address it was typed for:

- A new address needs its key typed again. A server on this computer needs none, and the saved
  key is dropped.
- A judge or embeddings that name no provider and no address move with chat. If one of them would
  take another key along, the change is refused and names the part: type its key in its own form
  first, which also keeps the address it uses now.
- Changing anything else about the same address does not ask for the key.

`quotemem settings clear models`, or **Undo my choice** in the console, goes back to the models
the service was started with. `npx quotemem setup` does the same for the next start, so that what
it saved counts; a service that runs keeps its models until it is started again. The prices of a
model are dropped when the model or its address changes, unless the same change gives new ones.
With a daily budget the change must give them; for a review with prices of its own, `null` for
both counts it at chat's. A setup does not know the prices of the models it writes, so a budget
that lacks one is taken away, and setup says so.

### Caps and prices

`QUOTEMEM_DAILY_CHAT_CALLS`, `QUOTEMEM_DAILY_EMBED_CALLS` and `QUOTEMEM_DAILY_BUDGET_USD` cap
one day, which ends at midnight UTC. The service counts every day's calls and tokens, capped or
not, so a cap set at noon knows the morning. When a cap is reached, new messages wait until the
next day, or until you raise or lift the cap: the plugins ask again about every minute. A start
on such a day still checks its models with a few calls, so that Search can serve; they are
counted. `none` lifts a cap that the start gives, until a start gives another one.

If QuoteMem cannot read the day's totals in `spend.json`, it treats each
cap as reached. Search and startup checks still work. Status shows
`totals_incomplete` and counts only the work since this start. QuoteMem
leaves the file alone until the next UTC day. Leave the service running
through midnight so it can start a new record on the next call. Restarting
with an unreadable record pauses capped work again.

If an extraction finishes while a request or name check is still running,
QuoteMem saves the reply after a second of waiting. A restart can reuse
that reply for the same input. A call with no saved reply can cost money
again if QuoteMem has to repeat it.

A price belongs to the model it is for, in US dollars per million tokens: two for chat, two for
the review and one for embeddings. A review without prices of its own uses chat's. Embeddings on
this computer cost nothing. A budget needs these prices, and is refused with the names of the
missing ones. Tokens of a model whose price was not known are shown apart, and count as soon as
its price is given.

The data folder's `settings.json` keeps the update choice, model choices and caps. It can
contain keys. Keep it private. The [privacy setting](#privacy-data) has
its own file, `kept-secrets.json`. A cloud copy omits `settings.json`.
If that file is unreadable, startup stops and names the file.

### Lock the settings

`QUOTEMEM_LOCK_SETTINGS=on` or `quotemem serve --lock-settings on` is for a service whose
settings must stay as it was started. Under the lock a value the start names counts whatever
you chose before, and a setting it does not name stays as it was. The console's switches, the change of a
model, the tray icon's switch, phone access and the actions that change the cloud copy
answer 409 `settings_locked`; reading, the cloud copy itself and paired phones go on.

A start with the lock leaves your choice and the remembered start value as they were. Your
choice counts again in the next start without the lock, unless that start names another value
than the last start without the lock did.

Without the lock, a start with `QUOTEMEM_PRIVACY_DATA=off` can be changed in the console by
anyone who can sign in there on that computer. Add the lock when that must not happen.

## Privacy data

Privacy data is the passwords, keys and tokens, ID and card numbers (secrets), email
addresses and phone numbers people write. One setting decides whether QuoteMem keeps it:
`QUOTEMEM_PRIVACY_DATA=keep|off`, `quotemem serve --privacy-data keep|off`, the
**Privacy data** switch in the console's Settings, under Privacy, or
`quotemem settings set privacy_data keep|off`.

### Off: recognized privacy data is not stored (the default)

The plugins and the service recognize privacy data by the same rule and replace it with the
same markers: `[redacted credential]`, `[redacted email]` and `[redacted phone]`. A plugin
masks the turns it saves on your computer and sends for capture. The service
does so before an Add stores anything. They recognize as a secret API keys and tokens
(GitHub, OpenAI-style `sk-`, Stripe, Hugging Face, npm, Slack, Google, AWS, JWT,
`Bearer` and `Basic` values, long random tokens), private key blocks, user names and
passwords in URLs, a value written after a label such as `password:`, `passwd`, `pwd=`,
`secret`, `api key` or `token` (or the same label in Chinese or another supported
language), a number of 4 to 10 digits after `PIN`, `passcode` or `verification code`, a
card's check number after `CVV` or `CVC`, US social security numbers, Chinese ID numbers and
card numbers. The code of a door, a garage or a locker is no privacy data, unless it is
called a PIN or a passcode. A `PIN code` of a postal address reads like a PIN and is replaced,
and so is a number right after the word (`pin 2024 goals`) or one stated of any other pin
("set the pin to 1024").

Directly after "password is" any word can be the password, so "my password is strong" also
hides "strong". A key or a token is no ordinary word: "the token is required" stays.

A sentence can say more than that. In English it can say whose or for what the password is
("the password for the studio was …", "the password that my wife uses is …"), hold a word
like "now", "still" or "actually" beside "is", or tell a change ("I set my password to …").
Other languages take such a word (`ahora`, `jetzt`, `现在`) and a past or a change (`era`, `war`,
`改成`). The value then needs a digit, a symbol, mixed case or quotation marks, and a date or a
version number is none. `PIN`, `passcode`, `verification code`, `CVV` and `CVC` take their
digits in the same English sentences, `secret` and `token` only what stands directly after
them. What another noun is about is no value: "the password manager is 1Password", "the
password expiration date is …".

A code can follow an English label and a Chinese verb. A number followed by a unit
such as a year in that sentence is not a code or a password.

A label such as `API key for my account:` can give a value with letters and digits
that takes up the rest of its line. A password can also stand on its own line below the
label, beside it on an otherwise empty line, in a two-cell row between bars or in a pair
such as `["password", "hunter2210"]`.
These forms need at least eight characters starting with an English letter. They
need three digits in a row, or two if there is a capital letter. A numbered label
such as `password2` stays readable.
A value of that form or a quoted password can come first in a sentence
such as "Meadow719 is my password." In "I changed my password from
Puddle62 to Maple729" both values are hidden.
A password between tags can be a plain word. With a quoted name such as `"db_password"`,
a plain word needs at least eight characters and must not repeat the label.
A password column in a table applies to the rows of the same width below it. With a line
of dashes below the headings, even a plain word in that column counts. Without it, a
value needs the same mix of letters and digits as in a pair. An unquoted field name
in brackets such as `[password]` stays readable. A CSV cell in double quotes can
contain commas, spaces and doubled quotes. A row must fit on one line.

In a setting, a reference such as `${DB_PASSWORD}` or a call such as
`password = vault.read("db")` gives no password, even at the end of a sentence.
A call can contain another call, as in `password = config.read(load())`.
A quoted literal does. In `password: str = "orchid"` the password is `orchid`.
A full stop after a password on its own line stays visible. Inside a quoted value,
a pair or a tag the stop belongs to the value. A password can end in `!` or `?`.

A long file name made of words and numbers joined by hyphens or underscores alone does not
count as a random token.

A plugin replaces an exact copy of a recognized secret anywhere in the same message,
even before the label or inside another word. The service also looks across the messages
and speaker names of one Add. A copy has to match case, contain a digit and have at least
eight characters, or twelve for digits alone. A short PIN or a plain word is replaced
only where recognized. A label in one message does not tell the plugin what to hide in
the next.

Recognized email addresses and phone numbers are replaced too. The service
also checks the speaker's name.
A phone number is an international number (`+` and at least eight digits), a local number of
at least eight digits in three groups (spaces, dots, hyphens or an area code in
parentheses), a landline with a leading-zero area code (`010-12345678`), a North American
number with its leading 1 (`1-800-555-0199`), or an 11-digit mainland China mobile number;
a bare run of digits, or a group of a longer run of groups such as a card number, is not one.
With only a space between, a number right behind another is recognized when it begins with
`+` or an area code in parentheses. Two numbers in the form `212-555-0123 415-555-0189`
also count, with dots or hyphens between the groups of digits. Either can
have a leading-zero area code followed by seven or eight digits.
A Search query has recognized secrets, email addresses and phone numbers hidden before the service
runs it or stores it, and so has a request to forget. Only a value that your messages or
memories saved earlier still hold stays in the request while the forget runs, so that it can
be [forgotten by writing it](forgetting.md#forget-an-address-a-number-or-a-key).

What it does not recognize in a message is stored as you wrote it, and the memory made of the
message can be read like the message:

- A password without a label. "wifi: Marigold-77" stays readable in the message, and so does
  the memory "The user's Wi-Fi password is Marigold-77". Only a data directory that kept
  privacy data before hides the value in such a memory.
- Words that say a value in another way. "dana at mail dot example dot org" and a number
  told in two pieces stay in the message.
- The old password in a change when it is a plain word. A correction such
  as "the password is not …, it is …" can leave both values visible.
- A value in an unusual format, and what stands in a photo.

Keep such values out of the chats you save.

What a model writes is held to the same rule. From "dana at mail dot example dot org" a model
can write the address itself. The memory is then stored with `[redacted email]` in its place, in
its statement, keywords, descriptions and names; nobody is called by an address. The setting
counts that was in force when the message arrived, also after a restart, a change of the
setting and a rebuild: a message that arrived under `keep` gets its memory as the model wrote
it. A password in quotation marks in the reply or an earlier memory the model
saw can identify even an ordinary word. These stay as the model wrote them:

- A word after "password is" without that evidence or a message giving the password
  with a label or in single letters. "The password is rejected" gives no password.
  An unquoted answer to a riddle can stay readable.
- A value that the quoted message still shows, like the Wi-Fi password above, also a number
  that the model writes without its spaces.
- What the rule does not recognize. In a sentence without its label, a password that is an
  ordinary word or a number of under eight digits is not recognized, and neither is a value
  that the model spells in an unusual format.

Identifiers are kept as sent and are not covered by the setting: the user id, session id and
request id of a request and a source's participant ids address memories, so a tool that names
users by their phone number (OpenClaw's per-sender mode: `whatsapp:+34…`) stores those numbers in
ids. The console shows user ids with their email addresses and phone numbers redacted while the
setting is off. In an id a number counts also where `:`, `/`, `_`, `-` or `.` joins it to a word.

What it recognizes in everything kept earlier, while the setting was `keep` or by a release
that stored email addresses and phone numbers as written, is hidden in every answer: the
memory list and graph, Search and recall (the plugins' and the MCP server's too), history,
provenance, the console, `quotemem memories` on a stopped store and `quotemem export`. Each such value
shows as its marker, and a Search by it finds nothing. An answer that is being prepared when
the setting is turned off follows it too. It stays stored, is still replaced
by placeholders toward the providers, and shows again when the setting is turned on. While
secrets are hidden, a short kept value (a four-digit code) also hides the same word
elsewhere in that user's answers. A rebuild directly from a folder without
`--privacy-data` carries the hidden values over. A journal exported while
the setting is off leaves them out.

Turning the setting off hides kept values in the store. It does not change
earlier exports, older cloud copies or what your agents have received.
Changing the setting in either direction stops a running import. Start a
new preview. To remove stored values, choose one of these options.

- [Remove all kept values](#remove-for-good-what-was-kept).
- [Forget one value](forgetting.md#forget-an-address-a-number-or-a-key).
- Or rebuild into a new folder: `quotemem rebuild --from <old> --to <new> --privacy-data off`
  hides each secret said with a recognized label in every message and forgotten statement it
  replays, also where the value is said again without its label, and redacts
  recognized email addresses and phone numbers. `--privacy-data keep`
  retains values the store still holds. A rebuild only reads the old folder.
  Check the new folder before you decide whether to delete the old one.

A plugin masks saved turns and recent messages. When it learns that the
local service has switched to Off, it cleans the messages it still holds.
A late reply to an earlier plugin request cannot turn Keep back on.
A batch that may have reached the service stays as sent until it answers.
A plugin checks each message alone. Only the service can recognize a label
in one message and its value in the next. With Privacy data off, the plugin also
withholds recent messages from a chat that stated a credential. A label beside a
credential marker can still signal one after the plugin has masked a queued message.

The local service can receive a recall query or an MCP tool call as typed.
For a forget it can also read the current message as typed, so it can find
a value kept earlier. A queued read can hold that text encrypted on your
computer. See [plugin privacy](../integrations/core/README.md#privacy-data).
Plugins and MCP mask recognized privacy data before sending to another computer.

### Remove for good what was kept

With the setting off, open **Settings** in the console on the computer the service runs on, or
run [`quotemem remove-kept`](cli.md#remove-hidden-privacy-data-for-good) there.

1. **Look at what is still stored** counts the memories and messages that
   hold a value. It lists pending work without running a forget request.
   **Show the list** previews how the memories will read with values hidden.
2. **Remove for good** asks once more. It replaces recognized passwords,
   keys, addresses and phone numbers with marks in every user's messages,
   memories, earlier versions and forgotten statements.
   **Check for pending forget requests before confirming.** Confirmation
   can resume an earlier request and delete the memories it names, even
   if you saw them in the preview.
3. QuoteMem checks every entry and file again, including the raw files
   for short PINs and ordinary passwords. It removes logs that hold a
   value. A name in the database schema or an unchanged program file can
   stay. An unexplained match in a file or unused space blocks completion.
   If the store needs a rewrite, leave room for a copy in both the data
   folder and the temporary folder. Saves wait for the rewrite. They can
   resume while SQLite copies the new pages back from the log. If you see
   “An old part of the store's file still holds a value”, make room, stop
   QuoteMem, run `quotemem compact` and try again.

The service goes on answering, but more slowly. A removal waits for that user's open
saves, forgets and unanswered questions. If new requests keep arriving for a minute,
the removal can take a place in line for one step. New saves may have to retry while
earlier ones finish. A message that [waits to be read](service.md#messages-that-wait)
does not hold up the removal. The values go from its words and from the words of
a forget that waits for it.

With 18,000 memories, 2,160 of them with a value, it took 17 minutes on a busy server beside
constant Searches and Adds. A Search then took 2 seconds, 11 at most, and an Add 10 seconds instead of 3, 18 at most;
some Searches reached their time limit and had to be sent again.

**Stop** pauses removal after the current step. It stays paused through
a restart. **Go on** resumes it. **End here** leaves the rest hidden.
If the service shuts down during an active removal, it resumes on restart.
Until removal finishes or you end it, you cannot choose `keep` or rebuild
the folder. Finish any import or rebuild before starting removal.

These go with the values:

- The records of the model calls of each Add that read one, so "why was this saved" has no
  answer for these memories and for some that were saved after them.
- What was typed into Search and the console's assistant.
- A fact that waits for its review and holds a value. Its message stays.
- The list of kept secrets, with the reports of old forgets, and log files that hold a value.
  QuoteMem reads each log line as plain text or JSON. In plain text a backslash
  stands for itself.
- The running service replaces the cloud copy and deletes the old one.
  If you removed the values with the service stopped, start it again to
  update the copy. While copying is paused, the old copy is deleted and
  none is made until you resume.

What you forgot earlier stays forgotten. A forget that QuoteMem remembers by a value now keeps
a keyed fingerprint of it instead, which finds the value only as a whole word.
Resending the same request to the original folder returns the earlier
answer. After a rebuild, resending a message whose values were removed
can return `operation_conflict` (422). Neither case saves the values again.

These stay:

- An address or a number inside a longer word, order number or link, and another
  user's ordinary words. A PIN or a plain word goes where a label identifies it
  and in memories that repeat it from that message. The same word in an unrelated
  message stays. It can become visible again when QuoteMem clears the list of
  kept passwords. Check the preview and forget any other copies separately.
- Ids that a client sent: a user, a chat or a request named by a phone number. The look names
  the users and chats.
- Pictures. QuoteMem cannot read what one shows.
- Fingerprints without a key, of a speaker's name and of the id of an imported Cursor message,
  and the vectors. Somebody who has the folder can try a short password or a phone number
  against a fingerprint: change such a password if it is in use.
- What is outside the data folder: exports, older data folders, backups of the computer, other
  computers, and what your agents and their providers received. See
  [plugin files](../integrations/core/README.md#files-in-the-state-folder).

No program can prove that a disk or a file system keeps no old block.

### Keep: privacy data is recorded

`QUOTEMEM_PRIVACY_DATA=keep`, `quotemem serve --privacy-data keep`, or turning the console's
switch on (it asks first) keeps privacy data instead. What was redacted before cannot come
back. What was kept earlier and is hidden shows again.

- Secrets, email addresses and phone numbers are stored as written, in the data directory,
  and Search, recall, the console, history and `quotemem memories` show them. Search finds
  one by what it is for ("my GitHub token") and by the value itself.
- The setting is saved in the data directory (`kept-secrets.json`). A refused start leaves it
  as it was. Removing the variable from `service.env` does not turn it off: turn the switch
  off ([Changing a setting](#changing-a-setting-while-the-service-runs)).
- A message whose values cannot be recorded, for example on a full disk, is not saved: the
  Add answers 503 and is sent again. QuoteMem could not hide such a value later.
- The plugins follow the service from their next search or save. From then on they save,
  search and forget with both kinds as written. What was saved before keeps its markers.
  They mask recognized privacy data for a service on another computer (see below).
- The MCP server asks the agent, whatever the setting, to leave out passwords, keys and
  tokens unless the user asks to have them remembered.
- QuoteMem masks recognized secrets, email addresses and phone numbers before it sends
  text to model providers, whatever the setting. It can match long values inside other
  text and across supported encodings. Short matches use word boundaries. QuoteMem
  restores placeholders locally when the reply is grounded in the source that supplied the
  value. Search can match a value on this computer. QuoteMem also masks recognized secrets
  in Search queries and forget statements before provider calls. Stored Search queries hide
  those values.
- The memory assistant in the console shows the values in its answers and memory cards. Its
  model reads and writes a placeholder for each; the value is put in on your computer.
- Recall puts kept privacy data into the agent's context, and the agent sends its context
  to its own model.
- `quotemem export` writes it into the journal; keep the journal private.
- A forget in chat or through the API can remove the kept values it takes from other
  memories and from messages said before the forget. See [Kept secrets](forgetting.md#kept-secrets).
- Turning the setting off hides what it recognizes in everything kept earlier, as described
  above.
- `quotemem doctor` prints one `privacy data:` line: the value, where it comes from, and,
  when it was `keep` before and is `off` now, that recognized values kept earlier are hidden.

### A service on another computer

When `QUOTEMEM_URL` names another computer, the plugins and MCP server
mask recognized secrets, email addresses and phone numbers in saves,
searches and forgets. This applies even if the service uses `keep`. They
mask their local files and check outgoing requests again, including ones
that were waiting. To find or forget a memory there, describe it another
way, such as "my old address". The plugin explains this once per service
and user in chat. A tool call reports omissions in `left_out`. Identifiers
go through as given. Unrecognized values can still reach the other computer.

The address decides. `localhost`, `127.0.0.1` and `[::1]` are this computer, also when they
are the end of an SSH tunnel or of another port forward: a plugin cannot tell what stands
behind the port, so the service there gets what its own setting asks for, as a service on
this computer does.

The risk: anyone who can read the data directory, the plugins' state folder (their
queue and session files), an export or the agent's transcripts can read the privacy
data kept there.

## Tray icon

In a desktop session, `quotemem serve` shows an icon in the taskbar (Windows),
the menu bar (macOS) or the system tray (Linux). Click it to open the memory
console; on Windows a double-click opens it too. Right-click it (or
Control-click it on macOS) to show its menu, whose first item, "Open
QuoteMem", also opens the console. On macOS, a menu bar icon reached with the
keyboard or VoiceOver shows the menu. The menu
also opens the data folder, stops the service, and hides the icon. Hiding the
icon leaves the service running; `quotemem open` or the next start of the
service shows it again. The first start in a data folder shows one
notification.

The menu also shows the [cloud copy](service.md#cloud-copy): while it is on,
a line with its state ("Cloud copy: 5 min ago", "copying 42%", "paused",
"needs attention"), "Sync now", which starts a copy at once, and "Cloud copy
settings…", which opens its page in the console; while it is off, "Set up
cloud copy…". While a copy is being made the icon shows a ring in its corner
(a hollow ring in the macOS menu bar), and the tooltip says how far it is.
When the copy needs attention, or another computer has taken it over, the
icon shows the amber dot and one notification.

`QUOTEMEM_TRAY` and `QUOTEMEM_LANG` ([Settings](#settings)) say when the icon shows and in which
language.

- A desktop session is a signed-in Windows session (not a service or an SSH
  session), a macOS desktop session (`launchctl managername` is
  `Aqua`), or on Linux a set `DISPLAY` or `WAYLAND_DISPLAY`.
  Containers, CI systems and SSH sessions with a forwarded display get no
  icon.
- Windows and macOS need nothing more: the icon is drawn by Windows
  PowerShell and by `osascript`, both part of the system. Windows may put a
  new icon among the hidden icons under the ^ arrow of the taskbar; drag it
  onto the taskbar to keep it in view. Clicking the first-start notification
  also opens the console.
- On Linux the icon needs the `tray` extra (pystray, Pillow and jeepney; no
  system packages). The service the plugins start in a desktop session
  includes it. A service you start yourself needs
  `pip install "quotemem[tray]"` or
  `uvx --from "quotemem[tray]" quotemem serve`; without it the service runs
  as before, without an icon.
- On Linux the icon is a StatusNotifierItem on the session D-Bus, which KDE
  Plasma, Cinnamon, MATE, XFCE, LXQt and Wayland panels such as Waybar show.
  GNOME shows it only with the AppIndicator extension: Ubuntu turns it on by
  default; elsewhere install "AppIndicator and KStatusNotifierItem Support"
  (often the package `gnome-shell-extension-appindicator`) and turn it on in
  Extensions. The icon then appears without a restart of the service. An X11
  desktop with only an older system tray (XEmbed) gets the icon from
  pystray. Where no tray runs, the console's Settings say why there is no
  icon.
- The console opens in a window of its own when Microsoft Edge, Google Chrome,
  Chromium or Brave is installed, and in the default browser otherwise.

## `quotemem bench serve`

| Variable | Needed for | Notes |
|---|---|---|
| `DASHSCOPE_API_KEY` | Embeddings | Model `qwen3.7-text-embedding` through the Model Studio OpenAI-compatible endpoint |
| `OPENAI_API_KEY` | Extraction and review | Key for the chat endpoint. Replies can name `deepseek-v4.1-flash`, `deepseek-v4.1-flash-1017` or `deepseek-v4-1-flash-YYMMDD`. |
| `OPENAI_BASE_URL` | Extraction and review | HTTPS root of an OpenAI-compatible service that serves `deepseek-v4.1-flash`. Defaults to Model Studio. Set the address and matching key together. |
| `QUOTEMEM_HTTP_AUTH_SECRET` | The service | Non-empty printable ASCII |
| `QUOTEMEM_HTTP_AUTH_MODE` | The service | `bearer` (default), `token` or `x-api-key` |
| `QUOTEMEM_JOB_ID` | The service | Non-empty identifier |
| `QUOTEMEM_UNATTENDED` | Nothing to set | Nobody reads the answers of a benchmark run, so this service starts with `on`: no forget request ends in a question. `off` lets it ask |

It also follows `QUOTEMEM_EARLY_SEARCH`, `QUOTEMEM_FORGET_TIE`,
`QUOTEMEM_FORGET_WHOLE_THRESHOLD`, `QUOTEMEM_FORGET_THINKING` and
`QUOTEMEM_EXTRACT_REQUEST_EFFORT` ([Settings](#settings)). Its first line,
`{"status": "settings", "settings": […]}`, names those that are not at their default; an empty
list says that all are.

Useful flags:

- `--add-mode {lean-local,full,agent}` sets the Add mode of a new
  workspace (default `lean-local`; `agent` is the default of
  `quotemem serve`). The mode is frozen when the workspace is created;
  reopening it with a different mode is refused.
- `--embedding-dimensions {1024,2048}` sets the vector size of a new workspace.
  The benchmark service defaults to 2048 when you omit both this flag
  and `--provider-config`.
