use myos_ipc::{
    BlockDeviceWire, CPU_PATH, CpuEntryWire, DRIVERS_PATH, DriverBindingWire, InstalledPackageWire,
    PACKAGES_PATH, STORAGE_PATH,
};
use myos_ipc::{GPU_PATH, GpuDeviceWire};
use std::sync::atomic::{AtomicBool, Ordering};
use std::{io, process::ExitCode};

use async_signal::{Signal, Signals};
use clap::{ArgGroup, Parser};
use futures_lite::{StreamExt, future};
use myos_api::CAPABILITIES;
use myos_ipc::{
    BUS_NAME, HARDWARE_PATH, MEMORY_PATH, PciDeviceWire, SYSTEM_BUS_ADDRESS, SYSTEM_PATH,
    ServiceError, is_unix_path_address,
};

#[derive(Parser)]
#[command(version, about = "Core OS read-only system daemon")]
#[command(group(ArgGroup::new("bus").required(true).args(["system", "bus_address"])))]
struct Args {
    /// Use the fixed local system bus socket (for Core OS guests).
    #[arg(long)]
    system: bool,
    /// Use an explicit private Unix D-Bus socket.
    #[arg(long, value_parser = private_address)]
    bus_address: Option<String>,
}

fn private_address(value: &str) -> Result<String, String> {
    if is_unix_path_address(value) {
        Ok(value.into())
    } else {
        Err("expected unix:path=/absolute/socket".into())
    }
}

fn backend_error(error: io::Error) -> ServiceError {
    match error.kind() {
        io::ErrorKind::InvalidData => {
            ServiceError::Internal("unexpected Linux telemetry format".into())
        }
        _ => ServiceError::Unavailable("Linux telemetry unavailable".into()),
    }
}

// Keep out-argument tuples explicit: zbus inspects their syntax to generate named XML args.
struct System;

#[zbus::interface(name = "org.myos.System1", spawn = false)]
impl System {
    #[zbus(out_args("os_id", "os_version", "api_major", "daemon_version"))]
    fn get_status(&self) -> Result<(String, String, u32, String), ServiceError> {
        let v = myos_linux::status(env!("CARGO_PKG_VERSION")).map_err(backend_error)?;
        Ok((v.os_id, v.os_version, v.api_major, v.daemon_version))
    }

    #[zbus(out_args("kernel_release", "architecture", "uptime_seconds"))]
    fn get_info(&self) -> Result<(String, String, u64), ServiceError> {
        let v = myos_linux::system_info().map_err(backend_error)?;
        Ok((v.kernel_release, v.architecture, v.uptime_seconds))
    }

    #[zbus(out_args("capabilities"))]
    fn list_capabilities(&self) -> Vec<String> {
        CAPABILITIES.iter().map(|s| (*s).to_owned()).collect()
    }
}

struct Memory;

#[zbus::interface(name = "org.myos.Memory1", spawn = false)]
impl Memory {
    #[zbus(out_args(
        "total_bytes",
        "available_bytes",
        "swap_total_bytes",
        "swap_free_bytes"
    ))]
    fn get_info(&self) -> Result<(u64, u64, u64, u64), ServiceError> {
        let v = myos_linux::memory_info().map_err(backend_error)?;
        Ok((
            v.total_bytes,
            v.available_bytes,
            v.swap_total_bytes,
            v.swap_free_bytes,
        ))
    }
}

struct Hardware;

#[zbus::interface(name = "org.myos.Hardware1", spawn = false)]
impl Hardware {
    #[zbus(out_args("devices"))]
    fn list_pci_devices(&self) -> Result<Vec<PciDeviceWire>, ServiceError> {
        Ok(myos_linux::pci::list()
            .map_err(backend_error)?
            .into_iter()
            .map(|d| (d.bdf, d.vendor_id, d.device_id, d.class_code, d.driver))
            .collect())
    }
}

struct Cpu;

#[zbus::interface(name = "org.myos.CPU1", spawn = false)]
impl Cpu {
    #[allow(
        clippy::type_complexity,
        reason = "zbus requires a literal tuple to assign named wire outputs"
    )]
    #[zbus(out_args("online", "present", "entries"))]
    fn get_topology(&self) -> Result<(Vec<u32>, Vec<u32>, Vec<CpuEntryWire>), ServiceError> {
        let cpu = myos_linux::cpu::topology().map_err(backend_error)?;
        Ok((
            cpu.online,
            cpu.present,
            cpu.entries
                .into_iter()
                .map(|v| (v.cpu_id, v.package_id, v.core_id))
                .collect(),
        ))
    }
}

struct Drivers;

#[zbus::interface(name = "org.myos.Drivers1", spawn = false)]
impl Drivers {
    #[zbus(out_args("bindings"))]
    fn list_bindings(&self) -> Result<Vec<DriverBindingWire>, ServiceError> {
        Ok(myos_linux::drivers::bindings()
            .map_err(backend_error)?
            .into_iter()
            .map(|v| (v.bdf, v.modalias, v.driver))
            .collect())
    }
}

struct Storage;

#[zbus::interface(name = "org.myos.Storage1", spawn = false)]
impl Storage {
    #[zbus(out_args("devices"))]
    fn list_block_devices(&self) -> Result<Vec<BlockDeviceWire>, ServiceError> {
        Ok(myos_linux::storage::devices()
            .map_err(backend_error)?
            .into_iter()
            .map(|v| (v.name, v.size_bytes, v.read_only, v.removable))
            .collect())
    }
}

struct Packages;
static PACKAGE_QUERY: AtomicBool = AtomicBool::new(false);
struct PackagePermit;
impl Drop for PackagePermit {
    fn drop(&mut self) {
        PACKAGE_QUERY.store(false, Ordering::Release);
    }
}

#[zbus::interface(name = "org.myos.Packages1")]
impl Packages {
    #[zbus(out_args("packages"))]
    async fn list_installed(&self) -> Result<Vec<InstalledPackageWire>, ServiceError> {
        PACKAGE_QUERY
            .compare_exchange(false, true, Ordering::Acquire, Ordering::Relaxed)
            .map_err(|_| ServiceError::Unavailable("package inventory busy".into()))?;
        let permit = PackagePermit;
        let packages = blocking::unblock(move || {
            let _permit = permit;
            myos_packages::list_installed()
        })
        .await
        .map_err(|e| match e {
            myos_packages::InventoryError::Timeout => {
                ServiceError::Timeout("package inventory timed out".into())
            }
            myos_packages::InventoryError::MalformedOutput
            | myos_packages::InventoryError::LimitExceeded => {
                ServiceError::Internal("package inventory result invalid or too large".into())
            }
            _ => ServiceError::Unavailable("package inventory unavailable".into()),
        })?;
        Ok(packages.into_iter().map(|v| (v.name, v.version)).collect())
    }
}

struct Gpu;

#[zbus::interface(name = "org.myos.GPU1", spawn = false)]
impl Gpu {
    #[zbus(out_args("devices"))]
    fn list_devices(&self) -> Result<Vec<GpuDeviceWire>, ServiceError> {
        Ok(myos_linux::gpu::inventory()
            .map_err(backend_error)?
            .into_iter()
            .map(|v| {
                (
                    v.id,
                    v.pci_slot.into_iter().collect(),
                    v.vendor_id.into_iter().collect(),
                    v.device_id.into_iter().collect(),
                    v.pci_class.into_iter().collect(),
                    v.driver.into_iter().collect(),
                    v.primary_nodes,
                    v.render_nodes,
                )
            })
            .collect())
    }
}

async fn run(args: Args) -> Result<(), &'static str> {
    let mut signals = Signals::new([Signal::Term, Signal::Int])
        .map_err(|_| "could not register shutdown signals")?;
    let address = args.bus_address.as_deref().unwrap_or(SYSTEM_BUS_ADDRESS);
    let builder = zbus::connection::Builder::address(address)
        .and_then(|b| b.serve_at(SYSTEM_PATH, System))
        .and_then(|b| b.serve_at(MEMORY_PATH, Memory))
        .and_then(|b| b.serve_at(HARDWARE_PATH, Hardware))
        .and_then(|b| b.serve_at(CPU_PATH, Cpu))
        .and_then(|b| b.serve_at(DRIVERS_PATH, Drivers))
        .and_then(|b| b.serve_at(STORAGE_PATH, Storage))
        .and_then(|b| b.serve_at(PACKAGES_PATH, Packages))
        .and_then(|b| b.serve_at(GPU_PATH, Gpu))
        .map_err(|_| "could not configure D-Bus service")?;
    let conn = future::race(
        async {
            let connection = builder
                .build()
                .await
                .map_err(|_| "could not connect to D-Bus")?;
            let reply = connection
                .request_name_with_flags(BUS_NAME, zbus::fdo::RequestNameFlags::DoNotQueue.into())
                .await
                .map_err(|_| "could not claim org.myos")?;
            match reply {
                zbus::fdo::RequestNameReply::PrimaryOwner
                | zbus::fdo::RequestNameReply::AlreadyOwner => Ok(connection),
                _ => Err("org.myos is already owned"),
            }
        },
        async {
            async_io::Timer::after(myos_ipc::DEADLINE).await;
            Err("D-Bus startup timed out")
        },
    )
    .await?;
    eprintln!("myosd: D-Bus service ready");
    let mut messages = zbus::MessageStream::from(&conn);
    future::race(
        async {
            let _ = signals.next().await;
            Ok(())
        },
        async {
            while let Some(Ok(_)) = messages.next().await {}
            Err("D-Bus connection closed")
        },
    )
    .await
}

fn main() -> ExitCode {
    match future::block_on(run(Args::parse())) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("myosd: {error}");
            ExitCode::FAILURE
        }
    }
}
