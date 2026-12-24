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


class TuningTest(unittest.TestCase):
    def test_latency_and_output_guard_energy_selection(self):
        rows = [
            {"setting": s, "round": i, "energy_j": energy, "total": total, "ids": ids}
            for i in [1, 2, 3]
            for s, energy, total, ids in [
                ("default", 100, 10, [1]),
                ("6", 80, 10.5, [1]),
                ("4", 50, 12, [1]),
                ("2", 20, 8, [2]),
            ]
        ]
        self.assertEqual(bench.choose(rows, 3)["setting"], "6")
        rows[1].pop("energy_j")
        self.assertEqual(bench.choose(rows, 3)["setting"], "default")
        rows[0]["error"] = "interrupted"
        self.assertIsNone(bench.choose(rows, 3))
        self.assertIsNone(bench.choose([], 1))

    def test_selection_rejects_unknown_settings_and_changed_limits(self):
        from energy import apply_selection

        args = SimpleNamespace(
            engine=__file__,
            model=__file__,
            memory_mib=1024,
            gpu_mib=0,
            gpu_shared=False,
            gpu_placement=None,
            threads=None,
            prefetch=None,
        )
        selection = {
            "configuration": bench.configuration(args, 1024),
            "parameter": "prefetch",
            "setting": "--gpu-mib=999",
        }
        with self.assertRaises(ValueError):
            apply_selection(args, selection)
        selection["setting"] = "2"
        args.memory_mib = 700
        with self.assertRaises(ValueError):
            apply_selection(args, selection)
        args.memory_mib = 1024
        apply_selection(args, selection)
        self.assertEqual(args.prefetch, "2")
