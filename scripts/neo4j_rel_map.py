"""
根据共现边两端实体的 category，推断 Neo4j 关系类型与方向（语义由词表类别约定，非临床确诊）。

cooccurrence.json 中每条边需含 src_cat、dst_cat（与 src、dst 对齐）。
"""

from typing import Tuple

# 参照计划书/示意图做细化关系
ALLOWED_REL_TYPES = frozenset(
    {
        "疾病类型",
        "疾病病因",
        "疾病并发症",
        "疾病症状",
        "疾病预防",
        "易发人群",
        "疾病治疗",
        "疾病护理",
    }
)

# 旧版英文 CSV → 中文（便于重新导入旧数据）
LEGACY_EN_TO_CN = {
    "SYMPTOM_OF": "疾病症状",
    "TREATS": "疾病治疗",
    "DRUG_CLASS_FOR": "疾病治疗",
    "USES_THERAPY": "疾病治疗",
    "COMORBID_WITH": "疾病并发症",
    "RISK_FACTOR_FOR": "疾病病因",
    "SCALE_MEASURES": "疾病护理",
    "DRUG_IN_CLASS": "疾病治疗",
    "RELATED_DISORDER": "疾病类型",
    "CO_SYMPTOM": "疾病症状",
    "CO_DRUG": "疾病治疗",
    "CO_COMORBIDITY": "疾病并发症",
    "CO_THERAPY": "疾病治疗",
    "CO_DRUG_CLASS": "疾病治疗",
    "CO_RISK": "疾病病因",
    "CO_SCALE": "疾病护理",
    "CROSS_ASSOCIATE": "易发人群",
    "NER_ASSOCIATION": "易发人群",
    "CO_OCCURS": "易发人群",
    "临床表现": "疾病症状",
    "用药治疗": "疾病治疗",
    "药类治疗": "疾病治疗",
    "心理治疗": "疾病治疗",
    "共病": "疾病并发症",
    "危险因素": "疾病病因",
    "量表评估": "疾病护理",
    "属于药类": "疾病治疗",
    "相关障碍": "疾病类型",
    "症状共现": "疾病症状",
    "药物共现": "疾病治疗",
    "共病共现": "疾病并发症",
    "疗法共现": "疾病治疗",
    "药类共现": "疾病治疗",
    "应激共现": "疾病病因",
    "量表共现": "疾病护理",
    "文献共现": "易发人群",
    "实体共现": "易发人群",
    "共现": "易发人群",
    "症状": "疾病症状",
    "可能诱因": "疾病病因",
    "推荐干预": "疾病治疗",
    "禁忌": "疾病护理",
    "注意禁忌": "疾病护理",
    "疾病类型": "疾病类型",
    "疾病病因": "疾病病因",
    "疾病并发症": "疾病并发症",
    "疾病症状": "疾病症状",
    "疾病预防": "疾病预防",
    "易发人群": "易发人群",
    "疾病治疗": "疾病治疗",
    "疾病护理": "疾病护理",
    "中医治疗方法": "疾病治疗",
}


def _is_ner(cat: str) -> bool:
    return str(cat).startswith("ner_")


def _by_entity_id_order(id_a: str, id_b: str) -> Tuple[str, str]:
    """稳定有向：字典序较小的作起点。"""
    if id_a <= id_b:
        return id_a, id_b
    return id_b, id_a


def _orient_pair(
    sc: str,
    sid: str,
    dc: str,
    did: str,
    start_cat: str,
    end_cat: str,
) -> Tuple[str, str]:
    """返回 (start_id, end_id)，语义为 start -[REL]-> end。"""
    if sc == start_cat and dc == end_cat:
        return sid, did
    if sc == end_cat and dc == start_cat:
        return did, sid
    raise ValueError(f"expected categories {start_cat!r} and {end_cat!r}, got {sc!r}, {dc!r}")


def map_cooccurrence_edge(
    src_cat: str,
    dst_cat: str,
    src_id: str,
    dst_id: str,
) -> Tuple[str, str, str]:
    """
    输入 JSON 边字段（src_cat/dst_cat 与 src/dst 对齐）。
    返回 (rel_type, start_id, end_id) 供写入 relationships.csv。
    """
    sc, dc = src_cat.strip(), dst_cat.strip()
    sid, did = src_id.strip(), dst_id.strip()
    intervention = frozenset({"drug", "drug_class", "psychotherapy", "scale"})

    if _is_ner(sc) or _is_ner(dc):
        s, e = _by_entity_id_order(sid, did)
        return "易发人群", s, e

    pair = frozenset({sc, dc})

    if pair == frozenset({"symptom", "disorder"}):
        s, e = _orient_pair(sc, sid, dc, did, "symptom", "disorder")
        return "疾病症状", s, e
    if pair == frozenset({"drug", "disorder"}):
        s, e = _orient_pair(sc, sid, dc, did, "drug", "disorder")
        if "中医" in sid or "中药" in sid or "中医" in did or "中药" in did:
            return "疾病治疗", s, e
        return "疾病治疗", s, e
    if pair == frozenset({"drug_class", "disorder"}):
        s, e = _orient_pair(sc, sid, dc, did, "drug_class", "disorder")
        if "中医" in sid or "中药" in sid or "中医" in did or "中药" in did:
            return "疾病治疗", s, e
        return "疾病治疗", s, e
    if pair == frozenset({"psychotherapy", "disorder"}):
        s, e = _orient_pair(sc, sid, dc, did, "psychotherapy", "disorder")
        return "疾病治疗", s, e
    if pair == frozenset({"scale", "disorder"}):
        s, e = _orient_pair(sc, sid, dc, did, "scale", "disorder")
        return "疾病护理", s, e
    if pair == frozenset({"drug", "drug_class"}):
        s, e = _orient_pair(sc, sid, dc, did, "drug", "drug_class")
        return "疾病治疗", s, e
    if pair == frozenset({"comorbidity", "disorder"}):
        s, e = _orient_pair(sc, sid, dc, did, "disorder", "comorbidity")
        return "疾病并发症", s, e
    if pair == frozenset({"risk_and_stressor", "disorder"}):
        s, e = _orient_pair(sc, sid, dc, did, "risk_and_stressor", "disorder")
        if any(x in sid + did for x in ("预防", "避免", "戒", "干预", "管理")):
            return "疾病预防", s, e
        return "疾病病因", s, e
    if sc == dc == "disorder":
        s, e = _by_entity_id_order(sid, did)
        return "疾病类型", s, e

    # 其余类别对：按实体类别归并
    if "symptom" in pair and pair & intervention:
        s, e = _by_entity_id_order(sid, did)
        return "疾病治疗", s, e
    if "symptom" in pair:
        s, e = _by_entity_id_order(sid, did)
        return "疾病症状", s, e
    if pair & intervention:
        s, e = _by_entity_id_order(sid, did)
        return "疾病治疗", s, e
    s, e = _by_entity_id_order(sid, did)
    return "易发人群", s, e
