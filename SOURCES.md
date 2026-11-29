# 語料來源進度總表（SOURCES.md）

本總表用於追蹤「全社會防衛韌性：戰略術語雙軌語料庫」之雙軌來源爬取與合併進度，供組員協作分工與會議進度檢視。  
執行 `scripts/build_corpus.py` 時會自動掃描 `data/raw/*.json` 與合併後句數，僅同步更新各來源的 **狀態、已收錄篇數、已收錄句數、最後更新日期** 與總進度摘要，**不會覆蓋**手寫的待補清單、負責人與備註。

<!-- AUTO_SUMMARY_START -->
> **總進度摘要**：已完成 2 / 6 項來源｜累計 51 篇、471 句｜最後自動更新：2026-11-29
<!-- AUTO_SUMMARY_END -->

## 軌道 A：台灣官方中英平行語料（雙語對齊）

| 軌道 | 機構代碼（source_org） | 來源名稱 | 狀態 | 負責人 | 已收錄篇數 | 已收錄句數 | 原始檔路徑 | 最後更新日期 | 備註 |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- | :--- |
| 軌道 A | `TW-MOFA` | 外交部最新 50 篇新聞稿 | ✅ 已完成 | Mirriam | 50 | 397 | `data/raw/TW-MOFA.json` | 2026-11-29 | MVP 已驗收；中英編號精準配對＋LaBSE 逐篇對齊 |
| 軌道 A | `TW-OP` | 總統府（新聞稿／演說） | ⬜ 待爬取 | 待認領 | 0 | 0 | `data/raw/TW-OP.json` | — | 第一層待補；全社會防衛韌性委員會與重要演說 |
| 軌道 A | `TW-MND` | 國防部四年期國防總檢討（QDR） | ⬜ 待爬取 | 待認領 | 0 | 0 | `data/raw/TW-MND.json` | — | 第一層待補；官方中英對照政策文件 |

## 軌道 B：西方盟友英文單語參照（政策／戰略文件）

| 軌道 | 機構代碼（source_org） | 來源名稱 | 狀態 | 負責人 | 已收錄篇數 | 已收錄句數 | 原始檔路徑 | 最後更新日期 | 備註 |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- | :--- |
| 軌道 B | `NATO` | 2026 Resilience Baseline Requirements | ✅ 已完成 | Mirriam | 1 | 74 | `data/raw/NATO.json` | 2026-11-29 | MVP 已驗收；7 大韌性基準條文（英文單語參照） |
| 軌道 B | `NATO` | Article 3 專頁（Resilience & Civil Preparedness） | ⬜ 待爬取 | 待認領 | 0 | 0 | `data/raw/NATO-ART3.json` | — | 第一層待補；北大西洋公約第 3 條韌性專頁（獨立存檔便於追蹤） |
| 軌道 B | `US-INDOPACOM` | 美印太司令部／美國國防部（INDOPACOM / DoD） | ⬜ 待爬取 | 待認領 | 0 | 0 | `data/raw/US-INDOPACOM.json` | — | 第一層待補；印太戰略與威懾／韌性官方新聞與文件 |

## 協作更新方式

1. **認領任務與補充備註**：可直接在本表編輯對應來源的「負責人」與「備註」，或新增「待補」列（請填好 `原始檔路徑`，例如 `data/raw/<ORG>.json`）。
2. **交付新語料**：完成爬蟲並將資料存至 `data/raw/<ORG>.json` 後，統一由整合端執行對齊與合併腳本：
   ```bash
   .venv/bin/python scripts/build_corpus.py
   ```
3. **自動同步機制**：`scripts/build_corpus.py` 會在合併 `docs/corpus.json` 與 `data/processed/corpus.parquet` 後，依 `原始檔路徑` 自動回填進度數據；若出現未列於本表的新 `data/raw/*.json`，亦會自動附加入對應軌道表格底部。
