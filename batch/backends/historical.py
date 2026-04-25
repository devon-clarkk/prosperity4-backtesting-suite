import os
import subprocess
import sys
from pathlib import Path

# Vendored fork + batch wrapper (GitHub: devon-clarkk/imc-prosperity-4-backtester-batch)
BACKTESTER_ROOT = Path(__file__).parent.parent.parent / "vendor" / "imc-prosperity-4-backtester-batch"


def run_historical(
    trader_path: str,
    rounds: list[str],
    out_path: Path,
    merge_pnl: bool = True,
    match_trades: str = "all",
) -> tuple[bool, str]:
    """Run a historical backtest using the prosperity4bt CLI."""
    cmd = [
        sys.executable, "-m", "prosperity4bt",
        trader_path,
        *rounds,
        "--out", str(out_path),
        "--match-trades", match_trades,
        "--no-vis",  # suppress built-in visualizer; we handle it ourselves
    ]

    if not merge_pnl:
        cmd.append("--no-merge-pnl")

    # Add prosperity4bt to PYTHONPATH so algorithms can `import datamodel`
    env = os.environ.copy()
    pythonpath_extra = str(BACKTESTER_ROOT / "prosperity4bt")
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{pythonpath_extra}{os.pathsep}{existing_pp}" if existing_pp else pythonpath_extra

    result = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(BACKTESTER_ROOT))
    output = result.stdout + result.stderr
    return result.returncode == 0, output


def run_historical_batch(
    trader_paths: list[str],
    rounds: list[str],
    run_dir: Path,
    **kwargs,
) -> dict[str, tuple[bool, Path]]:
    """
    Run multiple traders in sequence, saving each to its own .log file.
    Returns {trader_name: (success, log_path)}.
    """
    results = {}
    for trader_path in trader_paths:
        name = Path(trader_path).stem
        out_path = run_dir / f"{name}.log"
        success, output = run_historical(trader_path, rounds, out_path, **kwargs)
        results[name] = (success, out_path)
        (run_dir / f"{name}.stdout.txt").write_text(output)
    return results
