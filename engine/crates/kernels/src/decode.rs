//! Unpacks one row of a tensor into ordinary `f32` numbers.
//!
//! The K encodings pack 256 values into a block. A block is divided into groups, and each group
//! has a small whole-number scale. One `f16` per block scales all of those.

use artifacts::Encoding;
use contracts::{EngineError, Result};

/// Unpacks whole blocks. The two slices must describe the same number of values.
pub type Decoder = fn(packed: &[u8], values: &mut [f32]);

/// The decoder for an encoding. This is the list of encodings the engine can calculate with.
pub fn decoder(encoding: Encoding) -> Result<Decoder> {
    match encoding {
        Encoding::F32 => Ok(decode_f32),
        Encoding::F16 => Ok(decode_f16),
        Encoding::Q4_K => Ok(decode_q4_k),
        Encoding::Q6_K => Ok(decode_q6_k),
        _ => Err(EngineError::unsupported(format!(
            "this engine cannot calculate with {} weights",
            encoding.name
        ))),
    }
}

fn decode_f32(packed: &[u8], values: &mut [f32]) {
    for (bytes, value) in packed.as_chunks::<4>().0.iter().zip(values) {
        *value = f32::from_le_bytes(*bytes);
    }
}

fn decode_f16(packed: &[u8], values: &mut [f32]) {
    for (bytes, value) in packed.as_chunks::<2>().0.iter().zip(values) {
        *value = f16_to_f32(*bytes);
    }
}

/// Q4_K, 144 bytes for 256 values: `scale f16 | offset scale f16 | 12 bytes | 128 bytes`.
///
/// There are 8 groups of 32 values. The 12 bytes hold a 6-bit scale and a 6-bit offset for each
/// group, and the 128 bytes hold the 4-bit values. `value = scale * number - offset`.
#[inline]
pub(crate) fn decode_q4_k(packed: &[u8], values: &mut [f32]) {
    let blocks = packed.as_chunks::<144>().0;
    for (block, values) in blocks.iter().zip(values.as_chunks_mut::<256>().0) {
        let block_scale = f16_to_f32([block[0], block[1]]);
        let block_offset = f16_to_f32([block[2], block[3]]);
        let (scales, offsets) = q4_k_groups(block[4..16].try_into().expect("12 bytes"));

        // Two groups share 32 bytes: the low halves belong to the first, the high to the second.
        let numbers = block[16..].as_chunks::<32>().0;
        for (pair, (numbers, values)) in numbers.iter().zip(values.chunks_exact_mut(64)).enumerate()
        {
            let (first, second) = values.split_at_mut(32);
            let scale = block_scale * f32::from(scales[2 * pair]);
            let offset = block_offset * f32::from(offsets[2 * pair]);
            for (value, byte) in first.iter_mut().zip(numbers) {
                *value = scale * f32::from(byte & 0x0f) - offset;
            }
            let scale = block_scale * f32::from(scales[2 * pair + 1]);
            let offset = block_offset * f32::from(offsets[2 * pair + 1]);
            for (value, byte) in second.iter_mut().zip(numbers) {
                *value = scale * f32::from(byte >> 4) - offset;
            }
        }
    }
}

/// Unpacks the 6-bit scales and offsets of the 8 groups.
///
/// The first four scales and offsets are the low 6 bits of bytes 0-3 and 4-7. The last four have
/// their low 4 bits in bytes 8-11 and their top 2 bits in the unused top bits of bytes 0-7.
fn q4_k_groups(bytes: &[u8; 12]) -> ([u8; 8], [u8; 8]) {
    let mut scales = [0; 8];
    let mut offsets = [0; 8];
    for i in 0..4 {
        scales[i] = bytes[i] & 0x3f;
        offsets[i] = bytes[i + 4] & 0x3f;
        scales[i + 4] = (bytes[i + 8] & 0x0f) | ((bytes[i] >> 6) << 4);
        offsets[i + 4] = (bytes[i + 8] >> 4) | ((bytes[i + 4] >> 6) << 4);
    }
    (scales, offsets)
}

/// Q6_K, 210 bytes for 256 values: `128 bytes | 64 bytes | 16 group scales i8 | scale f16`.
///
/// There are 16 groups of 16 values. The 128 bytes hold the low 4 bits of each value and the 64
/// bytes hold the top 2 bits. `value = scale * group scale * (number - 32)`.
#[inline]
pub(crate) fn decode_q6_k(packed: &[u8], values: &mut [f32]) {
    let blocks = packed.as_chunks::<210>().0;
    for (block, values) in blocks.iter().zip(values.as_chunks_mut::<256>().0) {
        let block_scale = f16_to_f32([block[208], block[209]]);
        let group_scale = |group: usize| block_scale * f32::from(block[192 + group] as i8);

        for half in 0..2 {
            let low = &block[64 * half..][..64];
            let high = &block[128 + 32 * half..][..32];
            for (quarter, values) in values[128 * half..][..128].chunks_exact_mut(32).enumerate() {
                // Quarters 0 and 1 use the low halves of the bytes, 2 and 3 the high halves.
                let low = &low[32 * (quarter % 2)..][..32];
                let low_shift = 4 * (quarter / 2);
                let high_shift = 2 * quarter;
                for (part, values) in values.chunks_exact_mut(16).enumerate() {
                    let scale = group_scale(8 * half + 2 * quarter + part);
                    let low = &low[16 * part..][..16];
                    let high = &high[16 * part..][..16];
                    for ((value, low), high) in values.iter_mut().zip(low).zip(high) {
                        let number =
                            ((low >> low_shift) & 0x0f) | (((high >> high_shift) & 0x03) << 4);
                        *value = scale * f32::from(number as i8 - 32);
                    }
                }
            }
        }
    }
}

/// Direct packed dot products keep the eight reduction lanes in the same order
/// as the reference dot, without writing a temporary block of 256 floats.
#[inline(always)]
pub(crate) fn dot_q4_k(b: &[u8; 144], x: &[f32; 256], sums: &mut [f32; 8]) {
    let d = f16_to_f32([b[0], b[1]]);
    let m = f16_to_f32([b[2], b[3]]);
    let (scales, mins) = q4_k_groups(b[4..16].try_into().unwrap());
    for g in 0..8 {
        let scale = d * f32::from(scales[g]);
        let offset = m * f32::from(mins[g]);
        let shift = 4 * (g % 2);
        let start = 16 + 32 * (g / 2);
        let packed = &b[start..start + 32];
        for (bytes, input) in packed
            .as_chunks::<8>()
            .0
            .iter()
            .zip(x[g * 32..][..32].as_chunks::<8>().0)
        {
            for lane in 0..8 {
                let value = scale * f32::from((bytes[lane] >> shift) & 15) - offset;
                sums[lane] += value * input[lane];
            }
        }
    }
}

#[inline(always)]
pub(crate) fn dot_q6_k(b: &[u8; 210], x: &[f32; 256], sums: &mut [f32; 8]) {
    let d = f16_to_f32([b[208], b[209]]);
    for g in 0..16 {
        let scale = d * f32::from(b[192 + g] as i8);
        let quarter = (g / 2) % 4;
        let low_shift = 4 * (quarter / 2);
        let high_shift = 2 * quarter;
        let lo = 64 * (g / 8) + 16 * (g % 4);
        let hi = 128 + 32 * (g / 8) + 16 * (g % 2);
        let low = &b[lo..lo + 16];
        let high = &b[hi..hi + 16];
        let input = &x[16 * g..][..16];
        for start in [0, 8] {
            for (lane, sum) in sums.iter_mut().enumerate() {
                let i = start + lane;
                let bits = ((low[i] >> low_shift) & 15) | (((high[i] >> high_shift) & 3) << 4);
                *sum += (scale * f32::from(bits as i8 - 32)) * input[i];
            }
        }
    }
}

/// Converts a 16-bit fraction: 1 sign bit, 5 exponent bits and 10 mantissa bits.
fn f16_to_f32(bytes: [u8; 2]) -> f32 {
    let bits = u32::from(u16::from_le_bytes(bytes));
    let sign = (bits >> 15) << 31;
    let exponent = (bits >> 10) & 0x1f;
    let mantissa = bits & 0x3ff;
    match exponent {
        // Zero and the numbers too small for a normal exponent: mantissa * 2^-24.
        0 => f32::from_bits(sign | (mantissa as f32 / 16_777_216.0).to_bits()),
        // Infinity and "not a number".
        31 => f32::from_bits(sign | 0x7f80_0000 | (mantissa << 13)),
        // An f32 exponent is offset by 127 instead of 15.
        _ => f32::from_bits(sign | ((exponent + 112) << 23) | (mantissa << 13)),
    }
}
