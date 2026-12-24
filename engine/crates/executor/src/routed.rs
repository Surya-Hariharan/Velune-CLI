//! A mixture of experts: a router picks a few experts for each token, and only those run.

use std::cell::RefCell;
use std::collections::BTreeMap;

use artifacts::Blob;
use contracts::{EngineError, ErrorCode, Result};
use families::{ExpertSpec, RoutedSpec};
use kernels::{Matrix, all_finite, sigmoid, top_k};

use crate::expert_cache::{Admission, ExpertCache, Placement, expert_bytes};
use crate::observer::Observer;
use crate::weights::{load_matrix, load_values};

/// Keeps a division safe when every chosen score is almost zero.
const SMALLEST_SUM: f32 = 6.103_515_6e-5;

pub struct Routed {
    router: Matrix,
    selection_bias: Vec<f32>,
    used: usize,
    scale: f32,
    experts: Vec<ExpertSpec>,
}

/// The experts of one token, best first, and how much each one counts.
pub(crate) struct Route {
    pub experts: Vec<usize>,
    pub weights: Vec<f32>,
}

impl Routed {
    #[cfg(feature = "gpu")]
    pub fn device_slots(&self) -> (u64, usize) {
        let bytes = self
            .experts
            .iter()
            .map(|spec| {
                [&spec.gate, &spec.up, &spec.down]
                    .iter()
                    .map(|m| m.bytes.next_multiple_of(4))
                    .sum()
            })
            .max()
            .unwrap_or(0);
        (bytes, self.experts.len())
    }

    /// Size of the largest expert in bytes.
    pub fn largest_expert(&self) -> u64 {
        self.experts.iter().map(expert_bytes).max().unwrap_or(0)
    }

    /// Loads the router. Experts are read when a token needs them.
    pub fn load(blob: &Blob, spec: RoutedSpec) -> Result<Self> {
        Ok(Self {
            router: load_matrix(blob, &spec.router)?,
            selection_bias: match &spec.selection_bias {
                Some(bias) => load_values(blob, bias)?,
                None => Vec::new(),
            },
            used: spec.used,
            scale: spec.scale,
            experts: spec.experts,
        })
    }

    pub fn forward(
        &self,
        x: &[f32],
        blob: &Blob,
        cache: &RefCell<ExpertCache>,
        layer: usize,
        observer: &mut dyn Observer,
    ) -> Result<Vec<f32>> {
        let routes = self.choose(x)?;
        report(&routes, layer, observer)?;
        let results = self.run_experts(x, &routes, &mut cache.borrow_mut(), blob, layer)?;
        Ok(self.combine(&routes, &results))
    }

    fn choose(&self, x: &[f32]) -> Result<Vec<Route>> {
        let scores = self.router.multiply(x);
        if !all_finite(&scores) {
            return Err(EngineError::new(
                ErrorCode::ExecutionFailed,
                "the router gave a score that is not a number",
            ));
        }
        Ok(scores
            .chunks_exact(self.router.rows())
            .map(|scores| choose_for_token(scores, &self.selection_bias, self.used, self.scale))
            .collect())
    }

    /// Runs each needed expert once, for all tokens that chose it.
    ///
    /// The result has a place for every (token, rank), where rank is the expert's place in the
    /// token's route.
    fn run_experts(
        &self,
        x: &[f32],
        routes: &[Route],
        cache: &mut ExpertCache,
        blob: &Blob,
        layer: usize,
    ) -> Result<Vec<f32>> {
        let width = self.router.columns();
        let mut users: BTreeMap<usize, Vec<(usize, usize)>> = BTreeMap::new();
        for (token, route) in routes.iter().enumerate() {
            for (rank, &expert) in route.experts.iter().enumerate() {
                users.entry(expert).or_default().push((token, rank));
            }
        }

        let mut results = vec![0.0; routes.len() * self.used * width];
        let gather = |uses: &[(usize, usize)]| -> Vec<f32> {
            uses.iter()
                .flat_map(|&(token, _)| &x[token * width..][..width])
                .copied()
                .collect()
        };
        let mut scatter = |uses: &[(usize, usize)], outputs: &[f32]| {
            for (&(token, rank), output) in uses.iter().zip(outputs.chunks_exact(width)) {
                let place = (token * self.used + rank) * width;
                results[place..place + width].copy_from_slice(output);
            }
        };
        #[cfg(feature = "gpu")]
        let mut pending = None;
        #[cfg(feature = "gpu")]
        {
            let mut resident = users
                .keys()
                .copied()
                .filter(|&id| cache.on_device((layer, id)))
                .collect::<Vec<_>>()
                .into_iter()
                .peekable();
            while resident.peek().is_some() {
                let mut group = Vec::new();
                let mut rows = 0;
                while let Some(&id) = resident.peek() {
                    let size = users[&id].len();
                    if rows + size > routes.len().max(8) || group.len() == 8 {
                        break;
                    }
                    group.push((id, gather(&users[&id])));
                    rows += size;
                    resident.next();
                }
                let submission = cache.start_group(layer, &group, true)?;
                let destinations = group
                    .into_iter()
                    .map(|(id, _)| users.remove(&id).unwrap())
                    .collect::<Vec<_>>();
                if resident.peek().is_none() {
                    // Only the final resident group overlaps the remaining work.
                    // A cold expert may use one additional workspace synchronously.
                    pending = Some((submission, destinations));
                } else {
                    let outputs = cache.complete_resident(submission)?;
                    scatter_group(&destinations, &outputs, width, &mut scatter);
                }
            }
        }
        let policy = cache.placement;
        let ranked = routes.len() > 1 && policy != Placement::First;
        let slots = cache.free_slots(layer);
        let selected = if ranked && slots > 0 {
            prompt_slots(users.iter().map(|(&id, uses)| (id, uses.len())), slots)
        } else {
            Vec::new()
        };
        #[cfg(feature = "gpu")]
        let mut admitted = Vec::new();
        while let Some((expert, uses)) = users.pop_first() {
            let next = users.keys().map(|&i| ((layer, i), &self.experts[i]));
            let outputs = cache.execute(
                (layer, expert),
                &self.experts[expert],
                blob,
                || gather(&uses),
                next,
                if !ranked {
                    Admission::BeforeCompute
                } else if selected.binary_search(&expert).is_err() {
                    Admission::Skip
                } else if matches!(policy, Placement::PromptCpu | Placement::Adaptive) {
                    Admission::AfterCompute
                } else {
                    Admission::BeforeCompute
                },
            );
            #[cfg(feature = "gpu")]
            if outputs.is_err()
                && let Some((submission, _)) = pending.take()
            {
                // Drain the independent submission even if a file read failed.
                let _ = cache.complete_resident(submission);
            }
            match outputs? {
                Some(output) => scatter(&uses, &output),
                #[cfg(feature = "gpu")]
                None => admitted.push((expert, uses)),
                #[cfg(not(feature = "gpu"))]
                None => unreachable!("only GPU work can be deferred"),
            }
        }
        #[cfg(feature = "gpu")]
        if let Some((submission, destinations)) = pending {
            let outputs = cache.complete_resident(submission)?;
            scatter_group(&destinations, &outputs, width, &mut scatter);
        }
        #[cfg(feature = "gpu")]
        {
            // The bank is immutable until refresh. Keep route indices rather
            // than activation copies while collecting the new admissions.
            let mut admitted = admitted.into_iter().peekable();
            while admitted.peek().is_some() {
                let mut rows = 0;
                let mut group = Vec::new();
                let mut destinations = Vec::new();
                while let Some((_, uses)) = admitted.peek() {
                    if group.len() == 8 || rows + uses.len() > routes.len().max(8) {
                        break;
                    }
                    let (id, uses) = admitted.next().unwrap();
                    rows += uses.len();
                    group.push((id, gather(&uses)));
                    destinations.push(uses);
                }
                let work = cache.start_group(layer, &group, false)?;
                let outputs = cache.complete_resident(work)?;
                scatter_group(&destinations, &outputs, width, &mut scatter);
            }
        }
        #[cfg(feature = "gpu")]
        if policy == Placement::Adaptive && routes.len() == 1 {
            cache.refresh(layer, &routes[0].experts, &self.experts);
        }
        Ok(results)
    }

    /// Adds up each token's results in the order of its route. The order in which experts ran
    /// therefore never changes the sum.
    fn combine(&self, routes: &[Route], results: &[f32]) -> Vec<f32> {
        let width = self.router.columns();
        let mut output = vec![0.0; routes.len() * width];
        let tokens = output
            .chunks_exact_mut(width)
            .zip(results.chunks_exact(self.used * width));
        for ((sum, results), route) in tokens.zip(routes) {
            for (result, weight) in results.chunks_exact(width).zip(&route.weights) {
                for (sum, value) in sum.iter_mut().zip(result) {
                    *sum += weight * value;
                }
            }
        }
        output
    }
}

pub(crate) fn choose_for_token(
    scores: &[f32],
    selection_bias: &[f32],
    used: usize,
    scale: f32,
) -> Route {
    if selection_bias.is_empty() {
        let experts = top_k(scores, used);
        let mut weights = experts.iter().map(|&i| scores[i]).collect::<Vec<_>>();
        kernels::softmax(&mut weights);
        return Route { experts, weights };
    }
    let scores: Vec<f32> = scores.iter().copied().map(sigmoid).collect();
    // The bias spreads work between experts. It must not change how much a result counts.
    let ranked: Vec<f32> = scores
        .iter()
        .zip(selection_bias)
        .map(|(score, bias)| score + bias)
        .collect();
    let experts = top_k(&ranked, used);
    let sum: f32 = experts.iter().map(|&expert| scores[expert]).sum();
    let weights = experts
        .iter()
        .map(|&expert| scores[expert] / sum.max(SMALLEST_SUM) * scale)
        .collect();
    Route { experts, weights }
}

#[cfg(feature = "gpu")]
fn scatter_group(
    destinations: &[Vec<(usize, usize)>],
    mut output: &[f32],
    width: usize,
    scatter: &mut impl FnMut(&[(usize, usize)], &[f32]),
) {
    for uses in destinations {
        let (rows, tail) = output.split_at(uses.len() * width);
        scatter(uses, rows);
        output = tail;
    }
    debug_assert!(output.is_empty());
}

fn report(routes: &[Route], layer: usize, observer: &mut dyn Observer) -> Result<()> {
    let chosen: Vec<f32> = routes
        .iter()
        .flat_map(|route| route.experts.iter().map(|&expert| expert as f32))
        .collect();
    observer.stage(layer, "chosen_experts", &chosen)?;
    let weights: Vec<f32> = routes
        .iter()
        .flat_map(|route| &route.weights)
        .copied()
        .collect();
    observer.stage(layer, "expert_weights", &weights)
}

/// Preserve the read and reduction order. Only admission depends on popularity.
fn prompt_slots(counts: impl Iterator<Item = (usize, usize)>, slots: usize) -> Vec<usize> {
    let mut ranked: Vec<_> = counts.collect();
    ranked.sort_unstable_by_key(|&(id, count)| (std::cmp::Reverse(count), id));
    let mut ids: Vec<_> = ranked.into_iter().take(slots).map(|(id, _)| id).collect();
    ids.sort_unstable();
    ids
}

#[cfg(test)]
mod tests {
    use super::prompt_slots;
    #[test]
    fn prompt_counts_break_ties_by_id_and_respect_remaining_capacity() {
        let counts = [(7, 8), (2, 1), (5, 8), (9, 12)];
        assert!(prompt_slots(counts.into_iter(), 0).is_empty());
        assert_eq!(prompt_slots(counts.into_iter(), 2), [5, 9]);
        assert_eq!(prompt_slots(counts.into_iter(), 10), [2, 5, 7, 9]);
    }
}
