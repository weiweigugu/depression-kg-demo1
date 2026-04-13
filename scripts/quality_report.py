"""
Generate a quick quality report for fetched corpus and Neo4j CSV exports.

Usage:
  python scripts/quality_report.py
"""

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
IMPORT_DIR = ROOT / "data" / "neo4j_import"

RAW_FILES = [
    "wiki_zh_depression.jsonl",
    "zh_web_pages.jsonl",
    "zh_corpus_merged.jsonl",
]

TITLE_BLACKLIST = (
    "首页",
    "网站首页",
    "新闻中心",
    "委领导",
    "机构设置",
    "联系我们",
    "免责声明",
    "版权声明",
    "网站地图",
)

GARBLED_RE = re.compile(r"(Ã|ä¸|å|ç|�)")


def read_jsonl(path: Path) -> list[dict]:
    out: list[dict] = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def raw_summary() -> None:
    print("== Raw Corpus Summary ==")
    for fn in RAW_FILES:
        rows = read_jsonl(RAW_DIR / fn)
        print(f"{fn}: {len(rows)}")

    merged = read_jsonl(RAW_DIR / "zh_corpus_merged.jsonl")
    src = Counter()
    dom = Counter()
    for r in merged:
        s = str(r.get("source", "")).strip()
        if s:
            src[s] += 1
        u = str(r.get("url", "")).strip()
        if u:
            d = urlparse(u).netloc.lower().strip()
            if d:
                dom[d] += 1
    print("source_distribution:", dict(src))
    print("top_domains:", dom.most_common(10))


def web_quality_summary() -> None:
    print("\n== Web Quality Checks ==")
    rows = read_jsonl(RAW_DIR / "zh_web_pages.jsonl")
    bad_title = []
    garbled = []
    short_docs = []
    for r in rows:
        title = str(r.get("title", "")).strip()
        text = str(r.get("abstract", "")).strip()
        if any(k in title for k in TITLE_BLACKLIST):
            bad_title.append(title)
        if GARBLED_RE.search(title):
            garbled.append(title)
        if len(text) < 180:
            short_docs.append(title)

    print("web_docs:", len(rows))
    print("blacklist_title_hits:", len(bad_title))
    print("garbled_title_hits:", len(garbled))
    print("short_text_hits(<180 chars):", len(short_docs))
    if bad_title:
        print("bad_title_samples:", bad_title[:5])
    if garbled:
        print("garbled_title_samples:", garbled[:5])


def csv_summary() -> None:
    print("\n== Neo4j CSV Summary ==")
    nodes_path = IMPORT_DIR / "nodes.csv"
    rels_path = IMPORT_DIR / "relationships.csv"
    if not nodes_path.exists() or not rels_path.exists():
        print("nodes.csv or relationships.csv missing")
        return

    with nodes_path.open(encoding="utf-8", newline="") as f:
        nodes = list(csv.DictReader(f))
    with rels_path.open(encoding="utf-8", newline="") as f:
        rels = list(csv.DictReader(f))

    node_cats = Counter(r.get("category", "") for r in nodes)
    rel_types = Counter(r.get("relType", "") for r in rels)
    node_ids = {r.get("entityId", "").strip() for r in nodes if r.get("entityId", "").strip()}

    missing_endpoint = 0
    for r in rels:
        s = r.get("startId", "").strip()
        e = r.get("endId", "").strip()
        if s not in node_ids or e not in node_ids:
            missing_endpoint += 1

    print("nodes:", len(nodes))
    print("relationships:", len(rels))
    print("node_categories:", node_cats.most_common())
    print("relationship_types:", rel_types.most_common())
    print("rels_with_missing_endpoint:", missing_endpoint)

    warnings = []
    if len(nodes) < 200:
        warnings.append("node_count_low(<200)")
    if len(rels) < 1000:
        warnings.append("relationship_count_low(<1000)")
    if missing_endpoint > 0:
        warnings.append("relationship_endpoint_integrity_issue")
    if warnings:
        print("warnings:", warnings)
    else:
        print("warnings: none")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-web-check", action="store_true")
    args = parser.parse_args()

    raw_summary()
    if not args.skip_web_check:
        web_quality_summary()
    csv_summary()


if __name__ == "__main__":
    main()
