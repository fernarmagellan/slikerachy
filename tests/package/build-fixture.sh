#!/usr/bin/env bash
# Build unsigned payload bytes, sign packages and repo DBs with an ephemeral
# test key, and retain explicit negative fixtures. Never runs host pacman.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
project=$(pwd -P)
die() { printf 'package-fixture: %s\n' "$*" >&2; exit 1; }
(( EUID != 0 )) || die 'run as the unprivileged project user'
for exe in bsdtar zstd gpg gpgconf repo-add awk install; do
  command -v "$exe" >/dev/null || die "missing $exe"
done
for path in out out/package-test; do
  [[ ! -L $path && ( ! -e $path || -d $path ) ]] || die "unsafe directory: $path"
done
mkdir -p out/package-test
fixture=$(mktemp -d -- "$project/out/package-test/signed.XXXXXXXX")
GNUPGHOME=$(mktemp -d -- "$project/out/package-test/key.XXXXXXXX")
export GNUPGHOME
cleanup() {
  gpgconf --homedir "$GNUPGHOME" --kill gpg-agent >/dev/null 2>&1 || true
  rm -rf --one-file-system -- "$GNUPGHOME"
}
trap cleanup EXIT
identity='Core OS disposable transaction test <fixture@myos.invalid>'
gpg --batch --pinentry-mode loopback --passphrase '' --quick-generate-key "$identity" ed25519 sign 7d
fingerprint=$(gpg --batch --with-colons --list-secret-keys "$identity" | awk -F: '$1=="fpr" && !seen++ { print $10 }')
[[ $fingerprint =~ ^[0-9A-F]{40}$ ]] || die 'invalid generated key fingerprint'
gpg --batch --armor --export "$fingerprint" >"$fixture/public.asc"
printf '%s\n' "$fingerprint" >"$fixture/fingerprint"
make_payload() {
  local version=$1 dir=$2
  local file="myos-test-payload-$version-any.pkg.tar.zst"
  local payload
  payload=$(mktemp -d -- "$GNUPGHOME/payload.XXXXXXXX")
  mkdir -p -- "$payload/usr/share/myos-test" "$dir"
  printf '%s\n' "$version" >"$payload/usr/share/myos-test/version"
  cat >"$payload/.PKGINFO" <<PKGINFO
pkgname = myos-test-payload
pkgbase = myos-test-payload
pkgver = $version
pkgdesc = Core OS disposable package transaction test
url = https://myos.invalid
builddate = 1
packager = Core OS test fixture
size = ${#version}
arch = any
license = MIT
PKGINFO
  bsdtar --zstd --format pax --uid 0 --gid 0 -cf "$dir/$file" -C "$payload" .PKGINFO usr
  gpg --batch --local-user "$fingerprint" --detach-sign -- "$dir/$file"
  gpg --batch --verify -- "$dir/$file.sig" "$dir/$file"
}
make_repo() (
  cd -- "$1"
  repo-add --sign --key "$fingerprint" --include-sigs fixture.db.tar.zst "$2"
  gpg --batch --verify -- fixture.db.sig fixture.db
)
v1=myos-test-payload-1.0-1-any.pkg.tar.zst
v2=myos-test-payload-2.0-1-any.pkg.tar.zst
make_payload 1.0-1 "$fixture/v1"
make_payload 2.0-1 "$fixture/v2"
make_repo "$fixture/v1" "$v1"
make_repo "$fixture/v2" "$v2"
cp -a -- "$fixture/v1" "$fixture/invalid-db"
cp -- "$fixture/v2/fixture.db.tar.zst.sig" "$fixture/invalid-db/fixture.db.tar.zst.sig"
! gpg --batch --verify "$fixture/invalid-db/fixture.db.sig" "$fixture/invalid-db/fixture.db" || die 'bad DB signature unexpectedly valid'
mkdir -- "$fixture/invalid-package"
cp -- "$fixture/v1/$v1" "$fixture/invalid-package/$v1"
cp -- "$fixture/v2/$v2.sig" "$fixture/invalid-package/$v1.sig"
! gpg --batch --verify "$fixture/invalid-package/$v1.sig" "$fixture/invalid-package/$v1" || die 'bad package signature unexpectedly valid'
make_repo "$fixture/invalid-package" "$v1"
printf '%s\n' "$fixture"
