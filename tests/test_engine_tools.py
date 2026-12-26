import json
import threading
from http.server import HTTPServer

import httpx
import pytest

from engine.tools.chat_server import handler
from velune.providers.engine_tools import ToolTurn, wire_call

TOOL = {
    "type": "function",
    "function": {
        "name": "weather",
        "parameters": {
            "type": "object",
            "properties": {"city": {"enum": ["Paris", "Rome"]}},
            "required": ["city"],
            "additionalProperties": False,
        },
    },
}
CALL = {"name": "weather", "arguments": {"city": "Paris"}}
OUTPUT = json.dumps({"tool_calls": [CALL]})
USER = {"role": "user", "content": "Weather in Paris?"}


def request():
    return {"messages": [USER], "tools": [TOOL]}


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"name": "unknown", "arguments": {}},
        {**CALL, "arguments": []},
        {**CALL, "arguments": {}},
        {**CALL, "arguments": {"city": "Madrid"}},
        {**CALL, "arguments": {"city": "Paris", "extra": True}},
    ],
)
def test_atomic_validation(bad):
    with pytest.raises(ValueError):
        ToolTurn(request()).finish(json.dumps({"tool_calls": [CALL, bad]}), "stop")


@pytest.mark.parametrize(
    "value",
    [
        OUTPUT + " more",
        OUTPUT.replace('"Paris"', '"Rome","city":"Paris"'),
        OUTPUT[:-1],
        "<think>" + OUTPUT,
        "plain",
        OUTPUT.replace('"Paris"', "NaN"),
    ],
)
def test_required(value):
    with pytest.raises(ValueError):
        ToolTurn(dict(request(), tool_choice="required")).finish(value, "stop")


def test_choices():
    assert ToolTurn(dict(request(), tool_choice="none")).finish(OUTPUT, "stop") == (OUTPUT, [])
    assert ToolTurn(request()).finish("<think>" + OUTPUT + "</think>Hi", "stop") == ("Hi", [])
    with pytest.raises(ValueError):
        ToolTurn(request()).finish(OUTPUT, "length")
    for opts in [
        {"tools": [TOOL, TOOL]},
        {"tool_choice": {"type": "function", "function": {"name": "other"}}},
        {
            "tools": [
                {"type": "function", "function": {"name": "test", "parameters": {"properties": []}}}
            ]
        },
    ]:
        with pytest.raises(ValueError):
            ToolTurn(dict(request(), **opts))


def test_local_refs_only():
    schema = {"properties": {"city": {"$ref": "https://example.invalid/schema"}}}
    turn = ToolTurn(
        dict(
            request(),
            tools=[{"type": "function", "function": {"name": "weather", "parameters": schema}}],
        )
    )
    with pytest.raises(ValueError):
        turn.finish(OUTPUT, "stop")


def test_history():
    _, calls = ToolTurn(dict(request(), tool_choice=TOOL)).finish(OUTPUT, "stop")
    history = [USER, {"role": "assistant", "content": None, "tool_calls": [wire_call(calls[0])]}]
    with pytest.raises(ValueError):
        ToolTurn({"messages": history})
    req = {
        "messages": [*history, {"role": "tool", "tool_call_id": calls[0].id, "content": "Sunny"}]
    }
    ToolTurn(req)
    assert req["messages"][-1]["role"] == "user"
    assert json.loads(req["messages"][-1]["content"])["tool_results"] == [
        {"name": "weather", "result": "Sunny"}
    ]


@pytest.mark.parametrize("stream", [False, True])
def test_bridge(stream):
    class Worker:
        output = OUTPUT

        def events(self, body):
            assert list(json.loads(body)) == ["messages"]
            yield {"delta": self.output[:10]}
            yield {"delta": self.output[10:]}
            yield {
                "done": True,
                "finish_reason": "stop",
                "prompt_tokens": 23,
                "completion_tokens": 15,
            }

    worker = Worker()
    with HTTPServer(("127.0.0.1", 0), handler(worker, b"secret", "model")) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(
                trust_env=False, headers={"Authorization": "Bearer secret"}
            ) as client:
                url = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
                payload = dict(request(), stream=stream, model="model")
                result = client.post(url, json=payload)
                assert result.status_code == 200
                if stream:
                    events = [
                        json.loads(line[6:])["choices"][0]
                        for line in result.iter_lines()
                        if line.startswith("data: {")
                    ]
                    message = events[1]["delta"]
                    assert events[-1]["finish_reason"] == "tool_calls"
                else:
                    message = result.json()["choices"][0]["message"]
                assert (
                    json.loads(message["tool_calls"][0]["function"]["arguments"])
                    == CALL["arguments"]
                )
                worker.output = OUTPUT.replace("Paris", "Madrid")
                assert client.post(url, json=payload).status_code == 422
        finally:
            server.shutdown()
            thread.join()


def test_lfm2_call():
    text = "<|tool_call_start|>[weather(city='Paris')]<|tool_call_end|>"
    _, calls = ToolTurn(request()).finish(text, "stop")
    assert calls[0].arguments == {"city": "Paris"}


@pytest.mark.parametrize(
    "source",
    [
        "weather(city=run())",
        "foo.weather(city='Paris')",
        "weather(city='Rome',city='Paris')",
        "weather(**{})",
        "weather(city='Madrid')",
        "weather('Paris')",
        "weather(city={'key':1,'key':2})",
    ],
)
def test_lfm2_rejects_invalid(source):
    text = f"<|tool_call_start|>[{source}]<|tool_call_end|>"
    with pytest.raises(ValueError):
        ToolTurn(request()).finish(text, "stop")


def test_parallel_results_match_original_call_order():
    _, calls = ToolTurn(request()).finish(
        json.dumps({"tool_calls": [CALL, {"name": "weather", "arguments": {"city": "Rome"}}]}),
        "stop",
    )
    req = {
        "messages": [
            USER,
            {"role": "assistant", "tool_calls": [wire_call(c) for c in calls]},
            {"role": "tool", "tool_call_id": calls[1].id, "content": "hot"},
            {"role": "tool", "tool_call_id": calls[0].id, "content": "cold"},
        ]
    }
    ToolTurn(req)
    results = json.loads(req["messages"][-1]["content"])["tool_results"]
    assert [r["result"] for r in results] == ["cold", "hot"]


def test_forced_name_and_nested_schema():
    lookup = {
        "type": "function",
        "function": {
            "name": "lookup",
            "parameters": {
                "type": "object",
                "properties": {"places": {"type": "array", "items": {"$ref": "#/$defs/place"}}},
                "required": ["places"],
                "$defs": {"place": {"type": "integer"}},
            },
        },
    }
    turn = ToolTurn(dict(request(), tools=[TOOL, lookup], tool_choice=lookup))
    with pytest.raises(ValueError):
        turn.finish(OUTPUT, "stop")
    with pytest.raises(ValueError):
        turn.finish("<|tool_call_start|>[lookup(places=[1,'2'])]<|tool_call_end|>", "stop")
    _, calls = turn.finish("<|tool_call_start|>[lookup(places=[1,2])]<|tool_call_end|>", "stop")
    assert calls[0].arguments == {"places": [1, 2]}


def test_required_enum_calls_are_bounded_and_validated():
    body = dict(request(), tool_choice="required")
    turn = ToolTurn(body)
    assert [turn.finish(text, "stop")[1][0].arguments for text in body["choices"]] == [
        {"city": "Paris"},
        {"city": "Rome"},
    ]
    for choice in ["auto", "none"]:
        body = dict(request(), tool_choice=choice)
        ToolTurn(body)
        assert "choices" not in body
    for spec in [{"type": "string"}, {"enum": list(range(129))}]:
        body = dict(request(), tool_choice="required")
        body = json.loads(json.dumps(body))
        body["tools"][0]["function"]["parameters"]["properties"]["city"] = spec
        ToolTurn(body)
        assert "choices" not in body
