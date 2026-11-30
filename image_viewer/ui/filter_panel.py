"""右側調整頁籤專用濾鏡面板：快速修復 2×2、熱門風格 2×3 縮圖卡與強度滑桿。"""

from typing import Dict, Optional
from PIL import Image, ImageOps
from PIL.ImageQt import ImageQt

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from image_viewer.config import Config, LANCZOS_RESAMPLE
from image_viewer.core.filter_presets import (
    DEFAULT_STYLE_STRENGTH,
    QUICK_FIX_ITEMS,
    STYLE_PRESETS,
    render_style_thumbnail,
    resolve_quick_fix_mutex,
)
from image_viewer.ui.widgets import ResettableSlider

THUMB_SAMPLE_SIZE = (112, 76)
THUMB_DISPLAY_SIZE = QSize(72, 49)


class StyleCardButton(QToolButton):
    """顯示即場縮圖與風格名稱的可選取卡片按鈕。"""

    def __init__(self, preset_id: str, label: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.preset_id = preset_id
        self.label_text = label
        self.setObjectName("styleCardBtn")
        self.setCheckable(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIconSize(THUMB_DISPLAY_SIZE)
        self.setText(label)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(76)
        self.setCursor(Qt.CursorShape.PointingHandCursor)


class FilterPanel(QWidget):
    """整合快速修復 2×2 切換鈕、熱門風格 2×3 預覽卡與強度滑桿的濾鏡面板。"""

    filter_changed = pyqtSignal()

    def __init__(self, config: Config, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.config = config
        self.quick_fix_buttons: Dict[str, QPushButton] = {}
        self.style_cards: Dict[str, StyleCardButton] = {}
        self._selected_style_id: Optional[str] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        root.addWidget(self._build_quick_fix_group())
        root.addWidget(self._build_style_group())
        self.clear_thumbnails()

    def _build_quick_fix_group(self) -> QGroupBox:
        group = QGroupBox("快速修復")
        grid = QGridLayout(group)
        grid.setSpacing(6)
        for idx, (key, label) in enumerate(QUICK_FIX_ITEMS):
            btn = QPushButton(label)
            btn.setObjectName("quickFixBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.toggled.connect(lambda checked, k=key: self._on_quick_fix_toggled(k, checked))
            row, col = divmod(idx, 2)
            grid.addWidget(btn, row, col)
            self.quick_fix_buttons[key] = btn
        return group

    def _build_style_group(self) -> QGroupBox:
        group = QGroupBox("熱門風格")
        outer = QVBoxLayout(group)
        outer.setSpacing(8)

        grid = QGridLayout()
        grid.setSpacing(6)
        for idx, preset in enumerate(STYLE_PRESETS):
            card = StyleCardButton(preset.preset_id, preset.label)
            card.clicked.connect(lambda checked, pid=preset.preset_id: self._on_style_clicked(pid, checked))
            row, col = divmod(idx, 3)
            grid.addWidget(card, row, col)
            self.style_cards[preset.preset_id] = card
        outer.addLayout(grid)

        strength_row = QHBoxLayout()
        strength_label = QLabel("強度:")
        self.strength_slider = ResettableSlider(
            Qt.Orientation.Horizontal,
            default_value=DEFAULT_STYLE_STRENGTH,
        )
        self.strength_slider.setRange(0, 100)
        self.strength_slider.setValue(DEFAULT_STYLE_STRENGTH)
        self.strength_slider.setToolTip("雙擊滑桿可重設回預設強度 80%")
        self.strength_slider.setEnabled(False)

        self.strength_value_label = QLabel(f"{DEFAULT_STYLE_STRENGTH}%")
        self.strength_value_label.setFixedWidth(44)
        self.strength_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.strength_slider.valueChanged.connect(self._on_strength_changed)
        # 拖動中只更新標籤，放開滑桿才觸發全解析度預覽（與既有調色滑桿一致）。
        self.strength_slider.sliderReleased.connect(self._emit_if_style_selected)

        strength_row.addWidget(strength_label)
        strength_row.addWidget(self.strength_slider)
        strength_row.addWidget(self.strength_value_label)
        outer.addLayout(strength_row)
        return group

    def _on_quick_fix_toggled(self, key: str, checked: bool) -> None:
        current = {k: btn.isChecked() for k, btn in self.quick_fix_buttons.items()}
        resolved = resolve_quick_fix_mutex(current, key, checked)
        for k, btn in self.quick_fix_buttons.items():
            target = resolved[k]
            if btn.isChecked() != target:
                btn.blockSignals(True)
                btn.setChecked(target)
                btn.blockSignals(False)
        self.filter_changed.emit()

    def _on_style_clicked(self, preset_id: str, checked: bool) -> None:
        self._selected_style_id = preset_id if checked else None
        for pid, card in self.style_cards.items():
            should_check = pid == self._selected_style_id
            if card.isChecked() != should_check:
                card.blockSignals(True)
                card.setChecked(should_check)
                card.blockSignals(False)
        self.strength_slider.setEnabled(self._selected_style_id is not None)
        self.filter_changed.emit()

    def _on_strength_changed(self, value: int) -> None:
        self.strength_value_label.setText(f"{value}%")
        # 鍵盤、滾輪或雙擊歸位等非拖動變更立即預覽；拖動中延後至 sliderReleased。
        if not self.strength_slider.isSliderDown():
            self._emit_if_style_selected()

    def _emit_if_style_selected(self) -> None:
        if self._selected_style_id is not None:
            self.filter_changed.emit()

    @property
    def selected_style_id(self) -> Optional[str]:
        return self._selected_style_id

    def rebuild_thumbnails(self, pil_image: Optional[Image.Image]) -> None:
        """在主執行緒以共用 112×76 置中裁切樣本同步生成 6 張風格預覽縮圖。"""
        if pil_image is None:
            self.clear_thumbnails()
            return
        # 先以 reducing_gap 快速縮至約 4 倍樣本尺寸，再置中裁切，避免主執行緒對全解析度圖做 LANCZOS。
        small = pil_image.copy()
        try:
            small.thumbnail(
                (THUMB_SAMPLE_SIZE[0] * 4, THUMB_SAMPLE_SIZE[1] * 4),
                LANCZOS_RESAMPLE,
                reducing_gap=2.0,
            )
            rgb = small if small.mode == "RGB" else small.convert("RGB")
            try:
                sample = ImageOps.fit(rgb, THUMB_SAMPLE_SIZE, method=LANCZOS_RESAMPLE)
            finally:
                if rgb is not small:
                    rgb.close()
        finally:
            small.close()
        try:
            for preset in STYLE_PRESETS:
                styled = render_style_thumbnail(sample, preset.preset_id, DEFAULT_STYLE_STRENGTH)
                try:
                    qimg = ImageQt(styled)
                    pixmap = QPixmap.fromImage(qimg).scaled(
                        THUMB_DISPLAY_SIZE,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    self.style_cards[preset.preset_id].setIcon(QIcon(pixmap))
                finally:
                    styled.close()
        finally:
            sample.close()

    def clear_thumbnails(self) -> None:
        """清除所有風格縮圖為素面佔位圖示。"""
        empty_pixmap = QPixmap(THUMB_DISPLAY_SIZE)
        empty_pixmap.fill(Qt.GlobalColor.transparent)
        empty_icon = QIcon(empty_pixmap)
        for card in self.style_cards.values():
            card.setIcon(empty_icon)

    def reset(self) -> None:
        """清除快速修復與風格選取，將強度重設為 80% 並停用強度滑桿。"""
        for btn in self.quick_fix_buttons.values():
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
        self._selected_style_id = None
        for card in self.style_cards.values():
            card.blockSignals(True)
            card.setChecked(False)
            card.blockSignals(False)
        self.strength_slider.blockSignals(True)
        self.strength_slider.setValue(DEFAULT_STYLE_STRENGTH)
        self.strength_slider.setEnabled(False)
        self.strength_slider.blockSignals(False)
        self.strength_value_label.setText(f"{DEFAULT_STYLE_STRENGTH}%")

    def get_filter_state(self) -> Dict[str, object]:
        """取得目前濾鏡面板狀態，供組成 AdjustmentParams。"""
        return {
            "auto_enhance": self.quick_fix_buttons["auto_enhance"].isChecked(),
            "auto_contrast": self.quick_fix_buttons["auto_contrast"].isChecked(),
            "auto_wb": self.quick_fix_buttons["auto_wb"].isChecked(),
            "clarity": self.quick_fix_buttons["clarity"].isChecked(),
            "style_id": self._selected_style_id,
            "style_strength": int(self.strength_slider.value()),
        }
