"""Macro library panel for managing local and shared .swm files (Section 13.1).

Features:
- Folder-based macro listing with search filter
- Collaborative edit lock status indicators
- Create, duplicate, rename, and delete actions
- Theme-aware rendering and bilingual UI support
"""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QMouseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from stepwise.core import app_paths as _app_paths
from stepwise.core.app_paths import load_user_settings
from stepwise.core.models import Macro, macro_settings_from_user_settings
from stepwise.core.package import repack_swm_with_updated_macro, save_package
from stepwise.services.lock import check_lock_status, is_lock_owned_by, release_lock
from stepwise.ui.strings import Strings
from stepwise.ui.theme import get_theme_tokens

_ORIG_LOAD_USER_SETTINGS = load_user_settings


def _file_sha256(path: str) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


class _MacroListWidget(QListWidget):
    """QListWidget that does not change selection or load macros on right-click."""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            return
        super().mousePressEvent(event)


class MacroLibraryPanel(QWidget):
    macro_selected = Signal(str)  # swm_path
    macro_created = Signal(str)
    macro_renamed = Signal(str, str)  # (old_path, new_path)
    macro_deleted = Signal(str)  # deleted_path

    def __init__(self, library_dir: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.library_dir = library_dir
        os.makedirs(self.library_dir, exist_ok=True)
        # Optional guard asked right before a new macro file is written.
        self.before_create: Callable[[], bool] | None = None
        # Optional hook run before a prompt opens (e.g. to cancel pending input).
        self.before_prompt: Callable[[], None] | None = None
        # Optional lock session token supplied by owning MainWindow for lock checks.
        self.current_lock_token: str | None = None
        # SHA-256 of the source file snapshotted immediately before rename.
        self._last_renamed_orig_sha256: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        # Title
        self.title_lbl = QLabel(Strings.LIBRARY_TITLE)
        layout.addWidget(self.title_lbl)

        # Search bar
        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText(Strings.SEARCH_MACROS)
        self.txt_search.textChanged.connect(self._filter_list)
        layout.addWidget(self.txt_search)

        # List Widget
        self.list_widget = _MacroListWidget()
        self.list_widget.itemSelectionChanged.connect(self._on_selection_changed)
        self.list_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_widget.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.list_widget)

        # Action Buttons
        btn_layout = QHBoxLayout()
        self.btn_new = QPushButton(Strings.NEW_MACRO)
        self.btn_new.clicked.connect(self._on_new_macro)
        btn_layout.addWidget(self.btn_new)

        self.btn_duplicate = QPushButton(Strings.DUPLICATE_MACRO)
        self.btn_duplicate.clicked.connect(self._on_duplicate_macro)
        btn_layout.addWidget(self.btn_duplicate)

        layout.addLayout(btn_layout)

        self._apply_theme_styles()
        self.refresh_list()

    def _apply_theme_styles(self) -> None:
        t = get_theme_tokens()
        self.title_lbl.setStyleSheet(
            f"font-size: 14px; font-weight: bold; color: {t['text_heading']};"
        )

    def retranslate_ui(self) -> None:
        """Update labels and colors on language or theme switch."""
        self.title_lbl.setText(Strings.LIBRARY_TITLE)
        self.txt_search.setPlaceholderText(Strings.SEARCH_MACROS)
        self.btn_new.setText(Strings.NEW_MACRO)
        self.btn_duplicate.setText(Strings.DUPLICATE_MACRO)
        self._apply_theme_styles()
        self.refresh_list()

    def set_library_dir(self, new_dir: str) -> None:
        """Update the library directory and refresh."""
        self.library_dir = new_dir
        os.makedirs(self.library_dir, exist_ok=True)
        self.refresh_list()

    def refresh_list(self) -> None:
        """Scan library folder and populate list without emitting spurious selection changes."""
        t = get_theme_tokens()
        selected = self.list_widget.selectedItems()
        prev_path = selected[0].data(Qt.UserRole) if selected else None
        prev_norm = os.path.normcase(os.path.abspath(prev_path)) if prev_path else None

        blocked = self.list_widget.blockSignals(True)
        try:
            self.list_widget.clear()
            if not os.path.exists(self.library_dir):
                return

            restored_item: QListWidgetItem | None = None
            for fname in sorted(os.listdir(self.library_dir)):
                if fname.lower().endswith(".swm") or fname.lower().endswith(".json"):
                    full_path = os.path.join(self.library_dir, fname)
                    is_locked, lock_info, is_stale = check_lock_status(full_path)

                    item = QListWidgetItem(fname)
                    item.setData(Qt.UserRole, full_path)
                    item.setForeground(QBrush(QColor(t["text"])))

                    if is_locked:
                        if lock_info:
                            lock_desc = (
                                f"🔒 {Strings.LOCKED_BY_USER.format(user=lock_info.user, machine=lock_info.machine)}"
                            )
                        else:
                            lock_desc = f"🔒 {Strings.LOCKED_GENERIC}"
                        item.setText(f"{fname} ({lock_desc})")
                        item.setForeground(QBrush(QColor(t["status_fail"])))

                    self.list_widget.addItem(item)
                    if (
                        prev_norm
                        and os.path.normcase(os.path.abspath(full_path)) == prev_norm
                    ):
                        restored_item = item

            if restored_item is not None:
                self.list_widget.setCurrentItem(restored_item)
            self._filter_list(self.txt_search.text())
        finally:
            self.list_widget.blockSignals(blocked)

    def select_path(self, swm_path: str | None, emit: bool = True) -> bool:
        """Select the list item for swm_path. With emit=False no load is triggered."""
        target = os.path.normcase(os.path.abspath(swm_path)) if swm_path else None
        match = None
        for idx in range(self.list_widget.count()):
            item = self.list_widget.item(idx)
            if target and os.path.normcase(os.path.abspath(item.data(Qt.UserRole))) == target:
                match = item
                break
        blocked = self.list_widget.blockSignals(not emit)
        try:
            if match is not None:
                self.list_widget.setCurrentItem(match)
            else:
                self.list_widget.clearSelection()
        finally:
            self.list_widget.blockSignals(blocked)
        return match is not None

    def _filter_list(self, query: str) -> None:
        q = query.strip().lower()
        for idx in range(self.list_widget.count()):
            it = self.list_widget.item(idx)
            it.setHidden(q not in it.text().lower())

    def _on_selection_changed(self) -> None:
        items = self.list_widget.selectedItems()
        if items:
            swm_path = items[0].data(Qt.UserRole)
            self.macro_selected.emit(swm_path)

    def _on_new_macro(self) -> None:
        if self.before_prompt is not None:
            self.before_prompt()
        name, ok = QInputDialog.getText(self, Strings.NEW_MACRO, Strings.NEW_MACRO_PROMPT)
        if ok and name.strip():
            safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in name.strip())
            swm_path = os.path.join(self.library_dir, f"{safe_name}.swm")
            if os.path.exists(swm_path):
                QMessageBox.warning(
                    self,
                    Strings.MACRO_EXISTS_TITLE,
                    Strings.MACRO_EXISTS_MSG.format(name=f"{safe_name}.swm"),
                )
                return
            # Let the owner resolve unsaved edits first; on Cancel nothing is written.
            if self.before_create is not None and not self.before_create():
                return
            user_cfg = (
                load_user_settings()
                if load_user_settings is not _ORIG_LOAD_USER_SETTINGS
                else _app_paths.load_user_settings()
            )
            macro = Macro(
                name=name.strip(),
                settings=macro_settings_from_user_settings(user_cfg),
            )
            save_package(macro, swm_path)
            self.refresh_list()
            self.macro_created.emit(swm_path)

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        return "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in name.strip())

    def _next_unique_copy_path(self, orig_path: str) -> str:
        base, ext = os.path.splitext(orig_path)
        candidate = f"{base}_Copy{ext}"
        counter = 2
        while os.path.exists(candidate):
            candidate = f"{base}_Copy{counter}{ext}"
            counter += 1
        return candidate

    def _is_locked_by_other(self, swm_path: str) -> bool:
        is_locked, info, is_stale = check_lock_status(swm_path)
        if not is_locked or is_stale or info is None:
            return False
        if is_lock_owned_by(info, expected_token=self.current_lock_token):
            return False
        QMessageBox.warning(
            self,
            Strings.LOCK_CONFLICT_TITLE,
            Strings.LOCK_MODIFY_BLOCKED.format(
                name=os.path.basename(swm_path),
                user=info.user,
                machine=info.machine,
            ),
        )
        return True

    def _resolve_target_path(self, target_path: object = None) -> str | None:
        if isinstance(target_path, str) and target_path:
            return target_path
        items = self.list_widget.selectedItems()
        if not items:
            return None
        return items[0].data(Qt.UserRole)

    def _on_duplicate_macro(self, target_path: str | bool | None = None) -> None:
        orig_path = self._resolve_target_path(target_path)
        if not orig_path:
            return
        new_path = self._next_unique_copy_path(orig_path)
        try:
            if orig_path.lower().endswith(".swm"):
                def _transform_dup(m: Macro) -> None:
                    m.id = str(uuid.uuid4())
                    m.name = f"{m.name} (Copy)"

                repack_swm_with_updated_macro(orig_path, new_path, _transform_dup)
            else:
                shutil.copy2(orig_path, new_path)
            self.refresh_list()
        except Exception as exc:
            QMessageBox.warning(self, Strings.LIB_OP_ERROR_TITLE, str(exc))

    def _on_rename_macro(self, target_path: str | bool | None = None) -> None:
        orig_path = self._resolve_target_path(target_path)
        if not orig_path:
            return
        if self.before_prompt is not None:
            self.before_prompt()
        if self._is_locked_by_other(orig_path):
            return
        stem, ext = os.path.splitext(os.path.basename(orig_path))
        new_name, ok = QInputDialog.getText(
            self, Strings.LIB_RENAME_TITLE, Strings.LIB_RENAME_PROMPT, text=stem
        )
        if not ok or not new_name.strip():
            return
        safe_name = self._sanitize_filename(new_name)
        new_path = os.path.join(self.library_dir, f"{safe_name}{ext}")
        abs_orig = os.path.abspath(orig_path)
        abs_new = os.path.abspath(new_path)
        if abs_new == abs_orig:
            return
        case_only_rename = os.path.normcase(abs_new) == os.path.normcase(abs_orig)
        if not case_only_rename and os.path.exists(new_path):
            QMessageBox.warning(
                self,
                Strings.MACRO_EXISTS_TITLE,
                Strings.MACRO_EXISTS_MSG.format(name=f"{safe_name}{ext}"),
            )
            return
        selected = self.list_widget.selectedItems()
        selected_path = selected[0].data(Qt.UserRole) if selected else None
        was_selected = bool(
            selected_path
            and os.path.normcase(os.path.abspath(selected_path)) == os.path.normcase(abs_orig)
        )
        tmp_path: str | None = None
        backup_path: str | None = None
        created_new_path: str | None = None
        self._last_renamed_orig_sha256 = _file_sha256(orig_path)
        try:
            if case_only_rename:
                tmp_path = os.path.join(
                    self.library_dir, f".rename_{uuid.uuid4().hex}{ext}"
                )
                backup_path = os.path.join(
                    self.library_dir, f".backup_{uuid.uuid4().hex}{ext}"
                )
                if orig_path.lower().endswith(".swm"):
                    repack_swm_with_updated_macro(
                        orig_path,
                        tmp_path,
                        lambda m: setattr(m, "name", new_name.strip()),
                    )
                    os.replace(orig_path, backup_path)
                    os.replace(tmp_path, new_path)
                    tmp_path = None
                else:
                    shutil.copy2(orig_path, tmp_path)
                    os.replace(orig_path, backup_path)
                    os.replace(tmp_path, new_path)
                    tmp_path = None
                os.remove(backup_path)
                backup_path = None
            elif orig_path.lower().endswith(".swm"):
                repack_swm_with_updated_macro(
                    orig_path,
                    new_path,
                    lambda m: setattr(m, "name", new_name.strip()),
                )
                created_new_path = new_path
                os.remove(orig_path)
                created_new_path = None
            else:
                os.replace(orig_path, new_path)
            release_lock(orig_path, expected_token=self.current_lock_token)
            self.refresh_list()
            if was_selected:
                self.select_path(new_path, emit=False)
            self.macro_renamed.emit(orig_path, new_path)
        except Exception as exc:
            if (
                created_new_path
                and os.path.exists(created_new_path)
                and os.path.exists(orig_path)
            ):
                try:
                    os.remove(created_new_path)
                except OSError:
                    pass
            if backup_path and os.path.exists(backup_path) and not os.path.exists(orig_path):
                try:
                    os.replace(backup_path, orig_path)
                except OSError:
                    pass
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            self.refresh_list()
            QMessageBox.warning(self, Strings.LIB_OP_ERROR_TITLE, str(exc))

    def _on_delete_macro(self, target_path: str | bool | None = None) -> None:
        orig_path = self._resolve_target_path(target_path)
        if not orig_path:
            return
        if self.before_prompt is not None:
            self.before_prompt()
        if self._is_locked_by_other(orig_path):
            return
        fname = os.path.basename(orig_path)
        reply = QMessageBox.question(
            self,
            Strings.LIB_DELETE_TITLE,
            Strings.LIB_DELETE_CONFIRM.format(name=fname),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            os.remove(orig_path)
            release_lock(orig_path, expected_token=self.current_lock_token)
            self.refresh_list()
            self.macro_deleted.emit(orig_path)
        except Exception as exc:
            QMessageBox.warning(self, Strings.LIB_OP_ERROR_TITLE, str(exc))

    def _open_library_folder(self) -> None:
        try:
            os.makedirs(self.library_dir, exist_ok=True)
            os.startfile(self.library_dir)
        except Exception:
            QMessageBox.warning(self, Strings.LIB_OP_ERROR_TITLE, Strings.FOLDER_OPEN_FAILED)

    def _show_context_menu(self, pos: QPoint) -> None:
        item = self.list_widget.itemAt(pos)
        target_path = item.data(Qt.UserRole) if item is not None else None
        has_target = bool(target_path)

        menu = QMenu(self)
        act_new = menu.addAction(Strings.NEW_MACRO)
        act_new.triggered.connect(self._on_new_macro)

        act_dup = menu.addAction(Strings.DUPLICATE_MACRO)
        act_dup.setEnabled(has_target)
        act_dup.triggered.connect(lambda _checked=False, p=target_path: self._on_duplicate_macro(p))

        act_ren = menu.addAction(Strings.LIB_CTX_RENAME)
        act_ren.setEnabled(has_target)
        act_ren.triggered.connect(lambda _checked=False, p=target_path: self._on_rename_macro(p))

        act_del = menu.addAction(Strings.LIB_CTX_DELETE)
        act_del.setEnabled(has_target)
        act_del.triggered.connect(lambda _checked=False, p=target_path: self._on_delete_macro(p))

        menu.addSeparator()
        act_ref = menu.addAction(Strings.LIB_CTX_REFRESH)
        act_ref.triggered.connect(self.refresh_list)

        act_open = menu.addAction(Strings.LIB_CTX_OPEN_FOLDER)
        act_open.triggered.connect(self._open_library_folder)

        menu.exec(self.list_widget.viewport().mapToGlobal(pos))
