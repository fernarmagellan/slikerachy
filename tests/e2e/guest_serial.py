#!/usr/bin/env python3
"""Boot an offline QEMU guest and prove its real root serial shell and system API."""

import argparse
import errno
import json
import os
from pathlib import Path
import pty
import re
import secrets
import select
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
PROMPT = re.compile(rb'(?:^|\n)root@myos:~# ')
CONTROLS = re.compile(rb'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[PX^_].*?\x1b\\|[ -/]*[0-~])', re.DOTALL)
READ_LIMIT = 4 * 1024 * 1024


def normalize(data):
    return CONTROLS.sub(b"", data).replace(b"\r", b"")


class SerialSession:
    def __init__(self, launcher):
        self.data = bytearray()
        self.master, slave = pty.openpty()
        try:
            self.process = subprocess.Popen(
                launcher, cwd=ROOT, stdin=slave, stdout=slave, stderr=slave,
                start_new_session=True, close_fds=True,
            )
        except BaseException:
            os.close(self.master)
            raise
        finally:
            os.close(slave)

    def close(self):
        try:
            if self.process.poll() is None:
                # QEMU's stdio multiplexer consumes Ctrl-a x. Let the normal
                # launcher return and remove the overlay before signaling it.
                try:
                    os.write(self.master, b"\x01x")
                    self.process.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        os.killpg(self.process.pid, signal.SIGTERM)
                        self.process.wait(timeout=8)
                    except ProcessLookupError:
                        pass
                    except subprocess.TimeoutExpired:
                        os.killpg(self.process.pid, signal.SIGKILL)
                        self.process.wait(timeout=3)
        finally:
            os.close(self.master)

    def receive(self, deadline):
        wait = max(0, deadline - time.monotonic())
        if not select.select([self.master], [], [], wait)[0]:
            raise TimeoutError("guest serial deadline expired")
        try:
            data = os.read(self.master, 65536)
        except OSError as exc:
            if exc.errno != errno.EIO:
                raise
            return False
        if not data:
            return False
        if len(self.data) + len(data) > READ_LIMIT:
            raise RuntimeError("guest serial exceeded the bounded capture limit")
        self.data.extend(data)
        return True

    def expect(self, regex, offset, deadline, label):
        while True:
            match = regex.search(normalize(bytes(self.data[offset:])))
            if match:
                return match
            try:
                received = self.receive(deadline)
            except TimeoutError as exc:
                raise TimeoutError(f"timed out waiting for {label}") from exc
            if not received:
                raise RuntimeError(f"launcher exited before {label} (status={self.process.wait(timeout=2)})")

    def send(self, text):
        remaining = memoryview(text.encode("ascii") + b"\r")
        while remaining:
            remaining = remaining[os.write(self.master, remaining):]


def open_log(medium, accel):
    out = ROOT / "out"
    out.mkdir(mode=0o700, exist_ok=True)
    flags = os.O_DIRECTORY | os.O_NOFOLLOW
    out_fd = os.open(out, flags)
    try:
        try:
            os.mkdir("logs", mode=0o700, dir_fd=out_fd)
        except FileExistsError:
            pass
        logs_fd = os.open("logs", flags, dir_fd=out_fd)
        try:
            name = f"guest-serial-{medium}-{accel}-{secrets.token_hex(8)}.log"
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         mode=0o600, dir_fd=logs_fd)
        finally:
            os.close(logs_fd)
    finally:
        os.close(out_fd)
    return ROOT / "out/logs" / name, os.fdopen(fd, "w", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--medium", choices=("demo", "disk", "iso"), default="demo")
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--timeout", type=int, default=180, metavar="SECONDS")
    args = parser.parse_args()
    if not 15 <= args.timeout <= 600:
        parser.error("--timeout must be in the range 15..600 seconds")
    if os.geteuid() == 0:
        parser.error("run as a regular host user, never root")
    if args.medium == "demo":
        launcher = ["bash", "scripts/demo-boot.sh", f"--{args.accel}"]
    else:
        image = ROOT / "out/images" / ("myos.qcow2" if args.medium == "disk" else "myos.iso")
        if not image.is_file() or image.is_symlink():
            raise RuntimeError(f"BLOCKED: expected custom Core OS artifact {image}")
        launcher = ["bash", "scripts/vm.sh", args.medium, f"--{args.accel}"]
    if not (ROOT / launcher[1]).is_file():
        raise RuntimeError(f"BLOCKED: missing launcher {launcher[1]}")

    nonce = secrets.token_hex(16)
    marker = re.compile(rb'(?:^|\n)MYOS_E2E_' + nonce.encode() + rb'_(OK|FAIL)\n')
    if args.medium == "demo":
        firmware = r"grep -Eq '(^|[[:space:]])myos[.]demo=1([[:space:]]|$)' /proc/cmdline && "
    else:
        firmware = "test -d /sys/firmware/efi && "
    command = (
        "{ " + firmware +
        "test \"$(id -u)\" = 0 && test \"$(cat /proc/sys/kernel/hostname)\" = myos && "
        "grep -x 'ID=myos' /etc/os-release && "
        "grep -x systemd /proc/1/comm && "
        "systemd-detect-virt --vm && "
        "test \"$(printf '%s\\n' /sys/class/net/*)\" = /sys/class/net/lo && "
        "test \"$(systemctl show -p ActiveState --value myosd.service)\" = active && "
        "test \"$(systemctl show -p User --value myosd.service)\" = myosd && "
        "daemon_pid=$(systemctl show -p MainPID --value myosd.service) && "
        "test \"$(stat -c %u /proc/\"$daemon_pid\")\" = \"$(id -u myosd)\" && "
        "test \"$(id -u myosd)\" -ne 0 && "
        "busctl --system status org.myos && "
        "journalctl -b -o short-monotonic --no-pager _PID=1 -n 20 && "
        "journalctl -u myosd --no-pager -n 2 && "
        "status_json=$(myosctl status --json) && "
        "printf 'MYOS_E2E_STATUS %s\\n' \"$status_json\" && myosctl system info --json && "
        "myosctl memory info --json && "
        f"printf 'MYOS_E2E_%s_OK\\n' '{nonce}'; "
        f"}} </dev/null || printf 'MYOS_E2E_%s_FAIL\\n' '{nonce}'"
    )
    deadline = time.monotonic() + args.timeout
    session = SerialSession(launcher)
    try:
        session.expect(PROMPT, 0, deadline, "the interactive root@myos login prompt")
        offset = len(session.data)
        session.send(command)
        result = session.expect(marker, offset, deadline, "the guest-generated identity/IPC result")
        if result.group(1) != b"OK":
            raise RuntimeError("the guest shell ran the checks but reported a failure")
        session.expect(PROMPT, offset, deadline, "the prompt after executing the guest command")
        status_lines = re.findall(rb'(?:^|\n)MYOS_E2E_STATUS (\{[^\n]*\})\n',
                                  normalize(bytes(session.data[offset:])))
        if len(status_lines) != 1:
            raise RuntimeError("missing or repeated CLI status JSON")
        status = json.loads(status_lines[0])
        if status.get("os_id") != "myos" or status.get("api_major") != 1:
            raise RuntimeError(f"unexpected Core OS system API identity: {status}")
        session.send("systemctl poweroff")
        while session.receive(deadline):
            pass
        if session.process.wait(timeout=5) != 0:
            raise RuntimeError(f"guest launcher returned {session.process.returncode}")
        shutdown = normalize(bytes(session.data[offset:]))
        if b"reboot: Power down" not in shutdown:
            raise RuntimeError("guest did not confirm kernel poweroff on serial")
    finally:
        session.close()
        transcript = normalize(bytes(session.data)).decode(errors="replace").rstrip()
        log_path, log = open_log(args.medium, args.accel)
        with log:
            print(transcript, file=log)
        print(transcript)
        print(f"Serial transcript: {log_path}")
    print(f"PASS: {args.medium} {args.accel}; real guest root shell, systemd PID 1 and system-bus CLI")
    if args.medium == "demo":
        print("NOT TESTED: UEFI, persistent installation, or live ISO")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
