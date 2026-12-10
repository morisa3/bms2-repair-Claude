# 公路橋梁維修設計助手（v1.0，以公路橋梁填報助手 v6.9.004.0 為基底）

維修設計案用：建立待維修橋梁總表（基本資料＋最新期／前一期劣化建檔）、搜尋橋梁、下載劣化照片、離線比對模式（本機照片）、
自行拍攝照片瀏覽（依捷徑切換橋梁）、GIS 位置圖自動截圖，並為每座橋產生 CAD 腳本用的 `cad.json`。

- **開啟**：雙擊 `維修助手.vbs`（不開 CMD 視窗；第一次會先以 `維修助手.bat` 建立環境）
- 說明：[templates/docs/維修助手說明.md](templates/docs/維修助手說明.md)
- 填報助手的核對修改／回填網站、檢測員意見、基本照片、前期資料 Word／PDF、規則表／Google 同步／進度溫度計已移除；
  需要時可從 git 紀錄（提交「匯入公路橋梁填報助手 v6.9.004.0 原始碼」）取回。

## 架構

```
bridgerepair/        維修助手
  core/   純邏輯：總表讀寫（repair_list）、資料夾（folders）、劣化整理與 cad.json（summary、wording）、
          照片下載計畫與索引（photos）、捷徑解析（lnk、shortcuts）、比對頁（compare）、橋梁資料夾讀寫（workspace）
  ui/     主視窗、GIS 位置圖截圖、照片瀏覽、比對模式
bridgefill/          沿用填報助手的網站讀取部分
  core/   構件設定、DERU、前後期配對（matching 與相依模組；配對規則固定在 match_rules，不讀規則表）
  site/   網站頁面判讀、唯讀掃描與白名單、登入狀態
  ui/     內嵌瀏覽器、隱藏頁面讀取器、外觀
packaging/entry.py   進入點（原始碼版與封裝版共用）
```

## 封裝（Windows）

手動執行 GitHub Actions「建置 Windows 單一執行檔（維修助手）」，完成後在 Artifacts 下載「公路橋梁維修助手-v版本號」。

## 執行測試

```bash
pip install -r requirements-dev.txt
python -m pytest -q -ra
```

- 每次推送：GitHub Actions「完整測試」在 Linux 跑全套（含畫面與內嵌瀏覽器）。
- 本機：`完整測試.bat`（連同 `fixtures\private` 的真實網頁測試）。
