// Q6_K after upload, 53 words: 128 bytes of low nibbles, 64 bytes of high bits, sixteen signed
// scales and the block scale as f32. The file's 210-byte block would misalign every second block.
// Sixteen lanes own one block, so a subgroup takes two blocks at a time.
const WORDS = 53u;
const STEP = 2u;
struct Part { x0: vec4<f32>, x1: vec4<f32>, x2: vec4<f32>, x3: vec4<f32>, sum: vec4<f32> }

fn first(lane: u32) -> u32 { return lane >> 4u; }

fn part(block: u32, lane: u32) -> Part {
    let at = block * 64u + ((lane >> 3u) & 1u) * 32u + (lane & 7u);
    let x0 = x[at];
    let x1 = x[at + 8u];
    let x2 = x[at + 16u];
    let x3 = x[at + 24u];
    let one = vec4<f32>(1.0);
    return Part(x0, x1, x2, x3, 32.0 * vec4<f32>(dot(x0, one), dot(x1, one), dot(x2, one), dot(x3, one)));
}
