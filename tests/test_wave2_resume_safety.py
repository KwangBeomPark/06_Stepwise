"""Regression tests for Wave 2B Done-row history restoration and scheduler duplicate prevention."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
import pytest
from PySide6.QtWidgets import QMessageBox

import stepwise.cli as cli_mod
import stepwise.ui.main_window as mw_mod
from stepwise.core.models import ActionItem, Macro
from stepwise.core.package import save_package
from stepwise.engine.results import ResultsManager, RowResultRecord, compute_row_hash
from stepwise.engine.runner import RunSummary
from stepwise.ui.main_window import MainWindow
from stepwise.ui.scheduler_dialog import SchedulerDialog
from stepwise.ui.strings import Strings


def _write_xlsx(path: Path, rows: list[list[str]]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    wb.save(str(path))


def _make_fake_msgbox(choice_state: dict[str, str], captured_prompts: list[tuple[str, str]]):
    class _FakeMsgBox:
        Icon = QMessageBox.Icon
        ButtonRole = QMessageBox.ButtonRole
        StandardButton = QMessageBox.StandardButton
        question = staticmethod(QMessageBox.question)

        def __init__(self, _parent=None) -> None:
            self._title = ""
            self._text = ""
            self._buttons: list[tuple[str, object]] = []
            self._default = None
            self._clicked = None

        def setIcon(self, _icon) -> None:
            pass

        def setWindowTitle(self, title: str) -> None:
            self._title = title

        def setText(self, text: str) -> None:
            self._text = text

        def addButton(self, label: str, role) -> object:
            btn = (label, role)
            self._buttons.append(btn)
            return btn

        def setDefaultButton(self, btn) -> None:
            self._default = btn

        def setEscapeButton(self, _btn) -> None:
            pass

        def exec(self) -> int:
            captured_prompts.append((self._title, self._text))
            assert self._default == self._buttons[0]
            if choice_state["choice"] == "exclude":
                self._clicked = self._buttons[0]
            elif choice_state["choice"] == "fresh":
                self._clicked = self._buttons[1]
            else:
                self._clicked = self._buttons[2]
            return 0

        def clickedButton(self):
            return self._clicked

    return _FakeMsgBox


def test_analyze_resume_candidates_hash_pending_corrupt_and_truncated_csv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Validates hash matching, pending.csv merge, tab-delimited/truncated CSV errors, no TypeError."""
    missing_dir = tmp_path / "does_not_exist"
    empty_mgr = ResultsManager(
        "OrderEntry", str(tmp_path / "orders.xlsx"), str(missing_dir), create_dir=False
    )
    empty_analysis = empty_mgr.analyze_resume_candidates([2], [{"ID": "A"}])
    assert empty_analysis.done_rows == ()
    assert empty_analysis.read_errors == ()
    assert not missing_dir.exists()

    results_dir = tmp_path / "results"
    data_path = tmp_path / "orders.xlsx"
    rows = [
        {"ID": "A1"},  # row 2 -> Done in main csv
        {"ID": "A2"},  # row 3 -> Pending
        {"ID": "A3"},  # row 4 -> Failed in main csv, later Done in pending.csv!
        {"ID": "A4_EDITED"},  # row 5 -> was Done with "A4", hash changed
        {"ID": "A5"},  # row 6 -> Failed
        {"ID": "A6"},  # row 7 -> Running (crashed -> Interrupted)
    ]
    row_nums = [2, 3, 4, 5, 6, 7]

    mgr = ResultsManager("OrderEntry", str(data_path), str(results_dir))
    mgr.append_record(
        RowResultRecord(
            run_id="r1",
            row_number=2,
            row_hash=compute_row_hash(rows[0]),
            status="Done",
            finished_at="2026-12-26T18:01:00",
        )
    )
    mgr.append_record(
        RowResultRecord(
            run_id="r1",
            row_number=4,
            row_hash=compute_row_hash(rows[2]),
            status="Failed",
        )
    )
    mgr.append_record(
        RowResultRecord(
            run_id="r1",
            row_number=5,
            row_hash=compute_row_hash({"ID": "A4"}),
            status="Done",
            finished_at="2026-12-26T18:04:00",
        )
    )
    mgr.append_record(
        RowResultRecord(
            run_id="r1",
            row_number=6,
            row_hash=compute_row_hash(rows[4]),
            status="Failed",
        )
    )
    mgr.append_record(
        RowResultRecord(
            run_id="r1",
            row_number=7,
            row_hash=compute_row_hash(rows[5]),
            status="Running",
        )
    )
    # Write a newer Done record for row 4 into pending.csv (must override Failed in main csv)
    mgr.defer_record(
        RowResultRecord(
            run_id="r2",
            row_number=4,
            row_hash=compute_row_hash(rows[2]),
            status="Done",
            finished_at="2026-12-26T18:05:30",
        )
    )

    reader_mgr = ResultsManager("OrderEntry", str(data_path), str(results_dir), create_dir=False)
    analysis = reader_mgr.analyze_resume_candidates(row_nums, rows)
    assert analysis.done_rows == (2, 4)
    assert analysis.changed_done_rows == (5,)
    assert analysis.unresolved_rows == (6, 7)
    assert analysis.latest_finished_at == "2026-12-26T18:05:30"
    assert analysis.read_errors == ()

    # Tab-delimited CSV (missing required comma-separated columns) surfaces in read_errors
    tab_dir = tmp_path / "tab_results"
    tab_mgr = ResultsManager("TabMacro", str(data_path), str(tab_dir))
    Path(tab_mgr.csv_path).write_text("run_id\trow_number\trow_hash\tstatus\nr1\t2\tabc\tDone\n", encoding="utf-8")
    tab_analysis = tab_mgr.analyze_resume_candidates(row_nums, rows)
    assert tab_analysis.done_rows == ()
    assert len(tab_analysis.read_errors) == 1
    assert "missing required columns" in tab_analysis.read_errors[0]

    # Truncated line ("r2" only -> None fields) must NOT raise TypeError and must report read_errors
    trunc_dir = tmp_path / "trunc_results"
    trunc_mgr = ResultsManager("TruncMacro", str(data_path), str(trunc_dir))
    Path(trunc_mgr.csv_path).write_text(
        "run_id,row_number,row_hash,status\n"
        f"r1,2,{compute_row_hash(rows[0])},Done\n"
        "r2\n",
        encoding="utf-8",
    )
    assert trunc_mgr.load_latest_row_statuses()[2].status == "Done"  # No TypeError
    trunc_analysis = trunc_mgr.analyze_resume_candidates(row_nums, rows)
    assert trunc_analysis.done_rows == (2,)
    assert len(trunc_analysis.read_errors) == 1

    # Locked / csv.Error CSVs surface in read_errors AND load_latest_row_statuses() never crashes
    monkeypatch.setattr(
        ResultsManager,
        "_load_statuses",
        staticmethod(lambda *_a, **_kw: (_ for _ in ()).throw(PermissionError("locked by Excel"))),
    )
    locked_analysis = reader_mgr.analyze_resume_candidates(row_nums, rows)
    assert len(locked_analysis.read_errors) == 2
    assert all("locked by Excel" in err for err in locked_analysis.read_errors)

    import csv as _csv_mod

    monkeypatch.setattr(
        ResultsManager,
        "_load_statuses",
        staticmethod(lambda *_a, **_kw: (_ for _ in ()).throw(_csv_mod.Error("field larger than limit"))),
    )
    assert reader_mgr.load_latest_row_statuses() == {}
    csv_err_analysis = reader_mgr.analyze_resume_candidates(row_nums, rows)
    assert len(csv_err_analysis.read_errors) == 2


def test_preflight_scheduler_single_row_macro_switch_and_changed_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot
) -> None:
    """Covers P0/P1/P2 flows: 1-row test keeps prompt, Fresh+Cancel reprompts on Scheduler,
    Macro A->B resets statuses, changed-only confirms, single-row warns on Done."""
    lib_dir = tmp_path / "lib"
    results_dir = tmp_path / "results"
    xlsx_path = tmp_path / "orders.xlsx"
    _write_xlsx(
        xlsx_path,
        [
            ["ID"],
            ["A1"],  # row 2 -> Done
            ["A2"],  # row 3 -> Pending
            ["A3"],  # row 4 -> Done
            ["A4_CHANGED"],  # row 5 -> Done previously with "A4"
            ["A5"],  # row 6 -> Failed
        ],
    )

    mgr = ResultsManager("InvoiceMacro", str(xlsx_path), str(results_dir))
    for r_num, val, st, ts in (
        (2, "A1", "Done", "2026-12-26T18:03:10"),
        (4, "A3", "Done", "2026-12-26T18:05:22"),
        (5, "A4", "Done", "2026-12-26T18:06:00"),
        (6, "A5", "Failed", ""),
    ):
        mgr.append_record(
            RowResultRecord(
                run_id="r1",
                row_number=r_num,
                row_hash=compute_row_hash({"ID": val}),
                status=st,
                finished_at=ts,
            )
        )

    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {
            "auto_check_updates": False,
            "language": "ko",
            "theme": "dark",
            "results_dir": str(results_dir),
        },
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)

    win = MainWindow(library_dir=str(lib_dir))
    qtbot.addWidget(win)
    macro_a_path = lib_dir / "InvoiceMacro.swm"
    macro_b_path = lib_dir / "OtherMacro.swm"
    save_package(
        Macro(name="InvoiceMacro", per_row=[ActionItem(type="wait", seconds=0.0)]),
        str(macro_a_path),
    )
    save_package(
        Macro(name="OtherMacro", per_row=[ActionItem(type="wait", seconds=0.0)]),
        str(macro_b_path),
    )
    win.load_macro_file(str(macro_a_path))
    assert win.data_panel.load_file(str(xlsx_path)) is True

    # P1 #5: Test 1 Row & Run Only This Row warn when target row is Done in history (default No)
    done_warns: list[str] = []
    started_opts: list[dict] = []
    win.data_panel.table.setCurrentCell(0, 0)  # Row 2 (Done in history)
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.question",
            lambda _p, title, *_a, **_kw: (
                done_warns.append(title),
                QMessageBox.StandardButton.No,
            )[1],
        )
        mp.setattr(win, "_start_execution", lambda opts: started_opts.append(opts))
        win._on_test_1_row_clicked()
        win._on_run_only_row(2)
    assert done_warns == [Strings.SINGLE_ROW_DONE_TITLE, Strings.SINGLE_ROW_DONE_TITLE]
    assert started_opts == []

    # P0 #1: After running a single row (on_engine_run_finished), full Run STILL prompts for remaining Done rows!
    win.data_panel.update_row_status(3, "Done")
    win._on_engine_run_finished(
        RunSummary(
            run_id="t1",
            macro_name="InvoiceMacro",
            started_at="",
            finished_at="",
            duration_sec=0.1,
            total_rows=1,
            done_count=1,
            failed_count=0,
            interrupted_count=0,
            skipped_count=0,
        )
    )
    win._execution_phase = "idle"
    win._is_running = False

    captured_prompts: list[tuple[str, str]] = []
    preflight_excluded: list[set[int]] = []
    scheduler_excluded: list[set[int]] = []
    choice_state = {"choice": "fresh"}
    preflight_accept = {"accept": False}

    class _FakePreflightDialog:
        Accepted = 1

        def __init__(self, **kwargs) -> None:
            preflight_excluded.append(set(kwargs.get("excluded_row_numbers") or ()))
            self.confirmed_opts = {"start_row": 1, "run_1_row": False}

        def exec(self) -> int:
            return self.Accepted if preflight_accept["accept"] else 0

    class _FakeSchedulerDialog:
        Accepted = 1

        def __init__(self, **kwargs) -> None:
            scheduler_excluded.append(set(kwargs.get("excluded_row_numbers") or ()))
            self.confirmed_opts = {}

        def exec(self) -> int:
            return 0

    fake_box = _make_fake_msgbox(choice_state, captured_prompts)
    with monkeypatch.context() as mp:
        mp.setattr(mw_mod, "QMessageBox", fake_box)
        mp.setattr(mw_mod, "PreflightDialog", _FakePreflightDialog)
        mp.setattr(mw_mod, "SchedulerDialog", _FakeSchedulerDialog)
        mp.setattr(win, "_start_execution", lambda opts: started_opts.append(opts))

        # P0 #1 + P2 #6: Full Run prompts (2 remaining Done rows: 2 & 4); choosing Fresh then
        # CANCELLING Preflight does NOT lock the decision AND leaves row 3 Done intact!
        choice_state["choice"] = "fresh"
        preflight_accept["accept"] = False
        win._show_preflight()
        assert len(captured_prompts) == 1
        assert preflight_excluded[-1] == set()
        assert win.data_panel.get_excluded_row_numbers() == {3}  # Untouched on cancel!

        # Opening Scheduler RIGHT AFTER calls REAL confirm_restore_completed_rows() and STILL prompts!
        # Restored rows must get their OWN per-row completion timestamps (not one shared timestamp)
        choice_state["choice"] = "exclude"
        win._open_scheduler()
        assert len(captured_prompts) == 2
        assert scheduler_excluded == [{2, 3, 4}]
        assert win.data_panel.get_excluded_row_numbers() == {2, 3, 4}
        details = win.data_panel.get_row_details()
        assert details[2]["timestamp"] == "2026-12-26 18:03"
        assert details[4]["timestamp"] == "2026-12-26 18:05"

        # P1 #2: Manual Skipped row survives [Run From Scratch] (fresh) + Accepted!
        win.data_panel.update_row_status(6, "Skipped")
        win._on_row_status_override(6, "Skipped")
        win._exec_coord.reset_history_prompt_state()
        win.data_panel.reset_row_statuses(row_numbers=[2, 4], only_done=True)
        choice_state["choice"] = "fresh"
        preflight_accept["accept"] = True
        started_opts.clear()
        win._show_preflight()
        assert preflight_excluded[-1] == {6}  # Skipped row 6 preserved even in Fresh!
        assert win.data_panel.get_row_statuses().get(6) == "Skipped"
        assert 3 not in win.data_panel.get_row_statuses()  # Done row 3 cleared on accepted Fresh
        assert len(started_opts) == 1

        # P1 #1 (R3): Preflight [Run 1 Row] passes run_1_row=True WITH end_row_index=len(rows)!
        # Only the 1 target non-Skipped row may be reset; manual Done on later rows & overrides stay intact.
        win.data_panel.restore_done_rows([2, 5])
        win._on_row_status_override(5, "Done")
        win.data_panel.update_row_status(6, "Skipped")
        one_row_opts = {
            "start_row": 1,
            "end_row_index": len(win._data_rows),
            "run_1_row": True,
            "reset_statuses": True,
            "reset_only_done": True,
        }
        win._exec_coord._apply_reset_statuses(one_row_opts)
        assert 2 not in win.data_panel.get_row_statuses()  # Row 2 (1st non-Skipped) cleared
        assert win.data_panel.get_row_statuses().get(5) == "Done"  # Row 5 manual Done preserved!
        assert win._row_status_overrides.get(5) == "Done"  # Row 5 override preserved!
        assert win.data_panel.get_row_statuses().get(6) == "Skipped"
        assert win._exec_coord._history_prompt_answered_key is None

        # P1 #1: Partial-range reset_statuses resets ONLY the selected slice and unlocks history key
        win.data_panel.restore_done_rows([2, 3, 4])
        win._exec_coord._history_prompt_answered_key = win._exec_coord._current_history_key()
        partial_opts = {"start_row": 2, "end_row_index": 2, "reset_statuses": True}
        win._exec_coord._apply_reset_statuses(partial_opts)
        assert win.data_panel.get_excluded_row_numbers() == {2, 4, 5, 6}  # Row 3 cleared; others kept!
        assert win._exec_coord._history_prompt_answered_key is None

        # P1 #2 + P2 #3: Switching Macro A -> Macro B gives B a clean slate; returning B -> A restores A's Skipped/Done!
        # Lock answered key before leaving A so the test genuinely verifies answered key is NOT cached/restored.
        win._exec_coord._history_prompt_answered_key = win._exec_coord._current_history_key()
        win.load_macro_file(str(macro_b_path))
        assert win.data_panel.get_excluded_row_numbers() == set()
        assert win._row_status_overrides == {}

        # P1 #4: When ALL past Done rows have changed hashes (0 matching, >=1 changed),
        # confirm dialog warns with default=No before opening Preflight
        changed_mgr = ResultsManager("OtherMacro", str(xlsx_path), str(results_dir))
        changed_mgr.append_record(
            RowResultRecord(
                run_id="r9",
                row_number=2,
                row_hash=compute_row_hash({"ID": "OLD_VALUE"}),
                status="Done",
            )
        )
        changed_prompts: list[str] = []
        mp.setattr(
            fake_box,
            "question",
            staticmethod(
                lambda _p, title, *_a, **_kw: (
                    changed_prompts.append(title),
                    QMessageBox.StandardButton.No,
                )[1]
            ),
        )
        preflight_before = len(preflight_excluded)
        win._show_preflight()
        assert changed_prompts == [Strings.RESUME_HISTORY_CHANGED_ONLY_TITLE]
        assert len(preflight_excluded) == preflight_before  # Blocked on No!

        # Returning Macro B -> Macro A restores A's manual Skipped row 6 and Done rows, AND
        # popping cache + resetting answered key ensures Save As C -> reopen A still prompts for new Done rows!
        win.load_macro_file(str(macro_a_path))
        assert win.data_panel.get_row_statuses().get(6) == "Skipped"
        assert win._row_status_overrides.get(6) == "Skipped"
        assert {2, 4, 6}.issubset(win.data_panel.get_excluded_row_numbers())
        assert win._exec_coord._history_prompt_answered_key is None

        # Simulate A -> complete row 3 in CSV -> Save As C -> reopen A: must NOT restore stale cache or skip prompt
        mgr.append_record(
            RowResultRecord(
                run_id="r_new",
                row_number=3,
                row_hash=compute_row_hash({"ID": "A2"}),
                status="Done",
                finished_at="2026-12-26T19:00:00",
            )
        )
        macro_c_path = lib_dir / "SavedCopyC.swm"
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(macro_c_path), "Stepwise Macro (*.swm)"),
        )
        assert win.save_current_macro_as() is True
        win.load_macro_file(str(macro_a_path))
        assert 6 not in win.data_panel.get_row_statuses()  # Stale cache popped, not re-applied
        prompts_before_reopen = len(captured_prompts)
        choice_state["choice"] = "cancel"
        assert win._exec_coord.confirm_restore_completed_rows() == "cancel"
        assert len(captured_prompts) == prompts_before_reopen + 1

    win._mark_saved()
    win.close()


def test_scheduler_start_row_updates_warning_and_cli_warns_on_done_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, qtbot
) -> None:
    """Scheduler updates re-exec warning dynamically with start_row; CLI prints Done warning."""
    results_dir = tmp_path / "results"
    xlsx_path = tmp_path / "batch.xlsx"
    _write_xlsx(xlsx_path, [["ID"], ["R1"], ["R2"], ["R3"]])
    macro = Macro(name="NightMacro", per_row=[ActionItem(type="wait", seconds=0.0)])

    # 1. SchedulerDialog: start_row 1 -> 2 Done rows in range; start_row 2 -> 1; start_row 3 -> 0
    with patch("stepwise.ui.scheduler_dialog.run_schedule_pre_arm_diagnostics", return_value=[]):
        dlg = SchedulerDialog(
            macro=macro,
            rows_data=[{"ID": "R1"}, {"ID": "R2"}, {"ID": "R3"}],
            row_numbers=[2, 3, 4],
            excluded_row_numbers={2, 3},
            row_statuses={2: "Done", 3: "Done", 4: "Pending"},
        )
        qtbot.addWidget(dlg)
        assert dlg.chk_reset_before_run.isChecked() is False
        dlg.chk_reset_before_run.setChecked(True)
        assert any(
            d.title == Strings.SCHEDULER_RESET_REEXEC_WARN.format(count=2)
            for d in dlg.diagnostics
        )
        dlg.spin_start_row.setValue(2)
        assert any(
            d.title == Strings.SCHEDULER_RESET_REEXEC_WARN.format(count=1)
            for d in dlg.diagnostics
        )
        dlg.spin_start_row.setValue(3)
        assert not any(
            d.detail == Strings.SCHEDULER_RESET_REEXEC_DETAIL for d in dlg.diagnostics
        )
        dlg.close()

    # 2. CLI prints Done-history warning before running
    macro_path = tmp_path / "night.swm"
    save_package(macro, str(macro_path))
    mgr = ResultsManager("NightMacro", str(xlsx_path), str(results_dir))
    mgr.append_record(
        RowResultRecord(
            run_id="r1",
            row_number=2,
            row_hash=compute_row_hash({"ID": "R1"}),
            status="Done",
        )
    )
    mgr.append_record(
        RowResultRecord(
            run_id="r1",
            row_number=3,
            row_hash=compute_row_hash({"ID": "R2_OLD"}),
            status="Done",
        )
    )

    monkeypatch.setattr(
        cli_mod,
        "GlobalHotkeyManager",
        lambda: SimpleNamespace(
            start=lambda: None, stop=lambda: None, register_hotkey=lambda *a, **k: 1
        ),
    )
    monkeypatch.setattr(
        cli_mod,
        "run_macro",
        lambda *_a, **_kw: RunSummary(
            run_id="c1",
            macro_name="NightMacro",
            started_at="",
            finished_at="",
            duration_sec=0.1,
            total_rows=3,
            done_count=3,
            failed_count=0,
            interrupted_count=0,
            skipped_count=0,
        ),
    )
    # Full CLI run warns about both 1 Done row AND 1 changed-value Done row
    monkeypatch.setattr(
        cli_mod.sys,
        "argv",
        [
            "stepwise-cli",
            "run",
            str(macro_path),
            "--data",
            str(xlsx_path),
            "--results-dir",
            str(results_dir),
            "--countdown",
            "0",
        ],
    )
    cli_mod.main()
    out_full = capsys.readouterr().out
    assert "1 row(s) already marked Done in previous results history" in out_full
    assert "1 previously Done row(s) changed values" in out_full

    # --run-1-row scopes history check to first row only (no warning about row 3's changed hash)
    monkeypatch.setattr(
        cli_mod.sys,
        "argv",
        [
            "stepwise-cli",
            "run",
            str(macro_path),
            "--data",
            str(xlsx_path),
            "--results-dir",
            str(results_dir),
            "--run-1-row",
            "--countdown",
            "0",
        ],
    )
    cli_mod.main()
    out_one = capsys.readouterr().out
    assert "1 row(s) already marked Done in previous results history" in out_one
    assert "changed values" not in out_one
