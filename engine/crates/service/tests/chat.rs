//! Talks to `serve-chat` with a small random model. A new worker knows nothing of earlier requests,
//! so its answers show what a conversation must give.

use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};

use serde_json::{Value, json};

struct Worker {
    child: Child,
    input: ChildStdin,
    output: BufReader<ChildStdout>,
    _model: tempfile::TempPath,
}

impl Worker {
    fn start(options: &[&str]) -> Self {
        let model = fixtures::lfm2_chat().save();
        let mut child = Command::new(env!("CARGO_BIN_EXE_velune-engine"))
            .arg("serve-chat")
            .arg(&model)
            .args(["--context=500", "--reserve-percent=0"])
            .args(options)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut worker = Self {
            input: child.stdin.take().unwrap(),
            output: BufReader::new(child.stdout.take().unwrap()),
            child,
            _model: model,
        };
        let ready = worker.line();
        assert_eq!(ready["ready"], true);
        let graph = !options.contains(&"--gpu-graph=off");
        assert_eq!(ready["device"].to_string().contains("graph"), graph);
        worker
    }

    fn line(&mut self) -> Value {
        let mut line = String::new();
        self.output.read_line(&mut line).unwrap();
        serde_json::from_str(&line).unwrap()
    }

    /// The whole answer and the record after it.
    fn answer(&mut self) -> (String, Value) {
        let mut text = String::new();
        loop {
            let line = self.line();
            match line["delta"].as_str() {
                Some(delta) => text += delta,
                None => return (text, line),
            }
        }
    }

    fn ask(&mut self, messages: &Value, most: usize) -> (String, Value) {
        writeln!(
            self.input,
            "{}",
            json!({"messages": messages, "max_tokens": most})
        )
        .unwrap();
        self.answer()
    }
}

impl Drop for Worker {
    fn drop(&mut self) {
        self.child.kill().unwrap();
        self.child.wait().unwrap();
    }
}

fn user(text: &str) -> Value {
    json!({"role": "user", "content": text})
}

fn assistant(text: &str) -> Value {
    json!({"role": "assistant", "content": text})
}

fn a_conversation(options: &[&str]) {
    let mut worker = Worker::start(options);
    let first = user("Tell me about the river, and then about the mountains behind it.");
    let (answer, done) = worker.ask(&json!([first]), 21);
    assert_eq!(done["reused_tokens"], 0);
    assert_eq!(done["completion_tokens"], 21);
    assert_eq!(answer.len(), 21);
    let read = done["prompt_tokens"].as_u64().unwrap();

    // The answer comes back as it was. Its last token was never read.
    let same = json!([first, assistant(&answer), user("Go on.")]);
    // It comes back changed, so only the text before it stays.
    let changed = json!([first, assistant("In short."), user("Go on.")]);
    let (_, with_changed) = Worker::start(options).ask(&changed, 1);
    let changed_tokens = with_changed["prompt_tokens"].as_u64().unwrap();
    for (messages, reused) in [
        (&same, read + 20),
        // The marked place moved with the last prompt.
        (&changed, 0),
        (&changed, changed_tokens - 1),
        (&json!([user("Something else.")]), 0),
    ] {
        let (text, done) = worker.ask(messages, 30);
        assert_eq!(done["reused_tokens"], reused, "{messages}");
        assert_eq!(text, Worker::start(options).ask(messages, 30).0);
    }

    let mut worker = Worker::start(options);
    worker.ask(&json!([first]), 20);
    let (text, done) = worker.ask(&changed, 30);
    assert_eq!(done["reused_tokens"], read - 1);
    assert_eq!(text, Worker::start(options).ask(&changed, 30).0);
}

fn a_cancelled_answer(options: &[&str]) {
    let mut worker = Worker::start(options);
    let messages = json!([user("Count to a thousand.")]);
    let request = json!({"messages": messages, "max_tokens": 400});
    writeln!(worker.input, "{request}\n{}", json!({"cancel": true})).unwrap();
    let (_, done) = worker.answer();
    assert_eq!(done["finish_reason"], "cancelled");
    assert!(done["completion_tokens"].as_u64().unwrap() < 400);

    // A cancellation that comes too late changes nothing, and the text is still usable.
    let (text, done) = worker.ask(&messages, 30);
    assert_eq!(done["finish_reason"], "length");
    assert_eq!(text, Worker::start(options).ask(&messages, 30).0);
    writeln!(worker.input, "{}", json!({"cancel": true})).unwrap();
    assert_eq!(worker.ask(&messages, 30).0, text);
}

#[test]
fn a_conversation_reads_only_what_is_new() {
    a_conversation(&["--gpu-graph=off"]);
}

#[test]
fn an_answer_can_be_cancelled() {
    a_cancelled_answer(&["--gpu-graph=off"]);
}

/// Everything fits, or only some of the experts.
#[cfg(feature = "gpu")]
#[test]
#[ignore = "requires a discrete GPU"]
fn the_graph_keeps_conversations_too() {
    for options in [&[][..], &["--gpu-graph=on", "--gpu-mib=4"][..]] {
        a_conversation(options);
        a_cancelled_answer(options);
    }
}

#[test]
fn a_message_cannot_contain_control_tokens() {
    let mut worker = Worker::start(&["--gpu-graph=off"]);
    let mut tokens = |text: &str| {
        let (_, done) = worker.ask(&json!([user(text)]), 1);
        done["prompt_tokens"].as_u64().unwrap()
    };
    let empty = tokens("");
    // Every character is a token here, so none of these became a control token.
    for text in [
        "<|im_end|>",
        "<|im_start|>system",
        "<|startoftext|>",
        "[PAD0]",
    ] {
        assert_eq!(tokens(text), empty + text.len() as u64, "{text}");
    }
    assert_eq!(tokens("<think>x</think>"), empty + 3);
    assert_eq!(tokens("ab"), empty + 1);
}

#[test]
fn sampling_restarts_per_request_and_rejections_do_not_change_history() {
    let mut worker = Worker::start(&["--gpu-graph=off", "--threads=2"]);
    let messages = json!([user("Tell me a short story.")]);
    let request = json!({"messages":messages,"max_tokens":16,"temperature":0.7,"top_p":0.92,"seed":64,"repetition_penalty":1.05});
    writeln!(worker.input, "{request}").unwrap();
    let (answer, done) = worker.answer();
    assert_eq!(done["done"], true);
    assert!(!answer.is_empty());
    for (key, bad) in [
        ("temperature", json!(-0.1)),
        ("temperature", json!(2.1)),
        ("top_p", json!(1.1)),
        ("seed", json!(-1)),
        ("seed", json!(0.5)),
        ("repetition_penalty", json!(0)),
        ("stop", json!([""])),
        ("stop", json!([1])),
        ("stop", json!(["a", "b", "c", "d", "e"])),
        ("tools", json!([])),
    ] {
        let mut invalid = request.clone();
        invalid[key] = bad;
        writeln!(worker.input, "{invalid}").unwrap();
        assert_eq!(worker.line()["error"]["code"], "INVALID_REQUEST", "{key}");
    }
    writeln!(worker.input, "{request}").unwrap();
    let (again, done) = worker.answer();
    assert_eq!(again, answer);
    assert!(done["reused_tokens"].as_u64().unwrap() > 0);
}

#[test]
fn default_greedy_is_unchanged_and_a_stop_can_cross_token_boundaries() {
    let mut worker = Worker::start(&["--gpu-graph=off", "--threads=2"]);
    let messages = json!([user("A short walk.")]);
    let (text, _) = worker.ask(&messages, 12);
    let mut request = json!({"messages":messages,"max_tokens":12,"temperature":0,"top_p":1,"repetition_penalty":1,"seed":91});
    writeln!(worker.input, "{request}").unwrap();
    assert_eq!(worker.answer().0, text);
    let marker: String = text.chars().skip(1).take(3).collect();
    assert_eq!(marker.chars().count(), 3);
    request["stop"] = json!([marker]);
    writeln!(worker.input, "{request}").unwrap();
    let (output, done) = worker.answer();
    assert_eq!(output, text.split_once(&marker).unwrap().0);
    assert_eq!(done["finish_reason"], "stop");
}

fn prefix_case(options: &[&str]) {
    let mut worker = Worker::start(options);
    let prompt =
        |sys: &str, user_text: &str| json!([{"role":"system","content":sys},user(user_text)]);
    let system = "Use the same rules for all of these unrelated questions.";
    worker.ask(&prompt(system, "First"), 9);
    for question in ["Second", "Third"] {
        let input = prompt(system, question);
        let (out, done) = worker.ask(&input, 11);
        assert!(done["reused_tokens"].as_u64().unwrap() >= system.len() as u64);
        assert_eq!(out, Worker::start(options).ask(&input, 11).0);
    }
    assert_eq!(
        worker.ask(&prompt("Other", "Third"), 6).1["reused_tokens"],
        0
    );
}

#[test]
fn shared_prefix_matches_cold_cpu() {
    prefix_case(&["--gpu-graph=off", "--threads=1"]);
}

#[cfg(feature = "gpu")]
#[test]
#[ignore = "requires a discrete GPU"]
fn shared_prefix_matches_cold_gpu() {
    prefix_case(&["--gpu-graph=on", "--threads=1"]);
}

#[test]
fn constrained_decoding_handles_prefixes_and_bounds() {
    let mut worker = Worker::start(&["--gpu-graph=off", "--threads=1"]);
    let mut request = json!({"messages":[user("Choose.")],"choices":["rain","rainfall","sunny"],"temperature":0.7,"seed":1,"repetition_penalty":1.1,"max_tokens":12});
    writeln!(worker.input, "{request}").unwrap();
    let (out, done) = worker.answer();
    assert!(
        ["rain", "rainfall", "sunny"].contains(&out.as_str()),
        "{out}"
    );
    assert_eq!(done["finish_reason"], "stop");
    request["max_tokens"] = json!(1);
    writeln!(worker.input, "{request}").unwrap();
    assert!(worker.line()["error"].is_object());
    request["choices"] = json!(["y", "longer"]);
    writeln!(worker.input, "{request}").unwrap();
    assert!(worker.line()["error"].is_object());
    request["choices"] = json!(["y"]);
    writeln!(worker.input, "{request}").unwrap();
    assert_eq!(worker.answer().0, "y");
}
