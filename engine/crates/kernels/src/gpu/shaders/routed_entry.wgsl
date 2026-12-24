// y[token] += sum over the token's jobs of weight * A[slot] x[place]
override RANKS: u32;

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let row = group.x * 4u;
    let stride = BLOCKS * WORDS;
    var total = vec4<f32>(0.0);
    for (var rank = 0u; rank < RANKS; rank++) {
        let job = jobs[group.y * RANKS + rank];
        let start = (job.slot * ROWS + row) * stride;
        var sum = vec4<f32>(0.0);
        for (var b = first(lane); b < BLOCKS; b += STEP) {
            let p = part(job.place * BLOCKS + b, lane);
            let at = start + b * WORDS;
            sum += vec4<f32>(term_a(at, lane, p), term_a(at + stride, lane, p),
                term_a(at + 2u * stride, lane, p), term_a(at + 3u * stride, lane, p));
        }
        total += job.weight * sum;
    }
    total = subgroupAdd(total);
    if lane < 4u { y[group.y * ROWS + row + lane] += total[lane]; }
}
