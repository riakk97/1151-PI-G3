#!/usr/bin/env python3
"""Scrape the latest 50 bilingual press releases from TW-MOFA (EN + ZH)."""

from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

EN_BASE = "https://en.mofa.gov.tw/"
ZH_BASE = "https://www.mofa.gov.tw/"
EN_LIST_URL = "https://en.mofa.gov.tw/News.aspx?n=1329&sms=272&page={page}&PageSize=20"
ZH_LIST_URL = "https://www.mofa.gov.tw/News.aspx?n=96&sms=74&page={page}&PageSize=20"

TARGET_COUNT = 50
REQUEST_DELAY = 0.05
MAX_WORKERS = 4
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "raw" / "TW-MOFA.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    )
}


def compute_en_ratio(text: str) -> float:
    non_ws = [c for c in text if not c.isspace()]
    if not non_ws:
        return 1.0
    ascii_alpha = sum(1 for c in non_ws if c.isascii() and c.isalpha())
    return ascii_alpha / len(non_ws)


def normalize_date(raw_date: str) -> str:
    raw_date = raw_date.strip().replace("/", "-")
    m = re.search(r"(\d{3,4})-(\d{1,2})-(\d{1,2})", raw_date)
    if not m:
        return ""
    year = int(m.group(1))
    if year < 1911:
        year += 1911
    month = int(m.group(2))
    day = int(m.group(3))
    return f"{year:04d}-{month:02d}-{day:02d}"


def fetch_soup(session: requests.Session, url: str, retries: int = 3) -> BeautifulSoup:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            time.sleep(REQUEST_DELAY)
            resp = session.get(url, headers=HEADERS, timeout=20)
            resp.raise_for_status()
            return BeautifulSoup(resp.text, "lxml")
        except Exception as exc:
            last_err = exc
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def extract_paragraphs(essay_el: BeautifulSoup | None) -> list[str]:
    if essay_el is None:
        return []
    container = essay_el.select_one("div.p") or essay_el
    paras: list[str] = []
    # Prefer leaf <p> blocks; fall back to line splitting if no <p> tags
    p_tags = [p for p in container.find_all("p") if not p.find("p")]
    if p_tags:
        for p in p_tags:
            txt = p.get_text(" ", strip=True).replace("\xa0", " ")
            txt = re.sub(r"\s+", " ", txt).strip()
            if txt:
                paras.append(txt)
    else:
        raw_txt = container.get_text("\n", strip=True).replace("\xa0", " ")
        for line in raw_txt.splitlines():
            line = re.sub(r"\s+", " ", line).strip()
            if line:
                paras.append(line)
    return paras


def clean_en_article(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    pc = soup.select_one("div.page-content")
    if pc is None:
        return None
    h3 = pc.select_one("h3")
    title = re.sub(r"\s+", " ", h3.get_text(" ", strip=True)).strip() if h3 else ""
    pc_txt = pc.get_text(" ", strip=True)
    m_date = re.search(r"Date[：:]\s*(\d{3,4}[-/]\d{1,2}[-/]\d{1,2})", pc_txt)
    date_str = normalize_date(m_date.group(1)) if m_date else ""

    essay = pc.select_one("div.essay")
    paras = extract_paragraphs(essay)
    if not paras:
        return None

    # Extract No. XXX from first few paragraphs
    header_probe = " ".join(paras[:3])
    m_no = re.search(r"\bNo\.?\s*(\d+)\b", header_probe, re.IGNORECASE)
    if not m_no:
        return None
    pr_no = m_no.group(1).lstrip("0") or m_no.group(1)

    cleaned: list[str] = []
    for i, p in enumerate(paras):
        if i < 3:
            # Drop standalone date line e.g. "November 23, 2026"
            if re.fullmatch(
                r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}",
                p,
                re.IGNORECASE,
            ):
                continue
            # Drop standalone "No. 590"
            if re.fullmatch(r"No\.?\s*\d+", p, re.IGNORECASE):
                continue
            # Strip prefix like "November 23, 2026 No. 590 " if combined with body
            p = re.sub(
                r"^(?:(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}\s*)?(?:No\.?\s*\d+\s*)",
                "",
                p,
                flags=re.IGNORECASE,
            ).strip()
        if not p:
            continue
        cleaned.append(p)

    # Strip trailing standalone "(E)" or "E" marker
    if cleaned:
        cleaned[-1] = re.sub(r"\s*[（(]E[)）]\s*$", "", cleaned[-1]).strip()
        if not cleaned[-1]:
            cleaned.pop()

    text_en = "\n\n".join(cleaned).strip()
    if not date_str or not title or not text_en:
        return None
    return {
        "year": date_str[:4],
        "pr_no": pr_no,
        "date": date_str,
        "url": url,
        "title_en": title,
        "text_en": text_en,
    }


def clean_zh_article(soup: BeautifulSoup, url: str) -> dict[str, Any] | None:
    pc = soup.select_one("div.page-content")
    if pc is None:
        return None
    h3 = pc.select_one("h3")
    title = re.sub(r"\s+", " ", h3.get_text(" ", strip=True)).strip() if h3 else ""
    pc_txt = pc.get_text(" ", strip=True)
    m_date = re.search(r"發布時間[：:]\s*(\d{3,4}[-/]\d{1,2}[-/]\d{1,2})", pc_txt)
    date_str = normalize_date(m_date.group(1)) if m_date else ""

    essay = pc.select_one("div.essay")
    paras = extract_paragraphs(essay)
    if not paras:
        return None

    header_probe = " ".join(paras[:3])
    m_no = re.search(r"第\s*(\d+)\s*號", header_probe)
    if not m_no:
        return None
    pr_no = m_no.group(1).lstrip("0") or m_no.group(1)

    cleaned: list[str] = []
    for i, p in enumerate(paras):
        if i < 3:
            if re.fullmatch(r"\d{3,4}[-/]\d{1,2}[-/]\d{1,2}", p):
                continue
            if re.fullmatch(r"第\s*\d+\s*號(?:新聞稿)?", p):
                continue
            p = re.sub(
                r"^(?:\d{3,4}[-/]\d{1,2}[-/]\d{1,2}\s*)?(?:第\s*\d+\s*號(?:新聞稿)?\s*)",
                "",
                p,
            ).strip()
        if not p:
            continue
        cleaned.append(p)

    if cleaned:
        cleaned[-1] = re.sub(r"\s*[（(]E[)）]\s*$", "", cleaned[-1]).strip()
        if not cleaned[-1]:
            cleaned.pop()

    text_zh = "\n\n".join(cleaned).strip()
    if not date_str or not title or not text_zh:
        return None
    return {
        "year": date_str[:4],
        "pr_no": pr_no,
        "date": date_str,
        "url": url,
        "title_zh": title,
        "text_zh": text_zh,
    }


def collect_list_urls(session: requests.Session, list_url_tmpl: str, base_url: str, page: int) -> list[str]:
    soup = fetch_soup(session, list_url_tmpl.format(page=page))
    urls: list[str] = []
    seen: set[str] = set()
    for a in soup.select("a[href*='News_Content.aspx']"):
        href = a.get("href", "").strip()
        if not href:
            continue
        full = urljoin(base_url, href)
        if full not in seen:
            seen.add(full)
            urls.append(full)
    return urls


import threading

_thread_local = threading.local()


def get_thread_session() -> requests.Session:
    if not hasattr(_thread_local, "session"):
        _thread_local.session = requests.Session()
    return _thread_local.session


def fetch_en_one(url: str) -> dict[str, Any] | None:
    soup = fetch_soup(get_thread_session(), url)
    return clean_en_article(soup, url)


def fetch_zh_one(url: str) -> dict[str, Any] | None:
    soup = fetch_soup(get_thread_session(), url)
    return clean_zh_article(soup, url)


def main() -> None:
    t0 = time.time()
    session = requests.Session()

    zh_index: dict[tuple[str, str], dict[str, Any]] = {}
    zh_page = 1
    max_zh_pages = 30
    max_en_pages = 15

    def load_next_zh_page() -> bool:
        nonlocal zh_page
        if zh_page > max_zh_pages:
            return False
        cur_p = zh_page
        urls = collect_list_urls(session, ZH_LIST_URL, ZH_BASE, cur_p)
        zh_page += 1
        if not urls:
            return False
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            results = list(pool.map(fetch_zh_one, urls))
        for art in results:
            if art:
                key = (art["year"], art["pr_no"])
                zh_index.setdefault(key, art)
        print(f"Loaded ZH page {cur_p} ({len(urls)} urls), total zh_index={len(zh_index)}", flush=True)
        return True

    # Pre-warm first 5 ZH pages
    for _ in range(5):
        load_next_zh_page()

    matched: list[dict[str, Any]] = []
    stats = {
        "en_checked": 0,
        "en_parse_skipped": 0,
        "unmatched_zh": 0,
        "purity_skipped": 0,
    }

    en_page = 1
    while len(matched) < TARGET_COUNT and en_page <= max_en_pages:
        cur_en_p = en_page
        en_urls = collect_list_urls(session, EN_LIST_URL, EN_BASE, cur_en_p)
        en_page += 1
        if not en_urls:
            break

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            en_arts = list(pool.map(fetch_en_one, en_urls))

        for en_art in en_arts:
            if len(matched) >= TARGET_COUNT:
                break
            stats["en_checked"] += 1
            if not en_art:
                stats["en_parse_skipped"] += 1
                continue

            key = (en_art["year"], en_art["pr_no"])
            while key not in zh_index:
                if zh_index:
                    oldest_zh = min(v["date"] for v in zh_index.values())
                    if oldest_zh < en_art["date"] and zh_page > 6:
                        if not load_next_zh_page():
                            break
                        if key not in zh_index:
                            break
                if not load_next_zh_page():
                    break

            zh_art = zh_index.get(key)
            if not zh_art:
                stats["unmatched_zh"] += 1
                print(f"[SKIP unmatched] EN {key} {en_art['date']} {en_art['title_en'][:50]}", flush=True)
                continue

            en_ratio = compute_en_ratio(zh_art["text_zh"])
            if en_ratio >= 0.90:
                stats["purity_skipped"] += 1
                print(f"[SKIP purity={en_ratio:.2f}] {key} {en_art['title_en'][:50]}", flush=True)
                continue

            matched.append(
                {
                    "date": en_art["date"],
                    "url": en_art["url"],
                    "title_en": en_art["title_en"],
                    "title_zh": zh_art["title_zh"],
                    "text_en": en_art["text_en"],
                    "text_zh": zh_art["text_zh"],
                }
            )
        print(f"Processed EN page {cur_en_p}: matched={len(matched)}/{TARGET_COUNT}", flush=True)

    # Assign doc_id: TW-MOFA_PR_YYYYMMDD_NNN
    per_date_seq: dict[str, int] = defaultdict(int)
    records: list[dict[str, Any]] = []
    for item in matched:
        ymd = item["date"].replace("-", "")
        per_date_seq[ymd] += 1
        doc_id = f"TW-MOFA_PR_{ymd}_{per_date_seq[ymd]:03d}"
        records.append(
            {
                "doc_id": doc_id,
                "source_org": "TW-MOFA",
                "doc_type": "press_release",
                "date": item["date"],
                "url": item["url"],
                "title_en": item["title_en"],
                "title_zh": item["title_zh"],
                "text_en": item["text_en"],
                "text_zh": item["text_zh"],
            }
        )

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")

    elapsed = time.time() - t0
    print(f"\nSaved {len(records)} TW-MOFA articles to {OUT_PATH} in {elapsed:.2f}s", flush=True)
    print("Stats:", stats, f"zh_index_loaded={len(zh_index)}", flush=True)


if __name__ == "__main__":
    main()
