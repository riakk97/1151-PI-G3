# 網站結構分析與爬取規格（SCRAPING.md）

本文件記錄「全社會防衛韌性：戰略術語雙軌語料庫」MVP 兩個資料來源之網站結構、中英文對應規則、HTML 解析選擇器、清理邏輯與輸出欄位規範。

---

## 1. 來源一：中華民國外交部（`TW-MOFA`）

### 1.1 入口與列表頁結構
- **英文新聞稿列表（Press Releases）**
  - 首頁連結：`https://en.mofa.gov.tw/` → `PRESS ROOM` → `Press Releases`
  - 列表頁 URL：`https://en.mofa.gov.tw/News.aspx?n=1329&sms=272&page={page}&PageSize=20`
  - 單篇連結格式：`News_Content.aspx?n=1329&s={article_id}`（亦可能含 `sms=272`）
- **繁體中文新聞稿列表（新聞稿）**
  - 首頁連結：`https://www.mofa.gov.tw/` → `新聞中心` → `新聞稿`
  - 列表頁 URL：`https://www.mofa.gov.tw/News.aspx?n=96&sms=74&page={page}&PageSize=20`
  - 單篇連結格式：`News_Content.aspx?n=96&s={article_id}`

### 1.2 中英文對應規則（實測確認）
1. **不可依 `s=` 參數或列表順序直接配對**：
   - 實測顯示同一篇新聞稿之中英文頁面 `s=` 流水號**並不相同**（例如第 590 號新聞稿：英文版為 `s=123508`，中文版為 `s=123501`）。
   - 英文版更新通常較中文版略晚數日，且並非每一篇中文新聞稿皆有英文翻譯（英文編號跳號例如 `590, 587, 583, 575, 570`）。
   - 內文頁上方的語系切換連結（`Traditional Chinese`）僅連回中文網首頁 `https://www.mofa.gov.tw/`，未直接對應單篇網址。
2. **可靠配對鍵：`(年份, 新聞稿編號)`**
   - 英文內文開頭固定標示日期與新聞稿編號：`No. {number}`（如 `November 23, 2026` / `No. 590`）。
   - 中文內文開頭固定標示日期與新聞稿編號：`第{number}號新聞稿`（如 `2026/11/23` / `第590號新聞稿`）。
   - 實測抽驗最新 5 篇（`2026` 年第 `590, 587, 583, 575, 570` 號），以 `(year, number)` 配對達成 5/5 100% 精準互譯對應。
   - **補充防護**：若出現年度跨年或同號異常，可再比對發文日期一致（或相差不超過 7 天）。

### 1.3 內文頁面 HTML 選擇器與日期處理
- **標題**：`div.page-content h3`
- **發布日期**：位於 `div.page-content` 內文資訊列
  - 英文：`Date：YYYY-MM-DD`
  - 中文：`發布時間：YYYY-MM-DD`（若出現民國年 `YYY-MM-DD`，自動換算為 `YYY + 1911` 西元格式 `YYYY-MM-DD`）
- **內文容器**：`div.essay div.p`（若無 `.p` 則取 `div.essay`）
- **雜訊清理規則**：
  - 移除社群分享列（Facebook / Plurk / X / Line / Email / Print Content）與 `div.caption`。
  - 移除正文開頭的日期行（如 `November 23, 2026`、`2026/11/23`）與新聞稿編號行（`No. 590`、`第590號新聞稿`）。
  - 移除中文文末常見結尾標記 `（E）`／`(E)`、英文文末單獨 `E` 標記及多餘空白／`\xa0`。
  - **雙語純度過濾**：計算中文內文之 ASCII 英文字母佔非空白字元比例（`en_ratio`），若 `en_ratio >= 0.90` 或任一語言內文為空，則略過該篇不收錄。

### 1.4 爬取速率與規範
- 使用單一 `requests.Session()` 搭配正常瀏覽器 `User-Agent`，每次請求間隔 `0.15s`（避免造成官網負載），逾時設 `20s` 並支援重試。

---

## 2. 來源二：北大西洋公約組織（`NATO`）

### 2.1 目標頁面
- **URL**：`https://www.nato.int/en/about-us/official-texts-and-resources/official-texts/2026/09/15/2026-resilience-baseline-requirements`
- **屬性**：純英文官方政策文件（單語參照來源，`source_org = "NATO"`，`doc_type = "policy_doc"`，`date = "2026-09-15"`）。

### 2.2 HTML 結構與解析規則
- **標題**：頁面主標 `<h1 class="h2-style">`（位於 `#cb13-article-heading-9831027497` 區塊），內容為 `2026 Resilience Baseline Requirements`。
- **頁面陷阱（雜訊過濾）**：
  - 頁面上有兩個 `<main class="container responsivegrid">` 區塊，皆為 NATO Multimedia Account 登入／註冊彈窗（不可作為內文）。
  - 頁面共存在多個 `div.article-text-wrapper`，前段多為彈窗文案與頁首資訊（`9 MIN READ`、`English / français`）。
- **真實內文容器**：
  - 取字元數最大之 `div.article-text-wrapper`（或其中之 `div.cmp-text__background-container`）。
  - 內容包含前言（引言項目清單與跨領域威脅風險）及 **Baseline Requirement 1–7**（`<h3>` 章節標題、`<p>` 目標說明與 `<ol>`/`<ul>` 巢狀條列）。
- **防重複擷取規則**：
  - 解析巢狀清單（`<ol>` / `<ul>` 內含 `<li>` 再包子清單）時，不可直接呼叫全域 `find_all(["p", "li"])`（會造成外層 `<li>` 與內層 `<li>` 重複輸出）；改以遞迴節點遍歷，先抽取該 `<li>` 本身的直接文字，再依序遞迴子清單，確保完整且不重複。

---

## 3. 統一輸出欄位規格（`data/raw/*.json`）

各機構原始檔皆以 JSON Array 儲存文章物件，確保與組員平行爬取的檔案可直接合併：

| 欄位名稱 | 說明 | `TW-MOFA` 範例 | `NATO` 範例 |
| :--- | :--- | :--- | :--- |
| `doc_id` | 唯一文件代碼 | `TW-MOFA_PR_20261123_001` | `NATO_POL_20260915_001` |
| `source_org` | 機構代碼 | `TW-MOFA` | `NATO` |
| `doc_type` | 文件類型 | `press_release` | `policy_doc` |
| `date` | 發布日期 (`YYYY-MM-DD`) | `2026-11-23` | `2026-09-15` |
| `url` | 原文網址 | `https://en.mofa.gov.tw/News_Content.aspx?n=1329&s=123508` | `https://www.nato.int/en/.../2026-resilience-baseline-requirements` |
| `title_en` | 英文標題 | `Taiwan and Philippines sign MOU on space cooperation` | `2026 Resilience Baseline Requirements` |
| `title_zh` | 繁體中文標題（單語為 `""`） | `台灣與菲律賓簽署「台菲太空合作瞭解備忘錄」` | `""` |
| `text_en` | 清理後英文全文 | 完整分段內文 | 完整分段與 7 大基準條文 |
| `text_zh` | 清理後中文全文（單語為 `""`） | 完整分段內文 | `""` |
