"""Type-specific property editor builders extracted from PropertiesPanel.

Keeps PropertiesPanel modular and concise while binding all editor widgets
directly onto the panel instance for full compatibility with existing signals
and widget tests.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QWidget,
)

from stepwise.core.models import ActionItem
from stepwise.core.variables import substitute_variables
from stepwise.ui.strings import Strings
from stepwise.ui.theme import get_theme_tokens
from stepwise.ui.window_presets import get_window_presets, match_window_preset_index

if TYPE_CHECKING:
    from stepwise.ui.properties_panel import PropertiesPanel

KEY_PRESETS: tuple[tuple[str, str], ...] = (
    ("Enter", "enter"),
    ("Tab", "tab"),
    ("Esc", "esc"),
    ("Ctrl+S", "ctrl+s"),
    ("Ctrl+V", "ctrl+v"),
    ("Ctrl+A", "ctrl+a"),
)
CHIPS_PER_ROW = 3  # keeps the 320px minimum panel width


def build_click_editor(
    panel: PropertiesPanel,
    act_layout: QFormLayout,
    action: ActionItem,
) -> None:
    """Build editor for click action (coordinate + UI selector)."""
    panel.cmb_target_mode = QComboBox()
    panel.cmb_target_mode.addItem(Strings.TARGET_MODE_COORDS, "coordinates")
    panel.cmb_target_mode.addItem(Strings.TARGET_MODE_SELECTOR, "selector")
    panel.cmb_target_mode.setCurrentIndex(1 if action.target_mode == "selector" else 0)
    act_layout.addRow(Strings.TARGET_MODE_LABEL, panel.cmb_target_mode)

    panel.cmb_click_method = QComboBox()
    panel.cmb_click_method.addItem(Strings.CLICK_METHOD_HARDWARE, "hardware")
    panel.cmb_click_method.addItem(Strings.CLICK_METHOD_SIMULATE, "simulate")
    panel.cmb_click_method.setCurrentIndex(1 if action.click_method == "simulate" else 0)
    act_layout.addRow(Strings.CLICK_METHOD_LABEL, panel.cmb_click_method)

    panel.selector_box = QGroupBox(Strings.SELECTOR_GROUP_TITLE)
    sel_layout = QFormLayout(panel.selector_box)

    h_sel_btns = QHBoxLayout()
    btn_pick_elem = QPushButton(Strings.PICK_UI_ELEMENT)
    btn_pick_elem.setToolTip(Strings.Tooltips.PICK_UI_ELEMENT)
    btn_pick_elem.clicked.connect(panel.request_pick_element.emit)

    btn_val_sel = QPushButton(Strings.VALIDATE_SELECTOR)
    btn_val_sel.clicked.connect(lambda: panel.request_validate_selector.emit(action))
    h_sel_btns.addWidget(btn_pick_elem)
    h_sel_btns.addWidget(btn_val_sel)
    sel_layout.addRow(h_sel_btns)

    sel_dict = action.selector or {}
    panel.txt_sel_win = QLineEdit(str(sel_dict.get("window_title") or ""))
    panel.txt_sel_win.setPlaceholderText(Strings.SELECTOR_WIN_PLACEHOLDER)
    panel.txt_sel_type = QLineEdit(str(sel_dict.get("control_type") or ""))
    panel.txt_sel_type.setPlaceholderText(Strings.SELECTOR_TYPE_PLACEHOLDER)
    panel.txt_sel_aid = QLineEdit(str(sel_dict.get("automation_id") or ""))
    panel.txt_sel_aid.setPlaceholderText(Strings.SELECTOR_AID_PLACEHOLDER)
    panel.txt_sel_name = QLineEdit(str(sel_dict.get("name") or ""))
    panel.txt_sel_name.setPlaceholderText(Strings.SELECTOR_NAME_PLACEHOLDER)
    panel.txt_sel_cls = QLineEdit(str(sel_dict.get("class_name") or ""))
    panel.txt_sel_cls.setPlaceholderText(Strings.SELECTOR_CLS_PLACEHOLDER)

    def _sync_selector() -> None:
        if action.selector is None:
            action.selector = {}
        action.selector["window_title"] = panel.txt_sel_win.text().strip()
        action.selector["control_type"] = panel.txt_sel_type.text().strip()
        action.selector["automation_id"] = panel.txt_sel_aid.text().strip()
        action.selector["name"] = panel.txt_sel_name.text().strip()
        action.selector["class_name"] = panel.txt_sel_cls.text().strip()
        if any(
            action.selector.get(k) for k in ("window_title", "name", "automation_id", "class_name")
        ):
            action.target_mode = "selector"
            if panel.cmb_target_mode.currentIndex() != 1:
                panel.cmb_target_mode.blockSignals(True)
                panel.cmb_target_mode.setCurrentIndex(1)
                panel.cmb_target_mode.blockSignals(False)
        panel.property_changed.emit()

    panel.txt_sel_win.textChanged.connect(lambda _: _sync_selector())
    panel.txt_sel_type.textChanged.connect(lambda _: _sync_selector())
    panel.txt_sel_aid.textChanged.connect(lambda _: _sync_selector())
    panel.txt_sel_name.textChanged.connect(lambda _: _sync_selector())
    panel.txt_sel_cls.textChanged.connect(lambda _: _sync_selector())

    sel_layout.addRow(Strings.SELECTOR_WINDOW_TITLE, panel.txt_sel_win)
    sel_layout.addRow(Strings.SELECTOR_CONTROL_TYPE, panel.txt_sel_type)
    sel_layout.addRow(Strings.SELECTOR_AUTOMATION_ID, panel.txt_sel_aid)
    sel_layout.addRow(Strings.SELECTOR_NAME, panel.txt_sel_name)
    sel_layout.addRow(Strings.SELECTOR_CLASS_NAME, panel.txt_sel_cls)

    panel.selector_box.setVisible(action.target_mode == "selector")

    def _on_tmode_changed(_idx: int) -> None:
        mode_val = panel.cmb_target_mode.currentData()
        action.target_mode = mode_val
        if panel.selector_box:
            panel.selector_box.setVisible(mode_val == "selector")
        panel.property_changed.emit()

    def _on_cmethod_changed(_idx: int) -> None:
        action.click_method = panel.cmb_click_method.currentData()
        panel.property_changed.emit()

    panel.cmb_target_mode.currentIndexChanged.connect(_on_tmode_changed)
    panel.cmb_click_method.currentIndexChanged.connect(_on_cmethod_changed)

    h_coords = QHBoxLayout()
    panel.spin_x = QSpinBox()
    panel.spin_x.setRange(-99999, 99999)
    panel.spin_x.setValue(action.x)
    panel.spin_x.valueChanged.connect(
        lambda v: setattr(action, "x", v) or panel.property_changed.emit()
    )

    panel.spin_y = QSpinBox()
    panel.spin_y.setRange(-99999, 99999)
    panel.spin_y.setValue(action.y)
    panel.spin_y.valueChanged.connect(
        lambda v: setattr(action, "y", v) or panel.property_changed.emit()
    )

    btn_pick = QPushButton(Strings.PICK_COORDS)
    btn_pick.setToolTip(Strings.Tooltips.PICK_COORDS)
    btn_pick.clicked.connect(panel.request_pick.emit)

    h_coords.addWidget(QLabel("X:"))
    h_coords.addWidget(panel.spin_x)
    h_coords.addWidget(QLabel("Y:"))
    h_coords.addWidget(panel.spin_y)
    h_coords.addWidget(btn_pick)
    act_layout.addRow(Strings.COORDINATES_LABEL, h_coords)

    h_helpers = QHBoxLayout()
    btn_show = QPushButton("📍 " + Strings.SHOW_ON_SCREEN)
    btn_show.setToolTip(Strings.Tooltips.SHOW_ON_SCREEN)
    btn_show.clicked.connect(lambda: panel.request_show_crosshair.emit(action.x, action.y))

    btn_locate = QPushButton(Strings.BTN_LOCATE_TARGET)
    btn_locate.setToolTip(Strings.LOCATE_TOOLTIP)
    btn_locate.clicked.connect(lambda: panel.request_locate_target.emit(action))
    panel.btn_locate = btn_locate

    h_helpers.addWidget(btn_show)
    h_helpers.addWidget(btn_locate)
    act_layout.addRow(Strings.ACTION_TOOLS_LABEL, h_helpers)

    panel.cmb_button = QComboBox()
    panel.cmb_button.addItems(["left", "right", "middle"])
    panel.cmb_button.setCurrentText(action.button)
    panel.cmb_button.currentTextChanged.connect(
        lambda v: setattr(action, "button", v) or panel.property_changed.emit()
    )
    act_layout.addRow(Strings.BUTTON, panel.cmb_button)

    panel.spin_clicks = QSpinBox()
    panel.spin_clicks.setRange(1, 2)
    panel.spin_clicks.setValue(action.clicks)
    panel.spin_clicks.valueChanged.connect(
        lambda v: setattr(action, "clicks", v) or panel.property_changed.emit()
    )
    act_layout.addRow(Strings.CLICKS, panel.spin_clicks)

    act_layout.addRow(panel.selector_box)


def build_type_text_editor(
    panel: PropertiesPanel,
    act_layout: QFormLayout,
    action: ActionItem,
) -> None:
    """Build editor for type_text action."""
    panel.txt_text = QLineEdit(action.text)
    panel.txt_text.setPlaceholderText(Strings.TEXT_PLACEHOLDER)

    system_vars = ["{TODAY}", "{NOW}", "{ROW_NUM}"]
    all_vars = [f"{{{h}}}" for h in panel._available_headers] + system_vars
    completer = QCompleter(all_vars, panel.txt_text)
    completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    completer.setFilterMode(Qt.MatchFlag.MatchContains)
    panel.txt_text.setCompleter(completer)

    act_layout.addRow(Strings.TEXT_TO_TYPE, panel.txt_text)

    panel.chips_widget = panel._create_column_chips_widget(action)
    act_layout.addRow(Strings.DATA_CHIP_LABEL, panel.chips_widget)

    t = get_theme_tokens()
    panel.lbl_row_preview = QLabel()
    panel.lbl_row_preview.setWordWrap(True)
    panel.lbl_row_preview.setStyleSheet(
        f"QLabel {{ background-color: {t['bg_alt']}; color: {t['text']}; "
        f"border: 1px solid {t['border']}; border-radius: 4px; padding: 4px 8px; font-size: 11px; }}"
    )
    act_layout.addRow(Strings.ROW_PREVIEW_PREFIX, panel.lbl_row_preview)

    panel.lbl_hangeul_hint = QLabel(Strings.KOREAN_IME_NUDGE)
    panel.lbl_hangeul_hint.setWordWrap(True)
    panel.lbl_hangeul_hint.setStyleSheet(
        f"font-size: 11px; color: {t['accent']}; font-weight: 500;"
    )
    act_layout.addRow("", panel.lbl_hangeul_hint)

    def _on_txt_changed(v: str) -> None:
        action.text = v
        panel._update_text_preview(action)
        panel.property_changed.emit()

    panel.txt_text.textChanged.connect(_on_txt_changed)

    panel.cmb_mode = QComboBox()
    panel.cmb_mode.addItem(Strings.MODE_PASTE, "paste")
    panel.cmb_mode.addItem(Strings.MODE_KEYSTROKES, "keystrokes")
    panel.cmb_mode.setCurrentIndex(0 if action.mode == "paste" else 1)

    def _on_mode_changed(_idx: int) -> None:
        action.mode = str(panel.cmb_mode.currentData() or "paste")
        panel._update_text_preview(action)
        panel.property_changed.emit()

    panel.cmb_mode.currentIndexChanged.connect(_on_mode_changed)
    act_layout.addRow(Strings.TYPE_MODE, panel.cmb_mode)

    panel.chk_select_all = QCheckBox(Strings.SELECT_ALL_FIRST)
    panel.chk_select_all.setChecked(action.select_all_first)
    panel.chk_select_all.toggled.connect(
        lambda v: setattr(action, "select_all_first", v) or panel.property_changed.emit()
    )
    act_layout.addRow(panel.chk_select_all)

    panel._update_text_preview(action)


def build_key_editor(
    panel: PropertiesPanel,
    act_layout: QFormLayout,
    action: ActionItem,
) -> None:
    """Build editor for key combination action."""
    panel.txt_keys = QLineEdit(action.keys)
    panel.txt_keys.setPlaceholderText(Strings.KEYS_PLACEHOLDER)
    act_layout.addRow(Strings.KEYS_TO_PRESS, panel.txt_keys)

    t = get_theme_tokens()
    panel.lbl_key_warning = QLabel(Strings.KEY_UNKNOWN_WARNING)
    panel.lbl_key_warning.setWordWrap(True)
    panel.lbl_key_warning.setStyleSheet(
        f"font-size: 11px; color: {t['status_fail']}; font-weight: 500;"
    )
    act_layout.addRow("", panel.lbl_key_warning)

    panel.key_chips = QWidget()
    key_grid = QGridLayout(panel.key_chips)
    key_grid.setContentsMargins(0, 0, 0, 0)
    key_grid.setSpacing(4)
    for idx, (label, value) in enumerate(KEY_PRESETS):
        chip = panel._make_chip(f"[{label}]")
        chip.clicked.connect(lambda _checked=False, v=value: panel.txt_keys.setText(v))
        key_grid.addWidget(chip, idx // CHIPS_PER_ROW, idx % CHIPS_PER_ROW)
    act_layout.addRow(panel.key_chips)

    def _on_keys_changed(v: str) -> None:
        action.keys = v
        panel._update_key_warning(v)
        panel.property_changed.emit()

    panel.txt_keys.textChanged.connect(_on_keys_changed)
    panel._update_key_warning(action.keys)

    panel.spin_repeat = QSpinBox()
    panel.spin_repeat.setRange(1, 100)
    panel.spin_repeat.setValue(action.repeat)
    panel.spin_repeat.valueChanged.connect(
        lambda v: setattr(action, "repeat", v) or panel.property_changed.emit()
    )
    act_layout.addRow(Strings.REPEAT_COUNT, panel.spin_repeat)


def build_wait_editor(
    panel: PropertiesPanel,
    act_layout: QFormLayout,
    action: ActionItem,
) -> None:
    """Build editor for explicit timed wait action."""
    panel.spin_wait = QDoubleSpinBox()
    panel.spin_wait.setRange(0.01, 3600.0)
    panel.spin_wait.setValue(action.seconds)
    panel.spin_wait.valueChanged.connect(
        lambda v: setattr(action, "seconds", v) or panel.property_changed.emit()
    )
    act_layout.addRow(Strings.WAIT_SECONDS, panel.spin_wait)
    panel.wait_chips = panel._create_wait_chips(panel.spin_wait)
    act_layout.addRow(panel.wait_chips)


def build_group_editor(
    panel: PropertiesPanel,
    act_layout: QFormLayout,
    action: ActionItem,
) -> None:
    """Build editor for step group container."""
    panel.txt_group_name = QLineEdit(action.name)
    panel.txt_group_name.textChanged.connect(
        lambda v: setattr(action, "name", v) or panel.property_changed.emit()
    )
    act_layout.addRow(Strings.GROUP_NAME, panel.txt_group_name)


def build_image_action_editor(
    panel: PropertiesPanel,
    act_layout: QFormLayout,
    action: ActionItem,
) -> None:
    """Build editor for click_image, wait_image, and wait_image_gone actions."""
    from stepwise.ui.image_preview import ImageThumbnailLabel, resolve_preview_image_path

    h_img = QHBoxLayout()
    panel.txt_image = QLineEdit(action.image or "")
    panel.lbl_img_preview = ImageThumbnailLabel(max_width=240, max_height=96)

    def _on_img_changed(val: str) -> None:
        action.image = val
        if panel.lbl_img_preview is not None:
            panel.lbl_img_preview.set_image_path(
                resolve_preview_image_path(val, panel._package_dir)
            )
        panel.property_changed.emit()

    panel.txt_image.textChanged.connect(_on_img_changed)
    btn_cap = QPushButton(Strings.CAPTURE_IMAGE)
    btn_cap.setToolTip(Strings.Tooltips.CAPTURE_IMAGE)
    btn_cap.clicked.connect(panel.request_capture.emit)
    h_img.addWidget(panel.txt_image)
    h_img.addWidget(btn_cap)
    act_layout.addRow(Strings.IMAGE_PATH, h_img)
    act_layout.addRow("", panel.lbl_img_preview)
    panel.lbl_img_preview.set_image_path(
        resolve_preview_image_path(action.image, panel._package_dir)
    )

    panel.spin_timeout = QDoubleSpinBox()
    panel.spin_timeout.setRange(0.1, 300.0)
    panel.spin_timeout.setValue(action.timeout)
    panel.spin_timeout.valueChanged.connect(
        lambda v: setattr(action, "timeout", v) or panel.property_changed.emit()
    )
    act_layout.addRow(Strings.TIMEOUT_SEC, panel.spin_timeout)

    btn_test_match = QPushButton(Strings.TEST_MATCH)
    btn_test_match.setToolTip(Strings.Tooltips.TEST_MATCH)
    btn_test_match.clicked.connect(lambda: panel.request_test_match.emit(action))
    act_layout.addRow(btn_test_match)

    # Collapsible Advanced Image Options
    has_advanced = any(
        [
            action.confidence is not None,
            action.region is not None,
            action.offset_x != 0,
            action.offset_y != 0,
            action.after_found > 0,
            action.stable_for > 0,
            action.appear_grace > 0,
            action.after_gone > 0,
            action.button != "left",
            action.clicks != 1,
        ]
    )
    panel.btn_img_adv_toggle = QPushButton()
    panel.btn_img_adv_toggle.setCheckable(True)
    panel.btn_img_adv_toggle.setChecked(has_advanced)
    panel.btn_img_adv_toggle.setStyleSheet("text-align: left; padding: 4px 8px;")
    act_layout.addRow(panel.btn_img_adv_toggle)

    adv_box = QGroupBox(Strings.IMG_ADV_TOGGLE)
    panel.img_adv_box = adv_box
    adv_layout = QFormLayout(adv_box)

    # Per-step confidence override (0.00 special value => None / macro default)
    panel.spin_confidence = QDoubleSpinBox()
    panel.spin_confidence.setRange(0.00, 1.00)
    panel.spin_confidence.setSingleStep(0.01)
    panel.spin_confidence.setDecimals(2)
    panel.spin_confidence.setSpecialValueText(Strings.IMG_CONFIDENCE_DEFAULT)
    panel.spin_confidence.setValue(action.confidence if action.confidence is not None else 0.00)

    def _on_conf_changed(val: float) -> None:
        action.confidence = None if val <= 0.005 else round(val, 2)
        panel.property_changed.emit()

    panel.spin_confidence.valueChanged.connect(_on_conf_changed)
    adv_layout.addRow(Strings.IMG_CONFIDENCE_LABEL, panel.spin_confidence)

    # Region summary + Reset region button
    h_region = QHBoxLayout()
    default_region_label = (
        Strings.IMG_REGION_ALL_MONITORS
        if action.type == "wait_image_gone"
        else Strings.IMG_REGION_FULL
    )
    region_text = (
        f"[{action.region[0]}, {action.region[1]}, {action.region[2]}x{action.region[3]}]"
        if action.region and len(action.region) == 4
        else default_region_label
    )
    panel.lbl_img_region = QLabel(region_text)
    btn_clear_region = QPushButton(Strings.IMG_REGION_CLEAR)
    btn_clear_region.setEnabled(action.region is not None)

    def _on_clear_region() -> None:
        action.region = None
        panel.lbl_img_region.setText(default_region_label)
        btn_clear_region.setEnabled(False)
        panel.property_changed.emit()

    btn_clear_region.clicked.connect(_on_clear_region)
    h_region.addWidget(panel.lbl_img_region, 1)
    h_region.addWidget(btn_clear_region)
    adv_layout.addRow(Strings.IMG_REGION_LABEL, h_region)

    if action.type == "click_image":
        h_off = QHBoxLayout()
        panel.spin_offset_x = QSpinBox()
        panel.spin_offset_x.setRange(-2000, 2000)
        panel.spin_offset_x.setValue(action.offset_x)
        panel.spin_offset_x.valueChanged.connect(
            lambda v: setattr(action, "offset_x", v) or panel.property_changed.emit()
        )
        panel.spin_offset_y = QSpinBox()
        panel.spin_offset_y.setRange(-2000, 2000)
        panel.spin_offset_y.setValue(action.offset_y)
        panel.spin_offset_y.valueChanged.connect(
            lambda v: setattr(action, "offset_y", v) or panel.property_changed.emit()
        )
        h_off.addWidget(QLabel("X:"))
        h_off.addWidget(panel.spin_offset_x)
        h_off.addWidget(QLabel("Y:"))
        h_off.addWidget(panel.spin_offset_y)
        adv_layout.addRow(Strings.IMG_OFFSET_LABEL, h_off)

        panel.cmb_img_button = QComboBox()
        panel.cmb_img_button.addItems(["left", "right", "middle"])
        panel.cmb_img_button.setCurrentText(action.button)
        panel.cmb_img_button.currentTextChanged.connect(
            lambda v: setattr(action, "button", v) or panel.property_changed.emit()
        )
        adv_layout.addRow(Strings.BUTTON, panel.cmb_img_button)

        panel.spin_img_clicks = QSpinBox()
        panel.spin_img_clicks.setRange(1, 2)
        panel.spin_img_clicks.setValue(action.clicks)
        panel.spin_img_clicks.valueChanged.connect(
            lambda v: setattr(action, "clicks", v) or panel.property_changed.emit()
        )
        adv_layout.addRow(Strings.CLICKS, panel.spin_img_clicks)

        panel.spin_after_found = QDoubleSpinBox()
        panel.spin_after_found.setRange(0.0, 60.0)
        panel.spin_after_found.setSingleStep(0.1)
        panel.spin_after_found.setValue(action.after_found)
        panel.spin_after_found.valueChanged.connect(
            lambda v: setattr(action, "after_found", v) or panel.property_changed.emit()
        )
        adv_layout.addRow(Strings.IMG_AFTER_FOUND_LABEL, panel.spin_after_found)

    elif action.type == "wait_image":
        panel.spin_stable_for = QDoubleSpinBox()
        panel.spin_stable_for.setRange(0.0, 60.0)
        panel.spin_stable_for.setSingleStep(0.1)
        panel.spin_stable_for.setValue(action.stable_for)
        panel.spin_stable_for.valueChanged.connect(
            lambda v: setattr(action, "stable_for", v) or panel.property_changed.emit()
        )
        adv_layout.addRow(Strings.IMG_STABLE_FOR_LABEL, panel.spin_stable_for)

        panel.spin_after_found = QDoubleSpinBox()
        panel.spin_after_found.setRange(0.0, 60.0)
        panel.spin_after_found.setSingleStep(0.1)
        panel.spin_after_found.setValue(action.after_found)
        panel.spin_after_found.valueChanged.connect(
            lambda v: setattr(action, "after_found", v) or panel.property_changed.emit()
        )
        adv_layout.addRow(Strings.IMG_AFTER_FOUND_LABEL, panel.spin_after_found)

    elif action.type == "wait_image_gone":
        panel.spin_appear_grace = QDoubleSpinBox()
        panel.spin_appear_grace.setRange(0.0, 60.0)
        panel.spin_appear_grace.setSingleStep(0.1)
        panel.spin_appear_grace.setValue(action.appear_grace)
        panel.spin_appear_grace.valueChanged.connect(
            lambda v: setattr(action, "appear_grace", v) or panel.property_changed.emit()
        )
        adv_layout.addRow(Strings.IMG_APPEAR_GRACE_LABEL, panel.spin_appear_grace)

        panel.spin_after_gone = QDoubleSpinBox()
        panel.spin_after_gone.setRange(0.0, 60.0)
        panel.spin_after_gone.setSingleStep(0.1)
        panel.spin_after_gone.setValue(action.after_gone)
        panel.spin_after_gone.valueChanged.connect(
            lambda v: setattr(action, "after_gone", v) or panel.property_changed.emit()
        )
        adv_layout.addRow(Strings.IMG_AFTER_GONE_LABEL, panel.spin_after_gone)

    act_layout.addRow(adv_box)

    def _set_adv_expanded(checked: bool) -> None:
        arrow = "▾" if checked else "▸"
        panel.btn_img_adv_toggle.setText(f"{arrow} {Strings.IMG_ADV_TOGGLE}")
        adv_box.setVisible(checked)

    panel.btn_img_adv_toggle.toggled.connect(_set_adv_expanded)
    _set_adv_expanded(has_advanced)


def build_window_bounds_editor(
    panel: PropertiesPanel,
    act_layout: QFormLayout,
    action: ActionItem,
) -> None:
    """Build editor for window_set_bounds action using shared window presets."""
    h_title = QHBoxLayout()
    panel.txt_win_title = QLineEdit(action.window_title)
    panel.txt_win_title.setPlaceholderText(Strings.WINDOW_TITLE_PLACEHOLDER)
    panel.txt_win_title.textChanged.connect(
        lambda v: setattr(action, "window_title", v) or panel.property_changed.emit()
    )

    btn_refresh_wins = QPushButton(Strings.WINDOW_PICK_BUTTON)
    btn_refresh_wins.setToolTip(Strings.WINDOW_PICK_TOOLTIP)

    def _pick_win_dialog() -> None:
        from PySide6.QtWidgets import QInputDialog

        from stepwise.services.window_win import list_visible_windows

        if panel.before_prompt is not None:
            panel.before_prompt()
        wins = list_visible_windows(exclude_self=True)
        titles = [title for _, title in wins if title.strip()]
        if not titles:
            QMessageBox.information(
                panel,
                Strings.WINDOW_NONE_FOUND_TITLE,
                Strings.WINDOW_NONE_FOUND_MSG,
            )
            return
        chosen, ok = QInputDialog.getItem(
            panel, Strings.WINDOW_SELECT_TITLE, Strings.WINDOW_SELECT_PROMPT, titles, 0, False
        )
        if ok and chosen:
            panel.txt_win_title.setText(chosen)

    btn_refresh_wins.clicked.connect(_pick_win_dialog)
    h_title.addWidget(panel.txt_win_title)
    h_title.addWidget(btn_refresh_wins)
    act_layout.addRow(Strings.WINDOW_TITLE_LABEL, h_title)

    presets = get_window_presets()
    panel.cbo_win_preset = QComboBox()
    for label, _, _ in presets:
        panel.cbo_win_preset.addItem(label)

    h_pos = QHBoxLayout()
    panel.spin_win_x = QSpinBox()
    panel.spin_win_x.setRange(-9999, 9999)
    panel.spin_win_x.setValue(action.window_x)
    panel.spin_win_x.valueChanged.connect(
        lambda v: setattr(action, "window_x", v) or panel.property_changed.emit()
    )

    panel.spin_win_y = QSpinBox()
    panel.spin_win_y.setRange(-9999, 9999)
    panel.spin_win_y.setValue(action.window_y)
    panel.spin_win_y.valueChanged.connect(
        lambda v: setattr(action, "window_y", v) or panel.property_changed.emit()
    )

    btn_snap_origin = QPushButton(Strings.WINDOW_SNAP_ORIGIN)
    btn_snap_origin.setToolTip(Strings.WINDOW_SNAP_ORIGIN_TIP)

    def _on_snap_origin() -> None:
        panel.spin_win_x.setValue(0)
        panel.spin_win_y.setValue(0)

    btn_snap_origin.clicked.connect(_on_snap_origin)

    h_pos.addWidget(QLabel("X:"))
    h_pos.addWidget(panel.spin_win_x)
    h_pos.addWidget(QLabel("Y:"))
    h_pos.addWidget(panel.spin_win_y)
    h_pos.addWidget(btn_snap_origin)
    act_layout.addRow(Strings.WINDOW_POS_LABEL, h_pos)

    h_size = QHBoxLayout()
    panel.spin_win_w = QSpinBox()
    panel.spin_win_w.setRange(100, 9999)
    panel.spin_win_w.setValue(action.window_width)

    panel.spin_win_h = QSpinBox()
    panel.spin_win_h.setRange(100, 9999)
    panel.spin_win_h.setValue(action.window_height)

    panel.cbo_win_preset.setCurrentIndex(
        match_window_preset_index(action.window_width, action.window_height)
    )

    def _on_preset_changed(idx: int) -> None:
        _, pw, ph = presets[idx]
        if pw is not None and ph is not None:
            _b1 = QSignalBlocker(panel.spin_win_w)
            _b2 = QSignalBlocker(panel.spin_win_h)
            panel.spin_win_w.setValue(pw)
            panel.spin_win_h.setValue(ph)
            del _b1, _b2
            action.window_width = pw
            action.window_height = ph
            panel.property_changed.emit()

    panel.cbo_win_preset.currentIndexChanged.connect(_on_preset_changed)
    act_layout.addRow(Strings.WINDOW_PRESET_LABEL, panel.cbo_win_preset)

    def _on_custom_size_changed() -> None:
        action.window_width = panel.spin_win_w.value()
        action.window_height = panel.spin_win_h.value()
        _b = QSignalBlocker(panel.cbo_win_preset)
        panel.cbo_win_preset.setCurrentIndex(
            match_window_preset_index(action.window_width, action.window_height)
        )
        del _b
        panel.property_changed.emit()

    panel.spin_win_w.valueChanged.connect(_on_custom_size_changed)
    panel.spin_win_h.valueChanged.connect(_on_custom_size_changed)

    h_size.addWidget(QLabel(Strings.WINDOW_WIDTH_LABEL))
    h_size.addWidget(panel.spin_win_w)
    h_size.addWidget(QLabel(Strings.WINDOW_HEIGHT_LABEL))
    h_size.addWidget(panel.spin_win_h)
    act_layout.addRow(Strings.WINDOW_SIZE_LABEL, h_size)

    panel.chk_win_max = QCheckBox(Strings.WINDOW_MAXIMIZE_LABEL)
    panel.chk_win_max.setChecked(action.window_maximize)

    def _update_max_controls(v: bool) -> None:
        panel.cbo_win_preset.setEnabled(not v)
        panel.spin_win_x.setEnabled(not v)
        panel.spin_win_y.setEnabled(not v)
        btn_snap_origin.setEnabled(not v)
        panel.spin_win_w.setEnabled(not v)
        panel.spin_win_h.setEnabled(not v)

    def _on_maximize_toggled(v: bool) -> None:
        action.window_maximize = v
        _update_max_controls(v)
        panel.property_changed.emit()

    panel.chk_win_max.toggled.connect(_on_maximize_toggled)
    _update_max_controls(action.window_maximize)
    act_layout.addRow(Strings.WINDOW_MODE_LABEL, panel.chk_win_max)

    h_win_actions = QHBoxLayout()
    btn_get_bounds = QPushButton(Strings.WINDOW_GET_CURRENT)
    btn_get_bounds.setToolTip(Strings.WINDOW_GET_CURRENT_TIP)

    def _resolve_target_title() -> str:
        raw = panel.txt_win_title.text().strip()
        if not raw:
            return ""
        sample_dict = getattr(panel, "_sample_row", {}) or getattr(panel, "row_data", {})
        if "{" in raw and "}" in raw and sample_dict:
            try:
                return substitute_variables(raw, sample_dict, strict=False)
            except Exception:
                pass
        return raw

    def _on_get_bounds() -> None:
        from stepwise.services.window_win import find_window_by_title, get_window_visual_bounds

        if panel.before_prompt is not None:
            panel.before_prompt()

        title = _resolve_target_title()
        if not title:
            QMessageBox.warning(
                panel, Strings.WINDOW_TITLE_REQUIRED_TITLE, Strings.WINDOW_TITLE_REQUIRED_MSG
            )
            return
        hwnd = find_window_by_title(title)
        if not hwnd:
            QMessageBox.warning(
                panel,
                Strings.WINDOW_NOT_FOUND_TITLE,
                Strings.WINDOW_NOT_FOUND_MSG.format(title=title),
            )
            return
        cur_x, cur_y, cur_w, cur_h = get_window_visual_bounds(hwnd)
        if cur_w <= 0 or cur_h <= 0:
            QMessageBox.warning(
                panel,
                Strings.WINDOW_INSPECT_FAIL_TITLE,
                Strings.WINDOW_INSPECT_FAIL_MSG.format(title=title),
            )
            return
        panel.spin_win_x.setValue(cur_x)
        panel.spin_win_y.setValue(cur_y)
        panel.spin_win_w.setValue(cur_w)
        panel.spin_win_h.setValue(cur_h)

    btn_get_bounds.clicked.connect(_on_get_bounds)

    btn_test_align = QPushButton(Strings.WINDOW_TEST_APPLY)
    btn_test_align.setToolTip(Strings.WINDOW_TEST_APPLY_TIP)

    def _on_test_align() -> None:
        from stepwise.services.window_win import find_window_by_title, set_window_bounds

        if panel.before_prompt is not None:
            panel.before_prompt()

        title = _resolve_target_title()
        if not title:
            QMessageBox.warning(
                panel, Strings.WINDOW_TITLE_REQUIRED_TITLE, Strings.WINDOW_TITLE_REQUIRED_MSG
            )
            return
        hwnd = find_window_by_title(title)
        if not hwnd:
            QMessageBox.warning(
                panel,
                Strings.WINDOW_NOT_FOUND_TITLE,
                Strings.WINDOW_NOT_FOUND_MSG.format(title=title),
            )
            return
        ok, msg = set_window_bounds(
            hwnd,
            x=panel.spin_win_x.value(),
            y=panel.spin_win_y.value(),
            width=panel.spin_win_w.value(),
            height=panel.spin_win_h.value(),
            maximize=panel.chk_win_max.isChecked(),
        )
        if not ok:
            QMessageBox.critical(
                panel,
                Strings.WINDOW_ALIGN_FAIL_TITLE,
                Strings.WINDOW_ALIGN_FAIL_MSG.format(error=msg),
            )
        elif msg:
            QMessageBox.information(
                panel,
                Strings.WINDOW_ALIGN_NOTICE_TITLE,
                Strings.WINDOW_ALIGN_NOTICE_MSG.format(notice=msg),
            )
        else:
            QMessageBox.information(
                panel,
                Strings.WINDOW_ALIGN_SUCCESS_TITLE,
                Strings.WINDOW_ALIGN_SUCCESS_MSG.format(title=title),
            )

    btn_test_align.clicked.connect(_on_test_align)

    h_win_actions.addWidget(btn_get_bounds)
    h_win_actions.addWidget(btn_test_align)
    act_layout.addRow(h_win_actions)


def build_guard_verify_section(panel: PropertiesPanel, action: ActionItem) -> None:
    """Build collapsible Guard & Verify visual safety check section with thumbnails."""
    from stepwise.core.models import ImageCondition
    from stepwise.ui.image_preview import ImageThumbnailLabel, resolve_preview_image_path

    expanded = action.guard is not None or action.verify is not None
    panel.btn_safety_toggle = QPushButton()
    panel.btn_safety_toggle.setCheckable(True)
    panel.btn_safety_toggle.setChecked(expanded)
    panel.btn_safety_toggle.setStyleSheet("text-align: left; padding: 4px 8px;")
    panel.btn_safety_toggle.setToolTip(Strings.ADVANCED_SAFETY_TOGGLE_TIP)
    panel.container_layout.addWidget(panel.btn_safety_toggle)

    safety_box = QGroupBox(Strings.SAFETY_BOX_TITLE)
    panel.safety_box = safety_box
    safety_layout = QFormLayout(safety_box)

    h_guard = QHBoxLayout()
    panel.txt_guard_image = QLineEdit(action.guard.image if action.guard else "")
    panel.txt_guard_image.setPlaceholderText(Strings.GUARD_PLACEHOLDER)
    panel.lbl_guard_preview = ImageThumbnailLabel(max_width=220, max_height=84)

    def _on_guard_text(val: str) -> None:
        v = val.strip()
        if not v:
            action.guard = None
        elif action.guard is not None:
            action.guard.image = v
        else:
            action.guard = ImageCondition(image=v)
        if panel.lbl_guard_preview is not None:
            panel.lbl_guard_preview.set_image_path(
                resolve_preview_image_path(v, panel._package_dir)
            )
        panel.property_changed.emit()

    panel.txt_guard_image.textChanged.connect(_on_guard_text)
    btn_cap_guard = QPushButton(Strings.CAPTURE_SHORT_BTN)
    btn_cap_guard.setToolTip(Strings.Tooltips.GUARD_CHECK)
    btn_cap_guard.clicked.connect(panel.request_capture_guard.emit)
    h_guard.addWidget(panel.txt_guard_image)
    h_guard.addWidget(btn_cap_guard)
    safety_layout.addRow(Strings.GUARD_SECTION, h_guard)
    safety_layout.addRow("", panel.lbl_guard_preview)
    panel.lbl_guard_preview.set_image_path(
        resolve_preview_image_path(
            action.guard.image if action.guard else None, panel._package_dir
        )
    )

    h_verify = QHBoxLayout()
    panel.txt_verify_image = QLineEdit(action.verify.image if action.verify else "")
    panel.txt_verify_image.setPlaceholderText(Strings.VERIFY_PLACEHOLDER)
    panel.lbl_verify_preview = ImageThumbnailLabel(max_width=220, max_height=84)

    def _on_verify_text(val: str) -> None:
        v = val.strip()
        if not v:
            action.verify = None
        elif action.verify is not None:
            action.verify.image = v
        else:
            action.verify = ImageCondition(image=v)
        if panel.lbl_verify_preview is not None:
            panel.lbl_verify_preview.set_image_path(
                resolve_preview_image_path(v, panel._package_dir)
            )
        panel.property_changed.emit()

    panel.txt_verify_image.textChanged.connect(_on_verify_text)
    btn_cap_verify = QPushButton(Strings.CAPTURE_SHORT_BTN)
    btn_cap_verify.setToolTip(Strings.Tooltips.VERIFY_CHECK)
    btn_cap_verify.clicked.connect(panel.request_capture_verify.emit)
    h_verify.addWidget(panel.txt_verify_image)
    h_verify.addWidget(btn_cap_verify)
    safety_layout.addRow(Strings.VERIFY_SECTION, h_verify)
    safety_layout.addRow("", panel.lbl_verify_preview)
    panel.lbl_verify_preview.set_image_path(
        resolve_preview_image_path(
            action.verify.image if action.verify else None, panel._package_dir
        )
    )

    panel.container_layout.addWidget(safety_box)

    def _set_safety_expanded(checked: bool) -> None:
        arrow = "▾" if checked else "▸"
        panel.btn_safety_toggle.setText(f"{arrow} {Strings.ADVANCED_SAFETY_TOGGLE}")
        safety_box.setVisible(checked)

    panel.btn_safety_toggle.toggled.connect(_set_safety_expanded)
    _set_safety_expanded(expanded)


PROPERTY_EDITOR_REGISTRY: dict[
    str, Callable[[PropertiesPanel, QFormLayout, ActionItem], None]
] = {
    "click": build_click_editor,
    "click_image": build_image_action_editor,
    "type_text": build_type_text_editor,
    "key": build_key_editor,
    "wait": build_wait_editor,
    "wait_image": build_image_action_editor,
    "wait_image_gone": build_image_action_editor,
    "window_set_bounds": build_window_bounds_editor,
    "group": build_group_editor,
}
