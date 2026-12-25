//! A mixture of experts: a router picks a few experts for each token, and only those run.

use std::cell::RefCell;
use std::collections::BTreeMap;

use artifacts::Blob;
use contracts::{EngineError, ErrorCode, Result};
use families::{ExpertSpec, RoutedSpec};
use kernels::{Matrix, all_finite, sigmoid, top_k};

use crate::expert_cache::{ExpertCache, expert_bytes};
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
        while let Some((expert, uses)) = users.pop_first() {
            let next = users.keys().map(|&i| ((layer, i), &self.experts[i]));
            let outputs = cache.execute(
                (layer, expert),
                &self.experts[expert],
                blob,
                || gather(&uses),
                next,
            )?;
            scatter(&uses, &outputs);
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
