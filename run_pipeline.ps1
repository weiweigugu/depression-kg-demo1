# 抑郁症知识图谱 — 主流水线（请在项目根目录 demo4 下运行，或从 scripts 里用 run_hybrid_zh.ps1 转调）
# 用法:
#   .\run_pipeline.ps1
#   .\run_pipeline.ps1 -LexiconOnly          # 不跑 Stanza NER，仅词表
#   .\run_pipeline.ps1 -SkipNeo4j            # 不导入 Neo4j
#   .\run_pipeline.ps1 -Neo4jWipe           # 导入前清空 :Entity
# Neo4j 导入需: $env:NEO4J_PASSWORD = "数据库密码"（与 -SkipNeo4j 二选一逻辑见下方）
param(
    [switch]$LexiconOnly,
    [switch]$DenseBootstrap,
    [ValidateSet("off","rule","model")] [string]$DocNodeMode = "off",
    [switch]$OverwriteRaw,
    [switch]$SkipNeo4j,
    [switch]$Neo4jWipe,
    [int]$WikiMaxPages = 600,
    [int]$WikiSearchPerKeyword = 120,
    [int]$WikiLinkLimit = 1200
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .\.venv\Scripts\Activate.ps1)) {
    python -m venv .venv
}
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -q

Write-Host "== 1/6 中文维基 API ==" -ForegroundColor Cyan
if ($OverwriteRaw) {
    python scripts\fetch_zh_wiki.py --max-pages $WikiMaxPages --search-per-keyword $WikiSearchPerKeyword --link-limit $WikiLinkLimit --overwrite
} else {
    python scripts\fetch_zh_wiki.py --max-pages $WikiMaxPages --search-per-keyword $WikiSearchPerKeyword --link-limit $WikiLinkLimit
}

Write-Host "== 2/6 中文网页 (data\sources\zh_urls.txt) ==" -ForegroundColor Cyan
if ($OverwriteRaw) {
    python scripts\fetch_zh_urls.py --overwrite
} else {
    python scripts\fetch_zh_urls.py
}

Write-Host "== 3/6 合并语料 -> data\raw\zh_corpus_merged.jsonl ==" -ForegroundColor Cyan
python scripts\merge_zh_corpus.py

Write-Host "== 4/6 混合抽取 (词表 + 可选 Stanza) -> data\processed\cooccurrence.json ==" -ForegroundColor Cyan
if ($LexiconOnly) {
    python scripts\extract_hybrid_zh.py --no-ner
} else {
    python scripts\extract_hybrid_zh.py
}

Write-Host "== 5/6 导出 Neo4j CSV -> data\neo4j_import\ ==" -ForegroundColor Cyan
if ($DenseBootstrap) {
    python scripts\export_neo4j_csv.py --doc-node-mode $DocNodeMode --dense-bootstrap
} else {
    python scripts\export_neo4j_csv.py --doc-node-mode $DocNodeMode
}

Write-Host "== 6/6 导入 Neo4j (Bolt) ==" -ForegroundColor Cyan
if ($SkipNeo4j) {
    Write-Host "已 -SkipNeo4j：跳过。需要时可执行: python scripts\import_neo4j.py [--wipe]"
} elseif ($env:NEO4J_PASSWORD) {
    if ($Neo4jWipe) {
        python scripts\import_neo4j.py --wipe
    } else {
        python scripts\import_neo4j.py
    }
} else {
    Write-Host "未设置 NEO4J_PASSWORD，跳过导入。设置后执行: `$env:NEO4J_PASSWORD='...'; python scripts\import_neo4j.py [--wipe]"
}

Write-Host "Pipeline finished." -ForegroundColor Green
