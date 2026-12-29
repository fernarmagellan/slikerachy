use std::time::Duration;

pub const BUS_NAME: &str = "org.myos";
pub const SYSTEM_PATH: &str = "/org/myos/System";
pub const MEMORY_PATH: &str = "/org/myos/Memory";
pub const SYSTEM_BUS_ADDRESS: &str = "unix:path=/run/dbus/system_bus_socket";
pub const DEADLINE: Duration = Duration::from_secs(5);

pub type StatusWire = (String, String, u32, String);
pub type SystemInfoWire = (String, String, u64);
pub type MemoryInfoWire = (u64, u64, u64, u64);

#[zbus::proxy(
    interface = "org.myos.System1",
    default_service = "org.myos",
    default_path = "/org/myos/System",
    gen_blocking = false
)]
pub trait System {
    fn get_status(&self) -> zbus::Result<StatusWire>;
    fn get_info(&self) -> zbus::Result<SystemInfoWire>;
    fn list_capabilities(&self) -> zbus::Result<Vec<String>>;
}

#[zbus::proxy(
    interface = "org.myos.Memory1",
    default_service = "org.myos",
    default_path = "/org/myos/Memory",
    gen_blocking = false
)]
pub trait Memory {
    fn get_info(&self) -> zbus::Result<MemoryInfoWire>;
}

#[derive(Debug, zbus::DBusError)]
#[zbus(prefix = "org.myos.Error")]
pub enum ServiceError {
    Unavailable(String),
    Timeout(String),
    Internal(String),
    #[zbus(error)]
    ZBus(zbus::Error),
}

/// Accept exactly one non-abstract Unix socket, not a transport list or TCP.
pub fn is_unix_path_address(value: &str) -> bool {
    value.strip_prefix("unix:path=").is_some_and(|path| {
        path.starts_with('/')
            && path.len() > 1
            && path.len() <= 255
            && path
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"/._-".contains(&b))
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn accepts_only_local_socket_address() {
        assert!(is_unix_path_address("unix:path=/tmp/private-bus"));
        for value in [
            "tcp:host=localhost",
            "unix:abstract=other",
            "unix:path=a",
            "unix:path=/tmp/a;tcp:host=localhost",
            "unix:path=/tmp/a,guid=abc",
            "unix:path=/tmp/%61",
        ] {
            assert!(!is_unix_path_address(value));
        }
    }
}

pub const HARDWARE_PATH: &str = "/org/myos/Hardware";
pub type PciDeviceWire = (String, u16, u16, u32, String);

#[zbus::proxy(
    interface = "org.myos.Hardware1",
    default_service = "org.myos",
    default_path = "/org/myos/Hardware",
    gen_blocking = false
)]
pub trait Hardware {
    fn list_pci_devices(&self) -> zbus::Result<Vec<PciDeviceWire>>;
}

pub const CPU_PATH: &str = "/org/myos/CPU";
pub const DRIVERS_PATH: &str = "/org/myos/Drivers";
pub const STORAGE_PATH: &str = "/org/myos/Storage";
pub const PACKAGES_PATH: &str = "/org/myos/Packages";
pub type CpuEntryWire = (u32, u32, u32);
pub type CpuTopologyWire = (Vec<u32>, Vec<u32>, Vec<CpuEntryWire>);
pub type DriverBindingWire = (String, String, String);
pub type BlockDeviceWire = (String, u64, bool, bool);
pub type InstalledPackageWire = (String, String);

#[zbus::proxy(
    interface = "org.myos.CPU1",
    default_service = "org.myos",
    default_path = "/org/myos/CPU",
    gen_blocking = false
)]
pub trait Cpu {
    fn get_topology(&self) -> zbus::Result<CpuTopologyWire>;
}
#[zbus::proxy(
    interface = "org.myos.Drivers1",
    default_service = "org.myos",
    default_path = "/org/myos/Drivers",
    gen_blocking = false
)]
pub trait Drivers {
    fn list_bindings(&self) -> zbus::Result<Vec<DriverBindingWire>>;
}
#[zbus::proxy(
    interface = "org.myos.Storage1",
    default_service = "org.myos",
    default_path = "/org/myos/Storage",
    gen_blocking = false
)]
pub trait Storage {
    fn list_block_devices(&self) -> zbus::Result<Vec<BlockDeviceWire>>;
}
#[zbus::proxy(
    interface = "org.myos.Packages1",
    default_service = "org.myos",
    default_path = "/org/myos/Packages",
    gen_blocking = false
)]
pub trait Packages {
    fn list_installed(&self) -> zbus::Result<Vec<InstalledPackageWire>>;
}

pub const GPU_PATH: &str = "/org/myos/GPU";
pub type GpuDeviceWire = (
    String,
    Vec<String>,
    Vec<u16>,
    Vec<u16>,
    Vec<u32>,
    Vec<String>,
    Vec<String>,
    Vec<String>,
);

#[zbus::proxy(
    interface = "org.myos.GPU1",
    default_service = "org.myos",
    default_path = "/org/myos/GPU",
    gen_blocking = false
)]
pub trait Gpu {
    fn list_devices(&self) -> zbus::Result<Vec<GpuDeviceWire>>;
}
