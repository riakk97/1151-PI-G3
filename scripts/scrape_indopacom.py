#!/usr/bin/env python3
"""Scrape the latest 50 English press releases from US-INDOPACOM (www.pacom.mil)."""

from __future__ import annotations

import argparse
import email.utils
import json
import random
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

BASE_URL = "https://www.pacom.mil"
RSS_PRESS_RELEASES = f"{BASE_URL}/DesktopModules/ArticleCS/RSS.ashx?ContentType=2&Site=639&max=60"
RSS_NEWS = f"{BASE_URL}/DesktopModules/ArticleCS/RSS.ashx?ContentType=1&Site=639&max=60"

TARGET_COUNT = 50
TARGET_BUFFER = 55
DELAY_RANGE = (1.0, 2.0)
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "raw" / "US-INDOPACOM.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

NOISE_SELECTORS = [
    ".media-inline",
    ".navy2-slideshow",
    ".aside-container-mobile",
    "aside",
    "figure",
    "figcaption",
    ".bio-mobile-img",
    ".actions",
    "nav",
    "button",
    "script",
    "style",
    "noscript",
    "iframe",
]

MONTH_MAP = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}


def clean_ws(text: str) -> str:
    """Collapse internal whitespace and replace NBSP with regular spaces."""
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def extract_article_id(url: str) -> str:
    """Extract numeric DNN Article ID from a pacom.mil URL if present."""
    m = re.search(r"/Article/(\d+)/", url)
    return m.group(1) if m else url


def normalize_date(raw_date: str, rss_pub_date: str = "") -> str:
    """Normalize pacom.mil date strings or RFC-2822 RSS pubDate to YYYY-MM-DD."""
    for candidate in (raw_date or "", rss_pub_date or ""):
        s = clean_ws(candidate)
        if not s:
            continue

        m_iso = re.search(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b", s)
        if m_iso:
            return f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"

        # e.g. "20 November 2026" or "20 Nov. 2026"
        m_dmy = re.search(r"\b(\d{1,2})\s+([A-Za-z]+)\.?\s+(\d{4})\b", s)
        if m_dmy:
            mon = MONTH_MAP.get(m_dmy.group(2).lower())
            if mon:
                return f"{int(m_dmy.group(3)):04d}-{mon:02d}-{int(m_dmy.group(1)):02d}"

        # e.g. "Nov. 20, 2026" or "Sept. 5, 2026"
        m_mdy = re.search(r"\b([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})\b", s)
        if m_mdy:
            mon = MONTH_MAP.get(m_mdy.group(1).lower())
            if mon:
                return f"{int(m_mdy.group(3)):04d}-{mon:02d}-{int(m_mdy.group(2)):02d}"

        try:
            dt = email.utils.parsedate_to_datetime(s)
            if dt is not None:
                return dt.strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            pass

        for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%d %B %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
    return ""


def discover_candidates(session: requests.Session, target_buffer: int = TARGET_BUFFER) -> list[dict[str, str]]:
    """Fetch candidate URLs from official pacom.mil ArticleCS RSS feeds (Press Releases + News)."""
    candidates: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    def _pull_feed(feed_url: str, feed_name: str, max_add: int | None = None) -> None:
        resp = session.get(feed_url, timeout=20)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        added = 0
        for item in root.findall("./channel/item"):
            link = (item.findtext("link") or "").strip()
            if urlparse(link).netloc != "www.pacom.mil":
                continue
            aid = extract_article_id(link)
            if aid in seen_ids:
                continue
            seen_ids.add(aid)
            candidates.append(
                {
                    "url": link,
                    "article_id": aid,
                    "rss_title": clean_ws(item.findtext("title") or ""),
                    "rss_pub_date": clean_ws(item.findtext("pubDate") or ""),
                    "feed": feed_name,
                }
            )
            added += 1
            if max_add is not None and added >= max_add:
                break

    _pull_feed(RSS_PRESS_RELEASES, "press_releases")
    remaining = max(0, target_buffer - len(candidates))
    if remaining > 0:
        _pull_feed(RSS_NEWS, "news", max_add=remaining)
    return candidates


def inline_text_excluding_lists(tag: Tag) -> str:
    """Extract direct text of a <li> without duplicating nested <ul>/<ol> items."""
    parts: list[str] = []
    for child in tag.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag):
            if child.name in ("ul", "ol"):
                continue
            parts.append(child.get_text(" ", strip=False))
    return clean_ws("".join(parts))


def extract_container_blocks(node: Tag, out: list[str]) -> None:
    """Recursively extract paragraph/heading/list blocks without nested list duplication."""
    for child in node.find_all(recursive=False):
        name = (child.name or "").lower()
        if name in ("h2", "h3", "h4", "p"):
            for br in child.find_all("br"):
                br.replace_with("\n")
            raw = child.get_text("\n", strip=False).replace("\xa0", " ")
            for chunk in re.split(r"\n\s*\n+", raw):
                cleaned = clean_ws(chunk)
                if cleaned:
                    out.append(cleaned)
        elif name in ("ul", "ol"):
            for li in child.find_all("li", recursive=False):
                nested = li.find_all(["ul", "ol"], recursive=False)
                if nested:
                    own = inline_text_excluding_lists(li)
                    if own:
                        out.append(own)
                    for nl in nested:
                        extract_container_blocks(nl, out)
                else:
                    txt = clean_ws(li.get_text(" ", strip=True))
                    if txt:
                        out.append(txt)
        elif name in ("div", "section", "article"):
            extract_container_blocks(child, out)


def parse_adetail_html(html: str, fallback_title: str = "", fallback_date: str = "") -> dict[str, Any]:
    """Parse div.adetail (or full article HTML) into title, date, summary, and paragraphs."""
    soup = BeautifulSoup(html, "lxml")
    for sel in NOISE_SELECTORS:
        for el in soup.select(sel):
            el.decompose()

    title_el = soup.select_one("div.adetail h1.maintitle.press-briefing__title") or soup.select_one("h1")
    title = clean_ws(title_el.get_text(" ", strip=True)) if title_el else clean_ws(fallback_title)

    date_el = soup.select_one("div.adetail div.press-briefing__date")
    date_raw = clean_ws(date_el.get_text(" ", strip=True)) if date_el else clean_ws(fallback_date)

    summary_el = soup.select_one("div.adetail div.press-briefing__summary")
    summary = clean_ws(summary_el.get_text(" ", strip=True)) if summary_el else ""

    paragraphs: list[str] = []
    body_el = soup.select_one("div.acontent-container")
    if body_el is not None:
        extract_container_blocks(body_el, paragraphs)
        if not paragraphs:
            raw_text = body_el.get_text("\n", strip=True).replace("\xa0", " ")
            for line in re.split(r"\n\s*\n+", raw_text):
                cleaned = clean_ws(line)
                if cleaned:
                    paragraphs.append(cleaned)

    return {
        "title": title,
        "date": date_raw,
        "summary": summary,
        "paragraphs": paragraphs,
    }


def _split_and_clean_paragraphs(raw_blocks: list[str]) -> list[str]:
    """Split embedded multi-paragraph strings on blank lines and strip boilerplate markers."""
    cleaned_blocks: list[str] = []
    for block in raw_blocks:
        if not block:
            continue
        text_norm = str(block).replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
        for chunk in re.split(r"\n\s*\n+", text_norm):
            line = clean_ws(chunk)
            if not line:
                continue
            if re.fullmatch(r"(?:-30-|#{3,}|\*{3,}|previous|next|\d+\s+of\s+\d+)", line, re.IGNORECASE):
                continue
            cleaned_blocks.append(line)
    return cleaned_blocks


def _strip_quick_facts_tail(paragraphs: list[str], summary_norm: str) -> list[str]:
    """Remove trailing 'Quick Facts' heading and repeated summary block if present."""
    if not paragraphs:
        return paragraphs
    out = list(paragraphs)
    for idx in range(len(out) - 1, -1, -1):
        if out[idx].lower() == "quick facts":
            tail = out[idx + 1 :]
            if not tail or (len(tail) == 1 and summary_norm and clean_ws(tail[0]) == summary_norm):
                out = out[:idx]
            break
    return out


def has_invalid_null(record: dict[str, Any]) -> bool:
    """Return True if any field is None or literal 'None'/'null'."""
    for v in record.values():
        if v is None or (isinstance(v, str) and v.strip() in ("None", "null")):
            return True
    return False


def clean_article_record(
    raw_item: dict[str, Any],
    candidate_meta: dict[str, str] | None = None,
) -> tuple[dict[str, Any] | None, str | None, str]:
    """Normalize and validate one scraped article; returns (record, exclude_reason, feed)."""
    meta = candidate_meta or {}
    url = (raw_item.get("url") or meta.get("url") or "").strip()
    feed = meta.get("feed") or ("press_releases" if "/Press-Releases" in url else "news")

    if raw_item.get("ok") is False:
        return None, f"fetch_failed_{raw_item.get('status', 'err')}", feed

    if "adetail_html" in raw_item and raw_item["adetail_html"]:
        parsed = parse_adetail_html(
            raw_item["adetail_html"],
            fallback_title=meta.get("rss_title", ""),
            fallback_date=meta.get("rss_pub_date", ""),
        )
    else:
        parsed = {
            "title": raw_item.get("title") or meta.get("rss_title", ""),
            "date": raw_item.get("date") or "",
            "summary": raw_item.get("summary") or "",
            "paragraphs": raw_item.get("paragraphs") or [],
        }

    title_en = clean_ws(parsed["title"])
    date_val = normalize_date(parsed["date"], meta.get("rss_pub_date", ""))
    summary_clean = _split_and_clean_paragraphs([parsed.get("summary", "")])
    summary_norm = summary_clean[0] if summary_clean else ""
    body_clean = _split_and_clean_paragraphs(list(parsed.get("paragraphs", [])))
    body_clean = _strip_quick_facts_tail(body_clean, summary_norm)

    combined: list[str] = []
    for p in summary_clean + body_clean:
        if not combined or combined[-1] != p:
            combined.append(p)
    text_en = "\n\n".join(combined).strip()

    blob_check = f"{title_en}\n{text_en}".lower()
    if "access denied" in blob_check or "edgesuite.net" in blob_check:
        return None, "access_denied_page", feed
    if not url.startswith(("http://", "https://")):
        return None, "bad_url", feed
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_val):
        return None, "bad_date", feed
    if not title_en:
        return None, "empty_title", feed
    if not text_en:
        return None, "empty_text", feed

    record = {
        "doc_id": "",
        "source_org": "US-INDOPACOM",
        "doc_type": "press_release",
        "date": date_val,
        "url": url,
        "title_en": title_en,
        "title_zh": "",
        "text_en": text_en,
        "text_zh": "",
    }
    if has_invalid_null(record):
        return None, "null_field", feed

    return record, None, feed


def select_and_finalize(
    items_with_meta: list[tuple[dict[str, Any], dict[str, str]]],
    target_count: int = TARGET_COUNT,
) -> tuple[list[dict[str, Any]], Counter[str], Counter[str]]:
    """Validate records, prioritize press_releases + supplement with news up to target_count, sort & assign doc_ids."""
    excluded: Counter[str] = Counter()
    seen_ids: set[str] = set()
    pr_records: list[dict[str, Any]] = []
    news_records: list[dict[str, Any]] = []

    for raw_item, meta in items_with_meta:
        url = (raw_item.get("url") or meta.get("url") or "").strip()
        aid = extract_article_id(url)
        if aid in seen_ids:
            excluded["duplicate_article_id"] += 1
            continue
        seen_ids.add(aid)

        rec, reason, feed = clean_article_record(raw_item, meta)
        if reason is not None or rec is None:
            excluded[reason or "unknown"] += 1
            continue
        if feed == "press_releases":
            pr_records.append(rec)
        else:
            news_records.append(rec)

    selected_pr = pr_records[:target_count]
    need_news = max(0, target_count - len(selected_pr))
    selected_news = news_records[:need_news]
    unused = (len(pr_records) - len(selected_pr)) + (len(news_records) - len(selected_news))
    if unused > 0:
        excluded["buffer_excess_trimmed"] += unused

    selected = selected_pr + selected_news
    # Sort descending by date while preserving relative RSS order within the same date
    selected.sort(key=lambda r: r["date"], reverse=True)

    date_seq: dict[str, int] = defaultdict(int)
    seen_doc_ids: set[str] = set()
    for rec in selected:
        d_compact = rec["date"].replace("-", "")
        date_seq[d_compact] += 1
        doc_id = f"US-INDOPACOM_PR_{d_compact}_{date_seq[d_compact]:03d}"
        assert doc_id not in seen_doc_ids, f"Duplicate doc_id generated: {doc_id}"
        assert rec["title_zh"] == "" and rec["text_zh"] == "", "Monolingual zh fields must be empty string"
        assert not has_invalid_null(rec), f"Null field detected in {doc_id}"
        seen_doc_ids.add(doc_id)
        rec["doc_id"] = doc_id

    composition = Counter({"press_releases": len(selected_pr), "news": len(selected_news)})
    return selected, excluded, composition


def run_from_browser_json(browser_paths: list[Path], candidates_path: Path | None) -> None:
    """Build data/raw/US-INDOPACOM.json from pre-fetched browser JSON batch files."""
    t0 = time.time()
    cand_by_id: dict[str, dict[str, str]] = {}
    if candidates_path and candidates_path.exists():
        for c in json.loads(candidates_path.read_text(encoding="utf-8")):
            cand_by_id[extract_article_id(c["url"])] = c

    items_with_meta: list[tuple[dict[str, Any], dict[str, str]]] = []
    for bp in browser_paths:
        rows = json.loads(bp.read_text(encoding="utf-8"))
        for row in rows:
            aid = extract_article_id(row.get("url", ""))
            items_with_meta.append((row, cand_by_id.get(aid, {})))

    selected, excluded, composition = select_and_finalize(items_with_meta)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(selected, ensure_ascii=False, indent=2), encoding="utf-8")

    _print_summary(selected, excluded, composition, time.time() - t0)


def run_playwright_mode() -> None:
    """Fetch candidate pages sequentially via non-headless Chrome Playwright (respecting Akamai)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SystemExit(
            "www.pacom.mil blocks non-browser requests (Akamai 403) and 'playwright' is not installed in .venv.\n"
            "Install playwright or pass pre-fetched browser batch files via --from-browser-json."
        ) from exc

    t0 = time.time()
    session = requests.Session()
    session.headers.update(HEADERS)
    candidates = discover_candidates(session, target_buffer=TARGET_BUFFER)

    items_with_meta: list[tuple[dict[str, Any], dict[str, str]]] = []
    consecutive_blocks = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=False)
        context = browser.new_context(locale="en-US")
        page = context.new_page()

        for idx, cand in enumerate(candidates, 1):
            time.sleep(random.uniform(*DELAY_RANGE))
            resp = page.goto(cand["url"], wait_until="domcontentloaded", timeout=25000)
            status = resp.status if resp else 0
            title_txt = page.title() or ""
            if status in (403, 429) or "access denied" in title_txt.lower():
                consecutive_blocks += 1
                items_with_meta.append(({"url": cand["url"], "ok": False, "status": status}, cand))
                if consecutive_blocks >= 2:
                    raise RuntimeError(f"Aborted after {consecutive_blocks} consecutive blocks (last={cand['url']})")
                continue

            consecutive_blocks = 0
            adetail_loc = page.locator("div.adetail").first
            adetail_html = adetail_loc.evaluate("el => el.outerHTML") if adetail_loc.count() > 0 else ""
            items_with_meta.append(
                ({"url": cand["url"], "ok": status == 200, "status": status, "adetail_html": adetail_html}, cand)
            )
            print(f"[{idx}/{len(candidates)}] fetched {cand['article_id']} (HTTP {status})", flush=True)

        browser.close()

    selected, excluded, composition = select_and_finalize(items_with_meta)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(selected, ensure_ascii=False, indent=2), encoding="utf-8")

    _print_summary(selected, excluded, composition, time.time() - t0)


def _print_summary(
    selected: list[dict[str, Any]],
    excluded: Counter[str],
    composition: Counter[str],
    elapsed: float,
) -> None:
    dates = [r["date"] for r in selected]
    print("\n=== US-INDOPACOM 爬取完成摘要 ===", flush=True)
    print(f"實際收錄篇數: {len(selected)} (press_releases={composition['press_releases']}, news={composition['news']})", flush=True)
    print(f"排除統計: {dict(excluded)} (共 {sum(excluded.values())} 篇)", flush=True)
    if dates:
        print(f"日期範圍: {min(dates)} ~ {max(dates)}", flush=True)
    print(f"總耗時: {elapsed:.2f}s", flush=True)
    print(f"輸出檔案: {OUT_PATH}", flush=True)

    sample_indices = [0, len(selected) - 1] if len(selected) > 1 else [0]
    for idx in sample_indices:
        if idx < len(selected):
            s = selected[idx]
            print(f"\n--- 抽樣 #{idx + 1}: {s['doc_id']} ({s['date']}) ---", flush=True)
            print(f"url: {s['url']}", flush=True)
            print(f"title_en: {s['title_en']}", flush=True)
            print(f"title_zh: {repr(s['title_zh'])} | text_zh: {repr(s['text_zh'])}", flush=True)
            print(f"text_en[:180]: {s['text_en'][:180]}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrape or normalize US-INDOPACOM press releases.")
    parser.add_argument(
        "--from-browser-json",
        nargs="+",
        type=Path,
        help="Path(s) to pre-fetched browser JSON batch files.",
    )
    parser.add_argument(
        "--candidates",
        type=Path,
        default=None,
        help="Optional pacom_candidates.json path for RSS metadata/feed tags.",
    )
    args = parser.parse_args()

    if args.from_browser_json:
        run_from_browser_json(args.from_browser_json, args.candidates)
    else:
        run_playwright_mode()


if __name__ == "__main__":
    main()
