"""Headless Command Line Interface for Stepwise macro execution.

Usage:
  python -m stepwise.cli run <macro_file> [--data <data_file>] [--speed Normal|Slow|Very slow]
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import tempfile

from stepwise.core.app_paths import default_results_directory, load_user_settings
from stepwise.core.migration import migrate_macro_data
from stepwise.core.models import Macro
from stepwise.core.package import load_package
from stepwise.core.schema import CURRENT_SCHEMA_VERSION, validate_macro_dict
from stepwise.engine.results import ResultsManager
from stepwise.engine.runner import ExecutionCallbacks, RunSummary, run_macro
from stepwise.engine.timing import ExecutionController, SpeedMode
from stepwise.services.data_source import read_data_file
from stepwise.services.hotkeys import GlobalHotkeyManager
from stepwise.services.input_win import VK_MAP


def load_json_macro(filepath: str) -> dict[str, object]:
    with open(filepath, encoding="utf-8") as f:
        return json.load(f)


def load_simple_csv(filepath: str) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    with open(filepath, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(dict(r))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Stepwise CLI Runner")
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="Run a macro file")
    run_parser.add_argument("macro", help="Path to macro .json or .swm file")
    run_parser.add_argument("--data", help="Optional path to data CSV/XLSX file")
    run_parser.add_argument(
        "--results-dir", help="Run results folder (default: saved setting or UserSetting/results)"
    )
    run_parser.add_argument(
        "--speed",
        default="Normal",
        choices=["Normal", "Slow", "Very slow"],
        help="Global speed delay",
    )
    run_parser.add_argument("--skip-setup", action="store_true", help="Skip Setup section")
    run_parser.add_argument("--skip-cleanup", action="store_true", help="Skip Cleanup section")
    run_parser.add_argument(
        "--run-1-row", action="store_true", help="Run only the first target row"
    )
    run_parser.add_argument("--countdown", type=float, default=2.0, help="Initial countdown delay")

    args = parser.parse_args()
    if args.command != "run":
        parser.print_help()
        sys.exit(1)
    saved_settings = load_user_settings()
    results_dir = args.results_dir or str(
        saved_settings.get("results_dir") or default_results_directory()
    )

    macro_path = args.macro
    if not os.path.exists(macro_path):
        print(f"Error: Macro file not found: {macro_path}")
        sys.exit(1)

    temp_extract: tempfile.TemporaryDirectory[str] | None = None
    try:
        if macro_path.lower().endswith(".json") and os.path.isfile(macro_path):
            raw_data = load_json_macro(macro_path)
            if isinstance(raw_data, dict):
                if "schema_version" not in raw_data:
                    raw_data = dict(raw_data, schema_version=CURRENT_SCHEMA_VERSION)
                validate_macro_dict(raw_data)
                migrated = migrate_macro_data(raw_data)
                macro_obj = Macro.from_dict(migrated)
                package_dir = os.path.dirname(os.path.abspath(macro_path))
            else:
                validate_macro_dict(raw_data)
                macro_obj = Macro.from_dict(raw_data)
                package_dir = os.path.dirname(os.path.abspath(macro_path))
        else:
            temp_extract = tempfile.TemporaryDirectory(prefix="stepwise_cli_")
            macro_obj, package_dir = load_package(macro_path, extract_dir=temp_extract.name)

        rows_data: list[dict[str, str]] | None = None
        row_numbers: list[int] | None = None
        data_filepath: str | None = None
        if args.data:
            if not os.path.exists(args.data):
                print(f"Error: Data file not found: {args.data}")
                sys.exit(1)
            data_filepath = os.path.abspath(args.data)
            ds = macro_obj.data_source
            ext_type = "csv" if data_filepath.lower().endswith(".csv") else "xlsx"
            ds_matches = bool(
                ds is not None and (not ds.type or ds.type.lower() == ext_type)
            )
            _, rows_data, row_numbers = read_data_file(
                data_filepath,
                sheet=ds.sheet if (ds_matches and ext_type == "xlsx") else None,
                header_row=int(ds.header_row) if (ds_matches and ds.header_row) else 1,
                encoding=ds.encoding if (ds_matches and ext_type == "csv") else None,
                delimiter=ds.delimiter if (ds_matches and ext_type == "csv") else None,
            )
            print(f"Loaded {len(rows_data)} rows from {args.data}")
            check_nums = row_numbers[:1] if args.run_1_row else row_numbers
            check_rows = rows_data[:1] if args.run_1_row else rows_data
            res_mgr = ResultsManager(
                macro_obj.name, data_filepath, results_dir=results_dir, create_dir=False
            )
            hist = res_mgr.analyze_resume_candidates(check_nums, check_rows)
            if hist.read_errors:
                print(f"Warning: Could not read previous results history: {hist.read_errors[0]}")
            if hist.done_rows:
                print(
                    f"Warning: {len(hist.done_rows)} row(s) already marked Done in previous "
                    "results history; CLI executes all target rows."
                )
            if hist.changed_done_rows:
                print(
                    f"Warning: {len(hist.changed_done_rows)} previously Done row(s) changed "
                    "values and will run again."
                )

        controller = ExecutionController()
        hotkeys = GlobalHotkeyManager()
        try:
            hotkeys.start()
            vk_f12 = VK_MAP.get("f12", 0x7B)
            if not hotkeys.register_hotkey(vk_f12, 0, callback=controller.stop):
                raise RuntimeError("F12 registration was unsuccessful")
            print("Emergency stop hotkey (F12) active.")
        except Exception as e:
            try:
                hotkeys.stop()
            except Exception:
                pass
            print(f"Error: Could not register emergency stop hotkey (F12): {e}")
            print("Aborting execution for safety.")
            sys.exit(1)

        speed = SpeedMode.from_string(args.speed)

        def on_step_started(step_id: str, label: str) -> None:
            print(f"  -> Step {step_id}: {label}")

        def on_row_started(row_num: int, data: dict[str, object]) -> None:
            print(f"\n[Row {row_num}] Data: {data}")

        def on_row_finished(row_num: int, status: str) -> None:
            print(f"[Row {row_num}] Status: {status}")

        callbacks = ExecutionCallbacks(
            on_step_started=on_step_started,
            on_row_started=on_row_started,
            on_row_finished=on_row_finished,
        )

        print(f"\nStarting macro: {macro_obj.name}")
        print(f"Speed: {speed.value} | Skip Setup: {args.skip_setup} | Run 1 Row: {args.run_1_row}")

        try:
            summary: RunSummary = run_macro(
                macro=macro_obj,
                rows_data=rows_data,
                row_numbers=row_numbers,
                data_filepath=data_filepath,
                controller=controller,
                callbacks=callbacks,
                speed=speed,
                skip_setup=args.skip_setup,
                skip_cleanup=args.skip_cleanup,
                run_1_row=args.run_1_row,
                package_dir=package_dir,
                countdown_seconds=args.countdown,
                results_dir=results_dir,
            )

            print("\n" + "=" * 50)
            print("EXECUTION SUMMARY")
            print("=" * 50)
            print(f"Run ID:        {summary.run_id}")
            print(f"Duration:      {summary.duration_sec} s")
            print(f"Total Rows:    {summary.total_rows}")
            print(f"Done:          {summary.done_count}")
            print(f"Failed:        {summary.failed_count}")
            print(f"Interrupted:   {summary.interrupted_count}")
            if summary.failure:
                print(f"Failure Reason: {summary.failure.formatted_reason()}")
                if summary.screenshot_path:
                    print(f"Screenshot:     {summary.screenshot_path}")
            print("=" * 50)

        finally:
            hotkeys.stop()
    finally:
        if temp_extract is not None:
            temp_extract.cleanup()


if __name__ == "__main__":
    main()
