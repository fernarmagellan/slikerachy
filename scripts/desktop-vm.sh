#!/usr/bin/env bash
# Launch a standalone desktop VM; disposable by default. The guest receives no host shares.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project=$(pwd -P)
die() { printf 'desktop-vm: %s\n' "$*" >&2; exit 1; }
(( EUID != 0 )) || die 'do not launch QEMU as host root'
accel=tcg
display=sdl
qmp_dir=
nat=off
persistent=no
preview=no
resolution=
audio=
while (($#)); do
  case $1 in
    --tcg) accel=tcg;;
    --kvm) accel=kvm;;
    --offscreen) display=offscreen;;
    --nat) nat=on;;
    --persistent) persistent=yes;;
    --preview) [[ $preview == no ]] || die "choose one preview mode"; preview=yes;;
    --preview-online) [[ $preview == no ]] || die "choose one preview mode"; preview=online;;
    --resolution=1920x1080|--resolution=1280x720) resolution=${1#*=};;
    --audio=auto|--audio=off|--audio=pipewire|--audio=pa|--audio=wav) audio=${1#*=};;
    --qmp-dir) shift; (($#)) || die 'missing --qmp-dir path'; qmp_dir=$1;;
    *) die 'usage: scripts/desktop-vm.sh [--tcg|--kvm] [--offscreen] [--nat] [--persistent] [--preview|--preview-online] [--resolution=1920x1080|--resolution=1280x720] [--audio=auto|off|pipewire|pa|wav] [--qmp-dir PROJECT_OUT_PRIVATE_DIR]';;
  esac
  shift
done
preview_marker=.offline-preview
preview_text='Disposable offline Core OS desktop preview; non-root Hyprland session.'
if [[ $preview != no ]]; then
  if [[ $preview == yes ]]; then
    [[ $nat == off && $persistent == no && ${NETWORK:-off} == off && ${PERSIST:-no} == no ]] ||
      die 'offline preview forbids network and persistence'
  else
    [[ $persistent == no && ${PERSIST:-no} == no ]] || die 'preview forbids persistence'
  fi
  [[ -z $qmp_dir || $display == offscreen ]] || die 'preview QMP is available only to offscreen test automation'
  if [[ $preview == online ]]; then
    [[ $nat == off && ( ${NETWORK:-off} == off || ${NETWORK:-off} == nat ) ]] ||
      die 'online preview uses only the built-in NAT'
    artifact=${MYOS_DESKTOP_ARTIFACT_NAME:-desktop-preview-online}
    [[ $artifact == desktop-preview-online || $artifact == desktop-preview-slikerachy || $artifact == desktop-preview-slikerachy-audio ]] ||
      die 'online preview needs a dedicated online preview artifact'
    preview_marker=.online-preview
    preview_text='Disposable online Core OS desktop preview; non-root Hyprland session.'
    nat=on
  else
    artifact=${MYOS_DESKTOP_ARTIFACT_NAME:-desktop-preview}
    case "$artifact" in
      desktop-preview|desktop-preview-keys) ;;
      *) die 'preview can boot only the desktop-preview artifact or desktop-preview-keys' ;;
    esac
  fi
else
  artifact=${MYOS_DESKTOP_ARTIFACT_NAME:-desktop}
  case "$artifact" in
    desktop-preview|desktop-preview-keys|desktop-preview-online|desktop-preview-slikerachy|desktop-preview-slikerachy-audio) die 'preview requires an explicit preview switch' ;;
  esac
fi
[[ -z $resolution || $artifact == desktop-preview-slikerachy || $artifact == desktop-preview-slikerachy-audio ]] ||
  die 'explicit resolution is only available for slikerachy preview'
[[ -z $audio || $artifact == desktop-preview-slikerachy-audio ]] ||
  die 'audio controls require the slikerachy audio preview'
if [[ $artifact == desktop-preview-slikerachy-audio ]]; then
  if [[ $display == offscreen ]]; then
    audio=${audio:-off}
    [[ $audio == off || ( $audio == wav && -n $qmp_dir ) ]] ||
      die 'offscreen audio only allows a WAV file in the private QMP directory'
  else
    audio=${audio:-auto}
    [[ $audio != wav ]] || die 'WAV output is for offscreen QA only'
  fi
fi
video=virtio-vga-gl
if [[ $artifact == desktop-preview-slikerachy || $artifact == desktop-preview-slikerachy-audio ]]; then
  resolution=${resolution:-1920x1080}
  # Preferred EDID mode, matched by Hyprland's scale=1 default.
  video="virtio-vga-gl,id=myos-video,edid=on,xres=${resolution%x*},yres=${resolution#*x}"
  # This build supports accelerated SDL. Its CLI does not offer GTK's
  # zoom-to-fit switch; the host compositor can still scale the window.
fi
if [[ $accel == kvm ]]; then
  [[ -c /dev/kvm && -r /dev/kvm && -w /dev/kvm ]] || die 'KVM unavailable; use --tcg'
fi
[[ $project != *,* ]] || die 'project path cannot contain a comma'
[[ $artifact =~ ^desktop(-[a-z0-9][a-z0-9-]{0,31})?$ ]] || die 'invalid desktop artifact name'
for dir in out out/demo "out/demo/$artifact"; do
  [[ -d $dir && ! -L $dir ]] || die 'build the desktop disk first'
done
artifact_path="$project/out/demo/$artifact"
marker="$artifact_path/$preview_marker"
if [[ $preview != no ]]; then
  [[ $(stat -Lc '%u:%a' -- "$artifact_path") == "$EUID:700" ]] ||
    die 'preview artifact directory is not private'
  [[ ! -e $artifact_path/.personal-provisioned && ! -L $artifact_path/.personal-provisioned ]] ||
    die 'preview rejects personal guest provisioning'
  other_marker=.online-preview
  [[ $preview != online ]] || other_marker=.offline-preview
  [[ ! -e $artifact_path/$other_marker && ! -L $artifact_path/$other_marker ]] || die "mixed preview markers"
  for entry in myos-desktop.qcow2 SHA256SUM "$preview_marker" packages.txt arch-snapshot; do
    bound="$artifact_path/$entry"
    [[ -f $bound && ! -L $bound && $(stat -Lc '%u:%a:%h' -- "$bound") == "$EUID:600:1" ]] ||
      die "unsafe or missing preview artifact file: $entry"
  done
  [[ -s $marker && -f $marker && ! -L $marker ]] || die 'build the dedicated preview artifact first'
elif [[ -e $marker || -L $marker || -e $artifact_path/.online-preview || -L $artifact_path/.online-preview ]]; then
  die 'preview artifact cannot launch as a personal desktop'
fi
image="$project/out/demo/$artifact/myos-desktop.qcow2"
[[ -f $image && ! -L $image ]] || die 'missing locally built desktop image'
sumfile="$project/out/demo/$artifact/SHA256SUM"
[[ -f $sumfile && ! -L $sumfile ]] || die 'desktop image checksum missing'
expected=$(awk '$2 == "myos-desktop.qcow2" {print $1}' "$sumfile")
[[ $expected =~ ^[[:xdigit:]]{64}$ ]] || die 'invalid desktop image checksum record'
actual=$(sha256sum -- "$image")
[[ ${actual%% *} == "$expected" ]] || die 'desktop image checksum mismatch'
if [[ $preview != no ]]; then
  # Never follow arbitrary file names supplied by a checksum manifest.
  for entry in "$preview_marker" packages.txt arch-snapshot; do
    bound="$artifact_path/$entry"
    digest=$(awk -v file="$entry" '$2 == file { print $1 }' "$sumfile")
    [[ $digest =~ ^[[:xdigit:]]{64}$ ]] || die "missing or invalid preview checksum: $entry"
    observed=$(sha256sum -- "$bound")
    [[ ${observed%% *} == "$digest" ]] || die "preview checksum mismatch: $entry"
  done
  cmp -s -- "$marker" <(printf '%s\n'  "$preview_text") ||
    die 'unexpected preview artifact marker'
  if [[ $preview == online ]]; then
    cmp -s -- "$artifact_path/arch-snapshot" <(printf '%s\n' '2026/12/28') ||
      die 'online preview requires the signed 2026/12/28 Arch snapshot'
  fi
  if [[ $artifact == desktop-preview-slikerachy || $artifact == desktop-preview-slikerachy-audio ]]; then
    awk '$1 == "myos-runtime" { rows++; version = $2; if (NF != 2) bad = 1 }
         END { exit !(rows == 1 && version == "0.1.0-3" && !bad) }' "$artifact_path/packages.txt" ||
      die 'slikerachy preview requires checksum-bound myos-runtime 0.1.0-3'
  fi
  if [[ $artifact == desktop-preview-slikerachy-audio ]]; then
    for pkg in pipewire pipewire-audio pipewire-pulse pipewire-alsa wireplumber; do
      awk -v package="$pkg" '$1 == package { rows++; if (NF != 2 || $2 == "") bad = 1 }
         END { exit !(rows == 1 && !bad) }' "$artifact_path/packages.txt" ||
        die "slikerachy audio preview requires checksum-bound $pkg"
    done
  fi
fi
if [[ $nat == on ]]; then
  # Prevent the older verified-offline Firefox build from browsing untrusted sites.
  # Mozilla MFSA 2026-142 was fixed in upstream Firefox 162.0.1.
  manifest="$project/out/demo/$artifact/packages.txt"
  [[ -f $manifest && ! -L $manifest ]] || die 'NAT requires a verified Firefox package manifest; leave NETWORK=off'
  manifest_sha=$(awk '$2 == "packages.txt" {print $1}' "$sumfile")
  if [[ -n $manifest_sha ]]; then
    [[ $manifest_sha =~ ^[[:xdigit:]]{64}$ ]] || die 'invalid package manifest checksum record'
    manifest_actual=$(sha256sum -- "$manifest")
    [[ ${manifest_actual%% *} == "$manifest_sha" ]] || die 'desktop package manifest checksum mismatch'
  fi
  firefox_version=$(awk '$1=="firefox" {count++; version=$2; if (NF!=2) bad=1} END {if (count!=1 || bad) exit 1; print version}' "$manifest") ||
    die 'NAT requires one verified Firefox package version; leave NETWORK=off'
  [[ $firefox_version =~ ^[0-9]+([.][0-9]+){1,3}-[0-9]+([.][0-9]+)?$ ]] ||
    die 'Firefox package version is not recognized; leave NETWORK=off'
  command -v vercmp >/dev/null || die 'vercmp unavailable; leave NETWORK=off'
  floor=162.0.1-1
  [[ $preview != online ]] || floor=162.0.2-1
  compare=$(vercmp "$firefox_version" "$floor")
  [[ $compare =~ ^[01]$ ]] ||
    die "NAT blocked: Firefox $firefox_version is older than the required package floor ($floor). Start offline or build a new named desktop image."
  [[ -n $manifest_sha ]] ||
    die 'NAT requires an image whose package manifest has a checksum; start offline or build a new named desktop image'
fi
python3 - "$image" <<'PY_CHECK_QCOW2'
import struct
import sys

with open(sys.argv[1], "rb") as image:
    header = image.read(104)
if len(header) != 104 or header[:4] != b"QFI\xfb":
    sys.exit("Desktop base is not QCOW2")
version, offset, length = struct.unpack_from(">IQI", header, 4)
if version != 3 or offset or length or struct.unpack_from(">Q", header, 72)[0] & 4:
    sys.exit("Desktop base must be standalone QCOW2v3 without backing or external data")
PY_CHECK_QCOW2
fw=/usr/share/edk2/x64
[[ -r "$fw/OVMF_CODE.4m.fd" && -r "$fw/OVMF_VARS.4m.fd" ]] || die 'OVMF unavailable'
create_overlay() {
  cp -- "$fw/OVMF_VARS.4m.fd" "$1/VARS.fd"
  chmod 0600 -- "$1/VARS.fd"
  qemu-img create -q -f qcow2 -F qcow2 -b "$image" "$1/session.qcow2"
  chmod 0600 -- "$1/session.qcow2"
}
private_dir() {
  [[ ! -L $1 && ( ! -e $1 || -d $1 ) ]] || die "unsafe state path: $1"
  mkdir -p -m 0700 -- "$1"
  [[ $(stat -Lc '%u:%a' -- "$1") == "$EUID:700" ]] || die "state path is not private: $1"
}
state_name=disposable
if [[ $persistent == yes ]]; then
  [[ $display != offscreen && -z $qmp_dir ]] || die 'persistent mode requires the interactive desktop'
  marker="$project/out/demo/$artifact/.personal-provisioned"
  [[ -f $marker && ! -L $marker ]] || die 'persistent mode requires a personally provisioned desktop image'
  state="$project/out/demo/desktop-state"
  private_dir "$state"
  state="$state/$artifact"
  private_dir "$state"
  exec 9<"$state"
  flock -n 9 || die 'another launch is using this desktop session'
  work="$state/session"
  [[ ! -L $work && ( ! -e $work || -d $work ) ]] || die 'unsafe persistent session path'
  if [[ ! -e $work ]]; then
    pending=$(mktemp -d -- "$state/session.new.XXXXXXXX")
    trap 'rm -f -- "$pending/VARS.fd" "$pending/session.qcow2" "$pending/base.pin"; rmdir -- "$pending"' EXIT
    create_overlay "$pending"
    printf '%s\n%s\n' "$image" "$expected" >"$pending/base.pin"
    mv -T -- "$pending" "$work"
    trap - EXIT
  fi
  [[ $(stat -Lc '%u:%a' -- "$work") == "$EUID:700" ]] || die 'persistent session is not private'
  for item in VARS.fd session.qcow2 base.pin; do
    path="$work/$item"
    [[ -f $path && ! -L $path && $(stat -Lc '%u:%a:%h' -- "$path") == "$EUID:600:1" ]] ||
      die "unsafe persistent session file: $item"
  done
  cmp -s -- "$work/base.pin" <(printf '%s\n%s\n' "$image" "$expected") ||
    die 'persistent session belongs to a different base image; use the original image or a new desktop slot'
  # Validate the overlay header without asking QEMU to follow arbitrary backing references.
  python3 - "$work/session.qcow2" "$image" <<'PY_CHECK_OVERLAY'
import os
import struct
import sys

with open(sys.argv[1], "rb") as overlay:
    header = overlay.read(104)
    if len(header) != 104 or header[:4] != b"QFI\xfb":
        sys.exit("Persistent session is not QCOW2")
    version, offset, length = struct.unpack_from(">IQI", header, 4)
    expected = os.fsencode(sys.argv[2])
    if (version != 3 or not 104 <= offset <= 2**20 or length != len(expected)
            or struct.unpack_from(">Q", header, 72)[0] & 4):
        sys.exit("Persistent session has an unsupported backing configuration")
    overlay.seek(offset)
    if overlay.read(length) != expected:
        sys.exit("Persistent session points to a different base")
PY_CHECK_OVERLAY
  state_name=persistent
else
  work=$(mktemp -d -- "$project/out/demo/desktop-vm.XXXXXXXX")
  trap 'rm -f -- "$work/VARS.fd" "$work/session.qcow2"; rmdir -- "$work"' EXIT
  create_overlay "$work"
fi
qmp=()
if [[ -n $qmp_dir ]]; then
  qmp_dir=$(realpath -e -- "$qmp_dir")
  [[ $qmp_dir == "$project/out/"* && $qmp_dir != *,* && ${#qmp_dir} -lt 96 ]] ||
    die 'QMP directory must be short and inside project out'
  [[ -d $qmp_dir && ! -e $qmp_dir/qmp.sock && ! -L $qmp_dir/qmp.sock &&
    $(stat -Lc '%u:%a' -- "$qmp_dir") == "$EUID:700" ]] || die 'QMP requires an unused private directory'
  qmp=(-qmp "unix:$qmp_dir/qmp.sock,server=on,wait=off")
fi
sound=()
audio_label=off
if [[ -n $audio && $audio != off ]]; then
  drivers=$(qemu-system-x86_64 -audiodev help 2>&1)
  has_driver() { grep -Fxq -- "$1" <<<"$drivers"; }
  pipewire_ready() {
    has_driver pipewire && command -v wpctl >/dev/null &&
      timeout 3 wpctl get-volume @DEFAULT_AUDIO_SINK@ >/dev/null 2>&1
  }
  pulse_ready() {
    has_driver pa && command -v pactl >/dev/null &&
      timeout 3 pactl get-default-sink >/dev/null 2>&1
  }
  if [[ $audio == auto ]]; then
    if pipewire_ready; then audio=pipewire
    elif pulse_ready; then audio=pa
    else die 'no working host PipeWire/PulseAudio playback backend; choose a system output or explicitly use --audio=off'
    fi
  fi
  case $audio in
    pipewire)
      pipewire_ready || die 'no working PipeWire playback backend'
      audiodev=pipewire,id=myos-audio,in.voices=0,out.stream-name=slikerachy-playback
      ;;
    pa)
      pulse_ready || die 'no working PulseAudio playback backend'
      audiodev=pa,id=myos-audio,in.voices=0
      ;;
    wav)
      has_driver wav || die 'installed QEMU has no WAV backend'
      [[ ! -e $qmp_dir/guest-audio.wav && ! -L $qmp_dir/guest-audio.wav ]] ||
        die 'QA WAV path must be unused'
      audiodev="wav,id=myos-audio,in.voices=0,out.frequency=48000,out.channels=2,out.format=s16,path=$qmp_dir/guest-audio.wav"
      ;;
  esac
  sound=(-audiodev "$audiodev" -device ich9-intel-hda,id=myos-hda
         -device hda-output,bus=myos-hda.0,audiodev=myos-audio)
  audio_label=$audio
fi
if [[ $display == offscreen ]]; then
  # GL-capable display backend with no connection to the host compositor.
  unset DISPLAY WAYLAND_DISPLAY XAUTHORITY
  export SDL_VIDEODRIVER=offscreen LIBGL_ALWAYS_SOFTWARE=1
fi
cpu=max; if [[ $accel == kvm ]]; then cpu=host; fi
network=(-nic none)
network_name=off
if [[ $nat == on ]]; then
  # QEMU user NAT intentionally provides outbound access; it is not an
  # egress firewall and does not prevent reaching host/LAN endpoints.
  network=(-netdev user,id=myos-net,ipv6=off -device virtio-net-pci,netdev=myos-net)
  network_name=user-NAT
fi
serial=(-serial mon:stdio)
label=desktop
product_label="Core OS"
if [[ $preview != no ]]; then
  # No interactive host monitor. The optional test socket stays private.
  if [[ $display == offscreen ]]; then
    serial=(-serial stdio -monitor none)
  else
    # The graphical preview is the login surface; do not show the guest
    # serial getty on the user's host terminal.
    serial=(-serial null -monitor none)
  fi
  label='offline preview'
  [[ $preview != online ]] || label='online preview'
  if [[ $artifact == desktop-preview-slikerachy || $artifact == desktop-preview-slikerachy-audio ]]; then
    product_label=slikerachy
    label="preview (preferred $resolution @ scale 1)"
  fi
fi
printf '%s %s: %s, VirtIO GL, network %s, sound %s, %s overlay\n' "$product_label" "$label" "$accel" "$network_name" "$audio_label" "$state_name" >&2
qemu-system-x86_64 -machine "q35,accel=$accel" -cpu "$cpu" -m 4096 -smp 4 -no-user-config \
  -nodefaults -display sdl,gl=on "${serial[@]}" "${network[@]}" -no-reboot -boot strict=on \
  "${qmp[@]}" "${sound[@]}" \
  -drive "if=pflash,unit=0,format=raw,readonly=on,file=$fw/OVMF_CODE.4m.fd" \
  -drive "if=pflash,unit=1,format=raw,file=$work/VARS.fd" \
  -drive "if=none,id=guest,format=qcow2,file=$work/session.qcow2" \
  -device virtio-blk-pci,drive=guest,bootindex=1 \
  -device "$video" -device virtio-keyboard-pci -device virtio-tablet-pci
