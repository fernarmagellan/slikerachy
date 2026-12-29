use std::{fs, io, path::Path};

use myos_api::BlockDevice;

use crate::{invalid, read_bounded};

const MAX_DEVICES: usize = 4096;

fn size_bytes(value: &str) -> io::Result<u64> {
    let value = value.trim();
    if value.is_empty() || !value.bytes().all(|b| b.is_ascii_digit()) {
        return Err(invalid());
    }
    value
        .parse::<u64>()
        .ok()
        .and_then(|n| n.checked_mul(512))
        .ok_or_else(invalid)
}

fn flag(value: &str) -> io::Result<bool> {
    match value.trim() {
        "0" => Ok(false),
        "1" => Ok(true),
        _ => Err(invalid()),
    }
}

fn device_name(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 128
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_.!-".contains(&b))
}

pub fn devices() -> io::Result<Vec<BlockDevice>> {
    let mut result = Vec::new();
    for entry in fs::read_dir(Path::new("/sys/block"))? {
        let entry = entry?;
        let name = entry.file_name().into_string().map_err(|_| invalid())?;
        if !device_name(&name) || result.len() >= MAX_DEVICES {
            return Err(invalid());
        }
        let path = entry.path();
        let size_bytes = size_bytes(&read_bounded(path.join("size"))?)?;
        let read_only = flag(&read_bounded(path.join("ro"))?)?;
        let removable = flag(&read_bounded(path.join("removable"))?)?;
        result.push(BlockDevice {
            name,
            size_bytes,
            read_only,
            removable,
        });
    }
    result.sort_unstable_by(|a, b| a.name.cmp(&b.name));
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn input_sectors_are_always_512_bytes() {
        assert_eq!(size_bytes("8\n").unwrap(), 4096);
        assert_eq!(size_bytes("0").unwrap(), 0);
        for bad in ["", "1 2", "+8", "36028797018963968"] {
            assert!(size_bytes(bad).is_err(), "{bad}");
        }
    }
    #[test]
    fn flags_are_not_truthy_integers() {
        assert!(!flag("0").unwrap());
        assert!(flag("1\n").unwrap());
        assert!(flag("2").is_err());
        assert!(device_name("cciss!c0d0"));
        assert!(!device_name("a/b"));
    }
}
