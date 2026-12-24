// Packed matrix products for weights that stay on the device.
//
// One workgroup is one 32-lane subgroup and owns four output rows. Every lane reads its own
// words of each block, so no lane idles and neighbouring lanes share cache lines. Block scales
// are decoded once per lane and block. `resident.rs` appends one format file and one entry point.
//
// The order of the additions differs from the CPU kernels. Results agree within rounding.
override BLOCKS: u32;
override ROWS: u32;

@group(0) @binding(0) var<storage, read> weights_a: array<u32>;
@group(0) @binding(1) var<storage, read> x: array<vec4<f32>>;
@group(0) @binding(2) var<storage, read_write> y: array<f32>;
