#!/bin/sh
# QuoteMem Settings.app/Contents/MacOS/QuoteMem Settings: open QuoteMem's setup page again, to
# change the key or the models, connect an app installed later, or turn the start at sign-in on
# or off. It runs QuoteMem.app's own launcher with --setup: the QuoteMem.app in the same folder
# as this app, else the one in /Applications or ~/Applications. A copy inside the disk image or
# a translocated one is never used (it goes away).
set -u

here=$(cd "$(dirname "$0")" && pwd -P) || exit 1
folder=$(dirname "$(dirname "$(dirname "$here")")")
# A renamed copy still owns the runtime recorded by its last launch.
recorded=
runtime="${HOME:-/nonexistent}/.quotemem/runtime.json"
if [ -f "$runtime" ] && [ ! -L "$runtime" ]; then
  node=$(/usr/bin/plutil -extract node raw -o - "$runtime" 2>/dev/null) || node=
  candidate=${node%/Contents/Resources/node/bin/node}
  if [ "$candidate" != "$node" ] && [ "$(dirname "$candidate")" = "$folder" ] &&
      [ ! -L "$candidate" ] &&
      [ "$(/usr/bin/plutil -extract CFBundleIdentifier raw -o - \
           "$candidate/Contents/Info.plist" 2>/dev/null)" = io.github.quotemem ]; then
    recorded=$candidate
  fi
fi
for app in "$recorded" "$folder/QuoteMem.app" /Applications/QuoteMem.app \
    "${HOME:-/nonexistent}/Applications/QuoteMem.app"; do
  [ -n "$app" ] || continue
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
