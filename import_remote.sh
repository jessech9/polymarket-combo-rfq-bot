#!/usr/bin/env bash
# Merge a recording from the server recorder (rfqbot/remote.py) into data/raw and force affected hours to re-normalize.
#   ./import_remote.sh ~/Downloads/rfq-data.zip
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
unzip -q "$1" -d "$tmp"
src=$(find "$tmp" -type d -name raw | head -1)
n=0
for f in "$src"/*; do
  b=$(basename "$f")
  if [ "$b" = "connections-remote.jsonl" ]; then cat "$f" >> data/raw/connections-remote.jsonl; continue; fi
  cp -n "$f" data/raw/ && n=$((n+1))
  stem=$(echo "$b" | sed -E 's/^(md-|markets-)?([0-9]{8}(-[0-9]{2})?)\..*/\2/')
  # an hour that was already normalized from laptop data only must be rebuilt with the server data merged in
  case "$b" in
    md-*) rm -f "data/norm/md/$stem.parquet" ;;
    markets-*) ;;
    *) for t in requests trades unmet errors counts; do rm -f "data/norm/$t/$stem.parquet"; done ;;
  esac
done
rm -rf "$tmp"
echo "copied $n files into data/raw; run ./run_all.sh next"
