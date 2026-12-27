"""Execution orchestration controller for preflight, worker lifecycle, hotkeys, and summaries."""

from __future__ import annotations

import os
import uuid
from typing import TYPE_CHECKING, Any

from stepwise.engine.errors import StepFailure
from stepwise.engine.preflight import run_preflight_checks
from stepwise.engine.results import ResultsManager
from stepwise.engine.runner import ExecutionCallbacks, RunSummary
from stepwise.engine.timing import ExecutionController, SpeedMode
from stepwise.services.input_win import VK_MAP
from stepwise.services.jiggler import safe_jiggler_interval
from stepwise.ui.execution_helpers import (
    find_step_click_target,
    macro_uses_reserved_hotkey,
    sanitize_webhook_error_details,
)
from stepwise.ui.preflight_dialog import localize_issue
from stepwise.ui.strings import Strings, format_status_display, normalize_status_code

if TYPE_CHECKING:
    import threading

    from stepwise.ui.main_window import MainWindow


class ExecutionCoordinator:
    """Coordinate run launch, background worker events, floating panel, retry, and webhooks."""

    def __init__(self, window: MainWindow) -> None:
        self._win = window
        self._history_prompt_answered_key: tuple[str, str, int] | None = None

    def reset_history_prompt_state(self) -> None:
        """Clear cached history-prompt decision (e.g. when switching macros)."""
        self._history_prompt_answered_key = None

    @staticmethod
    def _format_history_timestamp(raw_ts: str) -> str:
        if not raw_ts:
            return ""
        cleaned = raw_ts.replace("T", " ").split(".")[0]
        return cleaned[:16] if len(cleaned) >= 16 else cleaned

    def _current_history_key(self) -> tuple[str, str, int] | None:
        w = self._win
        if not w._data_filepath or not w._data_rows:
            return None
        epoch = getattr(w.data_panel, "data_load_epoch", 0)
        return (
            w._current_macro.name,
            os.path.normcase(os.path.abspath(w._data_filepath)),
            int(epoch),
        )

    def _confirm_single_row_not_done(self, row_num: int, row_data: dict[str, Any]) -> bool:
        """Warn with default=No before re-running a single row that is already Done."""
        import stepwise.ui.main_window as mw_mod

        w = self._win
        current_statuses = w.data_panel.get_row_statuses()
        is_done = normalize_status_code(current_statuses.get(row_num, "Pending")) == "Done"
        changed_only = False

        if not is_done and w._data_filepath and row_num not in w._row_status_overrides:
            results_dir = str(
                w._user_settings.get("results_dir") or mw_mod.default_results_directory()
            )
            res_mgr = ResultsManager(
                w._current_macro.name,
                w._data_filepath,
                results_dir=results_dir,
                create_dir=False,
            )
            analysis = res_mgr.analyze_resume_candidates([row_num], [row_data])
            if analysis.read_errors:
                ans = mw_mod.QMessageBox.question(
                    w,
                    Strings.RESUME_HISTORY_READ_ERR_TITLE,
                    Strings.RESUME_HISTORY_READ_ERR_MSG.format(error=analysis.read_errors[0]),
                    mw_mod.QMessageBox.StandardButton.Yes
                    | mw_mod.QMessageBox.StandardButton.No,
                    mw_mod.QMessageBox.StandardButton.No,
                )
                if ans != mw_mod.QMessageBox.StandardButton.Yes:
                    return False
            if row_num in analysis.done_rows:
                is_done = True
            elif row_num in analysis.changed_done_rows:
                changed_only = True

        if is_done:
            ans = mw_mod.QMessageBox.question(
                w,
                Strings.SINGLE_ROW_DONE_TITLE,
                Strings.SINGLE_ROW_DONE_MSG.format(row=row_num),
                mw_mod.QMessageBox.StandardButton.Yes | mw_mod.QMessageBox.StandardButton.No,
                mw_mod.QMessageBox.StandardButton.No,
            )
            return ans == mw_mod.QMessageBox.StandardButton.Yes
        if changed_only:
            ans = mw_mod.QMessageBox.question(
                w,
                Strings.RESUME_HISTORY_CHANGED_ONLY_TITLE,
                Strings.RESUME_HISTORY_CHANGED_ONLY_MSG.format(count=1),
                mw_mod.QMessageBox.StandardButton.Yes | mw_mod.QMessageBox.StandardButton.No,
                mw_mod.QMessageBox.StandardButton.No,
            )
            return ans == mw_mod.QMessageBox.StandardButton.Yes
        return True

    def confirm_restore_completed_rows(self) -> str:
        """Check persisted results before preflight/scheduler and ask to exclude Done rows.

        Returns one of: ``'proceed'``, ``'restored'``, ``'fresh'``, or ``'cancel'``.
        ``'fresh'`` is NOT cached until the user actually confirms execution/scheduling.
        """
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not w._data_filepath or not w._data_rows:
            return "proceed"
        key = self._current_history_key()
        if key is not None and self._history_prompt_answered_key == key:
            return "proceed"

        results_dir = str(
            w._user_settings.get("results_dir") or mw_mod.default_results_directory()
        )
        res_mgr = ResultsManager(
            w._current_macro.name,
            w._data_filepath,
            results_dir=results_dir,
            create_dir=False,
        )
        analysis = res_mgr.analyze_resume_candidates(w._data_row_nums, w._data_rows)

        if analysis.read_errors:
            ans = mw_mod.QMessageBox.question(
                w,
                Strings.RESUME_HISTORY_READ_ERR_TITLE,
                Strings.RESUME_HISTORY_READ_ERR_MSG.format(error=analysis.read_errors[0]),
                mw_mod.QMessageBox.StandardButton.Yes | mw_mod.QMessageBox.StandardButton.No,
                mw_mod.QMessageBox.StandardButton.No,
            )
            if ans != mw_mod.QMessageBox.StandardButton.Yes:
                return "cancel"

        current_statuses = w.data_panel.get_row_statuses()
        restorable_done = [
            r_num
            for r_num in analysis.done_rows
            if normalize_status_code(current_statuses.get(r_num, "Pending")) != "Done"
            and r_num not in w._row_status_overrides
        ]
        changed_done_pending = [
            r_num
            for r_num in analysis.changed_done_rows
            if normalize_status_code(current_statuses.get(r_num, "Pending")) != "Done"
            and r_num not in w._row_status_overrides
        ]
        if not restorable_done:
            if changed_done_pending:
                ans = mw_mod.QMessageBox.question(
                    w,
                    Strings.RESUME_HISTORY_CHANGED_ONLY_TITLE,
                    Strings.RESUME_HISTORY_CHANGED_ONLY_MSG.format(
                        count=len(changed_done_pending)
                    ),
                    mw_mod.QMessageBox.StandardButton.Yes
                    | mw_mod.QMessageBox.StandardButton.No,
                    mw_mod.QMessageBox.StandardButton.No,
                )
                if ans != mw_mod.QMessageBox.StandardButton.Yes:
                    return "cancel"
            return "proceed"

        ts_label = self._format_history_timestamp(analysis.latest_finished_at)
        if ts_label:
            lines = [
                Strings.RESUME_HISTORY_MSG.format(
                    count=len(restorable_done),
                    last_run=ts_label,
                )
            ]
        else:
            lines = [Strings.RESUME_HISTORY_MSG_NO_TS.format(count=len(restorable_done))]
        if analysis.changed_done_rows:
            lines.append(
                Strings.RESUME_HISTORY_CHANGED_NOTE.format(count=len(analysis.changed_done_rows))
            )
        if analysis.unresolved_rows:
            lines.append(
                Strings.RESUME_HISTORY_UNRESOLVED_NOTE.format(count=len(analysis.unresolved_rows))
            )

        box = mw_mod.QMessageBox(w)
        box.setIcon(mw_mod.QMessageBox.Icon.Question)
        box.setWindowTitle(Strings.RESUME_HISTORY_TITLE)
        box.setText("\n".join(lines))
        btn_restore = box.addButton(
            Strings.RESUME_HISTORY_BTN_EXCLUDE, mw_mod.QMessageBox.ButtonRole.AcceptRole
        )
        btn_fresh = box.addButton(
            Strings.RESUME_HISTORY_BTN_FRESH, mw_mod.QMessageBox.ButtonRole.DestructiveRole
        )
        btn_cancel = box.addButton(Strings.CANCEL, mw_mod.QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_restore)
        box.setEscapeButton(btn_cancel)
        box.exec()

        clicked = box.clickedButton()
        if clicked is btn_restore:
            row_ts_map = {
                r_num: self._format_history_timestamp(ts)
                for r_num, ts in analysis.done_timestamps
                if ts
            }
            w.data_panel.restore_done_rows(restorable_done, row_timestamps=row_ts_map)
            self._history_prompt_answered_key = key
            return "restored"
        if clicked is btn_fresh:
            return "fresh"
        return "cancel"

    def _non_done_row_view(self) -> tuple[set[int], dict[int, str]]:
        """Return (excluded_rows, row_statuses) with Done cleared while preserving Skipped/etc."""
        raw_statuses = self._win.data_panel.get_row_statuses()
        filtered_statuses = {
            r_num: status
            for r_num, status in raw_statuses.items()
            if normalize_status_code(status) != "Done"
        }
        excluded = {
            r_num
            for r_num, status in filtered_statuses.items()
            if normalize_status_code(status) == "Skipped"
        }
        return excluded, filtered_statuses

    def _is_full_range_run(self, opts: dict[str, Any]) -> bool:
        w = self._win
        total = len(w._data_rows)
        if total == 0:
            return True
        if opts.get("run_1_row") or "custom_rows" in opts or "custom_row_nums" in opts:
            return False
        start = int(opts.get("start_row", 1) or 1)
        end = opts.get("end_row_index")
        return start <= 1 and (end is None or int(end) >= total)

    def _selected_range_row_numbers(
        self, opts: dict[str, Any], *, only_done: bool = False
    ) -> list[int]:
        w = self._win
        if "custom_row_nums" in opts:
            nums = list(opts["custom_row_nums"])
            return nums[:1] if opts.get("run_1_row") else nums
        total = len(w._data_row_nums)
        if total == 0:
            return []
        raw_start = max(0, int(opts.get("start_row", 1) or 1) - 1)
        if opts.get("end_row_index") is not None:
            raw_end = min(total, int(opts["end_row_index"]))
        else:
            raw_end = total
        candidates = list(w._data_row_nums[raw_start:raw_end])
        if opts.get("run_1_row"):
            if only_done:
                statuses = w.data_panel.get_row_statuses()
                for r_num in candidates:
                    if normalize_status_code(statuses.get(r_num, "Pending")) != "Skipped":
                        return [r_num]
                return []
            return candidates[:1]
        return candidates

    def _apply_reset_statuses(self, opts: dict[str, Any]) -> None:
        """Apply reset_statuses scoped to the run's target range; lock history key only on full run."""
        w = self._win
        do_reset = bool(opts.pop("reset_statuses", False))
        only_done = bool(opts.pop("reset_only_done", False))
        if not do_reset:
            return
        if self._is_full_range_run(opts):
            if only_done:
                w.data_panel.reset_row_statuses(only_done=True)
                w._row_status_overrides = {
                    k: v
                    for k, v in w._row_status_overrides.items()
                    if normalize_status_code(v) != "Done"
                }
            else:
                w.data_panel.reset_all_statuses()
                w._row_status_overrides.clear()
            self._history_prompt_answered_key = self._current_history_key()
        else:
            target_nums = self._selected_range_row_numbers(opts, only_done=only_done)
            w.data_panel.reset_row_statuses(row_numbers=target_nums, only_done=only_done)
            for r_num in target_nums:
                if (
                    not only_done
                    or normalize_status_code(w._row_status_overrides.get(r_num, "")) == "Done"
                ):
                    w._row_status_overrides.pop(r_num, None)
            self._history_prompt_answered_key = None

    # --- Scheduling & Single-Row Execution Triggers ---------------------------

    def open_scheduler(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if w._is_running:
            return
        w._cancel_step_test()
        decision = self.confirm_restore_completed_rows()
        if decision == "cancel":
            return
        if decision == "fresh":
            sched_excluded, sched_statuses = self._non_done_row_view()
        else:
            sched_excluded = w.data_panel.get_excluded_row_numbers()
            sched_statuses = w.data_panel.get_row_statuses()
        dlg = mw_mod.SchedulerDialog(
            macro=w._current_macro,
            rows_data=w._data_rows,
            row_numbers=w._data_row_nums,
            package_dir=w._package_dir,
            data_file_path=w._data_filepath,
            results_dir=str(
                w._user_settings.get("results_dir") or mw_mod.default_results_directory()
            ),
            jiggler_enabled=bool(w._user_settings.get("anti_lock_jiggler_enabled", False)),
            jiggler_interval=safe_jiggler_interval(
                w._user_settings.get("anti_lock_jiggler_interval_sec"), default=45.0
            ),
            excluded_row_numbers=sched_excluded,
            row_statuses=sched_statuses,
            parent=w,
        )
        if dlg.exec() == mw_mod.SchedulerDialog.Accepted and dlg.confirmed_opts:
            if decision == "fresh":
                dlg.confirmed_opts = dict(dlg.confirmed_opts)
                if not dlg.confirmed_opts.get("reset_statuses"):
                    dlg.confirmed_opts["reset_statuses"] = True
                    dlg.confirmed_opts["reset_only_done"] = True
            w._start_execution(dlg.confirmed_opts)

    def on_row_status_override(self, row_num: int, new_status: str) -> None:
        w = self._win
        if row_num == -1:
            w._row_status_overrides.clear()
            self._history_prompt_answered_key = self._current_history_key()
            w.status_bar.showMessage(Strings.RESET_ALL_STATUSES, 3000)
            return
        w._row_status_overrides[row_num] = new_status
        w.status_bar.showMessage(
            Strings.STATUS_ROW_MARKED.format(
                row=row_num, status=format_status_display(new_status)
            )
        )

    def on_run_only_row(self, row_num: int) -> None:
        w = self._win
        if w._is_running:
            return
        try:
            row_idx = w._data_row_nums.index(row_num)
        except ValueError:
            w.status_bar.showMessage(Strings.STATUS_ROW_NOT_IN_DATA.format(row=row_num))
            return

        start_row = row_idx + 1
        raw_countdown = w._user_settings.get("countdown_seconds", 3.0)
        countdown = float(0.0 if raw_countdown is None else raw_countdown)
        opts: dict[str, Any] = {
            "start_row": start_row,
            "end_row_index": start_row,
            "speed": SpeedMode.NORMAL,
            "skip_setup": False,
            "skip_cleanup": False,
            "step_by_step": False,
            "run_1_row": True,
            "countdown_seconds": countdown,
        }
        if 0 <= row_idx < len(w._data_rows):
            if not self._confirm_single_row_not_done(row_num, w._data_rows[row_idx]):
                return
            opts["custom_rows"] = [w._data_rows[row_idx]]
            opts["custom_row_nums"] = [row_num]
        w._start_execution(opts)

    def update_run_button_text(self) -> None:
        w = self._win
        n = len(w._data_rows)
        if n:
            w.btn_run.setText(f"▶ {Strings.RUN} ({Strings.RUN_ROW_COUNT.format(n=n)})")
        else:
            w.btn_run.setText(f"▶ {Strings.RUN}")

    def on_test_1_row_clicked(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if w._is_running:
            return
        w._cancel_step_test()
        row_index = 0
        if w._data_rows:
            if len(w.data_panel._rows) == len(w._data_rows):
                visible_idx = w.data_panel.get_selected_visible_row_index()
                if visible_idx is None:
                    msg = (
                        Strings.TEST_1_ROW_SELECT_ROW
                        if w.data_panel.has_visible_rows()
                        else Strings.TEST_1_ROW_NO_VISIBLE
                    )
                    mw_mod.QMessageBox.information(w, Strings.TEST_1_ROW, msg)
                    return
                row_index = visible_idx
            else:
                selected = w.data_panel.table.currentRow()
                if 0 <= selected < len(w._data_rows):
                    row_index = selected
        rows = [w._data_rows[row_index]] if w._data_rows else None
        row_nums = [w._data_row_nums[row_index]] if w._data_rows else None
        blocking = [
            issue
            for issue in run_preflight_checks(
                macro=w._current_macro,
                rows_data=rows,
                row_numbers=row_nums,
                package_dir=w._package_dir,
                headers=w._data_headers,
            )
            if issue.is_error
        ]
        if blocking:
            details = "\n".join(f"• {localize_issue(issue)[0]}" for issue in blocking[:5])
            mw_mod.QMessageBox.warning(
                w,
                Strings.TEST_1_ROW_BLOCKED_TITLE,
                Strings.TEST_1_ROW_BLOCKED.format(issues=details),
            )
            return
        start_row = row_index + 1
        opts: dict[str, Any] = {
            "start_row": start_row,
            "end_row_index": start_row,
            "speed": SpeedMode.NORMAL,
            "skip_setup": False,
            "skip_cleanup": False,
            "step_by_step": False,
            "run_1_row": True,
            "countdown_seconds": float(w._user_settings.get("countdown_seconds", 3) or 0),
        }
        if rows and row_nums:
            if not self._confirm_single_row_not_done(row_nums[0], rows[0]):
                return
            opts["custom_rows"] = rows
            opts["custom_row_nums"] = row_nums
        w._start_execution(opts)

    # --- Preflight & Run Launch -----------------------------------------------

    def on_run_clicked(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if w._is_running:
            return
        w._cancel_step_test()
        w._is_running = True
        w._execution_phase = "preflight"
        try:
            w._show_preflight()
        finally:
            if w._execution_phase == "preflight":
                w._is_running = False
                w._execution_phase = "idle"
                if w._close_requested:
                    mw_mod.QTimer.singleShot(0, w.close)

    def show_preflight(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        decision = self.confirm_restore_completed_rows()
        if decision == "cancel":
            return
        if decision == "fresh":
            excluded_rows, row_statuses = self._non_done_row_view()
        else:
            excluded_rows = w.data_panel.get_excluded_row_numbers()
            row_statuses = w.data_panel.get_row_statuses()
        dlg = mw_mod.PreflightDialog(
            macro=w._current_macro,
            rows_data=w._data_rows,
            row_numbers=w._data_row_nums,
            headers=w._data_headers,
            package_dir=w._package_dir,
            data_file_path=w._data_filepath,
            results_dir=str(
                w._user_settings.get("results_dir") or mw_mod.default_results_directory()
            ),
            countdown_seconds=w._user_settings.get("countdown_seconds", 3),
            excluded_row_numbers=excluded_rows,
            excluded_count=len(excluded_rows),
            row_statuses=row_statuses,
            parent=w,
        )
        if dlg.exec() != mw_mod.PreflightDialog.Accepted:
            return
        if w._close_requested:
            return

        opts = getattr(dlg, "confirmed_opts", None)
        if not opts:
            speed = (
                SpeedMode.SLOW
                if dlg.rad_slow.isChecked()
                else (SpeedMode.VERY_SLOW if dlg.rad_veryslow.isChecked() else SpeedMode.NORMAL)
            )
            opts = {
                "start_row": dlg.spin_start_row.value(),
                "speed": speed,
                "skip_setup": dlg.chk_skip_setup.isChecked(),
                "skip_cleanup": dlg.chk_cleanup_checked(),
                "step_by_step": dlg.chk_step_by_step.isChecked(),
                "run_1_row": False,
            }
        w._is_running = False
        w._execution_phase = "idle"
        opts = dict(opts)
        if decision == "fresh" and not opts.get("reset_statuses"):
            opts["reset_statuses"] = True
            opts["reset_only_done"] = True
        self._apply_reset_statuses(opts)
        w._start_execution(opts)

    def show_info_dialog(self, title: str, text: str) -> None:
        import stepwise.ui.main_window as mw_mod

        mw_mod.QMessageBox.information(self._win, title, text)

    def start_execution(self, opts: dict[str, Any]) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if w._is_running or (w._worker_thread and w._worker_thread.is_alive()):
            return
        w._cancel_step_test()
        opts = dict(opts)
        self._apply_reset_statuses(opts)
        w._is_running = True
        w._execution_phase = "starting"
        w.data_panel.set_running(True)
        run_token = str(uuid.uuid4())
        w._run_token = run_token
        w._pending_summary = None
        try:
            macro_snapshot = mw_mod.copy.deepcopy(w._current_macro)
            total_data_len = len(w._data_rows)
            excluded_row_nums = w.data_panel.get_excluded_row_numbers()
            if "custom_rows" in opts and "custom_row_nums" in opts:
                rows_snapshot = mw_mod.copy.deepcopy(opts["custom_rows"])
                row_nums_snapshot = mw_mod.copy.deepcopy(opts["custom_row_nums"])
                start_row_idx = 0
                end_row_idx = None
            elif total_data_len > 0 and (excluded_row_nums or opts.get("run_1_row")):
                raw_start = max(0, opts.get("start_row", 1) - 1)
                if opts.get("end_row_index") is not None:
                    raw_end = min(total_data_len, int(opts["end_row_index"]))
                elif opts.get("run_1_row"):
                    raw_end = min(total_data_len, raw_start + 1)
                else:
                    raw_end = total_data_len

                sliced_rows = w._data_rows[raw_start:raw_end]
                sliced_nums = w._data_row_nums[raw_start:raw_end]

                final_rows = []
                final_nums = []
                for r_data, r_num in zip(sliced_rows, sliced_nums, strict=True):
                    if r_num not in excluded_row_nums:
                        final_rows.append(r_data)
                        final_nums.append(r_num)

                if opts.get("run_1_row", False):
                    final_rows = final_rows[:1]
                    final_nums = final_nums[:1]

                if not final_rows:
                    w._is_running = False
                    w._execution_phase = "idle"
                    w.data_panel.set_running(False)
                    if opts.get("scheduled"):
                        msg = Strings.ISSUE_ALL_ROWS_EXCLUDED
                        w.status_bar.showMessage(msg, 5000)
                        mw_mod.logger.warning("[Scheduled] %s", msg)
                        return

                    row_statuses = w.data_panel.get_row_statuses()
                    all_done = bool(sliced_nums) and all(
                        normalize_status_code(row_statuses.get(n, "")) == "Done"
                        for n in sliced_nums
                    )
                    if all_done:
                        reply = mw_mod.QMessageBox.question(
                            w,
                            Strings.PREFLIGHT_ALL_DONE_TITLE,
                            Strings.PREFLIGHT_ALL_DONE_MSG,
                            mw_mod.QMessageBox.StandardButton.Yes
                            | mw_mod.QMessageBox.StandardButton.No,
                            mw_mod.QMessageBox.StandardButton.Yes,
                        )
                        if reply == mw_mod.QMessageBox.StandardButton.Yes:
                            reset_targets = sliced_nums[:1] if opts.get("run_1_row") else sliced_nums
                            w.data_panel.reset_row_statuses(
                                row_numbers=reset_targets, only_done=True
                            )
                            for r_num in reset_targets:
                                w._row_status_overrides.pop(r_num, None)
                            if self._is_full_range_run(opts):
                                self._history_prompt_answered_key = self._current_history_key()
                            else:
                                self._history_prompt_answered_key = None
                            w._start_execution(opts)
                            return

                    w.status_bar.showMessage(Strings.ISSUE_ALL_ROWS_EXCLUDED, 5000)
                    w._show_info_dialog(
                        Strings.APP_TITLE,
                        f"{Strings.ISSUE_ALL_ROWS_EXCLUDED}\n{Strings.ISSUE_ALL_ROWS_EXCLUDED_DETAILS}",
                    )
                    return

                rows_snapshot = mw_mod.copy.deepcopy(final_rows)
                row_nums_snapshot = mw_mod.copy.deepcopy(final_nums)
                start_row_idx = 0
                end_row_idx = None
            else:
                rows_snapshot = mw_mod.copy.deepcopy(w._data_rows)
                row_nums_snapshot = mw_mod.copy.deepcopy(w._data_row_nums)
                end_row_index = opts.get("end_row_index")
                start_row_idx = max(0, opts.get("start_row", 1) - 1)
                end_row_idx = int(end_row_index) if end_row_index is not None else None
            opts = mw_mod.copy.deepcopy(opts)
            if opts.get("run_1_row") or (total_data_len > 0 and excluded_row_nums):
                opts["custom_row_nums"] = list(row_nums_snapshot)
                opts["custom_rows"] = list(rows_snapshot)
            w._last_run_opts = opts
            snapshot = mw_mod.ExecutionSnapshot(
                macro=macro_snapshot,
                rows=tuple(rows_snapshot),
                row_numbers=tuple(row_nums_snapshot),
                package_dir=w._package_dir,
                data_filepath=w._data_filepath,
                results_dir=str(
                    w._user_settings.get("results_dir") or mw_mod.default_results_directory()
                ),
                speed=opts.get("speed", SpeedMode.NORMAL),
                start_row_index=start_row_idx,
                end_row_index=end_row_idx,
                skip_setup=opts.get("skip_setup", False),
                skip_cleanup=opts.get("skip_cleanup", False),
                run_1_row=opts.get("run_1_row", False),
                countdown_seconds=float(opts.get("countdown_seconds", 0.0)),
                anti_lock_jiggler=opts.get(
                    "anti_lock_jiggler",
                    bool(w._user_settings.get("anti_lock_jiggler_enabled", False)),
                ),
                jiggler_interval_seconds=safe_jiggler_interval(
                    opts.get(
                        "jiggler_interval_seconds",
                        w._user_settings.get("anti_lock_jiggler_interval_sec"),
                    ),
                    default=45.0,
                ),
            )
        except Exception as e:
            w._teardown_runner()
            mw_mod.logger.exception("Failed to prepare execution snapshot: %s", e)
            if not opts.get("scheduled"):
                mw_mod.QMessageBox.warning(
                    w, Strings.RUN_ERROR_TITLE, Strings.SNAPSHOT_ERROR.format(error=e)
                )
            else:
                w.status_bar.showMessage(Strings.SNAPSHOT_ERROR.format(error=e), 5000)
            return

        controller = ExecutionController()
        w._controller = controller
        w._run_macro_snapshot = snapshot.macro
        w._run_done_count = 0
        w._run_failed_count = 0
        w.floating_panel.reset_state()
        if opts.get("step_by_step"):
            controller.enable_step_by_step(True)
            w.floating_panel.set_step_by_step(True)
        else:
            w.floating_panel.set_step_by_step(False)

        speed: SpeedMode = opts.get("speed", SpeedMode.NORMAL)
        w.floating_panel.set_speed_text(speed)

        bridge = w._bridge

        def emit_event(name: str, *args: Any) -> None:
            bridge.event.emit(run_token, name, args)

        try:
            w._hotkey_mgr = mw_mod.GlobalHotkeyManager()
            w._hotkey_mgr.start()
            vk_f12 = VK_MAP.get("f12", 0x7B)
            if not w._hotkey_mgr.register_hotkey(vk_f12, 0, callback=controller.stop):
                raise RuntimeError("F12 registration was unsuccessful")
        except Exception as e:
            w._teardown_runner()
            mw_mod.logger.exception("F12 hotkey registration failed: %s", e)
            if not opts.get("scheduled"):
                mw_mod.QMessageBox.warning(
                    w, Strings.RUN_ERROR_TITLE, Strings.F12_ERROR.format(error=e)
                )
            else:
                w.status_bar.showMessage(Strings.F12_ERROR.format(error=e), 5000)
            return

        if not macro_uses_reserved_hotkey(snapshot.macro, "f11"):
            try:
                vk_f11 = VK_MAP.get("f11", 0x7A)
                w._hotkey_mgr.register_hotkey(
                    vk_f11, 0, callback=lambda: emit_event("toggle_pause")
                )
            except Exception as e:
                mw_mod.logger.warning("Optional F11 pause/resume hotkey unavailable: %s", e)

        w.btn_run.setEnabled(False)
        w.btn_test_1_row.setEnabled(False)
        w.btn_pause.setEnabled(True)
        w.btn_stop.setEnabled(True)

        w.showMinimized()
        w.floating_panel.show()

        callbacks = ExecutionCallbacks(
            on_run_started=lambda r_id, tot: emit_event("run_started", r_id, tot),
            on_row_started=lambda r_num, data: emit_event("row_started", r_num, data),
            on_step_started=lambda s_id, lbl: emit_event("step_started", s_id, lbl),
            on_step_finished=lambda s_id, lbl: emit_event("step_finished", s_id, lbl),
            on_row_finished=lambda r_num, st: emit_event("row_finished", r_num, st),
            on_run_finished=lambda summ: emit_event("run_finished", summ),
            on_run_failed=lambda fail, shot: emit_event("run_failed", fail, shot),
        )

        def _worker() -> None:
            try:
                mw_mod.run_macro(
                    macro=snapshot.macro,
                    rows_data=snapshot.rows,
                    controller=controller,
                    callbacks=callbacks,
                    speed=snapshot.speed,
                    skip_setup=snapshot.skip_setup,
                    skip_cleanup=snapshot.skip_cleanup,
                    run_1_row=snapshot.run_1_row,
                    start_row_index=snapshot.start_row_index,
                    end_row_index=snapshot.end_row_index,
                    package_dir=snapshot.package_dir,
                    countdown_seconds=snapshot.countdown_seconds,
                    data_filepath=snapshot.data_filepath,
                    results_dir=snapshot.results_dir,
                    row_numbers=snapshot.row_numbers,
                    anti_lock_jiggler=snapshot.anti_lock_jiggler,
                    jiggler_interval_seconds=snapshot.jiggler_interval_seconds,
                )
            except Exception as e:
                print(f"Unhandled exception in macro runner: {e}")
                fail_summary = RunSummary(
                    run_id="error",
                    macro_name=snapshot.macro.name,
                    started_at="",
                    finished_at="",
                    duration_sec=0.0,
                    total_rows=0,
                    done_count=0,
                    failed_count=1,
                    interrupted_count=0,
                    skipped_count=0,
                    failure=StepFailure(message=f"Fatal runner failure: {e}"),
                )
                emit_event("run_finished", fail_summary)
            finally:
                emit_event("worker_finished")

        try:
            w._worker_thread = mw_mod.threading.Thread(target=_worker, daemon=True)
            w._execution_phase = "running"
            w._worker_thread.start()
        except Exception as e:
            w._teardown_runner()
            w.showNormal()
            mw_mod.logger.exception("Failed to start runner thread: %s", e)
            if not opts.get("scheduled"):
                mw_mod.QMessageBox.warning(
                    w, Strings.RUN_ERROR_TITLE, Strings.RUN_START_ERROR.format(error=e)
                )
            else:
                w.status_bar.showMessage(Strings.RUN_START_ERROR.format(error=e), 5000)

    # --- Runner Events, Completion & Retry ------------------------------------

    def on_runner_event(self, token: str, name: str, args: tuple[Any, ...]) -> None:
        w = self._win
        if token != w._run_token:
            return
        if name == "worker_finished":
            w._finish_worker(token)
        else:
            getattr(w, f"_on_engine_{name}")(*args)

    def finish_worker(self, token: str) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if token != w._run_token:
            return
        if w._worker_thread and w._worker_thread.is_alive():
            mw_mod.QTimer.singleShot(10, lambda: w._finish_worker(token))
            return
        summary = w._pending_summary
        w._teardown_runner()
        webhook_thread: threading.Thread | None = None
        if summary:
            webhook_thread = w._dispatch_run_webhook(summary)
        if w._close_requested and not (summary and summary.persistence_errors):
            if webhook_thread and webhook_thread.is_alive():
                webhook_thread.join(timeout=3.0)
            w.close()
            return
        w._close_requested = False
        w.showNormal()
        if (
            w._last_run_opts.get("scheduled")
            and w._last_run_opts.get("lock_after")
            and not (summary and summary.interrupted)
        ):
            from stepwise.services.power import lock_workstation

            lock_workstation()
        if summary:
            app = mw_mod.QApplication.instance()
            if app:
                mw_mod.QApplication.alert(w, 0)
            dlg = mw_mod.RunSummaryDialog(summary, parent=w)
            dlg.jump_to_step_requested.connect(w._jump_to_step)
            dlg.retry_failed_requested.connect(w._retry_failed_rows)
            dlg.exec()

    def dispatch_run_webhook(self, summary: RunSummary) -> threading.Thread | None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        try:
            settings = mw_mod.load_user_settings()
            if not settings.get("webhook_enabled"):
                return None
            webhook_url = str(settings.get("webhook_url", "")).strip()
            if not webhook_url:
                return None

            condition = str(settings.get("webhook_condition", "always"))
            macro_name = w._current_macro.name if w._current_macro else "Untitled Macro"

            if summary.interrupted:
                status = "Interrupted"
            elif summary.failed_row_numbers or summary.failure is not None or summary.failed_count > 0:
                status = "Failed"
            else:
                status = "Done"

            failed_rows = list(summary.failed_row_numbers) if summary.failed_row_numbers else []
            if (
                not failed_rows
                and summary.failure
                and getattr(summary.failure, "row_number", None) is not None
            ):
                failed_rows.append(summary.failure.row_number)

            error_details = sanitize_webhook_error_details(w.data_panel.get_row_details())

            from stepwise.services.notifier import send_run_summary_webhook_async

            t = send_run_summary_webhook_async(
                webhook_url=webhook_url,
                condition=condition,
                macro_name=macro_name,
                status=status,
                duration_sec=summary.duration_sec,
                total_rows=summary.total_rows,
                done_rows=summary.done_count,
                failed_rows=failed_rows,
                error_details=error_details,
            )
            w._webhook_thread = t
            return t
        except Exception as e:
            mw_mod.logger.error("Failed to trigger webhook notification: %s", e)
            return None

    def retry_failed_rows(self, failed_row_numbers: list[int] | None = None) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if failed_row_numbers is None:
            if w._pending_summary and getattr(w._pending_summary, "failed_row_numbers", None):
                failed_row_numbers = w._pending_summary.failed_row_numbers
            else:
                failed_row_numbers = w.data_panel.get_failed_row_numbers()

        if not failed_row_numbers:
            w.status_bar.showMessage(Strings.STATUS_NO_FAILED_RETRY)
            return

        first_fail = min(failed_row_numbers)
        prev = w._last_run_opts or {}
        prev_row_nums = prev.get("custom_row_nums")
        allowed = set(prev_row_nums) if prev_row_nums else None
        prev_end = None
        if allowed is None:
            if prev.get("run_1_row"):
                prev_end = prev.get("start_row", 1)
            else:
                prev_end = prev.get("end_row_index")
        retry_rows: list[dict[str, str]] = []
        retry_row_nums: list[int] = []
        excluded_rows = w.data_panel.get_excluded_row_numbers()
        for idx, r_num in enumerate(w._data_row_nums):
            if idx >= len(w._data_rows):
                break
            if prev_end is not None and idx >= int(prev_end):
                break
            if allowed is not None and r_num not in allowed:
                continue
            if r_num in excluded_rows:
                continue
            if r_num >= first_fail:
                retry_rows.append(w._data_rows[idx])
                retry_row_nums.append(r_num)

        if not retry_rows:
            return

        opts = mw_mod.copy.deepcopy(w._last_run_opts) if w._last_run_opts else {}
        opts.pop("scheduled", None)
        opts.pop("lock_after", None)
        opts.pop("end_row_index", None)
        opts.pop("reset_statuses", None)
        countdown = float(w._user_settings.get("countdown_seconds", 3) or 0)
        opts.update(
            {
                "start_row": 1,
                "run_1_row": False,
                "custom_rows": retry_rows,
                "custom_row_nums": retry_row_nums,
                "countdown_seconds": countdown,
            }
        )
        w.status_bar.showMessage(
            Strings.RETRY_FAILED_STATUS.format(
                count=len(retry_rows), row=retry_row_nums[0], sec=f"{countdown:g}"
            )
        )
        w._start_execution(opts)

    def jump_to_step(self, step_id: str) -> None:
        w = self._win
        w.action_tree.highlight_step(step_id, is_running=False, is_failed=True)
        for act in w._current_macro.all_actions():
            if act.id == step_id:
                w.prop_panel.set_action(act)
                break

    def pause_run(self) -> None:
        w = self._win
        if w._controller:
            w._controller.pause()
            w.floating_panel.set_paused(True)

    def resume_run(self) -> None:
        w = self._win
        if w._controller:
            w._controller.resume()
            w.floating_panel.set_paused(False)

    def on_engine_toggle_pause(self) -> None:
        w = self._win
        if not w._controller:
            return
        if w._controller.is_paused():
            w._resume_run()
        else:
            w._pause_run()

    def stop_run(self) -> None:
        w = self._win
        if w._controller:
            w._controller.stop()

    def next_step(self) -> None:
        w = self._win
        if w._controller:
            w._controller.step_next()

    def on_engine_run_started(self, run_id: str, total_rows: int) -> None:
        w = self._win
        w._run_total_rows = total_rows
        w._run_row_index = 0
        w._run_done_count = 0
        w._run_failed_count = 0
        w.floating_panel.update_progress(0, total_rows, Strings.RUN_PANEL_STARTING, 0, 0)

    def on_engine_row_started(self, row_num: int, row_data: dict) -> None:
        w = self._win
        w._run_current_row = row_num
        w._run_row_index += 1
        tot = max(1, w._run_total_rows)
        w.floating_panel.update_progress(
            w._run_row_index,
            tot,
            Strings.RUN_PANEL_EXECUTING_ROW.format(row=row_num),
            w._run_done_count,
            w._run_failed_count,
        )
        w.data_panel.update_row_status(row_num, Strings.STATUS_RUNNING)

    def on_engine_step_started(self, step_id: str, label: str) -> None:
        w = self._win
        w.floating_panel.lbl_step.setText(label or f"Step {step_id}")
        click_xy = find_step_click_target(w._run_macro_snapshot, step_id)
        if click_xy is not None:
            w.floating_panel.ensure_not_overlapping(
                click_xy[0], click_xy[1], is_physical=True
            )
        w.action_tree.highlight_step(step_id, is_running=True)

    def on_engine_step_finished(self, step_id: str, label: str) -> None:
        pass

    def on_engine_row_finished(self, row_num: int, status: str) -> None:
        from datetime import datetime

        w = self._win
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        w.data_panel.update_row_status(row_num, status, timestamp=ts)
        w.data_panel.record_row_detail(row_num, timestamp=ts)
        canonical = normalize_status_code(status)
        if canonical == "Done":
            w._run_done_count += 1
        elif canonical == "Failed":
            w._run_failed_count += 1
        tot = max(1, w._run_total_rows)
        w.floating_panel.update_progress(
            w._run_row_index,
            tot,
            w.floating_panel.lbl_step.text(),
            w._run_done_count,
            w._run_failed_count,
        )
        if w._run_current_row == row_num:
            w._run_current_row = None

    def on_engine_run_finished(self, summary: RunSummary) -> None:
        w = self._win
        w._pending_summary = summary
        if summary.persistence_errors:
            w._retained_summaries.append(summary)
        w._execution_phase = "finishing"

    def on_engine_run_failed(self, failure: StepFailure, screenshot_path: str | None) -> None:
        w = self._win
        if failure.step_id:
            w.action_tree.highlight_step(failure.step_id, is_running=False, is_failed=True)
        target_row = getattr(failure, "row_number", None)
        if target_row is None:
            target_row = w._run_current_row
        if target_row is not None:
            err_msg = (
                failure.message
                or str(
                    getattr(failure, "error", "")
                    or getattr(failure, "failure_type", "")
                    or ""
                )
            )
            w.data_panel.record_row_detail(target_row, reason=err_msg)

    def teardown_runner(self) -> None:
        w = self._win
        hotkey_mgr = w._hotkey_mgr
        w._hotkey_mgr = None
        try:
            if hotkey_mgr:
                hotkey_mgr.stop()
        except Exception as e:
            print(f"Warning: Could not stop global hotkey manager cleanly: {e}")
        finally:
            w._run_token = None
            w._controller = None
            w._worker_thread = None
            w._run_macro_snapshot = None
            w._is_running = False
            w._execution_phase = "idle"
            w.floating_panel.hide()
            w.data_panel.set_running(False)
            w.btn_run.setEnabled(True)
            w.btn_test_1_row.setEnabled(True)
            w.btn_pause.setEnabled(False)
            w.btn_stop.setEnabled(False)
