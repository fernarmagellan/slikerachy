use std::{io, path::Path};

use myos_api::DriverBinding;

use crate::{invalid, pci, read_bounded};

fn modalias(raw: &str) -> io::Result<&str> {
    let raw = raw.trim();
    let payload = raw.strip_prefix("pci:").ok_or_else(invalid)?;
    if payload.is_empty()
        || payload.len() > 124
        || !payload.bytes().all(|b| b.is_ascii_alphanumeric())
    {
        return Err(invalid());
    }
    Ok(raw)
}

pub fn bindings() -> io::Result<Vec<DriverBinding>> {
    let devices = pci::list()?;
    let dir = Path::new("/sys/bus/pci/devices");
    devices
        .into_iter()
        .map(|device| {
            let raw = read_bounded(dir.join(&device.bdf).join("modalias"))?;
            Ok(DriverBinding {
                bdf: device.bdf,
                modalias: modalias(&raw)?.to_owned(),
                driver: device.driver,
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn expects_pci_modalias() {
        assert_eq!(
            modalias("pci:v00008086d000046A0\n").unwrap(),
            "pci:v00008086d000046A0"
        );
        for bad in ["", "pci:", "usb:x", "pci:x/y", "pci:x\ny"] {
            assert!(modalias(bad).is_err());
        }
    }
}
