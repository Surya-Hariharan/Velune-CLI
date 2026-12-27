// Like `attend.wgsl` for several tokens. Each lane has a query of its own. All 32 look at the same
// keys and values, so those are read from memory only once.
override HEADS: u32;
override SHARED: u32;
@group(0) @binding(0) var<storage, read> queries: array<vec4<f32>>;
@group(0) @binding(1) var<storage, read> keys: array<vec2<u32>>;
@group(0) @binding(2) var<storage, read> values: array<vec2<u32>>;
@group(0) @binding(3) var<storage, read_write> y: array<vec4<f32>>;
@group(0) @binding(4) var<uniform> now: vec4<u32>;

// See `store.wgsl` for the form of the history.
fn wide(v: vec2<u32>) -> vec4<f32> { return vec4<f32>(bitcast<vec4<i32>>(vec4<u32>(v.x << 16u, v.x, v.y << 16u, v.y))); }
fn scales(a: u32, b: u32, c: u32, d: u32) -> vec4<f32> { return bitcast<vec4<f32>>(vec4<u32>(a, b, c, d)); }

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let heads = HEADS / SHARED;
    let token = group.y * (32u / heads) + lane / heads;
    if token >= now.x { return; }
    let at = (token * HEADS + group.x * heads + lane % heads) * QUADS;
    // A token never sees the tokens after it.
    let end = ((now.y + token + 1u) * SHARED + group.x) * (QUADS + 1u);
    let unit = 1.0 / sqrt(f32(QUADS * 4u));
    EACH let query$ = queries[at + $u];
    EACH var total$ = vec4<f32>(0.0);
    var largest = -1e30;
    var sum = 0.0;
    // Four earlier tokens at a time, so that the sums are scaled down less often.
    let next = SHARED * (QUADS + 1u);
    for (var old = group.x * (QUADS + 1u); old < end; old += 4u * next) {
        let from_token = vec4<u32>(old, old + next, old + 2u * next, old + 3u * next);
        var scores = vec4<f32>(0.0);
        EACH scores += vec4<f32>(dot(query$, wide(keys[from_token.x + 1u + $u])), dot(query$, wide(keys[from_token.y + 1u + $u])), dot(query$, wide(keys[from_token.z + 1u + $u])), dot(query$, wide(keys[from_token.w + 1u + $u])));
        scores = select(vec4<f32>(-1e30), scores * unit * scales(keys[from_token.x].x, keys[from_token.y].x, keys[from_token.z].x, keys[from_token.w].x), from_token < vec4<u32>(end));
        let before = largest;
        largest = max(largest, max(max(scores.x, scores.y), max(scores.z, scores.w)));
        // 1 unless one of these scores is the largest so far.
        let shrink = exp(max(before - largest, -100.0));
        let weights = exp(max(scores - largest, vec4<f32>(-100.0)));
        sum = sum * shrink + dot(weights, vec4<f32>(1.0));
        let shares = weights * scales(values[from_token.x].x, values[from_token.y].x, values[from_token.z].x, values[from_token.w].x);
        EACH total$ = total$ * shrink + shares.x * wide(values[from_token.x + 1u + $u]) + shares.y * wide(values[from_token.y + 1u + $u]) + shares.z * wide(values[from_token.z + 1u + $u]) + shares.w * wide(values[from_token.w + 1u + $u]);
    }
    EACH y[at + $u] = total$ / sum;
}
