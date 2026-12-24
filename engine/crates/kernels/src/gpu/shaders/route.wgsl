// Picks each token's best experts. The bias decides who is picked, not how much a result counts.
// Equal scores keep the lower number. A slot is the expert's number, because all are present.
override COUNT: u32;
override RANKS: u32;
override SCALE: f32;
struct Job { slot: u32, token: u32, weight: f32, place: u32 }
@group(0) @binding(0) var<storage, read> scores: array<f32>;
@group(0) @binding(1) var<storage, read> bias: array<f32>;
@group(0) @binding(2) var<storage, read_write> jobs: array<Job>;

fn sigmoid(x: f32) -> f32 { return 1.0 / (1.0 + exp(-x)); }

@compute @workgroup_size(32)
fn main(@builtin(workgroup_id) group: vec3<u32>, @builtin(subgroup_invocation_id) lane: u32) {
    let at = group.y * COUNT;
    var chosen: array<u32, 8>;
    var sum = 0.0;
    for (var rank = 0u; rank < RANKS; rank++) {
        // Each lane finds the best of every 32nd expert, then the lanes agree on one.
        var best = -1e30;
        var pick = COUNT;
        for (var e = lane; e < COUNT; e += 32u) {
            let value = sigmoid(scores[at + e]) + bias[e];
            var free = value > best;
            for (var r = 0u; r < rank; r++) { free = free && chosen[r] != e; }
            if free { best = value; pick = e; }
        }
        let first = subgroupMin(select(COUNT, pick, best == subgroupMax(best)));
        // Scores that are not numbers pick nobody. The weights below carry them on.
        chosen[rank] = min(first, COUNT - 1u);
        sum += sigmoid(scores[at + chosen[rank]]);
    }
    if lane < RANKS {
        let place = group.y * RANKS + lane;
        let weight = sigmoid(scores[at + chosen[lane]]) / max(sum, 6.1035156e-5) * SCALE;
        jobs[place] = Job(chosen[lane], group.y, weight, place);
    }
}
