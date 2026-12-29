use std::{
    io::{self, Write},
    process::ExitCode,
};

use clap::{Parser, Subcommand};
use myos_sdk::{Client, Error};
use serde::Serialize;

#[derive(Parser)]
#[command(version, about = "Read-only Core OS control client")]
struct Args {
    /// Connect explicitly to a private Unix D-Bus socket instead of the system bus.
    #[arg(long, global = true)]
    bus_address: Option<String>,
    /// Emit a JSON object.
    #[arg(long, global = true)]
    json: bool,
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    Status,
    System {
        #[command(subcommand)]
        command: InfoCommand,
    },
    Memory {
        #[command(subcommand)]
        command: InfoCommand,
    },
    Hardware {
        #[command(subcommand)]
        command: ListCommand,
    },
    Cpu {
        #[command(subcommand)]
        command: InfoCommand,
    },
    Drivers {
        #[command(subcommand)]
        command: ListCommand,
    },
    Storage {
        #[command(subcommand)]
        command: ListCommand,
    },
    Packages {
        #[command(subcommand)]
        command: ListCommand,
    },
    Gpu {
        #[command(subcommand)]
        command: InfoCommand,
    },
}

#[derive(Subcommand)]
enum InfoCommand {
    Info,
}

#[derive(Subcommand)]
enum ListCommand {
    List,
}

fn output<T: Serialize>(data: &T, json: bool, human: impl FnOnce() -> String) -> io::Result<()> {
    let mut out = io::stdout().lock();
    if json {
        serde_json::to_writer(&mut out, data)?;
        writeln!(out)
    } else {
        writeln!(out, "{}", human())
    }
}

async fn run(args: Args) -> Result<(), Result<Error, io::Error>> {
    let client = Client::connect(args.bus_address.as_deref())
        .await
        .map_err(Ok)?;
    match args.command {
        Command::Status => {
            let v = client.status().await.map_err(Ok)?;
            output(&v, args.json, || {
                format!(
                    "OS: {}{}\nAPI major: {}\nDaemon: {}",
                    v.os_id,
                    if v.os_version.is_empty() {
                        String::new()
                    } else {
                        format!(" {}", v.os_version)
                    },
                    v.api_major,
                    v.daemon_version
                )
            })
        }
        Command::System {
            command: InfoCommand::Info,
        } => {
            let v = client.system_info().await.map_err(Ok)?;
            output(&v, args.json, || {
                format!(
                    "Kernel: {}\nArchitecture: {}\nUptime: {} s",
                    v.kernel_release, v.architecture, v.uptime_seconds
                )
            })
        }
        Command::Hardware {
            command: ListCommand::List,
        } => {
            let result = client.pci_inventory().await.map_err(Ok)?;
            output(&result, args.json, || {
                if result.devices.is_empty() {
                    return "No PCI devices".into();
                }
                result
                    .devices
                    .iter()
                    .map(|d| {
                        format!(
                            "{} {:04x}:{:04x} class {:06x} {}",
                            d.bdf,
                            d.vendor_id,
                            d.device_id,
                            d.class_code,
                            if d.driver.is_empty() {
                                "(unbound)"
                            } else {
                                &d.driver
                            }
                        )
                    })
                    .collect::<Vec<_>>()
                    .join("\n")
            })
        }
        Command::Cpu {
            command: InfoCommand::Info,
        } => {
            let r = client.cpu_topology().await.map_err(Ok)?;
            output(&r, args.json, || {
                let mut lines = vec![format!(
                    "CPU: {} online / {} present",
                    r.online.len(),
                    r.present.len()
                )];
                lines.extend(r.entries.iter().map(|v| {
                    format!(
                        "CPU {}: package {}, core {}",
                        v.cpu_id, v.package_id, v.core_id
                    )
                }));
                lines.join("\n")
            })
        }
        Command::Drivers {
            command: ListCommand::List,
        } => {
            let r = client.driver_bindings().await.map_err(Ok)?;
            output(&r, args.json, || {
                if r.bindings.is_empty() {
                    return "No PCI devices".into();
                }
                r.bindings
                    .iter()
                    .map(|v| {
                        format!(
                            "{} {} {}",
                            v.bdf,
                            if v.driver.is_empty() {
                                "(unbound)"
                            } else {
                                &v.driver
                            },
                            v.modalias
                        )
                    })
                    .collect::<Vec<_>>()
                    .join("\n")
            })
        }
        Command::Storage {
            command: ListCommand::List,
        } => {
            let r = client.block_devices().await.map_err(Ok)?;
            output(&r, args.json, || {
                if r.devices.is_empty() {
                    return "No block devices".into();
                }
                r.devices
                    .iter()
                    .map(|v| {
                        format!(
                            "{} {} bytes, {}{}",
                            v.name,
                            v.size_bytes,
                            if v.read_only {
                                "read-only"
                            } else {
                                "not marked read-only"
                            },
                            if v.removable { ", removable media" } else { "" }
                        )
                    })
                    .collect::<Vec<_>>()
                    .join("\n")
            })
        }
        Command::Packages {
            command: ListCommand::List,
        } => {
            let r = client.installed_packages().await.map_err(Ok)?;
            output(&r, args.json, || {
                if r.packages.is_empty() {
                    return "No installed native packages".into();
                }
                r.packages
                    .iter()
                    .map(|v| format!("{} {}", v.name, v.version))
                    .collect::<Vec<_>>()
                    .join("\n")
            })
        }
        Command::Gpu {
            command: InfoCommand::Info,
        } => {
            let r = client.gpu_inventory().await.map_err(Ok)?;
            output(&r, args.json, || {
                if r.devices.is_empty() {
                    return "No GPU devices visible".into();
                }
                r.devices
                    .iter()
                    .map(|v| {
                        format!(
                            "{} driver: {}; primary: {:?}; render: {:?}",
                            v.id,
                            v.driver.as_deref().unwrap_or("(unbound)"),
                            v.primary_nodes,
                            v.render_nodes
                        )
                    })
                    .collect::<Vec<_>>()
                    .join("\n")
            })
        }
        Command::Memory {
            command: InfoCommand::Info,
        } => {
            let v = client.memory_info().await.map_err(Ok)?;
            output(&v, args.json, || {
                format!(
                    "Memory: {} available / {} total bytes\nSwap: {} free / {} total bytes",
                    v.available_bytes, v.total_bytes, v.swap_free_bytes, v.swap_total_bytes
                )
            })
        }
    }
    .map_err(Err)
}

fn main() -> ExitCode {
    match myos_sdk::block_on(run(Args::parse())) {
        Ok(()) => ExitCode::SUCCESS,
        Err(Ok(err)) => {
            eprintln!("myosctl: {err}");
            ExitCode::from(match err {
                Error::InvalidAddress => 2,
                Error::Unavailable => 3,
                Error::Timeout => 4,
                Error::Internal => 1,
            })
        }
        Err(Err(err)) => {
            if err.kind() != io::ErrorKind::BrokenPipe {
                eprintln!("myosctl: could not write output");
            }
            ExitCode::FAILURE
        }
    }
}
