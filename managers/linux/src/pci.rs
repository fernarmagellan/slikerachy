use std::{fs, io, path::Path};

use myos_api::PciDevice;

use crate::{invalid, read_bounded};

const MAX_DEVICES: usize = 4096;

pub fn list() -> io::Result<Vec<PciDevice>> {
    list_in(Path::new("/sys/bus/pci/devices"))
}

fn list_in(devices_path: &Path) -> io::Result<Vec<PciDevice>> {
    let mut devices = Vec::new();
    for entry in fs::read_dir(devices_path)? {
        let entry = entry?;
        if devices.len() == MAX_DEVICES {
            return Err(invalid());
        }
        let bdf = entry.file_name().into_string().map_err(|_| invalid())?;
        if !valid_bdf(&bdf) {
            return Err(invalid());
        }
        let path = entry.path();
        let vendor_id = read_hex(&path.join("vendor"), 4)? as u16;
        let device_id = read_hex(&path.join("device"), 4)? as u16;
        let class_code = read_hex(&path.join("class"), 6)?;
        let driver = match fs::read_link(path.join("driver")) {
            Ok(target) => {
                let name = target
                    .file_name()
                    .and_then(|n| n.to_str())
                    .ok_or_else(invalid)?;
                if name.is_empty()
                    || name.len() > 128
                    || !name
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
                {
                    return Err(invalid());
                }
                name.to_owned()
            }
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                // Missing driver may also mean that the entire device disappeared.
                if !fs::metadata(&path)?.is_dir() {
                    return Err(invalid());
                }
                String::new()
            }
            Err(e) => return Err(e),
        };
        devices.push(PciDevice {
            bdf,
            vendor_id,
            device_id,
            class_code,
            driver,
        });
    }
    devices.sort_unstable_by(|a, b| a.bdf.cmp(&b.bdf));
    Ok(devices)
}

fn valid_bdf(text: &str) -> bool {
    let Some((domain, location)) = text.split_once(':') else {
        return false;
    };
    let Some((bus, location)) = location.split_once(':') else {
        return false;
    };
    let Some((slot, function)) = location.split_once('.') else {
        return false;
    };
    (4..=8).contains(&domain.len())
        && domain.bytes().all(|b| b.is_ascii_hexdigit())
        && bus.len() == 2
        && u8::from_str_radix(bus, 16).is_ok()
        && bus.bytes().all(|b| b.is_ascii_hexdigit())
        && slot.len() == 2
        && slot.bytes().all(|b| b.is_ascii_hexdigit())
        && u8::from_str_radix(slot, 16).is_ok_and(|n| n <= 31)
        && function.len() == 1
        && matches!(function.as_bytes()[0], b'0'..=b'7')
}

fn read_hex(path: &Path, digits: usize) -> io::Result<u32> {
    parse_hex(&read_bounded(path)?, digits)
}

fn parse_hex(text: &str, digits: usize) -> io::Result<u32> {
    let hex = text.trim().strip_prefix("0x").ok_or_else(invalid)?;
    if hex.len() != digits || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(invalid());
    }
    u32::from_str_radix(hex, 16).map_err(|_| invalid())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn pci_address_is_canonical() {
        assert!(valid_bdf("0000:00:1f.7"));
        assert!(valid_bdf("000001:ff:00.0"));
        for invalid in [
            "../01:00.0",
            "0000:00:20.0",
            "0000:00:00.8",
            "0:00:00.0",
            "0000:+1:00.0",
        ] {
            assert!(!valid_bdf(invalid));
        }
    }

    #[test]
    fn pci_hex_validates_width() {
        assert_eq!(parse_hex("0x8086\n", 4).unwrap(), 0x8086);
        assert_eq!(parse_hex("0x060000\n", 6).unwrap(), 0x060000);
        for invalid in ["8086", "0x12345", "0x+001", "0x 123"] {
            assert!(parse_hex(invalid, 4).is_err());
        }
    }
}
