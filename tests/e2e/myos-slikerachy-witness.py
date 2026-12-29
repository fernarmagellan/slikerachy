#!/usr/bin/env python3
"""Bounded non-root evidence for known slikerachy GUI and display state."""

import json
import os
from pathlib import Path
import pwd
import shlex
import subprocess
import time


def command(args, env, code=0):
    result = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=4, text=True, encoding="utf-8")
    if result.returncode != code or len(result.stdout) > 256 * 1024:
        raise ValueError("guest command rejected")
    return result.stdout


def hypr(name, env):
    return json.loads(command(["/usr/bin/hyprctl", "-j", name], env))


def release():
    fields = {}
    for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        if sep and name in ("ID", "NAME", "PRETTY_NAME"):
            words = shlex.split(value)
            if len(words) != 1:
                raise ValueError("invalid branded release field")
            fields[name] = words[0]
    return fields


def identity(env):
    fields = release()
    help_text = command(["/usr/bin/sky", "arch", "help"], env)
    apps = command(["/usr/bin/sky", "arch", "help", "apps"], env)
    sky = json.loads(command(["/usr/bin/sky", "arch", "status", "--json"], env))
    core = json.loads(command(["/usr/bin/myosctl", "status", "--json"], env))
    command(["/usr/bin/sky", "arch", "unsupported-test-command"], env, code=2)
    return {"name": fields["NAME"], "pretty": fields["PRETTY_NAME"], "id": fields["ID"],
            "help": "sky arch help [status|apps]" in help_text and "sky arch status [--json]" in help_text,
            "apps": "Flatpak" in apps and "Settings" in apps,
            "status": sky == core and core["os_id"] == "myos"}


def main():
    uid = os.getuid()
    if uid == 0 or pwd.getpwuid(uid).pw_name != "myos-user":
        return 1
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "XDG_RUNTIME_DIR": f"/run/user/{uid}"}
    started = time.monotonic()
    info = None
    previous = None
    while time.monotonic() - started < 135:
        try:
            if info is None:
                info = identity(env)
                print("MYOS_SLIKERACHY_ID " + json.dumps(info, separators=(",", ":")), flush=True)
            instances = hypr("instances", env)
            if not instances:
                time.sleep(0.4)
                continue
            live = env | {"HYPRLAND_INSTANCE_SIGNATURE": instances[0]["instance"]}
            output = next(monitor for monitor in hypr("monitors", live) if monitor["focused"])
            state = {"w": output["width"], "h": output["height"], "scale": output["scale"],
                     "settings": any(client.get("title") == "slikerachy Settings"
                                     and client.get("xwayland") is False
                                     and client.get("mapped") is True
                                     for client in hypr("clients", live))}
            if state != previous:
                print("MYOS_SLIKERACHY_GUI " + json.dumps(state, separators=(",", ":")), flush=True)
                previous = state
        except (OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError):
            pass
        time.sleep(0.4)
    return 0 if info is not None and previous is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
