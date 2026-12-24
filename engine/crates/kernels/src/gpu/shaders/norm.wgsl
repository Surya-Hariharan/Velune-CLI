// y[token] = x[token] scaled to a root mean square of 1, times the learned weight.
// LAST reads only the newest token and writes it to the front.
override WIDTH: u32;
override EPSILON: f32;
override LAST: bool = false;
// Sixteen numbers at a time.
@group(0) @binding(0) var<storage, read> x: array<mat4x4<f32>>;
@group(0) @binding(1) var<storage, read> weight: array<mat4x4<f32>>;
@group(0) @binding(2) var<storage, read_write> y: array<mat4x4<f32>>;
// Tokens in this step, tokens before it.
@group(0) @binding(3) var<uniform> now: vec4<u32>;

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let count = WIDTH / 16u;
    let from_token = select(group.y, now.x - 1u, LAST) * count;
    var sum = 0.0;
    for (var i = lane; i < count; i += 32u) {
        let v = x[from_token + i];
        sum += dot(v[0], v[0]) + dot(v[1], v[1]) + dot(v[2], v[2]) + dot(v[3], v[3]);
    }
    let scale = 1.0 / sqrt(subgroupAdd(sum) / f32(WIDTH) + EPSILON);
    for (var i = lane; i < count; i += 32u) {
        let v = x[from_token + i];
        let w = weight[i];
        y[group.y * count + i] = mat4x4<f32>(v[0] * scale * w[0], v[1] * scale * w[1],
            v[2] * scale * w[2], v[3] * scale * w[3]);
    }
}
