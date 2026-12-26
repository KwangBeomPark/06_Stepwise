"""Dialog for editing Macro-level metadata and default MacroSettings."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from stepwise.core.models import Macro
from stepwise.ui.strings import Strings


class MacroPropertiesDialog(QDialog):
    """Edit macro name, description, and per-macro timing/matching defaults."""

    def __init__(self, macro: Macro, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._macro = macro
        self.setWindowTitle(Strings.MACRO_PROPS_TITLE)
        self.resize(460, 340)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.txt_name = QLineEdit(macro.name)
        form.addRow(Strings.MACRO_PROPS_NAME, self.txt_name)

        self.txt_desc = QTextEdit()
        self.txt_desc.setPlainText(macro.description)
        self.txt_desc.setMaximumHeight(80)
        form.addRow(Strings.MACRO_PROPS_DESC, self.txt_desc)

        self.spin_wait_before = QDoubleSpinBox()
        self.spin_wait_before.setRange(0.0, 60.0)
        self.spin_wait_before.setSingleStep(0.05)
        self.spin_wait_before.setValue(float(macro.settings.default_wait_before))
        form.addRow(Strings.SETTINGS_WAIT_BEFORE, self.spin_wait_before)

        self.spin_confidence = QDoubleSpinBox()
        self.spin_confidence.setRange(0.50, 1.00)
        self.spin_confidence.setSingleStep(0.01)
        self.spin_confidence.setDecimals(2)
        self.spin_confidence.setValue(float(macro.settings.image_confidence))
        form.addRow(Strings.IMG_CONFIDENCE_LABEL, self.spin_confidence)

        self.spin_poll = QDoubleSpinBox()
        self.spin_poll.setRange(0.05, 5.0)
        self.spin_poll.setSingleStep(0.05)
        self.spin_poll.setDecimals(2)
        self.spin_poll.setValue(float(macro.settings.poll_interval))
        form.addRow(Strings.SETTINGS_POLL_INTERVAL, self.spin_poll)

        self.cmb_type_mode = QComboBox()
        self.cmb_type_mode.addItem(Strings.MODE_PASTE, "paste")
        self.cmb_type_mode.addItem(Strings.MODE_KEYSTROKES, "keystrokes")
        self.cmb_type_mode.setCurrentIndex(0 if macro.settings.type_mode == "paste" else 1)
        form.addRow(Strings.MACRO_PROPS_TYPE_MODE, self.cmb_type_mode)

        layout.addLayout(form)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        btn_cancel = QPushButton(Strings.SETTINGS_BTN_CANCEL)
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton(Strings.SETTINGS_BTN_SAVE)
        btn_save.clicked.connect(self._on_apply)
        btn_layout.addWidget(btn_cancel)
        btn_layout.addWidget(btn_save)
        layout.addLayout(btn_layout)

    def _on_apply(self) -> None:
        new_name = self.txt_name.text().strip()
        if new_name:
            self._macro.name = new_name
        self._macro.description = self.txt_desc.toPlainText().strip()
        self._macro.settings.default_wait_before = float(self.spin_wait_before.value())
        self._macro.settings.image_confidence = float(self.spin_confidence.value())
        self._macro.settings.poll_interval = float(self.spin_poll.value())
        self._macro.settings.type_mode = str(self.cmb_type_mode.currentData() or "paste")  # type: ignore[assignment]
        self.accept()
