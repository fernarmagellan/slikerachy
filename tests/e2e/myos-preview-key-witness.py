#!/usr/bin/env python3
"""Bounded nonroot console evidence for a disposable preview's native client state."""

import json
import os
from pathlib import Path
import pwd
import subprocess
import time


def query(name, env):
    result = subprocess.run(["/usr/bin/hyprctl", "-j", name], env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, check=True, timeout=2)
    if len(result.stdout) > 256 * 1024:
        raise ValueError("compositor data exceeds witness limit")
    return json.loads(result.stdout)


def app_class(text):
    name = str(text).casefold()
    if name == "foot" or name == "wofi":
        return name
    if name == "firefox" or name.endswith(".firefox"):
        return "firefox"
    return "other"


def is_launcher(tree):
    if isinstance(tree, dict):
        return str(tree.get("namespace", "")).casefold() == "wofi" or any(is_launcher(x) for x in tree.values())
    if isinstance(tree, list):
        return any(is_launcher(x) for x in tree)
    return False


def main():
    uid = os.getuid()
    if uid == 0 or pwd.getpwuid(uid).pw_name != "myos-user":
        return 1
    directory = Path("/run/user") / str(uid)
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "XDG_RUNTIME_DIR": str(directory)}
    start = time.monotonic()
    signature, previous = None, None
    ids = {}
    while time.monotonic() - start < 100:
        try:
            instances = query("instances", env)
            if not instances:
                time.sleep(0.35)
                continue
            live = instances[0]["instance"]
            if signature is None:
                signature = live
            hypr = env | {"HYPRLAND_INSTANCE_SIGNATURE": live}
            clients = []
            sources = query("clients", hypr)
            if len(sources) > 64:
                raise ValueError("too many clients")
            for item in sources:
                address = item["address"]
                if address not in ids:
                    if len(ids) >= 128:
                        raise ValueError("too many distinct clients")
                    ids[address] = len(ids) + 1
                clients.append({"id": ids[address], "app": app_class(item["class"]),
                                "workspace": item["workspace"]["id"], "native": not item["xwayland"]})
            active = query("activewindow", hypr)
            workspace = query("activeworkspace", hypr)
            data = {"same_compositor": live == signature, "active": ids.get(active.get("address")),
                    "workspace": workspace["id"], "clients": clients, "launcher": is_launcher(query("layers", hypr))}
            data["clients"].sort(key=lambda client: client["id"])
            if data != previous:
                print("MYOS_KEYS_STATE " + json.dumps(data, separators=(",", ":")), flush=True)
                previous = data
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        time.sleep(0.35)
    return 0 if previous is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
