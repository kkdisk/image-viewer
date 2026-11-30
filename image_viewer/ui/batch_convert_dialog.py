"""批次轉檔、壓縮、縮放與清除 EXIF 工具對話框。"""

from typing import Optional

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from image_viewer.config import Config
from image_viewer.core.batch_converter import (
    BatchConvertOptions,
    BatchConvertResult,
    BatchConvertWorker,
    collect_image_files,
)
from image_viewer.ui.icons import create_icon


class BatchConvertDialog(QDialog):
    """支援拖放檔案／資料夾的批次轉檔與隱私清除對話框。"""

    def __init__(
        self,
        config: Config,
        theme_manager=None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._theme_manager = theme_manager
        self._worker: Optional[BatchConvertWorker] = None
        self.setWindowTitle("批次轉檔與最佳化")
        self.resize(640, 560)
        self.setAcceptDrops(True)
        if self._theme_manager is not None:
            self._theme_manager.register_window(self)

        self._build_ui()
        self._update_controls()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        root.addWidget(self._build_files_group(), 1)
        root.addWidget(self._build_options_group())

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        root.addWidget(self.progress_bar)

        self.status_label = QLabel("請新增或拖放圖片與資料夾至此。")
        self.status_label.setObjectName("subtitleLabel")
        root.addWidget(self.status_label)

        root.addLayout(self._build_footer())

    def _build_files_group(self) -> QGroupBox:
        group = QGroupBox("待處理檔案（支援拖放圖片或資料夾）")
        layout = QVBoxLayout(group)

        self.file_list = QListWidget()
        layout.addWidget(self.file_list, 1)

        btn_row = QHBoxLayout()
        add_files_btn = QPushButton(create_icon("document-open"), "新增檔案...")
        add_files_btn.clicked.connect(self._browse_files)
        add_dir_btn = QPushButton(create_icon("folder-add"), "新增資料夾...")
        add_dir_btn.clicked.connect(self._browse_folder)
        clear_btn = QPushButton(create_icon("folder-remove"), "清空清單")
        clear_btn.clicked.connect(self._clear_files)
        self.count_label = QLabel("共 0 個檔案")
        self.count_label.setObjectName("statsLabel")

        for btn in (add_files_btn, add_dir_btn, clear_btn):
            btn_row.addWidget(btn)
        btn_row.addStretch()
        btn_row.addWidget(self.count_label)
        layout.addLayout(btn_row)
        return group

    def _build_options_group(self) -> QGroupBox:
        group = QGroupBox("輸出設定")
        form = QFormLayout(group)

        self.format_combo = QComboBox()
        self.format_combo.addItems(["WEBP", "JPEG", "PNG"])
        self.format_combo.currentTextChanged.connect(self._on_format_changed)
        form.addRow("目標格式:", self.format_combo)

        self.quality_spin = QSpinBox()
        self.quality_spin.setRange(1, 100)
        self.quality_spin.setValue(85)
        self.quality_spin.setSuffix("%")
        form.addRow("壓縮品質:", self.quality_spin)

        self.max_edge_spin = QSpinBox()
        self.max_edge_spin.setRange(0, 16384)
        self.max_edge_spin.setValue(0)
        self.max_edge_spin.setSpecialValueText("保持原始尺寸")
        self.max_edge_spin.setSuffix(" px")
        form.addRow("最大邊長:", self.max_edge_spin)

        out_row = QHBoxLayout()
        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.setPlaceholderText("留空則儲存於各原圖所在資料夾")
        browse_out_btn = QPushButton("選擇...")
        browse_out_btn.clicked.connect(self._browse_output_dir)
        out_row.addWidget(self.output_dir_edit, 1)
        out_row.addWidget(browse_out_btn)
        form.addRow("輸出目錄:", out_row)

        self.strip_exif_check = QCheckBox("移除 EXIF / GPS 等中繼資料（建議用於分享）")
        self.strip_exif_check.setChecked(True)
        form.addRow("", self.strip_exif_check)

        self.overwrite_check = QCheckBox("允許覆蓋同名輸出檔案（取消勾選會自動加上編號）")
        self.overwrite_check.setChecked(False)
        form.addRow("", self.overwrite_check)
        return group

    def _build_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.addStretch()
        self.cancel_btn = QPushButton("取消執行")
        self.cancel_btn.clicked.connect(self._cancel_convert)
        self.start_btn = QPushButton(create_icon("batch-convert"), "開始轉換")
        self.start_btn.setObjectName("primaryBtn")
        self.start_btn.clicked.connect(self._start_convert)
        close_btn = QPushButton("關閉")
        close_btn.clicked.connect(self.close)
        footer.addWidget(self.cancel_btn)
        footer.addWidget(self.start_btn)
        footer.addWidget(close_btn)
        return footer

    def add_paths(self, paths: list[str]) -> int:
        """收集並加入圖片路徑（略過已存在的重複項目），回傳新增數量。"""
        existing = {self.file_list.item(i).text() for i in range(self.file_list.count())}
        found = collect_image_files(paths, self.config.SUPPORTED_IMAGE_EXTENSIONS)
        added = 0
        for path in found:
            if path not in existing:
                self.file_list.addItem(path)
                existing.add(path)
                added += 1
        self._update_controls()
        return added

    def _browse_files(self) -> None:
        exts = " ".join(f"*{e}" for e in self.config.SUPPORTED_IMAGE_EXTENSIONS)
        paths, _ = QFileDialog.getOpenFileNames(self, "選擇圖片檔案", "", f"圖片 ({exts})")
        if paths:
            self.add_paths(paths)

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "選擇資料夾")
        if folder:
            self.add_paths([folder])

    def _browse_output_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "選擇輸出資料夾")
        if folder:
            self.output_dir_edit.setText(folder)

    def _clear_files(self) -> None:
        self.file_list.clear()
        self._update_controls()

    def _on_format_changed(self, fmt: str) -> None:
        self.quality_spin.setEnabled(fmt in ("WEBP", "JPEG"))

    def _update_controls(self) -> None:
        count = self.file_list.count()
        running = self._worker is not None and self._worker.isRunning()
        self.count_label.setText(f"共 {count} 個檔案")
        self.start_btn.setEnabled(count > 0 and not running)
        self.cancel_btn.setEnabled(running)

    def _start_convert(self) -> None:
        files = [self.file_list.item(i).text() for i in range(self.file_list.count())]
        if not files:
            return
        options = BatchConvertOptions(
            output_format=self.format_combo.currentText(),
            quality=self.quality_spin.value(),
            max_edge=self.max_edge_spin.value(),
            strip_exif=self.strip_exif_check.isChecked(),
            overwrite=self.overwrite_check.isChecked(),
            output_dir=self.output_dir_edit.text().strip() or None,
        )
        self.progress_bar.setRange(0, len(files))
        self.progress_bar.setValue(0)
        self._worker = BatchConvertWorker(files, options, self.config, self)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_summary.connect(self._on_finished)
        self._worker.start()
        self._update_controls()

    def _cancel_convert(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.request_cancel()
            self.status_label.setText("正在取消批次轉檔...")

    def _on_progress(self, current: int, total: int, filename: str) -> None:
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(current)
        self.status_label.setText(f"處理中 ({current}/{total}): {filename}")

    def _on_finished(self, result: BatchConvertResult) -> None:
        self._update_controls()
        saved_mb = (result.bytes_before - result.bytes_after) / (1024 * 1024)
        status = "已取消" if result.cancelled else "完成"
        summary = (
            f"批次轉檔{status}：成功 {result.succeeded}、失敗 {result.failed}，"
            f"體積變化 {saved_mb:+.2f} MB"
        )
        self.status_label.setText(summary)
        if result.errors:
            preview = "\n".join(f"{p}: {err}" for p, err in result.errors[:5])
            QMessageBox.warning(self, "部分檔案轉換失敗", f"{summary}\n\n{preview}")

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile()]
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()

    def closeEvent(self, event) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(3000)
        super().closeEvent(event)
