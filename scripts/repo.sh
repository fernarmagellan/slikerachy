#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project=$(pwd -P)
fail() { printf 'repo: %s\n' "$*" >&2; exit 1; }
[[ $EUID != 0 ]] || fail 'run as the unprivileged development user'
for tool in gpg gpgconf repo-add flock; do command -v "$tool" >/dev/null || fail "missing $tool; no host installation performed"; done
for dir in out out/pkg out/repos out/work; do
  [[ ! -L $dir && ( ! -e $dir || -d $dir ) ]] || fail "unsafe directory $dir"
done
[[ -f out/pkg/package.name && ! -L out/pkg/package.name ]] || fail 'run make packages first'
IFS= read -r package < out/pkg/package.name
[[ $package =~ ^myos-runtime-[a-zA-Z0-9._+:-]+[.]pkg[.]tar[.](zst|xz|gz)$ ]] || fail 'invalid package filename'
[[ -f out/pkg/$package && ! -L out/pkg/$package ]] || fail 'package file missing or unchanged filename points to an unsafe object'
mkdir -p out/repos out/work
exec 9>out/repos/repo.lock
flock -n 9 || fail 'another repository build is active'
work=$(mktemp -d "$project/out/repos/myos.XXXXXXXX")
GNUPGHOME=$(mktemp -d "$project/out/work/repo-key.XXXXXXXX")
export GNUPGHOME
trap 'gpgconf --homedir "$GNUPGHOME" --kill gpg-agent >/dev/null 2>&1 || true; rm -rf --one-file-system -- "$GNUPGHOME"' EXIT
identity='Core OS local test repository <local-test@myos.invalid>'
gpg --batch --pinentry-mode loopback --passphrase '' --quick-generate-key "$identity" ed25519 sign 30d
fingerprint=$(gpg --batch --with-colons --list-secret-keys -- "$identity" | awk -F: '$1=="fpr" && !first++ {print $10}')
[[ $fingerprint =~ ^[0-9A-F]{40}$ ]] || fail 'could not identify the generated local development key'
install -m 0600 -- "out/pkg/$package" "$work/$package"
cd -- "$work"
gpg --batch --local-user "$fingerprint" --detach-sign -- "$package"
repo-add --sign --key "$fingerprint" --include-sigs myos.db.tar.zst "$package"
gpg --batch --verify -- "$package.sig" "$package"
gpg --batch --verify -- myos.db.tar.zst.sig myos.db.tar.zst
test -f myos.db && test -f myos.db.sig || fail 'repository did not expose database and detached signature'
gpg --batch --armor --export -- "$fingerprint" > myos-signing-key.asc
printf '%s\n' "$fingerprint" > fingerprint
printf 'Signed development-only repository: %s\n' "$work"
printf '  MYOS_REPO_DIR=%q\n  MYOS_REPO_PUBLIC_KEY=%q\n  MYOS_REPO_FINGERPRINT=%q\n' \
  "$work" "$work/myos-signing-key.asc" "$fingerprint"
