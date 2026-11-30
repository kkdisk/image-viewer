"""使用者介面與視窗偏好設定的持久化儲存。"""

import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional


def default_preferences_path() -> Path:
    """依作業系統回傳預設的使用者偏好設定檔路徑。"""
    if os.name == "nt":
        app_data = os.getenv("APPDATA")
        if app_data:
            return Path(app_data) / "ImageViewer" / "preferences.json"
    return Path.home() / ".image_viewer" / "preferences.json"


class UserPreferences:
    """安全載入與原子寫入視窗幾何、主題、面板狀態及最近開啟檔案。"""

    MAX_RECENT_FILES = 10

    def __init__(self, path: Optional[Path | str] = None) -> None:
        self.path = Path(path) if path else default_preferences_path()

    def load(self) -> Dict[str, Any]:
        """從磁碟載入偏好設定；檔案不存在或損毀時回傳空字典。"""
        try:
            if not self.path.exists():
                return {}
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as error:
            logging.warning(f"讀取偏好設定失敗，將使用預設值: {error}")
            return {}

    def save(self, data: Dict[str, Any]) -> bool:
        """以同目錄暫存檔原子取代方式寫入偏好設定。"""
        tmp_path: Optional[str] = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(data, ensure_ascii=False, indent=2)
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self.path.parent,
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = handle.name
                handle.write(payload)
            os.replace(tmp_path, self.path)
            tmp_path = None
            return True
        except Exception as error:
            logging.warning(f"儲存偏好設定失敗: {error}")
            return False
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    @classmethod
    def push_recent_file(cls, recent_files: List[str], file_path: str) -> List[str]:
        """將檔案加入最近開啟清單最前端並去重複與限制數量。"""
        normalized = os.path.normpath(file_path)
        norm_key = os.path.normcase(normalized)
        filtered = [p for p in recent_files if os.path.normcase(os.path.normpath(p)) != norm_key]
        return [normalized, *filtered][: cls.MAX_RECENT_FILES]

    @staticmethod
    def _apply_window_geometry(window: Any, prefs: Dict[str, Any]) -> None:
        from PyQt6.QtCore import Qt

        if "width" in prefs and "height" in prefs:
            window.resize(int(prefs["width"]), int(prefs["height"]))
        if "x" in prefs and "y" in prefs:
            window.move(int(prefs["x"]), int(prefs["y"]))
        if prefs.get("maximized"):
            window.setWindowState(window.windowState() | Qt.WindowState.WindowMaximized)

    @staticmethod
    def apply_to_window(window: Any, prefs: Dict[str, Any]) -> None:
        """將偏好字典套用至主視窗幾何、Dock 可見性與最適縮放模式。"""
        if not prefs:
            return
        UserPreferences._apply_window_geometry(window, prefs)
        for name in ("inspector_dock", "filmstrip_dock"):
            if name in prefs and hasattr(window, name):
                getattr(window, name).setVisible(bool(prefs[name]))
        if "inspector_dock" not in prefs and "effects_dock" in prefs and hasattr(window, "inspector_dock"):
            window.inspector_dock.setVisible(bool(prefs["effects_dock"]))
        if "inspector_tab" in prefs and hasattr(window, "inspector_tabs"):
            tab_idx = int(prefs["inspector_tab"])
            if 0 <= tab_idx < window.inspector_tabs.count():
                window.inspector_tabs.setCurrentIndex(tab_idx)
        if "fit_to_window" in prefs:
            window.toggle_fit_to_window_mode(bool(prefs["fit_to_window"]))

    def save_from_window(self, window: Any) -> bool:
        """從主視窗收集目前幾何與面板狀態並寫入設定檔。"""
        geom = window.normalGeometry() if window.isMaximized() else window.geometry()
        inspector_vis = (
            window.inspector_dock.isVisible()
            if hasattr(window, "inspector_dock")
            else window.effects_dock.isVisible()
        )
        tab_idx = window.inspector_tabs.currentIndex() if hasattr(window, "inspector_tabs") else 0
        return self.save({
            "width": geom.width(),
            "height": geom.height(),
            "x": geom.x(),
            "y": geom.y(),
            "maximized": window.isMaximized(),
            "theme": window.theme_manager.current_theme_name,
            "fit_to_window": window.is_fit_to_window_mode,
            "inspector_dock": inspector_vis,
            "inspector_tab": tab_idx,
            "effects_dock": inspector_vis,
            "filmstrip_dock": window.filmstrip_dock.isVisible(),
            "recent_files": window._recent_files,
        })

    @staticmethod
    def populate_recent_menu(menu: Any, recent_files: List[str], open_callback: Any) -> None:
        """依最近檔案清單重新建立子選單項目。"""
        if menu is None:
            return
        from PyQt6.QtGui import QAction

        menu.clear()
        if not recent_files:
            empty = QAction("（無紀錄）", menu)
            empty.setEnabled(False)
            menu.addAction(empty)
            return
        for path in recent_files:
            action = QAction(os.path.basename(path) or path, menu)
            action.setToolTip(path)
            action.triggered.connect(lambda _, p=path: open_callback(p))
            menu.addAction(action)
