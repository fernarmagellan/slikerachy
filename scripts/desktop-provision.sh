#!/usr/bin/env bash
# Create only a disposable local guest credential. Never change host accounts.
set -euo pipefail
set +x
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project=$(pwd -P)
die() { printf 'desktop-provision: %s\n' "$*" >&2; exit 1; }
(( EUID != 0 )) || die 'do not build as host root'
(( $# <= 1 )) || die 'provide at most one signed project-local Arch QCOW2'
arch=${1:-}
if [[ -z $arch ]]; then
  shopt -s nullglob
  candidates=(out/helper/*/Arch-Linux-x86_64-cloudimg-20261215.640028.qcow2)
  (( ${#candidates[@]} == 1 )) || die 'could not select one cached signed Arch cloud image; set ARCH_DEMO_IMAGE explicitly'
  arch=${candidates[0]}
fi
arch=$(realpath -e -- "$arch") || die 'signed Arch image was not found'
[[ $arch == "$project/out/"* && -f $arch && -f $arch.sig && -f ${arch%/*}/arch-boxes.gpg ]] ||
  die 'expected a regular project-local Arch QCOW2 with its signature and upstream keyring'
[[ -t 0 ]] || die 'run the password setup from a terminal'
[[ ! -L out && ( ! -e out || -d out ) ]] || die 'unsafe project out directory'
base=${DESKTOP_RUNTIME:-current}
[[ $base =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$ && -d out/demo/$base && ! -L out/demo/$base ]] ||
  die 'set DESKTOP_RUNTIME to an existing verified Core OS base (managers-v3, managers-v2 or current)'
command -v openssl >/dev/null || die 'openssl is needed to hash the guest password'
artifact=${DESKTOP_ARTIFACT_NAME:-desktop}
[[ $artifact == desktop || $artifact =~ ^desktop-[a-z0-9][a-z0-9-]{0,31}$ ]] ||
  die 'invalid desktop image name; expected desktop or desktop-<name>'
[[ $artifact != desktop-qa-* && $artifact != *-qa && $artifact != desktop-validation && $artifact != desktop-preview && $artifact != desktop-preview-keys && $artifact != desktop-preview-online && $artifact != desktop-preview-slikerachy && $artifact != desktop-preview-slikerachy-audio ]] || die 'QA and preview image names are reserved'
target="out/demo/$artifact"
[[ ! -e $target && ! -L $target ]] ||
  die "desktop image '$artifact' already exists; choose another name with DESKTOP_IMAGE=desktop-<name>"
# Do not inherit exported variables for the values that read assigns.
unset -v password confirm
scratch=
cleanup() {
  unset -v password confirm
  if [[ -n $scratch ]]; then
    rm -f -- "$scratch/hash"
    rmdir -- "$scratch"
  fi
}
cancel() {
  printf '\nDesktop setup canceled.\n' >&2
  exit "$1"
}
trap cleanup EXIT
trap 'cancel 130' INT
trap 'cancel 143' TERM
valid_hash_width() {
  # Bash counts characters here by default. openssl passwd silently truncates
  # SHA-512 passwords over 256 bytes; reject these instead of truncating.
  local LC_ALL=C
  (( ${#password} <= 256 ))
}
printf '%s\n' 'Choose a password for guest-only user myos-user (12–128 characters, up to 256 bytes).' \
  'Typing is hidden. Press Ctrl+C to cancel.'
while :; do
  if ! IFS= read -rs -p 'Guest password (hidden): ' password; then
    cancel 1
  fi
  printf '\n' >&2
  if (( ${#password} < 12 || ${#password} > 128 )); then
    printf '%s\n' 'Use 12–128 characters. Try again.' >&2
    unset -v password
    continue
  fi
  if ! valid_hash_width; then
    printf '%s\n' 'This password exceeds 256 UTF-8 bytes. Use fewer multibyte characters and try again.' >&2
    unset -v password
    continue
  fi
  if ! IFS= read -rs -p 'Repeat guest password (hidden): ' confirm; then
    cancel 1
  fi
  printf '\n' >&2
  if [[ $password != "$confirm" ]]; then
    printf '%s\n' 'Passwords did not match. Try again.' >&2
    unset -v password confirm
    continue
  fi
  break
done
mkdir -p -- out
scratch=$(mktemp -d "$project/out/desktop-login.XXXXXXXX")
printf '%s\n' "$password" | openssl passwd -6 -stdin > "$scratch/hash"
unset -v password confirm
[[ ! -e $target && ! -L $target ]] || die 'a desktop image already exists; no files were replaced'
MYOS_DEMO_ARTIFACT_NAME="$base" MYOS_DESKTOP_ARTIFACT_NAME="$artifact" MYOS_DESKTOP_PERSONAL=1 \
  MYOS_DESKTOP_PASSWORD_HASH_FILE="$scratch/hash" bash scripts/desktop-image.sh "$arch"
[[ -f $target/myos-desktop.qcow2 && ! -L $target/myos-desktop.qcow2 && \
   -f $target/.personal-provisioned && ! -L $target/.personal-provisioned ]] || \
  die 'personal desktop image did not become ready'
printf 'Desktop ready. Run make start DESKTOP_IMAGE=%s ACCEL=kvm (use ACCEL=tcg without KVM).\n' "$artifact"
