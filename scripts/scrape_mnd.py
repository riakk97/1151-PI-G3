#!/usr/bin/env python3
"""
中華民國國防部（TW-MND）最新 50 篇中英文平行新聞稿爬蟲（軌道 A）

交付規格：
- 輸出檔案：data/raw/TW-MND.json（UTF-8, ensure_ascii=False, indent=2）
- 9 欄統一 Schema：doc_id, source_org, doc_type, date, url, title_en, title_zh, text_en, text_zh
- 單執行緒、單一 requests.Session()、每次請求前隨機延遲 1.0–1.5 秒、timeout=20
- 末尾內建 5 項自動化品質自檢與抽樣輸出
"""

from __future__ import annotations

import json
import random
import re
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

try:
    import lxml.etree  # noqa: F401
    BS4_PARSER = "lxml"
except Exception:
    BS4_PARSER = "html.parser"

# Windows 終端機強制 UTF-8 輸出，避免印出中文時發生編碼錯誤
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_URL = "https://www.mnd.gov.tw/"
EN_LIST_URL_TMPL = "https://www.mnd.gov.tw/en/news/PressReleaseList/{page}"
ZH_LIST_URL_TMPL = "https://www.mnd.gov.tw/news/pressreleaselist/{page}"

TARGET_COUNT = 50
MAX_EN_PAGES = 25
MAX_ZH_PAGES = 50
ZH_LOOKBACK_DAYS = 14

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
}

MONTH_MAP = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

# 英文時間戳：Time: 1650 hours, November 21, 2026（亦相容 21 November 2026）
EN_TS_RE_1 = re.compile(
    r"Time\s*[:：]\s*(\d{3,4})\s*hours?,?\s*([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})",
    re.IGNORECASE,
)
EN_TS_RE_2 = re.compile(
    r"Time\s*[:：]\s*(\d{3,4})\s*hours?,?\s*(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\.?,?\s*(\d{4})",
    re.IGNORECASE,
)

# 中文時間戳：時間：115年11月21日1650時 / 日期：115 年 11 月 3 日 1410時
ZH_TS_RE_1 = re.compile(
    r"(?:時間|日期)\s*[:：]\s*(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(\d{3,4})\s*時"
)
ZH_TS_RE_2 = re.compile(
    r"(?:時間|日期)\s*[:：]\s*(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(\d{1,2})\s*[:：時]\s*(\d{2})\s*分?"
)

# 雜訊 DOM 選擇器
NOISE_SELECTORS = [
    "header",
    "footer",
    "nav.breadcrumb",
    "div.page-share-fixed",
    "div.share-mobile-container",
    "div.downloadsection",
    "div.keyword",
    "script",
    "style",
    "noscript",
    "iframe",
]

# 開頭制式標頭（英文）
EN_HEADER_PATTERNS = [
    re.compile(r"^Ministry\s+of\s+National\s+Defense(?:\s+Press\s+Release)?\.?$", re.IGNORECASE),
    re.compile(
        r"^(?:ROC\s+)?(?:Army|Navy|Air\s+Force|Military\s+Police|Reserve|"
        r"Information,\s*Communications\s+and\s+Electronic\s+Force)\s+Command\s+Press\s+Release\.?$",
        re.IGNORECASE,
    ),
    re.compile(r"^Press\s+Release\.?$", re.IGNORECASE),
    re.compile(r"^Time\s*[:：]\s*\d{3,4}\s*hours?.*$", re.IGNORECASE),
    re.compile(r"^Date\s*[:：].*$", re.IGNORECASE),
    re.compile(r"^[A-Za-z]+\.?\s+\d{1,2},?\s*\d{4}$"),
    re.compile(r"^\d{4}[./-]\d{1,2}[./-]\d{1,2}$"),
]

# 開頭制式標頭（中文）
ZH_HEADER_PATTERNS = [
    re.compile(
        r"^(?:中華民國)?(?:國防部|[陸海空]軍司令部|憲兵指揮部|後備指揮部|"
        r"資通電軍指揮部|國防部[^，。]{0,18})\s*(?:新聞稿|新聞澄清|新聞發布|新聞參考資料)\s*$"
    ),
    re.compile(r"^(?:新聞稿|新聞澄清|新聞參考資料)\s*$"),
    re.compile(r"^(?:時間|日期)\s*[:：].*$"),
    re.compile(r"^\d{2,3}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日(?:\s*\d{3,4}\s*時)?$"),
]

# 圖說與文末雜訊
CAPTION_PATTERNS = [
    re.compile(r"^圖說[一二三四五六七八九十百ㄧ\d]*\s*[:：]"),
    re.compile(r"^(?:Photo|Caption|Picture|Figure)\s*\d*\s*[:：]", re.IGNORECASE),
    re.compile(r"^[\s（(]?[Ee][\s）).]?$"),
]

DATE_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EN_ID_RE = re.compile(r"/PressRelease/(\d+)", re.IGNORECASE)
ZH_ID_RE = re.compile(r"/pressrelease/(\d+)", re.IGNORECASE)


class PoliteClient:
    """單一 requests.Session()、單執行緒、禮貌防 Ban 客戶端。"""

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.request_count = 0

    def get_soup(self, url: str) -> BeautifulSoup:
        retried_403_429 = False
        max_net_retries = 3

        for attempt in range(max_net_retries + 1):
            time.sleep(random.uniform(1.0, 1.5))
            self.request_count += 1
            try:
                resp = self.session.get(url, timeout=20)
            except requests.RequestException as exc:
                if attempt < max_net_retries:
                    backoff = 2 ** (attempt + 1)
                    print(f"  [WARN] 請求異常 ({exc})，{backoff}s 後重試 ({attempt + 1}/{max_net_retries}): {url}")
                    time.sleep(backoff)
                    continue
                raise RuntimeError(f"連續網路失敗，安全中止：{url} ({exc})") from exc

            if resp.status_code in (403, 429):
                if not retried_403_429:
                    retried_403_429 = True
                    print(f"  [WARN] 收到 HTTP {resp.status_code}，等待 15 秒後重試 1 次：{url}")
                    time.sleep(15)
                    # 重試一次（不計入網路異常次數）
                    self.request_count += 1
                    resp = self.session.get(url, timeout=20)
                    if resp.status_code == 200:
                        html = resp.content.decode("utf-8", errors="replace")
                        return BeautifulSoup(html, BS4_PARSER)
                raise RuntimeError(f"收到 HTTP {resp.status_code}，重試後仍失敗，安全中止：{url}")

            if resp.status_code >= 500:
                if attempt < max_net_retries:
                    backoff = 2 ** (attempt + 1)
                    print(f"  [WARN] 伺服器錯誤 HTTP {resp.status_code}，{backoff}s 後重試：{url}")
                    time.sleep(backoff)
                    continue
                raise RuntimeError(f"伺服器持續錯誤 HTTP {resp.status_code}，安全中止：{url}")

            if resp.status_code != 200:
                raise RuntimeError(f"非預期 HTTP {resp.status_code}：{url}")

            html = resp.content.decode("utf-8", errors="replace")
            return BeautifulSoup(html, BS4_PARSER)

        raise RuntimeError(f"超過重試上限，安全中止：{url}")


def normalize_inline(text: str) -> str:
    """正規化單行空白（移除 NBSP 與全形空白縮排，壓縮連續空白）。"""
    text = text.replace("\xa0", " ").replace("\u3000", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return text.strip()


def parse_en_list_date(raw: str) -> Optional[str]:
    m = re.search(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})", raw)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{y:04d}-{mo:02d}-{d:02d}"


def parse_zh_list_date(raw: str) -> Optional[str]:
    m = re.search(r"(\d{2,3})[./-](\d{1,2})[./-](\d{1,2})", raw)
    if not m:
        return None
    y = int(m.group(1)) + 1911
    mo, d = int(m.group(2)), int(m.group(3))
    return f"{y:04d}-{mo:02d}-{d:02d}"


def extract_en_timestamp(text: str) -> Optional[Tuple[str, str]]:
    """從英文摘要或正文抽取 (YYYY-MM-DD, HHMM)。"""
    cleaned = text.replace("\xa0", " ")
    m = EN_TS_RE_1.search(cleaned)
    if m:
        hhmm, mon_str, day_str, year_str = m.group(1), m.group(2), m.group(3), m.group(4)
        mon = MONTH_MAP.get(mon_str.lower())
        if mon:
            return f"{int(year_str):04d}-{mon:02d}-{int(day_str):02d}", hhmm.zfill(4)

    m2 = EN_TS_RE_2.search(cleaned)
    if m2:
        hhmm, day_str, mon_str, year_str = m2.group(1), m2.group(2), m2.group(3), m2.group(4)
        mon = MONTH_MAP.get(mon_str.lower())
        if mon:
            return f"{int(year_str):04d}-{mon:02d}-{int(day_str):02d}", hhmm.zfill(4)

    return None


def extract_zh_timestamp(text: str) -> Optional[Tuple[str, str]]:
    """從中文摘要或正文抽取 (YYYY-MM-DD, HHMM)，民國年自動 +1911。"""
    cleaned = text.replace("\xa0", " ").replace("\u3000", " ")
    m = ZH_TS_RE_1.search(cleaned)
    if m:
        year = int(m.group(1)) + 1911
        mon, day = int(m.group(2)), int(m.group(3))
        hhmm = m.group(4).zfill(4)
        return f"{year:04d}-{mon:02d}-{day:02d}", hhmm

    m2 = ZH_TS_RE_2.search(cleaned)
    if m2:
        year = int(m2.group(1)) + 1911
        mon, day = int(m2.group(2)), int(m2.group(3))
        hhmm = f"{int(m2.group(4)):02d}{int(m2.group(5)):02d}"
        return f"{year:04d}-{mon:02d}-{day:02d}", hhmm

    return None


def parse_list_page(soup: BeautifulSoup, lang: str) -> List[Dict]:
    """解析單頁列表頁卡片。"""
    cards = soup.select("div.pagewrap1 a.news_list")
    items: List[Dict] = []

    for card in cards:
        href = (card.get("href") or "").strip()
        if not href:
            continue
        full_url = urljoin(BASE_URL, href)

        date_el = card.select_one(".date-category-row .date")
        raw_date = normalize_inline(date_el.get_text(" ")) if date_el else ""
        card_date = parse_en_list_date(raw_date) if lang == "en" else parse_zh_list_date(raw_date)

        if lang == "en":
            title_el = card.select_one(".title-column h2.title") or card.select_one(".title-column .title")
            id_m = EN_ID_RE.search(full_url)
        else:
            title_el = card.select_one(".title-column div.title") or card.select_one(".title-column .title")
            id_m = ZH_ID_RE.search(full_url)

        title = normalize_inline(title_el.get_text(" ")) if title_el else ""
        abs_el = card.select_one(".title-column p.content")
        abstract = abs_el.get_text("\n") if abs_el else ""
        ts = extract_en_timestamp(abstract) if lang == "en" else extract_zh_timestamp(abstract)

        items.append({
            "id": int(id_m.group(1)) if id_m else 0,
            "url": full_url,
            "card_date": card_date,
            "title": title,
            "abstract": abstract,
            "ts": ts,
        })

    return items


def extract_paragraphs_from_maincontent(mc: Tag) -> List[str]:
    """
    從 div.maincontent 擷取獨立段落：
    - 記錄圖片檔名並移除含圖片且附帶短圖說的 <p>（解決無「圖說：」前綴之圖說殘留）
    - 將所有 <br> 轉為換行符 \n（解決中文多段塞在同一 <p> 的陷阱）
    - 在區塊元素結尾補上 \n，統一拆行並清理空白
    """
    img_filenames: List[str] = []
    for img in mc.find_all("img"):
        src = unquote(img.get("src") or "")
        if src:
            fname = src.rsplit("/", 1)[-1]
            if fname:
                img_filenames.append(fname)

    # 若整個 <p> 內含 <img> 且附帶短文字（< 80 字），視為內嵌圖說一併移除
    for p in list(mc.find_all("p")):
        if p.find("img"):
            p_txt = normalize_inline(p.get_text(" "))
            if len(p_txt) < 80:
                p.decompose()

    for img in mc.find_all("img"):
        img.decompose()
    for br in mc.find_all("br"):
        br.replace_with(NavigableString("\n"))

    block_tags = ("p", "div", "li", "tr", "blockquote", "h2", "h3", "h4", "h5", "h6")
    for tag in mc.find_all(block_tags):
        tag.insert_before(NavigableString("\n"))
        tag.insert_after(NavigableString("\n"))

    raw_text = mc.get_text()
    paragraphs: List[str] = []
    for line in raw_text.splitlines():
        cleaned = normalize_inline(line)
        if not cleaned:
            continue
        # 若短段落（< 80 字）文字直接與該篇圖片檔名一致，視為無前綴圖說予以排除
        if 8 <= len(cleaned) < 80 and any(cleaned in fn for fn in img_filenames):
            continue
        paragraphs.append(cleaned)
    return paragraphs


def is_header_paragraph(para: str, lang: str) -> bool:
    patterns = EN_HEADER_PATTERNS if lang == "en" else ZH_HEADER_PATTERNS
    return any(p.match(para) for p in patterns)


def strip_inline_header_prefix(para: str, lang: str) -> str:
    """若首段時間戳未與內文換行分隔，移除行首的時間戳前綴。"""
    if lang == "en":
        for pat in (EN_TS_RE_1, EN_TS_RE_2):
            m = pat.match(para)
            if m:
                rest = para[m.end():].lstrip(" :：-–—")
                return rest.strip()
    else:
        for pat in (ZH_TS_RE_1, ZH_TS_RE_2):
            m = pat.match(para)
            if m:
                rest = para[m.end():].lstrip(" :：-–—")
                return rest.strip()
    return para


def clean_paragraphs(paragraphs: List[str], lang: str) -> str:
    """移除開頭制式標頭、圖說與文末雜訊，以 \\n\\n 合併段落。"""
    paras = list(paragraphs)

    # 1. 移除開頭制式抬頭與時間行
    while paras and is_header_paragraph(paras[0], lang):
        paras.pop(0)

    # 若首段開頭仍黏著時間戳前綴，切除前綴
    if paras:
        stripped = strip_inline_header_prefix(paras[0], lang)
        if not stripped:
            paras.pop(0)
        else:
            paras[0] = stripped

    # 2. 過濾圖說與 (E) 雜訊段
    filtered: List[str] = []
    for p in paras:
        if any(pat.match(p) for pat in CAPTION_PATTERNS):
            continue
        filtered.append(p)

    return "\n\n".join(filtered)


def parse_detail_page(soup: BeautifulSoup, lang: str) -> Dict:
    """解析詳情頁，回傳 title、body_ts、text。"""
    # 先移除雜訊 DOM
    for sel in NOISE_SELECTORS:
        for node in soup.select(sel):
            node.decompose()

    if lang == "en":
        title_el = (
            soup.select_one("div.insidepage-title h1.title.headline-h1")
            or soup.select_one("div.insidepage-title h1")
        )
    else:
        # 中文詳情頁 h1 是空白 Logo，嚴禁抓 h1
        title_el = (
            soup.select_one("div.insidepage-title h2.title.headline-h2")
            or soup.select_one("div.insidepage-title h2")
        )

    title = normalize_inline(title_el.get_text(" ")) if title_el else ""

    mc = soup.select_one("div.maincontent")
    if not mc:
        return {"title": title, "body_ts": None, "text": ""}

    raw_paragraphs = extract_paragraphs_from_maincontent(mc)
    raw_joined = "\n".join(raw_paragraphs[:5])
    body_ts = extract_en_timestamp(raw_joined) if lang == "en" else extract_zh_timestamp(raw_joined)
    cleaned_text = clean_paragraphs(raw_paragraphs, lang)

    return {
        "title": title,
        "body_ts": body_ts,
        "text": cleaned_text,
    }


def ascii_letter_ratio(text: str) -> float:
    """計算 ASCII 英文字母佔非空白字元之比例。"""
    non_space = re.sub(r"\s", "", text)
    if not non_space:
        return 1.0
    ascii_letters = sum(1 for ch in non_space if ch.isascii() and ch.isalpha())
    return ascii_letters / len(non_space)


def iso_to_date(date_str: str) -> date:
    y, m, d = date_str.split("-")
    return date(int(y), int(m), int(d))


def run_quality_checks(records: List[Dict]) -> None:
    """執行交付前必須通過的 5 項自動化品質自檢。"""
    print("\n" + "=" * 72)
    print("執行自動化品質自檢（5 項檢核）")
    print("=" * 72)

    # 1. 總篇數精準等於 50，且 doc_id 與 url 全數唯一
    assert len(records) == TARGET_COUNT, f"總篇數應為 {TARGET_COUNT}，實際為 {len(records)}"
    doc_ids = [r["doc_id"] for r in records]
    urls = [r["url"] for r in records]
    assert len(set(doc_ids)) == TARGET_COUNT, "doc_id 存在重複！"
    assert len(set(urls)) == TARGET_COUNT, "url 存在重複！"
    print(f"[PASS 1/5] 總篇數精準等於 {TARGET_COUNT} 篇，doc_id 與 url 全數唯一。")

    # 2. 所有 9 欄位皆為非空字串，無 None / "None" / "null"
    required_fields = [
        "doc_id", "source_org", "doc_type", "date", "url",
        "title_en", "title_zh", "text_en", "text_zh",
    ]
    for i, r in enumerate(records, start=1):
        assert list(r.keys()) == required_fields, f"第 {i} 筆欄位結構不符：{list(r.keys())}"
        for k in required_fields:
            v = r[k]
            assert isinstance(v, str), f"第 {i} 筆 {k} 非字串：{type(v)}"
            assert v.strip() != "", f"第 {i} 筆 {k} 為空字串！"
            assert v.strip() not in ("None", "null", "NULL"), f"第 {i} 筆 {k} 出現非法空值字串：{v}"
        assert r["source_org"] == "TW-MND", f"第 {i} 筆 source_org 錯誤：{r['source_org']}"
        assert r["doc_type"] == "press_release", f"第 {i} 筆 doc_type 錯誤：{r['doc_type']}"
    print("[PASS 2/5] 所有 9 欄位皆為非空字串，無 None / 'None' / 'null'。")

    # 3. date 格式與 url 前綴
    for i, r in enumerate(records, start=1):
        assert DATE_ISO_RE.match(r["date"]), f"第 {i} 筆 date 格式不符：{r['date']}"
        assert r["url"].startswith("https://www.mnd.gov.tw/en/"), f"第 {i} 筆 url 前綴不符：{r['url']}"
    print("[PASS 3/5] 所有 date 符合 ^\\d{4}-\\d{2}-\\d{2}$，url 皆以 https://www.mnd.gov.tw/en/ 開頭。")

    # 4. 雙語純度檢核（text_zh ASCII 比例 < 0.90）
    max_ratio = 0.0
    for i, r in enumerate(records, start=1):
        ratio = ascii_letter_ratio(r["text_zh"])
        max_ratio = max(max_ratio, ratio)
        assert ratio < 0.90, f"第 {i} 筆 ({r['doc_id']}) text_zh ASCII 比例過高：{ratio:.3f}"
    print(f"[PASS 4/5] 雙語純度檢核通過（所有篇 text_zh ASCII 比例最高為 {max_ratio:.3f} < 0.90）。")

    # 5. 抽樣印出前 3 篇與最後 2 篇供人工確認
    print("[PASS 5/5] 抽樣印出前 3 篇與最後 2 篇供人工複核：\n")
    sample_indices = [0, 1, 2, len(records) - 2, len(records) - 1]
    for idx in sample_indices:
        r = records[idx]
        en_paras = len(r["text_en"].split("\n\n"))
        zh_paras = len(r["text_zh"].split("\n\n"))
        print(f"--- 樣本 #{idx + 1}: {r['doc_id']} | date={r['date']} | url={r['url']} ---")
        print(f"  title_en : {r['title_en']}")
        print(f"  title_zh : {r['title_zh']}")
        print(f"  text_en ({en_paras} 段) : {r['text_en'][:120]}...")
        print(f"  text_zh ({zh_paras} 段) : {r['text_zh'][:120]}...")
        print(f"  text_zh 末 60 字 : ...{r['text_zh'][-60:]}\n")


def main() -> None:
    start_time = time.time()
    project_root = Path(__file__).resolve().parent.parent
    out_path = project_root / "data" / "raw" / "TW-MND.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    client = PoliteClient()

    # 中文列表索引與快取
    zh_page_loaded = 0
    zh_oldest_date: Optional[date] = None
    zh_by_ts: Dict[Tuple[str, str], List[Dict]] = defaultdict(list)
    zh_used_urls = set()

    def ensure_zh_loaded_until(target_date_str: str) -> None:
        nonlocal zh_page_loaded, zh_oldest_date
        cutoff = iso_to_date(target_date_str) - timedelta(days=ZH_LOOKBACK_DAYS)
        while zh_page_loaded < MAX_ZH_PAGES and (zh_oldest_date is None or zh_oldest_date >= cutoff):
            zh_page_loaded += 1
            zh_url = ZH_LIST_URL_TMPL.format(page=zh_page_loaded)
            print(f"[ZH 列表] 抓取第 {zh_page_loaded} 頁：{zh_url}")
            soup = client.get_soup(zh_url)
            items = parse_list_page(soup, "zh")
            if not items:
                break
            for it in items:
                if it["ts"]:
                    zh_by_ts[it["ts"]].append(it)
                if it["card_date"]:
                    d = iso_to_date(it["card_date"])
                    if zh_oldest_date is None or d < zh_oldest_date:
                        zh_oldest_date = d

    collected: List[Dict] = []
    seen_en_urls = set()
    excluded_reasons: Dict[str, int] = defaultdict(int)
    excluded_logs: List[str] = []

    en_page = 0
    while len(collected) < TARGET_COUNT and en_page < MAX_EN_PAGES:
        en_page += 1
        en_list_url = EN_LIST_URL_TMPL.format(page=en_page)
        print(f"\n[EN 列表] 抓取第 {en_page} 頁：{en_list_url}")
        en_soup = client.get_soup(en_list_url)
        en_items = parse_list_page(en_soup, "en")
        if not en_items:
            print("  [WARN] 英文列表已無資料，提前結束。")
            break

        # 決定本頁最舊日期，確保中文列表已載入足夠深度
        page_dates = []
        for it in en_items:
            if it["ts"]:
                page_dates.append(it["ts"][0])
            elif it["card_date"]:
                page_dates.append(it["card_date"])
        if page_dates:
            ensure_zh_loaded_until(min(page_dates))

        for en_item in en_items:
            if en_item["url"] in seen_en_urls:
                continue
            seen_en_urls.add(en_item["url"])

            en_ts = en_item["ts"]
            en_detail_cache: Optional[Dict] = None

            # 若英文摘要無時間戳，查閱詳情頁確認是否有正文時間戳
            if not en_ts:
                print(f"  [EN 補查] 摘要無時間戳，抓取詳情頁檢查：{en_item['url']}")
                d_soup = client.get_soup(en_item["url"])
                en_detail_cache = parse_detail_page(d_soup, "en")
                en_ts = en_detail_cache["body_ts"]
                if en_ts:
                    ensure_zh_loaded_until(en_ts[0])

            if not en_ts:
                reason = "英文篇缺少時間戳（嚴格配對跳過）"
                excluded_reasons[reason] += 1
                excluded_logs.append(f"{en_item['url']} -> {reason}")
                continue

            # 確保中文列表已涵蓋此正文時間戳日期
            ensure_zh_loaded_until(en_ts[0])

            candidates = [c for c in zh_by_ts.get(en_ts, []) if c["url"] not in zh_used_urls]
            if len(candidates) == 0:
                reason = f"中文列表無相符時間戳 {en_ts}"
                excluded_reasons[reason] += 1
                excluded_logs.append(f"{en_item['url']} ({en_ts}) -> 無相符中文時間戳")
                continue
            if len(candidates) > 1:
                reason = "同時間戳存在多筆中文候選（避免錯配跳過）"
                excluded_reasons[reason] += 1
                excluded_logs.append(f"{en_item['url']} ({en_ts}) -> 多筆候選 ({len(candidates)})")
                continue

            zh_item = candidates[0]

            # 抓取英文詳情頁（若尚未快取）
            if en_detail_cache is None:
                en_d_soup = client.get_soup(en_item["url"])
                en_detail_cache = parse_detail_page(en_d_soup, "en")

            # 抓取中文詳情頁
            zh_d_soup = client.get_soup(zh_item["url"])
            zh_detail = parse_detail_page(zh_d_soup, "zh")

            # 二次驗證：詳情頁正文時間戳必須一致
            final_en_ts = en_detail_cache["body_ts"] or en_ts
            final_zh_ts = zh_detail["body_ts"] or zh_item["ts"]
            if final_en_ts != final_zh_ts:
                reason = "詳情頁中英時間戳二次驗證不一致"
                excluded_reasons[reason] += 1
                excluded_logs.append(
                    f"{en_item['url']} ({final_en_ts}) vs {zh_item['url']} ({final_zh_ts}) -> {reason}"
                )
                continue

            title_en = en_detail_cache["title"] or en_item["title"]
            title_zh = zh_detail["title"] or zh_item["title"]
            text_en = en_detail_cache["text"]
            text_zh = zh_detail["text"]
            pub_date = final_en_ts[0] if final_en_ts else en_item["card_date"]
            pub_hhmm = final_en_ts[1] if final_en_ts else "0000"

            # 單篇品質檢核
            if not (title_en and title_zh and text_en and text_zh and pub_date):
                reason = "標題、內文或日期為空"
                excluded_reasons[reason] += 1
                excluded_logs.append(f"{en_item['url']} -> {reason}")
                continue

            if ascii_letter_ratio(text_zh) >= 0.90:
                reason = "text_zh ASCII 比例 >= 90%"
                excluded_reasons[reason] += 1
                excluded_logs.append(f"{en_item['url']} -> {reason}")
                continue

            zh_used_urls.add(zh_item["url"])
            collected.append({
                "date": pub_date,
                "hhmm": pub_hhmm,
                "en_id": en_item["id"],
                "zh_id": zh_item["id"],
                "url": en_item["url"],
                "title_en": title_en,
                "title_zh": title_zh,
                "text_en": text_en,
                "text_zh": text_zh,
            })
            print(
                f"  [配對 #{len(collected):02d}] {pub_date} {pub_hhmm} | "
                f"EN {en_item['id']} <-> ZH {zh_item['id']} | {title_zh[:32]}"
            )

        # 跑完當前英文整頁後若已達 50 篇，結束抓取（避免因頁內微幅日期交錯漏掉較新文章）
        if len(collected) >= TARGET_COUNT:
            break

    if len(collected) < TARGET_COUNT:
        raise RuntimeError(f"僅成功配對 {len(collected)} 篇，未達目標 {TARGET_COUNT} 篇！")

    # 依發布日期與時間由新到舊排序，取最新 50 篇
    collected.sort(key=lambda x: (x["date"], x["hhmm"], x["en_id"]), reverse=True)
    top_50 = collected[:TARGET_COUNT]

    # 生成 doc_id（同日依序 001, 002...）並組裝最終 9 欄 Schema
    date_seq: Dict[str, int] = defaultdict(int)
    records: List[Dict] = []
    for item in top_50:
        d_str = item["date"]
        date_seq[d_str] += 1
        doc_id = f"TW-MND_PR_{d_str.replace('-', '')}_{date_seq[d_str]:03d}"
        records.append({
            "doc_id": doc_id,
            "source_org": "TW-MND",
            "doc_type": "press_release",
            "date": d_str,
            "url": item["url"],
            "title_en": item["title_en"],
            "title_zh": item["title_zh"],
            "text_en": item["text_en"],
            "text_zh": item["text_zh"],
        })

    # 寫入 JSON 檔案
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

    elapsed = time.time() - start_time
    total_excluded = sum(excluded_reasons.values())
    print("\n" + "=" * 72)
    print("爬取統計摘要")
    print("=" * 72)
    print(f"輸出檔案：{out_path}")
    print(f"實際收錄篇數：{len(records)} 篇（掃描 EN 列表 {en_page} 頁、ZH 列表 {zh_page_loaded} 頁）")
    print(f"配對過程中排除／跳過篇數：{total_excluded} 篇")
    for r_msg, cnt in excluded_reasons.items():
        print(f"  - {r_msg}: {cnt} 篇")
    print(f"總 HTTP 請求數：{client.request_count} 次")
    print(f"總耗時：{elapsed:.1f} 秒")
    print(f"日期涵蓋範圍：{records[-1]['date']} ～ {records[0]['date']}")

    # 執行 5 項自動化品質自檢
    run_quality_checks(records)


if __name__ == "__main__":
    main()
