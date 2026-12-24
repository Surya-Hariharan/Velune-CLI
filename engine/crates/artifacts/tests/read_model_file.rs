//! Valid files read back exactly. Damaged files are refused with a reason, and never panic.

use artifacts::{Encoding, ModelFile, Value};
use contracts::{EngineError, ErrorCode};
use fixtures::{GgufWriter, Meta, save_bytes};

fn small_model() -> GgufWriter {
    let mut writer = GgufWriter::default();
    writer
        // The architecture comes last on purpose: some real files are ordered that way.
        .meta("test.block_count", Meta::U32(2))
        .meta("test.heads", Meta::U32List(vec![0, 8]))
        .meta("test.epsilon", Meta::F32(1e-5))
        .meta("general.architecture", Meta::Text("test"))
        .f32_tensor("first", &[3], &[1.0, 2.0, 3.0])
        .f32_tensor("second", &[2, 2], &[4.0, 5.0, 6.0, 7.0]);
    writer
}

fn open_error(bytes: &[u8]) -> EngineError {
    let file = save_bytes(bytes);
    ModelFile::open(&file).expect_err("the file should be refused")
}

fn assert_refused(bytes: &[u8], code: ErrorCode, reason: &str) {
    let error = open_error(bytes);
    assert_eq!(error.code, code, "{error}");
    assert!(error.message.contains(reason), "{error}");
}

#[test]
fn a_valid_file_reads_back() {
    let file = small_model().save();
    let model = ModelFile::open(&file).unwrap();

    assert_eq!(model.metadata.text("general.architecture").unwrap(), "test");
    assert_eq!(model.metadata.u64("test.block_count").unwrap(), 2);
    assert_eq!(model.metadata.f32("test.epsilon").unwrap(), 1e-5);
    assert_eq!(
        model.metadata.u64_per_layer("test.heads", 2).unwrap(),
        [0, 8]
    );
    assert_eq!(
        model.metadata.u64_per_layer("test.block_count", 3).unwrap(),
        [2, 2, 2]
    );
    assert!(model.metadata.u64_per_layer("test.heads", 3).is_err());
    assert_eq!(model.metadata.get("absent"), None);
    assert!(matches!(
        model.metadata.get("test.heads"),
        Some(Value::List(_))
    ));

    let second = model.find("second").unwrap();
    assert_eq!(second.dims, [2, 2]);
    assert_eq!(second.encoding, Encoding::F32);
    assert_eq!((second.bytes, second.row_bytes), (16, 8));
    let mut bytes = [0; 4];
    model
        .blob
        .read_exact_at(&mut bytes, second.offset + second.row_bytes)
        .unwrap();
    assert_eq!(f32::from_le_bytes(bytes), 6.0);
}

#[test]
fn every_shortened_file_is_refused() {
    let bytes = small_model().bytes();
    for len in 0..bytes.len() {
        let error = open_error(&bytes[..len]);
        assert_eq!(
            error.code,
            ErrorCode::InvalidArtifact,
            "cut at {len}: {error}"
        );
    }
}

/// Replaces each byte in turn. The result may be a valid file, but it must never panic.
fn replace_every_byte_with(value: u8) {
    let valid = small_model().bytes();
    let file = save_bytes(&valid);
    for index in 0..valid.len() {
        let mut bytes = valid.clone();
        bytes[index] = value;
        std::fs::write(&file, &bytes).unwrap();
        if let Err(error) = ModelFile::open(&file) {
            assert_ne!(error.code, ErrorCode::Io, "byte {index}: {error}");
        }
    }
}

#[test]
fn bytes_replaced_with_00_never_panic() {
    replace_every_byte_with(0x00);
}

#[test]
fn bytes_replaced_with_7f_never_panic() {
    replace_every_byte_with(0x7f);
}

#[test]
fn bytes_replaced_with_ff_never_panic() {
    replace_every_byte_with(0xff);
}

#[test]
fn wrong_files_are_refused() {
    assert_refused(
        b"PK\x03\x04 not a model",
        ErrorCode::InvalidArtifact,
        "not a GGUF file",
    );

    let mut old = small_model();
    old.version = 2;
    assert_refused(&old.bytes(), ErrorCode::Unsupported, "version 2");

    let mut split = small_model();
    split.meta("split.count", Meta::U32(3));
    assert_refused(&split.bytes(), ErrorCode::Unsupported, "several files");

    let mut huge = small_model();
    huge.claimed_tensors = Some(u64::MAX);
    assert_refused(&huge.bytes(), ErrorCode::InvalidArtifact, "claims");

    let empty = GgufWriter::default();
    assert_refused(&empty.bytes(), ErrorCode::InvalidArtifact, "no tensors");
}

#[test]
fn repeated_names_are_refused() {
    let mut metadata = small_model();
    metadata.meta("test.block_count", Meta::U32(3));
    assert_refused(
        &metadata.bytes(),
        ErrorCode::InvalidArtifact,
        "test.block_count appears twice",
    );

    let mut tensor = small_model();
    tensor.f32_tensor("first", &[1], &[0.0]);
    assert_refused(
        &tensor.bytes(),
        ErrorCode::InvalidArtifact,
        "first appears twice",
    );
}

#[test]
fn wrong_tensor_entries_are_refused() {
    let cases: &[(&[u64], u32, u64, ErrorCode, &str)] = &[
        (&[2], 0, 0, ErrorCode::InvalidArtifact, "inside"),
        (&[2], 0, 33, ErrorCode::InvalidArtifact, "multiple of 32"),
        (
            &[2],
            0,
            1 << 20,
            ErrorCode::InvalidArtifact,
            "after the end",
        ),
        (
            &[2],
            0,
            u64::MAX - 31,
            ErrorCode::InvalidArtifact,
            "overflows",
        ),
        (&[0], 0, 64, ErrorCode::InvalidArtifact, "is empty"),
        (&[], 0, 64, ErrorCode::InvalidArtifact, "0 dimensions"),
        (&[1; 5], 0, 64, ErrorCode::InvalidArtifact, "5 dimensions"),
        (
            &[1 << 40, 1 << 40],
            0,
            64,
            ErrorCode::InvalidArtifact,
            "overflows",
        ),
        (
            &[100],
            12,
            64,
            ErrorCode::InvalidArtifact,
            "whole Q4_K blocks",
        ),
        (&[2], 999, 64, ErrorCode::Unsupported, "encoding 999"),
    ];
    for (dims, encoding, offset, code, reason) in cases {
        let mut writer = small_model();
        writer.tensor_at("wrong", dims, *encoding, *offset);
        assert_refused(&writer.bytes(), *code, reason);
    }
}

#[test]
fn errors_name_the_file() {
    let file = save_bytes(b"nothing useful");
    let error = ModelFile::open(&file).unwrap_err();
    let name = file.file_name().unwrap().to_str().unwrap();
    assert!(error.message.contains(name), "{error}");
}

#[cfg(windows)]
#[test]
fn a_file_that_is_being_written_is_refused() {
    let file = small_model().save();
    let writer = std::fs::OpenOptions::new().write(true).open(&file).unwrap();
    assert_eq!(ModelFile::open(&file).unwrap_err().code, ErrorCode::Io);
    drop(writer);
    let _model = ModelFile::open(&file).unwrap();
    assert!(std::fs::OpenOptions::new().write(true).open(&file).is_err());
}

#[test]
fn a_slice_is_one_part_of_the_last_dimension() {
    let values: Vec<f32> = (0..12).map(|n| n as f32).collect();
    let mut writer = small_model();
    writer.f32_tensor("experts", &[2, 2, 3], &values);
    let file = writer.save();
    let model = ModelFile::open(&file).unwrap();
    let experts = model.find("experts").unwrap();

    let last = experts.slice(2).unwrap();
    assert_eq!(last.name, "experts[2]");
    assert_eq!(last.dims, [2, 2]);
    assert_eq!((last.bytes, last.offset), (16, experts.offset + 32));
    assert!(experts.slice(3).is_err());
    assert!(model.find("first").unwrap().slice(0).is_err());
}

#[test]
fn a_file_opens_again_only_if_it_is_the_same() {
    let path = small_model().save();
    let model = ModelFile::open(&path).unwrap();
    let mut bytes = [0; 4];
    let first = model.find("first").unwrap();
    let again = model.blob.reopen().unwrap();
    again.read_exact_at(&mut bytes, first.offset).unwrap();
    assert_eq!(bytes, 1f32.to_le_bytes());

    let old = path.with_extension("old");
    std::fs::rename(&path, &old).unwrap();
    std::fs::write(&path, b"another file").unwrap();
    let error = model.blob.reopen().unwrap_err();
    drop((model, again));
    std::fs::remove_file(old).unwrap();
    assert!(error.message.contains("replaced"), "{error}");
}
