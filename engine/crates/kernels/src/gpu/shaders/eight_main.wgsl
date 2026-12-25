// A line that starts with EACH is repeated for $ = 0 to 3.
@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let first = group.y * 8u;
    let stride = BLOCKS * WORDS;
    let start = (jobs[first].slot * ROWS + group.x * GROUP_ROWS) * stride;
    let from_a = vec4<u32>(input(first), input(first + 1u), input(first + 2u), input(first + 3u)) * BLOCKS * QUADS;
    let from_b = vec4<u32>(input(first + 4u), input(first + 5u), input(first + 6u), input(first + 7u)) * BLOCKS * QUADS;
    EACH var sum$ = mat2x4<f32>();
    EACH var more$ = mat2x4<f32>();
    for (var i = lane; i < BLOCKS * CHUNKS; i += 32u) {
        let chunk = i % CHUNKS;
        let at = start + i / CHUNKS * WORDS;
        // The chunk's 32 weights belong to two groups of sixteen numbers, 32 numbers apart.
        let u = i / CHUNKS * QUADS + (chunk >> 1u) * 16u + (chunk & 1u) * 4u;
        EACH let row$ = row_a(at + $u * stride, chunk);
        EACH let next$ = row_MORE(at + (FIRST_MORE + $u) * stride, chunk);
        // A loop, because with all four parts in registers the driver takes 120 MiB for the overflow.
        for (var part = 0u; part < 4u; part++) {
            let near = numbers(from_a + u + part, from_b + u + part);
            let far = numbers(from_a + u + part + 8u, from_b + u + part + 8u);
            EACH sum$ += times(weights_a(row$, part), near, far);
            EACH more$ += times(weights_MORE(next$, part), near, far);
        }
    }
    let one = total(sum0, sum1, sum2, sum3, lane);
    let two = total(more0, more1, more2, more3, lane);
    finish(first + (lane & 7u), group.x * GROUP_ROWS + (lane >> 3u), one, two);
}
