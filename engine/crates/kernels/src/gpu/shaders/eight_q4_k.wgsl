// Q4_K, 9 times 4 words: a header, then 256 nibbles. A lane's chunk is four of the words, half of
// two neighbouring groups of 32 weights.
const WORDS = 9u;
const CHUNKS = 8u;
const QUADS = 64u;
struct Row { scale: vec2<f32>, least: vec2<f32>, bits: vec4<u32> }
