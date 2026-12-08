#!/bin/sh
# Compile the hash-locked dependency files of the desktop bundles.
#
# Usage, from any directory: sh packaging/locks/compile.sh [platform ...]
# (platforms: windows-x64, macos-arm64; the default is both).
#
# <platform>.txt pins every dependency of pyproject.toml for one platform and CPython 3.12, at
# the versions CI tests (.github/ci/constraints.txt), with the SHA-256 of every file the index
# offers for that version. packaging/build_bundle.py installs a bundle from it with
# --require-hashes. Every dependency is a wheel except the ones in SOURCE_ONLY, which publish
# no wheel and are built from source at bundle time with the hash-pinned build tools of
# build-constraints.txt (also written here).
#
# Run this after a change to the dependencies or to constraints.txt, and commit the result with
# that change. It needs uv 0.11.21 and the package index (PyPI, or a mirror of it through
# UV_DEFAULT_INDEX: the hashes decide which files are accepted).
set -eu
cd "$(dirname "$0")/../.."
# Keep in step with SOURCE_ONLY in packaging/build_bundle.py.
SOURCE_ONLY=antlr4-python3-runtime
[ "$#" -gt 0 ] || set -- windows-x64 macos-arm64
for platform in "$@"; do
  case "$platform" in
    windows-x64) triple=x86_64-pc-windows-msvc ;;
    macos-arm64) triple=aarch64-apple-darwin ;;
    *) echo "compile.sh: unknown platform $platform (windows-x64, macos-arm64)" >&2; exit 2 ;;
  esac
  uv pip compile --no-config --quiet pyproject.toml \
    --constraints .github/ci/constraints.txt \
    --python-platform "$triple" --python-version 3.12 \
    --only-binary :all: --no-binary "$SOURCE_ONLY" --generate-hashes \
    --custom-compile-command "sh packaging/locks/compile.sh $platform" \
    --output-file "packaging/locks/$platform.txt"
  echo "compile.sh: packaging/locks/$platform.txt"
done
# The build tools of the source-only dependencies: setuptools, the PEP 517 default.
echo 'setuptools' | uv pip compile --no-config --quiet - \
  --universal --python-version 3.12 --only-binary :all: --generate-hashes \
  --custom-compile-command "sh packaging/locks/compile.sh" \
  --output-file packaging/locks/build-constraints.txt
echo "compile.sh: packaging/locks/build-constraints.txt"
