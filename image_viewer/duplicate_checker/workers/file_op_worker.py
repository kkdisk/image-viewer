"""背景執行重複檔案刪除與移動的執行緒工作者。"""

from pathlib import Path
from typing import Literal, Optional

from PyQt6.QtCore import QThread, pyqtSignal

from image_viewer.duplicate_checker.core.file_ops import FileOperator


class FileOpWorker(QThread):
    """在背景執行批次刪除或移動，避免大量檔案操作凍結 UI。"""

    progress_updated = pyqtSignal(int, int, str)
    completed = pyqtSignal(dict)

    def __init__(
        self,
        operator: FileOperator,
        operation: Literal["delete", "move"],
        paths: list[Path],
        destination_dir: Optional[Path] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._operator = operator
        self._operation = operation
        self._paths = list(paths)
        self._destination_dir = destination_dir

    def run(self) -> None:
        results = {
            "success_count": 0,
            "fail_count": 0,
            "success_paths": [],
            "errors": [],
        }
        total = len(self._paths)
        action_label = "刪除" if self._operation == "delete" else "移動"
        for idx, filepath in enumerate(self._paths, 1):
            if self.isInterruptionRequested():
                break
            try:
                if self._operation == "delete":
                    self._operator.delete_to_trash(filepath)
                else:
                    if self._destination_dir is None:
                        raise ValueError("未指定目標資料夾")
                    self._operator.move_file(filepath, self._destination_dir)
                results["success_count"] += 1
                results["success_paths"].append(Path(filepath))
            except Exception as error:
                results["fail_count"] += 1
                results["errors"].append({"file": str(filepath), "error": str(error)})
            self.progress_updated.emit(idx, total, f"正在{action_label}: {idx}/{total}")
        self.completed.emit(results)
