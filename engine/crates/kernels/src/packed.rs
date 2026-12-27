//! Products of packed rows with one input.
//!
//! In each group of a block, the packed whole numbers are multiplied with the input and added up.
//! Only that sum is scaled. This takes far fewer steps than unpacking every weight, so the speed
//! comes close to that of the computer's memory.

use artifacts::Encoding;
use pulp::{Arch, Simd, WithSimd};

use crate::decode::{f16_to_f32, q4_k_groups};

/// One input, with the sums of its groups of 16. The offsets of a block need only those.
pub struct Input<'a> {
    values: &'a [f32],
    sums: Vec<f32>,
}

impl<'a> Input<'a> {
    pub fn new(values: &'a [f32]) -> Self {
        let sums = values.chunks(16).map(|group| group.iter().sum());
        Self {
            values,
            sums: sums.collect(),
        }
    }
}

/// Multiplies whole rows, stored one after another, with the input. One result for each row.
pub type Product = fn(rows: &[u8], input: &Input, results: &mut [f32]);

/// The fast product for an encoding, if there is one.
pub fn product(encoding: Encoding) -> Option<Product> {
    match encoding {
        Encoding::Q4_K => Some(|rows, input, results| {
            Arch::new().dispatch(Rows::<Q4K, 144> {
                rows,
                input,
                results,
                block: Q4K,
            });
        }),
        Encoding::Q6_K => Some(|rows, input, results| {
            Arch::new().dispatch(Rows::<Q6K, 210> {
                rows,
                input,
                results,
                block: Q6K,
            });
        }),
        _ => None,
    }
}

/// Adds the products of a block's 256 weights to the lanes. The result is to be subtracted.
trait Block<const BYTES: usize> {
    fn add(&self, block: &[u8; BYTES], x: &[f32; 256], sums: &[f32; 16], lanes: &mut Lanes) -> f32;
}

type Lanes = [f32; 8];

struct Rows<'a, B, const BYTES: usize> {
    rows: &'a [u8],
    input: &'a Input<'a>,
    results: &'a mut [f32],
    block: B,
}

// A closure instead of this would not reliably be compiled for the processor's vector unit.
impl<B: Block<BYTES>, const BYTES: usize> WithSimd for Rows<'_, B, BYTES> {
    type Output = ();

    #[inline(always)]
    fn with_simd<S: Simd>(self, _: S) {
        let values = self.input.values.as_chunks::<256>().0;
        let sums = self.input.sums.as_chunks::<16>().0;
        let rows = self.rows.chunks_exact(values.len() * BYTES);
        for (row, result) in rows.zip(self.results) {
            let mut lanes = [0.0; 8];
            let mut less = 0.0;
            for ((block, x), sums) in row.as_chunks::<BYTES>().0.iter().zip(values).zip(sums) {
                less += self.block.add(block, x, sums, &mut lanes);
            }
            *result = lanes.iter().sum::<f32>() - less;
        }
    }
}

/// See `decode_q4_k` for the format.
struct Q4K;

impl Block<144> for Q4K {
    #[inline(always)]
    fn add(&self, block: &[u8; 144], x: &[f32; 256], sums: &[f32; 16], lanes: &mut Lanes) -> f32 {
        let block_scale = f16_to_f32([block[0], block[1]]);
        let block_offset = f16_to_f32([block[2], block[3]]);
        let (scales, offsets) = q4_k_groups(block[4..16].try_into().expect("12 bytes"));
        let mut less = 0.0;
        for pair in 0..4 {
            let bytes = &block[16 + 32 * pair..][..32];
            let x = &x[64 * pair..][..64];
            let mut first = [0.0; 8];
            let mut second = [0.0; 8];
            for part in 0..4 {
                let bytes = &bytes[8 * part..][..8];
                let (near, far) = (&x[8 * part..][..8], &x[32 + 8 * part..][..8]);
                for lane in 0..8 {
                    first[lane] = f32::from(bytes[lane] & 15).mul_add(near[lane], first[lane]);
                    second[lane] = f32::from(bytes[lane] >> 4).mul_add(far[lane], second[lane]);
                }
            }
            let scale = |group: usize| block_scale * f32::from(scales[2 * pair + group]);
            let (near, far) = (scale(0), scale(1));
            for lane in 0..8 {
                lanes[lane] += near * first[lane] + far * second[lane];
            }
            for group in 2 * pair..2 * pair + 2 {
                less += f32::from(offsets[group]) * (sums[2 * group] + sums[2 * group + 1]);
            }
        }
        block_offset * less
    }
}

/// See `decode_q6_k` for the format.
struct Q6K;

impl Q6K {
    /// The groups of one quarter in both halves of the block. `LOW` and `HIGH` are the places of
    /// its bits.
    #[inline(always)]
    fn quarter<const LOW: u32, const HIGH: u32>(
        block: &[u8; 210],
        quarter: usize,
        x: &[f32; 256],
        sums: &[f32; 16],
        lanes: &mut Lanes,
    ) -> f32 {
        let mut less = 0.0;
        for half in 0..2 {
            for part in 0..2 {
                let group = 8 * half + 2 * quarter + part;
                let low = &block[64 * half + 32 * (quarter % 2) + 16 * part..][..16];
                let high = &block[128 + 32 * half + 16 * part..][..16];
                let x = &x[16 * group..][..16];
                let mut group_lanes = [0.0; 8];
                for i in 0..2 {
                    let (low, high) = (&low[8 * i..][..8], &high[8 * i..][..8]);
                    let x = &x[8 * i..][..8];
                    for lane in 0..8 {
                        let number = ((low[lane] >> LOW) & 15) | (((high[lane] >> HIGH) & 3) << 4);
                        group_lanes[lane] = f32::from(number).mul_add(x[lane], group_lanes[lane]);
                    }
                }
                let scale = f32::from(block[192 + group] as i8);
                for lane in 0..8 {
                    lanes[lane] = scale.mul_add(group_lanes[lane], lanes[lane]);
                }
                less += scale * 32.0 * sums[group];
            }
        }
        less
    }
}

impl Block<210> for Q6K {
    #[inline(always)]
    fn add(&self, block: &[u8; 210], x: &[f32; 256], sums: &[f32; 16], lanes: &mut Lanes) -> f32 {
        let mut own = [0.0; 8];
        let less = Self::quarter::<0, 0>(block, 0, x, sums, &mut own)
            + Self::quarter::<0, 2>(block, 1, x, sums, &mut own)
            + Self::quarter::<4, 4>(block, 2, x, sums, &mut own)
            + Self::quarter::<4, 6>(block, 3, x, sums, &mut own);
        let scale = f16_to_f32([block[208], block[209]]);
        for lane in 0..8 {
            lanes[lane] = scale.mul_add(own[lane], lanes[lane]);
        }
        scale * less
    }
}
