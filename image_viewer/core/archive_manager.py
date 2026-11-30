import logging
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Optional, Tuple
import py7zr


class ArchiveManager:
    """管理壓縮檔（7z / ZIP / CBZ）的解壓縮與暫存資料夾生命週期。"""

    def __init__(
        self,
        max_files: int = 10000,
        max_single_file_size: int = 524288000,
        max_total_size: int = 2147483648,
    ):
        self._temp_dir: Optional[tempfile.TemporaryDirectory] = None
        self._current_archive_path: Optional[str] = None
        self._max_files = max_files
        self._max_single_file_size = max_single_file_size
        self._max_total_size = max_total_size

    def _validate_member_meta(
        self,
        filename: str,
        size: int,
        is_symlink: bool,
        total_size: int,
    ) -> int:
        """驗證單一壓縮成員的路徑安全性與大小上限，回傳累計總位元組數。"""
        if is_symlink:
            raise ValueError(f"壓縮檔包含不允許的符號連結: {filename}")
        normalized_name = filename.replace('\\', '/')
        member_path = PurePosixPath(normalized_name)
        if (
            member_path.is_absolute()
            or '..' in member_path.parts
            or any(':' in part or '\x00' in part or part.endswith((' ', '.'))
                   or PureWindowsPath(part).is_reserved() for part in member_path.parts)
        ):
            raise ValueError(f"壓縮檔包含不安全路徑: {filename}")

        if size < 0 or size > self._max_single_file_size:
            raise ValueError(f"壓縮檔中的檔案過大: {filename}")
        next_total = total_size + size
        if next_total > self._max_total_size:
            raise ValueError("壓縮檔解壓後總大小超過安全限制")
        return next_total

    def _validate_archive_entries(self, archive: py7zr.SevenZipFile) -> None:
        """在寫入磁碟前驗證 7z 成員路徑與解壓後大小。"""
        entries = archive.list()
        if len(entries) > self._max_files:
            raise ValueError(f"壓縮檔包含過多項目 ({len(entries)} > {self._max_files})")

        total_size = 0
        for entry in entries:
            total_size = self._validate_member_meta(
                entry.filename,
                int(entry.uncompressed or 0),
                bool(getattr(entry, 'is_symlink', False)),
                total_size,
            )

    def _validate_zip_entries(self, zf: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
        """在寫入磁碟前驗證 ZIP/CBZ 成員路徑、符號連結與宣告大小。"""
        infos = zf.infolist()
        if len(infos) > self._max_files:
            raise ValueError(f"壓縮檔包含過多項目 ({len(infos)} > {self._max_files})")

        total_size = 0
        for info in infos:
            is_symlink = stat.S_ISLNK((info.external_attr >> 16) & 0o170000)
            total_size = self._validate_member_meta(
                info.filename,
                int(info.file_size or 0),
                is_symlink,
                total_size,
            )
        return infos

    def extract(self, archive_path: str, password: Optional[str] = None) -> Tuple[bool, str]:
        """依副檔名自動分派 7z 或 ZIP/CBZ 解壓縮。"""
        ext = Path(archive_path).suffix.lower()
        if ext == ".7z":
            return self.extract_7z(archive_path, password)
        if ext in (".zip", ".cbz"):
            return self.extract_zip(archive_path, password)
        return False, f"不支援的壓縮檔格式: {ext}"

    def extract_zip(self, archive_path: str, password: Optional[str] = None) -> Tuple[bool, str]:
        """安全解壓縮 ZIP / CBZ 檔案至暫存資料夾（含串流大小防護）。"""
        try:
            self.cleanup()
            self._temp_dir = tempfile.TemporaryDirectory(prefix="image_viewer_")
            temp_path = self._temp_dir.name
            temp_root = Path(temp_path).resolve()
            pwd_bytes = password.encode("utf-8") if password is not None else None

            logging.info(f"開始解壓縮 ZIP {archive_path} 到 {temp_path}")
            with zipfile.ZipFile(archive_path, mode="r") as zf:
                infos = self._validate_zip_entries(zf)
                self._write_zip_members(zf, infos, temp_root, pwd_bytes)

            self._current_archive_path = archive_path
            return True, temp_path
        except RuntimeError as e:
            self.cleanup()
            msg = str(e).lower()
            if "password" in msg or "encrypted" in msg:
                return False, "密碼錯誤" if password is not None else "需要密碼"
            logging.error(f"解壓縮 {archive_path} 失敗: {e}")
            return False, f"解壓縮失敗: {e}"
        except Exception as e:
            self.cleanup()
            logging.error(f"解壓縮 {archive_path} 失敗: {e}")
            return False, f"解壓縮失敗: {e}"

    def _write_zip_members(
        self,
        zf: zipfile.ZipFile,
        infos: list[zipfile.ZipInfo],
        temp_root: Path,
        pwd_bytes: Optional[bytes],
    ) -> None:
        actual_total = 0
        for info in infos:
            rel_parts = [p for p in PurePosixPath(info.filename.replace("\\", "/")).parts if p not in ("", ".")]
            if not rel_parts:
                continue
            dest = temp_root.joinpath(*rel_parts)
            if not dest.resolve().is_relative_to(temp_root):
                raise ValueError(f"壓縮檔包含不安全路徑: {info.filename}")
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            actual_total = self._copy_zip_entry(zf, info, dest, pwd_bytes, actual_total)

    def _copy_zip_entry(
        self,
        zf: zipfile.ZipFile,
        info: zipfile.ZipInfo,
        dest: Path,
        pwd_bytes: Optional[bytes],
        actual_total: int,
    ) -> int:
        written = 0
        with zf.open(info, mode="r", pwd=pwd_bytes) as src, open(dest, "wb") as dst:
            while chunk := src.read(65536):
                written += len(chunk)
                actual_total += len(chunk)
                if written > self._max_single_file_size:
                    raise ValueError(f"壓縮檔中的檔案過大: {info.filename}")
                if actual_total > self._max_total_size:
                    raise ValueError("壓縮檔解壓後總大小超過安全限制")
                dst.write(chunk)
        return actual_total

    def extract_7z(self, archive_path: str, password: Optional[str] = None) -> Tuple[bool, str]:
        """
        將 7z 檔案解壓縮到新的暫存資料夾。

        Args:
            archive_path: 7z 檔案路徑
            password: 解壓縮密碼 (如果有的話)

        Returns:
            Tuple[bool, str]: (是否成功, 錯誤訊息或暫存資料夾路徑)
        """
        try:
            # 清理先前的暫存目錄
            self.cleanup()

            # 建立新的暫存目錄
            self._temp_dir = tempfile.TemporaryDirectory(prefix="image_viewer_")
            temp_path = self._temp_dir.name

            logging.info(f"開始解壓縮 {archive_path} 到 {temp_path}")

            with py7zr.SevenZipFile(archive_path, mode='r', password=password) as z:
                # 若需要密碼但未提供，或者密碼錯誤，py7zr 會拋出 exception
                # py7zr.exceptions.BadPassword
                self._validate_archive_entries(z)
                z.extractall(path=temp_path)

            self._current_archive_path = archive_path
            return True, temp_path

        except py7zr.exceptions.PasswordRequired:
            self.cleanup()
            # If a password was provided and we still get PasswordRequired or an error, it's a bad password
            if password is not None:
                return False, "密碼錯誤"
            return False, "需要密碼"
        except Exception as e:
            self.cleanup()
            logging.error(f"解壓縮 {archive_path} 失敗: {e}")
            return False, f"解壓縮失敗: {str(e)}"

    def cleanup(self):
        """清理目前的暫存資料夾。"""
        if self._temp_dir:
            try:
                logging.info(f"正在清理暫存資料夾: {self._temp_dir.name}")
                self._temp_dir.cleanup()
            except Exception as e:
                logging.warning(f"清理暫存資料夾失敗: {e}")
            finally:
                self._temp_dir = None
                self._current_archive_path = None

    def get_current_archive_path(self) -> Optional[str]:
        return self._current_archive_path

    def owns_path(self, path: str) -> bool:
        """判斷路徑是否位於關閉壓縮檔時會刪除的暫存目錄。"""
        if not self._temp_dir:
            return False
        return Path(path).resolve().is_relative_to(Path(self._temp_dir.name).resolve())

    def is_archive_open(self) -> bool:
        return self._temp_dir is not None

    def __del__(self):
        self.cleanup()
