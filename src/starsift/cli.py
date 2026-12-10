"""Rich CLI for Starsift — Autonomous TESS Star & Exoplanet Hunter on Archil."""

from __future__ import annotations

import json
import os
from pathlib import Path

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from starsift.agent import StarsiftAgent
from starsift.dashboard import create_dashboard_app
from starsift.models import HuntEvent, HuntReport, StellarDisposition
from starsift.sandbox import (
    ArchilObservatoryBackend,
    LocalObservatoryBackend,
    ObservatoryBackend,
)
from starsift.tess import CURATED_TESS_TARGETS, discover_unlisted_tess_targets

app = typer.Typer(
    name="starsift",
    help="Autonomous NASA TESS star & exoplanet hunting agent built on Archil sandboxes & disks.",
    no_args_is_help=True,
)
console = Console()


def _make_backend(
    *,
    local: bool,
    disk_name: str,
    region: str,
    local_dir: Path,
) -> ObservatoryBackend:
    if local:
        return LocalObservatoryBackend(root_dir=local_dir, disk_name=disk_name)
    if not os.environ.get("ARCHIL_API_KEY"):
        console.print(
            "[yellow]ARCHIL_API_KEY not set — falling back to local mode. "
            "Set ARCHIL_API_KEY to run on Archil Firecracker sandboxes.[/yellow]"
        )
        return LocalObservatoryBackend(root_dir=local_dir, disk_name=disk_name)
    return ArchilObservatoryBackend(region=region, disk_name=disk_name)


def _print_event(ev: HuntEvent) -> None:
    colors = {
        "init": "cyan",
        "stage": "blue",
        "ingest": "magenta",
        "provision": "yellow",
        "security": "green",
        "checkpoint": "yellow",
        "fork": "bright_cyan",
        "hunt": "bright_blue",
        "analyzed": "bright_green",
        "deep-dive": "bright_yellow",
        "verify": "bold green",
        "crossmatch": "bright_magenta",
        "serverless": "cyan",
        "hibernate": "dim",
        "complete": "bold green",
    }
    color = colors.get(ev.phase, "white")
    console.print(f"  [{color}][{ev.phase.upper():^10}][/{color}] {ev.message}")


def _render_results_table(report: HuntReport) -> None:
    table = Table(
        title=f"Starsift Discoveries — Session {report.session_id} ({report.backend.upper()})",
        show_lines=True,
    )
    table.add_column("Star", style="bold white")
    table.add_column("TIC ID", style="cyan")
    table.add_column("Disposition", style="bold")
    table.add_column("Period (d)", justify="right")
    table.add_column("Depth (ppm)", justify="right")
    table.add_column("Est. Rp (R⊕)", justify="right")
    table.add_column("SDE", justify="right", style="bold yellow")
    table.add_column("Vetting", justify="center")

    for r in report.results:
        t = r.transit
        v = r.vetting
        disp_color = (
            "green"
            if r.disposition
            in (StellarDisposition.EXOPLANET_CANDIDATE, StellarDisposition.CONFIRMED_EXOPLANET_MATCH)
            else "red"
            if r.disposition == StellarDisposition.ECLIPSING_BINARY
            else "yellow"
            if r.disposition == StellarDisposition.FLARE_STAR
            else "dim"
        )
        table.add_row(
            r.target.name,
            str(r.target.tic_id),
            f"[{disp_color}]{r.disposition.value}[/{disp_color}]",
            f"{t.period_days:.4f}" if t else "—",
            f"{t.depth_ppm:.0f}" if t else "—",
            f"{t.planet_radius_rearth:.2f}" if t else "—",
            f"{t.sde:.2f}" if t else "—",
            "[green]PASS[/green]" if (v and v.passed_vetting) else ("[yellow]FLAG[/yellow]" if v else "—"),
        )

    console.print()
    console.print(table)
    if report.base_setup_seconds is not None and report.avg_fork_ms is not None:
        speedup = f" ({report.fork_speedup_x:.1f}× faster than cold boot)" if report.fork_speedup_x else ""
        console.print(
            f"[bold cyan]Archil Fork Telemetry:[/bold cyan] "
            f"Base setup [yellow]{report.base_setup_seconds:.1f}s[/yellow] | "
            f"Avg copy-on-write fork [green]{report.avg_fork_ms:.0f} ms[/green]{speedup}"
        )
    console.print()
    for r in report.results:
        if r.agent_summary:
            console.print(f"[bold cyan]{r.target.name}[/bold cyan]: {r.agent_summary}")


@app.command()
def hunt(
    tic: list[int] | None = typer.Option(
        None, "--tic", help="Specific TESS TIC ID(s) to analyze (repeatable)."
    ),
    limit: int = typer.Option(4, "--limit", min=1, max=20, help="Number of curated targets if --tic omitted."),
    forks: int = typer.Option(3, "--forks", min=1, max=8, help="Max parallel forked Archil sandboxes."),
    disk: str = typer.Option("starsift-observatory", "--disk", help="Archil persistent disk name."),
    region: str = typer.Option(
        os.environ.get("ARCHIL_REGION", "aws-us-east-1"), "--region", help="Archil region."
    ),
    llm: str | None = typer.Option(
        None, "--llm", help="LLM provider: anthropic | openai | gemini | openrouter | autopilot."
    ),
    local: bool = typer.Option(False, "--local", help="Run locally without Archil API credentials."),
    synthetic: bool = typer.Option(
        False, "--synthetic", help="Use deterministic synthetic TESS light curves instead of live MAST."
    ),
    local_dir: Path = typer.Option(
        Path(".starsift_local_disk"), "--local-dir", help="Local disk directory when using --local."
    ),
) -> None:
    """Launch an autonomous TESS star & exoplanet hunt on Archil."""
    console.print(
        Panel.fit(
            "[bold cyan]STARSIFT[/bold cyan] — Autonomous TESS Star & Exoplanet Hunter\n"
            "[dim]Powered by Archil Persistent Disks, Firecracker Sandbox Forking & Egress Firewalls[/dim]",
            border_style="cyan",
        )
    )
    backend = _make_backend(local=local, disk_name=disk, region=region, local_dir=local_dir)
    try:
        agent = StarsiftAgent(
            backend,
            llm_provider=llm,
            max_parallel_forks=forks,
            use_synthetic=synthetic,
            on_event=_print_event,
        )
        report = agent.hunt(tic_ids=tic, limit=limit)
        _render_results_table(report)
        console.print(
            f"\n[bold green]Saved research notebook, SQLite catalog, and plots to disk "
            f"`{report.disk_id}`.[/bold green] Run [cyan]starsift dashboard"
            f"{' --local' if report.backend == 'local' else ''}[/cyan] to explore."
        )
    finally:
        backend.close()


@app.command()
def status(
    disk: str = typer.Option("starsift-observatory", "--disk", help="Archil persistent disk name."),
    region: str = typer.Option(
        os.environ.get("ARCHIL_REGION", "aws-us-east-1"), "--region", help="Archil region."
    ),
    local: bool = typer.Option(False, "--local", help="Read from local disk."),
    local_dir: Path = typer.Option(Path(".starsift_local_disk"), "--local-dir"),
) -> None:
    """Show the latest hunt results and Archil disk contents."""
    backend = _make_backend(local=local, disk_name=disk, region=region, local_dir=local_dir)
    try:
        backend.ensure_disk(disk)
        if not backend.exists("latest_hunt.json"):
            console.print("[yellow]No hunt report found on disk yet. Run `starsift hunt`.[/yellow]")
            raise typer.Exit(code=0)
        report = HuntReport.model_validate(
            json.loads(backend.get_bytes("latest_hunt.json").decode("utf-8"))
        )
        _render_results_table(report)
        keys = backend.list_keys()
        console.print(f"\n[dim]Disk `{backend.disk_id}` contains {len(keys)} persisted files.[/dim]")
    finally:
        backend.close()


@app.command()
def search(
    pattern: str = typer.Argument(..., help="Regex/text pattern to grep across dossiers on Archil disk."),
    disk: str = typer.Option("starsift-observatory", "--disk"),
    region: str = typer.Option(os.environ.get("ARCHIL_REGION", "aws-us-east-1"), "--region"),
    local: bool = typer.Option(False, "--local"),
    local_dir: Path = typer.Option(Path(".starsift_local_disk"), "--local-dir"),
) -> None:
    """Search all star dossiers on the Archil disk using parallel `disk.grep`."""
    backend = _make_backend(local=local, disk_name=disk, region=region, local_dir=local_dir)
    try:
        backend.ensure_disk(disk)
        matches = backend.grep_disk("results", pattern)
        if not matches:
            console.print(f"[yellow]No matches for '{pattern}' on disk {backend.disk_id}.[/yellow]")
            return
        for m in matches[:40]:
            console.print(f"[cyan]{m['path']}:{m['line_number']}[/cyan] {m['line']}")
        console.print(f"\n[dim]{len(matches)} match(es) returned via {backend.backend_name} grep.[/dim]")
    finally:
        backend.close()


@app.command()
def dashboard(
    port: int = typer.Option(8080, "--port", help="HTTP port for Mission Control."),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host."),
    disk: str = typer.Option("starsift-observatory", "--disk"),
    region: str = typer.Option(os.environ.get("ARCHIL_REGION", "aws-us-east-1"), "--region"),
    local: bool = typer.Option(False, "--local"),
    local_dir: Path = typer.Option(Path(".starsift_local_disk"), "--local-dir"),
) -> None:
    """Launch the Starsift Mission Control web dashboard."""
    backend = _make_backend(local=local, disk_name=disk, region=region, local_dir=local_dir)
    backend.ensure_disk(disk)
    console.print(
        f"[bold cyan]Starting Starsift Mission Control[/bold cyan] at "
        f"[link=http://{host}:{port}]http://{host}:{port}[/link] "
        f"(reading from {backend.backend_name} disk `{backend.disk_id}`)"
    )
    web_app = create_dashboard_app(backend)
    uvicorn.run(web_app, host=host, port=port, log_level="warning")


@app.command()
def sweep(
    sector: int = typer.Option(103, "--sector", min=1, help="TESS sector number to sweep (e.g. 103)."),
    count: int = typer.Option(16, "--count", min=1, max=60, help="Number of unlisted TESS stars to scan."),
    offset: int = typer.Option(0, "--offset", min=0, help="Offset into the sector target list."),
    forks: int = typer.Option(4, "--forks", min=1, max=8, help="Max parallel forked Archil sandboxes."),
    sectors: int = typer.Option(2, "--sectors", min=1, max=5, help="Max TESS sectors to stitch per star."),
    disk: str = typer.Option("starsift-observatory", "--disk", help="Archil persistent disk name."),
    region: str = typer.Option(
        os.environ.get("ARCHIL_REGION", "aws-us-east-1"), "--region", help="Archil region."
    ),
    llm: str | None = typer.Option(None, "--llm", help="LLM provider or autopilot."),
    local: bool = typer.Option(False, "--local", help="Run locally without Archil."),
    local_dir: Path = typer.Option(Path(".starsift_local_disk"), "--local-dir"),
) -> None:
    """Sweep a TESS sector for UNLISTED stars (excluding known TOIs) and hunt for new signals."""
    console.print(
        Panel.fit(
            f"[bold cyan]STARSIFT SECTOR {sector} SWEEP[/bold cyan] — Hunting {count} Unlisted TESS Stars\n"
            f"[dim]Offset={offset} | Stitching up to {sectors} TESS sectors/star | Cross-matching SIMBAD + TOI[/dim]",
            border_style="cyan",
        )
    )
    console.print(f"[cyan]Fetching official STScI TESS Sector {sector} manifest & filtering out known TOIs...[/cyan]")
    targets = discover_unlisted_tess_targets(sector=sector, count=count, offset=offset)
    if not targets:
        console.print(f"[yellow]No unlisted TESS SPOC stars found in Sector {sector} at offset {offset}.[/yellow]")
        raise typer.Exit(code=1)
    console.print(f"[green]Selected {len(targets)} unlisted TESS Sector {sector} stars not in the NASA TOI catalog.[/green]")

    backend = _make_backend(local=local, disk_name=disk, region=region, local_dir=local_dir)
    try:
        agent = StarsiftAgent(
            backend,
            llm_provider=llm,
            max_parallel_forks=forks,
            max_sectors=sectors,
            use_synthetic=False,
            allow_synthetic_fallback=False,
            on_event=_print_event,
        )
        report = agent.hunt(targets_override=targets)
        _render_results_table(report)
    finally:
        backend.close()


@app.command()
def targets() -> None:
    """List the curated real NASA TESS star targets included with Starsift."""
    table = Table(title="Curated Real NASA TESS Targets")
    table.add_column("Name", style="bold white")
    table.add_column("TIC ID", style="cyan")
    table.add_column("Tmag", justify="right")
    table.add_column("R* (Rsun)", justify="right")
    table.add_column("Sector", justify="right")
    table.add_column("Astrophysics Note")
    for t in CURATED_TESS_TARGETS:
        table.add_row(
            t.name,
            str(t.tic_id),
            f"{t.tmag:.2f}" if t.tmag else "—",
            f"{t.stellar_radius_rsun:.2f}",
            str(t.sector or "—"),
            t.known_note,
        )
    console.print(table)


if __name__ == "__main__":
    app()
