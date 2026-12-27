// y[place] = weight * A[slot] x[job], added to what y holds if ADD is set
override ADD: bool = false;
const GROUP_ROWS = 8u;
const FIRST_MORE = 4u;

fn input(job: u32) -> u32 { return job; }

fn finish(job: u32, row: u32, one: f32, two: f32) {
    let to = jobs[job].place * ROWS + row;
    y[to] = select(0.0, y[to], ADD) + jobs[job].weight * one;
    y[to + 4u] = select(0.0, y[to + 4u], ADD) + jobs[job].weight * two;
}
