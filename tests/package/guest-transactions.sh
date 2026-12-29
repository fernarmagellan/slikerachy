#!/usr/bin/env bash
# Run only in the explicitly marked disposable Core OS QEMU test guest.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin LC_ALL=C
unset GNUPGHOME
die() { printf 'guest-package-test: %s\n' "$*" >&2; exit 1; }
(( EUID == 0 )) || die 'guest root required'
grep -Eq '^ID=(myos|"myos")$' /etc/os-release || die 'not a Core OS guest'
read -r cmdline </proc/cmdline
[[ " $cmdline " == *' myos.package-test=1 '* ]] || die 'disposable package-test boot marker absent'
case $(systemd-detect-virt --vm) in qemu|kvm) ;; *) die 'not a QEMU/KVM guest';; esac
[[ $# == 2 ]] || die 'expected FIXTURE_DIRECTORY and independently recorded FINGERPRINT'
[[ $2 =~ ^[0-9A-F]{40}$ ]] || die 'invalid expected signing fingerprint'
fixture=$(realpath -e -- "$1")
[[ -d $fixture && $fixture =~ ^/[[:alnum:]_./-]+$ ]] || die 'invalid fixture path'
for exe in pacman pacman-key gpg awk cmp; do command -v "$exe" >/dev/null || die "missing guest $exe"; done
state=$(mktemp -d /run/myos-package-test.XXXXXXXX)
cleanup() {
  gpgconf --homedir "$state/keys" --kill gpg-agent >/dev/null 2>&1 || true
  rm -rf --one-file-system -- "$state"
}
trap cleanup EXIT
mkdir -p -- "$state"/{keys,root,db,cache,hooks}
fingerprint=$(gpg --batch --homedir "$state/keys" --with-colons --show-keys -- "$fixture/public.asc" |
  awk -F: '$1=="pub" { ++n; want=1 } $1=="fpr" && want { print $10; want=0 } END { if(n!=1) exit 1 }')
[[ $fingerprint == "$2" ]] || die 'test repository key fingerprint mismatch'
pacman-key --gpgdir "$state/keys" --init
pacman-key --gpgdir "$state/keys" --add "$fixture/public.asc"
pacman-key --gpgdir "$state/keys" --lsign-key "$fingerprint"
p() { pacman --config "$state/pacman.conf" --root "$state/root" --dbpath "$state/db" \
  --cachedir "$state/cache" --hookdir "$state/hooks" --gpgdir "$state/keys" \
  --logfile "$state/pacman.log" --noconfirm "$@"; }
configure() {
  cat >"$state/pacman.conf" <<CONFIG
[options]
Architecture = auto
SigLevel = Required TrustedOnly
LocalFileSigLevel = Required TrustedOnly
[fixture]
Server = file://$fixture/$1
CONFIG
}
expect_rejection() {
  if p "$@" >"$state/rejection.log" 2>&1; then die 'bad signature accepted'; fi
  cat "$state/rejection.log"
  grep -Eiq 'signature' "$state/rejection.log" || die 'failure did not report a signature problem'
  [[ ! -e "$state/root/usr/share/myos-test/version" ]] || die 'bad content installed'
}
configure invalid-db
expect_rejection -Sy
configure invalid-package
p -Syy
expect_rejection -S myos-test-payload
# Pacman can retain a corrupted artifact on noninteractive failure; do not
# allow it to affect the positive controls below.
find "$state/cache" -maxdepth 1 -type f -delete
configure v1
p -Syy
p -Sp myos-test-payload
[[ ! -e "$state/root/usr/share/myos-test/version" ]] || die 'preview changed root'
p -S myos-test-payload
printf '1.0-1\n' | cmp - "$state/root/usr/share/myos-test/version"
p -Q myos-test-payload
configure v2
p -Syyu
printf '2.0-1\n' | cmp - "$state/root/usr/share/myos-test/version"
p -Q myos-test-payload
p -R myos-test-payload
[[ ! -e "$state/root/usr/share/myos-test/version" ]] || die 'payload still installed after removal'
if p -Q myos-test-payload; then die 'package still in installed database'; fi
printf 'PASS myos-package-test signature-rejection preview install upgrade remove\n'
