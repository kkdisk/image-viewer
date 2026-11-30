"""右側「資訊 / EXIF」檢視面板與友善格式轉換工具。"""

import os
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

from PIL import Image
from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from image_viewer.core.exif_utils import ExifDecoder

NOISY_EXIF_TAGS = {
    "ExifOffset",
    "GPSInfo",
    "MakerNote",
    "InteroperabilityOffset",
    "PrintImageMatching",
    "UserComment",
}

_ORIENTATION_LABELS = {
    1: "標準 (1)",
    2: "水平翻轉 (2)",
    3: "旋轉 180° (3)",
    4: "垂直翻轉 (4)",
    5: "順時針 90° 並翻轉 (5)",
    6: "順時針 90° (6)",
    7: "逆時針 90° 並翻轉 (7)",
    8: "逆時針 90° (8)",
}

_RES_UNIT_LABELS = {1: "無單位", 2: "英吋 (DPI)", 3: "公分 (DPCM)"}


def format_readable_file_size(path: Optional[str]) -> str:
    if not path or not os.path.isfile(path):
        return "-"
    try:
        size = os.path.getsize(path)
    except OSError:
        return "-"
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.2f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _fmt_exposure(val) -> str:
    try:
        sec = float(val)
        return f"1/{round(1.0 / sec)}s" if 0 < sec < 1 else f"{sec:g}s"
    except (TypeError, ValueError):
        return str(val)


def _fmt_float_prefixed(val, prefix: str = "", suffix: str = "") -> str:
    try:
        return f"{prefix}{float(val):g}{suffix}"
    except (TypeError, ValueError):
        return f"{prefix}{val}{suffix}"


def _fmt_mapped_label(val, mapping: Dict[int, str]) -> str:
    try:
        return mapping.get(int(val), str(val))
    except (TypeError, ValueError):
        return str(val)


def format_exif_tag_value(tag_name: str, value: object, decoder: ExifDecoder) -> str:
    """將常見 EXIF 數值轉換為適合閱讀的格式。"""
    if isinstance(value, bytes):
        return decoder.decode_bytes(value)
    formatters = {
        "ExposureTime": _fmt_exposure,
        "FNumber": lambda v: _fmt_float_prefixed(v, prefix="f/"),
        "FocalLength": lambda v: _fmt_float_prefixed(v, suffix="mm"),
        "Orientation": lambda v: _fmt_mapped_label(v, _ORIENTATION_LABELS),
        "ResolutionUnit": lambda v: _fmt_mapped_label(v, _RES_UNIT_LABELS),
    }
    formatter = formatters.get(tag_name)
    return formatter(value) if formatter is not None else str(value)


def _extract_exif_text(exif_data: Optional[Dict], tag_id: int, decoder: ExifDecoder) -> str:
    if not exif_data or tag_id not in exif_data:
        return ""
    val = exif_data[tag_id]
    return decoder.decode_bytes(val) if isinstance(val, bytes) else str(val).strip()


def build_summary_rows(
    path: Optional[str],
    image: Optional[Image.Image],
    exif_data: Optional[Dict],
    decoder: ExifDecoder,
) -> List[Tuple[str, str]]:
    """產生資訊卡片的重點摘要項目清單。"""
    if image is None and not path:
        return []
    dims = f"{image.width} × {image.height} px" if image is not None else "-"
    mode = image.mode if image is not None else "-"
    size_text = format_readable_file_size(path)

    make = _extract_exif_text(exif_data, 271, decoder)
    model = _extract_exif_text(exif_data, 272, decoder)
    camera = model if model.lower().startswith(make.lower()) and make else f"{make} {model}".strip()

    exp_parts = _collect_exposure_parts(exif_data, decoder)
    shot_time = _extract_exif_text(exif_data, 36867, decoder) or _extract_exif_text(exif_data, 306, decoder)

    rows: List[Tuple[str, str]] = [
        ("尺寸", dims),
        ("檔案大小", size_text),
        ("色彩模式", mode),
    ]
    if camera:
        rows.append(("相機", camera))
    if exp_parts:
        rows.append(("曝光參數", " · ".join(exp_parts)))
    if shot_time:
        rows.append(("拍攝時間", shot_time))
    return rows


def _collect_exposure_parts(exif_data: Optional[Dict], decoder: ExifDecoder) -> List[str]:
    if not exif_data:
        return []
    parts: List[str] = []
    if 33437 in exif_data:
        parts.append(_fmt_float_prefixed(exif_data[33437], prefix="f/"))
    if 33434 in exif_data:
        parts.append(_fmt_exposure(exif_data[33434]))
    iso = exif_data.get(34855) or exif_data.get(34867)
    if iso is not None:
        parts.append(f"ISO {iso}")
    if 37386 in exif_data:
        parts.append(_fmt_float_prefixed(exif_data[37386], suffix="mm"))
    return parts


def build_copyable_summary(
    path: Optional[str],
    image: Optional[Image.Image],
    exif_data: Optional[Dict],
    decoder: ExifDecoder,
) -> str:
    """組合可一鍵複製至剪貼簿的檔案／拍攝摘要文字。"""
    name = os.path.basename(path) if path else "未命名圖片"
    lines = [f"檔案: {name}"]
    for k, v in build_summary_rows(path, image, exif_data, decoder):
        lines.append(f"{k}: {v}")
    if path:
        lines.append(f"路徑: {path}")
    return "\n".join(lines)


class InfoInspectorPanel(QWidget):
    """結合精選摘要卡片、動作按鈕與可搜尋乾淨 EXIF 表格的側邊欄元件。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._current_path: Optional[str] = None
        self._summary_text = ""
        self._all_entries: List[Tuple[str, str]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        root.addWidget(self._build_summary_card())

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("搜尋 EXIF 標籤或數值...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._apply_filter)
        root.addWidget(self.filter_edit)

        self.exif_tree = QTreeWidget()
        self.exif_tree.setObjectName("exifTree")
        self.exif_tree.setHeaderLabels(["標籤", "值"])
        self.exif_tree.setRootIsDecorated(False)
        self.exif_tree.setAlternatingRowColors(True)
        self.exif_tree.setIndentation(0)
        self.exif_tree.setColumnWidth(0, 120)
        self.exif_tree.header().setStretchLastSection(True)
        self.exif_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        root.addWidget(self.exif_tree, 1)

        self.clear()

    def _build_summary_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("infoCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        self.filename_label = QLabel("尚未載入媒體")
        self.filename_label.setWordWrap(True)
        self.filename_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.filename_label)

        self._summary_form = QFormLayout()
        self._summary_form.setContentsMargins(0, 2, 0, 2)
        self._summary_form.setSpacing(4)
        layout.addLayout(self._summary_form)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.copy_btn = QPushButton("複製資訊")
        self.copy_btn.setObjectName("secondaryBtn")
        self.copy_btn.clicked.connect(self.copy_summary)
        self.open_folder_btn = QPushButton("開啟資料夾")
        self.open_folder_btn.setObjectName("secondaryBtn")
        self.open_folder_btn.clicked.connect(self.open_containing_folder)
        actions.addWidget(self.copy_btn)
        actions.addWidget(self.open_folder_btn)
        layout.addLayout(actions)
        return card

    def update_info(
        self,
        path: Optional[str],
        image: Optional[Image.Image],
        exif_data: Optional[Dict],
        decoder: ExifDecoder,
    ) -> None:
        self._current_path = path
        self.filename_label.setText(os.path.basename(path) if path else "尚未載入媒體")
        self._rebuild_summary_rows(build_summary_rows(path, image, exif_data, decoder))
        self._summary_text = build_copyable_summary(path, image, exif_data, decoder)

        has_file = bool(path and os.path.exists(path))
        self.copy_btn.setEnabled(image is not None or bool(path))
        self.open_folder_btn.setEnabled(has_file)

        self._all_entries = self._extract_clean_entries(exif_data, decoder)
        self._apply_filter(self.filter_edit.text())

    def clear(self) -> None:
        self._current_path = None
        self._summary_text = ""
        self._all_entries = []
        self.filename_label.setText("尚未載入媒體")
        self._rebuild_summary_rows([])
        self.copy_btn.setEnabled(False)
        self.open_folder_btn.setEnabled(False)
        self.exif_tree.clear()
        QTreeWidgetItem(self.exif_tree, ["無 EXIF 資訊", ""])

    def copy_summary(self) -> None:
        if self._summary_text:
            QApplication.clipboard().setText(self._summary_text)

    def open_containing_folder(self) -> None:
        if not self._current_path or not os.path.exists(self._current_path):
            return
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._current_path)])
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(self._current_path)))

    def _rebuild_summary_rows(self, rows: List[Tuple[str, str]]) -> None:
        while self._summary_form.rowCount() > 0:
            self._summary_form.removeRow(0)
        for label, value in rows:
            val_lbl = QLabel(value)
            val_lbl.setWordWrap(True)
            val_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._summary_form.addRow(f"{label}:", val_lbl)

    def _extract_clean_entries(
        self, exif_data: Optional[Dict], decoder: ExifDecoder
    ) -> List[Tuple[str, str]]:
        if not exif_data:
            return []
        from PIL.ExifTags import TAGS

        entries: List[Tuple[str, str]] = []
        for tag_id, raw_val in exif_data.items():
            tag_name = str(TAGS.get(tag_id, f"Unknown ({tag_id})"))
            if tag_name in NOISY_EXIF_TAGS:
                continue
            formatted = format_exif_tag_value(tag_name, raw_val, decoder)
            if len(formatted) > 150:
                formatted = formatted[:150] + "..."
            entries.append((tag_name, formatted))
        return entries

    def _apply_filter(self, keyword: str) -> None:
        self.exif_tree.clear()
        q = keyword.strip().lower()
        matched = [
            (tag, val)
            for tag, val in self._all_entries
            if not q or q in tag.lower() or q in val.lower()
        ]
        if not matched:
            msg = "沒有符合搜尋條件的標籤" if (q and self._all_entries) else "無 EXIF 資訊"
            QTreeWidgetItem(self.exif_tree, [msg, ""])
            return
        for tag, val in matched:
            item = QTreeWidgetItem(self.exif_tree, [tag, val])
            item.setToolTip(0, tag)
            item.setToolTip(1, val)
