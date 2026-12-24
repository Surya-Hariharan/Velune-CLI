"""Tests of the arithmetic and the stream reader, without a model or a graphics card."""

import io
import unittest
from unittest.mock import patch

import compare_backends as compare


class CompareBackendsTest(unittest.TestCase):
    def test_speed_leaves_out_the_first_token(self):
        self.assertAlmostEqual(compare.rate([5.0, 5.1, 5.2, 5.3]), 10.0)

    def test_stream_keeps_tokens_in_order_and_ignores_the_closing_event(self):
        events = (
            b'data: {"tokens": [7]}\n\ndata: {"tokens": [8, 9]}\n\n'
            b'data: {"tokens": [], "stop": true}\n\ndata: [DONE]\n\n'
        )
        with patch.object(compare.urllib.request, "urlopen", return_value=io.BytesIO(events)):
            generated, times = compare.stream(1, [1], 3)
        self.assertEqual(generated, [7, 8, 9])
        self.assertEqual(len(times), 3)
        self.assertEqual(times, sorted(times))

    def test_a_round_counts_once_and_no_request_is_hidden(self):
        rates = [(1, "cold", 10), (1, "warm", 100), (1, "warm", 20), (1, "warm", 104)]
        rates += [(2, "warm", 110)]
        rows = [
            {"engine": "a", "round": n, "state": state, "rate": rate, "first_token_seconds": 1.0}
            for n, state, rate in rates
        ]
        cold, warm = compare.summarize(rows)
        self.assertEqual((cold["rate"], cold["rounds"]), (10, 1))
        self.assertEqual((warm["rate"], warm["rounds"], warm["requests"]), (105, 2, 4))
        self.assertEqual((warm["slowest_request"], warm["fastest_request"]), (20, 110))
        self.assertAlmostEqual(warm["round_spread_percent"], 100 * 5 / 105)


if __name__ == "__main__":
    unittest.main()
