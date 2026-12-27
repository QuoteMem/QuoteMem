QuoteMem for Mac (Apple silicon: M1 or later)
=============================================

简体中文说明 https://github.com/QuoteMem/QuoteMem/blob/main/docs/desktop.md#中文说明

QuoteMem gives WorkBuddy, Claude Desktop, Cursor and other apps a long-term memory. It
carries everything it needs: no Python, Node or Terminal.

If you already use QuoteMem, read Upgrade below before opening the new app.

Install
1. Drag QuoteMem and QuoteMem Settings to the Applications folder.
2. Open QuoteMem from Applications.
   Both apps are signed ad hoc and lack Apple notarization. If macOS cannot verify the
   developer on first opening, click Done or Cancel. Only if you trust the download, open
   System Settings > Privacy & Security, scroll down to QuoteMem and click Open Anyway.
   Authenticate if asked and click Open.
3. The setup page opens in your browser: enter your model key, tick the apps to connect,
   choose whether QuoteMem starts when you sign in, and click Save and start.
4. WorkBuddy: open WorkBuddy's MCP settings, click Trust next to quotemem, and restart
   WorkBuddy. Claude Desktop: quit it fully and open it again.

Use
- The memory service shows an icon in the menu bar. Opening QuoteMem again opens the memory
  console.
- To change the key or the models, connect an app installed later, or turn the start at
  sign-in on or off: open QuoteMem Settings. The first time, macOS asks about it too. Follow
  step 2 again to click Open Anyway separately for QuoteMem Settings.
- Each run is logged in ~/.quotemem/launch.log.


In the memory console
Open a person's card in Memory web to merge two cards for the same person or split a card
that mixes up two people. In Parallel City, use Free walk to walk or drive by touch. Tap
Jump or press Space to jump onto a car. Cars can push each other in a collision.

To move your data folder, quit the connected apps and stop the memory service. Move the
whole folder. Set QUOTEMEM_DATA_DIR in ~/.quotemem/service.env to the new absolute
path before opening QuoteMem again. Use the same release before and after the move.
https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#move-a-data-folder

Upgrade
From 0.6.7 or earlier, start 0.6.9 with an empty data folder. Keep the old folder
untouched and open it with the release that made it. You can import conversations
from the original chat files. Review them first because earlier forget decisions
do not carry over.
https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#start-fresh
1. Quit the connected apps. Control-click the QuoteMem icon in the menu bar and choose
   Stop memory service.
2. In ~/.quotemem/service.env, set QUOTEMEM_DATA_DIR to the full path of a new,
   empty folder outside the old one. Keep the old download in case you need it.
3. Replace QuoteMem and QuoteMem Settings in Applications with the new ones, then open
   QuoteMem.
Both releases use the same service.env. Before switching releases, stop the service
and set QUOTEMEM_DATA_DIR to the matching folder.

Uninstall
1. Open QuoteMem Settings, click "Uninstall QuoteMem…" at the bottom of the page, then click
   Uninstall. QuoteMem turns off the start at sign-in, takes itself out of the connected apps,
   stops the memory service, and moves QuoteMem and QuoteMem Settings to the Trash. Your
   memories and settings stay in ~/.quotemem and the data folder.
   If an app could not be moved to the Trash, Finder shows it: drag it to the Trash.
2. If QuoteMem Settings does not open: open Terminal, paste this line and press Return. It
   does the same:
   open -n -b io.github.quotemem --args --remove
   If it asks you to move QuoteMem to the Applications folder first, eject the QuoteMem disk
   image and run the line again, or run
   "<folder>/QuoteMem.app/Contents/MacOS/QuoteMem" --remove
   with <folder> the folder QuoteMem is in.
