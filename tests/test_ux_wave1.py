"""Regression tests for UX Wave 1:
- Image thumbnail previews in PropertiesPanel (image actions, Guard, Verify) & RunSummaryDialog
- DataPanel horizontal chip scroll, Excel sheet/header & CSV encoding/delimiter options, status summary & filter, localized headers
- ActionTree filter modes, expand/collapse all, and Space toggle-enabled with Undo/Redo
- MainWindow Macro menu (Save As, Import, Export) & Help menu (AboutDialog, ShortcutsDialog, User Manual)
"""

from __future__ import annotations

import os
from pathlib import Path

import openpyxl
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest

from stepwise.core.errors import StepFailure
from stepwise.core.models import ActionItem, ImageCondition, Macro
from stepwise.core.package import load_package, save_package
from stepwise.engine.runner import RunSummary
from stepwise.ui.action_tree import ActionTreeWidget
from stepwise.ui.data_panel import DataPanel
from stepwise.ui.help_dialogs import AboutDialog, ShortcutsDialog, resolve_user_manual_target
from stepwise.ui.image_preview import ImagePreviewDialog, ImageThumbnailLabel
from stepwise.ui.main_window import MainWindow
from stepwise.ui.properties_panel import PropertiesPanel
from stepwise.ui.run_summary import RunSummaryDialog
from stepwise.ui.strings import Strings, apply_language, get_current_language


def _write_png(path: Path, width: int = 80, height: int = 40) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(QColor(40, 120, 220))
    assert img.save(str(path), "PNG")


def test_image_thumbnails_in_properties_and_run_summary(qtbot, tmp_path):
    pkg_dir = tmp_path / "pkg"
    btn_png = pkg_dir / "images" / "save_btn.png"
    guard_png = pkg_dir / "images" / "guard_hdr.png"
    verify_png = pkg_dir / "images" / "verify_ok.png"
    shot_png = tmp_path / "failure_shot.png"
    _write_png(btn_png, 120, 60)
    _write_png(guard_png, 90, 30)
    _write_png(verify_png, 100, 40)
    _write_png(shot_png, 320, 180)

    panel = PropertiesPanel()
    qtbot.addWidget(panel)
    panel.set_package_dir(str(pkg_dir))

    # Image action thumbnail loads and reflects pixel dimensions
    img_act = ActionItem(type="click_image", image="images/save_btn.png")
    panel.set_action(img_act)
    assert panel.lbl_img_preview is not None
    assert not panel.lbl_img_preview.isHidden()
    assert panel.lbl_img_preview.pixel_size == (120, 60)

    # Missing image shows warning instead of crashing
    panel.txt_image.setText("images/does_not_exist.png")
    assert not panel.lbl_img_preview.isHidden()
    assert Strings.IMG_PREVIEW_MISSING in panel.lbl_img_preview.text()

    # Clearing path hides thumbnail
    panel.txt_image.setText("")
    assert panel.lbl_img_preview.isHidden()

    # Guard & Verify thumbnails on click action
    click_act = ActionItem(
        type="click",
        x=10,
        y=20,
        guard=ImageCondition(image="images/guard_hdr.png"),
        verify=ImageCondition(image="images/verify_ok.png"),
    )
    panel.set_action(click_act)
    assert panel.lbl_guard_preview is not None and panel.lbl_guard_preview.pixel_size == (90, 30)
    assert panel.lbl_verify_preview is not None and panel.lbl_verify_preview.pixel_size == (100, 40)

    # Full-size preview dialog renders cleanly
    prev_dlg = ImagePreviewDialog(str(btn_png))
    qtbot.addWidget(prev_dlg)
    assert "120 x 60" in prev_dlg.lbl_info.text()

    # Direct ImageThumbnailLabel widget behavior
    thumb = ImageThumbnailLabel(max_width=100, max_height=50)
    qtbot.addWidget(thumb)
    assert thumb.set_image_path(str(btn_png)) is True
    assert thumb.set_image_path(None) is False
    assert thumb.isHidden()

    # RunSummaryDialog shows inline failure screenshot preview
    summary = RunSummary(
        run_id="run-001",
        macro_name="InvoiceFlow",
        started_at="2026-12-27T10:00:00",
        finished_at="2026-12-27T10:00:04",
        duration_sec=3.5,
        total_rows=5,
        done_count=2,
        failed_count=1,
        interrupted_count=0,
        skipped_count=0,
        failure=StepFailure(message="Button not found", step_id="st-1", row_number=3),
        screenshot_path=str(shot_png),
        failed_row_numbers=[3],
    )
    dlg = RunSummaryDialog(summary)
    qtbot.addWidget(dlg)
    assert dlg.lbl_screenshot_preview is not None
    assert not dlg.lbl_screenshot_preview.isHidden()
    assert dlg.lbl_screenshot_preview.pixel_size == (320, 180)


def test_data_panel_options_scrollable_chips_and_status_filter(qtbot, tmp_path):
    # Create multi-sheet Excel with header on row 2 in Sheet2
    xlsx_path = tmp_path / "multi_sheet.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Orders"
    ws1.append(["OrderNo", "Amount", "Col3", "Col4", "Col5", "Col6", "Col7", "Col8", "Col9", "Col10"])
    ws1.append(["ORD-1", 100, "a", "b", "c", "d", "e", "f", "g", "h"])
    ws1.append(["ORD-2", 200, "a", "b", "c", "d", "e", "f", "g", "h"])
    ws1.append(["ORD-3", 300, "a", "b", "c", "d", "e", "f", "g", "h"])

    ws2 = wb.create_sheet("Vendors")
    ws2.append(["Report Title Banner", ""])
    ws2.append(["VendorCode", "VendorName"])
    ws2.append(["V001", "Acme Corp"])
    wb.save(str(xlsx_path))

    # Create semicolon-delimited CSV
    csv_path = tmp_path / "semi.csv"
    csv_path.write_text("Code;Name\nA1;Alpha\nB2;Beta\n", encoding="utf-8")

    orig_lang = get_current_language()
    try:
        apply_language("ko")
        panel = DataPanel()
        qtbot.addWidget(panel)

        # Load Excel -> scrollable chips, localized headers, sheet picker visible
        assert panel.load_file(str(xlsx_path)) is True
        assert not panel.chips_scroll.isHidden()
        assert panel.table.horizontalHeaderItem(0).text() == Strings.DATA_COL_ROW
        assert panel.table.horizontalHeaderItem(1).text() == Strings.DATA_COL_STATUS
        assert panel.cmb_sheet.count() == 2
        assert not panel.options_widget.isHidden()
        assert not panel.cmb_sheet.isHidden()
        assert panel.cmb_encoding.isHidden()

        # Status summary & filter
        panel.update_row_status(2, "Done")
        panel.update_row_status(3, "Failed", reason="Timeout")
        panel.update_row_status(4, "Skipped")
        assert "완료 1" in panel.lbl_status_summary.text()
        assert "실패 1" in panel.lbl_status_summary.text()
        assert "건너뜀 1" in panel.lbl_status_summary.text()

        failed_idx = panel.cmb_status_filter.findData("failed")
        panel.cmb_status_filter.setCurrentIndex(failed_idx)
        assert panel.table.isRowHidden(0) is True
        assert panel.table.isRowHidden(1) is False
        assert panel.table.isRowHidden(2) is True

        panel.cmb_status_filter.setCurrentIndex(panel.cmb_status_filter.findData("all"))
        assert panel.table.isRowHidden(0) is False

        # Switch to Vendors sheet with header_row = 2
        assert panel.load_file(str(xlsx_path), sheet="Vendors", header_row=2) is True
        assert panel._headers == ["VendorCode", "VendorName"]
        assert len(panel._rows) == 1 and panel._rows[0]["VendorCode"] == "V001"
        assert panel.get_data_source_options()["sheet"] == "Vendors"
        assert panel.get_data_source_options()["header_row"] == 2

        # Load CSV -> encoding/delimiter selectors shown, sheet hidden
        assert panel.load_file(str(csv_path), delimiter=";") is True
        assert panel._headers == ["Code", "Name"]
        assert panel.cmb_sheet.isHidden()
        assert not panel.cmb_encoding.isHidden()
        assert not panel.cmb_delimiter.isHidden()
    finally:
        apply_language(orig_lang)


def test_action_tree_filters_expand_collapse_and_space_toggle(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("stepwise.ui.main_window.default_library_directory", lambda: tmp_path)
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False, "language": "ko", "theme": "dark"},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)

    win = MainWindow(library_dir=str(tmp_path))
    qtbot.addWidget(win)

    a_guard = ActionItem(
        type="click", x=10, y=20, note="WithGuard", guard=ImageCondition(image="images/g.png")
    )
    a_disabled = ActionItem(type="wait", seconds=1.0, enabled=False, note="DisabledStep")
    a_var = ActionItem(type="type_text", text="Order {OrderNo}", note="VarStep")
    grp = ActionItem(type="group", name="Grp1", items=[a_var])
    macro = Macro(name="FilterTest", per_row=[a_guard, a_disabled, grp])
    win._current_macro = macro
    win.action_tree.load_macro(macro)

    tree_w: ActionTreeWidget = win.action_tree

    # Guard/Verify filter shows only a_guard
    tree_w.cmb_filter.setCurrentIndex(tree_w.cmb_filter.findData("guard_verify"))
    assert not tree_w._find_node_by_step_id(a_guard.id).isHidden()
    assert tree_w._find_node_by_step_id(a_disabled.id).isHidden()
    assert tree_w._find_node_by_step_id(a_var.id).isHidden()

    # Disabled filter shows only a_disabled
    tree_w.cmb_filter.setCurrentIndex(tree_w.cmb_filter.findData("disabled"))
    assert tree_w._find_node_by_step_id(a_guard.id).isHidden()
    assert not tree_w._find_node_by_step_id(a_disabled.id).isHidden()

    # Variables filter shows a_var AND keeps its parent group visible
    tree_w.cmb_filter.setCurrentIndex(tree_w.cmb_filter.findData("variables"))
    assert not tree_w._find_node_by_step_id(a_var.id).isHidden()
    assert not tree_w._find_node_by_step_id(grp.id).isHidden()
    assert tree_w._find_node_by_step_id(a_guard.id).isHidden()

    # Reset filter to all
    tree_w.cmb_filter.setCurrentIndex(tree_w.cmb_filter.findData("all"))
    assert not tree_w._find_node_by_step_id(a_guard.id).isHidden()

    # Collapse / Expand all groups
    grp_node = tree_w._find_node_by_step_id(grp.id)
    tree_w.collapse_all_groups()
    assert grp_node.isExpanded() is False
    tree_w.expand_all_nodes()
    assert grp_node.isExpanded() is True

    # Space shortcut toggles enabled state with full Undo/Redo support
    tree_w.rebuild_tree(select_id=a_guard.id)
    with qtbot.waitExposed(win):
        win.show()
    win.activateWindow()
    tree_w.tree.setFocus()
    qtbot.waitUntil(tree_w.tree.hasFocus)
    assert a_guard.enabled is True
    QTest.keyClick(tree_w.tree, Qt.Key.Key_Space)
    assert a_guard.enabled is False
    win._undo_edit()
    assert win._current_macro.per_row[0].enabled is True
    win._redo_edit()
    assert win._current_macro.per_row[0].enabled is False


def test_menus_save_as_import_export_and_help_dialogs(qtbot, tmp_path, monkeypatch):
    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    monkeypatch.setattr("stepwise.ui.main_window.default_library_directory", lambda: lib_dir)
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False, "language": "ko", "theme": "dark"},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)

    win = MainWindow(library_dir=str(lib_dir))
    qtbot.addWidget(win)
    win._add_quick_action("wait")

    # 1. Save As switches active path & acquires lock
    save_as_target = lib_dir / "SavedAs.swm"
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(save_as_target), "Stepwise Macro (*.swm)"),
        )
        assert win.save_current_macro_as() is True
    assert save_as_target.is_file()
    assert os.path.normcase(os.path.abspath(win._current_macro_path)) == os.path.normcase(
        os.path.abspath(str(save_as_target))
    )

    # 2. Export writes standalone .swm copy WITHOUT changing active path or lock
    export_target = tmp_path / "exported_copy.swm"
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(export_target), "Stepwise Macro (*.swm)"),
        )
        assert win._export_macro_file() is True
    assert export_target.is_file()
    assert os.path.normcase(os.path.abspath(win._current_macro_path)) == os.path.normcase(
        os.path.abspath(str(save_as_target))
    )
    exported_m, _ = load_package(str(export_target))
    assert len(exported_m.per_row) == 1

    # 3. Import copies external .swm into library dir and loads it
    ext_swm = tmp_path / "ExternalMacro.swm"
    save_package(Macro(name="ExternalFlow", per_row=[ActionItem(type="key", keys="Enter")]), str(ext_swm))
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getOpenFileName",
            lambda *_a, **_kw: (str(ext_swm), "Stepwise Macro (*.swm *.json)"),
        )
        imported = win._import_macro_file()
    assert imported is not None
    assert Path(imported).parent.resolve() == lib_dir.resolve()
    assert win._current_macro.name == "ExternalFlow"

    # 4. Dedicated AboutDialog, ShortcutsDialog, and manual target resolution
    about_dlg = AboutDialog(on_check_updates=lambda: None)
    qtbot.addWidget(about_dlg)
    assert "v0.5.2" in about_dlg.lbl_version.text()

    sc_dlg = ShortcutsDialog()
    qtbot.addWidget(sc_dlg)
    assert sc_dlg.windowTitle() == Strings.SHORTCUTS_WINDOW_TITLE

    ko_target, ko_local = resolve_user_manual_target("ko")
    assert ko_local is True and ko_target.endswith("USER_MANUAL.ko.md")
    en_target, en_local = resolve_user_manual_target("en")
    assert en_local is True and en_target.endswith("USER_MANUAL.md")

    # 5. Menu bar contains Save As, Import, Export, User Manual, Shortcuts, About
    menu_actions: list[str] = []
    for top_act in win.menuBar().actions():
        sub = top_act.menu()
        if sub:
            menu_actions.extend(a.text() for a in sub.actions() if not a.isSeparator())
    assert any(Strings.MENU_SAVE_AS in t for t in menu_actions)
    assert any(Strings.MENU_IMPORT_MACRO in t for t in menu_actions)
    assert any(Strings.MENU_EXPORT_MACRO in t for t in menu_actions)
    assert any(Strings.MENU_USER_MANUAL in t for t in menu_actions)
    assert any(Strings.MENU_SHORTCUTS in t for t in menu_actions)
    assert any(Strings.MENU_ABOUT in t for t in menu_actions)


def test_ux_wave1_opus56_hardening(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QMessageBox

    from stepwise.services import lock as lock_mod
    from stepwise.ui import help_dialogs as hd_mod

    lib_dir = tmp_path / "hardening_lib"
    lib_dir.mkdir()
    monkeypatch.setattr("stepwise.ui.main_window.default_library_directory", lambda: lib_dir)
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False, "language": "ko", "theme": "dark"},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)

    # Workbook where Sheet1 is "Notes" and ACTIVE sheet is "Data" (index 1)
    xlsx_path = tmp_path / "active_sheet_wb.xlsx"
    wb = openpyxl.Workbook()
    ws_notes = wb.active
    ws_notes.title = "Notes"
    ws_notes.append(["NoteCol"])
    ws_notes.append(["Just a note"])
    ws_data = wb.create_sheet("Data")
    ws_data.append(["Banner", ""])
    ws_data.append(["VendorCode", "Amount"])
    ws_data.append(["V100", "500"])
    ws_data.append(["V200", "600"])
    wb.active = 1
    wb.save(str(xlsx_path))

    win = MainWindow(library_dir=str(lib_dir))
    qtbot.addWidget(win)

    # 1 & 3. Active sheet is default (not Notes) and stays None (unpinned) until explicitly changed
    assert win.data_panel.load_file(str(xlsx_path)) is True
    assert win.data_panel._display_sheet == "Data"
    assert win.data_panel._source_sheet is None
    assert win.data_panel.load_file(str(xlsx_path), sheet="Data", header_row=2) is True
    assert win.data_panel._headers == ["VendorCode", "Amount"]

    saved_swm = lib_dir / "WithDataOpts.swm"
    win._current_macro_path = str(saved_swm)
    assert win.save_current_macro() is True
    win.close()

    # Open fresh window & reconnect -> must restore sheet="Data" and header_row=2
    win2 = MainWindow(library_dir=str(lib_dir))
    qtbot.addWidget(win2)
    win2._user_settings["recent_data_files"] = {
        win2._macro_key(str(saved_swm)): str(xlsx_path)
    }
    win2.load_macro_file(str(saved_swm))
    win2.data_panel._on_reconnect_clicked()
    assert win2.data_panel._source_sheet == "Data"
    assert win2.data_panel._source_header_row == 2
    assert win2.data_panel._headers == ["VendorCode", "Amount"]

    # File choose/drop with a new monthly workbook (different sheet name) inherits header_row=2 safely
    monthly_xlsx = tmp_path / "december_monthly.xlsx"
    wb_m = openpyxl.Workbook()
    ws_dec = wb_m.active
    ws_dec.title = "December"
    ws_dec.append(["Monthly Report", ""])
    ws_dec.append(["VendorCode", "Amount"])
    ws_dec.append(["V999", "900"])
    wb_m.save(str(monthly_xlsx))
    assert win2.data_panel._load_file_with_macro_defaults(str(monthly_xlsx)) is True
    assert win2.data_panel._source_header_row == 2
    assert win2.data_panel._source_sheet is None
    assert win2.data_panel._headers == ["VendorCode", "Amount"]
    # Reload original 2-row workbook (sheet="Data", header_row=2)
    assert win2.data_panel.load_file(str(xlsx_path), sheet="Data", header_row=2) is True
    # File whose headers are on row 1 (row 2 has duplicate values X, N, N) -> fallback to defaults
    row1_dup_xlsx = tmp_path / "row1_headers_dup_row2.xlsx"
    wb_r1 = openpyxl.Workbook()
    ws_r1 = wb_r1.active
    ws_r1.append(["ColA", "ColB", "ColC"])
    ws_r1.append(["X", "N", "N"])
    wb_r1.save(str(row1_dup_xlsx))
    retry_prompts: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.data_panel.QMessageBox.question",
            lambda _p, title, *_a, **_kw: (
                retry_prompts.append(title),
                QMessageBox.StandardButton.Yes,
            )[1],
        )
        assert win2.data_panel._load_file_with_macro_defaults(str(row1_dup_xlsx)) is True
    assert retry_prompts == [Strings.DATA_LOAD_ERROR_TITLE]
    assert win2.data_panel._source_header_row == 1
    assert win2.data_panel._headers == ["ColA", "ColB", "ColC"]

    # Reload original 2-row workbook (sheet="Data") and verify corrupt xlsx fails gracefully
    assert win2.data_panel.load_file(str(xlsx_path), sheet="Data", header_row=2) is True
    corrupt_xlsx = tmp_path / "corrupt.xlsx"
    corrupt_xlsx.write_bytes(b"not a valid zip or xlsx")
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.data_panel.QMessageBox.question",
            lambda *_a, **_kw: QMessageBox.StandardButton.No,
        )
        mp.setattr("stepwise.ui.data_panel.QMessageBox.warning", lambda *_a, **_kw: None)
        assert win2.data_panel._load_file_with_macro_defaults(str(corrupt_xlsx)) is False
    assert win2.data_panel._headers == ["VendorCode", "Amount"]

    # Undo of an action step actually reverts the step in one Undo AND preserves live data_source
    steps_before = len(win2._current_macro.per_row)
    win2._add_quick_action("wait")
    assert len(win2._current_macro.per_row) == steps_before + 1
    win2._undo_edit()
    assert len(win2._current_macro.per_row) == steps_before
    assert win2._current_macro.data_source is not None
    assert win2._current_macro.data_source.header_row == 2

    # Missing explicit sheet raises error instead of silently falling back to another sheet
    with monkeypatch.context() as mp:
        mp.setattr("stepwise.ui.data_panel.QMessageBox.warning", lambda *_a, **_kw: None)
        assert win2.data_panel.load_file(str(xlsx_path), sheet="NoSuchSheet") is False

    # 2. Unfocused wheel on combo/spin is ignored & Apply prompts before clearing Done statuses
    win2.data_panel.update_row_status(3, "Done")
    win2.data_panel.cmb_sheet.clearFocus()
    wheel_ev = QWheelEvent(
        QPointF(5, 5),
        QPointF(5, 5),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    win2.data_panel.cmb_sheet.wheelEvent(wheel_ev)
    assert win2.data_panel._row_statuses.get(3) == "Done"

    # Changing option & clicking Apply with Done row prompts; declining keeps Done status intact
    win2.data_panel.spin_header_row.setValue(1)
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.data_panel.QMessageBox.question",
            lambda *_a, **_kw: QMessageBox.StandardButton.No,
        )
        win2.data_panel._on_apply_source_options()
    assert win2.data_panel._source_header_row == 2
    assert win2.data_panel._row_statuses.get(3) == "Done"

    # 8 (DataPanel). Hidden selection does NOT jump, shows accurate prompt, and restores on Failed->Running->Failed
    win2.data_panel.table.setCurrentCell(0, 0)  # Row 3 (Done)
    win2.data_panel.cmb_status_filter.setCurrentIndex(
        win2.data_panel.cmb_status_filter.findData("incomplete")
    )
    assert win2.data_panel.table.isRowHidden(0) is True
    assert win2.data_panel.has_visible_rows() is True
    # Must NOT silently jump to another row after hiding the selected row
    assert win2.data_panel.get_selected_visible_row_index() is None
    # Clicking Test 1 Row while visible rows exist tells user to select a row (not "no visible rows")
    info_msgs: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.information",
            lambda _p, _t, msg, *_a, **_kw: info_msgs.append(msg),
        )
        win2._on_test_1_row_clicked()
    assert info_msgs == [Strings.TEST_1_ROW_SELECT_ROW]

    # Temporary hide (Failed -> Running -> Failed) under "failed" filter restores selection
    win2.data_panel.update_row_status(4, "Failed")
    win2.data_panel.cmb_status_filter.setCurrentIndex(
        win2.data_panel.cmb_status_filter.findData("failed")
    )
    win2.data_panel.table.setCurrentCell(1, 0)  # Row 4 (Failed)
    assert win2.data_panel.get_selected_visible_row_index() == 1
    win2.data_panel.update_row_status(4, "Running")
    assert win2.data_panel.table.isRowHidden(1) is True
    assert win2.data_panel.get_selected_visible_row_index() is None
    win2.data_panel.update_row_status(4, "Failed")
    assert win2.data_panel.table.isRowHidden(1) is False
    assert win2.data_panel.get_selected_visible_row_index() == 1

    # Marking row 4 Done hides the last visible row -> NO_VISIBLE message
    win2.data_panel.update_row_status(4, "Done")
    assert win2.data_panel.has_visible_rows() is False
    info_msgs.clear()
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.information",
            lambda _p, _t, msg, *_a, **_kw: info_msgs.append(msg),
        )
        win2._on_test_1_row_clicked()
    assert info_msgs == [Strings.TEST_1_ROW_NO_VISIBLE]

    # 4. Save As onto current file runs external-modification guard
    save_package(Macro(name="ExternalChange"), str(saved_swm))
    ext_hits: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(saved_swm), "Stepwise Macro (*.swm)"),
        )
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.question",
            lambda _p, title, *_a, **_kw: (
                ext_hits.append(title),
                QMessageBox.StandardButton.No,
            )[1],
        )
        assert win2.save_current_macro_as() is False
    assert ext_hits == [Strings.EXTERNAL_MODIFIED_TITLE]

    # 5. Export blocks overwriting active file & checks lock on external locked file
    blocked_export: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(saved_swm), "Stepwise Macro (*.swm)"),
        )
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.warning",
            lambda _p, _t, msg, *_a, **_kw: blocked_export.append(msg),
        )
        assert win2._export_macro_file() is False
    assert blocked_export == [Strings.EXPORT_SAME_FILE_BLOCKED]

    locked_dest = tmp_path / "locked_export.swm"
    save_package(Macro(name="LockedDest"), str(locked_dest))
    lock_mod.acquire_lock(str(locked_dest), force=True, token="other-user")
    lock_prompts: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(locked_dest), "Stepwise Macro (*.swm)"),
        )
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.question",
            lambda _p, title, *_a, **_kw: (
                lock_prompts.append(title),
                QMessageBox.StandardButton.No,
            )[1],
        )
        assert win2._export_macro_file() is False
    assert lock_prompts == [Strings.LOCK_CONFLICT_TITLE]
    lock_mod.release_lock(str(locked_dest), expected_token="other-user")

    # 6. Import .json bundles referenced images into a self-contained .swm in library
    json_src_dir = tmp_path / "ext_json_pkg"
    _write_png(json_src_dir / "btn.png", 50, 25)
    json_src = json_src_dir / "WithImg.json"
    save_package(
        Macro(name="JsonWithImg", per_row=[ActionItem(type="click_image", image="btn.png")]),
        str(json_src),
    )
    win2._mark_saved()
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getOpenFileName",
            lambda *_a, **_kw: (str(json_src), "Stepwise Macro (*.swm *.json)"),
        )
        imported_path = win2._import_macro_file()
    assert imported_path is not None and imported_path.endswith(".swm")
    assert win2._current_macro.per_row[0].image == "images/btn.png"
    assert os.path.isfile(os.path.join(win2._package_dir, "images", "btn.png"))

    # 7. Absolute image path -> Save As .swm -> Save again + Preflight all succeed without breaking refs
    abs_pic = tmp_path / "external_abs_pic.png"
    _write_png(abs_pic, 40, 20)
    win2._current_macro.per_row[0].image = str(abs_pic)
    swm_abs_out = lib_dir / "AbsImgSaved.swm"
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(swm_abs_out), "Stepwise Macro (*.swm)"),
        )
        assert win2.save_current_macro_as() is True
    # Subsequent save and preflight succeed because live refs & _package_dir remain consistent
    assert win2.save_current_macro() is True
    reloaded_abs, _ = load_package(str(swm_abs_out))
    assert reloaded_abs.per_row[0].image.startswith("images/")

    # Save As rejects .json (must use .swm); delete image step -> Save As .swm -> Undo preserves image
    json_out = tmp_path / "out_dir" / "Blocked.json"
    swm_undo_out = lib_dir / "UndoSafe.swm"
    swm_warns: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(json_out), "Stepwise Macro (*.swm)"),
        )
        mp.setattr(
            "stepwise.ui.main_window.QMessageBox.warning",
            lambda _p, _t, msg, *_a, **_kw: swm_warns.append(msg),
        )
        assert win2.save_current_macro_as() is False
    assert swm_warns == [Strings.SWM_ONLY_SAVE_MSG]
    assert not json_out.exists()

    win2._on_request_delete_action(win2._current_macro.per_row[0])
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(swm_undo_out), "Stepwise Macro (*.swm)"),
        )
        assert win2.save_current_macro_as() is True
    win2._undo_edit()
    assert len(win2._current_macro.per_row) == 1
    assert win2.save_current_macro() is True

    # 8 (ActionTree) & 9. Space toggles PropertiesPanel.chk_enabled, and hidden filtered node is deselected
    act_toggle = ActionItem(type="wait", seconds=1.0, enabled=False)
    win2._current_macro = Macro(name="ToggleSync", per_row=[act_toggle])
    win2.action_tree.load_macro(win2._current_macro)
    win2.action_tree.rebuild_tree(select_id=act_toggle.id)
    assert win2.prop_panel.chk_enabled.isChecked() is False
    # Under "all" filter, toggling updates PropertiesPanel.chk_enabled immediately
    win2._on_request_toggle_enabled([act_toggle])
    assert act_toggle.enabled is True
    assert win2.prop_panel.chk_enabled.isChecked() is True
    # Toggle back off, switch to "disabled" filter, toggle on -> node is hidden AND deselected
    win2._on_request_toggle_enabled([act_toggle])
    assert act_toggle.enabled is False
    win2.action_tree.cmb_filter.setCurrentIndex(
        win2.action_tree.cmb_filter.findData("disabled")
    )
    win2._on_request_toggle_enabled([act_toggle])
    assert act_toggle.enabled is True
    assert win2.action_tree._get_selected_actions() == []

    # 10. Manual opener falls back to GitHub URL if os.startfile fails (no .md association)
    opened_urls: list[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(hd_mod.os, "startfile", lambda _p: (_ for _ in ()).throw(OSError("no assoc")))
        mp.setattr(
            hd_mod.QDesktopServices,
            "openUrl",
            staticmethod(lambda url: (opened_urls.append(url.toString()), True)[1]),
        )
        assert hd_mod.open_user_manual_with_fallback(win2, "ko") is True
    assert opened_urls == [hd_mod.GITHUB_MANUAL_URLS["ko"]]

    # 11. CLI only applies saved data_source options when --data extension matches ds.type
    import stepwise.cli as cli_mod
    from stepwise.core.models import DataSourceConfig

    csv_macro_path = tmp_path / "csv_opts_macro.swm"
    save_package(
        Macro(
            name="CsvOptsMacro",
            data_source=DataSourceConfig(
                type="csv", header_row=3, encoding="cp949", delimiter=";"
            ),
            per_row=[ActionItem(type="wait", seconds=0.0)],
        ),
        str(csv_macro_path),
    )
    cli_read_calls: list[dict[str, object]] = []
    real_read_data_file = cli_mod.read_data_file

    def _spy_read_data_file(path: str, **kwargs: object):
        cli_read_calls.append({"path": path, **kwargs})
        return real_read_data_file(path, **kwargs)

    class _DummyHotkeys:
        def start(self) -> None:
            pass

        def register_hotkey(self, *_a: object, **_kw: object) -> int:
            return 1

        def stop(self) -> None:
            pass

    with monkeypatch.context() as mp:
        mp.setattr(cli_mod, "read_data_file", _spy_read_data_file)
        mp.setattr(cli_mod, "GlobalHotkeyManager", _DummyHotkeys)
        mp.setattr(
            cli_mod,
            "run_macro",
            lambda *_a, **_kw: RunSummary(
                run_id="cli-test",
                macro_name="CsvOptsMacro",
                started_at="2026-12-27T00:00:00",
                finished_at="2026-12-27T00:00:01",
                duration_sec=0.1,
                total_rows=1,
                done_count=1,
                failed_count=0,
                interrupted_count=0,
                skipped_count=0,
            ),
        )
        mp.setattr(
            cli_mod.sys,
            "argv",
            ["stepwise-cli", "run", str(csv_macro_path), "--data", str(row1_dup_xlsx), "--countdown", "0"],
        )
        cli_mod.main()
    assert len(cli_read_calls) == 1
    assert cli_read_calls[0]["header_row"] == 1
    assert cli_read_calls[0]["sheet"] is None
    assert cli_read_calls[0]["encoding"] is None
    assert cli_read_calls[0]["delimiter"] is None


