#!/usr/bin/env python3
"""Verify the offline desktop preview boots into Wayland with no login input."""

import argparse
import hashlib
from pathlib import Path
import os
import re
import signal
import subprocess
import tempfile
import time

from desktop_graphics import Qmp
from guest_serial import ROOT, SerialSession, normalize

READY = re.compile(
    rb"(?m)^[^\n]{0,180}\b(?P<report>"
    rb"MYOS_PREVIEW_READY id=myos user=myos-user root_locked=yes serial_root=masked "
    rb"network=loopback hyprland=wayland monitor=active foot=native waybar=running"
    rb"|MYOS_PREVIEW_PROOF_FAILED step=[a-z_]+)[ \t]*$"
)
FIRST_WITNESS = re.compile(READY.pattern + rb"|^[^\n]{0,180}\bMYOS_PREVIEW_PROOF_BEGIN[ \t]*$")
UNSAFE_DEVICES = re.compile(r'(?i)dev:\s*(?:[\w.-]*(?:virtio-9p|virtio-fs|vhost-user-fs|vfio-|usb-host|virtio-net|vmxnet|e1000|rtl8139))')


def need(test, message):
    if not test:
        raise RuntimeError(message)


def guard(accel, extra, additions, expected):
    env = dict(os.environ, NETWORK="off", PERSIST="no")
    env.pop("MYOS_DESKTOP_ARTIFACT_NAME", None)
    env.update(additions)
    result = subprocess.run(
        ["bash", "scripts/desktop-vm.sh", "--preview", f"--{accel}", "--offscreen", *extra],
        cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=6,
    )
    need(result.returncode != 0 and expected in result.stdout,
         f"preview launcher did not immediately reject {extra or list(additions)}")


def attachment(qmp, image, *, online=False):
    out = ROOT / "out/demo"
    drives = qmp.call("query-block")
    inserted = [item["inserted"] for item in drives if "inserted" in item]
    guest = [drive for drive in inserted if Path(drive["file"]).name == "session.qcow2"]
    need(len(guest) == 1, "guest must have exactly one disposable writable disk")
    overlay = Path(guest[0]["file"])
    need(overlay.parent.parent == out and overlay.parent.name.startswith("desktop-vm."),
         "guest overlay not in the private temporary project namespace")
    need(overlay.stat().st_mode & 0o777 == 0o600 and overlay.parent.stat().st_mode & 0o777 == 0o700,
         "guest overlay or parent has unexpected permissions")
    metadata = guest[0]["image"]
    backing = metadata.get("full-backing-filename") or metadata.get("backing-filename")
    need(backing is not None and Path(backing).resolve() == image,
         "guest overlay does not reference only the nominated preview image")
    other = [Path(drive["file"]) for drive in inserted if drive is not guest[0]]
    need(len(other) == 2 and {path.name for path in other} == {"OVMF_CODE.4m.fd", "VARS.fd"}
         and overlay.parent / "VARS.fd" in other, "unexpected additional block devices")
    qtree = qmp.call("human-monitor-command", **{"command-line": "info qtree"})
    need("virtio-vga-gl" in qtree, "no accelerated virtual display found")
    if online:
        need(len(re.findall(r"(?m)^\s*dev:\s*virtio-net-pci\b", qtree)) == 1,
             "online preview must have exactly one VirtIO NIC")
        qtree = re.sub(r"(?m)^\s*dev:\s*virtio-net-(?:pci|device)\b[^\n]*", "", qtree)
        net = qmp.call("human-monitor-command", **{"command-line": "info network"})
        forwarding = qmp.call("human-monitor-command", **{"command-line": "info usernet"})
        need("type=user" in net and "myos-net" in net and not re.search(r"(?i)host_forward|hostfwd|guestfwd", forwarding),
             "online preview must use outbound user NAT without port forwarding")
    need(not UNSAFE_DEVICES.search(qtree), "guest has additional network, host filesystem, or device passthrough")
    return overlay


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(accel, timeout, image, directory):
    deadline = time.monotonic() + timeout
    args = ["env", "-u", "MYOS_DESKTOP_ARTIFACT_NAME", "NETWORK=off", "PERSIST=no",
            "bash", "scripts/desktop-vm.sh", "--preview", f"--{accel}", "--offscreen",
            "--qmp-dir", str(directory)]
    before = checksum(image)
    launched = time.monotonic()
    session = SerialSession(args)
    overlay = None
    qmp = None
    try:
        qmp = Qmp(directory, deadline)
        if accel == "kvm":
            need(qmp.call("query-kvm")["enabled"], "QEMU did not use KVM")
        overlay = attachment(qmp, image)
        # Until the witness is seen, no serial data and no input commands are
        # ever sent. The private QMP commands above only inspect VM topology.
        witness = session.expect(FIRST_WITNESS, 0, deadline, "the first live guest preview report")
        if witness.group("report") is None:
            print("OBSERVED: guest preview witness started over the console; no input sent", flush=True)
            witness = session.expect(READY, 0, deadline, "actual desktop readiness with no login input")
        report = witness.group("report").decode("ascii")
        need(report.startswith("MYOS_PREVIEW_READY "), report)
        print(report)
        print(f"PASS: no keyboard/serial input; live guest Wayland, monitor, native Foot and Waybar ({time.monotonic() - launched:.1f}s)")
        print("PASS: non-root preview, locked root, rescue root masked, offline disposable QEMU topology")
    except (OSError, RuntimeError, KeyError) as exc:
        lines = normalize(bytes(session.data)).decode("utf-8", errors="replace").splitlines()
        noteworthy = re.compile(r"(?i)MYOS_PREVIEW|preview|fail|greetd|login|ttyS0|hypr|foot|waybar|session")
        helpful = [line for line in lines if noteworthy.search(line)]
        for line in (helpful or lines[-20:])[-25:]:
            print(line[:320])
        raise RuntimeError(str(exc)) from None
    finally:
        try:
            if qmp is not None:
                try:
                    qmp.call("quit")
                except (OSError, RuntimeError):
                    pass
                qmp.close()
            if session.process.poll() is None:
                try:
                    session.process.wait(timeout=8 if qmp is not None else 1)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(session.process.pid, signal.SIGTERM)
                        session.process.wait(timeout=5)
                    except ProcessLookupError:
                        pass
                    except subprocess.TimeoutExpired:
                        os.killpg(session.process.pid, signal.SIGKILL)
                        session.process.wait(timeout=3)
        finally:
            os.close(session.master)
    need(session.process.returncode == 0, f"QEMU launcher exited {session.process.returncode}")
    need(overlay is not None and not overlay.parent.exists(), "launcher left its disposable overlay behind")
    need(checksum(image) == before, "preview launch changed its immutable base image")
    print("PASS: QEMU exited; overlay deleted; preview QCOW2 checksum unchanged")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--timeout", type=int, default=150)
    args = parser.parse_args()
    if os.geteuid() == 0 or not 30 <= args.timeout <= 600:
        parser.error("run as regular host user with 30..600 seconds")
    out = ROOT / "out"
    image = out / "demo/desktop-preview/myos-desktop.qcow2"
    if not image.is_file() or image.is_symlink() or out.is_symlink():
        parser.error("the named offline desktop preview has not been built")
    try:
        policy = "offline preview forbids network and persistence"
        for flag in ("--nat", "--persistent"):
            guard(args.accel, [flag], {}, policy)
        guard(args.accel, [], {"NETWORK": "nat"}, policy)
        guard(args.accel, [], {"PERSIST": "yes"}, policy)
        guard(args.accel, [], {"MYOS_DESKTOP_ARTIFACT_NAME": "desktop"},
              "preview can boot only the desktop-preview artifact")
        print("PASS: preview rejects network, persistence and a personal desktop override")
        with tempfile.TemporaryDirectory(prefix="preview-qmp.", dir=out) as tmp:
            run(args.accel, args.timeout, image.resolve(), Path(tmp))
    except (OSError, RuntimeError, KeyError, subprocess.TimeoutExpired) as exc:
        print(f"FAIL: desktop preview: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
