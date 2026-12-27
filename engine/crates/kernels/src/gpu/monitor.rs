//! Device-wide memory, temperature and load. Bind only an unambiguous PCI model.
use nvml_wrapper::Nvml;

pub(super) struct Nvidia {
    api: Nvml,
    uuid: String,
}

fn unique(ids: &[u32], wanted: u32) -> Option<usize> {
    let mut matches = ids.iter().enumerate().filter(|(_, id)| **id == wanted);
    let (index, _) = matches.next()?;
    matches.next().is_none().then_some(index)
}

impl Nvidia {
    pub(super) fn open(info: &wgpu::AdapterInfo) -> Option<Self> {
        if info.vendor != 0x10de || info.device > u16::MAX as u32 {
            return None;
        }
        #[cfg(windows)]
        let api = {
            let root = std::env::var_os("SystemRoot")?;
            let path = std::path::PathBuf::from(root)
                .join("System32")
                .join("nvml.dll");
            if !path.is_absolute() {
                return None;
            }
            Nvml::builder().lib_path(path.as_os_str()).init().ok()?
        };
        #[cfg(not(windows))]
        let api = Nvml::init().ok()?;
        let mut ids = Vec::new();
        for index in 0..api.device_count().ok()? {
            ids.push(
                api.device_by_index(index)
                    .ok()?
                    .pci_info()
                    .ok()?
                    .pci_device_id,
            );
        }
        let index = unique(&ids, (info.device << 16) | info.vendor)?;
        let uuid = api.device_by_index(index as u32).ok()?.uuid().ok()?;
        Some(Self { api, uuid })
    }

    pub(super) fn utilization(&self) -> Option<u32> {
        Some(
            self.api
                .device_by_uuid(self.uuid.as_str())
                .ok()?
                .utilization_rates()
                .ok()?
                .gpu,
        )
    }

    pub(super) fn temperature(&self) -> Option<u32> {
        self.api
            .device_by_uuid(self.uuid.as_str())
            .ok()?
            .temperature(nvml_wrapper::enum_wrappers::device::TemperatureSensor::Gpu)
            .ok()
    }

    pub(super) fn read(&self) -> Option<(u64, u64)> {
        let memory = self
            .api
            .device_by_uuid(self.uuid.as_str())
            .ok()?
            .memory_info()
            .ok()?;
        (memory.total > 0 && memory.free <= memory.total).then_some((memory.total, memory.free))
    }
}

#[cfg(test)]
mod tests {
    use super::unique;
    #[test]
    fn ambiguous_cards_are_never_guessed() {
        assert_eq!(unique(&[2, 1], 1), Some(1));
        assert_eq!(unique(&[1, 1], 1), None);
        assert_eq!(unique(&[2], 1), None);
    }
}

pub(super) enum Monitor {
    Nvidia(Box<Nvidia>),
    #[cfg(target_os = "linux")]
    Amd(amd::Sensors),
}

impl Monitor {
    pub(super) fn open(info: &wgpu::AdapterInfo) -> Option<Self> {
        #[cfg(target_os = "linux")]
        if info.vendor == 0x1002 {
            return amd::Sensors::find(std::path::Path::new("/sys/class/drm"), info.device)
                .map(Self::Amd);
        }
        Nvidia::open(info).map(|n| Self::Nvidia(Box::new(n)))
    }
    pub(super) fn source(&self) -> &'static str {
        match self {
            Self::Nvidia(_) => "nvml-device-wide",
            #[cfg(target_os = "linux")]
            Self::Amd(_) => "amdgpu-sysfs",
        }
    }
    pub(super) fn read(&self) -> Option<(u64, u64)> {
        match self {
            Self::Nvidia(n) => n.read(),
            #[cfg(target_os = "linux")]
            Self::Amd(s) => s.read(),
        }
    }
    pub(super) fn temperature(&self) -> Option<u32> {
        match self {
            Self::Nvidia(n) => n.temperature(),
            #[cfg(target_os = "linux")]
            Self::Amd(s) => s.temperature(),
        }
    }
    pub(super) fn utilization(&self) -> Option<u32> {
        match self {
            Self::Nvidia(n) => n.utilization(),
            #[cfg(target_os = "linux")]
            Self::Amd(s) => s.utilization(),
        }
    }
}

#[cfg(any(target_os = "linux", test))]
mod amd {
    use std::{
        fs,
        path::{Path, PathBuf},
    };

    pub(crate) struct Sensors {
        device: PathBuf,
        temperatures: Vec<PathBuf>,
    }

    fn value(path: &Path) -> Option<u64> {
        fs::read_to_string(path).ok()?.trim().parse().ok()
    }
    fn hex(path: &Path) -> Option<u32> {
        u32::from_str_radix(
            fs::read_to_string(path).ok()?.trim().strip_prefix("0x")?,
            16,
        )
        .ok()
    }

    impl Sensors {
        pub fn find(root: &Path, id: u32) -> Option<Self> {
            let mut matches = Vec::new();
            for entry in fs::read_dir(root).ok()? {
                let card = entry.ok()?.path();
                let Some(name) = card.file_name()?.to_str()?.strip_prefix("card") else {
                    continue;
                };
                if name.is_empty() || !name.bytes().all(|b| b.is_ascii_digit()) {
                    continue;
                }
                let device = card.join("device");
                if hex(&device.join("vendor")) == Some(0x1002)
                    && hex(&device.join("device")) == Some(id)
                {
                    matches.push(device.canonicalize().ok()?);
                }
            }
            if matches.len() != 1 {
                return None;
            }
            let device = matches.pop()?;
            for entry in fs::read_dir(device.join("hwmon")).ok()? {
                let dir = entry.ok()?.path();
                if fs::read_to_string(dir.join("name")).ok()?.trim() != "amdgpu" {
                    continue;
                }
                let temperatures: Vec<_> = (1..=3)
                    .map(|n| dir.join(format!("temp{n}_input")))
                    .filter(|p| p.is_file())
                    .collect();
                let sensors = Self {
                    device,
                    temperatures,
                };
                sensors.temperature()?;
                sensors.utilization()?;
                sensors.read()?;
                return Some(sensors);
            }
            None
        }
        pub fn temperature(&self) -> Option<u32> {
            let mut peak = 0;
            for path in &self.temperatures {
                let milli = value(path)?;
                if milli == 0 || milli > 200_000 {
                    return None;
                }
                peak = peak.max(milli.div_ceil(1000) as u32);
            }
            (peak > 0).then_some(peak)
        }
        pub fn utilization(&self) -> Option<u32> {
            let busy = value(&self.device.join("gpu_busy_percent"))?;
            (busy <= 100).then_some(busy as u32)
        }
        pub fn read(&self) -> Option<(u64, u64)> {
            let total = value(&self.device.join("mem_info_vram_total"))?;
            let used = value(&self.device.join("mem_info_vram_used"))?;
            (total > 0).then_some((total, total.checked_sub(used)?))
        }
    }

    #[test]
    fn amd_checks_all_channels_and_rejects_ambiguous_or_broken_readings() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path();
        let dev = root.join("card1/device");
        let hw = dev.join("hwmon/hwmon0");
        fs::create_dir_all(&hw).unwrap();
        for (file, text) in [
            ("vendor", "0x1002"),
            ("device", "0x1234"),
            ("gpu_busy_percent", "61"),
            ("mem_info_vram_total", "8000"),
            ("mem_info_vram_used", "5400"),
        ] {
            fs::write(dev.join(file), text).unwrap();
        }
        fs::write(hw.join("name"), "amdgpu").unwrap();
        fs::write(hw.join("temp1_input"), "51000").unwrap();
        fs::write(hw.join("temp2_input"), "67001").unwrap();
        let m = Sensors::find(root, 0x1234).unwrap();
        assert_eq!(m.temperature(), Some(68));
        assert_eq!(m.read(), Some((8000, 2600)));
        assert_eq!(m.utilization(), Some(61));
        let other = root.join("card2/device");
        fs::create_dir_all(&other).unwrap();
        for file in ["vendor", "device"] {
            fs::copy(dev.join(file), other.join(file)).unwrap();
        }
        assert!(Sensors::find(root, 0x1234).is_none());
        fs::write(dev.join("mem_info_vram_used"), "8001").unwrap();
        fs::write(dev.join("gpu_busy_percent"), "101").unwrap();
        fs::remove_file(hw.join("temp2_input")).unwrap();
        assert!(m.read().is_none() && m.temperature().is_none() && m.utilization().is_none());
    }
}
