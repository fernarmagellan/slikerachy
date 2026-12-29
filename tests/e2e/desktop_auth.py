#!/usr/bin/env python3
"""Independently verify the default desktop and non-root PAM/seat behavior."""

import argparse
import os
from pathlib import Path
import re
import stat
import tempfile
import time

from desktop_graphics import Qmp, USER, assertion
from guest_serial import ROOT, SerialSession

LOGIN_PROMPT = re.compile(rb"(?:^|\n)[^\n]{0,80}login: ?")
PASSWORD_PROMPT = re.compile(rb"Password: ?")
USER_PROMPT = re.compile(rb"(?:^|\n)[^\n]{0,100}[$] ")


def read_fixture(path, out):
    actual = path.resolve(strict=True)
    if not actual.is_relative_to(out):
        raise RuntimeError("credential fixture must be under project out/")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError("credential fixture must be an owned private regular file (0600)")
        payload = stream.read(66)
    if not re.fullmatch(rb"[A-Za-z0-9_-]{1,64}\n?", payload):
        raise RuntimeError("unsupported disposable guest test credential")
    return payload.rstrip(b"\n").decode("ascii")


def check(password, accel, deadline, directory):
    launcher = ["bash", "scripts/desktop-vm.sh", f"--{accel}", "--offscreen", "--qmp-dir", str(directory)]
    session = SerialSession(launcher)
    qmp = None
    try:
        qmp = Qmp(directory, deadline)
        session.expect(LOGIN_PROMPT, 0, deadline, "a real serial login prompt")
        offset = len(session.data)
        session.send(USER)
        session.expect(PASSWORD_PROMPT, offset, deadline, "PAM password challenge")
        offset = len(session.data)
        session.send(password)
        session.expect(USER_PROMPT, offset, deadline, "the authenticated non-root shell")
        assertion(
            session,
            'test "$(id -un)" = myos-user && test "$(id -u)" -ne 0 && '
            'grep -qx ID=myos /etc/os-release && grep -qx systemd /proc/1/comm && '
            'test -d /sys/firmware/efi && systemd-detect-virt --vm >/dev/null && '
            'test "$(printf \'%s\\n\' /sys/class/net/*)" = /sys/class/net/lo && '
            'test "$(systemctl get-default)" = graphical.target && '
            'systemctl is-active --quiet graphical.target && systemctl is-active --quiet greetd.service && '
            'test "$(systemctl is-enabled myos-demo-serial.service 2>/dev/null)" = masked && '
            '! pgrep -x Hyprland >/dev/null',
            deadline,
            "offline Core OS UEFI, graphical default, greetd active, demo root shell masked, no autologin",
        )
        qmp.type(USER)
        qmp.key("ret")
        qmp.type(password)
        qmp.key("ret")
        find_session = (
            "s=$(loginctl list-sessions --no-legend | "
            "awk '$3==\"myos-user\" && $4==\"seat0\" {print $1; exit}')"
        )
        assertion(
            session,
            find_session + '; n=0; while [ -z "$s" ] && [ "$n" -lt 50 ]; do '
            'sleep 1; n=$((n+1)); ' + find_session + '; done; '
            'test -n "$s" && '
            'test "$(loginctl show-session "$s" -p Name --value)" = myos-user && '
            'test "$(loginctl show-session "$s" -p Seat --value)" = seat0 && '
            'test "$(loginctl show-session "$s" -p Remote --value)" = no && '
            'test "$(loginctl show-session "$s" -p Active --value)" = yes && '
            'test "$(loginctl show-session "$s" -p Class --value)" = user && '
            'test "$(loginctl show-session "$s" -p Service --value)" = greetd && '
            'i=0; while ! pgrep -u "$(id -u)" -x Hyprland >/dev/null && [ "$i" -lt 25 ]; do '
            'sleep 1; i=$((i+1)); done; '
            'pgrep -u "$(id -u)" -x Hyprland >/dev/null && ! pgrep -u 0 -x Hyprland >/dev/null',
            deadline,
            "guest keyboard authentication created a local active non-root greetd/PAM seat and Hyprland",
        )
    finally:
        if qmp is not None:
            qmp.close()
        session.close()
        # No transcript is retained from authentication runs. A guest could
        # have echoed terminal input despite displaying an apparent password prompt.
        session.data.clear()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--password-file", required=True, type=Path, help="disposable guest test credential file")
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    if not 30 <= args.timeout <= 600 or os.geteuid() == 0:
        parser.error("run as a regular host user, with timeout in 30..600 seconds")
    out = ROOT / "out"
    if not out.is_dir() or out.is_symlink():
        parser.error("missing regular project out/ directory")
    try:
        password = read_fixture(args.password_file, out)
        with tempfile.TemporaryDirectory(prefix="desktop-auth.", dir=out) as directory:
            check(password, args.accel, time.monotonic() + args.timeout, Path(directory))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"FAIL: desktop IAM acceptance: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
