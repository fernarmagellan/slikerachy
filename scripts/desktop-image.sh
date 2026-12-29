#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
exec env MYOS_IMAGE_PROFILE=desktop bash scripts/demo-uefi-image.sh "$@"
