use myos_api::{
    BlockDevice, BlockInventory, CpuEntry, CpuTopology, DriverBinding, DriverBindings,
    InstalledPackage, PackageInventory,
};
use myos_api::{GpuDevice, GpuInventory};
use myos_ipc::GpuProxy;
use myos_ipc::{CpuProxy, DriversProxy, PackagesProxy, StorageProxy};
use std::{fmt, future::Future, io};

use async_io::Timer;
use futures_lite::future;
use myos_api::{MemoryInfo, PciDevice, PciInventory, Status, SystemInfo};
use myos_ipc::{
    DEADLINE, HardwareProxy, MemoryProxy, SYSTEM_BUS_ADDRESS, SystemProxy, is_unix_path_address,
};
use zbus::{Connection, connection::Builder};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Error {
    InvalidAddress,
    Unavailable,
    Timeout,
    Internal,
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::InvalidAddress => "expected a single unix:path=/absolute/socket address",
            Self::Unavailable => "Core OS service or requested information unavailable",
            Self::Timeout => "Core OS service timed out",
            Self::Internal => "Core OS service returned an unexpected result",
        })
    }
}

impl std::error::Error for Error {}

fn remote_error(err: zbus::Error) -> Error {
    match err {
        zbus::Error::InputOutput(e) if e.kind() == io::ErrorKind::TimedOut => Error::Timeout,
        zbus::Error::InputOutput(_) => Error::Unavailable,
        zbus::Error::MethodError(name, _, _) => match name.as_str() {
            "org.freedesktop.DBus.Error.NoReply"
            | "org.freedesktop.DBus.Error.Timeout"
            | "org.myos.Error.Timeout" => Error::Timeout,
            "org.freedesktop.DBus.Error.ServiceUnknown"
            | "org.freedesktop.DBus.Error.NameHasNoOwner"
            | "org.myos.Error.Unavailable" => Error::Unavailable,
            _ => Error::Internal,
        },
        _ => Error::Internal,
    }
}

async fn deadline<T>(request: impl Future<Output = Result<T, Error>>) -> Result<T, Error> {
    future::race(request, async {
        Timer::after(DEADLINE).await;
        Err(Error::Timeout)
    })
    .await
}

#[derive(Clone)]
pub struct Client(Connection);

impl Client {
    pub async fn connect(address: Option<&str>) -> Result<Self, Error> {
        let address = address.unwrap_or(SYSTEM_BUS_ADDRESS);
        if !is_unix_path_address(address) {
            return Err(Error::InvalidAddress);
        }
        let builder = Builder::address(address).map_err(|_| Error::InvalidAddress)?;
        let connection = deadline(async {
            builder
                .method_timeout(DEADLINE)
                .build()
                .await
                .map_err(|_| Error::Unavailable)
        })
        .await?;
        Ok(Self(connection))
    }

    pub async fn status(&self) -> Result<Status, Error> {
        deadline(async {
            let proxy = SystemProxy::new(&self.0).await.map_err(remote_error)?;
            let (os_id, os_version, api_major, daemon_version) =
                proxy.get_status().await.map_err(remote_error)?;
            Ok(Status {
                os_id,
                os_version,
                api_major,
                daemon_version,
            })
        })
        .await
    }

    pub async fn system_info(&self) -> Result<SystemInfo, Error> {
        deadline(async {
            let proxy = SystemProxy::new(&self.0).await.map_err(remote_error)?;
            let (kernel_release, architecture, uptime_seconds) =
                proxy.get_info().await.map_err(remote_error)?;
            Ok(SystemInfo {
                kernel_release,
                architecture,
                uptime_seconds,
            })
        })
        .await
    }

    pub async fn pci_inventory(&self) -> Result<PciInventory, Error> {
        deadline(async {
            let proxy = HardwareProxy::new(&self.0).await.map_err(remote_error)?;
            let devices = proxy
                .list_pci_devices()
                .await
                .map_err(remote_error)?
                .into_iter()
                .map(
                    |(bdf, vendor_id, device_id, class_code, driver)| PciDevice {
                        bdf,
                        vendor_id,
                        device_id,
                        class_code,
                        driver,
                    },
                )
                .collect();
            Ok(PciInventory { devices })
        })
        .await
    }

    pub async fn cpu_topology(&self) -> Result<CpuTopology, Error> {
        deadline(async {
            let proxy = CpuProxy::new(&self.0).await.map_err(remote_error)?;
            let (online, present, entries) = proxy.get_topology().await.map_err(remote_error)?;
            Ok(CpuTopology {
                online,
                present,
                entries: entries
                    .into_iter()
                    .map(|(cpu_id, package_id, core_id)| CpuEntry {
                        cpu_id,
                        package_id,
                        core_id,
                    })
                    .collect(),
            })
        })
        .await
    }

    pub async fn driver_bindings(&self) -> Result<DriverBindings, Error> {
        deadline(async {
            let proxy = DriversProxy::new(&self.0).await.map_err(remote_error)?;
            let bindings = proxy
                .list_bindings()
                .await
                .map_err(remote_error)?
                .into_iter()
                .map(|(bdf, modalias, driver)| DriverBinding {
                    bdf,
                    modalias,
                    driver,
                })
                .collect();
            Ok(DriverBindings { bindings })
        })
        .await
    }

    pub async fn block_devices(&self) -> Result<BlockInventory, Error> {
        deadline(async {
            let proxy = StorageProxy::new(&self.0).await.map_err(remote_error)?;
            let devices = proxy
                .list_block_devices()
                .await
                .map_err(remote_error)?
                .into_iter()
                .map(|(name, size_bytes, read_only, removable)| BlockDevice {
                    name,
                    size_bytes,
                    read_only,
                    removable,
                })
                .collect();
            Ok(BlockInventory { devices })
        })
        .await
    }

    pub async fn installed_packages(&self) -> Result<PackageInventory, Error> {
        deadline(async {
            let proxy = PackagesProxy::new(&self.0).await.map_err(remote_error)?;
            let packages = proxy
                .list_installed()
                .await
                .map_err(remote_error)?
                .into_iter()
                .map(|(name, version)| InstalledPackage { name, version })
                .collect();
            Ok(PackageInventory { packages })
        })
        .await
    }

    pub async fn gpu_inventory(&self) -> Result<GpuInventory, Error> {
        deadline(async {
            let proxy = GpuProxy::new(&self.0).await.map_err(remote_error)?;
            let devices = proxy
                .list_devices()
                .await
                .map_err(remote_error)?
                .into_iter()
                .map(
                    |(
                        id,
                        pci_slot,
                        vendor_id,
                        device_id,
                        pci_class,
                        driver,
                        primary_nodes,
                        render_nodes,
                    )| {
                        Ok(GpuDevice {
                            id,
                            pci_slot: optional(pci_slot)?,
                            vendor_id: optional(vendor_id)?,
                            device_id: optional(device_id)?,
                            pci_class: optional(pci_class)?,
                            driver: optional(driver)?,
                            primary_nodes,
                            render_nodes,
                        })
                    },
                )
                .collect::<Result<_, Error>>()?;
            Ok(GpuInventory { devices })
        })
        .await
    }

    pub async fn capabilities(&self) -> Result<Vec<String>, Error> {
        deadline(async {
            let proxy = SystemProxy::new(&self.0).await.map_err(remote_error)?;
            proxy.list_capabilities().await.map_err(remote_error)
        })
        .await
    }

    pub async fn memory_info(&self) -> Result<MemoryInfo, Error> {
        deadline(async {
            let proxy = MemoryProxy::new(&self.0).await.map_err(remote_error)?;
            let (total_bytes, available_bytes, swap_total_bytes, swap_free_bytes) =
                proxy.get_info().await.map_err(remote_error)?;
            Ok(MemoryInfo {
                total_bytes,
                available_bytes,
                swap_total_bytes,
                swap_free_bytes,
            })
        })
        .await
    }
}

pub fn block_on<T>(f: impl Future<Output = T>) -> T {
    future::block_on(f)
}

fn optional<T>(mut values: Vec<T>) -> Result<Option<T>, Error> {
    if values.len() > 1 {
        return Err(Error::Internal);
    }
    Ok(values.pop())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn handles_only_zero_or_one_wire_value() {
        assert_eq!(optional(Vec::<u16>::new()), Ok(None));
        assert_eq!(optional(vec![0u16]), Ok(Some(0)));
        assert_eq!(optional(vec![1, 2]), Err(Error::Internal));
    }
}
