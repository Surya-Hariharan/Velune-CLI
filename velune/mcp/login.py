"""OAuth for fixed catalogue endpoints. Only explicit setup may open a browser."""

from __future__ import annotations

import asyncio
import secrets
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from velune.mcp.catalog import CATALOG, SetupError, persist, saved


class Storage:
    def __init__(self, workspace: Path, name: str, interactive: bool):
        self.workspace = workspace
        self.name = name
        self.interactive = interactive
        self.values = {} if interactive else saved(workspace, name)

    async def get_tokens(self):
        from mcp.shared.auth import OAuthToken

        if tokens := self.values.get("tokens"):
            from velune.core.redaction import register_secret_value

            token = OAuthToken.model_validate(tokens)
            for value in (token.access_token, token.refresh_token):
                if value:
                    register_secret_value(value)
            return token
        return None

    async def set_tokens(self, tokens):
        from velune.core.redaction import register_secret_value

        for value in (tokens.access_token, tokens.refresh_token):
            if value:
                register_secret_value(value)
        self.values["tokens"] = tokens.model_dump(mode="json")
        if not self.interactive:
            persist(self.workspace, self.name, self.values)

    async def get_client_info(self):
        from mcp.shared.auth import OAuthClientInformationFull

        if client := self.values.get("client"):
            return OAuthClientInformationFull.model_validate(client)
        return None

    async def set_client_info(self, client_info):
        self.values["client"] = client_info.model_dump(mode="json")


@asynccontextmanager
async def authorization(store: Storage):
    from mcp.client.auth import OAuthClientProvider
    from mcp.shared.auth import OAuthClientMetadata

    from velune.mcp.security import validate_mcp_url

    future = asyncio.get_running_loop().create_future()
    expected = ""

    async def redirect(url: str):
        nonlocal expected
        validate_mcp_url(url)
        parsed = urlsplit(url)
        expected = parse_qs(parsed.query).get("state", [""])[0]
        if (
            parsed.scheme != "https"
            or not expected
            or not await asyncio.to_thread(webbrowser.open, url)
        ):
            raise SetupError("Could not open the HTTPS authorization page.")

    async def callback(reader, writer):
        try:
            first = (await asyncio.wait_for(reader.readline(), 5)).decode("ascii").split()
            if len(first) != 3 or first[0] != "GET":
                return
            parsed = urlsplit(first[1])
            params = parse_qs(parsed.query)
            state = params.get("state", [""])[0]
            code = params.get("code", [""])[0]
            if (
                not expected
                or parsed.path != "/callback"
                or future.done()
                or not secrets.compare_digest(state, expected)
            ):
                return
            if code:
                future.set_result((code, state))
            else:
                future.set_exception(SetupError("Authorization was cancelled."))
            writer.write(
                b"HTTP/1.1 200 OK\r\nCache-Control: no-store\r\nConnection: close\r\nContent-Type: text/plain\r\n\r\nReturn to Velune to check the connection."
            )
            await writer.drain()
        except (ValueError, OSError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()

    listener = None
    if store.interactive:
        listener = await asyncio.start_server(callback, "127.0.0.1", 0)
        port = listener.sockets[0].getsockname()[1]
        store.values["redirect"] = f"http://127.0.0.1:{port}/callback"
    try:
        if not store.interactive and not await store.get_tokens():
            raise SetupError(f"Run /mcp login {store.name} to sign in.")
        metadata = OAuthClientMetadata(
            client_name="Velune CLI",
            redirect_uris=[store.values["redirect"]],
            token_endpoint_auth_method="none",
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
        )
        yield OAuthClientProvider(
            CATALOG[store.name].url,
            metadata,
            store,
            redirect_handler=redirect if store.interactive else None,
            callback_handler=(lambda: future) if store.interactive else None,
        )
    finally:
        if listener:
            listener.close()
            await listener.wait_closed()
