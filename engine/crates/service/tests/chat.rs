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
