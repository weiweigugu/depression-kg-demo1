"""
读取 data/processed/cooccurrence.json（由 extract_hybrid_zh.py 生成），
写出 data/neo4j_import/nodes.csv 与 relationships.csv。
入库：优先 python scripts/import_neo4j.py；或在 Browser 执行 scripts/neo4j_load_csv.cypher。
"""

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Optional, Tuple

from neo4j_rel_map import ALLOWED_REL_TYPES, map_cooccurrence_edge

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_IN = ROOT / "data" / "processed" / "cooccurrence.json"
DEFAULT_DIR = ROOT / "data" / "neo4j_import"
DEFAULT_LEX = ROOT / "data" / "lexicon" / "depression_zh.json"
DEFAULT_CORPUS = ROOT / "data" / "raw" / "zh_corpus_merged.jsonl"

DESC_TITLE_PRIORITY = {
    "抑郁症": ["抑郁症", "重性抑郁障碍", "忧郁症"],
    "产后抑郁症": ["产后抑郁症", "postpartum depression"],
    "季节性情感障碍": ["季节性情感障碍", "季节性情绪障碍"],
    "焦虑障碍": ["焦虑障碍"],
}

SCHEMA_ENTITY_CATS = {
    "疾病",
    "并发症",
    "症状",
    "病因",
    "检查方法",
    "治疗方法",
    "发病人群",
    "预防方法",
    "护理方法",
}

# 用于补齐图中类别覆盖（权重=1，sample_doc_ids=prior:*）
SUPPLEMENTAL_TERMS = {
    "发病人群": [
        "青少年",
        "老年人",
        "孕产妇",
        "女性",
        "男性",
        "儿童",
        "大学生",
        "慢性病患者",
        "独居人群",
        "高压职业人群",
    ],
    "预防方法": [
        "规律作息",
        "适量运动",
        "压力管理",
        "社会支持",
        "限制酒精摄入",
        "建立稳定社交联系",
        "保持睡眠卫生",
        "定期心理筛查",
        "情绪日志记录",
        "减少长期熬夜",
    ],
    "护理方法": [
        "心理护理",
        "睡眠管理",
        "用药依从性管理",
        "随访复诊",
        "危机干预",
        "家庭支持护理",
        "复发监测",
        "健康教育",
        "行为激活训练",
        "日常功能康复训练",
    ],
    "检查方法": ["PHQ-9", "HAMD", "MADRS", "BDI"],
}

ABBREV_NAME_MAP = {
    "PHQ-9": "患者健康问卷（PHQ-9）",
    "HAMD": "汉密尔顿抑郁量表（HAMD）",
    "MADRS": "蒙哥马利抑郁评定量表（MADRS）",
    "BDI": "贝克抑郁量表（BDI）",
    "CES-D": "流调中心抑郁量表（CES-D）",
    "SSRI": "选择性5-羟色胺再摄取抑制剂（SSRI）",
    "SNRI": "5-羟色胺和去甲肾上腺素再摄取抑制剂（SNRI）",
    "NASSA": "去甲肾上腺素和特异性5-羟色胺能抗抑郁药（NASSA）",
}

DOC_DISEASE_KEYWORDS = (
    "症",
    "障碍",
    "综合征",
    "抑郁",
    "焦虑",
    "失眠",
    "精神",
    "情感",
    "心境",
)
DOC_TREATMENT_KEYWORDS = (
    "药",
    "药物",
    "抗抑郁",
    "抑制剂",
    "治疗",
    "疗法",
    "干预",
    "心理治疗",
    "电休克",
    "经颅磁",
)
DOC_CHECK_KEYWORDS = ("量表", "问卷", "筛查", "评定", "检查", "诊断")
DOC_POPULATION_KEYWORDS = ("人群", "青少年", "老年", "女性", "男性", "孕产", "儿童", "学生")
DOC_PREVENT_KEYWORDS = ("预防", "防治", "避免", "减少风险")
DOC_CARE_KEYWORDS = ("护理", "随访", "依从性", "复发监测", "健康教育")
DOMAIN_TEXT_RE = re.compile(
    r"抑郁|焦虑|心境|精神|心理健康|心理治疗|精神卫生|情绪障碍|睡眠障碍|"
    r"抗抑郁|认知行为|自杀|自伤|双相|情感障碍"
)
NOISE_NAME_RE = re.compile(
    r"图片|图集|图书推荐|QQ音乐|互联网|FriendSite|Photo|tupian|UploadPhotos|UploadFiles|"
    r"SendMail|Print\.asp|Comment\.asp|Search\.asp|ShowNew\.asp|友情链接|友情链接",
    re.I,
)
DOC_MODEL_LABELS = {
    "疾病": "disease",
    "治疗方法": "treatment method",
    "检查方法": "diagnostic method",
    "发病人群": "susceptible population",
    "预防方法": "prevention measure",
    "护理方法": "nursing care",
}


def normalize_name(name: str) -> str:
    n = (name or "").strip()
    return ABBREV_NAME_MAP.get(n, n)


def is_noise_entity(entity_id: str, name: str) -> bool:
    eid = (entity_id or "").strip().lower()
    n = (name or "").strip()
    if not n:
        return True
    if eid.startswith("ner_"):
        return True
    if NOISE_NAME_RE.search(n):
        return True
    if "\n" in n or ">>" in n:
        return True
    return False


def map_node_category(cat: str, name: str) -> Optional[str]:
    c = (cat or "").strip()
    n = (name or "").strip()
    if c == "disorder":
        return "疾病"
    if c == "symptom":
        return "症状"
    if c == "comorbidity":
        return "并发症"
    if c == "risk_and_stressor":
        pop_kw = ("青少年", "老年", "女性", "男性", "儿童", "孕", "产后", "学生", "人群")
        prev_kw = ("预防", "避免", "减少", "防止", "防治")
        care_kw = ("护理", "管理", "随访")
        if any(k in n for k in pop_kw):
            return "发病人群"
        if any(k in n for k in prev_kw):
            return "预防方法"
        if any(k in n for k in care_kw):
            return "护理方法"
        return "病因"
    if c == "scale":
        return "检查方法"
    if c in {"drug", "drug_class", "psychotherapy"}:
        return "治疗方法"
    if str(c).startswith("ner_"):
        return None
    return None


def load_lexicon(path: Path) -> dict:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def edge_rel_by_category(cat: str) -> str:
    if cat == "发病人群":
        return "易发人群"
    if cat == "预防方法":
        return "疾病预防"
    if cat == "护理方法":
        return "疾病护理"
    if cat == "治疗方法":
        return "疾病治疗"
    if cat == "病因":
        return "疾病病因"
    if cat == "并发症":
        return "疾病并发症"
    if cat == "症状":
        return "疾病症状"
    return "疾病护理"


def normalize_rel_by_semantics(start_id: str, end_id: str, rel_type: str) -> str:
    """
    语义纠偏：
    - 药物/药类/心理疗法相关默认归到「疾病治疗」
    - 量表(scale)相关保留「疾病护理」
    """
    if rel_type not in ALLOWED_REL_TYPES:
        return "疾病护理"
    s_cat = (start_id or "").split(":", 1)[0]
    e_cat = (end_id or "").split(":", 1)[0]
    pair = {s_cat, e_cat}
    if "scale" in pair:
        return rel_type if rel_type in {"疾病护理", "疾病预防"} else "疾病护理"
    if pair & {"drug", "drug_class", "psychotherapy"}:
        if rel_type in {"疾病护理", "易发人群"}:
            return "疾病治疗"
    return rel_type


REL_COMPAT = {
    "疾病症状": ({"症状"}, {"疾病"}),
    "疾病病因": ({"病因"}, {"疾病"}),
    "疾病并发症": ({"并发症"}, {"疾病"}),
    "易发人群": ({"发病人群"}, {"疾病"}),
    "疾病预防": ({"预防方法"}, {"疾病"}),
    "疾病治疗": ({"治疗方法"}, {"疾病"}),
    "疾病护理": ({"护理方法", "检查方法"}, {"疾病"}),
    "疾病类型": ({"疾病"}, {"疾病"}),
}


def infer_rel_from_schema(start_cat: str, end_cat: str) -> Optional[str]:
    if start_cat == "疾病" and end_cat == "疾病":
        return "疾病类型"
    if end_cat == "疾病":
        return edge_rel_by_category(start_cat)
    if start_cat == "疾病":
        return edge_rel_by_category(end_cat)
    return None


def enforce_edge_compatibility(
    start_id: str,
    end_id: str,
    rel_type: str,
    nodes_by_id: dict[str, dict],
) -> Optional[Tuple[str, str, str]]:
    if start_id not in nodes_by_id or end_id not in nodes_by_id:
        return None
    rel_type = normalize_rel_by_semantics(start_id, end_id, rel_type)
    if rel_type not in ALLOWED_REL_TYPES:
        rel_type = "疾病护理"
    sc = nodes_by_id[start_id]["category"]
    ec = nodes_by_id[end_id]["category"]
    allowed = REL_COMPAT.get(rel_type)
    if not allowed:
        return None
    src_allowed, dst_allowed = allowed
    if sc in src_allowed and ec in dst_allowed:
        return start_id, end_id, rel_type
    if ec in src_allowed and sc in dst_allowed:
        return end_id, start_id, rel_type

    inferred = infer_rel_from_schema(sc, ec)
    if not inferred:
        return None
    src_allowed, dst_allowed = REL_COMPAT[inferred]
    if sc in src_allowed and ec in dst_allowed:
        return start_id, end_id, inferred
    if ec in src_allowed and sc in dst_allowed:
        return end_id, start_id, inferred
    return None


def _clean_text(s: str) -> str:
    return (s or "").replace("\r", " ").replace("\n", " ").strip()


def _first_sentence(text: str, limit: int = 180) -> str:
    t = _clean_text(text)
    if not t:
        return ""
    parts = [x.strip() for x in re.split(r"[。！？!?；;]", t) if x.strip()]
    if parts:
        return parts[0][:limit]
    return t[:limit]


def _norm_for_match(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").lower())


def _title_matches_whitelist(disease_name: str, title: str) -> bool:
    aliases = DESC_TITLE_PRIORITY.get(disease_name, [disease_name])
    nt = _norm_for_match(title)
    for a in aliases:
        na = _norm_for_match(a)
        if not na:
            continue
        if nt == na:
            return True
        if nt.startswith(na + "（") or nt.startswith(na + "("):
            return True
    return False


def _bad_desc_title(title: str) -> bool:
    t = title or ""
    bad_kw = ("药", "治疗", "疗法", "量表", "问卷", "护理", "筛查", "指南")
    return any(k in t for k in bad_kw)


def infer_doc_node_category(title: str) -> Optional[str]:
    t = (title or "").strip()
    if not t:
        return None
    if any(k in t for k in DOC_CHECK_KEYWORDS):
        return "检查方法"
    if any(k in t for k in DOC_TREATMENT_KEYWORDS):
        return "治疗方法"
    if any(k in t for k in DOC_POPULATION_KEYWORDS):
        return "发病人群"
    if any(k in t for k in DOC_PREVENT_KEYWORDS):
        return "预防方法"
    if any(k in t for k in DOC_CARE_KEYWORDS):
        return "护理方法"
    if t.endswith(("症", "障碍", "综合征", "疾病")) or any(k in t for k in DOC_DISEASE_KEYWORDS):
        return "疾病"
    return None


def is_domain_text(text: str) -> bool:
    return bool(DOMAIN_TEXT_RE.search(_clean_text(text)))


def infer_doc_node_category_model(
    title: str,
    abstract: str,
    model_name: str,
    threshold: float,
    state: dict,
) -> Optional[str]:
    if not title:
        return None
    classifier = state.get("classifier")
    if classifier is None:
        try:
            from transformers import pipeline
        except Exception:
            return infer_doc_node_category(title)
        classifier = pipeline("zero-shot-classification", model=model_name)
        state["classifier"] = classifier
    text = _clean_text(f"{title} {abstract}")[:512]
    labels = list(DOC_MODEL_LABELS.values())
    out = classifier(text, candidate_labels=labels, hypothesis_template="This text is about {}.")
    top_label = out["labels"][0]
    top_score = float(out["scores"][0])
    if top_score < threshold:
        return None
    inv = {v: k for k, v in DOC_MODEL_LABELS.items()}
    return inv.get(top_label)


def _score_desc_candidate(name: str, title: str, abstract: str) -> int:
    if not abstract:
        return -10**6
    first = _first_sentence(abstract, limit=120)
    if name and name not in title and not first.startswith(name):
        return -10**6
    score = 0
    if title == name:
        score += 120
    elif title.startswith(name):
        score += 85
    elif name and name in title:
        score += 65

    lead = abstract[:90]
    if name and (f"{name}是" in lead or f"{name}（" in lead or f"{name}，" in lead):
        score += 35
    elif name and name in abstract:
        score += 10

    # Penalize subtype pages when looking for a broad disease.
    if name == "抑郁症" and any(k in title for k in ("产后", "季节性", "经前", "微笑")):
        score -= 60

    if len(abstract) < 30:
        score -= 20
    if title != name and _bad_desc_title(title) and not title.startswith(name):
        return -10**6
    return score


def load_corpus_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    if not path.is_file() or path.stat().st_size == 0:
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def term_doc_refs(term: str, corpus_rows: list[dict], limit: int = 8) -> list[str]:
    refs: list[str] = []
    t = (term or "").strip()
    if not t:
        return refs
    for row in corpus_rows:
        doc_id = str(row.get("doc_id") or row.get("pmid") or "").strip()
        if not doc_id:
            continue
        text = f"{_clean_text(str(row.get('title', '')))} {_clean_text(str(row.get('abstract', '')))}"
        if t in text:
            refs.append(doc_id)
            if len(refs) >= limit:
                break
    return refs


def build_disease_attrs(
    nodes_by_id: dict[str, dict],
    edge_rows: list[dict],
    corpus_rows: list[dict],
) -> dict[str, dict]:
    attrs: dict[str, dict] = {}
    for node_id, node in nodes_by_id.items():
        if node.get("category") != "疾病":
            continue
        name = node.get("name", "").strip()
        desc = ""
        # Stage 1: whitelist/alias title match for key diseases.
        for row in corpus_rows:
            title = _clean_text(str(row.get("title", "")))
            abstract = _clean_text(str(row.get("abstract", "")))
            if not abstract:
                continue
            if _title_matches_whitelist(name, title):
                desc = _first_sentence(abstract, limit=180)
                break

        if desc:
            attrs[node_id] = {
                "desc": desc,
            }
            continue

        # Stage 2: fallback to scored candidate selection.
        best_score = -10**6
        for row in corpus_rows:
            title = _clean_text(str(row.get("title", "")))
            abstract = _clean_text(str(row.get("abstract", "")))
            source = _clean_text(str(row.get("source", "")))
            score = _score_desc_candidate(name, title, abstract)
            if source == "zh.wikipedia":
                score += 25
            if score > best_score:
                best_score = score
                desc = _first_sentence(abstract, limit=180)
        if desc and name and name not in desc[:40]:
            desc = ""
        if not desc:
            desc = f"{name}相关疾病信息，待后续语料扩充后补全。"

        attrs[node_id] = {
            "desc": desc,
        }
    return attrs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--in", dest="in_path", type=Path, default=DEFAULT_IN)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--lexicon", type=Path, default=DEFAULT_LEX)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument(
        "--dense-bootstrap",
        action="store_true",
        help="Add schema-consistent dense prior edges to boost graph scale.",
    )
    parser.add_argument(
        "--doc-node-mode",
        choices=("off", "rule", "model"),
        default="off",
        help="Document-derived node strategy: off (high precision), rule, or model.",
    )
    parser.add_argument(
        "--doc-model-name",
        default="MoritzLaurer/mDeBERTa-v3-base-mnli-xnli",
        help="HuggingFace model for --doc-node-mode model.",
    )
    parser.add_argument(
        "--doc-model-threshold",
        type=float,
        default=0.62,
        help="Min confidence for model-based doc category acceptance.",
    )
    args = parser.parse_args()

    data = json.loads(args.in_path.read_text(encoding="utf-8"))
    lex = load_lexicon(args.lexicon)
    corpus_rows = load_corpus_rows(args.corpus)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    nodes_path = args.out_dir / "nodes.csv"
    rels_path = args.out_dir / "relationships.csv"

    # Build node table with strict schema categories.
    nodes_by_id: dict[str, dict] = {}
    name_cat_to_id: dict[tuple[str, str], str] = {}

    for n in data["nodes"]:
        raw_id = str(n.get("id", "")).strip()
        mapped_name = normalize_name(n.get("name", ""))
        if is_noise_entity(raw_id, mapped_name):
            continue
        mapped_cat = map_node_category(n.get("category", ""), mapped_name)
        if not mapped_cat or mapped_cat not in SCHEMA_ENTITY_CATS:
            continue
        row = {"entityId": raw_id, "name": mapped_name, "category": mapped_cat}
        nodes_by_id[row["entityId"]] = row
        name_cat_to_id[(row["name"], row["category"])] = row["entityId"]

    # Evidence-backed coverage fill:
    # only add 发病人群/预防方法/护理方法 terms that actually appear in corpus.
    supplemental_hits: list[tuple[str, str, list[str]]] = []
    for mapped_cat in ("发病人群", "预防方法", "护理方法"):
        for term in SUPPLEMENTAL_TERMS.get(mapped_cat, []):
            mapped_name = normalize_name(term)
            key = (mapped_name, mapped_cat)
            if key in name_cat_to_id:
                continue
            refs = term_doc_refs(mapped_name, corpus_rows, limit=8)
            if not refs:
                continue
            eid = f"supp:{mapped_cat}:{mapped_name}"
            row = {"entityId": eid, "name": mapped_name, "category": mapped_cat}
            nodes_by_id[eid] = row
            name_cat_to_id[key] = eid
            supplemental_hits.append((eid, mapped_cat, refs))

    # Add document-derived nodes (optional).
    doc_nodes: list[dict] = []
    model_state: dict = {}
    if args.doc_node_mode != "off":
        for row in corpus_rows:
            doc_id = str(row.get("doc_id") or row.get("pmid") or "").strip()
            title = normalize_name(_clean_text(str(row.get("title", ""))))
            abstract = _clean_text(str(row.get("abstract", "")))
            source = _clean_text(str(row.get("source", ""))) or "corpus"
            if not doc_id or not title:
                continue
            if is_noise_entity(f"doc:{source}:{doc_id}", title):
                continue
            if not is_domain_text(f"{title} {abstract}"):
                continue
            if args.doc_node_mode == "model":
                mapped_cat = infer_doc_node_category_model(
                    title=title,
                    abstract=abstract,
                    model_name=args.doc_model_name,
                    threshold=args.doc_model_threshold,
                    state=model_state,
                )
            else:
                mapped_cat = infer_doc_node_category(title)
            if not mapped_cat or mapped_cat not in SCHEMA_ENTITY_CATS:
                continue
            key = (title, mapped_cat)
            if key in name_cat_to_id:
                continue
            eid = f"doc:{source}:{doc_id}"
            n = {"entityId": eid, "name": title, "category": mapped_cat}
            nodes_by_id[eid] = n
            name_cat_to_id[key] = eid
            doc_nodes.append(
                {
                    "entityId": eid,
                    "category": mapped_cat,
                    "title": title,
                    "abstract": abstract,
                    "doc_id": doc_id,
                }
            )

    # Build relationship rows and merge duplicates.
    edge_map: dict[tuple[str, str, str], dict] = {}

    def add_edge(start_id: str, end_id: str, rel_type: str, weight: int, refs: list[str]) -> None:
        checked = enforce_edge_compatibility(start_id, end_id, rel_type, nodes_by_id)
        if checked is None:
            return
        start_id, end_id, rel_type = checked
        key = (start_id, end_id, rel_type)
        if key not in edge_map:
            edge_map[key] = {
                "startId": start_id,
                "endId": end_id,
                "relType": rel_type,
                "weight": int(weight),
                "refs": set(str(x) for x in refs if str(x)),
            }
            return
        edge_map[key]["weight"] += int(weight)
        edge_map[key]["refs"].update(str(x) for x in refs if str(x))

    # Existing extracted edges.
    for e in data["edges"]:
        refs = e.get("sample_doc_ids") or e.get("sample_pmids") or []
        explicit_rel = (e.get("rel_type") or "").strip()
        if explicit_rel:
            rel_type, start_id, end_id = explicit_rel, e["src"], e["dst"]
        else:
            sc = (e.get("src_cat") or "").strip()
            dc = (e.get("dst_cat") or "").strip()
            if sc and dc:
                rel_type, start_id, end_id = map_cooccurrence_edge(sc, dc, e["src"], e["dst"])
            else:
                rel_type, start_id, end_id = "疾病护理", e["src"], e["dst"]
        add_edge(start_id, end_id, rel_type, int(e.get("weight") or 1), [str(x) for x in refs])

    # Connect supplemental evidence-backed nodes to core depression diseases.
    focus_diseases = {
        "抑郁症",
        "抑郁障碍",
        "重性抑郁障碍",
        "临床抑郁症",
        "持续性抑郁障碍",
    }
    disease_targets = [
        nid
        for nid, node in nodes_by_id.items()
        if node.get("category") == "疾病" and node.get("name") in focus_diseases
    ]
    if not disease_targets:
        disease_targets = [nid for nid, node in nodes_by_id.items() if node.get("category") == "疾病"][:1]
    for nid, cat, refs in supplemental_hits:
        rel = edge_rel_by_category(cat)
        for did in disease_targets:
            add_edge(nid, did, rel, max(1, len(refs)), refs[:8])

    # Evidence-driven edges from document nodes (disease-like titles) to mentioned entities.
    mention_candidates = [
        (nid, n["name"], n["category"])
        for nid, n in nodes_by_id.items()
        if len(n["name"]) >= 2 and not str(nid).startswith("doc:")
    ]
    for doc in doc_nodes:
        if doc["category"] != "疾病":
            continue
        text = f"{doc['title']} {doc['abstract']}"
        if not text.strip():
            continue
        mentions: list[tuple[str, str]] = []
        for nid, name, cat in mention_candidates:
            if name in text:
                mentions.append((nid, cat))
        if not mentions:
            continue
        # Keep top mentions per document to control noise and runtime.
        for nid, cat in mentions[:80]:
            if nid == doc["entityId"]:
                continue
            if cat == "疾病":
                add_edge(nid, doc["entityId"], "疾病类型", 1, [f"doc:{doc['doc_id']}"])
                continue
            rel = edge_rel_by_category(cat)
            add_edge(nid, doc["entityId"], rel, 1, [f"doc:{doc['doc_id']}"])

    if args.dense_bootstrap:
        prior_nodes = [
            (nid, n["category"])
            for nid, n in nodes_by_id.items()
            if n["category"] in {"症状", "病因", "并发症", "治疗方法", "发病人群", "预防方法", "护理方法", "检查方法"}
        ]
        disease_nodes = [nid for nid, n in nodes_by_id.items() if n["category"] == "疾病"]
        for did in disease_nodes:
            for nid, cat in prior_nodes:
                if nid == did:
                    continue
                rel = edge_rel_by_category(cat)
                add_edge(nid, did, rel, 1, [f"prior:dense:{cat}"])

    edge_rows = list(edge_map.values())
    disease_attrs = build_disease_attrs(nodes_by_id, edge_rows, corpus_rows)

    with nodes_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "entityId",
                "name",
                "category",
                "desc",
            ]
        )
        for row in sorted(nodes_by_id.values(), key=lambda x: x["entityId"]):
            attrs = disease_attrs.get(
                row["entityId"],
                {
                    "desc": "",
                },
            )
            w.writerow(
                [
                    row["entityId"],
                    row["name"],
                    row["category"],
                    attrs["desc"],
                ]
            )

    with rels_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["startId", "endId", "relType", "weight", "sample_doc_ids"])
        rows = sorted(edge_rows, key=lambda x: (-x["weight"], x["relType"], x["startId"], x["endId"]))
        for row in rows:
            refs = sorted(row["refs"])[:10]
            w.writerow([row["startId"], row["endId"], row["relType"], row["weight"], "|".join(refs)])

    print(f"Wrote {nodes_path} and {rels_path}")


if __name__ == "__main__":
    main()
