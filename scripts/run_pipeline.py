"""
跨平台入口（与根目录 run_pipeline.ps1 步骤一致）。在仓库根目录 demo4 下执行：

  python scripts/run_pipeline.py fetch       # 只拉取原始语料
  python scripts/run_pipeline.py build       # 合并 + 抽取 + 导出 CSV
  python scripts/run_pipeline.py neo4j       # 只导入 Neo4j
  python scripts/run_pipeline.py report      # 输出质量报告
  python scripts/run_pipeline.py all         # fetch + build +（若已设 NEO4J_PASSWORD）neo4j

环境变量：NEO4J_PASSWORD（导入图库，可选）
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# =========================
# Round config (hardcoded)
# =========================
# 每轮提交前，直接改这里的参数，然后执行：
#   python scripts/run_pipeline.py round
CURRENT_ROUND_CONFIG = {
    "overwrite_raw": True,
    "wiki_max_pages": 520,
    "wiki_search_per_keyword": 180,
    "wiki_link_limit": 1600,
    "no_ner": False,
    "doc_node_mode": "rule",     # off | rule | model
    "dense_bootstrap": True,
}


def sp(name: str) -> str:
    return str(ROOT / "scripts" / name)


def run(argv: list[str]) -> None:
    subprocess.run([sys.executable, *argv], cwd=str(ROOT), check=True)


def csv_data_rows(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open(encoding="utf-8", newline="") as f:
        return sum(1 for _ in csv.DictReader(f))


def jsonl_rows(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def web_noise_stats() -> tuple[int, int]:
    p = ROOT / "data" / "raw" / "zh_web_pages.jsonl"
    if not p.exists():
        return 0, 0
    bad_title = 0
    garbled = 0
    title_blacklist = ("首页", "网站首页", "新闻中心", "委领导", "机构设置", "联系我们", "免责声明", "版权声明", "网站地图")
    garbled_re = re.compile(r"(Ã|ä¸|å|ç|�)")
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        title = str(row.get("title", "")).strip()
        if any(x in title for x in title_blacklist):
            bad_title += 1
        if garbled_re.search(title):
            garbled += 1
    return bad_title, garbled


def phase_expand(no_ner: bool, doc_node_mode: str, target_rels: int, max_rounds: int) -> None:
    rounds = [
        {"wiki_max_pages": 220, "wiki_search_per_keyword": 90, "wiki_link_limit": 600, "web_min_keyword_hits": 3},
        {"wiki_max_pages": 320, "wiki_search_per_keyword": 120, "wiki_link_limit": 900, "web_min_keyword_hits": 3},
        {"wiki_max_pages": 420, "wiki_search_per_keyword": 150, "wiki_link_limit": 1200, "web_min_keyword_hits": 4},
    ]
    rounds = rounds[: max(1, min(max_rounds, len(rounds)))]
    for idx, cfg in enumerate(rounds, start=1):
        print(f"[expand] round {idx}/{len(rounds)} config={cfg}")
        run(
            [
                sp("fetch_zh_wiki.py"),
                "--overwrite",
                "--max-pages",
                str(cfg["wiki_max_pages"]),
                "--search-per-keyword",
                str(cfg["wiki_search_per_keyword"]),
                "--link-limit",
                str(cfg["wiki_link_limit"]),
            ]
        )
        run(
            [
                sp("fetch_zh_urls.py"),
                "--overwrite",
                "--min-keyword-hits",
                str(cfg["web_min_keyword_hits"]),
            ]
        )
        phase_build(no_ner=no_ner, dense_bootstrap=False, doc_node_mode=doc_node_mode)

        rels = csv_data_rows(ROOT / "data" / "neo4j_import" / "relationships.csv")
        nodes = csv_data_rows(ROOT / "data" / "neo4j_import" / "nodes.csv")
        bad_title, garbled = web_noise_stats()
        print(
            "[expand] result "
            f"nodes={nodes} relationships={rels} bad_titles={bad_title} garbled_titles={garbled}"
        )
        if rels >= target_rels and bad_title == 0 and garbled == 0:
            print(f"[expand] target reached at round {idx}.")
            return

    print("[expand] reached max rounds; keep current best output.")


def phase_fetch(
    wiki_max_pages: int,
    wiki_search_per_keyword: int,
    wiki_link_limit: int,
    overwrite_raw: bool,
) -> None:
    wiki_cmd = [
        sp("fetch_zh_wiki.py"),
        "--max-pages",
        str(wiki_max_pages),
        "--search-per-keyword",
        str(wiki_search_per_keyword),
        "--link-limit",
        str(wiki_link_limit),
    ]
    if overwrite_raw:
        wiki_cmd.append("--overwrite")
    run(wiki_cmd)

    web_cmd = [sp("fetch_zh_urls.py")]
    if overwrite_raw:
        web_cmd.append("--overwrite")
    run(web_cmd)

def phase_build(no_ner: bool, dense_bootstrap: bool, doc_node_mode: str) -> None:
    run([sp("merge_zh_corpus.py")])
    run([sp("extract_hybrid_zh.py")] + (["--no-ner"] if no_ner else []))
    run(
        [sp("export_neo4j_csv.py"), "--doc-node-mode", doc_node_mode]
        + (["--dense-bootstrap"] if dense_bootstrap else [])
    )


def phase_neo4j(wipe: bool) -> None:
    run([sp("import_neo4j.py")] + (["--wipe"] if wipe else []))


def phase_report() -> None:
    run([sp("quality_report.py")])


def phase_round() -> None:
    cfg = CURRENT_ROUND_CONFIG
    print(f"[round] using config: {cfg}")
    phase_fetch(
        wiki_max_pages=int(cfg["wiki_max_pages"]),
        wiki_search_per_keyword=int(cfg["wiki_search_per_keyword"]),
        wiki_link_limit=int(cfg["wiki_link_limit"]),
        overwrite_raw=bool(cfg["overwrite_raw"]),
    )
    phase_build(
        no_ner=bool(cfg["no_ner"]),
        dense_bootstrap=bool(cfg["dense_bootstrap"]),
        doc_node_mode=str(cfg["doc_node_mode"]),
    )
    phase_report()


def main() -> None:
    ap = argparse.ArgumentParser(description="抑郁症 KG 流水线（中文）")
    ap.add_argument(
        "phase",
        choices=("fetch", "build", "neo4j", "report", "round", "expand", "all"),
        help="fetch / build / neo4j / report / round / expand / all",
    )
    ap.add_argument("--no-ner", action="store_true")
    ap.add_argument("--dense-bootstrap", action="store_true", help="Enable dense prior edge expansion (default off).")
    ap.add_argument(
        "--doc-node-mode",
        choices=("off", "rule", "model"),
        default="off",
        help="Document-derived node strategy for export_neo4j_csv.py (default off for quality).",
    )
    ap.add_argument("--wipe-neo4j", action="store_true")
    ap.add_argument("--wiki-max-pages", type=int, default=600, help="fetch_zh_wiki.py --max-pages")
    ap.add_argument("--wiki-search-per-keyword", type=int, default=120, help="fetch_zh_wiki.py --search-per-keyword")
    ap.add_argument("--wiki-link-limit", type=int, default=1200, help="fetch_zh_wiki.py --link-limit")
    ap.add_argument("--overwrite-raw", action="store_true", help="Overwrite raw fetched files for clean recrawl.")
    ap.add_argument("--expand-target-rels", type=int, default=1200, help="Target relationship rows for expand phase.")
    ap.add_argument("--expand-max-rounds", type=int, default=3, help="Max rounds for expand phase.")
    ns = ap.parse_args()

    os.chdir(ROOT)

    if ns.phase in ("fetch", "all"):
        phase_fetch(
            wiki_max_pages=ns.wiki_max_pages,
            wiki_search_per_keyword=ns.wiki_search_per_keyword,
            wiki_link_limit=ns.wiki_link_limit,
            overwrite_raw=ns.overwrite_raw,
        )
    if ns.phase in ("build", "all"):
        phase_build(ns.no_ner, dense_bootstrap=ns.dense_bootstrap, doc_node_mode=ns.doc_node_mode)

    if ns.phase == "neo4j":
        phase_neo4j(ns.wipe_neo4j)
    elif ns.phase == "report":
        phase_report()
    elif ns.phase == "round":
        phase_round()
    elif ns.phase == "expand":
        phase_expand(
            no_ner=ns.no_ner,
            doc_node_mode=ns.doc_node_mode,
            target_rels=ns.expand_target_rels,
            max_rounds=ns.expand_max_rounds,
        )
    elif ns.phase == "all":
        if os.environ.get("NEO4J_PASSWORD"):
            phase_neo4j(ns.wipe_neo4j)
        else:
            print("NEO4J_PASSWORD 未设置，跳过 Neo4j 导入。")


if __name__ == "__main__":
    main()
