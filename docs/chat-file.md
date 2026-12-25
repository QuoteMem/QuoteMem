# A chat file of your own

QuoteMem takes chats with people or an AI saved as JSON, JSON Lines, CSV, or a ZIP of
such files. It finds the messages by the structure of the file, and it asks no model for that.

There are two ways, and both read and ask the same: **Import chats** on the console's Memories
page ([In the console](#in-the-console)), and the command `quotemem import`.

The exports of **ChatGPT** and **Claude** are known by name: choose the ZIP, or its files named
`conversations`. What is known of them comes from what other people published, and it was tried only
on examples that they published, so look at the preview. Messages that ChatGPT hides and calls to a
tool are left out, and the marks of its citations are not taken for words. If such a program changes
its export, the file is read by its structure, like any other.

```bash
quotemem import chats.json --dry-run                  # only shows what is understood
quotemem import chats.json                            # shows it, asks, and imports
quotemem import export.zip --dataset Work             # into the dataset Work
quotemem import part-1.json part-2.json               # several files are read as one chat
quotemem import ./codex                               # a file whose name is a word of the command
```

With `--dry-run` the files are read without the service, and nothing is sent or stored. Secrets,
email addresses and phone numbers are masked in what is shown.

## In the console

Open the console (`quotemem open`) and press **Import chats** on the **Memories** page, next to
**Add memory**. Under **From a file** choose the files, or drop them there. They go only to the
service on this computer.

1. The page says what it found and shows the first messages. If a field is wrong, open **Not
   right? Change the fields**; the files are read again at once.
2. Say who every speaker is: you, an AI, another person, or left out.
3. Choose where the chats go, which part of them, and whether the agent's replies are saved too.
   In the list you can leave out single conversations; they stay out whichever part you choose.
4. The preview shows the numbers and the cost. After every change it has to be updated.
5. **Import** starts it. You can close the page; the service goes on. At the end one button opens
   the dataset.

If you close the page before you confirm, the preview waits there for 30 minutes.

## What it shows

- how many conversations and messages there are, and from when to when;
- which field is the text, the speaker, the time and the id;
- every speaker with the number of messages and an example;
- the first three messages;
- what is left out, counted: earlier versions of a message, messages that the program hides, calls
  to a tool, forwarded messages of Telegram, messages without words, lines that are no JSON;
- what is **not certain**. The file does not always say it, for example which of two fields is
  the speaker, or which speaker is you. The question is shown, and what you see is read with the
  first possibility. It also asks when messages stand outside the list it reads, when a file seems
  to tell the same talk twice, and when it may hold edits of messages as messages of their own.

In a Telegram chat the preview counts service messages and attachments even when no
message contains words to import.

## Import it

The service on this computer reads the file. Nothing goes to a model before you answer `y`.

1. **What is not certain is asked.** Without a terminal, or with `--yes`, the command ends with
   the question and the options that answer it.
2. **The preview** says how many conversations and messages would come in, what is left out and
   why, and what the import may take.
3. **You confirm.** The import then runs in the service like
   [any other](service.md#import-past-conversations): `quotemem import status` shows it, and you
   can pause, resume or cancel it.

| Option | What it answers |
|---|---|
| `--me NAME`, `--ai NAME`, `--person NAME`, `--leave-out NAME` | who a speaker is; every speaker needs an answer |
| `--text FIELD`, `--speaker FIELD`, `--time FIELD`, `--messages FIELD`, `--conversation FIELD`, `--answer FIELD` | which field is read; `none` for a field the file does not have |
| `--date-order day`, `month` or `year` | what stands first in dates of digits |
| `--order newest` | the file begins with the newest message |
| `--range 90d` or `all`, `--since`, `--until` | which messages; without them the last 30 days, counted back from the newest message in the file |

Which fields are read and who the speakers are is kept for the next file of the same form into the
same place. What stands first in a date, and whether the newest message comes first, is looked for
in each file and asked again when that file leaves it open. Check the dates in the preview: messages
that came in with wrong ones do not get the right ones from a second import. Take the dataset out
and import again.

**Where it goes.** Into a [dataset](service.md#datasets) of its own, named after the program or the
file, or into the one you name with `--dataset`. You can take a dataset out again as a whole.
For a dated AI chat, `--into-my-memory` puts it in your own memory or that of `--user NAME`.
There you can forget single memories and conversations.

**Chats between people** go only into a dataset. Choose `--person NAME` for each other person.
If you are absent, mark everyone else without naming yourself. The model provider receives
their words too. AI replies in a group are left out. Asking a friend to forget something does
not ask QuoteMem to forget it.

**Two people with one name** are shown with a mark, for example `Alex (fvbmnp)` and
`Alex (qgcrjs)`. Look at the examples to see who is who, and use the name with its mark. The
mark stays the same in every file of the program. It comes from the person's ID, or from their
first message when the file has no ID that can be shown. A file with only one of them shows
`Alex` alone and takes the name with the mark too, so check there who it is.

**Everybody stays one person** in every part of a chat that you import later. He is known by
his ID and name in the file, and under a new name by those of his messages that the dataset
holds. The chat itself is known by its ID. Without one, or in your own file with only one or two
chats, a part without the beginning counts as another chat. Its people are the same if one of its
messages is there already, and others if none is.

For **Telegram**, choose the JSON export of one chat or the whole account. QuoteMem uses
sender IDs to distinguish people, shows their names, and marks the account owner when the
file identifies them. The chats that you left are read too. Forwarded messages are left out
and counted, because somebody else wrote them.

**AI chats** keep what you said and the answer after it. The words of an AI alone
make no memory. A message is cut at 12,000 characters.

**Never twice.** Import a later file of the same chats from the same program at any time: only new
messages come in. A message is recognised by its id, else by its time, and by its words. It is
recognised after a speaker's name changed, when the beginning of the chat is gone, and after you
forgot it. It is taken for a new one, and comes in again,

- when its words were edited;
- when the ids, or the way the times are written, are not those of the first import: in a file of
  another program that holds the same chat, or in your own file that you wrote in another form;
- when you choose other fields for the text, the time or the ids. The preview warns of this;
- when the messages have neither ids nor times of their own and the beginning of the chat is gone.
  Then the first two messages of the rest are not recognised.

**While it waits.** The file and what will be sent lie encrypted in the service's data folder, in
`console/chats`. The file is removed when you confirm, after 30 minutes without use, and at a
restart. What will be sent is removed when the import ends. If you change the privacy setting
meanwhile, start again with the file.

## CSV tables

Begin with a row of distinct column names, for example `Conversation,Time,Author,Message`.
Separate fields with commas, semicolons or tabs. Quote a field containing a separator or a
line break and double any quotation marks inside it. Each row is read as a message, with
the same questions as for JSON. For a GBK export use `--encoding gbk`.

If the first row is a message already, the columns are called `column1`, `column2` and so on.
The first row counts as a message when it has a date or a number in a column of dates or
numbers, or when one of its fields stands again further down in its column. Compare the number
of messages in the preview with your table.

A text file with commas that is no table, such as a README beside the chat, is counted as a
file without a chat.

## The simplest file

If you write the file yourself, this form needs no question:

```json
[{"role": "user", "content": "I moved to Lisbon.", "time": "2026-05-02T19:04:11+02:00"},
 {"role": "assistant", "content": "Lovely!", "time": "2026-05-02T19:04:15+02:00"}]
```

- `user` is you and `assistant` is an AI. `system` and `tool` are left out.
- The same with one message a line (JSON Lines) is read too.
- A file needs a conversation of two messages or more. Beside it, one message is enough.
- The names of the fields are free. The form decides.

Several conversations stand in one list:

```json
[{"id": "c1", "title": "Trip", "messages": [
   {"id": "m1", "role": "user", "content": "I moved to Lisbon.", "time": "2026-05-02T19:04:11Z"},
   {"id": "m2", "role": "assistant", "content": "Lovely!", "time": "2026-05-02T19:04:15Z"}]}]
```

Give each conversation and each message an `id` if you can. In a chat between people, write their
names instead of the roles. Names are taken for speakers when they come again: the file needs four
messages or more, and two or more for each name on average. For a shorter one, a table too, say
which field holds the names: `quotemem import chat.json --speaker role`.

## Times

These are read as a time:

- `2026-05-02T19:04:11+02:00` and shorter forms of ISO 8601, down to the day;
- seconds, milliseconds or microseconds since 1970;
- dates as in a mail: `Sat, 02 May 2026 19:04:11 +0200`;
- dates of digits: `02.05.2026 19:04`, `5/2/2026, 7:04 PM`, `26-05-02 19:04`. Whether the day, the
  month or the year stands first is decided by the file if a number is too high for the others or
  only one order fits the messages. Otherwise it is a question;
- lists of numbers: `[2026, 5, 2, 19, 4, 11]`;
- a date in one field and the time of day in another.

A time without a time zone is read as this computer's. Other forms, such as names of months or days
counted since 1900, are shown as not understood, and no time is read from them. So is a time of
day in other signs, such as `9.13 PM` or `Mar 04, 9 PM`, when nothing else says the time. Numbers
such as `21.13` may be something else: they are shown when they move on with the messages three
times or more, or when at least eight different minutes stand in them and one hour is past 12. For
a message without a time QuoteMem uses the previous time, or the first known time for messages at
the beginning. If none is known, it uses the time of the conversation when available.

**Conversations without dates** can go only into a dataset. By default they stay undated.
You can supply a day with `--day 2025-03-14` if you know it. This applies only to
conversations without a time. In the console choose **Everything** to include undated
messages. File order breaks ties. Undated chats are included when you
import the whole file and excluded by date filters. **Original text** says when they were
added instead of a day of the chat. Use a separate dataset if combining
them with dated chats could change which facts count as current, especially after a rebuild.

## Letters

UTF-8, UTF-16 and UTF-32 are recognised. For another encoding you see some words of the file in up
to three encodings. In the console press the line you can read; run the command again with it:

```bash
quotemem import old.json --dry-run --encoding gb18030
```

Some programs save `José` as `JosÃ©`. This is mended if it makes sense of all such words in the
files.

## Limits

- 2 GB for all files of one import, and 1,000 files.
- 1 GiB of chat files at a time, and 10,000 files in a ZIP. ZIPs inside a ZIP and links are not opened.
- A single JSON text over 16 million characters, such as a picture written as letters, is left out and
  counted. Its message stays.
- The files of one upload that hold another kind of chat are counted. Look at them separately.
- A row of a CSV table has at most 16 million characters.
- The structure is found in the first 32 million characters.
- The preview takes about a second for each megabyte, and a third longer when the dataset has chats
  already. Give a file of more than 400 MB more time: `--timeout-seconds 1800`.
- Two programs that both number their chats 1, 2, 3 are kept apart by their words and times, but
  the conversations with one number are shown as one, and people of one name in them count as one
  person. The preview tells you when chats there have the IDs of some in the file and none of their
  messages. It does not when a file of the same form was imported before and all these chats begin
  after those there, for they may be what was said since. Give each program a dataset of its own.
- An import of more than 5,000 Adds (15,000 of your messages) is larger than any we tested. The
  preview says so. Dates make it smaller.
