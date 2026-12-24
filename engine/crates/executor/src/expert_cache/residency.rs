//! One decision per layer every eight single-row steps. No extra reads.
//! A decision runs after every outstanding group for the layer has finished.

#[derive(Default)]
pub(super) struct Window {
    counts: Vec<u8>,
    previous: Vec<u8>,
    steps: u8,
}

impl Window {
    fn observe(&mut self, n: usize, choices: &[usize]) -> bool {
        if self.steps == 0 {
            std::mem::swap(&mut self.counts, &mut self.previous);
            self.previous.resize(n, 0);
            self.counts.resize(n, 0);
            self.counts.fill(0);
        }
        for &id in choices {
            self.counts[id] += 1;
        }
        self.steps = (self.steps + 1) % 8;
        self.steps == 0
    }

    fn replacement(
        &self,
        device: impl Fn(usize) -> bool,
        host: impl Fn(usize) -> bool,
    ) -> Option<(usize, usize)> {
        // One extra window of history prevents isolated pairs of hits
        // from repeatedly displacing weights that were recently useful.
        let score = |i: usize| 2 * self.counts[i] + self.previous[i];
        let ids = 0..self.counts.len();
        let old = ids
            .clone()
            .filter(|&i| device(i))
            .min_by_key(|&i| (score(i), i))?;
        let new = ids
            .filter(|&i| {
                let recent = self.counts[i];
                recent >= 2 && (recent >= 4 || self.previous[i] >= 2) && host(i) && !device(i)
            })
            .min_by_key(|&i| (std::cmp::Reverse(score(i)), i))?;
        (self.counts[new] >= self.counts[old] + 2 && score(new) >= score(old) + 4)
            .then_some((old, new))
    }
}

#[cfg(feature = "gpu")]
pub(super) fn device_bytes(spec: &families::ExpertSpec) -> u64 {
    [&spec.gate, &spec.up, &spec.down]
        .iter()
        .map(|m| m.bytes.next_multiple_of(4))
        .sum()
}

#[cfg(feature = "gpu")]
impl super::ExpertCache {
    pub fn reset_reuse(&mut self) {
        if let Some(bank) = self.device.as_mut() {
            bank.reuse.clear();
        }
    }

    pub fn refresh(&mut self, layer: usize, choices: &[usize], experts: &[families::ExpertSpec]) {
        let Some(bank) = self.device.as_mut() else {
            return;
        };
        if bank.uploads_disabled || bank.remaining[layer] != 0 {
            return;
        }
        let window = bank.reuse.entry(layer).or_default();
        if !window.observe(experts.len(), choices) {
            return;
        }
        let Some((old, new)) = window.replacement(
            |i| bank.entries.contains_key(&(layer, i)),
            |i| self.entries.contains_key(&(layer, i)),
        ) else {
            return;
        };
        let old_bytes = device_bytes(&experts[old]);
        if device_bytes(&experts[new])
            > self.stats.device_budget - self.stats.device_bytes + old_bytes
        {
            return;
        }
        // No outstanding mapping can reference this slot. Drop before
        // uploading to stay inside the weight cap even during replacement.
        // The file backs the victim. A failed upload leaves the candidate on CPU.
        bank.entries.remove(&(layer, old));
        bank.remaining[layer] += 1;
        self.stats.device_bytes -= old_bytes;
        self.stats.device_evictions += 1;
        self.promote((layer, new), &experts[new]);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn isolated_pairs_do_not_trigger_transfers() {
        let mut window = Window::default();
        let decision = |w: &Window| w.replacement(|i| i == 0, |i| i == 1);
        for step in 0..16 {
            window.observe(3, &[if step % 8 < 2 { 1 } else { 2 }]);
            if step == 7 {
                assert_eq!(decision(&window), None);
            }
        }
        assert_eq!(decision(&window), Some((0, 1)));
        for _ in 0..8 {
            window.observe(3, &[2]);
        }
        assert_eq!(decision(&window), None);
    }

    #[test]
    fn replacement_needs_a_real_host_copy_and_a_clear_reuse_advantage() {
        let mut w = Window::default();
        for i in 0..8 {
            assert_eq!(w.observe(5, &[3, 4]), i == 7);
        }
        assert_eq!(w.replacement(|i| i == 0, |i| i == 1), None);
        assert_eq!(w.replacement(|i| i == 0, |i| i >= 3), Some((0, 3)));
        for i in 0..8 {
            w.observe(5, &[if i < 4 { 0 } else { 3 }]);
        }
        assert_eq!(w.replacement(|i| i == 0, |i| i == 3), None);
    }
}
