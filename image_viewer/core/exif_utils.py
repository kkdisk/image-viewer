"""EXIF 標籤解碼與格式化工具。"""

import logging
import sys
from typing import Dict, List, Optional, Tuple

from PIL.ExifTags import TAGS


class ExifDecoder:
    """提供有界快取的 EXIF 二進位資料解碼與樹狀項目格式化。"""

    def __init__(self, max_cache_size: int = 100) -> None:
        self._max_cache_size = max_cache_size
        self._cache: Dict[bytes, str] = {}

    def decode_bytes(self, data: bytes) -> str:
        """嘗試解碼 EXIF bytes 資料（含容量上限快取）。"""
        if not data:
            return "[空數據]"
        if data in self._cache:
            return self._cache[data]

        stripped = data.rstrip(b"\x00")
        encodings = ["utf-8", "latin-1", "ascii"]
        try:
            encodings.append(sys.getdefaultencoding())
        except Exception:
            pass

        result = ""
        for encoding in encodings:
            try:
                decoded = stripped.decode(encoding, errors="strict")
                if all(c.isprintable() or c.isspace() for c in decoded.strip()):
                    if decoded.startswith("\ufeff"):
                        decoded = decoded[1:]
                    result = decoded.strip()
                    break
            except (UnicodeDecodeError, AttributeError):
                continue

        if not result:
            if len(stripped) <= 20:
                result = f"[Hex: {stripped.hex()}]"
            else:
                result = f"[二進位資料, 長度 {len(stripped)} bytes]"

        if len(self._cache) >= self._max_cache_size:
            # 超過容量上限時整體清除，避免記憶體無限成長
            self._cache.clear()
        self._cache[data] = result
        return result

    def format_entries(
        self,
        exif_data: Optional[Dict],
        max_value_length: int = 150,
    ) -> List[Tuple[str, str]]:
        """將 EXIF 字典轉換為可顯示的 (標籤名稱, 值) 清單。"""
        if not exif_data:
            return []
        entries: List[Tuple[str, str]] = []
        try:
            for tag_id, value in exif_data.items():
                tag_name = str(TAGS.get(tag_id, f"Unknown ({tag_id})"))
                if isinstance(value, bytes):
                    display_value = self.decode_bytes(value)
                else:
                    display_value = str(value)
                if len(display_value) > max_value_length:
                    display_value = display_value[:max_value_length] + "..."
                entries.append((tag_name, display_value))
        except Exception as error:
            logging.error(f"解析 EXIF 標籤時出錯: {error}")
            return [("解析 EXIF 時出錯", str(error))]
        return entries

    def populate_tree(self, tree_widget, exif_data: Optional[Dict]) -> None:
        """清空並填入 QTreeWidget 的 EXIF 標籤項目。"""
        from PyQt6.QtWidgets import QTreeWidgetItem

        tree_widget.clear()
        entries = self.format_entries(exif_data)
        if not entries:
            QTreeWidgetItem(tree_widget, ["無 EXIF 資訊", ""])
            return
        for tag_name, display_value in entries:
            QTreeWidgetItem(tree_widget, [tag_name, display_value])
