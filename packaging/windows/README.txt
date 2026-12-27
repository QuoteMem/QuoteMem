QuoteMem for Windows
====================

简体中文说明 https://github.com/QuoteMem/QuoteMem/blob/main/docs/desktop.md#中文说明

QuoteMem lets AI apps such as WorkBuddy, Claude Desktop and Cursor remember what you told
them. Everything it needs is in this folder: no Python or Node to install.

If you already use QuoteMem, read Upgrade below before opening the new app.

1. Unzip first: right-click the download > Extract All. Do not run it from inside the zip.
   Pick a short path, such as Documents or D:\QuoteMem.
2. Double-click QuoteMem.exe in the QuoteMem folder.
   If Windows says "Windows protected your PC", first check that you trust the download.
   Only then choose More info > Run anyway.
   If Smart App Control is on (Windows 11), unsigned programs cannot run, and neither can
   QuoteMem for now.
3. The first time, choose a preset and enter your model key. Tick the apps to connect,
   choose whether QuoteMem starts when you sign in, then click Save and start.
4. WorkBuddy: open Settings > MCP, click Trust next to quotemem, and restart WorkBuddy.
   You can say "use quotemem to remember ..." or "search quotemem for ...".
5. Later, double-clicking QuoteMem.exe opens the QuoteMem console (see and delete memories).

To change the API key, connect an app you installed later, or turn sign-in start on or off:
double-click QuoteMem Settings.exe.

In the memory console
Open a person's card in Memory web to merge two cards for the same person or split a card
that mixes up two people. In Parallel City, use Free walk to walk or drive by touch. Tap
Jump or press Space to jump onto a car. Cars can push each other in a collision.

To move your data folder, quit the connected apps and stop the memory service. Move the
whole folder. Set QUOTEMEM_DATA_DIR in %USERPROFILE%\.quotemem\service.env to the new
absolute path before opening QuoteMem again. Use the same release before and after the move.
https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#move-a-data-folder

Upgrade
From 0.6.7 or earlier, start 0.6.9 with an empty data folder. Keep the old folder
untouched and open it with the release that made it. You can import conversations
from the original chat files. Review them first because earlier forget decisions
do not carry over.
https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#start-fresh
   1. Quit the connected apps. Right-click the QuoteMem icon in the taskbar and choose
      Stop memory service.
   2. In %USERPROFILE%\.quotemem\service.env, set QUOTEMEM_DATA_DIR to the full path of a
      new, empty folder outside the old one. Keep the old program in case you need it.
   3. Unzip the new version and double-click its QuoteMem.exe. Check the sign-in and
      connected app settings.
Both releases use the same service.env. Before switching releases, stop the service
and set QUOTEMEM_DATA_DIR to the matching folder.

To remove: double-click Uninstall QuoteMem.exe and click Yes (it stops the service and
removes the sign-in entry and the QuoteMem entries in your apps). Then delete the folder.
Or click "Uninstall QuoteMem…" at the bottom of QuoteMem Settings, which opens the same
program.
Your memories and settings stay in %USERPROFILE%\.quotemem and the data folder; removing
QuoteMem does not delete them.
If something goes wrong: open Settings in the QuoteMem console and click "Save a report
file". Read it, then attach it to an issue at https://github.com/QuoteMem/QuoteMem/issues
(an issue is public). It holds no memories, messages, names, keys or paths, and QuoteMem does
not send it by itself. When the console does not open, attach the newest file in
%USERPROFILE%\.local\share\quotemem\log whose name is a date, such as 2026-12-23.jsonl.
Do not send crash-....txt, launch.log or service.log: they can hold paths with your account
name.
