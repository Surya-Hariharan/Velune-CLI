//! Request-local token selection for chat. Benchmark commands stay greedy.
use contracts::{EngineError, Result};
use serde_json::Value;

pub(crate) struct Sampler {
    temperature: f64,
    top_p: f64,
    penalty: f32,
    rng: fastrand::Rng,
    candidates: Vec<(usize, f64)>,
    pub choices: Vec<Vec<u32>>,
}

impl Sampler {
    pub fn parse(request: &Value) -> Result<Self> {
        let number = |key: &str, default: f64, min: f64, max: f64| match request.get(key) {
            None => Ok(default),
            Some(value) => value
                .as_f64()
                .filter(|x| (min..=max).contains(x))
                .ok_or_else(|| {
                    EngineError::invalid_request(format!("{key} must be between {min} and {max}"))
                }),
        };
        let temperature = number("temperature", 0.0, 0.0, 2.0)?;
        let top_p = number("top_p", 1.0, 0.0, 1.0)?;
        let penalty = number("repetition_penalty", 1.0, 1.0, 2.0)? as f32;
        let rng = match request.get("seed") {
            None => fastrand::Rng::new(),
            Some(value) => fastrand::Rng::with_seed(value.as_u64().ok_or_else(|| {
                EngineError::invalid_request("seed must be an unsigned 64-bit integer")
            })?),
        };
        Ok(Self {
            temperature,
            top_p,
            penalty,
            rng,
            candidates: Vec::new(),
            choices: Vec::new(),
        })
    }

    pub fn choose(&mut self, scores: &mut [f32], history: &[u32]) -> u32 {
        self.penalize(scores, history);
        self.sample(scores)
    }

    fn penalize(&self, scores: &mut [f32], history: &[u32]) {
        if self.penalty != 1.0 {
            // Apply once per distinct token, including the current prompt.
            let recent = &history[history.len().saturating_sub(64)..];
            for (i, &id) in recent.iter().enumerate() {
                if !recent[..i].contains(&id) {
                    let s = &mut scores[id as usize];
                    *s = if *s < 0.0 {
                        (*s * self.penalty).max(f32::MIN)
                    } else {
                        *s / self.penalty
                    };
                }
            }
        }
    }

    /// Apply the mask after repetition penalties so a banned negative score stays banned.
    pub fn constrained(&mut self, scores: &mut [f32], history: &[u32], allowed: &[u32]) -> u32 {
        self.penalize(scores, history);
        let keep: Vec<_> = allowed
            .iter()
            .map(|&id| (id, scores[id as usize]))
            .collect();
        scores.fill(f32::NEG_INFINITY);
        for (id, score) in keep {
            scores[id as usize] = score;
        }
        self.sample(scores)
    }

    fn sample(&mut self, scores: &[f32]) -> u32 {
        let best = kernels::top_k(scores, 1)[0];
        if self.temperature == 0.0 || self.top_p == 0.0 {
            return best as u32;
        }
        // Subtract the maximum first. At least one weight is exactly one.
        let peak = f64::from(scores[best]);
        let pool = &mut self.candidates;
        pool.clear();
        for (id, &score) in scores.iter().enumerate() {
            let weight = ((f64::from(score) - peak) / self.temperature).exp();
            if weight > 0.0 {
                pool.push((id, weight));
            }
        }
        let mut mass = pool.iter().map(|(_, w)| w).sum::<f64>();
        if self.top_p < 1.0 {
            pool.sort_unstable_by(|a, b| b.1.total_cmp(&a.1).then(a.0.cmp(&b.0)));
            let threshold = mass * self.top_p;
            mass = 0.0;
            for (i, &(_, weight)) in pool.iter().enumerate() {
                mass += weight;
                if mass >= threshold {
                    pool.truncate(i + 1);
                    break;
                }
            }
        }
        let mut draw = self.rng.f64() * mass;
        for &(id, weight) in pool.iter() {
            if draw < weight {
                return id as u32;
            }
            draw -= weight;
        }
        pool.last().expect("maximum has positive weight").0 as u32
    }
}

#[cfg(test)]
mod tests {
    use super::Sampler;
    use serde_json::json;

    #[test]
    fn penalties_use_distinct_recent_tokens_and_both_signs() {
        let mut sampler = Sampler::parse(&json!({"repetition_penalty":2})).unwrap();
        let mut scores = [6.0, 4.0, -1.0];
        let mut history = vec![1];
        history.extend([0; 63]);
        history.push(2);
        assert_eq!(sampler.choose(&mut scores, &history), 1);
        assert_eq!(scores, [3.0, 4.0, -2.0]);
    }

    #[test]
    fn nucleus_includes_the_crossing_token_and_seeds_replay() {
        let draws = |seed| {
            let mut s = Sampler::parse(&json!({"temperature":1,"top_p":0.6,"seed":seed})).unwrap();
            (0..64)
                .map(|_| s.choose(&mut [0.0; 3], &[]))
                .collect::<Vec<_>>()
        };
        let ids = draws(1);
        assert_eq!(ids, draws(1));
        assert_ne!(ids, draws(2));
        assert!(ids.contains(&0) && ids.contains(&1) && !ids.contains(&2));
    }

    #[test]
    fn extremes_and_greedy_ties_are_stable() {
        for options in [json!({}), json!({"temperature":1,"top_p":0})] {
            assert_eq!(
                Sampler::parse(&options)
                    .unwrap()
                    .choose(&mut [1.0, 1.0], &[]),
                0
            );
        }
        let mut s = Sampler::parse(&json!({"temperature":1e-30})).unwrap();
        assert_eq!(s.choose(&mut [f32::MIN, f32::MAX], &[]), 1);
    }
}
