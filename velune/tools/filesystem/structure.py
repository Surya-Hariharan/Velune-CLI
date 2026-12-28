"""Bounded structural inspection for read_file. No document values are rendered."""

from __future__ import annotations

import csv
import io
import json
from itertools import islice
from pathlib import Path
from typing import Any

_MAX_BYTES = 256 * 1024
_MAX_FIELDS = 32


def _names(items: Any) -> list[str]:
    return [str(key)[:100] for key in islice(items, _MAX_FIELDS)]


def _shape(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return {"type": "object", "count": len(value), "fields": _names(value)}
    if isinstance(value, list):
        result: dict[str, Any] = {"type": "array", "count": len(value)}
        if value and isinstance(value[0], dict):
            result["first_item_fields"] = _names(value[0])
        return result
    return {"type": "scalar"}


def _xml_shape(text: str) -> dict[str, Any]:
    from xml.parsers import expat

    parser = expat.ParserCreate()
    depth = 0
    children: dict[str, None] = {}
    result: dict[str, Any] = {"count": 0}

    def reject_doctype(*args: Any) -> None:
        raise ValueError("XML document types are unsupported.")

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal depth
        if depth == 0:
            result.update(root=tag[:100], attributes=_names(attrs))
        elif depth == 1:
            result["count"] += 1
            if len(children) < _MAX_FIELDS:
                children[tag] = None
        depth += 1

    def end(tag: str) -> None:
        nonlocal depth
        depth -= 1

    parser.StartDoctypeDeclHandler = reject_doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(text, True)
    except expat.ExpatError:
        raise ValueError("Invalid XML.") from None
    return {**result, "children": _names(children)}


def describe_file(path: Path) -> str:
    """Read one small UTF-8 document. Parser errors must not echo input excerpts."""
    fmt = path.suffix.lower().lstrip(".")
    if fmt not in {"json", "yaml", "yml", "xml", "csv"}:
        raise ValueError("structure_only supports JSON, YAML, XML and CSV files.")
    with path.open("rb") as handle:
        data = handle.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("Structural inspection is limited to 256 KiB.")
    try:
        text = data.decode("utf-8-sig")
        if fmt == "json":
            shape = _shape(json.loads(text))
        elif fmt in {"yaml", "yml"}:
            import yaml

            try:
                # Reject alias expansion before construction (including merge keys).
                if any(isinstance(token, yaml.tokens.AliasToken) for token in yaml.scan(text)):
                    raise ValueError("YAML aliases are unsupported.")
                shape = _shape(yaml.safe_load(text))
            except yaml.YAMLError:
                raise ValueError("Invalid YAML.") from None
        elif fmt == "xml":
            shape = _xml_shape(text)
        else:
            rows = csv.reader(io.StringIO(text, newline=""), strict=True)
            header = next(rows, [])
            shape = {
                "columns": _names(header),
                "column_count": len(header),
                "row_count": sum(1 for row in rows if row),
            }
    except (ValueError, RecursionError, OverflowError, csv.Error):
        raise ValueError(
            f"Cannot inspect this {fmt.upper()} document. Check format and UTF-8 encoding."
        ) from None
    return json.dumps({"format": fmt, **shape}, ensure_ascii=False)
