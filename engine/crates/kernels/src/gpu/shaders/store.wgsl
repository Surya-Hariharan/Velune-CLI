// Puts the new tokens' keys or values behind those of all earlier tokens, because the attention
// spends most of its time reading them. Each head has a scale and a spare word, then two 16-bit
// integers in each word. Plain 16-bit floats changed the best next token twice as often.
//
// The reader takes the whole word for the upper number, because removing the lower one is slow
// there. So the upper number is rounded with the lower one in place.
override HEADS: u32;
override HALF: u32;
@group(0) @binding(0) var<storage, read> x: array<vec2<f32>>;
@group(0) @binding(1) var<storage, read_write> y: array<u32>;
@group(0) @binding(2) var<uniform> now: vec4<u32>;

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let at = (group.y * HEADS + group.x) * HALF;
    let to = ((now.y + group.y) * HEADS + group.x) * (HALF + 2u);
    var largest = 0.0;
    for (var i = lane; i < HALF; i += 32u) {
        largest = max(largest, max(abs(x[at + i].x), abs(x[at + i].y)));
    }
    largest = subgroupMax(largest);
    if lane == 0u { y[to] = bitcast<u32>(largest / 32767.0 / 65536.0); }
    let scale = select(0.0, 32767.0 / largest, largest > 0.0);
    for (var i = lane; i < HALF; i += 32u) {
        let pair = x[at + i] * scale;
        let low = u32(i32(round(pair.x))) & 0xffffu;
        let high = i32(round(pair.y - f32(low) / 65536.0));
        y[to + 2u + i] = (u32(high) << 16u) | low;
    }
}
