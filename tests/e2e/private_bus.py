#!/usr/bin/env python3
"""Exercise the actual daemon wire API and CLI on an isolated unprivileged bus."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import re
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
NAME = "org.myos"
API = {
    "/org/myos/System": {
        "org.myos.System1": {
            "GetStatus": (("os_id", "s"), ("os_version", "s"), ("api_major", "u"), ("daemon_version", "s")),
            "GetInfo": (("kernel_release", "s"), ("architecture", "s"), ("uptime_seconds", "t")),
            "ListCapabilities": (("capabilities", "as"),),
        },
    },
    "/org/myos/Hardware": {
        "org.myos.Hardware1": {
            "ListPciDevices": (("devices", "a(sqqus)"),),
        },
    },
    "/org/myos/Memory": {
        "org.myos.Memory1": {
            "GetInfo": (("total_bytes", "t"), ("available_bytes", "t"), ("swap_total_bytes", "t"), ("swap_free_bytes", "t")),
        },
    },
    "/org/myos/CPU": {
        "org.myos.CPU1": {
            "GetTopology": (("online", "au"), ("present", "au"), ("entries", "a(uuu)")),
        },
    },
    "/org/myos/Drivers": {
        "org.myos.Drivers1": {"ListBindings": (("bindings", "a(sss)"),)},
    },
    "/org/myos/Storage": {
        "org.myos.Storage1": {"ListBlockDevices": (("devices", "a(stbb)"),)},
    },
    "/org/myos/GPU": {
        "org.myos.GPU1": {"ListDevices": (("devices", "a(sasaqaqauasasas)"),)},
    },
    "/org/myos/Packages": {
        "org.myos.Packages1": {"ListInstalled": (("packages", "a(ss)"),)},
    },
}
BUS_CONFIG = """<busconfig>
  <type>session</type>
  <listen>unix:tmpdir=/unused</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="org.freedesktop.DBus"/>
    <allow send_destination="org.myos"/>
    <allow send_requested_reply="true"/>
    <allow receive_requested_reply="true"/>
    <allow own="org.myos"/>
  </policy>
</busconfig>
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def wait_for(label, probe, process):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        require(process.poll() is None, f"{label}: exited {process.returncode}")
        if probe():
            return
        time.sleep(0.05)
    raise RuntimeError(f"{label}: readiness deadline exceeded")


def validate(value, signature):
    if signature == "s":
        return isinstance(value, str)
    if signature in ("q", "u", "t"):
        return type(value) is int and 0 <= value < (1 << {"q": 16, "u": 32, "t": 64}[signature])
    if signature == "b":
        return type(value) is bool
    if signature.startswith("a(") and signature.endswith(")"):
        fields = re.findall(r"a?[bsqut]", signature[2:-1])
        return "".join(fields) == signature[2:-1] and isinstance(value, list) and all(
            isinstance(row, list) and len(row) == len(fields)
            and all(validate(item, part) for item, part in zip(row, fields))
            for row in value
        )
    if signature in ("as", "au", "aq"):
        return isinstance(value, list) and all(validate(item, signature[1]) for item in value)
    return False


def contract_from_xml(xml, interface):
    node = ET.fromstring(xml).find(f"./interface[@name='{interface}']")
    require(node is not None, f"missing {interface} in introspection")
    actual = {}
    for method in node.findall("method"):
        args = tuple(method.findall("arg"))
        require(all(a.get("direction", "in") == "out" for a in args),
                f"{interface}.{method.get('name')} unexpectedly accepts arguments")
        actual[method.get("name")] = tuple((a.get("name"), a.get("type")) for a in args)
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, default=ROOT / "target/debug")
    parser.add_argument("--contract-only", action="store_true", help="check committed XML without launching processes")
    args = parser.parse_args()
    for object_path, interfaces in API.items():
        for interface, methods in interfaces.items():
            manifest = (ROOT / "docs/api" / f"{interface}.xml").read_bytes()
            require(ET.fromstring(manifest).get("name") == object_path, f"{interface}: wrong documented object path")
            require(contract_from_xml(manifest, interface) == methods, f"{interface}: documented ABI drift")
    if args.contract_only:
        print("PASS: checked-in XML matches the expected wire ABI")
        return
    require(os.geteuid() != 0, "run as a regular user, not root")
    daemon = args.bin_dir.resolve() / "myosd"
    cli = args.bin_dir.resolve() / "myosctl"
    for executable in (daemon, cli):
        require(executable.is_file() and os.access(executable, os.X_OK), f"build first: missing {executable}")
    for tool in ("dbus-daemon", "busctl"):
        require(shutil.which(tool), f"missing test dependency: {tool}")
    env = dict(os.environ)
    for key in ("DBUS_STARTER_ADDRESS", "DBUS_STARTER_BUS_TYPE"):
        env.pop(key, None)

    out = ROOT / "out"
    require(not out.is_symlink(), "unsafe test output directory")
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="test-dbus-", dir=out) as directory:
        work = Path(directory)
        address = f"unix:path={work / 'bus'}"
        require(len(os.fsencode(work / "bus")) < 108 and not any(c in address for c in ",;%"),
                "test socket path too long or requires D-Bus escaping")
        for key in ("DBUS_SYSTEM_BUS_ADDRESS", "DBUS_SESSION_BUS_ADDRESS"):
            env[key] = address
        config = work / "bus.conf"
        config.write_text(BUS_CONFIG, encoding="utf-8")

        def run(argv, expected=0):
            result = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=10)
            if expected is not None:
                require(result.returncode == expected,
                        f"{argv[-3:]}: expected exit {expected}, got {result.returncode}: {result.stderr.strip()}")
            return result

        def bus(*parts, expected=0):
            return run(["busctl", f"--address={address}", "--timeout=2s", *parts], expected)

        def command(*parts, expected=0):
            return run([str(cli), f"--bus-address={address}", *parts], expected)

        try:
            with ExitStack() as processes:
                def start(label, argv):
                    log = processes.enter_context((work / f"{label}.log").open("w"))
                    process = subprocess.Popen(argv, env=env, stdout=log, stderr=subprocess.STDOUT)
                    processes.callback(stop, process)
                    return process

                broker = start("broker", ["dbus-daemon", "--nofork", f"--config-file={config}", f"--address={address}"])
                wait_for("private broker", lambda: (work / "bus").is_socket() and bus("list", expected=None).returncode == 0, broker)
                command("status", "--json", expected=3)
                server = start("myosd", [str(daemon), f"--bus-address={address}"])
                first_path = next(iter(API))
                wait_for("myosd", lambda: bus("introspect", NAME, first_path, expected=None).returncode == 0, server)

                results = {}
                for path, interfaces in API.items():
                    xml = bus("--xml-interface", "introspect", NAME, path).stdout
                    for interface, methods in interfaces.items():
                        actual = contract_from_xml(xml, interface)
                        require(actual == methods, f"introspection mismatch: {interface}: got {actual!r}, expected {methods!r}")
                        for method, outputs in methods.items():
                            response = json.loads(bus("--json=short", "call", NAME, path, interface, method).stdout)
                            require(response["type"] == "".join(signature for _, signature in outputs),
                                    f"{interface}.{method}: wrong wire signature {response['type']}")
                            data = response["data"]
                            require(len(data) == len(outputs), f"{interface}.{method}: wrong output arity")
                            require(all(validate(value, signature) for value, (_, signature) in zip(data, outputs)),
                                    f"{interface}.{method}: wrong output values {data!r}")
                            results[interface, method] = dict(zip((name for name, _ in outputs), data))

                status = results["org.myos.System1", "GetStatus"]
                require(status["api_major"] == 1, "unexpected API major")
                require(status["os_id"] and status["daemon_version"], "missing OS or daemon identity")
                capabilities = results["org.myos.System1", "ListCapabilities"]["capabilities"]
                require(set(capabilities) == {"system.status", "system.info", "memory.info", "hardware.list",
                                              "cpu.info", "drivers.list", "storage.list", "packages.list", "gpu.info"},
                        f"wrong capabilities: {capabilities}")
                for parts, result, volatile in (
                    (("status",), status, set()),
                    (("system", "info"), results["org.myos.System1", "GetInfo"], {"uptime_seconds"}),
                    (("memory", "info"), results["org.myos.Memory1", "GetInfo"], {"available_bytes", "swap_free_bytes"}),
                ):
                    reported = json.loads(command(*parts, "--json").stdout)
                    require(reported.keys() == result.keys(), f"{parts}: wrong JSON keys {reported.keys()}")
                    for key, value in result.items():
                        if key in volatile:
                            require(validate(reported[key], "t"), f"{parts}: invalid {key}")
                        else:
                            require(reported[key] == value, f"{parts}: {key} differs from wire response")
                    if parts == ("memory", "info"):
                        require(0 <= reported["available_bytes"] <= reported["total_bytes"]
                                and 0 <= reported["swap_free_bytes"] <= reported["swap_total_bytes"],
                                "inconsistent memory counters")
                pci_fields = ("bdf", "vendor_id", "device_id", "class_code", "driver")
                wire_pci = results["org.myos.Hardware1", "ListPciDevices"]["devices"]
                cli_pci = json.loads(command("hardware", "list", "--json").stdout)
                require(cli_pci == {"devices": [dict(zip(pci_fields, row)) for row in wire_pci]},
                        "PCI CLI result differs from wire response")
                names = [row["bdf"] for row in cli_pci["devices"]]
                require(names == sorted(set(names)), "PCI identities not unique/sorted")
                pci_root = Path("/sys/bus/pci/devices")
                require(pci_root.is_dir(), "no readable Linux PCI sysfs for independent assertion")
                known = []
                for dev in sorted(pci_root.iterdir()):
                    require(re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}[.][0-7]", dev.name),
                            "kernel exposed unexpected PCI identity")
                    driver = dev / "driver"
                    known.append((dev.name, int((dev / "vendor").read_text(), 16),
                                  int((dev / "device").read_text(), 16), int((dev / "class").read_text(), 16),
                                  os.path.basename(os.readlink(driver)) if driver.is_symlink() else ""))
                require([tuple(row) for row in wire_pci] == known, "PCI wire inventory differs from independent Linux sysfs")
                print(f"PASS: {len(names)} PCI devices matched independent Linux sysfs over the real CLI and D-Bus")
                def inventory(parts, interface, method, collection, fields):
                    wire = results[interface, method]
                    expected = wire | {collection: [dict(zip(fields, row)) for row in wire[collection]]}
                    cli_value = json.loads(command(*parts, "--json").stdout)
                    require(cli_value == expected, f"{parts}: CLI result differs from D-Bus wire")
                    return wire

                cpu = inventory(("cpu", "info"), "org.myos.CPU1", "GetTopology", "entries",
                                ("cpu_id", "package_id", "core_id"))
                def cpu_list(selector):
                    items = Path(f"/sys/devices/system/cpu/{selector}").read_text().strip().split(",")
                    return sorted(i for token in items for first, _, last in [token.partition("-")]
                                  for i in range(int(first), int(last or first) + 1))

                require(cpu["online"] == cpu_list("online") and cpu["present"] == cpu_list("present"),
                        "CPU topology online/present differs from Linux sysfs")
                require([row[0] for row in cpu["entries"]] == cpu["online"],
                        "CPU topology entries do not match online CPUs")
                for cpu_id, package_id, core_id in cpu["entries"]:
                    topology = Path(f"/sys/devices/system/cpu/cpu{cpu_id}/topology")
                    require(package_id == int((topology / "physical_package_id").read_text())
                            and core_id == int((topology / "core_id").read_text()),
                            "CPU package/core differs from Linux sysfs")

                drivers = inventory(("drivers", "list"), "org.myos.Drivers1", "ListBindings", "bindings",
                                    ("bdf", "modalias", "driver"))
                expected_drivers = [[name, (pci_root / name / "modalias").read_text().strip(), driver]
                                    for name, _, _, _, driver in known]
                require(drivers["bindings"] == expected_drivers,
                        "driver bindings differ from Linux sysfs")

                storage = inventory(("storage", "list"), "org.myos.Storage1", "ListBlockDevices", "devices",
                                    ("name", "size_bytes", "read_only", "removable"))
                expected_storage = [[p.name, int((p / "size").read_text()) * 512,
                                     bool(int((p / "ro").read_text())), bool(int((p / "removable").read_text()))]
                                    for p in sorted(Path("/sys/block").iterdir())]
                require(storage["devices"] == expected_storage, "storage inventory differs from Linux sysfs")

                packages = inventory(("packages", "list"), "org.myos.Packages1", "ListInstalled", "packages",
                                     ("name", "version"))
                query = run(["/usr/bin/pacman", "-Q"]).stdout
                require(sorted(packages["packages"]) == sorted(line.split() for line in query.splitlines()),
                        "installed inventory differs from read-only pacman -Q")
                print("PASS: CPU topology, PCI bindings, block and installed-package inventories match real sources")
                gpu_wire = results["org.myos.GPU1", "ListDevices"]["devices"]
                gpu_fields = ("id", "pci_slot", "vendor_id", "device_id", "pci_class", "driver",
                              "primary_nodes", "render_nodes")
                expected_pci_gpus = {name for name, _, _, class_code, _ in known if class_code >> 16 == 3}
                require(expected_pci_gpus <= {row[0] for row in gpu_wire}, "GPU inventory lost a PCI display device")
                require(len({row[0] for row in gpu_wire}) == len(gpu_wire), "GPU identities are not unique")
                drm = Path("/sys/class/drm")
                expected_drm = sorted(node.name for node in drm.iterdir()
                                      if re.fullmatch(r"(card|renderD)[0-9]+", node.name)) if drm.is_dir() else []
                require(sorted(node for row in gpu_wire for field in row[6:] for node in field) == expected_drm,
                        "GPU inventory differs from independent DRM sysfs")
                for row in gpu_wire:
                    require(all(len(values) <= 1 for values in row[1:6]), "GPU optional field contains multiple values")
                expected_gpu = {"devices": [dict(zip(gpu_fields, [row[0], *[x[0] if x else None for x in row[1:6]],
                                                                  *row[6:]])) for row in gpu_wire]}
                require(json.loads(command("gpu", "info", "--json").stdout) == expected_gpu,
                        "GPU CLI JSON differs from wire response")
                print(f"PASS: {len(gpu_wire)} GPUs match PCI display and DRM sysfs identities")
                # A working bus is in env; an explicit wrong address must not fall back to it.
                wrong_address = f"unix:path={work / 'missing'}"
                run([str(cli), f"--bus-address={wrong_address}", "status", "--json"], expected=3)
                run([str(cli), "--bus-address=tcp:host=localhost", "status"], expected=2)
                command("unknown-command", expected=2)
                bad_method = bus("call", NAME, first_path, "org.myos.System1", "UnknownMethod", expected=None)
                require(bad_method.returncode != 0, "unknown D-Bus method unexpectedly succeeded")
                server.send_signal(signal.SIGSTOP)
                try:
                    command("status", "--json", expected=4)
                finally:
                    server.send_signal(signal.SIGCONT)
                stop(server)
                require(server.returncode == 0, f"myosd: unclean SIGTERM exit {server.returncode}")
                command("status", "--json", expected=3)
                restarted = start("myosd-restart", [str(daemon), f"--bus-address={address}"])
                wait_for("restarted myosd", lambda: command("status", "--json", expected=None).returncode == 0,
                         restarted)
                require(json.loads(command("status", "--json").stdout) == status, "status changed after restart")
        except Exception:
            for path in sorted(work.glob("*.log")):
                print(f"--- {path.name} ---\n{path.read_text()[-8192:]}", file=sys.stderr)
            raise

    print("PASS: private-bus wire ABI, real daemon, CLI JSON, invalid command/method, address checks, timeout, daemon absence/restart")
    print("NOT TESTED: packaged system-bus policy, service UID, activation, hardening or guest boot")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
