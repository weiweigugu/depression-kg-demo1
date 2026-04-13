"""Neo4j 检索与路径分析 CLI（兼容 API 服务层语义）。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Iterable

try:
    from neo4j_rel_map import ALLOWED_REL_TYPES
except ImportError:
    from scripts.neo4j_rel_map import ALLOWED_REL_TYPES

try:
    from query_service import Neo4jConnConfig, Neo4jQueryService, parse_rel_types
except ImportError:
    from scripts.query_service import Neo4jConnConfig, Neo4jQueryService, parse_rel_types


def print_table(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("No rows.")
        return
    headers = list(rows[0].keys())
    widths = {h: len(str(h)) for h in headers}
    for row in rows:
        for h in headers:
            widths[h] = max(widths[h], len(str(row.get(h, ""))))

    line = " | ".join(str(h).ljust(widths[h]) for h in headers)
    sep = "-+-".join("-" * widths[h] for h in headers)
    print(line)
    print(sep)
    for row in rows:
        print(" | ".join(str(row.get(h, "")).ljust(widths[h]) for h in headers))


def as_display_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        data = dict(row)
        for k, v in list(data.items()):
            if isinstance(v, list):
                data[k] = " -> ".join(str(x) for x in v)
        out.append(data)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Neo4j 检索与路径分析工具")
    parser.add_argument("--uri", default=os.environ.get("NEO4J_URI", "bolt://localhost:7687"))
    parser.add_argument("--user", default=os.environ.get("NEO4J_USER", "neo4j"))
    parser.add_argument("--password", default=os.environ.get("NEO4J_PASSWORD", ""))
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")

    sub = parser.add_subparsers(dest="command", required=True)

    p1 = sub.add_parser("entity-search", help="实体检索（名称模糊）")
    p1.add_argument("--keyword", required=True, help="实体名称关键词")
    p1.add_argument("--category", default="", help="可选：实体类型")
    p1.add_argument("--limit", type=int, default=20)

    p2 = sub.add_parser("relation-search", help="关系检索（起点/终点模糊 + 可选关系类型）")
    p2.add_argument("--start-keyword", required=True, help="起点实体名称关键词")
    p2.add_argument("--end-keyword", required=True, help="终点实体名称关键词")
    p2.add_argument("--rel-type", default="", help="可选：关系类型")
    p2.add_argument("--limit", type=int, default=30)

    p3 = sub.add_parser("type-search", help="类型联合检索（实体类型 + 关系类型）")
    p3.add_argument("--start-category", default="", help="可选：起点实体类型")
    p3.add_argument("--end-category", default="", help="可选：终点实体类型")
    p3.add_argument("--rel-type", default="", help="可选：关系类型")
    p3.add_argument("--start-keyword", default="", help="可选：起点名称关键词")
    p3.add_argument("--end-keyword", default="", help="可选：终点名称关键词")
    p3.add_argument("--limit", type=int, default=50)

    p4 = sub.add_parser("path-search", help="路径分析（最短路径）")
    p4.add_argument("--start-keyword", required=True, help="起点实体名称关键词")
    p4.add_argument("--end-keyword", required=True, help="终点实体名称关键词")
    p4.add_argument("--max-hops", type=int, default=4, help="最大跳数（1-8）")
    p4.add_argument(
        "--rel-types",
        default="",
        help="可选：关系类型列表（逗号分隔），例如 疾病症状,疾病治疗",
    )
    p4.add_argument("--limit", type=int, default=10)

    ns = parser.parse_args()

    if not ns.password:
        print("请设置 NEO4J_PASSWORD 或通过 --password 传入密码。", file=sys.stderr)
        sys.exit(1)

    if getattr(ns, "rel_type", ""):
        if ns.rel_type not in ALLOWED_REL_TYPES:
            allow = ", ".join(sorted(ALLOWED_REL_TYPES))
            print(f"非法关系类型: {ns.rel_type}。可选: {allow}", file=sys.stderr)
            sys.exit(2)

    cfg = Neo4jConnConfig(uri=ns.uri, user=ns.user, password=ns.password)
    service = Neo4jQueryService(cfg)
    try:
        service.verify_connectivity()
        if ns.command == "entity-search":
            rows = service.entity_search(ns.keyword, ns.category, ns.limit)
        elif ns.command == "relation-search":
            rows = service.relation_search(ns.start_keyword, ns.end_keyword, ns.rel_type, ns.limit)
        elif ns.command == "type-search":
            rows = service.type_search(
                start_category=ns.start_category,
                end_category=ns.end_category,
                rel_type=ns.rel_type,
                start_keyword=ns.start_keyword,
                end_keyword=ns.end_keyword,
                limit=ns.limit,
            )
        elif ns.command == "path-search":
            rel_types = parse_rel_types(ns.rel_types or "")
            rows = service.path_search(
                start_keyword=ns.start_keyword,
                end_keyword=ns.end_keyword,
                max_hops=ns.max_hops,
                rel_types=rel_types,
                limit=ns.limit,
            )
        else:
            raise RuntimeError(f"未知命令: {ns.command}")
    except Exception as e:
        print(f"Neo4j 查询失败: {e}", file=sys.stderr)
        sys.exit(3)
    finally:
        service.close()

    if ns.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return

    display_rows = as_display_rows(rows)
    print_table(display_rows)
    print(f"\nrows={len(rows)}")


if __name__ == "__main__":
    main()
