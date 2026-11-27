"""掃描設定面板 — 選擇或拖放資料夾、設定參數、顯示引擎狀態。"""

from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from image_viewer.config import Config
from image_viewer.duplicate_checker.core import comparator as comparator_mod
from image_viewer.ui.icons import create_icon


class ScanPanel(QWidget):
    """掃描設定面板，支援拖放資料夾與參數防呆聯動。"""

    scan_requested = pyqtSignal(dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._is_scanning = False
        self._setup_ui()
        self._update_controls_state()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        title = QLabel("掃描設定")
        title.setObjectName("titleLabel")
        layout.addWidget(title)

        # === 資料夾選擇 ===
        folder_group = QGroupBox("掃描資料夾")
        folder_layout = QVBoxLayout(folder_group)
        folder_layout.setSpacing(8)

        self._folder_list = QListWidget()
        self._folder_list.setMaximumHeight(170)
        self._folder_list.setToolTip("支援直接拖入資料夾至此處")
        self._folder_list.itemSelectionChanged.connect(self._update_controls_state)
        folder_layout.addWidget(self._folder_list)

        self._empty_hint_label = QLabel("拖曳資料夾至此，或點擊下方按鈕新增")
        self._empty_hint_label.setObjectName("subtitleLabel")
        self._empty_hint_label.setWordWrap(True)
        folder_layout.addWidget(self._empty_hint_label)

        btn_layout = QHBoxLayout()
        self._add_folder_btn = QPushButton(create_icon("folder-add"), "新增資料夾")
        self._add_folder_btn.setObjectName("secondaryBtn")
        self._add_folder_btn.clicked.connect(self._add_folder)
        self._remove_folder_btn = QPushButton(create_icon("folder-remove"), "移除選取")
        self._remove_folder_btn.setObjectName("secondaryBtn")
        self._remove_folder_btn.clicked.connect(self._remove_folder)
        btn_layout.addWidget(self._add_folder_btn)
        btn_layout.addWidget(self._remove_folder_btn)
        folder_layout.addLayout(btn_layout)
        layout.addWidget(folder_group)

        # === 掃描參數 ===
        param_group = QGroupBox("掃描參數")
        param_layout = QVBoxLayout(param_group)
        param_layout.setSpacing(8)

        self._recursive_cb = QCheckBox("遞迴掃描子資料夾")
        self._recursive_cb.setChecked(True)
        param_layout.addWidget(self._recursive_cb)

        mode_layout = QHBoxLayout()
        mode_layout.addWidget(QLabel("比對模式:"))
        self._mode_combo = QComboBox()
        self._mode_combo.addItems(["精確 + 相似", "僅精確比對", "僅相似比對"])
        self._mode_combo.setToolTip("精確比對：MD5 雜湊完全相同\n相似比對：感知雜湊視覺相近")
        self._mode_combo.currentTextChanged.connect(self._update_controls_state)
        mode_layout.addWidget(self._mode_combo, 1)
        param_layout.addLayout(mode_layout)

        algo_layout = QHBoxLayout()
        algo_layout.addWidget(QLabel("雜湊演算法:"))
        self._algo_combo = QComboBox()
        self._algo_combo.addItems(["phash", "dhash", "average_hash", "whash"])
        self._algo_combo.setToolTip(
            "phash：感知雜湊（推薦）\ndhash：差異雜湊（快速）\n"
            "average_hash：平均雜湊\nwhash：小波雜湊"
        )
        algo_layout.addWidget(self._algo_combo, 1)
        param_layout.addLayout(algo_layout)

        thresh_layout = QHBoxLayout()
        thresh_layout.addWidget(QLabel("相似門檻:"))
        self._threshold_spin = QSpinBox()
        self._threshold_spin.setRange(0, 30)
        self._threshold_spin.setValue(5)
        self._threshold_spin.setToolTip("Hamming distance 門檻值\n0 = 完全相同, 5 = 建議值, 10+ = 寬鬆")
        thresh_layout.addWidget(self._threshold_spin, 1)
        param_layout.addLayout(thresh_layout)

        layout.addWidget(param_group)

        # === 掃描按鈕 ===
        self._scan_btn = QPushButton(create_icon("system-search"), "開始掃描")
        self._scan_btn.setObjectName("primaryBtn")
        self._scan_btn.setMinimumHeight(40)
        self._scan_btn.clicked.connect(self._on_scan_clicked)
        layout.addWidget(self._scan_btn)

        # === 引擎狀態卡 ===
        status_card = QFrame()
        status_card.setObjectName("statusCard")
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(10, 10, 10, 10)
        status_layout.setSpacing(6)

        engine_mode = "Rust 多執行緒平行加速" if comparator_mod._USE_RUST else "Python 標準模式"
        max_mp = Config.DEFAULT_CONFIG["MAX_IMAGE_PIXELS"] // 1_000_000
        engine_label = QLabel(f"引擎：{engine_mode}")
        engine_label.setObjectName("statsLabel")
        limit_label = QLabel(f"增量快取：已啟用 · 安全上限：{max_mp} MP")
        limit_label.setObjectName("subtitleLabel")
        self._stats_label = QLabel("尚未執行掃描")
        self._stats_label.setObjectName("subtitleLabel")
        self._stats_label.setWordWrap(True)

        status_layout.addWidget(engine_label)
        status_layout.addWidget(limit_label)
        status_layout.addWidget(self._stats_label)
        layout.addWidget(status_card)

        layout.addStretch()

    def add_folders(self, folders: list[str]) -> int:
        """加入不重複的有效資料夾路徑，回傳新增數量。"""
        existing = {self._folder_list.item(i).text() for i in range(self._folder_list.count())}
        added = 0
        for raw in folders:
            path = Path(raw)
            if path.is_dir():
                normalized = str(path)
                if normalized not in existing:
                    self._folder_list.addItem(QListWidgetItem(normalized))
                    existing.add(normalized)
                    added += 1
        self._update_controls_state()
        return added

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            if any(Path(u.toLocalFile()).is_dir() for u in event.mimeData().urls()):
                event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        dirs = [u.toLocalFile() for u in event.mimeData().urls() if Path(u.toLocalFile()).is_dir()]
        if dirs:
            self.add_folders(dirs)
            event.acceptProposedAction()

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "選擇掃描資料夾")
        if folder:
            self.add_folders([folder])

    def _remove_folder(self) -> None:
        current = self._folder_list.currentRow()
        if current >= 0:
            self._folder_list.takeItem(current)
            self._update_controls_state()

    def _update_controls_state(self) -> None:
        has_folders = self._folder_list.count() > 0
        has_selection = self._folder_list.currentRow() >= 0
        is_exact_only = self._mode_combo.currentText() == "僅精確比對"

        self._empty_hint_label.setVisible(not has_folders)
        self._scan_btn.setEnabled((not self._is_scanning) and has_folders)
        self._add_folder_btn.setEnabled(not self._is_scanning)
        self._remove_folder_btn.setEnabled((not self._is_scanning) and has_selection)
        self._mode_combo.setEnabled(not self._is_scanning)
        self._recursive_cb.setEnabled(not self._is_scanning)
        self._algo_combo.setEnabled((not self._is_scanning) and (not is_exact_only))
        self._threshold_spin.setEnabled((not self._is_scanning) and (not is_exact_only))

    def _on_scan_clicked(self) -> None:
        directories = [self._folder_list.item(i).text() for i in range(self._folder_list.count())]
        if not directories:
            return

        mode_map = {"精確 + 相似": "both", "僅精確比對": "exact", "僅相似比對": "similar"}
        mode_text = self._mode_combo.currentText()
        params = {
            "directories": directories,
            "recursive": self._recursive_cb.isChecked(),
            "mode": mode_map.get(mode_text, "both"),
            "algorithm": self._algo_combo.currentText(),
            "threshold": self._threshold_spin.value(),
        }
        self.scan_requested.emit(params)

    def set_scanning(self, is_scanning: bool) -> None:
        """設定掃描狀態（禁用/啟用控制項）。"""
        self._is_scanning = is_scanning
        self._scan_btn.setText("掃描中..." if is_scanning else "開始掃描")
        self._update_controls_state()

    def update_stats(self, text: str) -> None:
        self._stats_label.setText(text)
