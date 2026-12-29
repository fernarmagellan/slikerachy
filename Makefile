SHELL := /bin/bash
.DEFAULT_GOAL := help

export CARGO_HOME := $(CURDIR)/out/cargo-home
export CARGO_TARGET_DIR := $(CURDIR)/target
CARGO ?= cargo
PYTHON ?= python3
PROFILE ?= all
ACCEL ?= tcg
ARCH_DEMO_IMAGE ?=
MYOS_REPO_DIR ?=
PACKAGE_FIXTURE_ISO ?=
PACKAGE_FIXTURE_FINGERPRINT ?=
DESKTOP_TEST_PASSWORD_FILE ?=
DESKTOP_RUNTIME ?= $(if $(wildcard out/demo/managers-v3/SHA256SUM),managers-v3,$(if $(wildcard out/demo/managers-v2/SHA256SUM),managers-v2,current))
DESKTOP_IMAGE ?= desktop
DESKTOP_CACHE ?= desktop-cache-safe
PREVIEW_IMAGE ?= desktop-preview-keys
ONLINE_PREVIEW_IMAGE ?= desktop-preview-slikerachy-audio
PREVIEW_RESOLUTION ?=
PREVIEW_AUDIO ?=
NETWORK ?= off
PERSIST ?= no

.PHONY: help doctor bootstrap build release test smoke early-boot-smoke lint run boot-image boot boot-check uefi-image boot-uefi desktop-image desktop start preview preview-online preview-online-check preview-slikerachy-check preview-audio-check preview-check preview-keys-check desktop-check rootfs sandbox disk vm vm-iso iso packages repo package-guest-check benchmark clean

help:
	@printf '%s\n' 'Core OS development targets (all write output is project-local):' \
	  '  make doctor [PROFILE=native|images|vm|all]  Check dependencies without changing the host' \
	  '  make bootstrap        Show readiness without installing host packages' \
	  '  make build / release  Build the locked Rust workspace' \
	  '  make test / lint      Run unit and private D-Bus tests / check formatting and Clippy' \
	  '  make run              Run the CLI against the daemon on a disposable private bus' \
	  '  make boot-image       Build the offline demo from explicit signed local inputs (see docs/BOOT.md)' \
	  '  make boot / boot-check  Launch / verify the disposable offline Core OS serial demo' \
	  '  make uefi-image / boot-uefi  Build / launch the normal-auth UEFI disk' \
	  '  make desktop-image / start Build a guest login and launch the default Hyprland desktop' \
	  '  make preview          Open Hyprland with Omarchy-style shortcuts in an offline disposable guest' \
	  '  make preview-online   Open the slikerachy online guest, without a password' \
	  '  make preview-keys-check Verify the shortcuts by sending real keys to a disposable QEMU guest' \
	  '  make preview-slikerachy-check Verify the brand, sky, display and real Settings behavior' \
	  '  make preview-audio-check Test Firefox playback with a local generated tone only' \
	  '  NETWORK=nat opts the desktop guest into Internet; offline is the default' \
	  '  PERSIST=yes saves the personal guest overlay; disposable is the default' \
	  '  make desktop-check   Test real rendering/login with a private temporary QA credential' \
	  '  make early-boot-smoke Verify direct kernel + project PID 1 under QEMU (not full OS)' \
	  '  make rootfs / sandbox Assemble the guest userspace / start an isolated environment' \
	  '  make disk / vm        Build / boot a guest QCOW2 file' \
	  '  make iso / vm-iso      Build / boot the live image' \
	  '  make packages / repo   Build project packages / stage the guest repository' \
	  '  make package-guest-check  Verify signed fixture transactions in disposable guest' \
	  '  make benchmark        Measure actual CLI + IPC startup time' \
	  '  make clean            Remove only validated project artifacts'

doctor:
	@bash scripts/doctor.sh "$(PROFILE)"

bootstrap:
	@bash scripts/bootstrap.sh "$(PROFILE)"

build:
	$(CARGO) build --locked --workspace

release:
	$(CARGO) build --locked --workspace --release

test: build
	$(CARGO) test --locked --workspace
	$(PYTHON) -B tests/e2e/private_bus.py

smoke: build
	$(PYTHON) -B tests/e2e/private_bus.py

early-boot-smoke:
	@bash tests/e2e/early_boot.sh "--$(ACCEL)"

lint:
	$(CARGO) fmt --all -- --check
	$(CARGO) clippy --locked --workspace --all-targets -- -D warnings

run: build
	dbus-run-session -- $(PYTHON) -B tools/native_session.py run

boot-image:
	@bash scripts/demo-image.sh "$(ARCH_DEMO_IMAGE)" "$(MYOS_REPO_DIR)"

boot:
	@bash scripts/demo-boot.sh "--$(ACCEL)"

boot-check:
	$(PYTHON) -B tests/e2e/guest_serial.py --medium demo --accel "$(ACCEL)"

uefi-image:
	@bash scripts/demo-uefi-image.sh "$(ARCH_DEMO_IMAGE)"

boot-uefi:
	@bash scripts/demo-uefi-boot.sh "--$(ACCEL)"

desktop-image:
	@DESKTOP_RUNTIME="$(DESKTOP_RUNTIME)" DESKTOP_ARTIFACT_NAME="$(DESKTOP_IMAGE)" MYOS_DESKTOP_CACHE_NAME="$(DESKTOP_CACHE)" bash scripts/desktop-provision.sh "$(ARCH_DEMO_IMAGE)"

desktop:
	@slot="$(DESKTOP_IMAGE)"; flags=(); \
	  [[ "$$slot" =~ ^desktop(-[a-z0-9][a-z0-9-]{0,31})?$$ ]] || { echo "Invalid personal desktop name" >&2; exit 2; }; \
	  case "$$slot" in desktop-qa-*|*-qa|desktop-validation|desktop-preview|desktop-preview-keys|desktop-preview-online|desktop-preview-slikerachy|desktop-preview-slikerachy-audio) echo "QA and preview image names are reserved; choose a personal name such as desktop-apps" >&2; exit 2;; esac; \
	  case "$(NETWORK)" in off) ;; nat) flags+=(--nat);; *) echo "Use NETWORK=off or NETWORK=nat" >&2; exit 2;; esac; \
	  case "$(PERSIST)" in no) ;; yes) flags+=(--persistent);; *) echo "Use PERSIST=no or PERSIST=yes" >&2; exit 2;; esac; \
	  dir="out/demo/$$slot"; \
	  test ! -L "$$dir" && test -f "$$dir/.personal-provisioned" && test ! -L "$$dir/.personal-provisioned" && test -f "$$dir/myos-desktop.qcow2" || { printf 'No personal desktop image named %s. Run make desktop-image DESKTOP_IMAGE=%s once to choose the guest password.\n' "$$slot" "$$slot" >&2; exit 2; }; \
	  MYOS_DESKTOP_ARTIFACT_NAME="$$slot" bash scripts/desktop-vm.sh "--$(ACCEL)" "$${flags[@]}"

start: desktop

preview:
	@test "$(NETWORK)" = off || { echo 'This preview is offline. Use make preview-online for a separate disposable guest with internet.' >&2; exit 2; }
	@test "$(PERSIST)" = no || { echo 'Preview is always disposable (PERSIST=no).' >&2; exit 2; }
	@bash scripts/desktop-preview.sh "--$(ACCEL)" "$(ARCH_DEMO_IMAGE)" "$(PREVIEW_IMAGE)"

preview-online:
	@test "$(PERSIST)" = no || { echo 'Online preview is always disposable (PERSIST=no).' >&2; exit 2; }
	@case "$(NETWORK)" in off|nat) ;; *) echo 'Online preview uses its built-in NAT; omit NETWORK.' >&2; exit 2;; esac
	@NETWORK=nat PERSIST=no PREVIEW_RESOLUTION="$(PREVIEW_RESOLUTION)" PREVIEW_AUDIO="$(PREVIEW_AUDIO)" bash scripts/desktop-preview.sh --online "--$(ACCEL)" "$(ARCH_DEMO_IMAGE)" "$(ONLINE_PREVIEW_IMAGE)"

preview-check:
	$(PYTHON) -B tests/e2e/desktop_preview.py --accel "$(ACCEL)"

preview-keys-check:
	$(PYTHON) -B tests/e2e/desktop_preview_keys.py --accel "$(ACCEL)"

preview-online-check:
	$(PYTHON) -B tests/e2e/desktop_preview_online.py --accel "$(ACCEL)" --diagnostic

preview-slikerachy-check:
	$(PYTHON) -B tests/e2e/desktop_preview_slikerachy.py --accel "$(ACCEL)"

preview-audio-check:
	$(PYTHON) -B tests/e2e/desktop_preview_audio.py --accel "$(ACCEL)"

desktop-check:
	@test -n "$(DESKTOP_TEST_PASSWORD_FILE)" || { echo "Specify DESKTOP_TEST_PASSWORD_FILE for the isolated QA image" >&2; exit 2; }
	$(PYTHON) -B tests/e2e/desktop_graphics.py --accel "$(ACCEL)" --password-file "$(DESKTOP_TEST_PASSWORD_FILE)"

rootfs:
	@bash scripts/rootfs.sh

sandbox:
	@bash scripts/sandbox.sh

disk:
	@bash scripts/disk.sh

vm:
	@bash scripts/vm.sh disk

vm-iso:
	@bash scripts/vm.sh iso

iso:
	@bash scripts/iso.sh

packages: release
	@bash scripts/packages.sh

repo: packages
	@bash scripts/repo.sh

package-guest-check:
	@test -n "$(PACKAGE_FIXTURE_ISO)" && test -n "$(PACKAGE_FIXTURE_FINGERPRINT)" || { echo "Specify PACKAGE_FIXTURE_ISO and PACKAGE_FIXTURE_FINGERPRINT (see tests/package/README.md)" >&2; exit 2; }
	$(PYTHON) -B tests/package/verify-guest.py "$(PACKAGE_FIXTURE_ISO)" "$(PACKAGE_FIXTURE_FINGERPRINT)" --accel "$(ACCEL)"

benchmark: release
	dbus-run-session -- $(PYTHON) -B tools/native_session.py benchmark

clean:
	@bash scripts/clean.sh
