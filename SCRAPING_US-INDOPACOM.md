# SCRAPING_US-INDOPACOM.md — 爬蟲分析與實作紀錄

**目標機構**：美國印太司令部（U.S. Indo-Pacific Command / U.S. Pacific Command）官方新聞稿  
**軌道類型**：軌道 B（西方盟友英文單語參照）  
**機構代碼**：`US-INDOPACOM`  
**分析日期**：2026-11-29  
**分析人員**：Mirriam（整合）＋ Browser-subagent 實測  

---

## 1. 網站總覽與 50 篇收錄範圍

| 項目 | 規格 |
|---|---|
| 主網域 | `https://www.pacom.mil` |
| CMS 平台 | DNN（DotNetNuke）`ArticleCS` 模組（與 `defense.gov` 同架構） |
| 主要新聞稿專區 | `https://www.pacom.mil/Media/Press-Releases-and-Readouts/` |
| 專區總篇數與分頁 | 每頁 10 篇，共 **5 頁、41 篇**（`?Page=1` 至 `?Page=5`，2026-04-19 至 2026-11-20） |
| 補充新聞專區 | `https://www.pacom.mil/Media/News/`（與 Press Releases 共用同一套 CMS 與內文模板） |
| 官方 RSS 端點（Press Releases） | `https://www.pacom.mil/DesktopModules/ArticleCS/RSS.ashx?ContentType=2&Site=639&max=60`（回傳全部 41 篇） |
| 官方 RSS 端點（News） | `https://www.pacom.mil/DesktopModules/ArticleCS/RSS.ashx?ContentType=1&Site=639&max=60`（與 `ContentType=2` 零重複） |

### 補足 50 篇策略
- Press Releases & Readouts 專區全站僅有 **41 篇**新聞稿；為滿足第一層來源「最新 50 篇新聞稿」之小組共識，策略如下：
  1. 優先收錄 `ContentType=2`（Press Releases & Readouts）**全部 41 篇**。
  2. 從同網域同模板之 `ContentType=1`（`https://www.pacom.mil/Media/News/`）依最新發佈時間順序補足不重複新聞稿 **9 篇**（抓取前 14 篇作為緩衝，清理驗證後取合計 **50 篇**），排除跨網域連結並以 Article ID 去重。
  3. 統一將 `source_org` 標記為 `US-INDOPACOM`、`doc_type` 標記為 `press_release`，並依西元發佈日期由新到舊排序。

---

## 2. Akamai EdgeSuite 防護實測與兩段式抓取策略

| 存取方式 | RSS (`ArticleCS/RSS.ashx`) | 列表／詳情頁 HTML | 說明 |
|---|---|---|---|
| Python `requests` / `curl` | **200 OK** | **403 Access Denied**（`errors.edgesuite.net`） | Akamai EdgeSuite 對非瀏覽器 TLS/HTTP 指紋阻擋 HTML 頁 |
| Chrome `--headless=new --dump-dom` | — | **403 Access Denied** | Headless Chrome 特徵同樣遭 EdgeSuite 阻擋 |
| 內建非 Headless Webview 瀏覽器 | — | **200 OK** | 無 CAPTCHA、無登入彈窗、無 Cookie Banner，可正常瀏覽 |

> **嚴格遵守合規原則**：絕不嘗試繞過任何驗證碼或反爬挑戰；因官方公開 `ArticleCS/RSS.ashx` 可直接取得完整文章清單與連結，而詳情頁在正常瀏覽器下均為 `200 OK` 且無任何驗證門檻，故採「**RSS 探索候選清單 ＋ 瀏覽器單執行緒慢速（1.0–1.3s 間隔）循序擷取全文**」策略。

---

## 3. 詳情頁 HTML 結構與 CSS Selectors

詳情頁位於 DNN `DnnModule-ArticleCSViewArticle` 模組：

```text
div.adetail.abanner.no-abanner-mobile.aframe[itemtype="http://schema.org/NewsArticle"]
  ├── h1.maintitle.press-briefing__title     ← 文章英文標題（title_en）
  ├── div.press-briefing__date               ← 發佈日期（如 "20 November 2026"）
  ├── h2.author                              ← 記者／作者署名（部分 News 文章有，不併入正文）
  ├── div.press-briefing__summary            ← 導言與電頭段（如 "JAKARTA, Indonesia — ..."），位於正文容器外；部分簡短聲明無此欄
  ├── div.press-briefing-columns
  │     └── div.acontent-container           ← 正文主要容器
  │           ├── p / h2 / h3 / ul / ol / li ← 內文段落（部分文章將多段包在同一 <p> 內以 \n\n 分隔）
  │           └── div.media-inline.navy2-slideshow  ← 【排除】圖片輪播、圖說與按鈕
  └── div.aside-container-mobile > aside     ← 【排除】社群分享（ul.actions）、RSS、Tags
```

### 結構特殊性（實測觀察）
1. **導言外移**：`div.press-briefing__summary` 位於 `.acontent-container` 之外的上方區塊，部分文章（如 `4599610` DPRK 聲明）全文只放在 `div.press-briefing__summary`，而 `.acontent-container` 為空；另有部分文章（如 `4655417`、`4641011`）無 `.press-briefing__summary`，全文都在 `.acontent-container`。因此必須將兩者合併。
2. **單 `<p>` 多段落**：部分文章（如 `4648568`、`4623728`、`4586166`、`4562179`）將整篇多段正文包在單一 `<p>` 內、以 `\n\n` 分隔，清理時須依空行重新拆分為獨立段落。
3. **文末重複 Quick Facts**：部分文章（如 `4509376`、`4509235`、`4479585`）在 `.acontent-container` 結尾包含 `Quick Facts` 小標與重複一次導言文字，須偵測移除以避免重複語料。
4. **新聞稿結尾符**：部分文章文末附有新聞稿傳統結束標記 `-30-` 或 `###`，須過濾移除。

---

## 4. 雜訊清理與去重規則

1. **HTML 解析階段排除選擇器**：
   - `.media-inline`、`.navy2-slideshow`、`aside`、`.aside-container-mobile`、`figure`、`figcaption`、`.bio-mobile-img`、`.actions`、`nav`、`button`、`script`、`style`、`noscript`、`iframe`。
2. **巢狀清單防重複擷取**：
   - 解析原始 HTML 時，比照 `scripts/scrape_nato.py` 採用 `inline_text_excluding_lists()` 處理 `<ul>`/`<ol>`/`<li>`；透過瀏覽器 Locator 擷取時亦排除 `.media-inline` 與 `.navy2-slideshow` 內之元素。
3. **文字正規化與結構過濾**：
   - 將 `\xa0`（NBSP）轉為一般空白，壓縮行內連續空白並保留段落間 `\n\n` 分隔。
   - 依序合併 `summary` 與 `paragraphs`，若遇相鄰完全重複的段落則去重。
   - 移除純結尾標記（`-30-`、`###`）、輪播計數殘留（如 `1 of 4`）以及文末 `Quick Facts` 及其後與 `summary` 相同之重複段落。
   - 若出現 `"Access Denied"` 或 `"edgesuite.net"` 字樣則立即排除並報錯。

---

## 5. 輸出 Schema 與品質自檢規範

- **輸出路徑**：`data/raw/US-INDOPACOM.json`（UTF-8、`ensure_ascii=False, indent=2` 的 JSON Array）
- **9 欄統一規格**：
  - `doc_id`：`US-INDOPACOM_PR_YYYYMMDD_NNN`（同日依序 `001`、`002`…，保證唯一不重複）
  - `source_org`：`"US-INDOPACOM"`
  - `doc_type`：`"press_release"`
  - `date`：西元 `YYYY-MM-DD`（轉換 `"20 November 2026"` 或 RSS `pubDate`）
  - `url`：完整 `https://www.pacom.mil/...` 原文連結
  - `title_en`：英文標題（非空）
  - `title_zh`：`""`（純英文單語來源，禁止填 `null`）
  - `text_en`：清理後英文內文（段落間以 `\n\n` 分隔，非空）
  - `text_zh`：`""`（純英文單語來源，禁止填 `null`）
- **品質自檢**：
  - 全數欄位不得出現 `None`、`"None"` 或 `"null"`。
  - 確認 `date` 符合 `^\d{4}-\d{2}-\d{2}$`、`url` 以 `https://` 開頭。
  - 確認 `title_zh == ""`、`text_zh == ""`、`text_en` 無輪播圖說、無登入彈窗與巢狀重複段落。
