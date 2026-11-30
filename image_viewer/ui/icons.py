"""統一的單色向量圖示引擎與應用程式圖示產生器。"""

from PyQt6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PyQt6.QtGui import (
    QColor, QIcon, QIconEngine, QImage, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap,
)
from PyQt6.QtWidgets import QApplication


class VectorIconEngine(QIconEngine):
    """依目前主題色繪製 24x24 單色線條向量圖示，支援啟用／停用與勾選狀態。"""

    def __init__(self, icon_name: str) -> None:
        super().__init__()
        self.icon_name = icon_name

    def clone(self):
        return VectorIconEngine(self.icon_name)

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        return self._render_pixmap(size, mode, state, 1.0)

    def scaledPixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State, scale: float) -> QPixmap:
        return self._render_pixmap(size, mode, state, scale)

    def _render_pixmap(
        self, size: QSize, mode: QIcon.Mode, state: QIcon.State, scale: float = 1.0
    ) -> QPixmap:
        width = max(0, size.width())
        height = max(0, size.height())
        if width == 0 or height == 0:
            return QPixmap()
        dpr = max(1.0, float(scale))
        pixel_w = max(1, int(round(width * dpr)))
        pixel_h = max(1, int(round(height * dpr)))
        image = QImage(pixel_w, pixel_h, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        image.setDevicePixelRatio(dpr)
        painter = QPainter(image)
        try:
            self.paint(painter, QRect(0, 0, width, height), mode, state)
        finally:
            painter.end()
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(dpr)
        return pixmap

    def paint(self, painter, rect, mode, state):
        if mode == QIcon.Mode.Disabled:
            color = QApplication.palette().color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText)
        elif state == QIcon.State.On:
            color = QApplication.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
        else:
            color = QApplication.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.ButtonText)
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            size = min(rect.width(), rect.height())
            if size <= 0:
                return
            dx = rect.x() + (rect.width() - size) / 2.0
            dy = rect.y() + (rect.height() - size) / 2.0
            painter.translate(dx, dy)
            painter.scale(size / 24.0, size / 24.0)
            pen = QPen(color, 1.75, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            self._draw_glyph(painter, color)
        finally:
            painter.restore()

    def _draw_glyph(self, painter: QPainter, color: QColor) -> None:
        drawers = {
            "document-open": self._draw_open,
            "document-save": self._draw_save,
            "document-save-as": self._draw_save,
            "application-exit": self._draw_close,
            "edit-undo": self._draw_undo,
            "edit-redo": self._draw_redo,
            "zoom-in": self._draw_zoom_in,
            "zoom-out": self._draw_zoom_out,
            "zoom-fit-best": self._draw_fit,
            "zoom-original": self._draw_magnifier,
            "view-compare": self._draw_compare,
            "go-previous": self._draw_prev,
            "go-next": self._draw_next,
            "object-rotate-left": self._draw_rotate_left,
            "object-rotate-right": self._draw_rotate_right,
            "object-flip-horizontal": self._draw_flip_h,
            "object-flip-vertical": self._draw_flip_v,
            "transform-scale": self._draw_resize,
            "preferences-desktop-theme": self._draw_theme,
            "system-search": self._draw_search,
            "help-about": self._draw_info,
            "folder-add": self._draw_folder_add,
            "folder-remove": self._draw_folder_remove,
            "trash": self._draw_trash,
            "folder-move": self._draw_folder_move,
            "eye": self._draw_eye,
            "crop": self._draw_crop,
            "fullscreen": self._draw_fullscreen,
            "info-hud": self._draw_info_hud,
            "batch-convert": self._draw_batch_convert,
            "panel-bottom": self._draw_panel_bottom,
            "panel-right": self._draw_panel_right,
        }
        drawer = drawers.get(self.icon_name)
        if drawer:
            drawer(painter, color)
        else:
            painter.drawRoundedRect(QRectF(4, 4, 16, 16), 2, 2)

    @staticmethod
    def _draw_open(p: QPainter, _c: QColor) -> None:
        path = QPainterPath()
        path.moveTo(3, 7)
        path.lineTo(3, 18)
        path.lineTo(21, 18)
        path.lineTo(21, 9)
        path.lineTo(12, 9)
        path.lineTo(10, 6)
        path.lineTo(4, 6)
        path.closeSubpath()
        p.drawPath(path)

    @staticmethod
    def _draw_save(p: QPainter, _c: QColor) -> None:
        p.drawRoundedRect(QRectF(4, 4, 16, 16), 2, 2)
        p.drawRect(QRectF(7, 4, 9, 5))
        p.drawRect(QRectF(7, 13, 10, 7))

    @staticmethod
    def _draw_close(p: QPainter, _c: QColor) -> None:
        p.drawLine(6, 6, 18, 18)
        p.drawLine(18, 6, 6, 18)

    @staticmethod
    def _draw_undo(p: QPainter, _c: QColor) -> None:
        path = QPainterPath()
        path.moveTo(9, 7)
        path.lineTo(4, 11)
        path.lineTo(9, 15)
        p.drawPath(path)
        arc = QPainterPath()
        arc.moveTo(4, 11)
        arc.lineTo(14, 11)
        arc.cubicTo(19, 11, 19, 18, 14, 18)
        arc.lineTo(8, 18)
        p.drawPath(arc)

    @staticmethod
    def _draw_redo(p: QPainter, _c: QColor) -> None:
        path = QPainterPath()
        path.moveTo(15, 7)
        path.lineTo(20, 11)
        path.lineTo(15, 15)
        p.drawPath(path)
        arc = QPainterPath()
        arc.moveTo(20, 11)
        arc.lineTo(10, 11)
        arc.cubicTo(5, 11, 5, 18, 10, 18)
        arc.lineTo(16, 18)
        p.drawPath(arc)

    @staticmethod
    def _draw_zoom_in(p: QPainter, _c: QColor) -> None:
        p.drawEllipse(QRectF(4, 4, 12, 12))
        p.drawLine(QPointF(14.5, 14.5), QPointF(20, 20))
        p.drawLine(10, 7, 10, 13)
        p.drawLine(7, 10, 13, 10)

    @staticmethod
    def _draw_zoom_out(p: QPainter, _c: QColor) -> None:
        p.drawEllipse(QRectF(4, 4, 12, 12))
        p.drawLine(QPointF(14.5, 14.5), QPointF(20, 20))
        p.drawLine(7, 10, 13, 10)

    @staticmethod
    def _draw_fit(p: QPainter, _c: QColor) -> None:
        p.drawRoundedRect(QRectF(6, 7, 12, 10), 1, 1)
        for sx, sy, dx, dy in [(3, 4, 3, 0), (3, 4, 0, 3), (21, 4, -3, 0), (21, 4, 0, 3),
                               (3, 20, 3, 0), (3, 20, 0, -3), (21, 20, -3, 0), (21, 20, 0, -3)]:
            p.drawLine(sx, sy, sx + dx, sy + dy)

    @staticmethod
    def _draw_magnifier(p: QPainter, _c: QColor) -> None:
        p.drawEllipse(QRectF(4, 4, 12, 12))
        p.drawLine(QPointF(14.5, 14.5), QPointF(20, 20))
        p.drawEllipse(QRectF(8, 8, 4, 4))

    @staticmethod
    def _draw_compare(p: QPainter, _c: QColor) -> None:
        p.drawRoundedRect(QRectF(2, 4, 8, 16), 1, 1)
        p.drawRoundedRect(QRectF(14, 4, 8, 16), 1, 1)
        p.drawLine(12, 3, 12, 21)

    @staticmethod
    def _draw_prev(p: QPainter, _c: QColor) -> None:
        p.drawLine(15, 5, 8, 12)
        p.drawLine(8, 12, 15, 19)

    @staticmethod
    def _draw_next(p: QPainter, _c: QColor) -> None:
        p.drawLine(9, 5, 16, 12)
        p.drawLine(16, 12, 9, 19)

    @staticmethod
    def _draw_rotate_left(p: QPainter, _c: QColor) -> None:
        p.drawArc(QRectF(5, 5, 14, 14), 45 * 16, 250 * 16)
        p.drawLine(7, 5, 4, 9)
        p.drawLine(4, 9, 9, 10)

    @staticmethod
    def _draw_rotate_right(p: QPainter, _c: QColor) -> None:
        p.drawArc(QRectF(5, 5, 14, 14), 135 * 16, -250 * 16)
        p.drawLine(17, 5, 20, 9)
        p.drawLine(20, 9, 15, 10)

    @staticmethod
    def _draw_flip_h(p: QPainter, c: QColor) -> None:
        p.drawLine(12, 3, 12, 21)
        left = QPainterPath()
        left.moveTo(9, 6)
        left.lineTo(3, 12)
        left.lineTo(9, 18)
        left.closeSubpath()
        p.drawPath(left)
        p.setBrush(c)
        right = QPainterPath()
        right.moveTo(15, 6)
        right.lineTo(21, 12)
        right.lineTo(15, 18)
        right.closeSubpath()
        p.drawPath(right)

    @staticmethod
    def _draw_flip_v(p: QPainter, c: QColor) -> None:
        p.drawLine(3, 12, 21, 12)
        top = QPainterPath()
        top.moveTo(6, 9)
        top.lineTo(12, 3)
        top.lineTo(18, 9)
        top.closeSubpath()
        p.drawPath(top)
        p.setBrush(c)
        bot = QPainterPath()
        bot.moveTo(6, 15)
        bot.lineTo(12, 21)
        bot.lineTo(18, 15)
        bot.closeSubpath()
        p.drawPath(bot)

    @staticmethod
    def _draw_resize(p: QPainter, _c: QColor) -> None:
        p.drawRoundedRect(QRectF(4, 4, 16, 16), 2, 2)
        p.drawLine(10, 14, 16, 8)
        p.drawLine(12, 8, 16, 8)
        p.drawLine(16, 8, 16, 12)

    @staticmethod
    def _draw_theme(p: QPainter, c: QColor) -> None:
        p.drawEllipse(QRectF(4, 4, 16, 16))
        p.setBrush(c)
        p.drawPie(QRectF(4, 4, 16, 16), 90 * 16, 180 * 16)

    @staticmethod
    def _draw_search(p: QPainter, _c: QColor) -> None:
        p.drawEllipse(QRectF(4, 4, 11, 11))
        p.drawLine(QPointF(13.5, 13.5), QPointF(20, 20))
        p.drawRoundedRect(QRectF(7, 7, 5, 5), 1, 1)

    @staticmethod
    def _draw_info(p: QPainter, _c: QColor) -> None:
        p.drawEllipse(QRectF(3, 3, 18, 18))
        p.drawLine(12, 11, 12, 17)
        p.drawPoint(12, 8)

    @staticmethod
    def _draw_folder_add(p: QPainter, _c: QColor) -> None:
        VectorIconEngine._draw_open(p, _c)
        p.drawLine(12, 11, 12, 16)
        p.drawLine(QPointF(9.5, 13.5), QPointF(14.5, 13.5))

    @staticmethod
    def _draw_folder_remove(p: QPainter, _c: QColor) -> None:
        VectorIconEngine._draw_open(p, _c)
        p.drawLine(QPointF(9.5, 13.5), QPointF(14.5, 13.5))

    @staticmethod
    def _draw_trash(p: QPainter, _c: QColor) -> None:
        p.drawLine(5, 7, 19, 7)
        p.drawLine(9, 4, 15, 4)
        p.drawRoundedRect(QRectF(7, 7, 10, 13), 1.5, 1.5)
        p.drawLine(10, 10, 10, 17)
        p.drawLine(14, 10, 14, 17)

    @staticmethod
    def _draw_folder_move(p: QPainter, _c: QColor) -> None:
        VectorIconEngine._draw_open(p, _c)
        p.drawLine(QPointF(9, 13.5), QPointF(15, 13.5))
        p.drawLine(QPointF(13, 11), QPointF(15.5, 13.5))
        p.drawLine(QPointF(13, 16), QPointF(15.5, 13.5))

    @staticmethod
    def _draw_eye(p: QPainter, c: QColor) -> None:
        path = QPainterPath()
        path.moveTo(2, 12)
        path.cubicTo(6, 6, 18, 6, 22, 12)
        path.cubicTo(18, 18, 6, 18, 2, 12)
        p.drawPath(path)
        p.setBrush(c)
        p.drawEllipse(QRectF(10, 10, 4, 4))

    @staticmethod
    def _draw_crop(p: QPainter, _c: QColor) -> None:
        p.drawLine(6, 3, 6, 18)
        p.drawLine(6, 18, 21, 18)
        p.drawLine(3, 6, 18, 6)
        p.drawLine(18, 6, 18, 21)

    @staticmethod
    def _draw_fullscreen(p: QPainter, _c: QColor) -> None:
        for sx, sy, dx, dy in [
            (4, 4, 5, 0), (4, 4, 0, 5),
            (20, 4, -5, 0), (20, 4, 0, 5),
            (4, 20, 5, 0), (4, 20, 0, -5),
            (20, 20, -5, 0), (20, 20, 0, -5),
        ]:
            p.drawLine(sx, sy, sx + dx, sy + dy)

    @staticmethod
    def _draw_info_hud(p: QPainter, _c: QColor) -> None:
        p.drawRoundedRect(QRectF(3, 4, 18, 16), 2.5, 2.5)
        p.drawLine(12, 11, 12, 16)
        p.drawPoint(12, 8)

    @staticmethod
    def _draw_batch_convert(p: QPainter, _c: QColor) -> None:
        p.drawRoundedRect(QRectF(3, 7, 12, 13), 1.5, 1.5)
        p.drawRoundedRect(QRectF(9, 4, 12, 13), 1.5, 1.5)
        p.drawLine(13, 10, 17, 10)
        p.drawLine(15, 8, 17, 10)
        p.drawLine(15, 12, 17, 10)

    @staticmethod
    def _draw_panel_bottom(p: QPainter, _c: QColor) -> None:
        p.drawRoundedRect(QRectF(3, 4, 18, 16), 2, 2)
        p.drawLine(3, 15, 21, 15)

    @staticmethod
    def _draw_panel_right(p: QPainter, _c: QColor) -> None:
        p.drawRoundedRect(QRectF(3, 4, 18, 16), 2, 2)
        p.drawLine(15, 4, 15, 20)


class ComparisonIconEngine(VectorIconEngine):
    """向後相容別名：雙圖比較向量圖示引擎。"""

    def __init__(self) -> None:
        super().__init__("view-compare")

    def clone(self):
        return ComparisonIconEngine()


def create_icon(name: str) -> QIcon:
    """建立統一風格的單色向量圖示。"""
    return QIcon(VectorIconEngine(name))


def create_app_icon() -> QIcon:
    """建立應用程式視窗圖示。"""
    icon = QIcon()
    for size in (24, 48):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        grad = QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, QColor("#0078d7"))
        grad.setColorAt(1.0, QColor("#00b4d8"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        radius = size * 0.22
        painter.drawRoundedRect(QRectF(1, 1, size - 2, size - 2), radius, radius)

        painter.setPen(QPen(QColor("#ffffff"), max(1.5, size / 14.0), Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        m = size * 0.24
        painter.drawRoundedRect(QRectF(m, m, size - 2 * m, size - 2 * m), size * 0.08, size * 0.08)
        mountain = QPainterPath()
        mountain.moveTo(m + size * 0.06, size - m - size * 0.08)
        mountain.lineTo(size * 0.44, size * 0.50)
        mountain.lineTo(size * 0.56, size * 0.62)
        mountain.lineTo(size * 0.66, size * 0.46)
        mountain.lineTo(size - m - size * 0.06, size - m - size * 0.08)
        painter.drawPath(mountain)
        painter.setBrush(QColor("#ffffff"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(size * 0.56, size * 0.30, size * 0.13, size * 0.13))
        painter.end()
        icon.addPixmap(pixmap)
    return icon
