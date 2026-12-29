#!/usr/bin/env bash
# Desktop-profile applicator, invoked by the separate image builder in its
# mapped-root user namespace. Never run on the base/demo or installed host.
set +x
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
project=$(cd -- "$here/../.." && pwd -P)
die() { printf 'desktop-profile: %s\n' "$*" >&2; exit 1; }
(( EUID == 0 )) || die 'requires mapped root inside the desktop build user namespace'
awk '$1==0 && $2>0 { ok=1 } END { exit !ok }' /proc/self/uid_map ||
  die 'refusing to run as real host root'
(( $# == 1 )) || die 'usage: configure.sh TARGET_ROOT'
case ${MYOS_DESKTOP_PREVIEW:-0} in 0|1|online) ;; *) die 'expected preview mode 0, 1 or online';; esac
if [[ ${MYOS_DESKTOP_PREVIEW:-0} != 0 && -n ${MYOS_DESKTOP_PASSWORD_HASH_FILE:-} ]]; then
  die 'preview cannot use a password or password hash'
fi
target=$(realpath -e -- "$1")
[[ $target == "$project/out/demo/uefi-image."*/root && -d $target/etc && -d $target/usr ]] ||
  die 'expected a private desktop build work tree'
[[ -f $target/etc/passwd && ! -L $target/etc/passwd && -f $target/etc/shadow &&
   ! -L $target/etc/shadow ]] || die 'unsafe or incomplete target account files'
for rel in etc etc/greetd etc/myos etc/myos/desktop etc/xdg usr usr/local usr/local/bin home; do
  [[ ! -L $target/$rel ]] || die "unexpected target symlink: $rel"
done
for command in Hyprland start-hyprland greetd tuigreet foot waybar wofi firefox xdg-settings xdg-mime; do
  [[ -x $target/usr/bin/$command ]] || die "signed target package did not provide $command"
done
for file in "$target/etc/greetd/config.toml" "$target/usr/local/bin/myos-wayland-session"             "$target/etc/myos/desktop/"{hyprland.lua,hyprland.conf,waybar.jsonc,waybar.css}; do
  [[ ! -L $file ]] || die "unexpected target file symlink: $file"
done
browser_entry="$target/usr/share/applications/firefox.desktop"
[[ -f $browser_entry && ! -L $browser_entry ]] || die 'signed Firefox desktop entry missing'
for mime in x-scheme-handler/http x-scheme-handler/https text/html application/xhtml+xml; do
  awk -F '[=;]' -v wanted="$mime" '$1=="MimeType" {
    for (i=2; i<=NF; ++i) if ($i==wanted) found=1
  } END { exit !found }' "$browser_entry" || die "Firefox desktop entry lacks $mime"
done
xdg_default="$target/etc/xdg/hyprland-mimeapps.list"
[[ ! -e $xdg_default && ! -L $xdg_default ]] || die 'unexpected pre-existing Hyprland MIME defaults'
install -Dm0644 -- "$here/hyprland-mimeapps.list" "$xdg_default"
if [[ ! -e $target/etc/xdg/mimeapps.list && ! -L $target/etc/xdg/mimeapps.list ]]; then
  install -Dm0644 -- "$here/hyprland-mimeapps.list" "$target/etc/xdg/mimeapps.list"
fi
install -Dm0644 -- "$here/greetd.toml" "$target/etc/greetd/config.toml"
install -Dm0755 -- "$here/myos-wayland-session" "$target/usr/local/bin/myos-wayland-session"
for rel in usr/local/share usr/local/share/applications; do
  [[ ! -L $target/$rel ]] || die "unsafe Settings install directory: $rel"
done
for rel in usr/local/bin/slikerachy-settings usr/local/share/applications/slikerachy-settings.desktop; do
  [[ ! -e $target/$rel && ! -L $target/$rel ]] || die "unexpected existing Settings file: $rel"
done
install -Dm0755 -- "$here/settings/slikerachy-settings" "$target/usr/local/bin/slikerachy-settings"
install -Dm0644 -- "$here/settings/slikerachy-settings.desktop" "$target/usr/local/share/applications/slikerachy-settings.desktop"
for file in hyprland.lua hyprland.conf waybar.jsonc waybar.css; do
  install -Dm0644 -- "$here/$file" "$target/etc/myos/desktop/$file"
done
if ! grep -q '^myos-user:' "$target/etc/passwd"; then
  useradd --root "$target" --create-home --user-group --shell /bin/bash myos-user
else
  die 'desktop account unexpectedly already exists in fresh image'
fi
if [[ -n ${MYOS_DESKTOP_PASSWORD_HASH_FILE:-} ]]; then
  hash_file=$(realpath -e -- "$MYOS_DESKTOP_PASSWORD_HASH_FILE")
  [[ $hash_file == "$project/out/"* && -f $hash_file && ! -L $MYOS_DESKTOP_PASSWORD_HASH_FILE &&
    $(stat -c %a -- "$hash_file") == 600 ]] || die 'unsafe desktop credential file'
  IFS= read -r hash <"$hash_file"
  [[ $hash =~ ^\$6\$[./0-9A-Za-z]{1,16}\$[./0-9A-Za-z]{86}$ ]] ||
    die 'expected a SHA-512 crypt hash (openssl passwd -6)'
  printf 'myos-user:%s\n' "$hash" | chpasswd --encrypted --root "$target"
  unset hash
fi
# The isolated demo root shell must not leak into this authenticated profile.
systemctl --root="$target" disable myos-demo-serial.service 2>/dev/null || true
demo_unit="$target/etc/systemd/system/myos-demo-serial.service"
if [[ -f $demo_unit && ! -L $demo_unit ]]; then
  cmp -s -- "$demo_unit" "$project/rootfs/demo/myos-demo-serial.service" ||
    die 'unexpected demo serial unit in the desktop build tree'
  rm -- "$demo_unit"
fi
systemctl --root="$target" mask myos-demo-serial.service
systemctl --root="$target" unmask serial-getty@ttyS0.service
systemctl --root="$target" enable serial-getty@ttyS0.service greetd.service
systemctl --root="$target" set-default graphical.target
if [[ ${MYOS_DESKTOP_PREVIEW:-0} != 0 ]]; then
  "$here/enable-preview.sh" "$target"
fi
