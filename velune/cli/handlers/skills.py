"""``/skills`` — list, create, view, delete and use skills; view permission profiles."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from rich.markdown import Markdown
from rich.markup import escape
from rich.table import Table

from velune.cli import design
from velune.cli.interactive import (
    BACK,
    CANCEL,
    Option,
    ask,
    is_interactive_tty,
    single_select,
    text_input,
)
from velune.swarm import user_skills
from velune.swarm.library import LibraryError, Skill, SkillLibrary

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL


def load_library(repl: VeluneREPL) -> SkillLibrary:
    """The library for the REPL's workspace (project files only when trusted)."""
    from velune.swarm.setup import load_library as load

    manager = getattr(repl, "_plugin_manager", None)
    return load(repl.container, manager.all_skills() if manager is not None else [])


def _flow_text(stages: tuple[tuple[str, ...], ...]) -> str:
    return " → ".join(", ".join(stage) for stage in stages)


def _table(title: str, details: str) -> Table:
    """Name plus one wrapping details cell, so it reads at any terminal width."""
    table = Table(title=title, box=None, header_style=f"bold {design.ACCENT}", padding=(0, 2, 0, 0))
    table.add_column("Name", no_wrap=True)
    table.add_column(details)
    return table


async def cmd_skills(repl: VeluneREPL, args: str) -> None:
    # Only the first word is split off: a pasted skill keeps its line breaks, a path its spaces.
    name, rest = (args.split(None, 1) + ["", ""])[:2]
    if name.lower() == "git":
        op, value = (rest.split(None, 1) + ["", ""])[:2]
        if op.lower() == "push":
            return await repl._cmd_push(value)
        if op.lower() == "pr":
            return await repl._cmd_pr(value)
        if op.lower() == "issue":
            return await repl._cmd_issue(value)
        _warn(repl, "Usage: /skills git <push|pr|issue> [arguments]")
        return
    action = _ACTIONS.get(name.lower())
    if action is None:
        _warn(repl, f"Unknown option: {name}. Use create, view, delete, use or git.")
        return
    try:
        await action(repl, load_library(repl), rest.strip())
    except LibraryError as exc:
        _warn(repl, _sentence(exc))


def _warn(repl: VeluneREPL, message: str) -> None:
    repl.console.print(f"[{design.WARN}]{escape(message)}[/]")


def _sentence(exc: Exception) -> str:
    text = str(exc)
    return f"{text[:1].upper()}{text[1:]}."


async def _list(repl: VeluneREPL, library: SkillLibrary, _rest: str) -> None:
    skills = _table("Skills", "Team (in order) · output · default permission")
    for skill in library.skills.values():
        skills.add_row(
            skill.slug,
            f"{escape(_flow_text(skill.flow))}\n"
            f"[{design.MUTED}]{skill.output} · {escape(skill.default_permission)} · "
            f"{skill.source}[/]",
        )
    profiles = _table("Permission profiles", "Tools · writes · commands · MCP")
    for profile in library.profiles.values():
        profiles.add_row(
            profile.slug,
            f"{', '.join(sorted(profile.tools)) or 'no tools'}\n"
            f"[{design.MUTED}]writes {profile.write} · commands {profile.commands} · "
            f"mcp {escape(', '.join(profile.mcp)) or 'none'} · {profile.source}[/]",
        )
    repl.console.print(skills)
    repl.console.print()
    repl.console.print(profiles)
    for warning in library.warnings:
        repl.console.print(f"[{design.WARN}]Skipped:[/] [{design.MUTED}]{escape(warning)}[/]")
    repl.console.print(
        f"[{design.MUTED}]/skills view <name> for details · /skills create to add your own · "
        "/skills use <name> <task> to run one[/]"
    )


# ── create ──────────────────────────────────────────────────────────────────


async def _create(repl: VeluneREPL, library: SkillLibrary, given: str) -> None:
    if given:
        saved = await _save(repl, library, given)
    else:
        saved = await _create_from_box(repl, library)
    if saved is None:
        repl.console.print(f"[{design.MUTED}]Cancelled.[/]")
        return
    skill, skipped = saved
    # Loaded again from disk, so what is reported is what a run will use.
    library = load_library(repl)
    loaded = library.skill(skill.slug)
    if loaded is None:
        _warn(repl, f"Saved {skill.path}, but it did not load. /skills shows why.")
        return
    repl.console.print(
        f"[{design.OK}]Created skill '{loaded.slug}'[/] [{design.MUTED}]{escape(str(loaded.path))}[/]\n"
        f"[{design.MUTED}]Team:[/] {escape(_flow_text(loaded.flow))}   "
        f"[{design.MUTED}]Default permission:[/] {escape(loaded.default_permission)}\n"
        f"[{design.MUTED}]Run it with[/] /skills use {loaded.slug} <task>"
    )
    if loaded.default_permission != skill.default_permission:
        _warn(repl, f"There is no permission profile '{skill.default_permission}'.")
    if skipped:
        _warn(repl, f"Only SKILL.md was copied, not: {', '.join(skipped)}")


async def _save(
    repl: VeluneREPL, library: SkillLibrary, given: str
) -> tuple[Skill, tuple[str, ...]] | None:
    """Save what the user gave; ``None`` when they cancelled naming it."""
    draft = user_skills.read_draft(given, Path(repl.container.get("runtime.workspace") or "."))
    if not draft.slug:
        if not is_interactive_tty():
            raise LibraryError("the skill needs a 'name:' in its frontmatter")
        name = await ask("Name this skill")
        if name is None:
            return None
        draft = replace(draft, slug=user_skills.slugify(name))
    return user_skills.create(draft, library), draft.skipped


async def _create_from_box(
    repl: VeluneREPL, library: SkillLibrary
) -> tuple[Skill, tuple[str, ...]] | None:
    """One box that takes a path or pasted contents, reopened with the reason on an error."""
    if not is_interactive_tty():
        raise LibraryError("say what to add: /skills create <path or contents>")
    text, hint = "", "Paste the contents of a SKILL.md, or type the path to one."
    while True:
        given = await text_input(
            "Skill contents or path",
            hint=hint,
            default=text,
            palette=True,
            frame_title="Create a skill",
        )
        if not isinstance(given, str) or not given.strip():
            return None
        try:
            return await _save(repl, library, given)
        except LibraryError as exc:
            text, hint = given, _sentence(exc)
            _warn(repl, hint)  # the box shows it too, but only while it is open


# ── view, delete, use ───────────────────────────────────────────────────────


async def _pick(title: str, options: list[Option], usage: str) -> str | None:
    if not is_interactive_tty():
        raise LibraryError(f"say which one: {usage}")
    chosen = await single_select(title, options, filterable=True, palette=True, frame_title=title)
    return chosen if chosen not in (BACK, CANCEL) else None


async def _view(repl: VeluneREPL, library: SkillLibrary, name: str) -> None:
    if not name:
        options = [Option(s.slug, s.slug, s.description) for s in library.skills.values()]
        options += [
            Option(p.slug, p.slug, f"Permission profile. {p.description}")
            for p in library.profiles.values()
            if p.slug not in library.skills
        ]
        name = await _pick("View a skill", options, "/skills view <name>") or ""
    if name:
        _show(repl, library, name)


async def _delete(repl: VeluneREPL, library: SkillLibrary, name: str) -> None:
    if not name:
        folders = user_skills.user_folders()
        if not folders:
            repl.console.print(
                f"[{design.MUTED}]You have no skills of your own. /skills create adds one.[/]"
            )
            return
        options = [Option(f.name, f.name, _describe(library, f)) for f in folders]
        name = await _pick("Delete a skill", options, "/skills delete <name>") or ""
        if not name:
            return
    folder = user_skills.find_folder(name)
    if folder is None:
        _refuse_delete(repl, library, name)
        return

    from velune.cli.handlers.confirm import confirm_destructive

    _warn(repl, f"Delete the skill '{folder.name}'? This removes {folder}")
    extra = sorted(p.name for p in folder.iterdir() if p.name != "SKILL.md")
    if extra:
        _warn(repl, f"That folder also holds: {', '.join(extra)}")
    if not await confirm_destructive(repl, "Delete? This cannot be undone."):
        repl.console.print(f"[{design.MUTED}]Nothing was deleted.[/]")
        return
    user_skills.delete(folder)
    repl.console.print(f"[{design.OK}]Deleted skill '{escape(folder.name)}'.[/]")


def _describe(library: SkillLibrary, folder: Path) -> str:
    skill = library.skill(folder.name)
    if skill is None or skill.source != "user":
        return "Not loaded; /skills shows why"
    return skill.description


def _refuse_delete(repl: VeluneREPL, library: SkillLibrary, name: str) -> None:
    skill = library.skill(name)
    if skill is None:
        _warn(repl, f"You have no skill named '{name}'.")
    elif skill.source == "builtin":
        _warn(repl, f"'{skill.slug}' is built into Velune and cannot be deleted.")
    elif skill.source == "plugin":
        _warn(repl, f"'{skill.slug}' comes from a plugin. Turn it off with /plugin disable.")
    else:
        _warn(repl, f"'{skill.slug}' belongs to this project. Its file is {skill.path}")


async def _use(repl: VeluneREPL, library: SkillLibrary, rest: str) -> None:
    from velune.cli.handlers.council import execute_council_task

    name, task = (rest.split(None, 1) + ["", ""])[:2]
    if not name or not task:
        _warn(repl, "Usage: /skills use <name> <task>")
    elif library.skill(name) is None:
        _warn(repl, f"There is no skill named '{name}'. /skills lists them.")
    else:
        await execute_council_task(repl, task, skill=name)


def _show(repl: VeluneREPL, library: SkillLibrary, name: str) -> None:
    skill, profile = library.skill(name), library.profile(name)
    if skill is not None:
        repl.console.print(
            f"[bold]{escape(skill.name)}[/bold] [dim]({skill.slug}, {skill.source})[/dim]\n"
            f"{escape(skill.description)}\n"
            f"[dim]Team:[/dim] {escape(_flow_text(skill.flow))}   [dim]Lead:[/dim] {escape(skill.lead)}   "
            f"[dim]Writers:[/dim] {escape(', '.join(skill.writers)) or 'none'}\n"
            f"[dim]Output:[/dim] {skill.output}   "
            f"[dim]Default permission:[/dim] {escape(skill.default_permission)}"
        )
        repl.console.print(Markdown(skill.body))
        for role in skill.team:
            repl.console.print(Markdown(f"### {role}\n\n{skill.roles[role]}"))
        return
    if profile is not None:
        repl.console.print(
            f"[bold]{escape(profile.name)}[/bold] [dim]({profile.slug}, {profile.source})[/dim]\n"
            f"{escape(profile.description)}\n"
            f"[dim]Tools:[/dim] {', '.join(sorted(profile.tools)) or 'none'}   "
            f"[dim]Writes:[/dim] {profile.write}   [dim]Commands:[/dim] {profile.commands}   "
            f"[dim]MCP:[/dim] {', '.join(profile.mcp) or 'none'}   "
            f"[dim]Max tool calls:[/dim] {profile.max_tool_calls}"
        )
        repl.console.print(Markdown(profile.body))
        return
    _warn(repl, f"No skill or permission profile named '{name}'.")


_ACTIONS: dict[str, Callable[[VeluneREPL, SkillLibrary, str], Awaitable[None]]] = {
    "": _list,
    "create": _create,
    "view": _view,
    "show": _view,  # the old name
    "delete": _delete,
    "use": _use,
}
