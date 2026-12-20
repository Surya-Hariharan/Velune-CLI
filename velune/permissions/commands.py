"""Classify shell commands as read-only, mutating, high-risk or blocked.

Builds on :func:`velune.tools.safety.classify_command` (the existing BLOCK
patterns and read-only prefixes) instead of keeping a second list, and adds
the *high-risk* tier the execution modes need: commands that are legitimate
in development but destroy work or reach beyond the project, so they need an
explicit confirmation even in AUTO mode.
"""

from __future__ import annotations

import re
import shlex

from velune._compat import StrEnum
from velune.core.argv import split_command
from velune.permissions.remote_tools import analyse_remote_tool
from velune.tools.safety import (
    ApprovalMode,
    classify_command,
    has_shell_syntax,
    program_name,
    split_segments,
)


class CommandClass(StrEnum):
    READ_ONLY = "read_only"
    MUTATING = "mutating"
    HIGH_RISK = "high_risk"
    BLOCKED = "blocked"


_HIGH_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(p, re.IGNORECASE), why)
    for p, why in [
        (r"\bgit\s+reset\b.*--hard", "discards uncommitted changes"),
        (r"\bgit\s+clean\b.*-\w*[fdx]", "deletes untracked files"),
        (
            r"\bgit\s+push\b.*(--force\b|--force-with-lease|\s-f\b|\s\+\S)",
            "rewrites remote history",
        ),
        (r"\bgit\s+(checkout|restore)\b.*(\s--\s+\.|\s\.$|--source)", "discards local edits"),
        (r"\bgit\s+branch\b.*\s-D\b", "deletes a branch"),
        (r"\bgit\s+(rebase|filter-branch|filter-repo)\b", "rewrites history"),
        (r"\bgit\s+stash\s+(drop|clear)\b", "deletes stashed work"),
        (r"\bRemove-Item\b.*-Recurse", "recursive deletion"),
        (r"\b(del|erase)\b.*\s/[sS]\b", "recursive deletion"),
        (r"\brm\s+.*-\w*r", "recursive deletion"),
        (
            r"\b(setx|Set-ItemProperty|New-ItemProperty|reg\s+(add|delete))\b",
            "changes system settings",
        ),
        (r"\$env:\w+\s*=|\[Environment\]::SetEnvironmentVariable", "changes environment variables"),
        (
            r"\b(winget|choco|scoop|apt|apt-get|yum|dnf|brew|pacman)\s+install\b",
            "installs system software",
        ),
        (r"\b(npm|pnpm|yarn)\s+(install|add|i)\b.*(\s-g\b|--global)", "installs globally"),
        (r"\bpip3?\s+install\b.*--user\b", "installs into the user site"),
        (
            r"\b(npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|\bcargo\s+publish\b",
            "publishes a package",
        ),
        (r"\bdocker\s+(system|volume|image)\s+prune\b", "deletes Docker data"),
        (r"\b(netsh|New-NetFirewallRule|ufw|iptables)\b", "changes network/firewall settings"),
    ]
]

# ── Integration-owning programs ──────────────────────────────────────────────────────────────
#
# Docker, the databases and Git remotes each have a native integration with its own permission
# rules (a database connector runs reads only in AUTO, Docker only touches what Velune created,
# the agent cannot push). A shell command that reaches the same system must not be a
# less-guarded route to it, so the programs below are judged by what they would do to that
# system, token by token, wherever they appear in the line (after ``cd x &&``, inside
# ``env``/``cmd /c``/``powershell -Command``, behind ``git -C dir``).

_WRAPPERS = frozenset({"env", "nohup", "time", "nice", "command", "exec", "stdbuf", "xargs"})
_SHELL_RUNNERS = {
    "cmd": ("/c", "/k", "/r"),
    "powershell": ("-command", "-c"),
    "pwsh": ("-command", "-c"),
    "bash": ("-c",),
    "sh": ("-c",),
    "zsh": ("-c",),
}
# Programs that start another one, and the word its name follows ("" = it follows directly).
_PACKAGE_RUNNERS: dict[str, frozenset[str]] = {
    "npx": frozenset({""}),
    "pnpx": frozenset({""}),
    "bunx": frozenset({""}),
    "uvx": frozenset({""}),
    "npm": frozenset({"exec", "x"}),
    "pnpm": frozenset({"exec", "dlx"}),
    "yarn": frozenset({"exec", "dlx"}),
    "bun": frozenset({"x"}),
    "uv": frozenset({"run"}),
    "poetry": frozenset({"run"}),
    "pipx": frozenset({"run"}),
}
_RUNNER_VALUED = frozenset(
    {
        "-p", "--package", "--from", "--with", "--python", "-w", "--workspace", "--prefix",
        "--registry", "--cache", "--userconfig", "--project", "--directory", "--cwd", "--filter",
        "--group", "--extra", "--env-file", "--index-url", "-C", "--dir", "--loglevel",
    }
)  # fmt: skip
_RUNNER_FLAGS = frozenset({"--", "-y", "--yes", "--no", "-q", "--quiet", "-s", "--silent", "--bun"})
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
_MAX_DEPTH = 4

_GIT_GLOBAL_WITH_VALUE = frozenset(
    {"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix"}
)
# Subcommands that send commits, refs or objects to another repository or service.
_GIT_REMOTE_MUTATIONS = frozenset({"push", "send-pack", "svn", "lfs", "cvsexportcommit", "p4"})

# git settings whose value is a program git runs, or that redirect where git reads code or
# sends data. Setting one (``git -c key=value ...`` or ``git config key value``) is a way to run
# a program that is not on the executable allowlist, so it is never an ordinary command.
_GIT_EXEC_CONFIG = re.compile(
    r"^(?:"
    r"alias\..+"
    r"|core\.(?:fsmonitor|sshcommand|pager|editor|hookspath|gitproxy|askpass|attributesfile|worktree)"
    r"|credential\.(?:.+\.)?helper"
    r"|diff\.external|diff\..+\.(?:command|textconv)"
    r"|difftool\..+\.cmd|mergetool\..+\.cmd"
    r"|merge\..+\.driver"
    r"|filter\..+\.(?:clean|smudge|process)"
    r"|pager\..+"
    r"|sequence\.editor"
    r"|gpg\.program|gpg\..+\.program"
    r"|uploadpack\.packobjectshook"
    r"|protocol\.(?:.+\.)?allow"
    r"|remote\..+\.(?:url|pushurl|uploadpack|receivepack|proxy|vcs)"
    r"|url\..+\.(?:insteadof|pushinsteadof)"
    r"|submodule\..+\.update"
    r"|include\.path|includeif\..+\.path"
    r"|init\.templatedir"
    r"|http\.(?:.+\.)?proxy|http\.(?:.+\.)?sslverify"
    r")$",
    re.IGNORECASE,
)
_GIT_CONFIG_VERBS = frozenset({"get", "set", "unset", "list", "rename-section", "remove-section", "edit"})  # fmt: skip
_GIT_CONFIG_READ_OPTIONS = frozenset({"-l", "--list", "--show-origin", "--show-scope", "--name-only"})  # fmt: skip
_GIT_CONFIG_WRITE_OPTIONS = frozenset(
    {"--add", "--unset", "--unset-all", "--replace-all", "--rename-section", "--remove-section"}
)

_DOCKER_PROGRAMS = frozenset({"docker", "podman", "docker-compose", "podman-compose", "nerdctl"})
_DOCKER_READ_VERBS = frozenset(
    {
        "ps", "images", "inspect", "logs", "info", "version", "stats", "top", "port", "diff",
        "history", "events", "search", "ls", "list", "config", "help", "df",
    }
)  # fmt: skip
# ``docker <noun> <verb>``: the nouns whose verbs are ls / inspect / logs / ... or a change.
_DOCKER_NOUNS = frozenset(
    {"container", "image", "volume", "network", "context", "compose", "system", "builder", "buildx"}
)

_DATABASE_PROGRAMS = frozenset(
    {
        "mysql", "mariadb", "mysqlsh", "mysqladmin", "mysqldump", "mysqlpump", "mariadb-dump",
        "mariadb-admin", "mycli", "psql", "pgcli", "pg_dump", "pg_dumpall", "pg_restore",
        "createdb", "dropdb", "createuser", "dropuser", "mongosh", "mongo", "mongodump",
        "mongorestore", "mongoexport", "mongoimport", "sqlite3", "litecli", "redis-cli",
        "sqlcmd", "sqlplus", "cqlsh", "usql", "clickhouse-client", "duckdb", "prisma",
        "alembic", "flyway", "liquibase",
    }
)  # fmt: skip
_INFO_ONLY_ARGS = frozenset({"--version", "-v", "--help", "-?"})

_FORGE_PROGRAMS = frozenset({"gh", "glab"})
_FORGE_READ_VERBS = frozenset({"view", "list", "ls", "status", "diff", "checks", "show", "help"})

# Programs whose purpose is to write: reported as such (they are MUTATING either way, because
# nothing outside the read-only table is ever read-only).
_WRITE_PROGRAMS = frozenset(
    {
        "set-content", "add-content", "out-file", "tee-object", "tee", "new-item", "clear-content",
        "copy-item", "move-item", "rename-item", "remove-item", "export-csv", "export-clixml",
        "sc", "ac", "ni", "ri", "ren", "rename", "copy", "move", "cp", "mv", "rm", "del", "erase",
        "touch", "truncate", "dd", "install", "ln", "mkdir", "md", "rmdir", "rd", "sed", "perl",
    }
)  # fmt: skip

_RANK = {
    CommandClass.READ_ONLY: 0,
    CommandClass.MUTATING: 1,
    CommandClass.HIGH_RISK: 2,
    CommandClass.BLOCKED: 3,
}

_Finding = tuple[CommandClass, str]


def _git_command(tokens: list[str]) -> tuple[str, list[str], list[str]]:
    """``(subcommand, its arguments, global options)`` of a ``git`` argv, skipping ``-C dir`` etc."""
    index, global_opts = 1, []
    while index < len(tokens):
        token = tokens[index]
        if token in _GIT_GLOBAL_WITH_VALUE:
            global_opts.extend(tokens[index : index + 2])
            index += 2
        elif token.startswith("-"):
            global_opts.append(token)
            index += 1
        else:
            return token.lower(), tokens[index + 1 :], global_opts
    return "", [], global_opts


def _exec_config_key(text: str) -> bool:
    """True when *text* (``key`` or ``key=value``) names a git setting that runs a program."""
    return bool(_GIT_EXEC_CONFIG.match(text.split("=", 1)[0].strip()))


def _analyse_git_config(rest: list[str]) -> _Finding | None:
    """``git config ...``: writing a program-running setting, or any setting outside the project."""
    options = [a.lower() for a in rest if a.startswith("-")]
    positional = [a for a in rest if not a.startswith("-")]
    if positional[:1] and positional[0].lower() in _GIT_CONFIG_VERBS:
        verb, positional = positional[0].lower(), positional[1:]
    else:
        verb = ""
    reads = verb in ("get", "list") or any(
        o in _GIT_CONFIG_READ_OPTIONS or o.startswith("--get") for o in options
    )
    writes = not reads and (
        verb in ("set", "unset", "rename-section", "remove-section", "edit")
        or any(o in _GIT_CONFIG_WRITE_OPTIONS or o in ("--edit", "-e") for o in options)
        or len(positional) >= 2
    )
    if not writes:
        return None
    if any(o in ("--global", "--system") or o.startswith("--file") or o == "-f" for o in options):
        return CommandClass.HIGH_RISK, "changes git configuration outside this repository"
    if "--edit" in options or "-e" in options or verb == "edit":
        return CommandClass.HIGH_RISK, "opens git configuration in an editor"
    if any(_exec_config_key(a) for a in positional[:1]):
        return (
            CommandClass.HIGH_RISK,
            "sets a git option that makes git run a program (hooks, helpers, remotes)",
        )
    return None


def _analyse_git(tokens: list[str]) -> _Finding | None:
    sub, rest, global_opts = _git_command(tokens)
    if any(o.lower().startswith("alias.") for o in global_opts):
        return CommandClass.HIGH_RISK, "defines a git alias for this command"
    # ``git -c core.fsmonitor=CMD status`` / ``-c core.sshCommand=CMD fetch`` make git itself
    # run CMD, which need not be on the executable allowlist: confirmed in every mode.
    for index, option in enumerate(global_opts):
        value = ""
        if option == "-c" and index + 1 < len(global_opts):
            value = global_opts[index + 1]
        elif option.startswith("--config-env"):
            value = option.split("=", 1)[1] if "=" in option else ""
            if not value and index + 1 < len(global_opts):
                value = global_opts[index + 1]
        if value and _exec_config_key(value):
            return (
                CommandClass.HIGH_RISK,
                "sets a git option that makes git run a program for this command",
            )
    if sub == "config":
        found = _analyse_git_config(rest)
        if found is not None:
            return found
    if sub == "grep" and any(
        a.startswith("--no-i") or a.startswith("--unt") or a == "--no-exclude-standard"
        for a in rest
    ):
        return (
            CommandClass.HIGH_RISK,
            "searches files git does not track, which includes ignored credential files",
        )
    if sub in _GIT_REMOTE_MUTATIONS:
        return CommandClass.HIGH_RISK, "publishes to a remote repository"
    if sub == "remote" and rest[:1] and rest[0].lower() in ("add", "set-url", "remove", "rm"):
        return CommandClass.HIGH_RISK, "changes where this repository publishes"
    if sub == "submodule" and rest[:1] == ["foreach"]:
        return CommandClass.HIGH_RISK, "runs a command in every submodule"
    # The history-rewriting rules are written against ``git <sub> <args>`` text.
    canonical = " ".join(["git", sub, *rest])
    for pattern, why in _HIGH_RISK_PATTERNS:
        if pattern.search(canonical):
            return CommandClass.HIGH_RISK, why
    return None


def _analyse_docker(tokens: list[str]) -> _Finding | None:
    args = [t.lower() for t in tokens[1:]]
    positional = [a for a in args if not a.startswith("-")]
    if not positional:
        if all(a in _INFO_ONLY_ARGS for a in args):
            return None
        return CommandClass.HIGH_RISK, "changes Docker state"
    first = positional[0]
    if first in _DOCKER_NOUNS and len(positional) > 1:
        # ``docker compose up`` / ``docker volume rm``: judge the verb after the noun.
        if positional[1] in _DOCKER_READ_VERBS:
            return None
        return CommandClass.HIGH_RISK, f"docker {first} {positional[1]} changes Docker state"
    if first in _DOCKER_READ_VERBS:
        return None
    return CommandClass.HIGH_RISK, f"docker {first} changes Docker state or runs a container"


def _analyse_database(program: str, tokens: list[str]) -> _Finding | None:
    args = [t.lower() for t in tokens[1:]]
    if args and all(a in _INFO_ONLY_ARGS for a in args):
        return None
    return (
        CommandClass.HIGH_RISK,
        f"{program} talks to a database directly, bypassing the database integration's "
        "read-only and approval rules",
    )


def _analyse_forge(program: str, tokens: list[str]) -> _Finding | None:
    args = [t.lower() for t in tokens[1:] if not t.startswith("-")]
    if not args and all(t.lower() in _INFO_ONLY_ARGS for t in tokens[1:]):
        return None
    if args[:1] != ["api"] and any(a in _FORGE_READ_VERBS for a in args[1:2]):
        return None
    return CommandClass.HIGH_RISK, f"{program} changes a hosted repository"


def _join(tokens: list[str]) -> str:
    return " ".join(shlex.quote(t) if not t.isalnum() else t for t in tokens)


def _plain_name(token: str) -> str:
    """``C:\\tools\\npx.cmd`` is ``npx``."""
    program = program_name(token).replace("\\", "/").rsplit("/", 1)[-1]
    return program.rsplit(".", 1)[0] if program.endswith((".cmd", ".bat", ".ps1")) else program


def _deletes(tokens: list[str]) -> bool:
    """``rm``, also behind starters such as ``env``."""
    for _ in range(_MAX_DEPTH):
        if not tokens:
            return False
        if program_name(tokens[0]).rsplit("/", 1)[-1] in ("rm", "unlink", "del"):
            return True
        inner = _inner_command(tokens)
        try:
            tokens = split_command(inner) if inner else []
        except ValueError:
            return False
    return False


def _analyse_find(tokens: list[str], depth: int) -> _Finding | None:
    """``find``: deleting every match, or whatever ``-exec`` runs on them."""
    args = [t.lower() for t in tokens[1:]]
    if "-delete" in args:
        return CommandClass.HIGH_RISK, "deletes every file it finds"
    for index, arg in enumerate(args):
        if arg not in ("-exec", "-execdir", "-ok", "-okdir"):
            continue
        inner = tokens[index + 2 :]
        if _deletes(inner):
            return CommandClass.HIGH_RISK, "deletes every file it finds"
        if inner and depth < _MAX_DEPTH:
            found = _classify_line(_join(inner), depth + 1)
            if found is not None and found[0] is CommandClass.HIGH_RISK:
                return found
    return None


def _package_runner_command(program: str, rest: list[str]) -> str | None:
    """What ``npx PKG``, ``npm exec -- PKG`` or ``uv run PROG`` starts, without ``@version``.

    An unknown option may or may not take the next word as its value. Both readings are then
    returned as one command line, so the stricter verdict counts.
    """
    starters = _PACKAGE_RUNNERS[program]
    pending = "" not in starters
    unsure = False
    readings: list[str] = []
    index = 0
    while index < len(rest):
        token = rest[index]
        if token in ("-c", "--call") and program in ("npx", "npm") and rest[index + 1 :]:
            return rest[index + 1]  # ``npx -c "cdk deploy"``: a whole command line
        if token.startswith("--call=") and program in ("npx", "npm"):
            return token.partition("=")[2]
        if token.startswith("-"):
            unsure = unsure or not (
                "=" in token or token in _RUNNER_VALUED or token in _RUNNER_FLAGS
            )
            index += 2 if token in _RUNNER_VALUED else 1
        elif pending:
            if token.lower() not in starters:
                return None
            pending, index = False, index + 1
        else:
            name = token.lstrip("@").partition("@")[0].rsplit("/", 1)[-1]
            if name:
                readings.append(_join([name, *rest[index + 1 :]]))
            if not unsure:
                break
            unsure, index = False, index + 1
    return " ; ".join(readings) or None


def _inner_command(tokens: list[str]) -> str | None:
    """The command *line* a wrapper (``env``, ``cmd /c``, ``bash -c``, ``timeout``) hands on to."""
    program = _plain_name(tokens[0])
    rest = tokens[1:]
    if program in _SHELL_RUNNERS:
        flags = _SHELL_RUNNERS[program]
        for index, token in enumerate(rest):
            if token.lower() in flags and index + 1 < len(rest):
                return " ".join(rest[index + 1 :])
        return None
    if program in _PACKAGE_RUNNERS:
        return _package_runner_command(program, rest)
    if program == "timeout":
        rest = [t for t in rest if not t.startswith("-")][1:]
    elif program in _WRAPPERS:
        while rest and (rest[0].startswith("-") or "=" in rest[0]):
            # ``xargs -n 1 CMD``, ``nice -n 10 CMD``: the number belongs to the option.
            takes_number = rest[0].startswith("-") and rest[1:2] and rest[1].isdigit()
            rest = rest[2:] if takes_number else rest[1:]
    else:
        return None
    return _join(rest) if rest else None


def _classify_simple(command: str, depth: int) -> _Finding | None:
    """Verdict for one simple command (no chaining), or ``None`` when nothing here is notable."""
    try:
        tokens = split_command(command)
    except ValueError:
        return None
    while tokens and _ASSIGNMENT.match(tokens[0]):  # ``AWS_PROFILE=prod terraform apply``
        tokens = tokens[1:]
    if not tokens:
        return None
    program = _plain_name(tokens[0])

    inner = _inner_command(tokens) if depth < _MAX_DEPTH else None
    if inner:
        return _classify_line(inner, depth + 1)
    if program == "git":
        return _analyse_git(tokens)
    if program in _DOCKER_PROGRAMS:
        return _analyse_docker(tokens)
    if program in _DATABASE_PROGRAMS:
        return _analyse_database(program, tokens)
    if program in _FORGE_PROGRAMS:
        return _analyse_forge(program, tokens)
    if program == "find":
        return _analyse_find(tokens, depth)
    if program in ("python", "python3", "py") and tokens[1:2] == ["-m"] and tokens[2:]:
        program, tokens = tokens[2].lower(), tokens[2:]  # ``python -m twine upload``
    if program == "rsync" and any(
        t.startswith(("--del", "--remove-s")) and t != "--delay-updates" for t in tokens[1:]
    ):
        return CommandClass.HIGH_RISK, "deletes files while copying"
    if program == "robocopy" and {"/mir", "/purge", "/mov", "/move"} & {t.lower() for t in tokens}:
        return CommandClass.HIGH_RISK, "deletes files while copying"
    reason = analyse_remote_tool(program, tokens[1:])
    if reason is not None:
        return CommandClass.HIGH_RISK, reason
    if program in _WRITE_PROGRAMS:
        return CommandClass.MUTATING, "writes or removes files"
    return None


def _classify_line(command: str, depth: int) -> _Finding | None:
    """The most severe verdict over every simple command in *command* (chained or not)."""
    worst: _Finding | None = None
    for segment in split_segments(command):
        found = _classify_simple(segment, depth)
        if found is not None and (worst is None or _RANK[found[0]] > _RANK[worst[0]]):
            worst = found
    return worst


def classify(command: str) -> tuple[CommandClass, str]:
    """Return the class of *command* and a short human reason."""
    verdict = classify_command(command)
    if verdict.mode is ApprovalMode.BLOCK:
        return CommandClass.BLOCKED, verdict.reason
    for pattern, why in _HIGH_RISK_PATTERNS:
        if pattern.search(command):
            return CommandClass.HIGH_RISK, why
    found = _classify_line(command, 0)
    if found is not None and found[0] is CommandClass.HIGH_RISK:
        return found
    if verdict.mode is ApprovalMode.SAFE:
        return CommandClass.READ_ONLY, "read-only command"
    if found is not None:
        return found
    if has_shell_syntax(command):
        return CommandClass.MUTATING, "shell chaining, piping or redirection may change files"
    return CommandClass.MUTATING, "may change files or state"


# ── What a command writes to ─────────────────────────────────────────────────────────────────
#
# Whether a command *changes* a credentials file is a different question from whether it is
# "read-only": ``cat .env`` only reads it, ``echo x > .env`` and ``cp .env.example .env`` change
# it, ``pytest --env-file .env`` merely names it. The functions below return only the operands
# a command writes, replaces, moves or deletes, so the caller can ask about secret files without
# flagging every command that mentions one.

# Every operand of these is written, truncated, created or deleted.
_OPERAND_WRITERS = frozenset(
    {
        "rm", "del", "erase", "remove-item", "ri", "rd", "rmdir", "clear-content", "clc",
        "truncate", "touch", "tee", "tee-object", "set-content", "sc", "add-content", "ac",
        "out-file", "new-item", "ni", "set-item", "export-csv", "export-clixml", "shred",
    }
)  # fmt: skip
# The destination (last operand, or ``-t DIR`` / ``-Destination``) is written; sources are read.
_DESTINATION_WRITERS = frozenset(
    {"cp", "copy", "copy-item", "cpi", "xcopy", "robocopy", "install", "ln", "rsync"}
)
# Source and destination both change (the source is removed or renamed).
_MOVERS = frozenset({"mv", "move", "move-item", "mi", "ren", "rename", "rename-item", "rni"})
# ``sed -i`` / ``perl -i`` edit their file operands in place; without -i they only print.
_IN_PLACE_EDITORS = frozenset({"sed", "perl"})
# git subcommands that overwrite or remove working-tree files named as operands.
_GIT_FILE_WRITERS = frozenset({"restore", "checkout", "rm", "mv", "clean"})
_DESTINATION_OPTIONS = frozenset({"-t", "--target-directory", "-destination", "-dest"})
_REDIRECT_END = " \t;|&<>\n\r"


def _redirect_targets(command: str) -> list[str]:
    """Words that follow an unquoted ``>``, ``>>``, ``>|``, ``n>`` or ``&>`` (glued or spaced).

    ``2>&1`` and ``>&2`` duplicate a descriptor and name no file.
    """
    targets: list[str] = []
    quote = ""
    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        if quote:
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            i += 1
            continue
        if ch != ">":
            i += 1
            continue
        while i < n and command[i] == ">":
            i += 1
        if command[i : i + 1] == "&" and (
            command[i + 1 : i + 2].isdigit() or command[i + 1 : i + 2] == "-"
        ):
            i += 2
            continue
        if i < n and command[i] == "|":
            i += 1
        while i < n and command[i] in " \t":
            i += 1
        word: list[str] = []
        word_quote = ""
        while i < n:
            c = command[i]
            if word_quote:
                if c == word_quote:
                    word_quote = ""
                else:
                    word.append(c)
            elif c in "'\"":
                word_quote = c
            elif c in _REDIRECT_END:
                break
            else:
                word.append(c)
            i += 1
        if word:
            targets.append("".join(word))
    return targets


def _operand_values(tokens: list[str]) -> list[str]:
    """Operands of a command: option words are dropped, ``--opt=value`` keeps its value."""
    values: list[str] = []
    for token in tokens:
        if token.startswith("-"):
            if "=" in token:
                values.append(token.split("=", 1)[1])
            continue
        if "=" in token and token.split("=", 1)[0].lower() in ("of", "if"):
            if token.lower().startswith("of="):
                values.append(token.split("=", 1)[1])
            continue
        values.append(token)
    return values


def _simple_write_targets(command: str, depth: int) -> list[str]:
    try:
        tokens = split_command(command)
    except ValueError:
        return []
    if not tokens:
        return []
    program = _plain_name(tokens[0])
    rest = tokens[1:]

    inner = _inner_command(tokens) if depth < _MAX_DEPTH else None
    if inner:
        return command_write_targets(inner, depth + 1)
    if program in _OPERAND_WRITERS:
        return _operand_values(rest)
    if program in _MOVERS:
        return _operand_values(rest)
    if program == "dd":  # only ``of=`` is written; ``if=`` is read
        return [t.split("=", 1)[1] for t in rest if t.lower().startswith("of=")]
    if program in _DESTINATION_WRITERS:
        # ``-t DIR`` / ``--target-directory=DIR`` / ``-Destination DIR`` name the destination
        # explicitly; every other operand is then a source. Otherwise it is the last operand.
        named: list[str] = []
        for index, token in enumerate(rest):
            option, equals, value = token.partition("=")
            if option.lower() in _DESTINATION_OPTIONS:
                if equals:
                    named.append(value)
                elif index + 1 < len(rest):
                    named.append(rest[index + 1])
        return named or _operand_values(rest)[-1:]
    if program in _IN_PLACE_EDITORS:
        in_place = any(
            t.lower().startswith("--in-place")
            or (t.startswith("-") and not t.startswith("--") and "i" in t[1:].lower())
            for t in rest
        )
        return _operand_values(rest) if in_place else []
    if program == "git":
        sub, args, _ = _git_command(tokens)
        return _operand_values(args) if sub in _GIT_FILE_WRITERS else []
    return []


def command_write_targets(command: str, depth: int = 0) -> list[str]:
    """The path operands *command* writes, replaces, moves or deletes (best effort).

    Covers redirection (``>``, ``>>``, ``2>``, ``&>``, ``>|``), the write commands of POSIX and
    PowerShell (``tee``, ``Set-Content``, ``Out-File``, ``Remove-Item`` ...), copy and move
    destinations, in-place editors and git commands that overwrite working-tree files, in every
    chained segment and inside ``env`` / ``cmd /c`` / ``powershell -Command`` / ``bash -c``
    wrappers. It names what a command line *says* it writes; what a program decides to write on its
    own (``python script.py``) is not visible here. Commands that only read a file name it without
    being listed.
    """
    targets = _redirect_targets(command)
    for segment in split_segments(command):
        targets.extend(_simple_write_targets(segment, depth))
    return targets
