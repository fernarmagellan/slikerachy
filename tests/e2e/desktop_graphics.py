#!/usr/bin/env python3
"""Authenticate via emulated keyboard and verify a live, non-root Wayland desktop."""
import argparse
import json
from pathlib import Path
import re
import secrets
import socket
import sys
import tempfile
import time

from guest_serial import ROOT, SerialSession

USER = "myos-user"


class Qmp:
    def __init__(self, directory, deadline):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(15)
        try:
            while True:
                try:
                    self.socket.connect(str(directory / "qmp.sock"))
                    break
                except (FileNotFoundError, ConnectionRefusedError):
                    if time.monotonic() > deadline:
                        raise TimeoutError("QMP socket never appeared") from None
                    time.sleep(0.25)
            self.channel = self.socket.makefile("rwb")
            greeting = self.read()
            if "QMP" not in greeting:
                raise RuntimeError("missing QMP greeting")
            self.call("qmp_capabilities")
        except BaseException:
            self.close()
            raise

    def close(self):
        if hasattr(self, "channel"):
            self.channel.close()
        self.socket.close()

    def read(self):
        data = self.channel.readline(65537)
        if not data or len(data) > 65536:
            raise RuntimeError("missing or oversize QMP response")
        return json.loads(data)

    def call(self, name, **arguments):
        self.channel.write(json.dumps({"execute": name, "arguments": arguments}).encode() + b"\n")
        self.channel.flush()
        while True:
            response = self.read()
            if "event" in response:
                continue
            if "return" in response:
                return response["return"]
            # Never print QMP input commands or arguments; they include a fixture password.
            error = response.get("error", {})
            detail = error.get("desc", "") if name == "screendump" else error.get("class", "")
            raise RuntimeError(f"QMP {name} rejected ({detail})")

    def key(self, *keys):
        self.call("send-key", keys=[{"type": "qcode", "data": key} for key in keys],
                  **{"hold-time": 80})
        time.sleep(0.12)

    def type(self, text):
        for ch in text:
            if ch == "-":
                self.key("minus")
            elif ch == "_":
                self.key("shift", "minus")
            elif ch.isupper():
                self.key("shift", ch.lower())
            else:
                self.key(ch)

    def screenshot(self, path):
        self.call("screendump", filename=str(path))
        data = path.read_bytes()
        header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\n", data)
        if not header:
            raise RuntimeError("QEMU framebuffer is not raw PPM")
        width, height = map(int, header.groups())
        pixels = data[header.end():]
        if not (400 <= width <= 8192 and 300 <= height <= 8192):
            raise RuntimeError(f"invalid framebuffer resolution: {width}x{height}")
        if len(pixels) != width * height * 3 or len(set(pixels[::3])) < 12:
            raise RuntimeError("empty, corrupt, or visually uniform framebuffer")
        return (width, height, pixels)


def assertion(session, predicate, deadline, name, retries=0):
    nonce = secrets.token_hex(8)
    offset = len(session.data)
    if retries:
        predicate = (
            'n=0; until ( ' + predicate + ' ) >/dev/null 2>&1; do '
            f'if [ "$n" -ge {retries} ]; then exit 1; fi; '
            'n=$((n+1)); sleep 1; done'
        )
    session.send(
        f"if ( {predicate} ); then printf '\\n%s%s\\n' 'PASS:' '{nonce}'; "
        f"else printf '\\n%s%s\\n' 'FAIL:' '{nonce}'; fi"
    )
    result = session.expect(
        re.compile(rb"(?:^|\n)(PASS|FAIL):" + nonce.encode() + rb"\n"),
        offset, deadline, name,
    )
    if result.group(1) != b"PASS":
        raise RuntimeError(f"guest rejected {name}")
    print(f"PASS: {name}", flush=True)


def run(password, accel, deadline, directory, retain, nat, firefox):
    runner = [str(ROOT / "scripts/desktop-vm.sh"), f"--{accel}", "--offscreen",
              "--qmp-dir", str(directory)]
    if nat:
        runner.append("--nat")
    session = SerialSession(runner)
    qmp = None
    try:
        qmp = Qmp(directory, deadline)
        login = re.compile(rb"(?:^|\n)[^\n]{0,80}login: ")
        session.expect(login, 0, deadline, "authenticated guest serial getty")
        offset = len(session.data)
        session.send(USER)
        session.expect(re.compile(rb"Password:"), offset, deadline, "serial password prompt")
        offset = len(session.data)
        session.send(password)
        session.expect(re.compile(rb"(?m)^(?:\[[^\n]+\] )?[^\n]{0,100}[$] "),
                       offset, deadline, "non-root serial shell prompt")
        assertion(session, f'[ "$(id -un)" = {USER} ] && [ "$(id -u)" -ne 0 ]',
                  deadline, "authenticated non-root serial shell")

        if nat:
            assertion(session, 'find /sys/bus/virtio/drivers/virtio_net -maxdepth 1 '
                      '-name "virtio[0-9]*" | grep -q .', deadline, "VirtIO NIC is bound")
            assertion(session, 'ip -4 -o addr show scope global | grep -Eq " inet 10[.]0[.]2[.][0-9]+/24 " && '
                      'ip -4 route show default | grep -q "^default via 10[.]0[.]2[.]2 "',
                      deadline, "QEMU NAT DHCP address and default route", retries=20)
            assertion(session, 'getent ahostsv4 www.mozilla.org >/dev/null',
                      deadline, "guest DNS resolves the official Mozilla host", retries=5)
            assertion(session, 'curl --noproxy "*" --max-time 15 --proto "=https" --fail --silent '
                      '--head --output /dev/null https://www.mozilla.org/',
                      deadline, "guest HTTPS with certificate verification to Mozilla")
        else:
            assertion(session, 'test "$(ls -1 /sys/class/net)" = lo && '
                      'test -z "$(ip -4 route show default)"',
                      deadline, "offline default has no guest network device or route")
        # A VM has a separate graphical VT; do not start Hyprland from serial.
        assertion(session, 'systemctl is-active --quiet greetd && pgrep -x tuigreet >/dev/null',
                  deadline, "greetd graphical-console authenticator", retries=20)
        time.sleep(1)
        qmp.type(USER)
        qmp.key("ret")
        time.sleep(1)
        qmp.type(password)
        qmp.key("ret")
        setup = (
            'export XDG_RUNTIME_DIR="/run/user/$(id -u)"; '
            'export HYPRLAND_INSTANCE_SIGNATURE="$(hyprctl -j instances 2>/dev/null | '
            """python3 -c 'import json,sys; print(next(i["instance"] for i in json.load(sys.stdin)))' 2>/dev/null)"; """
        )
        assertion(
            session,
            setup +
            'i=0; while [ -z "$HYPRLAND_INSTANCE_SIGNATURE" ] && [ "$i" -lt 60 ]; do '
            'sleep 1; i=$((i+1)); ' + setup + 'done; '
            'test -n "$HYPRLAND_INSTANCE_SIGNATURE" && '
            'pgrep -u "$(id -u)" -x Hyprland >/dev/null && '
            'find /sys/bus/virtio/drivers/virtio_gpu -maxdepth 1 -name "virtio[0-9]*" | grep -q . && '
            'find "$XDG_RUNTIME_DIR" -maxdepth 1 -name "wayland-*" -type s -user "$(id -un)" | grep -q . && '
            'hyprctl -j monitors | python3 -c \'import json,sys; assert any(m["width"] > 0 for m in json.load(sys.stdin))\'',
            deadline, "non-root Hyprland, VirtIO GPU, live Wayland socket and active monitor",
        )
        assertion(
            session,
            setup + """hyprctl -j clients | python3 -c 'import json,sys; assert any(c["class"].lower()=="foot" and not c["xwayland"] for c in json.load(sys.stdin))'""",
            deadline, "native Wayland Foot client", retries=15,
        )
        assertion(
            session,
            'sid="$(loginctl show-seat seat0 -p ActiveSession --value)" && test -n "$sid" && '
            'test "$(loginctl show-session "$sid" -p Name --value)" = myos-user && '
            'test "$(loginctl show-session "$sid" -p Active --value)" = yes && '
            'test "$(systemctl get-default)" = graphical.target && '
            'pgrep -u "$(id -u)" -x waybar >/dev/null',
            deadline, "graphical target, active non-root logind seat, and Waybar", retries=10,
        )
        before = None
        if retain:
            try:
                before = qmp.screenshot(directory / "desktop.ppm")
            except RuntimeError as exc:
                print(f"QMP framebuffer capture unavailable: {exc}", flush=True)
        qmp.key("meta_l", "ret")
        assertion(
            session,
            setup + """hyprctl -j clients | python3 -c 'import json,sys; assert sum(c["class"].lower()=="foot" and not c["xwayland"] for c in json.load(sys.stdin)) >= 2'""",
            deadline, "virtual keyboard shortcut opens another Wayland terminal", retries=10,
        )
        if firefox:
            assertion(session, 'export XDG_CURRENT_DESKTOP=Hyprland; '
                      'test "$(xdg-mime query default x-scheme-handler/http)" = firefox.desktop && '
                      'test "$(xdg-mime query default x-scheme-handler/https)" = firefox.desktop',
                      deadline, "Firefox is the default browser for HTTP and HTTPS")
            qmp.key("meta_l", "b")
            assertion(
                session,
                setup + """hyprctl -j clients | python3 -c 'import json,sys; assert any("firefox" in c["class"].lower() and not c["xwayland"] for c in json.load(sys.stdin))'""",
                deadline, "emulated Super+B opens native Wayland Firefox", retries=20,
            )
        if retain:
            time.sleep(0.5)
            screenshot = None
            if before:
                after = qmp.screenshot(directory / "desktop-input.ppm")
                if before[:2] != after[:2] or sum(a != b for a, b in zip(before[2], after[2])) < 4096:
                    raise RuntimeError("VirtIO framebuffer did not visibly change after input")
                print(f"PASS: real QEMU framebuffer and visible input response ({after[0]}x{after[1]})")
                qmp.call("screendump", filename=str(directory / "desktop.png"), format="png")
                screenshot = (directory / "desktop.png").read_bytes()
            else:
                raise RuntimeError("screenshot unsupported: accelerated SDL/VirGL scanout exposes no QMP surface")
            if not screenshot.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError("guest screenshot is not PNG")
            evidence = Path(tempfile.mkdtemp(prefix="desktop-verified.", dir=ROOT / "out"))
            (evidence / "Core OS Desktop.png").write_bytes(screenshot)
            print(f"Verified guest screenshot: {evidence / 'Core OS Desktop.png'}")
        qmp.call("quit")
        session.process.wait(timeout=15)
        if session.process.returncode:
            raise RuntimeError("QEMU did not exit cleanly")
        return 0
    finally:
        if qmp:
            qmp.close()
        session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=["tcg", "kvm"], default="tcg")
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--password-file", type=Path, required=True,
                        help="private local file containing the guest test credential")
    parser.add_argument("--retain-screenshot", action="store_true",
                        help="require and keep a screenshot (SDL/VirGL may expose no QMP surface)")
    parser.add_argument("--nat", action="store_true", help="opt into NAT and test DHCP, DNS and Mozilla HTTPS")
    parser.add_argument("--firefox", action="store_true", help="verify default association and a native Firefox window")
    args = parser.parse_args()
    password = args.password_file.read_text(encoding="ascii").rstrip("\n")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", password):
        parser.error("guest test credential is not supported by emulated keyboard input")
    out = ROOT / "out"
    if out.is_symlink() or not out.is_dir():
        parser.error("build the project desktop image first")
    try:
        with tempfile.TemporaryDirectory(prefix="desktop-qmp.", dir=out) as directory:
            return run(password, args.accel, time.monotonic() + args.timeout, Path(directory),
                       args.retain_screenshot, args.nat, args.firefox)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Desktop smoke FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
