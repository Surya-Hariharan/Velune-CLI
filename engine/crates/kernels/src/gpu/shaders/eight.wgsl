// Packed matrix products for eight tokens at once, used when a step has more than one.
//
// Memory limits how fast weights arrive, so eight tokens share every read. One workgroup is one
// 32-lane subgroup and owns four rows of two matrices, or eight of one. In each row a lane takes 32
// neighbouring weights with one block header and multiplies them with the numbers of all tokens.
// Then the lanes exchange halves of their sums until each lane has the total of one token and row.
//
// `resident.rs` adds the format of the weights before this file and one entry point after it.
override BLOCKS: u32;
override ROWS: u32;
// Eight jobs in a row use the same slot.
struct Job { slot: u32, token: u32, weight: f32, place: u32 }
@group(0) @binding(1) var<storage, read> x: array<vec4<f32>>;
@group(0) @binding(2) var<storage, read_write> y: array<f32>;
@group(0) @binding(3) var<storage, read> jobs: array<Job>;

// Four neighbouring numbers of each token.
struct Eight { a: mat4x4<f32>, b: mat4x4<f32> }

fn numbers(a: vec4<u32>, b: vec4<u32>) -> Eight {
    return Eight(mat4x4<f32>(x[a.x], x[a.y], x[a.z], x[a.w]),
        mat4x4<f32>(x[b.x], x[b.y], x[b.z], x[b.w]));
}

fn times(w: mat2x4<f32>, u: Eight, v: Eight) -> mat2x4<f32> {
    return mat2x4<f32>(w[0] * u.a + w[1] * v.a, w[0] * u.b + w[1] * v.b);
}

// Keeps a or b, depending on the lane's bit, and adds what the lane with the other bit has of it.
fn keep(a: vec4<f32>, b: vec4<f32>, lane: u32, bit: u32) -> vec4<f32> {
    let second = (lane & bit) != 0u;
    return select(a, b, second) + subgroupShuffleXor(select(b, a, second), bit);
}

// The sum over all lanes for row lane / 8 and token lane % 8.
fn total(r0: mat2x4<f32>, r1: mat2x4<f32>, r2: mat2x4<f32>, r3: mat2x4<f32>, lane: u32) -> f32 {
    let even = mat2x4<f32>(keep(r0[0], r2[0], lane, 16u), keep(r0[1], r2[1], lane, 16u));
    let odd = mat2x4<f32>(keep(r1[0], r3[0], lane, 16u), keep(r1[1], r3[1], lane, 16u));
    let row = mat2x4<f32>(keep(even[0], odd[0], lane, 8u), keep(even[1], odd[1], lane, 8u));
    let four = keep(row[0], row[1], lane, 4u);
    let two = keep(four, four.zwxy, lane, 2u);
    return keep(two, two.yxwz, lane, 1u).x;
}
