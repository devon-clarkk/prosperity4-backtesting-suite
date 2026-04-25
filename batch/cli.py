import json
from pathlib import Path

import click
from rich.console import Console

from .results import list_recent_runs, RESULTS_DIR
from .runner import run_batch_historical, run_config_batch, run_single_montecarlo
from .visualizer import open_for_log, open_for_dashboard

console = Console()


@click.group()
def cli():
    """IMC Prosperity 4 Batch Runner"""
    pass


@cli.command("run")
@click.argument("traders", nargs=-1, required=True)
@click.option("--rounds", "-r", multiple=True, default=["0"],
              help="Round(s) to test: -r 1 -r 2, or -r 1-0 for round 1 day 0")
@click.option("--mode", "-m",
              type=click.Choice(["historical", "montecarlo"]),
              default="historical",
              help="Backtester mode")
@click.option("--preset", "-p",
              type=click.Choice(["quick", "default", "heavy"]),
              default="quick",
              help="Monte Carlo preset (montecarlo mode only)")
@click.option("--no-vis", is_flag=True, default=False,
              help="Skip opening the visualizer after run")
@click.option("--no-merge-pnl", is_flag=True, default=False,
              help="Do not merge PnL across days")
@click.option("--match-trades",
              type=click.Choice(["all", "worse", "none"]),
              default="all")
def run_cmd(traders, rounds, mode, preset, no_vis, no_merge_pnl, match_trades):
    """Run traders through the backtester, or pass a JSON config for multi-algo comparison.

    Examples:\n
      batch run my_config.json\n
      batch run traders/my_algo.py -r 1 -r 2\n
      batch run traders/algo_a.py traders/algo_b.py -r 1\n
      batch run traders/my_algo.py --mode montecarlo --preset heavy\n
    """
    vis = not no_vis

    # JSON config mode: single .json argument → algo×dataset comparison run
    if len(traders) == 1 and traders[0].lower().endswith(".json"):
        run_config_batch(
            traders[0],
            vis=vis,
            merge_pnl=not no_merge_pnl,
            match_trades=match_trades,
        )
        return

    if mode == "historical":
        run_batch_historical(
            list(traders),
            list(rounds),
            vis=vis,
            merge_pnl=not no_merge_pnl,
            match_trades=match_trades,
        )
    elif mode == "montecarlo":
        if len(traders) > 1:
            console.print("[yellow]Monte Carlo mode runs one trader at a time. Using first trader.[/yellow]")
        run_single_montecarlo(traders[0], preset=preset, vis=vis)


@cli.command("list")
@click.option("--n", default=10, help="Number of recent runs to show")
def list_cmd(n):
    """List recent runs."""
    runs = list_recent_runs(n)
    if not runs:
        console.print("No runs found.")
        return
    for run in runs:
        meta_file = run / "meta.json"
        mode = "?"
        if meta_file.exists():
            try:
                mode = json.loads(meta_file.read_text()).get("mode", "?")
            except Exception:
                pass
        console.print(f"  [dim]{mode:12}[/dim]  {run.name}")


@cli.command("view")
@click.argument("run_name", required=False)
def view_cmd(run_name):
    """Open the visualizer for a previous run. Defaults to the most recent."""
    if run_name:
        run_dir = RESULTS_DIR / run_name
    else:
        runs = list_recent_runs(1)
        if not runs:
            console.print("[red]No runs found.[/red]")
            return
        run_dir = runs[0]

    meta_file = run_dir / "meta.json"
    if not meta_file.exists():
        console.print(f"[red]No meta.json in {run_dir}[/red]")
        return

    meta = json.loads(meta_file.read_text())
    mode = meta.get("mode", "historical")

    if "montecarlo" in mode:
        dashboard = run_dir / "dashboard.json"
        if dashboard.exists():
            open_for_dashboard(dashboard)
        else:
            console.print("[red]No dashboard.json found.[/red]")
    elif mode == "config":
        # Open all log files from a config comparison run
        logs = sorted(run_dir.glob("*.log"))
        if not logs:
            console.print("[red]No .log files found.[/red]")
            return
        for log in logs:
            console.print(f"[bold green]Opening: {log.name}[/bold green]")
            open_for_log(log)
            import time
            time.sleep(0.5)
    else:
        logs = list(run_dir.glob("*.log"))
        if logs:
            open_for_log(logs[0])
        else:
            console.print("[red]No .log files found.[/red]")


def main():
    cli()
