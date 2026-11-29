#!/usr/bin/env python3
"""Automated 5-point acceptance verification for the corpus and static UI."""

from __future__ import annotations

import json
import re
import shutil
import statistics
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import polars as pl

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
MOSES_DIR = ROOT / "data" / "moses"
CORPUS_JSON = ROOT / "docs" / "corpus.json"
CORPUS_PARQUET = ROOT / "data" / "processed" / "corpus.parquet"
INDEX_HTML = ROOT / "docs" / "index.html"


def compute_en_ratio(text: str) -> float:
    non_ws = [c for c in text if not c.isspace()]
    if not non_ws:
        return 1.0
    ascii_alpha = sum(1 for c in non_ws if c.isascii() and c.isalpha())
    return ascii_alpha / len(non_ws)


def py_search(rows: list[dict[str, Any]], query: str, case_sensitive: bool, max_results: int) -> tuple[int, list[dict[str, Any]]]:
    flags = 0 if case_sensitive else re.IGNORECASE
    pat = re.compile(re.escape(query.strip()), flags) if query.strip() else None
    matched = []
    for r in rows:
        if pat is None or pat.search(r["en"]) or pat.search(r["zh"]):
            matched.append(r)
    return len(matched), matched[:max_results]


def extract_html_js_core(html_text: str) -> str:
    m = re.search(r"<script>(.*?)</script>", html_text, re.DOTALL)
    if not m:
        raise RuntimeError("No <script> tag found in docs/index.html")
    return m.group(1)


def run_node_js_checks(js_core: str) -> dict[str, Any] | None:
    node_bin = shutil.which("node")
    if not node_bin:
        return None
    test_script = f"""
{js_core}

const fs = require("fs");
const corpus = JSON.parse(fs.readFileSync({json.dumps(str(CORPUS_JSON))}, "utf8"));

// 1. Case-insensitivity check in actual JS searchCorpus
const kws = ["Taiwan", "resilience", "security"];
const caseResults = {{}};
for (const kw of kws) {{
  const r1 = searchCorpus(corpus, {{ query: kw.toLowerCase(), caseSensitive: false, maxResults: 5000 }});
  const r2 = searchCorpus(corpus, {{ query: kw.toUpperCase(), caseSensitive: false, maxResults: 5000 }});
  const r3 = searchCorpus(corpus, {{ query: kw[0].toUpperCase() + kw.slice(1).toLowerCase(), caseSensitive: false, maxResults: 5000 }});
  caseResults[kw] = [r1.totalMatched, r2.totalMatched, r3.totalMatched];
}}

// 2. Max_Results strict cap check in actual JS searchCorpus
const capChecks = [];
for (const cap of [1, 10, 50, 100]) {{
  const res = searchCorpus(corpus, {{ query: "Taiwan", caseSensitive: false, maxResults: cap }});
  capChecks.push({{
    cap,
    totalMatched: res.totalMatched,
    returned: res.items.length,
    ok: res.items.length === Math.min(res.totalMatched, cap) && res.items.length <= cap
  }});
}}

// 3. Adversarial HTML escaping & monolingual empty zh check in actual JS renderRowHtml
const advRow = {{
  en: '<script>alert("xss")</script> & A > B < C \\'quote\\'',
  zh: "",
  doc_id: 'TEST_<id>&"1"',
  source_org: "NATO",
  doc_type: "policy_doc",
  date: "2026-09-15",
  url: "https://example.com/?a=1&b=2",
  cosdist: null
}};
const {{ regex }} = buildMatcher("script", false, false);
const rendered = renderRowHtml(advRow, regex);
const xssSafe = !rendered.includes("<script>") && rendered.includes("&lt;mark&gt;") === false && rendered.includes("<mark>script</mark>") && rendered.includes("&lt;") && rendered.includes("&amp;");
const monoOk = rendered.includes("—（單語參照）") && !rendered.includes("null") && !rendered.includes("None");

console.log(JSON.stringify({{ caseResults, capChecks, xssSafe, monoOk }}));
"""
    proc = subprocess.run([node_bin, "-e", test_script], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def main() -> None:
    corpus_json: list[dict[str, Any]] = json.loads(CORPUS_JSON.read_text(encoding="utf-8"))
    df = pl.read_parquet(CORPUS_PARQUET)
    html_text = INDEX_HTML.read_text(encoding="utf-8")
    js_core = extract_html_js_core(html_text)
    node_res = run_node_js_checks(js_core)

    raw_files = sorted(RAW_DIR.glob("*.json"))
    bilingual_sources: list[tuple[Path, str, list[dict[str, Any]]]] = []
    mono_sources: list[tuple[Path, str, list[dict[str, Any]]]] = []
    raw_doc_counts: dict[str, int] = {}

    for rf in raw_files:
        articles = json.loads(rf.read_text(encoding="utf-8"))
        org = str(articles[0].get("source_org") or rf.stem).strip() if articles else rf.stem
        raw_doc_counts[rf.stem] = len(articles)
        is_bilingual = any(bool((a.get("text_zh") or "").strip()) for a in articles)
        if is_bilingual:
            bilingual_sources.append((rf, org, articles))
        else:
            mono_sources.append((rf, org, articles))

    results: list[tuple[str, bool, str]] = []

    # Check 1: Case-insensitive search consistency
    kw_details = []
    c1_pass = True
    for kw in ["Taiwan", "resilience", "security", "cooperation"]:
        n_low, _ = py_search(corpus_json, kw.lower(), False, 10000)
        n_up, _ = py_search(corpus_json, kw.upper(), False, 10000)
        n_tit, _ = py_search(corpus_json, kw.title(), False, 10000)
        ok = (n_low == n_up == n_tit) and (n_low > 0)
        if not ok:
            c1_pass = False
        kw_details.append(f"{kw}(lower={n_low}, upper={n_up}, title={n_tit})")
    if node_res is not None:
        for kw, counts in node_res["caseResults"].items():
            if not (counts[0] == counts[1] == counts[2] and counts[0] > 0):
                c1_pass = False
        js_note = f" | JS node verified: {node_res['caseResults']}"
    else:
        js_note = " | JS flags verified: caseSensitive ? 'g' : 'gi'"
        if 'const flags = caseSensitive ? "g" : "gi";' not in js_core:
            c1_pass = False
    results.append(("1. 大小寫搜尋一致性", c1_pass, ", ".join(kw_details) + js_note))

    # Check 2: Max_Results strict cap (no off-by-one)
    c2_pass = True
    cap_details = []
    for cap in [1, 10, 50, 100]:
        total_m, items = py_search(corpus_json, "Taiwan", False, cap)
        expected = min(total_m, cap)
        ok = len(items) == expected and len(items) <= cap
        if not ok:
            c2_pass = False
        cap_details.append(f"cap={cap}->got={len(items)}/{total_m}")
    if node_res is not None:
        for ch in node_res["capChecks"]:
            if not ch["ok"]:
                c2_pass = False
    elif ".slice(0, maxResults)" not in js_core:
        c2_pass = False
    results.append(("2. 結果筆數上限嚴格成立", c2_pass, ", ".join(cap_details)))

    # Check 3: HTML escaping & monolingual empty zh check
    null_zh_json = sum(1 for r in corpus_json if r.get("zh") is None or str(r.get("zh")) in ("None", "null"))
    null_en_json = sum(1 for r in corpus_json if r.get("en") is None or str(r.get("en")) in ("None", "null"))
    null_zh_pq = df.filter(pl.col("zh").is_null() | pl.col("zh").is_in(["None", "null"])).height
    mono_orgs = {org for _, org, _ in mono_sources}
    mono_rows = [r for r in corpus_json if r["source_org"] in mono_orgs]
    mono_zh_ok = len(mono_rows) > 0 and all(r["zh"] == "" and r["cosdist"] is None for r in mono_rows)
    has_escape_fn = all(ch in js_core for ch in ['"&amp;"', '"&lt;"', '"&gt;"', '"&quot;"', '"&#39;"'])
    has_placeholder = "—（單語參照）" in html_text
    node_escape_ok = True if node_res is None else (node_res["xssSafe"] and node_res["monoOk"])
    c3_pass = (
        null_zh_json == 0
        and null_en_json == 0
        and null_zh_pq == 0
        and mono_zh_ok
        and has_escape_fn
        and has_placeholder
        and node_escape_ok
    )
    results.append(
        (
            "3. HTML 跳脫與單語空值檢查",
            c3_pass,
            f"null_zh_json={null_zh_json}, null_zh_pq={null_zh_pq}, mono_rows={len(mono_rows)}, mono_zh_ok={mono_zh_ok}, node_xss_mono={node_escape_ok}",
        )
    )

    # Check 4: Bilingual purity check across all bilingual sources
    c4_pass = len(bilingual_sources) > 0
    bilingual_notes: list[str] = []
    for rf, org, articles in bilingual_sources:
        raw_bad = [
            a["doc_id"]
            for a in articles
            if not a.get("text_en", "").strip()
            or not a.get("text_zh", "").strip()
            or compute_en_ratio(a["text_zh"]) >= 0.90
        ]
        org_doc_ids = {a["doc_id"] for a in articles}
        org_sents = [r for r in corpus_json if r["doc_id"] in org_doc_ids]
        sent_bad = [
            r["doc_id"]
            for r in org_sents
            if not r["en"].strip() or not r["zh"].strip() or compute_en_ratio(r["zh"]) >= 0.90
        ]
        moses_en = MOSES_DIR / f"{rf.stem}.en.txt"
        moses_zh = MOSES_DIR / f"{rf.stem}.zh.txt"
        if moses_en.exists() and moses_zh.exists():
            sep_en = moses_en.read_text(encoding="utf-8").splitlines().count("-" * 30)
            sep_zh = moses_zh.read_text(encoding="utf-8").splitlines().count("-" * 30)
            moses_ok = sep_en == sep_zh == max(0, len(articles) - 1)
        else:
            sep_en = sep_zh = -1
            moses_ok = False
        src_ok = len(articles) > 0 and len(raw_bad) == 0 and len(sent_bad) == 0 and moses_ok and len(org_sents) > 0
        if not src_ok:
            c4_pass = False
        bilingual_notes.append(
            f"{rf.stem}(docs={len(articles)}, raw_bad={len(raw_bad)}, sents={len(org_sents)}, sent_bad={len(sent_bad)}, moses=({sep_en},{sep_zh}))"
        )
    results.append(("4. 雙語純度檢查", c4_pass, " | ".join(bilingual_notes)))

    # Check 5: Label completeness check
    date_re = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    bad_labels_json = [
        r
        for r in corpus_json
        if not r.get("doc_id")
        or not r.get("source_org")
        or not r.get("doc_type")
        or not str(r.get("url", "")).startswith(("http://", "https://"))
        or not date_re.match(str(r.get("date", "")))
    ]
    bad_labels_pq = df.filter(
        pl.col("doc_id").is_null()
        | (pl.col("doc_id") == "")
        | pl.col("source_org").is_null()
        | (pl.col("source_org") == "")
        | pl.col("url").is_null()
        | ~pl.col("url").str.starts_with("http")
        | ~pl.col("date").str.contains(r"^\d{4}-\d{2}-\d{2}$")
    ).height
    c5_pass = len(corpus_json) == df.height > 0 and len(bad_labels_json) == 0 and bad_labels_pq == 0
    results.append(
        (
            "5. 標籤完整性檢查",
            c5_pass,
            f"json_rows={len(corpus_json)}, parquet_rows={df.height}, bad_json={len(bad_labels_json)}, bad_pq={bad_labels_pq}",
        )
    )

    # Print report
    print("=== 語料庫自動化驗收測試結果 ===")
    all_pass = True
    for name, ok, detail in results:
        status = "PASS" if ok else "FAIL"
        if not ok:
            all_pass = False
        print(f"[{status}] {name}: {detail}")

    org_counts = Counter(r["source_org"] for r in corpus_json)
    print("\n=== 統計摘要 ===")
    print(f"總句數: {len(corpus_json)} (Parquet shape: {df.shape})")
    print(f"機構句數分布: {dict(org_counts)}")
    print(f"原始文章數: {raw_doc_counts}")
    for _, org, _ in bilingual_sources:
        org_cos = [r["cosdist"] for r in corpus_json if r["source_org"] == org and r["cosdist"] is not None]
        if org_cos:
            print(
                f"{org} cosdist: mean={statistics.mean(org_cos):.4f}, "
                f"median={statistics.median(org_cos):.4f}, "
                f"min={min(org_cos):.4f}, max={max(org_cos):.4f}, "
                f">0.35={sum(1 for c in org_cos if c > 0.35)}"
            )

    print("\n=== 抽樣範例（各來源 x2）===")
    for _, org, _ in bilingual_sources:
        org_rows = [r for r in corpus_json if r["source_org"] == org]
        for sample in org_rows[:2]:
            print(f"[{org}] {sample['doc_id']} (cosdist={sample['cosdist']})")
            print(f"  EN: {sample['en']}")
            print(f"  ZH: {sample['zh']}")
    for sample in mono_rows[:2]:
        print(f"[{sample['source_org']}] {sample['doc_id']} (zh={repr(sample['zh'])}, cosdist={sample['cosdist']})")
        print(f"  EN: {sample['en']}")

    if not all_pass:
        sys.exit(1)


if __name__ == "__main__":
    main()
