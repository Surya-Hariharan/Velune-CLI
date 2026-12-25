@group(0) @binding(PLACE) var<storage, read> table_NAME: array<vec4<f32>>;

fn row_NAME(at: u32, chunk: u32) -> Row {
    return Row(at + (chunk >> 1u) * 16u + (chunk & 1u) * 4u);
}

fn weights_NAME(row: Row, k: u32) -> mat2x4<f32> {
    return mat2x4<f32>(table_NAME[row.at + k], table_NAME[row.at + 8u + k]);
}
