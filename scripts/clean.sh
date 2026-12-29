#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project=$(pwd -P)
[[ -f Makefile && -f scripts/clean.sh && $project != / && $project != "${HOME:-}" ]] || {
  printf '%s\n' 'clean: unsafe project path' >&2; exit 1;
}
python3 -B - "$project" <<'PY'
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
targets = (root / "out", root / "target")
for target in targets:
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise SystemExit(f"clean: refusing unsafe target {target}")
# Cleaning build output is not permission to delete a provisioned user's
# guest disk or persisted apps/downloads.
demo = root / "out" / "demo"
saved = demo / "desktop-state"
if demo.is_symlink() or saved.is_symlink():
    raise SystemExit("clean: refusing an unsafe desktop state path")
if demo.is_dir():
    for slot in demo.iterdir():
        if slot.is_symlink() or not slot.is_dir() or not re.fullmatch(r"desktop(-[a-z0-9][a-z0-9-]{0,31})?", slot.name):
            continue
        marker = slot / ".personal-provisioned"
        if marker.exists() or marker.is_symlink():
            raise SystemExit(f"clean: refusing to delete personal desktop {slot.name}; back it up or move it separately")
if saved.is_dir():
    for slot in saved.iterdir():
        if slot.is_symlink() or (slot.is_dir() and any(slot.iterdir())):
            raise SystemExit("clean: refusing to delete saved guest data; back it up or move it separately")
with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
    for line in mounts:
        mount = line.split(" ", 5)[4]
        mount = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), mount))
        if any(target == mount or target in mount.parents for target in targets):
            raise SystemExit(f"clean: unmount the project guest artifact first: {mount}")
PY
for dir in "$project/out" "$project/target"; do
  [[ -d $dir ]] || continue
  rm -rf --one-file-system -- "$dir"
done
