// y[place] = weight * A[slot] x[place] for each job. A token's experts may run at different times.
@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let job = jobs[group.y];
    let row = group.x * 4u;
    let stride = BLOCKS * WORDS;
    let start = (job.slot * ROWS + row) * stride;
    var sum = vec4<f32>(0.0);
    for (var b = first(lane); b < BLOCKS; b += STEP) {
        let p = part(job.place * BLOCKS + b, lane);
        let at = start + b * WORDS;
        sum += vec4<f32>(term_a(at, lane, p), term_a(at + stride, lane, p),
            term_a(at + 2u * stride, lane, p), term_a(at + 3u * stride, lane, p));
    }
    sum = job.weight * subgroupAdd(sum);
    if lane < 4u { y[job.place * ROWS + row + lane] = sum[lane]; }
}
