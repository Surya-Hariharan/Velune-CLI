"""``velune models``: find, choose, download, delete and benchmark models."""

from __future__ import annotations

from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from velune.cli.context import CLIContext

console = Console()

models_cmd = typer.Typer(
    help="Find, download, choose, delete, and benchmark models.",
)


@models_cmd.command("resources")
def models_resources(
    ctx: typer.Context,
    profile: str | None = typer.Option(None, help="eco, balanced or performance"),
    measure_energy: bool | None = typer.Option(
        None,
        "--measure-energy/--no-measure-energy",
        help="Record whole-GPU energy per output token when NVIDIA counters are available.",
    ),
    expert_balance: bool | None = typer.Option(
        None,
        "--expert-balance/--no-expert-balance",
        help="Adjust eligible streamed expert placement using GPU and CPU pressure.",
    ),
    gpu_target_percent: int | None = typer.Option(
        None, min=1, max=99, help="Pace active engine rounds toward this NVIDIA activity target."
    ),
    gpu_busy_percent: int | None = typer.Option(
        None, min=1, max=100, help="Stop after three high NVIDIA GPU activity samples."
    ),
    ram_limit_mib: int | None = typer.Option(None, min=512),
    vram_limit_mib: int | None = typer.Option(None, min=512),
    ram_reserve_mib: int | None = typer.Option(None, min=0),
    vram_reserve_mib: int | None = typer.Option(None, min=0),
    idle_minutes: int | None = typer.Option(None, min=1, max=65535),
    max_concurrent_requests: int | None = typer.Option(None, min=1),
    save: bool = typer.Option(False, "--save", help="Save settings for this engine home."),
) -> None:
    """Preview memory budgets without starting the engine. Existing overrides are preserved."""
    import json

    from velune.core.errors.provider import ProviderConnectionError
    from velune.providers import engine_manager, engine_resources

    home = engine_manager.engine_home()
    path = home / "resources.json"
    try:
        current = engine_resources.ResourcePolicy.read(home)
        values = current.model_dump() if current else {}
        updates = {
            "profile": profile,
            "measure_energy": measure_energy,
            "expert_balance": expert_balance,
            "gpu_target_percent": gpu_target_percent,
            "gpu_busy_percent": gpu_busy_percent,
            "ram_limit_mib": ram_limit_mib,
            "vram_limit_mib": vram_limit_mib,
            "ram_reserve_mib": ram_reserve_mib,
            "vram_reserve_mib": vram_reserve_mib,
            "idle_minutes": idle_minutes,
            "max_concurrent_requests": max_concurrent_requests,
        }
        values.update({k: v for k, v in updates.items() if v is not None})
        policy = engine_resources.ResourcePolicy.model_validate(values)
        limits = engine_resources.preflight(policy).limits
        if save:
            if engine_manager.is_running():
                raise ProviderConnectionError("Close the running engine before saving settings.")
            home.mkdir(parents=True, exist_ok=True)
            engine_manager.write_json(path, policy.model_dump(exclude_none=True))
    except (ValueError, OSError, ProviderConnectionError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    warning = None
    if "devices" not in limits and "vram" not in limits:
        warning = "Only host memory detected. Discrete GPUs require NVML or --vram-limit-mib."
    if getattr(ctx.obj, "json_mode", False):
        print(
            json.dumps(
                {
                    "path": str(path),
                    "saved": save,
                    "policy": policy.model_dump(),
                    "limits": limits,
                    "warning": warning,
                }
            )
        )
        return
    console.print(f"{'Saved' if save else 'Preview'} ({policy.profile})  {path}", markup=False)
    stores = {"Host RAM": limits["host"], **limits.get("devices", {})}
    if "vram" in limits and "devices" not in limits:
        stores["Default VRAM"] = limits["vram"]
    for label, budget in stores.items():
        maximum = budget["maxBytes"] // engine_resources.MIB
        reserve = budget.get("reserveBytes", 0) // engine_resources.MIB
        console.print(f"{label}  maximum {maximum:,} MiB  reserve {reserve:,} MiB", markup=False)
    if warning:
        console.print(warning, style="yellow")
    if policy.gpu_target_percent is not None:
        console.print(f"GPU activity target {policy.gpu_target_percent}% (best effort)")
    if policy.expert_balance:
        console.print("Adaptive placement enabled for eligible streamed expert misses")
    if policy.measure_energy:
        console.print("GPU energy measurement enabled where counters are available")
    if policy.gpu_busy_percent is not None:
        console.print(f"GPU activity cutoff {policy.gpu_busy_percent}% over three samples")
    if not save:
        console.print("Preview only. Use --save to apply these settings on the next engine start.")


def _cap_badge(level) -> str:
    """Return a Rich markup checkmark/dash based on CapabilityLevel."""
    try:
        from velune.core.types.model import CapabilityLevel

        return "[green]✓[/green]" if level and level > CapabilityLevel.NONE else "[dim]—[/dim]"
    except Exception:
        return "[dim]—[/dim]"


def _health_badge(health: str) -> str:
    return {
        "healthy": "[green]●[/green]",
        "degraded": "[yellow]○[/yellow]",
        "offline": "[red]✗[/red]",
    }.get(health or "", "[dim]?[/dim]")


def _record_health(record: Any) -> str:
    """Health string for *record*.

    Shared by the results table and the "next steps" recommendation so the
    suggested default model can never contradict the health badge shown for
    that same model in the table directly above it.
    """
    return getattr(record, "health", "unknown") or "unknown"


def _recommended_model(records: list[Any]) -> Any | None:
    """First model worth suggesting as a default: healthy, else unverified.

    Never returns a model known to be offline unless nothing else exists —
    recommending `models use <x>` for an unreachable model walks the user
    straight into a dead end.
    """
    if not records:
        return None
    for wanted in ("healthy", "degraded", "unknown"):
        for record in records:
            if _record_health(record) == wanted:
                return record
    return None


def _short_location(location: str | None, max_len: int = 28) -> str:
    if not location:
        return "[dim]—[/dim]"
    if location == "cloud":
        return "[blue]cloud[/blue]"
    return location if len(location) <= max_len else "…" + location[-(max_len - 1) :]


@models_cmd.command("scan")
def models_scan(
    ctx: typer.Context,
    provider: str = typer.Option(None, "--provider", "-p", help="Specific provider to scan"),
) -> None:
    """Find the models you can use and save the list."""
    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    if cli_context is None:
        if ctx.obj and getattr(ctx.obj, "json_mode", False):
            import json

            print(json.dumps({"error": "Model discovery service is unavailable"}))
        else:
            console.print("[red]Model discovery service is unavailable.[/red]")
        raise typer.Exit(code=1)

    from velune.core.event_loop import submit

    registry = cli_context.container.get("runtime.model_registry")
    if provider:
        submit(registry.refresh_provider(provider))
        records = [m for m in registry.list_all() if m.provider_id == provider]
    else:
        submit(registry.refresh())
        records = registry.list_all()

    from velune.core.types.model import CapabilityLevel

    if cli_context.json_mode:
        import json

        out = []
        for record in records:
            capabilities_map = {
                "coding": record.capabilities.coding,
                "reasoning": record.capabilities.reasoning,
                "planning": record.capabilities.planning,
                "summarization": record.capabilities.summarization,
                "tool_use": record.capabilities.tool_use,
            }
            highest_cap = "general"
            highest_level = CapabilityLevel.NONE
            for cap_name, level in capabilities_map.items():
                if level > highest_level:
                    highest_level = level
                    highest_cap = cap_name
            specialization = highest_cap if highest_level > CapabilityLevel.NONE else "general"
            embedding_supported = record.capabilities.embedding > CapabilityLevel.NONE
            status = "offline" if _record_health(record) == "offline" else "online"

            out.append(
                {
                    "provider_id": record.provider_id,
                    "model_id": record.model_id,
                    "specialization": specialization,
                    "speed_tier": record.speed_tier,
                    "context_length": record.context_length,
                    "embedding_supported": embedding_supported,
                    "vision": record.capabilities.vision > CapabilityLevel.NONE,
                    "tool_use": record.capabilities.tool_use > CapabilityLevel.NONE,
                    "reasoning": record.capabilities.reasoning > CapabilityLevel.NONE,
                    "health": getattr(record, "health", "unknown"),
                    "location": getattr(record, "location", None),
                    "status": status,
                }
            )
        print(json.dumps(out))
        return

    table = Table(title="Discovered Models")
    table.add_column("Provider", style="cyan", no_wrap=True)
    table.add_column("Model", style="green")
    table.add_column("Vision", justify="center")
    table.add_column("Tool", justify="center")
    table.add_column("Reason", justify="center")
    table.add_column("Embed", justify="center")
    table.add_column("Speed", style="blue")
    table.add_column("Context", style="yellow")
    table.add_column("Health", justify="center")
    table.add_column("Location", style="dim", max_width=28)

    for record in records:
        health_src = _record_health(record)

        table.add_row(
            record.provider_id,
            record.model_id,
            _cap_badge(record.capabilities.vision),
            _cap_badge(record.capabilities.tool_use),
            _cap_badge(record.capabilities.reasoning),
            _cap_badge(record.capabilities.embedding),
            record.speed_tier,
            str(record.context_length),
            _health_badge(health_src),
            _short_location(getattr(record, "location", None)),
        )

    console.print(table)

    total = len(records)
    providers = {r.provider_id for r in records}
    console.print(f"[dim]Discovered {total} model(s) across {len(providers)} provider(s).[/dim]")

    if not records:
        console.print(
            "[dim]Connect a provider with [bold]velune setup[/bold], or check the ones you have "
            "with [bold]velune provider status[/bold].[/dim]"
        )
    else:
        from velune.cli import guidance, ui

        pick = _recommended_model(records)
        if pick is None:
            # Every discovered model is currently unreachable — suggesting one
            # would just fail. Point at the actual blocker instead.
            console.print(
                ui.next_steps(
                    "Models discovered, none reachable",
                    f"{total} model(s) found, but none are currently responding.",
                    guidance.steps_for("models_scanned_none_healthy") or [],
                )
            )
            return

        from velune.models.identity import short_ref

        steps = guidance.steps_for("models_scanned", model=short_ref(pick, registry.list_all()))
        if steps:
            console.print(
                ui.next_steps(
                    "Models discovered",
                    f"{total} model(s) ready across {len(providers)} provider(s).",
                    steps,
                )
            )


@models_cmd.command("list")
def models_list(ctx: typer.Context) -> None:
    """List registered models."""
    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    registry = cli_context.container.get("runtime.model_registry") if cli_context else None

    if cli_context and cli_context.json_mode:
        import json

        out = []
        if registry is not None:
            from velune.core.types.model import CapabilityLevel
            from velune.models.identity import model_ref

            records = registry.list_all()
            for record in records:
                capabilities = []
                for cap_name in [
                    "coding",
                    "reasoning",
                    "planning",
                    "summarization",
                    "tool_use",
                    "long_context",
                ]:
                    level = getattr(record.capabilities, cap_name, None)
                    if level and level > CapabilityLevel.NONE:
                        capabilities.append(cap_name)
                out.append(
                    {
                        "model_id": record.model_id,
                        "display_name": record.display_name,
                        "provider_id": record.provider_id,
                        "name": model_ref(record),
                        "location": getattr(record, "location", None),
                        "capabilities": capabilities,
                    }
                )
        print(json.dumps(out))
        return

    table = Table(title="Registered Models")
    table.add_column("ID", style="cyan")
    table.add_column("Name", style="green")
    table.add_column("Provider", style="magenta")
    table.add_column("Health", justify="center")
    table.add_column("Location", style="dim", max_width=28)
    table.add_column("Capabilities", style="blue")

    records = []
    if registry is None:
        table.add_row(
            "<uninitialized>", "Velune", "system", "[dim]?[/dim]", "[dim]—[/dim]", "bootstrap only"
        )
    else:
        from velune.core.types.model import CapabilityLevel

        records = registry.list_all()
        for record in records:
            capabilities = []
            for cap_name in [
                "coding",
                "reasoning",
                "planning",
                "summarization",
                "tool_use",
                "long_context",
            ]:
                level = getattr(record.capabilities, cap_name, None)
                if level and level > CapabilityLevel.NONE:
                    capabilities.append(f"{cap_name} ({level.name})")

            table.add_row(
                record.model_id,
                record.display_name,
                record.provider_id,
                _health_badge(getattr(record, "health", "unknown")),
                _short_location(getattr(record, "location", None)),
                ", ".join(capabilities) or "none",
            )

    console.print(table)

    # Get GPU info and show VRAM details
    gpu_info = None
    if cli_context:
        try:
            gpu_info = cli_context.container.get("runtime.gpu_info")
        except Exception:
            pass

    if gpu_info and gpu_info.get("has_gpu"):
        free_gb = gpu_info.get("vram_free_gb")
        if free_gb is not None:
            console.print(f"[dim]Available VRAM: {free_gb:.1f}GB[/dim]")

            over_budget = [
                m for m in records if m.vram_required_gb and m.vram_required_gb > free_gb
            ]
            if over_budget:
                console.print(f"[yellow]{len(over_budget)} models exceed available VRAM[/yellow]")

    if len(records) > 1:
        from velune.cli import guidance, ui
        from velune.models.identity import short_ref

        steps = guidance.steps_for("models_listed_multi", model=short_ref(records[0], records))
        if steps:
            console.print(
                ui.next_steps(
                    "Models registered",
                    f"{len(records)} models available — pick one to work with.",
                    steps,
                    kind="info",
                )
            )


def _persist_default_provider_toml(cli_context: CLIContext | None, provider_id: str) -> None:
    """Best-effort write of ``providers.default_provider`` into velune.toml.

    Mirrors the REPL's ``activate_model`` persistence so ``velune models use``
    and the interactive ``/model use`` converge on the same default. Failures
    are swallowed — a missing/read-only config must never break model switching.
    """
    from pathlib import Path

    from velune.providers.default_provider import set_default_provider

    if cli_context is not None:
        workspace = Path(cli_context.workspace)
        config_path = getattr(cli_context, "config_path", None) or (workspace / "velune.toml")
    else:
        config_path = Path.cwd() / "velune.toml"
    set_default_provider(provider_id, config_path=Path(config_path))


def _find_or_exit(registry: Any, name: str, *, json_mode: bool, hint: str) -> Any:
    """The one registered model *name* means; otherwise explain why not and exit 1."""
    from velune.models.registry import select_model

    found = select_model(registry, name) if registry is not None else None
    if found is not None and found.model is not None:
        return found.model
    candidates = found.refs if found is not None and found.ambiguous else []
    error = (
        f"'{name}' is available from more than one place"
        if candidates
        else f"Model '{name}' is not registered"
    )
    if json_mode:
        import json

        result: dict[str, Any] = {"success": False, "error": error}
        if candidates:
            result["candidates"] = candidates
        print(json.dumps(result))
    elif candidates:
        console.print(f"[yellow]{error}.[/yellow] Use the full name of the one you want:")
        for ref in candidates:
            console.print(f"  {ref}", style="cyan", markup=False, soft_wrap=True)
    else:
        console.print(f"[red]{error}.[/red] [dim]{hint}[/dim]")
    raise typer.Exit(code=1)


def _pick_server(cli_context: CLIContext | None, model: Any) -> tuple[Any, str]:
    """The engine's version of an Ollama mixture-of-experts model if it can run it, and a note."""
    from velune.core.event_loop import submit
    from velune.providers import engine_manager
    from velune.providers.connections import disconnected
    from velune.providers.engine_select import engine_choice, fast_ollama_route, moe_file

    if model.provider_id == "ollama" and disconnected("ollama"):
        raise typer.BadParameter("Ollama disconnected. Reconnect it before selecting this model.")
    config = getattr(getattr(cli_context, "runtime", None), "config", None)
    if not getattr(getattr(config, "providers", None), "moe_engine", True):
        return model, ""
    path = moe_file(model)
    if path is None:
        return model, ""
    if disconnected("velune-engine"):
        if engine_manager.strict_resources():
            raise typer.BadParameter("Engine disconnected. Strict limits prevent Ollama fallback.")
        return model, "Engine disconnected. Keeping the model on Ollama."
    if reason := fast_ollama_route(model, path):
        return model, reason
    choice = submit(engine_choice(model, path))
    if choice.model is None:
        if engine_manager.strict_resources():
            raise typer.BadParameter(f"{choice.reason}. Strict limits prevent Ollama fallback.")
        return model, f"Ollama selected for this mixture-of-experts model. {choice.reason}."
    return choice.model, "Velune engine selected for this mixture-of-experts model."


@models_cmd.command("use")
def models_use(
    ctx: typer.Context,
    model_id: str = typer.Argument(
        None, help="Model ID to make the default. Omit to show the current default."
    ),
) -> None:
    """Set (or show) the default model used for new chat/run sessions.

    This is the non-interactive twin of the REPL's ``/model use``: it persists
    the choice to ``~/.velune/active_model.json`` (so the next launch restores
    it) and records the provider as the workspace default in ``velune.toml``.
    """
    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    json_mode = bool(cli_context and cli_context.json_mode)
    registry = cli_context.container.get("runtime.model_registry") if cli_context else None

    from velune.cli.model_prefs import load_active_model, save_active_model

    if not model_id:
        pref = load_active_model()
        if json_mode:
            import json

            print(
                json.dumps(
                    {
                        "provider_id": pref.provider_id,
                        "model_id": pref.model_id,
                        **({"endpoint": pref.endpoint} if pref.endpoint else {}),
                    }
                    if pref
                    else {"provider_id": None, "model_id": None}
                )
            )
            return
        if pref:
            console.print(
                f"[green]Default model:[/green] [cyan]{pref.model_id}[/cyan] "
                f"[dim]({pref.provider_id}{f' · {pref.endpoint}' if pref.endpoint else ''})[/dim]"
            )
        else:
            console.print(
                "[yellow]No default model set.[/yellow] "
                "[dim]Run 'velune models use <model-id>' to choose one.[/dim]"
            )
        return

    descriptor = _find_or_exit(
        registry,
        model_id,
        json_mode=json_mode,
        hint="Run 'velune models scan' to discover it first.",
    )
    from velune.models.identity import model_endpoint, shown_name
    from velune.models.registry import no_adapter_reason

    if reason := no_adapter_reason(descriptor):
        if json_mode:
            import json

            print(json.dumps({"success": False, "error": reason}))
        else:
            console.print(f"[red]{reason}[/red]")
        raise typer.Exit(code=1)

    descriptor, note = _pick_server(cli_context, descriptor)
    if note and not json_mode:
        console.print(note, style="dim", markup=False)
    endpoint = model_endpoint(descriptor)
    save_active_model(descriptor.provider_id, descriptor.model_id, endpoint=endpoint or None)
    _persist_default_provider_toml(cli_context, descriptor.provider_id)

    if json_mode:
        import json

        print(
            json.dumps(
                {
                    "success": True,
                    "model_id": descriptor.model_id,
                    "provider_id": descriptor.provider_id,
                    **({"endpoint": endpoint} if endpoint else {}),
                }
            )
        )
    else:
        console.print(
            f"[green]Default model set:[/green] [cyan]{shown_name(descriptor)}[/cyan] "
            f"[dim]{descriptor.provider_id} · ctx {descriptor.context_length:,} · "
            f"{endpoint or ('local' if descriptor.is_local else 'cloud')}[/dim]"
        )


@models_cmd.command("pull")
def models_pull(
    ctx: typer.Context,
    model_id: str = typer.Argument(
        None, help="Ollama model to download (e.g. 'qwen2.5-coder:7b'). Omit to list suggestions."
    ),
) -> None:
    """Download a local model from the Ollama registry, then refresh the catalog.

    The non-interactive twin of the REPL's ``/pull``. With no argument it prints
    the curated recommendations (with sizes/RAM) instead of opening a picker, so
    it stays scriptable.
    """
    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    json_mode = bool(cli_context and cli_context.json_mode)

    from velune.providers.ollama_manager import RECOMMENDED_MODELS

    if not model_id:
        if json_mode:
            import json

            print(json.dumps(RECOMMENDED_MODELS))
            return
        table = Table(title="Recommended Ollama models")
        table.add_column("Model", style="green")
        table.add_column("Size", style="yellow", justify="right")
        table.add_column("Skill", style="cyan")
        table.add_column("RAM", style="magenta")
        table.add_column("Description", style="dim")
        for rec in RECOMMENDED_MODELS:
            table.add_row(
                rec["model_id"],
                f"{rec['size_gb']:.1f} GB",
                rec["skill"],
                rec["ram_needed"],
                rec["description"],
            )
        console.print(table)
        console.print("[dim]Download one with:[/dim] [bold]velune models pull <model-id>[/bold]")
        return

    from velune.core.event_loop import submit

    ok = submit(_models_pull_async(cli_context, model_id, json_mode))
    raise typer.Exit(code=0 if ok else 1)


async def _models_pull_async(
    cli_context: CLIContext | None, model_id: str, json_mode: bool
) -> bool:
    import io

    from velune.providers.ollama_manager import OllamaManager

    manager = OllamaManager()
    # In JSON mode the streaming progress bar would corrupt stdout, so render it
    # into a throwaway buffer and emit only the structured result.
    prog_console = Console(file=io.StringIO()) if json_mode else console
    try:
        if not await manager.is_running():
            if json_mode:
                import json

                print(json.dumps({"success": False, "error": "Ollama is not running"}))
            else:
                console.print(
                    "[red]Ollama is not running.[/red]\n[dim]Start it with: ollama serve[/dim]"
                )
            return False

        ok = await manager.pull_model(model_id, prog_console)

        registry = cli_context.container.get("runtime.model_registry") if cli_context else None
        if ok and registry is not None:
            await registry.refresh()

        if json_mode:
            import json

            total = len(registry.list_all()) if registry is not None else None
            print(json.dumps({"success": ok, "model_id": model_id, "models": total}))
        elif ok and registry is not None:
            console.print(
                f"[dim]Registry refreshed: {len(registry.list_all())} model(s) available.[/dim]"
            )
        return ok
    finally:
        await manager.close()


@models_cmd.command("delete")
def models_delete(
    ctx: typer.Context,
    model_id: str = typer.Argument(..., help="Installed Ollama model to delete"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt"),
) -> None:
    """Delete an installed Ollama model and drop it from the catalog.

    The non-interactive twin of the REPL's ``/delete``. Deletion is irreversible
    (the blobs are removed from disk); re-download later with ``models pull``.
    """
    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    json_mode = bool(cli_context and cli_context.json_mode)

    if not yes and not json_mode:
        confirmed = typer.confirm(
            f"Delete '{model_id}' from Ollama? This cannot be undone.", default=False
        )
        if not confirmed:
            console.print("[dim]Aborted.[/dim]")
            raise typer.Exit(code=0)

    from velune.core.event_loop import submit

    ok = submit(_models_delete_async(cli_context, model_id, json_mode))
    raise typer.Exit(code=0 if ok else 1)


async def _models_delete_async(
    cli_context: CLIContext | None, model_id: str, json_mode: bool
) -> bool:
    from velune.providers.ollama_manager import OllamaManager

    manager = OllamaManager()
    try:
        ok = await manager.delete_model(model_id)
    finally:
        await manager.close()

    if ok and cli_context is not None:
        registry = cli_context.container.get("runtime.model_registry")
        if registry is not None:
            registry.remove(model_id, "ollama")  # only what was deleted, not its namesakes
        # Clear the default-model preference if it pointed at the deleted model.
        from velune.cli.model_prefs import clear_active_model, load_active_model

        pref = load_active_model()
        if pref and (pref.provider_id, pref.model_id) == ("ollama", model_id):
            clear_active_model()

    if json_mode:
        import json

        print(json.dumps({"success": ok, "model_id": model_id}))
    elif ok:
        console.print(f"[green]Deleted:[/green] {model_id}")
    else:
        console.print(
            f"[red]Failed to delete '{model_id}'.[/red] "
            "[dim]Is Ollama running and is the model installed?[/dim]"
        )
    return ok


@models_cmd.command("benchmark")
def models_benchmark(
    ctx: typer.Context,
    model_id: str = typer.Argument(
        None, help="Specific model ID to benchmark. If omitted, benchmarks all registered models."
    ),
) -> None:
    """Run capability probes on a specific model or all registered models."""
    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    if not cli_context:
        if ctx.obj and getattr(ctx.obj, "json_mode", False):
            import json

            print(json.dumps({"error": "CLI context is unavailable"}))
        else:
            console.print("[red]CLI context is unavailable.[/red]")
        raise typer.Exit(code=1)

    registry = cli_context.container.get("runtime.model_registry")
    provider_registry = cli_context.container.get("runtime.provider_registry")

    if registry is None or provider_registry is None:
        if cli_context.json_mode:
            import json

            print(json.dumps({"error": "Model registry or provider registry is unavailable"}))
        else:
            console.print("[red]Model registry or provider registry is unavailable.[/red]")
        raise typer.Exit(code=1)

    # Get the models to benchmark
    models_to_probe = []
    if model_id:
        models_to_probe.append(
            _find_or_exit(
                registry,
                model_id,
                json_mode=cli_context.json_mode,
                hint="Run 'velune models scan' to discover it first.",
            )
        )
    else:
        models_to_probe = registry.list_all()

    if not models_to_probe:
        if cli_context.json_mode:
            import json

            print(json.dumps([]))
        else:
            console.print("[yellow]No models registered for benchmarking.[/yellow]")
        return

    from velune.core.event_loop import submit

    submit(_models_benchmark_async(cli_context, registry, provider_registry, models_to_probe))


async def _models_benchmark_async(
    cli_context: CLIContext,
    registry: Any,
    provider_registry: Any,
    models_to_probe: list[Any],
) -> None:
    import json
    from pathlib import Path

    from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn

    from velune.models.probes import ModelProber
    from velune.models.profile_cache import ModelProfileCache
    from velune.providers.registry import provider_for

    profile_cache = ModelProfileCache(Path(".velune") / "model_profiles.json")

    benchmark_results = []

    if not cli_context.json_mode:
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        ) as progress:
            task_id = progress.add_task("[cyan]Benchmarking models...", total=len(models_to_probe))

            for model in models_to_probe:
                provider = provider_for(provider_registry, model)
                if not provider:
                    console.print(
                        f"[yellow]⊘[/yellow] {model.model_id}: Provider '{model.provider_id}' unavailable"
                    )
                    progress.advance(task_id)
                    continue

                progress.update(task_id, description=f"[cyan]Testing {model.model_id}...")

                prober = ModelProber(provider, model.model_id)
                results = await prober.run_all_probes()

                # Save to cache and registry
                profile_cache.set(model.model_id, model.provider_id, results)
                registry._apply_probe_results(model, results)

                coding = results["coding"]
                reasoning = results["reasoning"]
                instruction = results["instruction"]

                # Calculate speed score as average of latencies (lower is better)
                latencies = [
                    lat
                    for lat in [coding.latency_ms, reasoning.latency_ms, instruction.latency_ms]
                    if lat > 0
                ]
                avg_latency = sum(latencies) / len(latencies) if latencies else 0
                speed_score = max(0.0, 1.0 - (avg_latency / 3000.0))  # 3000ms = ~0 score

                benchmark_results.append(
                    {
                        "model": model,
                        "coding": coding,
                        "reasoning": reasoning,
                        "instruction": instruction,
                        "speed_score": speed_score,
                        "avg_latency_ms": avg_latency,
                    }
                )

                progress.advance(task_id)

        # Display results table
        _display_benchmark_results(cli_context, benchmark_results)

        _show_best_models(cli_context, registry, benchmark_results)

    else:
        # JSON mode: just collect and output raw results
        json_results = []

        for model in models_to_probe:
            provider = provider_for(provider_registry, model)
            if not provider:
                continue

            prober = ModelProber(provider, model.model_id)
            results = await prober.run_all_probes()

            profile_cache.set(model.model_id, model.provider_id, results)
            registry._apply_probe_results(model, results)

            coding = results["coding"]
            reasoning = results["reasoning"]
            instruction = results["instruction"]

            json_results.append(
                {
                    "model_id": model.model_id,
                    "provider_id": model.provider_id,
                    "results": {
                        "coding": {
                            "score": coding.score,
                            "latency_ms": coding.latency_ms,
                            "passed": coding.passed,
                        },
                        "reasoning": {
                            "score": reasoning.score,
                            "latency_ms": reasoning.latency_ms,
                            "passed": reasoning.passed,
                        },
                        "instruction": {
                            "score": instruction.score,
                            "latency_ms": instruction.latency_ms,
                            "passed": instruction.passed,
                        },
                    },
                }
            )

        print(json.dumps(json_results))


def _display_benchmark_results(cli_context: Any, benchmark_results: list[dict]) -> None:
    """Display benchmark results in a Rich table."""

    table = Table(title="Benchmark Results")
    table.add_column("Model", style="cyan", width=30)
    table.add_column("Provider", style="magenta", width=15)
    table.add_column("Coding", style="green", width=14)
    table.add_column("Reasoning", style="blue", width=14)
    table.add_column("Instruction", style="yellow", width=14)
    table.add_column("Speed", style="white", width=14)

    for result in benchmark_results:
        model = result["model"]
        coding = result["coding"]
        reasoning = result["reasoning"]
        instruction = result["instruction"]
        speed_score = result["speed_score"]

        def format_score(probe_result) -> str:
            if probe_result.latency_ms < 0:
                return "[red]Failed[/red]"
            color = "green" if probe_result.passed else "yellow"
            level_name = _score_to_level_name(probe_result.score)
            return f"[{color}]{probe_result.score:.2f}[/{color}]\n{level_name}"

        def format_speed(score_val: float) -> str:
            color = "green" if score_val > 0.7 else "yellow" if score_val > 0.4 else "red"
            level_name = _score_to_level_name(score_val)
            return f"[{color}]{score_val:.2f}[/{color}]\n{level_name}"

        table.add_row(
            model.model_id,
            model.provider_id,
            format_score(coding),
            format_score(reasoning),
            format_score(instruction),
            format_speed(speed_score),
        )

    console.print(table)
    console.print()


def _score_to_level_name(score: float) -> str:
    """Convert numerical score to capability level name."""
    if score >= 0.85:
        return "EXPERT"
    elif score >= 0.70:
        return "ADVANCED"
    elif score >= 0.50:
        return "INTERMEDIATE"
    elif score >= 0.25:
        return "BASIC"
    else:
        return "NONE"


def _show_best_models(cli_context: Any, registry: Any, benchmark_results: list[dict]) -> None:
    """Show which model scored best at what."""
    if not benchmark_results:
        return

    # Find best models for each capability
    best_coding = max(benchmark_results, key=lambda r: r["coding"].score)
    best_reasoning = max(benchmark_results, key=lambda r: r["reasoning"].score)
    best_speed = max(benchmark_results, key=lambda r: r["speed_score"])

    console.print("[bold]Best at:[/bold]\n")
    console.print(
        f"  [cyan]Coding:[/cyan] {best_coding['model'].model_id} "
        f"({best_coding['coding'].score:.2f} - {_score_to_level_name(best_coding['coding'].score)})"
    )
    console.print(
        f"  [blue]Reasoning:[/blue] {best_reasoning['model'].model_id} "
        f"({best_reasoning['reasoning'].score:.2f} - {_score_to_level_name(best_reasoning['reasoning'].score)})"
    )
    console.print(
        f"  [green]Fast Model:[/green] {best_speed['model'].model_id} "
        f"({best_speed['speed_score']:.2f} - {_score_to_level_name(best_speed['speed_score'])})\n"
    )


@models_cmd.command("show")
def models_show(
    ctx: typer.Context,
    model_id: str = typer.Argument(..., help="Model ID to inspect"),
) -> None:
    """Show detailed information for a single model."""
    cli_context = ctx.obj if isinstance(ctx.obj, CLIContext) else None
    registry = cli_context.container.get("runtime.model_registry") if cli_context else None

    if registry is None:
        console.print("[red]Model registry is unavailable.[/red]")
        raise typer.Exit(code=1)

    descriptor = _find_or_exit(
        registry,
        model_id,
        json_mode=bool(cli_context and cli_context.json_mode),
        hint="Run 'velune models scan' first.",
    )

    from rich.panel import Panel

    from velune.core.types.model import CapabilityLevel

    lines = [
        f"[bold]Model ID:[/bold]      {descriptor.model_id}",
        f"[bold]Display Name:[/bold]  {descriptor.display_name}",
        f"[bold]Provider:[/bold]      {descriptor.provider_id}",
        f"[bold]Health:[/bold]        {_health_badge(getattr(descriptor, 'health', 'unknown'))}",
        f"[bold]Location:[/bold]      {getattr(descriptor, 'location', None) or '—'}",
        f"[bold]Context:[/bold]       {descriptor.context_length:,} tokens",
        f"[bold]Speed Tier:[/bold]    {descriptor.speed_tier}",
        f"[bold]Local:[/bold]         {'yes' if descriptor.is_local else 'no'}",
    ]
    lat = getattr(descriptor, "last_latency_ms", None)
    if lat is not None:
        lines.append(f"[bold]Last Latency:[/bold]  {lat:.0f}ms")
    if getattr(descriptor, "vram_required_gb", None):
        lines.append(f"[bold]VRAM Required:[/bold] {descriptor.vram_required_gb:.1f} GB")
    if descriptor.tags:
        lines.append(f"[bold]Tags:[/bold]          {', '.join(descriptor.tags)}")

    console.print(
        Panel(
            "\n".join(lines),
            title=f"[bold cyan]{descriptor.model_id}[/bold cyan]",
            expand=False,
        )
    )

    # Capability breakdown panel
    cap = descriptor.capabilities
    cap_lines = []
    for field_name in cap.model_fields:
        level = getattr(cap, field_name, CapabilityLevel.NONE)
        if level and level > CapabilityLevel.NONE:
            cap_lines.append(
                f"  [cyan]{field_name.replace('_', ' ').title():<22}[/cyan] {level.name}"
            )

    if cap_lines:
        console.print(
            Panel(
                "\n".join(cap_lines),
                title="Capabilities",
                expand=False,
            )
        )
    else:
        console.print("[dim]No capability data. Run 'velune models benchmark' to measure it.[/dim]")
