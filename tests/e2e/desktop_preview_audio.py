#!/usr/bin/env python3
"""Prove Firefox HTMLAudio reaches the isolated playback-only QEMU WAV sink."""

import argparse
from array import array
import json
import math
import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys
import tempfile
import time

from desktop_graphics import Qmp
from desktop_preview import attachment, checksum, need
from desktop_preview_online import type_text
from guest_serial import ROOT, SerialSession, normalize

ARTIFACT = "desktop-preview-slikerachy-audio"
FIXTURE = "file:///usr/share/myos/qa/audio/index.html"
EVENT = re.compile(rb"(?m)^[^\n]{0,160}\bMYOS_FIREFOX_AUDIO (\{[^\n]{1,1000}\})[ \t]*\n")
TONE = 617


def wait_for(session, offset, deadline, label, need_state):
    while True:
        for event in EVENT.finditer(normalize(bytes(session.data[offset:]))):
            state = json.loads(event.group(1))
            if state["page"] == "error":
                raise RuntimeError("the standalone Firefox fixture reported a media error")
            if need_state(state):
                return state
        try:
            if not session.receive(deadline):
                raise RuntimeError(f"guest exited before {label}")
        except TimeoutError:
            raise RuntimeError(f"no actual guest evidence for {label}") from None


def check_wave(path):
    need(path.is_file() and not path.is_symlink(), "QEMU did not create its private WAV")
    with path.open("rb") as wav:
        payload = os.fstat(wav.fileno()).st_size - 44
        header = wav.read(44)
        need(len(header) == 44, "truncated QEMU WAV header")
        (riff, riff_size, marker, fmt, fmt_size, encoding, channels, rate, bytes_per_sec,
         frame_size, bits, data_tag, data_size) = struct.unpack("<4sI4s4sIHHIIHH4sI", header)
        need((riff, marker, fmt, fmt_size, encoding, channels, rate, bytes_per_sec, frame_size, bits,
              data_tag) == (b"RIFF", b"WAVE", b"fmt ", 16, 1, 2, 48000, 192000, 4, 16, b"data"),
             f"unexpected QEMU WAV format markers: {riff!r}/{marker!r}/{fmt!r}/{data_tag!r}, "
             f"encoding={encoding}, ch={channels}, rate={rate}, bits={bits}")
        need(payload % frame_size == 0 and rate // 2 <= payload // frame_size <= rate * 160,
             f"missing or unexpectedly long QEMU PCM ({payload} bytes)")
        need(riff_size in (0, 36, payload + 36) and data_size in (0, payload),
             f"unexpected QEMU WAV size fields: riff={riff_size}, data={data_size}, actual={payload}")
        if riff_size != payload + 36 or data_size != payload:
            print("OBSERVED: QEMU left placeholder WAV sizes; verified bounded PCM from the actual data chunk.",
                  flush=True)
        n = rate // 20
        sin = [math.sin(math.tau * TONE * i / rate) for i in range(n)]
        cos = [math.cos(math.tau * TONE * i / rate) for i in range(n)]
        good = loud = peak = 0
        rms_max = 0.0
        while block := wav.read(n * frame_size):
            data = array("h")
            data.frombytes(block)
            if sys.byteorder != "little":
                data.byteswap()
            if len(data) != n * channels:
                continue
            signal = [(data[i] + data[i + 1]) / 2 for i in range(0, len(data), channels)]
            mean = sum(signal) / n
            centered = [sample - mean for sample in signal]
            energy = sum(sample * sample for sample in centered)
            rms = math.sqrt(energy / n)
            if rms < 180:
                continue
            loud += 1
            rms_max = max(rms_max, rms)
            peak = max(peak, round(max(map(abs, signal))))
            s = sum(value * phasor for value, phasor in zip(centered, sin))
            c = sum(value * phasor for value, phasor in zip(centered, cos))
            if 2 * (s * s + c * c) / (n * energy) >= 0.78:
                good += 1
        need(good >= 24 and good >= 0.9 * loud, "QEMU PCM did not contain the expected isolated single-frequency tone")
        print(f"PASS: isolated QEMU WAV contained {good * 0.05:.2f}s of 617 Hz, "
              f"48kHz stereo PCM; peak={peak}, max RMS={rms_max:.0f}", flush=True)


def exercise(session, qmp, deadline):
    # Observer is passive until a real key makes the local Firefox page play.
    wait_for(session, 0, deadline, "non-root PipeWire Pulse on a real unmuted ALSA output without capture",
             lambda s: s["pw"] and s["alsa"] and s["play_only"] and not s["firefox_stream"])
    print("PASS: guest PipeWire Pulse default is a real ALSA output; guest exposes no PCM capture", flush=True)

    offset = len(session.data)
    qmp.key("meta_l", "ret")
    time.sleep(1.5)
    type_text(qmp, "firefox --new-window " + FIXTURE)
    qmp.key("ret")
    try:
        wait_for(session, offset, min(deadline, time.monotonic() + 12), "the known local HTMLAudio page in native Firefox",
                 lambda s: s["page"] == "ready")
    except RuntimeError as exc:
        if "no actual guest evidence" not in str(exc):
            raise
        qmp.key("alt", "tab")
        wait_for(session, offset, min(deadline, time.monotonic() + 10), "the known local HTMLAudio page in native Firefox",
                 lambda s: s["page"] == "ready")
    print("PASS: local HTMLAudio fixture is ready in native Wayland Firefox; no network media", flush=True)

    offset = len(session.data)
    qmp.key("ret")
    wait_for(session, offset, min(deadline, time.monotonic() + 12), "Firefox HTMLAudio on the active ALSA sink input",
             lambda s: s["pw"] and s["alsa"] and s["play_only"] and s["firefox_stream"] and s["page"] == "playing")
    wait_for(session, offset, min(deadline, time.monotonic() + 10), "natural completion of Firefox's synthetic audio",
             lambda s: s["page"] == "ended")
    print("PASS: real Firefox playback reached guest PipeWire’s ALSA output and ended", flush=True)


def run(accel, timeout, image, temp):
    before = checksum(image)
    deadline = time.monotonic() + timeout
    session = SerialSession(["env", f"MYOS_DESKTOP_ARTIFACT_NAME={ARTIFACT}", "NETWORK=nat", "PERSIST=no",
                             "bash", "scripts/desktop-vm.sh", "--preview-online", f"--{accel}", "--offscreen",
                             "--audio=wav", "--qmp-dir", str(temp)])
    qmp = None
    overlay = None
    try:
        qmp = Qmp(temp, deadline)
        if accel == "kvm":
            need(qmp.call("query-kvm")["enabled"], "QEMU did not use KVM")
        overlay = attachment(qmp, image, online=True)
        tree = qmp.call("human-monitor-command", **{"command-line": "info qtree"})
        need(len(re.findall(r"(?m)^\s*dev:\s*hda-output\b", tree)) == 1
             and not re.search(r"\bhda-(?:duplex|micro)\b", tree),
             "QEMU did not attach a single playback-only HDA codec")
        exercise(session, qmp, deadline)
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        records = normalize(bytes(session.data)).decode("utf-8", errors="replace").splitlines()
        for record in [line for line in records if "MYOS_FIREFOX_AUDIO" in line or "MYOS_PREVIEW_" in line][-10:]:
            print(record[:600])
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
    check_wave(temp / "guest-audio.wav")
    need(overlay is not None and not overlay.parent.exists(), "temporary audio guest overlay remains")
    need(checksum(image) == before, "immutable audio preview base changed")
    print("PASS: disposable guest exited; base unchanged; private synthetic WAV will be removed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--timeout", type=int, default=115)
    args = parser.parse_args()
    if os.geteuid() == 0 or not 40 <= args.timeout <= 155:
        parser.error("use a regular host user with a timeout in 40..155s")
    out = ROOT / "out"
    image = out / "demo" / ARTIFACT / "myos-desktop.qcow2"
    if not image.is_file() or image.is_symlink() or out.is_symlink():
        parser.error(f"the separate {ARTIFACT} image has not been built")
    try:
        with tempfile.TemporaryDirectory(prefix="audio-qmp.", dir=out) as temp:
            run(args.accel, args.timeout, image.resolve(), Path(temp))
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"FAIL: Firefox audio: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
