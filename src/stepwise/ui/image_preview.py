"""Reusable image thumbnail widget and full-size preview dialog."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from stepwise.ui.strings import Strings
from stepwise.ui.theme import get_theme_tokens


def resolve_preview_image_path(image_ref: str | None, package_dir: str | None) -> str:
    """Resolve an action/guard/verify image reference to a filesystem path."""
    ref = (image_ref or "").strip()
    if not ref:
        return ""
    if os.path.isabs(ref) or not package_dir:
        return ref
    return os.path.normpath(os.path.join(package_dir, ref))


class ImagePreviewDialog(QDialog):
    """Modal viewer displaying a captured template or failure screenshot at full detail."""

    def __init__(self, image_path: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image_path = image_path
        filename = os.path.basename(image_path)
        self.setWindowTitle(Strings.IMG_PREVIEW_DIALOG_TITLE.format(name=filename))
        self.resize(760, 560)

        t = get_theme_tokens()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        pixmap = QPixmap(image_path)
        w = pixmap.width() if not pixmap.isNull() else 0
        h = pixmap.height() if not pixmap.isNull() else 0

        self.lbl_info = QLabel(Strings.IMG_PREVIEW_SIZE_INFO.format(name=filename, w=w, h=h))
        self.lbl_info.setStyleSheet(f"color: {t['text_secondary']}; font-weight: 500;")
        layout.addWidget(self.lbl_info)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll.setStyleSheet(
            f"QScrollArea {{ background-color: {t['bg_base']}; border: 1px solid {t['border']}; border-radius: 6px; }}"
        )

        self.lbl_image = QLabel()
        self.lbl_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if not pixmap.isNull():
            # Cap extremely large 4K screenshots to comfortable fit while preserving sharp small templates
            if w > 1280 or h > 800:
                pixmap = pixmap.scaled(
                    1280,
                    800,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            self.lbl_image.setPixmap(pixmap)
        else:
            self.lbl_image.setText(Strings.IMG_PREVIEW_MISSING)
            self.lbl_image.setStyleSheet(f"color: {t['status_fail']};")
        scroll.setWidget(self.lbl_image)
        layout.addWidget(scroll, stretch=1)

        btn_row = QHBoxLayout()
        self.btn_open_ext = QPushButton(Strings.IMG_PREVIEW_OPEN_EXTERNAL)
        self.btn_open_ext.clicked.connect(self._open_external)
        btn_row.addWidget(self.btn_open_ext)
        btn_row.addStretch()

        self.btn_close = QPushButton(Strings.IMG_PREVIEW_CLOSE)
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        layout.addLayout(btn_row)

    def _open_external(self) -> None:
        if os.path.isfile(self._image_path):
            try:
                os.startfile(self._image_path)
            except OSError:
                pass


class ImageThumbnailLabel(QLabel):
    """Clickable thumbnail preview that hides when empty and opens ImagePreviewDialog on click."""

    def __init__(
        self,
        max_width: int = 240,
        max_height: int = 96,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._max_width = max_width
        self._max_height = max_height
        self._image_path: str | None = None
        self._pixel_size: tuple[int, int] | None = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setScaledContents(False)
        self.hide()

    @property
    def image_path(self) -> str | None:
        return self._image_path

    @property
    def pixel_size(self) -> tuple[int, int] | None:
        return self._pixel_size

    def set_image_path(self, path: str | None) -> bool:
        """Load and display thumbnail for ``path``. Returns True if a valid image loaded."""
        t = get_theme_tokens()
        resolved = (path or "").strip()
        if not resolved:
            self._image_path = None
            self._pixel_size = None
            self.clear()
            self.setToolTip("")
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.hide()
            return False

        if not os.path.isfile(resolved):
            self._image_path = None
            self._pixel_size = None
            self.setPixmap(QPixmap())
            self.setText(f"⚠ {Strings.IMG_PREVIEW_MISSING}")
            self.setToolTip(resolved)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.setStyleSheet(
                f"color: {t['status_fail']}; font-size: 11px; padding: 4px 6px; "
                f"border: 1px dashed {t['status_fail']}; border-radius: 4px;"
            )
            self.show()
            return False

        pix = QPixmap(resolved)
        if pix.isNull():
            self._image_path = None
            self._pixel_size = None
            self.setPixmap(QPixmap())
            self.setText(f"⚠ {Strings.IMG_PREVIEW_MISSING}")
            self.setToolTip(resolved)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.setStyleSheet(
                f"color: {t['status_fail']}; font-size: 11px; padding: 4px 6px; "
                f"border: 1px dashed {t['status_fail']}; border-radius: 4px;"
            )
            self.show()
            return False

        self._image_path = resolved
        self._pixel_size = (pix.width(), pix.height())
        scaled = pix.scaled(
            self._max_width,
            self._max_height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.setText("")
        self.setPixmap(scaled)
        self.setToolTip(
            Strings.IMG_PREVIEW_CLICK_TIP.format(w=pix.width(), h=pix.height())
        )
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            f"background-color: {t['bg_base']}; border: 1px solid {t['border']}; "
            "border-radius: 4px; padding: 4px;"
        )
        self.show()
        return True

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._image_path
            and os.path.isfile(self._image_path)
        ):
            dlg = ImagePreviewDialog(self._image_path, parent=self.window())
            dlg.exec()
            event.accept()
            return
        super().mousePressEvent(event)
