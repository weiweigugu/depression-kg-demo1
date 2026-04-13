// Neo4j Browser 查询模板（对应 query_neo4j.py 的四类能力）
// 使用方式：
// 1) 先设置参数 (:param)
// 2) 再执行对应 MATCH 查询

// =========================================================
// 1) 实体检索（名称模糊）
// =========================================================
:param keyword => "抑郁";
:param category => "";
:param limit => 20;

MATCH (n)
WHERE toLower(n.name) CONTAINS toLower($keyword)
  AND ($category = "" OR n.category = $category)
RETURN n.entityId AS entityId, n.name AS name, n.category AS category, n.desc AS desc
ORDER BY n.name
LIMIT $limit;


// =========================================================
// 2) 关系检索（起点/终点名称模糊 + 可选关系类型）
// =========================================================
:param startKeyword => "抑郁";
:param endKeyword => "失眠";
:param relType => "";  // 例如 "疾病症状"
:param limit => 30;

MATCH (a)-[r]->(b)
WHERE toLower(a.name) CONTAINS toLower($startKeyword)
  AND toLower(b.name) CONTAINS toLower($endKeyword)
  AND ($relType = "" OR type(r) = $relType)
RETURN a.name AS startName, a.category AS startCategory,
       type(r) AS relType, r.weight AS weight,
       b.name AS endName, b.category AS endCategory
ORDER BY coalesce(r.weight, 0) DESC, startName, endName
LIMIT $limit;


// =========================================================
// 3) 类型联合检索（实体类型 + 关系类型）
// =========================================================
:param startCategory => "症状";    // 可留空
:param endCategory => "疾病";      // 可留空
:param relType => "疾病症状";      // 可留空
:param startKeyword => "";         // 可留空
:param endKeyword => "";           // 可留空
:param limit => 50;

MATCH (a)-[r]->(b)
WHERE ($startCategory = "" OR a.category = $startCategory)
  AND ($endCategory = "" OR b.category = $endCategory)
  AND ($relType = "" OR type(r) = $relType)
  AND ($startKeyword = "" OR toLower(a.name) CONTAINS toLower($startKeyword))
  AND ($endKeyword = "" OR toLower(b.name) CONTAINS toLower($endKeyword))
RETURN a.name AS startName, a.category AS startCategory,
       type(r) AS relType, b.name AS endName, b.category AS endCategory,
       r.weight AS weight
ORDER BY coalesce(r.weight, 0) DESC, startName, endName
LIMIT $limit;


// =========================================================
// 4) 路径分析（最短路径 + 可选关系类型过滤）
// 注：maxHops 为语句里的常量，按需改成 2/3/4/5...
// =========================================================
:param startKeyword => "失眠";
:param endKeyword => "抑郁症";
:param relTypes => ["疾病症状", "疾病病因", "疾病治疗"]; // 可设为 []
:param limit => 10;

MATCH (s)
WHERE toLower(s.name) CONTAINS toLower($startKeyword)
MATCH (t)
WHERE toLower(t.name) CONTAINS toLower($endKeyword) AND s <> t
MATCH p = shortestPath((s)-[*..4]-(t))
WHERE (size($relTypes) = 0 OR all(rel IN relationships(p) WHERE type(rel) IN $relTypes))
RETURN s.name AS startName,
       t.name AS endName,
       length(p) AS hops,
       [n IN nodes(p) | n.name] AS nodePath,
       [rel IN relationships(p) | type(rel)] AS relPath
ORDER BY hops ASC, startName, endName
LIMIT $limit;
