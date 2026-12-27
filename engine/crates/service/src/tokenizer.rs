//! GGUF byte-level BPE for LFM2. No network, model scripts or auxiliary vocabulary.
use artifacts::{Metadata, Value};
use contracts::{EngineError, Result};
use regex::Regex;
use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};

pub struct Tokenizer {
    /// The words the model's makers added to the vocabulary, such as `<think>`.
    added: Regex,
    split: Regex,
    alphabet: [char; 256],
    vocab: HashMap<String, u32>,
    pieces: Vec<Vec<u8>>,
    merges: HashMap<(u32, u32), (usize, u32)>,
    pub bos: u32,
    pub eos: u32,
    pub start: u32,
    pub end: u32,
}

/// The kind of an added word in the file. Control tokens are 3.
const USER_DEFINED: Value = Value::Integer(4);

fn alphabet() -> [char; 256] {
    let mut extra = 256;
    std::array::from_fn(|i| match i {
        33..=126 | 161..=172 | 174..=255 => char::from(i as u8),
        _ => {
            let ch = char::from_u32(extra).unwrap();
            extra += 1;
            ch
        }
    })
}

fn text(value: &Value) -> Result<&str> {
    match value {
        Value::Text(t) => Ok(t),
        _ => Err(EngineError::invalid_artifact("expected tokenizer string")),
    }
}

impl Tokenizer {
    pub fn read(meta: &Metadata, size: usize) -> Result<Self> {
        if meta.text("general.architecture")? != "lfm2moe"
            || meta.text("tokenizer.ggml.model")? != "gpt2"
            || meta.text("tokenizer.ggml.pre")? != "lfm2"
        {
            return Err(EngineError::unsupported(
                "chat requires the LFM2 byte BPE profile",
            ));
        }
        let alphabet = alphabet();
        let reverse: HashMap<char, u8> = alphabet
            .iter()
            .enumerate()
            .map(|(i, &c)| (c, i as u8))
            .collect();
        let words = meta.list("tokenizer.ggml.tokens")?;
        if words.len() != size || size > 1_000_000 {
            return Err(EngineError::invalid_artifact(
                "tokenizer vocabulary mismatch",
            ));
        }
        let mut vocab = HashMap::with_capacity(size);
        let mut pieces = Vec::with_capacity(size);
        for (id, value) in words.iter().enumerate() {
            let word = text(value)?;
            if word.is_empty() || vocab.insert(word.to_owned(), id as u32).is_some() {
                return Err(EngineError::invalid_artifact("empty or duplicate token"));
            }
            // A non-byte special token is stored literally.
            pieces.push(
                word.chars()
                    .map(|c| reverse.get(&c).copied())
                    .collect::<Option<Vec<_>>>()
                    .unwrap_or_else(|| word.as_bytes().to_vec()),
            );
        }
        let lookup = |s: &str| {
            vocab
                .get(s)
                .copied()
                .ok_or_else(|| EngineError::invalid_artifact("missing required BPE token"))
        };
        for c in alphabet {
            lookup(&c.to_string())?;
        }
        let mut merges = HashMap::new();
        for (rank, value) in meta.list("tokenizer.ggml.merges")?.iter().enumerate() {
            let (a, b) = text(value)?
                .split_once(' ')
                .ok_or_else(|| EngineError::invalid_artifact("invalid BPE merge"))?;
            let pair = (lookup(a)?, lookup(b)?);
            merges
                .entry(pair)
                .or_insert((rank, lookup(&format!("{a}{b}"))?));
        }
        let mut added = Vec::new();
        for (word, kind) in words.iter().zip(meta.list("tokenizer.ggml.token_type")?) {
            let word = text(word)?;
            // Converters fill unused places in the vocabulary with words like `[PAD7]`.
            if *kind == USER_DEFINED && !word.starts_with("[PAD") {
                added.push(regex::escape(word));
            }
        }
        // If one word begins with another, the longer one counts.
        added.sort_by_key(|word| Reverse(word.len()));
        let added = Regex::new(&added.join("|"))
            .map_err(|_| EngineError::invalid_artifact("too many added tokens"))?;
        let special = |key: &str| -> Result<u32> {
            let id = meta.u64(key)?;
            if id >= size as u64 {
                return Err(EngineError::invalid_artifact(
                    "special token outside vocabulary",
                ));
            }
            Ok(id as u32)
        };
        let bos = special("tokenizer.ggml.bos_token_id")?;
        let eos = special("tokenizer.ggml.eos_token_id")?;
        let start = lookup("<|im_start|>")?;
        let end = lookup("<|im_end|>")?;
        let split=Regex::new(r"^(?:(?i:'(?:re|ve|ll|s|d|m|t))|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}{1,3}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]|\s+)").expect("fixed tokenizer pattern");
        Ok(Self {
            added,
            split,
            alphabet,
            vocab,
            pieces,
            merges,
            bos,
            eos,
            start,
            end,
        })
    }

    pub fn piece(&self, id: u32) -> &[u8] {
        &self.pieces[id as usize]
    }

    /// Added words become one token, as when the model wrote them. Control tokens such as
    /// `<|im_end|>` stay plain text, so that a message cannot pretend to be several.
    pub fn encode(&self, input: &str, output: &mut Vec<u32>) -> Result<()> {
        let mut done = 0;
        // Without added words the pattern is empty, and so are its matches.
        for word in self.added.find_iter(input).filter(|word| !word.is_empty()) {
            self.encode_plain(&input[done..word.start()], output)?;
            output.push(self.vocab[word.as_str()]);
            done = word.end();
        }
        self.encode_plain(&input[done..], output)
    }

    fn encode_plain(&self, mut input: &str, output: &mut Vec<u32>) -> Result<()> {
        while !input.is_empty() {
            let matched = self
                .split
                .find(input)
                .ok_or_else(|| EngineError::invalid_request("unrecognized text"))?;
            let mut word = matched.as_str();
            // Leave one trailing space for a possible word prefix.
            if word.len() < input.len()
                && word.chars().all(char::is_whitespace)
                && !word.contains(['\r', '\n'])
                && let Some((i, _)) = word.char_indices().next_back()
                && i > 0
            {
                word = &word[..i];
            }
            if word.len() > 65536 {
                return Err(EngineError::invalid_request("BPE segment exceeds 64 KiB"));
            }
            let bytes: String = word.bytes().map(|b| self.alphabet[b as usize]).collect();
            if let Some(id) = self.vocab.get(&bytes) {
                output.push(*id);
            } else {
                self.merge(&bytes, output);
            }
            input = &input[word.len()..];
        }
        Ok(())
    }

    fn merge(&self, word: &str, output: &mut Vec<u32>) {
        let mut buf = [0; 4];
        let mut ids: Vec<u32> = word
            .chars()
            .map(|c| self.vocab[&*c.encode_utf8(&mut buf)])
            .collect();
        let n = ids.len();
        let mut prev: Vec<_> = (0..n).map(|i| i.checked_sub(1)).collect();
        let mut next: Vec<_> = (1..=n).collect();
        let mut queue = BinaryHeap::new();
        let offer = |queue: &mut BinaryHeap<_>, ids: &[u32], i: usize, j: usize| {
            if j < n
                && let Some(&(rank, id)) = self.merges.get(&(ids[i], ids[j]))
            {
                queue.push(Reverse((rank, i, j, ids[i], ids[j], id)));
            }
        };
        for (i, &j) in next.iter().enumerate() {
            offer(&mut queue, &ids, i, j);
        }
        while let Some(Reverse((_, i, j, left, right, id))) = queue.pop() {
            if next[i] != j || ids[i] != left || ids[j] != right {
                continue;
            }
            ids[i] = id;
            next[i] = next[j];
            next[j] = n;
            if next[i] < n {
                prev[next[i]] = Some(i);
            }
            if let Some(p) = prev[i] {
                offer(&mut queue, &ids, p, i);
            }
            offer(&mut queue, &ids, i, next[i]);
        }
        let mut i = 0;
        while i < n {
            output.push(ids[i]);
            i = next[i];
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn overlapping_merges_skip_stale_candidates() {
        let tokenizer = Tokenizer {
            added: Regex::new("").unwrap(),
            alphabet: alphabet(),
            split: Regex::new(r"^.+").unwrap(),
            vocab: [("a", 0), ("b", 1), ("c", 2), ("ab", 3), ("bc", 4)]
                .into_iter()
                .map(|(token, id)| (token.to_owned(), id))
                .collect(),
            pieces: Vec::new(),
            merges: HashMap::from([((0, 1), (1, 3)), ((1, 2), (0, 4))]),
            bos: 5,
            eos: 6,
            start: 7,
            end: 8,
        };
        let mut out = Vec::new();
        tokenizer.encode("abc", &mut out).unwrap();
        assert_eq!(out, [0, 4]);
    }

    #[test]
    fn byte_alphabet_is_reversible() {
        let a = alphabet();
        assert_eq!(a[32], 'Ġ');
        assert_eq!(a[10], 'Ċ');
        assert_eq!(
            a.into_iter()
                .collect::<std::collections::HashSet<_>>()
                .len(),
            256
        );
    }
}
