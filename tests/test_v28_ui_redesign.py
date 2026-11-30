"""v2.8.0 右側雙頁籤檢視器側邊欄、預覽列與狀態列重製測試。"""

import os

from PIL import Image
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent, QPixmap, QWheelEvent

from image_viewer.config import Config
from image_viewer.core.editor_window import ImageEditorWindow
from image_viewer.core.exif_utils import ExifDecoder
from image_viewer.core.filmstrip_controller import FILMSTRIP_CARD_SIZE, render_thumbnail_card
from image_viewer.core.filter_presets import AdjustmentParams, apply_adjustment_pipeline
from image_viewer.core.preferences import UserPreferences
from image_viewer.ui.info_panel import (
    InfoInspectorPanel,
    build_summary_rows,
    format_exif_tag_value,
)
from image_viewer.ui.widgets import HistogramWidget, ResettableSlider


def test_inspector_tabs_toggle_and_preferences(qtbot, tmp_path):
    pref_path = tmp_path / "prefs.json"
    win = ImageEditorWindow(Config(), persist_preferences=True, preferences_path=str(pref_path))
    qtbot.addWidget(win)
    win.show()
    try:
        assert win.inspector_tabs.count() == 2
        assert win.inspector_tabs.tabText(0) == "調整"
        assert win.inspector_tabs.tabText(1) == "資訊"
        assert win.effects_dock is win.inspector_dock
        assert win.exif_dock is win.inspector_dock
        assert win.histogram_dock is win.inspector_dock

        # 右側「資訊」頁籤在未載入圖片時不應被停用
        assert not win.adjustments_panel.isEnabled()
        assert win.info_panel.isEnabled()

        # 切換面板顯隱並記憶偏好與目前頁籤
        win.inspector_tabs.setCurrentIndex(1)
        win.toggle_inspector_panel(False)
        assert not win.inspector_dock.isVisible()
        assert not win.toggle_inspector_action.isChecked()

        win.toggle_filmstrip_panel(False)
        assert not win.filmstrip_dock.isVisible()
        assert not win.toggle_filmstrip_action.isChecked()
    finally:
        win.close()

    saved = UserPreferences(pref_path).load()
    assert saved["inspector_dock"] is False
    assert saved["inspector_tab"] == 1
    assert saved["filmstrip_dock"] is False

    # 重新載入後還原偏好（含舊版 effects_dock 回退）
    win2 = ImageEditorWindow(Config(), persist_preferences=False, preferences_path=str(pref_path))
    qtbot.addWidget(win2)
    try:
        assert win2.inspector_tabs.currentIndex() == 1
        assert win2.inspector_dock.isHidden()
        assert win2.filmstrip_dock.isHidden()
    finally:
        win2.close()


def test_histogram_p99_prevents_spike_crush_and_resettable_slider(qtbot):
    # 建立有大面積純白高光尖峰 (255) 與豐富中間階調漸層的影像
    img = Image.new("RGB", (200, 120), (255, 255, 255))
    for x in range(120):
        for y in range(60):
            img.putpixel((x, y), (x + 20, x + 40, x + 60))

    hist = HistogramWidget(Config())
    qtbot.addWidget(hist)
    hist.update_histogram(img)
    assert hist.max_val > 1000
    assert hist.scale_max < hist.max_val
    assert hist.height() <= 128

    slider = ResettableSlider(Qt.Orientation.Horizontal, default_value=100)
    qtbot.addWidget(slider)
    slider.setRange(0, 200)
    slider.setValue(165)
    triggered = []
    slider.reset_requested.connect(lambda: triggered.append(True))

    dbl = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        QPointF(10, 10),
        QPointF(10, 10),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    slider.mouseDoubleClickEvent(dbl)
    assert slider.value() == 100
    assert triggered == [True]


def test_autocontrast_preserves_alpha_channel():
    # 建立有效對比範圍 [60..140]（>= 16 階）的半透明圖，驗證拉伸與 Alpha 完整保留
    src = Image.new("RGBA", (32, 32), (60, 100, 140, 128))
    for y in range(32):
        for x in range(32):
            val = 60 + ((x + y) * 80) // 62
            alpha = 0 if (x == 31 and y == 31) else 128
            src.putpixel((x, y), (val, val + 10, min(200, val + 20), alpha))
    out = apply_adjustment_pipeline(src, AdjustmentParams(auto_contrast=True))
    assert out.mode == "RGBA"
    assert out.getpixel((10, 10))[3] == 128
    assert out.getpixel((31, 31))[3] == 0
    assert out.getpixel((0, 0))[:3] != src.getpixel((0, 0))[:3]


def test_info_panel_filters_noisy_tags_and_searches(qtbot, tmp_path):
    photo = tmp_path / "sample.jpg"
    im = Image.new("RGB", (64, 48), "navy")
    exif = im.getexif()
    exif[271] = "Nikon"
    exif[272] = "Nikon Z8"
    exif[274] = 6
    exif[33434] = 0.008
    exif[33437] = 2.8
    exif[34855] = 200
    im.save(photo, exif=exif)

    decoder = ExifDecoder()
    assert format_exif_tag_value("ExposureTime", 0.008, decoder) == "1/125s"
    assert format_exif_tag_value("FNumber", 2.8, decoder) == "f/2.8"
    assert "順時針 90°" in format_exif_tag_value("Orientation", 6, decoder)

    rows = dict(build_summary_rows(str(photo), im, exif, decoder))
    assert rows["相機"] == "Nikon Z8"
    assert "1/125s" in rows["曝光參數"]

    panel = InfoInspectorPanel()
    qtbot.addWidget(panel)
    panel.update_info(str(photo), im, exif, decoder)
    tags = [panel.exif_tree.topLevelItem(i).text(0) for i in range(panel.exif_tree.topLevelItemCount())]
    assert "ExifOffset" not in tags
    assert "GPSInfo" not in tags
    assert "Model" in tags

    panel.filter_edit.setText("Nikon")
    filtered = [panel.exif_tree.topLevelItem(i).text(0) for i in range(panel.exif_tree.topLevelItemCount())]
    assert filtered and all(
        "nikon" in panel.exif_tree.topLevelItem(i).text(0).lower()
        or "nikon" in panel.exif_tree.topLevelItem(i).text(1).lower()
        for i in range(len(filtered))
    )


def test_filmstrip_card_wheel_scroll_and_compact_status_bar(qtbot, tmp_path):
    src_pm = QPixmap(40, 120)
    src_pm.fill(Qt.GlobalColor.cyan)
    card = render_thumbnail_card(src_pm, FILMSTRIP_CARD_SIZE)
    assert card.size() == FILMSTRIP_CARD_SIZE
    assert card.toImage().hasAlphaChannel()

    paths = []
    for i in range(15):
        p = tmp_path / f"img_{i}.png"
        Image.new("RGB", (60, 40), (min(255, i * 16), 80, 120)).save(p)
        paths.append(p)

    win = ImageEditorWindow(Config())
    qtbot.addWidget(win)
    win.resize(900, 680)
    win.show()
    win.load_media(str(paths[0]))
    qtbot.waitUntil(lambda: os.path.normcase(win.model.current_path or "") == os.path.normcase(str(paths[0])), timeout=4000)

    try:
        assert win.filmstrip_dock.height() <= 112
        bar = win.filmstrip_widget.horizontalScrollBar()
        qtbot.waitUntil(lambda: bar.maximum() > 0, timeout=4000)
        before = bar.value()
        wheel = QWheelEvent(
            QPointF(50, 30),
            QPointF(50, 30),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        win.filmstrip_controller.eventFilter(win.filmstrip_widget.viewport(), wheel)
        assert bar.value() > before

        msg = win.status_bar.currentMessage()
        assert "1 / 15" in msg
        assert "img_0.png" in msg
        assert "60 × 40" in msg
        assert "縮放:" not in msg
    finally:
        win.model.set_unsaved_changes(False)
        win.close()
