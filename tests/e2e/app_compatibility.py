#!/usr/bin/env python3
"""Use the real offline QA guest to validate Firefox and isolated Linux apps."""

import argparse
import os
from pathlib import Path
import re
import secrets
import tempfile
import time

from desktop_auth import LOGIN_PROMPT, PASSWORD_PROMPT, USER_PROMPT, read_fixture
from desktop_graphics import Qmp, USER, assertion
from guest_serial import ROOT, SerialSession

FIXTURE = "/opt/myos-qa/app-compat"
ALPINE = "alpine-minirootfs-3.25.1-x86_64.tar.gz"
ALPINE_KEY = "0482D84022F52DF1C4E7CD43293ACD0907D9495A"
FLATPAK_REMOTE = "myos-fixture"


def browser(session, qmp, password, deadline):
    qmp.type(USER)
    qmp.key("ret")
    qmp.type(password)
    qmp.key("ret")
    prepare = (
        'export XDG_CURRENT_DESKTOP=Hyprland XDG_RUNTIME_DIR="/run/user/$(id -u)"; '
        'export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"; '
        'update() { '
        'w=$(find "$XDG_RUNTIME_DIR" -maxdepth 1 -name "wayland-*" -type s -printf "%f\\n" | head -n1); '
        'h=$(hyprctl -j instances 2>/dev/null | python -c \'import json,sys; print(next(i["instance"] for i in json.load(sys.stdin)))\' 2>/dev/null); '
        '}; update; n=0; while { [ -z "$w" ] || [ -z "$h" ]; } && [ "$n" -lt 45 ]; do '
        'sleep 1; n=$((n+1)); update; done; '
        'test -n "$w" && test -n "$h" && export WAYLAND_DISPLAY="$w" HYPRLAND_INSTANCE_SIGNATURE="$h" && '
    )
    assertion(
        session,
        prepare + 'pacman -Q firefox >/dev/null && test "$(xdg-settings get default-web-browser)" = firefox.desktop && '
        'for type in x-scheme-handler/http x-scheme-handler/https text/html application/xhtml+xml; do '
        'test "$(xdg-mime query default "$type")" = firefox.desktop || exit 1; done',
        deadline, "packaged Firefox is the XDG default for HTTP, HTTPS, HTML and XHTML",
    )
    title = "MyosBrowserProbe" + secrets.token_hex(6)
    client = (
        'import json,sys; assert any(c["class"].casefold() in {"firefox","org.mozilla.firefox"} '
        'and not c["xwayland"] and sys.argv[1] in c["title"] for c in json.load(sys.stdin))'
    )
    assertion(
        session,
        prepare +
        'page=$(mktemp --suffix=.html) && '
        f"printf '<!doctype html><title>%s</title><p>Core OS Firefox QA</p>\\n' '{title}' > \"$page\" && "
        '(xdg-open "$page" >/dev/null 2>&1 &) && '
        f'visible() {{ hyprctl -j clients | python -c \'{client}\' \'{title}\' 2>/dev/null; }}; '
        'n=0; while ! visible && [ "$n" -lt 45 ]; do sleep 1; n=$((n+1)); done; '
        'visible && pgrep -u "$(id -u)" -x firefox >/dev/null',
        deadline, "real XDG default opened an offline HTML page in a native Wayland Firefox window",
    )


def compatibility(session, deadline):
    assertion(
        session,
        'pacman -Q flatpak podman distrobox >/dev/null && '
        'flatpak --version >/dev/null && distrobox --version >/dev/null && '
        'test "$(podman info --format \'{{.Host.Security.Rootless}}\')" = true && '
        'for map in /etc/subuid /etc/subgid; do '
        "awk -F: '$1==\"myos-user\" && $3>=65536 { ok=1 } END{exit !ok}' \"$map\" || exit 1; done",
        deadline, "guest packages present and Podman actually rootless with subordinate mappings",
    )
    assertion(
        session,
        f'set -o pipefail; cd "{FIXTURE}" && '
        f'sha256sum --strict -c "{ALPINE}.sha256" >/dev/null && '
        f'gpgv --status-fd=1 --keyring "$PWD/alpine.gpg" "{ALPINE}.asc" "{ALPINE}" 2>/dev/null | '
        f"awk '$2==\"VALIDSIG\" && ($3==\"{ALPINE_KEY}\" || $12==\"{ALPINE_KEY}\") {{ok=1}} END{{exit !ok}}'",
        deadline, "Alpine miniroot independently matched SHA-256 and pinned upstream signature in guest",
    )
    assertion(
        session,
        f'podman import "{FIXTURE}/{ALPINE}" localhost/myos-qa-alpine:3.25.1 >/dev/null && '
        'answer=$(podman run --rm --pull=never --network=none --cap-drop=all '
        '--security-opt=no-new-privileges localhost/myos-qa-alpine:3.25.1 '
        "/bin/busybox sh -c 'cat /etc/alpine-release; /bin/busybox echo MYOS_ALPINE_OK') && "
        'test "$answer" = "$(printf \'3.25.1\\nMYOS_ALPINE_OK\')"',
        deadline, "actual Alpine userland ran under rootless Podman without fetching or networking",
    )
    assertion(
        session,
        'printf "%s\\n" fixture > "$HOME/myos-compat-private" && '
        'export XDG_RUNTIME_DIR="/run/user/$(id -u)" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus"; '
        f'flatpak --user remote-add --if-not-exists --gpg-import="{FIXTURE}/flatpak-fixture.gpg" '
        f'"{FLATPAK_REMOTE}" "file://{FIXTURE}/flatpak-repo" && '
        f'flatpak --user install --noninteractive -y "{FLATPAK_REMOTE}" org.myos.CompatRuntime//1 org.myos.CompatProbe//1 && '
        'answer=$(flatpak run --user org.myos.CompatProbe) && test "$answer" = MYOS_FLATPAK_SANDBOX_OK',
        deadline, "signed local Flatpak app ran in the user sandbox and could not see the private home sentinel",
    )
    print("NOT TESTED: remote Flathub apps or Distrobox container initialization/entry")


def check(password, artifact, accel, features, deadline, directory):
    runner = ["env", f"MYOS_DESKTOP_ARTIFACT_NAME={artifact}", "bash", "scripts/desktop-vm.sh",
              f"--{accel}", "--offscreen", "--qmp-dir", str(directory)]
    session = SerialSession(runner)
    qmp = None
    try:
        qmp = Qmp(directory, deadline)
        session.expect(LOGIN_PROMPT, 0, deadline, "authenticated QA guest serial getty")
        pos = len(session.data)
        session.send(USER)
        session.expect(PASSWORD_PROMPT, pos, deadline, "PAM password prompt")
        pos = len(session.data)
        session.send(password)
        session.expect(USER_PROMPT, pos, deadline, "the non-root guest session prompt")
        assertion(
            session,
            'test "$(id -un)" = myos-user && test "$(id -u)" -ne 0 && '
            'grep -qx ID=myos /etc/os-release && systemd-detect-virt --vm >/dev/null && '
            'test "$(printf \'%s\\n\' /sys/class/net/*)" = /sys/class/net/lo',
            deadline, "genuine offline Core OS guest as ordinary user, no attached NIC",
        )
        if features in ("firefox", "all"):
            browser(session, qmp, password, deadline)
        if features in ("compat", "all"):
            compatibility(session, deadline)
    finally:
        if qmp:
            qmp.close()
        session.close()
        session.data.clear()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", required=True, help="desktop QA artifact name inside out/demo/")
    parser.add_argument("--password-file", required=True, type=Path)
    parser.add_argument("--features", choices=("all", "firefox", "compat"), default="all")
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--timeout", type=int, default=230)
    args = parser.parse_args()
    if not re.fullmatch(r"desktop-[a-z0-9][a-z0-9-]{0,31}", args.artifact) or re.search(r"personal", args.artifact):
        parser.error("use a separately named disposable desktop QA artifact")
    if not 30 <= args.timeout <= 600 or os.geteuid() == 0:
        parser.error("run as a normal user with a timeout of 30..600 seconds")
    out = ROOT / "out"
    image = out / "demo" / args.artifact / "myos-desktop.qcow2"
    if not image.is_file() or image.is_symlink() or out.is_symlink():
        parser.error("the signed-input QA desktop artifact is not available")
    try:
        password = read_fixture(args.password_file, out)
        with tempfile.TemporaryDirectory(prefix="app-qa.", dir=out) as directory:
            check(password, args.artifact, args.accel, args.features, time.monotonic() + args.timeout, Path(directory))
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"FAIL: offline desktop compatibility: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
