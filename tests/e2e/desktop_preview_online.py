#!/usr/bin/env python3
"""Verify the real passwordless NAT preview and navigate known HTTPS pages via Firefox."""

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
from desktop_preview import READY, attachment, checksum, guard, need
from guest_serial import ROOT, SerialSession, normalize

ONLINE_READY = re.compile(READY.pattern.replace(b"network=loopback", b"network=nat"))
ONLINE = re.compile(rb"(?m)^[^\n]{0,160}\bMYOS_ONLINE_STATE (\{[^\n]{1,800}\})[ \t]*\n")
MINIMUM = "162.0.2-1"
ARTIFACT = "desktop-preview-online"
MOZILLA = "https://www.mozilla.org/en-US/about/"
GOOGLE = "https://www.google.com/"


def state(session, offset, deadline, label, accept):
    while True:
        for event in ONLINE.finditer(normalize(bytes(session.data[offset:]))):
            info = json.loads(event.group(1))
            if accept(info):
                return info
        try:
            if not session.receive(deadline):
                raise RuntimeError(f"guest exited before {label}")
        except TimeoutError:
            raise RuntimeError(f"did not observe {label}") from None


def type_text(qmp, text):
    punctuation = {".": ("dot",), "/": ("slash",), ":": ("shift", "semicolon"), " ": ("spc",)}
    for character in text:
        if character in punctuation:
            qmp.key(*punctuation[character])
        else:
            qmp.type(character)


def firefox_from_terminal(session, qmp, url, deadline, label, results):
    offset = len(session.data)
    qmp.key("meta_l", "ret")
    state(session, offset, deadline, "the native terminal focused by Super+Enter",
          lambda s: s["native_firefox"] is None)
    offset = len(session.data)
    type_text(qmp, "firefox --new-window " + url)
    qmp.key("ret")
    see = lambda s: s["native_firefox"] in results
    try:
        return state(session, offset, min(deadline, time.monotonic() + 10), label, see)
    except RuntimeError:
        # A Wayland app may not raise an existing process's new window. If the
        # first wait finds no evidence, focus the most recent other window.
        qmp.key("alt", "tab")
        return state(session, offset, min(deadline, time.monotonic() + 22), label, see)


def exercise(session, qmp, deadline, diagnostic=False):
    if not diagnostic:
        ready = session.expect(ONLINE_READY, 0, deadline, "passwordless guest desktop on NAT")
        need(ready.group("report").startswith(b"MYOS_PREVIEW_READY "), "online preview guest proof failed")
    initial = state(session, 0, deadline, "real guest DHCP route and resolver configuration",
                    lambda s: s["dhcp_dns"] and s["native_firefox"] is None)
    version = initial["firefox_version"]
    need(re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}-[0-9]+(?:\.[0-9]+)?", version), "unknown Firefox version")
    compare = subprocess.run(["/usr/bin/vercmp", version, MINIMUM], check=True, capture_output=True,
                             text=True, timeout=3).stdout.strip()
    need(compare in ("0", "1"), f"guest Firefox {version} is older than required {MINIMUM}")
    if diagnostic:
        print(f"OBSERVED: non-root Hyprland RPC, DHCP/DNS and patched Firefox {version}; aggregate witness not required in diagnostic mode", flush=True)
        time.sleep(2)
    else:
        print(f"PASS: zero-input non-root desktop; VirtIO IPv4 DHCP and DNS configured; patched Firefox {version}", flush=True)

    offset = len(session.data)
    qmp.key("meta_l", "b")
    state(session, offset, deadline, "the native Wayland Firefox window opened by Super+B",
          lambda s: s["native_firefox"] == "firefox")
    print("PASS: actual native Wayland Firefox opened via Super+B", flush=True)
    verdicts = {}
    targets = [(GOOGLE, "Google", {"google", "google-consent", "error"}),
               (MOZILLA, "Mozilla", {"mozilla", "error"})]
    for url, name, wanted in (targets if diagnostic else reversed(targets)):
        try:
            event = firefox_from_terminal(session, qmp, url, min(deadline, time.monotonic() + 48),
                                          f"{name} HTTPS document in native Firefox", wanted)
        except RuntimeError as exc:
            print(f"NOT VERIFIED: {name} ({exc})")
            continue
        verdicts[name] = event["native_firefox"]
        if event["native_firefox"] == "error":
            print(f"NOT VERIFIED: {name} returned a Firefox error page")
        elif event["native_firefox"] == "google-consent":
            print("PASS: Google HTTPS consent page loaded; no consent was given")
        else:
            print(f"PASS: {name} public HTTPS page opened in native Wayland Firefox after real QEMU keyboard input")
    need(any(verdict in ("mozilla", "google", "google-consent") for verdict in verdicts.values()),
         "no actual public HTTPS document was observed in native Firefox")


def run(accel, timeout, image, directory, diagnostic=False):
    before = checksum(image)
    deadline = time.monotonic() + timeout
    session = SerialSession(["env", "-u", "MYOS_DESKTOP_ARTIFACT_NAME", "NETWORK=nat", "PERSIST=no",
                             "bash", "scripts/desktop-vm.sh", "--preview-online", f"--{accel}", "--offscreen",
                             "--qmp-dir", str(directory)])
    qmp = None
    overlay = None
    try:
        qmp = Qmp(directory, deadline)
        if accel == "kvm":
            need(qmp.call("query-kvm")["enabled"], "QEMU did not use KVM")
        overlay = attachment(qmp, image, online=True)
        exercise(session, qmp, deadline, diagnostic)
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        data = normalize(bytes(session.data)).decode("utf-8", errors="replace").splitlines()
        for line in [line for line in data if "MYOS_PREVIEW_" in line or "MYOS_ONLINE_STATE" in line][-14:]:
            print(line[:450])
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
    need(overlay is not None and not overlay.parent.exists(), "temporary online guest overlay remains")
    need(checksum(image) == before, "immutable online preview base changed")
    print("PASS: guest had only user NAT without host passthrough; disposable overlay removed and base unchanged")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--timeout", type=int, default=110)
    parser.add_argument("--diagnostic", action="store_true", help="verify live browser independently of aggregate splash polling")
    args = parser.parse_args()
    if os.geteuid() == 0 or not 40 <= args.timeout <= 200:
        parser.error("use a regular host user with a timeout in 40..200s")
    out = ROOT / "out"
    image = out / "demo" / ARTIFACT / "myos-desktop.qcow2"
    if not image.is_file() or image.is_symlink() or out.is_symlink():
        parser.error(f"the separate {ARTIFACT} image has not been built")
    try:
        guard(args.accel, ["--nat"], {}, "offline preview forbids network and persistence")
        refused = subprocess.run(["bash", "scripts/desktop-vm.sh", "--preview-online", "--persistent"],
                                 cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=6)
        need(refused.returncode != 0 and "preview forbids persistence" in refused.stderr,
             "online preview did not reject persistence")
        print("PASS: ordinary preview remains offline; online preview rejects persistence", flush=True)
        with tempfile.TemporaryDirectory(prefix="online-qmp.", dir=out) as tmp:
            run(args.accel, args.timeout, image.resolve(), Path(tmp), args.diagnostic)
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"FAIL: online desktop preview: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
