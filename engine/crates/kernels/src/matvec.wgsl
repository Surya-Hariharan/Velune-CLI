// One group owns one output row for one input. Match the CPU's eight sums.
@group(0) @binding(0) var<storage, read> packed: array<u32>;
@group(0) @binding(1) var<storage, read> x: array<f32>;
@group(0) @binding(2) var<storage, read_write> y: array<f32>;
@group(0) @binding(3) var<uniform> shape: vec4<u32>;
var<workgroup> partial: array<f32,8>;

fn byte_at(i:u32) -> u32 {
    return (packed[i/4u] >> ((i%4u)*8u)) & 255u;
}

fn weight(i:u32) -> f32 {
    let mode = shape.z;
    if mode == 0u { return bitcast<f32>(packed[i]); }
    if mode == 1u { return unpack2x16float(packed[i/2u])[i%2u]; }
    let j = i%256u;
    if mode == 12u {
        let base = (i/256u)*144u;
        let scale = unpack2x16float(packed[base/4u]);
        let g = j/32u;
        let s = byte_at(base+4u+g%4u);
        let m = byte_at(base+8u+g%4u);
        let both = byte_at(base+12u+g%4u);
        let a = select(s & 63u,(both & 15u) | ((s>>6u)<<4u),g>=4u);
        let b = select(m & 63u,(both>>4u) | ((m>>6u)<<4u),g>=4u);
        let v = (byte_at(base+16u+(g/2u)*32u+j%32u) >> ((g%2u)*4u)) & 15u;
        return scale.x*f32(a)*f32(v) - scale.y*f32(b);
    }
    let base = (i/256u)*210u;
    let pos = base+208u;
    let scale = unpack2x16float(packed[pos/4u])[(pos/2u)%2u];
    let factor = i32(byte_at(base+192u+j/16u)<<24u)>>24u;
    let h = j/128u;
    let q = (j/32u)%4u;
    let low = (byte_at(base+64u*h+j%64u)>>((q/2u)*4u)) & 15u;
    let high = (byte_at(base+128u+32u*h+j%32u)>>(q*2u)) & 3u;
    return scale*f32(factor)*f32(i32(low | (high<<4u))-32);
}

@compute @workgroup_size(8)
fn main(@builtin(workgroup_id) group:vec3<u32>, @builtin(local_invocation_index) lane:u32) {
    var sum = 0.0;
    for (var i = lane; i < shape.x; i += 8u) {
        sum += x[group.y*shape.x+i]*weight(group.x*shape.x+i);
    }
    partial[lane]=sum;
    workgroupBarrier();
    if lane==0u {
        var value=0.0;
        for(var i=0u; i<8u; i++) { value+=partial[i]; }
        let index = group.y*shape.y+group.x;
        // The up pass consumes the gate result at the same unique index.
        if shape.w == 1u {
            let gate = y[index];
            value = gate * (1.0 / (1.0 + exp(-gate))) * value;
        }
        y[index]=value;
    }
}
