import json
import time
from pathlib import Path

from rich.console import Console
from rich.table import Table

from .backends.historical import run_historical, run_historical_batch, BACKTESTER_ROOT
from .backends.montecarlo import run_montecarlo
from .results import new_run_dir, save_run_meta
from .visualizer import open_for_log, open_for_dashboard

console = Console()

REGISTRY_FILE = BACKTESTER_ROOT / "btw_registry.json"


# ── Public runners ────────────────────────────────────────────────

def run_batch_historical(
    trader_paths: list[str],
    rounds: list[str],
    vis: bool = True,
    merge_pnl: bool = True,
    match_trades: str = "all",
):
    """Run one or more traders against historical data for the given rounds."""
    mode = "historical"
    run_dir = new_run_dir(trader_paths[0], mode)

    save_run_meta(run_dir, {
        "mode": mode,
        "traders": trader_paths,
        "rounds": rounds,
        "merge_pnl": merge_pnl,
        "match_trades": match_trades,
    })

    console.print(f"\n[bold cyan]Running {len(trader_paths)} trader(s) — historical mode[/bold cyan]")
    console.print(f"Rounds: {', '.join(rounds)}")
    console.print(f"Output: {run_dir}\n")

    results = run_historical_batch(
        trader_paths, rounds, run_dir,
        merge_pnl=merge_pnl,
        match_trades=match_trades,
    )

    _print_results_table(results)

    if vis:
        for name, (success, log_path) in results.items():
            if success and log_path.exists():
                console.print(f"\n[bold green]Opening visualizer for {name}...[/bold green]")
                open_for_log(log_path)
                break


def run_config_batch(
    config_path_str: str,
    vis: bool = True,
    merge_pnl: bool = True,
    match_trades: str = "all",
):
    """Run a btw-style JSON config: every algo × every dataset, then show comparison table."""
    config_path = Path(config_path_str)
    if not config_path.exists():
        console.print(f"[red]Config file not found: {config_path}[/red]")
        return

    config = json.loads(config_path.read_text())
    registry = json.loads(REGISTRY_FILE.read_text()) if REGISTRY_FILE.exists() else {}

    algorithms = config.get("algorithms", [])
    datasets   = config.get("datasets", [])
    day_filter = config.get("day", None)
    suite_name = config.get("name", config_path.stem)

    if not algorithms:
        console.print("[red]Config has no algorithms defined.[/red]")
        return
    if not datasets:
        console.print("[red]Config has no datasets defined.[/red]")
        return

    # Resolve dataset aliases → round-day args
    resolved = []
    for ds in datasets:
        if ds not in registry:
            console.print(f"[red]Alias '{ds}' not in registry. Register it with:[/red]")
            console.print(f"  python vendor/imc-prosperity-4-backtester-batch/btw.py register {ds} <round>")
            return
        round_num = registry[ds]["round"]
        round_arg = f"{round_num}-{day_filter}" if day_filter is not None else str(round_num)
        resolved.append({"alias": ds, "round_arg": round_arg, "desc": registry[ds].get("description", "")})

    algo_aliases = [a.get("alias", Path(a["path"]).stem) for a in algorithms]
    ds_aliases   = [r["alias"] for r in resolved]

    run_dir = new_run_dir(suite_name, "config")

    console.print(f"\n[bold cyan]{suite_name}[/bold cyan]")
    console.print(f"Algos:    {', '.join(algo_aliases)}")
    console.print(f"Datasets: {', '.join(ds_aliases)}")
    console.print(f"Day:      {day_filter if day_filter is not None else 'all'}")
    console.print(f"Output:   {run_dir}\n")

    # results[algo_alias][ds_alias] = {"success": bool, "total": float|None, "log": Path}
    results: dict[str, dict] = {}

    for algo in algorithms:
        algo_path  = algo["path"]
        algo_alias = algo.get("alias", Path(algo_path).stem)
        results[algo_alias] = {}

        for ds_info in resolved:
            ds_alias  = ds_info["alias"]
            round_arg = ds_info["round_arg"]
            log_path  = run_dir / f"{algo_alias}__{ds_alias}.log"

            console.print(f"  [cyan]{algo_alias}[/cyan] × [yellow]{ds_alias}[/yellow]", end=" ")

            success, output = run_historical(
                algo_path, [round_arg], log_path,
                merge_pnl=merge_pnl, match_trades=match_trades,
            )
            total = _parse_total(output)
            (run_dir / f"{algo_alias}__{ds_alias}.stdout.txt").write_text(output)

            results[algo_alias][ds_alias] = {"success": success, "total": total, "log": log_path}

            if total is not None:
                console.print(f"→ [green]{total:,.0f}[/green]")
            else:
                console.print("→ [red]FAIL[/red]")

    save_run_meta(run_dir, {
        "mode": "config",
        "suite": suite_name,
        "config": str(config_path),
        "algorithms": algorithms,
        "datasets": datasets,
        "day_filter": day_filter,
    })

    _print_comparison_table(suite_name, results, algo_aliases, ds_aliases)

    if vis:
        for algo_alias in algo_aliases:
            for ds_alias in ds_aliases:
                r = results[algo_alias][ds_alias]
                if r["success"] and r["log"].exists():
                    console.print(f"\n[bold green]Visualizer: {algo_alias} × {ds_alias}[/bold green]")
                    open_for_log(r["log"])
                    time.sleep(0.5)


def run_single_montecarlo(
    trader_path: str,
    preset: str = "quick",
    vis: bool = True,
):
    """Run a single trader through the Monte Carlo / Rust engine."""
    mode = f"montecarlo_{preset}"
    run_dir = new_run_dir(trader_path, mode)
    dashboard_path = run_dir / "dashboard.json"

    save_run_meta(run_dir, {"mode": mode, "trader": trader_path, "preset": preset})

    console.print(f"\n[bold cyan]Running Monte Carlo — preset: {preset}[/bold cyan]")
    console.print(f"Trader: {trader_path}")
    console.print(f"Output: {run_dir}\n")

    success, output = run_montecarlo(trader_path, dashboard_path, preset=preset)
    (run_dir / "montecarlo.stdout.txt").write_text(output)

    if success:
        console.print("[bold green]Monte Carlo run complete.[/bold green]")
        if vis:
            open_for_dashboard(dashboard_path)
    else:
        console.print("[bold red]Monte Carlo run failed. Check montecarlo.stdout.txt[/bold red]")
        console.print(output[-2000:])


# ── Output parsers ────────────────────────────────────────────────

def _parse_total(output: str) -> float | None:
    """Return the grand total profit from backtester stdout (last 'Total profit:' line)."""
    result = None
    for line in output.splitlines():
        if "Total profit:" in line:
            try:
                result = float(line.split("Total profit:")[-1].strip().replace(",", ""))
            except ValueError:
                pass
    return result


def _parse_days(output: str) -> dict:
    """Return per-day profits as {label: float}."""
    days = {}
    for line in output.splitlines():
        line = line.strip()
        if (
            ":" in line
            and "Total" not in line
            and "Backtesting" not in line
            and "running" not in line.lower()
            and "round" in line.lower()
            and "day" in line.lower()
        ):
            try:
                key, val = line.rsplit(":", 1)
                days[key.strip()] = float(val.strip().replace(",", ""))
            except ValueError:
                pass
    return days


# ── Tables ────────────────────────────────────────────────────────

def _print_results_table(results: dict[str, tuple[bool, Path]]):
    table = Table(title="Batch Results")
    table.add_column("Trader", style="cyan")
    table.add_column("Status", style="bold")
    table.add_column("Log File", style="dim")

    for name, (success, log_path) in results.items():
        status = "[green]PASS[/green]" if success else "[red]FAIL[/red]"
        table.add_row(name, status, str(log_path.name))

    console.print(table)


def _print_comparison_table(
    suite_name: str,
    results: dict,
    algo_aliases: list[str],
    ds_aliases: list[str],
):
    """Rich table: rows = datasets, columns = algo total PnL + delta vs baseline."""
    table = Table(title=f"[bold]{suite_name}[/bold] — Total Profit Comparison")
    table.add_column("Dataset", style="yellow")

    for alias in algo_aliases:
        table.add_column(alias, justify="right", style="cyan")

    # Delta columns vs first dataset (baseline)
    if len(ds_aliases) > 1:
        baseline = ds_aliases[0]
        for alias in algo_aliases:
            table.add_column(f"{alias} Δ vs {baseline}", justify="right", style="dim")

    for ds_alias in ds_aliases:
        row = [ds_alias]

        totals = []
        for algo_alias in algo_aliases:
            val = results.get(algo_alias, {}).get(ds_alias, {}).get("total")
            totals.append(val)
            row.append(f"{val:,.0f}" if val is not None else "[red]FAIL[/red]")

        if len(ds_aliases) > 1:
            baseline_totals = [
                results.get(a, {}).get(ds_aliases[0], {}).get("total")
                for a in algo_aliases
            ]
            for val, base in zip(totals, baseline_totals):
                if val is not None and base is not None:
                    delta = val - base
                    sign = "+" if delta >= 0 else ""
                    color = "green" if delta >= 0 else "red"
                    row.append(f"[{color}]{sign}{delta:,.0f}[/{color}]")
                else:
                    row.append("N/A")

        table.add_row(*row)

    console.print(table)
