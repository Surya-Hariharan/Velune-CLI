//! The registered model families (integration spec §4.3), listed once.
//!
//! The engine's recognition (`velune_core::families`) runs over this
//! list, and so do the executor's catalog assessment and the catalog
//! definitions' pins. It lives below both the engine and the executor
//! because the engine depends on the executor. A new family is registered
//! here and nowhere else.

use velune_family_contracts::ModelFamily;
use velune_family_deepseek41::DeepSeek41Family;
use velune_family_ergo::ErgoFamily;
use velune_family_gemma4::Gemma4Family;
use velune_family_glm5next::Glm5NextFamily;
use velune_family_inkling2::Inkling2Family;
use velune_family_lfm2::Lfm2Family;
use velune_family_llama::LlamaFamily;
use velune_family_muse_glimmer::MuseGlimmerFamily;
use velune_family_nemochonk::NemochonkFamily;
use velune_family_nemotron_h::NemotronHFamily;
use velune_family_qwen35::Qwen35Family;
use velune_family_qwen4exp::Qwen4ExpFamily;

pub use velune_family_nemochonk::FAMILY_ID as NEMOCHONK_ARCHITECTURE;
pub use velune_family_nemochonk::MISTRAL5_ARCH as MISTRAL5_ARCHITECTURE;

/// Every target family. Each architecture is claimed by exactly one of them
/// (`velune_core::families::recognize` refuses any other outcome).
pub static FAMILIES: &[&dyn ModelFamily] = &[
    &Qwen35Family,
    &Qwen4ExpFamily,
    &LlamaFamily,
    &NemotronHFamily,
    &Lfm2Family,
    &Gemma4Family,
    &MuseGlimmerFamily,
    &DeepSeek41Family,
    &Glm5NextFamily,
    &Inkling2Family,
    &ErgoFamily,
    &NemochonkFamily,
];
