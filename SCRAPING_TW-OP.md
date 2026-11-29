# SCRAPING_TW-OP.md — 爬蟲分析與實作計畫

**目標機構**：中華民國總統府新聞稿  
**軌道類型**：軌道 A（台灣官方中英平行）  
**機構代碼**：`TW-OP`  
**分析日期**：2026-11-29  
**分析人員**：Browser-subagent 實測 + 人工整理  

---

## 1. 網站總覽

| 項目 | 英文站 | 中文站 |
|---|---|---|
| 網域 | `english.president.gov.tw` | `www.president.gov.tw` |
| CMS | 兩站共用同一套 CMS（相同 HTML 結構與 CSS class） | ← 相同 |
| 新聞列表入口 | `/Page/35` | `/Page/35` |
| 每頁筆數 | **15 筆** | 15 筆 |
| 總頁數（約） | **472 頁**（約 7,080 篇英文新聞） | 1,973 頁（僅中文） |
| 個別新聞 URL | `/NEWS/{en_id}` | `/NEWS/{zh_id}` |
| JS 渲染需求 | **否**（SSR，`?detailno=N` 可直接 HTTP GET） | 否 |

---

## 2. ⚠️ 中英配對機制（關鍵發現）

> **英文與中文新聞的 ID 號碼完全獨立，不可假設兩者流水號相同。**

### 實測配對範例

| 英文 URL | 中文 URL | 標題（英） |
|---|---|---|
| `/NEWS/7247` | `/NEWS/40493` | President Lai meets French National Assembly VP |
| `/NEWS/7231` | `/NEWS/40427` | President Lai meets Canadian parliamentary delegation |

### 配對方式

每篇英文新聞在**兩個位置**都明確嵌入了對應中文網址：

1. **列表頁卡片**（較快，推薦作為主要配對來源）：
   ```html
   <!-- 英文列表 /Page/35?detailno=N 中的每篇卡片 -->
   <div class="listI">
     <a class="moreBtn" href="/NEWS/7247" title="...">...</a>
     <div class="btnBar">
       <a class="btn5" href="https://www.president.gov.tw/NEWS/40493"
          lang="zh-tw" title="連結中文版新聞網頁">中文</a>
     </div>
   </div>
   ```

2. **詳情頁語言切換欄**（備用驗證）：
   ```html
   <!-- 英文詳情頁 /NEWS/7247 內 -->
   <div class="pageWrap1">
     <div class="langBar1">
       <a class="btn5" href="https://www.president.gov.tw/NEWS/40493"
          lang="zh-tw">中文</a>
     </div>
   </div>
   ```

> **注意**：站台頂部的「中文」導覽按鈕僅指向 `www.president.gov.tw/`（首頁），**不是**個別文章配對連結，不可使用。

### 無中文配對的情況
- 若列表卡片中 `.btnBar` 元素缺失或 `.btn5` 不存在，表示該篇無中文對應版，應**跳過**（排除並記錄）。

---

## 3. HTML 結構詳解

### 3.1 列表頁 `GET /Page/35?detailno={N}`

```
.JQ_List
  └── .wrap3
        ├── .list1.listTypeJs
        │     └── .itemList
        │           └── .listI  ×15（每頁 15 篇）
        │                 ├── .pic > img              ← 縮圖（可忽略）
        │                 ├── a.moreBtn[href]         ← 英文文章相對路徑 /NEWS/{en_id}
        │                 │       [title]             ← 英文標題（但含 HTML entity，以詳情頁為準）
        │                 ├── .date > span            ← 日期（英文站：YYYY-MM-DD；中文站：YYY年MM月DD日）
        │                 ├── .title > strong         ← 英文標題（HTML decoded）
        │                 ├── .txt                    ← 摘要（非全文，不採用）
        │                 └── .btnBar > a.btn5[href]  ← 中文版 URL（配對鍵）
        └── .pageBar
              ├── .pageNav > a.pageI[data-url][data-page]  ← 分頁按鈕（無 href！）
              └── .pageSet > .mRow                         ← 頁碼文字 "Page 1 of 472"
```

> ⚠️ **分頁陷阱**：`a.pageI` 無 `href` 屬性，只有 `data-url="/Page/35?detailno=N"` 和 `data-page="N"`。  
> 瀏覽器點擊後觸發 AJAX POST，但直接 HTTP GET `?detailno=N` 即可取得完整 SSR 頁面，**不需要解析分頁按鈕**。

### 3.2 英文詳情頁 `GET /NEWS/{en_id}`

```
body
  ├── header                              ← 【排除】全站頭
  ├── .conShare                           ← 【排除】浮動社群分享欄（Facebook/Line/X/Print）
  ├── .pageWrap1
  │     ├── .pageDate1 > span.date        ← 英文日期（YYYY-MM-DD）
  │     ├── .langBar1 > a.btn5[href]      ← 中文版 URL（備用確認）
  │     ├── .pageTitle1                   ← 【取用】英文標題
  │     ├── .pageTitle2                   ← 副標題（通常為空，英文站跳過）
  │     ├── .embedBox1 > iframe           ← 【排除】YouTube 嵌入
  │     └── .article1 > p ×N             ← 【取用】正文段落
  ├── #titleBar2 / .titleBar2            ← 【排除】相關新聞標題列
  ├── #list2.list2.conSlick1Js           ← 【排除】相關新聞輪播
  └── footer                             ← 【排除】全站尾
```

### 3.3 中文詳情頁 `GET /NEWS/{zh_id}`（`www.president.gov.tw`）

HTML 結構與英文站完全一致，僅以下差異：

| 欄位 | 英文站 | 中文站 |
|---|---|---|
| 日期格式 | `2026-10-14` (西元 ISO) | `115年10月14日` (民國年) |
| 標題元素 | `.pageTitle1` | `.pageTitle1`（含中文）|
| 副標題 | `.pageTitle2`（通常空） | `.pageTitle2`（有時有完整副標）|
| 語言切換 | `a.btn5[lang="zh-tw"]` → 中文 URL | `a.btn5[lang="en"]` → 英文 URL |
| 語言切換文字 | `中文` | `English` |

**民國年換算公式**：  
`西元年 = int(民國年) + 1911`  
例：`115年11月20日` → `2026-11-20`

**正規表達式**：`(\d+)年(\d+)月(\d+)日` → `f"{int(m.group(1))+1911}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"`

---

## 4. 雜訊元素清單（排除策略）

| 元素 | CSS Selector | 排除方式 |
|---|---|---|
| 全站頭 | `header` | BeautifulSoup `.decompose()` |
| 全站尾 | `footer` | `.decompose()` |
| 浮動社群分享 | `.conShare` | `.decompose()` |
| YouTube 嵌入 | `.embedBox1` | `.decompose()` |
| 相關新聞標題 | `#titleBar2`, `.titleBar2` | `.decompose()` |
| 相關新聞輪播 | `#list2`, `.conSlick1Js` | `.decompose()` |
| 無障礙跳連結 | `a.a11yBrick` | `.decompose()` |
| 麵包屑導航 | `nav[aria-label]`, `.breadcrumb` | `.decompose()` |
| 文末 `（E）` 雜訊 | 正文末段 `^[\s（(]?[Ee][\s）).]?$` | 文字後處理 strip |
| 開頭日期/編號行 | 正文首段純日期或純英文大寫字母行 | 偵測後 strip（見下方 QC 規則）|

---

## 5. 中文內文 ASCII 比例檢測（軌道 A 排除規則）

依規格：若 `text_zh` 中「ASCII 英文字母佔非空白字元比例 ≥ 90%」，視為未實際翻譯，應排除。

```python
import re

def ascii_ratio(text: str) -> float:
    non_space = re.sub(r'\s', '', text)
    if not non_space:
        return 1.0
    ascii_letters = sum(1 for c in non_space if c.isascii() and c.isalpha())
    return ascii_letters / len(non_space)

# 排除條件
if ascii_ratio(text_zh) >= 0.9:
    skip(reason="text_zh ASCII ratio >= 90%")
```

---

## 6. 爬取範圍規劃

| 項目 | 規格 |
|---|---|
| 目標篇數 | 最新 50 篇（英文站列表前 50 筆，含有效中文配對） |
| 分頁需求 | 每頁 15 筆，需爬 ≥ 4 頁（≈4 頁 = 60 筆，取前 50 有效篇） |
| 可能需多抓 | 若前幾頁有無中文配對的篇章，需繼續往後取直到湊滿 50 篇 |
| 請求間隔 | 0.15s ~ 0.5s（random.uniform） |
| 逾時設定 | `timeout=15`，最多重試 3 次（指數退避） |
| User-Agent | 標準 Chrome UA |

---

## 7. 請求流程圖

```
開始
│
├─ [Phase 1] 爬取列表頁，收集配對資訊
│   │  GET /Page/35?detailno=1  → 取 15 筆 (en_url, zh_url, date, title_en)
│   │  GET /Page/35?detailno=2  → 取 15 筆
│   │  GET /Page/35?detailno=3  → 取 15 筆
│   │  GET /Page/35?detailno=4  → 取 15 筆（≥60 筆備用）
│   └─ 過濾：排除無 .btnBar > a.btn5 的筆（無中文版）
│
├─ [Phase 2] 逐篇爬取詳情頁
│   ├─ GET english.president.gov.tw/NEWS/{en_id}
│   │   → title_en, date, text_en（清理雜訊後段落合併）
│   └─ GET www.president.gov.tw/NEWS/{zh_id}
│       → title_zh, date_zh（民國→西元）, text_zh（清理後）
│
├─ [Phase 3] 品質自檢
│   ├─ 排除 text_en 為空
│   ├─ 排除 text_zh 為空
│   ├─ 排除 text_zh ASCII 比例 ≥ 90%
│   ├─ 排除 date 格式不符 ^\d{4}-\d{2}-\d{2}$
│   └─ 確認 doc_id 無重複、無 null / "None"
│
└─ 輸出 data/raw/TW-OP.json（前 50 筆通過自檢的文章）
```

---

## 8. doc_id 生成規則

```
doc_id = f"TW-OP_PR_{date.replace('-', '')}_{seq:03d}"
```

- `date`：該文章的西元日期（英文站日期欄，格式 `YYYY-MM-DD`）
- `seq`：同一日期文章的流水號（依列表順序）
- 範例：`TW-OP_PR_20261120_001`

---

## 9. 輸出欄位對應表

| Schema 欄位 | 來源 | 備注 |
|---|---|---|
| `doc_id` | 自動生成 | `TW-OP_PR_YYYYMMDD_NNN` |
| `source_org` | 固定值 | `"TW-OP"` |
| `doc_type` | 固定值 | `"press_release"` |
| `date` | EN 詳情頁 `.pageDate1 span.date` | YYYY-MM-DD，以英文站為準 |
| `url` | EN 詳情頁完整 URL | `https://english.president.gov.tw/NEWS/{en_id}` |
| `title_en` | EN 詳情頁 `.pageTitle1` | strip whitespace + `\xa0` |
| `title_zh` | ZH 詳情頁 `.pageTitle1` | strip whitespace |
| `text_en` | EN 詳情頁 `.article1 p` 段落 | 段落以 `\n\n` 合併 |
| `text_zh` | ZH 詳情頁 `.article1 p` 段落 | 段落以 `\n\n` 合併 |

---

## 10. 腳本規劃

**檔案**：`scripts/scrape_TW-OP.py`

**主要依賴**：
```
requests>=2.31
beautifulsoup4>=4.12
lxml>=5.0
```

**關鍵函式**：

| 函式 | 功能 |
|---|---|
| `fetch_with_retry(session, url, max_retries=3)` | 帶指數退避重試的 GET 請求 |
| `parse_listing_page(html)` | 解析列表頁，回傳 `List[(en_path, zh_url, date_str, title_en)]` |
| `parse_article(html, lang)` | 解析詳情頁，回傳 `(title, date, text)` |
| `convert_roc_date(date_str)` | 民國年 → 西元年 `YYYY-MM-DD` |
| `clean_text(paragraphs)` | 清理段落、去除雜訊、`\n\n` 合併 |
| `ascii_ratio(text)` | 計算 ASCII 比例（排除用） |
| `quality_check(records)` | 品質自檢，回傳 (通過清單, 排除清單) |
| `main()` | 主控流程，輸出 JSON |

---

## 11. 預期輸出統計

| 項目 | 預估 |
|---|---|
| 爬取列表頁請求數 | 4 頁（Page 1–4，共 60 筆候選） |
| 詳情頁請求數 | ≤ 100 次（50 篇 × 英中各 1） |
| 預計耗時 | 約 30–60 秒 |
| 預計通過篇數 | 50 篇（若排除不足則最多擴展至 Page 5） |
| 可能排除原因 | 無中文配對、text_zh 為空、ASCII 比例偏高 |

---

## 12. 已確認無需處理的情況

- **無 JavaScript 渲染需求**：SSR 頁面可直接 HTTP GET，不需 Selenium / Playwright。
- **無登入彈窗**：官方開放頁面，無需 Cookie / Session 認證。
- **無 CAPTCHA**：政府新聞稿頁面公開訪問無驗證機制。
- **無巢狀 `<li>` 重複段落問題**：本站正文以 `<p>` 段落，非多層 `<ul>/<ol>`。

---

*等候確認後，將依本計畫撰寫 `scripts/scrape_TW-OP.py` 並執行爬取。*

---

## 13. 實作調整紀錄（Mirriam 整合端）

1. **腳本命名統一**：依專案既有慣例命名為 `scripts/scrape_op.py`（輸出檔維持 `data/raw/TW-OP.json`）。
2. **分頁機制修正**：實測 `GET /Page/35?detailno=2` 仍回傳第 1 頁；第 2 頁起須改走 `POST https://english.president.gov.tw/WebAPI/News/List`（帶 `lang=en`、`country=EN`、`tag=Page`、`no=35`、`detailno={N}` 與 `Referer`/`Origin`/`X-Requested-With`）。
3. **強制 UTF-8 解碼**：站方未於 HTTP `Content-Type` header 宣告 `charset=utf-8`，若直接讀取 `requests.Response.text` 會誤以 ISO-8859-1 解碼造成中文與法文變音符號亂碼，已全面強制設為 `utf-8` 並以 `resp.content` 解析。
4. **防 Ban 慢速模式**：全程採用單執行緒循序請求，每次請求前隨機延遲 `1.0–2.0` 秒，若遇 `403` / `429` 僅退避 15 秒重試一次即停止，避免觸發政府網站速率封鎖。
