"""
Fetch simplified Chinese Wikipedia extracts via the official API (no HTML scraping).
Output JSONL compatible with the current merge/extract pipeline.
https://zh.wikipedia.org/wiki/Wikipedia:API

主流程：run_pipeline.ps1 / run_pipeline.py fetch
"""
import argparse
import json
import re
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "data" / "raw" / "wiki_zh_depression.jsonl"

API = "https://zh.wikipedia.org/w/api.php"
HEADERS = {
    "User-Agent": "DepressionKGStudentProject/1.0 (academic; Python requests)",
}

# Seed titles covering depression / treatment; expand via in-page links.
SEED_TITLES = [
    "抑郁症",
    "重性抑郁障碍",
    "心境障碍",
    "抗抑郁药",
    "选择性5-羟色胺再摄取抑制剂",
    "三环类抗抑郁药",
    "认知行为疗法",
    "心理治疗",
    "电休克治疗",
    "经颅磁刺激",
    "季节性情感障碍",
    "产后抑郁症",
    "焦虑障碍",
    "失眠",
    "自杀",
    "氟西汀",
    "舍曲林",
    "艾司西酞普兰",
]

SEARCH_KEYWORDS = [
    "抑郁症",
    "重性抑郁障碍",
    "心境障碍",
    "双相障碍 抑郁",
    "焦虑障碍",
    "精神障碍",
    "心理治疗",
    "认知行为疗法",
    "抗抑郁药",
    "睡眠障碍",
    "自杀预防",
    "青少年 心理健康",
]

DOMAIN_TITLE_RE = re.compile(
    r"抑郁|焦虑|心境|精神|心理|情绪|自杀|睡眠|障碍|抗抑郁|认知行为|治疗"
)


def keep_title(t: str) -> bool:
    x = (t or "").strip()
    if not x:
        return False
    bad = ("消歧义", "列表", "模板", "分类", "文件", "帮助")
    return not any(k in x for k in bad)


def is_domain_title(t: str) -> bool:
    return bool(DOMAIN_TITLE_RE.search((t or "").strip()))


def api_get(params: dict) -> dict:
    r = requests.get(API, params=params, headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def fetch_extracts(titles: list[str]) -> list[dict]:
    out: list[dict] = []
    # API allows up to 50 titles per request
    for i in range(0, len(titles), 20):
        batch = titles[i : i + 20]
        data = api_get(
            {
                "action": "query",
                "format": "json",
                "prop": "extracts|info",
                "exintro": 1,
                "explaintext": 1,
                "titles": "|".join(batch),
                "inprop": "url",
            }
        )
        pages = data.get("query", {}).get("pages", {})
        for page in pages.values():
            if int(page.get("ns", 0)) != 0:
                continue
            title = page.get("title")
            extract = (page.get("extract") or "").strip()
            if not title or not extract:
                continue
            pageid = str(page.get("pageid", ""))
            fullurl = page.get("fullurl", "")
            out.append(
                {
                    "doc_id": pageid,
                    "title": title,
                    "abstract": extract,
                    "source": "zh.wikipedia",
                    "url": fullurl,
                }
            )
        time.sleep(0.3)
    return out


def fetch_link_titles(seed: str, limit: int) -> list[str]:
    titles: list[str] = []
    plcontinue = None
    while len(titles) < limit:
        params = {
            "action": "query",
            "format": "json",
            "titles": seed,
            "prop": "links",
            "plnamespace": 0,
            "pllimit": min(500, limit - len(titles)),
        }
        if plcontinue:
            params["plcontinue"] = plcontinue
        data = api_get(params)
        pages = data.get("query", {}).get("pages", {})
        for p in pages.values():
            for link in p.get("links", []) or []:
                t = link.get("title")
                if t:
                    titles.append(t)
        plcontinue = data.get("continue", {}).get("plcontinue")
        if not plcontinue:
            break
        time.sleep(0.25)
    time.sleep(0.2)
    return titles


def load_existing_rows(path: Path) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    if not path.is_file() or path.stat().st_size == 0:
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        doc_id = str(row.get("doc_id", "")).strip()
        if not doc_id:
            continue
        rows[doc_id] = row
    return rows


def search_titles(keyword: str, limit: int) -> list[str]:
    out: list[str] = []
    offset = 0
    while len(out) < limit:
        data = api_get(
            {
                "action": "query",
                "format": "json",
                "list": "search",
                "srsearch": keyword,
                "srlimit": min(50, limit - len(out)),
                "sroffset": offset,
                "srnamespace": 0,
            }
        )
        items = data.get("query", {}).get("search", []) or []
        if not items:
            break
        for it in items:
            t = (it.get("title") or "").strip()
            if t:
                out.append(t)
        if len(items) < min(50, limit - len(out)):
            break
        offset += len(items)
        time.sleep(0.2)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch zh.wikipedia extracts to JSONL.")
    parser.add_argument("--max-pages", type=int, default=120, help="Max total pages to save.")
    parser.add_argument(
        "--expand-from",
        default="抑郁症",
        help="Seed article whose outgoing links are added as extra titles (filtered).",
    )
    parser.add_argument(
        "--link-filter",
        default="抑郁,焦虑,睡眠,心理,精神,情绪,自杀,药物,治疗,障碍",
        help="Comma-separated substrings; only link titles containing any are kept.",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--search-per-keyword",
        type=int,
        default=80,
        help="Per keyword max titles from Wikipedia search API.",
    )
    parser.add_argument(
        "--link-limit",
        type=int,
        default=800,
        help="Max linked titles to expand from --expand-from page.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite output file instead of merge-incremental mode.",
    )
    args = parser.parse_args()

    filters = [s.strip() for s in args.link_filter.split(",") if s.strip()]
    seen: set[str] = set()
    ordered: list[str] = []

    def add_title(t: str) -> None:
        t = t.strip()
        if not t or t in seen:
            return
        seen.add(t)
        ordered.append(t)

    for t in SEED_TITLES:
        add_title(t)

    extra = fetch_link_titles(args.expand_from, limit=max(50, args.link_limit))
    for t in extra:
        if keep_title(t) and any(k in t for k in filters):
            add_title(t)

    for kw in SEARCH_KEYWORDS:
        for t in search_titles(kw, limit=max(20, args.search_per_keyword)):
            if keep_title(t) and is_domain_title(t):
                add_title(t)

    cap = args.max_pages + 60
    titles_to_fetch = ordered[:cap]
    all_rows: list[dict] = []
    for i in range(0, len(titles_to_fetch), 20):
        all_rows.extend(fetch_extracts(titles_to_fetch[i : i + 20]))

    by_id: dict[str, dict] = {} if args.overwrite else load_existing_rows(args.out)
    before = len(by_id)
    for row in all_rows:
        by_id[row["doc_id"]] = row
    # Keep all merged rows to preserve "append-only" behavior across reruns.
    unique = list(by_id.values())

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as f:
        for row in unique:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(
        f"Wrote {len(unique)} zh.wikipedia articles to {args.out} "
        f"(existing={before}, fetched={len(all_rows)}, merged={len(by_id)})"
    )


if __name__ == "__main__":
    main()
