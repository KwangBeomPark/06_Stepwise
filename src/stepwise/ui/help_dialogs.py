"""About, Keyboard Shortcuts, and User Manual helper dialogs for Stepwise."""

from __future__ import annotations

import os
import platform
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING

import PySide6
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from stepwise import __version__
from stepwise.ui.strings import Strings, get_current_language
from stepwise.ui.theme import get_theme_tokens

if TYPE_CHECKING:
    from stepwise.ui.main_window import MainWindow

GITHUB_REPO_URL = "https://github.com/KwangBeomPark/06_Stepwise"
GITHUB_MANUAL_URLS = {
    "ko": f"{GITHUB_REPO_URL}/blob/main/docs/manual/USER_MANUAL.ko.md",
    "en": f"{GITHUB_REPO_URL}/blob/main/docs/manual/USER_MANUAL.md",
}


def resolve_user_manual_target(lang: str | None = None) -> tuple[str, bool]:
    """Return ``(target, is_local_file)`` for the user manual in the active language."""
    active_lang = "ko" if (lang or get_current_language()).lower().startswith("ko") else "en"
    filename = "USER_MANUAL.ko.md" if active_lang == "ko" else "USER_MANUAL.md"

    candidates: list[str] = []
    if hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(sys._MEIPASS, "docs", "manual", filename))
    exe_dir = os.path.dirname(sys.executable)
    candidates.append(os.path.join(exe_dir, "docs", "manual", filename))
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    candidates.append(os.path.join(repo_root, "docs", "manual", filename))

    for path in candidates:
        if os.path.isfile(path):
            return (path, True)
    return (GITHUB_MANUAL_URLS[active_lang], False)


class AboutDialog(QDialog):
    """Dedicated application About dialog with version, runtime details, and links."""

    def __init__(
        self,
        on_check_updates: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_check_updates = on_check_updates
        self.setWindowTitle(Strings.ABOUT_WINDOW_TITLE)
        self.setMinimumWidth(440)

        t = get_theme_tokens()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)
        icon_lbl = QLabel()
        icon_path = os.path.join(os.path.dirname(__file__), "stepwise.ico")
        if os.path.isfile(icon_path):
            icon_lbl.setPixmap(QIcon(icon_path).pixmap(48, 48))
        header.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.lbl_name = QLabel(Strings.APP_TITLE)
        self.lbl_name.setStyleSheet(
            f"font-size: 20px; font-weight: bold; color: {t['text_heading']};"
        )
        self.lbl_sub = QLabel(Strings.ABOUT_SUBTITLE)
        self.lbl_sub.setStyleSheet(f"font-size: 12px; color: {t['text_secondary']};")
        title_col.addWidget(self.lbl_name)
        title_col.addWidget(self.lbl_sub)
        header.addLayout(title_col, stretch=1)
        layout.addLayout(header)

        info_box = QGroupBox()
        info_layout = QVBoxLayout(info_box)
        info_layout.setSpacing(6)

        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        pyside_ver = getattr(PySide6, "__version__", "6")
        os_desc = f"{platform.system()} {platform.release()}"

        self.lbl_version = QLabel(Strings.ABOUT_VERSION.format(version=__version__))
        self.lbl_version.setStyleSheet(f"font-weight: bold; color: {t['accent']};")
        self.lbl_env = QLabel(
            Strings.ABOUT_ENV.format(python=py_ver, pyside=pyside_ver, os=os_desc)
        )
        self.lbl_env.setWordWrap(True)
        self.lbl_env.setStyleSheet(f"color: {t['text']}; font-size: 12px;")
        self.lbl_license = QLabel(Strings.ABOUT_LICENSE)
        self.lbl_license.setStyleSheet(f"color: {t['text_muted']}; font-size: 12px;")

        info_layout.addWidget(self.lbl_version)
        info_layout.addWidget(self.lbl_env)
        info_layout.addWidget(self.lbl_license)
        layout.addWidget(info_box)

        btn_row = QHBoxLayout()
        self.btn_github = QPushButton(Strings.ABOUT_OPEN_GITHUB)
        self.btn_github.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL))
        )
        btn_row.addWidget(self.btn_github)

        if self._on_check_updates is not None:
            self.btn_updates = QPushButton(Strings.ABOUT_CHECK_UPDATES)
            self.btn_updates.clicked.connect(self._trigger_update_check)
            btn_row.addWidget(self.btn_updates)

        btn_row.addStretch()
        self.btn_close = QPushButton(Strings.IMG_PREVIEW_CLOSE)
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        layout.addLayout(btn_row)

    def _trigger_update_check(self) -> None:
        self.accept()
        if self._on_check_updates is not None:
            self._on_check_updates()


class ShortcutsDialog(QDialog):
    """Bilingual keyboard shortcuts cheat sheet grouped by workflow area."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(Strings.SHORTCUTS_WINDOW_TITLE)
        self.resize(520, 520)

        t = get_theme_tokens()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)

        sections = [
            (
                Strings.SHORTCUTS_SEC_EDITING,
                [
                    ("Ctrl+S", Strings.SHORTCUTS_DESC_SAVE),
                    ("Ctrl+Shift+S", Strings.SHORTCUTS_DESC_SAVE_AS),
                    ("Ctrl+Z", Strings.SHORTCUTS_DESC_UNDO),
                    ("Ctrl+Y", Strings.SHORTCUTS_DESC_REDO),
                    ("Alt+↑ / Alt+↓", Strings.SHORTCUTS_DESC_MOVE),
                    ("Ctrl+C / X / V", Strings.SHORTCUTS_DESC_COPY_CUT_PASTE),
                    ("Ctrl+D", Strings.SHORTCUTS_DESC_DUPLICATE),
                    ("Delete", Strings.SHORTCUTS_DESC_DELETE),
                    ("Space", Strings.SHORTCUTS_DESC_TOGGLE_ENABLED),
                ],
            ),
            (
                Strings.SHORTCUTS_SEC_CAPTURE,
                [
                    ("F8", Strings.SHORTCUTS_DESC_PICK_COORDS),
                    ("Ctrl+F8", Strings.SHORTCUTS_DESC_PICK_ELEMENT),
                    ("F9", Strings.SHORTCUTS_DESC_CAPTURE_IMAGE),
                    ("Tab", Strings.SHORTCUTS_DESC_CAPTURE_TAB),
                    ("Esc", Strings.SHORTCUTS_DESC_CAPTURE_ESC),
                ],
            ),
            (
                Strings.SHORTCUTS_SEC_EXECUTION,
                [
                    ("F5", Strings.SHORTCUTS_DESC_RUN),
                    ("F11", Strings.SHORTCUTS_DESC_PAUSE),
                    ("F12", Strings.SHORTCUTS_DESC_STOP),
                    ("F1", Strings.SHORTCUTS_DESC_SHORTCUTS),
                ],
            ),
        ]

        for sec_title, rows in sections:
            box = QGroupBox(sec_title)
            grid = QGridLayout(box)
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(6)
            for row_idx, (keys, desc) in enumerate(rows):
                lbl_key = QLabel(keys)
                lbl_key.setAlignment(Qt.AlignmentFlag.AlignCenter)
                lbl_key.setMinimumWidth(115)
                lbl_key.setStyleSheet(
                    f"background-color: {t['bg_alt']}; color: {t['accent']}; "
                    f"border: 1px solid {t['border']}; border-radius: 4px; "
                    "padding: 3px 8px; font-weight: bold; font-size: 11px;"
                )
                lbl_desc = QLabel(desc)
                lbl_desc.setWordWrap(True)
                lbl_desc.setStyleSheet(f"color: {t['text']}; font-size: 12px;")
                grid.addWidget(lbl_key, row_idx, 0)
                grid.addWidget(lbl_desc, row_idx, 1)
            grid.setColumnStretch(1, 1)
            body.addWidget(box)

        body.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_close = QPushButton(Strings.IMG_PREVIEW_CLOSE)
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        outer.addLayout(btn_row)


def build_main_menu_bar(win: MainWindow) -> None:
    """Populate MainWindow's Macro and Help menus cleanly."""
    menubar = win.menuBar()
    menubar.clear()

    menu_macro = menubar.addMenu(Strings.MENU_MACRO)
    menu_macro.addAction(f"💾 {Strings.MENU_SAVE_MACRO}").triggered.connect(win.save_current_macro)
    menu_macro.addAction(Strings.MENU_SAVE_AS).triggered.connect(win.save_current_macro_as)
    menu_macro.addSeparator()
    menu_macro.addAction(Strings.MENU_IMPORT_MACRO).triggered.connect(win._import_macro_file)
    menu_macro.addAction(Strings.MENU_EXPORT_MACRO).triggered.connect(win._export_macro_file)
    menu_macro.addSeparator()
    menu_macro.addAction(Strings.MACRO_PROPS_MENU).triggered.connect(win._open_macro_properties)
    menu_macro.addSeparator()
    menu_macro.addAction(f"↶ {Strings.UNDO} (Ctrl+Z)").triggered.connect(win._undo_edit)
    menu_macro.addAction(f"↷ {Strings.REDO} (Ctrl+Y)").triggered.connect(win._redo_edit)

    menu_help = menubar.addMenu(Strings.MENU_HELP)
    menu_help.addAction(f"📖 {Strings.MENU_USER_MANUAL}").triggered.connect(win._open_user_manual)
    menu_help.addAction(f"⌨ {Strings.MENU_SHORTCUTS}").triggered.connect(win._open_shortcuts_dialog)
    menu_help.addSeparator()
    menu_help.addAction(Strings.UPDATE_CHECK_MENU).triggered.connect(win._check_updates_interactive)
    menu_help.addSeparator()
    menu_help.addAction(Strings.OPEN_SETTINGS_FOLDER).triggered.connect(win._open_settings_folder)
    menu_help.addAction(Strings.OPEN_RESULTS_FOLDER).triggered.connect(win._open_results_folder)
    menu_help.addSeparator()
    menu_help.addAction(Strings.MENU_ABOUT).triggered.connect(win._open_about_dialog)


def open_user_manual_with_fallback(parent: QWidget, lang: str | None = None) -> bool:
    """Open local manual if associated on Windows; fall back to GitHub URL on OSError."""
    active_lang = "ko" if (lang or get_current_language()).lower().startswith("ko") else "en"
    target, is_local = resolve_user_manual_target(active_lang)
    if is_local:
        try:
            os.startfile(target)
            return True
        except OSError:
            pass
    fallback_url = GITHUB_MANUAL_URLS[active_lang]
    if QDesktopServices.openUrl(QUrl(fallback_url)):
        return True
    QMessageBox.warning(parent, Strings.MENU_HELP, Strings.MANUAL_OPEN_FAILED)
    return False
