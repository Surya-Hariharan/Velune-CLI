// y[job] = silu(A[slot] x[token]) * (B[slot] x[token])
const GROUP_ROWS = 4u;
const FIRST_MORE = 0u;

fn input(job: u32) -> u32 { return jobs[job].token; }

fn finish(job: u32, row: u32, gate: f32, up: f32) {
    y[job * ROWS + row] = gate / (1.0 + exp(-gate)) * up;
}
