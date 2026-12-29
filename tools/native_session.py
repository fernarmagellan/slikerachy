#!/usr/bin/env python3
"""Real unprivileged read-only CLI calls on a disposable development bus."""
import argparse
import json
import math
import os
import re
from pathlib import Path
import statistics
import subprocess
import sys
import time


def call_cli(cli, address):
    return subprocess.run(
        [str(cli), "--bus-address", address, "status", "--json"],
        text=True,
        capture_output=True,
        timeout=8,
        check=False,
    )


def validated_status(result):
    if result.returncode != 0:
        raise RuntimeError(f"status failed (exit {result.returncode}): {result.stderr.strip()}")
    payload = json.loads(result.stdout)
    if not isinstance(payload, dict) or payload.get("api_major") != 1:
        raise RuntimeError("invalid System1 status response")
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run", "benchmark"])
    parser.add_argument("--samples", default=25, type=int)
    args = parser.parse_args()
    if not 1 <= args.samples <= 1000:
        parser.error("--samples must be between 1 and 1000")
    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    match = re.fullmatch(r"(unix:path=/[^,;]+)(?:,guid=[0-9a-fA-F]{32})?", address)
    if match is None:
        raise RuntimeError("start this through dbus-run-session on a private Unix path bus")
    address = match.group(1)
    profile = "debug" if args.action == "run" else "release"
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target")) / profile
    daemon = subprocess.Popen([str(target / "myosd"), "--bus-address", address])
    try:
        deadline = time.monotonic() + 8
        while True:
            result = call_cli(target / "myosctl", address)
            if result.returncode == 0:
                status = validated_status(result)
                break
            if daemon.poll() is not None or time.monotonic() >= deadline:
                validated_status(result)
            time.sleep(0.05)
        if args.action == "run":
            print(json.dumps(status, indent=2))
            return 0
        for _ in range(3):
            validated_status(call_cli(target / "myosctl", address))
        samples = []
        for _ in range(args.samples):
            began = time.perf_counter_ns()
            result = call_cli(target / "myosctl", address)
            ended = time.perf_counter_ns()
            validated_status(result)
            samples.append((ended - began) / 1_000_000)
        ordered = sorted(samples)
        print(json.dumps({
            "metric": "myosctl status --json, warm private bus, release binaries",
            "samples": len(ordered),
            "min_ms": round(ordered[0], 3),
            "median_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[math.ceil(len(ordered) * 0.95) - 1], 3),
            "max_ms": round(ordered[-1], 3),
        }, indent=2))
        return 0
    finally:
        if daemon.poll() is None:
            daemon.terminate()
            try:
                daemon.wait(timeout=3)
            except subprocess.TimeoutExpired:
                daemon.kill()
                daemon.wait(timeout=3)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"native-session: {exc}", file=sys.stderr)
        sys.exit(1)
