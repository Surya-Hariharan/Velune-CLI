// F32 in blocks of 128 values, one vec4 per lane.
const WORDS = 128u;
const STEP = 1u;
struct Part { x0: vec4<f32> }
fn first(lane: u32) -> u32 { return 0u; }
fn part(block: u32, lane: u32) -> Part { return Part(x[block * 32u + lane]); }
