//! Small functions on slices of `f32`. Each one is the plain textbook formula.

/// Sum of `a[i] * b[i]`.
///
/// Eight running sums let the compiler use vector instructions. The order of the additions never
/// changes, so the same input always gives the same result.
#[inline(always)]
pub fn dot(a: &[f32], b: &[f32]) -> f32 {
    debug_assert_eq!(a.len(), b.len());
    let (a_chunks, a_rest) = a.as_chunks::<8>();
    let (b_chunks, b_rest) = b.as_chunks::<8>();
    let mut sums = [0.0f32; 8];
    for (a, b) in a_chunks.iter().zip(b_chunks) {
        for i in 0..8 {
            sums[i] += a[i] * b[i];
        }
    }
    let rest: f32 = a_rest.iter().zip(b_rest).map(|(a, b)| a * b).sum();
    sums.iter().sum::<f32>() + rest
}

/// Scales `x` to a root mean square of 1, then multiplies it by the learned `weight`.
pub fn rms_norm(x: &mut [f32], weight: &[f32], epsilon: f32) {
    debug_assert_eq!(x.len(), weight.len());
    let mean_square = dot(x, x) / x.len() as f32;
    let scale = 1.0 / (mean_square + epsilon).sqrt();
    for (x, weight) in x.iter_mut().zip(weight) {
        *x *= scale * weight;
    }
}

pub fn sigmoid(x: f32) -> f32 {
    1.0 / (1.0 + (-x).exp())
}

pub fn silu(x: f32) -> f32 {
    x * sigmoid(x)
}

/// Turns scores into weights that add up to 1. The largest score is subtracted first, so large
/// scores cannot overflow.
pub fn softmax(scores: &mut [f32]) {
    let largest = scores.iter().copied().fold(f32::NEG_INFINITY, f32::max);
    let mut sum = 0.0;
    for score in scores.iter_mut() {
        *score = (*score - largest).exp();
        sum += *score;
    }
    for score in scores {
        *score /= sum;
    }
}

/// Positions of the `count` largest scores, best first. Equal scores keep the lower position.
pub fn top_k(scores: &[f32], count: usize) -> Vec<usize> {
    // Few scores enter this list, so one pass beats sorting positions.
    let mut best: Vec<usize> = Vec::with_capacity(count.min(scores.len()) + 1);
    for (index, score) in scores.iter().enumerate() {
        if best.len() == count
            && best
                .last()
                .is_none_or(|&last| score.total_cmp(&scores[last]).is_le())
        {
            continue;
        }
        let place = best.partition_point(|&other| scores[other].total_cmp(score).is_ge());
        best.insert(place, index);
        best.truncate(count);
    }
    best
}

pub fn all_finite(values: &[f32]) -> bool {
    values.iter().all(|value| value.is_finite())
}

/// Marks a position in the text by rotating pairs of numbers.
///
/// Number `j` of the first half forms a pair with number `j` of the second half. Pair `j` turns
/// by `position / base^(2j / width)`.
pub struct Rotation {
    /// Angle of each pair for one step forward in the text.
    steps: Vec<f64>,
}

impl Rotation {
    pub fn new(width: usize, base: f32) -> Self {
        let step = |j: usize| f64::from(base).powf(-2.0 * j as f64 / width as f64);
        Self {
            steps: (0..width / 2).map(step).collect(),
        }
    }

    pub fn adjacent(&self, x: &mut [f32], position: usize) {
        for (pair, step) in x.chunks_exact_mut(2).zip(&self.steps) {
            let (sin, cos) = (position as f64 * step).sin_cos();
            let (a, b) = (pair[0], pair[1]);
            pair[0] = a * cos as f32 - b * sin as f32;
            pair[1] = a * sin as f32 + b * cos as f32;
        }
    }

    /// Cosine and sine of every pair, for the first `positions` positions in order.
    pub fn table(&self, positions: usize) -> Vec<f32> {
        (0..positions)
            .flat_map(|position| self.steps.iter().map(move |step| position as f64 * step))
            .flat_map(|angle| [angle.cos() as f32, angle.sin() as f32])
            .collect()
    }

    pub fn apply(&self, x: &mut [f32], position: usize) {
        let (first, second) = x.split_at_mut(self.steps.len());
        for ((a, b), step) in first.iter_mut().zip(second).zip(&self.steps) {
            let (sin, cos) = (position as f64 * step).sin_cos();
            let (sin, cos) = (sin as f32, cos as f32);
            (*a, *b) = (*a * cos - *b * sin, *a * sin + *b * cos);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn assert_close(actual: &[f32], expected: &[f32]) {
        assert_eq!(actual.len(), expected.len());
        for (a, e) in actual.iter().zip(expected) {
            assert!((a - e).abs() < 1e-6, "{actual:?} is not {expected:?}");
        }
    }

    #[test]
    fn adjacent_rotation_preserves_pair_boundaries() {
        let rotation = Rotation::new(4, 10000.);
        let mut x = [1., 0., 0., 1.];
        rotation.adjacent(&mut x, 1);
        assert_close(
            &x,
            &[
                1.0_f32.cos(),
                1.0_f32.sin(),
                -0.01_f32.sin(),
                0.01_f32.cos(),
            ],
        );
    }

    #[test]
    fn dot_uses_every_value() {
        let a: Vec<f32> = (1..=19).map(|n| n as f32).collect();
        assert_eq!(dot(&a, &a), 2470.0); // 1² + 2² + ... + 19²
    }

    #[test]
    fn rms_norm_matches_a_hand_calculation() {
        let mut x = [3.0, 4.0]; // mean square 12.5
        rms_norm(&mut x, &[1.0, 2.0], 0.0);
        assert_close(&x, &[3.0 / 12.5f32.sqrt(), 8.0 / 12.5f32.sqrt()]);
    }

    #[test]
    fn softmax_handles_large_scores() {
        let mut scores = [1000.0, 1000.0 + 3f32.ln()];
        softmax(&mut scores);
        assert!((scores[1] - 0.75).abs() < 1e-4, "{scores:?}");
        assert!((scores[0] + scores[1] - 1.0).abs() < 1e-6);
    }

    #[test]
    fn activations_match_known_values() {
        assert_eq!(sigmoid(0.0), 0.5);
        assert_close(&[silu(1.0), silu(-1.0)], &[0.731_058_6, -0.268_941_4]);
        assert_eq!(silu(-200.0), -0.0);
    }

    #[test]
    fn top_k_prefers_the_lower_position_on_a_tie() {
        assert_eq!(top_k(&[1.0, 5.0, 5.0, 2.0], 3), [1, 2, 3]);
        assert_eq!(top_k(&[0.0; 4], 2), [0, 1]);
    }

    #[test]
    fn partial_selection_matches_a_full_ranking() {
        let scores: Vec<f32> = (0..257).map(|i| ((i * 17) % 31) as f32).collect();
        let mut expected: Vec<usize> = (0..scores.len()).collect();
        expected.sort_by(|&a, &b| scores[b].total_cmp(&scores[a]));
        for k in [0, 1, 2, 10, 128, 256, 257, 258] {
            assert_eq!(top_k(&scores, k), expected[..k.min(expected.len())]);
        }
    }

    #[test]
    fn rotation_turns_pairs_from_both_halves() {
        // Width 4 and base 16: the pairs are (0, 2) and (1, 3), with steps of 1 and 1/4.
        let rotation = Rotation::new(4, 16.0);
        let mut x = [1.0, 1.0, 0.0, 0.0];
        rotation.apply(&mut x, 2);
        let (fast, slow) = (2.0f32, 0.5f32);
        assert_close(&x, &[fast.cos(), slow.cos(), fast.sin(), slow.sin()]);

        let mut unchanged = [1.0, 2.0, 3.0, 4.0];
        rotation.apply(&mut unchanged, 0);
        assert_eq!(unchanged, [1.0, 2.0, 3.0, 4.0]);
    }
}
