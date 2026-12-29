pub mod cpu;
pub mod drivers;
pub mod gpu;
pub mod pci;
pub mod storage;

use std::{
    fs::File,
    io::{self, Read},
    path::Path,
};

use myos_api::{API_MAJOR, MemoryInfo, Status, SystemInfo};

const MAX_READ: usize = 64 * 1024;

fn read_bounded(path: impl AsRef<Path>) -> io::Result<String> {
    let mut data = String::new();
    File::open(path)?
        .take(MAX_READ as u64 + 1)
        .read_to_string(&mut data)?;
    if data.len() > MAX_READ {
        return Err(invalid());
    }
    Ok(data)
}

fn invalid() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "invalid Linux telemetry")
}

pub fn status(daemon_version: &str) -> io::Result<Status> {
    let data = match read_bounded("/etc/os-release") {
        Err(e) if e.kind() == io::ErrorKind::NotFound => read_bounded("/usr/lib/os-release")?,
        result => result?,
    };
    let os_id = release_value(&data, "ID")?.unwrap_or_else(|| "linux".into());
    let os_version = release_value(&data, "VERSION_ID")?.unwrap_or_default();
    if os_id.is_empty()
        || !os_id
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"._-".contains(&b))
        || !os_version
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"._-".contains(&b))
    {
        return Err(invalid());
    }
    Ok(Status {
        os_id,
        os_version,
        api_major: API_MAJOR,
        daemon_version: daemon_version.into(),
    })
}

fn release_value(data: &str, name: &str) -> io::Result<Option<String>> {
    let mut value = None;
    for line in data.lines() {
        let Some((key, raw)) = line.split_once('=') else {
            continue;
        };
        if key != name {
            continue;
        }
        let unquoted = if raw.starts_with('"') {
            raw.strip_prefix('"')
                .and_then(|s| s.strip_suffix('"'))
                .ok_or_else(invalid)?
        } else if raw.starts_with('\'') {
            raw.strip_prefix('\'')
                .and_then(|s| s.strip_suffix('\''))
                .ok_or_else(invalid)?
        } else {
            raw
        };
        value = Some(unquoted.to_owned());
    }
    Ok(value)
}

pub fn system_info() -> io::Result<SystemInfo> {
    let text = read_bounded("/proc/sys/kernel/osrelease")?;
    let kernel_release = text.trim();
    if kernel_release.is_empty() || kernel_release.chars().any(char::is_control) {
        return Err(invalid());
    }
    let uptime = read_bounded("/proc/uptime")?;
    Ok(SystemInfo {
        kernel_release: kernel_release.to_owned(),
        architecture: std::env::consts::ARCH.to_owned(),
        uptime_seconds: parse_uptime(&uptime)?,
    })
}

fn parse_uptime(text: &str) -> io::Result<u64> {
    let field = text.split_ascii_whitespace().next().ok_or_else(invalid)?;
    let (whole, fraction) = field.split_once('.').ok_or_else(invalid)?;
    if whole.is_empty()
        || fraction.is_empty()
        || !whole
            .bytes()
            .chain(fraction.bytes())
            .all(|b| b.is_ascii_digit())
    {
        return Err(invalid());
    }
    whole.parse().map_err(|_| invalid())
}

pub fn memory_info() -> io::Result<MemoryInfo> {
    parse_memory(&read_bounded("/proc/meminfo")?)
}

fn parse_memory(data: &str) -> io::Result<MemoryInfo> {
    let mut fields = [None; 4];
    for line in data.lines() {
        let Some((key, value)) = line.split_once(':') else {
            continue;
        };
        let index = match key {
            "MemTotal" => 0,
            "MemAvailable" => 1,
            "SwapTotal" => 2,
            "SwapFree" => 3,
            _ => continue,
        };
        let mut words = value.split_ascii_whitespace();
        let bytes = words
            .next()
            .and_then(|n| n.parse::<u64>().ok())
            .and_then(|n| n.checked_mul(1024))
            .ok_or_else(invalid)?;
        if words.next() != Some("kB")
            || words.next().is_some()
            || fields[index].replace(bytes).is_some()
        {
            return Err(invalid());
        }
    }
    let [
        Some(total_bytes),
        Some(available_bytes),
        Some(swap_total_bytes),
        Some(swap_free_bytes),
    ] = fields
    else {
        return Err(invalid());
    };
    if available_bytes > total_bytes || swap_free_bytes > swap_total_bytes {
        return Err(invalid());
    }
    Ok(MemoryInfo {
        total_bytes,
        available_bytes,
        swap_total_bytes,
        swap_free_bytes,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const GOOD: &str = "MemTotal: 20 kB\nMemAvailable: 10 kB\nSwapTotal: 4 kB\nSwapFree: 2 kB\n";

    #[test]
    fn memory_reports_bytes() {
        let info = parse_memory(GOOD).unwrap();
        assert_eq!(
            (
                info.total_bytes,
                info.available_bytes,
                info.swap_total_bytes,
                info.swap_free_bytes
            ),
            (20_480, 10_240, 4_096, 2_048)
        );
    }

    #[test]
    fn invalid_memory_does_not_become_zero() {
        for input in [
            String::new(),
            GOOD.replace("20 kB", "18446744073709551615 kB"),
            GOOD.replace("10 kB", "21 kB"),
            GOOD.replace("20 kB", "20 mB"),
            format!("{GOOD}MemTotal: 20 kB\n"),
        ] {
            assert_eq!(
                parse_memory(&input).unwrap_err().kind(),
                io::ErrorKind::InvalidData
            );
        }
    }

    #[test]
    fn uptime_truncates_without_using_floats() {
        assert_eq!(parse_uptime("1234.56 987.44\n").unwrap(), 1234);
        for input in ["", "1.", "+1.00", "1.2.3", "18446744073709551616.1"] {
            assert!(parse_uptime(input).is_err());
        }
    }

    #[test]
    fn release_never_evaluates_shell_expressions() {
        assert_eq!(
            release_value("NAME=x\nID=arch\n", "ID").unwrap(),
            Some("arch".into())
        );
        assert_eq!(
            release_value("ID='myos'\n", "ID").unwrap(),
            Some("myos".into())
        );
        assert_eq!(
            release_value("ID=\"$(echo nope)\"\n", "ID").unwrap(),
            Some("$(echo nope)".into())
        );
        assert!(release_value("ID=\"broken\n", "ID").is_err());
    }
}
