import argparse
import csv
from pathlib import Path
from typing import Iterable, Iterator


def _iter_sheet_rows(ws) -> Iterator[tuple]:
    for row in ws.iter_rows(values_only=True):
        yield tuple("" if v is None else v for v in row)


def _write_semicolon_csv(path: Path, header: Iterable, rows: list[Iterable]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";", lineterminator="\n")
        w.writerow(list(header))
        for r in rows:
            w.writerow(list(r))


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert Prosperity round XLSX workbook into backtester CSV files.")
    parser.add_argument("--xlsx", required=True, help="Path to RoundN.xlsx")
    parser.add_argument("--round", required=True, type=int, dest="round_num", help="Round number N")
    parser.add_argument(
        "--out-dir",
        default="converted_datasets",
        help="Output directory (files will be written into out-dir/roundN/...)",
    )
    args = parser.parse_args()

    xlsx_path = Path(args.xlsx)
    if not xlsx_path.exists():
        raise SystemExit(f"XLSX not found: {xlsx_path}")

    try:
        import openpyxl  # type: ignore
    except Exception as e:
        raise SystemExit(
            "Missing dependency 'openpyxl'. Install it with:\n  python -m pip install openpyxl\n\n"
            f"Original error: {e}"
        )

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    price_sheets = [s for s in wb.sheetnames if s.endswith(" Price")]
    trade_sheets = [s for s in wb.sheetnames if s.endswith(" Trade")]

    if not price_sheets:
        raise SystemExit("No '* Price' sheets found in workbook.")

    # ---- Prices: merge all product sheets; split by day (from column 1) ----
    price_header = None
    prices_by_day: dict[int, list[tuple]] = {}

    for name in price_sheets:
        ws = wb[name]
        rows = list(_iter_sheet_rows(ws))
        if not rows:
            continue
        header = rows[0]
        if price_header is None:
            price_header = header
        elif header != price_header:
            raise SystemExit(f"Price sheet header mismatch in '{name}'.")

        for r in rows[1:]:
            if not r or r[0] == "":
                continue
            try:
                day = int(r[0])
            except Exception:
                raise SystemExit(f"Invalid day value in '{name}': {r[0]!r}")
            prices_by_day.setdefault(day, []).append(r)

    if price_header is None:
        raise SystemExit("No price data found.")

    for day, rows in prices_by_day.items():
        rows.sort(key=lambda t: (int(t[1]), str(t[2])))

    # ---- Trades: merge all product sheets (no day column in workbook) ----
    trade_header = None
    all_trades: list[tuple] = []
    for name in trade_sheets:
        ws = wb[name]
        rows = list(_iter_sheet_rows(ws))
        if not rows:
            continue
        header = rows[0]
        if trade_header is None:
            trade_header = header
        elif header != trade_header:
            raise SystemExit(f"Trade sheet header mismatch in '{name}'.")
        for r in rows[1:]:
            if not r or r[0] == "":
                continue
            all_trades.append(r)

    if trade_header is not None:
        all_trades.sort(key=lambda t: int(t[0]))

    out_root = Path(args.out_dir) / f"round{args.round_num}"
    out_root.mkdir(parents=True, exist_ok=True)

    for day, rows in sorted(prices_by_day.items(), key=lambda kv: kv[0]):
        out_path = out_root / f"prices_round_{args.round_num}_day_{day}.csv"
        _write_semicolon_csv(out_path, price_header, rows)
        print(f"[OK] Wrote {out_path}  ({len(rows)} rows)")

    # Trades sheets have no day column; best-effort write to day 0 (or first available day).
    if trade_header is not None and all_trades:
        target_day = 0 if 0 in prices_by_day else sorted(prices_by_day.keys())[0]
        out_path = out_root / f"trades_round_{args.round_num}_day_{target_day}.csv"
        _write_semicolon_csv(out_path, trade_header, all_trades)
        print(f"[OK] Wrote {out_path}  ({len(all_trades)} rows)")
        print(
            f"[NOTE] Trades sheets have no 'day' column; all trades were written to day {target_day}. "
            f"If you need day -2/-1/0 splitting, you'll need a source with day info for trades."
        )
    else:
        print("[WARN] No trade sheets found or no trade rows; only prices were written.")

    print(f"\nOutput folder: {out_root.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

