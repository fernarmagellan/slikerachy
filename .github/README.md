# slikerachy at a glance

slikerachy is an Arch-based x86-64 guest system built around Hyprland, a
Rust service and CLI, and typed D-Bus interfaces. This repository is the
source for a tested development checkpoint, not a ready-to-install release.
It uses the stock Arch Linux kernel and signed Arch user-space packages.

## Try the desktop

From the project checkout, with the signed inputs staged:

```sh
make doctor PROFILE=vm
make preview-online ACCEL=kvm
```

The online preview starts a disposable non-root guest without a password.
Super+Space opens the app menu; Super+B opens Firefox; Super+I opens
Settings. Open the terminal with Super+Enter and run `sky arch help`.
Use `make preview ACCEL=kvm` for the offline preview. No preview shares
host directories or preserves its guest overlay. Online mode uses user NAT,
which is not an outbound firewall. [README.md](../README.md) contains the
authenticated personal-guest workflow and signed-input instructions.

## Read more

- [Detailed source README](../README.md)
- [Verified status and support boundaries](../PROJECT_STATUS.md)
- [Documentation companion](https://github.com/fernarmagellan/slikerachy-docs)
- [Kernel and boot companion](https://github.com/fernarmagellan/slikerachy-kernel)
- [System API contracts](../docs/api/SYSTEM_API.md)

The tracked checkpoint remains intact. The live ISO, physical installation,
and a comprehensive mutation/update/recovery API are not verified.
