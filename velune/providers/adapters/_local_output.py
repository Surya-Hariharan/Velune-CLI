"""Turns what a local model writes into text to show and tool calls to run.

Ollama separates tool calls and thinking for many models, but not for all, and
small models often miss the format they were given. The call then arrives as
ordinary text in whatever dialect the model was trained on. This module
recognises the *formats*, never the model name: names do not predict the format
(deepseek-r1 is a qwen3 model; granite3 and granite4 use different tags), and
users run custom models nobody has listed.

:class:`ReplyCleaner` handles one reply, streamed or whole:

* a written-out tool call is returned as a call and not shown;
* a reply wrapped in an invented tool (``{"name": "answer", ...}``) is unwrapped;
* a leading ``<think>`` block and trailing end tokens (``<|im_end|>``) are dropped;
* everything else passes through unchanged, as soon as it is clearly not a call.
"""

from __future__ import annotations

import ast
import json
import re
import uuid
from typing import Any

from velune.core.types.inference import ToolCall

# ── Formats ─────────────────────────────────────────────────────────────────

# Tags that only ever introduce a tool call.
_TAGS = (
    "<tool_call>",  # Qwen, Hermes, SmolLM2, Granite 4
    "<|tool_call|>",  # Granite 3, Phi-4-mini
    "<tools>",  # Qwen2.5-coder copying the tag of its tool list
    "<toolcall>",  # Nemotron
    "<function_call>",
    "<function=",  # Llama 3 and Qwen3-coder
    "[TOOL_CALLS]",  # Mistral
    "<|python_tag|>",  # Llama 3
    "<|START_ACTION|>",  # Command R7B, Command A
    "<｜tool▁calls▁begin｜>",  # DeepSeek
    "<｜tool▁call▁begin｜>",
    "functools[",  # Firefunction
)
_ACTION = "Action:"  # Command R: "Action: ```json [...]"

_OPEN = (
    r"(?:<tool_call>|<\|tool_call\|>|<tools>|<toolcall>|<function_call>|\[TOOL_CALLS\]"
    r"|<\|python_tag\|>|<\|START_ACTION\|>|<｜tool▁calls▁begin｜>|functools|Action:)"
)
_CLOSE = (
    r"(?:</tool_call>|<\|/tool_call\|>|</tools>|</toolcall>|</function_call>|\[/TOOL_CALLS\]"
    r"|<\|END_ACTION\|>|<\|eom_id\|>|<｜tool▁call▁end｜>|<｜tool▁calls▁end｜>)"
)
_FENCE = r"```[ \t]*\w*"
# What may stand between the start of a line (or the previous call) and a call.
_BEFORE_CALL = re.compile(rf"(?:{_OPEN}|{_CLOSE}|{_FENCE}|[\s,;])*")
_TAGGED = re.compile(rf"{_OPEN}\s*(?:{_FENCE}\s*)?$")
_WRAP_LEFT = re.compile(rf"(?:(?:{_OPEN}|{_FENCE})\s*)+$")
_WRAP_RIGHT = re.compile(rf"(?:\s*{_CLOSE})+")
_WRAP_RIGHT_FENCED = re.compile(rf"(?:\s*(?:{_CLOSE}|```))+")

# A whole reply in call tags although no tools were offered: show what is inside.
_TAGGED_JSON = re.compile(rf"^{_OPEN}\s*([{{\[].*[}}\]])\s*{_CLOSE}*\s*$", re.DOTALL)

# Calls that are not a JSON object carrying its own name.
_XML_CALL = re.compile(r"<function=([\w.\-]+)>(.*?)</function>", re.DOTALL)
_XML_PARAM = re.compile(r"<parameter=([\w.\-]+)>(.*?)</parameter>", re.DOTALL)
_NAMED_CALL = re.compile(
    r"(?:\[TOOL_CALLS\]\s*([\w.\-]+)(?:\[CALL_ID\]\w+)?(?:\[ARGS\])?"  # Mistral v13
    r"|<｜tool▁call▁begin｜>(?:function<｜tool▁sep｜>)?([\w.\-]+)(?:<｜tool▁sep｜>)?"  # DeepSeek
    r"\s*(?:```json)?)\s*(?=\{)"
)

# Where any of the above, or a JSON value, could begin.
_CALL_START = re.compile(r"<function=|<｜tool▁call▁begin｜>|[\[{]")

# Tools models invent to "send" their answer.
_REPLY_TOOLS = frozenset(
    "answer final_answer finalanswer respond response reply say message chat "
    "send_message direct_answer directly_answer text output".split()
)

# Tags some models copy from the tool results in their prompt around an answer.
_NOISE_TAGS = ("<tool_response>", "</tool_response>")

# First keys of a JSON object that could be a call; any other key rules it out.
_CALL_KEYS = ("name", "tool_name", "type", "function", "arguments", "parameters", "id")

_THINK_PAIRS = (
    ("<think>", "</think>"),
    ("<thinking>", "</thinking>"),
    ("<|START_THINKING|>", "<|END_THINKING|>"),
)

_END_TOKENS = (
    "<|im_end|>",
    "<|eot_id|>",
    "<|eom_id|>",
    "<|end|>",
    "<|endoftext|>",
    "<|end_of_text|>",
    "<end_of_turn>",
    "<｜end▁of▁sentence｜>",
    "</s>",
)

# strict=False: small models put literal newlines inside JSON strings.
_DECODER = json.JSONDecoder(strict=False)


# ── Parsing a complete text ─────────────────────────────────────────────────


_ESCAPE = re.compile(r"\\(u[0-9a-fA-F]{4}|.)", re.DOTALL)


def _decode(text: str, start: int) -> tuple[Any, int]:
    """(value, end) of the JSON value at *start*; ValueError if there is none.

    Also reads Windows paths written with single backslashes ("C:\\Users\\me" with
    only one each), which are invalid JSON but common from small models.
    """
    try:
        return _DECODER.raw_decode(text, start)
    except json.JSONDecodeError as exc:
        if "escape" not in exc.msg:
            raise
    added: list[int] = []  # where backslashes were inserted, in the repaired text

    def repair(match: re.Match[str]) -> str:
        if match[1][0] in '"\\/bfnrt' or len(match[1]) == 5:
            return match[0]
        added.append(match.start() + len(added))
        return "\\" + match[0]

    value, end = _DECODER.raw_decode(_ESCAPE.sub(repair, text[start:]))
    return value, start + end - sum(1 for at in added if at < end)


def _arguments(text: str) -> dict[str, Any] | None:
    """Arguments given as a string: JSON, or a Python dict as some models write."""
    for read in (lambda t: _decode(t, 0)[0], ast.literal_eval):
        try:
            value = read(text.strip())
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            continue
        if isinstance(value, dict) and all(isinstance(k, str) for k in value):
            return value
    return None


def _offered(tools: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Name → parameter schemas of the tools offered on this request."""
    found: dict[str, dict[str, Any]] = {}
    for tool in tools or []:
        fn = tool.get("function") if isinstance(tool, dict) else None
        name = fn.get("name") if isinstance(fn, dict) else None
        if isinstance(name, str) and name:
            params = fn.get("parameters")
            props = params.get("properties") if isinstance(params, dict) else None
            found[name] = props if isinstance(props, dict) else {}
    return found


def _read_call(obj: Any) -> tuple[str, Any] | None:
    """(name, arguments) of a JSON object shaped like a call; arguments None if absent."""
    if not isinstance(obj, dict):
        return None
    inner = obj.get("function")
    if isinstance(inner, dict):  # OpenAI shape: {"type": "function", "function": {...}}
        return _read_call(inner)
    name = obj.get("name") or obj.get("tool_name") or inner
    if not isinstance(name, str) or not name:
        return None
    args = obj.get("arguments", obj.get("parameters"))
    if isinstance(args, str):
        parsed = _arguments(args)
        args = args if parsed is None else parsed
    return name, args


def _xml_arguments(body: str, schema: dict[str, Any]) -> dict[str, Any] | None:
    """Arguments of a ``<function=name>`` call: a JSON object or ``<parameter=…>`` tags."""
    text = body.strip()
    if text.startswith("{"):
        try:
            value = json.loads(text, strict=False)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None
    args: dict[str, Any] = {}
    for key, raw in _XML_PARAM.findall(body):
        value = raw.removeprefix("\n").removesuffix("\n")
        spec = schema.get(key)
        kind = spec.get("type", "string") if isinstance(spec, dict) else "string"
        if kind != "string":  # numbers, booleans and lists are written as text
            try:
                value = json.loads(value)
            except ValueError:
                pass
        args[key] = value
    return args if args or not text else None


def parse_text_tool_calls(
    content: str, tools: list[dict[str, Any]] | None
) -> tuple[list[ToolCall], str] | None:
    """Tool calls a model wrote into its reply text instead of the tool-call field.

    Strict on purpose. Bare JSON counts only when it stands on its own line,
    names one of the *tools* offered on this request and has an arguments
    object, so JSON that is part of an answer is never mistaken for a call.
    Inside an explicit tool-call tag any name counts: the tool loop then tells
    the model the tool is unknown. A call that was cut off is never returned.
    Returns ``(calls, remaining_text)``, or None when there are none.
    """
    offered = _offered(tools)
    if not offered or not content:
        return None
    calls: list[ToolCall] = []
    spans: list[tuple[int, int]] = []

    def add(found: list[tuple[str, dict[str, Any]]], start: int, end: int) -> None:
        for name, args in found:
            calls.append(ToolCall(id=f"call_{uuid.uuid4().hex[:12]}", name=name, arguments=args))
        if spans and _BEFORE_CALL.fullmatch(content[spans[-1][1] : start]):
            spans[-1] = (spans[-1][0], end)  # only tags or separators in between
        else:
            spans.append((start, end))

    pos = 0
    last_end = 0  # end of the previous call: more calls may follow on its line
    tagged = False
    while match := _CALL_START.search(content, pos):
        start = match.start()
        line = max(content.rfind("\n", 0, start) + 1, last_end)
        before = content[line:start]
        if not _BEFORE_CALL.fullmatch(before):
            pos = start + 1
            continue

        if xml := _XML_CALL.match(content, start):
            args = _xml_arguments(xml[2], offered.get(xml[1], {}))
            if args is not None:
                add([(xml[1], args)], start, xml.end())
                last_end = xml.end()
            pos = xml.end()
            continue

        if named := _NAMED_CALL.match(content, start):
            try:
                args, end = _decode(content, named.end())
            except ValueError:
                pos = named.end()
                continue
            add([(named[1] or named[2], args)], start, end)
            pos = last_end = end
            continue

        try:
            value, end = _decode(content, start)
        except ValueError:
            pos = start + 1
            continue
        # A tag covers every call up to the next ordinary text.
        follows = bool(spans) and _BEFORE_CALL.fullmatch(content[last_end:start])
        tagged = bool(_TAGGED.search(content[max(0, start - 64) : start])) or bool(
            tagged and follows
        )
        items = value if isinstance(value, list) else [value]
        found: list[tuple[str, dict[str, Any]]] = []
        for item in items:
            call = _read_call(item)
            if call is None:
                break
            name, args = call
            if args is None and tagged:
                args = {}
            if not isinstance(args, dict) or not (tagged or name in offered):
                break
            found.append((name, args))
        if found and len(found) == len(items):
            add(found, start, end)
            last_end = end
        pos = end

    if not calls:
        return None
    remaining = content
    for start, end in reversed(spans):
        left = _WRAP_LEFT.search(remaining[:start])
        # DeepSeek opens its fence after the tool name, inside the span.
        fenced = bool(left and "```" in left[0]) or remaining.startswith(
            "<｜tool▁call▁begin｜>", start
        )
        right = (_WRAP_RIGHT_FENCED if fenced else _WRAP_RIGHT).match(remaining, end)
        remaining = (
            remaining[: left.start() if left else start]
            + remaining[right.end() if right else end :]
        )
    return calls, remaining.strip()


def drop_empty_arguments(calls: list[ToolCall], tools: list[dict[str, Any]] | None) -> None:
    """Remove ``"end_line": "None"`` and the like from *calls*, in place.

    llama3.2 fills optional numbers it does not want with the word "None", which
    made every file read fail. Text arguments are never touched.
    """
    offered = _offered(tools)
    for call in calls:
        schema = offered.get(call.name, {})
        for key, value in list(call.arguments.items()):
            spec = schema.get(key)
            kind = spec.get("type") if isinstance(spec, dict) else None
            if kind in ("integer", "number", "boolean") and (
                value is None
                or (isinstance(value, str) and value.strip().lower() in ("", "none", "null"))
            ):
                del call.arguments[key]


#: Arguments that become file contents.
_FILE_TEXT_ARGS = {"write_file": ("content",), "edit_file": ("old_string", "new_string")}
# A single backslash-n is ordinary text in these: LaTeX commands and Windows paths.
_BACKSLASH_FILES = (".tex", ".bat", ".cmd", ".ps1")
_ESCAPED = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "'": "'", "\\": "\\"}


def _unescape_file_text(text: str) -> str | None:
    """*text* with one level of escaping removed, or None if it was not double-escaped.

    Some models (LFM2 among them) send a whole file as one line, with a backslash
    and an ``n`` where every line break belongs. It is only that when there is no
    real line break at all and such a pair sits *outside* a quoted string: in
    ``print("a\\nb")`` it is the program's own text, and stays as it is.
    """
    if "\n" in text or "\\n" not in text:
        return None
    out: list[str] = []
    quote = ""  # the quote of the one-line string literal being read
    triple = ""  # the triple quote being read (a docstring spans lines)
    broke_line = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            pair = text[i + 1]
            if quote or pair not in _ESCAPED:  # part of the file's own text
                out.append(text[i : i + 2])
            else:
                out.append(_ESCAPED[pair])
                broke_line = broke_line or (pair == "n" and not triple)
            i += 2
            continue
        if text.startswith(('"""', "'''"), i) and not quote and triple in ("", text[i : i + 3]):
            triple = "" if triple else text[i : i + 3]
            out.append(text[i : i + 3])
            i += 3
            continue
        if not triple and ch in "\"'":
            if quote == ch:
                quote = ""
            elif not quote and not (ch == "'" and i and text[i - 1].isalnum()):  # not "don't"
                quote = ch
        out.append(ch)
        i += 1
    return "".join(out) if broke_line else None


def restore_line_breaks(calls: list[ToolCall]) -> None:
    """Give file contents sent as one escaped line their line breaks back, in place."""
    for call in calls:
        path = str(call.arguments.get("file_path", "")).lower()
        if path.endswith(_BACKSLASH_FILES):
            continue
        for key in _FILE_TEXT_ARGS.get(call.name, ()):
            value = call.arguments.get(key)
            if isinstance(value, str) and (fixed := _unescape_file_text(value)) is not None:
                call.arguments[key] = fixed


def unwrap_reply(content: str, tools: list[dict[str, Any]] | None) -> str | None:
    """The answer inside a call to an invented reply tool, or None.

    ``{"name": "answer", "arguments": {"text": "Hello!"}}`` is the model talking
    to the user through a tool that does not exist. It is unwrapped only when it
    is the whole reply, the tool was not offered, and it carries one string.
    """
    left = _BEFORE_CALL.match(content)
    start = left.end() if left else 0
    if content[start : start + 1] not in ("{", "["):
        return None
    try:
        value, end = _decode(content, start)
    except ValueError:
        return None
    if not re.fullmatch(rf"(?:\s|{_CLOSE}|```)*", content[end:]):
        return None
    if isinstance(value, list):
        if len(value) != 1:
            return None
        value = value[0]
    call = _read_call(value)
    if call is None or call[0] in _offered(tools):
        return None
    if call[0].lower().replace("-", "_") not in _REPLY_TOOLS:
        return None
    args = call[1]
    if isinstance(args, dict) and len(args) == 1:
        args = next(iter(args.values()))
    return args if isinstance(args, str) and args.strip() else None


# ── Streaming ───────────────────────────────────────────────────────────────

_WAIT, _HOLD, _PASS, _PASS_JSON, _PASS_FENCE = "wait", "hold", "pass", "json", "fence"


class ReplyCleaner:
    """Cleans one reply. ``feed`` returns text that is safe to show; ``finish`` the rest.

    After ``finish``, ``calls`` holds the tool calls the model wrote as text.
    ``starts_in_thinking`` is for models whose prompt already opened the think
    block, so only ``</think>`` appears in the reply; ``orphan_think_close``
    reports that this happened, so the caller can set it for the next reply.
    """

    def __init__(
        self, tools: list[dict[str, Any]] | None, *, starts_in_thinking: bool = False
    ) -> None:
        self.calls: list[ToolCall] = []
        self.orphan_think_close = False
        self._tools = tools
        self._starts_in_thinking = starts_in_thinking
        self._starting = True  # still deciding whether the reply opens with thinking
        self._think_close = ""  # closing tag being waited for
        self._trim = True  # drop blank space before the answer and after a think block
        self._buf = ""  # text not yet passed on
        self._line_start = True  # only blanks passed on since the last newline
        self._mode = _PASS
        self._fence = ""
        self._depth = 0  # inside a JSON value that is not a call
        self._in_string = self._escaped = False
        self._decoded_at = 0
        self._shown = False  # something visible was already passed on
        self._tail = ""  # passed on, but may be a trailing end token
        self._saw_s_tag = False
        self._recent = ""  # last characters passed on, to see a split "<s>"

    # ── Public ──

    def feed(self, text: str) -> str:
        self._buf += text
        if self._starting and not self._skip_thinking(final=False):
            return ""
        return self._release(self._scan())

    def finish(self, *, parse_calls: bool = True) -> str:
        """The rest of the reply. Without *parse_calls* a written-out call stays text."""
        out = ""
        if self._starting:
            self._skip_thinking(final=True)
            out = self._scan()
        held = self._buf
        self._buf = ""
        if held:
            body = self._strip_end_tokens(held)
            visible = self._shown or bool(out.strip())
            answer = None if visible else unwrap_reply(body, self._tools)
            parsed = None
            if answer is None and parse_calls and self._mode in (_PASS, _HOLD):
                parsed = parse_text_tool_calls(body, self._tools)
            if answer is not None:
                held = answer
            elif parsed:
                self.calls, held = parsed
            elif not self._tools:
                held = _TAGGED_JSON.sub(r"\1", held)
            out += held
        return self._strip_end_tokens(self._tail + out)

    # ── Thinking ──

    def _skip_thinking(self, *, final: bool) -> bool:
        """Drop a leading think block from the buffer. True once the answer starts."""
        text = self._buf.lstrip()
        if not self._think_close:
            for opener, closer in _THINK_PAIRS:
                if text.startswith(opener):
                    self._think_close = closer
                    break
            else:
                if self._starts_in_thinking or "</think>" in text:
                    return self._skip_to_orphan_close(final)
                if not final and any(o.startswith(text) for o, _ in _THINK_PAIRS):
                    return False  # nothing yet, or a partial tag
                self._starting = False
                return True
        end = self._buf.find(self._think_close)
        if end >= 0:
            self._buf = self._buf[end + len(self._think_close) :]
            self._trim = True
        elif final:
            # Never closed: thinking that was cut off, unless the answer is
            # simply talking about the tag ("<think> is a tag that …").
            after = text.split(">", 1)[1]
            if after[:1] in ("", "\n", "\r"):
                self._buf = ""
        else:
            return False
        self._starting = False
        return True

    def _skip_to_orphan_close(self, final: bool) -> bool:
        at = self._buf.find("</think>")
        if at < 0 and not final:
            return False
        before = self._buf[:at]
        if at >= 0 and before.count("```") % 2 == 0 and not before.endswith("`"):
            self._buf = self._buf[at + len("</think>") :]
            self._trim = True
            self.orphan_think_close = True
        self._starting = False
        return True

    # ── Tool calls ──

    def _scan(self) -> str:
        """Move text that cannot be a tool call out of the buffer."""
        out = ""
        while self._buf:
            if self._trim:
                self._buf = self._buf.lstrip()
                self._trim = not self._buf
                continue
            if self._mode is _HOLD:
                break
            if self._mode is _PASS_JSON:
                out += self._take(self._json_length())
                continue
            if self._line_start:
                blank = len(self._buf) - len(self._buf.lstrip())
                if blank:
                    out += self._take(blank)
                    continue
                noise = next((t for t in _NOISE_TAGS if self._buf.startswith(t)), None)
                if self._mode is _PASS and noise:
                    self._buf = self._buf[len(noise) :]
                    self._trim = True
                    continue
                if self._mode is _PASS and self._buf.startswith("</think>"):
                    # Too late to take back the thinking already shown, but the
                    # caller can handle the next reply of this model.
                    self._buf = self._buf[len("</think>") :]
                    self._trim = True
                    self.orphan_think_close = True
                    continue
                verdict = self._fence_line() if self._mode is _PASS_FENCE else self._classify()
                if verdict is _WAIT:
                    break
                if verdict is _HOLD:
                    self._mode = _HOLD
                    break
                if verdict is _PASS_JSON:
                    self._mode, self._depth = _PASS_JSON, 0
                    self._in_string = self._escaped = False
                    continue
                if verdict is _PASS_FENCE:
                    ticks = len(self._buf) - len(self._buf.lstrip("`"))
                    self._mode, self._fence = _PASS_FENCE, "`" * ticks
            newline = self._buf.find("\n")
            out += self._take(newline + 1 if newline >= 0 else len(self._buf))
        return out

    def _take(self, count: int) -> str:
        text, self._buf = self._buf[:count], self._buf[count:]
        self._decoded_at = 0
        last_line = text[text.rfind("\n") + 1 :]
        if last_line.strip():
            self._line_start = False
        elif "\n" in text:
            self._line_start = True
        if text.strip():
            self._shown = True
        return text

    def _fence_line(self) -> str:
        """Inside a code block: pass lines through and notice the closing fence."""
        line = self._buf.split("\n", 1)[0].rstrip()
        if line.strip("`"):
            return _PASS
        if "\n" not in self._buf:
            return _WAIT
        if len(line) >= len(self._fence):
            self._mode = _PASS
        return _PASS

    def _json_length(self) -> int:
        """Length of buffered text up to the end of the JSON value being passed through."""
        for i, ch in enumerate(self._buf):
            if self._escaped:
                self._escaped = False
            elif self._in_string:
                if ch == "\\":
                    self._escaped = True
                elif ch == '"':
                    self._in_string = False
            elif ch == '"':
                self._in_string = True
            elif ch in "{[":
                self._depth += 1
            elif ch in "}]":
                self._depth -= 1
                if self._depth <= 0:
                    self._mode = _PASS
                    return i + 1
        return len(self._buf)

    def _classify(self) -> str:
        """What the line at the start of the buffer is: text, or possibly a call."""
        text = self._buf
        for tag in (*_TAGS, *_NOISE_TAGS, _ACTION, "```", "</think>"):
            if len(text) < len(tag) and tag.startswith(text):
                return _WAIT
        if text.startswith(_TAGS):
            return _HOLD
        if text.startswith(_ACTION):
            body = text[len(_ACTION) :].lstrip()
            if not body or (len(body) < 3 and "```".startswith(body)):
                return _WAIT
            return _HOLD if body.startswith(("```", "[", "{")) else _PASS
        if text.startswith("```"):
            info, newline, body = text[3:].partition("\n")
            kind = info.strip().lower()
            if not any(k.startswith(kind) for k in ("json", "tool_call", "tool_code")):
                return _PASS_FENCE
            body = body.lstrip()
            if not newline or not body:
                return _WAIT
            if body.startswith(_TAGS):
                return _HOLD
            if body[0] not in "{[":
                return _PASS_FENCE
            verdict = self._classify_json(body)
            return _PASS_FENCE if verdict in (_PASS, _PASS_JSON) else verdict
        if text[0] in "{[":
            return self._classify_json(text)
        return _PASS

    def _classify_json(self, text: str) -> str:
        inner = text
        if inner[0] == "[":
            inner = inner[1:].lstrip()
            if not inner:
                return _WAIT
            if inner[0] != "{":
                return _PASS  # a Markdown link, a list of values, …
        inner = inner[1:].lstrip()
        if not inner:
            return _WAIT
        if inner[0] != '"':
            return _PASS  # code, not JSON
        key, closed, _ = inner[1:].partition('"')
        if not closed:
            return _WAIT if any(k.startswith(key) for k in _CALL_KEYS) else _PASS_JSON
        if key not in _CALL_KEYS:
            return _PASS_JSON
        # Try to read the value only when a bracket closed since the last try.
        fresh = self._buf[self._decoded_at :]
        self._decoded_at = len(self._buf)
        if "}" not in fresh and "]" not in fresh:
            return _WAIT
        try:
            _, end = _decode(text, 0)
        except ValueError:
            return _WAIT
        value = text[:end]
        if parse_text_tool_calls(value, self._tools):
            return _HOLD
        if not self._shown and unwrap_reply(value, self._tools) is not None:
            return _HOLD
        return _PASS_JSON

    # ── End tokens ──

    def _strip_end_tokens(self, text: str) -> str:
        self._saw_s_tag = self._saw_s_tag or "<s>" in self._recent + text
        while True:
            trimmed = text.rstrip()
            for token in _END_TOKENS:
                # "</s>" also closes HTML strikethrough.
                if trimmed.endswith(token) and not (token == "</s>" and self._saw_s_tag):
                    text = trimmed[: -len(token)]
                    break
            else:
                return text

    def _release(self, text: str) -> str:
        """Pass *text* on, keeping back an ending that may be an end token."""
        text = self._tail + text
        self._saw_s_tag = self._saw_s_tag or "<s>" in self._recent + text
        cut = len(text)
        while True:
            at = text.rfind("<", 0, cut)
            if at < 0:
                break
            rest = text[at:cut].rstrip()
            partial = cut == len(text) and any(t.startswith(rest) for t in _END_TOKENS)
            if not partial and rest not in _END_TOKENS:
                break
            cut = at
        self._tail = text[cut:]
        self._recent = (self._recent + text[:cut])[-2:]
        return text[:cut]
