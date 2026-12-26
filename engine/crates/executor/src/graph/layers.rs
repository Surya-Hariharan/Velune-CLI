//! The shader steps of each layer. Compare with `attention.rs`, `short_conv.rs`,
//! `feed_forward.rs` and `routed.rs`, which do the same on the processor.

use std::cell::RefCell;

use artifacts::{Blob, Tensor};
use contracts::{Context, Result};
use families::{AttentionSpec, DenseSpec, FeedForward, Mixer, ModelSpec, RoutedSpec};
use kernels::Rotation;
use kernels::gpu::resident::{Buffer, Compute, Job, Step};

use super::Sizes;
use super::load::{Placement, Tables};
use super::slots::{Slots, Steps, tensors};
use crate::weights::load_values;

/// The steps for one token, and those for several.
pub type Pair = [Vec<Step>; 2];

pub struct Layer {
    /// One for each turn. They differ only in the state a short convolution reads.
    pub mixer: [Pair; 2],
    /// The norm, then the dense network or the router.
    pub feed_forward: Pair,
    pub experts: Option<(Steps, RefCell<Slots>)>,
    /// The state a short convolution reads in each turn, then the turn and prefix checkpoints.
    pub states: Option<[Buffer; 4]>,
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
    queries: Buffer,
    keys: Buffer,
    values: Buffer,
    routes: Buffer,
    jobs: Buffer,
    /// One job per token, for matrices that every token uses.
    tokens: Buffer,
    /// See `Sizes`.
    parts: Buffer,
    hidden: Buffer,
}

pub fn build(
    (gpu, laptop): (&Compute, Option<&super::thermal::Guard>),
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
        queries: gpu.numbers(sizes.queries)?,
        keys: gpu.numbers(sizes.shared)?,
        values: gpu.numbers(sizes.shared)?,
        hidden: gpu.numbers(sizes.hidden)?,
        routes: gpu.numbers(sizes.routes)?,
        jobs: gpu.numbers(sizes.jobs)?,
        tokens: gpu.numbers(4 * sizes.tokens)?,
        parts: gpu.numbers(sizes.parts)?,
    };
    let jobs = (0..sizes.tokens as u32).flat_map(|token| {
        Job {
            slot: 0,
            token,
            weight: 1.0,
            place: token,
        }
        .words()
    });
    gpu.write(&builder.tokens, &jobs.collect::<Vec<u32>>());

    // Layers with the same rotation share its table.
    let mut turns: Option<((usize, u32), Buffer)> = None;
    let mut layers = Vec::new();
    for (index, layer) in spec.layers.iter().enumerate() {
        if let Some(guard) = laptop {
            guard.poll(gpu)?;
        }
        let mut build = || -> Result<Layer> {
            let norm = builder.norm(&layer.mixer_norm)?;
            let (mixer, states) = match &layer.mixer {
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
            let mixer = mixer.map(|steps| join([norm.clone(), steps]));
            let norm = builder.norm(&layer.feed_forward_norm)?;
            let feed_forward;
            let mut experts = None;
            match &layer.feed_forward {
                FeedForward::Dense(dense) => feed_forward = join([norm, builder.dense(dense)?]),
                FeedForward::Routed(routed) => {
                    let (x, y) = (&builder.normed, &builder.routes);
                    let router = builder.product("router", &routed.router, x, y, false)?;
                    feed_forward = join([norm, router]);
                    let count = placement.slots[index];
                    let (steps, slots) =
                        builder.experts(index, routed, count, placement.complete)?;
                    experts = Some((steps, RefCell::new(slots)));
                }
            }
            Ok(Layer {
                mixer,
                feed_forward,
                experts,
                states,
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
    /// `y = a x` for each token, added to `y` if `add` is set.
    fn product(
        &self,
        label: &'static str,
        a: &Tensor,
        x: &Buffer,
        y: &Buffer,
        add: bool,
    ) -> Result<Pair> {
        let a = self.tables.get(a)?;
        Ok([
            vec![self.gpu.plain(label, a, x, y, add)?],
            vec![self.gpu.eight(label, &[a], [x, y, &self.tokens], add)?],
        ])
    }

    fn norm(&self, weight: &Tensor) -> Result<Pair> {
        let weight = self.gpu.values(&load_values(self.blob, weight)?)?;
        let buffers = [self.x, &weight, &self.normed];
        let step = self
            .gpu
            .norm(buffers, self.now, self.width, self.epsilon, false)?;
        Ok(both(step))
    }

    fn attention(&self, spec: &AttentionSpec, turns: &Buffer) -> Result<Pair> {
        let (gpu, now) = (self.gpu, self.now);
        let load = |norm: &Tensor| gpu.values(&load_values(self.blob, norm)?);
        let norms = spec.head_norms.as_ref();
        let query_norm = norms.map(|(query, _)| load(query)).transpose()?;
        let key_norm = norms.map(|(_, key)| load(key)).transpose()?;
        let (heads, shared, width) = (spec.heads, spec.key_value_heads, spec.head_width);
        let past_keys = gpu.numbers(self.context * Compute::stored([shared, width]))?;
        let past_values = gpu.numbers(self.context * Compute::stored([shared, width]))?;
        let shape = [heads, shared, width];
        // `parts` has the raw queries first, then the new keys, then sums of the attention.
        let one = [
            &self.queries,
            &past_keys,
            &past_values,
            &self.parts,
            &self.hidden,
        ];
        let many = [&self.queries, &past_keys, &past_values, &self.hidden];
        Ok(join([
            self.product("query", &spec.query, &self.normed, &self.parts, false)?,
            self.product("key", &spec.key, &self.normed, &self.keys, false)?,
            self.product("value", &spec.value, &self.normed, &self.values, false)?,
            both(gpu.heads(
                [&self.parts, turns, &self.queries],
                query_norm.as_ref(),
                now,
                [heads, width],
                self.epsilon,
            )?),
            both(gpu.heads(
                [&self.keys, turns, &self.parts],
                key_norm.as_ref(),
                now,
                [shared, width],
                self.epsilon,
            )?),
            both(gpu.store([&self.parts, &past_keys], now, [shared, width])?),
            both(gpu.store([&self.values, &past_values], now, [shared, width])?),
            [
                gpu.attend(one, now, shape)?.into(),
                vec![gpu.attend_many(many, now, shape)?],
            ],
            self.product("mixer out", &spec.output, &self.hidden, self.x, true)?,
        ]))
    }

    fn short_conv(
        &self,
        spec: &families::ShortConvSpec,
    ) -> Result<([Pair; 2], Option<[Buffer; 4]>)> {
        let gpu = self.gpu;
        let kernel = gpu.values(&load_values(self.blob, &spec.kernel)?)?;
        let size = ((spec.length - 1) * self.width).max(1);
        let states = [
            gpu.numbers(size)?,
            gpu.numbers(size)?,
            gpu.numbers(size)?,
            gpu.numbers(size)?,
        ];
        let input = self.product("mixer in", &spec.input, &self.normed, &self.parts, false)?;
        let output = self.product("mixer out", &spec.output, &self.hidden, self.x, true)?;
        let conv = |turn: usize| {
            gpu.conv(
                [
                    &self.parts,
                    &kernel,
                    &states[turn],
                    &states[1 - turn],
                    &self.hidden,
                ],
                self.now,
                [self.width, spec.length],
            )
        };
        let steps = |conv| join([input.clone(), both(conv), output.clone()]);
        let turns = [steps(conv(0)?), steps(conv(1)?)];
        Ok((turns, Some(states)))
    }

    fn dense(&self, spec: &DenseSpec) -> Result<Pair> {
        let gpu = self.gpu;
        let [gate, up] = [self.tables.get(&spec.gate)?, self.tables.get(&spec.up)?];
        let (x, y, tokens) = (&self.normed, &self.hidden, &self.tokens);
        let gated = [
            vec![gpu.gated("dense in", [gate, up], x, y, tokens)?],
            vec![gpu.eight("dense in", &[gate, up], [x, y, tokens], false)?],
        ];
        let down = self.product("dense out", &spec.down, &self.hidden, self.x, true)?;
        Ok(join([gated, down]))
    }

    fn experts(
        &self,
        layer: usize,
        spec: &RoutedSpec,
        count: usize,
        complete: bool,
    ) -> Result<(Steps, Slots)> {
        let gpu = self.gpu;
        let bias = match &spec.selection_bias {
            Some(bias) => load_values(self.blob, bias)?,
            None => Vec::new(),
        };
        let [gate, up, down] = tensors(&spec.experts[0]).map(|tensor| self.tables.get(tensor));
        let tables = [gate?.clone(), up?.clone(), down?.clone()];
        let [gate, up, down] = &tables;
        let (routes, jobs, hidden, parts) = (&self.routes, &self.jobs, &self.hidden, &self.parts);
        let route = || {
            let buffers = [routes, &gpu.values(&bias)?, jobs];
            gpu.route(buffers, [spec.experts.len(), spec.used], spec.scale)
        };
        let steps = Steps {
            routes: routes.clone(),
            normed: self.normed.clone(),
            jobs: jobs.clone(),
            // The device knows only routers with a bias. The host chooses for the others.
            route: (complete && !bias.is_empty()).then(route).transpose()?,
            gated: gpu.gated("experts in", [gate, up], &self.normed, hidden, jobs)?,
            routed: (1..=spec.used)
                .map(|count| gpu.routed("experts out", down, hidden, self.x, jobs, count))
                .collect::<Result<_>>()?,
            parts: parts.clone(),
            add: gpu.combine([parts, self.x], [self.width, 1])?,
            gated_many: gpu.eight(
                "experts in",
                &[gate, up],
                [&self.normed, hidden, jobs],
                false,
            )?,
            routed_many: gpu.eight("experts out", &[down], [hidden, parts, jobs], false)?,
            combine: gpu.combine([parts, self.x], [self.width, spec.used])?,
        };
        let slots = Slots {
            layer,
            scale: spec.scale,
            bias,
            // The file is loaded in this order if every expert has a slot.
            holds: (0..count).map(|slot| complete.then_some(slot)).collect(),
            experts: spec.experts.clone(),
            tables,
        };
        Ok((steps, slots))
    }
}

/// A step that takes any number of tokens.
fn both(step: Step) -> Pair {
    [vec![step.clone()], vec![step]]
}

/// One after another.
fn join<const N: usize>(pairs: [Pair; N]) -> Pair {
    let mut all = Pair::default();
    for [one, several] in pairs {
        all[0].extend(one);
        all[1].extend(several);
    }
    all
}
