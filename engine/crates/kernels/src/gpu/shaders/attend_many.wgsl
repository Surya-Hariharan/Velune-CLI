// Like `attend.wgsl` for several tokens. Each lane has a query of its own. All 32 look at the same
// keys and values, so those are read from memory only once.
override HEADS: u32;
override SHARED: u32;
@group(0) @binding(0) var<storage, read> queries: array<vec4<f32>>;
@group(0) @binding(1) var<storage, read> keys: array<vec4<f32>>;
@group(0) @binding(2) var<storage, read> values: array<vec4<f32>>;
@group(0) @binding(3) var<storage, read_write> y: array<vec4<f32>>;
@group(0) @binding(4) var<uniform> now: vec4<u32>;

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let heads = HEADS / SHARED;
    let token = group.y * (32u / heads) + lane / heads;
    if token >= now.x { return; }
    let at = (token * HEADS + group.x * heads + lane % heads) * QUADS;
    // A token never sees the tokens after it.
    let end = ((now.y + token + 1u) * SHARED + group.x) * QUADS;
    let unit = 1.0 / sqrt(f32(QUADS * 4u));
    EACH let query$ = queries[at + $u];
    EACH var total$ = vec4<f32>(0.0);
    var largest = -1e30;
    var sum = 0.0;
    for (var old = group.x * QUADS; old < end; old += SHARED * QUADS) {
        var score = 0.0;
        EACH score += dot(query$, keys[old + $u]);
        score *= unit;
        // 1 unless this score is the largest so far.
        let shrink = exp(clamp(largest - score, -100.0, 0.0));
        largest = max(largest, score);
        let weight = exp(score - largest);
        sum = sum * shrink + weight;
        EACH total$ = total$ * shrink + weight * values[old + $u];
    }
    EACH y[at + $u] = total$ / sum;
}
