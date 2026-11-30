import logging
import traceback
from typing import Dict, List, Optional
from PIL import Image
from PIL.ImageQt import ImageQt

from PyQt6.QtWidgets import (
    QWidget, QDialog, QSpinBox, QCheckBox, QFormLayout, QVBoxLayout,
    QDialogButtonBox, QLabel, QSlider, QSizePolicy, QPushButton,
)
from PyQt6.QtGui import (
    QPainter, QPen, QColor, QFont, QPixmap, QBrush, QPainterPath
)
from PyQt6.QtCore import Qt, QSize, QRectF, QPoint, pyqtSignal

from image_viewer.config import Config, LANCZOS_RESAMPLE


class ResettableSlider(QSlider):
    """支援左鍵雙擊重設回預設值的水平滑桿。"""

    reset_requested = pyqtSignal()

    def __init__(
        self,
        orientation: Qt.Orientation,
        default_value: int = 0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(orientation, parent)
        self.default_value = default_value

    def mouseDoubleClickEvent(self, event) -> None:
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
            self.setValue(self.default_value)
            self.reset_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class CollapsibleSection(QWidget):
    """可點擊標題展開／收合的容器區塊，支援顯示狀態提示標籤。"""

    toggled = pyqtSignal(bool)

    def __init__(
        self,
        title: str,
        expanded: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._base_title = title
        self._badge_text = ""
        self._expanded: Optional[bool] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self.header_button = QPushButton()
        self.header_button.setObjectName("collapsibleHeader")
        self.header_button.setCheckable(True)
        self.header_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_button.toggled.connect(self.set_expanded)
        root.addWidget(self.header_button)

        self.content_widget = QWidget()
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(8)
        root.addWidget(self.content_widget)

        self.set_expanded(expanded)

    def _refresh_header_text(self) -> None:
        arrow = "▾" if self.is_expanded() else "▸"
        suffix = f" · {self._badge_text}" if self._badge_text else ""
        self.header_button.setText(f"{arrow} {self._base_title}{suffix}")

    def is_expanded(self) -> bool:
        return self.header_button.isChecked()

    def set_expanded(self, expanded: bool) -> None:
        flag = bool(expanded)
        prev = self._expanded
        self._expanded = flag
        if self.header_button.isChecked() != flag:
            self.header_button.blockSignals(True)
            self.header_button.setChecked(flag)
            self.header_button.blockSignals(False)
        self.content_widget.setVisible(flag)
        self._refresh_header_text()
        if prev is not None and prev != flag:
            self.toggled.emit(flag)

    def set_badge_text(self, text: str) -> None:
        self._badge_text = text.strip()
        self._refresh_header_text()

    def add_widget(self, widget: QWidget) -> None:
        self.content_layout.addWidget(widget)


class HistogramWidget(QWidget):
    """繪製柔化曲線與 99% 百分位抗尖峰縮放的直方圖元件。"""

    def __init__(self, config: Config, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.config = config
        self.setMinimumHeight(88)
        self.setMaximumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.hist_data: Dict[str, List[int]] = {'r': [], 'g': [], 'b': [], 'lum': []}
        self.max_val = 1
        self.scale_max = 1

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0.5, 0.5, max(1.0, self.width() - 1.0), max(1.0, self.height() - 1.0))
        painter.setBrush(QColor("#1b1d21"))
        painter.setPen(QPen(QColor("#343740"), 1.0))
        painter.drawRoundedRect(rect, 6.0, 6.0)

        w, h = float(self.width()), float(self.height())
        self._draw_grid(painter, w, h)
        if not self.hist_data or self.scale_max <= 0:
            painter.end()
            return

        channels = [
            ('r', QColor(235, 87, 87, 170), QColor(235, 87, 87, 55)),
            ('g', QColor(72, 199, 116, 170), QColor(72, 199, 116, 55)),
            ('b', QColor(66, 153, 225, 170), QColor(66, 153, 225, 55)),
            ('lum', QColor(225, 228, 234, 210), QColor(225, 228, 234, 70)),
        ]
        for key, stroke, fill in channels:
            values = self.hist_data.get(key)
            if values and any(values):
                self._draw_channel_curve(painter, values, w, h, stroke, fill)
        painter.end()

    @staticmethod
    def _draw_grid(painter: QPainter, w: float, h: float) -> None:
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1.0, Qt.PenStyle.DotLine))
        for ratio in (0.25, 0.5, 0.75):
            x = w * ratio
            painter.drawLine(int(round(x)), 4, int(round(x)), int(h - 4))
        painter.drawLine(4, int(h * 0.5), int(w - 4), int(h * 0.5))

    def _draw_channel_curve(
        self,
        painter: QPainter,
        values: List[int],
        w: float,
        h: float,
        stroke: QColor,
        fill: QColor,
    ) -> None:
        pad_x, pad_y = 4.0, 6.0
        usable_w = max(1.0, w - 2 * pad_x)
        usable_h = max(1.0, h - 2 * pad_y)
        bottom = h - pad_y
        step = usable_w / 255.0

        fill_path = QPainterPath()
        line_path = QPainterPath()
        fill_path.moveTo(pad_x, bottom)
        for idx, val in enumerate(values[:256]):
            x = pad_x + idx * step
            norm = min(1.0, val / float(self.scale_max))
            y = bottom - norm * usable_h
            if idx == 0:
                line_path.moveTo(x, y)
            else:
                line_path.lineTo(x, y)
            fill_path.lineTo(x, y)
        fill_path.lineTo(pad_x + usable_w, bottom)
        fill_path.closeSubpath()

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawPath(fill_path)
        painter.setPen(QPen(stroke, 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line_path)

    def update_histogram(self, image: Optional[Image.Image]) -> None:
        """更新直方圖數據（採 NumPy 計算與 99% 百分位上限縮放）。"""
        if image is None:
            self.hist_data = {k: [0] * 256 for k in ('r', 'g', 'b', 'lum')}
            self.max_val = 1
            self.scale_max = 1
        else:
            try:
                self._compute_from_image(image)
            except Exception as e:
                logging.error(f"更新直方圖時出錯: {e}")
                self.hist_data = {k: [0] * 256 for k in ('r', 'g', 'b', 'lum')}
                self.max_val = 1
                self.scale_max = 1
        self.update()

    def _compute_from_image(self, image: Image.Image) -> None:
        import numpy as np

        img_for_hist = image.copy() if image.mode in ('RGB', 'L') else image.convert('RGB')
        try:
            img_for_hist.thumbnail((256, 256), Image.Resampling.NEAREST)
            arr = np.array(img_for_hist)
        finally:
            img_for_hist.close()

        if arr.ndim == 2:
            lum_hist, _ = np.histogram(arr.flatten(), bins=256, range=(0, 256))
            self.hist_data = {'r': [0] * 256, 'g': [0] * 256, 'b': [0] * 256, 'lum': lum_hist.tolist()}
            all_vals = lum_hist
        else:
            r_hist, _ = np.histogram(arr[:, :, 0].flatten(), bins=256, range=(0, 256))
            g_hist, _ = np.histogram(arr[:, :, 1].flatten(), bins=256, range=(0, 256))
            b_hist, _ = np.histogram(arr[:, :, 2].flatten(), bins=256, range=(0, 256))
            lum_arr = (0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]).astype(np.uint8)
            lum_hist, _ = np.histogram(lum_arr.flatten(), bins=256, range=(0, 256))
            self.hist_data = {
                'r': r_hist.tolist(), 'g': g_hist.tolist(), 'b': b_hist.tolist(), 'lum': lum_hist.tolist(),
            }
            all_vals = np.concatenate([r_hist, g_hist, b_hist, lum_hist])

        self.max_val = max(1, int(all_vals.max()))
        non_zero = all_vals[all_vals > 0]
        if len(non_zero) >= 8:
            p99 = int(np.percentile(non_zero, 99))
            self.scale_max = max(1, p99)
        else:
            self.scale_max = self.max_val


class ResizeDialog(QDialog):
    def __init__(self, original_size: QSize, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("調整尺寸")
        self.original_width, self.original_height = original_size.width(), original_size.height()
        self.aspect_ratio = self.original_width / self.original_height if self.original_height > 0 else 1.0
        layout, form_layout = QVBoxLayout(self), QFormLayout()
        self.width_spinbox, self.height_spinbox = QSpinBox(), QSpinBox()
        self.width_spinbox.setRange(1, 16000)
        self.width_spinbox.setValue(self.original_width)
        self.height_spinbox.setRange(1, 16000)
        self.height_spinbox.setValue(self.original_height)
        self.aspect_ratio_checkbox = QCheckBox("維持長寬比")
        self.aspect_ratio_checkbox.setChecked(True)
        form_layout.addRow("寬度 (px):", self.width_spinbox)
        form_layout.addRow("高度 (px):", self.height_spinbox)
        layout.addLayout(form_layout)
        layout.addWidget(self.aspect_ratio_checkbox)
        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)
        self.width_spinbox.valueChanged.connect(self.on_width_changed)
        self.height_spinbox.valueChanged.connect(self.on_height_changed)

    def on_width_changed(self, new_width: int):
        if self.aspect_ratio_checkbox.isChecked():
            is_blocked = self.height_spinbox.signalsBlocked()
            self.height_spinbox.blockSignals(True)
            new_height = int(new_width / self.aspect_ratio) if self.aspect_ratio != 0 else 1
            self.height_spinbox.setValue(max(1, new_height))
            self.height_spinbox.blockSignals(is_blocked)

    def on_height_changed(self, new_height: int):
        if self.aspect_ratio_checkbox.isChecked():
            is_blocked = self.width_spinbox.signalsBlocked()
            self.width_spinbox.blockSignals(True)
            new_width = int(new_height * self.aspect_ratio)
            self.width_spinbox.setValue(max(1, new_width))
            self.width_spinbox.blockSignals(is_blocked)

    def get_dimensions(self) -> Optional[QSize]:
        return QSize(self.width_spinbox.value(), self.height_spinbox.value()
                     ) if self.exec() == QDialog.DialogCode.Accepted else None


class MagnifierWindow(QDialog):
    # 注意：這裡原本依賴 ImageEditorWindow 作為 parent，但為了避免循環依賴，我們將依賴抽象化
    # 實際上 parent 是 QWidget，但需要 access config 和 image_label 以及 image
    # 我們可以傳遞 config 和必要的參數

    def __init__(self, parent: QWidget, config: Config):
        super().__init__(parent)
        self.config = config

        self.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self.setFixedSize(self.config.MAGNIFIER_SIZE, self.config.MAGNIFIER_SIZE)

        self.magnifier_label = QLabel(self)
        self.magnifier_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.magnifier_label.setStyleSheet("background-color: transparent;")
        self.magnifier_label.setFixedSize(self.config.MAGNIFIER_SIZE, self.config.MAGNIFIER_SIZE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.magnifier_label)

        self._source_image: Optional[Image.Image] = None
        self._main_image_display_scale: float = 1.0
        self._magnifier_factor: float = self.config.MAGNIFIER_DEFAULT_FACTOR

    def set_magnifier_params(self, source_image: Image.Image, main_image_display_scale: float, magnifier_factor: float):
        self._source_image = source_image
        self._main_image_display_scale = main_image_display_scale
        self._magnifier_factor = magnifier_factor
        self.magnifier_label.clear()

    def update_magnified_view(self, cursor_pos_on_label: QPoint, main_label_size: QSize, main_label_pixmap: QPixmap):
        if self._source_image is None or self._main_image_display_scale <= 0:
            return

        if not main_label_pixmap or main_label_pixmap.isNull():
            return

        magnifier_w, magnifier_h = self.width(), self.height()
        sample_w = int(magnifier_w / self._magnifier_factor)
        sample_h = int(magnifier_h / self._magnifier_factor)
        if sample_w <= 0 or sample_h <= 0:
            return

        pixmap_size = main_label_pixmap.size()
        scaled_pixmap_size = pixmap_size.scaled(main_label_size, Qt.AspectRatioMode.KeepAspectRatio)

        offset_x = (main_label_size.width() - scaled_pixmap_size.width()) / 2
        offset_y = (main_label_size.height() - scaled_pixmap_size.height()) / 2

        adjusted_x = cursor_pos_on_label.x() - offset_x
        adjusted_y = cursor_pos_on_label.y() - offset_y

        pil_x = int(adjusted_x / scaled_pixmap_size.width() * self._source_image.width)
        pil_y = int(adjusted_y / scaled_pixmap_size.height() * self._source_image.height)

        pil_x = max(0, min(pil_x, self._source_image.width - 1))
        pil_y = max(0, min(pil_y, self._source_image.height - 1))

        left = max(0, min(pil_x - sample_w // 2, self._source_image.width - sample_w))
        top = max(0, min(pil_y - sample_h // 2, self._source_image.height - sample_h))
        right = left + sample_w
        bottom = top + sample_h

        cropped_image: Optional[Image.Image] = None
        magnified_pil: Optional[Image.Image] = None
        try:
            cropped_image = self._source_image.crop((left, top, right, bottom))
            magnified_pil = cropped_image.resize((magnifier_w, magnifier_h), LANCZOS_RESAMPLE)

            qimage = ImageQt(magnified_pil.convert('RGBA'))
            pixmap = QPixmap.fromImage(qimage)

            circular_pixmap = self._create_circular_pixmap(pixmap, magnifier_w)
            self.magnifier_label.setPixmap(circular_pixmap)

        except Exception as e:
            logging.error(f"更新放大鏡時出錯: {e}\n{traceback.format_exc()}")
        finally:
            if cropped_image:
                try:
                    cropped_image.close()
                except Exception as e_close:
                    logging.warning(f"關閉 cropped_image 出錯: {e_close}")
            if magnified_pil:
                try:
                    magnified_pil.close()
                except Exception as e_close:
                    logging.warning(f"關閉 magnified_pil 出錯: {e_close}")

    def _create_circular_pixmap(self, source_pixmap: QPixmap, size: int) -> QPixmap:
        """創建帶平滑邊緣、邊框、背景、十字線和倍率文字的圓形 QPixmap"""
        target = QPixmap(size, size)
        target.fill(Qt.GlobalColor.transparent)

        painter = QPainter(target)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

            margin = 1
            content_rect_f = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(0, 0, 0, 180)))
            painter.drawEllipse(content_rect_f)

            path = QPainterPath()
            path.addEllipse(content_rect_f)
            painter.setClipPath(path)

            source_rect = QRectF(source_pixmap.rect())
            painter.drawPixmap(content_rect_f, source_pixmap, source_rect)

            center_x = size / 2
            center_y = size / 2
            crosshair_size = 10

            pen = QPen(QColor(255, 255, 255, 200), 1)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)

            painter.drawLine(int(center_x), int(center_y - crosshair_size),
                             int(center_x), int(center_y + crosshair_size))
            painter.drawLine(int(center_x - crosshair_size), int(center_y),
                             int(center_x + crosshair_size), int(center_y))

            painter.setPen(QPen(QColor(255, 0, 0, 200), 2))
            painter.drawPoint(int(center_x), int(center_y))

            painter.setClipping(False)

            pen = QPen(QColor("#0078d7"), 2)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(content_rect_f)

            painter.setClipping(False)
            painter.setPen(QPen(QColor(255, 255, 255, 255)))

            font = QFont("Arial", 10, QFont.Weight.Bold)
            painter.setFont(font)

            text = f"{self._magnifier_factor:.1f}x"
            text_rect = QRectF(0, size - 20, size, 20)
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, text)

        finally:
            painter.end()
        return target
