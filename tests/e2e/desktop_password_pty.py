#!/usr/bin/env python3
"""Run the production password prompt against an inert, isolated test builder."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from guest_serial import ROOT, SerialSession

START = b"Guest password (hidden): "
REPEAT = b"Repeat guest password (hidden): "
SHORT = "Use 12–128 characters. Try again.".encode()
MISMATCH = b"Passwords did not match. Try again."
CANCEL = b"Desktop setup canceled."
VALID = "Only-Fixture!Password-73"
OTHER = "Only-Fixture!Mismatch-94"
BAD = "TooShort7"
BUILDER = r"""#!/usr/bin/env bash
set -euo pipefail
[[ $MYOS_DESKTOP_PERSONAL == 1 && $MYOS_DESKTOP_ARTIFACT_NAME == desktop-apps ]]
[[ $(stat -c '%a' -- "$MYOS_DESKTOP_PASSWORD_HASH_FILE") == 600 ]]
test -z "${password+x}" && test -z "${confirm+x}"
cp -- "$MYOS_DESKTOP_PASSWORD_HASH_FILE" out/builder-input-hash
mkdir "out/demo/$MYOS_DESKTOP_ARTIFACT_NAME"
: > "out/demo/$MYOS_DESKTOP_ARTIFACT_NAME/myos-desktop.qcow2"
: > "out/demo/$MYOS_DESKTOP_ARTIFACT_NAME/.personal-provisioned"
printf 'INERT_BUILDER_RECEIVED_HASH\n'
"""


def fixture(path):
    scripts = path / "scripts"
    scripts.mkdir()
    shutil.copyfile(ROOT / "scripts/desktop-provision.sh", scripts / "desktop-provision.sh")
    (scripts / "desktop-image.sh").write_text(BUILDER)
    (path / "out/demo/current").mkdir(parents=True)
    (path / "out/demo/desktop").mkdir()
    (path / "out/demo/desktop/myos-desktop.qcow2").write_bytes(b"existing artifact")
    inputs = path / "out/helper/demo"
    inputs.mkdir(parents=True)
    for file in ("Arch-Linux-x86_64-cloudimg-20261215.640028.qcow2",
                 "Arch-Linux-x86_64-cloudimg-20261215.640028.qcow2.sig",
                 "arch-boxes.gpg"):
        (inputs / file).touch()


def run(directory, cancel):
    fixture(directory)
    launcher = ["env", "DESKTOP_ARTIFACT_NAME=desktop-apps", "bash", str(directory / "scripts/desktop-provision.sh")]
    s = SerialSession(launcher)
    deadline = time.monotonic() + 14
    pos = 0
    fixture_passwords = (VALID, OTHER, BAD)

    def expect(text):
        nonlocal pos
        s.expect(re.compile(re.escape(text)), pos, deadline, "the expected password flow output")
        # Advance only past the matching output, not past the next prompt
        # when both are delivered in the same PTY buffer.
        pos = bytes(s.data).index(text, pos) + len(text)

    try:
        expect(START)
        if cancel:
            os.write(s.master, b"\x04")
            expect(CANCEL)
        else:
            s.send(BAD)
            expect(SHORT)
            expect(START)
            s.send(VALID)
            expect(REPEAT)
            s.send(OTHER)
            expect(MISMATCH)
            expect(START)
            s.send(VALID)
            expect(REPEAT)
            s.send(VALID)
            expect(b"INERT_BUILDER_RECEIVED_HASH")
        while s.receive(deadline):
            pass
        code = s.process.wait(timeout=2)
        if any(password.encode() in s.data for password in fixture_passwords):
            raise RuntimeError("a synthetic secret was echoed by the production prompt")
        if (code != 0) != cancel:
            raise RuntimeError(f"unexpected prompt exit status {code}")
        if list((directory / "out").glob("desktop-login.*")):
            raise RuntimeError("production wrapper did not clean the hash scratch directory")
        hashed_input = directory / "out/builder-input-hash"
        image = directory / "out/demo/desktop-apps/myos-desktop.qcow2"
        if (directory / "out/demo/desktop/myos-desktop.qcow2").read_bytes() != b"existing artifact":
            raise RuntimeError("named provisioning changed the existing default image")
        if cancel:
            if hashed_input.exists() or image.exists():
                raise RuntimeError("EOF unexpectedly invoked builder")
        else:
            actual = hashed_input.read_text().strip()
            pattern = re.fullmatch(r"\$6\$([./0-9A-Za-z]{1,16})\$[./0-9A-Za-z]{86}", actual)
            if not image.is_file() or not pattern:
                raise RuntimeError("inert builder did not receive the expected profile/hash")
            expected = subprocess.run(["openssl", "passwd", "-6", "-salt", pattern[1], "-stdin"],
                                      input=VALID + "\n", text=True, capture_output=True, check=True, timeout=5)
            if expected.stdout.strip() != actual:
                raise RuntimeError("wrapper did not hash the confirmed test password")
    finally:
        s.close()
        s.data.clear()


def main():
    out = ROOT / "out"
    if not out.is_dir() or out.is_symlink() or os.geteuid() == 0:
        raise RuntimeError("need owned project out/ and a regular host user")
    with tempfile.TemporaryDirectory(prefix="desktop-password-pty.", dir=out) as scratch:
        base = Path(scratch)
        for name, cancel in (("retry", False), ("eof", True)):
            case = base / name
            case.mkdir()
            run(case, cancel)
    print("PASS: actual password PTY retried short and mismatched input; accepted confirmed secret without echo")
    print("PASS: actual EOF canceled before builder; successful build fixture received a private SHA-512 hash only; existing default slot untouched")


if __name__ == "__main__":
    main()
