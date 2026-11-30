"""v2.9.0 濾鏡系統重製測試：雙路徑融合管線、Stage A 快取、FilterPanel UI 與舊版選單。"""

import numpy as np
from PIL import Image
import pytest
from PyQt6.QtWidgets import QPushButton

from image_viewer.config import Config
from image_viewer.core.adjustment_controller import AdjustmentController
import image_viewer.core.filter_presets as filter_presets
from image_viewer.core.filter_presets import (
    DEFAULT_STYLE_STRENGTH,
    STYLE_PRESETS,
    AdjustmentParams,
    apply_adjustment_pipeline,
    apply_clarity,
    apply_clarity_detail_python,
    compute_auto_wb_gains,
    compute_clarity_radius,
    compute_quick_fix_stage,
    resolve_quick_fix_mutex,
)
from image_viewer.core.image_model import ImageModel
from image_viewer.core.editor_window import ImageEditorWindow

try:
    import image_viewer_rs

    HAS_RUST_PIPELINE = (
        hasattr(image_viewer_rs, "apply_color_pipeline")
        and hasattr(image_viewer_rs, "apply_clarity_detail")
    )
except ImportError:
    HAS_RUST_PIPELINE = False


def _make_gradient_rgba(width: int = 48, height: int = 36) -> Image.Image:
    y, x = np.mgrid[0:height, 0:width]
    r = ((x * 5 + y * 2) % 220 + 20).astype(np.uint8)
    g = ((x * 3 + y * 6) % 210 + 15).astype(np.uint8)
    b = ((x * 2 + y * 4) % 200 + 30).astype(np.uint8)
    a = ((x * 4 + 37) % 256).astype(np.uint8)
    return Image.fromarray(np.stack([r, g, b, a], axis=-1), mode="RGBA")


def _wait_adjustments(qtbot, controller: AdjustmentController) -> None:
    qtbot.waitUntil(lambda: not controller.worker.is_busy, timeout=5000)


class TestFilterPresetsCore:
    """核心 LUT、雙路徑數學一致性與邊界防護測試。"""

    @pytest.mark.skipif(not HAS_RUST_PIPELINE, reason="Rust 融合管線擴充尚未安裝")
    @pytest.mark.parametrize("preset_id", [p.preset_id for p in STYLE_PRESETS])
    def test_rust_vs_numpy_full_pipeline_parity_styles(self, preset_id):
        src = _make_gradient_rgba()
        params = AdjustmentParams(
            temp=28,
            tint=-18,
            brightness=1.12,
            contrast=1.28,
            saturation=0.90,
            auto_enhance=True,
            clarity=True,
            style_id=preset_id,
            style_strength=80,
        )
        rust_out = apply_adjustment_pipeline(src, params, force_python=False)
        py_out = apply_adjustment_pipeline(src, params, force_python=True)

        rust_arr = np.asarray(rust_out, dtype=np.int16)
        py_arr = np.asarray(py_out, dtype=np.int16)
        src_arr = np.asarray(src, dtype=np.int16)

        assert np.max(np.abs(rust_arr[:, :, :3] - py_arr[:, :, :3])) <= 1
        assert np.array_equal(rust_arr[:, :, 3], src_arr[:, :, 3])
        assert np.array_equal(py_arr[:, :, 3], src_arr[:, :, 3])

    @pytest.mark.skipif(not HAS_RUST_PIPELINE, reason="Rust 融合管線擴充尚未安裝")
    def test_rust_vs_numpy_clarity_and_quick_fixes(self):
        src = _make_gradient_rgba(64, 48)
        for params in (
            AdjustmentParams(clarity=True),
            AdjustmentParams(auto_contrast=True, auto_wb=True, temp=-15, tint=12, contrast=1.4),
            AdjustmentParams(auto_enhance=True, clarity=True, brightness=0.9, saturation=1.25),
        ):
            rust_out = apply_adjustment_pipeline(src, params, force_python=False)
            py_out = apply_adjustment_pipeline(src, params, force_python=True)
            diff = np.abs(np.asarray(rust_out, dtype=np.int16) - np.asarray(py_out, dtype=np.int16))
            assert np.max(diff[:, :, :3]) <= 1
            assert np.max(diff[:, :, 3]) == 0

    def test_chic_bw_keeps_cool_split_tone_at_zero_saturation(self):
        dark_patch = Image.new("RGBA", (16, 16), (48, 48, 48, 123))
        out = apply_adjustment_pipeline(
            dark_patch,
            AdjustmentParams(style_id="chic_bw", style_strength=100),
            force_python=True,
        )
        r, g, b, a = out.getpixel((8, 8))
        assert b > r
        assert a == 123

    def test_auto_wb_excludes_extreme_background_and_handles_solid(self):
        # 80% 純白過曝背景 + 20% 偏暖主體，若不排極值會被純白稀釋，排極值後應能降紅補藍
        arr = np.full((50, 50, 3), 255, dtype=np.uint8)
        arr[:10, :10] = (0, 0, 0)
        arr[15:35, 15:35] = (180, 140, 100)
        gains = compute_auto_wb_gains(Image.fromarray(arr, mode="RGB"))
        assert gains[2] > gains[0]
        assert 0.70 <= min(gains) and max(gains) <= 1.40

        solid_black = Image.new("RGB", (16, 16), (0, 0, 0))
        solid_white = Image.new("RGB", (16, 16), (255, 255, 255))
        assert compute_auto_wb_gains(solid_black) == (1.0, 1.0, 1.0)
        assert compute_auto_wb_gains(solid_white) == (1.0, 1.0, 1.0)

    def test_quick_fix_mutex_and_clarity_radius_scaling(self):
        state = {"auto_enhance": False, "auto_contrast": True, "auto_wb": True, "clarity": True}
        after_enhance = resolve_quick_fix_mutex(state, "auto_enhance", True)
        assert after_enhance == {"auto_enhance": True, "auto_contrast": False, "auto_wb": False, "clarity": True}

        after_contrast = resolve_quick_fix_mutex(after_enhance, "auto_contrast", True)
        assert after_contrast == {"auto_enhance": False, "auto_contrast": True, "auto_wb": False, "clarity": True}

        assert compute_clarity_radius(100, 200) == pytest.approx(1.5)
        assert compute_clarity_radius(1000, 2000) == pytest.approx(8.0)
        assert compute_clarity_radius(4000, 6000) == pytest.approx(12.0)

    def test_clarity_python_chunked_boundary_and_quick_sat(self):
        # 高於 512 列（520 列）確認分塊邊界處理正確且保留 Alpha
        arr = np.zeros((520, 4, 4), dtype=np.uint8)
        arr[:, :, :3] = 120
        arr[510:516, :, :3] = 160
        arr[:, :, 3] = 77
        src = Image.fromarray(arr, mode="RGBA")
        out = apply_clarity(src, force_python=True)
        assert out.size == (4, 520)
        assert out.getchannel("A").getextrema() == (77, 77)

        # 自動增強固定輸出 quick_sat=1.10
        _, qsat = compute_quick_fix_stage(src, AdjustmentParams(auto_enhance=True))
        assert qsat == pytest.approx(1.10)

        # 空尺寸邊界
        assert apply_clarity_detail_python(b"", b"", 0, 0) == b""

    def test_adjustment_params_coerce_and_neutral(self):
        coerced = AdjustmentParams.coerce((10, -5, 1.2, 1.0, 0.9))
        assert coerced == AdjustmentParams(temp=10, tint=-5, brightness=1.2, contrast=1.0, saturation=0.9)
        assert not coerced.is_neutral()

        assert AdjustmentParams.coerce((0, 0, 1.0, 1.0, 1.0)).is_neutral()
        assert AdjustmentParams(style_id="japanese_air", style_strength=0).is_neutral()
        assert not AdjustmentParams(style_id="japanese_air", style_strength=50).is_neutral()
        assert not AdjustmentParams(clarity=True).is_neutral()
        assert AdjustmentController._is_neutral_parameters(
            AdjustmentParams(style_id="fuji_film", style_strength=0)
        )
        assert not AdjustmentController._is_neutral_parameters(
            AdjustmentParams(auto_wb=True)
        )
        with pytest.raises(ValueError):
            AdjustmentParams.coerce((1, 2, 3))


class TestAdjustmentStageACache:
    """驗證 Stage A 統計與清晰度快取依 document_version 複用與釋放。"""

    def test_stage_a_cache_reused_across_slider_drags(self, qtbot, monkeypatch):
        model = ImageModel(Config())
        model.load_new_image(_make_gradient_rgba(40, 30), "cache_test.png")
        controller = AdjustmentController(model)
        calls = {"clarity": 0, "quick": 0}

        orig_clarity = filter_presets.apply_clarity
        orig_quick = filter_presets.compute_quick_fix_stage

        def counted_clarity(img, *, force_python=False):
            calls["clarity"] += 1
            return orig_clarity(img, force_python=force_python)

        def counted_quick(img, params):
            calls["quick"] += 1
            return orig_quick(img, params)

        import image_viewer.core.adjustment_controller as adj_mod
        monkeypatch.setattr(adj_mod, "apply_clarity", counted_clarity)
        monkeypatch.setattr(adj_mod, "compute_quick_fix_stage", counted_quick)

        try:
            controller.preview(AdjustmentParams(auto_enhance=True, clarity=True, style_id="japanese_air", style_strength=80))
            _wait_adjustments(qtbot, controller)
            controller.preview(AdjustmentParams(auto_enhance=True, clarity=True, style_id="japanese_air", style_strength=40))
            _wait_adjustments(qtbot, controller)

            assert calls["clarity"] == 1
            assert calls["quick"] == 1
        finally:
            controller.shutdown()
            model.clear()


class TestFilterPanelAndWindowIntegration:
    """右側濾鏡 UI、同步縮圖重建、互斥按鈕、舊版選單與 Undo/Redo 整合測試。"""

    def test_filter_panel_interactions_thumbnails_and_legacy_menu(self, qtbot, tmp_path):
        win = ImageEditorWindow(Config(), persist_preferences=False)
        qtbot.addWidget(win)
        try:
            fp = win.filter_panel
            assert set(fp.quick_fix_buttons.keys()) == {"auto_enhance", "auto_contrast", "auto_wb", "clarity"}
            assert len(fp.style_cards) == 6
            assert fp.strength_slider.value() == DEFAULT_STYLE_STRENGTH
            assert not fp.strength_slider.isEnabled()

            # 載入圖片後應於主執行緒同步建立縮圖
            src = _make_gradient_rgba(96, 64)
            original_bytes = src.tobytes()
            win.model.load_new_image(src, str(tmp_path / "portrait.png"))
            assert not fp.style_cards["japanese_air"].icon().isNull()

            # 點選「自動對比」再點「自動增強」應觸發互斥
            fp.quick_fix_buttons["auto_contrast"].setChecked(True)
            _wait_adjustments(qtbot, win.adjustments)
            fp.quick_fix_buttons["auto_enhance"].setChecked(True)
            _wait_adjustments(qtbot, win.adjustments)
            assert fp.quick_fix_buttons["auto_enhance"].isChecked()
            assert not fp.quick_fix_buttons["auto_contrast"].isChecked()

            # 選取熱門風格啟用強度滑桿並即時預覽（不破壞原圖）
            fp.style_cards["fuji_film"].click()
            _wait_adjustments(qtbot, win.adjustments)
            assert fp.selected_style_id == "fuji_film"
            assert fp.strength_slider.isEnabled()
            assert win.model.display_image.tobytes() != original_bytes
            assert win.model.image.tobytes() == original_bytes

            # 調整強度與再點取消風格應保留滑桿數值但停用滑桿
            fp.strength_slider.setValue(45)
            _wait_adjustments(qtbot, win.adjustments)
            fp.style_cards["fuji_film"].click()
            _wait_adjustments(qtbot, win.adjustments)
            assert fp.selected_style_id is None
            assert not fp.strength_slider.isEnabled()
            assert fp.strength_slider.value() == 45

            # 再次選中風格並套用 -> 建立單筆 Undo 歷史並重建縮圖
            fp.style_cards["warm_vintage"].click()
            _wait_adjustments(qtbot, win.adjustments)
            win.apply_adjustments()
            assert len(win.model.undo_stack) == 1
            assert not win.adjustments.active
            assert fp.selected_style_id is None
            assert fp.strength_slider.value() == DEFAULT_STYLE_STRENGTH

            win.undo()
            assert win.model.image.tobytes() == original_bytes

            # 切換至非圖片（影片／清圖）應重設縮圖與選取狀態
            win.model.set_current_media(str(tmp_path / "clip.mp4"))
            assert win.model.image is None
            icon_pm = fp.style_cards["japanese_air"].icon().pixmap(fp.style_cards["japanese_air"].iconSize())
            assert icon_pm.toImage().pixelColor(10, 10).alpha() == 0

            # 驗證「編輯 → 舊版濾鏡」5 顆舊版濾鏡遷移
            legacy_titles = [act.text() for act in win.legacy_filter_actions]
            assert legacy_titles == ["反轉圖片", "轉為灰階", "模糊", "銳化", "懷舊"]
        finally:
            win.adjustments.cancel()
            qtbot.waitUntil(lambda: not win.adjustments.worker.is_busy, timeout=5000)
            win.model.set_unsaved_changes(False)
            win.close()

    def test_strength_slider_double_click_resets_to_80(self, qtbot):
        win = ImageEditorWindow(Config(), persist_preferences=False)
        qtbot.addWidget(win)
        try:
            win.model.load_new_image(_make_gradient_rgba(32, 32), "dbl.png")
            fp = win.filter_panel
            fp.style_cards["japanese_air"].click()
            _wait_adjustments(qtbot, win.adjustments)
            fp.strength_slider.setValue(25)
            assert fp.strength_slider.default_value == 80
            assert fp.strength_slider.isEnabled()
            # 模擬雙擊重設回預設值 80
            fp.strength_slider.setValue(fp.strength_slider.default_value)
            fp.strength_slider.reset_requested.emit()
            _wait_adjustments(qtbot, win.adjustments)
            assert fp.strength_slider.value() == 80
            assert fp.strength_value_label.text() == "80%"
        finally:
            win.adjustments.cancel()
            qtbot.waitUntil(lambda: not win.adjustments.worker.is_busy, timeout=5000)
            win.model.set_unsaved_changes(False)
            win.close()

    def test_scheme_a_layout_collapsible_manual_section_and_sticky_footer(self, qtbot):
        win = ImageEditorWindow(Config(), persist_preferences=False)
        qtbot.addWidget(win)
        try:
            win.show()
            win.model.load_new_image(_make_gradient_rgba(32, 32), "scheme_a.png")
            section = win.manual_adjust_section
            assert isinstance(section.header_button, QPushButton)
            assert not section.is_expanded()
            assert section.content_widget.isHidden()
            assert section.header_button.text().startswith("▸")
            assert win.histogram_widget.maximumHeight() <= 96

            toggled_events = []
            section.toggled.connect(toggled_events.append)

            # Footer 必須固定在調整頁籤內，且不位於捲動內容元件底下
            assert win.adjustments_footer.parentWidget() is win.adjustments_panel
            assert not win.adjustments_scroll_area.widget().isAncestorOf(win.adjustments_footer)
            assert win.adjustments_scroll_area.widget().isAncestorOf(win.filter_panel)

            # 點擊展開並拉動手動滑桿後應出現「已調整」提示
            section.header_button.click()
            assert toggled_events == [True]
            assert section.is_expanded()
            assert not section.content_widget.isHidden()
            assert section.header_button.text().startswith("▾")

            win.brightness_slider.setValue(130)
            _wait_adjustments(qtbot, win.adjustments)
            assert "已調整" in section.header_button.text()

            # 重設後提示消除，且可再次收合
            win.reset_adjustments()
            assert "已調整" not in section.header_button.text()
            section.header_button.click()
            assert toggled_events == [True, False]
            assert not section.is_expanded()
        finally:
            win.adjustments.cancel()
            qtbot.waitUntil(lambda: not win.adjustments.worker.is_busy, timeout=5000)
            win.model.set_unsaved_changes(False)
            win.close()


def _make_red_blue_halves(width: int = 40, height: int = 20) -> Image.Image:
    image = Image.new("RGB", (width, height), (255, 0, 0))
    image.paste((0, 0, 255), (width // 2, 0, width, height))
    return image


def test_histograms_after_lut_uses_true_luma_distribution():
    """高飽和雙色圖的亮度只集中在 29 與 76，不能以通道直方圖加權近似。"""
    image = _make_red_blue_halves()
    _, luma_hist = filter_presets._histograms_after_lut(image, filter_presets.IDENTITY_RGB_LUT)
    assert {idx for idx, count in enumerate(luma_hist) if count} == {29, 76}


def test_wb_plus_contrast_stretches_saturated_two_colour_image():
    """舊的加權近似會得到 [0, 255] 而不拉伸；真實亮度範圍應產生非單位 LUT。"""
    image = _make_red_blue_halves()
    lut, quick_sat = compute_quick_fix_stage(image, AdjustmentParams(auto_wb=True, auto_contrast=True))
    assert quick_sat == 1.0
    assert lut != filter_presets.IDENTITY_RGB_LUT


def test_strength_slider_drag_only_previews_on_release(qtbot):
    from image_viewer.ui.filter_panel import FilterPanel

    panel = FilterPanel(Config())
    qtbot.addWidget(panel)
    panel.style_cards["fuji_film"].click()
    emitted = []
    panel.filter_changed.connect(lambda: emitted.append(panel.strength_slider.value()))

    panel.strength_slider.setSliderDown(True)
    for value in (70, 60, 50, 40):
        panel.strength_slider.setValue(value)
    assert emitted == []
    assert panel.strength_value_label.text() == "40%"

    panel.strength_slider.setSliderDown(False)
    assert emitted == [40]

    panel.strength_slider.setValue(55)  # 鍵盤／滾輪／雙擊歸位：非拖動變更立即預覽
    assert emitted == [40, 55]


def test_thumbnail_rebuild_handles_large_and_rgba_images(qtbot):
    from image_viewer.ui.filter_panel import FilterPanel

    panel = FilterPanel(Config())
    qtbot.addWidget(panel)
    for image in (Image.new("RGB", (3000, 2000), (90, 120, 150)), _make_gradient_rgba(30, 500)):
        panel.rebuild_thumbnails(image)
        for card in panel.style_cards.values():
            assert not card.icon().isNull()
        image.close()
