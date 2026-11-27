"""主視窗 — 整合所有面板、共用主題系統與背景檔案操作。"""

from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QMainWindow,
    QMessageBox, QPushButton, QSplitter, QStatusBar, QVBoxLayout, QWidget,
)

from image_viewer._version import __version__
from image_viewer.duplicate_checker.core.comparator import DuplicateGroup
from image_viewer.duplicate_checker.core.file_ops import FileOperator
from image_viewer.duplicate_checker.core.reporter import ReportExporter
from image_viewer.duplicate_checker.core.utils import format_size
from image_viewer.duplicate_checker.ui.preview_panel import PreviewPanel
from image_viewer.duplicate_checker.ui.progress_dialog import ProgressDialog
from image_viewer.duplicate_checker.ui.results_panel import ResultsPanel
from image_viewer.duplicate_checker.ui.scan_panel import ScanPanel
from image_viewer.duplicate_checker.workers.file_op_worker import FileOpWorker
from image_viewer.duplicate_checker.workers.scan_worker import ScanWorker
from image_viewer.ui.icons import create_app_icon, create_icon
from image_viewer.ui.theme_manager import ThemeManager


class MainWindow(QMainWindow):
    """重複圖片檢查工具主視窗。"""

    def __init__(
        self,
        theme_manager: Optional[ThemeManager] = None,
        on_open_in_viewer: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__()
        self._worker: ScanWorker | None = None
        self._file_op_worker: FileOpWorker | None = None
        self._progress_dialog: ProgressDialog | None = None
        self._groups: list[DuplicateGroup] = []
        self._close_when_worker_finishes = False
        self._file_operator = FileOperator()
        self._on_open_in_viewer = on_open_in_viewer

        if theme_manager is not None:
            self._theme_manager = theme_manager
            self._owns_theme_manager = False
        else:
            app = QApplication.instance()
            self._theme_manager = ThemeManager(app)
            self._theme_manager.apply_theme("dark")
            self._owns_theme_manager = True

        self._setup_ui()
        self._setup_menu()
        self._theme_manager.register_window(self)

    def _setup_ui(self) -> None:
        self.setWindowTitle("重複圖片檢查工具")
        self.setWindowIcon(create_app_icon())
        self.setMinimumSize(1100, 700)
        self.resize(1380, 840)

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self._scan_panel = ScanPanel()
        self._scan_panel.scan_requested.connect(self._start_scan)
        self._scan_panel.setMinimumWidth(270)
        self._scan_panel.setMaximumWidth(360)
        splitter.addWidget(self._scan_panel)

        self._results_panel = ResultsPanel()
        self._results_panel.image_selected.connect(self._on_image_selected)
        self._results_panel.selection_changed.connect(self._on_selection_changed)
        self._results_panel.compare_requested.connect(self._on_compare_requested)
        self._results_panel.open_in_explorer_requested.connect(self._open_in_explorer)
        self._results_panel.open_in_viewer_requested.connect(self._open_in_main_viewer)
        splitter.addWidget(self._results_panel)

        self._preview_panel = PreviewPanel()
        self._preview_panel.setMinimumWidth(300)
        self._preview_panel.open_in_explorer_requested.connect(self._open_in_explorer)
        self._preview_panel.open_in_viewer_requested.connect(self._open_in_main_viewer)
        splitter.addWidget(self._preview_panel)

        splitter.setSizes([290, 540, 420])
        main_layout.addWidget(splitter, 1)

        footer = QWidget()
        footer.setObjectName("footerBar")
        action_bar = QHBoxLayout(footer)
        action_bar.setContentsMargins(12, 8, 12, 8)
        action_bar.setSpacing(10)

        self._delete_btn = QPushButton(create_icon("trash"), "刪除選取 (移至回收桶)")
        self._delete_btn.setObjectName("dangerBtn")
        self._delete_btn.setEnabled(False)
        self._delete_btn.clicked.connect(self._delete_selected)
        action_bar.addWidget(self._delete_btn)

        self._move_btn = QPushButton(create_icon("folder-move"), "移動選取至資料夾")
        self._move_btn.setObjectName("secondaryBtn")
        self._move_btn.setEnabled(False)
        self._move_btn.clicked.connect(self._move_selected)
        action_bar.addWidget(self._move_btn)

        action_bar.addStretch()

        self._selected_label = QLabel("")
        self._selected_label.setObjectName("statsLabel")
        action_bar.addWidget(self._selected_label)

        main_layout.addWidget(footer)

        self._statusbar = QStatusBar()
        self.setStatusBar(self._statusbar)
        self._statusbar.showMessage("就緒。請選擇或拖入資料夾並開始掃描。")

    def _setup_menu(self) -> None:
        menubar = self.menuBar()

        file_menu = menubar.addMenu("&檔案")
        export_csv = file_menu.addAction("匯出 CSV 報告")
        export_csv.triggered.connect(lambda: self._export_report("csv"))
        export_html = file_menu.addAction("匯出 HTML 報告")
        export_html.triggered.connect(lambda: self._export_report("html"))
        file_menu.addSeparator()
        quit_action = file_menu.addAction("結束")
        quit_action.triggered.connect(self.close)

        view_menu = menubar.addMenu("&檢視")
        toggle_theme = view_menu.addAction("切換主題")
        toggle_theme.setShortcut("Ctrl+T")
        toggle_theme.triggered.connect(self._theme_manager.toggle_theme)

        help_menu = menubar.addMenu("&說明")
        about = help_menu.addAction("關於")
        about.triggered.connect(self._show_about)

    # === 掃描流程 ===

    def _start_scan(self, params: dict) -> None:
        self._scan_panel.set_scanning(True)
        self._preview_panel.clear()
        self._groups = []

        self._progress_dialog = ProgressDialog(self)
        self._worker = ScanWorker(
            directories=params["directories"],
            recursive=params["recursive"],
            mode=params["mode"],
            algorithm=params["algorithm"],
            threshold=params["threshold"],
        )
        self._worker.progress_updated.connect(self._on_progress)
        self._worker.scan_completed.connect(self._on_scan_completed)
        self._worker.scan_error.connect(self._on_scan_error)
        self._worker.finished.connect(self._on_worker_finished)
        self._progress_dialog._cancel_btn.clicked.connect(self._cancel_scan)

        self._worker.start()
        self._progress_dialog.exec()

    def _cancel_scan(self) -> None:
        if self._worker:
            self._worker.cancel()
        self._statusbar.showMessage("正在取消掃描，請稍候...")

    def _on_worker_finished(self) -> None:
        was_cancelled = bool(self._worker and self._worker.isInterruptionRequested())
        self._scan_panel.set_scanning(False)
        if was_cancelled:
            self._statusbar.showMessage("掃描已取消。")
            if self._progress_dialog:
                self._progress_dialog.accept()
        self._worker = None
        if self._close_when_worker_finishes:
            self._close_when_worker_finishes = False
            self.close()

    def _on_progress(self, current: int, total: int, message: str) -> None:
        if self._progress_dialog:
            self._progress_dialog.update_progress(current, total, message)

    def _on_scan_completed(self, groups: list, errors: list) -> None:
        self._groups = groups
        self._scan_panel.set_scanning(False)
        if self._progress_dialog:
            self._progress_dialog.accept()

        self._results_panel.set_results(groups)

        total_files = sum(g.file_count for g in groups)
        total_saveable = sum(g.saveable_size for g in groups)
        saveable_str = format_size(total_saveable)

        stats_msg = f"找到 {len(groups)} 個重複群組，共 {total_files} 張圖片"
        if total_saveable > 0:
            stats_msg += f"，可節省 {saveable_str}"
        if errors:
            stats_msg += f" | {len(errors)} 個檔案處理失敗"

        self._statusbar.showMessage(stats_msg)
        self._scan_panel.update_stats(stats_msg)

    def _on_scan_error(self, error_msg: str) -> None:
        self._scan_panel.set_scanning(False)
        if self._progress_dialog:
            self._progress_dialog.accept()
        QMessageBox.critical(self, "掃描錯誤", f"掃描過程中發生錯誤:\n\n{error_msg}")
        self._statusbar.showMessage("掃描失敗。")

    # === 圖片檢視與聯動 ===

    def _on_image_selected(self, filepath: str) -> None:
        self._preview_panel.show_image(filepath)

    def _on_compare_requested(self, best_path: str, selected_path: str) -> None:
        self._preview_panel.show_comparison(best_path, selected_path)

    def _open_in_explorer(self, filepath: str) -> None:
        try:
            self._file_operator.open_in_explorer(Path(filepath))
        except Exception as error:
            QMessageBox.warning(self, "無法開啟位置", str(error))

    def _open_in_main_viewer(self, filepath: str) -> None:
        if self._on_open_in_viewer is not None:
            self._on_open_in_viewer(filepath)
        else:
            self._open_in_explorer(filepath)

    def _on_selection_changed(self, paths: list) -> None:
        count = len(paths)
        busy = self._file_op_worker is not None and self._file_op_worker.isRunning()
        self._delete_btn.setEnabled(count > 0 and not busy)
        self._move_btn.setEnabled(count > 0 and not busy)
        if count > 0:
            total_bytes = 0
            for raw in paths:
                try:
                    total_bytes += Path(raw).stat().st_size
                except OSError:
                    pass
            self._selected_label.setText(f"已選取 {count} 個檔案 · 可釋放 {format_size(total_bytes)}")
        else:
            self._selected_label.setText("")

    def _delete_selected(self) -> None:
        paths = self._results_panel.get_checked_paths()
        if not paths or (self._file_op_worker and self._file_op_worker.isRunning()):
            return
        reply = QMessageBox.question(
            self,
            "確認刪除",
            f"確定要將 {len(paths)} 個檔案移至資源回收桶嗎？\n\n此操作可從回收桶中還原。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._run_file_operation("delete", paths)

    def _move_selected(self) -> None:
        paths = self._results_panel.get_checked_paths()
        if not paths or (self._file_op_worker and self._file_op_worker.isRunning()):
            return
        dest_dir = QFileDialog.getExistingDirectory(self, "選擇目標資料夾")
        if not dest_dir:
            return
        self._run_file_operation("move", paths, Path(dest_dir))

    def _run_file_operation(
        self,
        operation: str,
        paths: list[Path],
        destination_dir: Optional[Path] = None,
    ) -> None:
        self._delete_btn.setEnabled(False)
        self._move_btn.setEnabled(False)
        self._file_op_worker = FileOpWorker(
            self._file_operator, operation, paths, destination_dir, self
        )
        self._file_op_worker.progress_updated.connect(
            lambda cur, total, msg: self._statusbar.showMessage(msg)
        )
        self._file_op_worker.completed.connect(
            lambda res, op=operation, dest=destination_dir: self._on_file_op_completed(res, op, dest)
        )
        self._file_op_worker.finished.connect(self._on_file_op_finished)
        self._file_op_worker.start()

    def _on_file_op_completed(self, results: dict, operation: str, dest_dir: Optional[Path]) -> None:
        self._groups = self._results_panel.remove_paths(results["success_paths"])
        self._preview_panel.clear()
        verb = "刪除" if operation == "delete" else "移動"
        msg = f"成功{verb} {results['success_count']} 個檔案"
        if dest_dir and operation == "move":
            msg += f"至 {dest_dir}"
        if results["fail_count"] > 0:
            msg += f"，{results['fail_count']} 個失敗"
        self._statusbar.showMessage(msg)
        QMessageBox.information(self, "操作完成", msg)

    def _on_file_op_finished(self) -> None:
        self._file_op_worker = None
        if self._close_when_worker_finishes:
            self._close_when_worker_finishes = False
            self.close()

    # === 匯出報告 ===

    def _export_report(self, format_type: str) -> None:
        if not self._groups:
            QMessageBox.information(self, "無資料", "請先執行掃描再匯出報告。")
            return

        if format_type == "csv":
            filepath, _ = QFileDialog.getSaveFileName(
                self, "匯出 CSV 報告", "duplicate_report.csv", "CSV 檔案 (*.csv)"
            )
        else:
            filepath, _ = QFileDialog.getSaveFileName(
                self, "匯出 HTML 報告", "duplicate_report.html", "HTML 檔案 (*.html)"
            )

        if not filepath:
            return

        try:
            if format_type == "csv":
                ReportExporter.export_csv(self._groups, Path(filepath))
            else:
                ReportExporter.export_html(self._groups, Path(filepath))
            self._statusbar.showMessage(f"報告已匯出至: {filepath}")
            QMessageBox.information(self, "匯出成功", f"報告已儲存至:\n{filepath}")
        except Exception as e:
            QMessageBox.critical(self, "匯出失敗", f"匯出報告時發生錯誤:\n{e}")

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            "關於",
            "<h2>重複圖片檢查工具</h2>"
            f"<p>版本 {__version__}</p>"
            "<p>使用感知雜湊與 MD5 偵測重複與相似圖片，支援 SQLite 增量快取與 Rust 多執行緒加速。</p>"
            "<hr><p>技術: PyQt6 + imagehash + Pillow + Rust</p>",
        )

    def closeEvent(self, event) -> None:
        """確保掃描／檔案操作執行緒與縮圖執行緒池結束前不銷毀視窗。"""
        if self._worker and self._worker.isRunning():
            self._close_when_worker_finishes = True
            self._worker.cancel()
            self._statusbar.showMessage("正在停止掃描，完成後將關閉視窗...")
            event.ignore()
            return
        if self._file_op_worker and self._file_op_worker.isRunning():
            self._close_when_worker_finishes = True
            self._file_op_worker.requestInterruption()
            self._statusbar.showMessage("正在完成檔案操作，完成後將關閉視窗...")
            event.ignore()
            return
        self._results_panel.shutdown()
        super().closeEvent(event)
