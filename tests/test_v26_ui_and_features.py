"""v2.6.0 UI 重製與核心功能升級的單元與回歸測試。"""

import os

from PIL import Image
from PyQt6.QtCore import QEvent, QPointF, QSize, Qt
from PyQt6.QtGui import QIcon, QKeyEvent, QMouseEvent

from image_viewer.config import Config
from image_viewer.core.editor_window import ImageEditorWindow
from image_viewer.core.preferences import UserPreferences
from image_viewer.duplicate_checker.core.comparator import DuplicateGroup, ImageComparator
from image_viewer.duplicate_checker.core.hash_cache import HashCache
from image_viewer.duplicate_checker.core.hasher import ImageInfo
from image_viewer.duplicate_checker.ui.main_window import MainWindow as DuplicateCheckerWindow
from image_viewer.duplicate_checker.ui.preview_panel import PreviewPanel
from image_viewer.duplicate_checker.ui.results_panel import ResultsPanel
from image_viewer.duplicate_checker.ui.scan_panel import ScanPanel
from image_viewer.ui.icons import VectorIconEngine, create_app_icon, create_icon
from image_viewer.ui.theme_manager import ThemeManager


def test_vector_icons_and_app_icon_are_non_empty(qapp):
    icon_names = [
        "document-open", "document-save", "document-save-as", "application-exit",
        "edit-undo", "edit-redo", "zoom-in", "zoom-out", "zoom-fit-best",
        "zoom-original", "view-compare", "go-previous", "go-next",
        "object-rotate-left", "object-rotate-right", "object-flip-horizontal",
        "object-flip-vertical", "transform-scale", "preferences-desktop-theme",
        "system-search", "help-about", "folder-add", "folder-remove",
        "trash", "folder-move", "eye", "crop", "fullscreen", "info-hud", "batch-convert",
        "panel-bottom", "panel-right",
    ]
    tm = ThemeManager(qapp)
    orig_palette = qapp.palette()
    orig_style = qapp.styleSheet()
    try:
        for theme in ("dark", "light"):
            tm.apply_theme(theme)
            for name in icon_names:
                icon = create_icon(name)
                engine = VectorIconEngine(name)
                for mode in (QIcon.Mode.Normal, QIcon.Mode.Disabled):
                    pm = icon.pixmap(24, 24, mode)
                    assert not pm.isNull(), f"{theme}/{name}/{mode}"
                    img = pm.toImage()
                    assert img.hasAlphaChannel(), f"{theme}/{name}/{mode} 缺少透明通道"
                    w, h = img.width(), img.height()
                    for cx, cy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
                        assert img.pixelColor(cx, cy).alpha() == 0, f"{theme}/{name}/{mode} ({cx},{cy}) 非透明"
                    opaque = sum(
                        1 for x in range(w) for y in range(h) if img.pixelColor(x, y).alpha() > 0
                    )
                    assert 0 < opaque < w * h, f"{theme}/{name}/{mode} opaque={opaque}"

                scaled_pm = engine.scaledPixmap(QSize(24, 24), QIcon.Mode.Normal, QIcon.State.Off, 2.0)
                assert scaled_pm.devicePixelRatio() == 2.0
                scaled_img = scaled_pm.toImage()
                assert scaled_img.width() == 48 and scaled_img.height() == 48
                assert scaled_img.pixelColor(0, 0).alpha() == 0
                assert scaled_img.pixelColor(47, 47).alpha() == 0
    finally:
        qapp.setPalette(orig_palette)
        qapp.setStyleSheet(orig_style)

    app_icon = create_app_icon()
    assert not app_icon.pixmap(48, 48).isNull()


def test_user_preferences_persistence_and_fallback(tmp_path):
    pref_file = tmp_path / "prefs.json"
    prefs = UserPreferences(pref_file)
    assert prefs.load() == {}

    assert prefs.save({"theme": "light", "width": 1280, "recent_files": ["a.png"]})
    loaded = prefs.load()
    assert loaded["theme"] == "light"
    assert loaded["width"] == 1280

    pref_file.write_text("{corrupt-json", encoding="utf-8")
    assert prefs.load() == {}

    recent = UserPreferences.push_recent_file(["a.png", "b.png"], "A.png" if os.name == "nt" else "a.png")
    assert len(recent) == 2


def test_main_window_startup_page_peek_and_double_click(qtbot, tmp_path):
    pref_file = tmp_path / "prefs.json"
    window = ImageEditorWindow(Config(), persist_preferences=True, preferences_path=str(pref_file))
    qtbot.addWidget(window)
    window.show()
    try:
        # 啟動頁應為獨立頁面，且工具列翻轉按鈕皆有圖示
        assert window.central_stack.currentWidget() is window.startup_page
        assert not window.flip_horizontal_action.icon().isNull()
        assert not window.flip_vertical_action.icon().isNull()
        assert window.zoom_entry.parent() is window.zoom_controls_widget
        assert window.zoom_controls_widget.width() <= 280

        # 載入圖片後切至畫布頁，並驗證雙擊切換 100% / 最適
        source = Image.new("RGBA", (2000, 1200), (40, 80, 120, 255))
        window.model.load_new_image(source, str(tmp_path / "photo.png"))
        window.fit_to_window()
        window._update_ui_state()
        assert window.central_stack.currentWidget() is window.scroll_area
        assert window.is_fit_to_window_mode

        dbl = QMouseEvent(
            QEvent.Type.MouseButtonDblClick,
            QPointF(50, 50),
            QPointF(50, 50),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        window.eventFilter(window.image_label, dbl)
        assert not window.is_fit_to_window_mode
        assert abs(window.model.scale - 1.0) < 1e-6

        window.eventFilter(window.image_label, dbl)
        assert window.is_fit_to_window_mode

        # 調整期間按住 '\' 暫時顯示原圖，放開後回到預覽
        window.brightness_slider.setValue(150)
        window.ui_manager.on_fine_tune_slider_released()
        qtbot.waitUntil(lambda: not window.adjustments.worker.is_busy, timeout=4000)
        assert window.model.display_image is window.model.preview_image

        press = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backslash, Qt.KeyboardModifier.NoModifier)
        release = QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Backslash, Qt.KeyboardModifier.NoModifier)
        window.keyPressEvent(press)
        assert window.model.display_image is window.model.image
        window.keyReleaseEvent(release)
        assert window.model.display_image is window.model.preview_image
    finally:
        window.adjustments.cancel()
        qtbot.waitUntil(lambda: not window.adjustments.worker.is_busy, timeout=4000)
        window.model.set_unsaved_changes(False)
        window.close()

    saved = UserPreferences(pref_file).load()
    assert "width" in saved and "theme" in saved


def test_hash_cache_and_comparator_incremental(tmp_path):
    cache = HashCache(tmp_path / "cache.db")
    p1 = tmp_path / "one.png"
    p2 = tmp_path / "two.png"
    Image.new("RGB", (32, 32), "red").save(p1)
    Image.new("RGB", (32, 32), "red").save(p2)

    comp = ImageComparator(mode="both", hash_cache=cache)
    first = comp.process_files([p1, p2])
    assert len(first) == 2

    # 確認第二次命中快取（檔案未變更）
    st1 = p1.stat()
    hits = cache.get_batch([(HashCache.normalize_key(p1), st1.st_mtime_ns, st1.st_size)], "md5", 0)
    assert len(hits) == 1

    # 修改檔案後 mtime / size 改變應使舊快取失效
    p1.write_bytes(p1.read_bytes() + b"\x00")
    st1_after = p1.stat()
    hits_after = cache.get_batch(
        [(HashCache.normalize_key(p1), st1_after.st_mtime_ns, st1_after.st_size)], "md5", 0
    )
    assert hits_after == {}


def test_duplicate_group_strategies(tmp_path):
    p_small = tmp_path / "z_small.png"
    p_large = tmp_path / "a_large_long_name.png"
    p_short = tmp_path / "b.png"
    Image.new("RGB", (10, 10)).save(p_small)
    Image.new("RGB", (80, 80)).save(p_large)
    Image.new("RGB", (20, 20)).save(p_short)
    os.utime(p_small, (1_000_000, 1_000_000))
    os.utime(p_large, (2_000_000, 2_000_000))
    os.utime(p_short, (3_000_000, 3_000_000))

    group = DuplicateGroup(0, [ImageInfo(p_small), ImageInfo(p_large), ImageInfo(p_short)], "similar")
    assert group.get_best_image("highest_quality").filepath == p_large
    assert group.get_best_image("oldest").filepath == p_small
    assert group.get_best_image("newest").filepath == p_short
    assert group.get_best_image("shortest_path").filepath == p_short


def test_duplicate_checker_panels_and_preview_exif(qtbot, tmp_path):
    scan_panel = ScanPanel()
    qtbot.addWidget(scan_panel)
    assert not scan_panel._scan_btn.isEnabled()

    folder = tmp_path / "pics"
    folder.mkdir()
    assert scan_panel.add_folders([str(folder)]) == 1
    assert scan_panel._scan_btn.isEnabled()

    scan_panel._mode_combo.setCurrentText("僅精確比對")
    assert not scan_panel._algo_combo.isEnabled()
    assert not scan_panel._threshold_spin.isEnabled()

    # 預覽面板：無圖時隱藏資訊卡；載入 EXIF 旋轉圖應校正為 (20, 40)
    preview = PreviewPanel()
    qtbot.addWidget(preview)
    assert preview._info_card.isHidden()

    rot_path = tmp_path / "rot.jpg"
    src = Image.new("RGB", (40, 20), "blue")
    exif = src.getexif()
    exif[274] = 6
    src.save(rot_path, exif=exif)
    preview.show_image(str(rot_path))
    assert not preview._info_card.isHidden()
    assert preview._original_pixmap.size().width() == 20
    assert preview._original_pixmap.size().height() == 40
    preview.show_comparison(str(rot_path), str(rot_path))
    assert not preview._comparison_view.left.item.pixmap().isNull()

    # 結果面板：篩選器、策略切換與非同步縮圖
    p2 = tmp_path / "other.jpg"
    Image.new("RGB", (10, 10), "green").save(p2)
    results = ResultsPanel()
    qtbot.addWidget(results)
    results.set_results([
        DuplicateGroup(0, [ImageInfo(rot_path), ImageInfo(p2)], "exact"),
        DuplicateGroup(1, [ImageInfo(rot_path), ImageInfo(p2)], "similar"),
    ])
    qtbot.waitUntil(lambda: not results._tree.topLevelItem(0).child(0).icon(0).isNull(), timeout=4000)
    results._filter_combo.setCurrentIndex(1)
    assert results._tree.topLevelItemCount() == 1
    results.shutdown()

    # 重複檢查器主視窗整合主視窗主題
    win = DuplicateCheckerWindow()
    qtbot.addWidget(win)
    win.close()
