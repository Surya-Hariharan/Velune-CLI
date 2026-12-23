//! The `velune-engine` program. This file only reads the command line and prints results.

use std::process::ExitCode;

use contracts::{EngineError, Result};
use serde_json::json;

const USAGE: &str = "\
Usage: velune-engine <command>

Commands:
  version --json    Print the version and what this build can do";

/// What this build can do. Velune trusts this list, so a name is added only when the feature works.
const CAPABILITIES: &[&str] = &[];

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    match run(&args) {
        Ok(output) => {
            println!("{output}");
            ExitCode::SUCCESS
        }
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}

fn run(args: &[&str]) -> Result<String> {
    match args {
        ["version", "--json"] => Ok(version()),
        _ => Err(EngineError::invalid_request(format!(
            "unknown command\n\n{USAGE}"
        ))),
    }
}

fn version() -> String {
    json!({
        "version": env!("CARGO_PKG_VERSION"),
        "api_version": 2,
        "capabilities": CAPABILITIES,
    })
    .to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn version_is_one_line_of_json() {
        let output = run(&["version", "--json"]).unwrap();
        assert!(!output.contains('\n'));
        let value: serde_json::Value = serde_json::from_str(&output).unwrap();
        assert_eq!(value["api_version"], 2);
    }

    #[test]
    fn unknown_commands_show_the_usage() {
        let error = run(&["fly"]).unwrap_err();
        assert!(error.message.contains("Usage: velune-engine"));
    }
}
