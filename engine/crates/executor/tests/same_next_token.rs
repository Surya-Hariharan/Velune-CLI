//! Compares the best next token on real text with that of an earlier build, after a change that
//! rounds numbers. The first run saves the choices and later runs compare theirs with them.
//!
//! VELUNE_CHECK_MODEL   a model file. Without it, nothing is checked.
//! VELUNE_CHECK_TOKENS  a file with one text per line, as token numbers with commas in between
//! VELUNE_CHECK_SAVED   the choices, written if the file does not exist
#![cfg(feature = "gpu")]

use artifacts::ModelFile;
use executor::Graph;
use planner::{Limits, Workload};

/// Few tokens give many places to compare. Two or more use the shaders for prompts.
const STEP: usize = 8;

#[test]
#[ignore = "requires a discrete GPU and a real model"]
fn the_next_token_stays_the_same() {
    let variable = |name| std::env::var(name).unwrap_or_else(|_| panic!("{name} is not set"));
    let Ok(model) = std::env::var("VELUNE_CHECK_MODEL") else {
        println!("skipped, VELUNE_CHECK_MODEL is not set");
        return;
    };
    let saved = variable("VELUNE_CHECK_SAVED");
    let texts: Vec<Vec<u32>> = std::fs::read_to_string(variable("VELUNE_CHECK_TOKENS"))
        .unwrap()
        .lines()
        .map(|line| line.split(',').map(|n| n.parse().unwrap()).collect())
        .collect();
    let file = ModelFile::open(model.as_ref()).unwrap();
    let context = texts.iter().map(Vec::len).max().unwrap() as u64;
    let workload = Workload {
        context,
        tokens_per_step: 512,
        threads: rayon::current_num_threads() as u64,
    };
    let graph = Graph::load(&file, workload, None, Limits::default()).unwrap();
    let mut choices: Vec<usize> = Vec::new();
    // How well the model expects the text itself, as the mean logarithm of its probability.
    let (mut expected, mut places) = (0.0, 0);
    for text in &texts {
        let mut sequence = graph.new_sequence(text.len()).unwrap();
        for (index, step) in text.chunks(STEP).enumerate() {
            let scores = graph.advance(&mut sequence, step).unwrap();
            let best = kernels::top_k(&scores, 1)[0];
            choices.push(best);
            if let Some(&next) = text.get((index + 1) * STEP) {
                let sum = scores.iter().map(|s| f64::from(s - scores[best]).exp());
                let sum: f64 = sum.sum();
                expected += f64::from(scores[next as usize] - scores[best]) - sum.ln();
                places += 1;
            }
        }
    }
    println!(
        "mean log probability of the text: {:.4}",
        expected / f64::from(places)
    );
    let Ok(earlier) = std::fs::read_to_string(&saved) else {
        let lines: Vec<String> = choices.iter().map(usize::to_string).collect();
        std::fs::write(&saved, lines.join("\n")).unwrap();
        println!("saved {} choices", choices.len());
        return;
    };
    let earlier: Vec<usize> = earlier.lines().map(|n| n.parse().unwrap()).collect();
    assert_eq!(earlier.len(), choices.len());
    let same = earlier.iter().zip(&choices).filter(|(a, b)| a == b).count();
    println!("{same} of {} next tokens are the same", choices.len());
    assert!(same * 100 >= choices.len() * 99);
}
