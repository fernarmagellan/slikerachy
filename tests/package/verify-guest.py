#!/usr/bin/env python3
"""Run signed package transactions on a disposable offline Core OS demo VM."""

import argparse
import importlib.util
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
PASS_LINE = b"PASS myos-package-test signature-rejection preview install upgrade remove"
SPEC = importlib.util.spec_from_file_location("guest_serial", ROOT / "tests/e2e/guest_serial.py")
assert SPEC is not None and SPEC.loader is not None
SERIAL = importlib.util.module_from_spec(SPEC)
sys.dont_write_bytecode = True
SPEC.loader.exec_module(SERIAL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture_iso", type=Path)
    parser.add_argument("fingerprint")
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    if os.geteuid() == 0 or not 15 <= args.timeout <= 600:
        parser.error("run as unprivileged host user; timeout must be 15..600 seconds")
    if not re.fullmatch(r"[0-9A-F]{40}", args.fingerprint):
        parser.error("supply the independently recorded 40-character key fingerprint")
    fixture = args.fixture_iso.absolute()
    allowed = ROOT / "out/package-test"
    if (fixture.parent != allowed or fixture != fixture.resolve()
            or fixture.suffix != ".iso" or not fixture.is_file()):
        parser.error("expected a regular project-local out/package-test/*.iso")

    nonce = secrets.token_hex(16)
    marker = re.compile(rb'(?:^|\n)MYOS_PACKAGE_' + nonce.encode() + rb'_(OK|FAIL)\n')
    command = (
        "{ grep -x 'ID=myos' /etc/os-release && grep -x systemd /proc/1/comm && "
        "test \"$(printf '%s\\n' /sys/class/net/*)\" = /sys/class/net/lo && "
        "test -b /dev/sr0 && mkdir /run/myos-package-fixture && "
        "mount -t iso9660 -o ro,nosuid,nodev,noexec /dev/sr0 /run/myos-package-fixture && "
        "findmnt -no OPTIONS /run/myos-package-fixture | grep -Eq '(^|,)ro(,|$)' && "
        "bash /run/myos-package-fixture/guest-transactions.sh "
        f"/run/myos-package-fixture/fixture {args.fingerprint} && "
        f"printf 'MYOS_PACKAGE_%s_OK\\n' '{nonce}'; "
        f"}} </dev/null || printf 'MYOS_PACKAGE_%s_FAIL\\n' '{nonce}'"
    )
    deadline = time.monotonic() + args.timeout
    session = SERIAL.SerialSession(
        ["bash", "scripts/demo-boot.sh", f"--{args.accel}", "--package-test-iso", str(fixture)]
    )
    try:
        session.expect(SERIAL.PROMPT, 0, deadline, "test-only Core OS serial shell")
        offset = len(session.data)
        session.send(command)
        result = session.expect(marker, offset, deadline, "guest package test result")
        output = SERIAL.normalize(bytes(session.data[offset:])).splitlines()
        if result.group(1) != b"OK" or PASS_LINE not in output:
            raise RuntimeError("the disposable guest reported package test failure")
        print(PASS_LINE.decode())
    finally:
        if session.process.poll() is None:
            try:
                session.send("systemctl poweroff")
                shutdown = time.monotonic() + 15
                while session.process.poll() is None and session.receive(shutdown):
                    pass
                session.process.wait(timeout=2)
            except (OSError, TimeoutError, subprocess.TimeoutExpired):
                pass
        session.close()
        path, log = SERIAL.open_log("package-demo", args.accel)
        with log:
            log.write(SERIAL.normalize(bytes(session.data)).decode("utf-8", errors="replace"))
        print(f"Serial log: {path}", file=sys.stderr)


if __name__ == "__main__":
    main()
