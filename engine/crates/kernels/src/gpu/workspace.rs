//! A submitted workspace is owned by its completion until the mapping
//! succeeds and is unmapped. Failed or abandoned submissions never reenter the pool.
use super::{Buffer, Gpu, Usage};
use std::sync::mpsc::Receiver;

#[derive(Default)]
pub(super) struct Slot {
    pub input: Option<Buffer>,
    pub hidden: Option<Buffer>,
    pub output: Option<Buffer>,
}

#[derive(Default)]
pub(super) struct Workspace {
    pub slots: [Slot; 8],
    pub readback: Option<Buffer>,
}

impl Workspace {
    pub fn bytes(&self) -> u64 {
        self.slots
            .iter()
            .flat_map(|s| [&s.input, &s.hidden, &s.output])
            .chain([&self.readback])
            .filter_map(Option::as_ref)
            .map(Buffer::size)
            .sum()
    }
}

#[must_use = "collect the GPU output before combining expert contributions"]
pub struct Pending {
    pub(super) owner: wgpu::Device,
    pub(super) work: Workspace,
    pub(super) len: u64,
    pub(super) rx: Receiver<std::result::Result<(), wgpu::BufferAsyncError>>,
}

impl Gpu {
    pub(super) fn checkout(&self) -> Workspace {
        self.pool.borrow_mut().pop().unwrap_or_default()
    }

    pub(super) fn recycle(&self, work: Workspace) {
        const MAX_IDLE_BYTES: u64 = 128 << 20;
        let mut pool = self.pool.borrow_mut();
        let bytes = work.bytes();
        if pool.len() < 2
            && bytes + pool.iter().map(Workspace::bytes).sum::<u64>() <= MAX_IDLE_BYTES
        {
            pool.push(work);
        }
    }

    pub fn pooled_bytes(&self) -> u64 {
        self.pool.borrow().iter().map(Workspace::bytes).sum()
    }

    pub(super) fn reserve<'a>(
        &self,
        slot: &'a mut Option<Buffer>,
        size: u64,
        usage: Usage,
    ) -> &'a Buffer {
        if slot.as_ref().is_some_and(|b| b.size() < size) {
            *slot = None;
        }
        slot.get_or_insert_with(|| {
            self.record(|s| s.buffer_creations += 1);
            self.device.create_buffer(&wgpu::BufferDescriptor {
                label: None,
                size,
                usage,
                mapped_at_creation: false,
            })
        })
    }

    pub(super) fn input<'a>(&self, slot: &'a mut Option<Buffer>, values: &[f32]) -> &'a Buffer {
        let bytes = bytemuck::cast_slice(values);
        let input = self.reserve(slot, bytes.len() as u64, Usage::STORAGE | Usage::COPY_DST);
        self.queue.write_buffer(input, 0, bytes);
        self.record(|s| s.activation_upload_bytes += bytes.len() as u64);
        input
    }

    pub(super) fn dimensions(&self, key: [u32; 4]) -> Buffer {
        let mut cache = self.dimensions.borrow_mut();
        if let Some(b) = cache.get(&key) {
            return b.clone();
        }
        if cache.len() >= 32 {
            cache.clear();
        }
        let b = self.buffer(bytemuck::cast_slice(&key), Usage::UNIFORM);
        cache.insert(key, b.clone());
        b
    }
}
