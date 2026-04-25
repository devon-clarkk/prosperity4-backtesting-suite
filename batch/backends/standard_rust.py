import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def _which(cmd: str) -> str | None:
    try:
        return shutil.which(cmd)
    except Exception:
        return None


def ensure_rust_backtester_root(root: Path) -> Path:
    root = Path(root).expanduser()
    if not root.exists():
        raise RuntimeError(f"Standard Rust backtester root not found: {root}")
    if not (root / "datasets").exists():
        raise RuntimeError(f"Standard Rust backtester root must contain a 'datasets/' folder: {root}")
    return root


def _dataset_path_for_alias(root: Path, alias: str) -> Path:
    # Map common aliases → datasets/<roundN> folders (GeyzsoN docs: round1..round8).
    a = (alias or "").strip().lower()
    if a.startswith("round"):
        return root / "datasets" / a
    if a.startswith("r") and a[1:].isdigit():
        return root / "datasets" / f"round{a[1:]}"
    if a in {"tutorial", "tut", "latest"}:
        return root / "datasets" / "tutorial"
    # Fall back: treat alias as a path relative to root.
    return root / a


def _latest_run_dir(runs_dir: Path) -> Path | None:
    if not runs_dir.exists():
        return None
    dirs = [p for p in runs_dir.iterdir() if p.is_dir()]
    if not dirs:
        return None
    return max(dirs, key=lambda p: p.stat().st_mtime)


def run_standard_rust(
    *,
    rust_root: Path,
    trader_path: str,
    dataset_alias: str,
    day: str | None,
    out_log_path: Path,
    carry: bool = False,
    persist: bool = False,
) -> tuple[bool, str]:
    """
    Run the GeyzsoN Standard Rust backtester.

    - Expects the user to have `rust_backtester` installed (or runnable via WSL).
    - Uses `--dataset` with a folder/alias under rust_root/datasets.
    - Copies the produced `submission.log` into out_log_path so our visualizer flow can load it.
    """
    rust_root = ensure_rust_backtester_root(Path(rust_root))
    trader_path = str(trader_path)
    dataset_path = _dataset_path_for_alias(rust_root, dataset_alias)
    if not dataset_path.exists():
        raise RuntimeError(f"Dataset not found for alias '{dataset_alias}': {dataset_path}")

    # We want artifacts to land next to our output so we can reliably copy `submission.log`.
    output_root = out_log_path.parent.resolve()
    runs_dir = output_root
    before = _latest_run_dir(runs_dir)

    base_cmd = [
        "rust_backtester",
        "--trader",
        trader_path,
        "--dataset",
        str(dataset_path),
        "--output-root",
        str(output_root),
    ]
    if persist:
        base_cmd.append("--persist")
    else:
        base_cmd += ["--artifact-mode", "submission"]
    if carry:
        base_cmd.append("--carry")
    if day and str(day).strip().lower() not in {"all", "none"}:
        base_cmd += ["--day", str(day)]

    def _to_wsl_path(p: Path) -> str:
        # Best-effort conversion: C:\foo\bar -> /mnt/c/foo/bar
        s = str(p.resolve())
        if len(s) >= 3 and s[1:3] == ":\\":
            drive = s[0].lower()
            rest = s[3:].replace("\\", "/")
            return f"/mnt/{drive}/{rest}"
        return s.replace("\\", "/")

    use_wsl = False
    wsl_distro = os.environ.get("PROSPERITY_WSL_DISTRO", "Ubuntu").strip() or "Ubuntu"
    if sys.platform == "win32":
        if _which("rust_backtester") is None:
            use_wsl = _which("wsl") is not None
        # If rust_backtester is on PATH, use it directly (native Windows install).

    if use_wsl:
        # Prefer installed rust_backtester inside WSL; fallback to cargo run in the repo.
        wsl_root = _to_wsl_path(rust_root)
        wsl_output_root = _to_wsl_path(output_root)
        wsl_trader = _to_wsl_path(Path(trader_path))
        wsl_dataset = _to_wsl_path(dataset_path)
        wsl_day_arg = f"--day {day}" if day and str(day).strip().lower() not in {"all", "none"} else ""
        wsl_carry = "--carry" if carry else ""
        wsl_persist = "--persist" if persist else ""
        wsl_artifacts = "" if persist else "--artifact-mode submission"

        # Run order:
        # 1) installed rust_backtester binary inside WSL
        # 2) cargo build/run from the checked-out repo inside WSL
        # 3) emit a clear error if neither exists
        #
        # Also ensure the Python env inside WSL has `jsonpickle`, since many Prosperity
        # datamodel implementations import it.
        script = (
            f"cd {wsl_root} || exit 2; "
            # Ensure jsonpickle is available (needed by some datamodels).
            # Prefer distro package to comply with PEP 668 environments.
            f"(python3 -c \"import jsonpickle\" >/dev/null 2>&1 || "
            f" (command -v apt-get >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1 && "
            f"  (sudo apt-get update && sudo apt-get install -y python3-jsonpickle))) || true; "
            f"if command -v rust_backtester >/dev/null 2>&1; then "
            f"  rust_backtester --trader {wsl_trader} --dataset {wsl_dataset} {wsl_day_arg} {wsl_carry} {wsl_persist} --output-root {wsl_output_root} {wsl_artifacts}; "
            f"elif command -v cargo >/dev/null 2>&1; then "
            f"  (cargo +nightly run --release -- --trader {wsl_trader} --dataset {wsl_dataset} {wsl_day_arg} {wsl_carry} {wsl_persist} --output-root {wsl_output_root} {wsl_artifacts}) "
            f"  || (cargo run --release -- --trader {wsl_trader} --dataset {wsl_dataset} {wsl_day_arg} {wsl_carry} {wsl_persist} --output-root {wsl_output_root} {wsl_artifacts}); "
            f"else "
            f"  echo '[ERROR] In WSL: neither rust_backtester nor cargo is installed. Install Rust toolchain in WSL or install rust_backtester.' 1>&2; "
            f"  exit 127; "
            f"fi"
        )
        # Some minimal WSL distros (e.g. docker-desktop) may not have bash.
        cmd = ["wsl", "-d", wsl_distro, "sh", "-lc", script]
    else:
        if _which("rust_backtester") is None:
            raise RuntimeError(
                "rust_backtester was not found on PATH.\n"
                "Fix options:\n"
                "  - Install the rust_backtester binary (native), or\n"
                "  - Install WSL2 and Rust inside WSL (then the wrapper can run it via WSL), or\n"
                "  - Install Rust toolchain and run from source via cargo."
            )
        cmd = base_cmd

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(rust_root),
        env=os.environ.copy(),
    )
    output = (result.stdout or "") + (result.stderr or "")

    # Best-effort: locate the newest run dir and copy its submission.log.
    # Some flows may write later than the process exit; give it a moment.
    time.sleep(0.2)
    after = _latest_run_dir(runs_dir)
    run_dir = after if after and after != before else after or before
    combined = (run_dir / "combined.log") if run_dir else None
    submission = (run_dir / "submission.log") if run_dir else None

    chosen = None
    if combined and combined.exists():
        chosen = combined
    elif submission and submission.exists():
        chosen = submission

    if result.returncode == 0 and chosen and chosen.exists():
        out_log_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(chosen, out_log_path)
        return True, output

    # If it succeeded but we couldn't find a log, still report success but warn in output.
    if result.returncode == 0:
        output += "\n[WARN] rust_backtester succeeded but no combined.log/submission.log was found to copy."
        return True, output

    return False, output

