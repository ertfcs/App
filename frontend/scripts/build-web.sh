#!/bin/sh
# Web build: the app plus every page already drawn, for each screen size and language.
#   dist/                                      the app (scripts, images, fonts)
#   dist/_pages/<phone|tablet|desktop>/<lang>/ the pages drawn for a phone, tablet or computer screen,
#                                              in it, en, es, fr, de
# The server (backend/site_hosting.py) sends each visitor the pages for their screen and language.
#
# Each page set comes from its own export, and two exports of the same code do not always name
# their script files the same. So the files of every export are kept (same name = same content),
# and the build stops if any page asks for a file that is not there.
set -e
OUT=${1:-dist}
OUT=$(mkdir -p "$OUT" && cd "$OUT" && pwd)
TMP="$OUT.tmp"
rm -rf "$OUT" "$TMP"
mkdir -p "$OUT"
for S in phone tablet desktop; do
  for L in it en es fr de; do
    EXPO_PUBLIC_BACKEND_URL="" CI=1 STATIC_SCREEN=$S STATIC_LANG=$L npx expo export -p web --output-dir "$TMP"
    mkdir -p "$OUT/_pages/$S/$L"
    (cd "$TMP" && find . -name '*.html' -print | while read f; do
      mkdir -p "$OUT/_pages/$S/$L/$(dirname "$f")"; mv "$f" "$OUT/_pages/$S/$L/$f"; done)
    cp -Rn "$TMP"/. "$OUT"/
    rm -rf "$TMP"
  done
done
find "$OUT" -type d -empty -delete

# Every script, style and file a page asks for must exist.
missing=$(find "$OUT/_pages" -name '*.html' -exec grep -oh '"/\(_expo\|assets\)/[^"?]*' {} + | sort -u | cut -c2- |
  while read f; do [ -f "$OUT$f" ] || echo "$f"; done)
if [ -n "$missing" ]; then
  echo "Build error: pages ask for files that are not in the build:" >&2
  echo "$missing" >&2
  exit 1
fi
echo "Web build ok: $(find "$OUT/_pages" -name '*.html' | wc -l) pages, all their files present."
