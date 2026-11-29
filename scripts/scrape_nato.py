#!/usr/bin/env python3
"""Scrape NATO 2026 Resilience Baseline Requirements (monolingual English)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

NATO_URL = (
    "https://www.nato.int/en/about-us/official-texts-and-resources/"
    "official-texts/2026/09/15/2026-resilience-baseline-requirements"
)
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "raw" / "NATO.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    )
}


def clean_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def inline_text_excluding_lists(tag: Tag) -> str:
    parts: list[str] = []
    for child in tag.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag):
            if child.name in ("ul", "ol"):
                continue
            parts.append(child.get_text(" ", strip=False))
    return clean_ws("".join(parts))


def extract_blocks(node: Tag, out: list[str]) -> None:
    for child in node.find_all(recursive=False):
        name = (child.name or "").lower()
        if name in ("h2", "h3", "h4", "p"):
            txt = clean_ws(child.get_text(" ", strip=True))
            if txt:
                out.append(txt)
        elif name in ("ul", "ol"):
            for li in child.find_all("li", recursive=False):
                # If li has nested p/ul/ol, handle cleanly without duplicating
                nested_lists = li.find_all(["ul", "ol"], recursive=False)
                if nested_lists:
                    own = inline_text_excluding_lists(li)
                    if own:
                        out.append(own)
                    for nl in nested_lists:
                        extract_blocks(nl, out)
                else:
                    txt = clean_ws(li.get_text(" ", strip=True))
                    if txt:
                        out.append(txt)
        elif name in ("div", "section"):
            extract_blocks(child, out)


def main() -> None:
    t0 = time.time()
    resp = requests.get(NATO_URL, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")

    h1 = soup.find("h1")
    title_en = clean_ws(h1.get_text(" ", strip=True)) if h1 else "2026 Resilience Baseline Requirements"

    wrappers = soup.select("div.article-text-wrapper")
    if not wrappers:
        raise RuntimeError("Could not find div.article-text-wrapper on NATO page")
    body_wrapper = max(wrappers, key=lambda w: len(w.get_text(strip=True)))
    content_root = body_wrapper.select_one("div.cmp-text__background-container") or body_wrapper

    blocks: list[str] = []
    extract_blocks(content_root, blocks)
    # Deduplicate consecutive identical blocks if any
    deduped: list[str] = []
    for b in blocks:
        if not deduped or deduped[-1] != b:
            deduped.append(b)

    text_en = "\n\n".join(deduped).strip()
    if not text_en:
        raise RuntimeError("Extracted NATO text_en is empty")

    record = [
        {
            "doc_id": "NATO_POL_20260915_001",
            "source_org": "NATO",
            "doc_type": "policy_doc",
            "date": "2026-09-15",
            "url": NATO_URL,
            "title_en": title_en,
            "title_zh": "",
            "text_en": text_en,
            "text_zh": "",
        }
    ]

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    elapsed = time.time() - t0
    print(f"Saved NATO article '{title_en}' ({len(deduped)} blocks, {len(text_en)} chars) to {OUT_PATH} in {elapsed:.2f}s")


if __name__ == "__main__":
    main()
