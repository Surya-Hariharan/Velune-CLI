// One expert to run for one token. `place` is where its intermediate result goes.
struct Job { slot: u32, token: u32, weight: f32, place: u32 }
@group(0) @binding(3) var<storage, read> jobs: array<Job>;
