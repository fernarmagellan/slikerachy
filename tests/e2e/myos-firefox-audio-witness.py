#!/usr/bin/env python3
"""Read-only bounded proof of the guest audio route and a fixed local Firefox fixture."""

import json
import os
from pathlib import Path
import pwd
import subprocess
import time


def command(program, *args, env):
    result = subprocess.run([f"/usr/bin/{program}", *args], env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, check=True, text=True, timeout=2)
    if len(result.stdout) > 256 * 1024:
        raise ValueError("too much guest data")
    return result.stdout.strip()


def state(env):
    pulse = command("pactl", "info", env=env)
    server = next((line.partition(":")[2] for line in pulse.splitlines()
                   if line.startswith("Server Name:")), "")
    default = command("pactl", "get-default-sink", env=env)
    items = json.loads(command("pactl", "-f", "json", "list", "sinks", env=env))
    sink = next((sink for sink in items if sink["name"] == default), None)
    physical = bool(sink and default.startswith("alsa_output.") and sink["mute"] is False)
    pcms = Path("/proc/asound/pcm").read_text(encoding="utf-8")
    outputs_only = "playback" in pcms and "capture" not in pcms
    stream = False
    if physical and sink["state"].upper() == "RUNNING":
        for item in json.loads(command("pactl", "-f", "json", "list", "sink-inputs", env=env)):
            props = item.get("properties", {})
            name = (str(props.get("application.name", "")) + " " +
                    str(props.get("application.process.binary", ""))).casefold()
            if "firefox" in name and item["sink"] == sink["index"] and item.get("corked") is False:
                stream = True

    page = None
    instances = json.loads(command("hyprctl", "-j", "instances", env=env))
    if instances:
        live = env | {"HYPRLAND_INSTANCE_SIGNATURE": instances[0]["instance"]}
        window = json.loads(command("hyprctl", "-j", "activewindow", env=live))
        if window.get("class", "").casefold() in ("firefox", "org.mozilla.firefox") and window.get("xwayland") is False:
            for known in ("ready", "playing", "ended", "error"):
                if window.get("title") in (f"MYOS audio QA {known}", f"MYOS audio QA {known} — Mozilla Firefox",
                                           f"MYOS audio QA {known} - Mozilla Firefox"):
                    page = known
                    break
            else:
                page = "firefox"
    return {"pw": "PipeWire" in server, "alsa": physical, "play_only": outputs_only,
            "firefox_stream": stream, "page": page}


def main():
    uid = os.getuid()
    if uid == 0 or pwd.getpwuid(uid).pw_name != "myos-user":
        return 1
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "XDG_RUNTIME_DIR": f"/run/user/{uid}",
           "PULSE_SERVER": f"unix:/run/user/{uid}/pulse/native"}
    end = time.monotonic() + 115
    previous = None
    while time.monotonic() < end:
        try:
            snapshot = state(env)
            if snapshot != previous:
                print("MYOS_FIREFOX_AUDIO " + json.dumps(snapshot, separators=(",", ":")), flush=True)
                previous = snapshot
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
            pass
        time.sleep(0.28)
    return 0 if previous is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
