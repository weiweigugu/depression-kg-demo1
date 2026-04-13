# 抑郁症知识图谱简易搭建和演示

## 1) 项目目标

从中文维基、中文网站和本地论文 PDF 抽取知识，生成并导入 Neo4j 图谱：

- `data/neo4j_import/nodes.csv`
- `data/neo4j_import/relationships.csv`

## 2) 当前项目架构

```text
demo4/
├─ run_pipeline.ps1
├─ requirements.txt
├─ README.md
├─ web/
│  └─ index.html
├─ scripts/
│  ├─ run_pipeline.py
│  ├─ fetch_zh_wiki.py
│  ├─ fetch_zh_urls.py
│  ├─ fetch_local_pdfs.py
│  ├─ merge_zh_corpus.py
│  ├─ extract_hybrid_zh.py
│  ├─ export_neo4j_csv.py
│  ├─ import_neo4j.py
│  ├─ quality_report.py
│  ├─ neo4j_rel_map.py
│  ├─ query_neo4j.py
│  ├─ query_service.py
│  ├─ api_server.py
│  ├─ neo4j_load_csv.cypher
│  ├─ neo4j_query_templates.cypher
│  └─ run_hybrid_zh.ps1
└─ data/
   ├─ sources/zh_urls.txt
   ├─ lexicon/depression_zh.json
   ├─ raw/
   │  ├─ wiki_zh_depression.jsonl
   │  ├─ zh_web_pages.jsonl
   │  ├─ papers_zh_pdf.jsonl
   │  └─ zh_corpus_merged.jsonl
   ├─ processed/cooccurrence.json
   └─ neo4j_import/{nodes.csv,relationships.csv}
```

### 分层说明

- 功能实现层（与接口解耦）
  - `scripts/query_service.py`：实体/关系/类型/路径/邻域查询 + 网络分析能力（路径分析、中心多度探寻）
- 接口层（演示 API，可替换）
  - `scripts/api_server.py`：FastAPI 路由，仅做参数接收、校验、返回封装
- 演示前端层（仅 Demo）
  - `web/index.html`：调用 API 的可视化页面，仅作为检索功能的可视化演示

## 3) 数据处理流程

```text
wiki + web + (optional) local_pdf
            ↓
merge_zh_corpus.py
            ↓
extract_hybrid_zh.py
            ↓
export_neo4j_csv.py
            ↓
nodes.csv + relationships.csv
            ↓
import_neo4j.py (optional)
```



