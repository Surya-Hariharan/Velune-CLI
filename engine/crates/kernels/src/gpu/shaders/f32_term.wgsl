fn term_NAME(at: u32, lane: u32, p: Part) -> f32 {
    let i = at + lane * 4u;
    return dot(bitcast<vec4<f32>>(vec4<u32>(
        weights_NAME[i], weights_NAME[i + 1u], weights_NAME[i + 2u], weights_NAME[i + 3u])), p.x0);
}
