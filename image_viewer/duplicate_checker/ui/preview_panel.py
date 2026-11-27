"""圖片預覽面板 — EXIF 校正單張預覽與組內並排比對。"""

from datetime import datetime
from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps
from PIL.ImageQt import ImageQt
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from image_viewer.config import Config
from image_viewer.core.image_ops import validate_image_dimensions
from image_viewer.duplicate_checker.core.utils import format_size
from image_viewer.ui.comparison_view import ComparisonView


def _load_pil_for_preview(filepath: Path, max_pixels: int) -> Optional[Image.Image]:
    """開啟圖片、驗證像素上限並依 EXIF 校正方向。"""
    with Image.open(filepath) as source:
        validate_image_dimensions(source, max_pixels)
        oriented = ImageOps.exif_transpose(source)
        try:
            return oriented.convert("RGBA")
        finally:
            if oriented is not source:
                oriented.close()


class PreviewPanel(QWidget):
    """圖片預覽面板，整合單圖詳情與組內同步並排比對。"""

    open_in_explorer_requested = pyqtSignal(str)
    open_in_viewer_requested = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._current_path: str = ""
        self._original_pixmap = QPixmap()
        self._max_pixels = Config.DEFAULT_CONFIG["MAX_IMAGE_PIXELS"]
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 12, 8, 8)
        layout.setSpacing(8)

        title = QLabel("圖片預覽與比對")
        title.setObjectName("titleLabel")
        layout.addWidget(title)

        self._tabs = QTabWidget()

        # === Tab 1: 單張預覽 ===
        single_tab = QWidget()
        single_layout = QVBoxLayout(single_tab)
        single_layout.setContentsMargins(6, 6, 6, 6)
        single_layout.setSpacing(8)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("scrollArea")
        self._scroll.setWidgetResizable(True)
        self._scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._image_label = QLabel("選擇圖片以預覽")
        self._image_label.setObjectName("imageLabel")
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._image_label.setMinimumHeight(200)
        self._scroll.setWidget(self._image_label)
        single_layout.addWidget(self._scroll, 1)

        self._info_card = QFrame()
        self._info_card.setObjectName("infoCard")
        info_layout = QVBoxLayout(self._info_card)
        info_layout.setContentsMargins(10, 10, 10, 10)
        info_layout.setSpacing(8)

        self._info_label = QLabel("")
        self._info_label.setObjectName("statsLabel")
        self._info_label.setWordWrap(True)
        self._info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_layout.addWidget(self._info_label)

        action_row = QHBoxLayout()
        self._open_explorer_btn = QPushButton("開啟所在資料夾")
        self._open_explorer_btn.setObjectName("secondaryBtn")
        self._open_explorer_btn.clicked.connect(
            lambda: self._current_path and self.open_in_explorer_requested.emit(self._current_path)
        )
        self._open_viewer_btn = QPushButton("送至主視窗編輯")
        self._open_viewer_btn.setObjectName("secondaryBtn")
        self._open_viewer_btn.clicked.connect(
            lambda: self._current_path and self.open_in_viewer_requested.emit(self._current_path)
        )
        action_row.addWidget(self._open_explorer_btn)
        action_row.addWidget(self._open_viewer_btn)
        info_layout.addLayout(action_row)

        self._info_card.hide()
        single_layout.addWidget(self._info_card)
        self._tabs.addTab(single_tab, "單張預覽")

        # === Tab 2: 組內並排比對 ===
        self._comparison_view = ComparisonView()
        # 隱藏不屬於重複檢查器語境的兩顆按鈕（「選擇參考圖片」、「恢復原圖參考」）
        for btn in self._comparison_view.findChildren(QPushButton):
            if btn.text() in ("選擇參考圖片", "恢復原圖參考"):
                btn.hide()
        self._comparison_view.left_label.setText("群組建議保留（唯讀）")
        self._comparison_view.right_label.setText("目前選取圖片")
        self._tabs.addTab(self._comparison_view, "組內並排比對")

        layout.addWidget(self._tabs, 1)

    def show_image(self, filepath: str) -> None:
        """顯示指定路徑的圖片（含 EXIF 方向校正）。"""
        self._current_path = filepath
        path = Path(filepath)

        if not path.exists():
            self._image_label.setPixmap(QPixmap())
            self._image_label.setText("檔案不存在")
            self._info_card.hide()
            return

        try:
            pil_img = _load_pil_for_preview(path, self._max_pixels)
        except Exception as error:
            self._image_label.setPixmap(QPixmap())
            self._image_label.setText(f"無法載入圖片: {error}")
            self._info_card.hide()
            return

        try:
            assert pil_img is not None
            self._original_pixmap = QPixmap.fromImage(ImageQt(pil_img).copy())
            img_w, img_h = pil_img.width, pil_img.height
        finally:
            if pil_img is not None:
                pil_img.close()

        self._update_preview()

        try:
            stat = path.stat()
            mod_time = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            self._info_label.setText(
                f"<b>檔案名稱：</b>{path.name}<br>"
                f"<b>所在路徑：</b>{path.parent}<br>"
                f"<b>圖片尺寸：</b>{img_w} × {img_h} 像素<br>"
                f"<b>檔案大小：</b>{format_size(stat.st_size)}<br>"
                f"<b>修改日期：</b>{mod_time}"
            )
        except Exception:
            self._info_label.setText(path.name)
        self._info_card.show()

    def show_comparison(self, best_path: str, selected_path: str) -> None:
        """於並排比對頁籤顯示群組建議保留圖與選取圖。"""
        for side_path, viewport, label, prefix in (
            (best_path, self._comparison_view.left, self._comparison_view.left_label, "建議保留"),
            (selected_path, self._comparison_view.right, self._comparison_view.right_label, "目前選取"),
        ):
            p = Path(side_path)
            if not p.exists():
                viewport.set_image(None)
                label.setText(f"{prefix} · 檔案不存在")
                continue
            try:
                img = _load_pil_for_preview(p, self._max_pixels)
                try:
                    assert img is not None
                    viewport.set_image(img)
                    label.setText(f"{prefix} · {p.name} · {img.width}×{img.height}")
                finally:
                    if img is not None:
                        img.close()
            except Exception as error:
                viewport.set_image(None)
                label.setText(f"{prefix} · 載入失敗: {error}")

    def focus_comparison_tab(self) -> None:
        self._tabs.setCurrentIndex(1)

    def _update_preview(self) -> None:
        if self._original_pixmap.isNull():
            return
        viewport_size = self._scroll.viewport().size()
        w = max(10, viewport_size.width() - 4)
        h = max(10, viewport_size.height() - 4)
        scaled = self._original_pixmap.scaled(
            w, h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._image_label.setPixmap(scaled)

    def clear(self) -> None:
        """清除預覽與比對狀態。"""
        self._image_label.clear()
        self._image_label.setText("選擇圖片以預覽")
        self._info_label.setText("")
        self._info_card.hide()
        self._current_path = ""
        self._original_pixmap = QPixmap()
        self._comparison_view.left.set_image(None)
        self._comparison_view.right.set_image(None)
        self._comparison_view.left_label.setText("群組建議保留（唯讀）")
        self._comparison_view.right_label.setText("目前選取圖片")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_preview()
