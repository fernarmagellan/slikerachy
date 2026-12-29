#!/usr/bin/env bash
source "$(dirname -- "${BASH_SOURCE[0]}")/image-common.sh"
need systemd-nspawn
(( EUID != 0 )) || die 'this host workflow does not use root'
[[ -d out/rootfs && ! -L out/rootfs ]] || die 'run make rootfs first'
systemd-nspawn --directory="$project/out/rootfs" --ephemeral --private-users=managed \
  --private-network --register=no --settings=no --resolv-conf=off --timezone=off \
  -- /usr/bin/bash || die 'unprivileged nspawn failed; do not retry as host root'
