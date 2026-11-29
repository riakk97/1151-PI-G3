#!/usr/bin/env python3
"""Export Moses format, align TW-MOFA with LaBSE (MPS), and split NATO sentences."""

from __future__ import annotations

import json
import re
import statistics
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from sentence_splitter import SentenceSplitter
from sentence_transformers import SentenceTransformer

ROOT = Path(__file__).resolve().parent.parent
RAW_MOFA = ROOT / "data" / "raw" / "TW-MOFA.json"
RAW_NATO = ROOT / "data" / "raw" / "NATO.json"
MOSES_EN = ROOT / "data" / "moses" / "TW-MOFA.en.txt"
MOSES_ZH = ROOT / "data" / "moses" / "TW-MOFA.zh.txt"
ALIGNED_MOFA = ROOT / "data" / "aligned" / "TW-MOFA.aligned.json"
ALIGNED_NATO = ROOT / "data" / "aligned" / "NATO.aligned.json"

MOSES_SEP = "-" * 30
BEAD_TYPES = [
    (1, 1),
    (1, 2),
    (2, 1),
    (1, 3),
    (3, 1),
    (2, 2),
]


def compute_en_ratio(text: str) -> float:
    non_ws = [c for c in text if not c.isspace()]
    if not non_ws:
        return 1.0
    ascii_alpha = sum(1 for c in non_ws if c.isascii() and c.isalpha())
    return ascii_alpha / len(non_ws)


def split_en(text: str, splitter: SentenceSplitter) -> list[str]:
    sents: list[str] = []
    for para in text.splitlines():
        para = para.strip()
        if not para:
            continue
        for s in splitter.split(para):
            s = re.sub(r"\s+", " ", s).strip()
            if s:
                sents.append(s)
    return sents


def split_zh(text: str) -> list[str]:
    """Rule-based Traditional Chinese sentence splitter keeping closing quotes attached."""
    sents: list[str] = []
    # Match chunks ending in Chinese terminal punctuation + optional closing quotes/brackets
    pattern = re.compile(r".+?[。！？；]+[」』）》”’）】〕]*|.+?$", re.DOTALL)
    for para in text.splitlines():
        para = re.sub(r"\s+", " ", para).strip()
        if not para:
            continue
        for m in pattern.finditer(para):
            seg = m.group(0).strip()
            if not seg:
                continue
            # Merge stray closing quotes onto previous sentence if any
            if re.fullmatch(r"[」』）》”’）】〕。！？；]+", seg) and sents:
                sents[-1] = sents[-1] + seg
            else:
                sents.append(seg)
    return sents


def bertalign_dp_article(
    en_sents: list[str],
    zh_sents: list[str],
    model: SentenceTransformer,
    skip_threshold: float = 0.25,
    merge_penalty: float = 0.05,
) -> tuple[list[tuple[str, str, float]], dict[str, int]]:
    """Align one article's EN and ZH sentences via LaBSE embeddings + monotonic DP."""
    n = len(en_sents)
    m = len(zh_sents)
    if n == 0 or m == 0:
        return [], {"skipped_en": n, "skipped_zh": m}

    # Build candidate spans of length 1..3
    en_span_texts: list[str] = []
    en_span_idx: dict[tuple[int, int], int] = {}
    for i in range(n):
        for l1 in (1, 2, 3):
            if i + l1 <= n:
                en_span_idx[(i, l1)] = len(en_span_texts)
                en_span_texts.append(" ".join(en_sents[i : i + l1]))

    zh_span_texts: list[str] = []
    zh_span_idx: dict[tuple[int, int], int] = {}
    for j in range(m):
        for l2 in (1, 2, 3):
            if j + l2 <= m:
                zh_span_idx[(j, l2)] = len(zh_span_texts)
                zh_span_texts.append("".join(zh_sents[j : j + l2]))

    en_vecs = model.encode(en_span_texts, batch_size=64, normalize_embeddings=True, show_progress_bar=False)
    zh_vecs = model.encode(zh_span_texts, batch_size=64, normalize_embeddings=True, show_progress_bar=False)
    sim_matrix = np.asarray(en_vecs @ zh_vecs.T, dtype=np.float64)

    dp = np.full((n + 1, m + 1), -1e9, dtype=np.float64)
    bp: dict[tuple[int, int], tuple[int, int]] = {}
    dp[0, 0] = 0.0

    for i in range(n + 1):
        for j in range(m + 1):
            cur = dp[i, j]
            if cur <= -1e8:
                continue
            # Deletion (1:0)
            if i + 1 <= n and cur > dp[i + 1, j]:
                dp[i + 1, j] = cur
                bp[(i + 1, j)] = (i, j)
            # Insertion (0:1)
            if j + 1 <= m and cur > dp[i, j + 1]:
                dp[i, j + 1] = cur
                bp[(i, j + 1)] = (i, j)
            # Bilingual beads
            for l1, l2 in BEAD_TYPES:
                if i + l1 <= n and j + l2 <= m:
                    sim = sim_matrix[en_span_idx[(i, l1)], zh_span_idx[(j, l2)]]
                    gain = 0.5 * (l1 + l2) * (sim - skip_threshold) - merge_penalty * (l1 + l2 - 2)
                    cand = cur + gain
                    if cand > dp[i + l1, j + l2]:
                        dp[i + l1, j + l2] = cand
                        bp[(i + l1, j + l2)] = (i, j)

    # Backtrack
    path: list[tuple[int, int, int, int]] = []
    ci, cj = n, m
    while (ci, cj) != (0, 0):
        pi, pj = bp[(ci, cj)]
        path.append((pi, ci - pi, pj, cj - pj))
        ci, cj = pi, pj
    path.reverse()

    aligned: list[tuple[str, str, float]] = []
    skipped_en = 0
    skipped_zh = 0
    for i, l1, j, l2 in path:
        if l1 == 0:
            skipped_zh += l2
            continue
        if l2 == 0:
            skipped_en += l1
            continue
        sim = float(sim_matrix[en_span_idx[(i, l1)], zh_span_idx[(j, l2)]])
        cosdist = round(max(0.0, 1.0 - sim), 4)
        aligned.append((en_span_texts[en_span_idx[(i, l1)]], zh_span_texts[zh_span_idx[(j, l2)]], cosdist))

    return aligned, {"skipped_en": skipped_en, "skipped_zh": skipped_zh}


def export_moses_and_align_mofa(model: SentenceTransformer, en_splitter: SentenceSplitter) -> dict[str, Any]:
    articles = json.loads(RAW_MOFA.read_text(encoding="utf-8"))
    valid_articles: list[dict[str, Any]] = []
    moses_skipped = 0

    for art in articles:
        text_en = (art.get("text_en") or "").strip()
        text_zh = (art.get("text_zh") or "").strip()
        if not text_en or not text_zh or compute_en_ratio(text_zh) >= 0.90:
            moses_skipped += 1
            continue
        valid_articles.append(art)

    MOSES_EN.parent.mkdir(parents=True, exist_ok=True)
    MOSES_EN.write_text(
        f"\n{MOSES_SEP}\n".join(a["text_en"].strip() for a in valid_articles) + "\n",
        encoding="utf-8",
    )
    MOSES_ZH.write_text(
        f"\n{MOSES_SEP}\n".join(a["text_zh"].strip() for a in valid_articles) + "\n",
        encoding="utf-8",
    )

    aligned_rows: list[dict[str, Any]] = []
    total_skipped_en = 0
    total_skipped_zh = 0
    cosdists: list[float] = []
    high_cosdist = 0
    abnormal_len_ratio = 0

    for art in valid_articles:
        en_sents = split_en(art["text_en"], en_splitter)
        zh_sents = split_zh(art["text_zh"])
        pairs, st = bertalign_dp_article(en_sents, zh_sents, model)
        total_skipped_en += st["skipped_en"]
        total_skipped_zh += st["skipped_zh"]

        for en_s, zh_s, cd in pairs:
            if not en_s.strip() or not zh_s.strip():
                continue
            cosdists.append(cd)
            if cd > 0.35:
                high_cosdist += 1
            ratio = len(en_s) / max(1, len(zh_s))
            if ratio < 1.0 or ratio > 6.5:
                abnormal_len_ratio += 1
            aligned_rows.append(
                {
                    "en": en_s,
                    "zh": zh_s,
                    "doc_id": art["doc_id"],
                    "source_org": art["source_org"],
                    "doc_type": art["doc_type"],
                    "date": art["date"],
                    "url": art["url"],
                    "cosdist": cd,
                }
            )

    ALIGNED_MOFA.parent.mkdir(parents=True, exist_ok=True)
    ALIGNED_MOFA.write_text(json.dumps(aligned_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "articles_total": len(articles),
        "articles_valid": len(valid_articles),
        "moses_skipped": moses_skipped,
        "aligned_pairs": len(aligned_rows),
        "skipped_en_sents": total_skipped_en,
        "skipped_zh_sents": total_skipped_zh,
        "cosdist_mean": round(statistics.mean(cosdists), 4) if cosdists else None,
        "cosdist_median": round(statistics.median(cosdists), 4) if cosdists else None,
        "cosdist_gt_035": high_cosdist,
        "abnormal_len_ratio": abnormal_len_ratio,
    }


def split_nato(en_splitter: SentenceSplitter) -> dict[str, Any]:
    articles = json.loads(RAW_NATO.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    for art in articles:
        sents = split_en(art.get("text_en", ""), en_splitter)
        for s in sents:
            rows.append(
                {
                    "en": s,
                    "zh": "",
                    "doc_id": art["doc_id"],
                    "source_org": art["source_org"],
                    "doc_type": art["doc_type"],
                    "date": art["date"],
                    "url": art["url"],
                    "cosdist": None,
                }
            )
    ALIGNED_NATO.parent.mkdir(parents=True, exist_ok=True)
    ALIGNED_NATO.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"nato_articles": len(articles), "nato_sentences": len(rows)}


def main() -> None:
    t0 = time.time()
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    print(f"Loading local LaBSE model once on device={device}...", flush=True)
    t_load = time.time()
    model = SentenceTransformer("sentence-transformers/LaBSE", device=device, local_files_only=True)
    print(f"LaBSE loaded in {time.time() - t_load:.2f}s", flush=True)

    en_splitter = SentenceSplitter(language="en")

    t_mofa = time.time()
    mofa_stats = export_moses_and_align_mofa(model, en_splitter)
    print(f"TW-MOFA Moses + alignment finished in {time.time() - t_mofa:.2f}s:", mofa_stats, flush=True)

    t_nato = time.time()
    nato_stats = split_nato(en_splitter)
    print(f"NATO splitting finished in {time.time() - t_nato:.2f}s:", nato_stats, flush=True)

    print(f"Total Task 3 time: {time.time() - t0:.2f}s", flush=True)


if __name__ == "__main__":
    main()
