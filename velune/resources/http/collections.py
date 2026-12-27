"""API collections: ordered, replayable groups of requests (VAIR A3).

A collection is a JSON document Velune reads and writes itself — no Postman
desktop application or cloud service is involved. Format ``velune-api-collection/1``::

    {
      "format": "velune-api-collection/1",
      "name": "aidly-auth",
      "description": "Sign-up and login checks",
      "environment": "development",          // optional default environment
      "auth": "aidly-dev-token",             // optional default credential reference
      "headers": {"Accept": "application/json"},
      "variables": {"email": "demo@example.com"},
      "requests": [
        {"id": "login", "name": "Log in", "method": "POST",
         "url": "{{base_url}}/auth/login",
         "body": {"json": {"email": "{{email}}", "password": "{{demo_password}}"}},
         "assertions": ["status == 200", "json data.token exists"],
         "extract": [{"var": "token", "json": "data.token", "secret": true}]}
      ]
    }

Rules:

* **No secrets in the file.** A header such as ``Authorization`` or ``Cookie``
  with a literal value is rejected: use ``"auth": "<credential reference>"`` or a
  ``{{secret_variable}}``. Values the file *extracts* at run time and marks
  ``secret`` live only in memory for that run.
* Everything in a collection is **untrusted data**. A collection cannot grant
  trust, add origins or bypass approval: running one is authorized against *all*
  of its requests together (see the connector), and each request is then
  checked by the network policy again when it connects.
* Assertions use the same compact lines or objects as ad-hoc requests.

Postman Collection v2.1 import/export is a **scoped subset**: requests (method,
URL, headers, raw / urlencoded / form-data text bodies), folders (flattened),
bearer and API-key auth that names a variable, and the variables of the collection and of one
environment. Scripts, tests, literal credentials and secret-looking variable values are
*not* imported; the importer lists what it skipped and which variables still need a value.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from velune.core.redaction import redact_secrets
from velune.resources.http.assertions import (
    Assertion,
    AssertionSyntaxError,
    parse_assertion,
)
from velune.resources.http.auth import valid_reference
from velune.resources.http.client import FORBIDDEN_HEADERS, METHODS
from velune.resources.http.environments import VAR_RE, references

FORMAT = "velune-api-collection/1"
POSTMAN_SCHEMA = "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"
MAX_FILE_BYTES = 1024 * 1024
MAX_STRING = 8192
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_VAR_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
#: Headers that carry credentials: never stored as literals in a collection file.
CREDENTIAL_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "x-api-key",
        "api-key",
        "x-auth-token",
        "x-access-token",
    }
)
_BODY_KINDS = ("json", "form", "text", "multipart")
_COLLECTION_KEYS = frozenset(
    {"format", "name", "description", "environment", "auth", "headers", "variables", "requests"}
)
_REQUEST_KEYS = frozenset(
    {
        "id",
        "name",
        "method",
        "url",
        "headers",
        "query",
        "body",
        "auth",
        "assertions",
        "extract",
        "timeout",
        "description",
    }
)


class CollectionError(ValueError):
    """A malformed collection (message is safe to show the model)."""


@dataclass(frozen=True, slots=True)
class CollectionRequest:
    id: str
    name: str
    method: str
    url: str
    headers: tuple[tuple[str, str], ...] = ()
    query: tuple[tuple[str, str], ...] = ()
    body: dict[str, Any] | None = None
    auth: str | None = None  # a credential reference, or "none" to send no credentials
    assertions: tuple[Assertion, ...] = ()
    extract: tuple[dict[str, Any], ...] = ()
    timeout: int | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class Collection:
    name: str
    description: str = ""
    environment: str | None = None
    auth: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    variables: tuple[tuple[str, str], ...] = ()
    requests: tuple[CollectionRequest, ...] = ()

    def request(self, request_id: str) -> CollectionRequest | None:
        return next((r for r in self.requests if r.id == request_id), None)


def valid_name(name: Any) -> bool:
    return isinstance(name, str) and bool(_NAME_RE.match(name))


def slugify(text: str, fallback: str = "request") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48].strip("-")
    return slug if slug and slug[0].isalnum() else fallback


def _text(value: Any, what: str, limit: int = MAX_STRING) -> str:
    if not isinstance(value, str):
        raise CollectionError(f"{what} must be text")
    if len(value) > limit:
        raise CollectionError(f"{what} is too long")
    return value


def _pairs(
    value: Any, what: str, *, headers: bool = False, repeat: bool = False
) -> tuple[tuple[str, str], ...]:
    """Names to values. With *repeat*, a list of values gives the name once for each."""
    if value is None:
        return ()
    if isinstance(value, dict):
        items = [
            (key, one)
            for key, val in value.items()
            for one in (val if repeat and isinstance(val, list) else [val])
        ]
    elif isinstance(value, list):
        items = []
        for entry in value:
            if not (isinstance(entry, (list, tuple)) and len(entry) == 2):
                raise CollectionError(f"{what} must be an object of names to values")
            items.append((entry[0], entry[1]))
    else:
        raise CollectionError(f"{what} must be an object of names to values")
    if len(items) > 64:
        raise CollectionError(f"{what} has too many entries")
    out = []
    for key, val in items:
        key = _text(key, f"a name in {what}", 128)
        val = _text(val if isinstance(val, str) else str(val), f"the value of '{key[:30]}'")
        if headers:
            lowered = key.lower()
            if lowered in FORBIDDEN_HEADERS:
                raise CollectionError(
                    f"the '{key}' header is set by the client and cannot be listed"
                )
            if lowered in CREDENTIAL_HEADERS and "{{" not in val:
                raise CollectionError(
                    f'the \'{key}\' header holds a literal credential. Use "auth": "<credential '
                    'reference>" or a {{secret_variable}} instead of storing it in the file'
                )
        out.append((key, val))
    return tuple(out)


def _body(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict) or len([k for k in value if k in _BODY_KINDS]) != 1:
        raise CollectionError("a body must have exactly one of: json, form, text, multipart")
    kind = next(k for k in value if k in _BODY_KINDS)
    extra = set(value) - {kind, "content_type"}
    if extra:
        raise CollectionError(f"unknown body field(s): {', '.join(sorted(extra)[:3])}")
    if kind == "json":
        if len(json.dumps(value["json"])) > 200_000:
            raise CollectionError("the JSON body is too large")
        return {"json": value["json"]}
    if kind in ("form", "multipart"):
        fields = value[kind]
        if not isinstance(fields, dict) or not all(isinstance(v, str) for v in fields.values()):
            raise CollectionError(f"a {kind} body is an object of text values")
        return {kind: dict(fields)}
    text = _text(value["text"], "the text body", 200_000)
    content_type = _text(value.get("content_type", ""), "content_type", 200)
    if not content_type:
        raise CollectionError("a text body needs a content_type")
    return {"text": text, "content_type": content_type}


def _extract(value: Any) -> tuple[dict[str, Any], ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > 20:
        raise CollectionError("extract must be a short list")
    out = []
    for item in value:
        if not isinstance(item, dict) or not _VAR_NAME.match(str(item.get("var", ""))):
            raise CollectionError("each extract rule needs a valid 'var' name")
        sources = [k for k in ("json", "header") if k in item]
        if len(sources) != 1:
            raise CollectionError("an extract rule needs exactly one of 'json' or 'header'")
        if sources[0] == "json":
            try:
                parse_assertion({"type": "json", "path": item["json"], "exists": True})
            except AssertionSyntaxError as exc:
                raise CollectionError(f"extract '{item['var']}': {exc}") from None
        out.append(
            {
                "var": item["var"],
                sources[0]: str(item[sources[0]]),
                "secret": bool(item.get("secret", False)),
            }
        )
    return tuple(out)


def parse_collection(data: Any, *, max_requests: int = 100) -> Collection:
    """Validate a collection document strictly; raises :class:`CollectionError`."""
    if not isinstance(data, dict):
        raise CollectionError("a collection must be a JSON object")
    if data.get("format") not in (None, FORMAT):
        raise CollectionError(f"unsupported collection format (expected '{FORMAT}')")
    unknown = sorted(set(data) - _COLLECTION_KEYS)
    if unknown:
        # A collection is data. It has no field that could add trust, origins or
        # permissions, and anything unrecognised is refused rather than ignored.
        raise CollectionError(f"unknown collection field(s): {', '.join(unknown[:5])}")
    name = data.get("name")
    if not valid_name(name):
        raise CollectionError("the collection 'name' must be lowercase letters, digits, '-' or '_'")
    raw_requests = data.get("requests")
    if not isinstance(raw_requests, list) or not raw_requests:
        raise CollectionError("a collection needs a non-empty 'requests' list")
    if len(raw_requests) > max_requests:
        raise CollectionError(f"too many requests (limit {max_requests})")
    auth = data.get("auth")
    if auth is not None and not valid_reference(auth):
        raise CollectionError("'auth' must be a credential reference")
    environment = data.get("environment")
    if environment is not None and not isinstance(environment, str):
        raise CollectionError("'environment' must be a name")
    variables = _pairs(data.get("variables"), "variables")
    for key, value in variables:
        if not _VAR_NAME.match(key):
            raise CollectionError(f"'{key[:30]}' is not a valid variable name")
        if "{{" in value:
            raise CollectionError(f"variable '{key}' contains '{{{{…}}}}'; values are literal")
    requests: list[CollectionRequest] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_requests, start=1):
        if not isinstance(raw, dict):
            raise CollectionError(f"request {index} must be an object")
        label = f"request {index}"
        unknown = sorted(set(raw) - _REQUEST_KEYS)
        if unknown:
            raise CollectionError(f"{label}: unknown field(s): {', '.join(unknown[:5])}")
        title = _text(raw.get("name", raw.get("id", label)), f"{label} name", 120)
        request_id = raw.get("id") or slugify(title, f"request-{index}")
        if not isinstance(request_id, str) or not _ID_RE.match(request_id):
            raise CollectionError(f"{label}: 'id' must be lowercase letters, digits, '-' or '_'")
        if request_id in seen:
            raise CollectionError(f"{label}: duplicate id '{request_id}'")
        seen.add(request_id)
        method = str(raw.get("method", "GET")).upper()
        if method not in METHODS:
            raise CollectionError(f"{label}: unsupported method '{method[:12]}'")
        url = _text(raw.get("url"), f"{label} url", 4096)
        if not url.strip():
            raise CollectionError(f"{label}: 'url' is required")
        req_auth = raw.get("auth")
        if req_auth is not None and req_auth != "none" and not valid_reference(req_auth):
            raise CollectionError(f"{label}: 'auth' must be a credential reference or \"none\"")
        timeout = raw.get("timeout")
        if timeout is not None and (
            not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= 300
        ):
            raise CollectionError(f"{label}: 'timeout' must be 1-300 seconds")
        try:
            assertions = tuple(parse_assertion(a) for a in (raw.get("assertions") or []))
        except AssertionSyntaxError as exc:
            raise CollectionError(f"{label}: {exc}") from None
        if len(assertions) > 50:
            raise CollectionError(f"{label}: too many assertions")
        try:
            body = _body(raw.get("body"))
            req_headers = _pairs(raw.get("headers"), f"{label} headers", headers=True)
            req_query = _pairs(raw.get("query"), f"{label} query", repeat=True)
            req_extract = _extract(raw.get("extract"))
        except CollectionError as exc:
            raise CollectionError(f"{label}: {exc}") from None
        requests.append(
            CollectionRequest(
                id=request_id,
                name=title,
                method=method,
                url=url,
                headers=req_headers,
                query=req_query,
                body=body,
                auth=req_auth,
                assertions=assertions,
                extract=req_extract,
                timeout=timeout,
                description=_text(raw.get("description", ""), f"{label} description", 500),
            )
        )
    return Collection(
        name=name,
        description=_text(data.get("description", ""), "description", 1000),
        environment=environment,
        auth=auth,
        headers=_pairs(data.get("headers"), "headers", headers=True),
        variables=variables,
        requests=tuple(requests),
    )


def _grouped(pairs: Iterable[tuple[str, str]]) -> dict[str, Any]:
    """*pairs* as an object; a repeated name (``tag=a&tag=b``) keeps every value in a list."""
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key not in out:
            out[key] = value
        elif isinstance(out[key], list):
            out[key].append(value)
        else:
            out[key] = [out[key], value]
    return out


def collection_to_dict(collection: Collection) -> dict[str, Any]:
    """The stable JSON form of *collection* (round-trips through :func:`parse_collection`)."""
    out: dict[str, Any] = {"format": FORMAT, "name": collection.name}
    if collection.description:
        out["description"] = collection.description
    if collection.environment:
        out["environment"] = collection.environment
    if collection.auth:
        out["auth"] = collection.auth
    if collection.headers:
        out["headers"] = dict(collection.headers)
    if collection.variables:
        out["variables"] = dict(collection.variables)
    requests = []
    for r in collection.requests:
        entry: dict[str, Any] = {"id": r.id, "name": r.name, "method": r.method, "url": r.url}
        if r.description:
            entry["description"] = r.description
        if r.headers:
            entry["headers"] = dict(r.headers)
        if r.query:
            entry["query"] = _grouped(r.query)
        if r.body:
            entry["body"] = r.body
        if r.auth:
            entry["auth"] = r.auth
        if r.assertions:
            entry["assertions"] = [a.to_dict() for a in r.assertions]
        if r.extract:
            entry["extract"] = list(r.extract)
        if r.timeout:
            entry["timeout"] = r.timeout
        requests.append(entry)
    out["requests"] = requests
    return out


def fingerprint(collection: Collection, *parts: str) -> str:
    """A stable digest of a collection plus extra context (environment, request id)."""
    canonical = json.dumps(collection_to_dict(collection), sort_keys=True, default=str)
    digest = hashlib.sha256(canonical.encode())
    for part in parts:
        digest.update(b"\x00" + part.encode())
    return digest.hexdigest()


# ── Storage ─────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class CollectionStore:
    """Collections kept as ``<workspace>/<dir>/<name>.json``."""

    root: Path
    max_requests: int = 100

    def path_for(self, name: str) -> Path:
        if not valid_name(name):
            raise CollectionError("a collection name is lowercase letters, digits, '-' or '_'")
        return self.root / f"{name}.json"

    def names(self) -> list[str]:
        try:
            return sorted(p.stem for p in self.root.glob("*.json") if valid_name(p.stem))
        except OSError:
            return []

    def load(self, name: str) -> Collection:
        path = self.path_for(name)
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            raise CollectionError(f"no collection named '{name}'") from None
        except OSError:
            raise CollectionError(f"the collection '{name}' could not be read") from None
        if size > MAX_FILE_BYTES:
            raise CollectionError("the collection file is too large")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise CollectionError(f"the collection '{name}' could not be read as JSON") from None
        return parse_collection(data, max_requests=self.max_requests)

    def save(self, collection: Collection, *, overwrite: bool = False) -> Path:
        path = self.path_for(collection.name)
        if path.exists() and not overwrite:
            raise CollectionError(f"a collection named '{collection.name}' already exists")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(collection_to_dict(collection), indent=2) + "\n", encoding="utf-8"
        )
        return path


# ── Postman v2.1 (a scoped subset) ──────────────────────────────────────────


@dataclass(slots=True)
class PostmanImport:
    collection: Collection
    skipped: list[str] = field(default_factory=list)
    #: Variables the requests use that the import could not fill in.
    needs: list[str] = field(default_factory=list)


#: Words in a variable or field name that say its value is a secret.
_SECRET_NAME = re.compile(
    r"(?i)passw(?:or)?d|passphrase|secret|token|api[_-]?key|credential|private[_-]?key"
)
_PATH_VARIABLE = re.compile(r"/:([A-Za-z_][A-Za-z0-9_-]*)(?=[/?#]|$)")


def is_postman(data: Any) -> bool:
    return isinstance(data, dict) and isinstance(data.get("info"), dict) and "item" in data


def _plain(value: Any) -> str:
    return "" if value is None else str(value)


def _entries(value: Any) -> list[dict[str, Any]]:
    """The switched-on, named entries of a Postman ``[{"key": …, "value": …}]`` list."""
    if not isinstance(value, list):
        return []
    return [
        e
        for e in value
        if isinstance(e, dict)
        and e.get("key")
        and not e.get("disabled")
        and e.get("enabled", True) is not False
    ]


def looks_secret(name: str, value: str) -> bool:
    """Whether *value* should not be written to a file in clear text."""
    literal = VAR_RE.sub("", value).strip()
    if not literal:
        return False
    named = bool(_SECRET_NAME.search(name)) and "{{" not in value and "://" not in value
    return named or redact_secrets(literal) != literal


def _postman_url(url: Any) -> tuple[str, list[tuple[str, str]]]:
    query: list[tuple[str, str]] = []
    if isinstance(url, dict):
        text = _plain(url.get("raw"))
        if not text:
            parts = {k: url[k] if isinstance(url.get(k), list) else [] for k in ("host", "path")}
            text = ".".join(map(_plain, parts["host"])) + "/" + "/".join(map(_plain, parts["path"]))
            text = text.strip("/")
            if url.get("protocol") and text:
                text = f"{url['protocol']}://{text}"
        if isinstance(url.get("query"), list):
            text = text.split("?", 1)[0]
            query = [(str(q["key"]), _plain(q.get("value"))) for q in _entries(url["query"])]
        values = {str(v["key"]): _plain(v.get("value")) for v in _entries(url.get("variable"))}
    else:
        text, values = _plain(url), {}

    def fill(match: re.Match[str]) -> str:
        name = match.group(1)
        value = values.get(name, "")
        if not value:
            return "/{{" + name + "}}"
        return "/" + (value if "{{" in value else quote(value, safe=""))

    return _PATH_VARIABLE.sub(fill, text), query


def _postman_auth(
    owner: dict[str, Any], where: str, skipped: list[str], inherited: tuple[str, str, str] | None
) -> tuple[str, str, str] | None:
    """What *owner*'s auth block sends, as ``(header or query, name, value)``.

    A folder or request without a block uses its parent's, as in Postman. Only an auth
    block that names a ``{{variable}}`` is kept: a literal credential never enters the file.
    """
    block = owner.get("auth")
    if not isinstance(block, dict):
        return inherited
    kind = _plain(block.get("type"))
    if kind in ("", "noauth"):
        return None
    raw = block.get(kind)
    values = raw if isinstance(raw, dict) else {e["key"]: e.get("value") for e in _entries(raw)}
    if kind == "bearer":
        sent = ("header", "Authorization", f"Bearer {_plain(values.get('token'))}")
    else:
        place = "query" if values.get("in") == "query" else "header"
        sent = (place, _plain(values.get("key")), _plain(values.get("value")))
    if kind in ("bearer", "apikey") and sent[1] and references(sent[2]):
        return sent
    skipped.append(f"{kind} {where} (configure a credential reference instead)")
    return None


# Only a complete, standalone status assertion is translated. Never run JavaScript.
_POSTMAN_STATUS = re.compile(
    r"""pm\.test\(\s*(?:"[^"\\\n]{0,200}"|'[^'\\\n]{0,200}')\s*,\s*"""
    r"(?:function\s*\(\s*\)|\(\s*\)\s*=>)\s*\{\s*"
    r"pm\.response\.to\.have\.status\(\s*([1-5][0-9]{2})\s*\);?\s*\}\s*\);?"
)


def _status_test(event: Any) -> str | None:
    if not isinstance(event, dict) or event.get("listen") != "test" or event.get("disabled"):
        return None
    script = event.get("script")
    code = script.get("exec") if isinstance(script, dict) else None
    if isinstance(code, list) and all(isinstance(line, str) for line in code):
        code = "\n".join(code)
    if (
        isinstance(code, str)
        and len(code) <= 2000
        and (match := _POSTMAN_STATUS.fullmatch(code.strip()))
    ):
        return f"status == {match.group(1)}"
    return None


def _flatten(
    items: Any,
    prefix: str,
    out: list[tuple[str, dict[str, Any], tuple[str, str, str] | None]],
    skipped: list[str],
    auth: tuple[str, str, str] | None,
) -> None:
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        title = f"{prefix}{item.get('name') or 'request'}"
        is_folder = isinstance(item.get("item"), list)
        request = item.get("request")
        if isinstance(request, str):  # Postman's short form of a GET
            request = {"url": request}
        if not is_folder and not isinstance(request, dict):
            continue
        events = item.get("event") or []
        checks = [_status_test(event) for event in events] if isinstance(events, list) else [None]
        if events and (is_folder or None in checks):
            skipped.append(f"scripts on '{title}' (scripts are never executed)")
        own = _postman_auth(item if is_folder else request, f"auth on '{title}'", skipped, auth)
        if is_folder:
            _flatten(item["item"], f"{title} / ", out, skipped, own)
        else:
            request = {**request, "_status_checks": [check for check in checks if check]}
            out.append((title, request, own))


def _postman_variables(entries: list[dict[str, Any]], skipped: list[str]) -> dict[str, str]:
    """Usable variables: references to each other are filled in, secrets are left out."""
    known: dict[str, str] = {}
    for entry in entries:
        name, value = str(entry["key"]), _plain(entry.get("value"))
        if not _VAR_NAME.match(name):
            skipped.append(f"variable '{name[:40]}' (its name is not usable here)")
        elif value and (entry.get("type") == "secret" or looks_secret(name, value)):
            known.pop(name, None)
            skipped.append(
                f"the value of variable '{name}' (it looks secret; save it with /resource "
                "configure http and name it under secret_variables)"
            )
        elif value:
            known[name] = value[:MAX_STRING]
    for _ in range(5):  # a variable may be built from others, a few levels deep
        for name, value in known.items():
            filled = VAR_RE.sub(lambda m: known.get(m.group(1), m.group(0)), value)
            known[name] = filled[:MAX_STRING]
    for name in [n for n, v in known.items() if "{{" in v]:
        skipped.append(f"variable '{name}' (its value uses a variable that has no value)")
        del known[name]
    return known


def _without_secrets(value: Any, name: str, where: str, skipped: list[str]) -> Any:
    """*value* with every literal secret replaced by a ``{{variable}}`` or masked."""
    if isinstance(value, dict):
        return {k: _without_secrets(v, str(k), where, skipped) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_secrets(v, name, where, skipped) for v in value]
    if not isinstance(value, str) or not looks_secret(name, value):
        return value
    if _SECRET_NAME.search(name) and _VAR_NAME.match(name):
        skipped.append(f"the literal '{name}' value {where} (now the variable {{{{{name}}}}})")
        return "{{" + name + "}}"
    skipped.append(f"a literal secret {where}")
    return redact_secrets(value)


def from_postman(
    data: Any,
    *,
    name: str | None = None,
    max_requests: int = 100,
    environment: Any = None,
    keep_literals: bool = True,
) -> PostmanImport:
    """Convert a Postman Collection v2.1 document (supported subset) into a collection.

    *environment* is a Postman environment document; its variables win over the collection's.
    ``keep_literals=False`` also takes secret-looking literals out of the requests, for a
    collection that comes from Postman's cloud and was not in the workspace before.
    """
    if isinstance(data, dict) and isinstance(data.get("collection"), dict):
        data = data["collection"]
    if not isinstance(data, dict) or not isinstance(data.get("item"), list):
        raise CollectionError("this does not look like a Postman Collection v2.1 file")
    info = data["info"] if isinstance(data.get("info"), dict) else {}
    schema = str(info.get("schema", ""))
    if schema and "v2.1" not in schema and "v2.0" not in schema:
        raise CollectionError("only Postman Collection v2.0/v2.1 files can be imported")
    skipped: list[str] = []
    flat: list[tuple[str, dict[str, Any], tuple[str, str, str] | None]] = []
    if data.get("event"):
        skipped.append("collection-level scripts")
    auth = _postman_auth(data, "collection-level auth", skipped, None)
    _flatten(data["item"], "", flat, skipped, auth)
    requests: list[dict[str, Any]] = []
    used: set[str] = set()
    for index, (title, req, auth) in enumerate(flat[:max_requests], start=1):
        entry = _postman_request(title, req, auth, skipped)
        if entry is not None:
            if req.get("_status_checks"):
                entry["assertions"] = req["_status_checks"]
            entry["id"] = _unique(slugify(title, f"request-{index}"), used)
            if not keep_literals:
                for part in ("url", "headers", "query", "body"):
                    if part in entry:
                        entry[part] = _without_secrets(entry[part], part, f"in '{title}'", skipped)
            requests.append(entry)
    if not requests:
        raise CollectionError("the Postman collection has no requests that can be imported")
    if len(flat) > max_requests:
        skipped.append(f"{len(flat) - max_requests} request(s) beyond the limit of {max_requests}")
    entries = _entries(data.get("variable"))
    if environment is not None:
        if isinstance(environment, dict) and isinstance(environment.get("environment"), dict):
            environment = environment["environment"]
        values = environment.get("values") if isinstance(environment, dict) else None
        if not isinstance(values, list):
            raise CollectionError("this does not look like a Postman environment file")
        entries = entries + _entries(values)
    variables = _postman_variables(entries, skipped)
    description = info.get("description", "")
    document: dict[str, Any] = {
        "format": FORMAT,
        "name": name or slugify(str(info.get("name", "imported")), "imported"),
        "description": description[:1000] if isinstance(description, str) else "",
        "requests": requests,
    }
    if variables:
        document["variables"] = variables
    collection = parse_collection(document, max_requests=max_requests)
    wanted = references(json.dumps(requests))
    return PostmanImport(collection, skipped, [n for n in wanted if n not in variables])


def _postman_request(
    title: str, req: dict[str, Any], auth: tuple[str, str, str] | None, skipped: list[str]
) -> dict[str, Any] | None:
    """One request in Velune's format, or None (reported in *skipped*) when it has no equivalent."""
    method = _plain(req.get("method") or "GET").upper()
    url, query = _postman_url(req.get("url"))
    if method not in METHODS or not url.strip():
        why = "it has no URL" if method in METHODS else f"method {method[:12]} is not supported"
        skipped.append(f"request '{title}' ({why})")
        return None
    headers: dict[str, str] = {}
    for h in _entries(req.get("header")):
        key, value = str(h["key"]), _plain(h.get("value"))
        if key.lower() in CREDENTIAL_HEADERS and "{{" not in value:
            skipped.append(f"literal '{key}' header on '{title}' (use a credential reference)")
        elif key.lower() not in FORBIDDEN_HEADERS:
            headers[key] = value
    if auth is not None:
        place, key, value = auth
        if place == "query":
            query.append((key, value))
        elif _header(headers, key) is None:
            headers[key] = value
    entry: dict[str, Any] = {"name": title[:120], "method": method, "url": url}
    if headers:
        entry["headers"] = headers
    if query:
        entry["query"] = _grouped(query)
    if body := _postman_body(req.get("body"), headers, skipped, title):
        entry["body"] = body
    return entry


def _header(headers: dict[str, str], name: str) -> str | None:
    return next((v for k, v in headers.items() if k.lower() == name.lower()), None)


def _unique(slug: str, used: set[str]) -> str:
    candidate, counter = slug, 2
    while candidate in used:
        candidate = f"{slug[:44]}-{counter}"
        counter += 1
    used.add(candidate)
    return candidate


def _postman_body(
    body: Any, headers: dict[str, str], skipped: list[str], title: str
) -> dict[str, Any] | None:
    if not isinstance(body, dict) or not body.get("mode") or body.get("mode") == "none":
        return None
    mode = body["mode"]
    if mode == "raw":
        raw = _plain(body.get("raw"))
        options = body.get("options")
        options = options.get("raw") if isinstance(options, dict) else None
        language = options.get("language") if isinstance(options, dict) else None
        sent_type = _header(headers, "Content-Type")
        if language == "json" or (sent_type or "").lower().startswith("application/json"):
            sent_type = sent_type or "application/json"
            try:
                return {"json": json.loads(raw)}
            except ValueError:
                pass  # {"id": {{id}}} is not valid JSON until the variable is filled in
        return {"text": raw, "content_type": sent_type or "text/plain"}
    if mode in ("urlencoded", "formdata"):
        fields: dict[str, str] = {}
        for entry in _entries(body.get(mode)):
            key = str(entry["key"])
            if entry.get("type") == "file":
                skipped.append(f"file field '{key}' on '{title}' (file uploads are not imported)")
                continue
            if key in fields:
                skipped.append(f"a repeated '{key}' form field on '{title}' (the last one is kept)")
            fields[key] = _plain(entry.get("value"))
        return {"form" if mode == "urlencoded" else "multipart": fields} if fields else None
    skipped.append(f"'{mode}' body on '{title}'")
    return None


def to_postman(collection: Collection) -> dict[str, Any]:
    """Export as Postman Collection v2.1 (lossy: assertions and extraction are not exported)."""
    items = []
    for r in collection.requests:
        headers = [{"key": k, "value": v} for k, v in (*collection.headers, *r.headers)]
        query = [{"key": k, "value": v} for k, v in r.query]
        raw_url = r.url + ("?" + "&".join(f"{k}={v}" for k, v in r.query) if r.query else "")
        request: dict[str, Any] = {
            "method": r.method,
            "header": headers,
            "url": {"raw": raw_url, "query": query} if query else {"raw": raw_url},
        }
        if r.body:
            if "json" in r.body:
                request["body"] = {
                    "mode": "raw",
                    "raw": json.dumps(r.body["json"], indent=2),
                    "options": {"raw": {"language": "json"}},
                }
            elif "text" in r.body:
                request["body"] = {"mode": "raw", "raw": r.body["text"]}
            else:
                mode = "urlencoded" if "form" in r.body else "formdata"
                fields = r.body.get("form") or r.body.get("multipart") or {}
                request["body"] = {
                    mode: [{"key": k, "value": v} for k, v in fields.items()],
                    "mode": mode,
                }
        items.append({"name": r.name, "request": request})
    return {
        "info": {
            "name": collection.name,
            "description": collection.description,
            "schema": POSTMAN_SCHEMA,
        },
        "item": items,
        "variable": [{"key": k, "value": v} for k, v in collection.variables],
    }
