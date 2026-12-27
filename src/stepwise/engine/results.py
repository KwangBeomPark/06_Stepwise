"""Results CSV logger and Resume execution engine (Section 10.4 & 10.5).

Specifications:
- Never modifies source data file.
- Flushes to disk after every single row update.
- Tracks row statuses: Pending, Running, Done, Failed, Interrupted, Skipped.
- In-flight 'Running' records from dead processes are interpreted as 'Interrupted'.
- Computes row_hash to alert user if source data changed between runs.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

RESULTS_COLUMNS = [
    "run_id",
    "row_number",
    "row_hash",
    "status",
    "failed_step_id",
    "failed_step_label",
    "reason",
    "screenshot",
    "started_at",
    "finished_at",
    "duration_sec",
    "macro_name",
    "macro_version_hash",
    "speed",
]


def compute_row_hash(row_data: Mapping[str, Any]) -> str:
    """Compute deterministic short hash of row values to detect data edits."""
    sorted_items = sorted((str(k), str(v)) for k, v in row_data.items())
    payload = json.dumps(sorted_items, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]


@dataclass
class RowResultRecord:
    run_id: str
    row_number: int
    row_hash: str
    status: str
    failed_step_id: str = ""
    failed_step_label: str = ""
    reason: str = ""
    screenshot: str = ""
    started_at: str = ""
    finished_at: str = ""
    duration_sec: str = ""
    macro_name: str = ""
    macro_version_hash: str = ""
    speed: str = "Normal"

    def to_dict(self) -> dict[str, str]:
        return {
            "run_id": self.run_id,
            "row_number": str(self.row_number),
            "row_hash": self.row_hash,
            "status": self.status,
            "failed_step_id": self.failed_step_id,
            "failed_step_label": self.failed_step_label,
            "reason": self.reason,
            "screenshot": self.screenshot,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_sec": str(self.duration_sec),
            "macro_name": self.macro_name,
            "macro_version_hash": self.macro_version_hash,
            "speed": self.speed,
        }


@dataclass(frozen=True)
class HistoryResumeAnalysis:
    """Summary of prior execution history matched against the currently loaded rows."""

    done_rows: tuple[int, ...] = ()
    changed_done_rows: tuple[int, ...] = ()
    unresolved_rows: tuple[int, ...] = ()
    latest_finished_at: str = ""
    read_errors: tuple[str, ...] = ()
    done_timestamps: tuple[tuple[int, str], ...] = ()


class ResultsManager:
    """Manages appending and reading the persistent results CSV."""

    def __init__(
        self,
        macro_name: str,
        data_filepath: str,
        results_dir: str = "results",
        *,
        create_dir: bool = True,
    ) -> None:
        self.macro_name = macro_name
        self.data_filepath = data_filepath
        self.results_dir = results_dir
        if create_dir:
            os.makedirs(self.results_dir, exist_ok=True)

        data_stem = (
            os.path.splitext(os.path.basename(data_filepath))[0] if data_filepath else "standalone"
        )
        clean_macro = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in macro_name)
        self.csv_path = os.path.join(self.results_dir, f"{clean_macro}__{data_stem}__results.csv")
        self.pending_csv_path = os.path.splitext(self.csv_path)[0] + ".pending.csv"
        self.pending_records: list[RowResultRecord] = []
        self.persistence_errors: list[str] = []
        self._journaled_count = 0
        # Once a journal is in use, keep appending there to preserve record order
        # across unlocks and subsequent runs. Readers merge both files.
        self._use_pending = os.path.exists(self.pending_csv_path)

    def append_record(self, record: RowResultRecord) -> None:
        """Append record to results CSV and immediately flush to disk."""
        if self._use_pending:
            self.defer_record(record)
            return
        try:
            self._write_record(self.csv_path, record)
        except OSError:
            self.defer_record(record)

    def defer_record(self, record: RowResultRecord) -> None:
        """Retain a private copy in memory and attempt the fallback journal."""
        self._use_pending = True
        buffered = copy.deepcopy(record)
        self.pending_records.append(buffered)
        try:
            while self._journaled_count < len(self.pending_records):
                self._write_record(
                    self.pending_csv_path, self.pending_records[self._journaled_count]
                )
                self._journaled_count += 1
            self.persistence_errors.clear()
        except OSError as e:
            self.persistence_errors.append(str(e))
            print(f"Warning: Results are buffered in memory; pending journal write failed: {e}")

    @staticmethod
    def _write_record(path: str, record: RowResultRecord) -> None:
        file_exists = os.path.exists(path) and os.path.getsize(path) > 0
        with open(path, "a", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=RESULTS_COLUMNS)
            if not file_exists:
                writer.writeheader()
            writer.writerow(record.to_dict())
            f.flush()
            os.fsync(f.fileno())

    def load_latest_row_statuses(self) -> dict[int, RowResultRecord]:
        """Load the latest status of each row from the CSV."""
        statuses: dict[int, RowResultRecord] = {}
        for path in (self.csv_path, self.pending_csv_path):
            if os.path.exists(path):
                try:
                    self._load_statuses(path, statuses)
                except (OSError, csv.Error) as e:
                    print(f"Warning: Results file is unreadable; reading other available results: {e}")
        for record in self.pending_records:
            rec = copy.deepcopy(record)
            if rec.status == "Running":
                rec.status = "Interrupted"
            statuses[rec.row_number] = rec
        return statuses

    @staticmethod
    def _load_statuses(
        path: str,
        statuses: dict[int, RowResultRecord],
        errors: list[str] | None = None,
    ) -> None:
        required_cols = {"row_number", "row_hash", "status"}
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            reader = csv.DictReader(f)
            fieldnames = set(reader.fieldnames or ())
            if not required_cols.issubset(fieldnames):
                if errors is not None:
                    errors.append(
                        f"{os.path.basename(path)}: missing required columns "
                        f"({', '.join(sorted(required_cols - fieldnames))})"
                    )
                return
            for line_no, r in enumerate(reader, start=2):
                if not any(
                    v is not None and str(v).strip() != ""
                    for k, v in r.items()
                    if k is not None
                ):
                    continue
                if None in r:
                    if errors is not None:
                        errors.append(
                            f"{os.path.basename(path)} line {line_no}: unexpected extra columns"
                        )
                    continue
                raw_row = r.get("row_number")
                raw_status = r.get("status")
                if raw_row is None or raw_status is None or not str(raw_status).strip():
                    if errors is not None:
                        errors.append(
                            f"{os.path.basename(path)} line {line_no}: missing row_number or status"
                        )
                    continue
                try:
                    row_num = int(raw_row)
                except (ValueError, TypeError):
                    if errors is not None:
                        errors.append(
                            f"{os.path.basename(path)} line {line_no}: invalid row_number {raw_row!r}"
                        )
                    continue

                status = str(raw_status).strip()
                # If process crashed while running, treat as Interrupted
                if status == "Running":
                    status = "Interrupted"

                rec = RowResultRecord(
                    run_id=str(r.get("run_id") or ""),
                    row_number=row_num,
                    row_hash=str(r.get("row_hash") or ""),
                    status=status,
                    failed_step_id=str(r.get("failed_step_id") or ""),
                    failed_step_label=str(r.get("failed_step_label") or ""),
                    reason=str(r.get("reason") or ""),
                    screenshot=str(r.get("screenshot") or ""),
                    started_at=str(r.get("started_at") or ""),
                    finished_at=str(r.get("finished_at") or ""),
                    duration_sec=str(r.get("duration_sec") or ""),
                    macro_name=str(r.get("macro_name") or ""),
                    macro_version_hash=str(r.get("macro_version_hash") or ""),
                    speed=str(r.get("speed") or "Normal"),
                )
                statuses[row_num] = rec

    def get_resume_suggestion(
        self,
        source_row_numbers: Sequence[int],
        source_rows: Sequence[Mapping[str, Any]],
    ) -> tuple[int | None, list[str]]:
        """Determine next row to run and detect any data change warnings."""
        latest_records = self.load_latest_row_statuses()
        warnings: list[str] = []

        # Check for data modification
        for idx, row_num in enumerate(source_row_numbers):
            if row_num in latest_records:
                recorded_hash = latest_records[row_num].row_hash
                current_hash = compute_row_hash(source_rows[idx])
                if recorded_hash and recorded_hash != current_hash:
                    warnings.append(
                        f"Row {row_num} data has changed since previous run (hash mismatch)."
                    )

        # Find first Pending row
        first_pending_row: int | None = None
        for row_num in source_row_numbers:
            rec = latest_records.get(row_num)
            if rec is None or rec.status == "Pending":
                first_pending_row = row_num
                break

        return first_pending_row, warnings

    def analyze_resume_candidates(
        self,
        source_row_numbers: Sequence[int],
        source_rows: Sequence[Mapping[str, Any]],
    ) -> HistoryResumeAnalysis:
        """Inspect persisted results for rows eligible to be restored as Done.

        Only rows whose row number AND row_hash match a latest 'Done' record are
        returned in ``done_rows``. Read and parse errors are surfaced instead of swallowed.
        """
        statuses: dict[int, RowResultRecord] = {}
        read_errors: list[str] = []
        for path in (self.csv_path, self.pending_csv_path):
            if os.path.exists(path):
                try:
                    self._load_statuses(path, statuses, errors=read_errors)
                except (OSError, csv.Error) as exc:
                    read_errors.append(f"{os.path.basename(path)}: {exc}")
        for record in self.pending_records:
            rec = copy.deepcopy(record)
            if rec.status == "Running":
                rec.status = "Interrupted"
            statuses[rec.row_number] = rec

        done_rows: list[int] = []
        done_timestamps: list[tuple[int, str]] = []
        changed_done_rows: list[int] = []
        unresolved_rows: list[int] = []
        latest_ts = ""

        for idx, row_num in enumerate(source_row_numbers):
            if idx >= len(source_rows):
                break
            rec = statuses.get(row_num)
            if rec is None:
                continue
            if rec.status == "Done":
                current_hash = compute_row_hash(source_rows[idx])
                if rec.row_hash and rec.row_hash == current_hash:
                    done_rows.append(row_num)
                    ts = rec.finished_at or rec.started_at
                    done_timestamps.append((row_num, ts))
                    if ts and ts > latest_ts:
                        latest_ts = ts
                else:
                    changed_done_rows.append(row_num)
            elif rec.status in ("Failed", "Interrupted"):
                unresolved_rows.append(row_num)

        return HistoryResumeAnalysis(
            done_rows=tuple(done_rows),
            changed_done_rows=tuple(changed_done_rows),
            unresolved_rows=tuple(unresolved_rows),
            latest_finished_at=latest_ts,
            read_errors=tuple(read_errors),
            done_timestamps=tuple(done_timestamps),
        )
