// Q6_K after upload, see `q6_k.wgsl`. A lane's chunk is the low or high nibbles of eight words, half
// of two neighbouring groups of 32 weights.
const WORDS = 53u;
const CHUNKS = 8u;
const QUADS = 64u;
struct Row { scale: vec2<f32>, u: vec4<u32>, v: vec4<u32> }
