fn term_NAME(at: u32, lane: u32, p: Part) -> f32 {
    let upper = (lane >> 3u) & 1u;
    let w = lane & 7u;
    let a = weights_NAME[at + upper * 16u + w];
    let b = weights_NAME[at + upper * 16u + 8u + w];
    let c = weights_NAME[at + 32u + upper * 8u + w];
    let packed = vec2<u32>(weights_NAME[at + 48u + upper * 2u], weights_NAME[at + 49u + upper * 2u]);
    // Two scales per word, for the lower or upper sixteen weights of each group of 32.
    let up = 24u - 8u * (w >> 2u);
    let scale = vec4<f32>(vec4<i32>(
        bitcast<i32>(packed.x << up), bitcast<i32>(packed.x << (up - 16u)),
        bitcast<i32>(packed.y << up), bitcast<i32>(packed.y << (up - 16u))) >> vec4<u32>(24u));
    let low = 0x0f0f0f0fu;
    let high = 0x30303030u;
    let products = vec4<f32>(
        dot(vec4<f32>(unpack4xU8((a & low) | ((c << 4u) & high))), p.x0),
        dot(vec4<f32>(unpack4xU8((b & low) | ((c << 2u) & high))), p.x1),
        dot(vec4<f32>(unpack4xU8(((a >> 4u) & low) | (c & high))), p.x2),
        dot(vec4<f32>(unpack4xU8(((b >> 4u) & low) | ((c >> 2u) & high))), p.x3));
    return bitcast<f32>(weights_NAME[at + 52u]) * dot(scale, products - p.sum);
}
