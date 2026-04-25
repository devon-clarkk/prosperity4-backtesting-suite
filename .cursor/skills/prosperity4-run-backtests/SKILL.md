---
name: prosperity4-run-backtests
description: Runs IMC Prosperity 4 backtests from the command line using the project’s supported CLIs (batch, prosperity4bt). Use when the user asks to run backtests, compare algorithms, run a JSON suite, toggle visualization, list/view previous runs, or run Monte Carlo presets.
---

# Prosperity 4 — Run Backtests (CLI)

## Quick start (preferred)

- Use `batch` for almost everything. It supports:
  - single trader runs
  - multi-trader comparisons
  - JSON suite runs (algo × dataset)
  - optional visualizer auto-open
  - listing and re-opening past runs

On Windows (no PATH changes), prefer:

```powershell
.\.venv\Scripts\batch.exe --help
```

Otherwise:

```powershell
batch --help
```

## Historical runs (Python backtester)

Single trader, single round:

```powershell
batch run Prosperity4TFTG/strategies/my_algo.py -r 1
```

Specific day in a round (round 1 day 0):

```powershell
batch run Prosperity4TFTG/strategies/my_algo.py -r 1-0
```

Multiple rounds merged:

```powershell
batch run Prosperity4TFTG/strategies/my_algo.py -r 1 -r 2
```

Compare two traders:

```powershell
batch run Prosperity4TFTG/strategies/algo_a.py Prosperity4TFTG/strategies/algo_b.py -r 1
```

Useful flags:
- `--no-vis`: don’t open browser/visualizer
- `--no-merge-pnl`: keep PnL separated by day instead of merged
- `--match-trades {all|worse|none}`: order matching mode

Example (no visualizer, stricter matching):

```powershell
batch run Prosperity4TFTG/strategies/my_algo.py -r 1 --no-vis --match-trades worse
```

## JSON suite runs (algo × dataset comparison)

If `batch run` is given exactly one `.json` argument, it runs config mode.

```powershell
batch run my_suite.json
```

Notes:
- `datasets` are **aliases** that must exist in the registry (`imc-prosperity-4-backtester2/btw_registry.json`).
- `day` can be `null` (all days) or a string like `"0"`, `"-1"`, `"-2"`.
- Logs and sidecar stdout are written under `results/<timestamp>_<suite>_config/`.

## Monte Carlo runs

```powershell
batch run Prosperity4TFTG/strategies/my_algo.py --mode montecarlo
batch run Prosperity4TFTG/strategies/my_algo.py --mode montecarlo --preset heavy
```

Presets:
- `quick`
- `default`
- `heavy`

Output:
- `results/<timestamp>_<algo>_montecarlo_<preset>/dashboard.json`

## View results / open visualizer later

List recent runs:

```powershell
batch list
batch list --n 25
```

Open visualizer for the most recent run:

```powershell
batch view
```

Open visualizer for a specific run folder:

```powershell
batch view 20260424_153012_Control_config
```

## Where outputs go

- `results/` at repo root
- Each run writes:
  - `meta.json`
  - one or more `.log` files (visualizer input)
  - `*.stdout.txt` sidecars for debugging failures

## Fallback: run the backtester module directly

If you need a minimal direct invocation (no batch orchestration):

```powershell
python -m prosperity4bt Prosperity4TFTG/strategies/my_algo.py 1 --out results/my_algo.log --no-progress
```

