//! Attention: each token collects information from itself and all earlier tokens.

use artifacts::Blob;
use contracts::{EngineError, ErrorCode, Result};
use families::AttentionSpec;
use kernels::{Matrix, Rotation, dot, rms_norm, softmax};
use rayon::prelude::*;

use crate::sequence::LayerState;
use crate::weights::{load_matrix, load_values};

pub struct Attention {
    heads: usize,
    key_value_heads: usize,
    head_width: usize,
    rotation: Rotation,
    query: Matrix,
    key: Matrix,
    value: Matrix,
    output: Matrix,
    query_norm: Vec<f32>,
    key_norm: Vec<f32>,
}

impl Attention {
    pub fn load(blob: &Blob, spec: &AttentionSpec) -> Result<Self> {
        Ok(Self {
            heads: spec.heads,
            key_value_heads: spec.key_value_heads,
            head_width: spec.head_width,
            rotation: Rotation::new(spec.head_width, spec.rotation_base),
            query: load_matrix(blob, &spec.query)?,
            key: load_matrix(blob, &spec.key)?,
            value: load_matrix(blob, &spec.value)?,
            output: load_matrix(blob, &spec.output)?,
            query_norm: match &spec.head_norms {
                Some((q, _)) => load_values(blob, q)?,
                None => Vec::new(),
            },
            key_norm: match &spec.head_norms {
                Some((_, k)) => load_values(blob, k)?,
                None => Vec::new(),
            },
        })
    }

    /// Reserves memory for the keys and values of `capacity` tokens.
    pub fn new_state(&self, capacity: usize) -> Result<LayerState> {
        let reserve = || {
            let mut numbers = Vec::new();
            let count = capacity.checked_mul(self.key.rows())?;
            numbers.try_reserve_exact(count).ok()?;
            Some(numbers)
        };
        match (reserve(), reserve()) {
            (Some(keys), Some(values)) => Ok(LayerState::Attention { keys, values }),
            _ => Err(EngineError::new(
                ErrorCode::DoesNotFit,
                format!("no memory for the attention state of {capacity} tokens"),
            )),
        }
    }

    /// `x` holds new tokens that start at `position`. Adds their keys and values to the state.
    pub fn forward(
        &self,
        x: &[f32],
        position: usize,
        epsilon: f32,
        keys: &mut Vec<f32>,
        values: &mut Vec<f32>,
    ) -> Vec<f32> {
        let mut queries = self.query.multiply(x);
        self.place_heads(
            &mut queries,
            self.heads,
            position,
            &self.query_norm,
            epsilon,
        );
        let mut new_keys = self.key.multiply(x);
        let key_heads = self.key_value_heads;
        self.place_heads(&mut new_keys, key_heads, position, &self.key_norm, epsilon);
        keys.extend(new_keys);
        values.extend(self.value.multiply(x));

        let (keys, values) = (&*keys, &*values);
        let mut collected = vec![0.0; queries.len()];
        collected
            .par_chunks_mut(self.head_width)
            .zip(queries.par_chunks(self.head_width))
            .enumerate()
            .for_each(|(index, (output, query))| {
                let (token, head) = (index / self.heads, index % self.heads);
                // Several query heads share one key/value head.
                let shared = head / (self.heads / self.key_value_heads);
                // A token never sees the tokens after it.
                let visible = position + token + 1;
                self.collect(query, shared, visible, keys, values, output);
            });
        self.output.multiply(&collected)
    }

    /// Normalizes each head, then rotates it to mark the token's position.
    fn place_heads(
        &self,
        x: &mut [f32],
        heads: usize,
        position: usize,
        norm: &[f32],
        epsilon: f32,
    ) {
        for (index, head) in x.chunks_exact_mut(self.head_width).enumerate() {
            if norm.is_empty() {
                self.rotation.adjacent(head, position + index / heads);
            } else {
                rms_norm(head, norm, epsilon);
                self.rotation.apply(head, position + index / heads);
            }
        }
    }

    /// Adds up the values of the visible tokens, weighted by how well their key fits the query.
    fn collect(
        &self,
        query: &[f32],
        shared_head: usize,
        visible: usize,
        keys: &[f32],
        values: &[f32],
        output: &mut [f32],
    ) {
        let width = self.head_width;
        let head_of = |token: usize| {
            let start = (token * self.key_value_heads + shared_head) * width;
            start..start + width
        };
        let scale = 1.0 / (width as f32).sqrt();
        let mut weights: Vec<f32> = (0..visible)
            .map(|token| dot(query, &keys[head_of(token)]) * scale)
            .collect();
        softmax(&mut weights);
        for (token, weight) in weights.iter().enumerate() {
            for (output, value) in output.iter_mut().zip(&values[head_of(token)]) {
                *output += weight * value;
            }
        }
    }
}
