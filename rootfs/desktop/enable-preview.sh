#!/usr/bin/env bash
# Apply the passwordless graphical preview to a private staged image only.
set +x
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
project=$(cd -- "$here/../.." && pwd -P)
die() { printf 'desktop-preview: %s\n' "$*" >&2; exit 1; }
case ${MYOS_DESKTOP_PREVIEW:-0} in
  1|online) ;;
  *) die 'explicit preview opt-in required';;
esac
[[ -z ${MYOS_DESKTOP_PASSWORD_HASH_FILE:-} ]] || die 'preview does not accept a password or hash'
(( EUID == 0 && $# == 1 )) || die 'requires mapped root and a staged guest root'
awk '$1==0 && $2>0 { ok=1 } END { exit !ok }' /proc/self/uid_map ||
  die 'refusing to run as real host root'
target=$(realpath -e -- "$1")
[[ $target == "$project/out/demo/uefi-image."*/root && -d $target/etc && ! -L $target/etc ]] ||
  die 'expected a private image build tree'
for rel in etc/passwd etc/shadow etc/group etc/greetd/config.toml etc/os-release; do
  [[ -f $target/$rel && ! -L $target/$rel ]] || die "unsafe or missing guest file: $rel"
done
grep -qx 'ID=myos' "$target/etc/os-release" || die 'guest identity is not Core OS'
[[ ! -L $target/etc/greetd && ! -L $target/etc/systemd && ! -L $target/etc/systemd/system ]] ||
  die 'unexpected guest config symlink'
[[ $(readlink "$target/etc/systemd/system/myos-demo-serial.service") == /dev/null ]] ||
  die 'demo root serial service must be masked'
awk -F: '$1=="myos-user" && $3>=1000 && $4>=1000 && $6=="/home/myos-user" { good++ }
         END { exit good!=1 }' "$target/etc/passwd" || die 'preview requires the dedicated non-root user'
awk -F: '($1=="wheel" || $1=="sudo" || $1=="root" || $1=="docker") &&
          $4 ~ /(^|,)myos-user(,|$)/ { bad=1 } END { exit bad }' "$target/etc/group" ||
  die 'preview user cannot belong to a privileged group'
# Replace any staged account password material with locked values, never print it.
usermod --root "$target" --password '!' root
usermod --root "$target" --password '!' myos-user
awk -F: '($1=="root" || $1=="myos-user") && $2=="!" { locked++ }
         END { exit locked!=2 }' "$target/etc/shadow" || die 'preview password lock failed'
install -m 0644 -T -- "$here/greetd-preview.toml" "$target/etc/greetd/config.toml"
network_marker="$target/etc/myos/desktop/preview-network"
[[ ! -L $target/etc/myos && ! -L $target/etc/myos/desktop &&
   ! -e $network_marker && ! -L $network_marker ]] || die 'unsafe or unexpected preview network marker'
if [[ ${MYOS_DESKTOP_PREVIEW:-0} == online ]]; then
  printf 'nat\n' >"$network_marker"
  chmod 0644 -- "$network_marker"
fi
for rel in usr usr/local usr/local/libexec; do
  [[ ! -L $target/$rel ]] || die "unexpected guest proof path: $rel"
done
for unit in myos-preview-proof.service myos-preview-proof.timer; do
  [[ ! -e $target/etc/systemd/system/$unit && ! -L $target/etc/systemd/system/$unit ]] ||
    die "unexpected existing unit: $unit"
  install -Dm0644 -- "$here/$unit" "$target/etc/systemd/system/$unit"
done
[[ ! -L $target/usr/local/libexec/myos-preview-proof ]] || die 'unexpected proof symlink'
install -Dm0755 -- "$here/myos-preview-proof" "$target/usr/local/libexec/myos-preview-proof"
systemctl --root="$target" enable myos-preview-proof.timer
