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

## 2. 雙人協作爬蟲分工規範

為避免兩位組員同時開發爬蟲造成檔案互相覆蓋或 Git 衝突，請遵守以下介面契約：

1. **以機構代碼（`source_org`）切分任務**：
   - 每位組員各自負責獨立的 `source_org`（例如 `TW-MOFA`、`NATO`、`TW-OP`、`TW-MND`、`US-INDOPACOM`）。
   - 各自產出獨立腳本 `scripts/scrape_<org>.py` 與獨立原始檔 `data/raw/<SOURCE_ORG>.json`，**不互相修改對方檔案**。
2. **鎖定文章層級 9 欄統一 Schema（`data/raw/<SOURCE_ORG>.json`）**：
   - JSON Array，每篇文章必須包含以下 9 個欄位：
     - `doc_id`：`<SOURCE_ORG>_<PR|POL>_YYYYMMDD_NNN`（如 `TW-MND_PR_20261125_001`）
     - `source_org`：機構代碼（如 `TW-MND`）
     - `doc_type`：`press_release` 或 `policy_doc`
     - `date`：統一西元 `YYYY-MM-DD`
     - `url`：原文網址
     - `title_en`：英文標題
     - `title_zh`：繁體中文標題（純英文單語來源請填空字串 `""`，**不可填 `null`**）
     - `text_en`：清理後英文內文
     - `text_zh`：清理後繁體中文內文（純英文單語來源請填空字串 `""`，**不可填 `null`**）
3. **單一窗口整合（避免合併衝突）**：
   - 組員完成新機構爬取後，僅需交付 `data/raw/<ORG>.json`（與爬蟲腳本 / `SCRAPING.md` 補充），**不要手動修改 `docs/corpus.json` 或 `corpus.parquet`**。
   - 由負責整合端統一執行對齊、`scripts/build_corpus.py` 與 `scripts/verify_corpus.py`，驗收全數 PASS 後再一次推送至 `main`。

---

## 3. 本機預覽與 GitHub Pages 上線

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

## 4. Google Colab 讀取 `corpus.parquet` 範例

```python
import polars as pl

df = pl.read_parquet("data/processed/corpus.parquet")
print(df.shape)
print(df.filter(pl.col("en").str.contains("(?i)resilience")).head(10))
```

---

## 5. 學術用途與版權聲明

- 本語料庫僅供**非營利學術研究、翻譯科技實驗與口譯教學練習**使用，不作為任何商業用途。
- 收錄文本均採自各國政府機關及國際組織公開發布之官方資料，原文版權與最終解釋權歸原發布機構所有；每筆語料皆附有原文連結（`url`）以資溯源。
