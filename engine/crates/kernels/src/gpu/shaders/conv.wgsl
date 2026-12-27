// Each token combines the last LENGTH tokens, itself included, separately for each number.
override WIDTH: u32;
override LENGTH: u32;
// Three parts per token: gate, scale and value.
@group(0) @binding(0) var<storage, read> mixed: array<f32>;
@group(0) @binding(1) var<storage, read> weights: array<f32>;
// The inputs of the LENGTH - 1 tokens before this step, and the same for the next step.
@group(0) @binding(2) var<storage, read> before: array<f32>;
@group(0) @binding(3) var<storage, read_write> after: array<f32>;
@group(0) @binding(4) var<storage, read_write> y: array<f32>;
@group(0) @binding(5) var<uniform> now: vec4<u32>;

fn input(row: u32, i: u32) -> f32 {
    if row + 1u < LENGTH { return before[row * WIDTH + i]; }
    let at = (row + 1u - LENGTH) * 3u * WIDTH + i;
    return mixed[at] * mixed[at + 2u * WIDTH];
}

@compute @workgroup_size(64, 1)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
    var sum = 0.0;
    for (var age = 0u; age < LENGTH; age++) {
        sum += weights[id.x * LENGTH + age] * input(id.y + age, id.x);
    }
    y[id.y * WIDTH + id.x] = mixed[(id.y * 3u + 1u) * WIDTH + id.x] * sum;
    if id.y + 1u == now.x {
        for (var row = 0u; row + 1u < LENGTH; row++) {
            after[row * WIDTH + id.x] = input(now.x + row, id.x);
        }
    }
}
