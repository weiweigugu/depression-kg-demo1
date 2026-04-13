"""
Convert local PDF papers into JSONL corpus rows.

Output schema matches other raw sources:
  doc_id, title, abstract, source, url
"""

import argparse
import hashlib
import json
import re
from pathlib import Path

import fitz
from pypdf import PdfReader


def cjk_score(text: str) -> int:
    return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")


def cjk_ratio(text: str) -> float:
    if not text:
        return 0.0
    return cjk_score(text) / max(1, len(text))


def try_repair_mojibake(text: str) -> str:
    if not text:
        return text
    # Be conservative: many PDFs already extract correctly.
    # Only attempt re-decoding when original text looks clearly mojibake-like.
    bad_fragments = ("Ã", "ä¸", "å", "ç", "�")
    looks_broken = any(x in text for x in bad_fragments) or cjk_ratio(text) < 0.02
    if not looks_broken:
        return text
    candidates = [text]
    try:
        candidates.append(text.encode("utf-8", errors="ignore").decode("gbk", errors="ignore"))
    except Exception:
        pass
    try:
        candidates.append(text.encode("utf-8", errors="ignore").decode("gb18030", errors="ignore"))
    except Exception:
        pass
    best = max(candidates, key=cjk_score)
    if cjk_score(best) <= cjk_score(text):
        return text
    return best


def normalize_text(text: str) -> str:
    t = (text or "").replace("\r", "\n")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def line_quality_ok(line: str) -> bool:
    s = (line or "").strip()
    if not s:
        return False
    # Drop obvious mojibake/noise lines.
    bad_markers = ("锟", "�", "\\x00")
    if any(m in s for m in bad_markers):
        return False
    # Keep mostly Chinese lines; allow short section headers.
    if len(s) <= 8:
        return True
    return cjk_ratio(s) >= 0.08


def clean_pdf_text(text: str) -> str:
    lines = [x.strip() for x in (text or "").splitlines()]
    kept = [x for x in lines if line_quality_ok(x)]
    return normalize_text("\n".join(kept))


def extract_pdf_text_pypdf(pdf_path: Path) -> str:
    reader = PdfReader(str(pdf_path))
    parts: list[str] = []
    for page in reader.pages:
        raw = page.extract_text() or ""
        fixed = try_repair_mojibake(raw)
        if fixed:
            parts.append(fixed)
    text = clean_pdf_text("\n".join(parts))
    return text


def extract_pdf_text_fitz(pdf_path: Path) -> str:
    parts: list[str] = []
    doc = fitz.open(str(pdf_path))
    try:
        for page in doc:
            raw = page.get_text("text") or ""
            fixed = try_repair_mojibake(raw)
            if fixed:
                parts.append(fixed)
    finally:
        doc.close()
    return clean_pdf_text("\n".join(parts))


def extract_pdf_text(pdf_path: Path, max_chars: int) -> str:
    t1 = extract_pdf_text_pypdf(pdf_path)
    t2 = extract_pdf_text_fitz(pdf_path)
    # Prefer cleaner extraction with higher Chinese ratio and longer useful text.
    s1 = cjk_score(t1) + min(len(t1), 20000) // 20
    s2 = cjk_score(t2) + min(len(t2), 20000) // 20
    text = t1 if s1 >= s2 else t2
    if max_chars > 0:
        return text[:max_chars]
    return text


def make_doc_id(pdf_path: Path) -> str:
    h = hashlib.sha256(str(pdf_path.resolve()).encode("utf-8")).hexdigest()[:16]
    return f"pdf_{h}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("data/raw/papers_zh_pdf.jsonl"))
    parser.add_argument("--max-chars", type=int, default=20000, help="Max chars per paper text.")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--min-text-len", type=int, default=300, help="Minimum extracted text length.")
    args = parser.parse_args()

    pdfs = sorted(args.pdf_dir.glob("*.pdf"))
    if not pdfs:
        print(f"No pdf found in {args.pdf_dir}")
        return

    existing: dict[str, dict] = {}
    if not args.overwrite and args.out.exists() and args.out.stat().st_size > 0:
        for line in args.out.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            doc_id = str(row.get("doc_id", "")).strip()
            if doc_id:
                existing[doc_id] = row

    kept = 0
    for pdf in pdfs:
        text = extract_pdf_text(pdf, args.max_chars)
        if len(text) < args.min_text_len:
            continue
        title = pdf.stem
        doc_id = make_doc_id(pdf)
        existing[doc_id] = {
            "doc_id": doc_id,
            "title": title,
            "abstract": text,
            "source": "pdf_local_zh",
            "url": str(pdf),
        }
        kept += 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as f:
        for row in existing.values():
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"Wrote {len(existing)} rows to {args.out} (pdf_total={len(pdfs)}, kept={kept})")


if __name__ == "__main__":
    main()

