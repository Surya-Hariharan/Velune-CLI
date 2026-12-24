// Adds up the values of the visible tokens, weighted by how well their key fits the query.
//
// Each lane takes every 32nd token. It scales its sum down whenever it meets a larger score, so
// one pass is enough and large scores cannot overflow. QUADS is a quarter of the head width.
// A line that starts with EACH is repeated for $ = 0 to QUADS - 1. Loops here would be slow,
// because their arrays cannot stay in registers.
override HEADS: u32;
override SHARED: u32;
@group(0) @binding(0) var<storage, read> queries: array<vec4<f32>>;
@group(0) @binding(1) var<storage, read> keys: array<vec4<f32>>;
@group(0) @binding(2) var<storage, read> values: array<vec4<f32>>;
@group(0) @binding(3) var<storage, read_write> y: array<vec4<f32>>;
@group(0) @binding(4) var<uniform> now: vec4<u32>;

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let at = (group.y * HEADS + group.x) * QUADS;
    let shared_head = group.x / (HEADS / SHARED);
    // A token never sees the tokens after it.
    let visible = now.y + group.y + 1u;
    let unit = 1.0 / sqrt(f32(QUADS * 4u));
    EACH let query$ = queries[at + $u];
    EACH var total$ = vec4<f32>(0.0);
    var largest = -1e30;
    var sum = 0.0;
    for (var token = lane; token < visible; token += 32u) {
        let from_token = (token * SHARED + shared_head) * QUADS;
        var score = 0.0;
        EACH score += dot(query$, keys[from_token + $u]);
        score *= unit;
        // 1 unless this score is the largest so far.
        let shrink = exp(clamp(largest - score, -100.0, 0.0));
        largest = max(largest, score);
        let weight = exp(score - largest);
        sum = sum * shrink + weight;
        EACH total$ = total$ * shrink + weight * values[from_token + $u];
    }
    let share = exp(max(largest - subgroupMax(largest), -100.0));
    let whole = subgroupAdd(sum * share);
    EACH total$ = subgroupAdd(total$ * share) / whole;
    EACH if lane == $u % 32u { y[at + $u] = total$; }
}
