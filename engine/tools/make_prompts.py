"""Write the prompts of a benchmark once, as text and as token numbers.

    python tools/make_prompts.py <gguf> <llama-server> <long text file> <prompts.json>

The bundled llama-server turns the text into numbers, without loading the weights on the card. The long prompts
are pieces of the given file. Each prompt also has variants that differ from their first words on.
"""

import argparse
import json
from pathlib import Path

from compare_with_llama import call, running_server

SHORT = {
    "code": "Write a Python function that reads a CSV file of temperature readings with the columns "
    "station, time and celsius, and returns the highest and lowest reading of each station. Skip rows "
    "with missing values, do not load the whole file into memory, and raise a clear error when a column "
    "is missing. Add type hints, a short docstring and three small tests that use only the standard "
    "library. Then explain in two or three sentences how the function would behave on an empty file, "
    "and what you would change if the file had one hundred million rows.",
    "history": "Explain to a curious fifteen-year-old why the printing press changed Europe. Cover how "
    "books were made before it, why paper mattered, how prices fell, and how new ideas in religion and "
    "science spread faster because of it. Mention at least one thing that people of the time disliked "
    "about printing. Finish with a comparison to the internet, naming one way in which the two are "
    "alike and one way in which they differ. Use plain words, and avoid long lists.",
}
LONG = {"long1k": 1000, "long2k": 2000, "long4k": 3900}


def chat(text):
    return f"<|im_start|>user\n{text}<|im_end|>\n<|im_start|>assistant\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model")
    parser.add_argument("server")
    parser.add_argument("long", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--bakery", type=Path, required=True, help="the prompt of older results")
    args = parser.parse_args()
    args.gpu_layers, args.server_option = 0, ["--no-repack"]
    args.server_log = args.out.with_suffix(".log")
    source = args.long.read_text(encoding="utf8")
    prompts = {}
    with running_server(args) as port:

        def tokens(text):
            body = {"content": text, "add_special": True, "parse_special": True}
            return call(port, "/tokenize", body)["tokens"]

        def entry(text):
            heads = [f"Question {n + 1}. " for n in range(12)]
            plain = {"text": text, "tokens": tokens(text)}
            changed = [text.replace("user\n", "user\n" + head, 1) for head in heads]
            return plain | {"variants": [{"text": t, "tokens": tokens(t)} for t in changed]}

        prompts["bakery"] = entry(args.bakery.read_text(encoding="utf8"))
        for name, text in SHORT.items():
            prompts[name] = entry(chat(text))
        for name, size in LONG.items():
            end = size * 6
            ask = "\n\nSummarize the text above in five sentences."
            while len(tokens(chat(source[:end] + ask))) > size:
                end -= 40
            prompts[name] = entry(chat(source[:end] + ask))
    args.out.write_text(json.dumps(prompts), encoding="utf8")
    for name, prompt in prompts.items():
        print(name, len(prompt["tokens"]), len(prompt["variants"][0]["tokens"]))


if __name__ == "__main__":
    main()
