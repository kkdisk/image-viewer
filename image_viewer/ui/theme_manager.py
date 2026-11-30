"""應用程式深／淺色主題與 Windows 原生標題列外觀管理。"""

import ctypes
import logging
import os
import sys
from typing import Optional
import weakref

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPalette, QPixmapCache
from PyQt6.QtWidgets import QApplication, QWidget


class ThemeManager(QObject):
    """管理深色／亮色主題切換，並同步更新已註冊頂層視窗的標題列。"""

    theme_changed = pyqtSignal(str)

    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self.original_palette = app.style().standardPalette()
        self._fallback_dark_stylesheet = self._get_fallback_stylesheet()
        self._light_stylesheet = self._get_light_stylesheet()
        self.themes = ["light", "dark"]
        self.current_theme_name = self.themes[0]
        self._windows: weakref.WeakSet[QWidget] = weakref.WeakSet()

    def register_window(self, window: QWidget) -> None:
        """註冊頂層視窗，確保主題切換時同步套用原生暗色標題列。"""
        self._windows.add(window)
        self.apply_window_titlebar_theme(window, self.current_theme_name == "dark")

    def apply_theme(self, theme_name: str) -> None:
        """套用指定名稱的主題"""
        if theme_name not in self.themes:
            logging.warning(f"未知的主題: {theme_name}。退回至 'light'。")
            theme_name = "light"

        self.current_theme_name = theme_name

        if theme_name == "dark":
            self._apply_dark_palette()
            stylesheet = self._load_stylesheet_from_file("dark_theme.qss")
            if stylesheet is None:
                logging.warning("dark_theme.qss 載入失敗，使用內嵌備份樣式。")
                stylesheet = self._fallback_dark_stylesheet
            self.app.setStyleSheet(stylesheet)
        else:
            self.app.setPalette(self.original_palette)
            self.app.setStyleSheet(self._light_stylesheet)

        is_dark = theme_name == "dark"
        QPixmapCache.clear()
        for window in list(self._windows):
            self.apply_window_titlebar_theme(window, is_dark)
            window.update()

        self.theme_changed.emit(theme_name)
        logging.info(f"已切換主題至: {theme_name}")

    def toggle_theme(self) -> None:
        """循環切換到下一個可用的主題"""
        try:
            current_index = self.themes.index(self.current_theme_name)
        except ValueError:
            current_index = 0
        next_theme = self.themes[(current_index + 1) % len(self.themes)]
        self.apply_theme(next_theme)

    @staticmethod
    def apply_window_titlebar_theme(window: QWidget, is_dark: bool) -> None:
        """於 Windows 10/11 啟用或關閉 DWM 原生暗色標題列（其他平台為無操作）。"""
        if sys.platform != "win32" or window is None:
            return
        try:
            hwnd = int(window.winId())
            if not hwnd:
                return
            value = ctypes.c_int(1 if is_dark else 0)
            dwmapi = ctypes.windll.dwmapi
            # Windows 11 / 10 20H1+ 使用 20；較舊組建退回 19
            for attr in (20, 19):
                result = dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd),
                    ctypes.c_uint(attr),
                    ctypes.byref(value),
                    ctypes.sizeof(value),
                )
                if result == 0:
                    break
        except Exception as error:
            logging.debug(f"套用視窗標題列主題略過: {error}")

    def _apply_dark_palette(self) -> None:
        dark_palette = QPalette()
        dark_palette.setColor(QPalette.ColorRole.Window, QColor(32, 33, 36))
        dark_palette.setColor(QPalette.ColorRole.WindowText, QColor(224, 226, 230))
        dark_palette.setColor(QPalette.ColorRole.Base, QColor(24, 25, 27))
        dark_palette.setColor(QPalette.ColorRole.AlternateBase, QColor(42, 44, 50))
        dark_palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(36, 38, 43))
        dark_palette.setColor(QPalette.ColorRole.ToolTipText, QColor(228, 230, 235))
        dark_palette.setColor(QPalette.ColorRole.Text, QColor(224, 226, 230))
        dark_palette.setColor(QPalette.ColorRole.Button, QColor(52, 55, 62))
        dark_palette.setColor(QPalette.ColorRole.ButtonText, QColor(224, 226, 230))
        dark_palette.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.red)
        dark_palette.setColor(QPalette.ColorRole.Link, QColor(56, 152, 236))
        dark_palette.setColor(QPalette.ColorRole.Highlight, QColor(0, 120, 215))
        dark_palette.setColor(QPalette.ColorRole.HighlightedText, Qt.GlobalColor.white)
        dark_palette.setColor(
            QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(104, 109, 118)
        )
        dark_palette.setColor(
            QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(104, 109, 118)
        )
        self.app.setPalette(dark_palette)

    def _load_stylesheet_from_file(self, file_path: str) -> Optional[str]:
        """嘗試從檔案讀取 QSS 字串"""
        try:
            base_path = getattr(
                sys, "_MEIPASS",
                os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            )
            full_path = os.path.join(base_path, file_path)
            if not os.path.exists(full_path):
                full_path = file_path
            with open(full_path, "r", encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            logging.warning(f"樣式表檔案未找到: {file_path}")
            return None
        except Exception as e:
            logging.error(f"讀取樣式表時發生錯誤: {e}", exc_info=True)
            return None

    @staticmethod
    def _get_light_stylesheet() -> str:
        """亮色主題的卡片、按鈕與狀態列輔助樣式。"""
        return """
        QFrame#startupCard {
            background-color: #ffffff;
            border: 2px dashed #c7cdd6;
            border-radius: 14px;
            padding: 32px;
        }
        QFrame#statusCard, QFrame#infoCard {
            background-color: #f6f8fa;
            border: 1px solid #d0d7de;
            border-radius: 8px;
        }
        QWidget#footerBar {
            background-color: #f3f4f6;
            border-top: 1px solid #d0d7de;
        }
        QFrame#hudOverlay {
            background-color: rgba(20, 22, 26, 215);
            border: 1px solid rgba(255, 255, 255, 45);
            border-radius: 8px;
            padding: 8px 12px;
        }
        QFrame#hudOverlay QLabel { color: #f0f2f5; background: transparent; font-size: 12px; }
        QFrame#animationBar {
            background-color: rgba(24, 26, 30, 225);
            border: 1px solid rgba(255, 255, 255, 45);
            border-radius: 18px;
            padding: 4px 10px;
        }
        QFrame#animationBar QLabel { color: #f0f2f5; background: transparent; font-size: 12px; }
        QFrame#animationBar QPushButton {
            background-color: rgba(255, 255, 255, 22);
            border: 1px solid rgba(255, 255, 255, 35);
            color: #f0f2f5;
            padding: 3px 8px;
            border-radius: 10px;
        }
        QFrame#animationBar QComboBox {
            background-color: rgba(40, 44, 52, 230);
            color: #f0f2f5;
            border: 1px solid rgba(255, 255, 255, 40);
            border-radius: 8px;
            padding: 2px 6px;
        }
        QPushButton#fsNavBtn {
            background-color: rgba(20, 22, 26, 175);
            border: 1px solid rgba(255, 255, 255, 50);
            color: #ffffff;
            font-size: 24px;
            font-weight: bold;
            border-radius: 22px;
            padding: 0 0 3px 0;
        }
        QPushButton#fsNavBtn:hover { background-color: rgba(0, 120, 215, 215); }
        QPushButton#fsNavBtn:disabled {
            background-color: rgba(20, 22, 26, 75);
            color: rgba(255, 255, 255, 70);
        }
        QFrame#fsTopBar {
            background-color: rgba(20, 22, 26, 200);
            border: 1px solid rgba(255, 255, 255, 45);
            border-radius: 16px;
        }
        QFrame#fsTopBar QLabel { color: #f0f2f5; background: transparent; font-size: 12px; font-weight: bold; }
        QFrame#fsTopBar QPushButton {
            background-color: rgba(255, 255, 255, 24);
            border: 1px solid rgba(255, 255, 255, 38);
            color: #f0f2f5;
            padding: 3px 10px;
            border-radius: 10px;
            font-size: 12px;
        }
        QTabWidget#inspectorTabs::pane { border: none; border-top: 1px solid #d0d7de; }
        QTabWidget#inspectorTabs > QTabBar::tab {
            padding: 7px 16px; border: none; border-bottom: 2px solid transparent;
            color: #59636e; background: #f3f4f6;
        }
        QTabWidget#inspectorTabs > QTabBar::tab:selected {
            color: #1f2328; background: #ffffff; border-bottom: 2px solid #0078d7; font-weight: bold;
        }
        QScrollArea#inspectorScroll { border: none; background: transparent; }
        QListWidget#filmstripList {
            background-color: #f3f4f6; border: none; border-top: 1px solid #d0d7de; padding: 4px 6px;
        }
        QListWidget#filmstripList::item { border-radius: 8px; padding: 3px; border: 2px solid transparent; }
        QListWidget#filmstripList::item:selected {
            background-color: rgba(0, 120, 215, 0.16); border: 2px solid #0078d7;
        }
        QTreeWidget#exifTree {
            alternate-background-color: #f6f8fa; border: 1px solid #d0d7de; border-radius: 6px;
        }
        QLabel#titleLabel { font-size: 16px; font-weight: bold; color: #1f2328; }
        QLabel#subtitleLabel { font-size: 12px; color: #59636e; }
        QLabel#statsLabel { font-size: 12px; color: #4b5563; }
        QGroupBox {
            border: 1px solid #d0d7de;
            border-radius: 6px;
            margin-top: 12px;
            padding: 14px 10px 10px 10px;
            font-weight: bold;
        }
        QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 10px; padding: 0 6px; }
        QPushButton#primaryBtn {
            background-color: #0078d7;
            color: #ffffff;
            border: none;
            border-radius: 5px;
            padding: 6px 14px;
            font-weight: bold;
        }
        QPushButton#primaryBtn:hover { background-color: #1687e0; }
        QPushButton#primaryBtn:disabled { background-color: #b8d3ea; color: #ffffff; }
        QPushButton#dangerBtn {
            background-color: #c42b1c;
            color: #ffffff;
            border: none;
            border-radius: 5px;
            padding: 6px 12px;
            font-weight: bold;
        }
        QPushButton#dangerBtn:hover { background-color: #d83b2a; }
        QPushButton#dangerBtn:disabled { background-color: #e6b8b3; color: #ffffff; }
        QPushButton#quickFixBtn {
            background-color: #f6f8fa; border: 1px solid #d0d7de; border-radius: 6px; padding: 5px 8px;
        }
        QPushButton#quickFixBtn:checked {
            background-color: rgba(0, 120, 215, 0.14); border: 1.5px solid #0078d7; font-weight: bold;
        }
        QToolButton#styleCardBtn {
            background-color: #f6f8fa; border: 1.5px solid #d0d7de; border-radius: 6px;
            padding: 4px 2px 5px 2px; font-size: 11px;
        }
        QToolButton#styleCardBtn:checked {
            background-color: rgba(0, 120, 215, 0.14); border: 2px solid #0078d7; font-weight: bold;
        }
        QPushButton#collapsibleHeader {
            background-color: #f3f4f6; border: 1px solid #d0d7de; border-radius: 6px;
            color: #1f2328; padding: 6px 10px; text-align: left; font-weight: bold;
        }
        QPushButton#collapsibleHeader:hover { background-color: #e9ecef; }
        QPushButton#collapsibleHeader:checked { border-color: #0078d7; }
        QFrame#adjustFooter { background-color: #f6f8fa; border-top: 1px solid #d0d7de; }
        """

    @staticmethod
    def _get_fallback_stylesheet() -> str:
        """返回內嵌的備份深色 QSS 樣式表"""
        return """
        QWidget { color: #dcdcdc; font-family: 'Segoe UI', 'Microsoft JhengHei', sans-serif; }
        QMainWindow, QDialog { background-color: #202124; }
        QScrollArea#scrollArea, QLabel#imageLabel, QWidget#startupPage {
            border: none; background-color: #18191b;
        }
        QFrame#startupCard {
            background-color: #232529; border: 2px dashed #3f434c; border-radius: 14px; padding: 32px;
        }
        QFrame#statusCard, QFrame#infoCard {
            background-color: #25272b; border: 1px solid #353840; border-radius: 8px;
        }
        QWidget#footerBar { background-color: #25262a; border-top: 1px solid #383a40; }
        QFrame#hudOverlay {
            background-color: rgba(20, 22, 26, 215);
            border: 1px solid rgba(255, 255, 255, 45);
            border-radius: 8px; padding: 8px 12px;
        }
        QFrame#hudOverlay QLabel { color: #f0f2f5; background: transparent; }
        QFrame#animationBar {
            background-color: rgba(24, 26, 30, 225);
            border: 1px solid rgba(255, 255, 255, 45);
            border-radius: 18px; padding: 4px 10px;
        }
        QFrame#animationBar QLabel { color: #f0f2f5; background: transparent; }
        QPushButton#fsNavBtn {
            background-color: rgba(20, 22, 26, 175); color: #ffffff;
            font-size: 24px; font-weight: bold; border-radius: 22px;
        }
        QFrame#fsTopBar {
            background-color: rgba(20, 22, 26, 200);
            border: 1px solid rgba(255, 255, 255, 45); border-radius: 16px;
        }
        QFrame#fsTopBar QLabel, QFrame#fsTopBar QPushButton { color: #f0f2f5; background: transparent; }
        QListWidget#filmstripList { background-color: #1c1d21; border-top: 1px solid #32353d; }
        QListWidget#filmstripList::item:selected { border: 2px solid #3898ec; }
        QScrollArea#inspectorScroll { border: none; background-color: #222327; }
        QPushButton#primaryBtn {
            background-color: #0078d7; color: #ffffff; border: none; border-radius: 5px; padding: 6px 12px;
        }
        QPushButton#dangerBtn {
            background-color: #c42b1c; color: #ffffff; border: none; border-radius: 5px; padding: 6px 12px;
        }
        QComboBox {
            background-color: #2c2e34; color: #e6e8ec; padding: 5px 8px;
            border: 1px solid #454954; border-radius: 4px;
        }
        QComboBox QAbstractItemView {
            background-color: #2b2d33; color: #e6e8ec; selection-background-color: #0078d7;
        }
        QSlider::handle:horizontal {
            background: #0078d7; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px;
        }
        QSlider::handle:horizontal:disabled { background: #525660; }
        QGroupBox { border: 1px solid #383a42; border-radius: 6px; margin-top: 12px; padding: 14px 10px 10px 10px; }
        QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 10px; padding: 0 6px; }
        """
