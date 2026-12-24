//! The shader steps of each layer. Compare with `attention.rs`, `short_conv.rs`,
//! `feed_forward.rs` and `routed.rs`, which do the same on the processor.

use std::cell::{RefCell, RefMut};

use artifacts::Blob;
use contracts::{Context, EngineError, Result};
use families::{AttentionSpec, DenseSpec, FeedForward, Mixer, ModelSpec, RoutedSpec};
use kernels::Rotation;
use kernels::gpu::resident::{Buffer, Compute, Job, Step};

use super::Sizes;
use super::load::{Placement, Tables};
use super::slots::{Slots, Steps, tensors};
use crate::weights::load_values;

/// A step and how often it runs for each token.
pub type Repeated = (Step, u32);

pub struct Layer {
    /// One list for each turn. They differ only in the state a short convolution reads.
    pub mixer: [Vec<Repeated>; 2],
    /// For a layer with slots only the steps before the choice of the experts.
    pub feed_forward: Vec<Repeated>,
    slots: Option<RefCell<Slots>>,
    /// Experts the device chooses itself for each token.
    pub experts_per_token: u64,
    /// The state a short convolution reads in the first turn. A new text starts with zeros.
    pub state: Option<Buffer>,
}

impl Layer {
    pub fn slots(&self) -> Option<RefMut<'_, Slots>> {
        self.slots.as_ref().map(RefCell::borrow_mut)
    }
}

/// What every layer uses.
struct Builder<'a> {
    gpu: &'a Compute,
    blob: &'a Blob,
    tables: &'a Tables,
    width: usize,
    epsilon: f32,
    context: usize,
    now: &'a Buffer,
    x: &'a Buffer,
    normed: Buffer,
    mixed: Buffer,
    joined: Buffer,
    queries: Buffer,
    keys: Buffer,
    values: Buffer,
    hidden: Buffer,
    routes: Buffer,
    jobs: Buffer,
    /// One job per token, for layers with a single feed-forward network.
    dense_jobs: Buffer,
    /// Results of single experts, only for layers with slots.
    parts: Option<Buffer>,
}

pub fn build(
    gpu: &Compute,
    blob: &Blob,
    spec: &ModelSpec,
    tables: &Tables,
    placement: &Placement,
    sizes: &Sizes,
    [now, x, scores]: [&Buffer; 3],
) -> Result<(Vec<Layer>, [Step; 2])> {
    let builder = Builder {
        gpu,
        blob,
        tables,
        width: spec.width,
        epsilon: spec.norm_epsilon,
        context: sizes.context,
        now,
        x,
        normed: gpu.numbers(sizes.x)?,
        mixed: gpu.numbers(sizes.mixed)?,
        joined: gpu.numbers(sizes.joined)?,
        queries: gpu.numbers(sizes.queries)?,
        keys: gpu.numbers(sizes.shared)?,
        values: gpu.numbers(sizes.shared)?,
        hidden: gpu.numbers(sizes.hidden)?,
        routes: gpu.numbers(sizes.routes)?,
        jobs: gpu.numbers(sizes.jobs)?,
        dense_jobs: gpu.numbers(sizes.jobs)?,
        parts: if placement.complete {
            None
        } else {
            Some(gpu.numbers(sizes.parts)?)
        },
    };
    let jobs = (0..(sizes.x / spec.width) as u32).flat_map(|token| {
        Job {
            slot: 0,
            token,
            weight: 1.0,
            place: token,
        }
        .words()
    });
    gpu.write(&builder.dense_jobs, &jobs.collect::<Vec<u32>>());

    // Layers with the same rotation share its table.
    let mut turns: Option<((usize, u32), Buffer)> = None;
    let mut layers = Vec::new();
    for (index, layer) in spec.layers.iter().enumerate() {
        let mut build = || -> Result<Layer> {
            let norm = builder.norm(&layer.mixer_norm)?;
            let (mixer, state) = match &layer.mixer {
                Mixer::Attention(attention) => {
                    let key = (attention.head_width, attention.rotation_base.to_bits());
                    if turns.as_ref().is_none_or(|(known, _)| *known != key) {
                        let table = Rotation::new(attention.head_width, attention.rotation_base)
                            .table(sizes.context);
                        turns = Some((key, gpu.values(&table)?));
                    }
                    let (_, turns) = turns.as_ref().expect("made above");
                    let steps = builder.attention(attention, turns)?;
                    ([steps.clone(), steps], None)
                }
                Mixer::ShortConv(conv) => builder.short_conv(conv)?,
            };
            let mixer = mixer.map(|steps| [vec![norm.clone()], steps].concat());
            let mut feed_forward = vec![builder.norm(&layer.feed_forward_norm)?];
            let mut slots = None;
            feed_forward.extend(match (&layer.feed_forward, &builder.parts) {
                (FeedForward::Dense(dense), _) => builder.dense(dense)?,
                (FeedForward::Routed(routed), None) => builder.routed(routed)?,
                (FeedForward::Routed(routed), Some(parts)) => {
                    let count = placement.slots[index];
                    slots = Some(RefCell::new(builder.slots(routed, count, parts)?));
                    vec![builder.router(routed)?]
                }
            });
            Ok(Layer {
                mixer,
                feed_forward,
                experts_per_token: match (&layer.feed_forward, &slots) {
                    (FeedForward::Routed(routed), None) => routed.used as u64,
                    _ => 0,
                },
                slots,
                state,
            })
        };
        layers.push(build().at(format_args!("layer {index}"))?);
    }

    let norm = gpu.values(&load_values(blob, &spec.output_norm)?)?;
    let output = tables.get(spec.output.as_ref().unwrap_or(&spec.embedding))?;
    let end = [
        gpu.norm(
            [x, &norm, &builder.normed],
            now,
            spec.width,
            spec.norm_epsilon,
            true,
        )?,
        gpu.plain("vocabulary", output, &builder.normed, scores, false)?,
    ];
    Ok((layers, end))
}

impl Builder<'_> {
    fn norm(&self, weight: &artifacts::Tensor) -> Result<Repeated> {
        let weight = self.gpu.values(&load_values(self.blob, weight)?)?;
        let buffers = [self.x, &weight, &self.normed];
        let step = self
            .gpu
            .norm(buffers, self.now, self.width, self.epsilon, false)?;
        Ok((step, 1))
    }

    fn attention(&self, spec: &AttentionSpec, turns: &Buffer) -> Result<Vec<Repeated>> {
        let (gpu, now) = (self.gpu, self.now);
        let Some((query_norm, key_norm)) = &spec.head_norms else {
            return Err(EngineError::unsupported("attention without head norms"));
        };
        let query_norm = gpu.values(&load_values(self.blob, query_norm)?)?;
        let key_norm = gpu.values(&load_values(self.blob, key_norm)?)?;
        let (heads, shared, width) = (spec.heads, spec.key_value_heads, spec.head_width);
        let past_keys = gpu.numbers(self.context * shared * width)?;
        let past_values = gpu.numbers(self.context * shared * width)?;
        let product =
            |label, tensor, y| gpu.plain(label, self.tables.get(tensor)?, &self.normed, y, false);
        let steps = [
            product("query", &spec.query, &self.mixed)?,
            product("key", &spec.key, &self.keys)?,
            product("value", &spec.value, &self.values)?,
            gpu.heads(
                [&self.mixed, &query_norm, turns, &self.queries],
                now,
                [heads, width],
                self.epsilon,
                false,
            )?,
            gpu.heads(
                [&self.keys, &key_norm, turns, &past_keys],
                now,
                [shared, width],
                self.epsilon,
                true,
            )?,
            gpu.store([&self.values, &past_values], now, shared * width)?,
            gpu.attend(
                [&self.queries, &past_keys, &past_values, &self.joined],
                now,
                [heads, shared, width],
            )?,
            gpu.plain(
                "mixer out",
                self.tables.get(&spec.output)?,
                &self.joined,
                self.x,
                true,
            )?,
        ];
        Ok(steps.map(|step| (step, 1)).to_vec())
    }

    #[allow(clippy::type_complexity)] // Both turns, and the state to clear.
    fn short_conv(
        &self,
        spec: &families::ShortConvSpec,
    ) -> Result<([Vec<Repeated>; 2], Option<Buffer>)> {
        let gpu = self.gpu;
        let kernel = gpu.values(&load_values(self.blob, &spec.kernel)?)?;
        let size = (spec.length - 1) * self.width;
        let states = [gpu.numbers(size.max(1))?, gpu.numbers(size.max(1))?];
        let input = self.tables.get(&spec.input)?;
        let input = gpu.plain("mixer in", input, &self.normed, &self.mixed, false)?;
        let output = self.tables.get(&spec.output)?;
        let output = gpu.plain("mixer out", output, &self.joined, self.x, true)?;
        let conv = |turn: usize| {
            gpu.conv(
                [
                    &self.mixed,
                    &kernel,
                    &states[turn],
                    &states[1 - turn],
                    &self.joined,
                ],
                self.now,
                [self.width, spec.length],
            )
        };
        let steps = |conv| vec![(input.clone(), 1), (conv, 1), (output.clone(), 1)];
        let turns = [steps(conv(0)?), steps(conv(1)?)];
        let [first, _] = states;
        Ok((turns, Some(first)))
    }

    fn dense(&self, spec: &DenseSpec) -> Result<Vec<Repeated>> {
        let pair = [self.tables.get(&spec.gate)?, self.tables.get(&spec.up)?];
        let gated = self.gpu.gated(
            "dense in",
            pair,
            &self.normed,
            &self.hidden,
            &self.dense_jobs,
        )?;
        let down = self.tables.get(&spec.down)?;
        let down = self
            .gpu
            .plain("dense out", down, &self.hidden, self.x, true)?;
        Ok(vec![(gated, 1), (down, 1)])
    }

    fn routed(&self, spec: &RoutedSpec) -> Result<Vec<Repeated>> {
        let gpu = self.gpu;
        let Some(bias) = &spec.selection_bias else {
            return Err(EngineError::unsupported("a router without a bias"));
        };
        let bias = gpu.values(&load_values(self.blob, bias)?)?;
        let first = &spec.experts[0];
        let pair = [self.tables.get(&first.gate)?, self.tables.get(&first.up)?];
        let down = self.tables.get(&first.down)?;
        Ok(vec![
            self.router(spec)?,
            (
                gpu.route(
                    [&self.routes, &bias, &self.jobs],
                    [spec.experts.len(), spec.used],
                    spec.scale,
                )?,
                1,
            ),
            (
                gpu.gated("experts in", pair, &self.normed, &self.hidden, &self.jobs)?,
                spec.used as u32,
            ),
            (
                gpu.routed(
                    "experts out",
                    down,
                    &self.hidden,
                    self.x,
                    &self.jobs,
                    spec.used,
                )?,
                1,
            ),
        ])
    }

    fn router(&self, spec: &RoutedSpec) -> Result<Repeated> {
        let router = self.tables.get(&spec.router)?;
        let step = self
            .gpu
            .plain("router", router, &self.normed, &self.routes, false)?;
        Ok((step, 1))
    }

    fn slots(&self, spec: &RoutedSpec, count: usize, parts: &Buffer) -> Result<Slots> {
        let gpu = self.gpu;
        let Some(bias) = &spec.selection_bias else {
            return Err(EngineError::unsupported("a router without a bias"));
        };
        let [gate, up, down] = tensors(&spec.experts[0]).map(|tensor| self.tables.get(tensor));
        let tables = [gate?.clone(), up?.clone(), down?.clone()];
        let [gate, up, down] = &tables;
        let (jobs, hidden) = (&self.jobs, &self.hidden);
        let steps = Steps {
            routes: self.routes.clone(),
            jobs: jobs.clone(),
            gated: gpu.gated("experts in", [gate, up], &self.normed, hidden, jobs)?,
            routed: gpu.routed("experts out", down, hidden, self.x, jobs, spec.used)?,
            single: gpu.single("expert out", down, hidden, parts, jobs)?,
            combine: gpu.combine([parts, self.x], [self.width, spec.used])?,
        };
        Ok(Slots {
            used: spec.used,
            scale: spec.scale,
            bias: load_values(self.blob, bias)?,
            holds: vec![None; count],
            scores: vec![0.0; spec.experts.len()],
            experts: spec.experts.clone(),
            tables,
            steps,
        })
    }
}
