//! NVML reports device-wide memory. Bind only an unambiguous PCI model.
use nvml_wrapper::Nvml;

pub(super) struct Monitor {
    api: Nvml,
    uuid: String,
}

fn unique(ids: &[u32], wanted: u32) -> Option<usize> {
    let mut matches = ids.iter().enumerate().filter(|(_, id)| **id == wanted);
    let (index, _) = matches.next()?;
    matches.next().is_none().then_some(index)
}

impl Monitor {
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
