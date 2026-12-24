// Q4_K, 36 words: two half scales, twelve bytes of 6-bit scales and minimums, 256 nibbles.
// A lane owns one nibble word: four weights in each of two neighbouring groups.
const WORDS = 36u;
const STEP = 1u;
struct Part { x0: vec4<f32>, x1: vec4<f32>, sum: vec2<f32> }

fn first(lane: u32) -> u32 { return 0u; }

fn part(block: u32, lane: u32) -> Part {
    let at = block * 64u + (lane >> 3u) * 16u + (lane & 7u);
    let x0 = x[at];
    let x1 = x[at + 8u];
    return Part(x0, x1, vec2<f32>(dot(x0, vec4<f32>(1.0)), dot(x1, vec4<f32>(1.0))));
}
