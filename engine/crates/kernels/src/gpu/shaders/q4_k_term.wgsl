fn term_NAME(at: u32, lane: u32, p: Part) -> f32 {
    let bytes = vec2<u32>(0u, 8u) + ((lane >> 3u) & 1u) * 16u;
    let unit = unpack2x16float(weights_NAME[at]);
    let s = vec2<u32>(weights_NAME[at + 1u]) >> bytes;
    let m = vec2<u32>(weights_NAME[at + 2u]) >> bytes;
    var scale = s & vec2<u32>(63u);
    var least = m & vec2<u32>(63u);
    if lane >= 16u {
        let low = vec2<u32>(weights_NAME[at + 3u]) >> bytes;
        scale = (low & vec2<u32>(15u)) | ((s >> vec2<u32>(2u)) & vec2<u32>(48u));
        least = ((low >> vec2<u32>(4u)) & vec2<u32>(15u)) | ((m >> vec2<u32>(2u)) & vec2<u32>(48u));
    }
    let bits = weights_NAME[at + 4u + lane];
    let products = vec2<f32>(
        dot(vec4<f32>(unpack4xU8(bits & 0x0f0f0f0fu)), p.x0),
        dot(vec4<f32>(unpack4xU8((bits >> 4u) & 0x0f0f0f0fu)), p.x1));
    return unit.x * dot(vec2<f32>(scale), products) - unit.y * dot(vec2<f32>(least), p.sum);
}
