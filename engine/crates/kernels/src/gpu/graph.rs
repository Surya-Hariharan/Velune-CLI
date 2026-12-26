//! The steps of a model that are not matrix products. Each one matches a function in `math.rs`
//! or a stage of the `executor` crate, within rounding.

use contracts::{EngineError, Result};

use super::resident::{Buffer, Compute, Step, unroll};

/// Tokens in the step and tokens before it, see [`Compute::uniform`].
pub type Now = Buffer;

/// Numbers one workgroup handles in the simple shaders.
const GROUP: usize = 64;
/// Workgroups that share the earlier tokens in the attention of one token. More keep the card busy.
const ATTEND_GROUPS: usize = 16;

impl Compute {
    /// Scales each token to a root mean square of 1, times `weight`. `last` reads only the newest
    /// token and writes it to the front.
    pub fn norm(
        &self,
        [x, weight, y]: [&Buffer; 3],
        now: &Now,
        width: usize,
        epsilon: f32,
        last: bool,
    ) -> Result<Step> {
        multiple(width, 16)?;
        let constants = [
            ("WIDTH", width as f64),
            ("EPSILON", f64::from(epsilon)),
            ("LAST", f64::from(u8::from(last))),
        ];
        let source = include_str!("shaders/norm.wgsl");
        self.step("norm", source, &constants, &[x, weight, y, now], 1)
    }

    /// Normalizes each head and rotates it by `turns`. Without a `weight` it only rotates, and as
    /// [`Rotation::adjacent`] does.
    ///
    /// [`Rotation::adjacent`]: crate::Rotation::adjacent
    pub fn heads(
        &self,
        [x, turns, y]: [&Buffer; 3],
        weight: Option<&Buffer>,
        now: &Now,
        [heads, width]: [usize; 2],
        epsilon: f32,
    ) -> Result<Step> {
        multiple(width, 2)?;
        let constants = [
            ("HEADS", heads as f64),
            ("HALF", (width / 2) as f64),
            ("EPSILON", f64::from(epsilon)),
            ("PLAIN", f64::from(u8::from(weight.is_none()))),
        ];
        let source = include_str!("shaders/heads.wgsl");
        let ones = self.values(&vec![1.0; width])?;
        let buffers = [x, weight.unwrap_or(&ones), turns, y, now];
        self.step("heads", source, &constants, &buffers, heads as u32)
    }

    /// Words that [`Compute::store`] writes for each token.
    pub fn stored([heads, width]: [usize; 2]) -> usize {
        heads * (width / 2 + 2)
    }

    /// Puts the keys or values of the new tokens behind all earlier ones, rounded to 16 bits.
    pub fn store(
        &self,
        [x, y]: [&Buffer; 2],
        now: &Now,
        [heads, width]: [usize; 2],
    ) -> Result<Step> {
        multiple(width, 4)?;
        let source = include_str!("shaders/store.wgsl");
        let constants = [("HEADS", heads as f64), ("HALF", (width / 2) as f64)];
        self.step("store", source, &constants, &[x, y, now], heads as u32)
    }

    /// Numbers of the working space of [`Compute::attend`]: four numbers and a sum of the values for
    /// each head and part of the tokens.
    pub fn attend_sums([heads, shared, width]: [usize; 3]) -> usize {
        ATTEND_GROUPS * 32 * shared / heads * heads * (4 + width)
    }

    /// Softmax attention of one token over itself and every earlier one. `sums` is working space of
    /// [`Compute::attend_sums`] numbers.
    pub fn attend(
        &self,
        [queries, keys, values, sums, y]: [&Buffer; 5],
        now: &Now,
        [heads, shared, width]: [usize; 3],
    ) -> Result<[Step; 2]> {
        multiple(width, 4)?;
        multiple(32, heads / shared)?;
        let quads = width / 4;
        let parts = ATTEND_GROUPS * 32 * shared / heads;
        let write = |source| unroll(source, quads).replace("QUADS", &format!("{quads}u"));
        let source = write(include_str!("shaders/attend.wgsl"));
        let constants = [
            ("HEADS", heads as f64),
            ("SHARED", shared as f64),
            ("GROUPS", ATTEND_GROUPS as f64),
        ];
        let buffers = [queries, keys, values, sums, now];
        let groups = (shared * ATTEND_GROUPS) as u32;
        let attend = self.step("attend", &source, &constants, &buffers, groups)?;
        let source = write(include_str!("shaders/attend_join.wgsl"));
        let constants = [("PARTS", parts as f64)];
        let join = self.step("attend", &source, &constants, &[sums, y], heads as u32)?;
        Ok([attend, join])
    }

    /// The same for a step of several tokens.
    pub fn attend_many(
        &self,
        [queries, keys, values, y]: [&Buffer; 4],
        now: &Now,
        [heads, shared, width]: [usize; 3],
    ) -> Result<Step> {
        multiple(width, 4)?;
        multiple(32, heads / shared)?;
        let quads = width / 4;
        let source = include_str!("shaders/attend_many.wgsl");
        let source = unroll(source, quads).replace("QUADS", &format!("{quads}u"));
        let constants = [("HEADS", heads as f64), ("SHARED", shared as f64)];
        let buffers = [queries, keys, values, y, now];
        let step = self.step("attend", &source, &constants, &buffers, shared as u32)?;
        Ok(step.shared_by((32 * shared / heads) as u32))
    }

    /// The short convolution's sum. `before` and `after` are the state of two steps in a row.
    pub fn conv(
        &self,
        [mixed, kernel, before, after, y]: [&Buffer; 5],
        now: &Now,
        [width, length]: [usize; 2],
    ) -> Result<Step> {
        multiple(width, GROUP)?;
        let source = include_str!("shaders/conv.wgsl");
        let constants = [("WIDTH", width as f64), ("LENGTH", length as f64)];
        let buffers = [mixed, kernel, before, after, y, now];
        let groups = (width / GROUP) as u32;
        self.step("conv", source, &constants, &buffers, groups)
    }

    /// Writes one job for each expert a token uses, best first.
    pub fn route(
        &self,
        [scores, bias, jobs]: [&Buffer; 3],
        [experts, used]: [usize; 2],
        scale: f32,
    ) -> Result<Step> {
        if used == 0 || used > 8 {
            return Err(EngineError::unsupported("one to eight experts per token"));
        }
        let constants = [
            ("COUNT", experts as f64),
            ("RANKS", used as f64),
            ("SCALE", f64::from(scale)),
        ];
        let source = include_str!("shaders/route.wgsl");
        self.step("route", source, &constants, &[scores, bias, jobs], 1)
    }

    /// Adds each token's `used` separate expert results to `x`.
    pub fn combine(&self, [parts, x]: [&Buffer; 2], [width, used]: [usize; 2]) -> Result<Step> {
        multiple(width, GROUP)?;
        let source = include_str!("shaders/combine.wgsl");
        let constants = [("WIDTH", width as f64), ("RANKS", used as f64)];
        let groups = (width / GROUP) as u32;
        self.step("combine", source, &constants, &[parts, x], groups)
    }
}

fn multiple(width: usize, of: usize) -> Result<()> {
    if width > 0 && width.is_multiple_of(of) {
        return Ok(());
    }
    Err(EngineError::unsupported("this width on the device"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Rotation, dot, rms_norm, sigmoid, softmax, top_k};

    fn noise(count: usize, seed: u32) -> Vec<f32> {
        let mut state = seed;
        let mut next = || {
            state = state.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            (state >> 8) as f32 / 8_388_608.0 - 1.0
        };
        (0..count).map(|_| next()).collect()
    }

    fn assert_near(actual: &[f32], expected: &[f32], tolerance: f32) {
        assert_eq!(actual.len(), expected.len());
        let largest = expected.iter().fold(0f32, |a, v| a.max(v.abs()));
        for (i, (a, e)) in actual.iter().zip(expected).enumerate() {
            assert!((a - e).abs() <= tolerance * largest, "{i}: {a} vs {e}");
        }
    }

    fn now(gpu: &Compute, tokens: u32, position: u32) -> Now {
        let now = gpu.uniform().unwrap();
        gpu.write(&now, &[tokens, position, 0, 0]);
        now
    }

    #[test]
    #[ignore = "requires a discrete GPU"]
    fn norms_match_the_processor() {
        let gpu = Compute::open().unwrap();
        let (width, tokens) = (320, 3);
        let (values, weight) = (noise(width * tokens, 1), noise(width, 2));
        let mut expected = values.clone();
        for token in expected.chunks_exact_mut(width) {
            rms_norm(token, &weight, 1e-5);
        }
        let x = gpu.values(&values).unwrap();
        let weight = gpu.values(&weight).unwrap();
        let y = gpu.numbers(width * tokens).unwrap();
        let now = now(&gpu, 3, 7);
        let mut actual = vec![0.0; width * tokens];
        let all = gpu.norm([&x, &weight, &y], &now, width, 1e-5, false);
        gpu.read(&[(&all.unwrap(), 3)], &y, &mut actual).unwrap();
        assert_near(&actual, &expected, 1e-6);
        let last = gpu.norm([&x, &weight, &y], &now, width, 1e-5, true);
        gpu.read(&[(&last.unwrap(), 1)], &y, &mut actual[..width])
            .unwrap();
        assert_near(&actual[..width], &expected[2 * width..], 1e-6);
    }

    /// Attention from raw heads to the collected values, as in the `executor` crate.
    #[test]
    #[ignore = "requires a discrete GPU"]
    fn attention_matches_the_processor() {
        let gpu = Compute::open().unwrap();
        let (heads, shared, width) = (4, 2, 64);
        // Several tokens take the other shader, sixteen in each group.
        for (position, tokens, normalized) in [
            (0usize, 1, true),
            (40, 1, false),
            (5000, 1, true),
            (0, 3, true),
            (1, 3, true),
            (40, 3, true),
            (40, 3, false),
            (5000, 3, true),
            (40, 37, true),
        ] {
            let total = position + tokens;
            let rotation = Rotation::new(width, 5e6);
            let place = |x: &mut [f32], count: usize, weight: &[f32]| {
                for (index, head) in x.chunks_exact_mut(width).enumerate() {
                    if normalized {
                        rms_norm(head, weight, 1e-5);
                        rotation.apply(head, position + index / count);
                    } else {
                        rotation.adjacent(head, position + index / count);
                    }
                }
            };
            let (query_weight, key_weight) = (noise(width, 3), noise(width, 4));
            let raw_queries = noise(tokens * heads * width, 5);
            let raw_keys = noise(tokens * shared * width, 6);
            let raw_values = noise(tokens * shared * width, 7);
            let earlier = position * shared * width;
            // Larger keys give the softmax a wide range of scores.
            let old_keys: Vec<f32> = noise(earlier, 8).iter().map(|k| k * 9.0).collect();
            let old_values = noise(earlier, 9);

            let mut queries = raw_queries.clone();
            place(&mut queries, heads, &query_weight);
            let mut new_keys = raw_keys.clone();
            place(&mut new_keys, shared, &key_weight);
            let keys = [&old_keys[..], &new_keys].concat();
            let values = [&old_values[..], &raw_values].concat();

            let input = |values: &[f32]| gpu.values(values).unwrap();
            let shape = [heads, shared, width];
            let history = |old: &[f32]| {
                let buffer = gpu
                    .numbers(total * Compute::stored([shared, width]))
                    .unwrap();
                let step = gpu.store([&input(old), &buffer], &now(&gpu, 0, 0), [shared, width]);
                gpu.submit(&[(&step.unwrap(), position as u32)]);
                buffer
            };
            // Something to store even if there are no earlier tokens.
            let old = |values: &[f32]| {
                if position == 0 {
                    vec![0.0; 2]
                } else {
                    values.to_vec()
                }
            };
            let (key_words, value_words) = (history(&old(&old_keys)), history(&old(&old_values)));
            let now = now(&gpu, tokens as u32, position as u32);
            let turns = gpu.values(&rotation.table(total)).unwrap();
            let weight = |values: &[f32]| normalized.then(|| input(values));
            let placed = gpu.numbers(raw_queries.len()).unwrap();
            let placed_keys = gpu.numbers(raw_keys.len()).unwrap();
            let sums = gpu.numbers(Compute::attend_sums(shape)).unwrap();
            let y = gpu.numbers(raw_queries.len()).unwrap();
            let steps = [
                gpu.heads(
                    [&input(&raw_queries), &turns, &placed],
                    weight(&query_weight).as_ref(),
                    &now,
                    [heads, width],
                    1e-5,
                ),
                gpu.heads(
                    [&input(&raw_keys), &turns, &placed_keys],
                    weight(&key_weight).as_ref(),
                    &now,
                    [shared, width],
                    1e-5,
                ),
                gpu.store([&placed_keys, &key_words], &now, [shared, width]),
                gpu.store([&input(&raw_values), &value_words], &now, [shared, width]),
            ]
            .map(Result::unwrap);
            let past = [&placed, &key_words, &value_words];
            let one = gpu.attend([past[0], past[1], past[2], &sums, &y], &now, shape);
            let many = gpu.attend_many([past[0], past[1], past[2], &y], &now, shape);
            let (one, many) = (one.unwrap(), [many.unwrap()]);
            let attend = if tokens == 1 { &one[..] } else { &many };
            let steps = steps.iter().chain(attend);
            let work: Vec<_> = steps.map(|step| (step, tokens as u32)).collect();
            let mut actual = vec![0.0; queries.len()];
            gpu.read(&work, &y, &mut actual).unwrap();

            // The history is rounded to 16 bits. The attention over it is not.
            let rounded = |words: &Buffer, exact: &[f32]| {
                let mut packed = vec![0f32; words.size() as usize / 4];
                gpu.read(&[], words, &mut packed).unwrap();
                let heads = packed.chunks_exact(width / 2 + 2);
                let values: Vec<f32> = heads
                    .flat_map(|head| {
                        let pairs = head[2..].iter().map(|pair| pair.to_bits() as i32);
                        pairs.flat_map(|pair| [pair << 16, pair].map(|n| n as f32 * head[0]))
                    })
                    .collect();
                assert_near(&values, exact, 2e-5);
                values
            };
            let keys = rounded(&key_words, &keys);
            let values = rounded(&value_words, &values);
            let mut expected = vec![0.0; queries.len()];
            for (index, output) in expected.chunks_exact_mut(width).enumerate() {
                let head = index % heads / (heads / shared);
                let of = |all: &[f32], token: usize| {
                    all[(token * shared + head) * width..][..width].to_vec()
                };
                let query = &queries[index * width..][..width];
                let mut weights: Vec<f32> = (0..position + index / heads + 1)
                    .map(|token| dot(query, &of(&keys, token)) / 8.0)
                    .collect();
                softmax(&mut weights);
                for (token, weight) in weights.iter().enumerate() {
                    for (output, value) in output.iter_mut().zip(of(&values, token)) {
                        *output += weight * value;
                    }
                }
            }
            // With several tokens, one lane adds up all the old ones, so rounding adds up too.
            assert_near(&actual, &expected, 1e-5);
        }
    }

    #[test]
    #[ignore = "requires a discrete GPU"]
    fn short_convolution_matches_the_processor() {
        let gpu = Compute::open().unwrap();
        let (width, length) = (128, 3);
        let kernel = noise(width * length, 1);
        // One token uses both old inputs, two use one, four fill the state themselves.
        for tokens in [1usize, 2, 4] {
            let mixed = noise(tokens * 3 * width, 2);
            let old = noise((length - 1) * width, 3);
            let mut inputs = old.clone();
            for token in mixed.chunks_exact(3 * width) {
                inputs.extend((0..width).map(|i| token[i] * token[2 * width + i]));
            }
            let expected: Vec<f32> = (0..tokens * width)
                .map(|n| {
                    let (row, i) = (n / width, n % width);
                    let sum: f32 = (0..length)
                        .map(|age| kernel[i * length + age] * inputs[(row + age) * width + i])
                        .sum();
                    mixed[(row * 3 + 1) * width + i] * sum
                })
                .collect();
            let state = &inputs[tokens * width..];
            let now = now(&gpu, tokens as u32, 9);
            let after = gpu.numbers(old.len()).unwrap();
            let y = gpu.numbers(tokens * width).unwrap();
            let inputs = [&mixed, &kernel, &old].map(|values| gpu.values(values).unwrap());
            let step = gpu
                .conv(
                    [&inputs[0], &inputs[1], &inputs[2], &after, &y],
                    &now,
                    [width, length],
                )
                .unwrap();
            let mut actual = vec![0.0; tokens * width];
            gpu.read(&[(&step, tokens as u32)], &y, &mut actual)
                .unwrap();
            assert_near(&actual, &expected, 1e-6);
            let mut actual = vec![0.0; old.len()];
            gpu.read(&[], &after, &mut actual).unwrap();
            assert_near(&actual, state, 1e-6);
        }
    }

    #[test]
    #[ignore = "requires a discrete GPU"]
    fn routes_match_the_processor_and_ties_keep_the_lower_number() {
        let gpu = Compute::open().unwrap();
        let (experts, used, scale) = (64, 4, 1.5);
        let mut scores: Vec<f32> = noise(experts * 2, 5).iter().map(|s| s * 6.0).collect();
        let mut bias: Vec<f32> = noise(experts, 6).iter().map(|b| b * 0.2).collect();
        // In the third token every expert ties, except one that the bias alone lifts.
        scores.extend(vec![0.25; experts]);
        bias[40..].fill(0.0);
        bias[..40].iter_mut().for_each(|b| *b = b.min(-0.01));
        bias[50] = 0.1;
        let inputs = [&scores, &bias].map(|values| gpu.values(values).unwrap());
        let jobs = gpu.numbers(3 * used * 4).unwrap();
        let step = gpu
            .route([&inputs[0], &inputs[1], &jobs], [experts, used], scale)
            .unwrap();
        let mut words = vec![0f32; 3 * used * 4];
        gpu.read(&[(&step, 3)], &jobs, &mut words).unwrap();
        for (token, scores) in scores.chunks_exact(experts).enumerate() {
            let scores: Vec<f32> = scores.iter().copied().map(sigmoid).collect();
            let ranked: Vec<f32> = scores.iter().zip(&bias).map(|(s, b)| s + b).collect();
            let chosen = top_k(&ranked, used);
            let sum: f32 = chosen.iter().map(|&e| scores[e]).sum();
            for (rank, &expert) in chosen.iter().enumerate() {
                let job = &words[(token * used + rank) * 4..][..4];
                assert_eq!(
                    job[0].to_bits() as usize,
                    expert,
                    "token {token} rank {rank}"
                );
                assert_eq!(job[1].to_bits() as usize, token);
                assert!((job[2] - scores[expert] / sum * scale).abs() < 1e-6);
                assert_eq!(job[3].to_bits() as usize, token * used + rank);
            }
            if token == 2 {
                assert_eq!(chosen, [50, 40, 41, 42]);
            }
        }
    }
}
