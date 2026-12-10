# 公路橋梁維修設計助手（v1.0，以填報助手 v6.9.004.0 為基底）

維修設計案用：建立待維修橋梁總表（基本資料＋最新期／前一期劣化建檔）、搜尋橋梁、下載劣化照片、離線比對模式（本機照片）、
自行拍攝照片瀏覽（依捷徑切換橋梁）、GIS 位置圖自動截圖，並為每座橋產生 CAD 腳本用的 `cad.json`。

- **開啟**：雙擊 `維修助手.vbs`（或 `維修助手.bat`）
- 說明：[templates/docs/維修助手說明.md](templates/docs/維修助手說明.md)
- 程式：`bridgerepair/`（網站讀取沿用 `bridgefill/`，填報助手本身未修改、照常可用）

---

# 公路橋梁填報助手（v6.9）

協助檢測員在「車行橋梁管理資訊系統」（bms2.iot.gov.tw）比對前後期劣化、補齊本期資料、生成檢測員意見（詳細版／精簡版）、上傳基本照片、依劣化 ID 回填網站，並同步到本機 Excel 或 Google 試算表橋梁總表；內建頂部三段滑軌「填報作業 | 並排檢核 | 工作進度溫度計」，支援增量掃描網站檢測日期寫入總表末欄、雙軌 10 格升溫溫度計、總體／月份切換、工作日／日曆天雙版本完工預估、中央四視圖一鍵切換、U≧3 自動導入 ⑤ 應維修構件、**劣化規則表全面雲端化管理（支援原地導入原試算表不換網址）**，以及**大量前期／掃描檔增量索引引擎（500+ 座秒開不卡頓）**；另可依前期資料輸出現場用的「建立前期資料（不分跨／分跨）」Word／PDF 與**獨立「前期缺失照片」Word／PDF（逐格等比最大化填滿格框）**。

- 討論確認的需求與規則：[templates/docs/規格.md](templates/docs/規格.md)
- 操作說明（簡易版—填寫用）：[templates/docs/操作說明_簡易版.md](templates/docs/操作說明_簡易版.md)
- 操作說明（詳細版—建檔＋填寫用）：[templates/docs/操作說明_詳細版.md](templates/docs/操作說明_詳細版.md)
- 主程式與模組說明：[templates/docs/主程式說明.md](templates/docs/主程式說明.md)
- 版本紀錄（目前 `v6.9.004.0`）：[templates/docs/版本紀錄.md](templates/docs/版本紀錄.md)
- Google 試算表總表同步：[templates/docs/Google試算表同步設定.md](templates/docs/Google試算表同步設定.md)（腳本：[templates/scripts/Code.gs](templates/scripts/Code.gs)）
- 規則表雲端管理：[templates/docs/規則表雲端同步設定.md](templates/docs/規則表雲端同步設定.md)（腳本：[templates/scripts/RulesCode.gs](templates/scripts/RulesCode.gs)）
- 劣化維修規則本機備份檔：`templates/rules/劣化說明與維修單價v3.xlsx`（雲端同步時自動更新）
- 預設標準總表：`templates/sheets/預設標準總表-115年橋梁總表.xlsx`
- **主程式**：雙擊 `填報助手.vbs`（不開 CMD 視窗）或 `填報助手.bat`

## 架構

```
bridgefill/
  core/   純邏輯（不得匯入 PySide6 或任何瀏覽器模組）：
          規則表（v3 Excel 與 8 張設定工作表）、備註格式、前後期配對、意見生成（詳細／精簡）、
          橋梁總表（bridge_list 讀寫、list_fields 欄位整理、list_layout 欄寬列高）、Google Apps Script 同步、
          scan／temp 資料夾分類（storage）、前期資料排版（prior_sheet）與 Word／PDF 輸出（prior_sheet_docx）、
          排程監看與重複橋名分流、縣市自訂總表、規則表雲端同步
  site/   網站頁面判讀（純邏輯）：登入狀態、網頁解析（pages.py）、唯讀掃描流程與白名單（scan.py）
  ui/     PySide6 介面：主視窗 MainWindow 與依步驟拆分的 Mixin（版面、掃描流程、① 核對、② 回填、③ 意見、
          ④ 照片、⑤ 匯出、⑥ 總表、排程、前期資料、規則表、對話框）、內嵌瀏覽器、隱藏頁面讀取器
```

各模組職責見 [templates/docs/主程式說明.md](templates/docs/主程式說明.md)「程式模組」。

## 資料存放（5.2 四大分區；舊版資料夾啟動時自動搬入，不覆蓋既有檔；5.8 起多一層總表名稱）

| 資料夾 | 內容 |
|---|---|
| `templates\` | 套用文件：`rules\` 規則表、`sheets\` 預設總表、`scripts\` Apps Script（`Code.gs`／`RulesCode.gs`）、`docs\` 說明文件 |
| `workspace\` | 建立資料：`scan\{縣市政府}\{總表名稱}\{總表鄉鎮}\pre-brigdedata\`（前期；維修追溯的舊期與維修紀錄在 `pre-brigdedata\brigde-repair\`）、`pre-brigdeFEdata\`（基本資料）；`temp\{縣市政府}\{總表名稱}\{總表鄉鎮}\now-brigdedata\`、`now-check\`、`now-output\`（本期、核對、完成檔） |
| `output\` | 輸出資料：`reports\` 比對 Excel、`prior_sheets\` 前期資料 Word／PDF／Excel、`exported_lists\` 匯出總表 |
| `user_data\` | 使用者資料：`layout.json`、`keys\`（Google 總表／規則表 `.json` 金鑰自動讀取區）、`schedule\`（各總表網站檢測日期與開工日可遷移排程快取，不上傳雲端）、`browser-profile\`、`review\`、`backup\`、`log\`（交接分享時可依需求遷移 `keys\` 與 `schedule\`） |

- 總表名稱：Google 試算表用連線名稱（預設為試算表名稱），本機用 Excel 檔名；橋不在總表內時省略這一層。舊位置的檔案照常讀得到，可用「依總表歸類前期與基本資料…」搬進總表資料夾。
- 鄉鎮資料夾依這座橋在橋梁總表的工作表決定（依二代系統ID 查；查不到時比對既有編號資料夾，再改用網站的所在鄉區）。
- 帳號密碼與 Google Apps Script 金鑰存在 Windows「認證管理員」；`layout.json` 只存網址與畫面設定。將匯出的 Google 試算表／規則管理表連線 `.json` 放入 `user_data\keys\`，開啟程式時即會自動辨識並匹配載入（換電腦時也會自動補齊認證管理員金鑰）。

## 開啟

- 封裝版：解壓後在「公路橋梁填報助手-v版本號」資料夾內雙擊 `公路橋梁填報助手-v版本號.exe`（整個資料夾要一起保留）。
- 原始碼版：雙擊 **`填報助手.vbs`**（不開 CMD 視窗；第一次會先以 `填報助手.bat` 建立環境）。
- 版本號：`5.x.yyy.0`（x 新功能、yyy 錯誤修正），見 [templates/docs/版本紀錄.md](templates/docs/版本紀錄.md)。

## 封裝（Windows）

需要正式封裝時，手動執行 GitHub Actions「建置 Windows 單一執行檔」（不會在每次推送時自動打包），在 Windows 上打包（PyInstaller --onedir，資料夾版，啟動較快、較不易被防毒誤判；exe 帶檔案版本資訊），
並以 `--self-test` 確認內嵌瀏覽器能啟動；完成後在該次執行的 Artifacts 下載「公路橋梁填報助手-v版本號」
（壓縮檔內最外層是「公路橋梁填報助手-v版本號」資料夾，裡面有 exe、`_internal\`、`templates\` 下的規則表、預設總表、Apps Script、規則管理表範本與說明文件，以及空的 `user_data\keys\`、`user_data\schedule\`）。

## 執行測試

```bash
pip install -r requirements-dev.txt
python -m pytest -q -ra
```

- **每次推送**：GitHub Actions「完整測試（含畫面與內嵌瀏覽器）」在 Linux 跑全套（含主視窗、內嵌瀏覽器測試）；Windows 建置只跑核心測試。
- **封裝前**：在本機執行 `完整測試.bat`，連同 `fixtures\private` 的真實橋梁資料測試一起跑（雲端沒有這些資料，會略過）。
- 測試中開出沒人回應的對話框，20 秒後自動關閉並讓該測試失敗（`tests/conftest.py`）；單項測試最長 10 分鐘（pytest-timeout），不會整套卡住。
