"""圖片全螢幕模式、自動隱藏浮動導覽控制與 EXIF HUD 覆蓋層。"""

import os
from typing import Dict, Iterable, Optional

from PIL import Image
from PyQt6.QtCore import QEvent, QObject, Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDockWidget,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from image_viewer.core.exif_utils import ExifDecoder


def _format_file_size(path: Optional[str]) -> str:
    if not path or not os.path.isfile(path):
        return ""
    try:
        size = os.path.getsize(path)
    except OSError:
        return ""
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.2f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _read_exif_value(exif_data: dict, tag_id: int, decoder: ExifDecoder):
    val = exif_data.get(tag_id)
    if isinstance(val, bytes):
        return decoder.decode_bytes(val)
    return val


def _format_exposure_time(exp) -> str:
    try:
        sec = float(exp)
        return f"1/{round(1.0 / sec)}s" if 0 < sec < 1 else f"{sec:g}s"
    except (TypeError, ValueError):
        return str(exp)


def _format_num(value, fmt: str, fallback: str) -> str:
    try:
        return fmt.format(float(value))
    except (TypeError, ValueError):
        return fallback


def _format_exposure_line(exif_data: dict, decoder: ExifDecoder) -> str:
    parts: list[str] = []
    if (f_num := _read_exif_value(exif_data, 33437, decoder)) is not None:
        parts.append(_format_num(f_num, "f/{:.1f}", f"f/{f_num}"))
    if (exp := _read_exif_value(exif_data, 33434, decoder)) is not None:
        parts.append(_format_exposure_time(exp))
    if (iso := _read_exif_value(exif_data, 34855, decoder) or _read_exif_value(exif_data, 34867, decoder)) is not None:
        parts.append(f"ISO {iso}")
    if (focal := _read_exif_value(exif_data, 37386, decoder)) is not None:
        parts.append(_format_num(focal, "{:g}mm", f"{focal}mm"))
    return " · ".join(parts)


def build_hud_text(
    path: Optional[str],
    image: Optional[Image.Image],
    scale: float,
    exif_data: Optional[dict],
    decoder: ExifDecoder,
) -> str:
    """格式化全螢幕／檢視模式用的精簡 EXIF 資訊 HUD 文字。"""
    if image is None:
        return ""
    lines: list[str] = []
    name = os.path.basename(path) if path else "未命名圖片"
    size_str = _format_file_size(path)
    lines.append(f"{name} ({size_str})" if size_str else name)
    lines.append(f"{image.width} × {image.height} · {image.mode} · {scale * 100:.1f}%")

    if exif_data:
        make = str(_read_exif_value(exif_data, 271, decoder) or "").strip()
        model = str(_read_exif_value(exif_data, 272, decoder) or "").strip()
        camera = model if model.lower().startswith(make.lower()) and make else f"{make} {model}".strip()
        if camera:
            lines.append(camera)
        exp_line = _format_exposure_line(exif_data, decoder)
        if exp_line:
            lines.append(exp_line)
        shot_time = _read_exif_value(exif_data, 36867, decoder) or _read_exif_value(exif_data, 306, decoder)
        if shot_time:
            lines.append(str(shot_time))
    else:
        lines.append("無 EXIF 拍攝資訊")
    return "\n".join(lines)


class ExifHudOverlay(QFrame):
    """不攔截滑鼠事件的左上角半透明 EXIF HUD 資訊卡片。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("hudOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        self._label = QLabel()
        self._label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self._label)
        self.hide()

    def set_text(self, text: str) -> None:
        self._label.setText(text)
        self.adjustSize()

    def reposition(self) -> None:
        self.move(16, 16)
        self.adjustSize()


class ImageFullscreenController(QObject):
    """管理圖片純淨全螢幕切換、自動隱藏浮動導覽與 EXIF HUD 狀態。"""

    _NAV_HIDE_DELAY_MS = 2500

    def __init__(
        self,
        window,
        viewport: Optional[QWidget],
        decoder: Optional[ExifDecoder] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent or window)
        self.window = window
        self.decoder = decoder or ExifDecoder()
        self.is_fullscreen = False
        self.hud_visible = False
        self._was_maximized = False
        self._menu_was_visible = True
        self._status_was_visible = True
        self._saved_tooltip = ""
        self._chrome_visibility: Dict[QWidget, bool] = {}
        self._last_exif: Optional[dict] = None
        self.hud_overlay = ExifHudOverlay(viewport) if viewport is not None else None

        self._prev_btn: Optional[QPushButton] = None
        self._next_btn: Optional[QPushButton] = None
        self._top_bar: Optional[QFrame] = None
        self._counter_label: Optional[QLabel] = None
        self._nav_hide_timer = QTimer(self)
        self._nav_hide_timer.setSingleShot(True)
        self._nav_hide_timer.timeout.connect(self._on_nav_hide_timeout)

        if viewport is not None:
            self._init_nav_overlays(viewport)
        self._install_input_filters(viewport)

    def _init_nav_overlays(self, viewport: QWidget) -> None:
        self._prev_btn = QPushButton("‹", viewport)
        self._prev_btn.setObjectName("fsNavBtn")
        self._prev_btn.setFixedSize(44, 44)
        self._prev_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._prev_btn.setToolTip("上一張 (←)")
        self._prev_btn.clicked.connect(self.window.prev_media)
        self._prev_btn.hide()

        self._next_btn = QPushButton("›", viewport)
        self._next_btn.setObjectName("fsNavBtn")
        self._next_btn.setFixedSize(44, 44)
        self._next_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._next_btn.setToolTip("下一張 (→)")
        self._next_btn.clicked.connect(self.window.next_media)
        self._next_btn.hide()

        self._top_bar = QFrame(viewport)
        self._top_bar.setObjectName("fsTopBar")
        top_layout = QHBoxLayout(self._top_bar)
        top_layout.setContentsMargins(10, 4, 10, 4)
        top_layout.setSpacing(6)

        self._counter_label = QLabel("1 / 1")
        top_layout.addWidget(self._counter_label)

        hud_btn = QPushButton("資訊 (I)")
        hud_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hud_btn.clicked.connect(self.toggle_hud)
        top_layout.addWidget(hud_btn)

        exit_btn = QPushButton("退出 (Esc)")
        exit_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        exit_btn.clicked.connect(self.exit)
        top_layout.addWidget(exit_btn)
        self._top_bar.hide()

    def _install_input_filters(self, viewport: Optional[QWidget]) -> None:
        targets: list[QWidget] = [self.window]
        for attr in ("scroll_area", "image_label"):
            widget = getattr(self.window, attr, None)
            if widget is not None:
                targets.append(widget)
        if viewport is not None:
            targets.append(viewport)
        for widget in targets:
            widget.installEventFilter(self)
            widget.setMouseTracking(True)

    def toggle_fullscreen(self) -> None:
        if getattr(self.window, "is_video_mode", False):
            self.window.video_fullscreen_controller.toggle()
            return
        self.exit() if self.is_fullscreen else self.enter()

    def enter(self) -> None:
        if self.is_fullscreen or self.window.model.image is None:
            return
        self.is_fullscreen = True
        self._was_maximized = self.window.isMaximized()
        self._menu_was_visible = self.window.menuBar().isVisible()
        self._status_was_visible = self.window.statusBar().isVisible()
        self._chrome_visibility = {
            widget: widget.isVisible()
            for widget in self._chrome_widgets()
        }

        img_label = getattr(self.window, "image_label", None)
        if img_label is not None:
            self._saved_tooltip = img_label.toolTip()
            img_label.setToolTip("")

        self.window.menuBar().hide()
        self.window.statusBar().hide()
        for widget in self._chrome_visibility:
            widget.hide()
        self.window.showFullScreen()
        scroll_area = getattr(self.window, "scroll_area", None)
        if scroll_area is not None:
            scroll_area.setFocus()
        self._sync_actions()
        self._show_nav_controls()
        if getattr(self.window, "is_fit_to_window_mode", False):
            QTimer.singleShot(0, self.window.fit_to_window)

    def exit(self) -> None:
        if not self.is_fullscreen:
            return
        self.is_fullscreen = False
        self._nav_hide_timer.stop()
        self._hide_nav_controls()
        self.window.showNormal()
        if self._was_maximized:
            self.window.showMaximized()

        self.window.menuBar().setVisible(self._menu_was_visible)
        self.window.statusBar().setVisible(self._status_was_visible)
        for widget, was_visible in self._chrome_visibility.items():
            widget.setVisible(was_visible)
        self._chrome_visibility.clear()

        img_label = getattr(self.window, "image_label", None)
        if img_label is not None and self.window.model.image is not None:
            img_label.setToolTip(self._saved_tooltip)

        self._sync_actions()
        if getattr(self.window, "is_fit_to_window_mode", False) and self.window.model.image is not None:
            QTimer.singleShot(0, self.window.fit_to_window)

    def toggle_hud(self) -> None:
        self.set_hud_visible(not self.hud_visible)

    def set_hud_visible(self, visible: bool) -> None:
        self.hud_visible = bool(visible)
        self._sync_actions()
        self.refresh_hud(self._last_exif)

    def refresh_hud(self, exif_data: Optional[dict] = None) -> None:
        if exif_data is not None:
            self._last_exif = exif_data
        elif self.window.model.image is None:
            self._last_exif = None

        self._update_nav_state()
        if self.hud_overlay is None:
            return
        image = self.window.model.display_image
        if not self.hud_visible or image is None or getattr(self.window, "is_video_mode", False):
            self.hud_overlay.hide()
            return
        text = build_hud_text(
            self.window.model.current_path,
            image,
            self.window.model.scale,
            self._last_exif,
            self.decoder,
        )
        self.hud_overlay.set_text(text)
        self.hud_overlay.reposition()
        self.hud_overlay.show()
        self.hud_overlay.raise_()

    def reposition(self) -> None:
        if self.hud_overlay is not None and self.hud_overlay.isVisible():
            self.hud_overlay.reposition()
            self.hud_overlay.raise_()
        self._reposition_nav_controls()

    def eventFilter(self, source: QObject, event: QEvent) -> bool:
        etype = event.type()
        if etype == QEvent.Type.KeyPress and self._handle_keypress(event):
            return True
        if self.is_fullscreen and etype == QEvent.Type.MouseMove:
            self._show_nav_controls()
        return super().eventFilter(source, event)

    def _handle_keypress(self, event) -> bool:
        if getattr(self.window, "is_video_mode", False):
            return False
        focus_w = QApplication.focusWidget()
        if isinstance(focus_w, (QLineEdit, QAbstractSpinBox, QComboBox)) and focus_w.isVisible():
            return False

        key = event.key()
        mods = event.modifiers()
        if mods == Qt.KeyboardModifier.NoModifier and key == Qt.Key.Key_Tab and not self.is_fullscreen:
            if hasattr(self.window, "toggle_inspector_panel"):
                self.window.toggle_inspector_panel()
                return True
        if mods in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier):
            if key in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
                self.window.prev_media()
                return True
            if key in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
                self.window.next_media()
                return True
        return self._handle_fullscreen_key(key, focus_w)

    def _handle_fullscreen_key(self, key: int, focus_w) -> bool:
        if not self.is_fullscreen:
            return False
        if key in (Qt.Key.Key_Escape, Qt.Key.Key_F11):
            self.exit()
            return True
        if key == Qt.Key.Key_I:
            self.toggle_hud()
            return True
        anim = getattr(self.window, "animation_controller", None)
        if key == Qt.Key.Key_Space and anim is not None and anim.is_animated and not isinstance(focus_w, QPushButton):
            anim.toggle_playback()
            return True
        return False

    def _show_nav_controls(self) -> None:
        if not self.is_fullscreen:
            return
        self._update_nav_state()
        self._reposition_nav_controls()
        for widget in (self._prev_btn, self._next_btn, self._top_bar):
            if widget is not None:
                widget.show()
                widget.raise_()
        self._nav_hide_timer.start(self._NAV_HIDE_DELAY_MS)

    def _hide_nav_controls(self) -> None:
        for widget in (self._prev_btn, self._next_btn, self._top_bar):
            if widget is not None:
                widget.hide()

    def _on_nav_hide_timeout(self) -> None:
        if not self.is_fullscreen:
            return
        if any(w is not None and w.underMouse() for w in (self._prev_btn, self._next_btn, self._top_bar)):
            self._nav_hide_timer.start(self._NAV_HIDE_DELAY_MS)
            return
        self._hide_nav_controls()

    def _update_nav_state(self) -> None:
        model = self.window.model
        if self._prev_btn is not None:
            self._prev_btn.setEnabled(model.get_prev_media_path() is not None)
        if self._next_btn is not None:
            self._next_btn.setEnabled(model.get_next_media_path() is not None)
        if self._counter_label is not None:
            total = len(model.media_list)
            idx = model.current_index + 1 if 0 <= model.current_index < total else 0
            self._counter_label.setText(f"{idx} / {total}" if total > 0 else "1 / 1")

    def _reposition_nav_controls(self) -> None:
        viewport = self._prev_btn.parentWidget() if self._prev_btn is not None else None
        if viewport is None:
            return
        vw, vh = viewport.width(), viewport.height()
        if self._prev_btn is not None:
            self._prev_btn.move(16, max(16, (vh - self._prev_btn.height()) // 2))
        if self._next_btn is not None:
            self._next_btn.move(max(16, vw - self._next_btn.width() - 16), max(16, (vh - self._next_btn.height()) // 2))
        if self._top_bar is not None:
            self._top_bar.adjustSize()
            self._top_bar.move(max(16, vw - self._top_bar.width() - 16), 16)

    def _sync_actions(self) -> None:
        for attr, checked in (
            ("fullscreen_action", self.is_fullscreen),
            ("toggle_hud_action", self.hud_visible),
        ):
            action = getattr(self.window, attr, None)
            if action is not None:
                action.blockSignals(True)
                action.setChecked(checked)
                action.blockSignals(False)

    def _chrome_widgets(self) -> Iterable[QWidget]:
        yield from self.window.findChildren(QToolBar)
        yield from self.window.findChildren(QDockWidget)
