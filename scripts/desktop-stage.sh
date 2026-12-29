#!/usr/bin/env bash
# Install a signed Arch desktop closure in a regular project guest tree.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project=$(pwd -P)
die() { printf 'desktop-stage: %s\n' "$*" >&2; exit 1; }
(( EUID != 0 )) || die 'run as the unprivileged development user'
(( $# == 2 )) || die 'usage: scripts/desktop-stage.sh STAGED_GUEST DESKTOP_PACKAGE_MANIFEST'
root=$(realpath -e -- "$1")
manifest=$(realpath -m -- "$2")
[[ -d $root && $root == "$project/out/demo/uefi-image."*/root ]] || die 'the guest must be in a private project image work directory'
[[ $manifest == "$project/out/demo/uefi-image."*/artifacts/packages.txt ]] || die 'invalid manifest output path'
snapshot=${MYOS_DESKTOP_ARCH_SNAPSHOT:-2026/12/28}
[[ $snapshot =~ ^[0-9]{4}/[0-9]{2}/[0-9]{2}$ ]] || die 'expected official Arch Archive YYYY/MM/DD date'
[[ -f rootfs/desktop/packages.x86_64 && -f rootfs/desktop/configure.sh ]] || die 'desktop profile sources not yet available'
for tool in pacman pacman-key unshare gpgconf flock; do command -v "$tool" >/dev/null || die "missing $tool"; done
cache_name=${MYOS_DESKTOP_CACHE_NAME:-desktop-cache}
[[ $cache_name =~ ^desktop-cache(-[A-Za-z0-9][A-Za-z0-9_-]{0,27})?$ ]] || die 'invalid desktop cache name'
cache="$project/out/demo/$cache_name"
for d in out out/demo "$cache"; do [[ ! -L $d && (! -e $d || -d $d) ]] || die "unsafe directory: $d"; done
mkdir -p -- "$cache"
exec 9<"$cache"
flock -n 9 || die 'another build is using the same desktop package cache'
compat=${MYOS_APP_COMPAT:-1}
case $compat in 0|1) ;; *) die 'MYOS_APP_COMPAT must be 0 or 1';; esac
compat_dir=rootfs/desktop/compatibility
network_file=rootfs/desktop/network/20-myos-virtio.network
[[ -f $network_file && ! -L $network_file ]] || die 'missing desktop network profile'
if [[ $compat == 1 ]]; then
  for source in "$compat_dir/packages.x86_64" "$compat_dir/configure.sh"; do
    [[ -f $source && ! -L $source ]] || die "missing compatibility profile: $source"
  done
fi
if [[ -n ${MYOS_APP_COMPAT_QA_DIR:-} ]]; then
  [[ ${MYOS_DESKTOP_ARTIFACT_NAME:-} == desktop-qa-apps && $compat == 1 ]] ||
    die 'app compatibility fixtures are allowed only in the separate desktop-qa-apps artifact'
  [[ ! -L $MYOS_APP_COMPAT_QA_DIR ]] || die 'unsafe app fixture source'
  fixture=$(realpath -e -- "$MYOS_APP_COMPAT_QA_DIR")
  [[ $fixture == "$project/out/app-compat/"fixtures.* && -d $fixture &&
     -f $fixture/.complete && -f $fixture/flatpak-repo/config ]] || die 'invalid app compatibility fixture'
  [[ -z $(find "$fixture" ! -type d ! -type f -print -quit) ]] || die 'unexpected special file in app compatibility fixture'
fi
work=$(mktemp -d -- "$project/out/demo/packages.XXXXXXXX")
export TMPDIR="$work" XDG_RUNTIME_DIR="$work"
mkdir -- "$work/keyring" "$work/hooks"
ns() { unshare --map-auto --map-root-user --mount -- "$@"; }
trap 'ns gpgconf --homedir "$work/keyring" --kill all >/dev/null 2>&1 || true' EXIT
cat > "$work/pacman.conf" <<CONF
[options]
Architecture = x86_64
ParallelDownloads = 8
SigLevel = Required DatabaseOptional
LocalFileSigLevel = Required
HookDir = $work/hooks
[core]
Server = https://archive.archlinux.org/repos/$snapshot/\$repo/os/\$arch
[extra]
Server = https://archive.archlinux.org/repos/$snapshot/\$repo/os/\$arch
CONF
ns pacman-key --gpgdir "$work/keyring" --init
ns pacman-key --gpgdir "$work/keyring" --populate archlinux
packages=()
read_packages() {
  local pkg
  while IFS= read -r pkg || [[ -n $pkg ]]; do
    [[ -z $pkg || $pkg == \#* ]] && continue
    [[ $pkg =~ ^[a-z0-9][a-z0-9._+-]*$ ]] || die "invalid package list entry: $pkg"
    packages+=("$pkg")
  done < "$1"
}
read_packages rootfs/desktop/packages.x86_64
if [[ $compat == 1 ]]; then read_packages "$compat_dir/packages.x86_64"; fi
(( ${#packages[@]} > 0 )) || die 'the desktop package list is empty'
# Full guest-only upgrade/install keeps the runtime coherent with the dated DBs.
ns pacman -Syu --needed --noconfirm --config "$work/pacman.conf" --root "$root" \
  --cachedir "$cache" --gpgdir "$work/keyring" --logfile "$work/package.log" -- "${packages[@]}"
ns pacman --config "$work/pacman.conf" --root "$root" -Q > "$manifest"
printf '%s\n' "$snapshot" > "${manifest%/*}/arch-snapshot"
if [[ -n ${MYOS_DESKTOP_PASSWORD_HASH_FILE:-} ]]; then
  password_file=$(realpath -e -- "$MYOS_DESKTOP_PASSWORD_HASH_FILE")
  [[ $password_file == "$project/out/"* && -f $password_file && ! -L $MYOS_DESKTOP_PASSWORD_HASH_FILE ]] || die 'credential must be a file in project out/'
  [[ $(stat -c '%a' -- "$password_file") == 600 ]] || die 'credential file must have mode 0600'
  export MYOS_DESKTOP_PASSWORD_HASH_FILE=$password_file
fi
ns bash rootfs/desktop/configure.sh "$root"
ns bash rootfs/desktop/audio/configure.sh "$root"
for rel in usr usr/lib usr/lib/systemd usr/lib/systemd/network; do
  [[ ! -L $root/$rel ]] || die "unexpected target symlink: $rel"
done
[[ ! -L $root/usr/lib/systemd/network/20-myos-virtio.network ]] || die 'unexpected guest network target symlink'
ns install -Dm0644 -- "$network_file" "$root/usr/lib/systemd/network/20-myos-virtio.network"
if [[ $compat == 1 ]]; then ns bash "$compat_dir/configure.sh" "$root"; fi
if [[ -n ${fixture:-} ]]; then
  ns bash -euc '
    fixture=$1; root=$2
    for rel in opt opt/myos-qa opt/myos-qa/app-compat; do [[ ! -L $root/$rel ]]; done
    dest="$root/opt/myos-qa/app-compat"
    [[ ! -e $dest ]]
    install -d -m0755 -- "$root/opt/myos-qa" "$dest"
    cp -R -- "$fixture"/. "$dest"
    find "$dest" -type d -exec chmod 0755 {} +
    find "$dest" -type f -exec chmod 0644 {} +
  ' _ "$fixture" "$root"
fi
