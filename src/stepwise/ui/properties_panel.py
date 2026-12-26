"""Action properties panel implementing Section 12.3 specifications.

Provides dynamic, type-specific property editors with:
- Pick (F8), Capture (F9), and Pick UI Element (Ctrl+F8) triggers
- UI Selector & Simulate Click configuration and live validation
- Universal Guard / Verify controls
- Variable autocomplete hint on '{'
- Real-time model synchronization & Dark/Light theme support
"""

from __future__ import annotations

import re
from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QCompleter,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from stepwise.core.action_registry import ACTION_REGISTRY
from stepwise.core.models import ActionItem, ImageCondition
from stepwise.core.variables import substitute_variables
from stepwise.services.input_win import parse_key_combination
from stepwise.ui.property_builders import (
    CHIPS_PER_ROW,
    KEY_PRESETS,
    PROPERTY_EDITOR_REGISTRY,
)
from stepwise.ui.strings import Strings, action_type_label, get_current_language
from stepwise.ui.theme import get_theme_tokens

WAIT_PRESETS: tuple[float, ...] = (0.5, 1.0, 2.0, 3.0)
__all__ = ["CHIPS_PER_ROW", "KEY_PRESETS", "PropertiesPanel", "WAIT_PRESETS", "is_valid_key_combination"]


def is_valid_key_combination(keys: str) -> bool:
    """True when every token of a key combination is a known key name."""
    try:
        return bool(parse_key_combination(keys))
    except ValueError:
        return False


class PropertiesPanel(QWidget):
    property_changed = Signal()
    request_pick = Signal()
    request_pick_element = Signal()
    request_validate_selector = Signal(object)
    request_capture = Signal()
    request_capture_guard = Signal()
    request_capture_verify = Signal()
    request_test_step = Signal(object)
    request_test_match = Signal(object)
    request_show_crosshair = Signal(int, int)
    request_locate_target = Signal(object)
    request_open_data_file = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current_action: ActionItem | None = None
        self._available_headers: list[str] = []
        self._sample_row: dict[str, str] = {}
        self.txt_text: QLineEdit | None = None
        self.lbl_row_preview: QLabel | None = None
        self.lbl_hangeul_hint: QLabel | None = None
        self.chips_widget: QWidget | None = None
        self.chip_buttons: list[QPushButton] = []
        self.btn_locate: QPushButton | None = None
        # Optional hook run before a modal opens (e.g. to cancel pending input).
        self.before_prompt: Callable[[], None] | None = None

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(8, 8, 8, 8)
        main_layout.setSpacing(8)

        # Header Title
        self.title_lbl = QLabel(Strings.PROPERTIES_TITLE)
        main_layout.addWidget(self.title_lbl)

        # Scroll Area for dynamic properties
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)

        self.container = QWidget()
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(0, 0, 0, 0)
        self.container_layout.setSpacing(10)
        self.scroll.setWidget(self.container)
        main_layout.addWidget(self.scroll)

        self._apply_theme_styles()
        self._build_empty_state()

    def _apply_theme_styles(self) -> None:
        t = get_theme_tokens()
        self.title_lbl.setStyleSheet(
            f"font-size: 14px; font-weight: bold; color: {t['text_heading']};"
        )

    def retranslate_ui(self) -> None:
        """Rebuild properties panel with active language and theme tokens."""
        self.title_lbl.setText(Strings.PROPERTIES_TITLE)
        self._apply_theme_styles()
        self.set_action(self._current_action)

    def _build_empty_state(self) -> None:
        t = get_theme_tokens()
        self._clear_container()
        guide_widget = QWidget()
        guide_layout = QVBoxLayout(guide_widget)
        guide_layout.setContentsMargins(12, 12, 12, 12)
        guide_layout.setSpacing(10)

        lbl = QLabel(Strings.PROPERTIES_GUIDE)
        lbl.setStyleSheet(
            f"background-color: {t['guide_bg']}; color: {t['guide_fg']}; padding: 18px; "
            f"border: 1px solid {t['border']}; border-radius: 8px; line-height: 150%; font-size: 13px;"
        )
        lbl.setTextFormat(Qt.RichText)
        lbl.setWordWrap(True)
        guide_layout.addWidget(lbl)
        guide_layout.addStretch()

        self.container_layout.addWidget(guide_widget)
        self.container_layout.addStretch()

    def _clear_container(self) -> None:
        old_container = self.scroll.takeWidget()
        if old_container:
            old_container.hide()
            for widget in old_container.findChildren(QWidget):
                widget.blockSignals(True)
            for name, value in list(vars(self).items()):
                if isinstance(value, QWidget) and old_container.isAncestorOf(value):
                    setattr(self, name, None)
            old_container.deleteLater()
        self.txt_text = None
        self.container = QWidget()
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(0, 0, 0, 0)
        self.container_layout.setSpacing(10)
        self.scroll.setWidget(self.container)

    def set_action(self, action: ActionItem | None) -> None:
        """Bind an ActionItem to the editor."""
        self._current_action = action
        if not action:
            self._build_empty_state()
            return
        self._clear_container()

        # 1. Common Settings
        common_box = QGroupBox(Strings.GENERAL_OPTIONS)
        common_layout = QFormLayout(common_box)

        self.chk_enabled = QCheckBox(Strings.ACTION_ENABLED)
        self.chk_enabled.setChecked(action.enabled)
        self.chk_enabled.toggled.connect(self._on_enabled_toggled)
        common_layout.addRow(self.chk_enabled)

        self.txt_note = QLineEdit(action.note)
        self.txt_note.setPlaceholderText(Strings.NOTE_PLACEHOLDER)
        self.txt_note.textChanged.connect(self._on_note_changed)
        common_layout.addRow(Strings.NOTE_LABEL, self.txt_note)

        self.spin_wait_before = QDoubleSpinBox()
        self.spin_wait_before.setRange(0.0, 60.0)
        self.spin_wait_before.setSingleStep(0.1)
        self.spin_wait_before.setValue(
            action.wait_before if action.wait_before is not None else 0.2
        )
        self.spin_wait_before.valueChanged.connect(self._on_wait_before_changed)
        common_layout.addRow(Strings.WAIT_BEFORE, self.spin_wait_before)
        self.wait_before_chips = self._create_wait_chips(self.spin_wait_before)
        common_layout.addRow(self.wait_before_chips)

        self.container_layout.addWidget(common_box)

        # 2. Type-Specific Settings
        type_name = (
            action_type_label(action.type)
            if get_current_language() == "ko"
            else action.type.capitalize()
        )
        act_box = QGroupBox(Strings.PARAMETERS_TITLE.format(type=type_name))
        act_layout = QFormLayout(act_box)

        builder = PROPERTY_EDITOR_REGISTRY.get(action.type)
        if builder is not None:
            builder(self, act_layout, action)

        self.container_layout.addWidget(act_box)

        # 3. Guard & Verify Visual Safety Checks (for non-image, non-group actions)
        spec = ACTION_REGISTRY.get(action.type)
        if spec is not None and spec.allows_guard_verify:
            # Advanced: folded unless this step already uses Guard/Verify. Folding only
            # hides the editors; action.guard / action.verify are left untouched.
            expanded = action.guard is not None or action.verify is not None
            self.btn_safety_toggle = QPushButton()
            self.btn_safety_toggle.setCheckable(True)
            self.btn_safety_toggle.setChecked(expanded)
            self.btn_safety_toggle.setStyleSheet("text-align: left; padding: 4px 8px;")
            self.btn_safety_toggle.setToolTip(Strings.ADVANCED_SAFETY_TOGGLE_TIP)
            self.container_layout.addWidget(self.btn_safety_toggle)

            safety_box = QGroupBox(Strings.SAFETY_BOX_TITLE)
            self.safety_box = safety_box
            safety_layout = QFormLayout(safety_box)

            h_guard = QHBoxLayout()
            self.txt_guard_image = QLineEdit(action.guard.image if action.guard else "")
            self.txt_guard_image.setPlaceholderText(Strings.GUARD_PLACEHOLDER)

            def _on_guard_text(val: str) -> None:
                v = val.strip()
                if not v:
                    action.guard = None
                elif action.guard is not None:
                    action.guard.image = v
                else:
                    action.guard = ImageCondition(image=v)
                self.property_changed.emit()

            self.txt_guard_image.textChanged.connect(_on_guard_text)
            btn_cap_guard = QPushButton(Strings.CAPTURE_SHORT_BTN)
            btn_cap_guard.setToolTip(Strings.Tooltips.GUARD_CHECK)
            btn_cap_guard.clicked.connect(self.request_capture_guard.emit)
            h_guard.addWidget(self.txt_guard_image)
            h_guard.addWidget(btn_cap_guard)
            safety_layout.addRow(Strings.GUARD_SECTION, h_guard)

            h_verify = QHBoxLayout()
            self.txt_verify_image = QLineEdit(action.verify.image if action.verify else "")
            self.txt_verify_image.setPlaceholderText(Strings.VERIFY_PLACEHOLDER)

            def _on_verify_text(val: str) -> None:
                v = val.strip()
                if not v:
                    action.verify = None
                elif action.verify is not None:
                    action.verify.image = v
                else:
                    action.verify = ImageCondition(image=v)
                self.property_changed.emit()

            self.txt_verify_image.textChanged.connect(_on_verify_text)
            btn_cap_verify = QPushButton(Strings.CAPTURE_SHORT_BTN)
            btn_cap_verify.setToolTip(Strings.Tooltips.VERIFY_CHECK)
            btn_cap_verify.clicked.connect(self.request_capture_verify.emit)
            h_verify.addWidget(self.txt_verify_image)
            h_verify.addWidget(btn_cap_verify)
            safety_layout.addRow(Strings.VERIFY_SECTION, h_verify)

            self.container_layout.addWidget(safety_box)

            def _set_safety_expanded(checked: bool) -> None:
                arrow = "▾" if checked else "▸"
                self.btn_safety_toggle.setText(f"{arrow} {Strings.ADVANCED_SAFETY_TOGGLE}")
                safety_box.setVisible(checked)

            self.btn_safety_toggle.toggled.connect(_set_safety_expanded)
            _set_safety_expanded(expanded)

        # 4. Action Buttons (Test this step)
        btn_layout = QHBoxLayout()
        btn_test = QPushButton(Strings.TEST_THIS_STEP)
        btn_test.setToolTip(Strings.Tooltips.TEST_THIS_STEP)
        btn_test.clicked.connect(lambda: self.request_test_step.emit(action))
        btn_layout.addWidget(btn_test)
        self.container_layout.addLayout(btn_layout)

        self.container_layout.addStretch()

    def _make_chip(self, text: str) -> QPushButton:
        t = get_theme_tokens()
        chip = QPushButton(text)
        chip.setCursor(Qt.CursorShape.PointingHandCursor)
        chip.setMinimumWidth(0)
        chip.setStyleSheet(
            f"QPushButton {{ background-color: {t['chip_bg']}; color: {t['chip_fg']}; "
            f"border: 1px solid {t['chip_border']}; border-radius: 10px; padding: 1px 3px; font-size: 11px; }} "
            f"QPushButton:hover {{ background-color: {t['bg_hover']}; }}"
        )
        return chip

    def _create_wait_chips(self, spin: QDoubleSpinBox) -> QWidget:
        """One-click [0.5s] [1s] [2s] [3s] presets that set the given spin box."""
        widget = QWidget()
        grid = QGridLayout(widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        for idx, seconds in enumerate(WAIT_PRESETS):
            label = Strings.WAIT_CHIP.format(seconds=f"{seconds:g}")
            chip = self._make_chip(f"[{label}]")
            chip.clicked.connect(lambda _checked=False, v=seconds: spin.setValue(v))
            grid.addWidget(chip, 0, idx)
        return widget

    def _update_key_warning(self, keys: str) -> None:
        label = getattr(self, "lbl_key_warning", None)
        if label is not None:
            label.setVisible(bool(keys.strip()) and not is_valid_key_combination(keys))

    def _on_enabled_toggled(self, checked: bool) -> None:
        if self._current_action:
            self._current_action.enabled = checked
            self.property_changed.emit()

    def _on_note_changed(self, text: str) -> None:
        if self._current_action:
            self._current_action.note = text.strip()
            self.property_changed.emit()

    def _on_wait_before_changed(self, val: float) -> None:
        if self._current_action:
            self._current_action.wait_before = val
            self.property_changed.emit()

    def _create_column_chips_widget(self, action: ActionItem) -> QWidget:
        """Create container of clickable pill chips for inserting column variables."""
        widget = QWidget()
        layout = QGridLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self._populate_column_chips(widget, action)
        return widget

    def _populate_column_chips(self, container: QWidget, action: ActionItem) -> None:
        """Populate column pill chips in a multi-row grid so panel width does not expand."""
        layout = container.layout()
        if not isinstance(layout, QGridLayout):
            return

        # Clear existing items
        while layout.count() > 0:
            child = layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        self.chip_buttons = []
        t = get_theme_tokens()

        if self._available_headers:
            # Multi-row grid layout: up to 3 columns per row to strictly fit 320px panel
            cols_per_row = 3
            for idx, h in enumerate(self._available_headers[:9]):
                btn = QPushButton(f"+ {{{h}}}")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {t['chip_bg']}; color: {t['chip_fg']}; "
                    f"border: 1px solid {t['chip_border']}; border-radius: 10px; padding: 2px 6px; font-size: 11px; }} "
                    f"QPushButton:hover {{ background-color: {t['bg_hover']}; }}"
                )
                btn.clicked.connect(lambda _checked=False, col=h: self._insert_column_token(col))
                self.chip_buttons.append(btn)
                r = idx // cols_per_row
                c = idx % cols_per_row
                layout.addWidget(btn, r, c)
        else:
            nudge_btn = QPushButton(Strings.DATA_NO_FILE_NUDGE)
            nudge_btn.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {t['accent']}; "
                f"border: none; text-align: left; font-size: 11px; text-decoration: underline; }}"
            )
            nudge_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            nudge_btn.clicked.connect(self.request_open_data_file.emit)
            layout.addWidget(nudge_btn, 0, 0, 1, 3)

    def _insert_column_token(self, column_name: str) -> None:
        """Insert {column_name} at current cursor position in txt_text."""
        editor = getattr(self, "txt_text", None)
        if editor is not None:
            editor.insert(f"{{{column_name}}}")
            # The textChanged handler may rebuild the editor; only focus a live one.
            if self.txt_text is editor:
                editor.setFocus()

    def _update_text_preview(self, action: ActionItem) -> None:
        """Update live sample preview and Korean IME recommendations."""
        if not hasattr(self, "lbl_row_preview") or self.lbl_row_preview is None:
            return

        raw_text = self.txt_text.text() if self.txt_text is not None else action.text
        if not raw_text:
            self.lbl_row_preview.setText(Strings.PREVIEW_EMPTY_TEXT)
            if self.lbl_hangeul_hint is not None:
                self.lbl_hangeul_hint.hide()
            return

        # Resolve variables against sample row
        try:
            resolved = substitute_variables(raw_text, self._sample_row, strict=False)
        except Exception:
            resolved = raw_text

        if self._sample_row:
            self.lbl_row_preview.setText(f"{resolved}")
        else:
            self.lbl_row_preview.setText(Strings.PREVIEW_NO_DATA_TEXT.format(text=raw_text))

        # Korean IME nudge check
        has_korean = bool(re.search(r"[\uac00-\ud7a3]", raw_text + resolved))
        if self.lbl_hangeul_hint is not None:
            self.lbl_hangeul_hint.setVisible(has_korean and action.mode == "keystrokes")

    def set_sample_row(self, sample_row: dict[str, str]) -> None:
        """Set sample row data for design-time variable preview and resolution."""
        self._sample_row = sample_row

    def update_variable_completions(
        self, headers: list[str], sample_row: dict[str, str] | None = None
    ) -> None:
        """Update available variable completions, column pill chips, and sample preview."""
        self._available_headers = headers
        if sample_row is not None:
            self._sample_row = sample_row

        # Dynamically rebuild chip pills if editor is currently open on a type_text action
        if self.chips_widget and self._current_action and self._current_action.type == "type_text":
            self._populate_column_chips(self.chips_widget, self._current_action)

        if hasattr(self, "txt_text") and self.txt_text is not None:
            system_vars = ["{TODAY}", "{NOW}", "{ROW_NUM}"]
            all_vars = [f"{{{h}}}" for h in headers] + system_vars
            completer = QCompleter(all_vars, self.txt_text)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            self.txt_text.setCompleter(completer)

            if self._current_action and self._current_action.type == "type_text":
                self._update_text_preview(self._current_action)
