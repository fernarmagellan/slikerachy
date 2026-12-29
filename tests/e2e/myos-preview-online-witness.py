#!/usr/bin/env python3
"""Bounded guest-only preview evidence; no input, browser storage, or outbound calls."""

import ipaddress
import json
import os
from pathlib import Path
import pwd
import subprocess
import time


def run(args, env):
    result = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                            check=True, timeout=2, text=True)
    if len(result.stdout) > 256 * 1024:
        raise ValueError("too much guest data")
    return result.stdout.strip()


def query(name, env):
    return json.loads(run(["/usr/bin/hyprctl", "-j", name], env))


def network(env):
    routes = json.loads(run(["/usr/bin/ip", "-j", "-4", "route", "show", "default"], env))
    if len(routes) != 1 or routes[0].get("protocol") != "dhcp":
        return False
    device = routes[0]["dev"]
    if not device.isascii() or not device.isalnum():
        return False
    driver = (Path("/sys/class/net") / device / "device/driver").resolve(strict=True)
    if driver.name != "virtio_net":
        return False
    addrs = json.loads(run(["/usr/bin/ip", "-j", "-4", "addr", "show", "dev", device], env))
    assigned = any(a.get("scope") == "global" and ipaddress.IPv4Address(a["local"]).is_private
                   for group in addrs for a in group["addr_info"])
    dns = run(["/usr/bin/resolvectl", "dns", device], env).partition(":")[2].split()
    return bool(assigned and any(ipaddress.IPv4Address(x).is_private for x in dns if "." in x))


def page_title(window):
    if window.get("xwayland") is not False:
        return None
    cls = str(window.get("class", "")).casefold()
    if cls not in ("firefox", "org.mozilla.firefox"):
        return None
    title = str(window.get("title", "")).casefold()
    if "problem loading" in title or "offline" in title or "potential security risk" in title:
        return "error"
    if "before you continue to google" in title or title.startswith("google consent"):
        return "google-consent"
    if title in ("google", "google — mozilla firefox", "google - mozilla firefox"):
        return "google"
    if "mozilla" in title and ("about" in title or "internet" in title or "mission" in title):
        return "mozilla"
    return "firefox"


def main():
    uid = os.getuid()
    if uid == 0 or pwd.getpwuid(uid).pw_name != "myos-user":
        return 1
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "XDG_RUNTIME_DIR": f"/run/user/{uid}"}
    start = time.monotonic()
    try:
        _, version = run(["/usr/bin/pacman", "-Q", "firefox"], env).split()
    except (OSError, ValueError, subprocess.SubprocessError):
        return 1
    previous = None
    while time.monotonic() - start < 105:
        try:
            net = network(env)
            instances = query("instances", env)
            if not instances:
                time.sleep(0.45)
                continue
            hypr = env | {"HYPRLAND_INSTANCE_SIGNATURE": instances[0]["instance"]}
            event = {"dhcp_dns": net, "firefox_version": version,
                     "native_firefox": page_title(query("activewindow", hypr))}
            if event != previous:
                print("MYOS_ONLINE_STATE " + json.dumps(event, separators=(",", ":")), flush=True)
                previous = event
        except (OSError, KeyError, ValueError, subprocess.SubprocessError):
            pass
        time.sleep(0.45)
    return 0 if previous is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
