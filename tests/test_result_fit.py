"""Shortened tool results must keep every field and stay readable."""

from __future__ import annotations

import json
import random

from velune.orchestration.result_fit import fit_result


def test_short_results_are_untouched():
    text = '{"a":   1}'
    assert fit_result(text, 100) == text


def test_long_stdout_does_not_hide_the_error():
    result = {
        "exit_code": 1,
        "stdout": "collected\n" + "noise\n" * 5_000 + "FAILED test_login",
        "stderr": "Traceback: KeyError 'user'",
        "duration_ms": 12.5,
    }
    fitted = fit_result(json.dumps(result), 4_000)
    assert len(fitted) <= 4_000
    data = json.loads(fitted)
    assert data["exit_code"] == 1
    assert data["stderr"] == result["stderr"]
    assert data["stdout"].startswith("collected")
    assert data["stdout"].endswith("FAILED test_login")
    assert "characters cut" in data["stdout"]
    assert len(fitted) > 3_500  # the room is used, not wasted


def test_lists_keep_whole_items_and_count_the_rest():
    rows = [{"file": f"src/m{i}.py", "line": i} for i in range(500)]
    data = json.loads(fit_result(json.dumps(rows), 1_000))
    assert data[0] == rows[0]
    assert data[-1] == f"… {500 - (len(data) - 1)} more items"


def test_plain_text_keeps_its_start():
    fitted = fit_result("first line\n" + "x" * 9_000, 1_000)
    assert fitted.startswith("first line")
    assert "truncated" in fitted


def test_source_code_that_looks_like_json_is_cut_as_text():
    fitted = fit_result("{% block body %}" + "x" * 9_000, 1_000)
    assert fitted.startswith("{% block body %}")
    assert "truncated" in fitted


def _random_value(rng: random.Random, depth: int = 0):
    kind = rng.choice(
        ["str", "num", "none"] if depth > 2 else ["str", "num", "none", "dict", "list"]
    )
    if kind == "str":
        return "".join(rng.choice('ab"\\\n\té漢😀') for _ in range(rng.choice([0, 5, 300])))
    if kind == "num":
        return rng.choice([0, 1.5, 10**30, True])
    if kind == "none":
        return None
    if kind == "dict":
        return {
            f"k{i}" * rng.choice([1, 20]): _random_value(rng, depth + 1)
            for i in range(rng.choice([0, 3, 12]))
        }
    return [_random_value(rng, depth + 1) for _ in range(rng.choice([0, 3, 12]))]


def test_any_structure_fits_and_stays_valid_json():
    rng = random.Random(7)
    checked = 0
    for _ in range(60):
        text = json.dumps({"a": _random_value(rng), "b": _random_value(rng)}, ensure_ascii=False)
        for limit in (200, 1_000, 4_000):
            if len(text) > limit:
                fitted = fit_result(text, limit)
                assert len(fitted) <= limit
                assert {"a", "b"} <= json.loads(fitted).keys()
                checked += 1
    assert checked > 20


def test_many_fields_are_shortened_before_any_is_dropped():
    result = {f"k{i}": "x" * 100 for i in range(60)}
    data = json.loads(fit_result(json.dumps(result), 4_000))
    assert list(data) == list(result)


def test_deeply_nested_objects_stay_objects():
    result = {"message": "x" * 6_000}
    for _ in range(8):
        result = {"data": result}
    data = json.loads(fit_result(json.dumps(result), 4_000))
    for _ in range(8):
        data = data["data"]
    assert "characters cut" in data["message"]
