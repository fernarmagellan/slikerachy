#!/usr/bin/env python3
"""Independently exercise branded CLI and display controls in the new preview only."""

import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time

from desktop_graphics import Qmp
from desktop_preview import attachment, checksum, need
from desktop_preview_online import exercise as browser_exercise, type_text
from guest_serial import ROOT, SerialSession, normalize

ARTIFACT = "desktop-preview-slikerachy"
IDENTITY = re.compile(rb"(?m)^[^\n]{0,160}\bMYOS_SLIKERACHY_ID (\{[^\n]{1,800}\})[ \t]*\n")
GUI = re.compile(rb"(?m)^[^\n]{0,160}\bMYOS_SLIKERACHY_GUI (\{[^\n]{1,800}\})[ \t]*\n")


def wait_state(session, pattern, offset, deadline, label, wanted):
    while True:
        for match in pattern.finditer(normalize(bytes(session.data[offset:]))):
            value = json.loads(match.group(1))
            if wanted(value):
                return value
        try:
            if not session.receive(deadline):
                raise RuntimeError(f"guest exited before {label}")
        except TimeoutError:
            raise RuntimeError(f"no actual guest evidence for {label}") from None


def exercise(session, qmp, deadline, width, height):
    state = wait_state(session, IDENTITY, 0, deadline, "branded release and actual sky command as normal user",
                       lambda _: True)
    need(state == {"name": "slikerachy", "pretty": "slikerachy", "id": "myos",
                   "help": True, "apps": True, "status": True},
         f"guest identity or sky command disagrees with the requested contract: {state}")
    print("PASS: guest NAME/PRETTY_NAME=slikerachy, compatible ID=myos; actual sky arch help returned 0", flush=True)
    print("PASS: exact help includes usage; app help and installed status parity work, invalid usage returns 2", flush=True)

    first = wait_state(session, GUI, 0, deadline, "the running Hyprland monitor before any keyboard input",
                       lambda _: True)
    need((first["w"], first["h"], first["scale"]) == (width, height, 1),
         f"unexpected real Hyprland mode {first}")
    print(f"PASS: real Hyprland output {width}x{height} scale=1 without user input", flush=True)

    pos = len(session.data)
    qmp.key("meta_l", "i")
    wait_state(session, GUI, pos, deadline, "native slikerachy Settings opened by Super+I",
               lambda s: s["settings"])
    print("PASS: native Wayland slikerachy Settings window opened with real Super+I", flush=True)

    if (width, height) != (1920, 1080):
        return  # 720p intentionally does not offer a usable 2× logical desktop.

    def apply_scale(selection, expected):
        pos = len(session.data)
        qmp.key("alt", "s")
        qmp.key(selection)
        qmp.key("alt", "a")
        wait_state(session, GUI, pos, min(deadline, time.monotonic() + 12), f"Settings applied scale {expected}",
                   lambda s: (s["w"], s["h"], s["scale"]) == (width, height, expected))
        time.sleep(0.65)

    apply_scale("down", 2)
    print("PASS: applying 200% in the Settings GUI changed the live compositor monitor scale to 2", flush=True)
    pos = len(session.data)
    qmp.key("alt", "r")
    wait_state(session, GUI, pos, min(deadline, time.monotonic() + 12), "explicit Settings Revert restored scale 1",
               lambda s: (s["w"], s["h"], s["scale"]) == (width, height, 1))
    print("PASS: explicit Settings Revert restored the real guest display to scale 1", flush=True)

    apply_scale("down", 2)
    qmp.key("alt", "k")
    time.sleep(0.75)
    pos = len(session.data)
    qmp.key("meta_l", "w")
    wait_state(session, GUI, pos, min(deadline, time.monotonic() + 10), "Settings closed after Keep",
               lambda s: not s["settings"] and s["scale"] == 2)
    qmp.key("meta_l", "ret")
    time.sleep(1)
    pos = len(session.data)
    parts = "test -s .config/slikerachy/display.conf && hyprctl reload && slikerachy-settings".split("&")
    for i, part in enumerate(parts):
        if i:
            qmp.key("shift", "7")
        type_text(qmp, part)
    qmp.key("ret")
    wait_state(session, GUI, pos, min(deadline, time.monotonic() + 12),
               "Settings reopened after saved profile check and live Hyprland config reload",
               lambda s: s["settings"] and (s["w"], s["h"], s["scale"]) == (width, height, 2))
    print("PASS: Keep wrote the guest per-user display profile and scale 2 survived a real Hyprland reload", flush=True)
    apply_scale("up", 1)
    qmp.key("alt", "k")
    print("PASS: Settings applied scale 1 again; Keep was requested in the disposable guest", flush=True)


def run(accel, timeout, resolution, browser, image, directory):
    before = checksum(image)
    deadline = time.monotonic() + timeout
    width, height = (map(int, resolution.split("x")) if resolution else (1920, 1080))
    cmd = ["env", f"MYOS_DESKTOP_ARTIFACT_NAME={ARTIFACT}", "NETWORK=nat", "PERSIST=no",
           "bash", "scripts/desktop-vm.sh", "--preview-online", f"--{accel}", "--offscreen",
           "--qmp-dir", str(directory)]
    if resolution:
        cmd.append(f"--resolution={resolution}")
    session = SerialSession(cmd)
    qmp = None
    overlay = None
    try:
        qmp = Qmp(directory, deadline)
        if accel == "kvm":
            need(qmp.call("query-kvm")["enabled"], "QEMU did not use KVM")
        overlay = attachment(qmp, image, online=True)
        edid = [qmp.call("qom-get", path="/machine/peripheral/myos-video", property=prop)
                for prop in ("xres", "yres")]
        need(edid == [width, height], f"unexpected requested QEMU EDID dimensions: {edid}")
        exercise(session, qmp, deadline, width, height)
        if browser:
            browser_exercise(session, qmp, deadline, diagnostic=True)
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        records = normalize(bytes(session.data)).decode("utf-8", errors="replace").splitlines()
        for line in [line for line in records if "MYOS_SLIKERACHY_" in line or "MYOS_PREVIEW_" in line
                     or "MYOS_ONLINE_STATE" in line][-15:]:
            print(line[:750])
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
                    os.killpg(session.process.pid, signal.SIGTERM)
                    try:
                        session.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(session.process.pid, signal.SIGKILL)
                        session.process.wait(timeout=3)
        finally:
            os.close(session.master)
    need(session.process.returncode == 0, "QEMU launcher did not exit cleanly")
    need(overlay is not None and not overlay.parent.exists(), "temporary slikerachy guest overlay remains")
    need(checksum(image) == before, "immutable slikerachy preview base changed")
    print("PASS: QEMU exited; only disposable state was removed; base checksum unchanged")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--resolution", choices=("1280x720",))
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--timeout", type=int, default=145)
    args = parser.parse_args()
    if os.geteuid() == 0 or not 50 <= args.timeout <= 200:
        parser.error("use a regular host user with a timeout in 50..200s")
    out = ROOT / "out"
    image = out / "demo" / ARTIFACT / "myos-desktop.qcow2"
    if not image.is_file() or image.is_symlink() or out.is_symlink():
        parser.error(f"the separate {ARTIFACT} image has not been built")
    try:
        with tempfile.TemporaryDirectory(prefix="slikerachy-qmp.", dir=out) as temp:
            run(args.accel, args.timeout, args.resolution, args.browser, image.resolve(), Path(temp))
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"FAIL: slikerachy desktop preview: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
