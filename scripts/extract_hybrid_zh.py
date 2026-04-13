"""
Hybrid Chinese extraction:
- Lexicon: high-confidence entity hits + categories (对齐 / 过滤基准).
- Stanza zh-hans NER: extra spans (多捞), types PRODUCT/EVENT/MISC/WORK_OF_ART,
  only in sentences that match a mental-health domain regex (提置信 / 降噪).
- Deduplicate: NER span dropped if exact match lexicon hit in same document.

Output schema compatible with export_neo4j_csv.py (cooccurrence.json).

主流程入口：仓库根目录 run_pipeline.ps1 或 python scripts/run_pipeline.py build
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEX = ROOT / "data" / "lexicon" / "depression_zh.json"
DEFAULT_IN = ROOT / "data" / "raw" / "zh_corpus_merged.jsonl"
DEFAULT_OUT = ROOT / "data" / "processed" / "cooccurrence.json"

# 仅在这些类型的句子里保留 NER（减少无关机构名、地名）
DOMAIN_SENT = re.compile(
    r"抑郁|焦虑|睡眠|情绪|自杀|自伤|心理|精神|情感|障碍|治疗|药物|抗抑郁|"
    r"患者|临床|诊断|症状|量表|咨询|疗法|卫生|健康"
)

# Stanza OntoNotes-style NER for zh: 保留可能与抑郁领域相关的类型
NER_TYPES_KEEP = frozenset({"PRODUCT", "EVENT", "MISC", "WORK_OF_ART"})

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import extract_cooccurrence as _ec

find_hits = _ec.find_hits
load_lexicon = _ec.load_lexicon
pairs_from_hits = _ec.pairs_from_hits

SENT_SPLIT = re.compile(r"[。！？；\n]+")

REL_PATTERNS = {
    "疾病症状": re.compile(r"症状|表现为|常见表现|可见|出现|伴有|主诉"),
    "疾病护理": re.compile(r"治疗|用于|缓解|改善|疗效|给药|处方|推荐|用药|护理|干预"),
    "疾病病因": re.compile(r"危险因素|风险因素|诱发|导致|相关因素|增加.*风险|易感|高危|病因"),
    "疾病并发症": re.compile(r"并发|共病|伴发|合并|共患"),
    "疾病预防": re.compile(r"预防|避免|减少|防止|防治|早筛|干预"),
    "疾病类型": re.compile(r"分型|亚型|类型|鉴别|相关"),
    "易发人群": re.compile(r"人群|高发|多发|青少年|老年|女性|男性|儿童|孕产"),
}


def all_lexicon_terms(lex: dict[str, list[str]]) -> set[str]:
    s: set[str] = set()
    for terms in lex.values():
        s.update(terms)
    return s


def ner_category(ner_type: str) -> str:
    return f"ner_{ner_type.lower()}"


def collect_ner_spans(doc, lex_terms: set[str], lex_hits_flat: set[str]) -> dict[str, set[str]]:
    """Returns extra categories -> entity names (from NER)."""
    extra: dict[str, set[str]] = defaultdict(set)
    for sent in doc.sentences:
        stext = sent.text
        if not DOMAIN_SENT.search(stext):
            continue
        for ent in sent.ents:
            if ent.type not in NER_TYPES_KEEP:
                continue
            name = ent.text.strip()
            if len(name) < 2 or len(name) > 48:
                continue
            if name in lex_hits_flat:
                continue
            if name in lex_terms:
                continue
            cat = ner_category(ent.type)
            extra[cat].add(name)
    return extra


def collect_spacy_spans(text: str, nlp_spacy, lex_terms: set[str], lex_hits_flat: set[str]) -> dict[str, set[str]]:
    extra: dict[str, set[str]] = defaultdict(set)
    if nlp_spacy is None:
        return extra
    try:
        doc = nlp_spacy(text)
    except Exception:
        return extra
    for ent in getattr(doc, "ents", []):
        name = (ent.text or "").strip()
        if len(name) < 2 or len(name) > 48:
            continue
        if name in lex_hits_flat or name in lex_terms:
            continue
        if not DOMAIN_SENT.search(name):
            continue
        cat = ner_category(getattr(ent, "label_", "MISC"))
        extra[cat].add(name)
    return extra


def merge_hits(
    lex_hits: dict[str, set[str]],
    ner_hits: dict[str, set[str]],
) -> dict[str, set[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    for c, names in lex_hits.items():
        for n in names:
            out[c].add(n)
    for c, names in ner_hits.items():
        for n in names:
            out[c].add(n)
    return out


def split_sentences(text: str) -> list[str]:
    out: list[str] = []
    for s in SENT_SPLIT.split(text):
        s = s.strip()
        if s:
            out.append(s)
    return out


def orient_by_category(
    ca: str,
    na: str,
    cb: str,
    nb: str,
    start_cat: str,
    end_cat: str,
) -> Optional[Tuple[Tuple[str, str], Tuple[str, str]]]:
    a = (ca, na)
    b = (cb, nb)
    if ca == start_cat and cb == end_cat:
        return a, b
    if cb == start_cat and ca == end_cat:
        return b, a
    return None


def infer_sentence_relation(
    sent: str,
    ca: str,
    na: str,
    cb: str,
    nb: str,
) -> Optional[Tuple[str, Tuple[str, str], Tuple[str, str]]]:
    pair = frozenset({ca, cb})

    if pair == frozenset({"symptom", "disorder"}) and REL_PATTERNS["疾病症状"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "symptom", "disorder")
        if oriented:
            return "疾病症状", oriented[0], oriented[1]
    if pair == frozenset({"drug", "disorder"}) and REL_PATTERNS["疾病护理"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "drug", "disorder")
        if oriented:
            return "疾病治疗", oriented[0], oriented[1]
    if pair == frozenset({"drug_class", "disorder"}) and REL_PATTERNS["疾病护理"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "drug_class", "disorder")
        if oriented:
            return "疾病治疗", oriented[0], oriented[1]
    if pair == frozenset({"psychotherapy", "disorder"}) and REL_PATTERNS["疾病护理"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "psychotherapy", "disorder")
        if oriented:
            return "疾病治疗", oriented[0], oriented[1]
    if pair == frozenset({"comorbidity", "disorder"}) and REL_PATTERNS["疾病并发症"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "disorder", "comorbidity")
        if oriented:
            return "疾病并发症", oriented[0], oriented[1]
    if pair == frozenset({"risk_and_stressor", "disorder"}) and REL_PATTERNS["疾病病因"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "risk_and_stressor", "disorder")
        if oriented:
            return "疾病病因", oriented[0], oriented[1]
    if pair == frozenset({"risk_and_stressor", "disorder"}) and REL_PATTERNS["疾病预防"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "risk_and_stressor", "disorder")
        if oriented:
            return "疾病预防", oriented[0], oriented[1]
    if pair == frozenset({"risk_and_stressor", "disorder"}) and REL_PATTERNS["易发人群"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "risk_and_stressor", "disorder")
        if oriented:
            return "易发人群", oriented[0], oriented[1]
    if pair == frozenset({"scale", "disorder"}) and REL_PATTERNS["疾病护理"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "scale", "disorder")
        if oriented:
            return "疾病护理", oriented[0], oriented[1]
    if pair == frozenset({"drug", "drug_class"}) and REL_PATTERNS["疾病护理"].search(sent):
        oriented = orient_by_category(ca, na, cb, nb, "drug", "drug_class")
        if oriented:
            return "疾病治疗", oriented[0], oriented[1]
    if ca == cb == "disorder" and REL_PATTERNS["疾病类型"].search(sent):
        a = (ca, na)
        b = (cb, nb)
        if a[1] <= b[1]:
            return "疾病类型", a, b
        return "疾病类型", b, a

    return None


def has_dependency_signal(sentence, name_a: str, name_b: str) -> bool:
    if not sentence or not getattr(sentence, "words", None):
        return False
    target_rels = {"nsubj", "obj", "obl", "nmod", "amod"}
    words = sentence.words
    for w in words:
        if getattr(w, "deprel", "") not in target_rels:
            continue
        head_idx = int(getattr(w, "head", 0) or 0)
        if head_idx <= 0 or head_idx > len(words):
            continue
        hw = words[head_idx - 1]
        wt = (getattr(w, "text", "") or "").strip()
        ht = (getattr(hw, "text", "") or "").strip()
        if not wt or not ht:
            continue
        if (wt in name_a and ht in name_b) or (wt in name_b and ht in name_a):
            return True
    return False


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--in", dest="in_path", type=Path, default=DEFAULT_IN)
    parser.add_argument("--lexicon", type=Path, default=DEFAULT_LEX)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--no-ner",
        action="store_true",
        help="Lexicon only (no Stanza; faster, no extra download).",
    )
    parser.add_argument(
        "--no-cooccur-fallback",
        action="store_true",
        help="Disable category fallback. By default fallback is on to avoid sparse edges.",
    )
    args = parser.parse_args()

    lex = load_lexicon(args.lexicon, "zh")
    lex_flat = all_lexicon_terms(lex)

    nlp = None
    dep_enabled = False
    nlp_spacy = None
    if not args.no_ner:
        import stanza

        try:
            nlp = stanza.Pipeline(
                "zh-hans",
                processors="tokenize,ner,pos,lemma,depparse",
                download_method=stanza.DownloadMethod.REUSE_RESOURCES,
                verbose=False,
            )
            dep_enabled = True
        except Exception:
            # Fallback to lightweight NER pipeline when dependency resources are unavailable.
            nlp = stanza.Pipeline(
                "zh-hans",
                processors="tokenize,ner",
                download_method=stanza.DownloadMethod.REUSE_RESOURCES,
                verbose=False,
            )
            dep_enabled = False
        try:
            import spacy

            nlp_spacy = spacy.load("zh_core_web_sm")
        except Exception:
            nlp_spacy = None

    edge_docs: dict[tuple[str, tuple[str, str], tuple[str, str]], set[str]] = defaultdict(set)
    node_meta: dict[tuple[str, str], str] = {}
    stats: dict[str, int] = {"docs": 0}

    if not args.in_path.is_file():
        print(f"Missing input {args.in_path}; run merge_zh_corpus.py first.")
        return

    for line in args.in_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        text = f"{row.get('title', '')} {row.get('abstract', '')}"
        doc_id = str(row.get("doc_id") or row.get("pmid") or row.get("title") or "")
        stats["docs"] += 1

        lex_hits = find_hits(text, lex, "zh")
        lex_hits_flat: set[str] = set()
        for names in lex_hits.values():
            lex_hits_flat.update(names)

        ner_hits: dict[str, set[str]] = defaultdict(set)
        stanza_doc = None
        if nlp is not None:
            try:
                stanza_doc = nlp(text)
            except Exception:
                stanza_doc = None
            if stanza_doc is not None:
                ner_hits = collect_ner_spans(stanza_doc, lex_flat, lex_hits_flat)
        spacy_hits = collect_spacy_spans(text, nlp_spacy, lex_flat, lex_hits_flat)

        hits = merge_hits(merge_hits(lex_hits, ner_hits), spacy_hits)

        for cat, names in hits.items():
            for n in names:
                node_meta[(cat, n)] = cat

        # 句级关系抽取（优先语义关系）
        sentence_hits: list[tuple[str, dict[str, set[str]]]] = []
        sentences = split_sentences(text)
        for sent in sentences:
            h = find_hits(sent, lex, "zh")
            if h:
                sentence_hits.append((sent, h))

        for sent, sh in sentence_hits:
            for ca, na, cb, nb, p in pairs_from_hits(sh, doc_id):
                inferred = infer_sentence_relation(sent, ca, na, cb, nb)
                if inferred is not None:
                    rel_type, start, end = inferred
                    edge_docs[(rel_type, start, end)].add(p)

        # 依存句法关系抽取（基于句法依赖信号补充关系）
        if stanza_doc is not None and dep_enabled:
            from neo4j_rel_map import map_cooccurrence_edge

            for sent in stanza_doc.sentences:
                sh = find_hits(sent.text or "", lex, "zh")
                if not sh:
                    continue
                for ca, na, cb, nb, p in pairs_from_hits(sh, doc_id):
                    if not has_dependency_signal(sent, na, nb):
                        continue
                    src = f"{ca}:{na}"
                    dst = f"{cb}:{nb}"
                    rel_type, start_id, end_id = map_cooccurrence_edge(ca, cb, src, dst)
                    start = tuple(start_id.split(":", 1))
                    end = tuple(end_id.split(":", 1))
                    edge_docs[(rel_type, start, end)].add(p)

        # 可选：回退到类别共现，避免过于稀疏
        if not args.no_cooccur_fallback:
            from neo4j_rel_map import map_cooccurrence_edge

            for ca, na, cb, nb, p in pairs_from_hits(hits, doc_id):
                src = f"{ca}:{na}"
                dst = f"{cb}:{nb}"
                rel_type, start_id, end_id = map_cooccurrence_edge(ca, cb, src, dst)
                start = tuple(start_id.split(":", 1))  # (cat, name)
                end = tuple(end_id.split(":", 1))
                edge_docs[(rel_type, start, end)].add(p)

    ner_nodes = sum(1 for c, _ in node_meta if str(c).startswith("ner_"))
    stats["nodes_total"] = len(node_meta)
    stats["nodes_ner"] = ner_nodes
    stats["nodes_lexicon"] = len(node_meta) - ner_nodes

    payload = {
        "lang": "zh",
        "mode": "lexicon+stanza_ner" if nlp else "lexicon_only",
        "stats": stats,
        "nodes": [{"category": c, "name": n, "id": f"{c}:{n}"} for (c, n) in sorted(node_meta.keys())],
        "edges": [
            {
                "src": f"{a[0]}:{a[1]}",
                "dst": f"{b[0]}:{b[1]}",
                "rel_type": rel_type,
                "src_cat": a[0],
                "src_name": a[1],
                "dst_cat": b[0],
                "dst_name": b[1],
                "weight": len(docs),
                "sample_doc_ids": sorted(docs)[:5],
            }
            for (rel_type, a, b), docs in sorted(edge_docs.items(), key=lambda x: -len(x[1]))
        ],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Nodes: {len(payload['nodes'])}, edges: {len(payload['edges'])} -> {args.out} | {stats}",
    )


if __name__ == "__main__":
    main()
