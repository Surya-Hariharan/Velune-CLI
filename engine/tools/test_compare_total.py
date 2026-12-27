"""Tests of the parts that need neither a model nor Ollama."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import compare_total as compare


class CompareTotalTest(unittest.TestCase):
    def test_summary_keeps_the_arms_apart_and_shows_the_range(self):
        rows = [
            {"arm": "velune", "round": n, "total": total, "answer": [1, 2]}
            for n, total in enumerate([7.0, 9.0, 8.0])
        ]
        rows += [{"arm": "ollama", "round": n, "total": 20.0, "answer": n} for n in range(2)]
        result = compare.summary(rows)
        self.assertEqual(
            result["velune"], {"runs": 3, "same_answer": True, "total": [8.0, 7.0, 9.0]}
        )
        self.assertFalse(result["ollama"]["same_answer"])

    def test_only_the_processes_that_hold_a_model_count(self):
        def process(name, *command):
            return SimpleNamespace(info={"name": name, "cmdline": ["x", *command]})

        self.assertTrue(compare.is_runner(process("ollama.exe", "runner", "--port", "1")))
        self.assertTrue(compare.is_runner(process("llama-server.exe")))
        self.assertFalse(compare.is_runner(process("ollama.exe", "serve")))
        self.assertFalse(compare.is_runner(SimpleNamespace(info={"name": None, "cmdline": None})))

    def test_eviction_stops_at_the_end_of_a_small_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "small"
            path.write_bytes(b"x" * 100)
            compare.evict(path, 1)
            compare.evict(path, 0)


if __name__ == "__main__":
    unittest.main()
