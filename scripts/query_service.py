from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from neo4j import GraphDatabase

try:
    from neo4j_rel_map import ALLOWED_REL_TYPES
except ImportError:
    from scripts.neo4j_rel_map import ALLOWED_REL_TYPES


def parse_rel_types(raw: str) -> list[str]:
    if not raw:
        return []
    rel_types = [x.strip() for x in raw.split(",") if x.strip()]
    bad = [x for x in rel_types if x not in ALLOWED_REL_TYPES]
    if bad:
        allow = ", ".join(sorted(ALLOWED_REL_TYPES))
        raise ValueError(f"非法关系类型: {bad}. 可选: {allow}")
    return rel_types


@dataclass
class Neo4jConnConfig:
    uri: str
    user: str
    password: str


@dataclass
class PathAnalysisParams:
    start_keyword: str
    end_keyword: str
    max_hops: int = 4
    rel_types: list[str] | None = None
    limit: int = 20
    mode: str = "shortest"  # shortest | all_paths


@dataclass
class CenterExploreParams:
    center_name: str = ""
    center_id: str = ""
    max_hops: int = 2
    rel_types: list[str] | None = None
    limit: int = 200


class Neo4jQueryService:
    def __init__(self, cfg: Neo4jConnConfig) -> None:
        self.cfg = cfg
        self._driver = GraphDatabase.driver(cfg.uri, auth=(cfg.user, cfg.password))

    def close(self) -> None:
        self._driver.close()

    def verify_connectivity(self) -> None:
        self._driver.verify_connectivity()

    def run_query(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        with self._driver.session() as session:
            recs = session.run(cypher, params)
            return [r.data() for r in recs]

    def entity_search(
        self,
        keyword: str,
        category: str = "",
        limit: int = 20,
        include_docs: bool = False,
    ) -> list[dict[str, Any]]:
        cypher = """
        MATCH (n)
        WHERE toLower(n.name) CONTAINS toLower($keyword)
          AND ($category = '' OR n.category = $category)
          AND ($include_docs OR NOT n.entityId STARTS WITH 'doc:')
        RETURN n.entityId AS entityId, n.name AS name, n.category AS category, n.desc AS desc
        ORDER BY n.name
        LIMIT $limit
        """
        return self.run_query(
            cypher,
            {
                "keyword": keyword,
                "category": category or "",
                "limit": int(limit),
                "include_docs": bool(include_docs),
            },
        )

    def relation_search(
        self,
        start_keyword: str,
        end_keyword: str,
        rel_type: str = "",
        limit: int = 30,
        include_docs: bool = False,
    ) -> list[dict[str, Any]]:
        cypher = """
        MATCH (a)-[r]-(b)
        WHERE ($rel_type = '' OR type(r) = $rel_type)
          AND ($include_docs OR (NOT a.entityId STARTS WITH 'doc:' AND NOT b.entityId STARTS WITH 'doc:'))
          AND (
            (toLower(a.name) CONTAINS toLower($start_keyword) AND toLower(b.name) CONTAINS toLower($end_keyword))
            OR
            (toLower(a.name) CONTAINS toLower($end_keyword) AND toLower(b.name) CONTAINS toLower($start_keyword))
          )
        RETURN a.entityId AS startId, a.name AS startName, a.category AS startCategory,
               type(r) AS relType, r.weight AS weight, r.sample_doc_ids AS sample_doc_ids,
               b.entityId AS endId, b.name AS endName, b.category AS endCategory
        ORDER BY coalesce(r.weight, 0) DESC, startName, endName
        LIMIT $limit
        """
        rows = self.run_query(
            cypher,
            {
                "start_keyword": start_keyword,
                "end_keyword": end_keyword,
                "rel_type": rel_type or "",
                "limit": int(limit),
                "include_docs": bool(include_docs),
            },
        )
        return [_canonicalize_relation_row(r) for r in rows]

    def type_search(
        self,
        start_category: str = "",
        end_category: str = "",
        rel_type: str = "",
        start_keyword: str = "",
        end_keyword: str = "",
        limit: int = 50,
        include_docs: bool = False,
    ) -> list[dict[str, Any]]:
        cypher = """
        MATCH (a)-[r]-(b)
        WHERE ($rel_type = '' OR type(r) = $rel_type)
          AND ($include_docs OR (NOT a.entityId STARTS WITH 'doc:' AND NOT b.entityId STARTS WITH 'doc:'))
          AND (
            (
              ($start_category = '' OR a.category = $start_category)
              AND ($end_category = '' OR b.category = $end_category)
              AND ($start_keyword = '' OR toLower(a.name) CONTAINS toLower($start_keyword))
              AND ($end_keyword = '' OR toLower(b.name) CONTAINS toLower($end_keyword))
            )
            OR
            (
              ($start_category = '' OR b.category = $start_category)
              AND ($end_category = '' OR a.category = $end_category)
              AND ($start_keyword = '' OR toLower(b.name) CONTAINS toLower($start_keyword))
              AND ($end_keyword = '' OR toLower(a.name) CONTAINS toLower($end_keyword))
            )
          )
        RETURN a.entityId AS startId, a.name AS startName, a.category AS startCategory,
               type(r) AS relType, r.weight AS weight, r.sample_doc_ids AS sample_doc_ids,
               b.entityId AS endId, b.name AS endName, b.category AS endCategory
        ORDER BY coalesce(r.weight, 0) DESC, startName, endName
        LIMIT $limit
        """
        rows = self.run_query(
            cypher,
            {
                "start_category": start_category or "",
                "end_category": end_category or "",
                "rel_type": rel_type or "",
                "start_keyword": start_keyword or "",
                "end_keyword": end_keyword or "",
                "limit": int(limit),
                "include_docs": bool(include_docs),
            },
        )
        return [_canonicalize_relation_row(r) for r in rows]

    def path_search(
        self,
        start_keyword: str,
        end_keyword: str,
        max_hops: int = 4,
        rel_types: list[str] | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        max_hops = max(1, min(8, int(max_hops)))
        rel_types = rel_types or []
        cypher = f"""
        MATCH (s)
        WHERE toLower(s.name) CONTAINS toLower($start_keyword)
        MATCH (t)
        WHERE toLower(t.name) CONTAINS toLower($end_keyword) AND s <> t
        MATCH p = shortestPath((s)-[*..{max_hops}]-(t))
        WHERE ($rel_types_empty OR all(rel IN relationships(p) WHERE type(rel) IN $rel_types))
        RETURN s.name AS startName, t.name AS endName, length(p) AS hops,
               [n IN nodes(p) | {{entityId:n.entityId, name:n.name, category:n.category}}] AS nodePath,
               [rel IN relationships(p) | {{
                    startId:startNode(rel).entityId,
                    endId:endNode(rel).entityId,
                    relType:type(rel),
                    weight:coalesce(rel.weight,1),
                    sample_doc_ids:coalesce(rel.sample_doc_ids,'')
               }}] AS relPath
        ORDER BY hops ASC, startName, endName
        LIMIT $limit
        """
        return self.run_query(
            cypher,
            {
                "start_keyword": start_keyword,
                "end_keyword": end_keyword,
                "rel_types": rel_types,
                "rel_types_empty": len(rel_types) == 0,
                "limit": int(limit),
            },
        )

    def neighborhood_expand(
        self,
        entity_name: str = "",
        entity_id: str = "",
        max_hops: int = 1,
        rel_types: list[str] | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        max_hops = max(1, min(3, int(max_hops)))
        rel_types = rel_types or []
        cypher = f"""
        MATCH (c)
        WHERE ($entity_id <> '' AND c.entityId = $entity_id)
           OR ($entity_id = '' AND toLower(c.name) CONTAINS toLower($entity_name))
        MATCH p = (c)-[*1..{max_hops}]-(n)
        WHERE ($rel_types_empty OR all(rel IN relationships(p) WHERE type(rel) IN $rel_types))
        WITH p LIMIT $limit
        RETURN [x IN nodes(p) | {{entityId:x.entityId, name:x.name, category:x.category}}] AS nodePath,
               [rel IN relationships(p) | {{
                    startId:startNode(rel).entityId,
                    endId:endNode(rel).entityId,
                    relType:type(rel),
                    weight:coalesce(rel.weight,1),
                    sample_doc_ids:coalesce(rel.sample_doc_ids,'')
               }}] AS relPath
        """
        return self.run_query(
            cypher,
            {
                "entity_name": entity_name or "",
                "entity_id": entity_id or "",
                "rel_types": rel_types,
                "rel_types_empty": len(rel_types) == 0,
                "limit": int(limit),
            },
        )

    def graph_overview(
        self,
        rel_types: list[str] | None = None,
        keyword: str = "",
        limit: int = 300,
        include_docs: bool = False,
    ) -> list[dict[str, Any]]:
        rel_types = rel_types or []
        cypher = """
        MATCH (a)-[r]->(b)
        WHERE ($rel_types_empty OR type(r) IN $rel_types)
          AND ($include_docs OR (NOT a.entityId STARTS WITH 'doc:' AND NOT b.entityId STARTS WITH 'doc:'))
          AND (
               $keyword = ''
               OR toLower(a.name) CONTAINS toLower($keyword)
               OR toLower(b.name) CONTAINS toLower($keyword)
          )
        RETURN a.entityId AS startId, a.name AS startName, a.category AS startCategory,
               type(r) AS relType, r.weight AS weight, r.sample_doc_ids AS sample_doc_ids,
               b.entityId AS endId, b.name AS endName, b.category AS endCategory
        ORDER BY coalesce(r.weight, 0) DESC
        LIMIT $limit
        """
        rows = self.run_query(
            cypher,
            {
                "rel_types": rel_types,
                "rel_types_empty": len(rel_types) == 0,
                "keyword": keyword or "",
                "limit": int(limit),
                "include_docs": bool(include_docs),
            },
        )
        return [_canonicalize_relation_row(r) for r in rows]

    def entity_type_stats(self) -> list[dict[str, Any]]:
        cypher = """
        MATCH (n)
        WHERE n.category IS NOT NULL
        RETURN n.category AS category, count(*) AS count
        ORDER BY count DESC, category ASC
        """
        return self.run_query(cypher, {})

    def relation_type_stats(self) -> list[dict[str, Any]]:
        cypher = """
        MATCH ()-[r]->()
        RETURN type(r) AS relType, count(*) AS count
        ORDER BY count DESC, relType ASC
        """
        return self.run_query(cypher, {})


class NetworkAnalysisService:
    """网络分析功能实现层（与 API 层解耦）"""

    def __init__(self, query_service: Neo4jQueryService) -> None:
        self.qs = query_service

    def path_analysis(self, params: PathAnalysisParams) -> dict[str, Any]:
        rel_types = params.rel_types or []
        max_hops = max(1, min(8, int(params.max_hops)))
        limit = max(1, min(500, int(params.limit)))

        if params.mode == "shortest":
            rows = self.qs.path_search(
                start_keyword=params.start_keyword,
                end_keyword=params.end_keyword,
                max_hops=max_hops,
                rel_types=rel_types,
                limit=limit,
            )
        else:
            cypher = f"""
            MATCH (s)
            WHERE toLower(s.name) CONTAINS toLower($start_keyword)
            MATCH (t)
            WHERE toLower(t.name) CONTAINS toLower($end_keyword) AND s <> t
            MATCH p = (s)-[*1..{max_hops}]-(t)
            WHERE ($rel_types_empty OR all(rel IN relationships(p) WHERE type(rel) IN $rel_types))
            RETURN s.name AS startName, t.name AS endName, length(p) AS hops,
                   [n IN nodes(p) | {{entityId:n.entityId, name:n.name, category:n.category}}] AS nodePath,
                   [rel IN relationships(p) | {{
                        startId:startNode(rel).entityId,
                        endId:endNode(rel).entityId,
                        relType:type(rel),
                        weight:coalesce(rel.weight,1),
                        sample_doc_ids:coalesce(rel.sample_doc_ids,'')
                   }}] AS relPath
            ORDER BY hops ASC
            LIMIT $limit
            """
            rows = self.qs.run_query(
                cypher,
                {
                    "start_keyword": params.start_keyword,
                    "end_keyword": params.end_keyword,
                    "rel_types": rel_types,
                    "rel_types_empty": len(rel_types) == 0,
                    "limit": limit,
                },
            )

        graph = rows_to_graph(rows, query_type="path-search")
        return {
            "queryType": "analysis-path",
            "rows": rows,
            "graph": graph,
            "meta": {
                "mode": params.mode,
                "rowCount": len(rows),
                "nodeCount": len(graph["nodes"]),
                "edgeCount": len(graph["edges"]),
            },
        }

    def center_explore(self, params: CenterExploreParams) -> dict[str, Any]:
        rows = self.qs.neighborhood_expand(
            entity_name=params.center_name,
            entity_id=params.center_id,
            max_hops=max(1, min(5, int(params.max_hops))),
            rel_types=params.rel_types or [],
            limit=max(1, min(2000, int(params.limit))),
        )
        graph = rows_to_graph(rows, query_type="neighborhood-expand")
        return {
            "queryType": "analysis-center",
            "rows": rows,
            "graph": graph,
            "meta": {
                "rowCount": len(rows),
                "nodeCount": len(graph["nodes"]),
                "edgeCount": len(graph["edges"]),
            },
        }


def rows_to_graph(
    rows: list[dict[str, Any]],
    query_type: str,
) -> dict[str, list[dict[str, Any]]]:
    node_map: dict[str, dict[str, Any]] = {}
    edge_map: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add_node(entity_id: str, name: str, category: str) -> None:
        if not entity_id:
            return
        if entity_id not in node_map:
            node_map[entity_id] = {
                "id": entity_id,
                "name": name or "",
                "category": category or "",
            }

    def add_edge(start_id: str, end_id: str, rel_type: str, weight: int, sample_doc_ids: str = "") -> None:
        start_id, end_id = _canonicalize_edge_by_node_category(start_id, end_id, rel_type, node_map)
        if not start_id or not end_id or not rel_type:
            return
        key = (start_id, end_id, rel_type)
        if key not in edge_map:
            edge_map[key] = {
                "source": start_id,
                "target": end_id,
                "type": rel_type,
                "weight": int(weight or 1),
                "sample_doc_ids": sample_doc_ids or "",
            }
        else:
            edge_map[key]["weight"] += int(weight or 1)

    if query_type == "entity-search":
        for r in rows:
            add_node(str(r.get("entityId", "")), str(r.get("name", "")), str(r.get("category", "")))
    elif query_type in {"relation-search", "type-search", "graph-overview"}:
        for r in rows:
            add_node(str(r.get("startId", "")), str(r.get("startName", "")), str(r.get("startCategory", "")))
            add_node(str(r.get("endId", "")), str(r.get("endName", "")), str(r.get("endCategory", "")))
            add_edge(
                str(r.get("startId", "")),
                str(r.get("endId", "")),
                str(r.get("relType", "")),
                int(r.get("weight") or 1),
                str(r.get("sample_doc_ids") or ""),
            )
    elif query_type in {"path-search", "neighborhood-expand"}:
        for r in rows:
            for n in r.get("nodePath", []) or []:
                add_node(str(n.get("entityId", "")), str(n.get("name", "")), str(n.get("category", "")))
            for e in r.get("relPath", []) or []:
                add_edge(
                    str(e.get("startId", "")),
                    str(e.get("endId", "")),
                    str(e.get("relType", "")),
                    int(e.get("weight") or 1),
                    str(e.get("sample_doc_ids") or ""),
                )

    return {
        "nodes": list(node_map.values()),
        "edges": list(edge_map.values()),
    }


REL_PREFER_DISEASE_OUT = {
    "疾病症状",
    "疾病病因",
    "疾病并发症",
    "疾病治疗",
    "疾病护理",
    "疾病预防",
    "易发人群",
}


def _canonicalize_relation_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    rel_type = str(out.get("relType", ""))
    sc = str(out.get("startCategory", ""))
    ec = str(out.get("endCategory", ""))
    if rel_type in REL_PREFER_DISEASE_OUT and sc != "疾病" and ec == "疾病":
        out["startId"], out["endId"] = out.get("endId"), out.get("startId")
        out["startName"], out["endName"] = out.get("endName"), out.get("startName")
        out["startCategory"], out["endCategory"] = out.get("endCategory"), out.get("startCategory")
    return out


def _canonicalize_edge_by_node_category(
    start_id: str,
    end_id: str,
    rel_type: str,
    node_map: dict[str, dict[str, Any]],
) -> tuple[str, str]:
    if rel_type not in REL_PREFER_DISEASE_OUT:
        return start_id, end_id
    sc = str(node_map.get(start_id, {}).get("category", ""))
    ec = str(node_map.get(end_id, {}).get("category", ""))
    if sc != "疾病" and ec == "疾病":
        return end_id, start_id
    return start_id, end_id
