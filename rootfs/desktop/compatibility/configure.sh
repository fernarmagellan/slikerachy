#!/usr/bin/env bash
# Enable the desktop account's rootless container prerequisites in the staged guest.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
project=$(cd -- "$here/../../.." && pwd -P)
die() { printf 'app-compat: %s\n' "$*" >&2; exit 1; }
(( EUID == 0 && $# == 1 )) || die 'requires one staged guest under mapped root'
awk '$1==0 && $2>0 { good=1 } END { exit !good }' /proc/self/uid_map ||
  die 'refusing to run as real host root'
target=$(realpath -e -- "$1")
[[ $target == "$project/out/demo/uefi-image."*/root && -d $target/etc && ! -L $target/etc &&
   -d $target/usr/bin && ! -L $target/usr && ! -L $target/usr/bin ]] ||
  die 'expected a private image build tree'
[[ -f $target/etc/passwd && ! -L $target/etc/passwd ]] || die 'invalid guest passwd'
grep -q '^myos-user:[^:]*:[1-9][0-9]*:' "$target/etc/passwd" || die 'desktop user does not exist'
for executable in flatpak distrobox podman pasta fuse-overlayfs newuidmap newgidmap; do
  [[ -x $target/usr/bin/$executable ]] || die "signed guest packages did not provide $executable"
done
# useradd normally allocates these while creating myos-user: never duplicate
# mappings or reuse a range that already belongs to another account.
for file in subuid subgid; do
  [[ ! -L $target/etc/$file && ( ! -e $target/etc/$file || -f $target/etc/$file ) ]] ||
    die "unexpected guest $file"
done
python3 - "$target/etc" <<'PY'
import os
from pathlib import Path
import sys
import tempfile
import re

root = Path(sys.argv[1])
files = {}
intervals = []
for basename in ("subuid", "subgid"):
    file = root / basename
    text = file.read_text(encoding="ascii") if file.exists() else ""
    rows = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([^:\s]+):([0-9]+):([0-9]+)", line)
        if not match:
            raise SystemExit(f"invalid guest {basename} record")
        user, first, size = match.groups()
        first, size = int(first), int(size)
        if first < 1 or size < 1 or first + size > 2**32 - 1:
            raise SystemExit(f"invalid guest {basename} range")
        rows.append((first, first + size, user))
    rows.sort()
    if any(left[1] > right[0] for left, right in zip(rows, rows[1:])):
        raise SystemExit(f"overlapping guest {basename} assignments")
    mine = [row for row in rows if row[2] == "myos-user"]
    if mine and (len(mine) != 1 or mine[0][1] - mine[0][0] < 65536):
        raise SystemExit(f"unusable existing guest {basename} assignment")
    files[basename] = (text, bool(mine))
    intervals.extend((lo, hi) for lo, hi, _ in rows)

candidate = 100000
for lo, hi in sorted(intervals):
    if candidate + 65536 <= lo:
        break
    if candidate < hi:
        candidate = hi
if candidate + 65536 > 2**32 - 1:
    raise SystemExit("no available guest subordinate ID range")
for basename, (text, exists) in files.items():
    if not exists:
        fd, staging = tempfile.mkstemp(dir=root, prefix=f".{basename}.")
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(text)
            if text and not text.endswith("\n"):
                handle.write("\n")
            handle.write(f"myos-user:{candidate}:65536\n")
            os.fchmod(handle.fileno(), 0o644)
        os.replace(staging, root / basename)
PY
# No socket, daemon, registry or application is auto-started or auto-installed.
