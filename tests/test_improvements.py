"""Comprehensive tests for v0.5.2 UI/UX, logic, collaboration, and architecture improvements."""

from __future__ import annotations

import ast
import os
import pathlib
import zipfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import openpyxl
import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from stepwise.core.errors import MacroSyntaxError, StepFailure
from stepwise.core.models import ActionItem, ImageCondition, Macro, MacroSettings
from stepwise.core.package import load_package, save_package
from stepwise.engine.preflight import PreflightIssue, run_preflight_checks
from stepwise.engine.runner import RunSummary, run_macro
from stepwise.services.lock import (
    acquire_lock,
    check_lock_status,
    get_lock_file_path,
    heartbeat_lock,
    release_lock,
)
from stepwise.services.schedule_diag import ScheduleDiagItem
from stepwise.ui.action_tree import ActionTreeWidget
from stepwise.ui.execution_helpers import (
    find_step_click_target,
    macro_uses_reserved_hotkey,
    sanitize_webhook_error_details,
)
from stepwise.ui.macro_library import MacroLibraryPanel
from stepwise.ui.macro_properties_dialog import MacroPropertiesDialog
from stepwise.ui.main_window import MainWindow
from stepwise.ui.properties_panel import PropertiesPanel
from stepwise.ui.run_panel import FloatingRunPanel
from stepwise.ui.run_summary import RunSummaryDialog
from stepwise.ui.scheduler_dialog import localize_schedule_diag
from stepwise.ui.settings_dialog import SettingsDialog
from stepwise.ui.strings import Strings, apply_language
from stepwise.ui.theme import apply_theme


@pytest.fixture(autouse=True)
def _restore_lang_and_theme(qapp: QApplication):
    yield
    apply_language("en")
    apply_theme(qapp, "dark")


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_macro_all_actions_and_jump_to_step(qapp: QApplication, tmp_path: pathlib.Path) -> None:
    child = ActionItem(id="step_child", type="type_text", text="hello")
    grp = ActionItem(id="grp_1", type="group", name="G1", items=[child])
    setup_act = ActionItem(id="step_setup", type="wait", seconds=0.5)
    macro = Macro(name="JumpTest", setup=[setup_act], per_row=[grp])

    assert [a.id for a in macro.all_actions(include_groups=True)] == [
        "step_setup",
        "grp_1",
        "step_child",
    ]
    assert [a.id for a in macro.all_actions(include_groups=False)] == [
        "step_setup",
        "step_child",
    ]

    win = MainWindow(library_dir=str(tmp_path))
    win._current_macro = macro
    win.action_tree.load_macro(macro)
    win._jump_to_step("step_child")
    assert win.prop_panel._current_action is child
    win.close()


def test_cli_supports_swm_and_xlsx(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from stepwise import cli

    swm_path = tmp_path / "sample.swm"
    macro = Macro(name="CLI SWM Macro", per_row=[ActionItem(type="wait", seconds=0.01)])
    save_package(macro, str(swm_path))

    xlsx_path = tmp_path / "data.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["Vendor", "Amount"])
    ws.append(["ACME", 1200])
    wb.save(str(xlsx_path))

    monkeypatch.setattr(cli.sys, "argv", ["stepwise", "run", str(swm_path), "--data", str(xlsx_path)])
    monkeypatch.setattr(cli, "load_user_settings", lambda: {"results_dir": str(tmp_path / "res")})
    monkeypatch.setattr(
        cli,
        "GlobalHotkeyManager",
        lambda: SimpleNamespace(
            start=lambda: None, stop=lambda: None, register_hotkey=lambda *a, **k: 1
        ),
    )

    captured: list[dict[str, object]] = []

    def _fake_run(**kwargs: object) -> object:
        captured.append(kwargs)
        return SimpleNamespace(
            run_id="r1",
            duration_sec=0.1,
            total_rows=1,
            done_count=1,
            failed_count=0,
            interrupted_count=0,
            failure=None,
            screenshot_path=None,
        )

    monkeypatch.setattr(cli, "run_macro", _fake_run)
    cli.main()

    assert len(captured) == 1
    assert captured[0]["macro"].name == "CLI SWM Macro"  # type: ignore[attr-defined]
    assert captured[0]["rows_data"] == [{"Vendor": "ACME", "Amount": "1200"}]
    assert captured[0]["row_numbers"] == [2]
    assert captured[0]["data_filepath"] == str(xlsx_path.resolve())


def test_package_zip_slip_blocked(tmp_path: pathlib.Path) -> None:
    bad_swm = tmp_path / "evil.swm"
    with zipfile.ZipFile(bad_swm, "w") as zf:
        zf.writestr("../escaped.txt", "boom")
        zf.writestr("macro.json", '{"schema_version": 1}')

    with pytest.raises(MacroSyntaxError):
        load_package(str(bad_swm), extract_dir=str(tmp_path / "out"))


def test_layer_dependencies_clean() -> None:
    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "stepwise"
    violations: list[str] = []
    for py in root.rglob("*.py"):
        rel = py.relative_to(root)
        layer = rel.parts[0] if len(rel.parts) > 1 else "root"
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mods: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module:
                mods.append(node.module)
            elif isinstance(node, ast.Import):
                mods.extend(a.name for a in node.names)
            for mod in mods:
                if layer == "core" and any(
                    mod.startswith(f"stepwise.{bad}") for bad in ("engine", "services", "ui")
                ):
                    violations.append(f"{rel} -> {mod}")
                if layer in ("engine", "services") and mod.startswith("stepwise.ui"):
                    violations.append(f"{rel} -> {mod}")
    assert violations == []


def test_poll_interval_passed_from_macro_settings() -> None:
    macro = Macro(
        name="PollTest",
        settings=MacroSettings(default_wait_before=0.0, poll_interval=0.77, image_confidence=0.88),
        per_row=[ActionItem(type="wait_image", image="btn.png", timeout=1.0)],
    )
    called_kwargs: dict[str, object] = {}

    def _fake_poll(**kwargs: object) -> None:
        called_kwargs.update(kwargs)

    with patch("stepwise.engine.actions.poll_until_found", side_effect=_fake_poll):
        summary = run_macro(macro=macro, rows_data=[{}], results_dir="res_tmp")

    assert summary.done_count == 1
    assert called_kwargs["poll_interval"] == pytest.approx(0.77)
    assert called_kwargs["confidence"] == pytest.approx(0.88)


def test_settings_dialog_confidence_preset_and_ko_localization(qapp: QApplication) -> None:
    apply_language("ko")
    dlg = SettingsDialog(settings_dict={"image_confidence": 0.90, "poll_interval": 0.4})
    assert dlg.windowTitle() == Strings.SETTINGS_DIALOG_TITLE
    assert dlg.tabs.tabText(0) == Strings.SETTINGS_TAB_GENERAL
    assert dlg.txt_hk_stop.isReadOnly() is True
    assert dlg.txt_hk_pause.isReadOnly() is True
    assert dlg.cmb_conf.currentData() == pytest.approx(0.90)

    # Switch to Loose (0.85) and save
    dlg.cmb_conf.setCurrentIndex(2)
    with patch("stepwise.ui.settings_dialog.save_user_settings"):
        dlg._on_save()
    assert dlg.get_settings()["image_confidence"] == pytest.approx(0.85)
    dlg.close()


def test_run_summary_dialog_ko_localization(qapp: QApplication) -> None:
    apply_language("ko")
    summary = RunSummary(
        run_id="r1",
        macro_name="KR Macro",
        started_at="",
        finished_at="",
        duration_sec=2.5,
        total_rows=1,
        done_count=0,
        failed_count=1,
        interrupted_count=0,
        skipped_count=0,
        failure=StepFailure("Failed", step_id="s1"),
        failed_row_numbers=[1],
    )
    dlg = RunSummaryDialog(summary)
    assert dlg.windowTitle() == Strings.RUN_SUMMARY_WINDOW_TITLE
    dlg.close()


def test_schedule_diag_service_decoupled_and_ui_localized() -> None:
    item = ScheduleDiagItem(
        level="warn",
        title="RDP Session Idle Policy detected (15 min)",
        detail="Group Policy sets MaxIdleTime...",
        code="RDP_IDLE_POLICY",
        params={"minutes": 15},
    )
    apply_language("en")
    en_title, _ = localize_schedule_diag(item)
    assert "15 min" in en_title

    apply_language("ko")
    ko_title, ko_detail = localize_schedule_diag(item)
    assert "15분" in ko_title
    assert "MaxIdleTime" in ko_detail


def test_floating_run_panel_reset_theme_and_live_stats(
    qapp: QApplication, tmp_path: pathlib.Path
) -> None:
    apply_theme(qapp, "light")
    panel = FloatingRunPanel()
    panel.set_paused(True)
    assert panel._is_paused is True
    panel.reset_state()
    assert panel._is_paused is False
    assert panel.prog_bar.value() == 0
    panel.close()

    win = MainWindow(library_dir=str(tmp_path))
    act_click = ActionItem(id="clk_1", type="click", x=420, y=240)
    win._run_macro_snapshot = Macro(per_row=[act_click])
    win._on_engine_run_started("r1", 2)
    win._on_engine_row_started(1, {})
    with patch.object(win.floating_panel, "ensure_not_overlapping") as mock_avoid:
        win._on_engine_step_started("clk_1", "Click Target")
        mock_avoid.assert_called_once_with(420, 240, is_physical=True)
    win._on_engine_row_finished(1, "Done")
    assert win._run_done_count == 1
    assert win.floating_panel._progress[2] == 1
    win.close()


def test_undo_redo_and_group_ungroup_and_drag_reorder(
    qapp: QApplication, tmp_path: pathlib.Path
) -> None:
    win = MainWindow(library_dir=str(tmp_path))
    a1 = ActionItem(type="wait", seconds=1.0, note="A1")
    a2 = ActionItem(type="key", keys="enter", note="A2")
    a3 = ActionItem(type="wait", seconds=2.0, note="A3")
    win._current_macro = Macro(per_row=[a1, a2, a3])
    win.action_tree.load_macro(win._current_macro)

    # 1. Group a1 & a2
    win._on_request_group_actions([a1, a2])
    assert len(win._current_macro.per_row) == 2
    grp = win._current_macro.per_row[0]
    assert grp.type == "group"
    assert [it.note for it in grp.items] == ["A1", "A2"]

    # 2. Undo grouping -> restores 3 flat items
    win._undo_edit()
    assert [it.note for it in win._current_macro.per_row] == ["A1", "A2", "A3"]

    # 3. Redo grouping
    win._redo_edit()
    assert win._current_macro.per_row[0].type == "group"

    # 4. Ungroup
    win._on_request_ungroup_action(win._current_macro.per_row[0])
    assert [it.note for it in win._current_macro.per_row] == ["A1", "A2", "A3"]

    # 5. Drag & Drop reorder: move A3 before A1 in per_row, then move A2 to setup
    act_a3 = win._current_macro.per_row[2]
    win._on_request_reorder_action(act_a3, "per_row", None, 0)
    assert [it.note for it in win._current_macro.per_row] == ["A3", "A1", "A2"]

    act_a2 = win._current_macro.per_row[2]
    win._on_request_reorder_action(act_a2, "setup", None, 0)
    assert [it.note for it in win._current_macro.setup] == ["A2"]
    assert [it.note for it in win._current_macro.per_row] == ["A3", "A1"]
    win.close()


def test_properties_panel_advanced_image_options_and_guard_verify_capture(
    qapp: QApplication,
) -> None:
    panel = PropertiesPanel()
    act_click_img = ActionItem(
        type="click_image",
        image="images/ok.png",
        region=[10, 20, 100, 50],
        offset_x=5,
        offset_y=-3,
        confidence=0.92,
    )
    panel.set_action(act_click_img)
    assert panel.spin_offset_x.value() == 5
    assert panel.spin_offset_y.value() == -3
    assert panel.spin_confidence.value() == pytest.approx(0.92)

    panel.spin_offset_x.setValue(12)
    panel.spin_confidence.setValue(0.85)
    assert act_click_img.offset_x == 12
    assert act_click_img.confidence == pytest.approx(0.85)

    act_wait_gone = ActionItem(type="wait_image_gone", image="spinner.png", appear_grace=1.5)
    panel.set_action(act_wait_gone)
    assert panel.spin_appear_grace.value() == pytest.approx(1.5)
    panel.spin_after_gone.setValue(0.8)
    assert act_wait_gone.after_gone == pytest.approx(0.8)

    # Guard & Verify capture signals exist and fire from buttons
    act_click = ActionItem(type="click", x=10, y=10)
    panel.set_action(act_click)
    guard_hits: list[bool] = []
    verify_hits: list[bool] = []
    panel.request_capture_guard.connect(lambda: guard_hits.append(True))
    panel.request_capture_verify.connect(lambda: verify_hits.append(True))
    panel.request_capture_guard.emit()
    panel.request_capture_verify.emit()
    assert guard_hits == [True]
    assert verify_hits == [True]


def test_macro_library_unique_duplicate_rename_delete_and_lock_lifecycle(
    qapp: QApplication, tmp_path: pathlib.Path
) -> None:
    m_path = tmp_path / "Alpha.swm"
    orig = Macro(name="Alpha", per_row=[ActionItem(type="wait", seconds=0.5)])
    save_package(orig, str(m_path))

    lib = MacroLibraryPanel(str(tmp_path))
    lib.select_path(str(m_path), emit=False)

    # Duplicate twice -> should create Alpha_Copy.swm and Alpha_Copy2.swm with fresh IDs
    lib._on_duplicate_macro()
    lib._on_duplicate_macro()
    copy1 = tmp_path / "Alpha_Copy.swm"
    copy2 = tmp_path / "Alpha_Copy2.swm"
    assert copy1.is_file() and copy2.is_file()
    dup_macro, _ = load_package(str(copy1), extract_dir=str(tmp_path / "ext1"))
    assert dup_macro.id != orig.id
    assert "Copy" in dup_macro.name

    # Rename copy2 -> Beta.swm
    lib.select_path(str(copy2), emit=False)
    with patch("stepwise.ui.macro_library.QInputDialog.getText", return_value=("Beta", True)):
        lib._on_rename_macro()
    beta_path = tmp_path / "Beta.swm"
    assert beta_path.is_file() and not copy2.exists()

    # Delete Beta.swm
    lib.select_path(str(beta_path), emit=False)
    with patch(
        "stepwise.ui.macro_library.QMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    ):
        lib._on_delete_macro()
    assert not beta_path.exists()

    # MainWindow acquires lock on load and releases lock on close
    win = MainWindow(library_dir=str(tmp_path))
    win.load_macro_file(str(m_path))
    is_locked, lock_info, is_stale = check_lock_status(str(m_path))
    assert is_locked is True and lock_info is not None and not is_stale
    win.close()
    assert not os.path.exists(get_lock_file_path(str(m_path)))


def test_macro_properties_dialog_and_execution_helpers(qapp: QApplication) -> None:
    macro = Macro(name="OldName", description="OldDesc")
    dlg = MacroPropertiesDialog(macro)
    dlg.txt_name.setText("NewName")
    dlg.txt_desc.setPlainText("Updated description")
    dlg.spin_wait_before.setValue(0.6)
    dlg.spin_confidence.setValue(0.89)
    dlg.spin_poll.setValue(0.45)
    dlg.cmb_type_mode.setCurrentIndex(1)
    dlg._on_apply()

    assert macro.name == "NewName"
    assert macro.description == "Updated description"
    assert macro.settings.default_wait_before == pytest.approx(0.6)
    assert macro.settings.image_confidence == pytest.approx(0.89)
    assert macro.settings.poll_interval == pytest.approx(0.45)
    assert macro.settings.type_mode == "keystrokes"

    sanitized = sanitize_webhook_error_details({1: {"reason": "Failed typing 'Secret123'\nline2"}})
    assert sanitized == {1: "Failed typing '***'"}
    assert find_step_click_target(Macro(per_row=[ActionItem(id="c1", type="click", x=7, y=9)]), "c1") == (7, 9)
    assert find_step_click_target(MagicMock(all_actions=lambda **k: []), "missing") is None


def test_lock_ownership_tokens_mixed_timezone_and_save_protection(
    qapp: QApplication, tmp_path: pathlib.Path
) -> None:
    import json
    from datetime import UTC, datetime, timedelta

    swm_a = tmp_path / "DocA.swm"
    swm_b = tmp_path / "DocB.swm"
    save_package(Macro(name="DocA"), str(swm_a))
    save_package(Macro(name="DocB"), str(swm_b))

    # 1. Session A acquires lock, Session B steals via force -> Session A cannot heartbeat/release B's lock
    acquire_lock(str(swm_a), force=True, token="tok-A")
    acquire_lock(str(swm_a), force=True, token="tok-B")
    assert heartbeat_lock(str(swm_a), expected_token="tok-A") is False
    assert release_lock(str(swm_a), expected_token="tok-A") is False
    is_locked, info, _ = check_lock_status(str(swm_a))
    assert is_locked and info is not None and info.token == "tok-B"
    assert release_lock(str(swm_a), expected_token="tok-B") is True

    # 2. UTC timestamps do not become falsely stale across timezone offsets
    lock_path = pathlib.Path(get_lock_file_path(str(swm_b)))
    fresh_utc = (datetime.now(UTC) - timedelta(seconds=30)).isoformat()
    lock_path.write_text(
        json.dumps(
            {
                "user": "remote_user",
                "machine": "CLOUD-PC",
                "started_at": fresh_utc,
                "heartbeat_at": fresh_utc,
                "token": "tok-remote",
                "pid": 9999,
            }
        ),
        encoding="utf-8",
    )
    is_locked, info, is_stale = check_lock_status(str(swm_b))
    assert is_locked and not is_stale

    # 3. MacroLibraryPanel blocks rename & delete when another user holds non-stale lock
    lib = MacroLibraryPanel(str(tmp_path))
    lib.select_path(str(swm_b), emit=False)
    with patch("stepwise.ui.macro_library.QMessageBox.warning") as warn:
        lib._on_rename_macro()
        warn.assert_called_once()
    with patch("stepwise.ui.macro_library.QMessageBox.warning") as warn:
        lib._on_delete_macro()
        warn.assert_called_once()
    assert swm_b.is_file()

    # 4. MainWindow Save / Load failure preserves previous lock & refuses overwrite on lock conflict
    win = MainWindow(library_dir=str(tmp_path))
    win.load_macro_file(str(swm_a))
    assert win._locked_macro_path == str(swm_a)

    bad_swm = tmp_path / "Corrupt.swm"
    bad_swm.write_bytes(b"not a zip")
    with patch("stepwise.ui.main_window.QMessageBox.critical"):
        win.load_macro_file(str(bad_swm))
    assert win._current_macro_path == str(swm_a)
    assert win._locked_macro_path == str(swm_a)

    # Save As to locked DocB when user chooses No must NOT overwrite DocB
    win._current_macro_path = None
    with (
        patch("stepwise.ui.main_window.QFileDialog.getSaveFileName", return_value=(str(swm_b), "swm")),
        patch("stepwise.ui.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No),
    ):
        assert win.save_current_macro() is False
    loaded_b, _ = load_package(str(swm_b), extract_dir=str(tmp_path / "chk_b"))
    assert loaded_b.name == "DocB"
    win._release_macro_lock()
    win.close()


def test_rename_preserves_nested_assets_and_dirty_state(
    qapp: QApplication, tmp_path: pathlib.Path
) -> None:
    swm_path = tmp_path / "AssetMacro.swm"
    with zipfile.ZipFile(swm_path, "w") as zf:
        zf.writestr(
            "macro.json",
            '{"schema_version": 1, "id": "m1", "name": "AssetMacro", "per_row": []}',
        )
        zf.writestr("images/sub/deep.png", b"DEEPPNG")
        zf.writestr("legacy.png", b"LEGACYPNG")

    win = MainWindow(library_dir=str(tmp_path))
    win.load_macro_file(str(swm_path))
    win._on_request_add_action("wait", "per_row", 0)
    assert win.is_dirty() is True

    with patch("stepwise.ui.macro_library.QInputDialog.getText", return_value=("RenamedAsset", True)):
        win.lib_panel.select_path(str(swm_path), emit=False)
        win.lib_panel._on_rename_macro()

    new_swm = tmp_path / "RenamedAsset.swm"
    assert new_swm.is_file() and not swm_path.exists()
    with zipfile.ZipFile(new_swm, "r") as zf:
        assert zf.read("images/sub/deep.png") == b"DEEPPNG"
        assert zf.read("legacy.png") == b"LEGACYPNG"
    # Unsaved in-memory edits must stay marked dirty
    assert win.is_dirty() is True
    win.close()


def test_undo_redo_noop_guard_verify_ungroup_and_multiline_desc(
    qapp: QApplication, tmp_path: pathlib.Path
) -> None:
    win = MainWindow(library_dir=str(tmp_path))
    a1 = ActionItem(id="a1", type="wait", seconds=1.0)
    a2 = ActionItem(id="a2", type="wait", seconds=2.0)
    disabled_grp = ActionItem(
        id="g1", type="group", name="DisabledGrp", enabled=False, items=[ActionItem(id="c1", type="wait", enabled=True)]
    )
    click_act = ActionItem(
        id="clk",
        type="click",
        x=50,
        y=50,
        guard=ImageCondition(image="images/old.png", confidence=0.88, timeout=25.0, after_found=1.2),
    )
    win._current_macro = Macro(per_row=[a1, a2, disabled_grp, click_act])
    win.action_tree.load_macro(win._current_macro)
    win._sync_property_undo_baseline()

    # Move a1 down then undo, then perform a no-op reorder (a1 back at index 0) -> redo must survive
    win._move_action(a1, 1)
    assert [it.id for it in win._current_macro.per_row[:2]] == ["a2", "a1"]
    win._undo_edit()
    assert [it.id for it in win._current_macro.per_row[:2]] == ["a1", "a2"]
    assert win._undo_stack.can_redo is True
    a1_cur = win._current_macro.per_row[0]
    win._on_request_reorder_action(a1_cur, "per_row", None, 0)
    assert win._undo_stack.can_redo is True

    # Ungroup disabled group keeps child disabled
    disabled_grp_cur = next(it for it in win._current_macro.per_row if it.id == "g1")
    win._on_request_ungroup_action(disabled_grp_cur)
    c1 = next(it for it in win._current_macro.per_row if it.id == "c1")
    assert c1.enabled is False

    # Re-capturing guard preserves timeout / confidence / after_found
    click_act_cur = next(it for it in win._current_macro.per_row if it.id == "clk")
    win.prop_panel.set_action(click_act_cur)
    with patch("stepwise.ui.main_window.CaptureOverlay") as mock_ov_cls:
        fake_ov = MagicMock()
        mock_ov_cls.return_value = fake_ov
        win._trigger_capture_overlay_for("guard")
        cb = fake_ov.region_captured.connect.call_args[0][0]
        cb("images/new.png", [1, 2, 3, 4])
    assert click_act_cur.guard is not None
    assert click_act_cur.guard.image == "images/new.png"
    assert click_act_cur.guard.confidence == pytest.approx(0.88)
    assert click_act_cur.guard.timeout == pytest.approx(25.0)
    assert click_act_cur.guard.after_found == pytest.approx(1.2)

    # Multiline description with <tag> preserved verbatim in MacroPropertiesDialog
    macro_desc = Macro(name="M", description="line1\n<tag>\nline3")
    dlg = MacroPropertiesDialog(macro_desc)
    dlg._on_apply()
    assert macro_desc.description == "line1\n<tag>\nline3"

    # SettingsDialog preserves custom confidence like 0.93
    sdlg = SettingsDialog(settings_dict={"image_confidence": 0.93})
    with patch("stepwise.ui.settings_dialog.save_user_settings"):
        sdlg._on_save()
    assert sdlg.get_settings()["image_confidence"] == pytest.approx(0.93)
    sdlg.close()
    win.close()


def test_action_tree_dnd_indicators_and_hotkey_conflict_and_cli_upper_json(
    qapp: QApplication, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QAbstractItemView

    g_child = ActionItem(id="gc1", type="wait", seconds=1.0)
    grp = ActionItem(id="grp", type="group", name="G", items=[g_child], collapsed=False)
    tail = ActionItem(id="tail", type="key", keys="f11")
    macro = Macro(per_row=[grp, tail])

    tree = ActionTreeWidget()
    tree.load_macro(macro)
    captured_reorders: list[tuple[object, str, object, int]] = []
    tree.request_reorder_action.connect(lambda a, s, p, i: captured_reorders.append((a, s, p, i)))

    above = int(QAbstractItemView.DropIndicatorPosition.AboveItem.value)
    on_item = int(QAbstractItemView.DropIndicatorPosition.OnItem.value)

    # Expanded group BelowItem (encoded with 0x1000) inserts at index 0 inside group
    tree._on_tree_items_dropped([tail], grp, on_item | 0x1000)
    assert captured_reorders[-1] == (tail, "per_row", grp, 0)

    # Drop tail above gc1 inside group
    tree._on_tree_items_dropped([tail], g_child, above)
    assert captured_reorders[-1] == (tail, "per_row", grp, 0)

    # Reserved hotkey warning & F11 guard
    assert macro_uses_reserved_hotkey(macro, "f11") is True
    issues = run_preflight_checks(macro, rows_data=[{}], headers=[])
    assert any(i.code == "HOTKEY_CONFLICT" for i in issues)

    # localize_schedule_diag ISSUE_ delegation
    apply_language("ko")
    issue_diag = ScheduleDiagItem(
        level="warn",
        title="Key step presses reserved global hotkey (F11).",
        detail="...",
        code="ISSUE_HOTKEY_CONFLICT",
        params={"key": "F11"},
    )
    ko_msg, ko_det = localize_schedule_diag(issue_diag)
    assert "F11" in ko_msg and "비상 정지" in ko_det

    # CLI handles uppercase .JSON
    from stepwise import cli

    upper_json = tmp_path / "LEGACY.JSON"
    upper_json.write_text('{"name": "UpperJSON", "per_row": []}', encoding="utf-8")
    monkeypatch.setattr(cli.sys, "argv", ["stepwise", "run", str(upper_json)])
    monkeypatch.setattr(cli, "load_user_settings", lambda: {"results_dir": str(tmp_path / "r")})
    monkeypatch.setattr(
        cli,
        "GlobalHotkeyManager",
        lambda: SimpleNamespace(start=lambda: None, stop=lambda: None, register_hotkey=lambda *a, **k: 1),
    )
    seen = []
    monkeypatch.setattr(
        cli,
        "run_macro",
        lambda **kw: seen.append(kw)
        or SimpleNamespace(
            run_id="x", duration_sec=0.0, total_rows=0, done_count=0, failed_count=0, interrupted_count=0, failure=None
        ),
    )
    cli.main()
    assert seen and seen[0]["macro"].name == "UpperJSON"
    assert isinstance(PreflightIssue(level="WARNING", message="x"), PreflightIssue)


def test_screen_multimonitor_and_negative_region(monkeypatch):
    import numpy as np

    from stepwise.services import screen as screen_mod

    monitors = [
        {"left": -1920, "top": 0, "width": 3840, "height": 1080},
        {"left": 0, "top": 0, "width": 1920, "height": 1080},
        {"left": -1920, "top": 0, "width": 1920, "height": 1080},
    ]
    grabbed_bboxes: list[dict[str, int]] = []

    class FakeMSS:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        @property
        def monitors(self):
            return monitors

        def grab(self, bbox):
            grabbed_bboxes.append(dict(bbox))
            return np.full((bbox["height"], bbox["width"], 4), 120, dtype=np.uint8)

    monkeypatch.setattr(screen_mod.mss, "mss", FakeMSS)
    if hasattr(screen_mod.mss, "MSS"):
        monkeypatch.setattr(screen_mod.mss, "MSS", FakeMSS)

    # Mock GetSystemMetrics for virtual desktop bounds
    orig_get_metrics = screen_mod.user32.GetSystemMetrics
    metrics_map = {76: -1920, 77: 0, 78: 3840, 79: 1080, 80: 2}
    monkeypatch.setattr(
        screen_mod.user32,
        "GetSystemMetrics",
        lambda idx: metrics_map.get(idx, orig_get_metrics(idx)),
    )
    assert screen_mod.get_virtual_screen_bounds() == (-1920, 0, 3840, 1080)

    mon_list = screen_mod.list_monitors()
    assert [(m["index"], m["left"], m["width"]) for m in mon_list] == [
        (1, 0, 1920),
        (2, -1920, 1920),
    ]

    # Negative virtual-desktop region must NOT be clamped to 0
    frame = screen_mod.capture_screen(region=[-500, 100, 200, 100], check_black_screen=False)
    assert frame.shape == (100, 200, 4)
    assert grabbed_bboxes[-1] == {"left": -500, "top": 100, "width": 200, "height": 100}

    # Explicit monitor_index selects physical monitor #2
    frame2 = screen_mod.capture_screen(monitor_index=2, check_black_screen=False)
    assert frame2.shape == (1080, 1920, 4)
    assert grabbed_bboxes[-1] == {"left": -1920, "top": 0, "width": 1920, "height": 1080}


def test_display_utils_multimonitor_identical_resolutions(monkeypatch):
    from PySide6.QtCore import QRect

    from stepwise.ui import display_utils

    class FakeScreen:
        def __init__(self, geom: QRect, dpr: float = 1.0):
            self._geom = geom
            self._dpr = dpr

        def geometry(self) -> QRect:
            return self._geom

        def devicePixelRatio(self) -> float:
            return self._dpr

    pri_scr = FakeScreen(QRect(0, 0, 1920, 1080), 1.0)
    sec_scr = FakeScreen(QRect(-1920, 0, 1920, 1080), 1.0)
    pri_mon = {"index": 1, "left": 0, "top": 0, "width": 1920, "height": 1080, "scale_percent": 100}
    sec_mon = {
        "index": 2,
        "left": -1920,
        "top": 0,
        "width": 1920,
        "height": 1080,
        "scale_percent": 100,
    }

    monkeypatch.setattr(display_utils, "list_monitors", lambda: [pri_mon, sec_mon])
    # Deliberately reverse QScreen order relative to mss monitor order
    monkeypatch.setattr(display_utils.QApplication, "screens", staticmethod(lambda: [sec_scr, pri_scr]))
    monkeypatch.setattr(display_utils.QApplication, "primaryScreen", staticmethod(lambda: pri_scr))

    assert display_utils.match_qscreen_to_physical_monitor(sec_scr)["left"] == -1920
    assert display_utils.match_qscreen_to_physical_monitor(pri_scr)["left"] == 0

    mon, qscr, log_x, log_y, dpr = (
        *display_utils.find_monitor_and_qscreen_for_physical_point(-500, 200),
        *display_utils.map_physical_point_to_qt(-500, 200)[1:],
    )
    assert mon == sec_mon
    assert qscr is sec_scr
    assert (log_x, log_y, dpr) == (-500, 200, 1.0)

    # Fake mocked primaryScreen NOT in QApplication.screens preserves test contract
    fake_mock = FakeScreen(QRect(100, 200, 1920, 1080), 1.5)
    scr, lx, ly, fdpr = display_utils.map_physical_point_to_qt(150, 300, primary_screen=fake_mock)
    assert scr is fake_mock
    assert (lx, ly, fdpr) == (200, 400, 1.5)

    # 3x 4K monitors at 200% scaling (Qt 6 preserves physical top-left origins)
    k4_scr1 = FakeScreen(QRect(0, 0, 1920, 1080), 2.0)
    k4_scr2 = FakeScreen(QRect(3840, 0, 1920, 1080), 2.0)
    k4_scr3 = FakeScreen(QRect(7680, 0, 1920, 1080), 2.0)
    k4_mon1 = {"index": 1, "left": 0, "top": 0, "width": 3840, "height": 2160, "scale_percent": 200}
    k4_mon2 = {"index": 2, "left": 3840, "top": 0, "width": 3840, "height": 2160, "scale_percent": 200}
    k4_mon3 = {"index": 3, "left": 7680, "top": 0, "width": 3840, "height": 2160, "scale_percent": 200}
    monkeypatch.setattr(display_utils, "list_monitors", lambda: [k4_mon1, k4_mon2, k4_mon3])
    monkeypatch.setattr(
        display_utils.QApplication, "screens", staticmethod(lambda: [k4_scr1, k4_scr2, k4_scr3])
    )
    monkeypatch.setattr(display_utils.QApplication, "primaryScreen", staticmethod(lambda: k4_scr1))
    assert display_utils.match_qscreen_to_physical_monitor(k4_scr1)["left"] == 0
    assert display_utils.match_qscreen_to_physical_monitor(k4_scr2)["left"] == 3840
    assert display_utils.match_qscreen_to_physical_monitor(k4_scr3)["left"] == 7680


def test_capture_overlay_multimonitor_tab_and_async_element(qtbot, tmp_path, monkeypatch):
    import threading
    import time

    import numpy as np
    from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent

    from stepwise.services.uia_win import UIElementInfo
    from stepwise.ui import capture_overlay as co_mod
    from stepwise.ui import display_utils
    from stepwise.ui.strings import Strings

    class FakeScreen:
        def __init__(self, geom: QRect, dpr: float = 1.0):
            self._geom = geom
            self._dpr = dpr

        def geometry(self) -> QRect:
            return self._geom

        def devicePixelRatio(self) -> float:
            return self._dpr

    pri_scr = FakeScreen(QRect(0, 0, 1920, 1080), 1.0)
    sec_scr = FakeScreen(QRect(-1920, 0, 1920, 1080), 1.0)
    pri_mon = {"index": 1, "left": 0, "top": 0, "width": 1920, "height": 1080, "scale_percent": 100}
    sec_mon = {
        "index": 2,
        "left": -1920,
        "top": 0,
        "width": 1920,
        "height": 1080,
        "scale_percent": 100,
    }
    capture_calls: list[int | None] = []

    def fake_capture(region=None, check_black_screen=False, monitor_index=None):
        capture_calls.append(monitor_index)
        return np.full((1080, 1920, 4), 180, dtype=np.uint8)

    monkeypatch.setattr(display_utils, "list_monitors", lambda: [pri_mon, sec_mon])
    monkeypatch.setattr(co_mod.QApplication, "screens", staticmethod(lambda: [pri_scr, sec_scr]))
    monkeypatch.setattr(display_utils.QApplication, "screens", staticmethod(lambda: [pri_scr, sec_scr]))
    monkeypatch.setattr(co_mod.QApplication, "primaryScreen", staticmethod(lambda: pri_scr))
    monkeypatch.setattr(co_mod.QCursor, "pos", staticmethod(lambda: QPoint(100, 100)))
    monkeypatch.setattr(co_mod, "capture_screen", fake_capture)
    monkeypatch.setattr(co_mod.CaptureOverlay, "setGeometry", lambda self, *a, **kw: None)

    overlay = co_mod.CaptureOverlay(mode="pick", images_dir=str(tmp_path))
    qtbot.addWidget(overlay)
    assert overlay._screen_index == 0
    assert overlay._phys_origin == (0, 0)
    assert overlay.banner_text() == Strings.CAPTURE_BANNER_PICK

    # Tab cycles to secondary monitor at (-1920, 0)
    tab_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
    overlay.keyPressEvent(tab_ev)
    assert overlay._screen_index == 1
    assert overlay._phys_origin == (-1920, 0)
    assert capture_calls[-1] == 2

    picked: list[tuple[int, int]] = []
    overlay.coords_picked.connect(lambda x, y: picked.append((x, y)))
    press_ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(100.0, 200.0),
        QPointF(100.0, 200.0),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    overlay.mousePressEvent(press_ev)
    assert picked == [(-1820, 200)]

    # Region mode keeps local _physical_rect invariant and offsets emitted region by _phys_origin
    reg_overlay = co_mod.CaptureOverlay(mode="region", images_dir=str(tmp_path))
    qtbot.addWidget(reg_overlay)
    reg_overlay.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
    )
    reg_overlay._dpr = 1.5
    assert reg_overlay._physical_rect(QRect(1, 2, 3, 4)).getRect() == (1, 3, 5, 6)
    reg_overlay._dpr = 1.0
    regions: list[tuple[str, list[int]]] = []
    reg_overlay.region_captured.connect(lambda p, r: regions.append((p, r)))
    reg_overlay._save_region(QRect(10, 20, 30, 40))
    assert regions and regions[0][1] == [-1910, 20, 30, 40]

    # Async element hover runs on worker thread and cleans up on closeEvent
    inspect_threads: list[str] = []
    fake_elem = UIElementInfo(
        hwnd=101,
        root_hwnd=100,
        window_title="App",
        window_class="MainWindow",
        control_type="Button",
        automation_id="btnSave",
        name="SaveBtn",
        class_name="Button",
        rect=(50, 60, 80, 30),
    )

    def fake_inspect(x, y, exclude_self=True):
        inspect_threads.append(threading.current_thread().name)
        return fake_elem

    monkeypatch.setattr(co_mod, "inspect_element_at", fake_inspect)
    el_overlay = co_mod.CaptureOverlay(mode="element", images_dir=str(tmp_path))
    qtbot.addWidget(el_overlay)
    assert el_overlay._inspect_thread is not None and el_overlay._inspect_thread.is_alive()

    move_ev = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(90.0, 75.0),
        QPointF(90.0, 75.0),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    el_overlay.mouseMoveEvent(move_ev)
    qtbot.waitUntil(lambda: el_overlay._hovered_element is fake_elem, timeout=2000)
    assert inspect_threads and inspect_threads[-1] == "StepwiseElementInspect"
    el_overlay.close()
    time.sleep(0.05)
    assert not el_overlay._inspect_thread.is_alive()


def test_crosshair_and_run_panel_secondary_monitor(qtbot, monkeypatch):
    from PySide6.QtCore import QRect

    from stepwise.ui import display_utils, run_panel, screen_crosshair

    class FakeScreen:
        def __init__(self, geom: QRect, dpr: float = 1.0):
            self._geom = geom
            self._dpr = dpr

        def geometry(self) -> QRect:
            return self._geom

        def devicePixelRatio(self) -> float:
            return self._dpr

    pri_scr = FakeScreen(QRect(0, 0, 1920, 1080), 1.0)
    sec_scr = FakeScreen(QRect(-1920, 0, 1920, 1080), 1.0)
    pri_mon = {"index": 1, "left": 0, "top": 0, "width": 1920, "height": 1080, "scale_percent": 100}
    sec_mon = {
        "index": 2,
        "left": -1920,
        "top": 0,
        "width": 1920,
        "height": 1080,
        "scale_percent": 100,
    }

    monkeypatch.setattr(display_utils, "list_monitors", lambda: [pri_mon, sec_mon])
    monkeypatch.setattr(display_utils.QApplication, "screens", staticmethod(lambda: [pri_scr, sec_scr]))
    monkeypatch.setattr(display_utils.QApplication, "primaryScreen", staticmethod(lambda: pri_scr))
    monkeypatch.setattr(screen_crosshair.QApplication, "primaryScreen", staticmethod(lambda: pri_scr))
    monkeypatch.setattr(run_panel.QApplication, "primaryScreen", staticmethod(lambda: pri_scr))

    ch = screen_crosshair.ScreenCrosshairOverlay(-500, 300, duration_ms=10)
    qtbot.addWidget(ch)
    assert ch.geometry().x() == -500 - 50
    assert ch.geometry().y() == 300 - 50

    panel = run_panel.FloatingRunPanel()
    qtbot.addWidget(panel)
    monkeypatch.setattr(panel, "screen", lambda: sec_scr)
    panel._position_top_right(screen=sec_scr)
    assert -1920 < panel.x() < 0
    # Overlap near right half of secondary monitor -> flips to top-left of secondary monitor
    panel.ensure_not_overlapping(panel.x() + 10, panel.y() + 10, is_physical=True)
    assert panel.x() == -1920 + 30
    assert panel.y() == 40


def test_async_runner_settings_dialog_and_main_window_guard(qtbot, monkeypatch, tmp_path):
    from PySide6.QtCore import QCoreApplication

    from stepwise.services import updater as updater_mod
    from stepwise.ui import settings_dialog as sd_mod
    from stepwise.ui.async_worker import AsyncTaskRunner
    from stepwise.ui.main_window import MainWindow

    # 1. AsyncTaskRunner completion, error, and cancel_all suppression
    runner = AsyncTaskRunner()
    events: list[tuple[str, object]] = []
    runner.run(
        lambda: "ok_val",
        on_success=lambda r: events.append(("ok", r)),
        on_finally=lambda: events.append(("fin", 1)),
    )
    qtbot.waitUntil(lambda: ("fin", 1) in events, timeout=2000)
    assert ("ok", "ok_val") in events

    def _boom():
        raise RuntimeError("boom")

    runner.run(
        _boom,
        on_error=lambda e: events.append(("err", str(e))),
        on_finally=lambda: events.append(("fin", 2)),
    )
    qtbot.waitUntil(lambda: ("fin", 2) in events, timeout=2000)
    assert ("err", "boom") in events

    runner.run(lambda: "late", on_success=lambda r: events.append(("late", r)))
    runner.cancel_all()
    QCoreApplication.processEvents()
    assert not any(k == "late" for k, _ in events)

    # 2. SettingsDialog async webhook test & close cancellation
    dlg = sd_mod.SettingsDialog({"library_dir": str(tmp_path)})
    qtbot.addWidget(dlg)
    dlg.txt_webhook_url.setText("https://example.invalid/hook")
    monkeypatch.setattr(sd_mod, "send_test_webhook", lambda url: (True, "OK"))
    popups: list[object] = []
    monkeypatch.setattr(sd_mod.QMessageBox, "information", lambda *a, **kw: popups.append(a))
    dlg._on_test_webhook_clicked()
    assert dlg.btn_test_webhook.isEnabled() is False
    qtbot.waitUntil(lambda: dlg.btn_test_webhook.isEnabled(), timeout=2000)
    assert len(popups) == 1

    # Reject before async update check completes cancels late popup
    import threading

    started = threading.Event()
    release = threading.Event()
    worker_done = threading.Event()

    def slow_fetch(force=True):
        started.set()
        try:
            release.wait(timeout=1.0)
            return (None, "up_to_date")
        finally:
            worker_done.set()

    monkeypatch.setattr(updater_mod, "fetch_latest_release", slow_fetch)
    dlg._on_check_now_clicked()
    assert started.wait(timeout=1.0)
    dlg.reject()
    release.set()
    assert worker_done.wait(timeout=1.0)
    QCoreApplication.processEvents()
    assert len(popups) == 1  # No extra popup after dialog closed

    # 3. MainWindow._check_updates_interactive re-entry guard + run-active modal suppression
    monkeypatch.setattr("stepwise.ui.main_window.default_library_directory", lambda: tmp_path)
    monkeypatch.setattr("stepwise.ui.main_window.load_user_settings", lambda: {"auto_check_updates": False})
    win = MainWindow()
    qtbot.addWidget(win)
    started2 = threading.Event()
    release2 = threading.Event()
    calls: list[bool] = []
    info_popups: list[object] = []

    def slow_fetch2(force=True):
        calls.append(bool(force))
        started2.set()
        release2.wait(timeout=1.0)
        return (None, "up_to_date")

    monkeypatch.setattr(updater_mod, "fetch_latest_release", slow_fetch2)
    monkeypatch.setattr("stepwise.ui.main_window.QMessageBox.information", lambda *a, **kw: info_popups.append(a))
    win._check_updates_interactive()
    assert win._update_check_running is True
    win._check_updates_interactive()  # Second call ignored while busy
    assert started2.wait(timeout=1.0)
    release2.set()
    qtbot.waitUntil(lambda: not win._update_check_running, timeout=2000)
    assert calls == [True]
    assert len(info_popups) == 1

    # If a macro run starts while check is in-flight, suppress modal dialog and notify status bar
    started3 = threading.Event()
    release3 = threading.Event()
    fake_release = SimpleNamespace(version="9.9.9")

    def slow_fetch_avail(force=True):
        started3.set()
        release3.wait(timeout=1.0)
        return (fake_release, "update_available")

    modal_shown: list[object] = []
    monkeypatch.setattr(updater_mod, "fetch_latest_release", slow_fetch_avail)
    monkeypatch.setattr("stepwise.ui.update_dialog.UpdateDialog.exec", lambda self: modal_shown.append(True))
    win._check_updates_interactive()
    assert started3.wait(timeout=1.0)
    win._is_running = True
    release3.set()
    qtbot.waitUntil(lambda: not win._update_check_running, timeout=2000)
    assert modal_shown == []
    assert "9.9.9" in win.status_bar.currentMessage()


def test_action_registries_parity():
    from stepwise.core.action_registry import (
        ACTION_REGISTRY,
        IMAGE_ACTION_TYPES,
        VALID_ACTION_TYPES,
    )
    from stepwise.engine import actions as actions_mod
    from stepwise.ui.property_builders import PROPERTY_EDITOR_REGISTRY

    assert set(ACTION_REGISTRY) == set(VALID_ACTION_TYPES)
    assert set(ACTION_REGISTRY) == set(PROPERTY_EDITOR_REGISTRY)
    assert set(ACTION_REGISTRY) == set(actions_mod._ACTION_HANDLERS) | {"group"}
    assert IMAGE_ACTION_TYPES == {"click_image", "wait_image", "wait_image_gone"}


def test_schema_numeric_bounds_validation():
    from stepwise.core.schema import validate_macro_dict

    def _base(items=None, settings=None):
        return {
            "schema_version": 1,
            "name": "BoundsTest",
            "settings": settings or {},
            "per_row": items or [],
        }

    # Valid edge bounds
    validate_macro_dict(_base(items=[{"type": "click", "wait_before": 0, "clicks": 1}]))
    validate_macro_dict(
        _base(items=[{"type": "click_image", "image": "a.png", "confidence": 1.0, "timeout": 0}])
    )
    validate_macro_dict(
        _base(
            items=[
                {
                    "type": "window_set_bounds",
                    "window_maximize": True,
                    "window_width": 0,
                    "window_height": 0,
                }
            ]
        )
    )

    bad_payloads = [
        _base(items=[{"type": "click", "wait_before": -0.1}]),
        _base(items=[{"type": "wait", "seconds": -0.1}]),
        _base(items=[{"type": "key", "repeat": 0}]),
        _base(items=[{"type": "click", "clicks": 0}]),
        _base(items=[{"type": "click_image", "confidence": 1.5}]),
        _base(items=[{"type": "click_image", "confidence": 0}]),
        _base(items=[{"type": "click_image", "confidence": True}]),
        _base(items=[{"type": "wait_image", "timeout": -1}]),
        _base(settings={"default_wait_before": -1}),
        _base(settings={"image_confidence": 0}),
        _base(items=[{"type": "window_set_bounds", "window_maximize": False, "window_width": 0}]),
    ]
    for payload in bad_payloads:
        with pytest.raises(MacroSyntaxError):
            validate_macro_dict(payload)


def test_macro_library_new_macro_inherits_user_settings(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    monkeypatch.setattr(
        "stepwise.ui.macro_library.load_user_settings",
        lambda: {"default_wait_before": 0.75, "image_confidence": 0.88, "poll_interval": 0.4},
    )
    monkeypatch.setattr(
        QInputDialog, "getText", staticmethod(lambda *a, **kw: ("SettingsInheritTest", True))
    )

    panel = MacroLibraryPanel(str(lib_dir))
    qtbot.addWidget(panel)
    panel._on_new_macro()

    swm_path = lib_dir / "SettingsInheritTest.swm"
    assert swm_path.is_file()
    macro, _ = load_package(str(swm_path))
    assert macro.settings.default_wait_before == pytest.approx(0.75)
    assert macro.settings.image_confidence == pytest.approx(0.88)
    assert macro.settings.poll_interval == pytest.approx(0.4)


def test_mainwindow_controller_split_and_guardrails(qtbot, tmp_path, monkeypatch):
    from stepwise.ui.execution_coordinator import ExecutionCoordinator
    from stepwise.ui.macro_document_controller import MacroDocumentController
    from stepwise.ui.macro_edit_controller import MacroEditController
    from stepwise.ui.main_window import MainWindow
    from stepwise.ui.strings import Strings, apply_language, get_current_language

    monkeypatch.setattr("stepwise.ui.main_window.default_library_directory", lambda: tmp_path)
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings", lambda: {"auto_check_updates": False}
    )

    win = MainWindow()
    qtbot.addWidget(win)
    assert isinstance(win._doc_ctrl, MacroDocumentController)
    assert isinstance(win._edit_ctrl, MacroEditController)
    assert isinstance(win._exec_coord, ExecutionCoordinator)

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    mw_lines = len(
        (repo_root / "src/stepwise/ui/main_window.py").read_text(encoding="utf-8").splitlines()
    )
    pp_lines = len(
        (repo_root / "src/stepwise/ui/properties_panel.py").read_text(encoding="utf-8").splitlines()
    )
    assert mw_lines < 1250
    assert pp_lines < 460

    prev_lang = get_current_language()
    try:
        apply_language("en")
        win.retranslate_ui()
        en_titles = [act.text() for act in win.menuBar().actions()]
        assert Strings.MENU_MACRO in en_titles and Strings.MENU_HELP in en_titles

        apply_language("ko")
        win.retranslate_ui()
        ko_titles = [act.text() for act in win.menuBar().actions()]
        assert Strings.MENU_MACRO in ko_titles and Strings.MENU_HELP in ko_titles
        assert ko_titles != en_titles
    finally:
        apply_language(prev_lang)


def test_stage_c_audit_hardening(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    from stepwise.core.models import macro_settings_from_user_settings
    from stepwise.core.schema import validate_macro_dict
    from stepwise.ui.main_window import MainWindow

    # 1. Malformed / null / out-of-range user settings fall back safely to valid schema defaults
    ms = macro_settings_from_user_settings(
        {
            "default_wait_before": None,
            "image_confidence": "bad",
            "poll_interval": 0.0,
            "type_mode": "keystrokes",
        }
    )
    assert ms.default_wait_before == pytest.approx(0.2)
    assert ms.image_confidence == pytest.approx(0.95)
    assert ms.poll_interval == pytest.approx(0.25)
    assert ms.type_mode == "keystrokes"
    validate_macro_dict(Macro(settings=ms).to_dict())

    # 2. Schema accepts wait.seconds == 0, rejects null required fields, float inf, and non-bool maximize
    validate_macro_dict({"schema_version": 1, "per_row": [{"type": "wait", "seconds": 0}]})
    for bad_item in (
        {"type": "wait", "seconds": None},
        {"type": "click_image", "image": "a.png", "timeout": None},
        {"type": "click", "clicks": float("inf")},
        {"type": "window_set_bounds", "window_maximize": "false"},
        {"type": "window_set_bounds", "window_maximize": True, "window_width": "abc"},
    ):
        with pytest.raises(MacroSyntaxError):
            validate_macro_dict({"schema_version": 1, "per_row": [bad_item]})

    # 3. Property panel preserves stored low confidence (0.3) instead of showing macro default
    panel = PropertiesPanel()
    qtbot.addWidget(panel)
    low_act = ActionItem(type="click_image", image="images/low.png", confidence=0.3)
    panel.set_action(low_act)
    assert panel.spin_confidence.value() == pytest.approx(0.3)

    # 4. Macro properties dialog flushes pending debounced property undo before snapshot push
    monkeypatch.setattr("stepwise.ui.main_window.default_library_directory", lambda: tmp_path)
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False, "countdown_seconds": None, "default_wait_before": None},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)
    win = MainWindow()
    qtbot.addWidget(win)
    act = ActionItem(type="wait", seconds=1.0)
    win._on_request_add_action("wait", "per_row", 0)
    act = win._current_macro.per_row[0]
    win.action_tree.rebuild_tree(select_id=act.id)
    win._sync_property_undo_baseline()
    act.seconds = 2.5
    win._on_property_changed()  # Starts debounce timer without pushing yet

    class FakePropsDlg:
        DialogCode = MacroPropertiesDialog.DialogCode

        def __init__(self, macro, parent=None):
            self._m = macro

        def exec(self):
            self._m.name = "RenamedInProps"
            return MacroPropertiesDialog.DialogCode.Accepted

    monkeypatch.setattr("stepwise.ui.macro_document_controller.MacroPropertiesDialog", FakePropsDlg)
    win._open_macro_properties()
    win._undo_edit()  # First undo reverts only Macro Properties name change, keeps seconds=2.5
    assert win._current_macro.name != "RenamedInProps"
    assert win._current_macro.per_row[0].seconds == pytest.approx(2.5)
    win._undo_edit()  # Second undo reverts seconds=2.5 back to 1.0
    assert win._current_macro.per_row[0].seconds == pytest.approx(1.0)

    # 5. Run-only-row handles countdown_seconds: None without TypeError
    started_opts: list[dict] = []
    win._data_row_nums = [1]
    win._data_rows = [{"col": "v"}]
    monkeypatch.setattr(win, "_start_execution", lambda opts: started_opts.append(opts))
    win._on_run_only_row(1)
    assert started_opts and started_opts[0]["countdown_seconds"] == 0.0

    # 6. Case-only rename on Windows preserves case update cleanly
    lib_dir = tmp_path / "case_lib"
    lib_dir.mkdir()
    orig_swm = lib_dir / "FooCase.swm"
    save_package(Macro(name="FooCase"), str(orig_swm))
    lib = MacroLibraryPanel(str(lib_dir))
    qtbot.addWidget(lib)
    lib.select_path(str(orig_swm), emit=False)
    monkeypatch.setattr(
        QInputDialog, "getText", staticmethod(lambda *a, **kw: ("foocase", True))
    )
    lib._on_rename_macro()
    actual_names = [p.name for p in lib_dir.iterdir()]
    assert "foocase.swm" in actual_names

    # 7. test_single_action propagates macro.settings.poll_interval & pick updates undo/dirty
    seen_poll: list[float] = []
    win._current_macro.settings.poll_interval = 0.65
    win._on_request_add_action("click", "per_row", 0)
    click_act = win._current_macro.per_row[0]
    win.prop_panel.set_action(click_act)
    monkeypatch.setattr(
        "stepwise.engine.actions.execute_action",
        lambda *a, **kw: seen_poll.append(kw.get("poll_interval")),
    )
    win._test_single_action(click_act)
    assert seen_poll == [0.65]

    from PySide6.QtCore import QObject, Signal

    class FakePickOverlay(QObject):
        coords_picked = Signal(int, int)

        def __init__(self, mode="pick", images_dir=""):
            super().__init__()

        def show(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr("stepwise.ui.main_window.CaptureOverlay", FakePickOverlay)
    win._mark_saved()
    win._trigger_pick_overlay()
    win.overlay.coords_picked.emit(333, 444)
    assert click_act.x == 333 and click_act.y == 444
    assert win.is_dirty() is True
    win._undo_edit()
    assert win._current_macro.per_row[0].x == 0


def test_codex_audit_fixes(qtbot, tmp_path, monkeypatch):
    import threading

    from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QInputDialog

    from stepwise.services import lock as lock_mod
    from stepwise.services.uia_win import UIElementInfo
    from stepwise.ui import capture_overlay as co_mod
    from stepwise.ui import display_utils
    from stepwise.ui.main_window import MainWindow

    # 1. MacroLibraryPanel case-only rename rolls back safely if os.replace fails
    lib_dir = tmp_path / "rollback_lib"
    lib_dir.mkdir()
    orig_swm = lib_dir / "RollbackCase.swm"
    save_package(Macro(name="RollbackCase"), str(orig_swm))
    lib = MacroLibraryPanel(str(lib_dir))
    qtbot.addWidget(lib)
    lib.select_path(str(orig_swm), emit=False)
    orig_replace = os.replace

    def flaky_replace(src, dst):
        if os.path.basename(str(dst)) == "rollbackcase.swm":
            raise OSError("simulated replace failure")
        return orig_replace(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(
            QInputDialog, "getText", staticmethod(lambda *a, **kw: ("rollbackcase", True))
        )
        mp.setattr("stepwise.ui.macro_library.QMessageBox.warning", lambda *a, **kw: None)
        mp.setattr("stepwise.ui.macro_library.os.replace", flaky_replace)
        lib._on_rename_macro()
    assert orig_swm.is_file()
    assert load_package(str(orig_swm))[0].name == "RollbackCase"
    assert not any(p.name.startswith(".rename_") or p.name.startswith(".backup_") for p in lib_dir.iterdir())

    # 2. Lock acquisition/heartbeat/release serialization prevents stale overwrite/recreate
    locked_swm = tmp_path / "concurrent.swm"
    save_package(Macro(name="Concurrent"), str(locked_swm))
    lock_mod.acquire_lock(str(locked_swm), force=True, token="tok-1")
    lock_mod.acquire_lock(str(locked_swm), force=True, token="tok-2")
    results: list[bool] = []

    def _stale_beats():
        for _ in range(10):
            results.append(lock_mod.heartbeat_lock(str(locked_swm), expected_token="tok-1"))

    t1 = threading.Thread(target=_stale_beats)
    t1.start()
    t1.join(timeout=2.0)
    assert all(r is False for r in results)
    is_locked, info, _ = lock_mod.check_lock_status(str(locked_swm))
    assert is_locked and info is not None and info.token == "tok-2"
    assert lock_mod.release_lock(str(locked_swm), expected_token="tok-2") is True
    assert not os.path.exists(get_lock_file_path(str(locked_swm)) + ".mutex")

    # 3. load_macro_file preserves previous document + lock if destination lock fails, and heartbeat uses UI thread
    monkeypatch.setattr("stepwise.ui.main_window.default_library_directory", lambda: tmp_path)
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)
    swm_a = tmp_path / "docA.swm"
    swm_b = tmp_path / "docB.swm"
    save_package(Macro(name="DocA"), str(swm_a))
    save_package(Macro(name="DocB"), str(swm_b))
    win = MainWindow()
    qtbot.addWidget(win)
    win.load_macro_file(str(swm_a))
    assert win._current_macro.name == "DocA"
    assert win._locked_macro_path == str(swm_a)

    orig_acquire = lock_mod.acquire_lock

    def fail_on_b(path, force=False, token=None):
        if os.path.basename(str(path)) == "docB.swm":
            raise TimeoutError("mutex timeout on share")
        return orig_acquire(path, force=force, token=token)

    monkeypatch.setattr("stepwise.ui.main_window.acquire_lock", fail_on_b)
    warn_hits: list[object] = []
    monkeypatch.setattr("stepwise.ui.main_window.QMessageBox.warning", lambda *a, **kw: warn_hits.append(a))
    win.load_macro_file(str(swm_b))
    assert warn_hits
    assert win._current_macro.name == "DocA"
    assert win._locked_macro_path == str(swm_a)
    assert lock_mod.check_lock_status(str(swm_a))[0] is True

    # Heartbeat loss delivered via AsyncTaskRunner queued callback updates lock ownership cleanly
    win._on_lock_lost_hit = False
    orig_release = lock_mod.release_lock
    orig_release(str(swm_a), expected_token=win._lock_session_token)
    win._on_lock_heartbeat()
    qtbot.waitUntil(lambda: win._locked_macro_path is None, timeout=2000)

    # 4. Type mode default inheritance when adding type_text steps
    win._current_macro.settings.type_mode = "keystrokes"
    win._on_request_add_action("type_text", "per_row", 0)
    assert win._current_macro.per_row[0].mode == "keystrokes"
    win._current_macro.per_row[0].mode = "paste"
    win._current_macro.settings.type_mode = "keystrokes"
    assert win._current_macro.per_row[0].mode == "paste"

    # 5. CaptureOverlay element mode rejects stale epoch & out-of-rect stale hover on rapid click
    import numpy as np

    class FakeScreen:
        def __init__(self, geom: QRect):
            self._geom = geom

        def geometry(self) -> QRect:
            return self._geom

        def devicePixelRatio(self) -> float:
            return 1.0

    scr1 = FakeScreen(QRect(0, 0, 1920, 1080))
    scr2 = FakeScreen(QRect(1920, 0, 1920, 1080))
    mon1 = {"index": 1, "left": 0, "top": 0, "width": 1920, "height": 1080, "scale_percent": 100}
    mon2 = {"index": 2, "left": 1920, "top": 0, "width": 1920, "height": 1080, "scale_percent": 100}
    monkeypatch.setattr(display_utils, "list_monitors", lambda: [mon1, mon2])
    monkeypatch.setattr(co_mod.QApplication, "screens", staticmethod(lambda: [scr1, scr2]))
    monkeypatch.setattr(display_utils.QApplication, "screens", staticmethod(lambda: [scr1, scr2]))
    monkeypatch.setattr(co_mod.QApplication, "primaryScreen", staticmethod(lambda: scr1))
    monkeypatch.setattr(co_mod.QCursor, "pos", staticmethod(lambda: QPoint(100, 100)))
    monkeypatch.setattr(co_mod, "capture_screen", lambda *a, **k: np.full((1080, 1920, 4), 180, dtype=np.uint8))
    monkeypatch.setattr(co_mod.CaptureOverlay, "setGeometry", lambda self, *a, **kw: None)

    elem_a = UIElementInfo(1, 10, "W", "WC", "Button", "btnA", "A", "Button", (10, 10, 40, 20))
    elem_b = UIElementInfo(2, 10, "W", "WC", "Button", "btnB", "B", "Button", (500, 500, 60, 30))
    overlay = co_mod.CaptureOverlay(mode="element", images_dir=str(tmp_path))
    qtbot.addWidget(overlay)
    old_epoch = overlay._inspect_epoch
    overlay.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier))
    overlay._on_element_inspected(20, 20, old_epoch, elem_a)
    assert overlay._hovered_element is None  # Stale monitor epoch ignored

    # Stale hovered elem_a on same screen does not override click inside elem_b
    overlay._hovered_element = elem_a
    overlay._hovered_element_coords = (20, 20)
    monkeypatch.setattr(co_mod, "inspect_element_at", lambda x, y, exclude_self=True: elem_b)
    picked_sel: list[str] = []
    overlay.element_picked.connect(lambda sel, _tx, _ty: picked_sel.append(sel.get("automation_id", "")))
    # Active screen is monitor 2 (ox=1920), click local (520, 515) -> physical (2440, 515) outside elem_a
    overlay.mousePressEvent(
        QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(520.0, 515.0),
            QPointF(520.0, 515.0),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert picked_sel == ["btnB"]


def test_option_a_cleanup_and_guardrails(qtbot, tmp_path, monkeypatch):
    import ast
    import re
    from pathlib import Path

    from stepwise import __version__
    from stepwise.services.lock import LockInfo
    from stepwise.services.updater import ReleaseInfo
    from stepwise.ui.main_window import MainWindow
    from stepwise.ui.strings import Strings, apply_language, get_current_language
    from stepwise.ui.update_dialog import UpdateDialog

    repo_root = Path(__file__).resolve().parent.parent

    # 1. stepwise.spec hiddenimports stays in sync with src/stepwise modules & drops styles.qss
    spec_text = (repo_root / "installer" / "stepwise.spec").read_text(encoding="utf-8")
    assert "styles.qss" not in spec_text
    assert not (repo_root / "src" / "stepwise" / "ui" / "styles.qss").exists()
    spec_ast = ast.parse(spec_text)
    spec_mods: set[str] = set()
    for node in ast.walk(spec_ast):
        if isinstance(node, ast.keyword) and node.arg == "hiddenimports":
            if isinstance(node.value, (ast.List, ast.Tuple)):
                spec_mods = {
                    elt.value
                    for elt in node.value.elts
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                }
                break
    assert spec_mods, "hiddenimports not found in stepwise.spec"
    actual_mods = set()
    for py_file in (repo_root / "src" / "stepwise").rglob("*.py"):
        rel = py_file.relative_to(repo_root / "src").with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        elif parts[-1] == "__main__":
            continue
        actual_mods.add(".".join(parts))
    assert actual_mods - spec_mods == set()

    # 2. All Python source/test files use LF line endings (no accidental CRLF)
    for folder in ("src", "tests"):
        for py_file in (repo_root / folder).rglob("*.py"):
            assert b"\r\n" not in py_file.read_bytes(), f"CRLF found in {py_file}"

    # 3. _check_updates_background routes through AsyncTaskRunner (no raw threading.Thread)
    monkeypatch.setattr("stepwise.ui.main_window.default_library_directory", lambda: tmp_path)
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)
    win = MainWindow()
    qtbot.addWidget(win)
    rel_info = ReleaseInfo(
        tag_name="v9.9.9",
        version="9.9.9",
        html_url="https://github.com/mock/rel",
        body="",
        published_at="2026-12-25T00:00:00Z",
        installer_name="App06_Stepwise_Setup_v9.9.9.exe",
        installer_url="https://mock/setup.exe",
        installer_size=1024,
        checksums_url="https://mock/sums.txt",
    )
    shown: list[ReleaseInfo] = []
    monkeypatch.setattr(win, "_show_update_available", lambda info: shown.append(info))
    monkeypatch.setattr(
        "stepwise.services.updater.fetch_latest_release",
        lambda force=False: (rel_info, "update_available"),
    )
    runner_names: list[str] = []
    orig_run = win._async_runner.run

    def _spy_run(fn, **kwargs):
        runner_names.append(kwargs.get("name", ""))
        return orig_run(fn, **kwargs)

    monkeypatch.setattr(win._async_runner, "run", _spy_run)
    win._check_updates_background()
    qtbot.waitUntil(lambda: len(shown) == 1 and not win._update_check_running, timeout=2000)
    assert runner_names == ["StepwiseBackgroundUpdateCheck"]
    assert shown[0].version == "9.9.9"

    # 4. Localized lock label, move tooltips, and UpdateDialog strings/theme tokens
    orig_lang = get_current_language()
    try:
        apply_language("en")
        win.retranslate_ui()
        en_up_tip = win.btn_move_up.toolTip()

        apply_language("ko")
        win.retranslate_ui()
        assert win.btn_move_up.toolTip() == Strings.Tooltips.MOVE_UP
        assert win.btn_move_down.toolTip() == Strings.Tooltips.MOVE_DOWN
        assert win.btn_move_up.toolTip() != en_up_tip

        lib_dir = tmp_path / "loc_lock_lib"
        lib_dir.mkdir()
        save_package(Macro(name="LockedOne"), str(lib_dir / "LockedOne.swm"))
        monkeypatch.setattr(
            "stepwise.ui.macro_library.check_lock_status",
            lambda _p: (
                True,
                LockInfo(
                    user="alice",
                    machine="PC-01",
                    started_at="2026-12-25T00:00:00Z",
                    heartbeat_at="2026-12-25T00:00:00Z",
                    token="t",
                    pid=1,
                ),
                False,
            ),
        )
        lib = MacroLibraryPanel(str(lib_dir))
        qtbot.addWidget(lib)
        expected_lock = Strings.LOCKED_BY_USER.format(user="alice", machine="PC-01")
        assert expected_lock in lib.list_widget.item(0).text()

        monkeypatch.setattr(
            "stepwise.ui.macro_library.check_lock_status",
            lambda _p: (True, None, False),
        )
        lib.refresh_list()
        assert Strings.LOCKED_GENERIC in lib.list_widget.item(0).text()

        dlg = UpdateDialog(rel_info, is_macro_running=False, is_scheduler_armed=False)
        qtbot.addWidget(dlg)
        assert dlg.subtitle_lbl.text() == Strings.UPDATE_VERSION_COMPARISON.format(
            current=__version__, latest="9.9.9"
        )
        assert Strings.UPDATE_NO_RELEASE_NOTES in dlg.notes_browser.toPlainText()
        dlg._on_download_finished("C:/mock/setup.exe")
        assert Strings.UPDATE_VERIFY_OK in dlg.status_lbl.text()

        update_src = (repo_root / "src" / "stepwise" / "ui" / "update_dialog.py").read_text(
            encoding="utf-8"
        )
        assert re.findall(r"#[0-9a-fA-F]{6}\b", update_src) == []
    finally:
        apply_language(orig_lang)


def test_opus56_audit_fixes(qtbot, tmp_path, monkeypatch):
    import json
    import time

    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from stepwise.services import lock as lock_mod
    from stepwise.ui.main_window import MainWindow
    from stepwise.ui.strings import Strings, apply_language, get_current_language

    lib_dir = tmp_path / "opus56_lib"
    lib_dir.mkdir()
    swm_a = lib_dir / "A_first.swm"
    swm_b = lib_dir / "B_second.swm"
    swm_c = lib_dir / "C_third.swm"
    json_m = lib_dir / "D_plain.json"
    save_package(Macro(name="MacroA", per_row=[ActionItem(type="wait", seconds=1.0)]), str(swm_a))
    save_package(Macro(name="MacroB", per_row=[ActionItem(type="wait", seconds=2.0)]), str(swm_b))
    save_package(Macro(name="MacroC", per_row=[ActionItem(type="wait", seconds=3.0)]), str(swm_c))
    save_package(Macro(name="MacroJson", per_row=[ActionItem(type="wait", seconds=4.0)]), str(json_m))

    monkeypatch.setattr("stepwise.ui.main_window.default_library_directory", lambda: lib_dir)
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False, "language": "ko", "theme": "dark"},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)

    win = MainWindow(library_dir=str(lib_dir))
    qtbot.addWidget(win)

    # 1. [P1] Saving, theme toggle, language toggle must NOT switch away from MacroA via refresh_list
    win.load_macro_file(str(swm_a))
    assert win._current_macro.name == "MacroA"
    win.lib_panel.txt_search.setText("Macro")
    win.lib_panel.txt_search.setText("A_")
    win._on_request_add_action("wait", "per_row", 1)
    assert len(win._current_macro.per_row) == 2
    assert win.save_current_macro() is True
    assert win._current_macro.name == "MacroA"
    assert os.path.normcase(os.path.abspath(win._current_macro_path)) == os.path.normcase(
        os.path.abspath(str(swm_a))
    )
    assert win._undo_stack.can_undo is True
    # Search filter must remain applied after refresh_list()
    visible_items = [
        win.lib_panel.list_widget.item(i).text()
        for i in range(win.lib_panel.list_widget.count())
        if not win.lib_panel.list_widget.item(i).isHidden()
    ]
    assert len(visible_items) == 1 and "A_first.swm" in visible_items[0]
    win.lib_panel.txt_search.clear()
    win._toggle_theme()
    win._toggle_language()
    assert win._current_macro.name == "MacroA"
    assert os.path.normcase(os.path.abspath(win._current_macro_path)) == os.path.normcase(
        os.path.abspath(str(swm_a))
    )

    # 2. [P1] Saving a .json macro keeps valid UTF-8 JSON (not ZIP) and reloads cleanly
    win.load_macro_file(str(json_m))
    assert win._current_macro.name == "MacroJson"
    win._on_request_add_action("wait", "per_row", 1)
    assert win.save_current_macro() is True
    parsed_json = json.loads(json_m.read_text(encoding="utf-8"))
    assert parsed_json["name"] == "MacroJson" and len(parsed_json["per_row"]) == 2
    reloaded_json, _ = load_package(str(json_m))
    assert len(reloaded_json.per_row) == 2

    # 3. [P1] Lock acquired BEFORE loading prevents overwriting colleague's save during conflict prompt
    lock_mod.acquire_lock(str(swm_b), force=True, token="colleague-tok")

    def _confirm_and_colleague_saves(*_a, **_kw):
        save_package(
            Macro(name="MacroB_UpdatedByColleague", per_row=[ActionItem(type="wait", seconds=9.0)]),
            str(swm_b),
        )
        lock_mod.release_lock(str(swm_b), expected_token="colleague-tok")
        return QMessageBox.StandardButton.Yes

    with monkeypatch.context() as mp:
        mp.setattr("stepwise.ui.main_window.QMessageBox.question", _confirm_and_colleague_saves)
        win.load_macro_file(str(swm_b))
    assert win._current_macro.name == "MacroB_UpdatedByColleague"
    assert win._current_macro.per_row[0].seconds == 9.0

    # External modification before save prompts confirmation; declining preserves external file
    save_package(
        Macro(name="MacroB_ExternalEdit", per_row=[ActionItem(type="wait", seconds=7.0)]),
        str(swm_b),
    )
    ext_prompts: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.question",
            lambda _p, title, *_a, **_kw: (
                ext_prompts.append(title),
                QMessageBox.StandardButton.No,
            )[1],
        )
        assert win.save_current_macro() is False
    assert ext_prompts == [Strings.EXTERNAL_MODIFIED_TITLE]
    assert load_package(str(swm_b))[0].name == "MacroB_ExternalEdit"

    # 4. [P1] Read-only share (PermissionError) still opens macro read-only & Save prompts Save As
    orig_acquire = lock_mod.acquire_lock

    def _readonly_on_c(path, force=False, token=None):
        if os.path.basename(str(path)) == "C_third.swm":
            raise PermissionError("read-only network share")
        return orig_acquire(path, force=force, token=token)

    ro_warns: list[str] = []
    save_as_copy = tmp_path / "C_local_copy.swm"
    with monkeypatch.context() as mp:
        mp.setattr("stepwise.ui.main_window.acquire_lock", _readonly_on_c)
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.warning",
            lambda _p, title, *_a, **_kw: ro_warns.append(title),
        )
        win.load_macro_file(str(swm_c))
    assert ro_warns == [Strings.LOCK_READONLY_TITLE]
    assert win._current_macro.name == "MacroC"
    assert win._current_macro_read_only is True
    assert win._locked_macro_path is None
    assert Strings.READONLY_BADGE in win.windowTitle()
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(save_as_copy), "Stepwise Macro (*.swm)"),
        )
        assert win.save_current_macro() is True
    assert save_as_copy.is_file()
    assert win._current_macro_read_only is False

    # 5 & 7. [P2] Lock guard retries PermissionError on contention, verifies token on release, avoids clock skew
    mutex_swm = tmp_path / "mutex_test.swm"
    save_package(Macro(name="Mutex"), str(mutex_swm))
    mutex_path = get_lock_file_path(str(mutex_swm)) + ".mutex"
    # Simulate clock skew: local time.time() is +60s ahead of server mtime, _filesystem_now matches server mtime
    with open(mutex_path, "w", encoding="ascii") as mf:
        mf.write("99999:other-owner-token")
    server_now = time.time() - 60.0
    os.utime(mutex_path, (server_now, server_now))
    with monkeypatch.context() as mp:
        mp.setattr(lock_mod, "_filesystem_now", lambda _d: server_now + 0.5)
        try:
            with lock_mod._cross_process_lock_guard(get_lock_file_path(str(mutex_swm)), timeout=0.05):
                raise AssertionError("Should not break live mutex under clock skew")
        except TimeoutError:
            pass
    assert os.path.exists(mutex_path)
    os.remove(mutex_path)

    # Token-verified release: if mutex is replaced mid-hold, original owner must NOT unlink new owner's mutex
    with lock_mod._cross_process_lock_guard(get_lock_file_path(str(mutex_swm)), timeout=0.5):
        with open(mutex_path, "w", encoding="ascii") as mf:
            mf.write("88888:new-owner-token")
    assert os.path.exists(mutex_path)
    os.remove(mutex_path)

    # Transient PermissionError while reading mutex token during release retries and unlinks cleanly
    open_calls = {"n": 0}
    orig_builtin_open = open

    def _flaky_mutex_open(path, *a, **kw):
        if str(path) == mutex_path:
            open_calls["n"] += 1
            if open_calls["n"] == 1:
                raise PermissionError("transient AV read lock")
        return orig_builtin_open(path, *a, **kw)

    with monkeypatch.context() as mp:
        mp.setattr("builtins.open", _flaky_mutex_open)
        with lock_mod._cross_process_lock_guard(get_lock_file_path(str(mutex_swm)), timeout=0.5):
            pass
    assert open_calls["n"] >= 2
    assert not os.path.exists(mutex_path)

    # Transient PermissionError on os.replace inside _atomic_write_json is retried and succeeds
    replace_calls = {"n": 0}
    orig_lock_replace = lock_mod.os.replace

    def _flaky_lock_replace(src, dst):
        replace_calls["n"] += 1
        if replace_calls["n"] == 1:
            raise PermissionError("transient AV/reader lock")
        return orig_lock_replace(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(lock_mod.os, "replace", _flaky_lock_replace)
        lock_mod.acquire_lock(str(mutex_swm), force=True, token="retry-tok")
    assert replace_calls["n"] == 2
    lock_mod.release_lock(str(mutex_swm), expected_token="retry-tok")

    # 6. [P2] Heartbeat distinguishes transient_error (keeps lock/timer) vs lost (drops lock)
    win.load_macro_file(str(swm_a))
    assert win._locked_macro_path == str(swm_a)
    assert win._lock_timer.isActive() is True
    with monkeypatch.context() as mp:
        mp.setattr("stepwise.ui.main_window.heartbeat_lock_status", lambda *_a, **_kw: "transient_error")
        win._on_lock_heartbeat()
        qtbot.waitUntil(lambda: not win._heartbeat_in_flight, timeout=2000)
    assert win._locked_macro_path == str(swm_a)
    assert win._lock_timer.isActive() is True
    with monkeypatch.context() as mp:
        mp.setattr("stepwise.ui.main_window.heartbeat_lock_status", lambda *_a, **_kw: "lost")
        win._on_lock_heartbeat()
        qtbot.waitUntil(lambda: win._locked_macro_path is None, timeout=2000)
    assert win._lock_timer.isActive() is False

    # 8. [P2] Real right-click on B in QListWidget must NOT change selection or load B while A is active
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    win.load_macro_file(str(swm_a))
    win._on_request_add_action("wait", "per_row", 0)  # A is dirty
    win.show()
    qtbot.waitExposed(win)
    selected_emissions: list[str] = []
    win.lib_panel.macro_selected.connect(selected_emissions.append)
    b_item = next(
        win.lib_panel.list_widget.item(i)
        for i in range(win.lib_panel.list_widget.count())
        if "B_second.swm" in win.lib_panel.list_widget.item(i).text()
    )
    b_pos = win.lib_panel.list_widget.visualItemRect(b_item).center()
    QTest.mousePress(win.lib_panel.list_widget.viewport(), Qt.MouseButton.RightButton, pos=b_pos)
    assert selected_emissions == []
    assert win._current_macro.name == "MacroA"
    assert "A_first.swm" in win.lib_panel.list_widget.selectedItems()[0].text()

    del_targets: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.macro_library.QMessageBox.question",
            lambda _p, _t, msg, *_a, **_kw: (
                del_targets.append(msg),
                QMessageBox.StandardButton.No,
            )[1],
        )
        win.lib_panel._on_delete_macro(str(swm_b))
    assert del_targets and "B_second.swm" in del_targets[0]
    assert win._current_macro.name == "MacroA" and swm_a.is_file() and swm_b.is_file()

    # 8b. [P2] TOCTOU LockConflictError prompts takeover (not silent steal, not read-only), and corrupt load restores colleague lock
    corrupt_swm = lib_dir / "E_corrupt.swm"
    corrupt_swm.write_bytes(b"not-a-valid-zip-file")
    colleague_lock = lock_mod.acquire_lock(str(corrupt_swm), force=True, token="colleague-keep")
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.question",
            lambda *_a, **_kw: QMessageBox.StandardButton.Yes,
        )
        mp.setattr("stepwise.ui.main_window.QMessageBox.critical", lambda *_a, **_kw: None)
        win.load_macro_file(str(corrupt_swm))
    is_lk, restored_info, _ = lock_mod.check_lock_status(str(corrupt_swm))
    assert is_lk and restored_info is not None and restored_info.token == colleague_lock.token
    lock_mod.release_lock(str(corrupt_swm), expected_token="colleague-keep")
    corrupt_swm.unlink()

    # TOCTOU race where lock appears between initial check and acquire_lock(force=False)
    raced_prompts: list[str] = []
    orig_acq = lock_mod.acquire_lock

    def _race_on_b(path, force=False, token=None):
        if os.path.basename(str(path)) == "B_second.swm" and not force:
            lock_mod.acquire_lock(path, force=True, token="racer-tok")
            return orig_acq(path, force=False, token=token)
        return orig_acq(path, force=force, token=token)

    with monkeypatch.context() as mp:
        mp.setattr("stepwise.ui.main_window.acquire_lock", _race_on_b)
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.question",
            lambda _p, title, *_a, **_kw: (
                raced_prompts.append(title),
                QMessageBox.StandardButton.No,
            )[1],
        )
        win.load_macro_file(str(swm_b))
    assert raced_prompts == [Strings.LOCK_CONFLICT_TITLE]
    assert win._current_macro.name == "MacroA"
    lock_mod.release_lock(str(swm_b), expected_token="racer-tok")

    # 8c. [P2] External edit before rename preserves mismatch so saving still warns EXTERNAL_MODIFIED_TITLE
    ren_ext_src = lib_dir / "F_ext_before_rename.swm"
    save_package(Macro(name="OrigF", per_row=[ActionItem(type="wait", seconds=1.0)]), str(ren_ext_src))
    win.lib_panel.refresh_list()
    win.load_macro_file(str(ren_ext_src))
    # Colleague overwrites F_ext_before_rename.swm externally before user renames it
    save_package(Macro(name="ColleagueF", per_row=[ActionItem(type="wait", seconds=8.0)]), str(ren_ext_src))
    with monkeypatch.context() as mp:
        mp.setattr(
            QInputDialog, "getText", staticmethod(lambda *_a, **_kw: ("F_renamed_after_ext", True))
        )
        win.lib_panel._on_rename_macro(str(ren_ext_src))
    ren_ext_prompts: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.question",
            lambda _p, title, *_a, **_kw: (
                ren_ext_prompts.append(title),
                QMessageBox.StandardButton.No,
            )[1],
        )
        assert win.save_current_macro() is False
    assert ren_ext_prompts == [Strings.EXTERNAL_MODIFIED_TITLE]

    # 9. [P2] Normal .swm rename rolls back newly created file if os.remove(orig_path) fails
    orig_remove = os.remove

    def _fail_remove_c(path):
        if os.path.basename(str(path)) == "C_third.swm":
            raise OSError("file busy")
        return orig_remove(path)

    with monkeypatch.context() as mp:
        mp.setattr(
            QInputDialog, "getText", staticmethod(lambda *_a, **_kw: ("C_renamed_fail", True))
        )
        mp.setattr("stepwise.ui.macro_library.QMessageBox.warning", lambda *_a, **_kw: None)
        mp.setattr("stepwise.ui.macro_library.os.remove", _fail_remove_c)
        win.lib_panel._on_rename_macro(str(swm_c))
    assert swm_c.is_file()
    assert not (lib_dir / "C_renamed_fail.swm").exists()

    # 10. [P3] Status bar messages localize in KO mode (both SCREEN_MATCH and SCREEN_MISMATCH)
    orig_lang = get_current_language()
    try:
        apply_language("ko")
        win._on_row_status_override(5, "Done")
        assert "#5행" in win.status_bar.currentMessage()
        win._on_run_only_row(999)
        assert "#999행" in win.status_bar.currentMessage()
        rec = win._current_macro.recorded_screen
        with monkeypatch.context() as mp:
            mp.setattr(
                "stepwise.ui.main_window.get_screen_info",
                lambda: {
                    "width": rec.width,
                    "height": rec.height,
                    "scale_percent": rec.scale_percent,
                    "monitor_count": 1,
                },
            )
            win._update_status_bar_screen_info()
            assert "화면 " in win.lbl_screen_info.text() and "일치" in win.lbl_screen_info.text()
            mp.setattr(
                "stepwise.ui.main_window.get_screen_info",
                lambda: {
                    "width": rec.width + 100,
                    "height": rec.height,
                    "scale_percent": rec.scale_percent,
                    "monitor_count": 1,
                },
            )
            win._update_status_bar_screen_info()
            assert "화면 " in win.lbl_screen_info.text() and "다름" in win.lbl_screen_info.text()
    finally:
        apply_language(orig_lang)






