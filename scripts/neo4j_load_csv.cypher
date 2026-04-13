// 备选：在 Neo4j Browser 中 LOAD CSV（需先把 CSV 复制到数据库 import 目录）
// 推荐：在项目根执行 python scripts/import_neo4j.py（直接读 data/neo4j_import，无需拷贝文件）

LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
MERGE (n:Entity {entityId: row.entityId})
SET n.name = row.name, n.category = row.category;

// 多类型关系：请用 python scripts/import_neo4j.py（按 relType 分批 MERGE）。
// 若仅有「共现」单一类型旧 CSV，可用下行（类型为中文时需反引号）：
// LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
// MATCH (a:Entity {entityId: row.startId})
// MATCH (b:Entity {entityId: row.endId})
// MERGE (a)-[r:`共现`]->(b)
// SET r.weight = toInteger(row.weight), r.sample_doc_ids = row.sample_doc_ids;
