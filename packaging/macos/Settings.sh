#!/bin/sh
# QuoteMem Settings.app/Contents/MacOS/QuoteMem Settings: open QuoteMem's setup page again, to
# change the key or the models, connect an app installed later, or turn the start at sign-in on
# or off. It runs QuoteMem.app's own launcher with --setup: the QuoteMem.app in the same folder
# as this app, else the one in /Applications or ~/Applications. A copy inside the disk image or
# a translocated one is never used (it goes away).
set -u

here=$(cd "$(dirname "$0")" && pwd -P) || exit 1
folder=$(dirname "$(dirname "$(dirname "$here")")")
for app in "$folder/QuoteMem.app" /Applications/QuoteMem.app "${HOME:-/nonexistent}/Applications/QuoteMem.app"; do
  case "$app" in
    /Volumes/* | */AppTranslocation/*) continue ;;
  esac
  if [ -x "$app/Contents/MacOS/QuoteMem" ]; then
    exec "$app/Contents/MacOS/QuoteMem" --setup
  fi
done

/usr/bin/osascript - "请先把 QuoteMem 拖到“应用程序”文件夹，并打开一次。

Move QuoteMem to the Applications folder and open it once first." <<'APPLESCRIPT' > /dev/null 2>&1
on run argv
  activate
  display dialog (item 1 of argv) with title "QuoteMem" buttons {"OK"} default button 1 with icon caution
end run
APPLESCRIPT
exit 1
