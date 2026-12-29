#!/usr/bin/env bash
# Stage verified Alpine and a locally built/signed Flatpak probe. No host apps installed.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.."
project=$(pwd -P)
die() { printf 'app-compat-fixtures: %s\n' "$*" >&2; exit 1; }
(( EUID != 0 && $# == 1 )) || die 'pass one project-local archived Alpine release directory'
for tool in cc gpg gpgv gpgconf flatpak sha256sum; do command -v "$tool" >/dev/null || die "missing $tool"; done
for d in out out/app-compat; do [[ -d $d && ! -L $d ]] || die "unsafe or missing $d"; done
alpine=$(realpath -e -- "$1")
[[ $alpine == "$project/out/app-compat/"alpine.* && -d $alpine && ! -L $1 ]] || die 'untrusted Alpine cache path'
archive=alpine-minirootfs-3.25.1-x86_64.tar.gz
digest=b1382140c8e6c1b83d2aa7a1e2f1ea96d049110e9e75f79ea64af63ec0fa5a53
alpine_key=0482D84022F52DF1C4E7CD43293ACD0907D9495A
for file in "$archive" "$archive.asc" alpine.gpg; do
  [[ -f $alpine/$file && ! -L $alpine/$file ]] || die "invalid Alpine fixture $file"
done
work=$(mktemp -d -- "$project/out/app-compat/build.XXXXXXXX")
mkdir -- "$work/gnupg" "$work/verify" "$work/home" "$work/runtime" "$work/app"
export HOME="$work/home" XDG_CACHE_HOME="$work/home/cache" XDG_CONFIG_HOME="$work/home/config" XDG_DATA_HOME="$work/home/data" TMPDIR="$work"
trap 'gpgconf --homedir "$work/gnupg" --kill all >/dev/null 2>&1 || true; rm -rf -- "$work/gnupg"' EXIT
( cd -- "$alpine"; printf '%s  %s\n' "$digest" "$archive" | sha256sum --strict --check )
gpgv --homedir "$work/verify" --keyring "$alpine/alpine.gpg" --status-fd 1   "$alpine/$archive.asc" "$alpine/$archive" > "$work/alpine.signature"
grep -Eq "^\[GNUPG:\] VALIDSIG .+ $alpine_key$" "$work/alpine.signature" || die 'Alpine signer does not match'
fixture=$(mktemp -d -- "$project/out/app-compat/fixtures.XXXXXXXX")
install -m0644 -- "$alpine/$archive" "$alpine/$archive.asc" "$alpine/alpine.gpg" "$fixture/"
printf '%s  %s\n' "$digest" "$archive" > "$fixture/$archive.sha256"
gpg --batch --homedir "$work/gnupg" --passphrase '' --quick-generate-key   'Core OS offline Flatpak QA fixture <qa@myos.invalid>' ed25519 sign 1d
fingerprint=$(gpg --batch --homedir "$work/gnupg" --with-colons --list-keys | awk -F: '$1=="fpr" { print $10; exit }')
[[ $fingerprint =~ ^[A-F0-9]{40}$ ]] || die 'unable to identify fixture signing key'
gpg --batch --homedir "$work/gnupg" --output "$fixture/flatpak-fixture.gpg" --export "$fingerprint"
printf '%s\n' "$fingerprint" > "$fixture/flatpak-fixture.fingerprint"
mkdir -p -- "$work/runtime/files" "$work/runtime/usr/share/myos-compat" "$work/app/files/bin" "$work/app/export"
printf 'Core OS QA only\n' > "$work/runtime/usr/share/myos-compat/runtime-id"
cat >"$work/runtime/metadata" <<'META'
[Runtime]
name=org.myos.CompatRuntime
runtime=org.myos.CompatRuntime/x86_64/1
sdk=org.myos.CompatRuntime/x86_64/1
META
cat >"$work/app/metadata" <<'META'
[Application]
name=org.myos.CompatProbe
runtime=org.myos.CompatRuntime/x86_64/1
sdk=org.myos.CompatRuntime/x86_64/1
command=myos-compat-probe
META
cc -static -Wall -Wextra -Werror -O2 -o "$work/app/files/bin/myos-compat-probe" tests/fixtures/app-compat/flatpak_probe.c
sign=(--gpg-homedir="$work/gnupg" --gpg-sign="$fingerprint")
flatpak build-export --runtime "${sign[@]}" --arch=x86_64 "$fixture/flatpak-repo" "$work/runtime" 1
flatpak build-export "${sign[@]}" --arch=x86_64 "$fixture/flatpak-repo" "$work/app" 1
flatpak build-update-repo "${sign[@]}" "$fixture/flatpak-repo"
touch "$fixture/.complete"
printf 'MYOS_APP_COMPAT_QA_DIR=%s\n' "$fixture"
