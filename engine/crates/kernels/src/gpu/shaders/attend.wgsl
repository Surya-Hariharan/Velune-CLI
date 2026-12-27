// Adds up the values of the visible tokens, weighted by how well their key fits the query. This is
// for one new token. `attend_join.wgsl` adds up the parts.
//
// The query heads that share a key are in one workgroup, so that every key is read from memory
// only once. Each lane has one of these heads and a part of the tokens. It scales its sum down
// whenever it meets a larger score, so one pass is enough and large scores cannot overflow.
// QUADS is a quarter of the head width. A line that starts with EACH is repeated for $ = 0 to
// QUADS - 1. Loops here would be slow, because their arrays cannot stay in registers.
override HEADS: u32;
override SHARED: u32;
override GROUPS: u32;
@group(0) @binding(0) var<storage, read> queries: array<vec4<f32>>;
@group(0) @binding(1) var<storage, read> keys: array<vec2<u32>>;
@group(0) @binding(2) var<storage, read> values: array<vec2<u32>>;
// The largest score, the sum of the weights, then the sum of the values.
@group(0) @binding(3) var<storage, read_write> parts: array<vec4<f32>>;
@group(0) @binding(4) var<uniform> now: vec4<u32>;

// See `store.wgsl` for the form of the history.
fn wide(v: vec2<u32>) -> vec4<f32> { return vec4<f32>(bitcast<vec4<i32>>(vec4<u32>(v.x << 16u, v.x, v.y << 16u, v.y))); }

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let heads = HEADS / SHARED;
    let shared_head = group.x / GROUPS;
    let head = shared_head * heads + lane % heads;
    // The part of the tokens, one of `count` for each head.
    let count = GROUPS * 32u / heads;
    let part = group.x % GROUPS * (32u / heads) + lane / heads;
    let unit = 1.0 / sqrt(f32(QUADS * 4u));
    EACH let query$ = queries[head * QUADS + $u];
    EACH var total$ = vec4<f32>(0.0);
    var largest = -1e30;
    var sum = 0.0;
    for (var token = part; token <= now.y; token += count) {
        let from_token = (token * SHARED + shared_head) * (QUADS + 1u);
        var score = 0.0;
        EACH score += dot(query$, wide(keys[from_token + 1u + $u]));
        score *= unit * bitcast<f32>(keys[from_token].x);
        // 1 unless this score is the largest so far.
        let shrink = exp(clamp(largest - score, -100.0, 0.0));
        largest = max(largest, score);
        let weight = exp(score - largest);
        sum = sum * shrink + weight;
        let share = weight * bitcast<f32>(values[from_token].x);
        EACH total$ = total$ * shrink + share * wide(values[from_token + 1u + $u]);
    }
    let to = (head * count + part) * (QUADS + 1u);
    parts[to] = vec4<f32>(largest, sum, 0.0, 0.0);
    EACH parts[to + 1u + $u] = total$;
}
