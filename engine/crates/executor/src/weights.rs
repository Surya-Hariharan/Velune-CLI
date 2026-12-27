//! Reads tensors from the model file into memory.

use artifacts::{Blob, Tensor};
use contracts::{Context, EngineError, Result};
use kernels::{Matrix, decoder};

/// A matrix, still packed as it is in the file.
pub fn load_matrix(blob: &Blob, tensor: &Tensor) -> Result<Matrix> {
    matrix(tensor, read(blob, tensor)?)
}

/// The same from bytes that are already in memory.
pub fn matrix(tensor: &Tensor, packed: Vec<u8>) -> Result<Matrix> {
    let &[columns, rows] = tensor.dims.as_slice() else {
        return Err(EngineError::unsupported("this is not a matrix")).at(&tensor.name);
    };
    Matrix::new(tensor.encoding, columns as usize, rows as usize, packed).at(&tensor.name)
}

/// A small tensor as ordinary numbers.
pub fn load_values(blob: &Blob, tensor: &Tensor) -> Result<Vec<f32>> {
    let decode = decoder(tensor.encoding).at(&tensor.name)?;
    let mut values = vec![0.0; tensor.dims.iter().product::<u64>() as usize];
    decode(&read(blob, tensor)?, &mut values);
    Ok(values)
}

fn read(blob: &Blob, tensor: &Tensor) -> Result<Vec<u8>> {
    let mut bytes = vec![0; tensor.bytes as usize];
    blob.read_exact_at(&mut bytes, tensor.offset)
        .at(&tensor.name)?;
    Ok(bytes)
}
