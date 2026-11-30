"""動畫圖片（GIF / APNG / Animated WebP）解碼、播放控制與畫布膠囊控制列。"""

from pathlib import Path
from typing import Optional

from PIL import Image, ImageSequence
from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QWidget

from image_viewer.config import Config
from image_viewer.core.image_ops import normalize_and_validate_image_path, validate_image_dimensions

ANIMATED_EXTENSIONS = (".gif", ".webp", ".png", ".apng")


def _parse_frame_duration(raw_duration: object) -> int:
    try:
        ms = int(raw_duration)
        return max(20, ms) if ms > 0 else 100
    except (TypeError, ValueError):
        return 100


def load_animation_frames(
    path: str,
    max_pixels: int,
    max_frames: int = 300,
) -> Optional[tuple[list[Image.Image], list[int]]]:
    """載入多幀動畫圖片，回傳 (RGBA 影格列表, 每幀毫秒延遲)；靜態圖片回傳 None。"""
    if max_frames <= 0:
        return None
    frames: list[Image.Image] = []
    durations: list[int] = []
    try:
        with Image.open(path) as img:
            n_frames = int(getattr(img, "n_frames", 1))
            if not getattr(img, "is_animated", False) or n_frames <= 1:
                return None
            validate_image_dimensions(img, max_pixels)
            for idx, frame in enumerate(ImageSequence.Iterator(img)):
                if idx >= max_frames:
                    break
                frames.append(frame.convert("RGBA"))
                durations.append(_parse_frame_duration(frame.info.get("duration")))
    except Exception:
        for frame in frames:
            frame.close()
        raise

    if len(frames) <= 1:
        for frame in frames:
            frame.close()
        return None
    return frames, durations


class AnimationOverlayBar(QFrame):
    """顯示於圖片畫布底部的半透明動畫控制膠囊條。"""

    play_toggled = pyqtSignal()
    prev_requested = pyqtSignal()
    next_requested = pyqtSignal()
    frame_seeked = pyqtSignal(int)
    speed_changed = pyqtSignal(float)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("animationBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(6)

        self.play_btn = QPushButton("暫停")
        self.play_btn.setFixedWidth(56)
        self.play_btn.clicked.connect(self.play_toggled.emit)
        layout.addWidget(self.play_btn)

        self.prev_btn = QPushButton("<")
        self.prev_btn.setFixedWidth(28)
        self.prev_btn.setToolTip("上一幀")
        self.prev_btn.clicked.connect(self.prev_requested.emit)
        layout.addWidget(self.prev_btn)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setFixedWidth(150)
        self.slider.valueChanged.connect(self.frame_seeked.emit)
        layout.addWidget(self.slider)

        self.next_btn = QPushButton(">")
        self.next_btn.setFixedWidth(28)
        self.next_btn.setToolTip("下一幀")
        self.next_btn.clicked.connect(self.next_requested.emit)
        layout.addWidget(self.next_btn)

        self.counter_label = QLabel("1 / 1")
        self.counter_label.setMinimumWidth(56)
        self.counter_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.counter_label)

        self.speed_combo = QComboBox()
        for label, factor in (("0.5x", 0.5), ("1x", 1.0), ("2x", 2.0)):
            self.speed_combo.addItem(label, factor)
        self.speed_combo.setCurrentIndex(1)
        self.speed_combo.currentIndexChanged.connect(
            lambda _idx: self.speed_changed.emit(float(self.speed_combo.currentData()))
        )
        layout.addWidget(self.speed_combo)
        self.hide()

    def sync_state(self, index: int, total: int, playing: bool) -> None:
        self.play_btn.setText("暫停" if playing else "播放")
        self.counter_label.setText(f"{index + 1} / {max(1, total)}")
        self.slider.blockSignals(True)
        self.slider.setRange(0, max(0, total - 1))
        self.slider.setValue(max(0, min(index, total - 1)))
        self.slider.blockSignals(False)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        x = max(8, (parent.width() - self.width()) // 2)
        y = max(8, parent.height() - self.height() - 14)
        self.move(x, y)


class AnimationController(QObject):
    """管理多幀動畫圖片的影格播放、暫停、逐幀切換與速度控制。"""

    frame_changed = pyqtSignal(object)

    def __init__(
        self,
        parent: Optional[QObject] = None,
        viewport: Optional[QWidget] = None,
        config: Optional[Config] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config or Config()
        self._frames: list[Image.Image] = []
        self._durations: list[int] = []
        self._current_index = 0
        self._playing = False
        self._speed = 1.0

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._advance_frame)

        self.overlay_bar: Optional[AnimationOverlayBar] = None
        if viewport is not None:
            self.overlay_bar = AnimationOverlayBar(viewport)
            self.overlay_bar.play_toggled.connect(self.toggle_playback)
            self.overlay_bar.prev_requested.connect(lambda: self.step_frame(-1))
            self.overlay_bar.next_requested.connect(lambda: self.step_frame(1))
            self.overlay_bar.frame_seeked.connect(self.seek_frame)
            self.overlay_bar.speed_changed.connect(self.set_speed)

    @property
    def is_animated(self) -> bool:
        return len(self._frames) > 1

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def frame_count(self) -> int:
        return len(self._frames)

    @property
    def current_index(self) -> int:
        return self._current_index

    @property
    def current_frame_image(self) -> Optional[Image.Image]:
        if not self._frames:
            return None
        return self._frames[self._current_index]

    def load_path(self, path: str) -> bool:
        """若路徑為受支援的多幀動畫圖片則載入並開始播放。"""
        self.clear()
        if Path(path).suffix.lower() not in ANIMATED_EXTENSIONS:
            return False
        try:
            normalize_and_validate_image_path(path, self.config.MAX_IMAGE_FILE_SIZE)
            loaded = load_animation_frames(
                path,
                self.config.MAX_IMAGE_PIXELS,
                getattr(self.config, "MAX_ANIMATION_FRAMES", 300),
            )
        except Exception:
            return False

        if not loaded:
            return False
        self._frames, self._durations = loaded
        self._current_index = 0
        self.play()
        if self.overlay_bar is not None:
            self.overlay_bar.show()
            self.reposition()
        return True

    def play(self) -> None:
        if not self.is_animated:
            return
        self._playing = True
        self._sync_bar()
        self._schedule_next()

    def pause(self) -> None:
        self._playing = False
        self._timer.stop()
        self._sync_bar()

    def toggle_playback(self) -> None:
        if not self.is_animated:
            return
        self.pause() if self._playing else self.play()

    def step_frame(self, delta: int) -> None:
        if not self.is_animated:
            return
        self.pause()
        self._set_index((self._current_index + delta) % len(self._frames))

    def seek_frame(self, index: int) -> None:
        if not self.is_animated:
            return
        clamped = max(0, min(index, len(self._frames) - 1))
        self._set_index(clamped)
        if self._playing:
            self._schedule_next()

    def set_speed(self, speed: float) -> None:
        self._speed = max(0.25, min(float(speed), 4.0))
        if self._playing:
            self._schedule_next()

    def clear(self) -> None:
        self._playing = False
        self._timer.stop()
        for frame in self._frames:
            try:
                frame.close()
            except Exception:
                pass
        self._frames.clear()
        self._durations.clear()
        self._current_index = 0
        if self.overlay_bar is not None:
            self.overlay_bar.hide()

    def reposition(self) -> None:
        if self.overlay_bar is not None and self.overlay_bar.isVisible():
            self.overlay_bar.reposition()
            self.overlay_bar.raise_()

    def _advance_frame(self) -> None:
        if not self._playing or not self.is_animated:
            return
        self._set_index((self._current_index + 1) % len(self._frames))
        self._schedule_next()

    def _set_index(self, index: int) -> None:
        self._current_index = index
        self._sync_bar()
        self.frame_changed.emit(self.current_frame_image)

    def _schedule_next(self) -> None:
        if not self._playing or not self._durations:
            return
        delay = max(16, int(round(self._durations[self._current_index] / self._speed)))
        self._timer.start(delay)

    def _sync_bar(self) -> None:
        if self.overlay_bar is not None and self.is_animated:
            self.overlay_bar.sync_state(self._current_index, len(self._frames), self._playing)
