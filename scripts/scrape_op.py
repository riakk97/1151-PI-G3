#!/usr/bin/env python3
"""Scrape the latest 50 bilingual press releases from TW-OP (Office of the President)."""

from __future__ import annotations

import json
import random
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

EN_BASE = "https://english.president.gov.tw"
ZH_BASE = "https://www.president.gov.tw"
LIST_PAGE_URL = f"{EN_BASE}/Page/35"
LIST_API_URL = f"{EN_BASE}/WebAPI/News/List"

TARGET_COUNT = 50
MAX_PAGES = 15
DELAY_RANGE = (1.0, 2.0)
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "raw" / "TW-OP.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,zh-TW;q=0.8",
}

NOISE_SELECTORS = [
    "header",
    "footer",
    ".conShare",
    ".embedBox1",
    "#titleBar2",
    ".titleBar2",
    "#list2",
    ".conSlick1Js",
    "a.a11yBrick",
    "nav[aria-label]",
    ".breadcrumb",
    "script",
    "style",
]


class RateLimitBlockedError(RuntimeError):
    """Raised when the remote server repeatedly returns HTTP 403 or 429."""


def compute_en_ratio(text: str) -> float:
    """Return ratio of ASCII alphabetic chars among non-whitespace characters."""
    non_ws = [c for c in text if not c.isspace()]
    if not non_ws:
        return 1.0
    ascii_alpha = sum(1 for c in non_ws if c.isascii() and c.isalpha())
    return ascii_alpha / len(non_ws)


def normalize_date(raw_date: str) -> str:
    """Convert ISO or ROC (e.g. 115年11月20日) date strings to YYYY-MM-DD."""
    s = (raw_date or "").strip()
    m_iso = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m_iso:
        return f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
    m_roc = re.search(r"(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", s)
    if m_roc:
        year = int(m_roc.group(1)) + 1911
        return f"{year:04d}-{int(m_roc.group(2)):02d}-{int(m_roc.group(3)):02d}"
    return ""


def request_soup(
    session: requests.Session,
    method: str,
    url: str,
    *,
    data: dict[str, str] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> BeautifulSoup:
    """Perform a polite sequential HTTP request with forced UTF-8 decoding and block protection."""
    blocked_retried = False
    last_err: Exception | None = None

    for attempt in range(3):
        time.sleep(random.uniform(*DELAY_RANGE))
        try:
            if method == "POST":
                resp = session.post(url, data=data, headers=extra_headers, timeout=15)
            else:
                resp = session.get(url, headers=extra_headers, timeout=15)

            if resp.status_code in (403, 429):
                if not blocked_retried:
                    blocked_retried = True
                    print(f"[WARN] HTTP {resp.status_code} on {url}; sleeping 15s before single retry...", flush=True)
                    time.sleep(15.0)
                    continue
                raise RateLimitBlockedError(f"Blocked twice with HTTP {resp.status_code} on {url}")

            resp.raise_for_status()
            resp.encoding = "utf-8"
            return BeautifulSoup(resp.content, "lxml", from_encoding="utf-8")
        except RateLimitBlockedError:
            raise
        except Exception as exc:
            last_err = exc
            wait_s = 3 * (2**attempt)
            print(f"[WARN] Attempt {attempt + 1}/3 failed on {url}: {exc}; retrying in {wait_s}s...", flush=True)
            time.sleep(wait_s)

    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def extract_csrf_headers(soup: BeautifulSoup) -> dict[str, str]:
    """Extract optional CSRF header values if present on the listing page."""
    hdrs: dict[str, str] = {}
    c1 = soup.select_one("input[name='CustomerFieldName']")
    c2 = soup.select_one("input[name='CustomerFieldName2']")
    if c1:
        hdrs["CUSTOMER-CSRF-HEADER"] = c1.get("value", "")
    elif c2:
        hdrs["CUSTOMER-CSRF-HEADER2"] = c2.get("value", "")
    return hdrs


def parse_listing_cards(soup: BeautifulSoup) -> list[dict[str, str]]:
    """Parse listing cards from /Page/35 or /WebAPI/News/List HTML."""
    cards: list[dict[str, str]] = []
    for card in soup.select(".listI"):
        a_more = card.select_one("a.moreBtn[href]")
        if not a_more:
            continue
        en_url = urljoin(EN_BASE, a_more["href"].strip())
        a_zh = card.select_one(".btnBar a.btn5[href]")
        zh_url = urljoin(ZH_BASE, a_zh["href"].strip()) if a_zh else ""
        date_el = card.select_one(".date span")
        card_date = normalize_date(date_el.get_text(" ", strip=True)) if date_el else ""
        cards.append({"en_url": en_url, "zh_url": zh_url, "card_date": card_date})
    return cards


def extract_article_fields(soup: BeautifulSoup, is_en: bool) -> dict[str, str]:
    """Strip boilerplate and extract title, date, and cleaned paragraphs from a detail page."""
    for sel in NOISE_SELECTORS:
        for el in soup.select(sel):
            el.decompose()

    t_el = soup.select_one(".pageTitle1")
    title = re.sub(r"\s+", " ", t_el.get_text(" ", strip=True).replace("\xa0", " ")).strip() if t_el else ""

    d_el = soup.select_one(".pageDate1 span.date")
    date_str = normalize_date(d_el.get_text(" ", strip=True)) if d_el else ""

    lang_href = ""
    lang_el = soup.select_one(".langBar1 a.btn5[href]")
    if lang_el:
        lang_href = lang_el["href"].strip()

    art_el = soup.select_one(".article1")
    paras: list[str] = []
    if art_el is not None:
        p_tags = [p for p in art_el.find_all("p") if not p.find("p")]
        if p_tags:
            for p in p_tags:
                txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True).replace("\xa0", " ")).strip()
                if txt:
                    paras.append(txt)
        else:
            raw_txt = art_el.get_text("\n", strip=True).replace("\xa0", " ")
            for line in raw_txt.splitlines():
                line = re.sub(r"\s+", " ", line).strip()
                if line:
                    paras.append(line)

    # Strip trailing (E) / （E） marker if present
    while paras and re.fullmatch(r"[\s（(]?[Ee][\s）).]?$", paras[-1]):
        paras.pop()

    # Strip pure opening date line if present
    if paras and is_en and re.fullmatch(
        r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}",
        paras[0],
        re.IGNORECASE,
    ):
        paras.pop(0)
    elif paras and not is_en and re.fullmatch(r"(?:中華民國\s*)?\d{2,3}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日", paras[0]):
        paras.pop(0)

    return {
        "title": title,
        "date": date_str,
        "text": "\n\n".join(paras),
        "lang_href": lang_href,
    }


def is_valid_zh_news_url(url: str) -> bool:
    return url.startswith(("http://", "https://")) and "/NEWS/" in url


def has_invalid_null(record: dict[str, Any]) -> bool:
    for v in record.values():
        if v is None or (isinstance(v, str) and v.strip() in ("None", "null")):
            return True
    return False


def main() -> None:
    t0 = time.time()
    session = requests.Session()
    session.headers.update(HEADERS)

    excluded: Counter[str] = Counter()
    seen_en_urls: set[str] = set()
    valid_raw: list[dict[str, Any]] = []
    csrf_hdrs: dict[str, str] = {}

    for page in range(1, MAX_PAGES + 1):
        if len(valid_raw) >= TARGET_COUNT:
            break

        if page == 1:
            list_soup = request_soup(session, "GET", LIST_PAGE_URL)
            csrf_hdrs = extract_csrf_headers(list_soup)
        else:
            api_headers = {
                "Referer": LIST_PAGE_URL,
                "Origin": EN_BASE,
                "X-Requested-With": "XMLHttpRequest",
                **csrf_hdrs,
            }
            payload = {
                "sdate": "",
                "edate": "",
                "searchby": "",
                "lang": "en",
                "country": "EN",
                "detailno": str(page),
                "tag": "Page",
                "no": "35",
                "dno": "",
                "dtitle": "",
            }
            list_soup = request_soup(session, "POST", LIST_API_URL, data=payload, extra_headers=api_headers)

        cards = parse_listing_cards(list_soup)
        print(f"Page {page}: {len(cards)} cards fetched (collected={len(valid_raw)}/{TARGET_COUNT})", flush=True)
        if not cards:
            break

        for card in cards:
            if len(valid_raw) >= TARGET_COUNT:
                break

            en_url = card["en_url"]
            if en_url in seen_en_urls:
                excluded["duplicate_en_url"] += 1
                continue
            seen_en_urls.add(en_url)

            zh_url = card["zh_url"]
            en_soup = request_soup(session, "GET", en_url)
            en_info = extract_article_fields(en_soup, is_en=True)

            if not is_valid_zh_news_url(zh_url) and en_info["lang_href"]:
                cand = urljoin(ZH_BASE, en_info["lang_href"])
                if is_valid_zh_news_url(cand):
                    zh_url = cand

            if not is_valid_zh_news_url(zh_url):
                excluded["no_zh_link"] += 1
                continue

            zh_soup = request_soup(session, "GET", zh_url)
            zh_info = extract_article_fields(zh_soup, is_en=False)

            date_val = en_info["date"] or card["card_date"] or zh_info["date"]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_val):
                excluded["bad_date"] += 1
                continue
            if not en_info["title"] or not zh_info["title"]:
                excluded["empty_title"] += 1
                continue
            if not en_info["text"] or not zh_info["text"]:
                excluded["empty_text"] += 1
                continue
            if compute_en_ratio(zh_info["text"]) >= 0.90:
                excluded["zh_ascii_ge_90pct"] += 1
                continue

            rec = {
                "doc_id": "",
                "source_org": "TW-OP",
                "doc_type": "press_release",
                "date": date_val,
                "url": en_url,
                "title_en": en_info["title"],
                "title_zh": zh_info["title"],
                "text_en": en_info["text"],
                "text_zh": zh_info["text"],
            }
            if has_invalid_null(rec):
                excluded["null_field"] += 1
                continue

            valid_raw.append(rec)

    # Assign unique doc_id per date
    date_seq: dict[str, int] = defaultdict(int)
    seen_ids: set[str] = set()
    for rec in valid_raw:
        d_compact = rec["date"].replace("-", "")
        date_seq[d_compact] += 1
        doc_id = f"TW-OP_PR_{d_compact}_{date_seq[d_compact]:03d}"
        assert doc_id not in seen_ids, f"Duplicate doc_id generated: {doc_id}"
        seen_ids.add(doc_id)
        rec["doc_id"] = doc_id

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(valid_raw, ensure_ascii=False, indent=2), encoding="utf-8")

    elapsed = time.time() - t0
    print("\n=== TW-OP 爬取完成摘要 ===", flush=True)
    print(f"實際收錄篇數: {len(valid_raw)}", flush=True)
    print(f"排除統計: {dict(excluded)} (共 {sum(excluded.values())} 篇)", flush=True)
    print(f"總耗時: {elapsed:.1f}s", flush=True)
    print(f"輸出檔案: {OUT_PATH}", flush=True)

    for idx in (0, min(1, len(valid_raw) - 1)):
        if idx < len(valid_raw):
            s = valid_raw[idx]
            print(f"\n--- 抽樣 #{idx + 1}: {s['doc_id']} ({s['date']}) ---", flush=True)
            print(f"url: {s['url']}", flush=True)
            print(f"title_en: {s['title_en']}", flush=True)
            print(f"title_zh: {s['title_zh']}", flush=True)
            print(f"text_en[:180]: {s['text_en'][:180]}", flush=True)
            print(f"text_zh[:180]: {s['text_zh'][:180]}", flush=True)


if __name__ == "__main__":
    main()
