import json
import os
from datetime import datetime
from pathlib import Path

RESULTS_DIR = Path(__file__).parent.parent / "results"


def new_run_dir(trader_name: str, mode: str) -> Path:
    """Create and return a timestamped directory for this run."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = Path(trader_name).stem
    run_dir = RESULTS_DIR / f"{timestamp}_{safe_name}_{mode}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def save_run_meta(run_dir: Path, meta: dict):
    """Save run metadata (trader path, rounds, mode, params) as JSON."""
    with open(run_dir / "meta.json", "w") as f:
        json.dump(meta, f, indent=2)


def parse_total_profit(output: str) -> float | None:
    """Return the grand total profit from backtester stdout (last 'Total profit:' line)."""
    result = None
    for line in output.splitlines():
        if "Total profit:" in line:
            try:
                result = float(line.split("Total profit:")[-1].strip().replace(",", ""))
            except ValueError:
                pass
    return result


def list_recent_runs(n: int = 10) -> list[Path]:
    """Return the N most recent run directories, newest first."""
    if not RESULTS_DIR.exists():
        return []
    runs = sorted(RESULTS_DIR.iterdir(), reverse=True)
    return [r for r in runs if r.is_dir()][:n]
