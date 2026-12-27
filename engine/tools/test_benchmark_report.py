"""Tests of the report, with made-up rows."""

import unittest

import benchmark_report as report


def row(arm, total, **more):
    base = {
        "arm": arm,
        "label": "",
        "state": "cold",
        "prompt_name": "code",
        "count": 64,
        "tokens": 64,
    }
    return base | {"total": total, "drive_gib": 5.0} | more


class ReportTest(unittest.TestCase):
    def test_a_run_from_the_file_cache_is_not_cold(self):
        self.assertTrue(report.valid(row("velune", 1), 4.8))
        self.assertFalse(report.valid(row("velune", 1, drive_gib=2.0), 4.8))
        self.assertTrue(report.valid(row("velune", 1, drive_gib=2.0, state="loaded"), 4.8))

    def test_an_answer_that_stopped_early_does_not_count(self):
        self.assertFalse(report.valid(row("ollama", 1, tokens=50), None))

    def test_short_prompts_are_one_group_and_long_ones_are_not(self):
        rows = [row("velune", 1), row("velune", 2, prompt_name="bakery")]
        rows.append(row("velune", 3, prompt_name="long1k"))
        self.assertEqual([len(g) for g in report.groups(rows).values()], [2, 1])

    def test_overlapping_ranges_have_no_winner(self):
        apart = report.groups([row("velune", 1), row("ollama", 2)])
        self.assertIn("Velune 2.00×", report.comparison(apart))
        rows = [row("velune", 1), row("velune", 5), row("ollama", 2), row("ollama", 4.5)]
        self.assertIn("unclear", report.comparison(report.groups(rows)))


if __name__ == "__main__":
    unittest.main()
