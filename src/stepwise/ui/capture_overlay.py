"""Full-screen capture overlay for Pick (F8), Region Capture (F9), and UI Element Picker (Ctrl+F8).

Displays a frozen snapshot of the screen to allow precise coordinate picking,
region dragging, or live UI element inspection without accidentally clicking the target app.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
import uuid
from math import ceil, floor
from typing import Any

import cv2
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QImage,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QScreen,
)
from PySide6.QtWidgets import QApplication, QWidget

from stepwise.services.screen import capture_screen
from stepwise.services.uia_win import UIElementInfo, inspect_element_at
from stepwise.ui.display_utils import match_qscreen_to_physical_monitor
from stepwise.ui.strings import Strings


class CaptureOverlay(QWidget):
    coords_picked = Signal(int, int)  # (x, y)
    region_captured = Signal(str, list)  # (saved_image_path, [x, y, w, h])
    element_picked = Signal(dict, int, int)  # (selector_dict, fallback_x, fallback_y)
    cancelled = Signal()
    capture_failed = Signal(str)
    _element_inspected = Signal(int, int, int, object)

    def __init__(
        self,
        mode: str = "pick",
        images_dir: str = "images",
        parent: QWidget | None = None,
        *,
        region_padding: int = 0,
    ) -> None:
        super().__init__(
            parent,
            Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint,
        )
        self.mode = mode  # "pick", "region", or "element"
        self.images_dir = images_dir
        self._region_padding = max(0, int(region_padding))
        if self.mode == "region":
            os.makedirs(self.images_dir, exist_ok=True)

        self._freeze_pixmap: QPixmap | None = None
        self._frame: Any = None
        self._dpr: float = 1.0
        self._start_pos: QPoint | None = None
        self._curr_pos: QPoint | None = None
        self._is_selecting = False
        self._hovered_element: UIElementInfo | None = None
        self._hovered_element_coords: tuple[int, int] | None = None
        self._last_inspect_ts: float = 0.0
        self._last_inspect_pt: tuple[int, int] = (-9999, -9999)

        self._screens: list[QScreen] = list(QApplication.screens())
        self._screen_index: int = 0
        self._active_screen: QScreen | None = None
        self._phys_origin: tuple[int, int] = (0, 0)
        self._monitor_index: int | None = None
        if len(self._screens) > 1:
            cursor_pos = QCursor.pos()
            for idx, scr in enumerate(self._screens):
                if scr.geometry().contains(cursor_pos):
                    self._screen_index = idx
                    break

        self._inspect_stop = threading.Event()
        self._inspect_wakeup = threading.Event()
        self._inspect_lock = threading.Lock()
        self._inspect_pending: tuple[int, int, int] | None = None
        self._inspect_epoch: int = 0
        self._inspect_thread: threading.Thread | None = None
        self._element_inspected.connect(
            self._on_element_inspected, Qt.ConnectionType.QueuedConnection
        )

        self._activate_screen(self._screen_index)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)

        if self.mode == "element":
            self._inspect_thread = threading.Thread(
                target=self._element_inspect_loop,
                daemon=True,
                name="StepwiseElementInspect",
            )
            self._inspect_thread.start()

    def _activate_screen(self, idx: int) -> None:
        if len(self._screens) > 1:
            self._screen_index = idx % len(self._screens)
            screen: QScreen | None = self._screens[self._screen_index]
            mon = match_qscreen_to_physical_monitor(screen)
            if mon is not None:
                self._phys_origin = (int(mon["left"]), int(mon["top"]))
                self._monitor_index = int(mon["index"])
            else:
                self._phys_origin = (0, 0)
                self._monitor_index = None
        else:
            self._screen_index = 0
            screen = QApplication.primaryScreen() or (
                self._screens[0] if self._screens else None
            )
            self._phys_origin = (0, 0)
            self._monitor_index = None

        self._active_screen = screen
        self._start_pos = None
        self._curr_pos = None
        self._is_selecting = False
        self._hovered_element = None
        self._hovered_element_coords = None
        with self._inspect_lock:
            self._inspect_epoch += 1
            self._inspect_pending = None

        self._capture_screen_freeze()
        if screen:
            self.setGeometry(screen.geometry())

    def _capture_screen_freeze(self) -> None:
        """Capture live screen before overlay appears so user works on a static image."""
        try:
            screen = self._active_screen or QApplication.primaryScreen()
            self._dpr = float(screen.devicePixelRatio()) if screen else 1.0
            if self._dpr <= 0:
                self._dpr = 1.0
            if self._monitor_index is None:
                frame_bgra = capture_screen(check_black_screen=False)
            else:
                try:
                    frame_bgra = capture_screen(
                        check_black_screen=False, monitor_index=self._monitor_index
                    )
                except TypeError:
                    frame_bgra = capture_screen(check_black_screen=False)
            h, w, ch = frame_bgra.shape
            bytes_per_line = ch * w
            qimg = QImage(frame_bgra.data, w, h, bytes_per_line, QImage.Format_ARGB32)
            qimg.setDevicePixelRatio(self._dpr)
            self._freeze_pixmap = QPixmap.fromImage(qimg)
            self._frame = frame_bgra
        except Exception:
            self._dpr = 1.0
            self._freeze_pixmap = None
            self._frame = None

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        if self._freeze_pixmap:
            painter.drawPixmap(0, 0, self._freeze_pixmap)

        # Dim overlay mask
        painter.fillRect(self.rect(), QColor(0, 0, 0, 80))

        ox, oy = getattr(self, "_phys_origin", (0, 0))

        # Draw drag selection rectangle
        if self.mode == "region" and self._start_pos and self._curr_pos:
            rect = QRect(self._start_pos, self._curr_pos).normalized()
            # Clear dimmed area inside rectangle
            if self._freeze_pixmap:
                painter.drawPixmap(rect, self._freeze_pixmap, self._physical_rect(rect))

            pen = QPen(QColor("#3b82f6"), 2, Qt.SolidLine)
            painter.setPen(pen)
            painter.drawRect(rect)

            # Draw coordinate badge in physical virtual-desktop pixels
            phys_x, phys_y, phys_w, phys_h = self._physical_rect(rect).getRect()
            info_text = f"{phys_w} x {phys_h} at ({phys_x + ox}, {phys_y + oy})"
            painter.setPen(Qt.white)
            painter.drawText(rect.x() + 5, max(15, rect.y() - 5), info_text)

        elif self.mode == "element" and self._hovered_element is not None:
            dpr = getattr(self, "_dpr", 1.0) or 1.0
            el_left, el_top, el_w, el_h = self._hovered_element.rect
            local_left = el_left - ox
            local_top = el_top - oy
            log_rect = QRect(
                int(round(local_left / dpr)),
                int(round(local_top / dpr)),
                max(8, int(round(el_w / dpr))),
                max(8, int(round(el_h / dpr))),
            )
            if self._freeze_pixmap:
                painter.drawPixmap(
                    log_rect, self._freeze_pixmap, QRect(local_left, local_top, el_w, el_h)
                )

            pen = QPen(QColor("#38bdf8"), 2, Qt.SolidLine)
            painter.setPen(pen)
            painter.setBrush(QColor(56, 189, 248, 35))
            painter.drawRect(log_rect)

            # Element info badge
            badge_text = self._hovered_element.summary_label()
            painter.setFont(QFont("Malgun Gothic", 10, QFont.Weight.Bold))
            badge_w = min(self.width() - 20, max(240, len(badge_text) * 8 + 24))
            badge_x = max(10, min(log_rect.x(), self.width() - badge_w - 10))
            badge_y = max(10, log_rect.y() - 28)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(15, 23, 42, 235))
            painter.drawRoundedRect(badge_x, badge_y, badge_w, 24, 4, 4)
            painter.setPen(QColor("#38bdf8"))
            painter.drawText(
                badge_x + 8,
                badge_y,
                badge_w - 16,
                24,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                badge_text,
            )

        self._paint_banner(painter)
        self._paint_monitor_badge(painter)

    def _paint_monitor_badge(self, painter: QPainter) -> None:
        if len(self._screens) <= 1:
            return
        text = Strings.CAPTURE_MONITOR_BADGE.format(
            idx=self._screen_index + 1,
            total=len(self._screens),
        )
        painter.setFont(QFont("Malgun Gothic", 10, QFont.Weight.Bold))
        metrics = painter.fontMetrics()
        badge_w = min(self.width() - 20, metrics.horizontalAdvance(text) + 24)
        badge_h = metrics.height() + 12
        badge_x = max(10, self.width() - badge_w - 20)
        badge_y = 24
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(15, 23, 42, 210))
        painter.drawRoundedRect(badge_x, badge_y, badge_w, badge_h, 8, 8)
        painter.setPen(QColor("#38bdf8"))
        painter.drawText(
            badge_x, badge_y, badge_w, badge_h, Qt.AlignmentFlag.AlignCenter, text
        )

    def banner_text(self) -> str:
        return {
            "pick": Strings.CAPTURE_BANNER_PICK,
            "region": Strings.CAPTURE_BANNER_REGION,
            "element": Strings.CAPTURE_BANNER_ELEMENT,
        }.get(self.mode, "")

    def _paint_banner(self, painter: QPainter) -> None:
        """Top-center instructions. Painted on the widget only: saved captures are
        cut from the frozen frame (self._frame), so the banner never appears in them."""
        text = self.banner_text()
        if not text:
            return
        painter.setFont(QFont("Malgun Gothic", 12, QFont.Weight.Bold))
        metrics = painter.fontMetrics()
        banner_w = min(self.width() - 20, metrics.horizontalAdvance(text) + 40)
        banner_h = metrics.height() + 18
        banner_x = (self.width() - banner_w) // 2
        banner_y = 24
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(15, 23, 42, 210))
        painter.drawRoundedRect(banner_x, banner_y, banner_w, banner_h, 12, 12)
        painter.setPen(QColor("#f8fafc"))
        painter.drawText(
            banner_x, banner_y, banner_w, banner_h, Qt.AlignmentFlag.AlignCenter, text
        )

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.LeftButton:
            dpr = getattr(self, "_dpr", 1.0) or 1.0
            ox, oy = getattr(self, "_phys_origin", (0, 0))
            x = ox + int(round(event.position().x() * dpr))
            y = oy + int(round(event.position().y() * dpr))
            if self.mode == "pick":
                self.coords_picked.emit(x, y)
                self.close()
            elif self.mode == "element":
                elem = self._hovered_element
                if elem is not None:
                    el_left, el_top, el_w, el_h = elem.rect
                    in_rect = el_left <= x <= el_left + el_w and el_top <= y <= el_top + el_h
                    hc = getattr(self, "_hovered_element_coords", None)
                    near_hover = hc is not None and (abs(x - hc[0]) + abs(y - hc[1]) <= 24)
                    if not (in_rect or near_hover):
                        elem = None
                if elem is None:
                    elem = inspect_element_at(x, y, exclude_self=True)
                if elem is not None:
                    tx, ty = elem.target_point()
                    self.element_picked.emit(elem.to_selector_dict(), tx, ty)
                else:
                    self.coords_picked.emit(x, y)
                self.close()
            elif self.mode == "region":
                self._start_pos = event.pos()
                self._curr_pos = event.pos()
                self._is_selecting = True
                self.update()

    def mouseMoveEvent(self, event: Any) -> None:
        if self.mode == "region" and self._is_selecting:
            self._curr_pos = event.pos()
            self.update()
        elif self.mode == "element":
            dpr = getattr(self, "_dpr", 1.0) or 1.0
            ox, oy = getattr(self, "_phys_origin", (0, 0))
            x = ox + int(round(event.position().x() * dpr))
            y = oy + int(round(event.position().y() * dpr))
            now = time.monotonic()
            lx, ly = self._last_inspect_pt
            if (now - self._last_inspect_ts) < 0.045 and abs(x - lx) + abs(y - ly) < 4:
                return
            self._last_inspect_ts = now
            self._last_inspect_pt = (x, y)
            with self._inspect_lock:
                self._inspect_pending = (x, y, self._inspect_epoch)
            self._inspect_wakeup.set()

    def _element_inspect_loop(self) -> None:
        ole32 = getattr(getattr(ctypes, "windll", None), "ole32", None)
        com_ok = False
        if ole32 is not None:
            try:
                hr = ole32.CoInitialize(None)
                com_ok = hr in (0, 1)
            except Exception:
                com_ok = False
        try:
            stop_ev = self._inspect_stop
            wake_ev = self._inspect_wakeup
            lock = self._inspect_lock
            while not stop_ev.is_set():
                wake_ev.wait(timeout=0.25)
                wake_ev.clear()
                if stop_ev.is_set():
                    break
                with lock:
                    pending = self._inspect_pending
                    self._inspect_pending = None
                if pending is None:
                    continue
                px, py, epoch = pending
                try:
                    elem = inspect_element_at(px, py, exclude_self=True)
                except Exception:
                    elem = None
                with lock:
                    current_epoch = self._inspect_epoch
                if stop_ev.is_set() or epoch != current_epoch:
                    continue
                try:
                    self._element_inspected.emit(px, py, epoch, elem)
                except RuntimeError:
                    break
        finally:
            if com_ok and ole32 is not None:
                try:
                    ole32.CoUninitialize()
                except Exception:
                    pass

    def _on_element_inspected(self, px: int, py: int, epoch: int, elem: Any) -> None:
        if self._inspect_stop.is_set() or epoch != self._inspect_epoch:
            return
        lx, ly = self._last_inspect_pt
        if lx != -9999 and (abs(px - lx) + abs(py - ly) > 24):
            return
        self._hovered_element = elem
        self._hovered_element_coords = (px, py)
        self.update()

    def mouseReleaseEvent(self, event: Any) -> None:
        if self.mode == "region" and self._is_selecting:
            self._is_selecting = False
            if self._start_pos and self._curr_pos:
                rect = QRect(self._start_pos, self._curr_pos).normalized()
                if rect.width() > 5 and rect.height() > 5:
                    self._save_region(rect)
            self.close()

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            self.close()
        elif event.key() == Qt.Key_Tab and len(self._screens) > 1:
            self._activate_screen(self._screen_index + 1)
            self.update()
            event.accept()

    def closeEvent(self, event: Any) -> None:
        self._inspect_stop.set()
        self._inspect_wakeup.set()
        thread = getattr(self, "_inspect_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.3)
        super().closeEvent(event)

    def _save_region(self, rect: QRect) -> None:
        if self._frame is None:
            return
        physical_rect = self._physical_rect(rect)
        x, y, w, h = physical_rect.getRect()
        if w <= 0 or h <= 0:
            return

        patch = self._frame[y : y + h, x : x + w]

        img_id = uuid.uuid4().hex
        filename = f"img_{img_id}.png"
        filepath = os.path.join(self.images_dir, filename)

        # Save patch
        ext = os.path.splitext(filepath)[1]
        try:
            ok, encoded = cv2.imencode(ext, patch)
            if not ok:
                raise OSError("The captured image could not be encoded.")
            with open(filepath, "wb") as f:
                f.write(encoded)
        except (OSError, cv2.error) as e:
            self.capture_failed.emit(str(e))
            return
        rel_path = f"images/{filename}"
        frame_h, frame_w = self._frame.shape[:2]
        pad = self._region_padding
        if pad > 0:
            rx1 = max(0, x - pad)
            ry1 = max(0, y - pad)
            rx2 = min(frame_w, x + w + pad)
            ry2 = min(frame_h, y + h + pad)
            reg_x, reg_y, reg_w, reg_h = rx1, ry1, rx2 - rx1, ry2 - ry1
        else:
            reg_x, reg_y, reg_w, reg_h = x, y, w, h
        ox, oy = getattr(self, "_phys_origin", (0, 0))
        self.region_captured.emit(rel_path, [reg_x + ox, reg_y + oy, reg_w, reg_h])

    def _physical_rect(self, rect: QRect) -> QRect:
        """Map a logical Qt rectangle to the captured frame's physical pixels."""
        if self._frame is None:
            return QRect()

        dpr = getattr(self, "_dpr", 1.0)
        frame_height, frame_width = self._frame.shape[:2]
        left = max(0, min(floor(rect.x() * dpr), frame_width))
        top = max(0, min(floor(rect.y() * dpr), frame_height))
        right = max(left, min(ceil((rect.x() + rect.width()) * dpr), frame_width))
        bottom = max(top, min(ceil((rect.y() + rect.height()) * dpr), frame_height))
        return QRect(left, top, right - left, bottom - top)
