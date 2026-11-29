# 全社會防衛韌性：戰略術語雙軌語料庫（Defense Resilience Bilingual & Monolingual Corpus）

結合「台灣官方雙語對齊新聞稿」與「盟友官方政策單語參照」的戰略術語雙軌語料庫，提供 **GitHub Pages 免登入即時搜尋網頁** 與 **Colab `polars` 相容 Parquet 檔**。

---

## 1. 資料夾架構

```text
.
├── SCRAPING.md                    # 各機構網站結構、中英配對規則與清理紀錄
├── data/
│   ├── raw/                       # 各機構獨立原始檔（如 TW-MOFA.json、NATO.json）
│   ├── moses/                     # 課堂相容 Moses 純文字格式（篇間以 30 個 '-' 分隔）
│   ├── aligned/                   # 逐篇 LaBSE 對齊 / 單語斷句結果（含 cosdist）
│   └── processed/                 # 合併產出 corpus.parquet（供 Colab polars 讀取）
├── docs/                          # GitHub Pages 靜態網頁根目錄
│   ├── index.html                 # 零後端、RWD 即時搜尋器
│   └── corpus.json                # 前端載入用合併語料
└── scripts/
    ├── scrape_mofa.py             # 外交部中英雙語新聞稿爬蟲
    ├── scrape_nato.py             # NATO 2026 韌性文件爬蟲
    ├── align_corpus.py            # Moses 匯出 + LaBSE (MPS) 逐篇對齊 + NATO 斷句
    ├── build_corpus.py            # 合併 data/raw 與 data/aligned 產出 corpus.json & corpus.parquet
    └── verify_corpus.py           # 5 項自動化驗收腳本
```

---

## 2. 雙人協作爬蟲分工與交付規範

為避免兩位組員同時開發爬蟲造成檔案互相覆蓋或 Git 衝突，請遵守以下介面契約：

1. **以機構與檔案獨立切分任務**：
   - 每位組員各自負責指定來源，產出獨立腳本與原始檔，**不互相修改對方檔案**：
     - 總統府：`source_org = "TW-OP"` → `data/raw/TW-OP.json`
     - 國防部 QDR：`source_org = "TW-MND"` → `data/raw/TW-MND.json`
     - NATO Article 3 專頁：`source_org = "NATO"` → `data/raw/NATO-ART3.json`（避免覆蓋既有 `data/raw/NATO.json`）
     - 美印太司令部／美國國防部：`source_org = "US-INDOPACOM"` → `data/raw/US-INDOPACOM.json`
2. **鎖定文章層級 9 欄統一 Schema（`data/raw/<檔名>.json`）**：
   - JSON Array，每篇文章必須包含以下 9 個欄位：
     - `doc_id`：`<SOURCE_ORG>_<PR|POL|TEST>_YYYYMMDD_NNN`（如 `TW-OP_PR_20261125_001`、`NATO_POL_20260915_001`、`US-INDOPACOM_TEST_20261010_001`）
     - `source_org`：機構代碼（如 `TW-OP`、`TW-MND`、`NATO`、`US-INDOPACOM`）
     - `doc_type`：`press_release`（新聞稿、`PR`）、`policy_doc`（政策文件、`POL`）或 `testimony`（聽證會聲明、`TEST`）
     - `date`：統一西元 `YYYY-MM-DD`（民國年須自動加 1911 換算）
     - `url`：原文網址（`http://` 或 `https://` 開頭）
     - `title_en`：英文標題
     - `title_zh`：繁體中文標題（純英文單語來源請填空字串 `""`，**不可填 `null`**）
     - `text_en`：清理後英文內文（段落間以 `\n\n` 分隔）
     - `text_zh`：清理後繁體中文內文（純英文單語來源請填空字串 `""`，**不可填 `null`**）
3. **組員交付項目（共 3 份檔案）**：
   - 完成新來源爬取並通過下方品質自檢後，只需交付以下 3 份檔案至小組共用資料夾或 PR：
     1. `data/raw/<檔名>.json`
     2. `SCRAPING_<檔名>.md`（網站結構與配對／清理規則紀錄）
     3. `scripts/scrape_<org>.py`
4. **單一窗口整合（避免合併衝突）**：
   - 組員**無須自行執行 LaBSE 對齊**，也**不要手動修改 `docs/corpus.json` 或 `data/processed/corpus.parquet`**。
   - 由負責整合端統一執行對齊、`scripts/build_corpus.py` 與 `scripts/verify_corpus.py`，驗收全數 PASS 後再一次推送至 `main`。

---

## 3. 組員專用：Antigravity（AGY）爬蟲通用 Prompt 模板

使用方式：將下方整段框內文字直接貼給你的 Antigravity（AGY），**只需修改最上方的 4 個 `【...】` 欄位**即可自動完成網站結構分析與爬蟲產出：

````text
請幫我從以下指定官方來源爬取語料，輸出成符合小組雙軌語料庫固定規格的 JSON 檔，以利後續併入總庫。

【目標機構與專區名稱】：【填入機構與專區，例如：總統府全社會防衛韌性委員會／國防部四年期國防總檢討 QDR／NATO Article 3 專頁／美國印太司令部新聞稿】
【目標網址】：【填入入口頁網址；若軌道 A 中英文分屬不同列表頁，請同時貼上中文與英文列表網址】
【軌道類型】：【填入：軌道 A（台灣官方中英平行） 或 軌道 B（西方盟友英文單語參照）】
【機構代碼與輸出檔名】：【填入 source_org 與檔名，例如：source_org = TW-OP，輸出 data/raw/TW-OP.json（若為 NATO Article 3 專頁，請設 source_org = NATO、輸出 data/raw/NATO-ART3.json）】

【工作規則（兩階段執行）】
1. 步驟一（先分析、不開爬）：請先分析目標網站的 HTML 結構（列表分頁、正文容器、雜訊元素）。
   - 若為「軌道 A（雙語）」：必須實測驗證中英文篇名的配對鍵（例如編號、日期或跨語系切換連結），不可直接假設中英文流水號或列表順序完全一致。
   - 若為「軌道 B（單語）」：必須檢查頁面是否有登入彈窗雜訊與巢狀清單（<ol>/<ul> 包多層 <li>）重複擷取陷阱。
   - 請將分析結果寫成 SCRAPING_<檔名>.md，並列出實作計畫，等我確認後再開始寫爬蟲與抓取資料。
2. 步驟二（確認後執行）：經我確認後，請撰寫獨立爬蟲腳本 scripts/scrape_<org>.py（使用單一 requests.Session()、合理請求間隔 0.15s–0.5s 與逾時重試機制，僅爬取官方政府或國際組織公開頁面），產出 data/raw/<檔名>.json，執行品質自檢後回報：實際爬取篇數、排除篇數、總耗時，並隨機抽樣 2 筆完整欄位摘要與內文片段供我檢查。
3. 範圍限制：本次僅需產出上述原始 JSON、分析文件與爬蟲腳本，請不要自行執行 LaBSE 對齊，也不要修改 docs/corpus.json 或 data/processed/corpus.parquet。

【輸出檔案與統一 9 欄 Schema】
- 檔名：data/raw/<檔名>.json（UTF-8、`ensure_ascii=False, indent=2` 的 JSON Array）
- 抓取數量：新聞稿列表抓取最新 50 篇（若該頁面為特定專區或政策文件則全抓）
- 每篇文章物件必須嚴格包含以下 9 個欄位：
  - doc_id：唯一編碼，格式 `<SOURCE_ORG>_<PR|POL|TEST>_YYYYMMDD_NNN`（例如 `TW-OP_PR_20261125_001`、`NATO_POL_20260915_001`）
  - source_org：機構代碼（如 `TW-OP` / `TW-MND` / `NATO` / `US-INDOPACOM`）
  - doc_type：`press_release`（新聞稿）或 `policy_doc`（政策文件）或 `testimony`（聽證會聲明）
  - date：嚴格統一西元格式 `YYYY-MM-DD`（若網頁為民國年，須自動加 1911 換算）
  - url：完整原文網址（須以 `http://` 或 `https://` 開頭）
  - title_en：英文標題
  - title_zh：繁體中文標題（純英文單語來源請填空字串 `""`，不可填 `null`）
  - text_en：清理後英文內文全文（段落間以 `\n\n` 分隔）
  - text_zh：清理後繁體中文內文全文（純英文單語來源請填空字串 `""`，不可填 `null`）

【品質自檢（輸出前必須通過）】
- 確認每筆皆有非空的 `doc_id`（不可重複）、`source_org`、`doc_type`、`url`（`http(s)://`）、`date`（符合 `^\d{4}-\d{2}-\d{2}$`）與非空 `text_en`。
- 確認所有欄位絕對沒有 `null` 或字串 `"None"` / `"null"`（單語來源之 `title_zh` 與 `text_zh` 一律為 `""`）。
- 若為軌道 A（雙語）：自動排除 `text_en` 為空、`text_zh` 為空、或「中文內文 ASCII 英文字母佔非空白字元比例 >= 90%」的文章，並在報告中說明排除幾篇；確實清除社群分享列、正文開頭日期／編號行與文末 `（E）` 雜訊。
- 若為軌道 B（單語）：確認無登入彈窗文案與巢狀 `<li>` 重複段落。

請先執行步驟一：分析網站結構、產出分析文件與提出實作計畫，先不要開始爬取。
````

---

## 4. 本機預覽與 GitHub Pages 上線

### 本機預覽（不可直接雙擊開啟 `index.html`，須透過 HTTP 載入 `corpus.json`）
```bash
python3 -m http.server 8765 --bind 127.0.0.1 --directory docs
# 開啟瀏覽器前往 http://127.0.0.1:8765/
```

### GitHub Pages 部署
1. 在 GitHub 建立 Public Repository 並將本專案 `main` 分支推送上去。
2. 前往 Repo 的 **Settings → Pages** → **Build and deployment**：
   - Source：`Deploy from a branch`
   - Branch：`main` / `/docs`
3. 儲存後約 1–2 分鐘即可透過 `https://<username>.github.io/<repo>/` 公開搜尋。

---

## 5. Google Colab 讀取 `corpus.parquet` 範例

```python
import polars as pl

df = pl.read_parquet("data/processed/corpus.parquet")
print(df.shape)
print(df.filter(pl.col("en").str.contains("(?i)resilience")).head(10))
```

---

## 6. 學術用途與版權聲明

- 本語料庫僅供**非營利學術研究、翻譯科技實驗與口譯教學練習**使用，不作為任何商業用途。
- 收錄文本均採自各國政府機關及國際組織公開發布之官方資料，原文版權與最終解釋權歸原發布機構所有；每筆語料皆附有原文連結（`url`）以資溯源。
