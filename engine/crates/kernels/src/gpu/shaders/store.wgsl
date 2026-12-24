// Puts the new tokens' values behind those of all earlier tokens.
override WIDTH: u32;
@group(0) @binding(0) var<storage, read> x: array<f32>;
@group(0) @binding(1) var<storage, read_write> y: array<f32>;
@group(0) @binding(2) var<uniform> now: vec4<u32>;

@compute @workgroup_size(64, 1)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
    y[(now.y + id.y) * WIDTH + id.x] = x[id.y * WIDTH + id.x];
}
