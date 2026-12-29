#!/usr/bin/env bash
# Enable signed playback components for ordinary sessions in the new guest only.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
project=$(cd -- "$here/../../.." && pwd -P)
die() { printf 'desktop-audio: %s\n' "$*" >&2; exit 1; }
(( EUID == 0 && $# == 1 )) || die 'requires one staged guest root under mapped root'
awk '$1==0 && $2>0 { ok=1 } END { exit !ok }' /proc/self/uid_map ||
  die 'refusing to run as real host root'
target=$(realpath -e -- "$1")
[[ $target == "$project/out/demo/uefi-image."*/root ]] || die 'expected a private guest build tree'
for directory in etc etc/systemd etc/systemd/user usr usr/bin usr/lib usr/lib/systemd usr/lib/systemd/user usr/lib/spa-0.2 usr/lib/spa-0.2/alsa usr/lib/modules; do
  [[ ! -L $target/$directory ]] || die "unexpected guest symlink: $directory"
done
for executable in pipewire wireplumber wpctl pactl; do
  [[ -x $target/usr/bin/$executable && ! -L $target/usr/bin/$executable ]] ||
    die "signed packages did not provide $executable"
done
# This signed Arch split package uses argv[0] to select the Pulse server.
[[ -L $target/usr/bin/pipewire-pulse && $(readlink "$target/usr/bin/pipewire-pulse") == pipewire ]] ||
  die 'signed guest Pulse server must be the expected path-relative PipeWire link'
[[ -s $target/usr/lib/spa-0.2/alsa/libspa-alsa.so && ! -L $target/usr/lib/spa-0.2/alsa/libspa-alsa.so ]] ||
  die 'signed PipeWire ALSA plugin missing'
for unit in pipewire.socket pipewire-pulse.socket wireplumber.service; do
  [[ -f $target/usr/lib/systemd/user/$unit && ! -L $target/usr/lib/systemd/user/$unit ]] ||
    die "signed guest systemd unit missing: $unit"
done
hda=$(find "$target/usr/lib/modules" -type f -name 'snd-hda-intel.ko*' -print -quit)
[[ -n $hda ]] || die 'signed guest kernel has no HDA PCI driver module'
# Offline enablement creates only guest symlinks; it never contacts the host
# system or user bus. logind grants device access to the active guest seat.
systemctl --root="$target" --global enable pipewire.socket pipewire-pulse.socket wireplumber.service
# Do not create a null sink, a TCP server, microphone routes, or group grants.
# Only the designated disposable acceptance image carries the local test tone
# and a short nonroot observer. It never starts playback or opens a listener.
if [[ ${MYOS_DESKTOP_ARTIFACT_NAME:-} == desktop-preview-slikerachy-audio ]]; then
  [[ ${MYOS_DESKTOP_PREVIEW:-} == online ]] || die 'audio fixture requires the disposable preview'
  tests="$project/tests/e2e"
  fixture="$target/usr/share/myos/qa/audio"
  for path in usr/share usr/share/myos usr/share/myos/qa usr/share/myos/qa/audio usr/local usr/local/libexec etc/systemd/system; do
    [[ ! -L $target/$path ]] || die "unexpected guest fixture symlink: $path"
  done
  install -Dm0644 -- "$tests/myos-firefox-audio-fixture.html" "$fixture/index.html"
  python3 -B "$tests/myos-firefox-audio-tone.py" "$fixture/tone.wav"
  chmod 0644 -- "$fixture/tone.wav"
  install -Dm0755 -- "$tests/myos-firefox-audio-witness.py" "$target/usr/local/libexec/myos-firefox-audio-witness"
  install -Dm0644 -- "$tests/myos-firefox-audio-witness.service" "$target/etc/systemd/system/myos-firefox-audio-witness.service"
  systemctl --root="$target" enable myos-firefox-audio-witness.service
fi
