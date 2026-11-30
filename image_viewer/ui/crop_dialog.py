"""互動式圖片裁切對話框與裁切幾何計算工具。"""

from typing import Optional

from PIL import Image
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


def clamp_crop_box(
    box: tuple[int, int, int, int],
    image_size: tuple[int, int],
    aspect_ratio: Optional[float] = None,
) -> tuple[int, int, int, int]:
    """將裁切框 (x, y, w, h) 夾限在影像尺寸內，並依需要鎖定長寬比。"""
    img_w = max(1, int(image_size[0]))
    img_h = max(1, int(image_size[1]))
    x, y, w, h = (int(v) for v in box)
    x = max(0, min(x, img_w - 1))
    y = max(0, min(y, img_h - 1))
    w = max(1, min(w, img_w - x))
    h = max(1, min(h, img_h - y))

    if aspect_ratio is not None and aspect_ratio > 0:
        w, h = _fit_aspect_size(w, h, img_w - x, img_h - y, aspect_ratio)
    return (x, y, w, h)


def _fit_aspect_size(
    w: int,
    h: int,
    max_w: int,
    max_h: int,
    aspect_ratio: float,
) -> tuple[int, int]:
    """在最大可用寬高內計算最接近指定比例的整數寬高。"""
    target_h = max(1, int(round(w / aspect_ratio)))
    if target_h <= max_h:
        return max(1, min(w, max_w)), target_h
    clamped_h = max(1, max_h)
    target_w = max(1, min(max_w, int(round(clamped_h * aspect_ratio))))
    target_h = max(1, min(max_h, int(round(target_w / aspect_ratio))))
    return target_w, target_h


class CropCanvas(QWidget):
    """顯示縮放影像並支援拖曳邊角與平移裁切框的互動畫布。"""

    crop_changed = pyqtSignal(int, int, int, int)

    _HANDLES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")
    _HANDLE_CURSORS = {
        "nw": Qt.CursorShape.SizeFDiagCursor,
        "se": Qt.CursorShape.SizeFDiagCursor,
        "ne": Qt.CursorShape.SizeBDiagCursor,
        "sw": Qt.CursorShape.SizeBDiagCursor,
        "n": Qt.CursorShape.SizeVerCursor,
        "s": Qt.CursorShape.SizeVerCursor,
        "e": Qt.CursorShape.SizeHorCursor,
        "w": Qt.CursorShape.SizeHorCursor,
        "move": Qt.CursorShape.SizeAllCursor,
    }

    def __init__(self, pil_image: Image.Image, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 320)
        self.setMouseTracking(True)

        rgba = pil_image if pil_image.mode == "RGBA" else pil_image.convert("RGBA")
        try:
            qimg = QImage(
                rgba.tobytes("raw", "RGBA"),
                rgba.width,
                rgba.height,
                rgba.width * 4,
                QImage.Format.Format_RGBA8888,
            ).copy()
        finally:
            if rgba is not pil_image:
                rgba.close()

        self._pixmap = QPixmap.fromImage(qimg)
        self._img_w = max(1, pil_image.width)
        self._img_h = max(1, pil_image.height)
        self._aspect_ratio: Optional[float] = None
        self._box = self._default_box()

        self._drag_mode: Optional[str] = None
        self._drag_start_img = QPointF()
        self._drag_start_box = self._box

    def _default_box(self) -> tuple[int, int, int, int]:
        mx = self._img_w // 12 if self._img_w >= 48 else 0
        my = self._img_h // 12 if self._img_h >= 48 else 0
        return clamp_crop_box(
            (mx, my, max(1, self._img_w - 2 * mx), max(1, self._img_h - 2 * my)),
            (self._img_w, self._img_h),
            self._aspect_ratio,
        )

    def box(self) -> tuple[int, int, int, int]:
        return self._box

    def set_box(self, box: tuple[int, int, int, int]) -> None:
        clamped = clamp_crop_box(box, (self._img_w, self._img_h), self._aspect_ratio)
        if clamped != self._box:
            self._box = clamped
            self.update()
            self.crop_changed.emit(*clamped)

    def set_aspect_ratio(self, ratio: Optional[float]) -> None:
        self._aspect_ratio = ratio
        clamped = clamp_crop_box(self._box, (self._img_w, self._img_h), self._aspect_ratio)
        self._box = clamped
        self.update()
        self.crop_changed.emit(*clamped)

    def reset_box(self) -> None:
        self.set_box((0, 0, self._img_w, self._img_h))

    def _display_rect(self) -> QRectF:
        pad = 12.0
        avail_w = max(1.0, self.width() - 2 * pad)
        avail_h = max(1.0, self.height() - 2 * pad)
        scale = min(avail_w / self._img_w, avail_h / self._img_h)
        disp_w = self._img_w * scale
        disp_h = self._img_h * scale
        left = (self.width() - disp_w) / 2.0
        top = (self.height() - disp_h) / 2.0
        return QRectF(left, top, disp_w, disp_h)

    def _box_to_widget_rect(self, disp: QRectF) -> QRectF:
        x, y, w, h = self._box
        sx = disp.width() / self._img_w
        sy = disp.height() / self._img_h
        return QRectF(disp.x() + x * sx, disp.y() + y * sy, w * sx, h * sy)

    def _widget_to_image_point(self, pos: QPointF) -> QPointF:
        disp = self._display_rect()
        ix = (pos.x() - disp.x()) * self._img_w / max(1.0, disp.width())
        iy = (pos.y() - disp.y()) * self._img_h / max(1.0, disp.height())
        return QPointF(max(0.0, min(float(self._img_w), ix)), max(0.0, min(float(self._img_h), iy)))

    def _handle_points(self, rect: QRectF) -> dict[str, QPointF]:
        cx, cy = rect.center().x(), rect.center().y()
        return {
            "nw": QPointF(rect.left(), rect.top()),
            "n": QPointF(cx, rect.top()),
            "ne": QPointF(rect.right(), rect.top()),
            "e": QPointF(rect.right(), cy),
            "se": QPointF(rect.right(), rect.bottom()),
            "s": QPointF(cx, rect.bottom()),
            "sw": QPointF(rect.left(), rect.bottom()),
            "w": QPointF(rect.left(), cy),
        }

    def _hit_test(self, pos: QPointF) -> Optional[str]:
        sel = self._box_to_widget_rect(self._display_rect())
        for name, pt in self._handle_points(sel).items():
            if abs(pos.x() - pt.x()) <= 8.0 and abs(pos.y() - pt.y()) <= 8.0:
                return name
        if sel.contains(pos):
            return "move"
        return None

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#18191b"))

        disp = self._display_rect()
        painter.drawPixmap(disp.toRect(), self._pixmap)

        sel = self._box_to_widget_rect(disp)
        self._paint_dim_mask(painter, disp, sel)
        self._paint_selection_frame(painter, sel)

    def _paint_dim_mask(self, painter: QPainter, disp: QRectF, sel: QRectF) -> None:
        dim = QColor(0, 0, 0, 145)
        painter.fillRect(QRectF(disp.left(), disp.top(), disp.width(), max(0.0, sel.top() - disp.top())), dim)
        painter.fillRect(QRectF(disp.left(), sel.bottom(), disp.width(), max(0.0, disp.bottom() - sel.bottom())), dim)
        painter.fillRect(QRectF(disp.left(), sel.top(), max(0.0, sel.left() - disp.left()), sel.height()), dim)
        painter.fillRect(QRectF(sel.right(), sel.top(), max(0.0, disp.right() - sel.right()), sel.height()), dim)

    def _paint_selection_frame(self, painter: QPainter, sel: QRectF) -> None:
        # 三分線輔助網格
        grid_pen = QPen(QColor(255, 255, 255, 110), 1.0, Qt.PenStyle.DashLine)
        painter.setPen(grid_pen)
        for ratio in (1 / 3, 2 / 3):
            gx = sel.left() + sel.width() * ratio
            gy = sel.top() + sel.height() * ratio
            painter.drawLine(QPointF(gx, sel.top()), QPointF(gx, sel.bottom()))
            painter.drawLine(QPointF(sel.left(), gy), QPointF(sel.right(), gy))

        # 外框線與 8 個控制點
        painter.setPen(QPen(QColor("#3898ec"), 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(sel)
        painter.setBrush(QColor("#ffffff"))
        painter.setPen(QPen(QColor("#0078d7"), 1.5))
        for pt in self._handle_points(sel).values():
            painter.drawRect(QRectF(pt.x() - 4, pt.y() - 4, 8, 8))

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        hit = self._hit_test(pos)
        self._drag_start_img = self._widget_to_image_point(pos)
        self._drag_start_box = self._box
        self._drag_mode = hit or "new"

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if not self._drag_mode:
            hit = self._hit_test(pos)
            self.setCursor(self._HANDLE_CURSORS.get(hit, Qt.CursorShape.CrossCursor))
            return
        curr = self._widget_to_image_point(pos)
        self._apply_drag(curr)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_mode = None

    def _apply_drag(self, curr: QPointF) -> None:
        mode = self._drag_mode
        if mode == "move":
            self._drag_move(curr)
        elif mode == "new":
            self._drag_new(curr)
        elif mode:
            self._drag_resize(mode, curr)

    def _drag_move(self, curr: QPointF) -> None:
        bx, by, bw, bh = self._drag_start_box
        dx = int(round(curr.x() - self._drag_start_img.x()))
        dy = int(round(curr.y() - self._drag_start_img.y()))
        nx = max(0, min(bx + dx, self._img_w - bw))
        ny = max(0, min(by + dy, self._img_h - bh))
        self.set_box((nx, ny, bw, bh))

    def _drag_new(self, curr: QPointF) -> None:
        x1 = int(round(min(self._drag_start_img.x(), curr.x())))
        y1 = int(round(min(self._drag_start_img.y(), curr.y())))
        w = max(1, int(round(abs(curr.x() - self._drag_start_img.x()))))
        h = max(1, int(round(abs(curr.y() - self._drag_start_img.y()))))
        self.set_box((x1, y1, w, h))

    def _drag_resize(self, mode: str, curr: QPointF) -> None:
        bx, by, bw, bh = self._drag_start_box
        left, top, right, bottom = bx, by, bx + bw, by + bh
        ix, iy = int(round(curr.x())), int(round(curr.y()))
        if "w" in mode:
            left = min(ix, right - 1)
        if "e" in mode:
            right = max(ix, left + 1)
        if "n" in mode:
            top = min(iy, bottom - 1)
        if "s" in mode:
            bottom = max(iy, top + 1)
        self.set_box((left, top, max(1, right - left), max(1, bottom - top)))


class CropDialog(QDialog):
    """互動式圖片裁切對話框，支援比例鎖定與像素座標精調。"""

    def __init__(self, pil_image: Image.Image, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("裁切圖片")
        self.resize(760, 580)
        self._img_w = max(1, pil_image.width)
        self._img_h = max(1, pil_image.height)

        self.canvas = CropCanvas(pil_image, self)
        self.canvas.crop_changed.connect(self._on_canvas_crop_changed)

        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.addLayout(self._build_top_bar())
        root.addWidget(self.canvas, 1)

        root.addLayout(self._build_bottom_bar())
        self._on_canvas_crop_changed(*self.canvas.box())

    def _build_top_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.addWidget(QLabel("長寬比例:"))
        self.ratio_combo = QComboBox()
        ratios = [
            ("自由比例", None),
            ("原始比例", self._img_w / self._img_h),
            ("1:1 正方形", 1.0),
            ("4:3 標準", 4.0 / 3.0),
            ("3:2 相片", 3.0 / 2.0),
            ("16:9 寬螢幕", 16.0 / 9.0),
            ("9:16 直式", 9.0 / 16.0),
        ]
        for label, val in ratios:
            self.ratio_combo.addItem(label, val)
        self.ratio_combo.currentIndexChanged.connect(self._on_ratio_changed)
        bar.addWidget(self.ratio_combo)

        flip_btn = QPushButton("反轉比例")
        flip_btn.clicked.connect(self._flip_ratio)
        bar.addWidget(flip_btn)

        reset_btn = QPushButton("重設全圖")
        reset_btn.clicked.connect(self.canvas.reset_box)
        bar.addWidget(reset_btn)
        bar.addStretch()
        return bar

    def _build_bottom_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        self.x_spin = self._make_spin(0, self._img_w - 1)
        self.y_spin = self._make_spin(0, self._img_h - 1)
        self.w_spin = self._make_spin(1, self._img_w)
        self.h_spin = self._make_spin(1, self._img_h)
        for text, spin in (("X:", self.x_spin), ("Y:", self.y_spin), ("寬:", self.w_spin), ("高:", self.h_spin)):
            bar.addWidget(QLabel(text))
            bar.addWidget(spin)
        bar.addStretch()

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        bar.addWidget(cancel_btn)

        apply_btn = QPushButton("套用裁切")
        apply_btn.setObjectName("primaryBtn")
        apply_btn.clicked.connect(self.accept)
        bar.addWidget(apply_btn)
        return bar

    def _make_spin(self, minimum: int, maximum: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setFixedWidth(74)
        spin.valueChanged.connect(self._on_spin_changed)
        return spin

    def _on_ratio_changed(self) -> None:
        self.canvas.set_aspect_ratio(self.ratio_combo.currentData())

    def _flip_ratio(self) -> None:
        ratio = self.ratio_combo.currentData()
        if ratio is not None and ratio > 0:
            self.canvas.set_aspect_ratio(1.0 / ratio)

    def _on_canvas_crop_changed(self, x: int, y: int, w: int, h: int) -> None:
        spins = (self.x_spin, self.y_spin, self.w_spin, self.h_spin)
        for spin in spins:
            spin.blockSignals(True)
        self.x_spin.setValue(x)
        self.y_spin.setValue(y)
        self.w_spin.setValue(w)
        self.h_spin.setValue(h)
        for spin in spins:
            spin.blockSignals(False)

    def _on_spin_changed(self) -> None:
        self.canvas.set_box((
            self.x_spin.value(),
            self.y_spin.value(),
            self.w_spin.value(),
            self.h_spin.value(),
        ))

    def get_crop_box(self) -> Optional[tuple[int, int, int, int]]:
        """執行裁切對話框並回傳 PIL crop 用的 (x1, y1, x2, y2)；取消時回傳 None。"""
        if self.exec() != QDialog.DialogCode.Accepted:
            return None
        x, y, w, h = self.canvas.box()
        return (x, y, x + w, y + h)
