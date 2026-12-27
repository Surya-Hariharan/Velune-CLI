// Adds up the parts of `attend.wgsl` for each head.
override PARTS: u32;
@group(0) @binding(0) var<storage, read> parts: array<vec4<f32>>;
@group(0) @binding(1) var<storage, read_write> y: array<vec4<f32>>;

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let first = group.x * PARTS;
    var largest = -1e30;
    for (var part = lane; part < PARTS; part += 32u) {
        largest = max(largest, parts[(first + part) * (QUADS + 1u)].x);
    }
    largest = subgroupMax(largest);
    EACH var total$ = vec4<f32>(0.0);
    var sum = 0.0;
    for (var part = lane; part < PARTS; part += 32u) {
        let at = (first + part) * (QUADS + 1u);
        let share = exp(max(parts[at].x - largest, -100.0));
        sum += parts[at].y * share;
        EACH total$ += parts[at + 1u + $u] * share;
    }
    sum = subgroupAdd(sum);
    EACH total$ = subgroupAdd(total$) / sum;
    EACH if lane == $u % 32u { y[group.x * QUADS + $u] = total$; }
}
