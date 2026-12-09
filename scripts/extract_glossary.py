import csv
import glob
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

RAW_DIR = Path("data/raw")
CORPUS_JSON = Path("docs/corpus.json")
OUT_DIR = Path("data/glossary")
CANDIDATE_CSV = OUT_DIR / "glossary_candidates.csv"
FINAL_TXT = OUT_DIR / "policy_terms.txt"

# 政策與戰略名詞常見尾綴
POLICY_SUFFIXES = (
    "政策|計畫|方案|戰略|倡議|行動|委員會|演習|機制|條例|協定|備忘錄|"
    "架構|聯盟|對話|宣言|白皮書|綱領|專案|體系|工程|論壇|伙伴關係|夥伴關係"
)

# 排除引號內的純說話動詞或無意義短句
STOP_WORDS = {"表示", "指出", "強調", "認為", "提到", "說明", "感謝", "歡迎", "台灣", "臺灣", "我國", "政府", "總統"}


def load_zh_texts():
    """從 data/raw/*.json 讀取所有繁體中文標題與內文"""
    texts = []
    for path in sorted(glob.glob(str(RAW_DIR / "*.json"))):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for doc in data:
            title_zh = doc.get("title_zh", "").strip()
            text_zh = doc.get("text_zh", "").strip()
            if title_zh:
                texts.append(title_zh)
            if text_zh:
                texts.extend([p.strip() for p in text_zh.split("\n\n") if p.strip()])
    return texts


def extract_tier1_rules(texts):
    """方法 1：全形引號/書名號 + 政策尾綴 Regex（最高精準度）"""
    counts = Counter()
    examples = {}

    # 規則 A：抓取「...」與《...》內的 2~18 字專有名詞
    quote_pat = re.compile(r"[「《]([\u4e00-\u9fa5A-Za-z0-9\-・]{2,18})[」》]")
    # 規則 B：抓取無引號但結尾為政策尾綴的 3~12 字詞組
    suffix_pat = re.compile(rf"([\u4e00-\u9fa5]{{2,10}}(?:{POLICY_SUFFIXES}))")

    for line in texts:
        for m in quote_pat.findall(line):
            if m not in STOP_WORDS and not m.isdigit():
                counts[m] += 1
                examples.setdefault(m, line[:60])

        for m in suffix_pat.findall(line):
            # 過濾掉前面帶有常見動詞或介詞的誤抓（如「推動相關計畫」）
            cleaned = re.sub(r"^(?:推動|執行|落實|加強|強化|進行|啟動|提出|建立|發展|相關|各項|重大|重要|國家|整體)", "", m)
            if 3 <= len(cleaned) <= 12 and cleaned not in STOP_WORDS:
                counts[cleaned] += 1
                examples.setdefault(cleaned, line[:60])

    return counts, examples


def extract_tier2_bilingual():
    """方法 2：利用 docs/corpus.json 英文連續大寫專有名詞回推中文句"""
    bilingual_hits = []
    if not CORPUS_JSON.exists():
        return bilingual_hits

    with open(CORPUS_JSON, encoding="utf-8") as f:
        pairs = json.load(f)

    # 匹配英文連續 2 個以上首字母大寫單字（如 Defense Resilience Committee）
    cap_pat = re.compile(r"\b(?:[A-Z][a-z]+(?:\s+(?:of|and|the|for|in|on|to)\s+)?){2,}[A-Z][a-z]+\b")

    for row in pairs:
        en = row.get("en", "")
        zh = row.get("zh", "")
        if not en or not zh:
            continue
        caps = cap_pat.findall(en)
        # 排除句首單純人名/機構名（如 President Lai, Ministry of Foreign Affairs）
        filtered_caps = [
            c.strip() for c in caps
            if not any(prefix in c for prefix in ["President ", "Vice President", "Ministry of", "Minister ", "Taiwan", "United States"])
        ]
        if filtered_caps:
            bilingual_hits.append((filtered_caps[0], zh, en[:80]))

    return bilingual_hits


def extract_tier3_ngrams(texts, existing_terms, top_k=80):
    """方法 3：高頻 3~6 字中文 N-gram 挖掘概念型軍事/戰略術語"""
    ngram_counts = Counter()
    examples = {}

    for line in texts:
        # 僅保留純中文連續片段
        chunks = re.findall(r"[\u4e00-\u9fa5]{3,}", line)
        for chunk in chunks:
            for n in range(3, 7):
                for i in range(len(chunk) - n + 1):
                    gram = chunk[i : i + n]
                    if gram in existing_terms:
                        continue
                    if any(gram.startswith(s) or gram.endswith(s) for s in ["的", "了", "與", "及", "在", "為", "對", "將", "並", "以", "也", "都", "更", "最"]):
                        continue
                    ngram_counts[gram] += 1
                    examples.setdefault(gram, line[:60])

    # 僅保留出現 >= 3 次的高頻候選詞
    filtered = {k: v for k, v in ngram_counts.items() if v >= 3}
    return Counter(filtered).most_common(top_k), examples


def build_candidates():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    texts = load_zh_texts()
    if not texts:
        print("⚠️ 找不到中文語料，請確認 data/raw/*.json 是否存在且包含 title_zh / text_zh。")
        return

    tier1_counts, tier1_ex = extract_tier1_rules(texts)
    tier2_hits = extract_tier2_bilingual()
    tier3_list, tier3_ex = extract_tier3_ngrams(texts, set(tier1_counts.keys()))

    rows = []

    # 1. 寫入 Tier 1（預設 keep = 1，直接保留）
    for term, freq in tier1_counts.most_common():
        rows.append({
            "keep": "1",
            "tier": "Tier1_規則匹配(高準確)",
            "term_zh": term,
            "en_hint": "",
            "freq": freq,
            "context": tier1_ex[term],
        })

    # 2. 寫入 Tier 2（雙語大寫線索，預設 keep = 0 供人工挑詞）
    seen_zh = set()
    for en_cap, zh_sent, en_sent in tier2_hits:
        if zh_sent in seen_zh:
            continue
        seen_zh.add(zh_sent)
        rows.append({
            "keep": "0",
            "tier": "Tier2_英文大寫句對照",
            "term_zh": f"【請從右欄剪下專有名詞】",
            "en_hint": en_cap,
            "freq": 1,
            "context": f"{zh_sent} || {en_sent}",
        })

    # 3. 寫入 Tier 3（高頻 N-gram，預設 keep = 0 供人工挑詞）
    for term, freq in tier3_list:
        rows.append({
            "keep": "0",
            "tier": "Tier3_高頻複合詞補充",
            "term_zh": term,
            "en_hint": "",
            "freq": freq,
            "context": tier3_ex[term],
        })

    # 使用 utf-8-sig 確保 Excel 直接雙擊開啟不會亂碼
    with open(CANDIDATE_CSV, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["keep", "tier", "term_zh", "en_hint", "freq", "context"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"✅ 已產出候選清單：{CANDIDATE_CSV}")
    print(f"   - Tier 1 規則匹配：{len(tier1_counts)} 筆（預設保留 keep=1）")
    print(f"   - Tier 2 雙語大寫句：{len(seen_zh)} 筆（預設 keep=0）")
    print(f"   - Tier 3 高頻複合詞：{len(tier3_list)} 筆（預設 keep=0）")


def export_final_glossary():
    """讀取審核後的 CSV，將 keep=1 的詞彙匯出成純文字詞典"""
    if not CANDIDATE_CSV.exists():
        print(f"⚠️ 找不到 {CANDIDATE_CSV}，請先執行產生候選清單。")
        return

    terms = []
    with open(CANDIDATE_CSV, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get("keep", "").strip() == "1":
                term = row.get("term_zh", "").strip()
                if term and not term.startswith("【"):
                    terms.append(term)

    # 依字數由長到短排序（避免短詞優先匹配吃掉長詞），並去重
    unique_terms = sorted(set(terms), key=lambda x: (-len(x), x))

    with open(FINAL_TXT, "w", encoding="utf-8") as f:
        for t in unique_terms:
            f.write(t + "\n")

    print(f"🎉 已匯出最終斷詞詞典：{FINAL_TXT}（共 {len(unique_terms)} 個專有名詞）")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "export":
        export_final_glossary()
    else:
        build_candidates()