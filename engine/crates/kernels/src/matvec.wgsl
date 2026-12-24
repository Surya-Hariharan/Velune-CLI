// One group owns one output row for one input. Match the CPU's eight sums.
@group(0) @binding(0) var<storage, read> packed: array<u32>;
@group(0) @binding(1) var<storage, read> x: array<f32>;
@group(0) @binding(2) var<storage, read_write> y: array<f32>;
@group(0) @binding(3) var<uniform> shape: vec4<u32>;
var<workgroup> partial: array<f32,8>;

@group(0) @binding(4) var<storage, read> up_weights: array<u32>;
var<workgroup> up_partial: array<f32,8>;

fn word_at(second:bool, index:u32) -> u32 {
    if second { return up_weights[index]; }
    return packed[index];
}

fn byte_at(second:bool, i:u32) -> u32 {
    return (word_at(second, i/4u) >> ((i%4u)*8u)) & 255u;
}

fn weight(second:bool, mode:u32, i:u32) -> f32 {
    if mode == 0u { return bitcast<f32>(word_at(second, i)); }
    if mode == 1u { return unpack2x16float(word_at(second, i/2u))[i%2u]; }
    let j = i%256u;
    if mode == 12u {
        let base = (i/256u)*144u;
        let scale = unpack2x16float(word_at(second, base/4u));
        let g = j/32u;
        let s = byte_at(second, base+4u+g%4u);
        let m = byte_at(second, base+8u+g%4u);
        let both = byte_at(second, base+12u+g%4u);
        let a = select(s & 63u,(both & 15u) | ((s>>6u)<<4u),g>=4u);
        let b = select(m & 63u,(both>>4u) | ((m>>6u)<<4u),g>=4u);
        let v = (byte_at(second, base+16u+(g/2u)*32u+j%32u) >> ((g%2u)*4u)) & 15u;
        return scale.x*f32(a)*f32(v) - scale.y*f32(b);
    }
    let base = (i/256u)*210u;
    let pos = base+208u;
    let scale = unpack2x16float(word_at(second, pos/4u))[(pos/2u)%2u];
    let factor = i32(byte_at(second, base+192u+j/16u)<<24u)>>24u;
    let h = j/128u;
    let q = (j/32u)%4u;
    let low = (byte_at(second, base+64u*h+j%64u)>>((q/2u)*4u)) & 15u;
    let high = (byte_at(second, base+128u+32u*h+j%32u)>>(q*2u)) & 3u;
    return scale*f32(factor)*f32(i32(low | (high<<4u))-32);
}

// Paired projections reuse each activation and reduce both in the original lane order.
@compute @workgroup_size(8)
fn main(@builtin(workgroup_id) group:vec3<u32>, @builtin(local_invocation_index) lane:u32) {
    var sum = 0.0;
    var up_sum = 0.0;
    for (var i = lane; i < shape.x; i += 8u) {
        let input_value = x[group.y*shape.x+i];
        let element = group.x*shape.x+i;
        sum += input_value * weight(false, shape.z, element);
        if shape.w != 0u {
            up_sum += input_value * weight(true, shape.w-1u, element);
        }
    }
    partial[lane]=sum;
    up_partial[lane]=up_sum;
    workgroupBarrier();
    if lane==0u {
        var value=0.0;
        var up_value=0.0;
        for(var i=0u; i<8u; i++) {
            value+=partial[i];
            up_value+=up_partial[i];
        }
        if shape.w != 0u {
            value = value * (1.0 / (1.0 + exp(-value))) * up_value;
        }
        y[group.y*shape.y+group.x]=value;
    }
}

// Four independent input rows share each unpacked weight. Preserve the
// single-row kernel's eight partial sums and lane reduction order per row.
var<workgroup> prompt_gate: array<vec4<f32>,8>;
var<workgroup> prompt_up: array<vec4<f32>,8>;

@compute @workgroup_size(8)
fn prompt(@builtin(workgroup_id) group:vec3<u32>,
          @builtin(num_workgroups) groups:vec3<u32>,
          @builtin(local_invocation_index) lane:u32) {
    let up_mode = shape.w & 65535u;
    let tail = shape.w >> 16u;
    let live = select(4u, tail, tail != 0u && group.y+1u == groups.y);
    let start = group.y*4u;
    var gate = vec4<f32>(0.0);
    var up = vec4<f32>(0.0);
    for (var i = lane; i < shape.x; i += 8u) {
        let offset = start*shape.x+i;
        var inputs = vec4<f32>(x[offset], 0.0, 0.0, 0.0);
        if live > 1u { inputs.y = x[offset+shape.x]; }
        if live > 2u { inputs.z = x[offset+2u*shape.x]; }
        if live > 3u { inputs.w = x[offset+3u*shape.x]; }
        let element = group.x*shape.x+i;
        gate += inputs * weight(false, shape.z, element);
        if up_mode != 0u {
            up += inputs * weight(true, up_mode-1u, element);
        }
    }
    prompt_gate[lane] = gate;
    prompt_up[lane] = up;
    workgroupBarrier();
    if lane == 0u {
        var a = vec4<f32>(0.0);
        var b = vec4<f32>(0.0);
        for (var i=0u; i<8u; i++) {
            a += prompt_gate[i];
            b += prompt_up[i];
        }
        if up_mode != 0u {
            a = a * (vec4<f32>(1.0) / (vec4<f32>(1.0) + exp(-a))) * b;
        }
        for (var row=0u; row<live; row++) {
            y[(start+row)*shape.y+group.x] = a[row];
        }
    }
}
