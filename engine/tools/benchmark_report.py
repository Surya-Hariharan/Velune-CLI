"""Turn the results of compare_total.py into Markdown tables, ratios and bars.

    python tools/benchmark_report.py <file.jsonl>... [--file-gib 4.8]

Every value is a median of measured runs, with the lowest and highest value in brackets. With
`--file-gib`, a cold run counts only if the drive delivered at least 90% of that size. Runs that were
left out are counted at the end, and failed runs are listed. An answer that stopped early is left out,
because its time cannot be compared.
"""

import argparse
import json
import sys
from pathlib import Path
from statistics import median

# Heading, how to get the value from a row, digits.
COLUMNS = [
    ("First token (s)", lambda r: r["first"], 2),
    ("Prompt (t/s)", lambda r: r["prompt_tokens"] / r["prompt"], 0),
    ("Generation (t/s)", lambda r: r["speed"], 1),
    ("Total (s)", lambda r: r["total"], 2),
    ("RAM taken (MiB)", lambda r: r["ram_taken_mib"], 0),
    ("Lowest free RAM (MiB)", lambda r: r["lowest_free_mib"], 0),
    ("Process RAM (MiB)", lambda r: r["rss_mib"], 0),
    ("Card memory (MiB)", lambda r: r["card_mib"], 0),
    ("CPU (%)", lambda r: r["cpu_percent"], 1),
    ("Card busy (%)", lambda r: r["card_busy_percent"], 0),
    ("Drive read (GiB)", lambda r: r["drive_gib"], 2),
    ("Load (s)", lambda r: r["load"], 2),
    ("Energy (J)", lambda r: r["energy_j"], 0),
]
# In these, less is better.
LESS = {"First token (s)", "Total (s)", "RAM taken (MiB)", "Process RAM (MiB)", "Card memory (MiB)"}
LESS |= {"Energy (J)"}
COMPARED = [*LESS, "Prompt (t/s)", "Generation (t/s)"]


def valid(row, file_gib):
    if row["tokens"] < row["count"]:
        return False
    if row["state"] == "cold" and file_gib:
        return row["drive_gib"] >= 0.9 * file_gib
    return True


def groups(rows):
    """Runs of the same kind. Cold and cached runs of different short prompts belong together."""
    found = {}
    for row in rows:
        request = f"{row['prompt_name']}:{row['count']}"
        if row["count"] == 64 and not row["prompt_name"].startswith("long"):
            request = "short:64"
        found.setdefault((row["state"], request, row["label"], row["arm"]), []).append(row)
    return found


def values(rows):
    """Median, lowest and highest value for every column that all runs have."""
    out = {}
    for heading, get, digits in COLUMNS:
        try:
            numbers = [get(row) for row in rows]
            out[heading] = [f(numbers) for f in (median, min, max)], digits
        except (KeyError, TypeError, ZeroDivisionError):
            continue
    return out


def shown(value):
    (middle, low, high), digits = value
    if low == high:
        return f"{middle:,.{digits}f}"
    return f"{middle:,.{digits}f} ({low:,.{digits}f}-{high:,.{digits}f})"


def bar(share, width=20):
    filled = max(1, round(share * width))
    return "█" * filled + "░" * (width - filled)


def table(found):
    lines = []
    for (state, request, label, arm), rows in sorted(found.items()):
        result = values(rows)
        if not lines or lines[-1][0] != state:
            head = ["Request", "Arm", "Options", "Runs"] + [c[0] for c in COLUMNS]
            title = f"\n### {state}\n\n| " + " | ".join(head) + " |\n|" + "---|" * len(head)
            lines.append((state, title))
        cells = [request, arm, label, str(len(rows))]
        cells += [shown(result[c[0]]) if c[0] in result else "" for c in COLUMNS]
        lines.append((state, "| " + " | ".join(cells) + " |"))
    return "\n".join(line for _, line in lines)


def comparison(found):
    """Velune against Ollama, wherever both ran the same request with the same label."""
    out = []
    for (state, request, label, arm), rows in sorted(found.items()):
        other = found.get((state, request, label, "ollama"))
        if arm != "velune" or not other:
            continue
        mine, theirs = values(rows), values(other)
        # Before a loaded request the memory is already taken, so only the process shows it.
        skip = "RAM taken (MiB)" if state == "loaded" else "Process RAM (MiB)"
        out.append(f"\n**{state}, {request}**\n\n| | Velune | Ollama | Better |\n|---|---|---|---|")
        for heading, _, digits in COLUMNS:
            if (
                heading not in COMPARED
                or heading == skip
                or not (heading in mine and heading in theirs)
            ):
                continue
            a, b = mine[heading][0][0], theirs[heading][0][0]
            most = max(a, b)
            if min(a, b) <= 0:
                continue
            ratio = most / min(a, b)
            winner = "Velune" if (a < b) == (heading in LESS) else "Ollama"
            # Overlapping ranges are no difference that these runs can show.
            apart = mine[heading][0][1] > theirs[heading][0][2]
            apart = apart or mine[heading][0][2] < theirs[heading][0][1]
            verdict = f"{winner} {ratio:.2f}×" if apart else f"unclear ({ratio:.2f}×)"
            verdict = "equal" if ratio < 1.05 else verdict
            cells = [f"`{bar(v / most)}` {v:,.{digits}f}" for v in (a, b)]
            out.append(f"| {heading} | {cells[0]} | {cells[1]} | {verdict} |")
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--file-gib", type=float)
    options = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf8")
    rows = [json.loads(line) for path in options.files for line in path.open(encoding="utf8")]
    failed = [row for row in rows if "error" in row]
    ran = [row for row in rows if "error" not in row and row["state"] != "first"]
    good = [row for row in ran if valid(row, options.file_gib)]
    found = groups(good)
    print(table(found))
    print("\n## Velune against Ollama\n\nLonger bar = larger number.", comparison(found), sep="\n")
    print(
        f"\n## Left out\n\n{len(ran) - len(good)} runs were not cold or stopped early. {len(failed)} runs failed.\n"
    )
    for row in failed:
        request = f"{row['prompt_name']}:{row['count']}"
        print(f"- {row['arm']} {row['label']} {row['state']} {request}: {row['error'][:200]}")


if __name__ == "__main__":
    main()
