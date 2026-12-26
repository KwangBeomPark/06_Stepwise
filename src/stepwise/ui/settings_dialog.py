"""Application settings dialog implementing Section 12.8 specifications."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from stepwise import __version__
from stepwise.core.app_paths import (
    default_library_directory,
    default_results_directory,
    load_user_settings,
    save_user_settings,
    user_settings_directory,
)
from stepwise.core.models import macro_settings_from_user_settings
from stepwise.services.jiggler import safe_jiggler_interval
from stepwise.services.notifier import send_test_webhook
from stepwise.ui.async_worker import AsyncTaskRunner
from stepwise.ui.strings import Strings, apply_language, get_current_language
from stepwise.ui.theme import apply_theme, get_current_theme, get_theme_tokens

CONFIDENCE_PRESETS: tuple[tuple[str, float], ...] = (
    ("SETTINGS_CONF_STRICT", 0.95),
    ("SETTINGS_CONF_NORMAL", 0.90),
    ("SETTINGS_CONF_LOOSE", 0.85),
)


class SettingsDialog(QDialog):
    def __init__(
        self, settings_dict: dict[str, object] | None = None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(Strings.SETTINGS_DIALOG_TITLE)
        self.resize(520, 480)
        t = get_theme_tokens()

        # Merge with persistent user settings
        current_saved = load_user_settings()
        if settings_dict:
            current_saved.update(settings_dict)
        self._settings = current_saved
        self._async_runner = AsyncTaskRunner(self)
        self._closed = False

        main_layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        main_layout.addWidget(self.tabs)

        # Tab 1: General
        tab_gen = QWidget()
        layout_gen = QFormLayout(tab_gen)

        self.cmb_lang = QComboBox()
        self.cmb_lang.addItem("🇰🇷 한국어 (Korean)", "ko")
        self.cmb_lang.addItem("🇺🇸 English", "en")
        cur_lang = str(self._settings.get("language") or get_current_language())
        self.cmb_lang.setCurrentIndex(0 if cur_lang.startswith("ko") else 1)
        layout_gen.addRow(Strings.SETTINGS_LABEL_LANG, self.cmb_lang)

        self.cmb_theme = QComboBox()
        self.cmb_theme.addItem("🌙 Dark Mode (다크 모드)", "dark")
        self.cmb_theme.addItem("☀️ Light Mode (라이트 모드)", "light")
        cur_theme = str(self._settings.get("theme") or get_current_theme())
        self.cmb_theme.setCurrentIndex(1 if cur_theme.startswith("light") else 0)
        layout_gen.addRow(Strings.SETTINGS_LABEL_THEME, self.cmb_theme)
        self._initial_lang = cur_lang
        self._initial_theme = cur_theme

        h_lib = QHBoxLayout()
        def_lib = self._settings.get("library_dir") or str(default_library_directory())
        self.txt_lib_dir = QLineEdit(str(def_lib))
        btn_lib = QPushButton(Strings.SETTINGS_BTN_BROWSE)
        btn_lib.clicked.connect(lambda: self._browse_dir(self.txt_lib_dir))
        h_lib.addWidget(self.txt_lib_dir)
        h_lib.addWidget(btn_lib)
        layout_gen.addRow(Strings.SETTINGS_LABEL_LIBRARY, h_lib)

        h_res = QHBoxLayout()
        def_res = self._settings.get("results_dir") or str(default_results_directory())
        self.txt_res_dir = QLineEdit(str(def_res))
        btn_res = QPushButton(Strings.SETTINGS_BTN_BROWSE)
        btn_res.clicked.connect(lambda: self._browse_dir(self.txt_res_dir))
        h_res.addWidget(self.txt_res_dir)
        h_res.addWidget(btn_res)
        layout_gen.addRow(Strings.SETTINGS_LABEL_RESULTS, h_res)

        self.spin_countdown = QSpinBox()
        self.spin_countdown.setRange(0, 30)
        raw_countdown = self._settings.get("countdown_seconds", 3)
        try:
            countdown_val = int(raw_countdown) if raw_countdown is not None else 3
        except (ValueError, TypeError):
            countdown_val = 3
        self.spin_countdown.setValue(max(0, min(30, countdown_val)))
        layout_gen.addRow(Strings.SETTINGS_LABEL_COUNTDOWN, self.spin_countdown)

        # Anti-Lock Jiggler Section
        box_jiggler = QGroupBox(Strings.SETTINGS_JIGGLER_GROUP)
        layout_jiggler = QVBoxLayout(box_jiggler)
        layout_jiggler.setSpacing(6)

        self.chk_jiggler = QCheckBox(Strings.SETTINGS_JIGGLER_ENABLE)
        self.chk_jiggler.setChecked(bool(self._settings.get("anti_lock_jiggler_enabled", False)))
        self.chk_jiggler.setToolTip(Strings.SETTINGS_JIGGLER_TIP)
        layout_jiggler.addWidget(self.chk_jiggler)

        h_jiggler_interval = QHBoxLayout()
        lbl_interval = QLabel(Strings.SETTINGS_JIGGLER_INTERVAL)
        self.spin_jiggler_interval = QSpinBox()
        self.spin_jiggler_interval.setRange(10, 300)
        raw_interval = self._settings.get("anti_lock_jiggler_interval_sec", 45)
        j_interval = int(safe_jiggler_interval(raw_interval, default=45.0, min_val=10.0, max_val=300.0))
        self.spin_jiggler_interval.setValue(j_interval)
        self.spin_jiggler_interval.setSuffix(" " + Strings.SECONDS_UNIT)
        h_jiggler_interval.addWidget(lbl_interval)
        h_jiggler_interval.addWidget(self.spin_jiggler_interval)
        h_jiggler_interval.addStretch()
        layout_jiggler.addLayout(h_jiggler_interval)
        layout_gen.addRow(box_jiggler)

        self.tabs.addTab(tab_gen, Strings.SETTINGS_TAB_GENERAL)

        # Tab 2: Hotkeys (built-in fixed bindings shown clearly as read-only)
        tab_keys = QWidget()
        layout_keys = QFormLayout(tab_keys)

        self.txt_hk_stop = QLineEdit("F12")
        self.txt_hk_pause = QLineEdit("F11")
        self.txt_hk_pick = QLineEdit("F8")
        self.txt_hk_capture = QLineEdit("F9")
        for hk_edit in (self.txt_hk_stop, self.txt_hk_pause, self.txt_hk_pick, self.txt_hk_capture):
            hk_edit.setReadOnly(True)

        layout_keys.addRow(Strings.SETTINGS_HK_STOP, self.txt_hk_stop)
        layout_keys.addRow(Strings.SETTINGS_HK_PAUSE, self.txt_hk_pause)
        layout_keys.addRow(Strings.SETTINGS_HK_PICK, self.txt_hk_pick)
        layout_keys.addRow(Strings.SETTINGS_HK_CAPTURE, self.txt_hk_capture)
        lbl_hk_note = QLabel(Strings.SETTINGS_HK_READONLY_NOTE)
        lbl_hk_note.setWordWrap(True)
        lbl_hk_note.setStyleSheet(f"color: {t['text_muted']}; font-size: 11px;")
        layout_keys.addRow("", lbl_hk_note)

        self.tabs.addTab(tab_keys, Strings.SETTINGS_TAB_HOTKEYS)

        # Tab 3: Timing & Image
        tab_timing = QWidget()
        layout_timing = QFormLayout(tab_timing)

        safe_ms = macro_settings_from_user_settings(self._settings)
        self.spin_wait_before = QDoubleSpinBox()
        self.spin_wait_before.setRange(0.0, 60.0)
        self.spin_wait_before.setValue(safe_ms.default_wait_before)
        layout_timing.addRow(Strings.SETTINGS_WAIT_BEFORE, self.spin_wait_before)

        self.spin_poll = QDoubleSpinBox()
        self.spin_poll.setRange(0.05, 5.0)
        self.spin_poll.setValue(safe_ms.poll_interval)
        layout_timing.addRow(Strings.SETTINGS_POLL_INTERVAL, self.spin_poll)

        self.cmb_conf = QComboBox()
        for str_key, conf_val in CONFIDENCE_PRESETS:
            self.cmb_conf.addItem(getattr(Strings, str_key), conf_val)
        saved_conf = safe_ms.image_confidence
        exact_idx = next(
            (i for i, (_, v) in enumerate(CONFIDENCE_PRESETS) if abs(v - saved_conf) < 1e-4),
            -1,
        )
        if exact_idx >= 0:
            self.cmb_conf.setCurrentIndex(exact_idx)
        else:
            self.cmb_conf.addItem(Strings.SETTINGS_CONF_CUSTOM.format(val=saved_conf), saved_conf)
            self.cmb_conf.setCurrentIndex(self.cmb_conf.count() - 1)
        layout_timing.addRow(Strings.SETTINGS_CONF_PRESET, self.cmb_conf)

        self.tabs.addTab(tab_timing, Strings.SETTINGS_TAB_TIMING)

        # Tab 4: Notifications (Slack / Teams Webhook)
        tab_notify = QWidget()
        layout_notify = QVBoxLayout(tab_notify)
        layout_notify.setSpacing(10)

        box_webhook = QGroupBox(Strings.WEBHOOK_GROUP)
        layout_webhook = QFormLayout(box_webhook)
        layout_webhook.setSpacing(8)

        self.chk_webhook_enable = QCheckBox(Strings.WEBHOOK_ENABLE)
        self.chk_webhook_enable.setChecked(bool(self._settings.get("webhook_enabled", False)))
        layout_webhook.addRow(self.chk_webhook_enable)

        self.txt_webhook_url = QLineEdit(str(self._settings.get("webhook_url", "")))
        self.txt_webhook_url.setPlaceholderText(Strings.WEBHOOK_URL_PLACEHOLDER)
        layout_webhook.addRow(Strings.WEBHOOK_URL_LABEL, self.txt_webhook_url)

        self.cmb_webhook_condition = QComboBox()
        self.cmb_webhook_condition.addItem(Strings.WEBHOOK_NOTIFY_ALWAYS, "always")
        self.cmb_webhook_condition.addItem(Strings.WEBHOOK_NOTIFY_FAILURE_ONLY, "failure_only")
        cur_cond = str(self._settings.get("webhook_condition", "always"))
        self.cmb_webhook_condition.setCurrentIndex(1 if cur_cond == "failure_only" else 0)
        layout_webhook.addRow(Strings.WEBHOOK_NOTIFY_ON, self.cmb_webhook_condition)

        h_test = QHBoxLayout()
        self.btn_test_webhook = QPushButton(Strings.WEBHOOK_TEST_BTN)
        self.btn_test_webhook.clicked.connect(self._on_test_webhook_clicked)
        h_test.addWidget(self.btn_test_webhook)
        h_test.addStretch()
        layout_webhook.addRow("", h_test)

        layout_notify.addWidget(box_webhook)
        layout_notify.addStretch()

        self.tabs.addTab(tab_notify, Strings.WEBHOOK_SETTINGS_TAB)

        # Tab 5: About
        tab_about = QWidget()
        layout_about = QVBoxLayout(tab_about)
        layout_about.setSpacing(10)
        lbl_about = QLabel(
            f"<b>Stepwise v{__version__} (PL Suite App06)</b><br>"
            "Windows Data-Driven Macro Automation Tool.<br>"
            "Enterprise-ready, Per-User execution."
        )
        lbl_about.setTextFormat(Qt.RichText)
        layout_about.addWidget(lbl_about)

        # Update Check Section
        box_update = QGroupBox(Strings.SETTINGS_ABOUT_UPDATE_GROUP)
        layout_update = QVBoxLayout(box_update)
        layout_update.setSpacing(8)

        self.chk_auto_update = QCheckBox(Strings.UPDATE_AUTO_CHECK_LABEL)
        self.chk_auto_update.setChecked(bool(self._settings.get("auto_check_updates", True)))
        layout_update.addWidget(self.chk_auto_update)

        h_check_line = QHBoxLayout()
        self.lbl_update_status = QLabel("")
        self.lbl_update_status.setStyleSheet(f"font-size: 12px; color: {t['text_muted']};")
        self._refresh_last_check_label()
        h_check_line.addWidget(self.lbl_update_status, stretch=1)

        self.btn_check_now = QPushButton(f"🔄 {Strings.UPDATE_CHECK_NOW}")
        self.btn_check_now.clicked.connect(self._on_check_now_clicked)
        h_check_line.addWidget(self.btn_check_now)
        layout_update.addLayout(h_check_line)

        layout_about.addWidget(box_update)

        h_about_btns = QHBoxLayout()
        btn_user_setting = QPushButton(Strings.OPEN_SETTINGS_FOLDER)
        btn_user_setting.clicked.connect(self._open_user_settings)
        h_about_btns.addWidget(btn_user_setting)

        btn_results = QPushButton(Strings.OPEN_RESULTS_FOLDER)
        btn_results.clicked.connect(self._open_results)
        h_about_btns.addWidget(btn_results)
        layout_about.addLayout(h_about_btns)
        backup_hint = QLabel(Strings.BACKUP_SCOPE)
        backup_hint.setWordWrap(True)
        layout_about.addWidget(backup_hint)

        layout_about.addStretch()

        self.tabs.addTab(tab_about, Strings.SETTINGS_TAB_ABOUT)

        # Bottom Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        btn_save = QPushButton(Strings.SETTINGS_BTN_SAVE)
        btn_save.clicked.connect(self._on_save)
        btn_cancel = QPushButton(Strings.SETTINGS_BTN_CANCEL)
        btn_cancel.clicked.connect(self.reject)
        btn_layout.addWidget(btn_cancel)
        btn_layout.addWidget(btn_save)
        main_layout.addLayout(btn_layout)

    def _browse_dir(self, line_edit: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(self, Strings.SETTINGS_SELECT_DIR, line_edit.text())
        if d:
            line_edit.setText(d)

    def _refresh_last_check_label(self) -> None:
        from datetime import datetime

        from stepwise.core.app_paths import load_updater_state

        state = load_updater_state()
        last_check = state.get("last_check_utc")
        if last_check:
            dt_str = datetime.fromtimestamp(last_check).strftime("%Y-%m-%d %H:%M")
            self.lbl_update_status.setText(Strings.UPDATE_LAST_CHECKED.format(time=dt_str))
        else:
            self.lbl_update_status.setText(Strings.UPDATE_LAST_CHECKED.format(time=Strings.UPDATE_NEVER_CHECKED))

    def reject(self) -> None:
        self._closed = True
        self._async_runner.cancel_all()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._closed = True
        self._async_runner.cancel_all()
        super().closeEvent(event)

    def _on_check_now_clicked(self) -> None:
        from stepwise.services.updater import RateLimitError, fetch_latest_release
        from stepwise.ui.update_dialog import UpdateDialog

        self.btn_check_now.setEnabled(False)
        self.lbl_update_status.setText(Strings.UPDATE_CHECKING)

        def _do_check() -> tuple[Any, str]:
            return fetch_latest_release(force=True)

        def _on_success(res: tuple[Any, str]) -> None:
            if self._closed:
                return
            release_info, status = res
            self._refresh_last_check_label()
            if status == "update_available" and release_info:
                dlg = UpdateDialog(release_info, parent=self)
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
            if self._closed:
                return
            self._refresh_last_check_label()
            if isinstance(exc, RateLimitError):
                QMessageBox.warning(
                    self, Strings.UPDATE_RATE_LIMIT_TITLE, Strings.UPDATE_RATE_LIMITED
                )
            else:
                QMessageBox.warning(self, Strings.UPDATE_CHECK_FAILED_TITLE, str(exc))

        def _on_finally() -> None:
            if not self._closed:
                self.btn_check_now.setEnabled(True)

        self._async_runner.run(
            _do_check,
            on_success=_on_success,
            on_error=_on_error,
            on_finally=_on_finally,
            name="StepwiseSettingsUpdateCheck",
        )

    def _on_test_webhook_clicked(self) -> None:
        url = self.txt_webhook_url.text().strip()
        if not url:
            QMessageBox.warning(self, Strings.WEBHOOK_GROUP, Strings.WEBHOOK_URL_EMPTY)
            return

        self.btn_test_webhook.setEnabled(False)

        def _do_test() -> tuple[bool, str]:
            return send_test_webhook(url)

        def _on_success(res: tuple[bool, str]) -> None:
            if self._closed:
                return
            ok, msg = res
            if ok:
                QMessageBox.information(
                    self, Strings.WEBHOOK_GROUP, Strings.WEBHOOK_TEST_SUCCESS
                )
            else:
                QMessageBox.warning(
                    self, Strings.WEBHOOK_GROUP, Strings.WEBHOOK_TEST_FAIL.format(error=msg)
                )

        def _on_error(exc: Exception) -> None:
            if self._closed:
                return
            QMessageBox.warning(
                self, Strings.WEBHOOK_GROUP, Strings.WEBHOOK_TEST_FAIL.format(error=str(exc))
            )

        def _on_finally() -> None:
            if not self._closed:
                self.btn_test_webhook.setEnabled(True)

        self._async_runner.run(
            _do_test,
            on_success=_on_success,
            on_error=_on_error,
            on_finally=_on_finally,
            name="StepwiseSettingsWebhookTest",
        )

    def _open_user_settings(self) -> None:
        u_dir = str(user_settings_directory())
        try:
            os.startfile(u_dir)
        except OSError:
            QMessageBox.warning(self, Strings.SAVE_ERROR_TITLE, Strings.FOLDER_OPEN_FAILED)

    def _open_results(self) -> None:
        results = self.txt_res_dir.text().strip() or str(default_results_directory())
        try:
            os.startfile(results)
        except OSError:
            QMessageBox.warning(self, Strings.SAVE_ERROR_TITLE, Strings.FOLDER_OPEN_FAILED)

    def _on_save(self) -> None:
        candidate = dict(self._settings)
        candidate["language"] = str(self.cmb_lang.currentData() or "ko")
        candidate["theme"] = str(self.cmb_theme.currentData() or "dark")
        candidate["library_dir"] = self.txt_lib_dir.text().strip()
        candidate["results_dir"] = self.txt_res_dir.text().strip()
        candidate["countdown_seconds"] = self.spin_countdown.value()
        candidate["default_wait_before"] = self.spin_wait_before.value()
        candidate["poll_interval"] = self.spin_poll.value()
        candidate["image_confidence"] = float(self.cmb_conf.currentData() or 0.95)
        candidate["auto_check_updates"] = bool(self.chk_auto_update.isChecked())
        candidate["anti_lock_jiggler_enabled"] = bool(self.chk_jiggler.isChecked())
        candidate["anti_lock_jiggler_interval_sec"] = self.spin_jiggler_interval.value()
        candidate["webhook_enabled"] = bool(self.chk_webhook_enable.isChecked())
        candidate["webhook_url"] = self.txt_webhook_url.text().strip()
        candidate["webhook_condition"] = str(self.cmb_webhook_condition.currentData() or "always")
        try:
            save_user_settings(candidate)
        except OSError:
            QMessageBox.warning(self, Strings.SAVE_ERROR_TITLE, Strings.SETTINGS_SAVE_FAILED)
            return
        self._settings = candidate
        if str(candidate["language"]) != self._initial_lang:
            apply_language(str(candidate["language"]))
        if str(candidate["theme"]) != self._initial_theme:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is not None:
                apply_theme(app, str(candidate["theme"]))
        self._closed = True
        self._async_runner.cancel_all()
        self.accept()

    def get_settings(self) -> dict[str, object]:
        return self._settings
