# Changelog

## [Unreleased]

## [2.9.0] - 2026-11-30

### Added

- 新增 4 顆非破壞式「快速修復」切換按鈕（2×2 網格）：`自動增強`、`自動對比`、`自動白平衡`、`清晰度`，內建 `自動增強` 與單獨之 `自動對比`／`自動白平衡` 互斥保護、`自動白平衡` 1%–99% 百分位去極值防色偏，以及依影像短邊等比例縮放半徑與中間調遮罩的 `清晰度` 增強。
- 新增 6 顆網美／膠片「熱門風格」2×3 即場圖片縮圖預覽卡片（`日系空氣`、`富士膠片`、`奶油冷白`、`暖陽底片`、`電影青橙`、`高冷黑白`），於主執行緒透過 `reducing_gap` 與置中裁切高速建卡，並支援「強度」滑桿（預設 `80%`，拖動時更新百分比、放開與雙擊／鍵盤操作觸發預覽）。
- 新增 Rust 原生單 pass 融合調色核心 `apply_color_pipeline` 與清晰度疊加 `apply_clarity_detail`（Rayon 平行運算 ＋ `py.detach()` 釋放 GIL，零新增外部 Cargo crate），搭配 Python 統一建置之 768-byte LUT 與 512 列分塊 NumPy 等價回退（整條管線雙路徑最大逐像素誤差 `<= 1`）。
- 擴充 `AdjustmentController` 統一工作階段支援 `AdjustmentParams.coerce()`（向下相容 5-tuple）與依 `document_version` 快取 Stage A 全圖統計／清晰度結果，所有修復／風格／微調共用單筆 `EditHistory` 快照與按住 `\` 原圖對照。
- 新增可摺疊容器 `CollapsibleSection` 與「已調整」提示標籤，並補齊 `tests/test_v29_filters.py` 完整自動化測試。

### Changed

- 依方案 A 重整右側「調整」頁籤排版：精簡直方圖高度（`88–96px`）、將「快速修復」與「熱門風格」置頂完整呈現、「▸ 細緻調整與白平衡」預設收合且左對齊標題並於展開時自動捲動入鏡，並將「套用調整／取消／重設／按住看原圖」固定為底部動作列（Sticky Footer）。
- 主視窗瘦身將調整滑桿槽函式移至 `UIManager`（`editor_window.py` 維持 976 行）。
- 既有右側破壞式「自動對比」按鈕由非破壞式快速修復「自動對比」取代並移除冗餘之 `_apply_auto_contrast`；其餘 5 顆舊版濾鏡（`反轉圖片`、`轉為灰階`、`模糊`、`銳化`、`懷舊`）移至主選單「編輯 → 舊版濾鏡」子選單。
- 融合管線的 Python／NumPy 回退路徑改採與 Rust 一致的 BT.601 公式取代 PIL `ImageEnhance`（無 Rust 擴充環境下，調整亮度／對比／飽和之外觀會與 v2.8.0 略有差異）。

## [2.8.0] - 2026-11-30

### Added

- 右側功能區整合為單一可收合雙頁籤檢視器側邊欄（Inspector：「調整」與「資訊」頁籤），支援非輸入焦點下按 `Tab` 收合／展開與偏好持久化。
- 新增 `InfoInspectorPanel`（精選拍攝／檔案摘要卡片、「複製資訊」與「開啟資料夾」快捷按鈕、過濾底層 offset 雜訊的乾淨 EXIF 表與關鍵字即時搜尋）。
- 新增 `ResettableSlider`（左鍵雙擊滑桿快速歸零／回 100%）與「自動對比」濾鏡（保留原圖 Alpha 通道，與原有濾鏡組成 2×3 整齊網格）。
- 狀態列右側新增「底部縮圖列（`Ctrl+Shift+F`）」與「右側面板（`Tab`）」向量切換按鈕（`panel-bottom` / `panel-right`）。

### Changed

- 升級 `HistogramWidget` 置頂整合進「調整」頁籤，改採 99% 百分位抗高光尖峰縮放、圓角暗底卡片、四分位參考線與柔和半透明曲線。
- 重製下方預覽列（Filmstrip）：隱藏多餘標題條將高度精簡至 106px、統一繪製 `96×72` 圓角暗底相框縮圖卡片（完整等比居中不裁切），並支援滑鼠滾輪水平捲動。
- 精簡左側狀態列為 `序號 X / N ｜ 檔名 ｜ 寬 × 高 ｜ 檔案大小`，移除與右側重複的縮放字樣。

### Fixed

- 補齊 `QScrollBar::add-page` / `sub-page` 透明樣式，徹底消除預覽列水平捲軸的 Windows 原生點狀軌道底紋；修復 `FilmstripController.eventFilter` 在元件銷毀期間的 `RuntimeError` 防護。

## [2.7.0] - 2026-11-30

### Added

- 支援 `.zip` 與 `.cbz` 圖包／漫畫瀏覽（`ArchiveManager.extract_zip()` / `extract()`），採 64KB 串流寫出與實時位元組限制防範偽造檔頭 ZIP Bomb，並驗證路徑遍歷、符號連結與 Windows 保留名稱。
- 新增互動式裁切對話框（`CropDialog` / `CropCanvas`，`Ctrl+Shift+C`），支援自由／原始／1:1／4:3／3:2／16:9／9:16 比例鎖定、三分線輔助網格、8 控制點拖曳與像素數值雙向微調，完整接入 `EditHistory` Undo／Redo。
- 新增動畫圖片播放（GIF / APNG / Animated WebP，`AnimationController`），於畫布底部提供半透明浮動膠囊控制列（播放／暫停、逐幀 `<` / `>`、影格滑桿、0.5x / 1x / 2x 倍速與 `Space` 快捷鍵）。
- 新增圖片純淨全螢幕模式（`F11` / `Esc`）、滑鼠移動自動顯隱浮動左右切換按鈕（`‹` / `›`）與右上控制膠囊（頁碼／資訊 HUD／退出），以及按 `I` 鍵切換的滑鼠穿透式半透明 EXIF HUD（`ImageFullscreenController` / `ExifHudOverlay`）。
- 新增「工具 → 批次轉檔與最佳化...」（`BatchConvertDialog` / `BatchConvertWorker`），支援拖放圖片與遞迴資料夾、輸出 `WEBP` / `JPEG` / `PNG`、品質設定、最大邊長等比縮小（不放大）、一鍵移除 EXIF／GPS 隱私資訊、自動編號防覆寫與背景取消。

### Changed

- 擴充 `atomic_save()` 支援 `quality` 與 `strip_exif` 選項，並於 `PixmapCache` 新增 `render_scaled()` 供動態影格直接縮放繪製而不污染靜態快取。
- 抽離 `AdjustmentController.resolve_pending()` 與 `VideoController.handle_key()`，維持主視窗精簡結構（996 行）；新增 `crop`、`fullscreen`、`info-hud`、`batch-convert` 單色向量圖示。

### Fixed

- 修正全螢幕與一般檢視下 `QScrollArea` 消耗 `← / →` 方向鍵導致無法切換圖片的問題（新增視窗與畫布層級事件過濾器，支援 `← / →`、`PageUp / PageDown`、`F11`、`Esc`、`I`，同時保留可見輸入框的正常鍵盤編輯），並於全螢幕期間隱藏畫布操作提示 Tooltip。

## [2.6.0] - 2026-11-27

### Added

- 統一 24×24 單色向量圖示引擎（`VectorIconEngine`）支援透明通道、高 DPI `scaledPixmap` 與深／淺色主題切換即時重繪，以及向量應用程式圖示（`create_app_icon`）。
- Windows 10/11 原生 DWM 暗色標題列同步（`ThemeManager.register_window` / `apply_window_titlebar_theme`），主視窗與重複圖片檢查器共用主題系統。
- 獨立置中啟動空狀態卡片（`startup_page`）、視窗幾何／主題／最近開啟檔案持久化（`UserPreferences`）與「檔案 → 最近開啟的檔案」選單。
- 游標位置中心縮放、雙擊畫布切換 100%／最適大小、調整期間按住 `\` 或「按住看原圖」按鈕快速對照原圖，以及狀態列右側緊湊縮放控制項（`zoom_entry`）。
- 重複圖片檢查器新增 SQLite 增量雜湊快取（`HashCache`，依 mtime 與檔案大小驗證）、4 種「智慧保留」策略（最高畫質／最舊／最新／最短路徑）、背景批次刪除／移動工作執行緒（`FileOpWorker`）、資料夾拖放與結果篩選／組內並排比對頁籤。

### Changed

- 補齊 `dark_theme.qss` 之深色 `QComboBox`、停用狀態 `QSlider`／`QToolButton:checked:disabled` 與 `QGroupBox` 內距，並重排右側濾鏡為緊湊雙欄網格、統一「工具」選單。
- 重複圖片檢查器介面現代化：加入引擎狀態卡、空狀態引導頁、純 Pillow 背景非同步縮圖載入、EXIF 方向校正預覽與隱藏空資訊卡，並支援雙視窗聯動於主視窗開啟檔案。

### Fixed

- 修正 `VectorIconEngine` 未覆寫 `pixmap()`／`scaledPixmap()` 造成 Windows 向量圖示底圖出現未初始化雜訊花屏、偶數尺寸 1px 置中偏移，以及主題切換時圖示快取未更新的問題。
- 修正狀態列右側縮放控制項被 `QStatusBar` 撐寬與啟動卡片文字斷行問題。

## [2.5.1] - 2026-11-27

### Fixed

- `EditHistory.write()` 寫入 PNG 快照時保留 EXIF 與 ICC Profile 並啟用 `compress_level=1`，修正 Undo／Redo 後遺失 EXIF 資訊的問題。
- 修正主視窗 `closeEvent()` 在效果執行緒逾時時未排程自動續關、以及未一併關閉重複圖片檢查器視窗的問題。
- 修正放大鏡倍率微調後未即時套用，以及預覽期間開啟放大鏡未顯示調整後影像（`display_image`）的問題。
- 修正雙圖比較模式載入圖片時的中央視圖閃爍與載入失敗後狀態脫鉤，並讓「重設」按鈕在閒置時不再誤啟動調整流程。
- 修正調整套用中性參數短路與模式尺寸檢查、`ThumbnailWorker` 跨執行緒 `QImage` 複製、以及重複檢查器 `mode="both"` 與 Python 回退路徑 `max_distance` 計算。

### Security

- Rust 影像運算與雜湊函式加入輸入邊界／像素上限（`max_pixels`）檢查，並透過 `py.detach()` 釋放 Python GIL 以避免阻塞 UI。
- 重複檢查器 Python 路徑補上 `validate_image_dimensions` 像素上限保護；報告匯出加入 CSV 公式注入防護與相對路徑 URI 正規化。

### Changed

- 抽離 `ExifDecoder`、`PixmapCache` 與 `parse_zoom_input`，並清理 Clippy 警告及修正 CI／`build.py` 建置腳本。

## [2.5.0] - 2026-10-18

### Added

- 調整預覽與正式圖片分離，新增套用、取消與重設；連續修改滑桿只在套用時建立一筆歷史。
- 新增 Undo／Redo 與儲存狀態追蹤，歷史快照使用唯一檔名並在讀寫成功後才更新紀錄。
- 新增原圖／結果並排比較、外部唯讀參考圖片、同步縮放平移、符合視窗與 100% 顯示。
- 新增 Ctrl+Shift+Z 重做與 Ctrl+B 比較快捷鍵。

### Fixed

- 背景預覽取消或換圖後，丟棄過期結果；工作執行緒以 queued connection 啟動，避免取消後無法結束。
- 顯示 PIL 圖片時建立 Qt 自有記憶體副本，修正較大 RGB 圖片在比較視窗繪製時的原生記憶體存取錯誤。
- 圖片輸出採同目錄暫存及原子取代，保留 PNG 透明度與支援的 ICC／EXIF；透明圖輸出 JPEG 使用白色背景。
- 關閉視窗時等待預覽及參考圖工作安全結束，並釋放圖片歷史暫存。
- 圖片載入請求加入編號，避免同一路徑重載時採用過期結果、錯誤或進度。
- 復原與重做採不同方向圖示，雙圖比較使用獨立的左右分割圖示。

### Security

- 主圖、參考圖與縮圖在像素解碼前檢查 `MAX_IMAGE_PIXELS`（預設 64,000,000）及檔案大小。
- 壓縮檔拒絕 Windows 替代資料串流、裝置名稱與尾端空白／句點路徑。
- 將 Pillow 最低版本提高至 12.3.0、py7zr 提高至 1.1.3，並更新開發環境的 pip／setuptools，以排除本次稽核發現的已知漏洞。
- 更新 Rust 鎖定依賴至 PyO3 0.29.3、crossbeam-epoch 0.9.21，Windows CI 重新編譯並測試修補後的擴充模組。

## [2.4.1] - 2026-10-17

### Fixed

- 壓縮檔內圖片儲存時要求另存至暫存目錄以外，避免關閉程式後遺失編輯。
- 效果處理期間停用復原，避免背景結果覆蓋復原操作。
- 亮度、對比、飽和度與白平衡共用固定調整基準，避免重複累乘；一般濾鏡與旋轉會提交調整並重設滑桿。

## [2.4.0] - 2026-09-14

### Added

- 使用 Qt Multimedia 加入本機影片播放、暫停、seek、音量與靜音控制。
- Filmstrip 支援圖片與影片混合顯示及前後導覽。
- 新增 MP4、M4V、MOV、MKV、WEBM 與 AVI 檔案篩選。
- Filmstrip 使用單一非同步解碼器擷取影片第一個有效影格，並疊加播放圖示。
- 雙擊影片可進入全螢幕，控制列會在閒置後隱藏並於移動滑鼠時顯示。
- 狀態列即時顯示影片檔名、解析度、總長度及播放狀態。
- 多檔拖放會略過不支援的項目，開啟第一個有效媒體並掃描其所在資料夾。

### Changed

- 中央顯示區改為圖片檢視器與影片播放器分頁切換。
- 前後導覽泛化為媒體導覽，並保留既有圖片方法的相容介面。
- 將 Filmstrip 掃描、縮圖排程、快取與選取同步抽離至獨立 controller。
- 明確維持 GIF、APNG、Animated WebP、multi-page TIFF 與 HEIF sequence 的預設靜態影格顯示行為。

### Fixed

- 切換圖片／影片及關閉程式時停止播放器並清除媒體來源，避免殘留聲音或鎖住來源檔案。
- 修正 Qt 6.11 回報影片尺寸時因 signal handler 簽名不符造成的 crash。

## [2.3.4] - 2026-09-09

### Fixed

- 明確使用 queued Qt signal，確保圖片效果函數在 worker thread 執行。
- 正規化 Windows 路徑後再同步移除重複圖片結果。
- HEIC 可選支援擴充至 `.heif` 副檔名。

## [2.3.3] - 2026-09-09

### Changed

- 將壓縮檔開啟流程抽離至 `ArchiveWorkflowMixin`。
- 將圖片效果執行緒生命週期抽離至 `EffectController`。
- 將 HEIC 與自然排序套件整理為真正的 optional dependencies。
- PyInstaller 僅收集目前環境已安裝的選擇性模組。
- 清理 Python 原始碼與測試的格式及 lint 問題。

### Added

- 新增 MIT `LICENSE`。
- 新增效果控制器的非同步與平行工作拒絕測試。
- 將 `autopep8` 加入開發依賴。

## [2.3.2] - 2026-09-09

### Fixed

- 限制 7z 解壓路徑、符號連結、檔案數與解壓容量。
- 修正圖片載入、效果處理與重複掃描的 QThread 關閉競態。
- 修正載入 JSON 設定後 HEIC 副檔名遺失。
- 修正批次刪除或移動部分失敗時的結果狀態不同步。
- 改善設定驗證並統一最低 Python 版本為 3.10。
