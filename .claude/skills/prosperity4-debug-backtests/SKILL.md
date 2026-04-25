---
name: prosperity4-debug-backtests
description: Debugs failed Prosperity 4 backtest runs by locating the correct artifacts (stdout sidecars, log files, meta.json), common PYTHONPATH/datamodel import issues, and rerunning minimal reproductions. Use when a batch run fails, totals are missing, or visualizer doesn’t open/load.
---

# Prosperity 4 — Debug Backtests

## First place to look

- All artifacts go into `results/<run_folder>/`.
- Each run writes:
  - `meta.json` (mode, inputs)
  - `.log` files (visualizer input)
  - `*.stdout.txt` (captured stdout/stderr from the underlying backtester)

If something “fails”, the **reason is usually in the `.stdout.txt` sidecar**.

## Common failure: `No module named 'datamodel'`

If running `python -m prosperity4bt ...` directly, set `PYTHONPATH` to the folder containing `datamodel.py`:

```powershell
$env:PYTHONPATH = (Resolve-Path "imc-prosperity-4-backtester2/prosperity4bt").Path
python -m prosperity4bt Prosperity4TFTG/strategies/my_algo.py 1 --out results/tmp.log --no-progress
```

Note: `btw.py` already injects the right `PYTHONPATH`. `batch` calls into its backend wrapper (see `batch/backends/historical.py`) and should also manage this correctly; if it doesn’t, check that backend’s environment setup.

## Common failure: dataset alias not found (config mode)

If `batch run my_suite.json` fails with a message like “Alias not in registry”:

```powershell
python imc-prosperity-4-backtester2/btw.py list
python imc-prosperity-4-backtester2/btw.py register <alias> <round> --desc "..."
```

## Common failure: round/day files missing

Symptoms:
- backtester runs but produces no totals
- errors in stdout about missing CSVs

Fix:
- verify the `resources/round<N>/` folder exists
- verify CSV names match `prices_round_<N>_day_<D>.csv` and `trades_round_<N>_day_<D>.csv`
- ensure `get_days()` includes the day(s) you’re trying to run

## Visualizer doesn’t open or doesn’t load logs

What should happen:
- `batch` starts a CORS file server (random free port)
- starts visualizer server (random free port, serving `visualizer_dist/` when available)
- opens browser to `http://localhost:<vis_port>/?open=http://localhost:<file_port>/<log or json>`

If it opens but shows blank:
- confirm the `.log` exists in the run folder
- re-run `batch view <run_folder>` to re-open
- if the visualizer build is missing, rerun setup to rebuild `visualizer_dist/`

## Minimal reproduce checklist

When something fails, reduce to the smallest command that still fails:

```powershell
batch run Prosperity4TFTG/strategies/my_algo.py -r 1 --no-vis
```

If needed, bypass `batch`:

```powershell
python -m prosperity4bt Prosperity4TFTG/strategies/my_algo.py 1 --out results/tmp.log --no-progress
```

