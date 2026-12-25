#!/bin/sh
# QuoteMem.app/Contents/MacOS/QuoteMem: what opening QuoteMem.app runs.
#
# The app carries its own Python (Resources/python) and Node (Resources/node), and the release's
# npm package unpacked (Resources/app). Everything here runs the package's own command line,
# `quotemem.mjs`, with the app's Node; that program finds the app's Python by itself, and finds
# this launcher through QUOTEMEM_LAUNCHER (for the start at sign-in it sets up).
#
#   QuoteMem               (opening the app) start the memory service, then open the console;
#                          before QuoteMem is set up, open the setup page instead (the page
#                          saves the settings, connects the apps, sets the start at sign-in,
#                          starts the service and opens the console)
#   QuoteMem --setup       open the setup page again (QuoteMem Settings.app runs this): change
#                          the key or the models, connect an app installed later, turn the
#                          start at sign-in on or off
#   QuoteMem --autostart   (at sign-in, from the LaunchAgent `quotemem autostart on` writes)
#                          start the service; before setup, open the setup page
#   QuoteMem --remove      uninstall (`quotemem uninstall`, as the Uninstall button of QuoteMem
#                          Settings): take QuoteMem out of sign-in and the connected apps, stop
#                          the service and move QuoteMem and QuoteMem Settings to the Trash;
#                          memories and settings stay in ~/.quotemem and the data folder; a
#                          dialog shows the summary `quotemem uninstall --summary` prints
#
# The output of each run goes to ~/.quotemem/launch.log. Otherwise a dialog appears only when
# something the user asked for fails; it ends with the reason the command gave.
set -u

NOT_SET_UP=3
# `quotemem setup --ui` exits 4 when it could open no browser window (integrations/cli/setup-ui.mjs).
NO_WINDOW=4
# `quotemem uninstall` exits 5 when QuoteMem was removed but an app could not be moved to the
# Trash (integrations/cli/desktop.mjs APPS_LEFT); Finder then shows it.
APPS_LEFT=5

here=$(cd "$(dirname "$0")" && pwd -P) || exit 1
contents=$(dirname "$here")
app=$(dirname "$contents")
resources="$contents/Resources"
node="$resources/node/bin/node"
cli="$resources/app/integrations/cli/quotemem.mjs"
QUOTEMEM_LAUNCHER="$here/$(basename "$0")"
export QUOTEMEM_LAUNCHER
logdir="${HOME:?}/.quotemem"
log="$logdir/launch.log"

mkdir -p "$logdir" && chmod 700 "$logdir" 2>/dev/null
# Keep the log small: past 256 KiB the old part moves to launch.log.1.
if [ -f "$log" ] && [ "$(wc -c < "$log")" -gt 262144 ]; then
  mv -f "$log" "$log.1"
fi
note() {
  printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$log"
}

# A dialog with one OK button; the text is in Chinese, then English.
dialog() {
  /usr/bin/osascript - "$1" <<'APPLESCRIPT' > /dev/null 2>&1
on run argv
  activate
  display dialog (item 1 of argv) with title "QuoteMem" buttons {"OK"} default button 1 with icon caution
end run
APPLESCRIPT
}

# What a command said of its failure: the last line it wrote into the log, which held $1 bytes
# before it, that begins with its name. Empty when it said nothing.
said=
listen() {
  said=$(tail -c "+$(($1 + 1))" "$log" | grep '^quotemem' | tail -n 1)
}

quotemem() {
  note "quotemem $*"
  before=$(wc -c < "$log")
  "$node" "$cli" "$@" >> "$log" 2>&1
  code=$?
  listen "$before"
  note "exit $code"
  return $code
}

failed() {
  dialog "QuoteMem 未能$1。详情见 ~/.quotemem/launch.log。

QuoteMem could not $2. See ~/.quotemem/launch.log.${said:+

$said}"
  exit 1
}

# An app opened where it was downloaded runs from a temporary read-only copy (App
# Translocation), and one opened inside the disk image disappears when it is ejected. The
# connected apps and the sign-in item would then name a path that is gone, so ask for the
# move first.
case "$app" in
  /Volumes/* | */AppTranslocation/*)
    note "not started: the app runs from $app"
    if [ "${1:-}" != --autostart ]; then
      dialog "请先把 QuoteMem 拖到“应用程序”文件夹，再从那里打开它。

Move QuoteMem to the Applications folder first, then open it from there."
    fi
    exit 1 ;;
esac

if [ ! -x "$node" ] || [ ! -f "$cli" ]; then
  note "the app is incomplete: $node or $cli is missing"
  failed "启动（应用不完整，请重新下载）" "start (the app is incomplete; download it again)"
fi

case "${1:-}" in
  "" | -psn_*) command=open ;;
  --setup | --autostart | --remove) command=$1 ;;
  *) note "unknown argument: $1"; exit 2 ;;
esac

# The setup page; a dialog when it could not be shown.
setup_page() {
  quotemem setup --ui
  code=$?
  if [ "$code" -eq "$NO_WINDOW" ]; then
    failed "打开浏览器窗口显示设置页面（请确认 Safari 可以打开）" \
      "open a browser window for the setup page (check that Safari opens)"
  elif [ "$code" -ne 0 ]; then
    failed "打开设置页面" "open the setup page"
  fi
}

case "$command" in
  open | --autostart)
    quotemem start
    code=$?
    if [ "$code" -eq "$NOT_SET_UP" ]; then
      setup_page
    elif [ "$code" -ne 0 ]; then
      # At sign-in nobody asked for anything: the log is enough.
      [ "$command" = --autostart ] && exit 1
      failed "启动记忆服务" "start the memory service"
    elif [ "$command" = open ]; then
      quotemem open || failed "打开控制台" "open the console"
    fi ;;
  --setup)
    setup_page ;;
  --remove)
    # The dialog shows the summary the uninstall prints (what was removed, what was kept for
    # another QuoteMem copy, which apps are in the Trash); the details go to the log.
    note "quotemem uninstall --summary"
    before=$(wc -c < "$log")
    summary=$("$node" "$cli" uninstall --summary 2>> "$log")
    code=$?
    listen "$before"
    note "exit $code"
    if [ -z "$summary" ]; then
      failed "完全卸载" "uninstall completely"
    elif [ "$code" -eq 0 ] || [ "$code" -eq "$APPS_LEFT" ]; then
      dialog "$summary"
    else
      dialog "$summary"
      exit 1
    fi ;;
esac
exit 0
