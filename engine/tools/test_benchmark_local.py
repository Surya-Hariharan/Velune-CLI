"""Memory preflight tests without a running model or daemon."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import benchmark_local as bench


class BenchmarkTest(unittest.TestCase):
    def test_oversized_comparison_is_skipped_before_contacting_ollama(self):
        memory = SimpleNamespace(total=16 << 30, available=7 << 30)
        with (
            patch.object(bench, "usable_vram", return_value=7 << 30),
            patch.object(bench.psutil, "virtual_memory", return_value=memory),
            patch.object(bench.Path, "stat", return_value=SimpleNamespace(st_size=14 << 30)),
            patch.object(bench, "ollama") as daemon,
        ):
            for arm in ["ollama_auto", "ollama_cpu"]:
                row = bench.benchmark(SimpleNamespace(model="model.gguf"), arm, "", [])
                self.assertIn("skipped", row)
            daemon.assert_not_called()

    def test_only_auto_placement_counts_device_memory(self):
        memory = SimpleNamespace(total=16 << 30, available=7 << 30)
        with patch.object(bench, "usable_vram", return_value=7 << 30):
            self.assertTrue(bench.ollama_fits("ollama_auto", 5 << 30, memory))
            self.assertFalse(bench.ollama_fits("ollama_cpu", 5 << 30, memory))
            memory.available = 2 << 30
            self.assertFalse(bench.ollama_fits("ollama_auto", 5 << 30, memory))

    def test_large_weight_budgets_need_more_than_fixed_scratch(self):
        self.assertEqual(bench.device_required(256), 768 * bench.MIB)
        self.assertGreater(bench.device_required(5632), 7279 * bench.MIB)
        self.assertEqual(bench.device_required(6144), 8192 * bench.MIB)

    def test_device_sweep_refuses_to_consume_reserved_space(self):
        with (
            patch.object(bench, "usable_vram", return_value=6500 * bench.MIB),
            patch.object(bench, "ollama") as daemon,
        ):
            row = bench.benchmark(SimpleNamespace(gpu_mib=6144), "3000", "", [])
            self.assertIn("skipped", row)
            daemon.assert_not_called()
