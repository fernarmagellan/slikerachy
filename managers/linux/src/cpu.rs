use std::{io, path::Path};

use myos_api::{CpuEntry, CpuTopology};

use crate::{invalid, read_bounded};

const MAX_CPUS: usize = 8192;

fn cpu_list(input: &str) -> io::Result<Vec<u32>> {
    fn parse(s: &str) -> io::Result<u32> {
        if s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()) {
            return Err(invalid());
        }
        s.parse().map_err(|_| invalid())
    }
    let mut cpus = Vec::new();
    for item in input.trim().split(',') {
        let (start, end) = match item.split_once('-') {
            Some((start, end)) => (parse(start)?, parse(end)?),
            None => {
                let n = parse(item)?;
                (n, n)
            }
        };
        if start > end
            || cpus.last().is_some_and(|&n| n >= start)
            || u64::from(end) - u64::from(start) + 1 > (MAX_CPUS - cpus.len()) as u64
        {
            return Err(invalid());
        }
        cpus.extend(start..=end);
    }
    Ok(cpus)
}

fn topology_id(raw: &str) -> io::Result<u32> {
    let value = raw.trim();
    if value == "-1" {
        return Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "topology identifier unsupported",
        ));
    }
    if value.is_empty() || !value.bytes().all(|b| b.is_ascii_digit()) {
        return Err(invalid());
    }
    value.parse().map_err(|_| invalid())
}

pub fn topology() -> io::Result<CpuTopology> {
    let root = Path::new("/sys/devices/system/cpu");
    let present = cpu_list(&read_bounded(root.join("present"))?)?;
    let online = cpu_list(&read_bounded(root.join("online"))?)?;
    if online.iter().any(|cpu| present.binary_search(cpu).is_err()) {
        return Err(io::Error::new(io::ErrorKind::WouldBlock, "CPU set changed"));
    }
    let mut entries = Vec::with_capacity(online.len());
    for &cpu_id in &online {
        let dir = root.join(format!("cpu{cpu_id}/topology"));
        let package_id = topology_id(&read_bounded(dir.join("physical_package_id"))?)?;
        let core_id = topology_id(&read_bounded(dir.join("core_id"))?)?;
        entries.push(CpuEntry {
            cpu_id,
            package_id,
            core_id,
        });
    }
    if online != cpu_list(&read_bounded(root.join("online"))?)?
        || present != cpu_list(&read_bounded(root.join("present"))?)?
    {
        return Err(io::Error::new(io::ErrorKind::WouldBlock, "CPU set changed"));
    }
    Ok(CpuTopology {
        online,
        present,
        entries,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ranges_expand_only_if_sorted_and_bounded() {
        assert_eq!(cpu_list("0-2,5,7-8\n").unwrap(), [0, 1, 2, 5, 7, 8]);
        for bad in [
            "",
            "0-999999999",
            "2-1",
            "1-2,2",
            "2,1",
            "2,",
            "+2",
            "1-2-3",
        ] {
            assert!(cpu_list(bad).is_err(), "{bad}");
        }
        assert_eq!(cpu_list("4294967295").unwrap(), [u32::MAX]);
    }
    #[test]
    fn unsupported_and_zero_differ() {
        assert_eq!(topology_id("0\n").unwrap(), 0);
        assert_eq!(
            topology_id("-1\n").unwrap_err().kind(),
            io::ErrorKind::Unsupported
        );
        assert!(topology_id("-2").is_err());
    }
}
