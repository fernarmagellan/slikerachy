#!/usr/bin/env python3
"""Run packaged read-only managers as nobody on an offline disposable Core OS guest."""

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time

from guest_serial import PROMPT, ROOT, SerialSession, normalize, open_log


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    parser.add_argument("--artifact", default="managers-v2")
    parser.add_argument("--package-version", default="0.1.0-2")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("run as a regular host user")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", args.artifact):
        parser.error("invalid artifact name")
    if not re.fullmatch(r"[0-9.]+-[0-9.]+", args.package_version):
        parser.error("invalid package version")
    os.environ["MYOS_DEMO_ARTIFACT_NAME"] = args.artifact

    nonce = secrets.token_hex(12)
    deadline = time.monotonic() + 180
    launcher = ["bash", "scripts/demo-boot.sh", f"--{args.accel}"]
    session = SerialSession(launcher)
    try:
        session.expect(PROMPT, 0, deadline, "Core OS guest shell")
        offset = len(session.data)
        checks = [
            "test -z \"${DBUS_SYSTEM_BUS_ADDRESS-}\"",
            "test \"$(cat /proc/1/comm)\" = systemd",
            "test \"$(cat /proc/sys/kernel/hostname)\" = myos",
            "test \"$(systemctl show -p ActiveState --value myosd.service)\" = active",
            "test \"$(systemctl show -p User --value myosd.service)\" = myosd",
            "test \"$(id -u myosd)\" -ne 0",
            "test \"$(runuser -u nobody -- id -u)\" -ne 0",
            "test \"$(printf '%s\\n' /sys/class/net/*)\" = /sys/class/net/lo",
            f"test \"$(pacman -Q myos-runtime)\" = 'myos-runtime {args.package_version}'",
        ]
        for tag, command in [
            ("STATUS", "status"),
            ("CPU", "cpu info"),
            ("DRIVERS", "drivers list"),
            ("STORAGE", "storage list"),
            ("PACKAGES", "packages list"),
            ("GPU", "gpu info"),
        ]:
            checks.append(
                f"value=$(runuser -u nobody -- /usr/bin/myosctl {command} --json)"
                f" && printf 'MYOS_%s %s\\n' '{tag}' \"$value\""
            )
        checks.extend([
            "printf 'MYOS_%s %s\\n' ONLINE \"$(cat /sys/devices/system/cpu/online)\"",
            "printf 'MYOS_%s %s\\n' BLOCK \"$(cat /sys/block/vda/size)\"",
            "gpu_pci=$(grep -l '^0x03' /sys/bus/pci/devices/*/class 2>/dev/null | wc -l)",
            "printf 'MYOS_%s %s\\n' GPU_PCI \"$gpu_pci\"",
        ])
        body = " && ".join(checks)
        session.send(
            "{ " + body + f" && printf 'MYOS_RESULT_%s_OK\\n' '{nonce}'; }}"
            f" </dev/null || printf 'MYOS_RESULT_%s_FAIL\\n' '{nonce}'"
        )
        result = session.expect(
            re.compile(rb"(?:^|\n)MYOS_RESULT_" + nonce.encode() + rb"_(OK|FAIL)\n"),
            offset, deadline, "packaged manager check result",
        )
        require(result.group(1) == b"OK", "a packaged CLI command failed")
        session.expect(PROMPT, offset, deadline, "prompt after manager checks")
        output = normalize(bytes(session.data[offset:]))

        def field(name):
            found = re.findall(rb"(?:^|\n)MYOS_" + name.encode() + rb" ([^\n]*)\n", output)
            require(len(found) == 1, f"missing or duplicate {name} result")
            return found[0]

        status = json.loads(field("STATUS"))
        require(status["os_id"] == "myos" and status["api_major"] == 1, "bad guest API identity")
        cpu = json.loads(field("CPU"))
        online = []
        for item in field("ONLINE").decode().split(","):
            bounds = item.split("-")
            online.extend(range(int(bounds[0]), int(bounds[-1]) + 1))
        require(cpu["online"] == online and [v["cpu_id"] for v in cpu["entries"]] == online, "guest online topology mismatch")
        bindings = json.loads(field("DRIVERS"))["bindings"]
        require(any(item["driver"] == "virtio-pci" and item["modalias"].startswith("pci:") for item in bindings),
                "guest virtio storage PCI driver binding missing")
        storage = json.loads(field("STORAGE"))["devices"]
        require(any(item["name"] == "vda" and item["size_bytes"] == int(field("BLOCK")) * 512 for item in storage),
                "guest block size does not match sysfs")
        packages = json.loads(field("PACKAGES"))["packages"]
        require({"name": "myos-runtime", "version": args.package_version} in packages, "guest package query omitted itself")
        gpus = json.loads(field("GPU"))["devices"]
        require(len({d["id"] for d in gpus}) == len(gpus), "duplicate GPU IDs")
        require(sum(d["pci_slot"] is not None for d in gpus) == int(field("GPU_PCI")),
                "guest GPU PCI records do not match independent guest sysfs")
        session.send("systemctl poweroff")
        while session.receive(deadline):
            pass
        require(session.process.wait(timeout=5) == 0, "guest launcher failed")
        require(b"reboot: Power down" in normalize(bytes(session.data[offset:])), "guest poweroff missing")
    finally:
        session.close()
        log_path, log = open_log("managers", args.accel)
        with log:
            log.write(normalize(bytes(session.data)).decode(errors="replace"))
        print(f"Serial transcript: {log_path.relative_to(ROOT)}")
    print(f"PASS: packaged system, CPU, drivers, storage, packages and GPU (count {len(gpus)}) as nobody in {args.accel}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
