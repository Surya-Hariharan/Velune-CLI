"""The ``postman`` connector: the user's own Postman workspaces, read through Postman's API.

The desktop application offers no interface to other programs, so its collections are read
from Postman's cloud with the user's API key (``/resource configure postman``).

* Postman is contacted only when an operation runs, never at startup, and only at
  ``api.getpostman.com``. Redirects are not followed, so the key goes nowhere else.
* The key lives in the encrypted keystore and is never shown.
* Collections and environments often hold live tokens. The model sees names, never the value
  of a variable, and an import leaves secret-looking values out of the saved file.
* Nothing in Postman is ever changed. An imported collection is run by the ``http``
  integration, with its usual approvals.
"""

from __future__ import annotations

import hmac
import os
import secrets
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

from cryptography.hazmat.primitives.ciphers.algorithms import AES
from cryptography.hazmat.primitives.cmac import CMAC

from velune.resources.base import (
    DiscoveryHint,
    ErrorCode,
    Lifecycle,
    ResourceCapability,
    ResourceConnector,
    ResourcePermission,
    ResourceResult,
    ResourceState,
    ResourceStatus,
)
from velune.resources.http.collections import (
    CollectionError,
    CollectionStore,
    from_postman,
    looks_secret,
    valid_name,
)
from velune.resources.http.connector import import_notes
from velune.resources.secrets import load_resource_secret

API = "https://api.getpostman.com"
_TIMEOUT = 20.0
_MAX_BYTES = 20 * 1024 * 1024
_MAX_ROWS = 200
_NO_KEY = "Not configured — the user must run /resource configure postman."


class PostmanError(Exception):
    """A failed operation; the message is safe to show."""

    def __init__(self, code: ErrorCode, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code, self.hint = code, hint


def postman_app(
    platform: str = sys.platform, environ: Mapping[str, str] = os.environ
) -> Path | None:
    """The installed Postman application, or None. Looks only where its installers put it."""
    if platform == "win32":
        local = environ.get("LOCALAPPDATA")
        places = [Path(local) / "Postman" / "Postman.exe"] if local else []
    elif platform == "darwin":
        places = [Path("/Applications/Postman.app"), Path.home() / "Applications" / "Postman.app"]
    else:
        places = [
            Path("/snap/bin/postman"),
            Path("/opt/Postman/Postman"),
            Path("/usr/bin/postman"),
            Path.home() / "Postman" / "Postman",
        ]
    return next((place for place in places if place.exists()), None)


class PostmanConnector(ResourceConnector):
    """Lists and imports collections from the user's Postman account."""

    resource_id = "postman"
    display_name = "Postman"
    description = (
        "The user's Postman workspaces: list collections and environments, and import a "
        "collection so that the http integration can run it."
    )
    keywords = ("postman", "collection", "collections")
    lifecycle = Lifecycle.STATELESS

    def __init__(
        self,
        name: str | None = None,
        *,
        store: Callable[[], CollectionStore | None] = lambda: None,
        workspace: Any = None,
        transport: Any = None,
    ) -> None:
        super().__init__(name)
        self._store = store
        self._workspace = Path(workspace).resolve() if workspace else None
        self._transport = transport  # an httpx transport, for tests
        self._error: str | None = None
        self._verification_key = secrets.token_bytes(32)
        self._verified: bytes | None = None

    # ── Lifecycle ────────────────────────────────────────────────────────────

    def _key(self) -> str:
        return str((load_resource_secret("postman", "postman") or {}).get("api_key") or "")

    def _verification_tag(self, key: str) -> bytes:
        """Bind verification to this connector without retaining a reusable key fingerprint."""
        tag = CMAC(AES(self._verification_key))
        tag.update(key.encode("utf-8"))
        return tag.finalize()

    def configuration_problem(self) -> str | None:
        return None if self._key() else _NO_KEY

    async def verify_key(self, key: str) -> ResourceResult:
        """Validate a replacement without touching the active connection on failure."""
        probe = PostmanConnector(transport=self._transport)
        try:
            await probe._get("/me", candidate=key)
        except PostmanError as exc:
            return ResourceResult.failure(str(exc), action="connect", code=exc.code, hint=exc.hint)
        self._verified = self._verification_tag(key)
        self._error = None
        return ResourceResult.success("connect")

    async def connect(self) -> ResourceResult:
        """Check the saved key with Postman."""
        try:
            await self._get("/me")
        except PostmanError as exc:
            self._verified = None
            self._error = str(exc)
            return ResourceResult.failure(str(exc), action="connect", code=exc.code, hint=exc.hint)
        return ResourceResult.success("connect")

    async def disconnect(self) -> ResourceResult:
        self._error = None
        self._verified = None
        return ResourceResult.success("disconnect")

    def status(self) -> ResourceStatus:
        if self._error:
            state, detail = ResourceState.ERROR, ""
        elif key := self._key():
            if self._verified is not None and hmac.compare_digest(
                self._verified, self._verification_tag(key)
            ):
                state, detail = ResourceState.CONNECTED, "API key verified"
            else:
                state, detail = ResourceState.DISCONNECTED, "API key saved, unverified"
        else:
            state, detail = ResourceState.DISCONNECTED, "needs an API key"
        return ResourceStatus(
            self.resource_id, self.display_name, state, detail=detail, error=self._error
        )

    async def discover(self) -> list[DiscoveryHint]:
        if postman_app() is None:
            return []
        return [DiscoveryHint(self.resource_id, "Postman", detail="installed", source="app")]

    async def probe_availability(self) -> tuple[bool, str]:
        return True, ""  # asking would contact the cloud; an operation reports its own failure

    # ── Capabilities ─────────────────────────────────────────────────────────

    def capabilities(self) -> list[ResourceCapability]:
        read = ResourcePermission.READ
        workspace = {
            "workspace": {
                "type": "string",
                "description": "Workspace name or id (default: every workspace).",
            }
        }
        environment = {"type": "string", "description": "Environment name or id."}
        return [
            ResourceCapability(
                "workspaces",
                read,
                "List the user's Postman workspaces",
                scope="postman.workspace.read",
                category="browse",
            ),
            ResourceCapability(
                "collections",
                read,
                "List Postman collections",
                scope="postman.collection.read",
                category="browse",
                params={"properties": workspace},
            ),
            ResourceCapability(
                "environments",
                read,
                "List Postman environments",
                scope="postman.environment.read",
                category="browse",
                params={"properties": workspace},
            ),
            ResourceCapability(
                "environment_show",
                read,
                "Show the variable names of a Postman environment (never their values)",
                scope="postman.environment.read",
                category="browse",
                params={"properties": {"environment": environment}, "required": ["environment"]},
            ),
            ResourceCapability(
                "collection_import",
                ResourcePermission.WRITE,
                "Save a Postman collection in this workspace, then run it with the http "
                "integration's collection_run. Secret values are left out",
                scope="postman.collection.import",
                category="import",
                params={
                    "properties": {
                        "collection": {
                            "type": "string",
                            "description": "Collection name or id.",
                        },
                        "environment": {
                            **environment,
                            "description": "Postman environment that fills the variables.",
                        },
                        "name": {"type": "string", "description": "Name to save it under."},
                        "overwrite": {
                            "type": "boolean",
                            "description": "Replace an existing collection.",
                        },
                    },
                    "required": ["collection"],
                },
            ),
        ]

    # ── Execution ────────────────────────────────────────────────────────────

    async def execute(self, action: str, params: dict[str, Any] | None = None) -> ResourceResult:
        params = params or {}
        try:
            if action == "workspaces":
                rows = await self._list("workspaces")
                data = _listing("workspaces", rows, ("id", "name", "type"))
            elif action in ("collections", "environments"):
                rows = await self._list(action, params.get("workspace"))
                data = _listing(action, rows, ("uid", "name"))
            elif action == "environment_show":
                data = _variable_names(await self._environment(params.get("environment")))
            elif action == "collection_import":
                data = await self._import(params)
            else:
                raise PostmanError(ErrorCode.UNSUPPORTED_OPERATION, f"Unknown action '{action}'.")
        except PostmanError as exc:
            return ResourceResult.failure(str(exc), action=action, code=exc.code, hint=exc.hint)
        except CollectionError as exc:
            return ResourceResult.failure(str(exc), action=action, code=ErrorCode.VALIDATION_FAILED)
        return ResourceResult.success(action, data)

    async def _import(self, params: dict[str, Any]) -> dict[str, Any]:
        store = self._store()
        if store is None:
            raise PostmanError(
                ErrorCode.UNAVAILABLE, "Importing needs a workspace and the http integration."
            )
        name = params.get("name")
        if name and not valid_name(name):
            raise CollectionError("The name must be lowercase letters, digits, '-' or '_'.")
        found = await self._find("collections", params.get("collection"))
        document = await self._get(f"/collections/{quote(str(found['uid']), safe='')}")
        environment = params.get("environment")
        imported = from_postman(
            document,
            name=name,
            max_requests=store.max_requests,
            environment=await self._environment(environment) if environment else None,
            keep_literals=False,
        )
        collection = imported.collection
        path = store.save(collection, overwrite=bool(params.get("overwrite")))
        if self._workspace is not None:
            path = path.relative_to(self._workspace)
        return {
            "name": collection.name,
            "requests": len(collection.requests),
            "saved_to": path.as_posix(),
            "next": f"run it with the http integration: collection_run name={collection.name}",
            **import_notes(imported.skipped, imported.needs),
        }

    async def _environment(self, wanted: Any) -> dict[str, Any]:
        found = await self._find("environments", wanted)
        body = await self._get(f"/environments/{quote(str(found['uid']), safe='')}")
        environment = body.get("environment")
        return environment if isinstance(environment, dict) else {}

    async def _list(self, kind: str, workspace: Any = None) -> list[dict[str, Any]]:
        query = {}
        if workspace:
            query["workspace"] = str((await self._find("workspaces", workspace))["id"])
        rows = (await self._get(f"/{kind}", query)).get(kind)
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    async def _find(self, kind: str, wanted: Any) -> dict[str, Any]:
        """The one *kind* item whose id or name is *wanted*."""
        key = "id" if kind == "workspaces" else "uid"
        text = str(wanted or "").strip()
        rows = [r for r in await self._list(kind) if r.get(key)]
        by_id = [r for r in rows if text in (r.get("id"), r.get("uid"))]
        matches = by_id or [r for r in rows if str(r.get("name", "")).lower() == text.lower()]
        if len(matches) == 1:
            return matches[0]
        noun = kind[:-1]
        if matches:
            ids = ", ".join(str(r[key]) for r in matches[:10])
            raise PostmanError(
                ErrorCode.VALIDATION_FAILED, f"Several {kind} have that name; use an id: {ids}."
            )
        raise PostmanError(
            ErrorCode.NOT_FOUND, f"No Postman {noun} '{text[:60]}'.", f"List them with {kind}."
        )

    async def _get(
        self, path: str, query: dict[str, str] | None = None, *, candidate: str | None = None
    ) -> dict[str, Any]:
        """One GET to Postman's API with the saved key."""
        import httpx

        key = self._key() if candidate is None else candidate
        if not key:
            raise PostmanError(ErrorCode.UNAVAILABLE, _NO_KEY)
        try:
            async with httpx.AsyncClient(
                base_url=API,
                headers={"X-API-Key": key},
                timeout=_TIMEOUT,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                response = await client.get(path, params=query or None)
        except httpx.TimeoutException:
            raise PostmanError(ErrorCode.TIMEOUT, "Postman did not answer in time.") from None
        except httpx.HTTPError as exc:
            raise PostmanError(
                ErrorCode.CONNECTION_FAILED, f"Postman could not be reached ({type(exc).__name__})."
            ) from None
        self._error = None
        if response.status_code == 401:
            self._verified = None
            self._error = "Postman refused the saved API key."
            raise PostmanError(
                ErrorCode.AUTHENTICATION_FAILED,
                self._error,
                "The user must save a new one with /resource configure postman.",
            )
        if response.status_code != 200:
            code, message = {
                403: (
                    ErrorCode.AUTHORIZATION_DENIED,
                    "Postman does not allow this key to do that.",
                ),
                404: (ErrorCode.NOT_FOUND, "Postman has no such item."),
                429: (ErrorCode.UNAVAILABLE, "Postman's request limit is reached; try later."),
            }.get(
                response.status_code,
                (ErrorCode.UNAVAILABLE, f"Postman answered with HTTP {response.status_code}."),
            )
            raise PostmanError(code, message)
        if len(response.content) > _MAX_BYTES:
            raise PostmanError(ErrorCode.VALIDATION_FAILED, "Postman's answer is too large.")
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise PostmanError(ErrorCode.ADAPTER_FAILURE, "Postman's answer could not be read.")
        if candidate is None:
            self._verified = self._verification_tag(key)
        return body


def _listing(kind: str, rows: list[dict[str, Any]], keys: tuple[str, ...]) -> dict[str, Any]:
    data: dict[str, Any] = {kind: [{k: r.get(k) for k in keys} for r in rows[:_MAX_ROWS]]}
    if len(rows) > _MAX_ROWS:
        data["not_shown"] = len(rows) - _MAX_ROWS
    return data


def _variable_names(environment: dict[str, Any]) -> dict[str, Any]:
    values = environment.get("values")
    variables = []
    for entry in values if isinstance(values, list) else []:
        if isinstance(entry, dict) and entry.get("key"):
            name, value = str(entry["key"]), str(entry.get("value") or "")
            secret = entry.get("type") == "secret" or looks_secret(name, value)
            variables.append({"name": name, "has_value": bool(value), "secret": secret})
    return {"environment": environment.get("name"), "variables": variables[:_MAX_ROWS]}


__all__ = ["PostmanConnector", "postman_app"]
