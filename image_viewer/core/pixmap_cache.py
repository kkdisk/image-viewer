"""主畫布圖片縮放結果的 LRU Pixmap 快取管理。"""

from collections import OrderedDict
import logging
from typing import Optional

import psutil
from PIL import Image
from PIL.ImageQt import ImageQt
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap


class PixmapCache:
    """管理基礎 QPixmap 與不同縮放比例的 LRU 快取。"""

    def __init__(self, stats_log_interval: int = 50, fallback_max_size: int = 10) -> None:
        self._stats_log_interval = stats_log_interval
        try:
            available_mb = psutil.virtual_memory().available / (1024 * 1024)
            self.max_size = min(20, max(5, int(available_mb / 100)))
            logging.info(f"可用記憶體: {available_mb:.0f} MB, 動態設置快取大小為: {self.max_size}")
        except Exception as error:
            logging.warning(f"無法獲取可用記憶體，使用預設快取大小 {fallback_max_size}: {error}")
            self.max_size = fallback_max_size

        self._scaled_pixmaps: OrderedDict[float, QPixmap] = OrderedDict()
        self._base_pixmap: Optional[QPixmap] = None
        self.hits = 0
        self.misses = 0

    def clear(self) -> None:
        """清除所有快取的縮放圖與底圖。"""
        self._scaled_pixmaps.clear()
        self._base_pixmap = None

    def get_scaled(self, pil_image: Optional[Image.Image], scale: float) -> QPixmap:
        """取得指定縮放比例的 QPixmap，未命中時自 PIL 影像產生並依 LRU 淘汰。"""
        rounded_scale = round(scale, 2)
        if rounded_scale in self._scaled_pixmaps:
            self.hits += 1
            self._scaled_pixmaps.move_to_end(rounded_scale)
            return self._scaled_pixmaps[rounded_scale]

        self.misses += 1
        if self._stats_log_interval > 0 and self.misses % self._stats_log_interval == 0:
            total_access = self.hits + self.misses
            if total_access > 0:
                hit_rate = self.hits / total_access
                logging.info(
                    f"快取統計: Hits={self.hits}, Misses={self.misses}, Hit Rate={hit_rate:.2%}"
                )

        if pil_image is None:
            return QPixmap()

        if self._base_pixmap is None:
            try:
                self._base_pixmap = QPixmap.fromImage(ImageQt(pil_image).copy())
            except Exception as error:
                logging.error(f"從 PIL Image 創建 QPixmap 失敗: {error}")
                return QPixmap()

        scaled_pixmap = self._scale_pixmap(self._base_pixmap, rounded_scale)

        while len(self._scaled_pixmaps) >= self.max_size:
            self._scaled_pixmaps.popitem(last=False)

        self._scaled_pixmaps[rounded_scale] = scaled_pixmap
        return scaled_pixmap

    @staticmethod
    def _scale_pixmap(base_pixmap: QPixmap, scale: float) -> QPixmap:
        safe_scale = max(0.01, round(scale, 2))
        return base_pixmap.scaled(
            max(1, int(base_pixmap.size().width() * safe_scale)),
            max(1, int(base_pixmap.size().height() * safe_scale)),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    @classmethod
    def render_scaled(cls, pil_image: Optional[Image.Image], scale: float) -> QPixmap:
        """將單張 PIL 影像直接轉換並縮放為 QPixmap（不寫入快取，適用動態影格）。"""
        if pil_image is None:
            return QPixmap()
        try:
            base = QPixmap.fromImage(ImageQt(pil_image).copy())
        except Exception as error:
            logging.error(f"從 PIL Image 創建 QPixmap 失敗: {error}")
            return QPixmap()
        return cls._scale_pixmap(base, scale)
