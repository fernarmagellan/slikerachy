use serde::Serialize;

pub const API_MAJOR: u32 = 1;
pub const CAPABILITIES: &[&str] = &[
    "system.status",
    "system.info",
    "memory.info",
    "hardware.list",
    "cpu.info",
    "drivers.list",
    "storage.list",
    "packages.list",
    "gpu.info",
];

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct Status {
    pub os_id: String,
    pub os_version: String,
    pub api_major: u32,
    pub daemon_version: String,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct SystemInfo {
    pub kernel_release: String,
    pub architecture: String,
    pub uptime_seconds: u64,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct MemoryInfo {
    pub total_bytes: u64,
    pub available_bytes: u64,
    pub swap_total_bytes: u64,
    pub swap_free_bytes: u64,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct PciDevice {
    pub bdf: String,
    pub vendor_id: u16,
    pub device_id: u16,
    pub class_code: u32,
    /// Empty for a device without a bound driver.
    pub driver: String,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct PciInventory {
    pub devices: Vec<PciDevice>,
}

#[derive(Debug, Serialize)]
pub struct CpuEntry {
    pub cpu_id: u32,
    pub package_id: u32,
    pub core_id: u32,
}
#[derive(Debug, Serialize)]
pub struct CpuTopology {
    pub online: Vec<u32>,
    pub present: Vec<u32>,
    pub entries: Vec<CpuEntry>,
}
#[derive(Debug, Serialize)]
pub struct DriverBinding {
    pub bdf: String,
    pub modalias: String,
    pub driver: String,
}
#[derive(Debug, Serialize)]
pub struct DriverBindings {
    pub bindings: Vec<DriverBinding>,
}
#[derive(Debug, Serialize)]
pub struct BlockDevice {
    pub name: String,
    pub size_bytes: u64,
    pub read_only: bool,
    pub removable: bool,
}
#[derive(Debug, Serialize)]
pub struct BlockInventory {
    pub devices: Vec<BlockDevice>,
}

#[derive(Debug, Serialize)]
pub struct InstalledPackage {
    pub name: String,
    pub version: String,
}
#[derive(Debug, Serialize)]
pub struct PackageInventory {
    pub packages: Vec<InstalledPackage>,
}

#[derive(Debug, Serialize)]
pub struct GpuDevice {
    pub id: String,
    pub pci_slot: Option<String>,
    pub vendor_id: Option<u16>,
    pub device_id: Option<u16>,
    pub pci_class: Option<u32>,
    pub driver: Option<String>,
    pub primary_nodes: Vec<String>,
    pub render_nodes: Vec<String>,
}

#[derive(Debug, Serialize)]
pub struct GpuInventory {
    pub devices: Vec<GpuDevice>,
}
