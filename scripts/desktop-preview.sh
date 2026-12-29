#!/usr/bin/env bash
# Two separate disposable passwordless previews; only --online opts into NAT.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project=$(pwd -P)
die() { printf 'desktop-preview: %s\n' "$*" >&2; exit 1; }
(( EUID != 0 )) || die 'run as a local non-root user'
mode=offline
if [[ ${1:-} == --online ]]; then
  mode=online
  shift
fi
(( $# <= 3 )) || die 'usage: scripts/desktop-preview.sh [--online] [--tcg|--kvm] [SIGNED_ARCH_QCOW2] [PREVIEW_IMAGE]'
accel=${1:---tcg}
case "$accel" in
  --tcg|--kvm) ;;
  *) die 'select --tcg or --kvm' ;;
esac
for d in out out/demo; do
  [[ ! -L $d && ( ! -e $d || -d $d ) ]] || die "unsafe project directory: $d"
done
[[ ${PERSIST:-no} == no ]] || die 'preview is disposable and forbids persistence'
vm_options=()
base=managers-v2
if [[ $mode == online ]]; then
  case ${NETWORK:-nat} in
    nat|off) ;;
    *) die 'online preview uses only its built-in NAT' ;;
  esac
  slot=${3:-desktop-preview-slikerachy-audio}
  case "$slot" in
    desktop-preview-online) ;;
    desktop-preview-slikerachy|desktop-preview-slikerachy-audio) base=managers-v3;;
    *) die 'select a dedicated online preview image' ;;
  esac
  case ${PREVIEW_RESOLUTION:-} in
    '') ;;
    1920x1080|1280x720)
      [[ $slot == desktop-preview-slikerachy || $slot == desktop-preview-slikerachy-audio ]] ||
        die 'select a slikerachy image to change the preview resolution'
      vm_options+=("--resolution=$PREVIEW_RESOLUTION") ;;
    *) die 'choose PREVIEW_RESOLUTION=1920x1080 or 1280x720' ;;
  esac
  case ${PREVIEW_AUDIO:-} in
    '') ;;
    auto|off|pipewire|pa)
      [[ $slot == desktop-preview-slikerachy-audio ]] || die 'audio selection needs the audio-enabled slikerachy image'
      vm_options+=("--audio=$PREVIEW_AUDIO") ;;
    *) die 'choose PREVIEW_AUDIO=auto, off, pipewire or pa' ;;
  esac
  marker=.online-preview
  network=nat
  preview=online
  launch=--preview-online
else
  [[ -z ${PREVIEW_RESOLUTION:-} ]] || die 'preview resolution overrides require the online slikerachy image'
  [[ -z ${PREVIEW_AUDIO:-} ]] || die 'audio selection needs the audio-enabled online slikerachy image'
  [[ ${NETWORK:-off} == off ]] || die 'offline preview does not have a network; use make preview-online'
  slot=${3:-desktop-preview-keys}
  case "$slot" in
    desktop-preview|desktop-preview-keys) ;;
    *) die 'preview accepts only desktop-preview or desktop-preview-keys' ;;
  esac
  marker=.offline-preview
  network=off
  preview=1
  launch=--preview
fi
artifact="out/demo/$slot"
if [[ ! -e $artifact && ! -L $artifact ]]; then
  [[ -d out/demo/$base && ! -L out/demo/$base ]] ||
    die "verified $base base is missing; build it before building the preview"
  arch=${2:-}
  if [[ -z $arch ]]; then
    shopt -s nullglob
    known=(out/helper/*/Arch-Linux-x86_64-cloudimg-20261215.640028.qcow2)
    (( ${#known[@]} == 1 )) || die 'cannot choose one cached signed Arch image; set ARCH_DEMO_IMAGE'
    arch=${known[0]}
  fi
  arch=$(realpath -e -- "$arch") || die 'signed Arch image not found'
  [[ $arch == "$project/out/"* && -f $arch && -f $arch.sig ]] ||
    die 'the official image and detached signature must be project-local'
  cache=desktop-cache-preview
  if [[ $slot == desktop-preview-slikerachy-audio ]]; then
    cache=desktop-cache-slikerachy-audio
  elif [[ $slot == desktop-preview-slikerachy ]]; then
    cache=desktop-cache-slikerachy
  elif [[ $mode == online ]]; then
    cache=desktop-cache-preview-online
  elif [[ ! -e out/demo/$cache && ! -L out/demo/$cache && -d out/demo/desktop-cache-safe && ! -L out/demo/desktop-cache-safe ]]; then
    cache=desktop-cache-safe
  fi
  env -u MYOS_DESKTOP_PASSWORD_HASH_FILE -u MYOS_DESKTOP_PERSONAL -u MYOS_APP_COMPAT_QA_DIR \
    MYOS_DEMO_ARTIFACT_NAME="$base" \
    MYOS_DESKTOP_ARTIFACT_NAME="$slot" \
    MYOS_DESKTOP_CACHE_NAME="$cache" \
    MYOS_DESKTOP_ARCH_SNAPSHOT=2026/12/28 \
    MYOS_DESKTOP_PREVIEW="$preview" bash scripts/desktop-image.sh "$arch"
fi
[[ -d $artifact && ! -L $artifact && -f $artifact/$marker && ! -L $artifact/$marker ]] ||
  die "existing preview is not marked for $mode operation; it was not changed"
exec env -u MYOS_DESKTOP_PASSWORD_HASH_FILE -u MYOS_DESKTOP_PERSONAL -u MYOS_APP_COMPAT_QA_DIR \
  NETWORK="$network" PERSIST=no MYOS_DESKTOP_ARTIFACT_NAME="$slot" bash scripts/desktop-vm.sh "$launch" "$accel" "${vm_options[@]}"
