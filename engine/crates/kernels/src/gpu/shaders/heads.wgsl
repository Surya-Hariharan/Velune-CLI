// Normalizes each head, then rotates it to mark the token's position.
// STORE writes behind the heads of all earlier tokens.
override HEADS: u32;
override HALF: u32;
override EPSILON: f32;
override STORE: bool;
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
    let scale = 1.0 / sqrt(subgroupAdd(sum) / f32(2u * HALF) + EPSILON);
    let to = at + select(0u, now.y, STORE) * HEADS * 2u * HALF;
    for (var j = lane; j < HALF; j += 32u) {
        let a = x[at + j] * scale * weight[j];
        let b = x[at + HALF + j] * scale * weight[HALF + j];
        let turn = turns[(now.y + group.y) * HALF + j];
        y[to + j] = a * turn.x - b * turn.y;
        y[to + HALF + j] = a * turn.y + b * turn.x;
    }
}
