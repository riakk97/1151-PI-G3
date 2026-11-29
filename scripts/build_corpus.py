#!/usr/bin/env python3
"""Merge raw metadata audit + aligned sentence files into corpus.json & corpus.parquet."""

from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

import polars as pl
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
ALIGNED_DIR = ROOT / "data" / "aligned"
OUT_JSON = ROOT / "docs" / "corpus.json"
OUT_PARQUET = ROOT / "data" / "processed" / "corpus.parquet"

REQUIRED_COLUMNS = ["en", "zh", "doc_id", "source_org", "doc_type", "date", "url", "cosdist"]


def main() -> None:
    t0 = time.time()

    raw_docs: dict[str, dict[str, Any]] = {}
    for raw_file in sorted(RAW_DIR.glob("*.json")):
        items = json.loads(raw_file.read_text(encoding="utf-8"))
        for doc in items:
            raw_docs[doc["doc_id"]] = doc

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
                    "doc_id": str(r.get("doc_id") or "").strip(),
                    "source_org": str(r.get("source_org") or "").strip(),
                    "doc_type": str(r.get("doc_type") or "").strip(),
                    "date": str(r.get("date") or "").strip(),
                    "url": str(r.get("url") or "").strip(),
                    "cosdist": cosdist,
                }
            )

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(merged_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    schema = {
        "en": pl.String,
        "zh": pl.String,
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
    elapsed = time.time() - t0
    print(f"Raw documents indexed: {len(raw_docs)} across {len(list(RAW_DIR.glob('*.json')))} files")
    print(f"Merged sentences: {len(merged_rows)} -> {dict(org_counts)}")
    print(f"Wrote {OUT_JSON} ({OUT_JSON.stat().st_size / 1024:.1f} KB)")
    print(f"Wrote {OUT_PARQUET} ({OUT_PARQUET.stat().st_size / 1024:.1f} KB), schema={df_pl.schema}")
    print(f"Completed build_corpus.py in {elapsed:.2f}s")


if __name__ == "__main__":
    main()
