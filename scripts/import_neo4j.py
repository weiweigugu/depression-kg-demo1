"""
将 data/neo4j_import/nodes.csv 与 relationships.csv 写入 Neo4j（无需把 CSV 拷进 import 目录）。

环境变量（或命令行参数）：
  NEO4J_URI      默认 bolt://localhost:7687
  NEO4J_USER     默认 neo4j
  NEO4J_PASSWORD 必填（首次安装 Neo4j 时设置的密码）

用法：
  set NEO4J_PASSWORD=你的密码
  python scripts/import_neo4j.py
  或
  python scripts/import_neo4j.py --password 你的密码 --wipe

一键流水线（含本步）：仓库根目录 .\run_pipeline.ps1（需已设 NEO4J_PASSWORD；或加 -SkipNeo4j 跳过）
"""

import argparse
import csv
import os
import sys
from collections import defaultdict
from pathlib import Path

from neo4j import GraphDatabase

from neo4j_rel_map import ALLOWED_REL_TYPES, LEGACY_EN_TO_CN


def cypher_rel_token(rel_type: str) -> str:
    """Neo4j 关系类型用反引号包裹，支持中文与特殊字符。"""
    return "`" + rel_type.replace("`", "``") + "`"


def cypher_label_token(label: str) -> str:
    """Neo4j 标签名转义（支持中文标签）。"""
    return "`" + label.replace("`", "``") + "`"


KNOWN_CATEGORY_LABELS = frozenset(
    {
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
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CSV_DIR = ROOT / "data" / "neo4j_import"


def read_nodes(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            cat = row["category"].strip()
            if cat not in KNOWN_CATEGORY_LABELS:
                continue
            rows.append(
                {
                    "entityId": row["entityId"].strip(),
                    "name": row["name"].strip(),
                    "category": cat,
                    "desc": (row.get("desc") or "").strip(),
                }
            )
    return rows


def read_rels(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            raw = (row.get("relType") or row.get("reltype") or "疾病护理").strip()
            rel_type = LEGACY_EN_TO_CN.get(raw, raw)
            if rel_type not in ALLOWED_REL_TYPES:
                rel_type = "疾病护理"
            rows.append(
                {
                    "startId": row["startId"].strip(),
                    "endId": row["endId"].strip(),
                    "relType": rel_type,
                    "weight": int(row["weight"]),
                    "sample_doc_ids": (row.get("sample_doc_ids") or "").strip(),
                }
            )
    return rows


def wipe_entities(tx) -> None:
    tx.run("MATCH (n) WHERE n.entityId IS NOT NULL DETACH DELETE n")


def clear_known_category_labels(tx) -> None:
    for label in KNOWN_CATEGORY_LABELS:
        token = cypher_label_token(label)
        tx.run(f"MATCH (n:{token}) WHERE n.entityId IS NOT NULL REMOVE n:{token}")
    tx.run("MATCH (n:Entity) WHERE n.entityId IS NOT NULL REMOVE n:Entity")


def merge_nodes_batch(tx, category: str, batch: list[dict]) -> None:
    token = cypher_label_token(category)
    tx.run(
        f"""
        UNWIND $rows AS row
        MERGE (n {{entityId: row.entityId}})
        SET n:{token}
        SET n.name = row.name, n.category = row.category
        SET n.desc = row.desc
        """,
        rows=batch,
    )


def merge_rels_batch(tx, rel_type: str, batch: list[dict]) -> None:
    if rel_type not in ALLOWED_REL_TYPES:
        rel_type = "疾病护理"
    token = cypher_rel_token(rel_type)
    rows = [
        {
            "startId": x["startId"],
            "endId": x["endId"],
            "weight": x["weight"],
            "sample_doc_ids": x["sample_doc_ids"],
        }
        for x in batch
    ]
    cypher = f"""
        UNWIND $rows AS row
        MATCH (a {{entityId: row.startId}})
        MATCH (b {{entityId: row.endId}})
        MERGE (a)-[r:{token}]->(b)
        SET r.weight = row.weight, r.sample_doc_ids = row.sample_doc_ids
        """
    tx.run(cypher, rows=rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Import nodes.csv + relationships.csv into Neo4j.")
    parser.add_argument("--uri", default=os.environ.get("NEO4J_URI", "bolt://localhost:7687"))
    parser.add_argument("--user", default=os.environ.get("NEO4J_USER", "neo4j"))
    parser.add_argument("--password", default=os.environ.get("NEO4J_PASSWORD", ""))
    parser.add_argument("--csv-dir", type=Path, default=DEFAULT_CSV_DIR)
    parser.add_argument("--batch", type=int, default=200)
    parser.add_argument(
        "--wipe",
        action="store_true",
        help="Delete all imported nodes (entityId-based) before import.",
    )
    args = parser.parse_args()

    if not args.password:
        print("Set NEO4J_PASSWORD or pass --password.", file=sys.stderr)
        sys.exit(1)

    nodes_path = args.csv_dir / "nodes.csv"
    rels_path = args.csv_dir / "relationships.csv"
    if not nodes_path.is_file() or not rels_path.is_file():
        print(f"Missing {nodes_path} or {rels_path}; run export_neo4j_csv.py first.", file=sys.stderr)
        sys.exit(2)

    nodes = read_nodes(nodes_path)
    rels = read_rels(rels_path)

    driver = GraphDatabase.driver(args.uri, auth=(args.user, args.password))
    try:
        driver.verify_connectivity()
    except Exception as e:
        print(f"Cannot connect to Neo4j at {args.uri}: {e}", file=sys.stderr)
        sys.exit(3)

    b = args.batch
    with driver.session() as session:
        if args.wipe:
            session.execute_write(wipe_entities)
            print("Wiped existing :Entity nodes.")

        # Keep labels in sync with current category schema.
        session.execute_write(clear_known_category_labels)

        nodes_by_cat: dict[str, list[dict]] = defaultdict(list)
        for row in nodes:
            nodes_by_cat[row["category"]].append(row)

        for category, typed in nodes_by_cat.items():
            for i in range(0, len(typed), b):
                chunk = typed[i : i + b]
                session.execute_write(merge_nodes_batch, category, chunk)
        print(f"Imported {len(nodes)} nodes.")

        by_type: dict[str, list[dict]] = defaultdict(list)
        for row in rels:
            by_type[row["relType"]].append(row)
        for rel_type, typed in by_type.items():
            for i in range(0, len(typed), b):
                chunk = typed[i : i + b]
                session.execute_write(merge_rels_batch, rel_type, chunk)
        print(f"Imported {len(rels)} relationships ({len(by_type)} types).")

    driver.close()
    print("Done.")


if __name__ == "__main__":
    main()
