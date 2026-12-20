use velune_artifacts::{ArtifactIdentity, PackageIdentity};
use velune_family_common::headers;
use velune_family_contracts::{
    HeadChain, HeadComponent, HeadHistory, HistoryReads, Operator, ResidualForm,
};

fn target() -> velune_family_contracts::ModelDefinition {
    velune_family_qwen4exp::inspect_components(
        &headers::target("qwen3.8-flash-next:gguf:q6"),
        None,
        PackageIdentity {
            target: ArtifactIdentity([7; 32]),
            projector: None,
        },
    )
    .unwrap()
}

#[test]
fn shared_prediction_package_retains_raw_streams_and_owns_causal_history() {
    let mut target = target();
    let head = velune_family_qwen4exp::inspect_head(
        &headers::draft("qwen3.8-flash-next:gguf:q6"),
        &target,
    )
    .unwrap();
    assert_eq!(head.component, HeadComponent::Draft);
    assert_eq!(head.history, HeadHistory::Own);
    assert!(head.residual_conditioning());
    assert_eq!(head.conditioning_width(&target.decoder), 10240);
    assert_eq!(head.blocks[0].chain, HeadChain::Residual);
    assert_eq!(head.blocks[0].residual, target.decoder.residual);
    let Operator::Attention(attention) = &head.blocks[0].blocks[0].sublayers[0].op else {
        panic!("prediction must attend")
    };
    assert_eq!(attention.history.len(), 1);
    assert_eq!(attention.fresh().reads, HistoryReads::Visible);
    target.head = Some(head);
    target.validate().unwrap();
    assert!(target.deferred_forms().is_empty());
}

#[test]
fn prediction_package_rejects_mismatched_target_and_missing_weights() {
    let mut target = target();
    let mut draft = headers::draft("qwen3.8-flash-next:gguf:q6");
    target.decoder.residual = ResidualForm::Single;
    assert!(velune_family_qwen4exp::inspect_head(&draft, &target).is_err());
    let target = self::target();
    draft
        .tensors
        .retain(|tensor| !tensor.name.contains("nextn.hnorm"));
    assert!(velune_family_qwen4exp::inspect_head(&draft, &target).is_err());
}
