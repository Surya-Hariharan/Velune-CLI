// y[token] = A x[token], added to what y holds if ADD is set
override ADD: bool = false;

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let row = group.x * 4u;
    let stride = BLOCKS * WORDS;
    var sum = vec4<f32>(0.0);
    for (var b = first(lane); b < BLOCKS; b += STEP) {
        let p = part(group.y * BLOCKS + b, lane);
        let at = row * stride + b * WORDS;
        sum += vec4<f32>(term_a(at, lane, p), term_a(at + stride, lane, p),
            term_a(at + 2u * stride, lane, p), term_a(at + 3u * stride, lane, p));
    }
    sum = subgroupAdd(sum);
    if lane < 4u {
        let i = group.y * ROWS + row + lane;
        y[i] = select(0.0, y[i], ADD) + sum[lane];
    }
}
