@group(0) @binding(PLACE) var<storage, read> table_NAME: array<u32>;

fn four_NAME(at: u32) -> vec4<u32> {
    return vec4<u32>(table_NAME[at], table_NAME[at + 1u], table_NAME[at + 2u], table_NAME[at + 3u]);
}

fn row_NAME(at: u32, chunk: u32) -> Row {
    let upper = chunk >> 2u;
    let high = (chunk >> 1u) & 1u;
    let half = chunk & 1u;
    let nibbles = vec4<u32>(4u * high);
    let low = vec4<u32>(0x0f0f0f0fu);
    let top = vec4<u32>(0x30303030u);
    // Two more bits for each weight, for all four groups that share a byte.
    let more = four_NAME(at + 32u + upper * 8u + half * 4u) << vec4<u32>(2u * (1u - high));
    let first = at + upper * 16u + half * 4u;
    let u = ((four_NAME(first) >> nibbles) & low) | ((more << vec4<u32>(2u * (1u - high))) & top);
    let v = ((four_NAME(first + 8u) >> nibbles) & low) | (select(more >> vec4<u32>(2u), more, high == 0u) & top);
    let scales = table_NAME[at + 48u + upper * 2u + high];
    let up = 24u - 8u * half;
    let scale = vec2<i32>(bitcast<i32>(scales << up), bitcast<i32>(scales << (up - 16u))) >> vec2<u32>(24u);
    return Row(bitcast<f32>(table_NAME[at + 52u]) * vec2<f32>(scale), u, v);
}

fn weights_NAME(row: Row, k: u32) -> mat2x4<f32> {
    return mat2x4<f32>(row.scale.x * (vec4<f32>(unpack4xU8(row.u[k])) - 32.0),
        row.scale.y * (vec4<f32>(unpack4xU8(row.v[k])) - 32.0));
}
