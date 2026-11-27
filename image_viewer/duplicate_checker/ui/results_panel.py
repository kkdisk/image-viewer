"""結果顯示面板 — 非同步縮圖、篩選、智慧保留策略與群組列表。"""

import os
from pathlib import Path
from typing import Dict

from PIL import Image, ImageOps
from PyQt6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QAction, QIcon, QImage, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QMenu,
    QPushButton, QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from image_viewer.config import Config
from image_viewer.core.image_ops import validate_image_dimensions
from image_viewer.duplicate_checker.core.comparator import DuplicateGroup
from image_viewer.duplicate_checker.core.utils import format_size

_STRATEGY_OPTIONS = [
    ("保留最高畫質", "highest_quality"),
    ("保留最早檔案", "oldest"),
    ("保留最新檔案", "newest"),
    ("保留最短路徑", "shortest_path"),
]


class _ThumbSignals(QObject):
    ready = pyqtSignal(bytes, int, int, str, int)


class _ResultThumbWorker(QRunnable):
    """在背景執行緒產生結果清單縮圖並校正 EXIF 方向（純 Pillow 輸出避免跨執行緒 Qt 鎖定）。"""

    def __init__(self, filepath: str, size: int, generation: int, max_pixels: int) -> None:
        super().__init__()
        self.filepath = filepath
        self.size = size
        self.generation = generation
        self.max_pixels = max_pixels
        self.signals = _ThumbSignals()
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            with Image.open(self.filepath) as source:
                validate_image_dimensions(source, self.max_pixels)
                oriented = ImageOps.exif_transpose(source)
                try:
                    rgba = oriented.convert("RGBA") if oriented.mode != "RGBA" else oriented.copy()
                finally:
                    if oriented is not source:
                        oriented.close()
                try:
                    rgba.thumbnail((self.size, self.size))
                    raw = rgba.tobytes("raw", "RGBA")
                    w, h = rgba.size
                finally:
                    rgba.close()
            self.signals.ready.emit(raw, w, h, self.filepath, self.generation)
        except Exception:
            pass


class ResultsPanel(QWidget):
    """重複圖片結果顯示面板。"""

    image_selected = pyqtSignal(str)
    selection_changed = pyqtSignal(list)
    compare_requested = pyqtSignal(str, str)
    open_in_viewer_requested = pyqtSignal(str)
    open_in_explorer_requested = pyqtSignal(str)

    THUMB_SIZE = 44

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._groups: list[DuplicateGroup] = []
        self._strategy: str = "highest_quality"
        self._filter_mode: str = "all"
        self._generation = 0
        self._thumb_cache: Dict[str, QIcon] = {}
        self._path_items: Dict[str, list[QTreeWidgetItem]] = {}
        # 不設 parent 避免 QWidget 銷毀時於持有 Python GIL 狀態觸發 ~QThreadPool 死結
        self._thread_pool = QThreadPool()
        self._thread_pool.setMaxThreadCount(2)
        self._max_pixels = Config.DEFAULT_CONFIG["MAX_IMAGE_PIXELS"]
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 12, 8, 8)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("重複群組")
        title.setObjectName("titleLabel")
        header.addWidget(title)
        header.addStretch()

        self._count_label = QLabel("")
        self._count_label.setObjectName("subtitleLabel")
        header.addWidget(self._count_label)
        layout.addLayout(header)

        # 工具列：全選、篩選與智慧保留策略
        btn_bar = QHBoxLayout()
        btn_bar.setSpacing(6)
        self._select_all_dup_btn = QPushButton("選取所有重複")
        self._select_all_dup_btn.setToolTip("依目前保留策略勾選每組中可移除的圖片")
        self._select_all_dup_btn.clicked.connect(self._select_all_duplicates)
        btn_bar.addWidget(self._select_all_dup_btn)

        self._deselect_all_btn = QPushButton("取消全選")
        self._deselect_all_btn.clicked.connect(self._deselect_all)
        btn_bar.addWidget(self._deselect_all_btn)

        self._expand_btn = QPushButton("全部收合")
        self._expand_btn.clicked.connect(self._toggle_expand)
        btn_bar.addWidget(self._expand_btn)
        btn_bar.addStretch()

        self._filter_combo = QComboBox()
        self._filter_combo.addItems(["全部群組", "僅精確相同", "僅視覺相似"])
        self._filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        btn_bar.addWidget(self._filter_combo)

        self._strategy_combo = QComboBox()
        for label, key in _STRATEGY_OPTIONS:
            self._strategy_combo.addItem(label, key)
        self._strategy_combo.setToolTip("選擇建議保留圖片的自動判斷規則")
        self._strategy_combo.currentIndexChanged.connect(self._on_strategy_changed)
        btn_bar.addWidget(self._strategy_combo)
        layout.addLayout(btn_bar)

        # 堆疊視圖：空狀態引導 vs 樹狀結果
        self._stack = QStackedWidget()

        empty_card = QWidget()
        empty_card.setObjectName("emptyStateCard")
        empty_layout = QVBoxLayout(empty_card)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label = QLabel("尚未掃描\n請在左側新增或拖入資料夾後點擊「開始掃描」")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setObjectName("subtitleLabel")
        self._empty_label.setWordWrap(True)
        empty_layout.addWidget(self._empty_label)
        self._stack.addWidget(empty_card)

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["檔案名稱", "大小", "尺寸", "路徑"])
        self._tree.setAlternatingRowColors(True)
        self._tree.setIconSize(QSize(self.THUMB_SIZE, self.THUMB_SIZE))
        self._tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._tree.customContextMenuRequested.connect(self._show_context_menu)
        self._tree.itemClicked.connect(self._on_item_clicked)
        self._tree.itemChanged.connect(self._on_item_changed)

        header_view = self._tree.header()
        header_view.setStretchLastSection(True)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header_view.resizeSection(0, 240)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self._stack.addWidget(self._tree)

        self._stack.setCurrentIndex(0)
        layout.addWidget(self._stack, 1)

        self._expanded = True

    def set_results(self, groups: list[DuplicateGroup]) -> None:
        """設定並顯示掃描結果（縮圖改由背景非同步載入）。"""
        self._groups = groups
        self._thumb_cache.clear()
        self._rebuild_tree(empty_message="未發現重複圖片！")

    def _visible_groups(self) -> list[DuplicateGroup]:
        if self._filter_mode == "exact":
            return [g for g in self._groups if g.match_type == "exact"]
        if self._filter_mode == "similar":
            return [g for g in self._groups if g.match_type == "similar"]
        return list(self._groups)

    def _rebuild_tree(self, empty_message: str = "沒有符合篩選條件的群組") -> None:
        self._thread_pool.clear()
        self._generation += 1
        generation = self._generation
        self._path_items.clear()

        self._tree.blockSignals(True)
        self._tree.clear()

        visible_groups = self._visible_groups()
        if not visible_groups:
            self._empty_label.setText(empty_message if not self._groups else "沒有符合目前篩選條件的群組")
            self._stack.setCurrentIndex(0)
            self._count_label.setText("")
            self._tree.blockSignals(False)
            return

        self._stack.setCurrentIndex(1)
        total_saveable = 0
        scheduled: set[str] = set()

        for group in visible_groups:
            total_saveable += group.saveable_size
            match_label = "精確相同" if group.match_type == "exact" else "視覺相似"
            group_item = QTreeWidgetItem([
                f"群組 {group.group_id + 1} — {match_label} ({group.file_count} 張)",
                format_size(group.total_size),
                "",
                "",
            ])
            group_item.setFlags(group_item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            group_item.setData(0, Qt.ItemDataRole.UserRole + 2, group)
            font = group_item.font(0)
            font.setBold(True)
            group_item.setFont(0, font)

            best = group.get_best_image(self._strategy)
            best_path = str(best.filepath) if best else ""

            for img in group.images:
                filepath_str = str(img.filepath)
                is_best = bool(best and img.filepath == best.filepath)
                child = QTreeWidgetItem()
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Unchecked)
                child.setText(0, ("[建議保留] " if is_best else "") + img.filename)
                child.setText(1, format_size(img.file_size))
                w, h = img.dimensions
                child.setText(2, f"{w}×{h}")
                child.setText(3, filepath_str)
                child.setData(0, Qt.ItemDataRole.UserRole, filepath_str)
                child.setData(0, Qt.ItemDataRole.UserRole + 1, best_path)
                child.setToolTip(0, "依目前策略建議保留" if is_best else "可移除的重複檔案")

                self._path_items.setdefault(filepath_str, []).append(child)
                cached = self._thumb_cache.get(filepath_str)
                if cached is not None:
                    child.setIcon(0, cached)
                elif filepath_str not in scheduled:
                    scheduled.add(filepath_str)
                    worker = _ResultThumbWorker(filepath_str, self.THUMB_SIZE, generation, self._max_pixels)
                    worker.signals.ready.connect(self._on_thumb_ready)
                    self._thread_pool.start(worker)

                group_item.addChild(child)

            self._tree.addTopLevelItem(group_item)

        self._count_label.setText(
            f"{len(visible_groups)} 個群組 | 可節省 {format_size(total_saveable)}"
        )
        self._tree.expandAll()
        self._expanded = True
        self._expand_btn.setText("全部收合")
        self._tree.blockSignals(False)

    @pyqtSlot(bytes, int, int, str, int)
    def _on_thumb_ready(self, raw: bytes, width: int, height: int, filepath: str, generation: int) -> None:
        if generation != self._generation:
            return
        items = self._path_items.get(filepath)
        if not items or width <= 0 or height <= 0:
            return
        qimage = QImage(raw, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
        icon = QIcon(QPixmap.fromImage(qimage))
        self._thumb_cache[filepath] = icon
        for item in items:
            item.setIcon(0, icon)

    def get_checked_paths(self) -> list[Path]:
        """取得所有已勾選的檔案路徑。"""
        paths = []
        for i in range(self._tree.topLevelItemCount()):
            group_item = self._tree.topLevelItem(i)
            for j in range(group_item.childCount()):
                child = group_item.child(j)
                if child.checkState(0) == Qt.CheckState.Checked:
                    path_str = child.data(0, Qt.ItemDataRole.UserRole)
                    if path_str:
                        paths.append(Path(path_str))
        return paths

    def remove_paths(self, paths: list[Path]) -> list[DuplicateGroup]:
        """從結果中移除指定路徑的項目（用於刪除/移動後更新）。"""
        def normalized(path: Path) -> str:
            return os.path.normcase(os.path.normpath(str(path)))

        path_strs = {normalized(path) for path in paths}
        remaining_groups = []
        for group in self._groups:
            group.images = [
                img for img in group.images
                if normalized(img.filepath) not in path_strs
            ]
            if len(group.images) >= 2:
                remaining_groups.append(group)
        self.set_results(remaining_groups)
        self.selection_changed.emit([])
        return list(self._groups)

    def _on_filter_changed(self, index: int) -> None:
        modes = ("all", "exact", "similar")
        self._filter_mode = modes[index] if 0 <= index < len(modes) else "all"
        self._rebuild_tree()
        self.selection_changed.emit([])

    def _on_strategy_changed(self, index: int) -> None:
        key = self._strategy_combo.itemData(index)
        if key:
            self._strategy = key
            self._rebuild_tree()
            self.selection_changed.emit([])

    def _select_all_duplicates(self) -> None:
        """依目前保留策略自動勾選每組中非最佳的圖片。"""
        self._tree.blockSignals(True)
        for i in range(self._tree.topLevelItemCount()):
            group_item = self._tree.topLevelItem(i)
            group = group_item.data(0, Qt.ItemDataRole.UserRole + 2)
            best = group.get_best_image(self._strategy) if group else None
            for j in range(group_item.childCount()):
                child = group_item.child(j)
                path_str = child.data(0, Qt.ItemDataRole.UserRole)
                if best and path_str == str(best.filepath):
                    child.setCheckState(0, Qt.CheckState.Unchecked)
                else:
                    child.setCheckState(0, Qt.CheckState.Checked)
        self._tree.blockSignals(False)
        self.selection_changed.emit([str(p) for p in self.get_checked_paths()])

    def _deselect_all(self) -> None:
        self._tree.blockSignals(True)
        for i in range(self._tree.topLevelItemCount()):
            group_item = self._tree.topLevelItem(i)
            for j in range(group_item.childCount()):
                group_item.child(j).setCheckState(0, Qt.CheckState.Unchecked)
        self._tree.blockSignals(False)
        self.selection_changed.emit([])

    def _toggle_expand(self) -> None:
        if self._expanded:
            self._tree.collapseAll()
            self._expand_btn.setText("全部展開")
        else:
            self._tree.expandAll()
            self._expand_btn.setText("全部收合")
        self._expanded = not self._expanded

    def _on_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        path_str = item.data(0, Qt.ItemDataRole.UserRole)
        if path_str:
            self.image_selected.emit(path_str)
            best_path = item.data(0, Qt.ItemDataRole.UserRole + 1)
            if best_path:
                self.compare_requested.emit(best_path, path_str)

    def _on_item_changed(self, _item: QTreeWidgetItem, column: int) -> None:
        if column == 0:
            self.selection_changed.emit([str(p) for p in self.get_checked_paths()])

    def _show_context_menu(self, pos) -> None:
        item = self._tree.itemAt(pos)
        if not item:
            return
        path_str = item.data(0, Qt.ItemDataRole.UserRole)
        if not path_str:
            return
        best_path = item.data(0, Qt.ItemDataRole.UserRole + 1) or path_str
        menu = QMenu(self)
        compare_action = QAction("與群組保留圖並排比對", self)
        compare_action.triggered.connect(lambda: self.compare_requested.emit(best_path, path_str))
        open_viewer = QAction("在主視窗開啟編輯", self)
        open_viewer.triggered.connect(lambda: self.open_in_viewer_requested.emit(path_str))
        open_explorer = QAction("在檔案總管中顯示", self)
        open_explorer.triggered.connect(lambda: self.open_in_explorer_requested.emit(path_str))
        menu.addActions([compare_action, open_viewer, open_explorer])
        menu.exec(self._tree.viewport().mapToGlobal(pos))

    def shutdown(self, timeout_ms: int = 1500) -> bool:
        """清空排隊縮圖任務並等待背景執行緒完成。"""
        self._generation += 1
        self._thread_pool.clear()
        return self._thread_pool.waitForDone(timeout_ms)

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)
