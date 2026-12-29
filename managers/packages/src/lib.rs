//! Read-only adapter for Pacman's authoritative local installed inventory.
//! This crate never refreshes a repository or executes a package transaction.

use std::{
    fs,
    io::{self, Read},
    process::{Child, Command, ExitStatus, Stdio},
    thread,
    time::{Duration, Instant},
};

const QUERY_DEADLINE: Duration = Duration::from_secs(2);
const MAX_OUTPUT_BYTES: u64 = 4 * 1024 * 1024;
const MAX_RECORDS: usize = 32_768;
const MAX_FIELD_BYTES: usize = 256;

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct InstalledPackage {
    pub name: String,
    pub version: String,
}

#[derive(Debug)]
pub enum InventoryError {
    Unavailable(io::Error),
    QueryFailed(Option<i32>),
    Timeout,
    MalformedOutput,
    LimitExceeded,
}

/// Query the local installed database. This does not promise update availability,
/// snapshot isolation during external changes, or signature verification.
pub fn list_installed() -> Result<Vec<InstalledPackage>, InventoryError> {
    // Do not let libalpm initialize a missing local database.
    let metadata = fs::metadata("/var/lib/pacman/local/ALPM_DB_VERSION")
        .map_err(InventoryError::Unavailable)?;
    if !metadata.is_file() || metadata.len() == 0 {
        return Err(InventoryError::MalformedOutput);
    }
    let child = Command::new("/usr/bin/pacman")
        .args([
            "--config",
            "/dev/null",
            "--root",
            "/",
            "--dbpath",
            "/var/lib/pacman",
            "--query",
        ])
        .env_clear()
        .env("LC_ALL", "C")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(InventoryError::Unavailable)?;

    let (status, output) = read_child(child, QUERY_DEADLINE)?;
    if !status.success() {
        return Err(InventoryError::QueryFailed(status.code()));
    }
    parse(&output)
}

fn read_child(
    mut child: Child,
    timeout: Duration,
) -> Result<(ExitStatus, Vec<u8>), InventoryError> {
    let stdout = child.stdout.take().expect("explicitly piped stdout");
    let start = Instant::now();
    thread::scope(|scope| {
        // Drain concurrently: waiting first can deadlock on a full pipe.
        let reader = scope.spawn(move || {
            let mut output = Vec::new();
            stdout.take(MAX_OUTPUT_BYTES + 1).read_to_end(&mut output)?;
            Ok::<_, io::Error>(output)
        });
        let wait = loop {
            match child.try_wait() {
                Ok(Some(status)) => break Ok(status),
                Err(error) => break Err(InventoryError::Unavailable(error)),
                Ok(None) => {}
            }
            if reader.is_finished() {
                // A completed reader can mean EOF (success) or output limit
                // reached while the child is still writing. Join before wait.
                let output = reader.join().map_err(|_| InventoryError::MalformedOutput)?;
                let output = match output {
                    Ok(bytes) if bytes.len() as u64 <= MAX_OUTPUT_BYTES => bytes,
                    Ok(_) => {
                        stop(&mut child);
                        return Err(InventoryError::LimitExceeded);
                    }
                    Err(error) => {
                        stop(&mut child);
                        return Err(InventoryError::Unavailable(error));
                    }
                };
                loop {
                    match child.try_wait() {
                        Ok(Some(status)) => return Ok((status, output)),
                        Err(error) => {
                            stop(&mut child);
                            return Err(InventoryError::Unavailable(error));
                        }
                        Ok(None) if start.elapsed() >= timeout => {
                            stop(&mut child);
                            return Err(InventoryError::Timeout);
                        }
                        Ok(None) => thread::sleep(Duration::from_millis(5)),
                    }
                }
            }
            if start.elapsed() >= timeout {
                break Err(InventoryError::Timeout);
            }
            thread::sleep(Duration::from_millis(5));
        };
        if wait.is_err() {
            stop(&mut child);
        }
        let status = wait?;
        let output = reader
            .join()
            .map_err(|_| InventoryError::MalformedOutput)?
            .map_err(InventoryError::Unavailable)?;
        if output.len() as u64 > MAX_OUTPUT_BYTES {
            return Err(InventoryError::LimitExceeded);
        }
        Ok((status, output))
    })
}

fn stop(child: &mut Child) {
    let _ = child.kill();
    let _ = child.wait();
}

fn parse(output: &[u8]) -> Result<Vec<InstalledPackage>, InventoryError> {
    let output = std::str::from_utf8(output).map_err(|_| InventoryError::MalformedOutput)?;
    if !output.is_empty() && !output.ends_with('\n') {
        return Err(InventoryError::MalformedOutput);
    }
    let mut packages = Vec::new();
    for line in output.lines() {
        if packages.len() == MAX_RECORDS {
            return Err(InventoryError::LimitExceeded);
        }
        let (name, version) = line
            .split_once(' ')
            .ok_or(InventoryError::MalformedOutput)?;
        if name.len() > MAX_FIELD_BYTES || version.len() > MAX_FIELD_BYTES {
            return Err(InventoryError::LimitExceeded);
        }
        if name.is_empty()
            || !name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"@._+-".contains(&b))
            || version.is_empty()
            || !version.bytes().all(|b| b.is_ascii_graphic())
        {
            return Err(InventoryError::MalformedOutput);
        }
        packages.push(InstalledPackage {
            name: name.into(),
            version: version.into(),
        });
    }
    packages.sort_unstable_by(|a, b| a.name.cmp(&b.name));
    if packages.windows(2).any(|pair| pair[0].name == pair[1].name) {
        return Err(InventoryError::MalformedOutput);
    }
    Ok(packages)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_and_sorts_without_interpreting_pkgver() {
        let rows = parse(b"zlib-ng 2:2.2.4-3\narchlinux-keyring 20261201-1\n").unwrap();
        assert_eq!(rows[0].name, "archlinux-keyring");
        assert_eq!(rows[1].version, "2:2.2.4-3");
    }

    #[test]
    fn genuinely_empty_inventory_is_valid() {
        assert!(parse(b"").unwrap().is_empty());
    }

    #[test]
    fn rejects_bad_inventory_instead_of_reporting_empty_or_partial_success() {
        for row in [
            b"name\n".as_slice(),
            b"name 1-1",
            b"name 1-1 extra\n",
            b"bad/name 1-1\n",
            b"name 1-1\nname 2-1\n",
            b"name \xff\n",
        ] {
            assert!(matches!(parse(row), Err(InventoryError::MalformedOutput)));
        }
    }

    #[test]
    fn stops_and_reaps_a_stalled_child() {
        let child = Command::new("/usr/bin/sleep")
            .arg("10")
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        assert!(matches!(
            read_child(child, Duration::from_millis(40)),
            Err(InventoryError::Timeout)
        ));
    }

    #[test]
    fn rejects_field_limits() {
        let name = "a".repeat(MAX_FIELD_BYTES + 1);
        assert!(matches!(
            parse(format!("{name} 1-1\n").as_bytes()),
            Err(InventoryError::LimitExceeded)
        ));
    }
}
