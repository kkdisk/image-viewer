"""主視窗 UI 建構與狀態同步管理。"""

import os
from typing import Any, Callable, Optional
from PIL import Image, ImageOps, ImageFilter

from PyQt6.QtWidgets import (
    QDockWidget, QFrame, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QStackedWidget, QTabWidget, QToolButton,
    QVBoxLayout, QWidget, QDoubleSpinBox, QFormLayout,
)
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtCore import QSize, Qt, QTimer

from image_viewer.config import Config, LANCZOS_RESAMPLE
from image_viewer.core.filmstrip_controller import FILMSTRIP_CARD_SIZE
from image_viewer.core.filter_presets import AdjustmentParams
from image_viewer.core.image_ops import compute_fine_tune_factors
from image_viewer.ui.batch_convert_dialog import BatchConvertDialog
from image_viewer.ui.comparison_view import ComparisonView
from image_viewer.ui.crop_dialog import CropDialog
from image_viewer.ui.filter_panel import FilterPanel
from image_viewer.ui.icons import create_app_icon, create_icon
from image_viewer.ui.info_panel import InfoInspectorPanel, format_readable_file_size
from image_viewer.ui.widgets import CollapsibleSection, HistogramWidget, ResettableSlider, ResizeDialog
from image_viewer.utils.decorators import requires_image


class UIManager:
    def __init__(self, main_window: Any, config: Config):
        self.win = main_window
        self.config = config

    def setup_ui(self) -> None:
        self.win.setWindowIcon(create_app_icon())

        self.win.image_label = QLabel()
        self.win.image_label.setObjectName("imageLabel")
        self.win.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.win.image_label.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self.win.image_label.setMouseTracking(True)

        self.win.scroll_area = QScrollArea()
        self.win.scroll_area.setObjectName("scrollArea")
        self.win.scroll_area.setWidget(self.win.image_label)
        self.win.scroll_area.setWidgetResizable(True)

        self.win.video_widget = QVideoWidget()
        self.win.video_widget.setObjectName("videoWidget")
        self.win.video_page = QWidget()
        self.win.video_page.setObjectName("videoPage")
        video_layout = QVBoxLayout(self.win.video_page)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.addWidget(self.win.video_widget, 1)

        self.win.video_controls = QWidget()
        self.win.video_controls.setObjectName("videoControls")
        controls_layout = QHBoxLayout(self.win.video_controls)
        controls_layout.setContentsMargins(8, 6, 8, 6)

        self.win.video_play_button = QPushButton("播放")
        self.win.video_stop_button = QPushButton("停止")
        self.win.video_position_slider = QSlider(Qt.Orientation.Horizontal)
        self.win.video_position_slider.setTracking(True)
        self.win.video_time_label = QLabel("00:00 / 00:00")
        self.win.video_mute_button = QPushButton("靜音")
        self.win.video_volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.win.video_volume_slider.setRange(0, 100)
        self.win.video_volume_slider.setValue(75)
        self.win.video_volume_slider.setFixedWidth(120)

        controls_layout.addWidget(self.win.video_play_button)
        controls_layout.addWidget(self.win.video_stop_button)
        controls_layout.addWidget(self.win.video_position_slider, 1)
        controls_layout.addWidget(self.win.video_time_label)
        controls_layout.addWidget(self.win.video_mute_button)
        controls_layout.addWidget(self.win.video_volume_slider)
        video_layout.addWidget(self.win.video_controls)

        self.win.startup_page = self._create_startup_page()
        # 相容舊有屬性參考
        self.win.startup_container = self.win.startup_page

        self.win.central_stack = QStackedWidget()
        self.win.central_stack.addWidget(self.win.startup_page)
        self.win.central_stack.addWidget(self.win.scroll_area)
        self.win.central_stack.addWidget(self.win.video_page)
        self.win.comparison_view = ComparisonView()
        self.win.central_stack.addWidget(self.win.comparison_view)
        self.win.central_stack.setCurrentWidget(self.win.startup_page)
        self.win.setCentralWidget(self.win.central_stack)

    def _create_startup_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("startupPage")
        outer = QVBoxLayout(page)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("startupCard")
        card.setMinimumWidth(460)
        card.setMaximumWidth(560)
        card_layout = QVBoxLayout(card)
        card_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.setSpacing(12)

        icon_label = QLabel()
        icon_label.setPixmap(create_app_icon().pixmap(56, 56))
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(icon_label)

        self.win.startup_label = QLabel("拖曳圖片、影片或 7z / ZIP / CBZ 圖包至此")
        self.win.startup_label.setObjectName("titleLabel")
        self.win.startup_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.win.startup_label)

        hint = QLabel(
            "支援 JPG / PNG / WebP / GIF / MP4 等多種格式\n"
            "滾輪依游標位置縮放 · 雙擊切換 100% / 最適 · Ctrl+B 雙圖比對 · F11 全螢幕"
        )
        hint.setObjectName("subtitleLabel")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        card_layout.addWidget(hint)

        open_btn = QPushButton("開啟檔案...")
        open_btn.setObjectName("primaryBtn")
        open_btn.setMinimumHeight(36)
        open_btn.setMinimumWidth(140)
        open_btn.clicked.connect(self.win.open_file_dialog)
        card_layout.addWidget(open_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        outer.addWidget(card)
        return page

    def create_actions(self):
        self.win.open_action = self._create_action(
            "開啟...", "document-open", "Ctrl+O", self.win.open_file_dialog)
        self.win.save_action = self._create_action(
            "儲存", "document-save", "Ctrl+S", self.win.save_image)
        self.win.save_as_action = self._create_action(
            "另存為...", "document-save-as", "Ctrl+Shift+S", self.win.save_image_as)
        self.win.exit_action = self._create_action(
            "離開", "application-exit", None, self.win.close)
        self.win.undo_action = self._create_action(
            "復原", "edit-undo", "Ctrl+Z", self.win.undo)
        self.win.redo_action = self._create_action(
            "重做", "edit-redo", "Ctrl+Shift+Z", self.win.redo)
        self.win.compare_action = self._create_action(
            "雙圖比較", "view-compare", "Ctrl+B", self.win.toggle_comparison, is_checkable=True)
        self.win.zoom_in_action = self._create_action(
            "放大", "zoom-in", "Ctrl+=", self.win.zoom_in)
        self.win.zoom_out_action = self._create_action(
            "縮小", "zoom-out", "Ctrl+-", self.win.zoom_out)
        self.win.fit_to_window_action = self._create_action(
            "最適化顯示", "zoom-fit-best", None,
            self.win.toggle_fit_to_window_mode, is_checkable=True, checked=True)
        self.win.toggle_magnifier_action = self._create_action(
            "放大鏡", "zoom-original", "Ctrl+M", self.win.toggle_magnifier, is_checkable=True)
        self.win.toggle_theme_action = self._create_action(
            "切換主題", "preferences-desktop-theme", "Ctrl+T", self.win.theme_manager.toggle_theme)

        self.win.prev_action = self._create_action("上一個", "go-previous", "Ctrl+Left", self.win.prev_media)
        self.win.next_action = self._create_action("下一個", "go-next", "Ctrl+Right", self.win.next_media)
        self.win.crop_action = self._create_action(
            "裁切...", "crop", "Ctrl+Shift+C", self.win.open_crop_dialog)
        self.win.resize_action = self._create_action(
            "調整尺寸...", "transform-scale", None, lambda: self._open_resize_dialog())
        self.win.rotate_left_action = self._create_action(
            "向左旋轉", "object-rotate-left", None,
            lambda: self.win._apply_effect(lambda img: img.transpose(Image.Transpose.ROTATE_90)))
        self.win.rotate_right_action = self._create_action(
            "向右旋轉", "object-rotate-right", None,
            lambda: self.win._apply_effect(lambda img: img.transpose(Image.Transpose.ROTATE_270)))
        self.win.flip_horizontal_action = self._create_action(
            "水平翻轉", "object-flip-horizontal", None,
            lambda: self.win._apply_effect(lambda img: img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)))
        self.win.flip_vertical_action = self._create_action(
            "垂直翻轉", "object-flip-vertical", None,
            lambda: self.win._apply_effect(lambda img: img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)))
        self.win.fullscreen_action = self._create_action(
            "全螢幕顯示", "fullscreen", "F11", self.win.toggle_fullscreen, is_checkable=True)
        self.win.toggle_hud_action = self._create_action(
            "顯示資訊 HUD", "info-hud", "I", self.win.toggle_exif_hud, is_checkable=True)
        self.win.about_action = self._create_action("關於", "help-about", None, self.win._show_about_dialog)
        self.win.open_duplicate_checker_action = self._create_action(
            "重複圖片檢查", "system-search", None, self.win.open_duplicate_checker)
        self.win.open_batch_converter_action = self._create_action(
            "批次轉檔與最佳化...", "batch-convert", None, self.win.open_batch_converter)
        self.win.toggle_inspector_action = self._create_action(
            "右側面板 (Tab)", "panel-right", None, self.win.toggle_inspector_panel,
            is_checkable=True, checked=True)
        self.win.toggle_inspector_action.setToolTip("顯示／隱藏右側檢視器面板 (Tab)")
        self.win.toggle_filmstrip_action = self._create_action(
            "底部縮圖列", "panel-bottom", "Ctrl+Shift+F", self.win.toggle_filmstrip_panel,
            is_checkable=True, checked=True)
        self.win.toggle_filmstrip_action.setToolTip("顯示／隱藏底部預覽縮圖列 (Ctrl+Shift+F)")

    def create_menus(self) -> None:
        mb = self.win.menuBar()

        file_menu = mb.addMenu("&檔案")
        file_menu.addActions([
            self.win.open_action,
            self.win.save_action,
            self.win.save_as_action,
        ])
        self.win.recent_files_menu = file_menu.addMenu("最近開啟的檔案")
        file_menu.addSeparator()
        file_menu.addAction(self.win.exit_action)

        edit_menu = mb.addMenu("&編輯")
        edit_menu.addAction(self.win.undo_action)
        edit_menu.addAction(self.win.redo_action)
        edit_menu.addSeparator()

        transform_menu = edit_menu.addMenu("變換")
        transform_menu.addActions([
            self.win.crop_action,
            self.win.resize_action,
            self.win.rotate_left_action,
            self.win.rotate_right_action,
            self.win.flip_horizontal_action,
            self.win.flip_vertical_action,
        ])

        self.win.legacy_filters_menu = edit_menu.addMenu("舊版濾鏡")
        legacy_configs = [
            ("反轉圖片", lambda img: ImageOps.invert(img.convert("RGB")).convert("RGBA")),
            ("轉為灰階", lambda img: img.convert("L").convert("RGBA")),
            ("模糊", lambda img: img.filter(ImageFilter.GaussianBlur(radius=self.config.BLUR_RADIUS))),
            ("銳化", lambda img: img.filter(ImageFilter.SHARPEN)),
            ("懷舊", lambda img: ImageOps.colorize(img.convert("L"), "#704214", "#C0A080").convert("RGBA")),
        ]
        self.win.legacy_filter_actions = []
        for title, func in legacy_configs:
            action = self._create_action(title, "", None, lambda _checked=False, f=func: self.win._apply_effect(f))
            self.win.legacy_filters_menu.addAction(action)
            self.win.legacy_filter_actions.append(action)

        view_menu = mb.addMenu("&檢視")
        view_menu.addActions([
            self.win.zoom_in_action,
            self.win.zoom_out_action,
            self.win.fit_to_window_action,
        ])
        view_menu.addSeparator()
        view_menu.addActions([
            self.win.fullscreen_action,
            self.win.toggle_hud_action,
        ])
        view_menu.addSeparator()
        view_menu.addAction(self.win.toggle_magnifier_action)
        view_menu.addAction(self.win.compare_action)
        view_menu.addSeparator()
        view_menu.addActions([
            self.win.toggle_inspector_action,
            self.win.toggle_filmstrip_action,
        ])
        view_menu.addSeparator()
        view_menu.addAction(self.win.toggle_theme_action)

        tools_menu = mb.addMenu("&工具")
        tools_menu.addAction(self.win.open_duplicate_checker_action)
        tools_menu.addAction(self.win.open_batch_converter_action)

        help_menu = mb.addMenu("&說明")
        help_menu.addAction(self.win.about_action)

    def create_toolbars(self):
        self._create_toolbar("檔案", [self.win.open_action, self.win.save_action])
        view_tb = self._create_toolbar("檢視", [
            self.win.prev_action, self.win.next_action, None,
            self.win.zoom_in_action, self.win.zoom_out_action, self.win.fit_to_window_action, None,
            self.win.toggle_magnifier_action, self.win.compare_action,
        ])
        self.win.magnifier_factor_spinbox = QDoubleSpinBox()
        self.win.magnifier_factor_spinbox.setRange(*self.config.MAGNIFIER_FACTOR_RANGE)
        self.win.magnifier_factor_spinbox.setSingleStep(0.5)
        self.win.magnifier_factor_spinbox.setValue(self.win.magnifier_factor)
        self.win.magnifier_factor_spinbox.setPrefix("放大: ")
        self.win.magnifier_factor_spinbox.setSuffix("x")
        self.win.magnifier_factor_spinbox.valueChanged.connect(self.win._on_magnifier_factor_changed)
        view_tb.addWidget(self.win.magnifier_factor_spinbox)
        self._create_toolbar("變換", [
            self.win.undo_action, self.win.redo_action, None,
            self.win.crop_action, self.win.rotate_left_action, self.win.rotate_right_action,
            self.win.flip_horizontal_action, self.win.flip_vertical_action,
        ])
        self._setup_statusbar_zoom_controls()

    def _setup_statusbar_zoom_controls(self) -> None:
        container = QWidget()
        container.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(4)

        zoom_out_btn = QToolButton()
        zoom_out_btn.setDefaultAction(self.win.zoom_out_action)
        zoom_out_btn.setAutoRaise(True)
        zoom_out_btn.setIconSize(QSize(16, 16))
        zoom_out_btn.setFixedSize(26, 24)
        layout.addWidget(zoom_out_btn)

        self.win.zoom_entry = QLineEdit()
        self.win.zoom_entry.setFixedWidth(68)
        self.win.zoom_entry.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.win.zoom_entry.setPlaceholderText("縮放")
        self.win.zoom_entry.setToolTip("輸入縮放比例（例如 150% 或 1.5）後按 Enter")
        self.win.zoom_entry.returnPressed.connect(self.win._on_zoom_entry_submit)
        layout.addWidget(self.win.zoom_entry)

        zoom_in_btn = QToolButton()
        zoom_in_btn.setDefaultAction(self.win.zoom_in_action)
        zoom_in_btn.setAutoRaise(True)
        zoom_in_btn.setIconSize(QSize(16, 16))
        zoom_in_btn.setFixedSize(26, 24)
        layout.addWidget(zoom_in_btn)

        fit_btn = QToolButton()
        fit_btn.setDefaultAction(self.win.fit_to_window_action)
        fit_btn.setAutoRaise(True)
        fit_btn.setIconSize(QSize(16, 16))
        fit_btn.setFixedSize(26, 24)
        layout.addWidget(fit_btn)

        for action in (self.win.toggle_filmstrip_action, self.win.toggle_inspector_action):
            panel_btn = QToolButton()
            panel_btn.setDefaultAction(action)
            panel_btn.setAutoRaise(True)
            panel_btn.setIconSize(QSize(16, 16))
            panel_btn.setFixedSize(26, 24)
            layout.addWidget(panel_btn)

        self.win.zoom_controls_widget = container
        self.win.status_bar.addPermanentWidget(container)

    def create_docks(self) -> None:
        self.win.inspector_tabs = QTabWidget()
        self.win.inspector_tabs.setObjectName("inspectorTabs")

        self.win.adjustments_panel = self._create_effects_panel()
        self.win.inspector_tabs.addTab(self.win.adjustments_panel, "調整")

        self.win.info_panel = InfoInspectorPanel()
        self.win.exif_tree = self.win.info_panel.exif_tree
        self.win.inspector_tabs.addTab(self.win.info_panel, "資訊")

        self.win.inspector_dock = self._create_dock(
            "檢視器", Qt.DockWidgetArea.RightDockWidgetArea, self.win.inspector_tabs
        )
        self.win.inspector_dock.setTitleBarWidget(QWidget())
        self.win.inspector_dock.setMinimumWidth(276)
        self.win.inspector_dock.setMaximumWidth(360)
        self.win.inspector_dock.resize(296, 600)
        self.win.inspector_dock.visibilityChanged.connect(
            lambda vis: self._sync_toggle_action(self.win.toggle_inspector_action, vis)
        )
        self.win.model.image_loaded.connect(self._rebuild_filter_thumbnails)
        self.win.model.image_cleared.connect(self._clear_filter_thumbnails)
        # 相容既有屬性別名
        self.win.effects_dock = self.win.inspector_dock
        self.win.exif_dock = self.win.inspector_dock
        self.win.histogram_dock = self.win.inspector_dock

        self.win.filmstrip_widget = QListWidget()
        self.win.filmstrip_widget.setObjectName("filmstripList")
        self.win.filmstrip_widget.setViewMode(QListWidget.ViewMode.IconMode)
        self.win.filmstrip_widget.setFlow(QListWidget.Flow.LeftToRight)
        self.win.filmstrip_widget.setMovement(QListWidget.Movement.Static)
        self.win.filmstrip_widget.setIconSize(FILMSTRIP_CARD_SIZE)
        self.win.filmstrip_widget.setSpacing(6)
        self.win.filmstrip_widget.setGridSize(
            QSize(FILMSTRIP_CARD_SIZE.width() + 10, FILMSTRIP_CARD_SIZE.height() + 10)
        )
        self.win.filmstrip_widget.setWrapping(False)
        self.win.filmstrip_widget.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.win.filmstrip_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.win.filmstrip_widget.setHorizontalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.win.filmstrip_widget.currentItemChanged.connect(self.win.on_filmstrip_item_selected)
        self.win.filmstrip_dock = self._create_dock(
            "預覽", Qt.DockWidgetArea.BottomDockWidgetArea, self.win.filmstrip_widget
        )
        self.win.filmstrip_dock.setTitleBarWidget(QWidget())
        self.win.filmstrip_dock.setFixedHeight(106)
        self.win.filmstrip_dock.visibilityChanged.connect(
            lambda vis: self._sync_toggle_action(self.win.toggle_filmstrip_action, vis)
        )

    def update_ui_state(self):
        has_image = hasattr(self.win, 'model') and self.win.model.image is not None
        has_video = bool(getattr(self.win, 'is_video_mode', False))
        has_media = has_image or has_video
        if hasattr(self.win, '_sync_central_view'):
            self.win._sync_central_view()

        if hasattr(self.win, 'image_label'):
            fs_ctrl = getattr(self.win, 'image_fullscreen_controller', None)
            is_fs = bool(fs_ctrl and fs_ctrl.is_fullscreen)
            self.win.image_label.setToolTip(
                "滑鼠滾輪: 游標中心縮放\n左鍵拖曳: 平移\n雙擊: 切換 100% / 最適\nCtrl+M: 開啟/關閉放大鏡"
                if (has_image and not is_fs) else ""
            )

        actions_to_toggle = [
            self.win.save_action,
            self.win.save_as_action,
            self.win.zoom_in_action,
            self.win.zoom_out_action,
            self.win.fit_to_window_action,
            self.win.crop_action,
            self.win.resize_action,
            self.win.rotate_left_action,
            self.win.rotate_right_action,
            self.win.flip_horizontal_action,
            self.win.flip_vertical_action,
            self.win.toggle_magnifier_action,
            *getattr(self.win, "legacy_filter_actions", []),
        ]
        busy = self.win.effect_controller.is_busy or self.win._pending_image_path is not None
        adjusting = self.win.adjustments.active
        applying = self.win.adjustments.applying
        for action in actions_to_toggle:
            action.setEnabled(has_image and not busy and not applying)
        self.win.compare_action.setEnabled(has_image)
        self.win.fullscreen_action.setEnabled(has_media)
        self.win.toggle_hud_action.setEnabled(has_image)
        self.win.toggle_magnifier_action.setEnabled(has_image and not self.win.comparison.active and not busy)
        self.win.apply_adjustments_button.setEnabled(has_image and adjusting and not applying)
        self.win.cancel_adjustments_button.setEnabled(has_image and adjusting)
        self.win.reset_adjustments_button.setEnabled(has_image and not busy and not applying)
        if hasattr(self.win, 'peek_original_button'):
            self.win.peek_original_button.setEnabled(has_image and adjusting and not applying)
        if hasattr(self.win, 'zoom_entry'):
            self.win.zoom_entry.setEnabled(has_image and not busy)

        can_undo = hasattr(self.win, 'model') and bool(self.win.model.undo_stack)
        self.win.undo_action.setEnabled(can_undo and not busy and not adjusting)
        self.win.redo_action.setEnabled(bool(self.win.model.redo_stack) and not busy and not adjusting)
        self.win.prev_action.setEnabled(has_media and self.win.model.get_prev_media_path() is not None)
        self.win.next_action.setEnabled(has_media and self.win.model.get_next_media_path() is not None)
        if hasattr(self.win, 'adjustments_panel'):
            self.win.adjustments_panel.setEnabled(has_image and not busy)
        if hasattr(self.win, 'magnifier_factor_spinbox'):
            self.win.magnifier_factor_spinbox.setEnabled(has_image and self.win.magnifier_enabled)

    def _on_manual_section_toggled(self, expanded: bool) -> None:
        if expanded:
            QTimer.singleShot(0, self._scroll_manual_section_into_view)

    def _scroll_manual_section_into_view(self) -> None:
        scroll_area = getattr(self.win, "adjustments_scroll_area", None)
        target = getattr(self.win, "white_balance_group", None)
        if scroll_area is not None and target is not None:
            scroll_area.ensureWidgetVisible(target, 0, 12)

    def _sync_manual_adjust_badge(self) -> None:
        section = getattr(self.win, "manual_adjust_section", None)
        if section is None or not hasattr(self.win, "temp_slider"):
            return
        adj_default = self.config.ADJUSTMENT_DEFAULT
        modified = (
            self.win.temp_slider.value() != 0
            or self.win.tint_slider.value() != 0
            or self.win.brightness_slider.value() != adj_default
            or self.win.contrast_slider.value() != adj_default
            or self.win.saturation_slider.value() != adj_default
        )
        section.set_badge_text("已調整" if modified else "")

    @requires_image
    def on_white_balance_slider_released(self) -> None:
        if self.win.model.has_base_image:
            self._sync_manual_adjust_badge()
            self.apply_adjustments_preview()

    @requires_image
    def on_fine_tune_slider_released(self) -> None:
        if self.win.model.has_base_image:
            self._sync_manual_adjust_badge()
            self.apply_adjustments_preview()

    def _rebuild_filter_thumbnails(self) -> None:
        if hasattr(self.win, "filter_panel"):
            self.win.filter_panel.rebuild_thumbnails(self.win.model.image)
        if hasattr(self.win, "adjustments"):
            self.update_ui_state()

    def _clear_filter_thumbnails(self) -> None:
        if hasattr(self.win, "filter_panel"):
            self.win.filter_panel.clear_thumbnails()
        if hasattr(self.win, "adjustments"):
            self.update_ui_state()

    def collect_adjustment_params(self) -> AdjustmentParams:
        brightness, contrast, saturation = compute_fine_tune_factors(
            self.win.brightness_slider.value(),
            self.win.contrast_slider.value(),
            self.win.saturation_slider.value(),
            self.config.ADJUSTMENT_DEFAULT,
            self.config.ADJUSTMENT_RANGE[1],
        )
        filter_state = (
            self.win.filter_panel.get_filter_state()
            if hasattr(self.win, "filter_panel")
            else {}
        )
        return AdjustmentParams(
            temp=self.win.temp_slider.value(),
            tint=self.win.tint_slider.value(),
            brightness=brightness,
            contrast=contrast,
            saturation=saturation,
            auto_enhance=bool(filter_state.get("auto_enhance", False)),
            auto_contrast=bool(filter_state.get("auto_contrast", False)),
            auto_wb=bool(filter_state.get("auto_wb", False)),
            clarity=bool(filter_state.get("clarity", False)),
            style_id=filter_state.get("style_id"),
            style_strength=int(filter_state.get("style_strength", 80)),
        )

    def apply_adjustments_preview(self) -> None:
        if self.win.model.image is None or self.win.effect_controller.is_busy or self.win._pending_image_path is not None:
            return
        self.win.animation_controller.pause()
        self.win.adjustments.preview(self.collect_adjustment_params())

    def reset_adjustment_sliders(self):
        if not hasattr(self.win, 'temp_slider'):
            return
        sliders = [
            self.win.temp_slider, self.win.tint_slider, self.win.brightness_slider,
            self.win.contrast_slider, self.win.saturation_slider,
        ]
        for slider in sliders:
            slider.blockSignals(True)

        adj_default = self.config.ADJUSTMENT_DEFAULT
        self.win.temp_slider.setValue(0)
        self.win.tint_slider.setValue(0)
        self.win.brightness_slider.setValue(adj_default)
        self.win.contrast_slider.setValue(adj_default)
        self.win.saturation_slider.setValue(adj_default)

        if hasattr(self.win, 'temp_value_label'):
            self.win.temp_value_label.setText("0")
        if hasattr(self.win, 'tint_value_label'):
            self.win.tint_value_label.setText("0")
        if hasattr(self.win, 'brightness_value_label'):
            self.win.brightness_value_label.setText(f"{adj_default}%")
        if hasattr(self.win, 'contrast_value_label'):
            self.win.contrast_value_label.setText(f"{adj_default}%")
        if hasattr(self.win, 'saturation_value_label'):
            self.win.saturation_value_label.setText(f"{adj_default}%")

        for slider in sliders:
            slider.blockSignals(False)

        if hasattr(self.win, 'filter_panel'):
            self.win.filter_panel.reset()
        self._sync_manual_adjust_badge()

    def _create_action(
        self,
        text: str,
        icon_name: str,
        shortcut: Any,
        slot: Callable,
        is_checkable: bool = False,
        checked: bool = False,
    ) -> QAction:
        icon = create_icon(icon_name)
        if icon.isNull():
            icon = QIcon.fromTheme(icon_name)

        action = QAction(icon, text, self.win)
        if shortcut:
            action.setShortcut(shortcut)
        if slot:
            action.triggered.connect(slot)
        if is_checkable:
            action.setCheckable(True)
            action.setChecked(checked)
        return action

    def _create_toolbar(self, title: str, actions: list) -> Any:
        toolbar = self.win.addToolBar(title)
        toolbar.setMovable(False)
        toolbar.setIconSize(QSize(20, 20))
        for action in actions:
            if action:
                toolbar.addAction(action)
            else:
                toolbar.addSeparator()
        return toolbar

    def _create_dock(self, title: str, area: Qt.DockWidgetArea, widget: QWidget, visible: bool = True) -> QDockWidget:
        dock = QDockWidget(title, self.win)
        dock.setObjectName(title)
        dock.setWidget(widget)
        self.win.addDockWidget(area, dock)
        dock.setVisible(visible)
        return dock

    def _create_effects_panel(self) -> QWidget:
        panel = QWidget()
        root_layout = QVBoxLayout(panel)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        adjust_scroll = QScrollArea()
        adjust_scroll.setObjectName("inspectorScroll")
        adjust_scroll.setWidgetResizable(True)
        adjust_scroll.setFrameShape(QFrame.Shape.NoFrame)
        adjust_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.win.adjustments_scroll_area = adjust_scroll

        scroll_content = QWidget()
        layout = QVBoxLayout(scroll_content)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.win.histogram_widget = HistogramWidget(self.config)
        layout.addWidget(self.win.histogram_widget)

        self.win.filter_panel = FilterPanel(self.config)
        self.win.filter_panel.filter_changed.connect(self.apply_adjustments_preview)
        layout.addWidget(self.win.filter_panel)

        self.win.fine_tune_group = self._create_slider_group(
            "細緻調整",
            [("亮度", "brightness", self.on_fine_tune_slider_released),
             ("對比", "contrast", self.on_fine_tune_slider_released),
             ("飽和", "saturation", self.on_fine_tune_slider_released)],
            range=self.config.ADJUSTMENT_RANGE,
            default=self.config.ADJUSTMENT_DEFAULT,
            suffix="%",
        )
        self.win.white_balance_group = self._create_slider_group(
            "白平衡",
            [("色溫", "temp", self.on_white_balance_slider_released),
             ("色調", "tint", self.on_white_balance_slider_released)],
            range=self.config.WHITE_BALANCE_TEMP_RANGE,
            default=0,
        )
        self.win.manual_adjust_section = CollapsibleSection("細緻調整與白平衡", expanded=False)
        self.win.manual_adjust_section.add_widget(self.win.fine_tune_group)
        self.win.manual_adjust_section.add_widget(self.win.white_balance_group)
        self.win.manual_adjust_section.toggled.connect(self._on_manual_section_toggled)
        layout.addWidget(self.win.manual_adjust_section)

        adjust_scroll.setWidget(scroll_content)
        root_layout.addWidget(adjust_scroll, 1)

        footer = QFrame()
        footer.setObjectName("adjustFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(8, 8, 8, 8)
        footer_layout.setSpacing(6)
        self.win.adjustments_footer = footer

        buttons = QHBoxLayout()
        for name, title, callback in [
            ("apply_adjustments_button", "套用調整", self.win.apply_adjustments),
            ("cancel_adjustments_button", "取消", self.win.cancel_adjustments),
            ("reset_adjustments_button", "重設", self.win.reset_adjustments),
        ]:
            button = QPushButton(title)
            if name == "apply_adjustments_button":
                button.setObjectName("primaryBtn")
            button.clicked.connect(callback)
            setattr(self.win, name, button)
            buttons.addWidget(button)
        footer_layout.addLayout(buttons)

        self.win.peek_original_button = QPushButton(create_icon("eye"), "按住看原圖 (\\)")
        self.win.peek_original_button.setObjectName("secondaryBtn")
        self.win.peek_original_button.setToolTip("按住此按鈕或反斜線鍵 \\ 可暫時檢視調整前原圖")
        self.win.peek_original_button.pressed.connect(lambda: self.win.model.set_peek_original(True))
        self.win.peek_original_button.released.connect(lambda: self.win.model.set_peek_original(False))
        footer_layout.addWidget(self.win.peek_original_button)

        root_layout.addWidget(footer)
        return panel

    def _create_slider_group(self, title, sliders_config, range, default, suffix=""):
        group_box = QGroupBox(title)
        group_layout = QFormLayout(group_box)
        for label, name, slot in sliders_config:
            slider = ResettableSlider(Qt.Orientation.Horizontal, default_value=default)
            slider.setRange(*range)
            slider.setValue(default)
            slider.setToolTip("雙擊滑桿可快速重設回預設值")
            slider.valueChanged.connect(lambda _value, callback=slot: callback())

            value_label = QLabel(f"{default}{suffix}")
            value_label.setFixedWidth(44)
            value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            slider.valueChanged.connect(lambda v, lbl=value_label, s=suffix: lbl.setText(f"{v}{s}"))

            row_layout = QHBoxLayout()
            row_layout.addWidget(slider)
            row_layout.addWidget(value_label)
            group_layout.addRow(f"{label}:", row_layout)

            setattr(self.win, f"{name}_slider", slider)
            setattr(self.win, f"{name}_value_label", value_label)
        return group_box

    def toggle_dock(self, dock_attr: str, checked: Optional[bool] = None) -> None:
        dock = getattr(self.win, dock_attr, None)
        if dock is None:
            return
        target = (not dock.isVisible()) if checked is None else bool(checked)
        dock.setVisible(target)
        action_attr = "toggle_inspector_action" if dock_attr == "inspector_dock" else "toggle_filmstrip_action"
        self._sync_toggle_action(getattr(self.win, action_attr, None), target)

    @staticmethod
    def _sync_toggle_action(action: Optional[QAction], visible: bool) -> None:
        if action is None:
            return
        action.blockSignals(True)
        action.setChecked(bool(visible))
        action.blockSignals(False)

    def format_status_bar_text(self) -> str:
        """組合左側狀態列分段資訊：序號 ｜ 檔名 ｜ 寬 × 高 ｜ 檔案大小。"""
        model = self.win.model
        if not model.image or not model.current_path:
            return ""
        total = len(model.media_list)
        idx = model.current_index + 1 if 0 <= model.current_index < total else 0
        parts: list[str] = []
        if total > 0 and idx > 0:
            parts.append(f"{idx} / {total}")
        parts.append(os.path.basename(model.current_path))
        w, h = model.image.size
        parts.append(f"{w} × {h}")
        size_text = format_readable_file_size(model.current_path)
        if size_text != "-":
            parts.append(size_text)
        return "  ｜  ".join(parts)

    @requires_image
    def _open_resize_dialog(self, main_window=None):
        dialog = ResizeDialog(QSize(self.win.model.image.width, self.win.model.image.height), self.win)
        if new_size := dialog.get_dimensions():
            self.win._apply_effect(lambda img: img.resize((new_size.width(), new_size.height()), LANCZOS_RESAMPLE))

    @requires_image
    def open_crop_dialog(self, main_window=None) -> None:
        if not self.win._resolve_adjustments() or self.win.model.image is None:
            return
        dialog = CropDialog(self.win.model.image, self.win)
        if box := dialog.get_crop_box():
            self.win._apply_effect(lambda img, b=box: img.crop(b))

    def open_batch_converter(self) -> None:
        dlg = getattr(self.win, "batch_convert_dialog", None)
        if dlg is None:
            dlg = BatchConvertDialog(self.config, self.win.theme_manager, self.win)
            self.win.batch_convert_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def build_open_file_filters(self) -> str:
        img_exts = " ".join(f"*{ext}" for ext in self.config.SUPPORTED_IMAGE_EXTENSIONS)
        vid_exts = " ".join(f"*{ext}" for ext in self.config.SUPPORTED_VIDEO_EXTENSIONS)
        arc_exts = " ".join(f"*{ext}" for ext in self.config.SUPPORTED_ARCHIVE_EXTENSIONS)
        return (
            f"支援的檔案 ({img_exts} {vid_exts} {arc_exts});;"
            f"圖片 ({img_exts});;影片 ({vid_exts});;壓縮檔 ({arc_exts});;所有檔案 (*.*)"
        )

    def show_about_dialog(self) -> None:
        """顯示關於與常用快捷鍵對話框。"""
        shortcuts_html = """
        <p><b>常用快捷鍵:</b></p>
        <ul style="list-style-type:none; padding-left:0;">
            <li><b>Ctrl+O</b>: 開啟檔案</li>
            <li><b>Ctrl+S / Ctrl+Shift+S</b>: 儲存 / 另存為</li>
            <li><b>Ctrl+Z / Ctrl+Shift+Z</b>: 復原 / 重做</li>
            <li><b>Ctrl+Shift+C</b>: 互動式裁切</li>
            <li><b>Ctrl+B</b>: 雙圖比較</li>
            <li><b>F11 / Esc</b>: 切換圖片或影片全螢幕</li>
            <li><b>I</b>: 切換 EXIF 資訊 HUD</li>
            <li><b>\\ (按住)</b>: 調整期間暫時預覽原圖</li>
            <li><b>Ctrl+M</b>: 開啟/關閉放大鏡</li>
            <li><b>Ctrl+T</b>: 切換主題</li>
            <li><b>Tab / Ctrl+Shift+F</b>: 切換右側面板 / 底部縮圖列</li>
            <li><b>Ctrl+&larr; / Ctrl+&rarr;</b>: 上一個/下一個媒體</li>
            <li><b>Space / &larr; / &rarr; / M</b>: 影片或動畫控制</li>
            <li><b>滑鼠滾輪 / 雙擊</b>: 游標中心縮放 / 切換 100% 與最適</li>
        </ul>
        """
        QMessageBox.about(self.win, "關於", f"""
            <h3>{self.config.BASE_WINDOW_TITLE}</h3>
            <p>一個使用 PyQt6 和 Pillow 打造的圖片瀏覽、編輯與影片播放工具。</p>
            {shortcuts_html}
        """)
