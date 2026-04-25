---
name: prosperity4-manage-datasets
description: Manages Prosperity 4 dataset aliases/registry used by batch JSON suites (register/list/unregister). Use when the user mentions dataset registration, adding custom rounds, shock scenarios, btw_registry.json, or needs new data folders wired into the backtester.
---

# Prosperity 4 — Manage Datasets (Registry + Files)

## What “dataset alias” means in this repo

- Config-mode suites (`batch run my_suite.json`) reference datasets by **alias** (e.g. `normal`, `gradual_shock`).
- Aliases are stored in `imc-prosperity-4-backtester2/btw_registry.json` and map to a backtester **round number**.

## CLI for the registry (source of truth)

Use `btw.py` to manage aliases:

```powershell
python imc-prosperity-4-backtester2/btw.py list
python imc-prosperity-4-backtester2/btw.py register normal 2 --desc "Baseline round 2"
python imc-prosperity-4-backtester2/btw.py unregister old_alias
```

## Adding a new dataset (round folder + CSV naming)

1. Put your CSVs under `imc-prosperity-4-backtester2/prosperity4bt/resources/round<N>/`.
2. File naming must match:
   - `prices_round_<N>_day_<D>.csv`
   - `trades_round_<N>_day_<D>.csv`
3. Prefer using **round numbers 6+** for custom/synthetic data to avoid colliding with official rounds.

## Make sure “days” are discoverable

The backtester needs to know which days exist for a round. If a new round/day doesn’t run, update:

- `imc-prosperity-4-backtester2/prosperity4bt/tools/data_reader.py` (its `get_days` logic)

Example pattern:

```python
if round == 6:
    return [-2, -1, 0]
```

## Using the alias in a suite config

Example `my_suite.json`:

```json
{
  "name": "Shock Test Suite",
  "algorithms": [
    {"path": "Prosperity4TFTG/strategies/Control.py", "alias": "Control"}
  ],
  "datasets": ["normal", "gradual_shock"],
  "day": null
}
```

Run it:

```powershell
batch run my_suite.json
```

