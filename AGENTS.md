# 專案規範與 AI 開發指引 (AGENTS.md)

本專案為基於 Python（PyQt6、Pillow、NumPy）並結合 `rust_ext`（PyO3 + Rayon）原生加速模組的桌面圖片瀏覽、非破壞式調色濾鏡編輯、影片播放與重複圖片檢查工具。

## 核心規則與架構邊界

1. **語言規範**：所有回覆、分析、程式碼註解、Docstring、UI 字串與 Commit 訊息均使用**繁體中文**，嚴禁使用簡體中文。
2. **主視窗行數上限**：`image_viewer/core/editor_window.py` 嚴格限制在 **1,000 行以內**。新增功能或狀態管理請拆分至 `image_viewer/core/` 下的獨立 Controller 或 `image_viewer/ui/` 元件。
3. **Rust / Python 雙路徑契約**：
   - Python 端呼叫 `image_viewer_rs` 擴充函式須透過 `getattr(image_viewer_rs, "<fn>", None)` 動態偵測能力，未編譯或缺少擴充時無縫降級至 Python/NumPy 回退路徑（Ubuntu CI 不編譯 Rust 擴充）。
   - 濾鏡與調色融合管線（`image_viewer/core/filter_presets.py` ↔ `rust_ext/src/filters.rs`）之 Rust 與 NumPy 回退結果最大逐像素誤差須 `<= 1`，並完整保留 Alpha 通道。
   - `rust_ext` 內影像與雜湊運算須維持 `max_pixels` 上限驗證，並於耗時區段使用 `py.detach()` 釋放 GIL。
   - Windows CI 使用 `maturin build --release --locked`，非必要或未經指示請勿新增 Cargo 外部依賴或隨意更動 `rust_ext/Cargo.lock`。
4. **檔案安全與歷史快照**：
   - 圖片存檔一律維持同目錄暫存檔原子取代（`image_viewer/core/image_save.py`），避免寫入失敗損毀原檔。
   - 壓縮檔（`.7z` / `.zip` / `.cbz`）解壓須維持路徑穿越、符號連結與串流展開大小上限防護（`image_viewer/core/archive_manager.py`）。
   - `EditHistory` 快照須保留原圖 EXIF 與 ICC Profile。
5. **版控與草稿衛生**：
   - 本機未追蹤規劃草稿（如 `tasks/`、`docs/plan_review_*.md`）僅供開發對照，除非使用者明確要求，切勿納入 `git add` 或提交。

## 開發與自動化驗證指令

本機開發與驗證請一律使用專案虛擬環境 `.\env\Scripts\python.exe`（切勿混用系統全域 Python）：

```powershell
# 1. 靜態檢查（致命語法／未定義名稱錯誤須為 0；複雜度上限 10、行長 127 不得新增警告，注意排除 env/ 與建置目錄）
.\env\Scripts\flake8.exe image_viewer tests build.py run.py --count --select=E9,F63,F7,F82 --show-source --statistics
.\env\Scripts\flake8.exe image_viewer tests build.py run.py --count --exit-zero --max-complexity=10 --max-line-length=127 --statistics

# 2. Rust 擴充檢查、測試與本機重編安裝（修改 rust_ext/ 後必跑）
cargo check --locked --manifest-path rust_ext/Cargo.toml
cargo test --locked --manifest-path rust_ext/Cargo.toml
.\env\Scripts\python.exe -m maturin develop --release --manifest-path rust_ext/Cargo.toml

# 3. 執行單元測試（offscreen 模式；本機 env 已安裝 image_viewer_rs，Rust 雙路徑測試應實際執行不跳過）
$env:QT_QPA_PLATFORM = "offscreen"
.\env\Scripts\python.exe -m pytest -q
```
