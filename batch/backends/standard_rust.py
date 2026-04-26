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


def _project_root() -> Path:
    # .../batch/backends/standard_rust.py -> repo root is parents[2]
    return Path(__file__).resolve().parents[2]


def _env_choice(name: str, default: str) -> str:
    v = os.environ.get(name, default)
    return (v or default).strip().lower()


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
    trader_path = str(trader_path)

    # We want artifacts to land next to our output so we can reliably copy `submission.log`.
    output_root = out_log_path.parent.resolve()
    runs_dir = output_root
    before = _latest_run_dir(runs_dir)

    runner = _env_choice("PROSPERITY_STD_RUST_RUNNER", "auto")

    # Only validate / use a host rust_root when we are not delegating to Docker.
    host_rust_root: Path | None = None
    dataset_path: Path | None = None
    if runner != "docker":
        host_rust_root = ensure_rust_backtester_root(Path(rust_root))
        dataset_path = _dataset_path_for_alias(host_rust_root, dataset_alias)
        if not dataset_path.exists():
            raise RuntimeError(f"Dataset not found for alias '{dataset_alias}': {dataset_path}")

    base_cmd = [
        "rust_backtester",
        "--trader",
        trader_path,
        "--dataset",
        str(dataset_path) if dataset_path is not None else str(dataset_alias),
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
        if runner in {"wsl"}:
            use_wsl = True
        elif runner in {"native"}:
            use_wsl = False
        elif _which("rust_backtester") is None:
            use_wsl = _which("wsl") is not None
        # If rust_backtester is on PATH, use it directly (native Windows install).

    use_docker = runner in {"docker"}
    if runner == "auto" and sys.platform == "win32" and _which("rust_backtester") is None:
        # If WSL exists we keep the current behavior (WSL).
        # If WSL is missing/broken, users can opt-in to Docker explicitly.
        use_docker = False

    if use_docker:
        if _which("docker") is None:
            raise RuntimeError("Docker was not found on PATH. Install Docker Desktop (or docker engine) or use WSL/native.")

        # In Docker, we run the rust_backtester inside the container, but keep the GUI/CLI on the host.
        # Requirements for this to work reliably:
        # - algorithm file must be under this repo's algorithms/ (mounted into the container)
        # - output must be written under this repo's results/ (mounted into the container)
        repo_root = _project_root()
        host_algos = (repo_root / "algorithms").resolve()
        host_results = (repo_root / "results").resolve()

        try:
            algo_host_path = Path(trader_path).resolve()
        except Exception:
            algo_host_path = Path(trader_path)

        if host_algos not in algo_host_path.parents:
            raise RuntimeError(
                "Docker Standard Rust runner requires trader files to live under algorithms/ so they can be volume-mounted.\n"
                f"Got: {algo_host_path}\n"
                f"Expected under: {host_algos}"
            )

        try:
            out_dir_host = output_root.resolve()
        except Exception:
            out_dir_host = output_root

        if host_results != out_dir_host and host_results not in out_dir_host.parents:
            raise RuntimeError(
                "Docker Standard Rust runner requires output to be under results/ so it can be volume-mounted.\n"
                f"Got: {out_dir_host}\n"
                f"Expected under: {host_results}"
            )

        algo_rel = algo_host_path.relative_to(host_algos).as_posix()
        dataset_alias_norm = (dataset_alias or "").strip().lower()
        dataset_in_container = f"/opt/prosperity/vendor/prosperity_rust_backtester/datasets/{dataset_alias_norm}"

        out_rel = out_dir_host.relative_to(host_results).as_posix()
        output_root_in_container = f"/opt/prosperity/results/{out_rel}" if out_rel else "/opt/prosperity/results"

        cmd = [
            "docker",
            "compose",
            "run",
            "--rm",
            "-T",
            "--no-deps",
            "rustbt",
            "--trader",
            f"/opt/prosperity/algorithms/{algo_rel}",
            "--dataset",
            dataset_in_container,
            "--output-root",
            output_root_in_container,
        ]
        if persist:
            cmd.append("--persist")
        else:
            cmd += ["--artifact-mode", "submission"]
        if carry:
            cmd.append("--carry")
        if day and str(day).strip().lower() not in {"all", "none"}:
            cmd += ["--day", str(day)]

    elif use_wsl:
        # Prefer installed rust_backtester inside WSL; fallback to cargo run in the repo.
        if host_rust_root is None or dataset_path is None:
            raise RuntimeError("WSL runner requires a valid rust_root with datasets/.")
        wsl_root = _to_wsl_path(host_rust_root)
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

    if use_wsl:
        pass
    else:
        if _which("rust_backtester") is None:
            raise RuntimeError(
                "rust_backtester was not found on PATH.\n"
                "Fix options:\n"
                "  - Install the rust_backtester binary (native), or\n"
                "  - Install WSL2 and Rust inside WSL (then the wrapper can run it via WSL), or\n"
                "  - Use Docker and set PROSPERITY_STD_RUST_RUNNER=docker, or\n"
                "  - Install Rust toolchain and run from source via cargo."
            )
        cmd = base_cmd

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(host_rust_root) if host_rust_root is not None else str(_project_root()),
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

