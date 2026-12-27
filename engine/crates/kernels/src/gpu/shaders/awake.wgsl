// Arithmetic without a purpose. See `Awake`.
@group(0) @binding(0) var<storage, read_write> y: array<f32>;

@compute @workgroup_size(64)
fn main(@builtin(global_invocation_id) id: vec3u) {
    var value = f32(id.x);
    for (var i = 0; i < 10000; i++) {
        value = fma(value, 0.999, 1.0);
    }
    y[id.x] = value;
}
