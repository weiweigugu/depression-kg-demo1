"""
Fetch main text from curated Chinese URLs (see data/sources/zh_urls.txt).
Uses trafilatura for boilerplate removal; polite delay between requests.
URL 列表：data/sources/zh_urls.txt。主流程：run_pipeline.ps1 fetch
"""
import argparse
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse

import requests
import trafilatura

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LIST = ROOT / "data" / "sources" / "zh_urls.txt"
DEFAULT_OUT = ROOT / "data" / "raw" / "zh_web_pages.jsonl"

HEADERS = {
    "User-Agent": "DepressionKGStudentProject/1.0 (research corpus; +mailto:university)",
}

DOMAIN_KEYWORDS = (
    "抑郁",
    "焦虑",
    "情绪",
    "精神",
    "心理",
    "睡眠",
    "自杀",
    "障碍",
    "治疗",
    "干预",
    "预防",
    "量表",
)
TITLE_CORE_KEYWORDS = ("抑郁", "焦虑", "精神", "心理", "情绪", "睡眠", "失眠", "自杀", "障碍")

TITLE_BLACKLIST = (
    "首页",
    "网站首页",
    "新闻中心",
    "委领导",
    "机构设置",
    "联系我们",
    "免责声明",
    "版权声明",
    "网站地图",
)

NAV_LINE_BLACKLIST = (
    "首页",
    "上一页",
    "下一页",
    "更多",
    "导航",
    "版权所有",
    "网站地图",
    "联系我们",
)


def load_urls(path: Path) -> list[str]:
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("http"):
            urls.append(line)
    return urls


def doc_id_for(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def chinese_ratio(text: str) -> float:
    if not text:
        return 0.0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk / max(1, len(text))


def keyword_hits(text: str) -> int:
    t = text or ""
    return sum(t.count(k) for k in DOMAIN_KEYWORDS)


def title_hits(text: str) -> int:
    t = text or ""
    return sum(t.count(k) for k in TITLE_CORE_KEYWORDS)


def is_garbled(text: str) -> bool:
    if not text:
        return True
    # Common mojibake fragments seen in mis-decoded Chinese pages.
    bad_fragments = ("Ã", "ä¸", "å", "ç", "�")
    return any(f in text for f in bad_fragments)


def clean_text_lines(text: str) -> str:
    lines = []
    for line in (text or "").splitlines():
        s = re.sub(r"\s+", " ", line).strip()
        if not s:
            continue
        if any(x in s for x in NAV_LINE_BLACKLIST):
            continue
        lines.append(s)
    return "\n".join(lines)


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


def normalize_url(url: str) -> str:
    p = urlparse(url.strip())
    p = p._replace(fragment="")
    return urlunparse(p)


def same_host(url_a: str, url_b: str) -> bool:
    a = (urlparse(url_a).hostname or "").lower().lstrip("www.")
    b = (urlparse(url_b).hostname or "").lower().lstrip("www.")
    return bool(a and b and a == b)


def host_key(url: str) -> str:
    return (urlparse(url).hostname or "").lower().lstrip("www.")


def extract_links(html: str, base_url: str) -> list[str]:
    links: list[str] = []
    if not html:
        return links
    for m in re.finditer(r'href=["\']([^"\']+)["\']', html, re.I):
        href = (m.group(1) or "").strip()
        if not href:
            continue
        if href.startswith("#") or href.lower().startswith("javascript:") or href.lower().startswith("mailto:"):
            continue
        if href.startswith("//"):
            href = "http:" + href
        u = normalize_url(urljoin(base_url, href))
        if not u.startswith("http"):
            continue
        links.append(u)
    # de-dup while preserving order
    out: list[str] = []
    seen: set[str] = set()
    for u in links:
        if u in seen:
            continue
        seen.add(u)
        out.append(u)
    return out


def fetch_one(url: str, timeout: int) -> tuple[dict | None, str]:
    r = requests.get(url, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    if not r.encoding or r.encoding.lower() in {"iso-8859-1", "latin-1"}:
        r.encoding = r.apparent_encoding or "utf-8"
    downloaded = r.text
    meta = trafilatura.extract_metadata(downloaded)
    text = trafilatura.extract(downloaded, include_comments=False, include_tables=False)
    text = clean_text_lines(text or "")
    if not text or len(text.strip()) < 80:
        return None, downloaded
    title = ""
    if meta and meta.title:
        title = meta.title.strip()
    if not title:
        m = re.search(r"<title[^>]*>([^<]+)</title>", downloaded, re.I)
        if m:
            title = re.sub(r"<[^>]+>", "", m.group(1)).strip()
    return (
        {
            "doc_id": doc_id_for(url),
            "title": title or url,
            "abstract": text.strip(),
            "source": "web",
            "url": url,
        },
        downloaded,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url-list", type=Path, default=DEFAULT_LIST)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--delay", type=float, default=1.2, help="Seconds between requests.")
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument("--overwrite", action="store_true", help="Overwrite output file instead of merge-incremental mode.")
    parser.add_argument("--min-text-len", type=int, default=180, help="Minimum cleaned text length to keep.")
    parser.add_argument("--min-cjk-ratio", type=float, default=0.25, help="Minimum Chinese ratio in title+text.")
    parser.add_argument("--min-keyword-hits", type=int, default=3, help="Minimum domain keyword hit count in title+text.")
    parser.add_argument("--min-title-hits", type=int, default=1, help="Minimum core keyword hits in title.")
    parser.add_argument("--crawl-site", action="store_true", help="Expand crawl within same host from seed URLs.")
    parser.add_argument("--max-pages", type=int, default=200, help="Max pages to fetch when --crawl-site is enabled.")
    args = parser.parse_args()

    urls = load_urls(args.url_list)
    if not urls:
        print("No URLs in list; edit data/sources/zh_urls.txt")
        return

    args.out.parent.mkdir(parents=True, exist_ok=True)
    existing = {} if args.overwrite else load_existing_rows(args.out)
    fetched = 0
    kept = 0
    queue: list[str] = [normalize_url(u) for u in urls]
    seed_hosts: set[str] = {host_key(u) for u in queue if host_key(u)}
    seen: set[str] = set()
    idx = 0
    while idx < len(queue):
        if args.crawl_site and fetched >= args.max_pages:
            break
        url = queue[idx]
        idx += 1
        if url in seen:
            continue
        seen.add(url)
        try:
            row, html = fetch_one(url, args.timeout)
            fetched += 1
            if args.crawl_site:
                for nxt in extract_links(html, url):
                    if host_key(nxt) in seed_hosts:
                        if nxt not in seen:
                            queue.append(nxt)
            if row:
                title = (row.get("title") or "").strip()
                text = (row.get("abstract") or "").strip()
                blob = f"{title} {text}"
                if len(text) < args.min_text_len:
                    continue
                if chinese_ratio(blob) < args.min_cjk_ratio:
                    continue
                if keyword_hits(blob) < args.min_keyword_hits:
                    continue
                if title_hits(title) < args.min_title_hits:
                    continue
                if is_garbled(title):
                    continue
                if any(k in title for k in TITLE_BLACKLIST):
                    continue
                existing[row["doc_id"]] = row
                kept += 1
        except Exception as e:
            print(f"Skip {url}: {e}")
        time.sleep(args.delay)

    with args.out.open("w", encoding="utf-8") as f:
        for row in existing.values():
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    mode = "crawl" if args.crawl_site else "seed_only"
    print(f"Wrote {len(existing)} documents to {args.out} (mode={mode}, fetched={fetched}, kept={kept}, discovered={len(queue)})")


if __name__ == "__main__":
    main()
