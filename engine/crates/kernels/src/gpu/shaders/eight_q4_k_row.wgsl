@group(0) @binding(PLACE) var<storage, read> table_NAME: array<vec4<u32>>;

fn row_NAME(at: u32, chunk: u32) -> Row {
    let head = table_NAME[at];
    let bytes = vec2<u32>(0u, 8u) + ((chunk >> 1u) & 1u) * 16u;
    let unit = unpack2x16float(head.x);
    let s = vec2<u32>(head.y) >> bytes;
    let m = vec2<u32>(head.z) >> bytes;
    let low = vec2<u32>(head.w) >> bytes;
    // The last four groups have their scales in two pieces.
    let late = chunk >= 4u;
    let scale = select(s & vec2<u32>(63u),
        (low & vec2<u32>(15u)) | ((s >> vec2<u32>(2u)) & vec2<u32>(48u)), late);
    let least = select(m & vec2<u32>(63u),
        ((low >> vec2<u32>(4u)) & vec2<u32>(15u)) | ((m >> vec2<u32>(2u)) & vec2<u32>(48u)), late);
    return Row(unit.x * vec2<f32>(scale), unit.y * vec2<f32>(least), table_NAME[at + 1u + chunk]);
}

fn weights_NAME(row: Row, k: u32) -> mat2x4<f32> {
    let bits = row.bits[k];
    return mat2x4<f32>(row.scale.x * vec4<f32>(unpack4xU8(bits & 0x0f0f0f0fu)) - row.least.x,
        row.scale.y * vec4<f32>(unpack4xU8((bits >> 4u) & 0x0f0f0f0fu)) - row.least.y);
}
