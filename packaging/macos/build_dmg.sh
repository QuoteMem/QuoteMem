#!/bin/sh
# Finish QuoteMem.app and pack it into a disk image. macOS only (codesign, hdiutil).
#
# Usage: sh packaging/macos/build_dmg.sh <QuoteMem.app> <out.dmg>
#
# <QuoteMem.app> is what `packaging/build_bundle.py build --platform macos-arm64` made; the
# QuoteMem Settings.app it made next to it goes into the image too. Steps:
#   1. Compile every module of the app's Python ahead of time, so that Python never writes into
#      the signed app (unchecked-hash .pyc files are used as they are).
#   2. Sign ad hoc: each Mach-O file that has no valid signature, then the app as a whole (the
#      seal covers every file). Ad hoc is not a Developer ID: Gatekeeper still asks the user to
#      allow the app once (packaging/macos/README.txt says how).
#   3. Make the disk image (QuoteMem.app, QuoteMem Settings.app, a link to /Applications,
#      README.txt), then check it:
#      mount it read-only, verify the app's signature there and start the app's Python, Node
#      and MCP server from the mounted copy.
set -eu

[ "$#" -eq 2 ] || { echo "usage: build_dmg.sh <QuoteMem.app> <out.dmg>" >&2; exit 2; }
app=$(cd "$1" && pwd -P)
out=$2
here=$(cd "$(dirname "$0")" && pwd -P)
res="$app/Contents/Resources"
settings="$(dirname "$app")/QuoteMem Settings.app"
python="$res/python/bin/python3"
say() { echo "build_dmg: $*"; }
tmp=${TMPDIR:-/tmp}

[ "$(uname -s)" = Darwin ] || { echo "build_dmg: needs macOS (codesign, hdiutil)" >&2; exit 2; }
[ -x "$python" ] && [ -x "$res/node/bin/node" ] && [ -f "$app/Contents/Info.plist" ] \
  && [ -x "$settings/Contents/MacOS/QuoteMem Settings" ] || {
  echo "build_dmg: $app is not a QuoteMem.app from build_bundle.py" >&2; exit 2; }

# 1. Bytecode. A module that does not compile could not be imported either; it is listed, and
# the app is still made (the smoke test below imports what the service needs).
lib=$(find "$res/python/lib" -maxdepth 1 -type d -name 'python3.*' | head -n 1)
say "compiling $lib"
"$python" -I -m compileall -q -j 0 --invalidation-mode unchecked-hash "$lib" \
  || say "warning: some modules did not compile (listed above)"

# 2. Signatures. Extended attributes (quarantine, Finder info) are not allowed in a signed app.
xattr -cr "$app"
signed=0
find "$app/Contents" -type f \( -perm -u+x -o -name '*.so' -o -name '*.dylib' \) > "$tmp/qm-macho.$$"
while IFS= read -r file; do
  case "$(file -b "$file")" in
    Mach-O*)
      if ! codesign --verify "$file" > /dev/null 2>&1; then
        codesign --force --sign - "$file"
        signed=$((signed + 1))
      fi ;;
  esac
done < "$tmp/qm-macho.$$"
rm -f "$tmp/qm-macho.$$"
say "signed $signed Mach-O files that had no valid signature"
codesign --force --sign - --identifier io.github.quotemem "$app"
codesign --verify --strict --verbose=2 "$app"
# QuoteMem Settings.app: its main program is a script, signed with the bundle.
xattr -cr "$settings"
codesign --force --sign - --identifier io.github.quotemem.settings "$settings"
codesign --verify --strict --verbose=2 "$settings"

# 3. The disk image.
stage=$(mktemp -d "$tmp/qm-dmg.XXXXXX")
chmod 755 "$stage"  # mktemp makes it 0700, and it becomes the root folder of the image
mount=$(mktemp -d "$tmp/qm-mnt.XXXXXX")
home=$(mktemp -d "$tmp/qm-home.XXXXXX")
cleanup() {
  hdiutil detach "$mount" -quiet > /dev/null 2>&1 || true
  rm -rf "$stage" "$home"
  rmdir "$mount" 2> /dev/null || true
}
trap cleanup EXIT
ditto "$app" "$stage/QuoteMem.app"
ditto "$settings" "$stage/QuoteMem Settings.app"
ln -s /Applications "$stage/Applications"
cp "$here/README.txt" "$stage/README.txt"
version=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$app/Contents/Info.plist")
rm -f "$out"
hdiutil create -volname "QuoteMem $version" -srcfolder "$stage" -fs HFS+ -format ULFO -ov "$out"
hdiutil verify "$out"

hdiutil attach "$out" -readonly -nobrowse -noautoopen -mountpoint "$mount" > /dev/null
copy="$mount/QuoteMem.app"
codesign --verify --strict --verbose=2 "$copy"
codesign --verify --strict --verbose=2 "$mount/QuoteMem Settings.app"
"$python" -I -B "$here/../build_bundle.py" audit-macos "$copy"
said=$(env -i HOME="$home" PATH=/usr/bin:/bin "$copy/Contents/Resources/python/bin/python3" -I -B -X utf8 \
  -c 'import quotemem, numpy, cryptography, sqlalchemy, pandas, uvicorn; print(quotemem.__version__)')
[ "$said" = "$version" ] || { echo "build_dmg: the app's Python said '$said', want $version" >&2; exit 1; }
cli="$copy/Contents/Resources/app/integrations/cli/quotemem.mjs"
said=$(env -i HOME="$home" PATH=/usr/bin:/bin "$copy/Contents/Resources/node/bin/node" "$cli" --version)
case "$said" in *"$version") ;; *) echo "build_dmg: the app's Node CLI said '$said'" >&2; exit 1 ;; esac
# The MCP server a desktop app starts (the entry `quotemem install workbuddy` writes): it must
# list its eight tools, quotemem_add among them, without a running service.
tools=$(printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"build-dmg","version":"1"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  | env -i HOME="$home" PATH=/usr/bin:/bin QUOTEMEM_AUTO=0 QUOTEMEM_AUTOSTART=0 \
    "$copy/Contents/Resources/node/bin/node" "$cli" mcp \
  | grep -o '"name":"quotemem_[a-z_]*"' | sort -u)
count=$(printf '%s\n' "$tools" | grep -c quotemem_ || true)
case "$tools" in *'"quotemem_add"'*) ;; *) count=0 ;; esac
[ "$count" -eq 8 ] || { echo "build_dmg: the MCP server listed: $tools" >&2; exit 1; }
say "the mounted app runs: Python and Node report $version; the MCP server lists 8 tools"
say "$out ($(du -h "$out" | cut -f 1))"
