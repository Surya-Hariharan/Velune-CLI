// x[token] += the sum of the token's weighted expert results
override WIDTH: u32;
override RANKS: u32;
@group(0) @binding(0) var<storage, read> parts: array<f32>;
@group(0) @binding(1) var<storage, read_write> x: array<f32>;

@compute @workgroup_size(64, 1)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
    var sum = 0.0;
    for (var rank = 0u; rank < RANKS; rank++) {
        sum += parts[(id.y * RANKS + rank) * WIDTH + id.x];
    }
    x[id.y * WIDTH + id.x] += sum;
}
