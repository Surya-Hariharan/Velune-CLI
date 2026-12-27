//! The decoders give exactly the values ggml gives. See `tools/decoder_vectors.py`.

use artifacts::Encoding;
use kernels::decoder;

fn assert_matches_ggml(encoding: Encoding, file: &[u8], packed_bytes: usize) {
    let (packed, expected) = file.split_at(packed_bytes);
    let expected: Vec<f32> = expected
        .chunks_exact(4)
        .map(|bytes| f32::from_le_bytes(bytes.try_into().unwrap()))
        .collect();
    let mut values = vec![0.0; expected.len()];
    decoder(encoding).unwrap()(packed, &mut values);
    for (index, (value, expected)) in values.iter().zip(&expected).enumerate() {
        assert_eq!(value, expected, "{} value {index}", encoding.name);
    }
}

#[test]
fn f16() {
    assert_matches_ggml(Encoding::F16, include_bytes!("data/f16.bin"), 250 * 2);
}

#[test]
fn q4_k() {
    assert_matches_ggml(Encoding::Q4_K, include_bytes!("data/q4_k.bin"), 2 * 144);
}

#[test]
fn q6_k() {
    assert_matches_ggml(Encoding::Q6_K, include_bytes!("data/q6_k.bin"), 2 * 210);
}
