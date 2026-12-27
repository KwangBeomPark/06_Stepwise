"""Data integration and preview panel with Status column (Section 10.3 & 12.5).

Features:
- Excel (.xlsx) and CSV table viewer
- Real-time row Status updates (Pending / Done / Failed / Interrupted / Skipped)
- Canonical status code decoupling from localized display text
- Row context menu (Retry, Skip, Mark as Done, Run only this row)
- Header click emits variable placeholder for text input
- Drag & drop of a single .xlsx/.csv file, empty-state hint and reconnect button
"""

from __future__ import annotations

import os
from collections.abc import Callable, Collection, Mapping
from datetime import datetime

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from stepwise.services.data_source import (
    export_execution_results_xlsx,
    get_excel_sheet_info,
    read_data_file,
)
from stepwise.ui.strings import Strings, format_status_display, normalize_status_code
from stepwise.ui.theme import get_theme_tokens

DATA_FILE_EXTENSIONS = (".xlsx", ".csv")


class _NoWheelComboBox(QComboBox):
    """QComboBox that ignores accidental mouse wheel scrolls unless focused."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)


class _NoWheelSpinBox(QSpinBox):
    """QSpinBox that ignores unfocused wheel events and defers multi-digit edits."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setKeyboardTracking(False)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)
_CSV_ENCODINGS: tuple[tuple[str, str | None], ...] = (
    ("AUTO", None),
    ("UTF-8 (BOM)", "utf-8-sig"),
    ("UTF-8", "utf-8"),
    ("CP949 / EUC-KR", "cp949"),
    ("CP1250", "cp1250"),
    ("UTF-16", "utf-16"),
)
_CSV_DELIMITERS: tuple[tuple[str, str | None], ...] = (
    ("DATA_OPTION_AUTO", None),
    ("DATA_DELIM_COMMA", ","),
    ("DATA_DELIM_SEMICOLON", ";"),
    ("DATA_DELIM_TAB", "\t"),
    ("DATA_DELIM_PIPE", "|"),
)
_STATUS_FILTER_SPECS: tuple[tuple[str, str], ...] = (
    ("all", "DATA_STATUS_FILTER_ALL"),
    ("failed", "DATA_STATUS_FILTER_FAILED"),
    ("incomplete", "DATA_STATUS_FILTER_INCOMPLETE"),
    ("done", "DATA_STATUS_FILTER_DONE"),
    ("skipped", "DATA_STATUS_FILTER_SKIPPED"),
)


class DataPanel(QWidget):
    data_loaded = Signal(str, list, list, list)  # (file_path, headers, rows, row_numbers)
    insert_variable_requested = Signal(str)  # "{ColumnName}"
    row_status_override = Signal(int, str)  # (row_number, new_status)
    run_only_row_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current_filepath: str | None = None
        self._headers: list[str] = []
        self._rows: list[dict[str, str]] = []
        self._row_numbers: list[int] = []
        # Stores canonical status code ('Pending', 'Done', 'Failed', 'Running', 'Interrupted', 'Skipped')
        self._row_statuses: dict[int, str] = {}
        # Stores detail metadata per row: {"timestamp": "...", "reason": "..."}
        self._row_details: dict[int, dict[str, str]] = {}
        self._reconnect_path: str | None = None
        self._reconnect_options: dict[str, object] | None = None
        self._default_source_options: dict[str, object] | None = None
        self._running = False
        self._source_sheet: str | None = None  # Explicit sheet choice; None = workbook active sheet
        self._display_sheet: str | None = None  # Sheet actually displayed in combo
        self._active_sheet_name: str | None = None
        self._source_header_row: int = 1
        self._source_encoding: str | None = None
        self._source_delimiter: str | None = None
        self._available_sheets: list[str] = []
        self._status_filter: str = "all"
        self._hidden_selected_row_number: int | None = None
        self._last_load_error: Exception | None = None
        self._data_load_epoch: int = 0
        # Optional hook run before the file dialog opens (e.g. to cancel pending input).
        self.before_prompt: Callable[[], None] | None = None
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        # Header controls
        top_layout = QHBoxLayout()
        self.btn_select_file = QPushButton(Strings.SELECT_DATA_FILE)
        self.btn_select_file.setToolTip(Strings.Tooltips.CHOOSE_DATA_FILE)
        self.btn_select_file.clicked.connect(self._on_choose_file)
        self.btn_reconnect = QPushButton()
        self.btn_reconnect.clicked.connect(self._on_reconnect_clicked)
        self.btn_reconnect.hide()
        self.btn_export = QPushButton(f"📊 {Strings.EXPORT_RESULTS}")
        self.btn_export.setToolTip(Strings.EXPORT_RESULTS)
        self.btn_export.setEnabled(False)
        self.btn_export.clicked.connect(self._on_export_clicked)
        self.lbl_info = QLabel(Strings.NO_DATA)

        top_layout.addWidget(self.btn_select_file)
        top_layout.addWidget(self.btn_reconnect)
        top_layout.addWidget(self.btn_export)
        top_layout.addWidget(self.lbl_info)
        top_layout.addStretch()

        self.lbl_status_summary = QLabel("")
        self.lbl_status_summary.hide()
        top_layout.addWidget(self.lbl_status_summary)

        self.lbl_status_filter = QLabel(Strings.DATA_STATUS_FILTER_LABEL)
        self.lbl_status_filter.hide()
        self.cmb_status_filter = _NoWheelComboBox()
        self._populate_status_filter_combo()
        self.cmb_status_filter.currentIndexChanged.connect(self._on_status_filter_changed)
        self.cmb_status_filter.hide()
        top_layout.addWidget(self.lbl_status_filter)
        top_layout.addWidget(self.cmb_status_filter)
        layout.addLayout(top_layout)

        # Contextual Data Source Options bar (Sheet / Header Row / CSV Encoding / Delimiter + Apply)
        self.options_widget = QWidget()
        opts_layout = QHBoxLayout(self.options_widget)
        opts_layout.setContentsMargins(0, 0, 0, 0)
        opts_layout.setSpacing(8)

        self.lbl_sheet = QLabel(Strings.SHEET)
        self.cmb_sheet = _NoWheelComboBox()
        self.cmb_sheet.setMinimumWidth(110)
        opts_layout.addWidget(self.lbl_sheet)
        opts_layout.addWidget(self.cmb_sheet)

        self.lbl_encoding = QLabel(Strings.ENCODING)
        self.cmb_encoding = _NoWheelComboBox()
        self._populate_encoding_combo()
        opts_layout.addWidget(self.lbl_encoding)
        opts_layout.addWidget(self.cmb_encoding)

        self.lbl_delimiter = QLabel(Strings.DELIMITER)
        self.cmb_delimiter = _NoWheelComboBox()
        self._populate_delimiter_combo()
        opts_layout.addWidget(self.lbl_delimiter)
        opts_layout.addWidget(self.cmb_delimiter)

        self.lbl_header_row = QLabel(Strings.HEADER_ROW)
        self.spin_header_row = _NoWheelSpinBox()
        self.spin_header_row.setRange(1, 50)
        self.spin_header_row.setValue(1)
        opts_layout.addWidget(self.lbl_header_row)
        opts_layout.addWidget(self.spin_header_row)

        self.btn_apply_options = QPushButton(Strings.DATA_APPLY_OPTIONS)
        self.btn_apply_options.clicked.connect(self._on_apply_source_options)
        opts_layout.addWidget(self.btn_apply_options)
        opts_layout.addStretch()
        self.options_widget.hide()
        layout.addWidget(self.options_widget)

        # Horizontally scrollable chips container for quick column variable insertion
        self.chips_scroll = QScrollArea()
        self.chips_scroll.setWidgetResizable(True)
        self.chips_scroll.setFrameShape(QScrollArea.NoFrame)
        self.chips_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chips_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.chips_scroll.setFixedHeight(38)

        self.chips_widget = QWidget()
        self.chips_layout = QHBoxLayout(self.chips_widget)
        self.chips_layout.setContentsMargins(0, 2, 0, 2)
        self.chips_layout.setSpacing(6)
        self.lbl_chips_title = QLabel(Strings.INSERT_VARIABLE_LABEL)
        self.chips_layout.addWidget(self.lbl_chips_title)
        self.chips_scroll.setWidget(self.chips_widget)
        self.chips_scroll.hide()
        layout.addWidget(self.chips_scroll)

        # Empty-state hint (page 0) and table (page 1)
        self.stack = QStackedWidget()
        self.lbl_empty = QLabel(Strings.DATA_DROP_HINT)
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        self.stack.addWidget(self.lbl_empty)

        # Table (read-only preview: the source file is never modified)
        self.table = QTableWidget()
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.horizontalHeader().sectionClicked.connect(self._on_header_clicked)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.currentCellChanged.connect(self._on_table_selection_changed)
        self.stack.addWidget(self.table)
        layout.addWidget(self.stack)

        self._apply_theme_styles()

    def _populate_encoding_combo(self) -> None:
        current = self.cmb_encoding.currentData() if self.cmb_encoding.count() else None
        blocked = self.cmb_encoding.blockSignals(True)
        try:
            self.cmb_encoding.clear()
            for label, val in _CSV_ENCODINGS:
                text = Strings.DATA_OPTION_AUTO if label == "AUTO" else label
                self.cmb_encoding.addItem(text, val)
            idx = self.cmb_encoding.findData(current)
            self.cmb_encoding.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.cmb_encoding.blockSignals(blocked)

    def _populate_delimiter_combo(self) -> None:
        current = self.cmb_delimiter.currentData() if self.cmb_delimiter.count() else None
        blocked = self.cmb_delimiter.blockSignals(True)
        try:
            self.cmb_delimiter.clear()
            for str_key, val in _CSV_DELIMITERS:
                self.cmb_delimiter.addItem(getattr(Strings, str_key), val)
            idx = self.cmb_delimiter.findData(current)
            self.cmb_delimiter.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.cmb_delimiter.blockSignals(blocked)

    def _populate_status_filter_combo(self) -> None:
        current = self._status_filter
        blocked = self.cmb_status_filter.blockSignals(True)
        try:
            self.cmb_status_filter.clear()
            for code, str_key in _STATUS_FILTER_SPECS:
                self.cmb_status_filter.addItem(getattr(Strings, str_key), code)
            idx = self.cmb_status_filter.findData(current)
            self.cmb_status_filter.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.cmb_status_filter.blockSignals(blocked)

    def _apply_theme_styles(self) -> None:
        t = get_theme_tokens()
        self.lbl_info.setStyleSheet(f"color: {t['text_muted']}; font-weight: 500;")
        self.lbl_status_summary.setStyleSheet(
            f"color: {t['text_secondary']}; font-size: 11px; font-weight: 500;"
        )
        self.lbl_chips_title.setStyleSheet(f"font-weight: bold; color: {t['text_muted']};")
        self.lbl_empty.setStyleSheet(
            f"color: {t['text_secondary']}; font-size: 14px; padding: 16px; "
            f"border: 2px dashed {t['chip_border']}; border-radius: 8px;"
        )

    def retranslate_ui(self) -> None:
        """Update labels, chips, and table status strings on language/theme switch."""
        self.btn_select_file.setText(Strings.SELECT_DATA_FILE)
        self.btn_select_file.setToolTip(Strings.Tooltips.CHOOSE_DATA_FILE)
        self.btn_export.setText(f"📊 {Strings.EXPORT_RESULTS}")
        self.btn_export.setToolTip(Strings.EXPORT_RESULTS)
        self.lbl_chips_title.setText(Strings.INSERT_VARIABLE_LABEL)
        self.lbl_empty.setText(Strings.DATA_DROP_HINT)
        self.lbl_sheet.setText(Strings.SHEET)
        self.lbl_header_row.setText(Strings.HEADER_ROW)
        self.lbl_encoding.setText(Strings.ENCODING)
        self.lbl_delimiter.setText(Strings.DELIMITER)
        self.btn_apply_options.setText(Strings.DATA_APPLY_OPTIONS)
        self.lbl_status_filter.setText(Strings.DATA_STATUS_FILTER_LABEL)
        self._populate_encoding_combo()
        self._populate_delimiter_combo()
        self._populate_status_filter_combo()
        self._apply_theme_styles()
        self.set_reconnect_hint(self._reconnect_path, options=self._reconnect_options)
        if not self._current_filepath:
            self.lbl_info.setText(Strings.NO_DATA)
        else:
            self.lbl_info.setText(self._loaded_summary())
        if self._headers:
            self._rebuild_chips()
            self._rebuild_table()
        self._update_status_summary()

    def set_running(self, running: bool) -> None:
        """Lock the data source while a run uses it (drop, choose and reconnect)."""
        self._running = running
        self.btn_select_file.setEnabled(not running)
        self.btn_reconnect.setEnabled(not running)
        self.cmb_sheet.setEnabled(not running)
        self.spin_header_row.setEnabled(not running)
        self.cmb_encoding.setEnabled(not running)
        self.cmb_delimiter.setEnabled(not running)
        self.btn_apply_options.setEnabled(not running)
        if not running and self._current_filepath:
            self.lbl_info.setText(self._loaded_summary())

    def set_default_source_options(self, options: dict[str, object] | None) -> None:
        """Store macro-level DataSourceConfig defaults for subsequent choose/drop loads."""
        self._default_source_options = dict(options) if options else None

    def get_data_source_options(self) -> dict[str, object]:
        """Return currently active source reader options for macro persistence."""
        return {
            "sheet": self._source_sheet,
            "header_row": self._source_header_row,
            "encoding": self._source_encoding,
            "delimiter": self._source_delimiter,
        }

    def _sync_source_options_ui(self, filepath: str) -> None:
        is_xlsx = filepath.lower().endswith(".xlsx")
        for w in (self.cmb_sheet, self.spin_header_row, self.cmb_encoding, self.cmb_delimiter):
            w.blockSignals(True)
        try:
            self.lbl_sheet.setVisible(is_xlsx)
            self.cmb_sheet.setVisible(is_xlsx)
            self.lbl_encoding.setVisible(not is_xlsx)
            self.cmb_encoding.setVisible(not is_xlsx)
            self.lbl_delimiter.setVisible(not is_xlsx)
            self.cmb_delimiter.setVisible(not is_xlsx)

            if is_xlsx:
                self.cmb_sheet.clear()
                for s_name in self._available_sheets:
                    self.cmb_sheet.addItem(s_name, s_name)
                shown_sheet = self._source_sheet or self._display_sheet
                if shown_sheet:
                    idx = self.cmb_sheet.findData(shown_sheet)
                    if idx >= 0:
                        self.cmb_sheet.setCurrentIndex(idx)
            else:
                enc_idx = self.cmb_encoding.findData(self._source_encoding)
                self.cmb_encoding.setCurrentIndex(enc_idx if enc_idx >= 0 else 0)
                del_idx = self.cmb_delimiter.findData(self._source_delimiter)
                self.cmb_delimiter.setCurrentIndex(del_idx if del_idx >= 0 else 0)

            self.spin_header_row.setValue(max(1, int(self._source_header_row)))
        finally:
            for w in (self.cmb_sheet, self.spin_header_row, self.cmb_encoding, self.cmb_delimiter):
                w.blockSignals(False)
        self.options_widget.show()

    def _has_non_pending_statuses(self) -> bool:
        return any(
            normalize_status_code(st) != "Pending" for st in self._row_statuses.values()
        )

    def _on_apply_source_options(self) -> None:
        if self._running or not self._current_filepath:
            return
        is_xlsx = self._current_filepath.lower().endswith(".xlsx")
        selected_sheet = self.cmb_sheet.currentData() if is_xlsx else None
        if is_xlsx:
            # Keep sheet=None (active sheet) unless user chose a non-active sheet or already had explicit sheet
            if self._source_sheet is None and selected_sheet == self._active_sheet_name:
                sheet: str | None = None
            else:
                sheet = str(selected_sheet) if selected_sheet else None
        else:
            sheet = None
        header_row = int(self.spin_header_row.value())
        encoding = None if is_xlsx else self.cmb_encoding.currentData()
        delimiter = None if is_xlsx else self.cmb_delimiter.currentData()

        if (
            sheet == self._source_sheet
            and header_row == self._source_header_row
            and encoding == self._source_encoding
            and delimiter == self._source_delimiter
        ):
            return

        if self._has_non_pending_statuses():
            if self.before_prompt is not None:
                self.before_prompt()
            reply = QMessageBox.question(
                self,
                Strings.DATA_RELOAD_RESET_TITLE,
                Strings.DATA_RELOAD_RESET_MSG,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                self._sync_source_options_ui(self._current_filepath)
                return

        ok = self.load_file(
            self._current_filepath,
            sheet=sheet,
            header_row=header_row,
            encoding=encoding,
            delimiter=delimiter,
        )
        if not ok:
            self._sync_source_options_ui(self._current_filepath)

    def _load_file_with_macro_defaults(self, filepath: str) -> bool:
        """Apply macro's saved same-type data options when choosing or dropping a file."""
        opts = self._default_source_options
        if not opts:
            return self.load_file(filepath)
        is_xlsx = filepath.lower().endswith(".xlsx")
        saved_type = str(opts.get("type") or ("xlsx" if is_xlsx else "csv")).lower()
        if (is_xlsx and saved_type != "xlsx") or (not is_xlsx and saved_type != "csv"):
            return self.load_file(filepath)

        header_row = max(1, int(opts.get("header_row") or 1))
        use_sheet: str | None = None
        encoding: str | None = None
        delimiter: str | None = None
        if is_xlsx:
            saved_sheet = str(opts["sheet"]) if opts.get("sheet") else None
            if saved_sheet:
                try:
                    sheets, _ = get_excel_sheet_info(filepath)
                    if saved_sheet in sheets:
                        use_sheet = saved_sheet
                except Exception:
                    use_sheet = None
        else:
            encoding = str(opts["encoding"]) if opts.get("encoding") else None
            delimiter = str(opts["delimiter"]) if opts.get("delimiter") else None

        using_saved_options = bool(use_sheet or header_row != 1 or encoding or delimiter)
        if not using_saved_options:
            return self.load_file(filepath)

        if self.load_file(
            filepath,
            sheet=use_sheet,
            header_row=header_row,
            encoding=encoding,
            delimiter=delimiter,
            show_error=False,
        ):
            return True

        err = self._last_load_error
        if isinstance(err, PermissionError):
            return False
        if self.before_prompt is not None:
            self.before_prompt()
        reply = QMessageBox.question(
            self,
            Strings.DATA_LOAD_ERROR_TITLE,
            Strings.DATA_LOAD_RETRY_DEFAULTS_MSG.format(
                file=os.path.basename(filepath),
                error=err,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            return self.load_file(filepath)
        return False

    def _on_choose_file(self) -> None:
        if self._running:
            self.lbl_info.setText(Strings.DATA_LOCKED_RUNNING)
            return
        if self.before_prompt is not None:
            self.before_prompt()
        path, _ = QFileDialog.getOpenFileName(
            self,
            Strings.SELECT_DATA_FILE,
            "",
            "Data Files (*.xlsx *.csv);;Excel Files (*.xlsx);;CSV Files (*.csv)",
        )
        if path:
            self._load_file_with_macro_defaults(path)

    def load_file(
        self,
        filepath: str,
        *,
        sheet: str | None = None,
        header_row: int = 1,
        encoding: str | None = None,
        delimiter: str | None = None,
        show_error: bool = True,
    ) -> bool:
        """Load xlsx or csv file into table. A failure keeps the previous data."""
        self._last_load_error = None
        name = os.path.basename(filepath)
        try:
            is_xlsx = filepath.lower().endswith(".xlsx")
            sheets, active_sheet = get_excel_sheet_info(filepath) if is_xlsx else ([], None)
            effective_sheet = sheet if sheet else active_sheet
            headers, rows, row_nums = read_data_file(
                filepath,
                sheet=effective_sheet,
                header_row=header_row,
                encoding=encoding,
                delimiter=delimiter,
            )
        except Exception as e:
            self._last_load_error = e
            if isinstance(e, PermissionError):
                message = Strings.DATA_LOAD_PERMISSION_ERROR.format(file=name)
            else:
                message = Strings.DATA_LOAD_ERROR.format(file=name, error=e)
            status = Strings.DATA_LOAD_FAILED_STATUS.format(file=name)
            if self._current_filepath:
                status += "  " + Strings.DATA_KEEP_PREVIOUS.format(
                    file=os.path.basename(self._current_filepath)
                )
            self.lbl_info.setText(status)
            if show_error or isinstance(e, PermissionError):
                if self.before_prompt is not None:
                    self.before_prompt()
                QMessageBox.warning(self, Strings.DATA_LOAD_ERROR_TITLE, message)
            return False

        self._current_filepath = filepath
        self._available_sheets = sheets
        self._active_sheet_name = active_sheet
        self._display_sheet = effective_sheet
        # Persist explicit sheet selection only; leave None when using workbook's active sheet
        self._source_sheet = sheet if (is_xlsx and sheet) else None
        self._source_header_row = max(1, int(header_row))
        self._source_encoding = encoding
        self._source_delimiter = delimiter
        self._hidden_selected_row_number = None
        self._headers = headers
        self._rows = rows
        self._row_numbers = row_nums
        self._row_statuses.clear()
        self._row_details.clear()
        self._data_load_epoch += 1
        self.btn_export.setEnabled(len(rows) > 0)

        self._sync_source_options_ui(filepath)
        self._rebuild_table()
        self._rebuild_chips()
        self.set_reconnect_hint(None)
        self.lbl_info.setText(self._loaded_summary())
        self.lbl_status_summary.show()
        self.lbl_status_filter.show()
        self.cmb_status_filter.show()
        self._update_status_summary()
        self.data_loaded.emit(filepath, headers, rows, self._row_numbers)
        return True

    def _loaded_summary(self) -> str:
        return Strings.DATA_LOADED_SUMMARY.format(
            file=os.path.basename(self._current_filepath or ""),
            rows=len(self._rows),
            cols=len(self._headers),
        )

    def set_reconnect_hint(
        self,
        filepath: str | None,
        *,
        options: dict[str, object] | None = None,
    ) -> None:
        """Offer a one-click reconnect to the last data file; never loads silently."""
        self._reconnect_path = filepath
        self._reconnect_options = dict(options) if options else None
        if filepath and not self._current_filepath and os.path.isfile(filepath):
            self.btn_reconnect.setText(
                Strings.DATA_RECONNECT.format(file=os.path.basename(filepath))
            )
            self.btn_reconnect.setToolTip(filepath)
            self.btn_reconnect.show()
        else:
            self.btn_reconnect.hide()

    def _on_reconnect_clicked(self) -> None:
        if self._running:
            return
        if self._reconnect_path:
            opts = self._reconnect_options or {}
            self.load_file(
                self._reconnect_path,
                sheet=str(opts["sheet"]) if opts.get("sheet") else None,
                header_row=int(opts.get("header_row") or 1),
                encoding=str(opts["encoding"]) if opts.get("encoding") else None,
                delimiter=str(opts["delimiter"]) if opts.get("delimiter") else None,
            )

    @staticmethod
    def _dropped_data_file(event: QDragEnterEvent | QDropEvent) -> str | None:
        mime = event.mimeData()
        urls = mime.urls() if mime.hasUrls() else []
        if len(urls) != 1 or not urls[0].isLocalFile():
            return None
        path = urls[0].toLocalFile()
        if not path.lower().endswith(DATA_FILE_EXTENSIONS):
            return None
        return path

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if not self._running and self._dropped_data_file(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        if self._running:
            self.lbl_info.setText(Strings.DATA_LOCKED_RUNNING)
            event.ignore()
            return
        path = self._dropped_data_file(event)
        if not path:
            self.lbl_info.setText(Strings.DATA_DROP_UNSUPPORTED)
            event.ignore()
            return
        event.acceptProposedAction()
        self._load_file_with_macro_defaults(path)

    def _rebuild_chips(self) -> None:
        """Create clickable chip buttons for each column header inside a horizontal scroll area."""
        t = get_theme_tokens()
        while self.chips_layout.count() > 1:
            item = self.chips_layout.takeAt(1)
            if item.widget():
                item.widget().deleteLater()

        for header in self._headers:
            btn = QPushButton(f"+ {{{header}}}")
            btn.setStyleSheet(
                f"background-color: {t['chip_bg']}; color: {t['chip_fg']}; "
                f"border: 1px solid {t['chip_border']}; "
                "border-radius: 4px; padding: 2px 8px; font-weight: 600;"
            )
            btn.setToolTip(
                Strings.Tooltips.card(
                    f"{{{header}}}",
                    Strings.DATA_CHIP_TOOLTIP.format(column=header),
                )
            )
            btn.clicked.connect(lambda _, h=header: self.insert_variable_requested.emit(f"{{{h}}}"))
            self.chips_layout.addWidget(btn)

        self.chips_layout.addStretch()
        self.chips_widget.show()
        self.chips_scroll.show()

    def _rebuild_table(self) -> None:
        self.table.clear()
        col_names = [Strings.DATA_COL_ROW, Strings.DATA_COL_STATUS] + self._headers
        self.table.setColumnCount(len(col_names))
        self.table.setHorizontalHeaderLabels(col_names)
        self.table.setRowCount(len(self._rows))

        for idx, row in enumerate(self._rows):
            r_num = self._row_numbers[idx]
            # Col 0: Row number
            self.table.setItem(idx, 0, QTableWidgetItem(str(r_num)))

            # Col 1: Status (display localized label, style by canonical status code)
            canonical_status = self._row_statuses.get(r_num, "Pending")
            display_text = format_status_display(canonical_status)
            item_status = QTableWidgetItem(display_text)
            item_status.setData(Qt.ItemDataRole.UserRole, canonical_status)
            self._apply_status_style(item_status, canonical_status)
            self.table.setItem(idx, 1, item_status)

            # Rest of data columns
            for col_idx, col_name in enumerate(self._headers):
                val = row.get(col_name, "")
                self.table.setItem(idx, col_idx + 2, QTableWidgetItem(val))

        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self._apply_status_filter()
        self.stack.setCurrentWidget(self.table)

    def _on_table_selection_changed(self, *_args: object) -> None:
        cur_row = self.table.currentRow()
        if 0 <= cur_row < len(self._row_numbers) and not self.table.isRowHidden(cur_row):
            self._hidden_selected_row_number = None

    def _clear_hidden_selection(self) -> None:
        cur_row = self.table.currentRow()
        if 0 <= cur_row < len(self._row_numbers) and self.table.isRowHidden(cur_row):
            self._hidden_selected_row_number = self._row_numbers[cur_row]
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)

    def _restore_hidden_selection_if_visible(self) -> None:
        if self._hidden_selected_row_number is None or self.table.currentRow() >= 0:
            return
        for idx, r_num in enumerate(self._row_numbers):
            if r_num == self._hidden_selected_row_number:
                if not self.table.isRowHidden(idx):
                    self.table.setCurrentCell(idx, 0)
                    self._hidden_selected_row_number = None
                break

    def has_visible_rows(self) -> bool:
        """Return True when at least one data row is visible under the current filter."""
        return any(not self.table.isRowHidden(idx) for idx in range(len(self._rows)))

    def _on_status_filter_changed(self) -> None:
        self._status_filter = str(self.cmb_status_filter.currentData() or "all")
        self._apply_status_filter()
        if self._status_filter == "all":
            self._hidden_selected_row_number = None

    def _row_matches_filter(self, canonical_status: str) -> bool:
        mode = self._status_filter
        if mode == "all":
            return True
        if mode == "failed":
            return canonical_status == "Failed"
        if mode == "done":
            return canonical_status == "Done"
        if mode == "skipped":
            return canonical_status == "Skipped"
        if mode == "incomplete":
            return canonical_status not in ("Done", "Skipped")
        return True

    def _apply_status_filter(self) -> None:
        for idx, r_num in enumerate(self._row_numbers):
            canonical = normalize_status_code(self._row_statuses.get(r_num, "Pending"))
            self.table.setRowHidden(idx, not self._row_matches_filter(canonical))
        self._clear_hidden_selection()
        self._restore_hidden_selection_if_visible()

    def get_selected_visible_row_index(self) -> int | None:
        """Return currently selected visible table row index, or None if hidden/unavailable."""
        cur_row = self.table.currentRow()
        if 0 <= cur_row < len(self._rows) and not self.table.isRowHidden(cur_row):
            return cur_row
        if self._hidden_selected_row_number is not None:
            return None
        for idx in range(len(self._rows)):
            if not self.table.isRowHidden(idx):
                return idx
        return None

    def _update_status_summary(self) -> None:
        if not self._row_numbers:
            self.lbl_status_summary.setText("")
            return
        counts = {"Done": 0, "Failed": 0, "Pending": 0, "Skipped": 0}
        for r_num in self._row_numbers:
            st = normalize_status_code(self._row_statuses.get(r_num, "Pending"))
            if st in counts:
                counts[st] += 1
            else:
                counts["Pending"] += 1
        self.lbl_status_summary.setText(
            Strings.DATA_STATUS_SUMMARY.format(
                done=counts["Done"],
                failed=counts["Failed"],
                pending=counts["Pending"],
                skipped=counts["Skipped"],
            )
        )

    def get_failed_row_numbers(self) -> list[int]:
        """Return list of row numbers whose current canonical status is 'Failed'."""
        return [
            r_num
            for r_num, status in self._row_statuses.items()
            if normalize_status_code(status) == "Failed"
        ]

    def get_excluded_row_numbers(self) -> set[int]:
        """Return set of row numbers that are marked Skipped or Done and should not be executed."""
        return {
            r_num
            for r_num, status in self._row_statuses.items()
            if normalize_status_code(status) in ("Skipped", "Done")
        }

    def get_row_statuses(self) -> dict[int, str]:
        """Return shallow copy of all tracked row statuses."""
        return dict(self._row_statuses)

    def update_row_status(
        self,
        row_number: int,
        status: str,
        reason: str = "",
        timestamp: str = "",
    ) -> None:
        """Update live status for a row using canonical status code while showing localized text."""
        canonical = normalize_status_code(status)
        self._row_statuses[row_number] = canonical

        # Record completion timestamp and failure reason when row reaches terminal or execution state
        if canonical in ("Done", "Failed", "Interrupted", "Skipped") or reason or timestamp:
            dt = self._row_details.setdefault(row_number, {})
            dt["timestamp"] = timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if reason:
                dt["reason"] = reason
            elif canonical == "Done":
                dt["reason"] = ""

        display_text = format_status_display(canonical)
        for idx, r_num in enumerate(self._row_numbers):
            if r_num == row_number:
                item = self.table.item(idx, 1)
                if item:
                    item.setText(display_text)
                    item.setData(Qt.ItemDataRole.UserRole, canonical)
                    self._apply_status_style(item, canonical)
                self.table.setRowHidden(idx, not self._row_matches_filter(canonical))
                self._clear_hidden_selection()
                self._restore_hidden_selection_if_visible()
                break
        self._update_status_summary()

    def record_row_detail(
        self,
        row_number: int,
        reason: str = "",
        timestamp: str = "",
    ) -> None:
        """Record or update execution detail metadata (e.g. error message) for a row."""
        dt = self._row_details.setdefault(row_number, {})
        if timestamp:
            dt["timestamp"] = timestamp
        if reason:
            dt["reason"] = reason

    def get_row_details(self) -> dict[int, dict[str, str]]:
        """Return shallow copy of all tracked row detail metadata."""
        return {k: dict(v) for k, v in self._row_details.items()}

    def _apply_status_style(self, item: QTableWidgetItem, status: str) -> None:
        t = get_theme_tokens()
        canonical = normalize_status_code(status)
        if canonical == "Done":
            item.setForeground(QColor(t["status_ok"]))
        elif canonical == "Failed":
            item.setForeground(QColor(t["status_fail"]))
        elif canonical == "Running":
            item.setForeground(QColor(t["status_run"]))
        elif canonical == "Interrupted":
            item.setForeground(QColor(t["status_warn"]))
        else:
            item.setForeground(QColor(t["text_muted"]))

    def _on_header_clicked(self, logical_index: int) -> None:
        if logical_index >= 2:
            col_name = self._headers[logical_index - 2]
            self.insert_variable_requested.emit(f"{{{col_name}}}")

    @property
    def data_load_epoch(self) -> int:
        """Monotonic counter incremented each time a data file is freshly loaded."""
        return self._data_load_epoch

    def restore_done_rows(
        self,
        row_numbers: Collection[int],
        *,
        timestamp: str = "",
        row_timestamps: Mapping[int, str] | None = None,
    ) -> int:
        """Mark previously completed row numbers as Done in bulk and refresh filter/summary."""
        target_set = set(row_numbers)
        if not target_set:
            return 0
        display_text = format_status_display("Done")
        restored = 0
        for idx, r_num in enumerate(self._row_numbers):
            if r_num not in target_set:
                continue
            self._row_statuses[r_num] = "Done"
            row_ts = (
                row_timestamps.get(r_num, "")
                if row_timestamps is not None
                else timestamp
            )
            if row_ts:
                dt = self._row_details.setdefault(r_num, {})
                dt["timestamp"] = row_ts
                dt["reason"] = ""
            item = self.table.item(idx, 1)
            if item:
                item.setText(display_text)
                item.setData(Qt.ItemDataRole.UserRole, "Done")
                self._apply_status_style(item, "Done")
            restored += 1
        if restored:
            self._apply_status_filter()
            self._update_status_summary()
        return restored

    def restore_row_states(
        self,
        row_statuses: Mapping[int, str],
        row_details: Mapping[int, Mapping[str, str]] | None = None,
    ) -> None:
        """Replace in-memory and visual table row statuses/details for the current data file."""
        self._row_statuses.clear()
        self._row_details.clear()
        self._hidden_selected_row_number = None
        for idx, r_num in enumerate(self._row_numbers):
            raw_status = row_statuses.get(r_num)
            item = self.table.item(idx, 1)
            if raw_status:
                canonical = normalize_status_code(raw_status)
                self._row_statuses[r_num] = canonical
                if item:
                    item.setText(format_status_display(canonical))
                    item.setData(Qt.ItemDataRole.UserRole, canonical)
                    self._apply_status_style(item, canonical)
            else:
                if item:
                    item.setText("")
                    item.setData(Qt.ItemDataRole.UserRole, "Pending")
                    self._apply_status_style(item, "Pending")
            if row_details and r_num in row_details:
                self._row_details[r_num] = dict(row_details[r_num])
        self._apply_status_filter()
        self._update_status_summary()

    def reset_row_statuses(
        self,
        *,
        row_numbers: Collection[int] | None = None,
        only_done: bool = False,
    ) -> None:
        """Reset statuses back to Pending, optionally scoped to specific rows and/or Done only."""
        if row_numbers is None and not only_done:
            self.reset_all_statuses()
            return
        target_set = set(row_numbers) if row_numbers is not None else None
        for idx, r_num in enumerate(self._row_numbers):
            if target_set is not None and r_num not in target_set:
                continue
            if only_done and normalize_status_code(self._row_statuses.get(r_num, "Pending")) != "Done":
                continue
            self._row_statuses.pop(r_num, None)
            self._row_details.pop(r_num, None)
            item = self.table.item(idx, 1)
            if item:
                item.setText("")
                item.setData(Qt.ItemDataRole.UserRole, "Pending")
                self._apply_status_style(item, "Pending")
        self._apply_status_filter()
        self._update_status_summary()

    def reset_all_statuses(self) -> None:
        """Reset all row statuses back to blank / Pending."""
        self._row_statuses.clear()
        self._row_details.clear()
        self._hidden_selected_row_number = None
        for idx in range(len(self._row_numbers)):
            item = self.table.item(idx, 1)
            if item:
                item.setText("")
                item.setData(Qt.ItemDataRole.UserRole, "Pending")
        self._apply_status_filter()
        self._update_status_summary()

    def export_results(self, output_filepath: str | None = None) -> str:
        """Export current execution results to a new Excel file. Returns saved path."""
        if not self._rows:
            return ""
        return export_execution_results_xlsx(
            headers=self._headers,
            rows=self._rows,
            row_numbers=self._row_numbers,
            row_statuses=self._row_statuses,
            source_filepath=self._current_filepath,
            output_filepath=output_filepath,
            row_details=self._row_details,
        )

    def _on_export_clicked(self) -> None:
        if not self._rows:
            QMessageBox.information(self, Strings.EXPORT_RESULTS, Strings.EXPORT_NO_DATA)
            return

        source_stem = os.path.splitext(os.path.basename(self._current_filepath or "data"))[0]
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_filename = f"{source_stem}_결과_{now_str}.xlsx"
        base_dir = os.path.dirname(self._current_filepath) if self._current_filepath else ""
        default_path = os.path.join(base_dir, default_filename) if base_dir else default_filename

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            Strings.EXPORT_RESULTS,
            default_path,
            "Excel Files (*.xlsx);;All Files (*)",
        )
        if not file_path:
            return

        try:
            saved_path = self.export_results(output_filepath=file_path)
            QMessageBox.information(
                self,
                Strings.EXPORT_SUCCESS_TITLE,
                Strings.EXPORT_SUCCESS_MSG.format(path=saved_path),
            )
        except Exception as e:
            QMessageBox.warning(
                self,
                Strings.EXPORT_ERROR_TITLE,
                Strings.EXPORT_ERROR_MSG.format(error=e),
            )

    def _show_context_menu(self, pos: QPoint) -> None:
        item = self.table.itemAt(pos)
        if not item:
            return
        table_row = item.row()
        row_num = self._row_numbers[table_row]

        menu = QMenu(self)
        act_retry = menu.addAction(Strings.RETRY_ROW)
        act_skip = menu.addAction(Strings.SKIP_ROW)
        act_done = menu.addAction(Strings.MARK_DONE)
        menu.addSeparator()
        act_run_only = menu.addAction(Strings.RUN_ONLY_THIS_ROW)
        menu.addSeparator()
        act_reset_all = menu.addAction(Strings.RESET_ALL_STATUSES)
        menu.addSeparator()
        act_export = menu.addAction(f"📊 {Strings.EXPORT_RESULTS}")

        action = menu.exec(self.table.mapToGlobal(pos))
        if action == act_retry:
            self.update_row_status(row_num, "Pending")
            self.row_status_override.emit(row_num, "Pending")
        elif action == act_skip:
            self.update_row_status(row_num, "Skipped")
            self.row_status_override.emit(row_num, "Skipped")
        elif action == act_done:
            self.update_row_status(row_num, "Done")
            self.row_status_override.emit(row_num, "Done")
        elif action == act_run_only:
            self.run_only_row_requested.emit(row_num)
        elif action == act_export:
            self._on_export_clicked()
        elif action == act_reset_all:
            reply = QMessageBox.question(
                self,
                Strings.RESET_ALL_STATUSES_CONFIRM_TITLE,
                Strings.RESET_ALL_STATUSES_CONFIRM_MSG,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.reset_all_statuses()
                self.row_status_override.emit(-1, "ResetAll")
