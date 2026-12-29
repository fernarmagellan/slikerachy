#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project=$(pwd -P)
fail() { printf 'packages: %s\n' "$*" >&2; exit 1; }
[[ $EUID != 0 ]] || fail 'package only as the unprivileged development user'
for tool in makepkg fakeroot flock; do command -v "$tool" >/dev/null || fail "missing $tool; no host installs performed"; done
for dir in out out/pkg out/work target target/release; do
  [[ ! -L $dir && ( ! -e $dir || -d $dir ) ]] || fail "unsafe directory $dir"
done
[[ -x target/release/myosd && -x target/release/myosctl && -x target/release/sky ]] || fail 'run make release first'
mkdir -p out/pkg out/work
exec 9>out/work/pkg.lock
flock -n 9 || fail 'another package build is active'
work=$(mktemp -d "$project/out/work/package.XXXXXXXX")
mkdir "$work"/{input,home,sources,built}
install -m 0644 packages/myos-runtime/PKGBUILD "$work/PKGBUILD"
for source in systemd/myosd.service systemd/myosd.sysusers.conf dbus/org.myos.conf \
  docs/api/org.myos.{System1,Memory1,Hardware1,CPU1,Drivers1,Storage1,Packages1,GPU1}.xml   packages/myos-runtime/NOTICE; do
  [[ -f $source && ! -L $source ]] || fail "missing or unsafe required input $source"
  install -m 0644 -- "$source" "$work/input/"
done
for binary in target/release/myosctl target/release/myosd target/release/sky; do
  [[ -f $binary && ! -L $binary ]] || fail "missing or unsafe binary $binary"
  install -m 0755 -- "$binary" "$work/input/"
done
if [[ -f dbus/org.myos.service && ! -L dbus/org.myos.service ]]; then
  install -m 0644 dbus/org.myos.service "$work/input/"
fi
find "$work/input" -type f -printf '%f\n' | sort | while IFS= read -r name; do
  (cd -- "$work/input"; sha256sum -- "$name")
done > "$work/staged-inputs.sha256"
(
  cd -- "$work"
  HOME="$work/home" XDG_CONFIG_HOME="$work/home" LC_ALL=C \
    PKGDEST="$work/built" SRCDEST="$work/sources" LOGDEST="$work" \
    BUILDDIR="$work" makepkg --config /etc/makepkg.conf --nocolor
)
shopt -s nullglob
files=("$work/built"/myos-runtime-*.pkg.tar.*)
[[ ${#files[@]} == 1 && -f ${files[0]} ]] || fail 'expected one packaged runtime'
name=${files[0]##*/}
install -m 0644 -- "${files[0]}" "out/pkg/$name"
install -m 0644 -- "$work/staged-inputs.sha256" "out/pkg/$name.inputs.sha256"
printf '%s\n' "$name" > "$work/package.name"
install -m 0644 "$work/package.name" out/pkg/package.name
printf 'Built %s/out/pkg/%s (staged only; not installed on host).\n' "$project" "$name"
