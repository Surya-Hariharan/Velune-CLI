// Normalizes each head, then rotates it to mark the token's position. A number of the first half
// turns together with one of the second half. PLAIN heads stay as they are and neighbours turn.
// STORE writes behind the heads of all earlier tokens.
override HEADS: u32;
override HALF: u32;
override EPSILON: f32;
override STORE: bool;
override PLAIN: bool;
@group(0) @binding(0) var<storage, read> x: array<f32>;
@group(0) @binding(1) var<storage, read> weight: array<f32>;
// Cosine and sine of every pair at every position.
@group(0) @binding(2) var<storage, read> turns: array<vec2<f32>>;
@group(0) @binding(3) var<storage, read_write> y: array<f32>;
@group(0) @binding(4) var<uniform> now: vec4<u32>;

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let at = (group.y * HEADS + group.x) * 2u * HALF;
    var sum = 0.0;
    for (var j = lane; j < HALF; j += 32u) {
        sum += x[at + j] * x[at + j] + x[at + HALF + j] * x[at + HALF + j];
    }
    let norm = 1.0 / sqrt(subgroupAdd(sum) / f32(2u * HALF) + EPSILON);
    let scale = select(norm, 1.0, PLAIN);
    let to = at + select(0u, now.y, STORE) * HEADS * 2u * HALF;
    for (var j = lane; j < HALF; j += 32u) {
        let first = select(j, 2u * j, PLAIN);
        let second = select(HALF + j, 2u * j + 1u, PLAIN);
        let a = x[at + first] * scale * weight[first];
        let b = x[at + second] * scale * weight[second];
        let turn = turns[(now.y + group.y) * HALF + j];
        y[to + first] = a * turn.x - b * turn.y;
        y[to + second] = a * turn.y + b * turn.x;
    }
}
