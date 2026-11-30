"""批次圖片轉檔、壓縮、縮放與清除 EXIF 核心邏輯與背景執行緒。"""

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from PIL import Image, ImageOps
from PyQt6.QtCore import QThread, pyqtSignal

from image_viewer.config import Config, LANCZOS_RESAMPLE
from image_viewer.core.image_ops import normalize_and_validate_image_path, validate_image_dimensions
from image_viewer.core.image_save import atomic_save

FORMAT_EXTENSIONS = {
    "WEBP": ".webp",
    "JPEG": ".jpg",
    "PNG": ".png",
}


@dataclass
class BatchConvertOptions:
    """批次轉檔設定選項。"""

    output_format: str = "WEBP"
    quality: int = 85
    max_edge: int = 0
    strip_exif: bool = True
    overwrite: bool = False
    output_dir: Optional[str] = None


@dataclass
class BatchConvertResult:
    """批次轉檔執行結果摘要。"""

    total: int = 0
    succeeded: int = 0
    failed: int = 0
    cancelled: bool = False
    bytes_before: int = 0
    bytes_after: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)


def resolve_output_path(src_path: str, options: BatchConvertOptions) -> Path:
    """依目標格式與覆蓋設定決定不衝突的輸出檔案路徑。"""
    src = Path(src_path)
    fmt = options.output_format.upper()
    ext = FORMAT_EXTENSIONS.get(fmt)
    if ext is None:
        raise ValueError(f"不支援的輸出格式: {options.output_format}")

    target_dir = Path(options.output_dir) if options.output_dir else src.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    candidate = target_dir / f"{src.stem}{ext}"
    if options.overwrite or not candidate.exists():
        return candidate

    index = 1
    while True:
        numbered = target_dir / f"{src.stem}_{index}{ext}"
        if not numbered.exists():
            return numbered
        index += 1


def collect_image_files(paths: Iterable[str], extensions: tuple[str, ...]) -> list[str]:
    """收集路徑清單中的所有受支援圖片檔案（支援資料夾遞迴與去重）。"""
    ext_set = {e.lower() for e in extensions}
    seen: set[str] = set()
    collected: list[str] = []

    def _add_file(file_path: str) -> None:
        norm = os.path.normcase(os.path.normpath(file_path))
        if norm not in seen and Path(file_path).suffix.lower() in ext_set:
            seen.add(norm)
            collected.append(os.path.normpath(file_path))

    for raw_path in paths:
        if not raw_path:
            continue
        if os.path.isfile(raw_path):
            _add_file(raw_path)
        elif os.path.isdir(raw_path):
            for root, _, files in os.walk(raw_path):
                for name in sorted(files):
                    _add_file(os.path.join(root, name))
    return collected


def convert_single_image(
    src_path: str,
    options: BatchConvertOptions,
    config: Optional[Config] = None,
) -> tuple[str, int, int]:
    """轉換單張圖片並以原子方式寫出，回傳 (輸出路徑, 原大小, 新大小)。"""
    cfg = config or Config()
    validated = normalize_and_validate_image_path(src_path, cfg.MAX_IMAGE_FILE_SIZE)
    before_bytes = os.path.getsize(validated)
    dest_path = resolve_output_path(validated, options)

    with Image.open(validated) as img:
        validate_image_dimensions(img, cfg.MAX_IMAGE_PIXELS)
        img.load()
        with ImageOps.exif_transpose(img) as oriented:
            working = oriented.copy()
            try:
                if options.max_edge > 0 and max(working.size) > options.max_edge:
                    working.thumbnail((options.max_edge, options.max_edge), LANCZOS_RESAMPLE)
                atomic_save(
                    working,
                    str(dest_path),
                    quality=options.quality,
                    strip_exif=options.strip_exif,
                )
            finally:
                working.close()

    after_bytes = os.path.getsize(dest_path)
    return str(dest_path), before_bytes, after_bytes


class BatchConvertWorker(QThread):
    """在背景執行緒依序轉換多張圖片，支援中途取消。"""

    progress = pyqtSignal(int, int, str)
    finished_summary = pyqtSignal(object)

    def __init__(
        self,
        files: list[str],
        options: BatchConvertOptions,
        config: Optional[Config] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._files = list(files)
        self._options = options
        self._config = config or Config()
        self._cancelled = False

    def request_cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        result = BatchConvertResult(total=len(self._files))
        for idx, path in enumerate(self._files, start=1):
            if self._cancelled:
                result.cancelled = True
                break
            self.progress.emit(idx - 1, result.total, os.path.basename(path))
            try:
                _out, before, after = convert_single_image(path, self._options, self._config)
                result.succeeded += 1
                result.bytes_before += before
                result.bytes_after += after
            except Exception as exc:
                logging.warning(f"批次轉檔失敗 ({path}): {exc}")
                result.failed += 1
                result.errors.append((path, str(exc)))
            self.progress.emit(idx, result.total, os.path.basename(path))

        self.finished_summary.emit(result)
