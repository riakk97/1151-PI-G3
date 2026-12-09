#!/usr/bin/env python3
"""Merge raw metadata audit + aligned sentence files into corpus.json & corpus.parquet with CKIP segmentation."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
import pyarrow.parquet as pq
import torch
from ckip_transformers.nlp import CkipWordSegmenter

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
ALIGNED_DIR = ROOT / "data" / "aligned"
OUT_JSON = ROOT / "docs" / "corpus.json"
OUT_PARQUET = ROOT / "data" / "processed" / "corpus.parquet"
SOURCES_MD = ROOT / "SOURCES.md"

GLOSSARY_CANDIDATES = [
    ROOT / "policy_terms.txt",
    ROOT / "data" / "policy_terms.txt",
    ROOT / "data" / "glossary" / "policy_terms.txt",
]

REQUIRED_COLUMNS = [
    "en",
    "zh",
    "zh_seg",
    "doc_id",
    "source_org",
    "doc_type",
    "date",
    "url",
    "cosdist",
]
SUMMARY_START = "<!-- AUTO_SUMMARY_START -->"
SUMMARY_END = "<!-- AUTO_SUMMARY_END -->"


def load_custom_glossary() -> list[str]:
    """Load policy_terms.txt and sort longest-first for greedy glossary protection."""
    glossary_path = next((p for p in GLOSSARY_CANDIDATES if p.exists()), None)
    if glossary_path is None:
        print("[Warning] policy_terms.txt not found; running CKIP default segmentation only.")
        return []

    terms_set: set[str] = set()
    for raw_line in glossary_path.read_text(encoding="utf-8").splitlines():
        term = raw_line.strip()
        if len(term) >= 2:
            terms_set.add(term)

    sorted_terms = sorted(terms_set, key=lambda t: (-len(t), t))
    print(f"Loaded {len(sorted_terms)} glossary terms from {glossary_path.name}")
    return sorted_terms


def segment_chinese_texts(zh_texts: list[str], glossary_terms: list[str]) -> list[str]:
    """Segment non-empty Chinese sentences with CKIP BERT while preserving glossary terms intact."""
    non_empty_indices = [i for i, t in enumerate(zh_texts) if t.strip()]
    results = [""] * len(zh_texts)
    if not non_empty_indices:
        return results

    device = 0 if torch.cuda.is_available() else -1
    print(
        f"Initializing CKIP Word Segmenter (device={device}, CUDA={torch.cuda.is_available()})..."
    )
    ws_driver = CkipWordSegmenter(model="bert-base", device=device)

    delim_pattern = (
        re.compile("(" + "|".join(re.escape(t) for t in glossary_terms) + ")")
        if glossary_terms
        else None
    )

    row_pieces: dict[int, list[str]] = {}
    chunks_to_seg: list[str] = []
    chunk_refs: list[tuple[int, int]] = []

    for i in non_empty_indices:
        # Preserve single ASCII/alphanumeric spaces (e.g. "TASTI 2026", "Hon. David Paul")
        clean_t = re.sub(r"\s+", " ", zh_texts[i]).strip()
        if delim_pattern:
            pieces = delim_pattern.split(clean_t)
        else:
            pieces = [clean_t]
        row_pieces[i] = pieces
        for p_idx, piece in enumerate(pieces):
            if delim_pattern and p_idx % 2 == 1:
                continue
            stripped = piece.strip()
            if stripped:
                chunks_to_seg.append(stripped)
                chunk_refs.append((i, p_idx))

    seg_by_ref: dict[tuple[int, int], list[str]] = {}
    if chunks_to_seg:
        ws_output = ws_driver(
            chunks_to_seg,
            use_delim=True,
            batch_size=64,
            show_progress=True,
        )
        for ref, tokens in zip(chunk_refs, ws_output):
            seg_by_ref[ref] = [tok.strip() for tok in tokens if tok.strip()]

    for i in non_empty_indices:
        pieces = row_pieces[i]
        final_tokens: list[str] = []
        for p_idx, piece in enumerate(pieces):
            if delim_pattern and p_idx % 2 == 1:
                if piece:
                    final_tokens.append(piece)
            else:
                toks = seg_by_ref.get((i, p_idx))
                if toks:
                    final_tokens.extend(toks)
        results[i] = " ".join(final_tokens)

    # Self-assertion: every non-empty zh produces non-empty zh_seg and preserves all non-ws chars
    for orig, seg in zip(zh_texts, results):
        if orig.strip():
            assert seg.strip(), f"Empty zh_seg for non-empty zh: {orig[:80]}"
            assert re.sub(r"\s+", "", orig) == re.sub(r"\s+", "", seg), (
                f"Char mismatch between zh and zh_seg:\n  zh={orig[:100]}\n  seg={seg[:100]}"
            )
        else:
            assert seg == "", f"Expected empty zh_seg for empty zh, got: {seg[:80]}"

    return results


def _is_separator_row(cells: list[str]) -> bool:
    return all(bool(c) and all(ch in "-:" for ch in c) for c in cells)


def _format_row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def update_sources_md(
    raw_counts_by_path: dict[str, int],
    raw_org_by_path: dict[str, str],
    raw_bilingual_by_path: dict[str, bool],
    sent_counts_by_path: Counter[str],
    raw_counts_by_org: Counter[str],
    sent_counts_by_org: Counter[str],
) -> None:
    """Sync status, doc counts, sentence counts, and dates into SOURCES.md."""
    if not SOURCES_MD.exists():
        print(f"Note: {SOURCES_MD} not found; skipping progress tracker sync.")
        return

    today_str = date.today().isoformat()
    text = SOURCES_MD.read_text(encoding="utf-8")
    lines = text.splitlines()

    matched_paths: set[str] = set()
    matched_orgs_via_path: set[str] = set()
    # First pass: collect raw_paths already mapped to orgs so blank-path fallback won't steal them
    for line in lines:
        stripped = line.strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) != 10 or "機構代碼" in cells[1] or _is_separator_row(cells):
            continue
        raw_path = cells[7].strip("` ").strip()
        if raw_path in raw_counts_by_path:
            matched_orgs_via_path.add(raw_org_by_path.get(raw_path, cells[1].strip("` ").strip()))

    updated_lines: list[str] = []
    done_sources = 0
    total_sources = 0
    track_a_end_idx: int | None = None
    track_b_end_idx: int | None = None
    current_section = ""

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            if "軌道 A" in stripped:
                current_section = "A"
            elif "軌道 B" in stripped:
                current_section = "B"
            else:
                current_section = ""

        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) == 10 and "機構代碼" not in cells[1] and not _is_separator_row(cells):
                total_sources += 1
                org_code = cells[1].strip("` ").strip()
                raw_path = cells[7].strip("` ").strip()

                docs_n: int | None = None
                sents_n: int | None = None

                if raw_path in raw_counts_by_path:
                    matched_paths.add(raw_path)
                    docs_n = raw_counts_by_path[raw_path]
                    sents_n = sent_counts_by_path.get(raw_path, 0)
                elif raw_path.endswith(".json"):
                    # Pending raw file not on disk yet: preserve status/notes/owner untouched
                    pass
                elif org_code in raw_counts_by_org and org_code not in matched_orgs_via_path:
                    docs_n = raw_counts_by_org[org_code]
                    sents_n = sent_counts_by_org.get(org_code, 0)

                if docs_n is not None and sents_n is not None:
                    new_status = (
                        "✅ 已完成"
                        if (docs_n > 0 and sents_n > 0)
                        else ("🔄 已爬取待對齊" if docs_n > 0 else "⬜ 待爬取")
                    )
                    new_docs = str(docs_n)
                    new_sents = str(sents_n)
                    old_status, old_docs, old_sents, old_date = cells[3], cells[5], cells[6], cells[8]
                    new_date = (
                        today_str
                        if ((old_status, old_docs, old_sents) != (new_status, new_docs, new_sents) or old_date in ("", "—", "-"))
                        else old_date
                    )
                    cells[3] = new_status
                    cells[5] = new_docs
                    cells[6] = new_sents
                    cells[8] = new_date
                    line = _format_row(cells)

                if cells[3].startswith("✅"):
                    done_sources += 1

                updated_lines.append(line)
                if current_section == "A":
                    track_a_end_idx = len(updated_lines)
                elif current_section == "B":
                    track_b_end_idx = len(updated_lines)
                continue
            elif len(cells) == 10:
                updated_lines.append(line)
                if current_section == "A":
                    track_a_end_idx = len(updated_lines)
                elif current_section == "B":
                    track_b_end_idx = len(updated_lines)
                continue

        updated_lines.append(line)

    # Append any newly discovered data/raw/*.json not already listed in SOURCES.md
    unmatched_paths = [p for p in sorted(raw_counts_by_path) if p not in matched_paths]
    extra_a: list[str] = []
    extra_b: list[str] = []
    for raw_path in unmatched_paths:
        org_code = raw_org_by_path[raw_path]
        docs_n = raw_counts_by_path[raw_path]
        sents_n = sent_counts_by_path.get(raw_path, 0)
        is_bilingual = raw_bilingual_by_path.get(raw_path, False)
        status = (
            "✅ 已完成"
            if (docs_n > 0 and sents_n > 0)
            else ("🔄 已爬取待對齊" if docs_n > 0 else "⬜ 待爬取")
        )
        total_sources += 1
        if status.startswith("✅"):
            done_sources += 1
        track_label = "軌道 A" if is_bilingual else "軌道 B"
        new_row = _format_row(
            [
                track_label,
                f"`{org_code}`",
                org_code,
                status,
                "待認領",
                str(docs_n),
                str(sents_n),
                f"`{raw_path}`",
                today_str,
                "自動偵測新增原始檔",
            ]
        )
        if is_bilingual:
            extra_a.append(new_row)
        else:
            extra_b.append(new_row)

    # Insert from bottom-most index first so earlier indices stay valid
    inserts: list[tuple[int, list[str]]] = []
    if extra_a and track_a_end_idx is not None:
        inserts.append((track_a_end_idx, extra_a))
    if extra_b and track_b_end_idx is not None:
        inserts.append((track_b_end_idx, extra_b))
    for idx, rows_to_add in sorted(inserts, key=lambda x: x[0], reverse=True):
        updated_lines[idx:idx] = rows_to_add

    new_text = "\n".join(updated_lines) + ("\n" if text.endswith("\n") else "")
    total_docs = sum(raw_counts_by_path.values())
    total_sents = sum(sent_counts_by_org.values())
    summary_line = (
        f"> **總進度摘要**：已完成 {done_sources} / {total_sources} 項來源｜"
        f"累計 {total_docs} 篇、{total_sents} 句｜最後自動更新：{today_str}"
    )
    summary_pattern = re.compile(
        re.escape(SUMMARY_START) + r".*?" + re.escape(SUMMARY_END),
        re.DOTALL,
    )
    if summary_pattern.search(new_text):
        new_text = summary_pattern.sub(
            f"{SUMMARY_START}\n{summary_line}\n{SUMMARY_END}",
            new_text,
            count=1,
        )

    SOURCES_MD.write_text(new_text, encoding="utf-8")
    print(
        f"Synced {SOURCES_MD.name}: {done_sources}/{total_sources} completed, "
        f"{total_docs} raw docs, {total_sents} sentences (new_added={len(unmatched_paths)})"
    )


def main() -> None:
    t0 = time.time()

    raw_docs: dict[str, dict[str, Any]] = {}
    raw_counts_by_path: dict[str, int] = {}
    raw_org_by_path: dict[str, str] = {}
    raw_bilingual_by_path: dict[str, bool] = {}
    doc_id_to_raw_path: dict[str, str] = {}
    raw_counts_by_org: Counter[str] = Counter()

    for raw_file in sorted(RAW_DIR.glob("*.json")):
        rel_path = f"data/raw/{raw_file.name}"
        items = json.loads(raw_file.read_text(encoding="utf-8"))
        raw_counts_by_path[rel_path] = len(items)
        raw_org_by_path[rel_path] = (
            str(items[0].get("source_org") or raw_file.stem).strip() if items else raw_file.stem
        )
        raw_bilingual_by_path[rel_path] = any(
            bool(str(doc.get("text_zh") or "").strip()) for doc in items
        )
        for doc in items:
            doc_id = str(doc.get("doc_id") or "").strip()
            source_org = str(doc.get("source_org") or raw_file.stem).strip()
            raw_docs[doc_id] = doc
            doc_id_to_raw_path[doc_id] = rel_path
            raw_counts_by_org[source_org] += 1

    merged_rows: list[dict[str, Any]] = []
    aligned_files = sorted(ALIGNED_DIR.glob("*.aligned.json"))
    if not aligned_files:
        raise RuntimeError(f"No *.aligned.json files found in {ALIGNED_DIR}")

    for af in aligned_files:
        rows = json.loads(af.read_text(encoding="utf-8"))
        for r in rows:
            en_text = str(r.get("en") or "").strip()
            if not en_text:
                continue
            zh_raw = r.get("zh")
            zh_text = "" if zh_raw is None else str(zh_raw).strip()
            if zh_text in ("None", "null"):
                zh_text = ""

            cos_raw = r.get("cosdist")
            cosdist = float(cos_raw) if cos_raw is not None else None

            merged_rows.append(
                {
                    "en": en_text,
                    "zh": zh_text,
                    "zh_seg": "",
                    "doc_id": str(r.get("doc_id") or "").strip(),
                    "source_org": str(r.get("source_org") or "").strip(),
                    "doc_type": str(r.get("doc_type") or "").strip(),
                    "date": str(r.get("date") or "").strip(),
                    "url": str(r.get("url") or "").strip(),
                    "cosdist": cosdist,
                }
            )

    glossary_terms = load_custom_glossary()
    zh_seg_list = segment_chinese_texts([r["zh"] for r in merged_rows], glossary_terms)
    for row, seg in zip(merged_rows, zh_seg_list):
        row["zh_seg"] = seg

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(merged_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    schema = {
        "en": pl.String,
        "zh": pl.String,
        "zh_seg": pl.String,
        "doc_id": pl.String,
        "source_org": pl.String,
        "doc_type": pl.String,
        "date": pl.String,
        "url": pl.String,
        "cosdist": pl.Float64,
    }
    df = pl.DataFrame(merged_rows, schema=schema)
    OUT_PARQUET.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(OUT_PARQUET)

    # Dual readback verification (Polars + PyArrow)
    df_pl = pl.read_parquet(OUT_PARQUET)
    tbl_pa = pq.read_table(OUT_PARQUET)
    assert list(df_pl.columns) == REQUIRED_COLUMNS, f"Unexpected columns: {df_pl.columns}"
    assert df_pl.height == len(merged_rows) == tbl_pa.num_rows

    org_counts = Counter(r["source_org"] for r in merged_rows)
    sent_counts_by_path: Counter[str] = Counter()
    for r in merged_rows:
        rp = doc_id_to_raw_path.get(r["doc_id"])
        if rp:
            sent_counts_by_path[rp] += 1

    update_sources_md(
        raw_counts_by_path=raw_counts_by_path,
        raw_org_by_path=raw_org_by_path,
        raw_bilingual_by_path=raw_bilingual_by_path,
        sent_counts_by_path=sent_counts_by_path,
        raw_counts_by_org=raw_counts_by_org,
        sent_counts_by_org=org_counts,
    )

    elapsed = time.time() - t0
    print(f"Raw documents indexed: {len(raw_docs)} across {len(raw_counts_by_path)} files")
    print(f"Merged sentences: {len(merged_rows)} -> {dict(org_counts)}")
    print(f"Wrote {OUT_JSON} ({OUT_JSON.stat().st_size / 1024:.1f} KB)")
    print(f"Wrote {OUT_PARQUET} ({OUT_PARQUET.stat().st_size / 1024:.1f} KB), schema={df_pl.schema}")
    print(f"Completed build_corpus.py in {elapsed:.2f}s")


if __name__ == "__main__":
    main()
