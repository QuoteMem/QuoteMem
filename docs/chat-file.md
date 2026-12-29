# A chat file of your own

QuoteMem reads chats with people or an AI from JSON, JSON Lines, CSV or a ZIP
of these files. It uses the file structure to find messages without calling a model.

Choose [**Import chats**](#in-the-console) on the console's **Memories** page or
run `quotemem import`. Both use the same file reader.

For **ChatGPT** and **Claude**, choose the ZIP or its `conversations` files.
Check the preview. QuoteMem recognizes these exports from public examples.
It skips hidden ChatGPT messages and tool calls and strips citation marks
when it recognizes them. The examples come from the visible branches.
A ChatGPT message can mix plain text with typed parts. Only visible writing
from those parts is included. QuoteMem also reads Claude's visible text
blocks when the plain text is empty or absent throughout the export.
These checks use public and invented examples. If the export format changes,
check the fields in the preview.

```bash
quotemem import chats.json --dry-run                  # only shows what is understood
quotemem import chats.json                            # shows it, asks, and imports
quotemem import export.zip --dataset Work             # into the dataset Work
quotemem import part-1.json part-2.json               # preview both files together
quotemem import ./codex                               # a file whose name is a word of the command
```

With `--dry-run`, the command reads the whole file without the service. Leave out
`--range`, `--since` and `--until`. Nothing is sent or stored. The preview masks
secrets, email addresses and phone numbers it recognizes. Keep the preview private.

## In the console

Open the console (`quotemem open`) and press **Import chats** on the **Memories** page, next to
**Add memory**. Under **From a file** choose the files, or drop them there. They go only to the
service on this computer.

1. The page says what it found and shows the first messages. If a field is wrong, open **Not
   right? Change the fields**. QuoteMem reads the files again when you change a field.
2. For each speaker shown, choose yourself, an AI, another person or leave them out.
3. Choose where the chats go, which part of them, and whether the agent's replies are saved too.
   You can leave out individual conversations from the list, which shows up to 10,000.
4. Update the preview after each change. Check the counts and any cost estimate.
5. Choose **Import**. You can close the page while the service continues.

Confirm the preview within 30 minutes. If it expires, choose the files again.

## What it shows

- Conversation and message counts and the dates they cover.
- The fields used for text, speaker, time and ID.
- Speakers with message counts and examples when available. The command lists
  the 20 most active speakers. Use `--json` or the console to see up to 200.
- Up to three messages from the start of the chat.
- Counts of skipped content, including earlier versions, hidden messages, tool
  calls, Telegram forwards, messages without words and invalid JSON lines.
- Questions about ambiguous fields and speakers. The preview shows one
  interpretation. Check for messages outside the list it reads, repeated
  conversations and edits it may have counted as separate messages.

In a Telegram chat the preview counts service messages and attachments even when no
message contains words to import.

**More than 200 speakers.** QuoteMem treats speakers beyond the first 200 by message
count as other people. Their words can go to your model provider too. If you need
to choose roles for them, split the file before importing. Files with
speakers beyond the list can go only into a dataset.

## Import it

The command sends the files to the service on this computer for a preview.
Only a confirmed import sends messages to your models. `--yes` confirms for you.

1. **Answer any questions.** If an answer is missing and you use `--yes` or have
   no terminal, the command stops and lists the options that answer the question.
2. **Check the preview.** It shows what the import will include, skip and cost
   when prices are available.
3. **Confirm with `y`.** Without a terminal, use `--yes`. Track the job with
   `quotemem import status` or add `--follow` to the import command. You can
   [pause, resume or cancel it](service.md#import-past-conversations).

| Option | What it answers |
|---|---|
| `--me NAME`, `--ai NAME`, `--person NAME`, `--leave-out NAME` | one role per speaker |
| `--text FIELD`, `--speaker FIELD`, `--messages FIELD` | text, speaker and message list |
| `--time FIELD`, `--conversation FIELD`, `--answer FIELD` | optional fields (`none` if absent) |
| `--date-order day`, `month` or `year` | what stands first in dates of digits |
| `--order newest` or `--order oldest` | which end of the chat comes first |
| `--no-header` | read the first row of every CSV table as a message |
| `--range 30d`, `90d` or `all` | count back from the newest message or import everything |
| `--since YYYY-MM-DD`, `--until YYYY-MM-DD` | first and last days to include, in local time |

For dated chats, the command defaults to 30 days.
For a file with [undated chats](#times) and no `--day`, it defaults to
the whole file. Date filters leave out undated chats. `--range new` applies only
to imports from installed tools.

QuoteMem can reuse field and speaker choices for files of the same form going
to the same destination. If a new field holds messages missing from the
chosen text, the preview can offer it too. QuoteMem checks date and message
order each time. Check
the dates in the preview. Importing again will not correct a wrong date on a
message already saved. Use a new dataset if you need to start over.

**Where it goes.** By default, QuoteMem uses a [dataset](service.md#datasets)
named after the program or file. Use `--dataset` to pick a different name.
You can remove a dataset as a whole.
For a dated AI chat, `--into-my-memory` puts it in your own memory.
You can add `--user NAME` to select a different user on a
[multi-user service](service.md#several-users). On a one-user service, all
personal names lead to the same memories. Check the destination before
confirming. You can forget single memories and conversations there.

**Chats between people** go only into a dataset. Choose `--person NAME` for each
other person shown whose messages you want to include. If you are absent,
mark everyone else without naming yourself. The model provider receives their
words too. QuoteMem skips AI replies in a group. Asking a friend to forget
something does not ask QuoteMem to forget it.

**Two people with one name** can appear as `Alex (fvbmnp)` and `Alex (qgcrjs)`.
Check the examples and use the name with its mark. The mark comes from the person's
ID when available. Otherwise it comes from their first message and its time
and can change if a later file starts elsewhere. A file with only one of them shows `Alex`
alone and accepts the marked name too. Check who it is. If the same chat
already has the matching mark for that speaker ID and name, new messages
keep it.

**Importing part of a chat.** QuoteMem recognizes the chat by its ID and each speaker by their
ID and name. If a speaker changes names, messages the dataset already holds can identify them.
Without a recognized chat ID, a part missing the beginning can start a new session.
This can happen in a file with only one or two chats even if you supplied IDs.
QuoteMem can still keep the same people when both files include two
different messages from each returning speaker.
A single shared greeting or matches from different chats leave the people separate.
After import, you can [merge or split people's cards](cli.md#correct-who-a-memory-is-about)
within the dataset.

For **Telegram**, choose the JSON export of one chat or the whole account. QuoteMem uses
sender IDs to distinguish people, shows their names, and marks the account owner when the
file identifies them. The chats that you left are read too. Forwarded messages are left out
and counted, because somebody else wrote them.

**AI chats** keep what you said and, by default, the answer after it. To skip replies,
clear the option in the console or set `QUOTEMEM_CAPTURE_ASSISTANT=none` for the command.
An AI's words alone make no memory. Long messages are cut at 12,000 characters.
Your own dated messages can [ask QuoteMem to forget](forgetting.md#when-something-is-said-again).

**Importing again.** QuoteMem skips turns it recognizes in the same destination,
even after a forget. It compares the conversation ID, the message ID and up
to 12,512 characters from the start of the human message with recognized
private values masked. Without a usable message ID, it uses the time as
written, or the two preceding messages if there is no time.

An edit, a different ID or a different time format can bring a turn in again.
Changing the fields can have the same effect. Without IDs or times, the first two
messages of a shorter export can look new, and identical turns in different chats
can count as one. An edit to the AI reply alone does not make a new turn.
The preview counts turns skipped on the strength of their words alone.
It also counts chats that would combine new turns from several files.
Use separate datasets to keep those chats apart.

**While it waits.** The service encrypts the upload and the messages ready to
import in `console/chats` under its data folder. It discards the upload when
you confirm, after 30 minutes without use or on restart. A new upload can also
displace an older one. The prepared messages stay until the job no longer needs
them. If the privacy setting changes before you confirm, choose the files again.

## CSV tables

Begin with a row of distinct column names, for example `Conversation,Time,Author,Message`.
Separate fields with commas, semicolons or tabs. Quote a field containing a separator or a
line break and double any quotation marks inside it. Each row is read as a message, with
the same questions as for JSON. For a GBK export use `--encoding gbk`.

A single small JSON object can also contain a table as a string. If there
is just one table and no other lists or objects, the preview can show its
rows and ask you to confirm the text field.

If the first row looks like a message, QuoteMem calls the columns `column1`,
`column2` and so on. It looks for a column of numbers or dates that starts
with a digit even in the first row. If it finds no numeric column, it looks
for a repeated field such as a speaker's name. Compare the message count in
the preview with your table. If the first message is missing, tick
**Read the first row of every CSV table as a message** or use `--no-header`.
This applies to every CSV table in the upload, including those in a ZIP.
Import tables with and without headers separately.

Alongside a valid chat file, QuoteMem counts a README it cannot recognize
as a table or JSON as a file without a chat.

## The simplest file

If you write the file yourself, start with this form.

```json
[{"role": "user", "content": "I moved to Lisbon.", "time": "2026-05-02T19:04:11+02:00"},
 {"role": "assistant", "content": "Lovely!", "time": "2026-05-02T19:04:15+02:00"}]
```

- `user` is you and `assistant` is an AI. `system` and `tool` are left out.
- You can also put one message per line (JSON Lines).
- For a file with just one message, name the fields explicitly. For example,
  `quotemem import chat.json --dry-run --speaker role --text content --time time`
  previews a file containing just the first message above.
- You can choose your own field names.

For several conversations, put them in a list.

```json
[{"id": "c1", "title": "Trip", "messages": [
   {"id": "m1", "role": "user", "content": "I moved to Lisbon.", "time": "2026-05-02T19:04:11Z"},
   {"id": "m2", "role": "assistant", "content": "Lovely!", "time": "2026-05-02T19:04:15Z"}]}]
```

Give each conversation and message an `id` if you can. In a chat between
people, write their names in the speaker field. To recognize names
automatically, QuoteMem looks for at least four messages and an average
of two or more per name. For a shorter list or table, the import page can
show the messages and offer fields to confirm. You can also name them yourself,
for example `quotemem import chat.json --dry-run --speaker role --text content`.

Two columns may start out identical. If they differ later in the file,
the preview can ask which one holds the text, speaker, time or conversation.
If each record contains a list of strings, check the message boundaries.
For a field called `lines`, use `--text lines` for one message per record
or `--text 'lines[]'` for one message per item. Each item keeps the
speaker and time of its record.

If every answer is the same, it can look like a label. Check which field
holds the reply. For example, `--text prompt --answer reply` reads each
record as a question and an answer.

If messages keep their text in different fields, choose the combination
in the preview. For example, `--text 'body.plain{or}body.reply{or}caption'`
reads the first of those fields with text in each message. You can try one
field and then choose the combination again before importing. Check the
conversation field when a name appears in only one conversation. You can
choose it even when the page did not ask for it.

## Times

QuoteMem recognizes dates from 1 January 2000 UTC to 24 hours ahead of the
computer's clock. The import skips future turns. These formats are supported.

- ISO 8601 dates such as `2026-05-02T19:04:11+02:00` or `2026-05-02`.
- Seconds, milliseconds or microseconds since 1 January 1970 UTC.
- Email dates such as `Sat, 02 May 2026 19:04:11 +0200`.
- Numeric dates such as `02.05.2026 19:04`, `5/2/2026, 7:04 PM` or
  `26-05-02 19:04`. If the dates and message order leave room for doubt,
  QuoteMem asks whether the day, month or year comes first.
- Lists of numbers such as `[2026, 5, 2, 19, 4, 11]`.
- A date in one field and the time of day in another.

Times without a time zone use this computer's local time. Check the preview
for dates it could not read. A number like `21.13` or a time like `9.13 PM`
on its own does not give a date. The preview checks how values change,
including across midnight. A weekday or a leading zero can help identify
a slow clock. Short columns of unpadded numbers can look like prices or
section numbers. Check the time field before importing. Use `--time none`
to ignore a field.

For a message without a time, QuoteMem uses
the previous time, or the first known time for messages at the beginning.
If none is known, it uses the time of the conversation when available.

**Conversations without dates** can go only into a dataset. By default they stay undated.
You can supply a day with `--day 2025-03-14` if you know it. Choose a day from
1 January 2000 through today. This dates conversations without a time, including
any requests to forget in your AI chats. Changing that day keeps the
same conversation. In the console choose **Everything** to include undated
messages. File order breaks ties. For undated chats without usable IDs,
QuoteMem checks both ends of a later file against the openings it saved.
It keeps fingerprints of up to 30 opening messages in request IDs.
Several versions of a chat can begin alike and continue differently.
QuoteMem remembers each saved continuation even when it skips shared
turns. At least two messages must match, and the rest of the opening
in both copies must agree. If both ends match, the longer match counts.
Choosing an order keeps the same session when the opening matches,
including when you forget the conversation while the import waits.
Identical openings can still look like one chat. Use separate datasets
to keep them apart.

Undated chats are included when you
import the whole file and excluded by date filters. **Original text** says when they were
added instead of a day of the chat. Use a separate dataset if combining
them with dated chats could change which facts count as current, especially after a rebuild.

## Letters

QuoteMem recognizes UTF-8, UTF-16 and UTF-32. For another encoding, it can
show a sample in up to three encodings. Choose the line you can read in the
console, or use that encoding on the command line.

```bash
quotemem import old.json --dry-run --encoding gb18030
```

Some programs save `José` as `JosÃ©`. QuoteMem can correct this if it
finds the same error consistently across the files.

## Limits

- Upload up to 1,000 files totaling at most 2 GiB. Leave at least 256 MiB free on disk.
- QuoteMem reads up to 1 GiB of uncompressed chat files. Each ZIP can hold at most
  10,000 entries. Nested ZIPs and links inside a ZIP are skipped.
- A very long JSON string, such as an encoded picture, can be skipped and counted.
  The message can still be imported if its text remains.
- The preview counts files that use a different chat format. Import them separately.
- A CSV row can contain up to 16,777,216 characters, including line endings.
- QuoteMem samples the start of each file to recognize its structure.
  Put representative messages near the beginning. QuoteMem checks for
  alternate text fields throughout the visible messages.
- For a large file, allow extra time for the preview. For example,
  `--timeout-seconds 1800` gives each request 30 minutes instead of the default 10.
- Two programs can use the same conversation IDs. In one dataset their chats
  can appear as one and namesakes can count as one person. The preview
  counts chats that would join stored chats by ID alone, even when every
  message is later. It checks each file separately. These chats may be
  continuations. Give each program its own dataset.
- The preview warns above 5,000 Adds, the largest import tested. One Add holds up to
  three AI chat turns or up to 30 human messages in chats between people. Choose a
  shorter date range for a smaller import.
