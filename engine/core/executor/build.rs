//! The executor Rust build identity (`VELUNE_EXECUTOR_RUST_BUILD`): the
//! sources and locked versions of the executor's dependency closure and the
//! compiler, excluding GPU shader directories whose content is folded into
//! [`velune_executor::EXECUTOR_BUILD`] at runtime via
//! `velune_kernels_bundle::identity()`.

const GPU_SHADER_DIRS: &[&str] = &[
    "core/kernels/kernels/metal",
    "core/kernels/kernels/cuda",
    "core/kernels/kernels/vulkan",
];

fn main() {
    println!(
        "cargo:rustc-env=VELUNE_EXECUTOR_RUST_BUILD={}",
        velune_source_identity::of_closure_excluding_paths(env!("CARGO_PKG_NAME"), GPU_SHADER_DIRS)
    );
}
