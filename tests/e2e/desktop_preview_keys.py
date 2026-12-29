#!/usr/bin/env python3
"""Drive actual QEMU keyboard chords and observe the real Hyprland client state."""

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
from desktop_preview import READY, attachment, checksum, need
from guest_serial import ROOT, SerialSession, normalize

STATE = re.compile(rb"(?m)^[^\n]{0,160}\bMYOS_KEYS_STATE (\{[^\n]{1,12000}\})[ \t]*\n")
ARTIFACT = "desktop-preview-keys"


def wait_state(session, offset, deadline, label, wanted):
    while True:
        text = normalize(bytes(session.data[offset:]))
        for match in STATE.finditer(text):
            state = json.loads(match.group(1))
            need(state["same_compositor"], "Hyprland instance changed during keyboard testing")
            if wanted(state):
                return state
        try:
            if not session.receive(deadline):
                raise RuntimeError(f"guest exited before {label}")
        except TimeoutError:
            raise RuntimeError(f"no native guest evidence for {label}") from None


def native(state, app):
    return [client for client in state["clients"] if client["app"] == app and client["native"]]


def exercise(session, qmp, deadline):
    ready = session.expect(READY, 0, deadline, "offline non-root Wayland desk before input")
    need(ready.group("report").startswith(b"MYOS_PREVIEW_READY "), "guest desktop readiness failed")
    first = wait_state(session, 0, deadline, "a native Foot before any keyboard input",
                       lambda s: len(native(s, "foot")) == 1 and s["workspace"] == 1)
    survivor = native(first, "foot")[0]["id"]

    def key(label, wanted, *keys):
        offset = len(session.data)
        qmp.key(*keys)
        state = wait_state(session, offset, deadline, label, wanted)
        print(f"PASS: {label}", flush=True)
        return state

    second = key("Super+Enter opens and focuses a second native Foot terminal",
                 lambda s: len(native(s, "foot")) == 2 and s["active"] != survivor
                 and s["active"] in {item["id"] for item in native(s, "foot")},
                 "meta_l", "ret")
    def only_focused_closes(chord, keycode, focused):
        key(f"{chord} closes only the focused Foot; the earlier terminal and same compositor remain",
            lambda s: [item["id"] for item in native(s, "foot")] == [survivor]
            and not any(item["id"] == focused for item in s["clients"]) and s["active"] == survivor,
            "meta_l", keycode)

    only_focused_closes("Super+W", "w", second["active"])
    alias_window = key("Super+Enter reopens a new native Foot for the alternate close shortcut",
                       lambda s: len(native(s, "foot")) == 2 and s["active"] != survivor
                       and s["active"] in {item["id"] for item in native(s, "foot")},
                       "meta_l", "ret")
    only_focused_closes("Super+Q", "q", alias_window["active"])
    key("Super+Space opens the real Wofi launcher layer",
        lambda s: s["launcher"], "meta_l", "spc")
    key("Escape dismisses the launcher without closing the surviving terminal",
        lambda s: not s["launcher"] and any(item["id"] == survivor for item in native(s, "foot")), "esc")
    key("Super+2 switches to workspace 2", lambda s: s["workspace"] == 2, "meta_l", "2")
    key("Super+1 returns to the terminal on workspace 1",
        lambda s: s["workspace"] == 1 and any(item["id"] == survivor for item in native(s, "foot")),
        "meta_l", "1")
    desktop = key("Super+B opens native Wayland Firefox in the offline guest",
                  lambda s: bool(native(s, "firefox")) and s["active"] is not None
                  and any(item["id"] == survivor for item in native(s, "foot")),
                  "meta_l", "b")

    # Use the actual focused window, not a guessed app/focus result.
    moving = desktop["active"]
    def on_workspace(state, number):
        return any(client["id"] == moving and client["workspace"] == number for client in state["clients"])

    key("Super+Alt+2 moves the focused window and follows it to workspace 2",
        lambda s: s["workspace"] == 2 and s["active"] == moving and on_workspace(s, 2),
        "meta_l", "alt", "2")
    key("Super+Shift+1 moves that window to workspace 1 without following",
        lambda s: s["workspace"] == 2 and on_workspace(s, 1), "meta_l", "shift", "1")
    key("Super+1 returns to the moved window in workspace 1",
        lambda s: s["workspace"] == 1 and on_workspace(s, 1), "meta_l", "1")


def run(accel, timeout, image, directory):
    before = checksum(image)
    deadline = time.monotonic() + timeout
    session = SerialSession(["env", f"MYOS_DESKTOP_ARTIFACT_NAME={ARTIFACT}", "NETWORK=off", "PERSIST=no",
                             "bash", "scripts/desktop-vm.sh", "--preview", f"--{accel}", "--offscreen",
                             "--qmp-dir", str(directory)])
    qmp = None
    overlay = None
    try:
        qmp = Qmp(directory, deadline)
        if accel == "kvm":
            need(qmp.call("query-kvm")["enabled"], "QEMU did not use KVM")
        overlay = attachment(qmp, image)
        exercise(session, qmp, deadline)
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        evidence = normalize(bytes(session.data)).decode("utf-8", errors="replace").splitlines()
        for line in [line for line in evidence if "MYOS_KEYS_STATE" in line or "MYOS_PREVIEW_" in line][-10:]:
            print(line[:850])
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
    need(overlay is not None and not overlay.parent.exists(), "temporary guest overlay remains")
    need(checksum(image) == before, "immutable keybinding preview image changed")
    print("PASS: guest closed and only disposable state was removed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--timeout", type=int, default=105)
    args = parser.parse_args()
    if os.geteuid() == 0 or not 30 <= args.timeout <= 200:
        parser.error("use a regular host user with a timeout in 30..200s")
    out = ROOT / "out"
    image = out / "demo" / ARTIFACT / "myos-desktop.qcow2"
    if not image.is_file() or image.is_symlink() or out.is_symlink():
        parser.error(f"the separate {ARTIFACT} image has not been built")
    try:
        with tempfile.TemporaryDirectory(prefix="keys-qmp.", dir=out) as tmp:
            run(args.accel, args.timeout, image.resolve(), Path(tmp))
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        print(f"FAIL: desktop shortcuts: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
