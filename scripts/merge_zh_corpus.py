"""
合并原始语料（供 extract_hybrid_zh.py 使用）。默认按顺序拼接：
  data/raw/wiki_zh_depression.jsonl
  data/raw/zh_web_pages.jsonl
  data/raw/papers_zh_pdf.jsonl
缺失或空文件会跳过。主流程：根目录 run_pipeline.ps1 / scripts/run_pipeline.py
"""

import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "data" / "raw" / "zh_corpus_merged.jsonl"

DEFAULT_INPUTS = [
    ROOT / "data" / "raw" / "wiki_zh_depression.jsonl",
    ROOT / "data" / "raw" / "zh_web_pages.jsonl",
    ROOT / "data" / "raw" / "papers_zh_pdf.jsonl",
]


def normalize_for_fingerprint(s: str) -> str:
    t = (s or "").lower()
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"[^\w\u4e00-\u9fff]", "", t)
    return t


def content_fingerprint(title: str, abstract: str) -> str:
    base = f"{normalize_for_fingerprint(title)}|{normalize_for_fingerprint(abstract)[:2000]}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:24]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--inputs",
        type=Path,
        nargs="*",
        default=DEFAULT_INPUTS,
        help="JSONL files to concatenate (same schema: title, abstract, doc_id, ...).",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    seen_doc: set[tuple[str, str]] = set()
    seen_content: set[str] = set()
    n = 0
    dup_doc = 0
    dup_content = 0
    with args.out.open("w", encoding="utf-8") as fout:
        for path in args.inputs:
            if not path.is_file() or path.stat().st_size == 0:
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                source = str(row.get("source", "")).strip()
                doc_id = str(row.get("doc_id") or row.get("pmid") or "").strip()
                if not doc_id:
                    continue
                key = (source, doc_id)
                if key in seen_doc:
                    dup_doc += 1
                    continue
                title = str(row.get("title", "")).strip()
                abstract = str(row.get("abstract", "")).strip()
                fp = content_fingerprint(title, abstract)
                if fp in seen_content:
                    dup_content += 1
                    continue
                seen_doc.add(key)
                seen_content.add(fp)
                fout.write(json.dumps(row, ensure_ascii=False) + "\n")
                n += 1

    print(
        f"Merged {n} lines -> {args.out} "
        f"(dup_doc={dup_doc}, dup_content={dup_content})"
    )


if __name__ == "__main__":
    main()
