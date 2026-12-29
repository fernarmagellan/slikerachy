//! Read-only PCI and DRM GPU inventory. No device nodes are opened.
use std::{
    collections::BTreeMap,
    fs::{self, File},
    io::{self, Read},
    path::{Path, PathBuf},
};

const MAX_ENTRIES: usize = 8192;

#[derive(Debug, PartialEq, Eq)]
pub struct Gpu {
    /// PCI address if available; otherwise a kernel device path relative to sysfs.
    pub id: String,
    pub pci_slot: Option<String>,
    pub vendor_id: Option<u16>,
    pub device_id: Option<u16>,
    pub pci_class: Option<u32>,
    /// Functional device driver, not necessarily the PCI transport driver.
    pub driver: Option<String>,
    pub primary_nodes: Vec<String>,
    pub render_nodes: Vec<String>,
}

pub fn inventory() -> io::Result<Vec<Gpu>> {
    inventory_in(Path::new("/sys"))
}

fn inventory_in(sys: &Path) -> io::Result<Vec<Gpu>> {
    let sys = sys.canonicalize()?;
    let devices = sys.join("devices");
    if !fs::metadata(&devices)?.is_dir() {
        return Err(invalid());
    }
    let pci_entries = entries(&sys.join("bus/pci/devices"))?;
    let drm_entries = entries(&sys.join("class/drm"))?;
    if pci_entries.is_none() && drm_entries.is_none() {
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            "PCI and DRM inventory sources unavailable",
        ));
    }

    let mut gpus = BTreeMap::new();
    let mut pci = BTreeMap::new();
    for alias in pci_entries.into_iter().flatten() {
        let path = device_path(&alias, &devices)?;
        let class = hex(&path.join("class"), 6)?;
        pci.insert(path.clone(), class);
        if class >> 16 == 0x03 {
            let gpu = details(&sys, &path, Some((&path, class)))?;
            gpus.insert(path, gpu);
        }
    }

    for alias in drm_entries.into_iter().flatten() {
        let Some(name) = alias.file_name().and_then(|x| x.to_str()) else {
            return Err(invalid());
        };
        let primary = node_name(name, "card");
        if !primary && !node_name(name, "renderD") {
            continue; // Connector directories and legacy control nodes are not GPUs.
        }
        let path = device_path(&alias.join("device"), &devices)?;
        // Do not use an upstream PCI bridge as the GPU identity for platform/USB DRM.
        let transport = if let Some(&class) = pci.get(&path) {
            Some((path.as_path(), class))
        } else if link_name(&path.join("subsystem"))?.as_deref() == Some("virtio") {
            path.parent()
                .and_then(|p| pci.get(p).map(|class| (p, *class)))
        } else {
            None
        };
        let key = transport.map_or(path.as_path(), |(p, _)| p);
        if !gpus.contains_key(key) {
            gpus.insert(key.to_path_buf(), details(&sys, &path, transport)?);
        }
        let gpu = gpus.get_mut(key).ok_or_else(invalid)?;
        // First functional node replaces any transport-only PCI driver.
        if gpu.primary_nodes.is_empty() && gpu.render_nodes.is_empty() {
            gpu.driver = driver(&path)?;
        }
        let nodes = if primary {
            &mut gpu.primary_nodes
        } else {
            &mut gpu.render_nodes
        };
        nodes.push(name.to_owned());
    }
    let mut result: Vec<_> = gpus.into_values().collect();
    for gpu in &mut result {
        gpu.primary_nodes.sort_unstable();
        gpu.render_nodes.sort_unstable();
    }
    result.sort_unstable_by(|a, b| a.id.cmp(&b.id));
    Ok(result)
}

fn details(sys: &Path, path: &Path, pci: Option<(&Path, u32)>) -> io::Result<Gpu> {
    let (id, pci_slot, vendor_id, device_id, pci_class) = if let Some((path, class)) = pci {
        let slot = path
            .file_name()
            .and_then(|x| x.to_str())
            .ok_or_else(invalid)?;
        (
            slot.to_owned(),
            Some(slot.to_owned()),
            Some(hex(&path.join("vendor"), 4)? as u16),
            Some(hex(&path.join("device"), 4)? as u16),
            Some(class),
        )
    } else {
        let path = path.strip_prefix(sys).map_err(|_| invalid())?;
        let path = path.to_str().ok_or_else(invalid)?;
        (format!("/{path}"), None, None, None, None)
    };
    Ok(Gpu {
        id,
        pci_slot,
        vendor_id,
        device_id,
        pci_class,
        driver: driver(path)?,
        primary_nodes: Vec::new(),
        render_nodes: Vec::new(),
    })
}

fn link_name(path: &Path) -> io::Result<Option<String>> {
    match fs::read_link(path) {
        Ok(link) => {
            let name = link
                .file_name()
                .and_then(|x| x.to_str())
                .ok_or_else(invalid)?;
            if name.len() > 128
                || !name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
            {
                return Err(invalid());
            }
            Ok(Some(name.to_owned()))
        }
        Err(err) if err.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(err) => Err(err),
    }
}

fn driver(path: &Path) -> io::Result<Option<String>> {
    let result = link_name(&path.join("driver"))?;
    // A missing driver is valid only while the device still exists.
    if result.is_none() && !fs::metadata(path)?.is_dir() {
        return Err(invalid());
    }
    Ok(result)
}

fn entries(path: &Path) -> io::Result<Option<Vec<PathBuf>>> {
    let iter = match fs::read_dir(path) {
        Ok(iter) => iter,
        Err(err) if err.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(err) => return Err(err),
    };
    let mut result = Vec::new();
    for entry in iter {
        if result.len() == MAX_ENTRIES {
            return Err(invalid());
        }
        result.push(entry?.path());
    }
    Ok(Some(result))
}

fn device_path(path: &Path, devices: &Path) -> io::Result<PathBuf> {
    let path = path.canonicalize()?;
    if path == devices || !path.starts_with(devices) || !fs::metadata(&path)?.is_dir() {
        return Err(invalid());
    }
    Ok(path)
}

fn node_name(name: &str, prefix: &str) -> bool {
    name.strip_prefix(prefix)
        .is_some_and(|n| !n.is_empty() && n.len() <= 10 && n.bytes().all(|b| b.is_ascii_digit()))
}

fn hex(path: &Path, width: usize) -> io::Result<u32> {
    let mut contents = String::new();
    File::open(path)?.take(32).read_to_string(&mut contents)?;
    let digits = contents
        .trim_end_matches('\n')
        .strip_prefix("0x")
        .ok_or_else(invalid)?;
    if digits.len() != width || !digits.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(invalid());
    }
    u32::from_str_radix(digits, 16).map_err(|_| invalid())
}

fn invalid() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "invalid GPU inventory")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{
        os::unix::fs::symlink,
        sync::atomic::{AtomicUsize, Ordering},
    };

    static NEXT: AtomicUsize = AtomicUsize::new(0);
    struct Fixture(PathBuf);

    impl Fixture {
        fn new() -> Self {
            let path = std::env::temp_dir().join(format!(
                "myos-gpu-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&path).unwrap();
            for name in ["devices", "bus/pci/devices", "class/drm"] {
                fs::create_dir_all(path.join(name)).unwrap();
            }
            Self(path)
        }

        fn device(&self, name: &str) -> PathBuf {
            let path = self.0.join("devices").join(name);
            fs::create_dir_all(&path).unwrap();
            path
        }

        fn pci(&self, name: &str, class: &str, vendor: &str) -> PathBuf {
            let path = self.device(name);
            for (name, value) in [("class", class), ("vendor", vendor), ("device", "0x1234\n")] {
                fs::write(path.join(name), value).unwrap();
            }
            symlink(&path, self.0.join("bus/pci/devices").join(name)).unwrap();
            path
        }

        fn node(&self, name: &str, device: &Path) {
            let path = self.0.join("class/drm").join(name);
            fs::create_dir(&path).unwrap();
            symlink(device, path.join("device")).unwrap();
        }
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn empty_differs_from_unavailable() {
        let fake = Fixture::new();
        assert!(inventory_in(&fake.0).unwrap().is_empty());
        fs::remove_dir(fake.0.join("bus/pci/devices")).unwrap();
        fs::remove_dir(fake.0.join("class/drm")).unwrap();
        assert_eq!(
            inventory_in(&fake.0).unwrap_err().kind(),
            io::ErrorKind::NotFound
        );
    }

    #[test]
    fn joins_virtio_nodes_and_keeps_unbound_adapter() {
        let fake = Fixture::new();
        let transit = fake.pci("0000:00:02.0", "0x030000\n", "0x1af4\n");
        symlink("/kernel/drivers/virtio-pci", transit.join("driver")).unwrap();
        let virtio = fake.device("0000:00:02.0/virtio0");
        symlink("/kernel/bus/virtio", virtio.join("subsystem")).unwrap();
        symlink("/kernel/drivers/virtio_gpu", virtio.join("driver")).unwrap();
        fake.node("renderD128", &virtio);
        fake.node("card0", &virtio);
        fake.node("card0-Virtual-1", &virtio);
        fake.pci("0000:00:03.0", "0x030200\n", "0x1002\n");
        fake.pci("0000:00:04.0", "0x020000\n", "0x8086\n");
        let result = inventory_in(&fake.0).unwrap();
        assert_eq!(result.len(), 2);
        assert_eq!(result[0].id, "0000:00:02.0");
        assert_eq!(result[0].driver.as_deref(), Some("virtio_gpu"));
        assert_eq!(result[0].primary_nodes, ["card0"]);
        assert_eq!(result[0].render_nodes, ["renderD128"]);
        assert_eq!(result[1].vendor_id, Some(0x1002));
        assert_eq!(result[1].driver, None);
    }

    #[test]
    fn platform_and_broken_nodes_are_distinct() {
        let fake = Fixture::new();
        let path = fake.device("platform/simple-framebuffer.0");
        fake.node("card1", &path);
        let result = inventory_in(&fake.0).unwrap();
        assert_eq!(result[0].id, "/devices/platform/simple-framebuffer.0");
        assert_eq!(result[0].pci_class, None);
        fs::remove_dir(path).unwrap();
        assert_eq!(
            inventory_in(&fake.0).unwrap_err().kind(),
            io::ErrorKind::NotFound
        );
    }

    #[test]
    fn rejects_bad_or_escaping_sources() {
        let fake = Fixture::new();
        let path = fake.pci("0000:00:02.0", "0x030000", "not-hex");
        assert_eq!(
            inventory_in(&fake.0).unwrap_err().kind(),
            io::ErrorKind::InvalidData
        );
        fs::write(path.join("vendor"), "0x10de\n").unwrap();
        fake.node("card0", &fake.0);
        assert_eq!(
            inventory_in(&fake.0).unwrap_err().kind(),
            io::ErrorKind::InvalidData
        );
    }
}
