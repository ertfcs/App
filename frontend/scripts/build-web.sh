#!/bin/sh
# Web build: the app plus every page already drawn, once per language.
#   dist/                 the app (scripts, images, fonts) and the Italian pages
#   dist/_pages/<lang>/   the same pages in en, es, fr, de
# The server (backend/site_hosting.py) sends each visitor the page in their language.
set -e
OUT=${1:-dist}
rm -rf "$OUT" "$OUT.tmp"
EXPO_PUBLIC_BACKEND_URL="" CI=1 STATIC_LANG=it npx expo export -p web --output-dir "$OUT"
for L in en es fr de; do
  EXPO_PUBLIC_BACKEND_URL="" CI=1 STATIC_LANG=$L npx expo export -p web --output-dir "$OUT.tmp"
  mkdir -p "$OUT/_pages/$L"
  (cd "$OUT.tmp" && find . -name '*.html' -exec cp --parents {} "../$(basename "$OUT")/_pages/$L/" \;)
  rm -rf "$OUT.tmp"
done
mkdir -p "$OUT/_pages/it"
(cd "$OUT" && find . -path ./_pages -prune -o -name '*.html' -print | while read f; do mkdir -p "_pages/it/$(dirname "$f")"; mv "$f" "_pages/it/$f"; done)
