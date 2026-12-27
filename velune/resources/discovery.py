"""Project-file auto-discovery for resources.

Complements each connector's live :meth:`~velune.resources.base.ResourceConnector.discover`
(which probes the running environment) by scanning the *workspace* for
configuration that reveals a resource the user likely wants to connect:

    docker-compose.yml / compose.yaml / compose.yml
    supabase/                     (a Supabase project directory)
    *.postman_collection.json     (Postman exports, also in postman/)
    .env  →  DATABASE_URL, POSTGRES_URL, MYSQL_URL,
             SUPABASE_URL, SUPABASE_ANON_KEY

Everything here is read-only and defensive: unreadable or malformed files yield
no hints rather than an error, and connection URLs are parsed for host/port/db
only — passwords in a ``DATABASE_URL`` are never copied into a hint. The one function that
returns a password is :func:`project_database`, for connecting, never for display.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from velune.resources.base import DiscoveryHint

logger = logging.getLogger("velune.resources.discovery")

_COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yaml", "compose.yml")
_OPENAPI_FILES = (
    "openapi.json",
    "openapi.yaml",
    "openapi.yml",
    "swagger.json",
    "swagger.yaml",
    "swagger.yml",
)

#: .env keys that hold a database URL. The URL's scheme says which database it is.
_ENV_DB_KEYS = (
    "DATABASE_URL",
    "POSTGRES_URL",
    "POSTGRESQL_URL",
    "MYSQL_URL",
    "MARIADB_URL",
    "DATABASE_URL_MARIADB",
    "DATABASE_URL_MYSQL",
)
_DB_SCHEMES = {
    "postgres": "postgres",
    "postgresql": "postgres",
    "mysql": "mysql",
    "mariadb": "mysql",
}
_DB_NAMES = {"postgres": "PostgreSQL", "mysql": "MySQL"}
#: URL options that name another server than the host part does.
_REDIRECTING_OPTIONS = {"host", "hostaddr", "port", "service", "socket", "unix_socket"}


def parse_dotenv(path: Path) -> dict[str, str]:
    """Parse a ``.env`` file into a flat dict. Tolerant of comments/blank lines."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.debug("Could not read %s: %s", path, exc)
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        val = raw.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def _parse_database_url(url: str) -> tuple[str, dict[str, Any]] | None:
    """``(connector id, connection settings)`` of a database URL, or None.

    Only the separate parts are returned: a driver given the URL itself would also obey its
    options, and ``?host=`` can name another server. A URL with such an option, with an
    unfilled ``${VARIABLE}`` or with an unescaped password is not used at all.
    """
    try:
        parsed = urlparse(url)
        port = parsed.port
        options = parse_qs(parsed.query, keep_blank_values=True)
    except ValueError:
        return None
    resource_id = _DB_SCHEMES.get(parsed.scheme.split("+")[0])
    misread = "@" in url and "@" not in parsed.netloc
    if resource_id is None or "${" in url or misread or _REDIRECTING_OPTIONS & set(options):
        return None
    found = {
        "host": parsed.hostname or "localhost",
        "port": port,
        "database": unquote(parsed.path.lstrip("/")),
        "username": unquote(parsed.username or ""),
        "password": unquote(parsed.password or ""),
    }
    return resource_id, {k: v for k, v in found.items() if v}


def _project_databases(root: Path) -> dict[str, dict[str, Any]]:
    """The first database of each kind named by ``.env``. Contains passwords."""
    env = parse_dotenv(root / ".env") if (root / ".env").is_file() else {}
    found: dict[str, dict[str, Any]] = {}
    for key in _ENV_DB_KEYS:
        parsed = _parse_database_url(env.get(key, ""))
        if parsed is not None:
            found.setdefault(*parsed)
    return found


def project_database(workspace: Path | None, resource_id: str) -> dict[str, Any] | None:
    """The project's own database settings from its ``.env``, **with the password**.

    For opening a connection only. The caller decides whether the project may be trusted and
    whether the host is allowed.
    """
    return _project_databases(Path(workspace)).get(resource_id) if workspace else None


def local_project_databases(workspace: Path) -> list[str]:
    """Names of the databases on this computer that the project's ``.env`` points to."""
    found = _project_databases(Path(workspace))
    if not found:
        return []
    from velune.resources.sql_base import SQLConnector

    names = {"postgres": "PostgreSQL", "mysql": "MySQL"}
    return [names[rid] for rid, db in found.items() if SQLConnector.is_local_host(db.get("host"))]


# Match existing IPv4 listeners reachable via loopback. Discovery never binds a socket.
_LOCAL_LISTENERS = ("127.0.0.1", "0.0.0.0")  # nosec B104


def docker_databases(rows: list[dict[str, Any]]) -> list[DiscoveryHint]:
    """Show published loopback routes without granting them credentials."""
    hints = []
    for row in rows:
        ports = dict((row.get("NetworkSettings") or {}).get("Ports") or {})
        for item in row.get("Ports") or []:
            if item.get("Type") == "tcp" and item.get("PublicPort"):
                key = f"{item['PrivatePort']}/tcp"
                ports.setdefault(key, []).append(
                    {"HostIp": item.get("IP"), "HostPort": item["PublicPort"]}
                )
        for key, rid in (("5432/tcp", "postgres"), ("3306/tcp", "mysql")):
            for binding in ports.get(key) or []:
                port = str(binding.get("HostPort", ""))
                if binding.get("HostIp") in _LOCAL_LISTENERS and port.isdecimal():
                    hints.append(
                        DiscoveryHint(
                            rid, _DB_NAMES[rid], f"Docker 127.0.0.1:{port} (unverified)", "docker"
                        )
                    )
    return hints


def system_databases() -> list[DiscoveryHint]:
    """Read process and Windows service metadata without credentials or port scans."""
    import psutil

    hints = []
    processes = {"postgres": "postgres", "mysqld": "mysql", "mariadbd": "mysql"}
    for process in psutil.process_iter(["name"]):
        rid = processes.get((process.info["name"] or "").lower().removesuffix(".exe"))
        if rid:
            try:
                for sock in process.net_connections(kind="tcp"):
                    if (
                        not (rid == "mysql" and sock.laddr and sock.laddr.port == 33060)
                        and sock.status == psutil.CONN_LISTEN
                        and sock.laddr.ip in _LOCAL_LISTENERS
                    ):
                        hints.append(
                            DiscoveryHint(
                                rid,
                                _DB_NAMES[rid],
                                f"local process 127.0.0.1:{sock.laddr.port}",
                                "process",
                            )
                        )
            except (psutil.Error, OSError, AttributeError):
                continue
    if hasattr(psutil, "win_service_iter"):
        for service in psutil.win_service_iter():
            name = service.name().lower()
            for prefix, rid in (
                ("postgresql", "postgres"),
                ("mysql", "mysql"),
                ("mariadb", "mysql"),
            ):
                if name.startswith(prefix):
                    try:
                        state = service.status()
                    except (psutil.Error, OSError):
                        continue
                    hints.append(
                        DiscoveryHint(rid, _DB_NAMES[rid], f"Windows service {state}", "service")
                    )
    return hints


def postman_files(root: Path) -> list[Path]:
    """Postman collections and environments exported into the project."""
    found: list[Path] = []
    for folder in (root, root / "postman"):
        for kind in ("collection", "environment"):
            found += sorted(folder.glob(f"*.postman_{kind}.json"))
    return found[:50]


def scan_workspace(workspace: Path | None) -> list[DiscoveryHint]:
    """Scan *workspace* for resource configuration and return discovery hints.

    Never raises; a missing or unreadable workspace yields an empty list.
    """
    if workspace is None:
        return []
    root = Path(workspace)
    if not root.is_dir():
        return []

    hints: list[DiscoveryHint] = []

    # ── Docker Compose ────────────────────────────────────────────────────
    for fname in _COMPOSE_FILES:
        fpath = root / fname
        if fpath.is_file():
            hints.append(
                DiscoveryHint(
                    resource_id="docker",
                    display_name="Docker Compose project",
                    detail=fname,
                    source=fname,
                )
            )
            break  # one compose hint is enough

    # ── OpenAPI / API collections ─────────────────────────────────────────
    for fname in _OPENAPI_FILES:
        if (root / fname).is_file():
            hints.append(
                DiscoveryHint(
                    resource_id="http",
                    display_name="OpenAPI specification",
                    detail=fname,
                    source=fname,
                )
            )
            break
    if (root / ".velune" / "api" / "collections").is_dir():
        hints.append(
            DiscoveryHint(
                resource_id="http",
                display_name="API collections",
                detail=".velune/api/collections",
                source=".velune/api/collections",
            )
        )

    if exported := postman_files(root):
        hints.append(
            DiscoveryHint(
                resource_id="http",
                display_name="Postman collection",
                detail=exported[0].name,
                source=exported[0].relative_to(root).as_posix(),
            )
        )

    # ── Supabase project directory ────────────────────────────────────────
    supabase_dir = root / "supabase"
    if supabase_dir.is_dir():
        hints.append(
            DiscoveryHint(
                resource_id="supabase",
                display_name="Supabase project",
                detail="supabase/",
                source="supabase/",
            )
        )

    # ── .env parsing ──────────────────────────────────────────────────────
    env_path = root / ".env"
    if env_path.is_file():
        env = parse_dotenv(env_path)
        seen_ids: set[str] = {h.resource_id for h in hints}

        for rid, settings in _project_databases(root).items():
            host, port = settings["host"], settings.get("port")
            hints.append(
                DiscoveryHint(
                    resource_id=rid,
                    display_name=_DB_NAMES[rid],
                    detail=f"{host}:{port}" if port else host,
                    source=".env",
                    # The user name is not a secret; the password is dropped.
                    suggested={k: v for k, v in settings.items() if k != "password"},
                )
            )

        if env.get("SUPABASE_URL"):
            if "supabase" not in seen_ids:
                url = env["SUPABASE_URL"]
                host = ""
                try:
                    host = urlparse(url).hostname or ""
                except ValueError:
                    host = ""
                hints.append(
                    DiscoveryHint(
                        resource_id="supabase",
                        display_name="Supabase project",
                        detail=host or "configured in .env",
                        source=".env",
                        # URL is not secret; the anon/service key is never copied.
                        suggested={"url": url},
                    )
                )
                seen_ids.add("supabase")

    return hints
