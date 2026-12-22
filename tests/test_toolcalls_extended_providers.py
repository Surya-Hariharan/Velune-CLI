"""Tool-calling wire conversion for the Google Gemini adapter.

The OpenAI-compatible adapters share the helpers exercised by
test_streaming_tools.py; Gemini needs its own conversion.
"""

from __future__ import annotations

from velune.providers.adapters.deepseek import DeepSeekProvider
from velune.providers.adapters.google import (
    GoogleProvider,
    _build_contents,
    _parse_gemini_tool_calls,
    _to_gemini_tool_config,
    _to_gemini_tools,
)
from velune.providers.adapters.mistral import MistralProvider

_OPENAI_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path"},
                    "limit": {"type": "integer", "description": "Max lines"},
                },
                "required": ["path"],
            },
        },
    }
]


def test_streaming_marker_set_on_openai_compatible_adapters():
    assert MistralProvider.SUPPORTS_STREAMING_TOOL_CALLS is True
    assert DeepSeekProvider.SUPPORTS_STREAMING_TOOL_CALLS is True


# ── Google Gemini ────────────────────────────────────────────────────────────


def test_gemini_streaming_marker_set():
    assert GoogleProvider.SUPPORTS_STREAMING_TOOL_CALLS is True


def test_gemini_tool_conversion_wraps_function_declarations():
    converted = _to_gemini_tools(_OPENAI_TOOLS)
    assert converted == [
        {
            "functionDeclarations": [
                {
                    "name": "read_file",
                    "description": "Read a file",
                    "parameters": _OPENAI_TOOLS[0]["function"]["parameters"],
                }
            ]
        }
    ]
    assert _to_gemini_tools(None) is None


def test_gemini_tool_config_modes():
    assert _to_gemini_tool_config(None) is None
    assert _to_gemini_tool_config("auto") is None
    assert _to_gemini_tool_config("none") == {"functionCallingConfig": {"mode": "NONE"}}
    assert _to_gemini_tool_config("required") == {"functionCallingConfig": {"mode": "ANY"}}
    assert _to_gemini_tool_config({"type": "function", "function": {"name": "read_file"}}) == {
        "functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": ["read_file"]}
    }


def test_gemini_parse_tool_calls_from_parts():
    parts = [
        {"text": "checking"},
        {"functionCall": {"name": "read_file", "args": {"path": "a.py"}}},
    ]
    calls = _parse_gemini_tool_calls(parts)
    assert calls is not None
    assert calls[0].name == "read_file"
    assert calls[0].arguments == {"path": "a.py"}
    assert _parse_gemini_tool_calls([{"text": "no calls here"}]) is None


def test_gemini_build_contents_round_trip_tool_turn():
    messages = [
        {"role": "system", "content": "be helpful"},
        {"role": "user", "content": "read a.py"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path": "a.py"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "file contents"},
    ]
    contents, system_text = _build_contents(messages)

    assert system_text == "be helpful"
    assert contents[0] == {"role": "user", "parts": [{"text": "read a.py"}]}
    assert contents[1] == {
        "role": "model",
        "parts": [
            {
                "functionCall": {"name": "read_file", "args": {"path": "a.py"}},
                # a call Gemini did not sign itself
                "thoughtSignature": "skip_thought_signature_validator",
            }
        ],
    }
    assert contents[2] == {
        "role": "user",
        "parts": [
            {"functionResponse": {"name": "read_file", "response": {"content": "file contents"}}}
        ],
    }
