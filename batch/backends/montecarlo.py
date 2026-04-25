import subprocess
import sys
from pathlib import Path

CHRISPYROBERTS_DIR = Path(__file__).parent.parent.parent / "vendor" / "chrispyroberts"

# Platform-aware venv Python path
if sys.platform == "win32":
    VENV_PYTHON = CHRISPYROBERTS_DIR / "backtester" / ".venv" / "Scripts" / "python.exe"
else:
    VENV_PYTHON = CHRISPYROBERTS_DIR / "backtester" / ".venv" / "bin" / "python"


def ensure_mc_venv():
    """Raise a helpful error if the chrispyroberts venv is not set up."""
    if not VENV_PYTHON.exists():
        raise RuntimeError(
            "Monte Carlo engine venv not found.\n"
            "Run the following to set it up:\n"
            f"  cd {CHRISPYROBERTS_DIR / 'backtester'}\n"
            "  uv venv && uv sync\n"
            "  uv pip install -e .\n"
        )


def run_montecarlo(
    trader_path: str,
    out_path: Path,
    preset: str = "quick",
) -> tuple[bool, str]:
    """
    Run a Monte Carlo simulation using the chrispyroberts prosperity4mcbt CLI.
    preset: "quick" | "default" | "heavy"
    """
    ensure_mc_venv()

    cmd = [
        str(VENV_PYTHON), "-m", "prosperity4mcbt",
        trader_path,
        "--out", str(out_path),
    ]
    if preset != "default":
        cmd.append(f"--{preset}")

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(CHRISPYROBERTS_DIR / "backtester"),
    )
    output = result.stdout + result.stderr
    return result.returncode == 0, output
