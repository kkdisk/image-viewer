"""v2.7.0 核心編輯與格式完整度功能的單元與整合測試。"""

import os
import stat
import zipfile

from PIL import Image
from PyQt6.QtCore import Qt

from image_viewer.config import Config
from image_viewer.core.animation_controller import AnimationController, load_animation_frames
from image_viewer.core.archive_manager import ArchiveManager
from image_viewer.core.batch_converter import (
    BatchConvertOptions,
    BatchConvertWorker,
    collect_image_files,
    convert_single_image,
    resolve_output_path,
)
from image_viewer.core.editor_window import ImageEditorWindow
from image_viewer.core.exif_utils import ExifDecoder
from image_viewer.core.image_fullscreen_controller import ImageFullscreenController, build_hud_text
from image_viewer.core.media_types import MediaKind, classify_media_path
from image_viewer.ui.batch_convert_dialog import BatchConvertDialog
from image_viewer.ui.crop_dialog import CropDialog, clamp_crop_box


# === 1. ZIP / CBZ 圖包支援與安全驗證 ===

def test_archive_manager_extracts_zip_and_cbz(tmp_path):
    img_path = tmp_path / "page1.png"
    Image.new("RGB", (24, 24), "navy").save(img_path)

    for ext in (".zip", ".cbz"):
        arc = tmp_path / f"comic{ext}"
        with zipfile.ZipFile(arc, "w") as zf:
            zf.write(img_path, "chapter1/page1.png")

        cfg = Config()
        assert classify_media_path(str(arc), cfg) == MediaKind.ARCHIVE

        mgr = ArchiveManager()
        try:
            ok, out_dir = mgr.extract(str(arc))
            assert ok, out_dir
            assert os.path.isfile(os.path.join(out_dir, "chapter1", "page1.png"))
        finally:
            mgr.cleanup()


def test_zip_security_validation_rejects_traversal_symlink_and_bomb(tmp_path):
    # 路徑遍歷
    bad_zip = tmp_path / "traversal.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../evil.png", b"bad")
    mgr = ArchiveManager()
    ok, msg = mgr.extract(str(bad_zip))
    assert not ok and "不安全路徑" in msg

    # 符號連結
    sym_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        info = zipfile.ZipInfo("link.png")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, b"/etc/passwd")
    ok, msg = mgr.extract(str(sym_zip))
    assert not ok and "符號連結" in msg

    # 實時串流寫入超過單檔／總大小限制（防偽造 header 的 ZIP Bomb）
    bomb_zip = tmp_path / "bomb.cbz"
    with zipfile.ZipFile(bomb_zip, "w") as zf:
        zf.writestr("big.bin", b"A" * 4096)
    small_mgr = ArchiveManager(max_files=10, max_single_file_size=1024, max_total_size=2048)
    ok, msg = small_mgr.extract(str(bomb_zip))
    assert not ok and "過大" in msg


# === 2. 互動式裁切 ===

def test_clamp_crop_box_respects_bounds_and_aspect_ratio():
    # 超出邊界夾限
    assert clamp_crop_box((-10, -5, 500, 400), (200, 150)) == (0, 0, 200, 150)
    # 1:1 比例鎖定
    x, y, w, h = clamp_crop_box((20, 20, 120, 60), (200, 200), aspect_ratio=1.0)
    assert (x, y) == (20, 20) and w == h == 120
    # 16:9 接近下邊界時回推寬高不超出
    x2, y2, w2, h2 = clamp_crop_box((0, 100, 320, 180), (320, 190), aspect_ratio=16.0 / 9.0)
    assert y2 + h2 <= 190
    assert x2 + w2 <= 320
    assert abs((w2 / h2) - (16.0 / 9.0)) < 0.05


def test_crop_dialog_syncs_spinboxes_and_editor_undo_redo(qtbot, tmp_path):
    img = Image.new("RGBA", (120, 80), (20, 120, 220, 255))
    dlg = CropDialog(img)
    qtbot.addWidget(dlg)

    dlg.x_spin.setValue(10)
    dlg.y_spin.setValue(10)
    dlg.w_spin.setValue(60)
    dlg.h_spin.setValue(40)
    assert dlg.canvas.box() == (10, 10, 60, 40)

    dlg.accept()
    assert dlg.result() == CropDialog.DialogCode.Accepted
    x, y, w, h = dlg.canvas.box()
    assert (x, y, x + w, y + h) == (10, 10, 70, 50)

    # 測試主視窗透過 _apply_effect 套用裁切與 Undo/Redo
    win = ImageEditorWindow(Config())
    qtbot.addWidget(win)
    win.model.load_new_image(img.copy(), str(tmp_path / "pic.png"))
    try:
        crop_box = (10, 10, 70, 50)
        win._apply_effect(lambda im: im.crop(crop_box))
        qtbot.waitUntil(lambda: win.model.image.size == (60, 40), timeout=4000)
        win.undo()
        assert win.model.image.size == (120, 80)
        win.redo()
        assert win.model.image.size == (60, 40)
    finally:
        win.model.set_unsaved_changes(False)
        win.close()


# === 3. 動畫圖片播放（GIF / Animated WebP） ===

def test_animation_controller_gif_webp_and_static_image(qtbot, tmp_path):
    gif_path = tmp_path / "anim.gif"
    webp_path = tmp_path / "anim.webp"
    static_path = tmp_path / "static.png"
    frames = [Image.new("RGB", (32, 32), c) for c in ("red", "green", "blue")]
    frames[0].save(gif_path, save_all=True, append_images=frames[1:], duration=[50, 80, 120], loop=0)
    frames[0].save(webp_path, save_all=True, append_images=frames[1:], duration=60, loop=0)
    frames[0].save(static_path)

    loaded_gif = load_animation_frames(str(gif_path), 1_000_000, max_frames=300)
    assert loaded_gif is not None
    gif_frames, gif_durs = loaded_gif
    assert len(gif_frames) == 3 and gif_durs == [50, 80, 120]
    for f in gif_frames:
        f.close()

    # 尊重 max_frames 上限
    capped, _ = load_animation_frames(str(webp_path), 1_000_000, max_frames=2)
    assert len(capped) == 2
    for f in capped:
        f.close()

    assert load_animation_frames(str(static_path), 1_000_000) is None

    ctrl = AnimationController(config=Config())
    assert ctrl.load_path(str(gif_path))
    assert ctrl.is_animated and ctrl.is_playing and ctrl.frame_count == 3
    ctrl.step_frame(1)
    assert not ctrl.is_playing and ctrl.current_index == 1
    ctrl.seek_frame(2)
    assert ctrl.current_index == 2
    ctrl.clear()
    assert not ctrl.is_animated and ctrl.frame_count == 0


# === 4. 圖片全螢幕模式 ＋ EXIF HUD ===

def test_build_hud_text_and_fullscreen_controller(qtbot, tmp_path):
    photo = tmp_path / "shot.jpg"
    im = Image.new("RGB", (100, 50), "gray")
    exif = im.getexif()
    exif[271] = "Fujifilm"
    exif[272] = "X-T5"
    exif[33437] = 2.8
    exif[34855] = 400
    exif[36867] = "2026:11:30 10:00:00"
    im.save(photo, exif=exif)

    hud = build_hud_text(str(photo), im, 1.5, exif, ExifDecoder())
    assert "shot.jpg" in hud
    assert "100 × 50" in hud
    assert "150.0%" in hud
    assert "Fujifilm X-T5" in hud
    assert "f/2.8" in hud and "ISO 400" in hud

    win = ImageEditorWindow(Config())
    qtbot.addWidget(win)
    win.show()
    win.model.load_new_image(im, str(photo))
    win._update_ui_state()
    try:
        ctrl: ImageFullscreenController = win.image_fullscreen_controller
        ctrl.refresh_hud(exif)
        assert ctrl.hud_overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        ctrl.toggle_hud()
        assert ctrl.hud_visible and ctrl.hud_overlay.isVisible()

        ctrl.toggle_fullscreen()
        assert ctrl.is_fullscreen
        assert not win.menuBar().isVisible()
        assert not win.statusBar().isVisible()

        ctrl.exit()
        assert not ctrl.is_fullscreen
        assert win.menuBar().isVisible()
        assert win.statusBar().isVisible()
    finally:
        win.model.set_unsaved_changes(False)
        win.close()


def test_fullscreen_arrow_keys_and_nav_buttons_switch_media(qtbot, tmp_path):
    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.png"
    Image.new("RGB", (60, 40), "red").save(p1)
    Image.new("RGB", (60, 40), "blue").save(p2)

    win = ImageEditorWindow(Config())
    qtbot.addWidget(win)
    win.show()
    win.load_media(str(p1))
    qtbot.waitUntil(lambda: os.path.normcase(win.model.current_path or "") == os.path.normcase(str(p1)), timeout=4000)

    try:
        ctrl = win.image_fullscreen_controller
        ctrl.toggle_fullscreen()
        assert ctrl.is_fullscreen
        assert win.image_label.toolTip() == ""
        assert ctrl._next_btn.isVisible()
        assert not ctrl._prev_btn.isEnabled() and ctrl._next_btn.isEnabled()

        # 焦點在 scroll_area 時按右方向鍵應切換至下一張而非被捲軸吞掉
        win.scroll_area.setFocus()
        qtbot.keyClick(win.scroll_area, Qt.Key.Key_Right)
        qtbot.waitUntil(lambda: os.path.normcase(win.model.current_path or "") == os.path.normcase(str(p2)), timeout=4000)
        assert ctrl._counter_label.text() == "2 / 2"
        assert ctrl._prev_btn.isEnabled() and not ctrl._next_btn.isEnabled()

        # 按左方向鍵或點擊浮動 ‹ 按鈕切回第一張
        qtbot.keyClick(win.scroll_area, Qt.Key.Key_Left)
        qtbot.waitUntil(lambda: os.path.normcase(win.model.current_path or "") == os.path.normcase(str(p1)), timeout=4000)

        ctrl._next_btn.click()
        qtbot.waitUntil(lambda: os.path.normcase(win.model.current_path or "") == os.path.normcase(str(p2)), timeout=4000)

        # 全螢幕下 I 鍵可切換 HUD，F11 可退出全螢幕並恢復 Tooltip
        qtbot.keyClick(win.scroll_area, Qt.Key.Key_I)
        assert ctrl.hud_visible and ctrl.hud_overlay.isVisible()

        qtbot.keyClick(win.scroll_area, Qt.Key.Key_F11)
        assert not ctrl.is_fullscreen
        assert not ctrl._next_btn.isVisible()
        assert win.image_label.toolTip() != ""

        # 一般模式下焦點在可見縮放輸入框時，左右鍵不可誤切換圖片
        win.zoom_entry.setFocus()
        qtbot.keyClick(win.zoom_entry, Qt.Key.Key_Left)
        assert os.path.normcase(win.model.current_path or "") == os.path.normcase(str(p2))
    finally:
        win.model.set_unsaved_changes(False)
        win.close()


# === 5. 批次轉檔與清除 EXIF ===

def test_batch_converter_resize_strip_exif_and_no_overwrite(qtbot, tmp_path):
    src_dir = tmp_path / "src"
    sub_dir = src_dir / "nested"
    out_dir = tmp_path / "out"
    sub_dir.mkdir(parents=True)

    p1 = src_dir / "big.jpg"
    p2 = sub_dir / "small.png"
    big = Image.new("RGB", (400, 200), "purple")
    exif = big.getexif()
    exif[271] = "SecretCam"
    exif[36867] = "2026:11:30 12:00:00"
    big.save(p1, exif=exif)
    Image.new("RGBA", (80, 60), "teal").save(p2)

    found = collect_image_files([str(src_dir)], Config().SUPPORTED_IMAGE_EXTENSIONS)
    assert len(found) == 2

    opts_strip = BatchConvertOptions(
        output_format="WEBP",
        quality=80,
        max_edge=200,
        strip_exif=True,
        overwrite=False,
        output_dir=str(out_dir),
    )
    out1, _before, _after = convert_single_image(str(p1), opts_strip, Config())
    with Image.open(out1) as res1:
        assert res1.format == "WEBP"
        assert res1.size == (200, 100)
        assert len(res1.getexif()) == 0

    # 小於 max_edge 時不應放大
    out2, _, _ = convert_single_image(str(p2), opts_strip, Config())
    with Image.open(out2) as res2:
        assert res2.size == (80, 60)

    # overwrite=False 同檔再轉應產生 _1 檔名
    next_path = resolve_output_path(str(p1), opts_strip)
    assert next_path.name == "big_1.webp"

    # strip_exif=False 應保留 EXIF
    opts_keep = BatchConvertOptions(
        output_format="JPEG", quality=90, max_edge=0, strip_exif=False, overwrite=True, output_dir=str(out_dir)
    )
    kept_out, _, _ = convert_single_image(str(p1), opts_keep, Config())
    with Image.open(kept_out) as kept:
        assert kept.getexif().get(271) == "SecretCam"

    # 背景 Worker 與對話框執行
    worker = BatchConvertWorker([str(p1)], opts_strip, Config())
    summaries = []
    worker.finished_summary.connect(summaries.append)
    worker.start()
    qtbot.waitUntil(lambda: len(summaries) == 1, timeout=5000)
    worker.wait()
    assert summaries[0].succeeded == 1 and summaries[0].failed == 0

    dlg = BatchConvertDialog(Config())
    qtbot.addWidget(dlg)
    assert dlg.add_paths([str(src_dir)]) == 2
    assert dlg.add_paths([str(src_dir)]) == 0
    dlg.close()
