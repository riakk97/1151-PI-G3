# SCRAPING_TW-MND.md — 國防部新聞稿網站結構分析與爬蟲實作計畫

**目標機構**：中華民國國防部新聞稿（Ministry of National Defense, R.O.C.）  
**軌道類型**：軌道 A（台灣官方中英平行）  
**機構代碼**：`TW-MND`  
**文件類型**：`press_release`  
**實測日期**：2026-11-29  
**實測方式**：直接 HTTP GET 實測新版官網列表頁與詳情頁（`en/news/PressReleaseList/1`、`news/pressreleaselist/1`、`en/News/PressRelease/88352`、`news/pressrelease/88360`、`news/pressrelease/88315`）

---

## 1. 網站總覽（2026 新版官網）

> ⚠️ 舊版 `/english/` 與 `/PublishTable.aspx` 均已 404，本爬蟲一律使用以下新版路由。

| 項目 | 英文站 | 中文站 |
|---|---|---|
| 網域 | `www.mnd.gov.tw` | `www.mnd.gov.tw` |
| 新聞列表入口 | `/en/news/PressReleaseList/{page}` | `/news/pressreleaselist/{page}` |
| 分頁起始與每頁筆數 | `page` 從 `1` 開始，**每頁 9 篇** | `page` 從 `1` 開始，**每頁 9 篇** |
| 總頁數（實測） | **239 頁**（約 2,150 篇） | **336 頁**（約 3,020 篇） |
| 單篇詳情頁路徑 | `/en/News/PressRelease/{en_id}`（根相對路徑） | `news/pressrelease/{zh_id}`（⚠️ 無前導斜線相對路徑，須以 `urljoin("https://www.mnd.gov.tw/", href)` 解析） |
| JS 渲染需求 | **否**（純 SSR，直接 HTTP GET 回傳 `200 OK`） | **否**（純 SSR） |
| 反爬／登入阻礙 | 無登入彈窗、無 CAPTCHA、無 JS Challenge | 同左 |

---

## 2. 中英文配對機制（實測驗證）

### 2.1 不可使用的配對方式
1. **文章 ID 流水號各自獨立**：同一篇新聞稿在中英文站的 ID 完全不同，不可推算。
2. **詳情頁「中文」切換鈕無效**：實測英文詳情頁 `88352` 頂部語言切換連結為：
   ```html
   <a href="../" title="language switch" class="body-1 nav-icon" id="language">
       <span class="body-2">中文</span>
   </a>
   ```
   僅導回首頁，不含對應文章網址。
3. **中英文更新頻率不同**：中文列表含未翻譯之新聞稿（例如實測第 1 頁的 `88360`、`88353`、`88191`、`88169`），且涵蓋 `新聞稿` 與 `新聞澄清` 兩類，因此中英文列表順序與筆數並非 1 對 1。

### 2.2 實測配對鍵：內文開頭時間戳 `(西元日期, HHMM)`

實測第 1 頁列表即可驗證 5 組精準 1 對 1 配對：

| 英文 ID | 英文卡片日期 | 中文 ID | 中文卡片日期（民國） | 實測配對時間戳 `(date, HHMM)` | 標題確認 |
|---|---|---|---|---|---|
| `88352` | `2026.11.21` | `88315` | `115.11.21` | `("2026-11-21", "1650")` | 國防醫學大學 125 週年校慶 |
| `88327` | `2026.11.21` | `88314` | `115.11.21` | `("2026-11-21", "1210")` | 中共「聯合戰備警巡」 |
| `88320` | `2026.11.19` | `88306` | `115.11.19` | `("2026-11-19", "1440")` | 俄羅斯軍機進入防空識別區 |
| `88309` | `2026.11.17` | `88279` | `115.11.17` | `("2026-11-17", "1200")` | 俄羅斯軍機進入防空識別區 |
| `88213` | `2026.11.12` | `88208` | `115.11.12` | `("2026-11-12", "1420")` | 中共「聯合戰備警巡」 |

### 2.3 時間戳正規表達式與民國年換算
- **英文格式**（例：`Time: 1650 hours, November 21, 2026`）：
  ```python
  EN_TS_RE = re.compile(
      r"Time\s*[:：]\s*(\d{3,4})\s*hours?,?\s*([A-Za-z]+)\s+(\d{1,2}),?\s*(\d{4})",
      re.IGNORECASE,
  )
  ```
  - 小時分鐘自動補零成 4 碼（如 `930` → `0930`）；月份名稱對照標準英文全稱與常見縮寫（`January`–`December` / `Jan`–`Dec`）。
- **中文格式**（實測存在空白變體，例：`時間：115 年 11 月 21 日 1210時`、`日期：115年11月3日1410時`）：
  ```python
  ZH_TS_RE = re.compile(
      r"(?:時間|日期)\s*[:：]\s*(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(\d{3,4})\s*時"
  )
  ```
  - 民國年換算：`year = int(roc_year) + 1911`（如 `115` → `2026`）。

### 2.4 邊界情況與防錯配策略（寧缺勿濫）
1. **列表卡片日期 ≠ 內文時間戳日期**：部分英文譯稿晚數日上架，列表頁 `.date` 晚於內文 `Time:` 日期。因此：
   - 先用列表卡片摘要 `.title-column p.content` 中的時間戳建立候選索引；
   - 若摘要被截斷或不含時間戳（如實測 `88169`），再視需要從詳情頁內文補抓；
   - 一律以**內文時間戳 `(body_date, HHMM)`** 作為主配對鍵，並以英文正文時間戳日期作為輸出 `date` 欄位（無時間戳時才退回英文列表西元日期）。
2. **嚴格 1 對 1 配對優先**：
   - 僅當英文鍵 `(body_date, HHMM)` 在中文索引中存在**唯一對應**時直接配對；
   - 若無完全相符時間戳（例如少數篇無 `Time:` 標頭或時間差十餘分鐘），不強行模糊配對，直接跳過並往後多抓列表頁補滿 50 篇，確保 **0 錯配**。
   - 若同日僅唯一候選且時間差在 ±20 分鐘內，須同時檢核關鍵專有名詞／數字一致性（或直接跳過以維持嚴格配對純度）；依估計英文前 7～9 頁對應中文前 12～18 頁即可靠嚴格 `(body_date, HHMM)` 穩定湊滿 50 篇。

---

## 3. HTML 結構詳解（實測確認）

### 3.1 列表頁卡片結構
```html
<!-- 英文列表 /en/news/PressReleaseList/{page} -->
div.pagewrap1
  └── a.news_list[href="/en/News/PressRelease/{en_id}"]   ×9
        └── .left-block
              ├── .date-category-row
              │     ├── .date.body-2          ← 英文 YYYY.MM.DD（如 2026.11.21）
              │     └── .category.body-2      ← "Defense News"
              └── .title-column
                    ├── h2.title.headline-h4  ← 英文標題
                    └── p.content.body-1      ← 摘要（含 Time: ... 時間戳）

<!-- 中文列表 /news/pressreleaselist/{page} -->
div.pagewrap1
  └── a.news_list[href="news/pressrelease/{zh_id}"]       ×9
        └── .left-block
              ├── .date-category-row
              │     ├── .date.body-2          ← 中文民國年 YYY.MM.DD（如 115.11.21）
              │     └── .category.body-2      ← "新聞稿" 或 "新聞澄清"
              └── .title-column
                    ├── div.title.headline-h4 ← 中文標題（⚠️ div 而非 h2，且含 HTML entity）
                    └── p.content.body-1      ← 摘要（含 時間：... 時間戳）
```

### 3.2 詳情頁結構與中英文差異

| 元素 | 英文詳情頁 (`/en/News/PressRelease/{id}`) | 中文詳情頁 (`/news/pressrelease/{id}`) |
|---|---|---|
| 頁面 `<h1>` | `div.insidepage-title h1.title.headline-h1`（**正確標題**） | `<header>` 內空白 Logo（`<h1><img alt="中華民國國防部首頁"></h1>`，⚠️ **不可使用**） |
| 正確文章標題 | `div.insidepage-title h1.title.headline-h1` | `div.insidepage-title h2.title.headline-h2` |
| 資訊列 | `div.pageinfo`（`Press Release 2026.11.21 Issuing Authority：...`） | `div.pageinfo`（`本部 115.11.27 發布單位：政治作戰局`） |
| 正文容器 | `div.maincontent` | `div.maincontent` |
| 正文分段特性 | 通常每段獨立一個 `<p>`，但偶含 `\xa0`（NBSP）與純圖片 `<p>` | ⚠️ **多段文字常塞在同一個 `<p>` 內，以 `<br />` 分隔**，且段首常有全形空白 `　`（`\u3000`） |
| 頁尾雜訊區塊 | `.keyword`、`div.page-share-fixed`、`div.downloadsection`、`.share-mobile-container`、`footer` | 同左（實測中文正文末段 `<p>` 另常夾帶 `圖說ㄧ：` / `圖說二：` 與 `<img>`） |

---

## 4. 雜訊清理與正規化規則

1. **強制 UTF-8 解碼**：一律以 `resp.content.decode("utf-8", errors="replace")` 解析 HTML，不依賴 `resp.text` 自動推測，並交由 BeautifulSoup 自動還原 ASP.NET 輸出之數值 HTML Entities（如 `&#x570B;`、`&#x2019;`）。解析器優先使用 `lxml`，若環境受限（如 Windows 應用程式控制原則封鎖原生 `.pyd` DLL）則自動回退至 Python 內建 `html.parser`。
2. **DOM 元素排除**：剖析詳情頁時先 `.decompose()` 以下雜訊節點：
   - `header`、`footer`、`nav.breadcrumb`、`div.page-share-fixed`、`div.share-mobile-container`、`div.downloadsection`、`div.keyword`、`script`、`style`、`noscript`、`iframe`。
3. **段落還原（解決中文 `<p>` 含 `<br />` 陷阱）**：
   - 在 `div.maincontent` 中，先記錄所有 `<img>` 的 URL 解碼檔名，移除含 `<img>` 且僅附帶短文字（`< 80` 字）的內嵌圖說 `<p>`，再將所有 `<br>` 標籤替換為換行符 `\n`；
   - 逐一處理區塊元素（`<p>`、`<div>`、`<li>` 等，或若直接為文字節點則整體取字），依 `\n` 拆分為獨立行；
   - 清理每行中的 `\xa0`（轉為一般空白）、全形段首縮排 `\u3000`、行內連續多餘空白，移除純圖片／空段。
4. **開頭制式標頭移除**（於解析出配對鍵 `(body_date, HHMM)` 之後執行）：
   - **英文**：移除開頭符合 `^Ministry of National Defense\s+Press\s+Release$`、`^Press\s+Release$`、`^Time\s*[:：].*$`、`^(?:Date\s*[:：].*|[A-Za-z]+\s+\d{1,2},?\s*\d{4})$` 的前導段。
   - **中文**：移除開頭符合 `^(?:國防部|[陸海空]軍司令部|憲兵指揮部|後備指揮部|資通電軍指揮部|國防部(?:政治作戰局|軍備局|軍醫局|全民防衛動員署)).*(?:新聞稿|新聞澄清|新聞發布|新聞參考資料)$`、`^(?:時間|日期)\s*[:：].*$` 的前導段（實測例行記者會新聞稿 `86720` 使用 `國防部新聞參考資料` 抬頭，已納入清除）。
5. **文末圖說與殘留雜訊移除**：
   - 過濾開頭符合 `^圖說[一二三四五六七八九十百ㄧ\d]*\s*[:：]`（實測 `88315` 確實使用注音 `ㄧ` `\u3127`！）或 `^(?:Photo|Caption|Picture|Figure)\s*\d*\s*[:：]` 的段落；
   - 針對無「圖說：」前綴之圖片說明（實測 `86452` 末段圖說緊鄰 `<img>` 且文字與圖片檔名一致），透過「`<p>` 含 `<img>` 且短於 80 字」與「短段落文字為同篇 `<img>` 檔名子字串」雙重規則精準清除；
   - 過濾文末孤立 `（E）` / `(E)` 雜訊段。
6. **合併格式**：所有有效段落統一以 `\n\n` 合併。

---

## 5. 禮貌防 Ban 請求規範

- 使用單一 `requests.Session()`、標準 Chrome `User-Agent`，**嚴格單執行緒循序抓取**（零併發）。
- 每次 HTTP GET 前隨機休眠 `random.uniform(1.0, 1.5)` 秒，`timeout=20`。
- 網路暫時性錯誤（Timeout、ConnectionError、5xx）：指數退避（`2s → 4s → 8s`）最多重試 3 次。
- 若遇 `403` 或 `429`：等待 `15` 秒最多重試 1 次，若仍失敗則立即安全中止並報錯。

---

## 6. 實作計畫（`scripts/scrape_mnd.py`）

### 6.1 執行流程
```
開始
 │
 ├─ [Phase 1] 循序抓取英文與中文列表頁，建立時間戳索引
 │     • 英文列表：第 1 頁起（每次 9 篇），解析 (en_id, en_url, list_date, title_en, abstract_ts)
 │     • 中文列表：依英文最舊文章日期動態往後抓頁，建立 {(date, HHMM): [zh_entries]} 索引
 │     • 持續擴展列表頁（預估 EN 7–9 頁、ZH 12–18 頁），直到嚴格配對候選數 ≥ 58 篇（保留備援空間）
 │
 ├─ [Phase 2] 逐對抓取詳情頁（單執行緒、每次請求間隔 1.0–1.5s）
 │     • 抓 EN 詳情頁 → 擷取 h1 標題、確認正文時間戳、清理英文正文
 │     • 抓對應 ZH 詳情頁 → 擷取 h2 標題、二次確認正文時間戳一致、拆 <br> 並清理中文正文
 │     • 若有單篇缺正文、時間戳不符或中文 ASCII 比例 ≥ 0.90 → 記錄排除原因並遞補下一對候選
 │     • 湊滿精準 50 篇通過檢核之平行新聞稿即停止抓取
 │
 ├─ [Phase 3] 排序與編碼
 │     • 依 (date, hhmm, en_id) 由新到舊排序
 │     • 依序生成唯一 doc_id：TW-MND_PR_YYYYMMDD_NNN（同日由 001 起遞增）
 │     • 輸出 data/raw/TW-MND.json（UTF-8, ensure_ascii=False, indent=2）
 │
 └─ [Phase 4] 內建自動化品質自檢（5 項驗收 + 抽樣印出）
       1. 總篇數 == 50，doc_id 與 url 全數唯一
       2. 9 欄位皆為非空字串（無 None / "None" / "null" / ""）
       3. date 全數符合 ^\d{4}-\d{2}-\d{2}$；url 全數以 https://www.mnd.gov.tw/en/ 開頭
       4. 每篇 text_zh 之 ASCII 英文字母佔非空白字元比例 < 0.90
       5. 印出前 3 篇與最後 2 篇摘要（含 text_en / text_zh 前 120 字）與統計報告
```

### 6.2 輸出 9 欄 Schema 對應

| 欄位名稱 | 規則 | 範例 |
|---|---|---|
| `doc_id` | `TW-MND_PR_YYYYMMDD_NNN`（同日依序 `001`、`002`…） | `"TW-MND_PR_20261121_001"` |
| `source_org` | 固定值 | `"TW-MND"` |
| `doc_type` | 固定值 | `"press_release"` |
| `date` | `YYYY-MM-DD`（以英文正文時間戳日期為準） | `"2026-11-21"` |
| `url` | 英文詳情頁完整網址 | `"https://www.mnd.gov.tw/en/News/PressRelease/88352"` |
| `title_en` | 清理後英文標題 | `"Minister of National Defense Wellington Koo Li-hsiung Presides over ..."` |
| `title_zh` | 清理後繁體中文標題 | `"國防部長主持「國防醫學大學建校第125年校慶慶祝大會」"` |
| `text_en` | 清理後英文正文（`\n\n` 分段） | `"The Minister of National Defense Wellington Koo Li-hsiung presided over ..."` |
| `text_zh` | 清理後繁體中文正文（`\n\n` 分段） | `"國防部長顧立雄今（21）日赴國防醫學大學主持建校第125年校慶慶祝大會..."` |

### 6.3 實際執行與驗收紀錄（2026-11-29）
- **實際收錄篇數**：精準 **50 篇**（日期涵蓋 `2026-04-01` ～ `2026-11-21`）
- **掃描範圍**：英文列表第 1–7 頁、中文列表第 1–11 頁，共 128 次循序 HTTP GET（零 403/429、零重試失敗）
- **排除／跳過篇數**：共 12 篇（其中 8 篇英文篇無正文時間戳、4 篇中文無精準同分時間戳，依嚴格配對原則跳過，零錯配）
- **總耗時**：218.7 秒（約 3 分 39 秒）
- **品質自檢結果**：5 項自動化檢核全數 PASS（中文 `text_zh` ASCII 字母比例最高僅 `0.111 < 0.90`；全 50 篇經人工抽核無抬頭／圖說殘留且無錯配）。
