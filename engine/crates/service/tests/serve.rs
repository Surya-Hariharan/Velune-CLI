use serde_json::{Value, json};
use std::io::Write;
use std::process::{Command, Stdio};

#[test]
fn requests_share_weights_but_never_sequence_state() {
    let mut child = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
        .arg("serve-tokens")
        .arg(fixtures::tiny_model())
        .args(["--context=12", "--reserve-percent=0", "--gpu-graph=off"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    let prompt = json!({"tokens":[1,2,3],"count":2});
    writeln!(input, "{prompt}").unwrap();
    writeln!(input, "bad").unwrap();
    for bad in [
        json!({"tokens":[1],"count":12}),
        json!({"tokens":[],"count":2}),
        json!({"tokens":[9999],"count":1}),
    ] {
        writeln!(input, "{bad}").unwrap();
    }
    writeln!(input, "{prompt}").unwrap();
    drop(input);
    let output = child.wait_with_output().unwrap();
    assert!(output.status.success());
    let lines: Vec<Value> = String::from_utf8(output.stdout)
        .unwrap()
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
        .collect();
    assert_eq!(lines.len(), 7);
    assert_eq!(lines[0]["ready"], true);
    assert_eq!(lines[0]["mode"], "processor");
    assert_eq!(lines[0]["mode_reason"], "--gpu-graph=off");
    assert_eq!(lines[1]["generated"], json!([6, 30]));
    for line in &lines[2..6] {
        assert!(line["error"]["code"].is_string());
    }
    assert_eq!(lines[6]["generated"], lines[1]["generated"]);
    assert!(lines[1]["experts"]["bytes_read"].as_u64().unwrap() > 0);
    assert_eq!(lines[6]["experts"]["bytes_read"], 0);
}
