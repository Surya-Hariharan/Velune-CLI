"""Which command-line tools change something outside this machine, and which uses only look.

Cloud, Kubernetes, infrastructure and hosting tools act on systems that ``/rewind`` cannot
restore. As for Docker and ``gh`` in :mod:`velune.permissions.commands`, the *known read-only*
commands are listed and everything else needs approval, so a new or unusual subcommand asks
instead of slipping through. Package registries are the exception: their tools mostly do local
work, so there the publishing commands are listed.
"""

from __future__ import annotations

from dataclasses import dataclass


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


def _reads(anything: str, **nested: str) -> dict[str, frozenset[str] | None]:
    table: dict[str, frozenset[str] | None] = dict.fromkeys(anything.split())
    table.update({noun: _set(verbs) for noun, verbs in nested.items()})
    return table


@dataclass(frozen=True)
class _Tool:
    """One tool's read-only commands. A value lists the second words that are reads, None = any."""

    changes: str
    reads: dict[str, frozenset[str] | None]
    # Options before the command that take a separate value (``kubectl -n prod get pods``).
    valued: frozenset[str] = frozenset()
    # Options before the command that stand alone.
    flags: frozenset[str] = frozenset()


_KUBECTL = _Tool(
    "a Kubernetes cluster",
    _reads(
        "get describe logs top version explain api-resources api-versions cluster-info diff wait "
        "events options completion help kustomize",
        config="view current-context get-contexts get-clusters get-users",
        auth="can-i whoami",
        rollout="status history",
    ),
    valued=_set(
        "-n --namespace --context --cluster --user --kubeconfig -s --server --as --as-group "
        "--request-timeout -v --v"
    ),
)
_HELM = _Tool(
    "a Kubernetes cluster",
    _reads(
        "list ls status get history search show inspect template lint version env verify "
        "completion help create package dependency dep",
        repo="list ls",
        plugin="list ls",
    ),
    valued=_set("-n --namespace --kube-context --kubeconfig"),
    flags=_set("--debug"),
)
_TERRAFORM = _Tool(
    "cloud infrastructure",
    _reads(
        "init plan validate fmt hclfmt show output graph providers version get modules help "
        "hclvalidate",
        state="list show pull",
        workspace="list show",
    ),
    flags=_set("-no-color --no-color"),
)
_PULUMI = _Tool(
    "cloud infrastructure",
    _reads(
        "preview pre about version whoami logs help gen-completion",
        stack="ls output graph history",
        config="get",
        plugin="ls",
    ),
    valued=_set("-C --cwd -s --stack --color -v --verbose"),
    flags=_set("--non-interactive --logtostderr"),
)
_CDK = _Tool(
    "cloud infrastructure",
    _reads("synth synthesize diff ls list doctor docs notices init help"),
    valued=_set("-a --app -c --context --profile"),
)
_SERVERLESS = _Tool(
    "cloud infrastructure", _reads("print package info logs version help diff types")
)
# Tools that host or run an app: ``<verb>`` or ``<noun> <verb>``.
_HOSTING = _Tool(
    "a hosted service",
    _reads("ls list whoami logs inspect status info version help show dev build types"),
)
_HOSTING_CHANGES = _set(
    "rm remove delete destroy deploy redeploy rollback promote alias create add set put unset "
    "link unlink push publish purge restart scale stop start suspend resume up down run exec ssh"
)

_TOOLS: dict[str, _Tool] = {
    "kubectl": _KUBECTL,
    "oc": _KUBECTL,
    "helm": _HELM,
    "terraform": _TERRAFORM,
    "tofu": _TERRAFORM,
    "terragrunt": _TERRAFORM,
    "pulumi": _PULUMI,
    "cdk": _CDK,
    "cdktf": _CDK,
    # npm packages named differently from the program they run (``npx aws-cdk deploy``).
    "aws-cdk": _CDK,
    "cdktf-cli": _CDK,
    "firebase-tools": _HOSTING,
    "netlify-cli": _HOSTING,
    "sst": _SERVERLESS,
    "serverless": _SERVERLESS,
    "sls": _SERVERLESS,
    **dict.fromkeys(
        (
            "vercel", "netlify", "fly", "flyctl", "heroku", "wrangler", "firebase", "railway",
            "supabase", "doctl", "eksctl", "argocd", "flux",
        ),
        _HOSTING,
    ),
}  # fmt: skip


@dataclass(frozen=True)
class _Cloud:
    """A cloud CLI: ``<program> <group>... <verb> [operand]``."""

    valued: frozenset[str]
    flags: frozenset[str]
    read_verbs: frozenset[str]
    read_prefixes: tuple[str, ...] = ("describe-", "list-", "get-", "show-")

    def is_read(self, word: str) -> bool:
        return word in self.read_verbs or word.startswith(self.read_prefixes)


_AWS = _Cloud(
    _set(
        "--profile --region --output --endpoint-url --query --color --ca-bundle "
        "--cli-read-timeout --cli-connect-timeout"
    ),
    _set("--debug --no-cli-pager --no-paginate --no-verify-ssl --no-sign-request"),
    _set("ls help wait tail filter-log-events lookup-events validate-template scan query list"),
    ("describe-", "list-", "get-", "head-", "batch-get-", "search-"),
)
_GCLOUD = _Cloud(
    _set(
        "--project --account --configuration --format --verbosity --billing-project "
        "--impersonate-service-account"
    ),
    _set("--quiet -q"),
    _set("list describe get show read ls cat info version help get-value"),
)
_AZ = _Cloud(
    _set("--subscription --resource-group -g --output -o --query"),
    _set("--debug --verbose --only-show-errors"),
    _set("list show version help what-if"),
)
_CLOUDS = {"aws": _AWS, "gcloud": _GCLOUD, "gsutil": _GCLOUD, "bq": _GCLOUD, "az": _AZ}
_CLOUD_CHANGES = _HOSTING_CHANGES | _set("update reset import move")
# Printing a credential is not a harmless read, although its name starts like one.
_CREDENTIAL_READS = _set(
    "get-secret-value get-access-token get-login-password get-login get-session-token "
    "get-federation-token get-authorization-token get-credentials get-password-data"
)

# Package registries: the commands that publish, withdraw or change who owns a package.
_NPM = _set(
    "publish unpublish deprecate undeprecate owner author access dist-tag dist-tags token "
    "org team hook adduser login logout star unstar profile"
)
_REGISTRY: dict[str, frozenset[str]] = {
    "npm": _NPM,
    "pnpm": _NPM,
    "yarn": _NPM,
    "bun": _set("publish"),
    "cargo": _set("publish yank owner login logout"),
    "gem": _set("push yank owner signin signout"),
    "twine": _set("upload register"),
    "poetry": _set("publish"),
    "uv": _set("publish"),
    "flit": _set("publish"),
    "hatch": _set("publish"),
    "pdm": _set("publish"),
    "mvn": _set("deploy release:perform"),
}
# npm commands whose next words are package or script names, not a command.
_NPM_NAMES_FOLLOW = _set(
    "install i add ci uninstall remove rm update up view info show search explain why ls list "
    "run run-script test start exec x dlx create init link outdated audit pack config help"
)
# npm commands with a listing form (``npm owner ls PKG``). For the others, such as
# ``npm unpublish list``, the next word is a package name.
_NPM_LISTS = _set("owner author access dist-tag dist-tags token org team hook")

_POWER = _set("shutdown reboot halt poweroff stop-computer restart-computer")
_SERVICE_READS = _set(
    "status show cat list-units list-unit-files list-timers is-active is-enabled is-failed"
)
_SERVICE_CMDLETS = _set("stop-service restart-service remove-service set-service suspend-service")


def _asks_for_help(args: list[str]) -> bool:
    """``<tool> ... --help``: prints help and does nothing (after ``--`` it belongs to another)."""
    if "--" in args:
        return False
    return args[-1:] in (["--help"], ["-help"]) or args in (["-h"], ["--version"], ["-version"])


def _words(args: list[str], valued: frozenset[str], flags: frozenset[str]) -> list[str] | None:
    """The command words of *args*, or None when an option before them cannot be understood.

    An unknown option might take the next word as its value, which would shift what looks like
    the command (``kubectl --new-option get delete ns prod``).
    """
    words: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if not token.startswith("-"):
            words.append(token.lower())
        elif token in valued:
            index += 1
        elif not words and "=" not in token and token not in flags:
            return None
        index += 1
    return words


def _tool_changes(tool: _Tool, args: list[str]) -> bool:
    words = _words(args, tool.valued, tool.flags)
    if not words:
        return bool(args) or tool is _HOSTING  # a bare ``vercel`` deploys
    if words[0] in tool.reads:
        second = tool.reads[words[0]]
        return second is not None and (len(words) < 2 or words[1] not in second)
    if tool is _HOSTING and len(words) > 1 and words[0] not in _HOSTING_CHANGES:
        return words[1] not in tool.reads  # ``vercel env ls``
    return True


def _cloud_changes(program: str, cloud: _Cloud, args: list[str]) -> bool:
    words = _words(args, cloud.valued, cloud.flags)
    if not words:
        return bool(args)
    if _CREDENTIAL_READS.intersection(words) or "--with-decryption" in args:
        return True
    if program == "aws":  # always ``aws <service> <action>``
        return words[0] != "help" and not (len(words) > 1 and cloud.is_read(words[1]))
    if program in ("gsutil", "bq"):
        return not cloud.is_read(words[0])
    # ``gcloud``/``az``: the verb comes after any number of groups, then at most one name. A
    # change verb directly before it makes the last word a name: ``projects delete list``.
    # A change verb further left counts too: ``instances delete vm-a list``. The first words are
    # groups (``run services list``), so they do not.
    groups = 2 if words[0] in ("alpha", "beta") else 1
    if any(w.split("-", 1)[0] in _CLOUD_CHANGES for w in words[groups:-2]):
        return True
    if len(words) > 1 and cloud.is_read(words[-2]):
        before = words[-3:-2]
        return bool(before) and before[0].split("-", 1)[0] in _CLOUD_CHANGES
    if not cloud.is_read(words[-1]):
        return True
    return len(words) > 1 and words[-2].split("-", 1)[0] in _CLOUD_CHANGES


def _publishes(program: str, args: list[str]) -> bool:
    # ``cargo +nightly publish``: the toolchain is not the command.
    words = [a.lower() for a in args if not a.startswith(("-", "+"))]
    if program == "dotnet":
        return words[:1] == ["nuget"] and words[1:2] in (["push"], ["delete"])
    if program in ("gradle", "gradlew"):
        return any(w.startswith("publish") and w != "publishtomavenlocal" for w in words)
    verbs = _REGISTRY[program]
    if program == "mvn":  # ``mvn clean deploy``: every word is a step to run
        return bool(verbs.intersection(words))
    if program not in ("npm", "pnpm", "yarn"):
        return bool(words) and words[0] in verbs
    # An option's value may come before the command (``npm --registry URL publish``), so the
    # first word that is a command decides.
    for index, token in enumerate(args):
        word = token.lower()
        after_option = index > 0 and args[index - 1].startswith("--") and "=" not in args[index - 1]
        if word in _NPM_NAMES_FOLLOW and not after_option:
            return False
        # npm also accepts a shortened command (``npm pub``).
        short = len(word) > 2 and ("publish".startswith(word) or "unpublish".startswith(word))
        if word in verbs or short:
            return word not in _NPM_LISTS or args[index + 1 : index + 2] not in (["ls"], ["list"])
    return False


def analyse_remote_tool(program: str, args: list[str]) -> str | None:
    """Why ``program args`` needs approval in every mode, or None when nothing here says so."""
    if _asks_for_help(args):
        return None
    if program in ("kubectl", "oc") and (
        "--raw" in args or any("secret" in a.lower() for a in args if not a.startswith("-"))
    ):
        return f"{program} may reveal credentials"
    if program in _TOOLS:
        tool = _TOOLS[program]
        return f"{program} may change {tool.changes}" if _tool_changes(tool, args) else None
    if program in _CLOUDS:
        if _cloud_changes(program, _CLOUDS[program], args):
            return f"{program} may change cloud resources or reveal credentials"
        return None
    if program in ("ansible", "ansible-playbook"):
        looks = {"--check", "--syntax-check", "--list-hosts", "--list-tasks", "--list-tags"}
        return None if looks.intersection(args) else f"{program} changes the hosts it targets"
    if program in _REGISTRY or program in ("dotnet", "gradle", "gradlew"):
        if _publishes(program, args):
            return "publishes a package or changes its registry settings"
        return None
    if program in _POWER:
        return "shuts down or restarts the computer"
    if program in _SERVICE_CMDLETS:
        return "changes a system service"
    if program in ("systemctl", "service"):
        words = [a.lower() for a in args if not a.startswith("-")]
        verb = words[1:2] if program == "service" else words[:1]
        if verb and verb[0] not in _SERVICE_READS:
            return "changes a system service"
    return None
