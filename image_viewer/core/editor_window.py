import os
import gc
import logging
import traceback
from typing import Any, Callable, Dict, Optional

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QFileDialog, QMessageBox, QStatusBar,
    QProgressBar, QListWidgetItem,
)
from PyQt6.QtGui import (
    QPixmap, QCursor, QDropEvent, QCloseEvent, QResizeEvent, QKeyEvent, QWheelEvent, QDragEnterEvent
)
from PyQt6.QtCore import Qt, pyqtSlot, QThread, pyqtSignal, QEvent, QTimer, QPoint

from PIL import Image

from image_viewer.config import Config
from image_viewer.core.workers import AsyncImageLoader
from image_viewer.core.archive_workflow import ArchiveWorkflowMixin
from image_viewer.core.effect_controller import EffectController
from image_viewer.core.adjustment_controller import AdjustmentController
from image_viewer.core.comparison_controller import ComparisonController
from image_viewer.core.exif_utils import ExifDecoder
from image_viewer.core.pixmap_cache import PixmapCache
from image_viewer.core.preferences import UserPreferences
from image_viewer.core.image_save import atomic_save
from image_viewer.core.image_ops import normalize_and_validate_image_path, compute_fine_tune_factors, parse_zoom_input
from image_viewer.ui.ui_manager import UIManager
from image_viewer.ui.theme_manager import ThemeManager
from image_viewer.ui.widgets import MagnifierWindow
from image_viewer.utils.decorators import requires_image
from image_viewer.core.image_model import ImageModel
from image_viewer.core.media_types import MediaKind, classify_media_path, first_supported_file
from image_viewer.core.animation_controller import AnimationController
from image_viewer.core.image_fullscreen_controller import ImageFullscreenController
from image_viewer.core.video_controller import VideoController
from image_viewer.core.filmstrip_controller import FilmstripController
from image_viewer.core.video_fullscreen_controller import VideoFullscreenController


class ImageEditorWindow(ArchiveWorkflowMixin, QMainWindow):
    """圖片編輯器的主視窗。"""
    request_load_image = pyqtSignal(str, int)

    def __init__(
        self,
        config: Config,
        persist_preferences: bool = False,
        preferences_path: Optional[str] = None,
    ) -> None:
        super().__init__()
        self.config = config
        self._persist_preferences = persist_preferences
        self._preferences = (
            UserPreferences(preferences_path) if (persist_preferences or preferences_path) else None
        )
        prefs = self._preferences.load() if self._preferences else {}
        self._recent_files: list[str] = list(prefs.get("recent_files", []))

        # --- Model Initialization ---
        self.model = ImageModel(self.config)
        self.model.image_loaded.connect(self._on_model_image_loaded)
        self.model.preview_changed.connect(self._on_model_image_loaded)
        self.model.image_cleared.connect(self._on_model_image_cleared)
        self.model.scale_changed.connect(self._on_model_scale_changed)
        self.model.unsaved_changes_changed.connect(self._on_model_unsaved_changes_changed)
        self.model.error_occurred.connect(self._handle_load_error)

        # --- UI State ---
        self._current_exif_data: Optional[Dict] = None
        self.pixmap_cache = PixmapCache(self.config.CACHE_STATS_LOG_INTERVAL)
        self.is_panning: bool = False
        self.pan_start_pos: Optional[QPoint] = None
        self.is_fit_to_window_mode: bool = True
        self.has_unsaved_changes: bool = False
        self.is_video_mode: bool = False
        self.magnifier_enabled: bool = False
        self.magnifier_factor: float = self.config.MAGNIFIER_DEFAULT_FACTOR
        self.magnifier_window: Optional[MagnifierWindow] = None
        self._exif_decoder = ExifDecoder()

        self._setup_archive_workflow()

        self.effect_controller = EffectController(self)
        self.adjustments = AdjustmentController(self.model, self)
        self._effect_document_version = -1
        self.effect_controller.result_ready.connect(self._handle_effect_result)
        self.effect_controller.error_occurred.connect(self._handle_effect_error)
        self.image_loader_thread = QThread()
        self._load_request_id = 0
        self._close_after_image_load = False
        self._closing_requested = False
        self._pending_image_path: Optional[str] = None
        self._image_load_cursor_active = False
        self.image_loader = AsyncImageLoader(self.config)
        self.image_loader.moveToThread(self.image_loader_thread)
        self.image_loader.image_loaded.connect(self._on_image_loaded)
        self.image_loader.load_failed.connect(self._on_load_failed)
        self.request_load_image.connect(self.image_loader.start_loading)
        self.image_loader.load_progress.connect(self._update_load_progress)
        self.image_loader_thread.start()

        self.setWindowTitle(self.config.BASE_WINDOW_TITLE)
        self.setGeometry(100, 100, *self.config.DEFAULT_WINDOW_SIZE)
        self.setAcceptDrops(True)
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        self.theme_manager = ThemeManager(QApplication.instance())
        self.theme_manager.apply_theme(prefs.get("theme", self.config.DEFAULT_THEME))
        self.theme_manager.register_window(self)

        self.ui_manager = UIManager(self, self.config)
        self.ui_manager.setup_ui()
        self.comparison = ComparisonController(self.model, self.comparison_view, self.config, self)
        self.comparison_view.reference_requested.connect(self.choose_reference)
        self.comparison_view.right.view_changed.connect(lambda *_state: self.update_status_bar())
        self.comparison_view.status_changed.connect(self.update_status_bar)
        self.comparison.error_occurred.connect(lambda message: QMessageBox.warning(self, "參考圖片", message))
        self.video_controller = VideoController(
            self.video_widget, self.video_play_button, self.video_stop_button, self.video_position_slider,
            self.video_time_label, self.video_mute_button, self.video_volume_slider, self,
        )
        self.video_controller.error_occurred.connect(self._on_video_error)
        self.video_controller.status_changed.connect(self._on_video_status)
        self.video_fullscreen_controller = VideoFullscreenController(
            self, self.video_widget, self.video_page, self.video_controls,
            self.config.VIDEO_CONTROLS_HIDE_DELAY_MS, self,
        )
        self.animation_controller = AnimationController(self, self.scroll_area.viewport(), self.config)
        self.animation_controller.frame_changed.connect(lambda _frame: self._display_image())
        self.image_fullscreen_controller = ImageFullscreenController(
            self, self.scroll_area.viewport(), self._exif_decoder, self
        )
        self.ui_manager.create_actions()
        self.ui_manager.create_docks()
        self.filmstrip_controller = FilmstripController(self, self.model, self.filmstrip_widget, self.config, self)
        # Compatibility aliases for existing integrations and tests.
        self.filmstrip_item_map = self.filmstrip_controller.item_map
        self.resource_manager = self.filmstrip_controller.resource_manager
        self.ui_manager.create_menus()
        self.ui_manager.create_toolbars()

        self.image_label.installEventFilter(self)
        self.scroll_area.viewport().installEventFilter(self)

        self._memory_timer = QTimer(self)
        self._memory_timer.timeout.connect(self._check_memory_usage)
        self._memory_timer.start(self.config.MEMORY_CHECK_INTERVAL_MS)

        self.progress_bar: Optional[QProgressBar] = None

        self.status_bar.showMessage("準備就緒。請開啟圖片或影片。", 0)
        self.effect_controller.busy_changed.connect(self._update_ui_state)
        self.adjustments.changed.connect(self._adjustment_state_changed)
        self.adjustments.error_occurred.connect(lambda message: QMessageBox.warning(self, "調整失敗", message))
        UserPreferences.apply_to_window(self, prefs)
        UserPreferences.populate_recent_menu(getattr(self, "recent_files_menu", None), self._recent_files, self.load_media)
        self._update_ui_state()

    def _init_load_progress_bar(self) -> None:
        if getattr(self, "progress_bar", None) is not None:
            self._remove_progress_bar()
        bar = QProgressBar(self.status_bar)
        bar.setRange(0, 100)
        bar.setFixedSize(150, 16)
        bar.setTextVisible(False)
        self.status_bar.addPermanentWidget(bar)
        self.progress_bar = bar

    def load_media(self, path: str) -> None:
        if not self._prompt_to_save_if_needed():
            return
        if not self._stop_effect_thread():
            self.status_bar.showMessage("正在結束圖片效果處理，請稍後再試。", 3000)
            return
        if self.magnifier_window:
            self.magnifier_window.hide()
        try:
            normalized_path = os.path.normcase(os.path.normpath(path))
            media_kind = classify_media_path(normalized_path, self.config)
            if media_kind != MediaKind.VIDEO:
                self.video_fullscreen_controller.exit()
            if media_kind == MediaKind.ARCHIVE:
                self._load_archive(normalized_path)
                return
            if media_kind == MediaKind.UNSUPPORTED:
                raise ValueError(f"不支援的檔案格式: {os.path.splitext(path)[1].lower()}")
            max_size = self.config.MAX_VIDEO_FILE_SIZE if media_kind == MediaKind.VIDEO else self.config.MAX_IMAGE_FILE_SIZE
            normalized_path = normalize_and_validate_image_path(path, max_size)
        except FileNotFoundError as e:
            self._handle_load_error("檔案不存在", str(e), path)
            return
        except ValueError as e:
            self._handle_load_error("無效的檔案", str(e), path)
            return
        except Exception as e:
            self._handle_load_error("錯誤", f"處理檔案時發生錯誤: {e}", path)
            return
        if media_kind == MediaKind.VIDEO:
            self._load_video(normalized_path)
            return
        self.video_controller.clear()
        self.is_video_mode = False
        self._sync_central_view()
        self._load_request_id += 1
        self._pending_image_path = normalized_path
        self._update_ui_state()
        self._init_load_progress_bar()
        if not self._image_load_cursor_active:
            QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
            self._image_load_cursor_active = True
        self.status_bar.showMessage(f"正在載入 {os.path.basename(normalized_path)}...", 0)
        self.request_load_image.emit(normalized_path, self._load_request_id)

    def load_image(self, path: str) -> None: self.load_media(path)

    def _load_video(self, path: str) -> None:
        """切換至影片頁面並交由 Qt Multimedia 播放。"""
        self._load_request_id += 1
        self._pending_image_path = None
        self.comparison.clear()
        self.animation_controller.clear()
        self.compare_action.setChecked(False)
        self._finish_image_load_cursor()
        self._remove_progress_bar()
        self._cleanup_image_resources()
        self.video_controller.clear()
        self.model.set_current_media(path)
        self.is_video_mode = True
        self.image_fullscreen_controller.refresh_hud()
        self.central_stack.setCurrentWidget(self.video_page)
        self._display_exif_data(None)
        self.histogram_widget.update_histogram(None)
        self._update_file_list()
        self.video_controller.open(path)
        self._update_ui_state()
        logging.info(f"開始載入影片: {path}")

    @pyqtSlot(int, int)
    def _update_load_progress(self, value: int, request_id: int):
        if request_id != self._load_request_id:
            return
        if hasattr(self, 'progress_bar') and self.progress_bar is not None:
            self.progress_bar.setValue(value)

    @pyqtSlot(object, str, int)
    def _on_image_loaded(self, new_image: Image.Image, path: str, request_id: int):
        if self._close_after_image_load:
            new_image.close()
            self.image_loader_thread.quit()
            QTimer.singleShot(0, self.close)
            return
        if path != self._pending_image_path or request_id != self._load_request_id:
            new_image.close()
            logging.info(f"忽略已過期的圖片載入結果: {path}")
            return
        self._pending_image_path = None
        if hasattr(self, 'progress_bar') and self.progress_bar is not None:
            self.progress_bar.setValue(100)
            QTimer.singleShot(500, self._remove_progress_bar)

        self.video_controller.clear()
        self.is_video_mode = False
        self._sync_central_view()
        self._cleanup_image_resources()

        # Update Model
        if not self.model.load_new_image(new_image, path):
            self._finish_image_load_cursor()
            self._update_ui_state()
            return

        self._reset_image_state()
        self._update_file_list()

        try:
            exif_data = new_image.getexif()
            self._display_exif_data(exif_data)
        except Exception as e:
            exif_data = None
            logging.warning(f"讀取 EXIF 時發生錯誤: {e}")
            self._display_exif_data(None)

        self.histogram_widget.update_histogram(new_image)

        if self.is_fit_to_window_mode:
            self.fit_to_window()
        else:
            self.set_scale(1.0, is_manual_zoom=False)

        self.animation_controller.load_path(path)
        self.image_fullscreen_controller.refresh_hud(exif_data)
        logging.info(f"成功載入圖片: {path}")
        self._record_recent_file(path)
        self._finish_image_load_cursor()
        self.update_status_bar()
        self._update_ui_state()

    @pyqtSlot(str, str, int)
    def _on_load_failed(self, error_message: str, path: str, request_id: int):
        if self._close_after_image_load:
            self.image_loader_thread.quit()
            QTimer.singleShot(0, self.close)
            return
        if path != self._pending_image_path or request_id != self._load_request_id:
            logging.info(f"忽略已過期的圖片載入錯誤: {path}")
            return
        self._pending_image_path = None
        self._remove_progress_bar()
        self._handle_load_error(f"載入失敗: {os.path.basename(path)}", error_message, path)
        self._finish_image_load_cursor()
        self.status_bar.showMessage(f"載入失敗: {os.path.basename(path)}", 5000)
        self._update_ui_state()

    def _remove_progress_bar(self):
        """輔助函數，用於移除進度條"""
        if hasattr(self, 'progress_bar') and self.progress_bar is not None:
            try:
                self.status_bar.removeWidget(self.progress_bar)
                self.progress_bar.deleteLater()
                self.progress_bar = None
            except RuntimeError as e:
                logging.debug(f"移除進度條時出現預期錯誤: {e}")
                self.progress_bar = None

    def _finish_image_load_cursor(self) -> None:
        if self._image_load_cursor_active:
            QApplication.restoreOverrideCursor()
            self._image_load_cursor_active = False

    def _sync_central_view(self) -> None:
        """依目前媒體與比較模式狀態同步中央堆疊視圖。"""
        if self.is_video_mode:
            self.central_stack.setCurrentWidget(self.video_page)
        elif hasattr(self, "comparison") and self.comparison.active:
            self.central_stack.setCurrentWidget(self.comparison_view)
        elif self.model.image is not None or self._pending_image_path is not None:
            self.central_stack.setCurrentWidget(self.scroll_area)
        else:
            self.central_stack.setCurrentWidget(self.startup_page)

    def _cleanup_image_resources(self):
        """統一的資源清理方法 (UI 層級，圖片實體已移至 Model)"""
        self.pixmap_cache.clear()
        gc.collect()

    # --- Model Event Handlers ---
    @pyqtSlot()
    def _on_model_image_loaded(self):
        self.pixmap_cache.clear()
        self._display_image()
        self.histogram_widget.update_histogram(self.model.display_image)
        if hasattr(self, "info_panel") and self.model.image is not None:
            self.info_panel.update_info(
                self.model.current_path, self.model.image, self._current_exif_data, self._exif_decoder
            )
        if hasattr(self, 'comparison'):
            self.comparison.refresh()
            if self.comparison.active:
                self.central_stack.setCurrentWidget(self.comparison_view)

    @pyqtSlot()
    def _on_model_image_cleared(self):
        self.animation_controller.clear()
        self._current_exif_data = None
        self.image_label.clear()
        self.histogram_widget.update_histogram(None)
        if hasattr(self, "info_panel"):
            self.info_panel.clear()
        self.image_fullscreen_controller.refresh_hud()
        self.update_status_bar()

    @pyqtSlot(float)
    def _on_model_scale_changed(self, new_scale: float):
        self._display_image()
        self.update_status_bar()

    @pyqtSlot(bool)
    def _on_model_unsaved_changes_changed(self, has_changes: bool):
        title = self.config.BASE_WINDOW_TITLE
        self.setWindowTitle(f"*{title}" if has_changes else title)

    @pyqtSlot()
    def open_file_dialog(self, checked: bool = False):
        start_dir = os.path.dirname(self.model.current_path) if self.model.current_path else ""
        path, _ = QFileDialog.getOpenFileName(self, "開啟檔案", start_dir, self.ui_manager.build_open_file_filters())
        if path:
            self.load_media(path)

    def save_image(self, checked: bool = False) -> bool:
        if not self._resolve_adjustments():
            return False
        if self.model.current_path and self.archive_manager.owns_path(self.model.current_path):
            return self.save_image_as()
        return self._execute_save(self.model.current_path) if self.model.current_path else self.save_image_as()

    def save_image_as(self, checked: bool = False) -> bool:
        if not self._resolve_adjustments():
            return False
        suggested = self.model.current_path or ""
        if suggested and self.archive_manager.owns_path(suggested):
            arc = self.archive_manager.get_current_archive_path()
            suggested = os.path.join(os.path.dirname(arc or ""), os.path.basename(suggested))
        path, _ = QFileDialog.getSaveFileName(
            self, "圖片另存為", suggested, "PNG (*.png);;JPEG (*.jpg *.jpeg);;All Files (*)"
        )
        return self._execute_save(path) if path else False

    def push_undo(self) -> None:
        self.model.push_undo()
        self._update_ui_state()

    def undo(self, *, is_effect_failure: bool = False, checked: bool = False) -> None:
        if checked is not False:
            is_effect_failure = False
        if (self.effect_controller.is_busy or self.adjustments.active) and not is_effect_failure:
            self.status_bar.showMessage("正在處理效果，請完成後再復原。", 2000)
            return
        if not self.model.undo(is_effect_failure):
            self.status_bar.showMessage("沒有更多操作可以復原。", 2000)
            return
        self.ui_manager.reset_adjustment_sliders()
        if not is_effect_failure:
            self.status_bar.showMessage("已復原上一個操作。", 2000)
        self._update_ui_state()

    def redo(self, checked=False):
        if self.effect_controller.is_busy or self.adjustments.active:
            return
        if self.model.undo(redo=True):
            self.ui_manager.reset_adjustment_sliders()
        self._update_ui_state()

    def _apply_effect(self, effect_func: Callable) -> None:
        if not self._resolve_adjustments() or self.model.image is None:
            return
        if self.effect_controller.is_busy or self._pending_image_path is not None:
            return
        self.animation_controller.clear()
        self._effect_document_version = self.model.document_version
        base = self.model.image.copy()
        if not self.effect_controller.start(base, effect_func):
            base.close()

    def _active_display_image(self):
        if (self.animation_controller.is_animated and not self.adjustments.active
                and not self.model.has_unsaved_changes):
            return self.animation_controller.current_frame_image or self.model.display_image
        return self.model.display_image

    def _display_image(self) -> None:
        active_img = self._active_display_image()
        if not active_img:
            self.image_label.clear()
            return
        try:
            self.image_label.setPixmap(self._get_scaled_pixmap(self.model.scale, active_img))
            if self.magnifier_enabled and self.magnifier_window:
                self.magnifier_window.set_magnifier_params(active_img, self.model.scale, self.magnifier_factor)
                if self.image_label.underMouse():
                    self.update_magnifier_position_and_content(self.image_label.mapFromGlobal(QCursor.pos()))
            self.image_fullscreen_controller.refresh_hud()
        except Exception as e:
            logging.error(f"顯示圖片時出錯: {e}\n{traceback.format_exc()}")
            QMessageBox.critical(self, "顯示錯誤", f"無法顯示圖片: {e}")
            self.model.clear()
            self._update_ui_state()

    def _get_scaled_pixmap(self, scale: float, image: Optional[Image.Image] = None) -> QPixmap:
        target = image if image is not None else self.model.display_image
        if image is not None and image is not self.model.display_image:
            return PixmapCache.render_scaled(target, scale)
        return self.pixmap_cache.get_scaled(target, scale)

    def fit_to_window(self) -> None:
        if self.comparison.active:
            self.comparison_view.fit_images()
            return
        if not self.model.display_image:
            return
        vp_size = self.scroll_area.viewport().size()
        img_size = self.model.display_image.size
        if vp_size.width() <= 0 or vp_size.height() <= 0 or img_size[0] == 0 or img_size[1] == 0:
            return
        self.set_scale(min(vp_size.width() / img_size[0], vp_size.height() / img_size[1]), is_manual_zoom=False)

    def set_scale(self, new_scale: float, is_manual_zoom: bool = True) -> None:
        if not self.model.image:
            return
        if self.comparison.active:
            _, x, y = self.comparison_view.right.state()
            self.comparison_view.right.set_state(new_scale, x, y)
            self.comparison_view.right._notify()
        self.model.scale = new_scale
        if is_manual_zoom and self.is_fit_to_window_mode:
            self.toggle_fit_to_window_mode(False)

    def update_status_bar(self) -> None:
        if not self.model.image or not self.model.current_path:
            self.status_bar.clearMessage()
            if hasattr(self, 'zoom_entry'):
                self.zoom_entry.setText("")
            return
        scale = self.comparison_view.right.state()[0] if self.comparison.active else self.model.scale
        self.status_bar.showMessage(self.ui_manager.format_status_bar_text())
        if hasattr(self, 'zoom_entry') and not self.zoom_entry.hasFocus():
            self.zoom_entry.setText(f"{scale * 100:.1f}%")

    def set_unsaved_changes(self, has_changes: bool) -> None:
        self.model.set_unsaved_changes(has_changes)

    def _defer_close(self, event: QCloseEvent, message: str) -> None:
        self.setEnabled(False)
        self.status_bar.showMessage(message)
        event.ignore()
        QTimer.singleShot(100, self.close)

    def _close_aux_window(self, win) -> bool:
        if win is None:
            return True
        running = getattr(win, "_worker", None) is not None and win._worker.isRunning()
        return win.close() if (win.isVisible() or running) else True

    def closeEvent(self, event: QCloseEvent) -> None:
        if not (self._closing_requested or self._prompt_to_save_if_needed(allow_busy_effect=True)):
            event.ignore()
            return
        is_retry = self._closing_requested
        self._closing_requested = True
        if not self._close_aux_window(getattr(self, "duplicate_checker_window", None)):
            self._defer_close(event, "正在等待重複圖片檢查工具關閉…")
            return
        if not self._close_aux_window(getattr(self, "batch_convert_dialog", None)):
            self._defer_close(event, "正在等待批次轉檔對話框關閉…")
            return
        if not self.adjustments.shutdown() or not self.comparison.shutdown():
            self._defer_close(event, "正在完成背景工作，完成後將關閉程式…")
            return
        self.animation_controller.clear()
        self.image_fullscreen_controller.exit()
        self.video_fullscreen_controller.exit()
        self.video_controller.clear()
        self._finish_image_load_cursor()
        if not self._stop_effect_thread(50 if is_retry else 1000):
            self._defer_close(event, "正在完成圖片效果，完成後將關閉程式…")
            return
        if self.archive_extract_thread and self.archive_extract_thread.isRunning():
            self._close_after_archive = True
            self.status_bar.showMessage("正在完成壓縮檔處理，完成後將關閉程式...")
            event.ignore()
            return
        if self.image_loader_thread and self.image_loader_thread.isRunning():
            self.image_loader_thread.quit()
            if not self.image_loader_thread.wait(3000):
                self._close_after_image_load = True
                event.ignore()
                return
        self.filmstrip_controller.shutdown(2000)
        self._cleanup_image_resources()
        self.archive_manager.cleanup()
        if self.magnifier_window:
            self.magnifier_window.close()
            self.magnifier_window = None
        if hasattr(self, '_memory_timer'):
            self._memory_timer.stop()
        gc.collect()
        if self._preferences and self._persist_preferences:
            self._preferences.save_from_window(self)
        self.model.clear()
        event.accept()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.model.image and self.is_fit_to_window_mode:
            self.fit_to_window()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Backslash and not event.isAutoRepeat() and self.adjustments.active:
            self.model.set_peek_original(True)
            return
        if key == Qt.Key.Key_Escape and self.image_fullscreen_controller.is_fullscreen:
            self.image_fullscreen_controller.exit()
            return
        if (event.modifiers() & Qt.KeyboardModifier.ControlModifier) and key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            (self.prev_media if key == Qt.Key.Key_Left else self.next_media)()
            return
        if self.is_video_mode and self.video_controller.handle_key(key):
            return
        if key == Qt.Key.Key_Space and self.animation_controller.is_animated:
            self.animation_controller.toggle_playback()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            (self.prev_media if key == Qt.Key.Key_Left else self.next_media)()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Backslash and not event.isAutoRepeat():
            self.model.set_peek_original(False)
            return
        super().keyReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self.model.image and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            factor = self.config.ZOOM_IN_FACTOR if event.angleDelta().y() > 0 else self.config.ZOOM_OUT_FACTOR
            vp_pos = self.scroll_area.viewport().mapFromGlobal(event.globalPosition().toPoint())
            self._zoom_at_viewport_pos(factor, vp_pos)
            event.accept()

    def _scroll_to_normalized(self, rx: float, ry: float, offset_x: float, offset_y: float) -> None:
        self.scroll_area.horizontalScrollBar().setValue(int(self.image_label.width() * rx - offset_x))
        self.scroll_area.verticalScrollBar().setValue(int(self.image_label.height() * ry - offset_y))

    def _zoom_at_viewport_pos(self, factor: float, viewport_pos: QPoint) -> None:
        """以視口指定位置為錨點進行縮放，維持游標下方的像素位置穩定。"""
        if not self.model.image:
            return
        if self.comparison.active:
            self.zoom_in() if factor > 1.0 else self.zoom_out()
            return
        viewport = self.scroll_area.viewport()
        old_w, old_h = max(1, self.image_label.width()), max(1, self.image_label.height())
        label_pos = self.image_label.mapFrom(viewport, viewport_pos)
        rx = max(0.0, min(1.0, label_pos.x() / old_w))
        ry = max(0.0, min(1.0, label_pos.y() / old_h))
        self.set_scale(self.model.scale * factor)
        self._scroll_to_normalized(rx, ry, viewport_pos.x(), viewport_pos.y())
        QTimer.singleShot(0, lambda: self._scroll_to_normalized(rx, ry, viewport_pos.x(), viewport_pos.y()))

    def _handle_image_label_event(self, event: QEvent) -> bool:
        etype = event.type()
        if etype == QEvent.Type.MouseMove and self.magnifier_enabled:
            self.update_magnifier_position_and_content(event.pos())
            return True
        if etype in (QEvent.Type.Leave, QEvent.Type.Enter) and self.magnifier_window:
            self.magnifier_window.setVisible(etype == QEvent.Type.Enter and self.magnifier_enabled)
            return True
        if etype == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton and self.model.image:
            if self.is_fit_to_window_mode:
                vp_pos = self.scroll_area.viewport().mapFrom(self.image_label, event.pos())
                self._zoom_at_viewport_pos(1.0 / max(0.01, self.model.scale), vp_pos)
            else:
                self.toggle_fit_to_window_mode(True)
            return True
        return False

    def eventFilter(self, source: Any, event: QEvent) -> bool:
        try:
            if source == self.image_label and self._handle_image_label_event(event):
                return True
            if source == self.scroll_area.viewport():
                etype = event.type()
                if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                    self.is_panning, self.pan_start_pos = True, event.pos()
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                    return True
                if etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                    self.is_panning = False
                    self.setCursor(Qt.CursorShape.ArrowCursor)
                    return True
                if etype == QEvent.Type.MouseMove and self.is_panning and self.pan_start_pos:
                    delta = event.pos() - self.pan_start_pos
                    self.scroll_area.horizontalScrollBar().setValue(self.scroll_area.horizontalScrollBar().value() - delta.x())
                    self.scroll_area.verticalScrollBar().setValue(self.scroll_area.verticalScrollBar().value() - delta.y())
                    self.pan_start_pos = event.pos()
                    return True
                if etype == QEvent.Type.Resize:
                    if self.model.image and self.is_fit_to_window_mode:
                        self.fit_to_window()
                    self.animation_controller.reposition()
                    self.image_fullscreen_controller.reposition()
        except Exception as e:
            logging.error(f"事件過濾器發生錯誤: {e}")
        return super().eventFilter(source, event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        mime = event.mimeData()
        if mime.hasUrls() and first_supported_file((u.toLocalFile() for u in mime.urls()), self.config):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        path = first_supported_file([u.toLocalFile() for u in event.mimeData().urls()], self.config)
        if path:
            self.load_media(path)
            event.acceptProposedAction()
        else:
            self.status_bar.showMessage("拖放內容中沒有支援的檔案。", 3000)

    def _populate_filmstrip(self) -> None: self.filmstrip_controller.populate()

    def _execute_save(self, path: str) -> bool:
        if not self._resolve_adjustments():
            return False
        if not self.model.image:
            return False
        if self.archive_manager.owns_path(path):
            QMessageBox.warning(self, "請選擇其他儲存位置", "壓縮檔暫存目錄會在關閉時刪除，請另存至其他資料夾。")
            return False
        try:
            atomic_save(self.model.image, path)
            self.status_bar.showMessage(f"圖片已儲存至: {os.path.basename(path)}", 3000)
            if os.path.normcase(path) != os.path.normcase(self.model.current_path or ""):
                self.model.current_path = os.path.normcase(os.path.normpath(path))
                self._update_file_list(rescan=True)
            self.set_unsaved_changes(False)
            return True
        except Exception as e:
            QMessageBox.critical(self, "儲存失敗", f"儲存圖片時發生錯誤: {e}")
            logging.error(f"儲存失敗: {e}")
            return False

    def _reset_image_state(self) -> None:
        self.pixmap_cache.clear()
        self.set_unsaved_changes(False)
        self.ui_manager.reset_adjustment_sliders()

    def _display_exif_data(self, exif_data: Optional[Dict]) -> None:
        self._current_exif_data = exif_data
        if hasattr(self, "info_panel"):
            self.info_panel.update_info(self.model.current_path, self.model.image, exif_data, self._exif_decoder)
        else:
            self._exif_decoder.populate_tree(self.exif_tree, exif_data)

    def _prompt_to_save_if_needed(self, *, allow_busy_effect: bool = False) -> bool:
        if self._pending_image_path is None and not self._resolve_adjustments(allow_busy_effect=allow_busy_effect):
            return False
        if not self.model.has_unsaved_changes:
            return True
        buttons = QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel
        ret = QMessageBox.question(self, "儲存變更", "您有未儲存的變更，要儲存嗎？", buttons, QMessageBox.StandardButton.Save)
        if ret == QMessageBox.StandardButton.Save:
            return self.save_image()
        return ret != QMessageBox.StandardButton.Cancel

    def _check_memory_usage(self) -> None:
        try:
            import psutil
            memory_mb = psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
            logging.info(f"目前記憶體使用量: {memory_mb:.2f} MB")
            if memory_mb > self.config.MEMORY_THRESHOLD_MB:
                logging.warning("記憶體用量超過閾值，開始清理快取。")
                self.pixmap_cache.clear()
                gc.collect()
                self._display_image()
        except Exception as e:
            logging.error(f"檢查記憶體時出錯: {e}")

    def _handle_load_error(self, title: str, msg: str, path: str = ""):
        if path:
            logging.error(f"載入失敗 (路徑: {path}): {title} - {msg}")
        else:
            logging.error(f"圖片處理錯誤: {title} - {msg}")
        QMessageBox.critical(self, title, msg)

    @pyqtSlot(str)
    def _on_video_status(self, message: str) -> None:
        if self.is_video_mode:
            self.status_bar.showMessage(message)

    @pyqtSlot(str)
    def _on_video_error(self, message: str) -> None:
        logging.error(f"影片播放失敗 ({self.model.current_path}): {message}")
        QMessageBox.critical(self, "影片播放失敗", message)
        self.status_bar.showMessage("影片播放失敗", 5000)

    @pyqtSlot(QListWidgetItem)
    def on_filmstrip_item_selected(self, current: QListWidgetItem):
        if self.filmstrip_controller.is_programmatic_selection or not current:
            return
        path = current.data(Qt.ItemDataRole.UserRole)
        if path and path != self.model.current_path:
            self.load_media(path)

    def prev_media(self, checked: bool = False):
        prev_path = self.model.get_prev_media_path()
        if prev_path:
            self.load_media(prev_path)

    def next_media(self, checked: bool = False):
        if path := self.model.get_next_media_path():
            self.load_media(path)

    def prev_image(self, checked: bool = False): self.prev_media(checked)
    def next_image(self, checked: bool = False): self.next_media(checked)

    def zoom_in(self, checked: bool = False):
        scale = self.comparison_view.right.state()[0] if self.comparison.active else self.model.scale
        self.set_scale(scale * self.config.ZOOM_IN_FACTOR)

    def zoom_out(self, checked: bool = False):
        scale = self.comparison_view.right.state()[0] if self.comparison.active else self.model.scale
        self.set_scale(scale * self.config.ZOOM_OUT_FACTOR)

    def _update_ui_state(self): self.ui_manager.update_ui_state()
    def _show_about_dialog(self, checked: bool = False): self.ui_manager.show_about_dialog()
    def _update_file_list(self, rescan: bool = False) -> None: self.filmstrip_controller.refresh(rescan)
    def _decode_exif_bytes(self, data: bytes) -> str: return self._exif_decoder.decode_bytes(data)

    def open_duplicate_checker(self, checked: bool = False) -> None:
        """開啟重複圖片檢查工具。"""
        if getattr(self, 'duplicate_checker_window', None) is None:
            from image_viewer.duplicate_checker.ui.main_window import MainWindow as DuplicateCheckerWindow
            self.duplicate_checker_window = DuplicateCheckerWindow(self.theme_manager, self._open_from_duplicate_checker)
        self.duplicate_checker_window.show()
        self.duplicate_checker_window.raise_()
        self.duplicate_checker_window.activateWindow()

    def _open_from_duplicate_checker(self, path: str) -> None:
        self.load_media(path)
        self.raise_()
        self.activateWindow()

    def _record_recent_file(self, path: str) -> None:
        self._recent_files = UserPreferences.push_recent_file(self._recent_files, path)
        UserPreferences.populate_recent_menu(getattr(self, "recent_files_menu", None), self._recent_files, self.load_media)

    @pyqtSlot(bool)
    def toggle_fit_to_window_mode(self, checked: bool):
        self.is_fit_to_window_mode = checked
        self.fit_to_window_action.setChecked(checked)
        policy = Qt.ScrollBarPolicy.ScrollBarAlwaysOff if checked else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        self.scroll_area.setHorizontalScrollBarPolicy(policy)
        self.scroll_area.setVerticalScrollBarPolicy(policy)
        if checked and self.model.image:
            self.fit_to_window()

    @pyqtSlot(bool)
    def toggle_magnifier(self, checked: bool):
        if checked and not self.model.image:
            QMessageBox.information(self, "提示", "請先載入圖片以使用放大鏡。")
            self.toggle_magnifier_action.setChecked(False)
            return
        self.magnifier_enabled = checked
        if checked:
            if not self.magnifier_window:
                self.magnifier_window = MagnifierWindow(self, self.config)
            self.magnifier_window.set_magnifier_params(self.model.display_image, self.model.scale, self.magnifier_factor)
            self.status_bar.showMessage(
                f"放大鏡已啟用 ({self.magnifier_factor:.1f}x) - 移動滑鼠到圖片上查看 | 調整右側數值改變倍率", 5000
            )
        elif self.magnifier_window:
            self.magnifier_window.hide()
            self.status_bar.showMessage("放大鏡已關閉", 2000)
        if hasattr(self, 'magnifier_factor_spinbox'):
            self.magnifier_factor_spinbox.setEnabled(checked)

    @pyqtSlot(float)
    def _on_magnifier_factor_changed(self, value: float) -> None:
        self.magnifier_factor = value
        if self.magnifier_enabled and self.magnifier_window and self.model.display_image:
            self.magnifier_window.set_magnifier_params(self.model.display_image, self.model.scale, value)
            if self.image_label.underMouse():
                self.update_magnifier_position_and_content(self.image_label.mapFromGlobal(QCursor.pos()))

    @requires_image
    def _on_white_balance_slider_released(self):
        if self.model.has_base_image:
            self._apply_adjustments()

    @requires_image
    def _on_fine_tune_slider_released(self):
        if self.model.has_base_image:
            self._apply_adjustments()

    def _apply_adjustments(self):
        if self.model.image is None or self.effect_controller.is_busy or self._pending_image_path is not None:
            return
        self.animation_controller.pause()
        factors = compute_fine_tune_factors(
            self.brightness_slider.value(), self.contrast_slider.value(), self.saturation_slider.value(),
            self.config.ADJUSTMENT_DEFAULT, self.config.ADJUSTMENT_RANGE[1],
        )
        self.adjustments.preview((self.temp_slider.value(), self.tint_slider.value(), *factors))

    def _adjustment_state_changed(self):
        if not self.adjustments.active:
            self.ui_manager.reset_adjustment_sliders()
        self._update_ui_state()

    def apply_adjustments(self, checked=False): self.adjustments.apply()

    def cancel_adjustments(self, checked=False): self.adjustments.cancel()

    def reset_adjustments(self, checked=False):
        self.ui_manager.reset_adjustment_sliders()
        if self.adjustments.active:
            self.adjustments.cancel()

    def _resolve_adjustments(self, *, allow_loading: bool = False, allow_busy_effect: bool = False):
        return self.adjustments.resolve_pending(
            self,
            self.status_bar,
            busy_effect=self.effect_controller.is_busy and not allow_busy_effect,
            pending_load=self._pending_image_path is not None and not allow_loading,
        )

    @pyqtSlot(object)
    def _handle_effect_result(self, new_image):
        if self._effect_document_version != self.model.document_version:
            new_image.close()
            return
        if not self.model.push_undo():
            new_image.close()
            return
        new_image.info.update(self.model.image.info)
        self.model.set_image(new_image)
        self.ui_manager.reset_adjustment_sliders()

    @pyqtSlot(str)
    def _handle_effect_error(self, error_msg):
        QMessageBox.critical(self, "效果套用失敗", error_msg)

    def toggle_comparison(self, checked=False):
        if checked and self.model.image is None:
            self.compare_action.setChecked(False)
            return
        if checked:
            self.animation_controller.pause()
            if self.magnifier_window:
                self.magnifier_window.hide()
            self.comparison.activate()
            self._sync_central_view()
        else:
            scale, x, y = self.comparison_view.right.state()
            was_fit = self.comparison_view.right.fit_mode
            self.comparison.deactivate()
            self._sync_central_view()
            self.toggle_fit_to_window_mode(was_fit)
            if not was_fit:
                self.set_scale(scale)
                version = self.model.document_version

                def restore_center():
                    if version == self.model.document_version and not self.comparison.active:
                        vp = self.scroll_area.viewport()
                        self._scroll_to_normalized(x, y, vp.width() / 2, vp.height() / 2)

                QTimer.singleShot(0, restore_center)
        self._update_ui_state()
        self.update_status_bar()

    def choose_reference(self, checked=False):
        extensions = " ".join("*" + ext for ext in self.config.SUPPORTED_IMAGE_EXTENSIONS)
        path, _ = QFileDialog.getOpenFileName(self, "選擇參考圖片", "", f"圖片 ({extensions})")
        if path:
            self.comparison.load_reference(path)

    def _stop_effect_thread(self, timeout_ms: int = 1000) -> bool:
        stopped = self.effect_controller.stop(timeout_ms)
        if stopped and QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
        return stopped

    def update_magnifier_position_and_content(self, pos: QPoint):
        if not self.magnifier_window or not self.model.image:
            return
        if not self.image_label.rect().contains(pos):
            self.magnifier_window.hide()
            return
        self.magnifier_window.update_magnified_view(pos, self.image_label.size(), self.image_label.pixmap())
        global_pos = self.image_label.mapToGlobal(pos)
        screen_rect = QApplication.primaryScreen().availableGeometry()
        offset = self.config.MAGNIFIER_WINDOW_OFFSET
        x, y = global_pos.x() + offset, global_pos.y() + offset
        if x + self.magnifier_window.width() > screen_rect.right():
            x = global_pos.x() - self.magnifier_window.width() - offset
        if y + self.magnifier_window.height() > screen_rect.bottom():
            y = global_pos.y() - self.magnifier_window.height() - offset
        self.magnifier_window.move(x, y)
        if not self.magnifier_window.isVisible():
            self.magnifier_window.show()

    def _on_zoom_entry_submit(self):
        """處理縮放輸入框的提交"""
        text = self.zoom_entry.text().strip()
        if not text:
            return
        try:
            scale, warning = parse_zoom_input(text)
            if warning:
                self.status_bar.showMessage(warning, 2000)
            self.set_scale(scale)
        except Exception as e:
            msg = str(e) if isinstance(e, ValueError) else "處理縮放輸入時出錯"
            self.status_bar.showMessage(msg, 2000)
            logging.warning(f"縮放輸入處理異常: '{self.zoom_entry.text()}' - {e}")
        finally:
            self.zoom_entry.setText(f"{self.model.scale * 100:.1f}%")

    def open_crop_dialog(self, checked: bool = False) -> None: self.ui_manager.open_crop_dialog()
    def toggle_fullscreen(self, checked: bool = False) -> None: self.image_fullscreen_controller.toggle_fullscreen()
    def toggle_exif_hud(self, checked: bool = False) -> None: self.image_fullscreen_controller.toggle_hud()
    def open_batch_converter(self, checked: bool = False) -> None: self.ui_manager.open_batch_converter()
    def toggle_inspector_panel(self, checked=None) -> None: self.ui_manager.toggle_dock("inspector_dock", checked)
    def toggle_filmstrip_panel(self, checked=None) -> None: self.ui_manager.toggle_dock("filmstrip_dock", checked)
