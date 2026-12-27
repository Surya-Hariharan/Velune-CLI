// y[place] = silu(A[slot] x[token]) * (B[slot] x[token]) for each job
@group(0) @binding(4) var<storage, read> weights_b: array<u32>;

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let job = jobs[group.y];
    let row = group.x * 4u;
    let stride = BLOCKS * WORDS;
    let start = (job.slot * ROWS + row) * stride;
    var gate = vec4<f32>(0.0);
    var up = vec4<f32>(0.0);
    for (var b = first(lane); b < BLOCKS; b += STEP) {
        let p = part(job.token * BLOCKS + b, lane);
        let at = start + b * WORDS;
        gate += vec4<f32>(term_a(at, lane, p), term_a(at + stride, lane, p),
            term_a(at + 2u * stride, lane, p), term_a(at + 3u * stride, lane, p));
        up += vec4<f32>(term_b(at, lane, p), term_b(at + stride, lane, p),
            term_b(at + 2u * stride, lane, p), term_b(at + 3u * stride, lane, p));
    }
    gate = subgroupAdd(gate);
    up = subgroupAdd(up);
    if lane < 4u {
        y[job.place * ROWS + row + lane] = gate[lane] / (1.0 + exp(-gate[lane])) * up[lane];
    }
}
