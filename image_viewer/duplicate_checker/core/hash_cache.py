"""SQLite 增量雜湊快取，避免重複掃描相同未變動檔案。"""

import logging
import os
from pathlib import Path
import sqlite3
from typing import Dict, Optional, Sequence, Tuple


def default_hash_cache_path() -> Path:
    """依作業系統回傳預設的雜湊快取資料庫路徑。"""
    if os.name == "nt":
        app_data = os.getenv("APPDATA")
        if app_data:
            return Path(app_data) / "ImageViewer" / "hash_cache.db"
    return Path.home() / ".image_viewer" / "hash_cache.db"


class HashCache:
    """以檔案正規化路徑、修改時間 (ns) 與大小為驗證依據的 SQLite 雜湊快取。"""

    _CHUNK_SIZE = 400

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_hash_cache_path()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(self.db_path, timeout=5.0)

    def _init_schema(self) -> None:
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS file_hashes (
                        path TEXT NOT NULL,
                        mtime_ns INTEGER NOT NULL,
                        size INTEGER NOT NULL,
                        algo TEXT NOT NULL,
                        hash_size INTEGER NOT NULL,
                        hash_value TEXT NOT NULL,
                        PRIMARY KEY (path, algo, hash_size)
                    )
                    """
                )
        except Exception as error:
            logging.warning(f"初始化雜湊快取資料庫失敗: {error}")

    @staticmethod
    def normalize_key(filepath: Path | str) -> str:
        return os.path.normcase(os.path.normpath(str(filepath)))

    def get_batch(
        self,
        entries: Sequence[Tuple[str, int, int]],
        algo: str,
        hash_size: int,
    ) -> Dict[str, str]:
        """批次查詢快取，只回傳路徑、mtime_ns 與大小完全吻合的雜湊值。"""
        if not entries:
            return {}
        expected = {path: (mtime_ns, size) for path, mtime_ns, size in entries}
        keys = list(expected.keys())
        hits: Dict[str, str] = {}
        try:
            with self._connect() as conn:
                for start in range(0, len(keys), self._CHUNK_SIZE):
                    batch = keys[start:start + self._CHUNK_SIZE]
                    placeholders = ",".join("?" for _ in batch)
                    rows = conn.execute(
                        f"""
                        SELECT path, mtime_ns, size, hash_value
                        FROM file_hashes
                        WHERE algo = ? AND hash_size = ? AND path IN ({placeholders})
                        """,
                        (algo, hash_size, *batch),
                    ).fetchall()
                    for path, mtime_ns, size, hash_value in rows:
                        if expected.get(path) == (mtime_ns, size):
                            hits[path] = hash_value
        except Exception as error:
            logging.warning(f"讀取雜湊快取失敗，改由即時計算: {error}")
            return {}
        return hits

    def put_batch(self, records: Sequence[Tuple[str, int, int, str, int, str]]) -> None:
        """批次寫入 (path, mtime_ns, size, algo, hash_size, hash_value)。"""
        if not records:
            return
        try:
            with self._connect() as conn:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO file_hashes
                    (path, mtime_ns, size, algo, hash_size, hash_value)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    records,
                )
        except Exception as error:
            logging.warning(f"寫入雜湊快取失敗: {error}")

    def clear(self) -> None:
        """清空所有快取資料。"""
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM file_hashes")
        except Exception as error:
            logging.warning(f"清空雜湊快取失敗: {error}")
