"""Regression tests for Wave 2A runtime, CLI, multi-monitor, save, and F9 capture safety."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QMessageBox

import stepwise.cli as cli_mod
import stepwise.engine.runner as runner_mod
import stepwise.services.matcher as matcher_mod
import stepwise.services.screen as screen_mod
import stepwise.ui.capture_overlay as co_mod
from stepwise.core.models import ActionItem, Macro
from stepwise.core.package import save_package
from stepwise.engine.errors import ScreenUnavailableError, StepFailure
from stepwise.engine.runner import ExecutionCallbacks, run_macro
from stepwise.engine.timing import ExecutionController
from stepwise.ui.main_window import MainWindow
from stepwise.ui.strings import Strings


def _make_textured_patch(seed: int, h: int = 30, w: int = 50) -> np.ndarray:
    rng = np.random.default_rng(seed)
    gray = rng.integers(20, 235, (h, w), dtype=np.uint8)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGRA)


def test_countdown_abort_returns_interrupted_summary_not_crash() -> None:
    """Pressing F12 during countdown must return an interrupted summary, not crash or fail."""
    ctrl = ExecutionController()
    finished_summaries = []
    failed_events = []

    def _stop_soon() -> None:
        ctrl.stop()

    timer = threading.Timer(0.05, _stop_soon)
    timer.start()
    try:
        summary = run_macro(
            macro=Macro(name="CountdownAbort", per_row=[ActionItem(type="wait", seconds=0.01)]),
            rows_data=[{"A": "1"}],
            controller=ctrl,
            callbacks=ExecutionCallbacks(
                on_run_finished=lambda s: finished_summaries.append(s),
                on_run_failed=lambda e, shot: failed_events.append((e, shot)),
            ),
            countdown_seconds=2.0,
        )
    finally:
        timer.cancel()

    assert summary.interrupted is True
    assert summary.failure is None
    assert summary.failed_count == 0
    assert summary.done_count == 0
    assert len(finished_summaries) == 1
    assert failed_events == []


def test_clipboard_session_starts_after_countdown_not_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """scoped_clipboard_session must enter AFTER countdown so copies during countdown survive."""
    events: list[str] = []

    from contextlib import contextmanager

    @contextmanager
    def _spy_clipboard():
        events.append("clipboard_enter")
        try:
            yield
        finally:
            events.append("clipboard_exit")

    ctrl = ExecutionController()
    real_wait = ctrl.wait

    def _spy_wait(seconds: float, row_number: int | None = None) -> None:
        events.append("countdown_wait")
        real_wait(min(seconds, 0.01), row_number)

    monkeypatch.setattr(runner_mod, "scoped_clipboard_session", _spy_clipboard)
    monkeypatch.setattr(ctrl, "wait", _spy_wait)

    summary = run_macro(
        macro=Macro(name="ClipOrder", per_row=[]),
        rows_data=[{}],
        controller=ctrl,
        countdown_seconds=0.02,
    )
    assert summary.interrupted is False
    assert events[:2] == ["countdown_wait", "clipboard_enter"]
    assert events[-1] == "clipboard_exit"


def test_virtual_desktop_black_screen_detects_pitch_black_primary_monitor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Black-screen check handles BGRA alpha=255, non-primary-first enumeration, and dark regions."""
    # Realistic Windows mss BGRA buffer: alpha=255 everywhere!
    # Left secondary monitor (-200..0) is bright AND listed FIRST in monitors[1];
    # Primary monitor (0..200) is listed SECOND in monitors[2] and is pitch black (RGB=0, A=255).
    full_buf = np.zeros((100, 400, 4), dtype=np.uint8)
    full_buf[:, :, 3] = 255
    full_buf[:, :200, :3] = 180  # Secondary bright

    bright_primary = np.full((100, 200, 4), 160, dtype=np.uint8)
    bright_primary[:, :, 3] = 255
    black_region = np.zeros((30, 50, 4), dtype=np.uint8)
    black_region[:, :, 3] = 255
    black_primary = np.zeros((100, 200, 4), dtype=np.uint8)
    black_primary[:, :, 3] = 255

    state = {"primary_buf": black_primary}

    class _FakeMSS:
        monitors = [
            {"left": -200, "top": 0, "width": 400, "height": 100},
            {"left": -200, "top": 0, "width": 200, "height": 100},  # Secondary FIRST
            {"left": 0, "top": 0, "width": 200, "height": 100},     # Primary SECOND (0, 0)
        ]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def grab(self, bbox):
            if bbox["width"] == 400:
                return full_buf
            if bbox["width"] == 50:
                return black_region
            if bbox["left"] == 0 and bbox["top"] == 0:
                return state["primary_buf"]
            return full_buf[:, :200].copy()

    monkeypatch.setattr(screen_mod.mss, "MSS", _FakeMSS, raising=False)
    monkeypatch.setattr(screen_mod.mss, "mss", _FakeMSS)

    # Full virtual desktop grab detects pitch-black primary even with alpha=255 and secondary first
    with pytest.raises(ScreenUnavailableError):
        screen_mod.capture_screen(monitor_index=0, check_black_screen=True)
    with pytest.raises(ScreenUnavailableError):
        screen_mod.capture_virtual_screen(check_black_screen=True)

    # Regionless primary capture selects (0, 0) primary monitor (not monitors[1] secondary)
    with pytest.raises(ScreenUnavailableError):
        screen_mod.capture_screen(region=None, check_black_screen=True)

    # Pure-black small region on a LOCKED (pitch-black) primary raises ScreenUnavailableError
    with pytest.raises(ScreenUnavailableError):
        screen_mod.capture_screen(region=[10, 10, 50, 30], check_black_screen=True)

    # Pure-black small region on a BRIGHT unlocked primary succeeds (no false abort on dark UI)
    state["primary_buf"] = bright_primary
    reg_frame = screen_mod.capture_screen(region=[10, 10, 50, 30], check_black_screen=True)
    assert reg_frame.shape == (30, 50, 4)

    # Primary selection honors explicit is_primary=True even if origin != (0, 0)
    picked = screen_mod._select_primary_monitor(
        [
            {"left": 0, "top": 0, "width": 400, "height": 100},
            {"left": 0, "top": 0, "width": 200, "height": 100, "is_primary": False},
            {"left": 200, "top": 0, "width": 200, "height": 100, "is_primary": True},
        ]
    )
    assert picked["left"] == 200


@pytest.mark.parametrize("fail_mode", ["exception", "falsy"])
def test_cli_aborts_when_f12_registration_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_mode: str
) -> None:
    """CLI must refuse to run the macro if F12 emergency stop hotkey cannot be registered."""
    macro_path = tmp_path / "safe.swm"
    save_package(
        Macro(name="CliSafe", per_row=[ActionItem(type="wait", seconds=0.0)]),
        str(macro_path),
    )

    stopped = []
    ran_macro = []

    class _FailingHotkeys:
        def start(self) -> None:
            pass

        def register_hotkey(self, *_a: object, **_kw: object) -> int:
            if fail_mode == "exception":
                raise RuntimeError("F12 already in use")
            return 0

        def stop(self) -> None:
            stopped.append(True)

    monkeypatch.setattr(cli_mod, "GlobalHotkeyManager", _FailingHotkeys)
    monkeypatch.setattr(cli_mod, "run_macro", lambda *_a, **_kw: ran_macro.append(True))
    monkeypatch.setattr(cli_mod.sys, "argv", ["stepwise-cli", "run", str(macro_path), "--countdown", "0"])

    with pytest.raises(SystemExit) as exc_info:
        cli_mod.main()

    assert exc_info.value.code == 1
    assert ran_macro == []
    assert stopped == [True]


def test_wait_image_gone_all_monitors_capture_error_and_failure_screenshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot
) -> None:
    """Regionless wait_image_gone and failure screenshots scan all monitors (monitor_index=0)."""
    patch_bgra = _make_textured_patch(101, h=30, w=50)
    tpl_path = tmp_path / "spinner.png"
    cv2.imwrite(str(tpl_path), patch_bgra)

    # Full virtual desktop (2 monitors side-by-side: primary 0..200, secondary 200..400)
    vdesk = np.full((120, 400, 4), 15, dtype=np.uint8)
    vdesk[40:70, 260:310] = patch_bgra  # Present ONLY on secondary monitor

    seen_calls: list[tuple[object, object]] = []

    def _fake_capture(region=None, check_black_screen=True, monitor_index=None):
        seen_calls.append((region, monitor_index))
        if monitor_index == 0:
            return vdesk
        return vdesk[:, :200].copy()  # Primary monitor alone does NOT contain the spinner

    monkeypatch.setattr(matcher_mod, "capture_screen", _fake_capture)

    # Regionless poll_until_disappears must see secondary monitor spinner and time out (no false success)
    with pytest.raises(StepFailure):
        matcher_mod.poll_until_disappears(
            str(tpl_path),
            timeout=0.12,
            confidence=0.95,
            poll_interval=0.05,
            region=None,
        )
    assert seen_calls and all(r is None and m == 0 for r, m in seen_calls)

    # ScreenUnavailableError must propagate and NEVER be treated as "image disappeared"
    monkeypatch.setattr(
        matcher_mod,
        "capture_screen",
        lambda **_kw: (_ for _ in ()).throw(ScreenUnavailableError("locked")),
    )
    with pytest.raises(ScreenUnavailableError):
        matcher_mod.poll_until_disappears(str(tpl_path), timeout=0.1, region=None)

    # find_image_on_screen(..., all_monitors=True) adjusts negative-X virtual desktop origin
    monkeypatch.setattr(
        matcher_mod,
        "capture_virtual_screen",
        lambda check_black_screen=True: (vdesk, -1920, -100),
    )
    match_res = matcher_mod.find_image_on_screen(str(tpl_path), confidence=0.95, all_monitors=True)
    assert match_res.found is True
    assert match_res.top_left_x == -1920 + 260
    assert match_res.top_left_y == -100 + 40
    assert match_res.center_x == -1920 + 260 + 25
    assert match_res.center_y == -100 + 40 + 15

    # save_failure_screenshot captures monitor_index=0 (all monitors)
    shot_calls: list[tuple[object, object]] = []

    def _fake_shot_capture(region=None, check_black_screen=True, monitor_index=None):
        shot_calls.append((check_black_screen, monitor_index))
        return vdesk

    monkeypatch.setattr(runner_mod, "capture_screen", _fake_shot_capture)
    shot_path = runner_mod.save_failure_screenshot(str(tmp_path), "run1", 2, "step1")
    assert shot_path and os.path.isfile(shot_path)
    assert shot_calls == [(False, 0)]

    # PropertiesPanel distinguishes regionless labels: All monitors vs Primary monitor
    lib_dir = tmp_path / "lib"
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False, "language": "ko", "theme": "dark"},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)
    win = MainWindow(library_dir=str(lib_dir))
    qtbot.addWidget(win)
    act_gone = ActionItem(type="wait_image_gone", image="images/spinner.png", region=None)
    act_click = ActionItem(type="click_image", image="images/spinner.png", region=None)
    win.prop_panel.set_action(act_gone)
    assert win.prop_panel.lbl_img_region.text() == Strings.IMG_REGION_ALL_MONITORS
    win.prop_panel.set_action(act_click)
    assert win.prop_panel.lbl_img_region.text() == Strings.IMG_REGION_FULL
    win._mark_saved()
    win.close()


def test_swm_only_save_dialogs_and_existing_json_ctrl_s_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot
) -> None:
    """First Save, Save As, and Export enforce .swm only; existing .json Ctrl+S keeps working."""
    lib_dir = tmp_path / "lib"
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False, "language": "ko", "theme": "dark"},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)
    win = MainWindow(library_dir=str(lib_dir))
    qtbot.addWidget(win)

    warnings: list[str] = []
    monkeypatch.setattr(
        "stepwise.ui.main_window.QMessageBox.warning",
        lambda _p, _t, msg, *_a, **_kw: warnings.append(msg),
    )

    # 1. First Save rejects .json
    bad_json = tmp_path / "first.json"
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(bad_json), "Stepwise Macro (*.swm)"),
        )
        assert win.save_current_macro() is False
    assert warnings[-1] == Strings.SWM_ONLY_SAVE_MSG
    assert not bad_json.exists()

    # 2. First Save auto-appends .swm when extension is omitted
    no_ext = lib_dir / "NoExtMacro"
    with monkeypatch.context() as mp:
        mp.setattr(
            "stepwise.ui.main_window.QFileDialog.getSaveFileName",
            lambda *_a, **_kw: (str(no_ext), "Stepwise Macro (*.swm)"),
        )
        assert win.save_current_macro() is True
    assert win._current_macro_path == f"{no_ext}.swm"
    assert os.path.isfile(f"{no_ext}.swm")

    # 2b. Auto-appending .swm onto an existing Foo.swm prompts overwrite; No preserves original bytes
    existing_foo = lib_dir / "ExistingFoo.swm"
    save_package(Macro(name="OriginalFoo"), str(existing_foo))
    orig_bytes = existing_foo.read_bytes()
    foo_no_ext = str(lib_dir / "ExistingFoo")
    overwrite_prompts: list[str] = []

    def _decline_overwrite(_p, _t, msg, *_a, **_kw):
        overwrite_prompts.append(msg)
        return QMessageBox.StandardButton.No

    # Test all 3 paths: first Save (unsaved macro), Save As, Export
    saved_path_backup = win._current_macro_path
    win._current_macro_path = None
    for fn in (win.save_current_macro, win.save_current_macro_as, win._export_macro_file):
        overwrite_prompts.clear()
        with monkeypatch.context() as mp:
            mp.setattr(
                "stepwise.ui.main_window.QFileDialog.getSaveFileName",
                lambda *_a, _p=foo_no_ext, **_kw: (_p, "Stepwise Macro (*.swm)"),
            )
            mp.setattr("stepwise.ui.main_window.QMessageBox.question", _decline_overwrite)
            assert fn() is False
        assert len(overwrite_prompts) == 1
        assert existing_foo.read_bytes() == orig_bytes
    win._current_macro_path = saved_path_backup

    # 3. Save As and Export both reject .json
    out_json = tmp_path / "blocked_out.json"
    for fn in (win.save_current_macro_as, win._export_macro_file):
        warnings.clear()
        with monkeypatch.context() as mp:
            mp.setattr(
                "stepwise.ui.main_window.QFileDialog.getSaveFileName",
                lambda *_a, _p=str(out_json), **_kw: (_p, "Stepwise Macro (*.swm)"),
            )
            assert fn() is False
        assert warnings == [Strings.SWM_ONLY_SAVE_MSG]
        assert not out_json.exists()

    # 4. Existing opened .json macro can still be saved via Ctrl+S
    existing_json = tmp_path / "legacy.json"
    save_package(Macro(name="LegacyJson", per_row=[ActionItem(type="wait", seconds=0.5)]), str(existing_json))
    win._mark_saved()
    win.load_macro_file(str(existing_json))
    win._current_macro.per_row[0].seconds = 1.5
    assert win.save_current_macro() is True
    win._mark_saved()
    win.close()


def test_f9_capture_padding_only_for_wait_image_gone_main_action(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot
) -> None:
    """F9 capture adds 40px clamped padding ONLY for wait_image_gone main action, 0px otherwise."""
    lib_dir = tmp_path / "lib"
    monkeypatch.setattr(
        "stepwise.ui.main_window.load_user_settings",
        lambda: {"auto_check_updates": False, "language": "ko", "theme": "dark"},
    )
    monkeypatch.setattr("stepwise.ui.main_window.save_user_settings", lambda *a, **kw: None)

    frame = np.full((300, 400, 4), 25, dtype=np.uint8)
    spinner = _make_textured_patch(202, h=30, w=50)
    frame[100:130, 120:170] = spinner

    # Direct CaptureOverlay padding & edge-clamping verification (including negative-X monitor)
    images_dir = tmp_path / "imgs"
    with patch("stepwise.ui.capture_overlay.capture_screen", return_value=frame):
        ov_padded = co_mod.CaptureOverlay(mode="region", images_dir=str(images_dir), region_padding=40)
        qtbot.addWidget(ov_padded)
        ov_padded._frame = frame
        ov_padded._dpr = 1.0
        ov_padded._phys_origin = (-1920, 0)
        captured: list[tuple[str, list[int]]] = []
        ov_padded.region_captured.connect(lambda p, r: captured.append((p, r)))

        # Interior capture: template stays 50x30, region expands by 40px on all sides
        ov_padded._save_region(QRect(120, 100, 50, 30))
        rel_path, reg = captured[-1]
        saved_tpl = cv2.imread(os.path.join(str(images_dir), os.path.basename(rel_path)), cv2.IMREAD_UNCHANGED)
        assert saved_tpl is not None and saved_tpl.shape[:2] == (30, 50)
        assert reg == [-1920 + 80, 60, 130, 110]

        # Near top-left edge (5, 10, 50, 30): clamps cleanly at 0 without crossing monitor boundary
        ov_padded._save_region(QRect(5, 10, 50, 30))
        _, edge_reg = captured[-1]
        assert edge_reg == [-1920, 0, 95, 80]
        ov_padded.close()

    # Padded region behavior in matcher: 1px and 40px shift keep waiting (no false success);
    # adjacent identical image inside padded region also keeps waiting -> timeout (fail-safe)
    tpl_file = os.path.join(str(images_dir), os.path.basename(captured[0][0]))
    padded_region = [80, 60, 130, 110]  # origin (0, 0) version of interior padded capture
    for dx, dy in ((1, 0), (40, 40)):
        shifted = np.full((300, 400, 4), 25, dtype=np.uint8)
        shifted[100 + dy : 130 + dy, 120 + dx : 170 + dx] = spinner
        rx, ry, rw, rh = padded_region
        crop = shifted[ry : ry + rh, rx : rx + rw]
        monkeypatch.setattr(matcher_mod, "capture_screen", lambda region=None, _c=crop: _c)
        with pytest.raises(StepFailure):
            matcher_mod.poll_until_disappears(
                tpl_file, timeout=0.08, confidence=0.95, poll_interval=0.05, region=padded_region
            )

    # MacroEditController passes region_padding=40 ONLY for wait_image_gone action (0 for click/guard/verify)
    win = MainWindow(library_dir=str(lib_dir))
    qtbot.addWidget(win)
    recorded_paddings: list[tuple[str, str, int]] = []

    class _SpyOverlay:
        region_captured = type("_Sig", (), {"connect": lambda self, fn: None})()
        capture_failed = type("_Sig", (), {"connect": lambda self, fn: None})()

        def __init__(self, mode: str = "pick", images_dir: str = "images", **kwargs: object) -> None:
            self._pad = int(kwargs.get("region_padding", 0))

        def show(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr("stepwise.ui.main_window.CaptureOverlay", _SpyOverlay)
    for act_type, target in (
        ("wait_image_gone", "action"),
        ("wait_image_gone", "guard"),
        ("wait_image_gone", "verify"),
        ("click_image", "action"),
        ("wait_image", "action"),
    ):
        act = ActionItem(type=act_type)
        win._current_macro = Macro(name="PadCheck", per_row=[act])
        win.action_tree.load_macro(win._current_macro)
        win.prop_panel.set_action(act)
        win._trigger_capture_overlay_for(target)
        recorded_paddings.append((act_type, target, win.overlay._pad))

    assert recorded_paddings == [
        ("wait_image_gone", "action", 40),
        ("wait_image_gone", "guard", 0),
        ("wait_image_gone", "verify", 0),
        ("click_image", "action", 0),
        ("wait_image", "action", 0),
    ]
    win._mark_saved()
    win.close()
