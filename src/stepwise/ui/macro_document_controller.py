"""Document, package I/O, collaborative lock, and Undo/Redo controller for MainWindow."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import tempfile
from typing import TYPE_CHECKING, Any, Literal

from PySide6.QtWidgets import QLineEdit, QTextEdit

from stepwise.core.models import DataSourceConfig, Macro
from stepwise.services.lock import LockConflictError, LockInfo
from stepwise.ui.macro_properties_dialog import MacroPropertiesDialog
from stepwise.ui.strings import Strings

if TYPE_CHECKING:
    from stepwise.core.models import ActionItem
    from stepwise.ui.main_window import MainWindow


def _is_readonly_fs_error(exc: BaseException) -> bool:
    if isinstance(exc, LockConflictError):
        return False
    return isinstance(exc, PermissionError) or (
        isinstance(exc, OSError) and exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS)
    )


def _file_sha256(path: str) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _file_fingerprint(path: str) -> tuple[str, str] | None:
    digest = _file_sha256(path)
    if digest is None:
        return None
    return (os.path.normcase(os.path.abspath(path)), digest)


class MacroDocumentController:
    """Manage macro lifecycle: Undo/Redo, locks, load/save, dirty tracking, and data state."""

    def __init__(self, window: MainWindow) -> None:
        self._win = window
        # Per-(macro_id, data_path, load_epoch) cache of manual/live row statuses so
        # switching Macro A -> B -> A preserves A's Skipped/Done markings without leaking into B.
        self._macro_row_states: dict[
            tuple[str, str, int],
            tuple[
                dict[int, str],
                dict[int, dict[str, str]],
                dict[int, str],
            ],
        ] = {}

    def _row_state_cache_key(
        self, macro_path: str | None, macro_name: str
    ) -> tuple[str, str, int] | None:
        w = self._win
        if not w._data_filepath or not w._data_rows:
            return None
        macro_id = (
            os.path.normcase(os.path.abspath(macro_path))
            if macro_path
            else f"unsaved:{macro_name}"
        )
        data_key = os.path.normcase(os.path.abspath(w._data_filepath))
        epoch = int(getattr(w.data_panel, "data_load_epoch", 0))
        return (macro_id, data_key, epoch)

    # --- Undo / Redo -----------------------------------------------------------

    def on_tree_macro_modified(self) -> None:
        w = self._win
        w._flush_property_undo()
        w._update_window_title()

    def sync_property_undo_baseline(self) -> None:
        w = self._win
        w._prop_undo_timer.stop()
        w._prop_edit_baseline = w._current_macro.to_dict()

    def flush_property_undo(self) -> None:
        w = self._win
        w._prop_undo_timer.stop()
        current = w._current_macro.to_dict()
        if w._prop_edit_baseline is not None and w._prop_edit_baseline != current:
            w._undo_stack.push(w._prop_edit_baseline)
        w._prop_edit_baseline = current

    def record_undo_state(self) -> None:
        w = self._win
        w._flush_property_undo()
        w._undo_stack.push(w._current_macro.to_dict())

    def restore_macro_from_snapshot(self, snapshot: dict[str, Any]) -> None:
        import copy

        w = self._win
        if hasattr(w, "overlay"):
            try:
                w.overlay.close()
            except Exception:
                pass
        w._prop_undo_timer.stop()
        prev_selected = w.action_tree._get_selected_action()
        prev_id = prev_selected.id if prev_selected else None
        live_data_source = (
            copy.deepcopy(w._current_macro.data_source) if w._data_filepath else None
        )
        w._current_macro = Macro.from_dict(snapshot)
        if live_data_source is not None:
            w._current_macro.data_source = live_data_source
        # Reset baseline BEFORE tree rebuild so action_selected -> flush cannot clobber redo.
        w._prop_edit_baseline = w._current_macro.to_dict()
        w.prop_panel.set_action(None)
        w.action_tree.load_macro(w._current_macro)
        if prev_id:
            w.action_tree.rebuild_tree(select_id=prev_id)
        w._prop_edit_baseline = w._current_macro.to_dict()
        w._update_window_title()

    def on_shortcut_undo(self) -> None:
        import stepwise.ui.main_window as mw_mod

        focus = mw_mod.QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit)):
            focus.undo()
            return
        self._win._undo_edit()

    def on_shortcut_redo(self) -> None:
        import stepwise.ui.main_window as mw_mod

        focus = mw_mod.QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit)):
            focus.redo()
            return
        self._win._redo_edit()

    def undo_edit(self) -> None:
        w = self._win
        if w._is_running:
            return
        w._flush_property_undo()
        prev_state = w._undo_stack.undo(w._current_macro.to_dict())
        if prev_state is None:
            w.status_bar.showMessage(Strings.NOTHING_TO_UNDO, 2000)
            return
        w._restore_macro_from_snapshot(prev_state)
        w.status_bar.showMessage(Strings.UNDO_DONE, 2000)

    def redo_edit(self) -> None:
        w = self._win
        if w._is_running:
            return
        w._flush_property_undo()
        next_state = w._undo_stack.redo(w._current_macro.to_dict())
        if next_state is None:
            w.status_bar.showMessage(Strings.NOTHING_TO_REDO, 2000)
            return
        w._restore_macro_from_snapshot(next_state)
        w.status_bar.showMessage(Strings.REDO_DONE, 2000)

    # --- Collaborative File Lock Lifecycle ------------------------------------

    def check_and_confirm_lock(self, swm_path: str, *, for_save: bool = False) -> bool:
        """Return True if path is free, owned by this session, or user confirms takeover."""
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not swm_path or not mw_mod.os.path.isfile(swm_path):
            return True
        is_locked, info, is_stale = mw_mod.check_lock_status(swm_path)
        if not is_locked or is_stale:
            return True
        if mw_mod.is_lock_owned_by(info, expected_token=w._lock_session_token):
            return True
        who = info.user if info else "Unknown"
        where = info.machine if info else "Unknown"
        tmpl = Strings.LOCK_SAVE_CONFLICT_MSG if for_save else Strings.LOCK_CONFLICT_MSG
        ans = mw_mod.QMessageBox.question(
            w,
            Strings.LOCK_CONFLICT_TITLE,
            tmpl.format(name=os.path.basename(swm_path), user=who, machine=where),
            mw_mod.QMessageBox.StandardButton.Yes | mw_mod.QMessageBox.StandardButton.No,
            mw_mod.QMessageBox.StandardButton.No,
        )
        return ans == mw_mod.QMessageBox.StandardButton.Yes

    def acquire_macro_lock(self, swm_path: str, *, prompt_on_conflict: bool = True) -> bool:
        """Acquire collaborative .lock file with session token. Returns False if cancelled or failed."""
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not swm_path or not mw_mod.os.path.isfile(swm_path):
            return True
        try:
            if prompt_on_conflict and not w._check_and_confirm_lock(swm_path):
                return False
            mw_mod.acquire_lock(swm_path, force=True, token=w._lock_session_token)
            w._locked_macro_path = swm_path
            w._current_macro_read_only = False
            w._lock_timer.start()
            return True
        except (OSError, TimeoutError) as exc:
            mw_mod.logger.warning("Could not acquire edit lock for %s: %s", swm_path, exc)
            mw_mod.QMessageBox.warning(
                w,
                Strings.LOCK_CONFLICT_TITLE,
                Strings.LOCK_ACQUIRE_FAILED.format(
                    name=os.path.basename(swm_path), error=exc
                ),
            )
            return False

    def _acquire_lock_for_load(
        self, swm_path: str, *, force: bool = False
    ) -> tuple[Literal["locked", "readonly", "failed", "cancelled"], LockInfo | None]:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not swm_path or not mw_mod.os.path.isfile(swm_path):
            return ("locked", None)

        prior_info: LockInfo | None = None
        if force:
            is_locked, info, is_stale = mw_mod.check_lock_status(swm_path)
            if (
                is_locked
                and not is_stale
                and info is not None
                and not mw_mod.is_lock_owned_by(info, expected_token=w._lock_session_token)
            ):
                prior_info = info

        try:
            mw_mod.acquire_lock(swm_path, force=force, token=w._lock_session_token)
            return ("locked", prior_info)
        except LockConflictError as conflict_exc:
            # Another session acquired the lock between our initial check and acquire_lock.
            if not w._check_and_confirm_lock(swm_path):
                return ("cancelled", None)
            takeover_prior = conflict_exc.info
            try:
                mw_mod.acquire_lock(swm_path, force=True, token=w._lock_session_token)
                return ("locked", takeover_prior)
            except (OSError, TimeoutError) as retry_exc:
                mw_mod.logger.warning(
                    "Could not acquire edit lock after takeover confirm for %s: %s",
                    swm_path,
                    retry_exc,
                )
                if _is_readonly_fs_error(retry_exc):
                    mw_mod.QMessageBox.warning(
                        w,
                        Strings.LOCK_READONLY_TITLE,
                        Strings.LOCK_READONLY_OPEN_MSG.format(
                            name=os.path.basename(swm_path), error=retry_exc
                        ),
                    )
                    return ("readonly", None)
                mw_mod.QMessageBox.warning(
                    w,
                    Strings.LOCK_CONFLICT_TITLE,
                    Strings.LOCK_ACQUIRE_FAILED.format(
                        name=os.path.basename(swm_path), error=retry_exc
                    ),
                )
                return ("failed", None)
        except (OSError, TimeoutError) as exc:
            mw_mod.logger.warning("Could not acquire edit lock for %s: %s", swm_path, exc)
            if _is_readonly_fs_error(exc):
                mw_mod.QMessageBox.warning(
                    w,
                    Strings.LOCK_READONLY_TITLE,
                    Strings.LOCK_READONLY_OPEN_MSG.format(
                        name=os.path.basename(swm_path), error=exc
                    ),
                )
                return ("readonly", None)
            mw_mod.QMessageBox.warning(
                w,
                Strings.LOCK_CONFLICT_TITLE,
                Strings.LOCK_ACQUIRE_FAILED.format(
                    name=os.path.basename(swm_path), error=exc
                ),
            )
            return ("failed", None)

    def release_macro_lock(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        w._lock_timer.stop()
        if w._locked_macro_path:
            mw_mod.release_lock(w._locked_macro_path, expected_token=w._lock_session_token)
            w._locked_macro_path = None

    def on_lock_heartbeat(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        path = w._locked_macro_path
        token = w._lock_session_token
        if not path or w._heartbeat_in_flight:
            return
        w._heartbeat_in_flight = True

        def _beat() -> str:
            return mw_mod.heartbeat_lock_status(path, expected_token=token)

        def _on_done(status: str) -> None:
            if status == "lost" and w._locked_macro_path == path:
                w._on_lock_lost(path)
            elif status == "transient_error":
                mw_mod.logger.warning(
                    "Transient lock heartbeat error for %s; will retry on next tick", path
                )

        def _on_finally() -> None:
            w._heartbeat_in_flight = False

        w._async_runner.run(
            _beat,
            on_success=_on_done,
            on_finally=_on_finally,
            name="StepwiseLockHeartbeat",
        )

    def on_lock_lost(self, path: str) -> None:
        w = self._win
        if w._locked_macro_path != path:
            return
        w._lock_timer.stop()
        w._locked_macro_path = None
        w.status_bar.showMessage(
            Strings.LOCK_LOST_NOTICE.format(name=os.path.basename(path)), 6000
        )

    def on_macro_renamed(self, old_path: str, new_path: str) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if w._current_macro_path and os.path.normcase(
            os.path.abspath(w._current_macro_path)
        ) == os.path.normcase(os.path.abspath(old_path)):
            was_dirty = w.is_dirty()
            prev_fp = w._loaded_file_fingerprint
            orig_pre_rename_hash = getattr(w.lib_panel, "_last_renamed_orig_sha256", None)
            external_changed_before_rename = bool(
                prev_fp is not None
                and orig_pre_rename_hash is not None
                and orig_pre_rename_hash != prev_fp[1]
            )
            w._release_macro_lock()
            w._current_macro_path = new_path
            if external_changed_before_rename and prev_fp is not None:
                # Preserve the pre-external-change hash under the new path so Save warns.
                w._loaded_file_fingerprint = (
                    os.path.normcase(os.path.abspath(new_path)),
                    prev_fp[1],
                )
            else:
                w._loaded_file_fingerprint = _file_fingerprint(new_path)
            try:
                with tempfile.TemporaryDirectory(prefix="stepwise_name_sync_") as tmp_dir:
                    disk_macro, _ = mw_mod.load_package(new_path, extract_dir=tmp_dir)
                    w._current_macro.name = disk_macro.name
            except Exception:
                w._current_macro.name = os.path.splitext(os.path.basename(new_path))[0]
            w._acquire_macro_lock(new_path, prompt_on_conflict=False)
            if was_dirty or external_changed_before_rename:
                w._update_window_title()
            else:
                w._mark_saved()
                w._prop_edit_baseline = w._current_macro.to_dict()

    def on_macro_deleted(self, deleted_path: str) -> None:
        w = self._win
        if w._current_macro_path and os.path.normcase(
            os.path.abspath(w._current_macro_path)
        ) == os.path.normcase(os.path.abspath(deleted_path)):
            w._release_macro_lock()
            w._current_macro_path = None
            w._current_macro_read_only = False
            w._loaded_file_fingerprint = None
            w._update_window_title()

    # --- Dirty Tracking, Load & Save ------------------------------------------

    def macro_snapshot_json(self) -> str:
        return json.dumps(self._win._current_macro.to_dict(), sort_keys=True)

    def mark_saved(self) -> None:
        w = self._win
        w._saved_snapshot = w._macro_snapshot_json()
        w._update_window_title()

    def is_dirty(self) -> bool:
        w = self._win
        return w._macro_snapshot_json() != w._saved_snapshot

    def is_pristine_macro(self) -> bool:
        """True for the untouched, never-saved macro Stepwise starts with."""
        w = self._win
        macro = w._current_macro
        return (
            w._current_macro_path is None
            and not (macro.setup or macro.per_row or macro.cleanup)
            and macro.name == Macro().name
        )

    def update_window_title(self) -> None:
        w = self._win
        dirty = w.is_dirty()
        if w._current_macro_path is None and not dirty:
            w.setWindowTitle(Strings.APP_TITLE)
            return
        title = f"{Strings.APP_TITLE} - {w._current_macro.name}"
        if w._current_macro_read_only:
            title = f"{title} {Strings.READONLY_BADGE}"
        w.setWindowTitle(f"{title} *" if dirty else title)

    def prompt_unsaved_changes(self) -> Any:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        return mw_mod.QMessageBox.question(
            w,
            Strings.UNSAVED_CHANGES_TITLE,
            Strings.UNSAVED_CHANGES_MSG.format(name=w._current_macro.name),
            mw_mod.QMessageBox.StandardButton.Save
            | mw_mod.QMessageBox.StandardButton.Discard
            | mw_mod.QMessageBox.StandardButton.Cancel,
            mw_mod.QMessageBox.StandardButton.Save,
        )

    def confirm_discard_changes(self) -> bool:
        """Return True when it is safe to replace or close the current macro."""
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not w.is_dirty():
            return True
        choice = w._prompt_unsaved_changes()
        if choice == mw_mod.QMessageBox.StandardButton.Save:
            return w.save_current_macro()
        return choice == mw_mod.QMessageBox.StandardButton.Discard

    def on_library_macro_selected(self, swm_path: str) -> None:
        w = self._win
        w._cancel_step_test()
        if w._is_running:
            w.lib_panel.select_path(w._current_macro_path, emit=False)
            return
        if not w._confirm_discard_changes():
            w.lib_panel.select_path(w._current_macro_path, emit=False)
            return
        w.load_macro_file(swm_path)

    def confirm_new_macro(self) -> bool:
        """Asked by the library before it writes a new macro file to disk."""
        w = self._win
        w._cancel_step_test()
        if w._is_running:
            return False
        return w._confirm_discard_changes()

    def on_macro_created(self, swm_path: str) -> None:
        self._win.load_macro_file(swm_path)

    def load_macro_file(self, swm_path: str) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        w._cancel_step_test()
        if w._is_running:
            return
        if not os.path.exists(swm_path):
            mw_mod.QMessageBox.critical(
                w,
                Strings.LOAD_ERROR_TITLE,
                Strings.LOAD_ERROR_MSG.format(error=f"Macro package not found: {swm_path}"),
            )
            w.lib_panel.select_path(w._current_macro_path, emit=False)
            return

        # 1. Confirm lock conflict & acquire lock BEFORE reading from disk so we never load stale content
        is_locked_now, existing_info, is_stale_now = mw_mod.check_lock_status(swm_path)
        needs_takeover = bool(
            is_locked_now
            and not is_stale_now
            and not mw_mod.is_lock_owned_by(existing_info, expected_token=w._lock_session_token)
        )
        if not w._check_and_confirm_lock(swm_path):
            w.lib_panel.select_path(w._current_macro_path, emit=False)
            return

        previous_path = w._current_macro_path
        previous_locked_path = w._locked_macro_path
        same_target = bool(
            previous_path
            and os.path.normcase(os.path.abspath(previous_path))
            == os.path.normcase(os.path.abspath(swm_path))
        )
        lock_state, prior_lock_info = self._acquire_lock_for_load(
            swm_path, force=needs_takeover
        )
        if lock_state in ("failed", "cancelled"):
            w.lib_panel.select_path(w._current_macro_path, emit=False)
            return

        # 2. Load package AFTER lock ownership is settled; verify fingerprint before & after read
        package_temp = tempfile.TemporaryDirectory(prefix="stepwise_pkg_")
        try:
            fp_before = _file_fingerprint(swm_path) if os.path.isfile(swm_path) else None
            macro, extract_dir = mw_mod.load_package(swm_path, extract_dir=package_temp.name)
            fp_after = _file_fingerprint(swm_path) if os.path.isfile(swm_path) else None
            if fp_before != fp_after and os.path.isfile(swm_path):
                # File changed mid-read by an external sync tool; reload once and keep
                # the pre-reload fingerprint so any further concurrent change fails safe.
                package_temp.cleanup()
                package_temp = tempfile.TemporaryDirectory(prefix="stepwise_pkg_")
                fp_reload_before = _file_fingerprint(swm_path)
                macro, extract_dir = mw_mod.load_package(swm_path, extract_dir=package_temp.name)
                fingerprint = fp_reload_before
            else:
                fingerprint = fp_after
        except Exception as e:
            package_temp.cleanup()
            if lock_state == "locked":
                if prior_lock_info is not None:
                    mw_mod.restore_lock(
                        swm_path,
                        prior_lock_info,
                        expected_current_token=w._lock_session_token,
                    )
                elif not (
                    previous_locked_path
                    and os.path.normcase(os.path.abspath(previous_locked_path))
                    == os.path.normcase(os.path.abspath(swm_path))
                ):
                    mw_mod.release_lock(swm_path, expected_token=w._lock_session_token)
            mw_mod.QMessageBox.critical(
                w, Strings.LOAD_ERROR_TITLE, Strings.LOAD_ERROR_MSG.format(error=e)
            )
            w.lib_panel.select_path(w._current_macro_path, emit=False)
            return

        # 3. Release previous document lock and commit lock/read-only state
        if (
            not same_target
            and previous_locked_path
            and os.path.normcase(os.path.abspath(previous_locked_path))
            != os.path.normcase(os.path.abspath(swm_path))
        ):
            mw_mod.release_lock(previous_locked_path, expected_token=w._lock_session_token)

        if lock_state == "locked" and os.path.isfile(swm_path):
            w._locked_macro_path = swm_path
            w._current_macro_read_only = False
            w._lock_timer.start()
        else:
            w._lock_timer.stop()
            w._locked_macro_path = None
            w._current_macro_read_only = lock_state == "readonly"

        previous_temp = w._package_temp
        w._package_temp = package_temp if extract_dir == package_temp.name else None
        w._package_dir = extract_dir
        w.prop_panel.set_package_dir(w._package_dir)
        if w._package_temp is None:
            package_temp.cleanup()
        if previous_temp:
            previous_temp.cleanup()
        if hasattr(w, "overlay"):
            w.overlay.close()
        w._prop_undo_timer.stop()
        w._undo_stack.clear()
        w.prop_panel.set_action(None)
        prev_macro_name = w._current_macro.name if w._current_macro else ""
        if not same_target and w._data_rows:
            prev_cache_key = self._row_state_cache_key(previous_path, prev_macro_name)
            if prev_cache_key is not None:
                self._macro_row_states[prev_cache_key] = (
                    w.data_panel.get_row_statuses(),
                    w.data_panel.get_row_details(),
                    dict(w._row_status_overrides),
                )

        w._current_macro = macro
        w._current_macro_path = swm_path
        w._loaded_file_fingerprint = fingerprint
        if not same_target:
            next_cache_key = self._row_state_cache_key(swm_path, macro.name)
            saved_state = self._macro_row_states.pop(next_cache_key, None) if next_cache_key else None
            if saved_state is not None:
                saved_statuses, saved_details, saved_overrides = saved_state
                w._row_status_overrides = dict(saved_overrides)
                if hasattr(w.data_panel, "restore_row_states"):
                    w.data_panel.restore_row_states(saved_statuses, saved_details)
            else:
                w._row_status_overrides.clear()
                if w._data_rows and hasattr(w.data_panel, "reset_all_statuses"):
                    w.data_panel.reset_all_statuses()
        if hasattr(w, "_exec_coord") and hasattr(w._exec_coord, "reset_history_prompt_state"):
            w._exec_coord.reset_history_prompt_state()
        w.action_tree.load_macro(macro)
        w.action_tree.set_data_row_count(len(w._data_rows))
        w._update_status_bar_screen_info()
        w._cancel_step_test()
        w._mark_saved()
        w._prop_edit_baseline = w._current_macro.to_dict()
        reconnect_opts: dict[str, object] | None = None
        if macro.data_source is not None:
            reconnect_opts = {
                "type": macro.data_source.type,
                "sheet": macro.data_source.sheet,
                "header_row": macro.data_source.header_row,
                "encoding": macro.data_source.encoding,
                "delimiter": macro.data_source.delimiter,
            }
        w.data_panel.set_default_source_options(reconnect_opts)
        w.data_panel.set_reconnect_hint(
            None if w._data_filepath else w._recent_data_file(swm_path),
            options=reconnect_opts,
        )
        w.lib_panel.select_path(swm_path, emit=False)
        w.status_bar.showMessage(Strings.STATUS_LOADED_MACRO.format(name=macro.name))

    def _save_macro_to_path(self, path: str) -> bool:
        """Shared save pipeline with lock conflict, external-edit guard, and state commit."""
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not w._check_and_confirm_lock(path, for_save=True):
            return False
        if w._loaded_file_fingerprint is not None and os.path.isfile(path):
            fp_path, fp_hash = w._loaded_file_fingerprint
            if os.path.normcase(os.path.abspath(path)) == fp_path:
                cur_hash = _file_sha256(path)
                if cur_hash is not None and cur_hash != fp_hash:
                    ans = mw_mod.QMessageBox.question(
                        w,
                        Strings.EXTERNAL_MODIFIED_TITLE,
                        Strings.EXTERNAL_MODIFIED_MSG.format(name=os.path.basename(path)),
                        mw_mod.QMessageBox.StandardButton.Yes
                        | mw_mod.QMessageBox.StandardButton.No,
                        mw_mod.QMessageBox.StandardButton.No,
                    )
                    if ans != mw_mod.QMessageBox.StandardButton.Yes:
                        return False
        try:
            macro_snapshot = mw_mod.copy.deepcopy(w._current_macro)
            image_files: dict[str, bytes] = {}
            for actions in (macro_snapshot.setup, macro_snapshot.per_row, macro_snapshot.cleanup):
                w._collect_package_images(actions, image_files)
            mw_mod.save_package(macro_snapshot, path, image_files=image_files)
        except Exception as e:
            mw_mod.QMessageBox.warning(
                w, Strings.SAVE_ERROR_TITLE, Strings.SAVE_ERROR.format(error=e)
            )
            return False

        if w._locked_macro_path and os.path.normcase(
            os.path.abspath(w._locked_macro_path)
        ) != os.path.normcase(os.path.abspath(path)):
            w._release_macro_lock()
        w._current_macro_path = path
        w._current_macro_read_only = False
        w.prop_panel.refresh_image_previews()
        w._loaded_file_fingerprint = _file_fingerprint(path)
        w._acquire_macro_lock(path, prompt_on_conflict=False)
        w._mark_saved()
        w._prop_edit_baseline = w._current_macro.to_dict()
        if w._data_filepath:
            w._remember_data_file(w._data_filepath)
        w.lib_panel.refresh_list()
        w.lib_panel.select_path(path, emit=False)
        w.status_bar.showMessage(
            Strings.STATUS_SAVED_MACRO.format(name=os.path.basename(w._current_macro_path))
        )
        return True

    def _require_swm_save_path(self, path: str, title: str) -> str | None:
        import stepwise.ui.main_window as mw_mod

        cleaned = path.strip()
        if not cleaned:
            return None
        ext = os.path.splitext(cleaned)[1].lower()
        if not ext:
            candidate = f"{cleaned}.swm"
            if os.path.exists(candidate):
                ans = mw_mod.QMessageBox.question(
                    self._win,
                    title,
                    Strings.SWM_OVERWRITE_CONFIRM_MSG.format(name=os.path.basename(candidate)),
                    mw_mod.QMessageBox.StandardButton.Yes
                    | mw_mod.QMessageBox.StandardButton.No,
                    mw_mod.QMessageBox.StandardButton.No,
                )
                if ans != mw_mod.QMessageBox.StandardButton.Yes:
                    return None
            return candidate
        if ext != ".swm":
            mw_mod.QMessageBox.warning(self._win, title, Strings.SWM_ONLY_SAVE_MSG)
            return None
        return cleaned

    def save_current_macro(self) -> bool:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        w._cancel_step_test()
        w._flush_property_undo()
        path = w._current_macro_path
        if not path or w._current_macro_read_only:
            chosen, _ = mw_mod.QFileDialog.getSaveFileName(
                w, Strings.SAVE_MACRO_DIALOG_TITLE, w._library_dir, "Stepwise Macro (*.swm)"
            )
            if not chosen:
                return False
            validated = self._require_swm_save_path(chosen, Strings.SAVE_MACRO_DIALOG_TITLE)
            if not validated:
                return False
            path = validated
        return self._save_macro_to_path(path)

    def save_current_macro_as(self) -> bool:
        """Save the active macro to a user-chosen .swm path and switch to it."""
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if w._is_running:
            return False
        w._cancel_step_test()
        w._flush_property_undo()
        default_dir = (
            os.path.dirname(w._current_macro_path)
            if w._current_macro_path
            else w._library_dir
        )
        chosen, _ = mw_mod.QFileDialog.getSaveFileName(
            w,
            Strings.MENU_SAVE_AS,
            default_dir,
            "Stepwise Macro (*.swm)",
        )
        if not chosen:
            return False
        path = self._require_swm_save_path(chosen, Strings.MENU_SAVE_AS)
        if not path:
            return False
        return self._save_macro_to_path(path)

    @staticmethod
    def _collect_images_from_dir(
        actions: list[ActionItem], base_dir: str, image_files: dict[str, bytes]
    ) -> None:
        import uuid

        for action in actions:
            for owner in (action, action.guard, action.verify):
                if owner is None or not owner.image:
                    continue
                reference = owner.image
                source = os.path.normpath(os.path.join(base_dir, reference))
                if not os.path.isfile(source):
                    raise FileNotFoundError(reference)
                entry = reference.replace("\\", "/")
                if os.path.isabs(reference) or ".." in entry.split("/"):
                    entry = f"images/{uuid.uuid5(uuid.NAMESPACE_URL, source).hex}_{os.path.basename(source)}"
                elif not entry.startswith("images/"):
                    entry = f"images/{entry}"
                owner.image = entry
                with open(source, "rb") as image_file:
                    image_files[entry] = image_file.read()
            MacroDocumentController._collect_images_from_dir(action.items, base_dir, image_files)

    def import_macro_file(self) -> str | None:
        """Import an external .swm or .json macro into the library directory and open it."""
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if w._is_running:
            return None
        w._cancel_step_test()
        if not w._confirm_discard_changes():
            return None
        src_path, _ = mw_mod.QFileDialog.getOpenFileName(
            w,
            Strings.IMPORT_MACRO_TITLE,
            "",
            "Stepwise Macro (*.swm *.json);;All Files (*)",
        )
        if not src_path:
            return None
        try:
            with tempfile.TemporaryDirectory(prefix="stepwise_import_check_") as tmp_dir:
                imported_macro, src_base_dir = mw_mod.load_package(src_path, extract_dir=tmp_dir)
                os.makedirs(w._library_dir, exist_ok=True)
                base_name = os.path.basename(src_path)
                stem, ext = os.path.splitext(base_name)
                if src_path.lower().endswith(".json"):
                    # Bundle .json macro + referenced images into a self-contained .swm package
                    image_files: dict[str, bytes] = {}
                    for actions in (
                        imported_macro.setup,
                        imported_macro.per_row,
                        imported_macro.cleanup,
                    ):
                        self._collect_images_from_dir(actions, src_base_dir, image_files)
                    dest_path = os.path.join(w._library_dir, f"{stem}.swm")
                    counter = 2
                    while os.path.exists(dest_path):
                        dest_path = os.path.join(w._library_dir, f"{stem}_{counter}.swm")
                        counter += 1
                    mw_mod.save_package(imported_macro, dest_path, image_files=image_files)
                else:
                    dest_path = os.path.join(w._library_dir, base_name)
                    if os.path.normcase(os.path.abspath(src_path)) != os.path.normcase(
                        os.path.abspath(dest_path)
                    ):
                        counter = 2
                        while os.path.exists(dest_path):
                            dest_path = os.path.join(w._library_dir, f"{stem}_{counter}{ext}")
                            counter += 1
                        shutil.copy2(src_path, dest_path)
        except Exception as exc:
            mw_mod.QMessageBox.warning(
                w, Strings.IMPORT_MACRO_TITLE, Strings.IMPORT_MACRO_FAILED.format(error=exc)
            )
            return None

        w.lib_panel.refresh_list()
        w.load_macro_file(dest_path)
        if not (
            w._current_macro_path
            and os.path.normcase(os.path.abspath(w._current_macro_path))
            == os.path.normcase(os.path.abspath(dest_path))
        ):
            return None
        w.status_bar.showMessage(
            Strings.IMPORT_MACRO_SUCCESS.format(name=os.path.basename(dest_path)), 5000
        )
        return dest_path

    def export_macro_file(self) -> bool:
        """Export a self-contained .swm package copy without changing the active file or lock."""
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if w._is_running:
            return False
        w._cancel_step_test()
        w._flush_property_undo()
        safe_stem = "".join(
            c if c.isalnum() or c in ("-", "_") else "_" for c in (w._current_macro.name or "macro")
        )
        default_dir = os.path.expanduser("~")
        default_path = os.path.join(default_dir, f"{safe_stem}.swm")
        chosen_dest, _ = mw_mod.QFileDialog.getSaveFileName(
            w,
            Strings.EXPORT_MACRO_TITLE,
            default_path,
            "Stepwise Macro (*.swm)",
        )
        if not chosen_dest:
            return False
        dest_path = self._require_swm_save_path(chosen_dest, Strings.EXPORT_MACRO_TITLE)
        if not dest_path:
            return False
        if w._current_macro_path and os.path.normcase(
            os.path.abspath(dest_path)
        ) == os.path.normcase(os.path.abspath(w._current_macro_path)):
            mw_mod.QMessageBox.warning(
                w, Strings.EXPORT_MACRO_TITLE, Strings.EXPORT_SAME_FILE_BLOCKED
            )
            return False
        if not w._check_and_confirm_lock(dest_path, for_save=True):
            return False
        try:
            macro_snapshot = mw_mod.copy.deepcopy(w._current_macro)
            image_files: dict[str, bytes] = {}
            for actions in (macro_snapshot.setup, macro_snapshot.per_row, macro_snapshot.cleanup):
                w._collect_package_images(actions, image_files)
            mw_mod.save_package(macro_snapshot, dest_path, image_files=image_files)
        except Exception as exc:
            mw_mod.QMessageBox.warning(
                w, Strings.SAVE_ERROR_TITLE, Strings.SAVE_ERROR.format(error=exc)
            )
            return False
        w.status_bar.showMessage(
            Strings.EXPORT_MACRO_SUCCESS.format(path=dest_path), 5000
        )
        return True

    def collect_package_images(
        self, actions: list[ActionItem], image_files: dict[str, bytes]
    ) -> None:
        self._collect_images_from_dir(actions, self._win._package_dir, image_files)

    # --- Data Binding & Macro Properties Dialog -------------------------------

    def on_data_loaded(
        self,
        filepath: str,
        headers: list[str],
        rows: list[dict[str, str]],
        row_nums: list[int] | None = None,
    ) -> None:
        w = self._win
        pristine = w._is_pristine_macro()
        w._data_filepath = filepath
        w._data_headers = headers
        w._data_rows = rows
        w._data_row_nums = (
            list(row_nums) if row_nums is not None else list(range(1, len(rows) + 1))
        )
        w._row_status_overrides.clear()
        sample_row = rows[0] if rows else {}
        w.prop_panel.update_variable_completions(headers, sample_row=sample_row)
        w.action_tree.set_data_row_count(len(rows))

        file_hint = os.path.basename(filepath)
        ext = os.path.splitext(filepath)[1].lower()
        src_type = "csv" if ext == ".csv" else "xlsx"
        opts = (
            w.data_panel.get_data_source_options()
            if hasattr(w, "data_panel") and hasattr(w.data_panel, "get_data_source_options")
            else {}
        )
        w._flush_property_undo()
        if w._current_macro.data_source is None:
            w._current_macro.data_source = DataSourceConfig(type=src_type)
        else:
            w._current_macro.data_source.type = src_type
        w._current_macro.data_source.file_hint = file_hint
        w._current_macro.data_source.sheet = (
            str(opts["sheet"]) if opts.get("sheet") else None
        )
        w._current_macro.data_source.header_row = int(opts.get("header_row") or 1)
        w._current_macro.data_source.encoding = (
            str(opts["encoding"]) if opts.get("encoding") else None
        )
        w._current_macro.data_source.delimiter = (
            str(opts["delimiter"]) if opts.get("delimiter") else None
        )
        w._prop_edit_baseline = w._current_macro.to_dict()
        if hasattr(w, "data_panel") and hasattr(w.data_panel, "set_default_source_options"):
            w.data_panel.set_default_source_options(
                {
                    "type": w._current_macro.data_source.type,
                    "sheet": w._current_macro.data_source.sheet,
                    "header_row": w._current_macro.data_source.header_row,
                    "encoding": w._current_macro.data_source.encoding,
                    "delimiter": w._current_macro.data_source.delimiter,
                }
            )
        w._remember_data_file(filepath)
        if pristine:
            w._mark_saved()
        else:
            w._update_window_title()
        w._update_run_button_text()
        w.status_bar.showMessage(
            Strings.STATUS_CONNECTED_DATA.format(file=file_hint, rows=len(rows))
        )

    @staticmethod
    def macro_key(swm_path: str) -> str:
        return os.path.normcase(os.path.abspath(swm_path))

    def remember_data_file(self, filepath: str) -> None:
        """Remember the last data file per saved macro (offered later as [Reconnect])."""
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not w._current_macro_path or not os.path.isabs(filepath):
            return
        recent = dict(w._user_settings.get("recent_data_files") or {})
        key = w._macro_key(w._current_macro_path)
        if recent.get(key) == filepath:
            return
        recent.pop(key, None)
        recent[key] = filepath
        w._user_settings["recent_data_files"] = dict(list(recent.items())[-30:])
        try:
            mw_mod.save_user_settings(w._user_settings)
        except OSError:
            pass

    def recent_data_file(self, swm_path: str) -> str | None:
        w = self._win
        recent = w._user_settings.get("recent_data_files") or {}
        path = recent.get(w._macro_key(swm_path)) if isinstance(recent, dict) else None
        return path if isinstance(path, str) and os.path.isfile(path) else None

    def open_macro_properties(self) -> None:
        w = self._win
        if w._is_running:
            return
        w._cancel_step_test()
        w._flush_property_undo()
        prev_snapshot = w._current_macro.to_dict()
        dlg = MacroPropertiesDialog(w._current_macro, parent=w)
        if dlg.exec() == MacroPropertiesDialog.DialogCode.Accepted:
            if w._current_macro.to_dict() != prev_snapshot:
                w._undo_stack.push(prev_snapshot)
                w._sync_property_undo_baseline()
                w._update_window_title()
                w.status_bar.showMessage(Strings.MACRO_PROPS_SAVED, 3000)
