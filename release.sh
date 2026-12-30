#!/usr/bin/env bash
set -euo pipefail

active=$(grep -v '^#' list.txt | grep . || true)
bad=0
while read -r name size hash; do
  [ -n "$name" ] || continue
  if [ ! -f "zips/$name" ]; then
    echo "::error::$name is active in list.txt but zips/$name wasn't pushed"; bad=1
  elif [ "$(stat -c %s "zips/$name") $(sha256sum "zips/$name" | cut -d' ' -f1)" != "$size $hash" ]; then
    echo "::error::zips/$name isn't the file list.txt describes, save the list again"; bad=1
  fi
done <<< "$active"
[ "$bad" = 0 ]

gh release view maps > /dev/null 2>&1 || gh release create maps --title Maps --notes "The active maps, see list.txt"
there=$(gh release view maps --json assets --jq '.assets[] | "\(.name) \(.digest)"')

while read -r name size hash; do
  [ -n "$name" ] || continue
  if grep -qxF "$name sha256:$hash" <<< "$there"; then echo "same $name"; continue; fi
  gh release upload maps "zips/$name" --clobber
  echo "uploaded $name"
done <<< "$active"

gh release upload maps list.txt --clobber
echo "uploaded list.txt"

while read -r name _; do
  [ -n "$name" ] && [ "$name" != list.txt ] || continue
  if ! cut -d' ' -f1 <<< "$active" | grep -qxF "$name"; then
    gh release delete-asset maps "$name" --yes
    echo "removed $name"
  fi
done <<< "$there"
