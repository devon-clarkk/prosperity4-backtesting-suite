# Batch Runner

A CLI layer on top of the IMC Prosperity 4 backtester that lets you run one or many trader algorithms across historical data or Monte Carlo simulations, with the visualizer opening automatically after each run.

---

## First-time setup

Run this from the project root (`C:\Users\devon\OneDrive\Desktop\Prosperity\`):

```bash
./scripts/setup.sh
```

### Windows (recommended)

Use PowerShell (this creates a local `.venv` so you don’t need to manage PATH):

```powershell
cd "C:\path\to\Prosperity"
.\scripts\setup.ps1
.\scripts\run_gui.ps1
```

Or double-click / run:

- `scripts\setup.bat`
- `scripts\run_gui.bat`

This will:
- Clone vendor repos into `vendor/` (visualizer + Monte Carlo + Standard Rust)
- Install the `prosperity4bt` and `batch` Python packages
- Build the visualizer frontend into `visualizer_dist/`

### Standard Rust backtester (GeyzsoN) on Windows

The GUI/CLI can optionally run a **Standard Rust** backend (from `vendor/prosperity_rust_backtester`). On Windows this backend runs via **WSL2 Ubuntu**.

- **Automatic (recommended)**: `.\scripts\setup.ps1` will install Ubuntu (if missing) and then install `rust_backtester` inside Ubuntu.
- **One-time manual step** (WSL requirement): if Ubuntu is newly installed, you must **open the Ubuntu app once** and complete its first-run prompt (create username/password). After that, re-run:

```powershell
.\scripts\setup.ps1
```

If your environment uses a different distro name, set `PROSPERITY_WSL_DISTRO` before launching the GUI (default is `Ubuntu`).

After setup, the `batch` command is available anywhere in your Python environment.

On Windows, if you want to run the CLI without touching PATH, use:

```powershell
.\.venv\Scripts\batch.exe --help
```

---

## Two ways to use `batch run`

### 1. CLI mode — quick single or multi-trader runs

Pass trader files and round numbers directly:

```bash
# Single trader, single round (opens visualizer automatically)
batch run Prosperity4TFTG/strategies/my_algo.py -r 1

# Single trader, multiple rounds merged together
batch run Prosperity4TFTG/strategies/my_algo.py -r 1 -r 2

# Specific day within a round (round 1, day 0)
batch run Prosperity4TFTG/strategies/my_algo.py -r 1-0

# Compare two traders on the same data (results table + visualizer for each)
batch run Prosperity4TFTG/strategies/algo_a.py Prosperity4TFTG/strategies/algo_b.py -r 1
```

### 2. Config mode — full algo × dataset comparison suite

Pass a JSON config file to run every algorithm against every dataset and get a comparison table:

```bash
batch run my_suite.json
```

**Config file format** (same as `btw.py`):

```json
{
  "name": "Shock Test Suite",
  "algorithms": [
    {"path": "Prosperity4TFTG/strategies/Control.py",  "alias": "Control"},
    {"path": "Prosperity4TFTG/strategies/FailSafe.py", "alias": "FailSafe"}
  ],
  "datasets": ["normal", "gradual_shock", "permanent_crash"],
  "day": null
}
```

| Field | Required | Description |
|---|---|---|
| `name` | yes | Suite name — used in the results table header and output folder name |
| `algorithms` | yes | List of `{"path": "...", "alias": "..."}` — `alias` is optional, defaults to filename stem |
| `datasets` | yes | List of registered dataset aliases (see Managing datasets below) |
| `day` | no | `null` runs all days; `"0"`, `"-1"`, `"-2"` filters to one day |

After all runs complete you get:

- A **live progress line** per run showing `algo × dataset → PnL`
- A **rich comparison table** — rows are datasets, columns are algorithms, with delta vs baseline
- The **visualizer opens in a browser tab** for each successful run

**Output folder**: `results/<timestamp>_<suite-name>_config/`  
Each run produces `AlgoAlias__DatasetAlias.log` + a sidecar `.stdout.txt` for debugging.

---

## All flags for `batch run`

| Flag | Default | Description |
|---|---|---|
| `-r / --rounds` | `0` | Round(s) to backtest. Repeatable: `-r 1 -r 2`. Use `1-0` for round 1 day 0. Ignored in config mode. |
| `-m / --mode` | `historical` | `historical` (Python backtester) or `montecarlo` (Rust engine) |
| `-p / --preset` | `quick` | Monte Carlo depth: `quick`, `default`, `heavy`. Ignored in historical mode. |
| `--no-vis` | off | Skip opening the visualizer after the run |
| `--no-merge-pnl` | off | Keep PnL separate per day instead of merging across days |
| `--match-trades` | `all` | How orders match against market trades: `all`, `worse`, `none` |

---

## Monte Carlo mode

```bash
# Quick simulation (fast, lower iteration count)
batch run Prosperity4TFTG/strategies/my_algo.py --mode montecarlo

# Heavy simulation (slow, high accuracy)
batch run Prosperity4TFTG/strategies/my_algo.py --mode montecarlo --preset heavy
```

Requires the chrispyroberts venv to be set up (handled by `setup.sh`). Produces a `dashboard.json` that opens in the visualizer's Monte Carlo view.

---

## Listing and re-viewing runs

```bash
# Show the 10 most recent runs with mode and timestamp
batch list

# Show more
batch list --n 20

# Re-open the visualizer for the most recent run
batch view

# Re-open a specific run by folder name
batch view 20260424_153012_Control_config
```

For config runs, `batch view` opens one visualizer tab per log file.

---

## Managing datasets (the registry)

Datasets are registered aliases that map a friendly name to a backtester round number. The registry lives in `vendor/imc-prosperity-4-backtester-batch/btw_registry.json` and is managed via `btw.py`:

```bash
# Register a dataset alias
python vendor/imc-prosperity-4-backtester-batch/btw.py register round3 3 --desc "Official Round 3"

# List all registered aliases
python vendor/imc-prosperity-4-backtester-batch/btw.py list

# Remove an alias
python vendor/imc-prosperity-4-backtester-batch/btw.py unregister old_alias
```

Your registry is stored locally (and is user-specific). Keep it lean for GitHub: e.g. only `round3` for official Round 3.

---

## Where results are stored

All run artifacts go into `results/` at the project root:

```
results/
  20260424_153012_Control_historical/
    Control.log          ← backtester output log (open in visualizer)
    Control.stdout.txt   ← raw backtester stdout for debugging
    meta.json            ← run metadata (mode, trader, rounds, etc.)

  20260424_160000_Shock_Test_Suite_config/
    Control__normal.log
    Control__gradual_shock.log
    FailSafe__normal.log
    FailSafe__gradual_shock.log
    *.stdout.txt
    meta.json
```

The `results/` folder is gitignored.

---

## How the visualizer works

After each run, the batch runner:

1. Starts a **CORS file server** on `localhost:8001` serving the run's output directory
2. Starts a **static HTTP server** on `localhost:5173` serving the built visualizer (`visualizer_dist/`)
3. Opens your browser to `http://localhost:5173/?open=http://localhost:8001/<log-file>`

Both servers run as background threads and stay alive for the duration of your terminal session. If a port is already in use (e.g. you ran `batch` twice), it reuses the existing server.

---

## Quick reference

```bash
# Setup (once)
./scripts/setup.sh

# Run one trader
batch run strategies/my_algo.py -r 1

# Compare strategies using a config
batch run shock_test.json

# Re-open the last run
batch view

# List runs
batch list
```
