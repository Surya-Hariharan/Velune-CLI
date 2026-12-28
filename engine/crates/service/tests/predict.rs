use serde_json::Value;
use std::process::Command;

fn predict(count: u32) -> Value {
    let result = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
        .arg("predict")
        .arg(fixtures::tiny_model())
        .args([
            "--tokens=1,2,3",
            "--reserve-percent=0",
            "--gpu-graph=off",
            &format!("--count={count}"),
        ])
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    serde_json::from_slice(&result.stdout).unwrap()
}

#[test]
fn final_token_needs_no_extra_expert_reads() {
    let prompt = predict(0);
    let one = predict(1);
    let two = predict(2);
    assert_eq!(one["generated"], serde_json::json!([6]));
    assert_eq!(two["generated"], serde_json::json!([6, 30]));
    assert_eq!(one["memory"]["tokens_per_step"], 3);
    assert_eq!(one["decode_steps"], 0);
    assert_eq!(two["decode_steps"], 1);
    for key in ["hits", "misses", "bytes_read"] {
        assert_eq!(prompt["experts"][key], one["experts"][key]);
    }
    let lookups = |r: &Value| {
        r["experts"]["hits"].as_u64().unwrap() + r["experts"]["misses"].as_u64().unwrap()
    };
    assert_eq!(lookups(&two), lookups(&one) + 4);
    assert_eq!(one["phases"]["decode"]["requests"], 0);
    assert_eq!(two["phases"]["decode"]["requests"], 4);
    assert_eq!(two["phases"]["prompt"]["cpu_expert_rows"], 12);
    for phase in ["prompt", "decode"] {
        let s = &two["phases"][phase];
        assert_eq!(
            s["requests"].as_u64().unwrap(),
            s["host_hits"].as_u64().unwrap() + s["misses"].as_u64().unwrap()
        );
        assert_eq!(s["device_submissions"], 0);
    }
    for key in ["bytes_read", "misses", "device_hits"] {
        assert_eq!(
            two["experts"][key].as_u64().unwrap(),
            two["phases"]["prompt"][key].as_u64().unwrap()
                + two["phases"]["decode"][key].as_u64().unwrap()
        );
    }
}

#[cfg(not(feature = "gpu"))]
#[test]
fn the_graph_needs_a_gpu_build() {
    let result = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
        .arg("predict")
        .arg(fixtures::tiny_model())
        .args(["--tokens=1", "--gpu-graph=on"])
        .output()
        .unwrap();
    assert!(!result.status.success());
    let error = String::from_utf8_lossy(&result.stderr).into_owned();
    assert!(error.contains("rebuild with --features gpu"), "{error}");
}

/// The tiny model is too narrow for the graph's shaders, so the usual path must answer.
#[cfg(feature = "gpu")]
#[test]
#[ignore = "requires a discrete GPU"]
fn a_model_the_graph_cannot_run_is_still_answered() {
    let run = |options: &[&str]| {
        let result = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
            .arg("predict")
            .arg(fixtures::tiny_model())
            .args(["--tokens=1,2,3", "--count=2", "--reserve-percent=0"])
            .args(options)
            .output()
            .unwrap();
        let error = String::from_utf8_lossy(&result.stderr).into_owned();
        (result, error)
    };
    // Unless the graph was asked for.
    let (result, error) = run(&["--gpu-graph=on"]);
    assert!(!result.status.success(), "{error}");
    for options in [&[][..], &["--gpu-graph=auto", "--gpu-mib=64"]] {
        let (result, error) = run(options);
        assert!(error.contains("The GPU graph is not used"), "{error}");
        let answer: Value = serde_json::from_slice(&result.stdout).unwrap();
        assert_eq!(answer["generated"], serde_json::json!([6, 30]));
    }
}

#[test]
fn thermal_guard_disallows_unmonitored_fallback() {
    for mode in ["auto", "off"] {
        let output = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
            .arg("predict")
            .arg(fixtures::tiny_model())
            .args([
                "--tokens=1",
                "--gpu-guard=on",
                &format!("--gpu-graph={mode}"),
            ])
            .output()
            .unwrap();
        assert!(!output.status.success());
        assert!(String::from_utf8_lossy(&output.stderr).contains("requires --gpu-graph=on"));
    }
}

#[test]
fn laptop_rejects_disabled_safeguards_before_loading() {
    for option in ["--gpu-guard=off", "--gpu-graph=off"] {
        let result = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
            .arg("predict")
            .arg(fixtures::tiny_model())
            .args(["--tokens=1", "--profile=laptop", option])
            .output()
            .unwrap();
        assert!(!result.status.success());
        assert!(String::from_utf8_lossy(&result.stderr).contains("--profile=laptop requires"));
    }
}

#[cfg(feature = "gpu")]
#[test]
#[ignore = "requires a discrete GPU with temperature readings"]
fn laptop_reports_placement_and_preserves_lower_limits() {
    let model = fixtures::lfm2_moe().save();
    for (cap, placement) in [("--gpu-mib=4", "hybrid"), ("--gpu-mib=64", "gpu")] {
        let result = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
            .arg("predict")
            .arg(&model)
            .args([
                "--tokens=1,2,3",
                "--count=2",
                "--profile=laptop",
                "--threads=1",
                "--memory-mib=900",
                cap,
            ])
            .output()
            .unwrap();
        assert!(
            result.status.success(),
            "{}",
            String::from_utf8_lossy(&result.stderr)
        );
        let reply: Value = serde_json::from_slice(&result.stdout).unwrap();
        let plan = &reply["resources"];
        assert_eq!(plan["profile"], "laptop");
        assert_eq!(plan["load_guard"], true);
        assert_eq!(plan["placement"], placement);
        assert_eq!(plan["threads"], 1);
        assert!(plan["process_budget_bytes"].as_u64().unwrap() <= 900 << 20);
        assert_eq!(reply["device_memory"]["guard_enabled"], true);
    }
}

#[test]
fn guarded_cpu_streaming_matches_default_and_respects_budget() {
    let model = fixtures::lfm2_moe().save();
    let run = |args: &[&str]| {
        let out = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
            .arg("predict")
            .arg(&model)
            .args([
                "--tokens=1,2,3",
                "--count=4",
                "--threads=1",
                "--memory-mib=900",
            ])
            .args(args)
            .output()
            .unwrap();
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        serde_json::from_slice::<Value>(&out.stdout).unwrap()
    };
    let baseline = run(&["--gpu-graph=off"]);
    for profile in ["--profile=cpu", "--profile=portable"] {
        let reply = run(&[profile, "--gpu-graph=off"]);
        assert_eq!(reply["generated"], baseline["generated"]);
        assert_eq!(reply["resources"]["profile"], "cpu");
        assert_eq!(reply["resources"]["load_guard"], true);
        // Host headroom can tighten the requested ceiling during the run.
        let budget = reply["resources"]["process_budget_bytes"].as_u64().unwrap();
        assert!((1..=900 << 20).contains(&budget));
        assert!(reply["device_memory"].is_null());
    }
}

#[test]
fn portable_no_gpu_budget_uses_guarded_cpu() {
    let model = fixtures::lfm2_moe().save();
    let out = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
        .arg("predict")
        .arg(&model)
        .args([
            "--tokens=1,2,3",
            "--count=2",
            "--profile=portable",
            "--gpu-mib=0",
            "--threads=1",
        ])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let reply: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(reply["resources"]["placement"], "cpu");
    assert_eq!(reply["resources"]["load_guard"], true);
}
