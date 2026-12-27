"""Main Application Window implementing Section 12.1 specifications.

Assembles:
- Macro Library panel (left)
- 3-Section Action Tree and manipulation tools (center)
- Properties editor and Data preview panels (bottom/tabs)
- Primary Toolbar ([Run], [Pause], [Stop], [Settings])
- In-App Shortcuts (Ctrl+S, Ctrl+O, F5, Del)
- Pick (F8) and Capture (F9) overlay integration
- Runner thread with FloatingRunPanel, PreflightDialog, and RunSummaryDialog
"""

from __future__ import annotations

import copy
import logging
import os
import tempfile
import threading
import uuid
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from stepwise.core.app_paths import (
    default_library_directory,
    default_results_directory,
    load_user_settings,
    save_user_settings,
)
from stepwise.core.models import ActionItem, Macro, macro_settings_from_user_settings
from stepwise.core.package import load_package, save_package
from stepwise.engine.errors import StepFailure
from stepwise.engine.runner import RunSummary, run_macro
from stepwise.engine.timing import ExecutionController, SpeedMode
from stepwise.services.hotkeys import GlobalHotkeyManager
from stepwise.services.lock import (
    LockConflictError,
    acquire_lock,
    check_lock_status,
    heartbeat_lock,
    heartbeat_lock_status,
    is_lock_owned_by,
    release_lock,
    restore_lock,
)
from stepwise.services.screen import get_screen_info
from stepwise.ui.action_tree import ActionTreeWidget
from stepwise.ui.async_worker import AsyncTaskRunner
from stepwise.ui.capture_overlay import CaptureOverlay
from stepwise.ui.data_panel import DataPanel
from stepwise.ui.execution_coordinator import ExecutionCoordinator
from stepwise.ui.execution_helpers import (
    find_step_click_target,
    macro_uses_reserved_hotkey,
    sanitize_webhook_error_details,
)
from stepwise.ui.macro_document_controller import MacroDocumentController
from stepwise.ui.macro_edit_controller import MacroEditController
from stepwise.ui.macro_history import MacroUndoStack
from stepwise.ui.macro_library import MacroLibraryPanel
from stepwise.ui.preflight_dialog import PreflightDialog, localize_issue
from stepwise.ui.properties_panel import PropertiesPanel
from stepwise.ui.run_panel import FloatingRunPanel
from stepwise.ui.run_summary import RunSummaryDialog
from stepwise.ui.scheduler_dialog import SchedulerDialog
from stepwise.ui.screen_crosshair import ElementHighlightOverlay, ScreenCrosshairOverlay
from stepwise.ui.settings_dialog import SettingsDialog
from stepwise.ui.strings import Strings, apply_language, get_current_language, normalize_status_code
from stepwise.ui.theme import apply_theme, get_current_theme, get_theme_tokens

__all__ = [
    "CaptureOverlay",
    "ElementHighlightOverlay",
    "ExecutionController",
    "ExecutionSnapshot",
    "GlobalHotkeyManager",
    "LockConflictError",
    "MainWindow",
    "PreflightDialog",
    "QApplication",
    "QFileDialog",
    "QMessageBox",
    "RunSummaryDialog",
    "SchedulerDialog",
    "ScreenCrosshairOverlay",
    "SettingsDialog",
    "acquire_lock",
    "check_lock_status",
    "copy",
    "default_results_directory",
    "find_step_click_target",
    "heartbeat_lock",
    "heartbeat_lock_status",
    "is_lock_owned_by",
    "load_package",
    "load_user_settings",
    "localize_issue",
    "macro_uses_reserved_hotkey",
    "normalize_status_code",
    "release_lock",
    "restore_lock",
    "run_macro",
    "sanitize_webhook_error_details",
    "save_package",
    "save_user_settings",
]


class RunnerBridge(QObject):
    event = Signal(str, str, object)  # run token, event name, arguments


@dataclass(frozen=True)
class ExecutionSnapshot:
    macro: Macro
    rows: tuple[dict[str, str], ...]
    row_numbers: tuple[int, ...]
    package_dir: str
    data_filepath: str | None
    results_dir: str
    speed: SpeedMode
    start_row_index: int
    end_row_index: int | None
    skip_setup: bool
    skip_cleanup: bool
    run_1_row: bool
    countdown_seconds: float = 0.0
    anti_lock_jiggler: bool = False
    jiggler_interval_seconds: float = 45.0


logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, library_dir: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(Strings.APP_TITLE)
        self.resize(1200, 800)

        self._doc_ctrl = MacroDocumentController(self)
        self._edit_ctrl = MacroEditController(self)
        self._exec_coord = ExecutionCoordinator(self)

        # Persistent user settings
        self._user_settings = load_user_settings()
        if library_dir:
            self._library_dir = library_dir
        else:
            self._library_dir = self._user_settings.get("library_dir") or str(
                default_library_directory()
            )

        self._current_macro: Macro = self._new_default_macro()
        self._current_macro_path: str | None = None
        self._current_macro_read_only = False
        self._loaded_file_fingerprint: tuple[str, str] | None = None
        self._lock_session_token = str(uuid.uuid4())
        self._locked_macro_path: str | None = None
        self._heartbeat_in_flight = False
        self._lock_timer = QTimer(self)
        self._lock_timer.setInterval(60000)
        self._lock_timer.timeout.connect(self._on_lock_heartbeat)
        self._undo_stack = MacroUndoStack(max_depth=50)
        self._prop_edit_baseline: dict[str, Any] | None = self._current_macro.to_dict()
        self._prop_undo_timer = QTimer(self)
        self._prop_undo_timer.setSingleShot(True)
        self._prop_undo_timer.setInterval(600)
        self._prop_undo_timer.timeout.connect(self._flush_property_undo)
        self._package_temp = tempfile.TemporaryDirectory(prefix="stepwise_pkg_")
        self._package_dir = self._package_temp.name
        self._data_filepath: str | None = None
        self._data_headers: list[str] = []
        self._data_rows: list[dict[str, str]] = []
        self._data_row_nums: list[int] = []
        self._row_status_overrides: dict[int, str] = {}
        self._run_total_rows = 0
        self._run_row_index = 0
        self._run_current_row: int | None = None
        self._run_done_count = 0
        self._run_failed_count = 0
        self._run_macro_snapshot: Macro | None = None

        self._controller: ExecutionController | None = None
        self._hotkey_mgr: GlobalHotkeyManager | None = None
        self._worker_thread: threading.Thread | None = None
        self._is_running = False
        self._execution_phase = "idle"
        self._run_token: str | None = None
        self._pending_summary: RunSummary | None = None
        self._retained_summaries: list[RunSummary] = []
        self._close_requested = False
        self._last_run_opts: dict[str, Any] = {}
        self._saved_snapshot = self._macro_snapshot_json()
        self._action_clipboard: list[dict[str, Any]] = []
        self._async_runner = AsyncTaskRunner(self)
        self._update_check_running = False

        # "Test this step" countdown so the click/typing does not land on Stepwise itself
        self._step_test_pending = False
        self._step_test_action: ActionItem | None = None
        self._step_test_remaining = 0
        self._step_test_timer = QTimer(self)
        self._step_test_timer.setInterval(1000)
        self._step_test_timer.timeout.connect(self._on_step_test_tick)

        self._bridge = RunnerBridge()
        self._bridge.event.connect(self._on_runner_event, Qt.QueuedConnection)

        self.floating_panel = FloatingRunPanel()
        self.floating_panel.pause_clicked.connect(self._pause_run)
        self.floating_panel.resume_clicked.connect(self._resume_run)
        self.floating_panel.stop_clicked.connect(self._stop_run)
        self.floating_panel.next_step_clicked.connect(self._next_step)

        self._setup_ui()
        self._setup_shortcuts()
        self._update_status_bar_screen_info()

        # Restore saved window geometry if present
        if self._user_settings.get("window_geometry"):
            try:
                self.restoreGeometry(bytes.fromhex(self._user_settings["window_geometry"]))
                # Guard against disconnected monitors (off-screen prevention)
                screen = self.screen()
                if screen:
                    avail = screen.availableGeometry()
                    if not avail.intersects(self.geometry()):
                        self.setGeometry(avail.adjusted(50, 50, -50, -50))
            except Exception:
                pass

        # Set window icon
        icon_path = os.path.join(os.path.dirname(__file__), "stepwise.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        # Check for updates in background 15s after launch if enabled
        if self._user_settings.get("auto_check_updates", True):
            QTimer.singleShot(15000, self._check_updates_background)

    def _setup_ui(self) -> None:
        self._setup_menu_bar()

        # Toolbar
        self.toolbar = QToolBar("Main Controls")
        self.toolbar.setMovable(False)
        self.addToolBar(self.toolbar)

        self.btn_run = QPushButton(f"▶ {Strings.RUN}")
        self.btn_run.setObjectName("btn_run")
        self.btn_run.setToolTip(Strings.Tooltips.RUN)
        self.btn_run.clicked.connect(self._on_run_clicked)
        self.toolbar.addWidget(self.btn_run)

        self.btn_test_1_row = QPushButton(Strings.TEST_1_ROW)
        self.btn_test_1_row.setObjectName("btn_test_1_row")
        self.btn_test_1_row.setToolTip(Strings.Tooltips.TEST_1_ROW)
        self.btn_test_1_row.clicked.connect(self._on_test_1_row_clicked)
        self.toolbar.addWidget(self.btn_test_1_row)

        self.btn_pause = QPushButton(f"⏸ {Strings.PAUSE}")
        self.btn_pause.setObjectName("btn_pause")
        self.btn_pause.setToolTip(Strings.Tooltips.PAUSE)
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self._pause_run)
        self.toolbar.addWidget(self.btn_pause)

        self.btn_stop = QPushButton(f"■ {Strings.STOP}")
        self.btn_stop.setObjectName("btn_stop")
        self.btn_stop.setToolTip(Strings.Tooltips.STOP)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._stop_run)
        self.toolbar.addWidget(self.btn_stop)

        self.toolbar.addSeparator()

        self.btn_save = QPushButton(f"💾 {Strings.SAVE_MACRO}")
        self.btn_save.setToolTip(Strings.Tooltips.SAVE_MACRO)
        self.btn_save.clicked.connect(self.save_current_macro)
        self.toolbar.addWidget(self.btn_save)

        self.btn_schedule = QPushButton(f"⏰ {Strings.SCHEDULE}")
        self.btn_schedule.setObjectName("btn_schedule")
        self.btn_schedule.setToolTip(Strings.Tooltips.SCHEDULE)
        self.btn_schedule.clicked.connect(self._open_scheduler)
        self.toolbar.addWidget(self.btn_schedule)

        self.btn_align_window = QPushButton(f"📐 {Strings.TOOLBAR_ALIGN_WINDOW}")
        self.btn_align_window.setObjectName("btn_align_window")
        self.btn_align_window.setToolTip(Strings.TOOLBAR_ALIGN_WINDOW_TIP)
        self.btn_align_window.clicked.connect(self._open_window_align_dialog)
        self.toolbar.addWidget(self.btn_align_window)

        self.toolbar.addSeparator()

        self.btn_theme = QPushButton(
            Strings.THEME_DARK if get_current_theme() == "dark" else Strings.THEME_LIGHT
        )
        self.btn_theme.setObjectName("btn_theme")
        self.btn_theme.clicked.connect(self._toggle_theme)
        self.toolbar.addWidget(self.btn_theme)

        self.btn_lang = QPushButton(
            Strings.LANG_KO if get_current_language() == "ko" else Strings.LANG_EN
        )
        self.btn_lang.setObjectName("btn_lang")
        self.btn_lang.clicked.connect(self._toggle_language)
        self.toolbar.addWidget(self.btn_lang)

        self.btn_settings = QPushButton(f"⚙ {Strings.SETTINGS}")
        self.btn_settings.setToolTip(Strings.Tooltips.SETTINGS)
        self.btn_settings.clicked.connect(self._open_settings)
        self.toolbar.addWidget(self.btn_settings)

        # Splitters
        self.main_splitter = QSplitter(Qt.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.setCentralWidget(self.main_splitter)

        self.lib_panel = MacroLibraryPanel(self._library_dir)
        self.lib_panel.current_lock_token = self._lock_session_token
        self.lib_panel.setMinimumWidth(180)
        self.lib_panel.macro_selected.connect(self._on_library_macro_selected)
        self.lib_panel.macro_created.connect(self._on_macro_created)
        self.lib_panel.macro_renamed.connect(self._on_macro_renamed)
        self.lib_panel.macro_deleted.connect(self._on_macro_deleted)
        self.lib_panel.before_create = self._confirm_new_macro
        self.lib_panel.before_prompt = self._cancel_step_test
        self.main_splitter.addWidget(self.lib_panel)

        self.center_splitter = QSplitter(Qt.Vertical)
        self.center_splitter.setChildrenCollapsible(False)
        self.main_splitter.addWidget(self.center_splitter)

        tree_container = QWidget()
        tree_container.setMinimumHeight(200)
        tree_layout = QVBoxLayout(tree_container)
        tree_layout.setContentsMargins(8, 8, 8, 8)
        tree_layout.setSpacing(6)

        self.action_tree = ActionTreeWidget()
        self.action_tree.action_selected.connect(self._on_action_selected)
        self.action_tree.request_add_action.connect(self._on_request_add_action)
        self.action_tree.request_move_section.connect(self._on_request_move_section)
        self.action_tree.request_delete_action.connect(self._on_request_delete_action)
        self.action_tree.request_delete_actions.connect(self._on_request_delete_actions)
        self.action_tree.request_duplicate_action.connect(self._on_request_duplicate_action)
        self.action_tree.request_copy_actions.connect(self._on_request_copy_actions)
        self.action_tree.request_cut_actions.connect(self._on_request_cut_actions)
        self.action_tree.request_paste_actions.connect(self._on_request_paste_actions)
        self.action_tree.request_move_up.connect(self._on_request_move_up)
        self.action_tree.request_move_down.connect(self._on_request_move_down)
        self.action_tree.request_group_actions.connect(self._on_request_group_actions)
        self.action_tree.request_ungroup_action.connect(self._on_request_ungroup_action)
        self.action_tree.request_reorder_action.connect(self._on_request_reorder_action)
        self.action_tree.request_toggle_enabled.connect(self._on_request_toggle_enabled)
        self.action_tree.macro_modified.connect(self._on_tree_macro_modified)
        tree_layout.addWidget(self.action_tree)

        action_btn_layout = QHBoxLayout()
        action_btn_layout.setSpacing(8)

        t = get_theme_tokens()
        self.lbl_add_action = QLabel(Strings.ADD_ACTION_LABEL)
        self.lbl_add_action.setStyleSheet(f"font-weight: bold; color: {t['text_secondary']};")
        action_btn_layout.addWidget(self.lbl_add_action)

        self.btn_add_click = QPushButton(Strings.BTN_ADD_CLICK)
        self.btn_add_click.setToolTip(Strings.Tooltips.ADD_CLICK)
        self.btn_add_click.clicked.connect(lambda: self._add_quick_action("click"))

        self.btn_add_type = QPushButton(Strings.BTN_ADD_TYPE)
        self.btn_add_type.setToolTip(Strings.Tooltips.ADD_TYPE)
        self.btn_add_type.clicked.connect(lambda: self._add_quick_action("type_text"))

        self.btn_add_key = QPushButton(Strings.BTN_ADD_KEY)
        self.btn_add_key.setToolTip(Strings.Tooltips.ADD_KEY)
        self.btn_add_key.clicked.connect(lambda: self._add_quick_action("key"))

        self.btn_add_wait = QPushButton(Strings.BTN_ADD_WAIT)
        self.btn_add_wait.setToolTip(Strings.Tooltips.ADD_WAIT)
        self.btn_add_wait.clicked.connect(lambda: self._add_quick_action("wait"))

        self.btn_add_win = QPushButton(Strings.BTN_ADD_WIN)
        self.btn_add_win.setToolTip(Strings.Tooltips.ADD_WINDOW)
        self.btn_add_win.clicked.connect(lambda: self._add_quick_action("window_set_bounds"))

        self.btn_add_more = QPushButton(Strings.BTN_ADD_MORE)
        self._rebuild_add_more_menu()

        self.btn_move_up = QPushButton(Strings.MOVE_UP)
        self.btn_move_up.setToolTip(Strings.Tooltips.MOVE_UP)
        self.btn_move_up.clicked.connect(self._on_move_up_clicked)

        self.btn_move_down = QPushButton(Strings.MOVE_DOWN)
        self.btn_move_down.setToolTip(Strings.Tooltips.MOVE_DOWN)
        self.btn_move_down.clicked.connect(self._on_move_down_clicked)

        self.btn_delete = QPushButton(f"🗑 {Strings.DELETE}")
        self.btn_delete.setToolTip(Strings.Tooltips.DELETE_ACTION)
        self.btn_delete.clicked.connect(self._on_delete_action)

        action_btn_layout.addWidget(self.btn_add_click)
        action_btn_layout.addWidget(self.btn_add_type)
        action_btn_layout.addWidget(self.btn_add_key)
        action_btn_layout.addWidget(self.btn_add_wait)
        action_btn_layout.addWidget(self.btn_add_win)
        action_btn_layout.addWidget(self.btn_add_more)
        action_btn_layout.addSpacing(8)
        action_btn_layout.addWidget(self.btn_move_up)
        action_btn_layout.addWidget(self.btn_move_down)
        action_btn_layout.addSpacing(8)
        action_btn_layout.addWidget(self.btn_delete)
        action_btn_layout.addStretch()
        tree_layout.addLayout(action_btn_layout)

        self.center_splitter.addWidget(tree_container)

        # Center Bottom: Data Preview (Wide horizontal table)
        self.data_panel = DataPanel()
        self.data_panel.setMinimumHeight(150)
        self.data_panel.data_loaded.connect(self._on_data_loaded)
        self.data_panel.before_prompt = self._cancel_step_test
        self.data_panel.insert_variable_requested.connect(self._insert_variable_into_current_action)
        self.data_panel.row_status_override.connect(self._on_row_status_override)
        self.data_panel.run_only_row_requested.connect(self._on_run_only_row)
        self.center_splitter.addWidget(self.data_panel)

        # Right Column: Properties Panel (Full-height vertical inspector)
        self.prop_panel = PropertiesPanel()
        self.prop_panel.set_package_dir(self._package_dir)
        self.prop_panel.before_prompt = self._cancel_step_test
        self.prop_panel.property_changed.connect(self._on_property_changed)
        self.prop_panel.request_pick.connect(self._trigger_pick_overlay)
        self.prop_panel.request_pick_element.connect(self._trigger_element_pick_overlay)
        self.prop_panel.request_validate_selector.connect(self._validate_and_highlight_selector)
        self.prop_panel.request_locate_target.connect(self._locate_target_only)
        self.prop_panel.request_open_data_file.connect(self.data_panel._on_choose_file)
        self.prop_panel.request_capture.connect(self._trigger_capture_overlay)
        self.prop_panel.request_capture_guard.connect(
            lambda: self._trigger_capture_overlay_for("guard")
        )
        self.prop_panel.request_capture_verify.connect(
            lambda: self._trigger_capture_overlay_for("verify")
        )
        self.prop_panel.request_show_crosshair.connect(self._show_screen_crosshair)
        self.prop_panel.request_test_step.connect(self._request_step_test)
        self.prop_panel.request_test_match.connect(self._test_image_match)
        self.prop_panel.setMinimumWidth(320)
        self.main_splitter.addWidget(self.prop_panel)

        # Layout Stretch Factors & Initial Sizes
        # main_splitter: [Left Library: 1] : [Center Tree & Data: 4] : [Right Properties: 2]
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 4)
        self.main_splitter.setStretchFactor(2, 2)
        self.main_splitter.setSizes([200, 750, 320])

        # center_splitter: [Upper Action Tree: 3] : [Lower Data Preview: 2]
        self.center_splitter.setStretchFactor(0, 3)
        self.center_splitter.setStretchFactor(1, 2)
        self.center_splitter.setSizes([450, 250])

        # Restore saved splitter states if present
        if self._user_settings.get("main_splitter_state"):
            try:
                self.main_splitter.restoreState(
                    bytes.fromhex(self._user_settings["main_splitter_state"])
                )
            except Exception:
                pass
        if self._user_settings.get("center_splitter_state"):
            try:
                self.center_splitter.restoreState(
                    bytes.fromhex(self._user_settings["center_splitter_state"])
                )
            except Exception:
                pass

        # Status Bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.lbl_screen_info = QLabel()
        self.status_bar.addPermanentWidget(self.lbl_screen_info)
        self.status_bar.showMessage(Strings.STATUS_READY)

        self.action_tree.load_macro(self._current_macro)
        self._update_run_button_text()

    def _new_default_macro(self) -> Macro:
        """Create a new Macro seeded with user's configured default timing/matching settings."""
        return Macro(settings=macro_settings_from_user_settings(self._user_settings))

    def _rebuild_add_more_menu(self) -> None:
        menu = QMenu(self)
        act_img = menu.addAction(Strings.CTX_ADD_IMAGE)
        act_img.triggered.connect(lambda: self._add_quick_action("click_image"))
        act_wait_img = menu.addAction(Strings.CTX_ADD_WAIT_IMAGE)
        act_wait_img.triggered.connect(lambda: self._add_quick_action("wait_image"))
        act_wait_gone = menu.addAction(Strings.CTX_ADD_WAIT_IMAGE_GONE)
        act_wait_gone.triggered.connect(lambda: self._add_quick_action("wait_image_gone"))
        menu.addSeparator()
        act_grp = menu.addAction(Strings.CTX_ADD_GROUP)
        act_grp.triggered.connect(lambda: self._add_quick_action("group"))
        self.btn_add_more.setText(Strings.BTN_ADD_MORE)
        self.btn_add_more.setMenu(menu)

    def _setup_shortcuts(self) -> None:
        # Ctrl+S Save / Ctrl+Shift+S Save As
        act_save = QAction("Save", self)
        act_save.setShortcut(QKeySequence.Save)
        act_save.triggered.connect(self.save_current_macro)
        self.addAction(act_save)

        act_save_as = QAction("Save As", self)
        act_save_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        act_save_as.triggered.connect(self.save_current_macro_as)
        self.addAction(act_save_as)

        # F1 Keyboard Shortcuts
        act_shortcuts = QAction("Keyboard Shortcuts", self)
        act_shortcuts.setShortcut(QKeySequence("F1"))
        act_shortcuts.triggered.connect(self._open_shortcuts_dialog)
        self.addAction(act_shortcuts)

        # Ctrl+Z Undo / Ctrl+Y Redo
        act_undo = QAction("Undo", self)
        act_undo.setShortcut(QKeySequence.StandardKey.Undo)
        act_undo.triggered.connect(self._on_shortcut_undo)
        self.addAction(act_undo)

        act_redo = QAction("Redo", self)
        act_redo.setShortcut(QKeySequence.StandardKey.Redo)
        act_redo.triggered.connect(self._on_shortcut_redo)
        self.addAction(act_redo)

        # F5 Run
        act_run = QAction("Run", self)
        act_run.setShortcut(QKeySequence("F5"))
        act_run.triggered.connect(self._on_run_clicked)
        self.addAction(act_run)

        # Ctrl+F8 Pick UI Element
        act_pick_elem = QAction("Pick UI Element", self)
        act_pick_elem.setShortcut(QKeySequence("Ctrl+F8"))
        act_pick_elem.triggered.connect(self._trigger_element_pick_overlay)
        self.addAction(act_pick_elem)

        # F8 Pick coordinates / F9 Capture image (labels on the property buttons)
        self.act_pick_coords = QAction("Pick Coordinates", self)
        self.act_pick_coords.setShortcut(QKeySequence("F8"))
        self.act_pick_coords.triggered.connect(self._on_pick_shortcut)
        self.addAction(self.act_pick_coords)

        self.act_capture_image = QAction("Capture Image", self)
        self.act_capture_image.setShortcut(QKeySequence("F9"))
        self.act_capture_image.triggered.connect(self._on_capture_shortcut)
        self.addAction(self.act_capture_image)

    def _on_tree_macro_modified(self) -> None:
        self._doc_ctrl.on_tree_macro_modified()

    def _sync_property_undo_baseline(self) -> None:
        self._doc_ctrl.sync_property_undo_baseline()

    def _flush_property_undo(self) -> None:
        self._doc_ctrl.flush_property_undo()

    def _record_undo_state(self) -> None:
        self._doc_ctrl.record_undo_state()

    def _restore_macro_from_snapshot(self, snapshot: dict[str, Any]) -> None:
        self._doc_ctrl.restore_macro_from_snapshot(snapshot)

    def _on_shortcut_undo(self) -> None:
        self._doc_ctrl.on_shortcut_undo()

    def _on_shortcut_redo(self) -> None:
        self._doc_ctrl.on_shortcut_redo()

    def _undo_edit(self) -> None:
        self._doc_ctrl.undo_edit()

    def _redo_edit(self) -> None:
        self._doc_ctrl.redo_edit()

    def _check_and_confirm_lock(self, swm_path: str, *, for_save: bool = False) -> bool:
        return self._doc_ctrl.check_and_confirm_lock(swm_path, for_save=for_save)

    def _acquire_macro_lock(self, swm_path: str, *, prompt_on_conflict: bool = True) -> bool:
        return self._doc_ctrl.acquire_macro_lock(swm_path, prompt_on_conflict=prompt_on_conflict)

    def _release_macro_lock(self) -> None:
        self._doc_ctrl.release_macro_lock()

    def _on_lock_heartbeat(self) -> None:
        self._doc_ctrl.on_lock_heartbeat()

    def _on_lock_lost(self, path: str) -> None:
        self._doc_ctrl.on_lock_lost(path)

    def _on_macro_renamed(self, old_path: str, new_path: str) -> None:
        self._doc_ctrl.on_macro_renamed(old_path, new_path)

    def _on_macro_deleted(self, deleted_path: str) -> None:
        self._doc_ctrl.on_macro_deleted(deleted_path)

    def _shortcut_target(self, supported_types: tuple[str, ...], hint: str) -> bool:
        return self._edit_ctrl.shortcut_target(supported_types, hint)

    def _on_pick_shortcut(self) -> None:
        self._edit_ctrl.on_pick_shortcut()

    def _on_capture_shortcut(self) -> None:
        self._edit_ctrl.on_capture_shortcut()

    def _macro_snapshot_json(self) -> str:
        return self._doc_ctrl.macro_snapshot_json()

    def _mark_saved(self) -> None:
        self._doc_ctrl.mark_saved()

    def is_dirty(self) -> bool:
        return self._doc_ctrl.is_dirty()

    def _is_pristine_macro(self) -> bool:
        return self._doc_ctrl.is_pristine_macro()

    def _update_window_title(self) -> None:
        self._doc_ctrl.update_window_title()

    def _prompt_unsaved_changes(self) -> QMessageBox.StandardButton:
        return self._doc_ctrl.prompt_unsaved_changes()

    def _confirm_discard_changes(self) -> bool:
        return self._doc_ctrl.confirm_discard_changes()

    def _on_library_macro_selected(self, swm_path: str) -> None:
        self._doc_ctrl.on_library_macro_selected(swm_path)

    def _confirm_new_macro(self) -> bool:
        return self._doc_ctrl.confirm_new_macro()

    def _on_macro_created(self, swm_path: str) -> None:
        self._doc_ctrl.on_macro_created(swm_path)

    def _update_status_bar_screen_info(self) -> None:
        t = get_theme_tokens()
        screen = get_screen_info()
        w, h, scale = screen["width"], screen["height"], screen["scale_percent"]
        rec = self._current_macro.recorded_screen

        if rec.width == w and rec.height == h and rec.scale_percent == scale:
            self.lbl_screen_info.setText(Strings.SCREEN_MATCH.format(w=w, h=h, scale=scale))
            self.lbl_screen_info.setStyleSheet(f"color: {t['status_ok']}; font-weight: 500;")
        else:
            self.lbl_screen_info.setText(
                Strings.SCREEN_MISMATCH.format(
                    w=w,
                    h=h,
                    scale=scale,
                    rec_w=rec.width,
                    rec_h=rec.height,
                    rec_scale=rec.scale_percent,
                )
            )
            self.lbl_screen_info.setStyleSheet(f"color: {t['status_fail']}; font-weight: bold;")

    def load_macro_file(self, swm_path: str) -> None:
        self._doc_ctrl.load_macro_file(swm_path)

    def save_current_macro(self) -> bool:
        return self._doc_ctrl.save_current_macro()

    def save_current_macro_as(self) -> bool:
        return self._doc_ctrl.save_current_macro_as()

    def _import_macro_file(self) -> str | None:
        return self._doc_ctrl.import_macro_file()

    def _export_macro_file(self) -> bool:
        return self._doc_ctrl.export_macro_file()

    def _collect_package_images(
        self, actions: list[ActionItem], image_files: dict[str, bytes]
    ) -> None:
        self._doc_ctrl.collect_package_images(actions, image_files)

    def _on_action_selected(self, action: ActionItem | None) -> None:
        self._edit_ctrl.on_action_selected(action)

    def _on_property_changed(self) -> None:
        self._edit_ctrl.on_property_changed()

    def _add_quick_action(self, act_type: str) -> None:
        self._edit_ctrl.add_quick_action(act_type)

    def _on_request_add_action(
        self, act_type: str, section: str, index: int, parent: ActionItem | None = None
    ) -> None:
        self._edit_ctrl.on_request_add_action(act_type, section, index, parent)

    def _on_request_move_section(self, action: ActionItem, target_section: str) -> None:
        self._edit_ctrl.on_request_move_section(action, target_section)

    def _on_request_group_actions(self, actions: list[ActionItem]) -> None:
        self._edit_ctrl.on_request_group_actions(actions)

    def _on_request_ungroup_action(self, group: ActionItem) -> None:
        self._edit_ctrl.on_request_ungroup_action(group)

    def _on_request_reorder_action(
        self,
        action_or_actions: ActionItem | list[ActionItem],
        target_section: str,
        target_parent: ActionItem | None,
        target_index: int,
    ) -> None:
        self._edit_ctrl.on_request_reorder_action(
            action_or_actions, target_section, target_parent, target_index
        )

    def _renew_action_ids(self, item: ActionItem) -> None:
        self._edit_ctrl.renew_action_ids(item)

    def _on_request_copy_actions(self, actions: list[ActionItem]) -> None:
        self._edit_ctrl.on_request_copy_actions(actions)

    def _on_request_cut_actions(self, actions: list[ActionItem]) -> None:
        self._edit_ctrl.on_request_cut_actions(actions)

    def _on_request_paste_actions(self) -> None:
        self._edit_ctrl.on_request_paste_actions()

    def _on_request_delete_actions(self, actions: list[ActionItem]) -> None:
        self._edit_ctrl.on_request_delete_actions(actions)

    def _on_request_delete_action(self, action: ActionItem) -> None:
        self._edit_ctrl.on_request_delete_action(action)

    def _on_request_duplicate_action(self, action: ActionItem) -> None:
        self._edit_ctrl.on_request_duplicate_action(action)

    def _on_move_up_clicked(self) -> None:
        self._edit_ctrl.on_move_up_clicked()

    def _on_move_down_clicked(self) -> None:
        self._edit_ctrl.on_move_down_clicked()

    def _on_request_move_up(self, action: ActionItem) -> None:
        self._edit_ctrl.on_request_move_up(action)

    def _on_request_move_down(self, action: ActionItem) -> None:
        self._edit_ctrl.on_request_move_down(action)

    def _move_action(self, action: ActionItem, offset: int) -> None:
        self._edit_ctrl.move_action(action, offset)

    def _locate_target_only(self, action: ActionItem) -> None:
        self._edit_ctrl.locate_target_only(action)

    def _show_screen_crosshair(self, x: int, y: int) -> None:
        self._edit_ctrl.show_screen_crosshair(x, y)

    def _request_step_test(self, action: ActionItem) -> None:
        self._edit_ctrl.request_step_test(action)

    def _on_step_test_tick(self) -> None:
        self._edit_ctrl.on_step_test_tick()

    def _cancel_step_test(self) -> None:
        self._edit_ctrl.cancel_step_test()

    def _test_single_action(self, action: ActionItem) -> None:
        self._edit_ctrl.test_single_action(action)

    def _test_image_match(self, action: ActionItem) -> None:
        self._edit_ctrl.test_image_match(action)

    def _on_delete_action(self) -> None:
        self._edit_ctrl.on_delete_action()

    def _on_request_toggle_enabled(self, actions: list[ActionItem]) -> None:
        self._edit_ctrl.on_request_toggle_enabled(actions)

    def _on_data_loaded(
        self,
        filepath: str,
        headers: list[str],
        rows: list[dict[str, str]],
        row_nums: list[int] | None = None,
    ) -> None:
        self._doc_ctrl.on_data_loaded(filepath, headers, rows, row_nums=row_nums)

    @staticmethod
    def _macro_key(swm_path: str) -> str:
        return MacroDocumentController.macro_key(swm_path)

    def _remember_data_file(self, filepath: str) -> None:
        self._doc_ctrl.remember_data_file(filepath)

    def _recent_data_file(self, swm_path: str) -> str | None:
        return self._doc_ctrl.recent_data_file(swm_path)

    def _on_row_status_override(self, row_num: int, new_status: str) -> None:
        self._exec_coord.on_row_status_override(row_num, new_status)

    def _on_run_only_row(self, row_num: int) -> None:
        self._exec_coord.on_run_only_row(row_num)

    def _update_run_button_text(self) -> None:
        self._exec_coord.update_run_button_text()

    def _on_test_1_row_clicked(self) -> None:
        self._exec_coord.on_test_1_row_clicked()

    def _insert_variable_into_current_action(self, col_name: str) -> None:
        self._edit_ctrl.insert_variable_into_current_action(col_name)

    def _trigger_pick_overlay(self) -> None:
        self._edit_ctrl.trigger_pick_overlay()

    def _trigger_element_pick_overlay(self) -> None:
        self._edit_ctrl.trigger_element_pick_overlay()

    def _validate_and_highlight_selector(self, action: ActionItem) -> None:
        self._edit_ctrl.validate_and_highlight_selector(action)

    def _trigger_capture_overlay(self) -> None:
        self._edit_ctrl.trigger_capture_overlay()

    def _trigger_capture_overlay_for(self, target: str = "action") -> None:
        self._edit_ctrl.trigger_capture_overlay_for(target)

    def _open_settings(self) -> None:
        self._cancel_step_test()
        dlg = SettingsDialog(parent=self)
        if dlg.exec() == SettingsDialog.Accepted:
            self._user_settings = load_user_settings()
            new_lib = self._user_settings.get("library_dir")
            if new_lib and new_lib != self._library_dir:
                self._library_dir = str(new_lib)
                self.lib_panel.set_library_dir(str(new_lib))
            self.retranslate_ui()
            self.status_bar.showMessage(Strings.SETTINGS_SAVED_STATUS)

    def _toggle_theme(self) -> None:
        from PySide6.QtWidgets import QApplication

        next_theme = "light" if get_current_theme() == "dark" else "dark"
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, next_theme)
        self._user_settings["theme"] = next_theme
        try:
            save_user_settings(self._user_settings)
        except OSError:
            pass
        self.retranslate_ui()

    def _toggle_language(self) -> None:
        next_lang = "en" if get_current_language() == "ko" else "ko"
        apply_language(next_lang)
        self._user_settings["language"] = next_lang
        try:
            save_user_settings(self._user_settings)
        except OSError:
            pass
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        """Refresh all UI labels, tooltips, and theme colors across MainWindow and child panels."""
        t = get_theme_tokens()
        self._update_run_button_text()
        self.btn_run.setToolTip(Strings.Tooltips.RUN)
        self.btn_test_1_row.setText(Strings.TEST_1_ROW)
        self.btn_test_1_row.setToolTip(Strings.Tooltips.TEST_1_ROW)
        self.btn_pause.setText(f"⏸ {Strings.PAUSE}")
        self.btn_pause.setToolTip(Strings.Tooltips.PAUSE)
        self.btn_stop.setText(f"■ {Strings.STOP}")
        self.btn_stop.setToolTip(Strings.Tooltips.STOP)
        self.btn_save.setText(f"💾 {Strings.SAVE_MACRO}")
        self.btn_save.setToolTip(Strings.Tooltips.SAVE_MACRO)
        self.btn_schedule.setText(f"⏰ {Strings.SCHEDULE}")
        self.btn_schedule.setToolTip(Strings.Tooltips.SCHEDULE)
        self.btn_align_window.setText(f"📐 {Strings.TOOLBAR_ALIGN_WINDOW}")
        self.btn_align_window.setToolTip(Strings.TOOLBAR_ALIGN_WINDOW_TIP)
        self.btn_theme.setText(
            Strings.THEME_DARK if get_current_theme() == "dark" else Strings.THEME_LIGHT
        )
        self.btn_lang.setText(
            Strings.LANG_KO if get_current_language() == "ko" else Strings.LANG_EN
        )
        self.btn_settings.setText(f"⚙ {Strings.SETTINGS}")
        self.btn_settings.setToolTip(Strings.Tooltips.SETTINGS)

        self.lbl_add_action.setText(Strings.ADD_ACTION_LABEL)
        self.lbl_add_action.setStyleSheet(f"font-weight: bold; color: {t['text_secondary']};")
        self.btn_add_click.setText(Strings.BTN_ADD_CLICK)
        self.btn_add_click.setToolTip(Strings.Tooltips.ADD_CLICK)
        self.btn_add_type.setText(Strings.BTN_ADD_TYPE)
        self.btn_add_type.setToolTip(Strings.Tooltips.ADD_TYPE)
        self.btn_add_key.setText(Strings.BTN_ADD_KEY)
        self.btn_add_key.setToolTip(Strings.Tooltips.ADD_KEY)
        self.btn_add_wait.setText(Strings.BTN_ADD_WAIT)
        self.btn_add_wait.setToolTip(Strings.Tooltips.ADD_WAIT)
        self.btn_add_win.setText(Strings.BTN_ADD_WIN)
        self.btn_add_win.setToolTip(Strings.Tooltips.ADD_WINDOW)
        self._rebuild_add_more_menu()
        self.btn_move_up.setText(Strings.MOVE_UP)
        self.btn_move_up.setToolTip(Strings.Tooltips.MOVE_UP)
        self.btn_move_down.setText(Strings.MOVE_DOWN)
        self.btn_move_down.setToolTip(Strings.Tooltips.MOVE_DOWN)
        self.btn_delete.setText(f"🗑 {Strings.DELETE}")
        self.btn_delete.setToolTip(Strings.Tooltips.DELETE_ACTION)

        self._update_status_bar_screen_info()
        self._update_window_title()
        self.lib_panel.retranslate_ui()
        self.action_tree.retranslate_ui()
        self.data_panel.retranslate_ui()
        self.prop_panel.retranslate_ui()
        self.floating_panel.retranslate_ui()
        self._setup_menu_bar()

    def _open_scheduler(self) -> None:
        self._exec_coord.open_scheduler()

    def _open_window_align_dialog(self) -> None:
        self._edit_ctrl.open_window_align_dialog()

    def _on_window_alignment_applied(
        self,
        title: str,
        x: int,
        y: int,
        width: int,
        height: int,
        maximize: bool,
        inject_setup: bool,
    ) -> None:
        self._edit_ctrl.on_window_alignment_applied(
            title, x, y, width, height, maximize, inject_setup
        )

    def _on_run_clicked(self) -> None:
        self._exec_coord.on_run_clicked()

    def _show_preflight(self) -> None:
        self._exec_coord.show_preflight()

    def _show_info_dialog(self, title: str, text: str) -> None:
        self._exec_coord.show_info_dialog(title, text)

    def _start_execution(self, opts: dict[str, Any]) -> None:
        self._exec_coord.start_execution(opts)

    @Slot(str, str, object)
    def _on_runner_event(self, token: str, name: str, args: tuple[Any, ...]) -> None:
        self._exec_coord.on_runner_event(token, name, args)

    def _finish_worker(self, token: str) -> None:
        self._exec_coord.finish_worker(token)

    def _dispatch_run_webhook(self, summary: RunSummary) -> threading.Thread | None:
        return self._exec_coord.dispatch_run_webhook(summary)

    def _retry_failed_rows(self, failed_row_numbers: list[int] | None = None) -> None:
        self._exec_coord.retry_failed_rows(failed_row_numbers)

    def _jump_to_step(self, step_id: str) -> None:
        self._exec_coord.jump_to_step(step_id)

    def _pause_run(self) -> None:
        self._exec_coord.pause_run()

    def _resume_run(self) -> None:
        self._exec_coord.resume_run()

    def _on_engine_toggle_pause(self) -> None:
        self._exec_coord.on_engine_toggle_pause()

    def _stop_run(self) -> None:
        self._exec_coord.stop_run()

    def _next_step(self) -> None:
        self._exec_coord.next_step()

    def _on_engine_run_started(self, run_id: str, total_rows: int) -> None:
        self._exec_coord.on_engine_run_started(run_id, total_rows)

    def _on_engine_row_started(self, row_num: int, row_data: dict) -> None:
        self._exec_coord.on_engine_row_started(row_num, row_data)

    def _on_engine_step_started(self, step_id: str, label: str) -> None:
        self._exec_coord.on_engine_step_started(step_id, label)

    def _on_engine_step_finished(self, step_id: str, label: str) -> None:
        self._exec_coord.on_engine_step_finished(step_id, label)

    def _on_engine_row_finished(self, row_num: int, status: str) -> None:
        self._exec_coord.on_engine_row_finished(row_num, status)

    def _on_engine_run_finished(self, summary: RunSummary) -> None:
        self._exec_coord.on_engine_run_finished(summary)

    def _on_engine_run_failed(self, failure: StepFailure, screenshot_path: str | None) -> None:
        self._exec_coord.on_engine_run_failed(failure, screenshot_path)

    def _teardown_runner(self) -> None:
        self._exec_coord.teardown_runner()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._cancel_step_test()
        if self._is_running:
            self._close_requested = True
            self._stop_run()
            event.ignore()
            return

        if not self._confirm_discard_changes():
            self._close_requested = False
            event.ignore()
            return

        # Save window geometry & splitter states to UserSetting/settings.json
        try:
            self._user_settings["window_geometry"] = (
                self.saveGeometry().toHex().data().decode("ascii")
            )
            if hasattr(self, "main_splitter"):
                self._user_settings["main_splitter_state"] = (
                    self.main_splitter.saveState().toHex().data().decode("ascii")
                )
            if hasattr(self, "center_splitter"):
                self._user_settings["center_splitter_state"] = (
                    self.center_splitter.saveState().toHex().data().decode("ascii")
                )
            save_user_settings(self._user_settings)
        except Exception as e:
            print(f"Warning: Failed to persist window layout: {e}")

        if hasattr(self, "overlay"):
            self.overlay.close()
        self._async_runner.cancel_all()
        self.floating_panel.close()
        # Ensure any pending webhook notification finishes before process terminates
        if getattr(self, "_webhook_thread", None) and self._webhook_thread.is_alive():
            self._webhook_thread.join(timeout=3.0)
        self._release_macro_lock()
        if self._package_temp:
            self._package_temp.cleanup()
            self._package_temp = None
        super().closeEvent(event)

    def _open_macro_properties(self) -> None:
        self._doc_ctrl.open_macro_properties()

    def _setup_menu_bar(self) -> None:
        """Setup application menu bar."""
        from stepwise.ui.help_dialogs import build_main_menu_bar

        build_main_menu_bar(self)

    def _open_about_dialog(self) -> None:
        from stepwise.ui.help_dialogs import AboutDialog

        self._cancel_step_test()
        AboutDialog(on_check_updates=self._check_updates_interactive, parent=self).exec()

    def _open_shortcuts_dialog(self) -> None:
        from stepwise.ui.help_dialogs import ShortcutsDialog

        self._cancel_step_test()
        ShortcutsDialog(parent=self).exec()

    def _open_user_manual(self) -> None:
        from stepwise.ui.help_dialogs import open_user_manual_with_fallback

        open_user_manual_with_fallback(self, get_current_language())

    def _open_settings_folder(self) -> None:
        from stepwise.core.app_paths import user_settings_directory
        try:
            os.startfile(str(user_settings_directory()))
        except Exception:
            QMessageBox.warning(self, Strings.SAVE_ERROR_TITLE, Strings.FOLDER_OPEN_FAILED)

    def _open_results_folder(self) -> None:
        try:
            res_dir = self._user_settings.get("results_dir") or str(default_results_directory())
            os.makedirs(res_dir, exist_ok=True)
            os.startfile(str(res_dir))
        except Exception:
            QMessageBox.warning(self, Strings.SAVE_ERROR_TITLE, Strings.FOLDER_OPEN_FAILED)

    def _check_updates_interactive(self) -> None:
        """User manually initiated update check via menu."""
        if self._update_check_running:
            return
        from stepwise import __version__
        from stepwise.services.updater import RateLimitError, fetch_latest_release
        from stepwise.ui.update_dialog import UpdateDialog

        self._cancel_step_test()
        self._update_check_running = True
        if hasattr(self, "status_bar"):
            self.status_bar.showMessage(Strings.UPDATE_CHECKING, 5000)

        def _do_check() -> tuple[Any, str]:
            return fetch_latest_release(force=True)

        def _on_success(res: tuple[Any, str]) -> None:
            release_info, status = res
            if self._is_running:
                if status == "update_available" and release_info and hasattr(self, "status_bar"):
                    self.status_bar.showMessage(
                        Strings.UPDATE_AVAILABLE_MSG.format(
                            version=getattr(release_info, "version", "")
                        ),
                        5000,
                    )
                return
            if status == "update_available" and release_info:
                dlg = UpdateDialog(
                    release_info,
                    is_macro_running=self._is_running,
                    is_scheduler_armed=False,
                    parent=self,
                )
                dlg.exec()
            elif status == "up_to_date":
                QMessageBox.information(
                    self,
                    Strings.UPDATE_UP_TO_DATE_TITLE,
                    Strings.UPDATE_UP_TO_DATE_MSG.format(version=__version__),
                )
            else:
                QMessageBox.information(
                    self,
                    Strings.UPDATE_UP_TO_DATE_TITLE,
                    Strings.UPDATE_CHECK_OTHER_MSG.format(status=status),
                )

        def _on_error(exc: Exception) -> None:
            if self._is_running:
                return
            if isinstance(exc, RateLimitError):
                QMessageBox.warning(
                    self, Strings.UPDATE_RATE_LIMIT_TITLE, Strings.UPDATE_RATE_LIMITED
                )
            else:
                QMessageBox.warning(self, Strings.UPDATE_CHECK_FAILED_TITLE, str(exc))

        def _on_finally() -> None:
            self._update_check_running = False
            if hasattr(self, "status_bar") and self.status_bar.currentMessage() == Strings.UPDATE_CHECKING:
                self.status_bar.clearMessage()

        self._async_runner.run(
            _do_check,
            on_success=_on_success,
            on_error=_on_error,
            on_finally=_on_finally,
            name="StepwiseInteractiveUpdateCheck",
        )

    def _check_updates_background(self) -> None:
        """Silent background update check 15s after startup."""
        if self._is_running or self._update_check_running:
            return
        from stepwise.services.updater import fetch_latest_release

        self._update_check_running = True

        def _do_check() -> tuple[Any, str]:
            return fetch_latest_release(force=False)

        def _on_success(res: tuple[Any, str]) -> None:
            release_info, status = res
            if status == "update_available" and release_info:
                self._show_update_available(release_info)

        def _on_error(_exc: Exception) -> None:
            # Background check fails silently
            pass

        def _on_finally() -> None:
            self._update_check_running = False

        self._async_runner.run(
            _do_check,
            on_success=_on_success,
            on_error=_on_error,
            on_finally=_on_finally,
            name="StepwiseBackgroundUpdateCheck",
        )

    def _show_update_available(self, release_info: Any) -> None:
        """Show non-modal update dialog when new release is discovered in background."""
        if self._is_running:
            return
        from stepwise.ui.update_dialog import UpdateDialog

        dlg = UpdateDialog(
            release_info,
            is_macro_running=self._is_running,
            is_scheduler_armed=False,
            parent=self,
        )
        dlg.show()

