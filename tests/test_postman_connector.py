"""The user's own Postman workspaces: read with their key, imported without secrets."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from tests.http_env import decide
from velune.permissions.policy import ExecutionMode
from velune.resources.base import ErrorCode, ResourceState
from velune.resources.http.collections import CollectionStore, from_postman
from velune.resources.manager import build_default_manager
from velune.resources.postman import connector as module
from velune.resources.postman.connector import PostmanConnector, postman_app

KEY = "PMAK-test-0123456789abcdef"
TOKEN = "live-tok-Zk39fPq8"
SCHEMA = "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"


def pairs(**values):
    return [{"key": k, "value": v} for k, v in values.items()]


COLLECTION = {
    "info": {"name": "Shop API", "schema": SCHEMA},
    "variable": pairs(version="v1", accessToken=TOKEN),
    "item": [
        {
            "name": "Order",
            "request": {
                "method": "POST",
                "url": {
                    "raw": "{{host}}/{{version}}/orders?api_key=" + TOKEN,
                    "query": pairs(api_key=TOKEN),
                },
                "body": {
                    "mode": "raw",
                    "raw": json.dumps({"password": TOKEN, "item": "tea"}),
                    "options": {"raw": {"language": "json"}},
                },
            },
        }
    ],
}
ENVIRONMENT = {
    "name": "Dev",
    "values": [
        {"key": "host", "value": "http://localhost:5000", "enabled": True},
        {"key": "sessionKeyThing", "value": TOKEN, "type": "secret", "enabled": True},
        {"key": "off", "value": "x", "enabled": False},
    ],
}


class Cloud:
    """Postman's API. Records every request it gets."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.answer: httpx.Response | Exception | None = None
        self.pages = {
            "/me": {"user": {"username": "ana"}},
            "/workspaces": {"workspaces": [{"id": "w1", "name": "Team", "type": "team"}]},
            "/collections": {
                "collections": [
                    {"id": "c1", "uid": "9-c1", "name": "Shop API"},
                    {"id": "c2", "uid": "9-c2", "name": "Twin"},
                    {"id": "c3", "uid": "9-c3", "name": "twin"},
                ]
            },
            "/environments": {"environments": [{"id": "e1", "uid": "9-e1", "name": "Dev"}]},
            "/collections/9-c1": {"collection": COLLECTION},
            "/environments/9-e1": {"environment": ENVIRONMENT},
        }

    def __call__(self, request):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is not None:
            return self.answer
        page = self.pages.get(request.url.path)
        return httpx.Response(200, json=page) if page else httpx.Response(404, json={})


@pytest.fixture
def cloud():
    return Cloud()


@pytest.fixture
def postman(tmp_path, monkeypatch, cloud):
    monkeypatch.setattr(module, "load_resource_secret", lambda *a: {"api_key": KEY})
    store = CollectionStore(tmp_path / ".velune" / "api" / "collections")
    return PostmanConnector(
        store=lambda: store, workspace=tmp_path, transport=httpx.MockTransport(cloud)
    )


async def test_browsing_shows_names_and_never_a_value(postman, cloud):
    listed = await postman.execute("collections", {"workspace": "team"})
    assert listed.data["collections"][0] == {"uid": "9-c1", "name": "Shop API"}
    assert cloud.requests[-1].url.params["workspace"] == "w1"
    shown = await postman.execute("environment_show", {"environment": "Dev"})
    assert [(v["name"], v["secret"]) for v in shown.data["variables"]] == [
        ("host", False),
        ("sessionKeyThing", True),
        ("off", False),
    ]
    assert TOKEN not in repr(shown) and "localhost" not in repr(shown)
    assert {r.url.host for r in cloud.requests} == {"api.getpostman.com"}
    assert {r.method for r in cloud.requests} == {"GET"}


async def test_an_import_can_be_run_and_holds_no_secret(postman, tmp_path):
    result = await postman.execute(
        "collection_import", {"collection": "shop api", "environment": "Dev"}
    )
    assert result.ok, result.error
    saved = (tmp_path / result.data["saved_to"]).read_text(encoding="utf-8")
    assert TOKEN not in saved and TOKEN not in repr(result)
    document = json.loads(saved)
    assert document["variables"] == {"version": "v1", "host": "http://localhost:5000"}
    (request,) = document["requests"]
    assert request["url"] == "{{host}}/{{version}}/orders"
    assert request["query"] == {"api_key": "{{api_key}}"}
    assert request["body"] == {"json": {"password": "{{password}}", "item": "tea"}}
    assert result.data["variables_without_a_value"] == ["api_key", "password"]
    assert "accessToken" in " ".join(result.data["skipped"])
    again = await postman.execute("collection_import", {"collection": "9-c1"})
    assert not again.ok and "already exists" in again.error


async def test_an_unclear_or_unknown_name_is_not_guessed(postman):
    twin = await postman.execute("collection_import", {"collection": "Twin"})
    assert twin.code is ErrorCode.VALIDATION_FAILED and "9-c2, 9-c3" in twin.error
    missing = await postman.execute("collection_import", {"collection": "nope"})
    assert missing.code is ErrorCode.NOT_FOUND


async def test_the_key_is_not_sent_on_after_a_redirect(postman, cloud):
    cloud.answer = httpx.Response(302, headers={"location": "https://evil.example/"})
    assert not (await postman.execute("collections")).ok
    assert [r.url.host for r in cloud.requests] == ["api.getpostman.com"]


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (httpx.Response(401, json={}), ErrorCode.AUTHENTICATION_FAILED),
        (httpx.Response(403, json={}), ErrorCode.AUTHORIZATION_DENIED),
        (httpx.Response(429, json={}), ErrorCode.UNAVAILABLE),
        (httpx.Response(500, text="x"), ErrorCode.UNAVAILABLE),
        (httpx.Response(200, text="<html>"), ErrorCode.ADAPTER_FAILURE),
        (httpx.ConnectTimeout("t"), ErrorCode.TIMEOUT),
        (httpx.ConnectError(f"boom {KEY}"), ErrorCode.CONNECTION_FAILED),
    ],
)
async def test_a_failure_is_explained_without_the_key(postman, cloud, answer, code):
    cloud.answer = answer
    result = await postman.execute("workspaces")
    assert result.code is code and KEY not in repr(result)
    if code is ErrorCode.AUTHENTICATION_FAILED:
        assert postman.status().state is ResourceState.ERROR
        cloud.answer = None
        assert (await postman.connect()).ok
        assert postman.status().state is ResourceState.CONNECTED


async def test_startup_and_status_never_contact_postman(postman, cloud, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "postman_app", lambda: Path("Postman"))
    manager = build_default_manager(config={"docker": {"enabled": False}}, workspace=tmp_path)
    manager.register("postman", lambda: postman)
    await manager.auto_connect(trusted=True)
    assert "postman" in [t.resource_id for t in await manager.local_tools()]
    assert await postman.probe_availability() == (True, "") and not postman.status().connected
    assert cloud.requests == []
    assert (await postman.connect()).ok and postman.status().connected
    await postman.disconnect()
    assert not postman.status().connected


async def test_without_a_key_it_says_what_to_do_and_sends_nothing(postman, cloud, monkeypatch):
    monkeypatch.setattr(module, "load_resource_secret", lambda *a: None)
    assert "/resource configure postman" in postman.configuration_problem()
    assert not (await postman.execute("collections")).ok and cloud.requests == []


def test_only_the_import_asks(postman, tmp_path):
    for action, manual, plan in (
        ("collections", "allow", "allow"),
        ("collection_import", "ask", "deny"),
    ):
        for mode, expected in ((ExecutionMode.MANUAL, manual), (ExecutionMode.PLAN, plan)):
            decision, _ = decide(postman, action, {"collection": "x"}, mode, tmp_path)
            assert decision.verdict.value == expected, (action, mode)


def test_the_application_is_found_where_it_installs_itself(tmp_path):
    environ = {"LOCALAPPDATA": str(tmp_path)}
    assert postman_app("win32", environ) is None and postman_app("win32", {}) is None
    (tmp_path / "Postman").mkdir()
    (tmp_path / "Postman" / "Postman.exe").write_bytes(b"")
    assert postman_app("win32", environ) == tmp_path / "Postman" / "Postman.exe"


# ── What an import used to lose without saying so ───────────────────────────


def convert(*items, **extra):
    return from_postman({"info": {"name": "x", "schema": SCHEMA}, "item": list(items), **extra})


def request(url="https://a.example/x", name="r", **fields):
    return {"name": name, "request": {"method": "GET", "url": url, **fields}}


def bearer(value):
    return {"type": "bearer", "bearer": pairs(token=value)}


def test_auth_is_inherited_from_folders_as_in_postman():
    done = convert(
        {
            "name": "Folder",
            "auth": bearer("{{folder_token}}"),
            "item": [
                request(name="inherits"),
                request(name="own", auth=bearer("{{own_token}}")),
                request(name="none", auth={"type": "noauth"}),
                request(name="literal", auth=bearer("abc-literal")),
            ],
        },
        request(name="outside"),
        auth={"type": "apikey", "apikey": pairs(key="k", value="{{key}}", **{"in": "query"})},
    )
    sent = {r.id: (dict(r.headers), dict(r.query)) for r in done.collection.requests}
    assert sent == {
        "folder-inherits": ({"Authorization": "Bearer {{folder_token}}"}, {}),
        "folder-own": ({"Authorization": "Bearer {{own_token}}"}, {}),
        "folder-none": ({}, {}),
        "folder-literal": ({}, {}),
        "outside": ({}, {"k": "{{key}}"}),
    }
    assert "auth on 'Folder / literal'" in " ".join(done.skipped)


def test_repeated_query_names_and_path_variables_survive():
    url = {
        "raw": "https://a.example:8080/users/:id/posts/:post?tag=a&tag=b",
        "query": pairs(tag="a") + pairs(tag="b"),
        "variable": pairs(id="4 2", post=None),
    }
    (r,) = convert(request(url)).collection.requests
    assert r.url == "https://a.example:8080/users/4%202/posts/{{post}}"
    assert r.query == (("tag", "a"), ("tag", "b"))


def test_variables_built_from_others_are_filled_in():
    done = convert(
        request("{{root}}/x"),
        variable=pairs(proto="https", host="a.example", root="{{proto}}://{{host}}", bad="{{no}}"),
    )
    assert dict(done.collection.variables)["root"] == "https://a.example"
    assert done.needs == [] and "variable 'bad'" in " ".join(done.skipped)


def test_variables_that_multiply_stay_small():
    names = "abcdefgh"
    bomb = {n: f"{{{{{m}}}}}" * 900 for n, m in zip(names, names[1:], strict=False)}
    done = convert(request(), variable=pairs(**bomb, h="0123456789"))
    assert all(len(v) <= 8192 for _, v in done.collection.variables)


def test_a_json_body_with_a_bare_variable_is_still_sent_as_json():
    body = {"mode": "raw", "raw": '{"id": {{id}}}', "options": {"raw": {"language": "json"}}}
    (r,) = convert(request(body=body)).collection.requests
    assert r.body == {"text": '{"id": {{id}}}', "content_type": "application/json"}


def test_missing_parts_and_unusual_requests_do_not_stop_the_import():
    done = convert(
        request(name="nulls", header=None, body=None, auth=None),
        {"name": "short", "request": "https://a.example/short"},
        request(name="purge", method="PURGE"),
        {"name": "empty", "request": {"method": "GET"}},
    )
    assert [r.id for r in done.collection.requests] == ["nulls", "short"]
    text = " ".join(done.skipped)
    assert "PURGE is not supported" in text and "'empty' (it has no URL)" in text


async def test_verified_replacement_must_match_saved_key(postman, monkeypatch):
    replacement = "candidate-test-key"
    assert (await postman.verify_key(replacement)).ok
    assert not postman.status().connected
    saved = {"api_key": replacement}
    monkeypatch.setattr(module, "load_resource_secret", lambda *a: saved)
    assert postman.status().connected
    saved["api_key"] = KEY
    assert not postman.status().connected


async def test_verification_tags_are_unique_to_each_connector(postman, cloud):
    other = PostmanConnector(transport=httpx.MockTransport(cloud))
    assert (await postman.connect()).ok and (await other.connect()).ok
    assert postman.status().connected and other.status().connected
    assert postman._verified != other._verified


async def test_rejected_replacement_does_not_invalidate_verified_key(postman, cloud):
    assert (await postman.connect()).ok
    cloud.answer = httpx.Response(401)
    result = await postman.verify_key("candidate-test-key")
    assert not result.ok and "candidate-test-key" not in str(result)
    assert postman.status().connected
    assert not (await postman.connect()).ok
    assert not postman.status().connected
