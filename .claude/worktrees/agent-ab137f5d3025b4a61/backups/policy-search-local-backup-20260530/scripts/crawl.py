"""
Government policy crawler - fetches policy pages from Chinese government websites,
converts HTML to markdown, and saves locally for offline search.

Usage:
  python crawl.py                     # Full crawl
  python crawl.py --region 北京        # Only Beijing sites
  python crawl.py --days 30           # Only last 30 days
  python crawl.py --region 北京 --days 90
  python crawl.py --dry-run           # List URLs without fetching
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from html2md import html_to_markdown

SCRIPT_DIR = Path(__file__).parent
CONFIG_PATH = SCRIPT_DIR / "config.json"
POLICIES_DIR = SCRIPT_DIR.parent / "policies"
PROGRESS_FILE = SCRIPT_DIR / "progress.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

REQUEST_DELAY = 2  # seconds between requests
MAX_ARTICLES_PER_SITE = 50
REQUEST_TIMEOUT = 15


def load_config() -> list[dict]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_progress() -> dict:
    if PROGRESS_FILE.exists():
        with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_progress(progress: dict) -> None:
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False, indent=2)


def fetch(url: str) -> str | None:
    """Fetch a URL and return decoded HTML text."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()

        # Try to detect encoding
        if resp.encoding and resp.encoding.lower() != "iso-8859-1":
            return resp.text

        # Check meta charset
        content = resp.content
        head = content[:1024].decode("ascii", errors="ignore")
        meta_match = re.search(r'charset=["\']?([\w-]+)', head, re.IGNORECASE)
        encoding = meta_match.group(1) if meta_match else "utf-8"

        return content.decode(encoding, errors="replace")
    except requests.RequestException as e:
        print(f"  [!] Fetch error: {e}")
        return None


def is_article_url(href: str, pattern: str, domain: str) -> bool:
    """Check if a link looks like a policy article page."""
    if not href or href.startswith("javascript:") or href.startswith("mailto:"):
        return False
    if href == "#" or href == "/":
        return False
    if href.endswith((".pdf", ".doc", ".docx", ".xls", ".xlsx", ".zip", ".rar")):
        return False

    # Must contain article-like path
    if not re.search(r"/art(?:icle)?/|/content/|/t\w+/|/a\w+/", href, re.IGNORECASE):
        if not re.search(pattern, href):
            return False

    # Must be on the same domain
    parsed = urlparse(href)
    if parsed.netloc and parsed.netloc != domain:
        return False

    return True


def extract_article_links(html: str, base_url: str, settings: dict) -> list[str]:
    """Extract article links from a list page."""
    soup = BeautifulSoup(html, "lxml")
    domain = urlparse(base_url).netloc
    pattern = settings.get("article_pattern", "")

    links = []
    seen = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        full_url = urljoin(base_url, href)
        # Remove fragments
        full_url = full_url.split("#")[0]

        if full_url in seen:
            continue

        if is_article_url(href, pattern, domain) or is_article_url(full_url, pattern, domain):
            seen.add(full_url)
            links.append(full_url)

    return links


def extract_list_links(html: str, base_url: str, domain: str) -> list[str]:
    """Also look for pagination links or sub-category links."""
    soup = BeautifulSoup(html, "lxml")
    links = []
    seen = set()

    # Look for "下一页" or page number links within a paging container
    paging_selectors = [
        ".pagination", ".page", ".paging", ".page_div", ".fenye",
        "#page_div", ".default_pgContainer",
    ]
    for sel in paging_selectors:
        container = soup.select_one(sel)
        if container:
            for a in container.find_all("a", href=True):
                href = a["href"].strip()
                full_url = urljoin(base_url, href)
                full_url = full_url.split("#")[0]
                if full_url not in seen:
                    seen.add(full_url)
                    links.append(full_url)

    return links


def sanitize_filename(title: str, max_len: int = 60) -> str:
    """Create a safe filename from a title."""
    # Remove invalid characters
    name = re.sub(r'[\\/:*?"<>|]', "", title)
    # Replace whitespace and special chars
    name = re.sub(r"\s+", "_", name)
    # Trim
    if len(name) > max_len:
        name = name[:max_len]
    return name


def article_exists(url: str) -> bool:
    """Check if an article has already been downloaded by scanning existing files."""
    url_hash = hashlib.md5(url.encode()).hexdigest()
    try:
        # Check progress file
        progress = load_progress()
        return url_hash in progress.get("downloaded", {})
    except Exception:
        return False


def crawl_site(settings: dict, days_filter: int | None = None, dry_run: bool = False) -> int:
    """Crawl a single government site. Returns number of articles saved."""
    region = settings["region"]
    agency = settings["agency"]
    url = settings["url"]
    domain = urlparse(url).netloc

    output_dir = POLICIES_DIR / region / agency
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*60}")
    print(f"[{region}] {agency}")
    print(f"  URL: {url}")
    print(f"  Output: {output_dir}")

    # Fetch list page
    html = fetch(url)
    if not html:
        print(f"  [!] Failed to fetch list page")
        return 0

    # Extract article links
    article_links = extract_article_links(html, url, settings)
    print(f"  Found {len(article_links)} article links on list page")

    # Also check pagination
    page_links = extract_list_links(html, url, domain)
    for page_url in page_links[:3]:  # Max 3 additional pages
        time.sleep(REQUEST_DELAY)
        page_html = fetch(page_url)
        if page_html:
            more_links = extract_article_links(page_html, page_url, settings)
            article_links.extend(more_links)
            print(f"  +{len(more_links)} links from {page_url}")

    # Deduplicate
    article_links = list(dict.fromkeys(article_links))
    # Limit
    if len(article_links) > MAX_ARTICLES_PER_SITE:
        article_links = article_links[:MAX_ARTICLES_PER_SITE]
        print(f"  Limited to {MAX_ARTICLES_PER_SITE} articles")

    if dry_run:
        for link in article_links[:5]:
            print(f"    [DRY-RUN] {link}")
        if len(article_links) > 5:
            print(f"    ... and {len(article_links) - 5} more")
        return 0

    # Download each article
    saved = 0
    for i, article_url in enumerate(article_links):
        print(f"  [{i+1}/{len(article_links)}] {article_url[:100]}")
        time.sleep(REQUEST_DELAY)

        article_html = fetch(article_url)
        if not article_html:
            continue

        try:
            result = html_to_markdown(article_html, article_url)
        except Exception as e:
            print(f"    [!] Parse error: {e}")
            continue

        if not result["markdown"] or len(result["markdown"]) < 50:
            print(f"    [-] Content too short, skipping")
            continue

        # Date filtering
        if days_filter is not None and result["date"]:
            try:
                article_date = datetime.strptime(result["date"], "%Y-%m-%d")
                cutoff = datetime.now() - timedelta(days=days_filter)
                if article_date < cutoff:
                    print(f"    [-] Too old ({result['date']}), skipping")
                    continue
            except ValueError:
                pass

        # Generate filename: {date}_{title}.md
        date_part = result["date"] if result["date"] else "unknown"
        title_part = sanitize_filename(result["title"]) if result["title"] else "untitled"
        filename = f"{date_part}_{title_part}.md"
        filepath = output_dir / filename

        # Build file content with frontmatter
        content = f"""---
title: {result['title']}
source_url: {result['source_url']}
date: {result['date']}
region: {region}
agency: {agency}
---

# {result['title']}

**来源**: {result['source_url']}
**日期**: {result['date']}
**发布机构**: {agency}

---

{result['markdown']}
"""
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)

        saved += 1
        print(f"    [+] Saved: {filename}")

    print(f"  Done: {saved} articles saved")
    return saved


def main():
    parser = argparse.ArgumentParser(description="Government policy crawler")
    parser.add_argument("--region", type=str, default=None, help="Filter by region (国家级/北京/上海/宁波/成都)")
    parser.add_argument("--days", type=int, default=None, help="Only fetch articles within N days")
    parser.add_argument("--dry-run", action="store_true", help="List URLs without downloading")
    args = parser.parse_args()

    config = load_config()

    # Filter by region
    sites = config
    if args.region:
        sites = [s for s in config if s["region"] == args.region]
        if not sites:
            print(f"No sites found for region: {args.region}")
            sys.exit(1)

    print(f"Policy Crawler")
    print(f"  Sites: {len(sites)}")
    print(f"  Days filter: {args.days if args.days else 'none'}")
    print(f"  Dry run: {args.dry_run}")
    print(f"  Output: {POLICIES_DIR}")

    total = 0
    for site in sites:
        saved = crawl_site(site, args.days, args.dry_run)
        total += saved

    print(f"\n{'='*60}")
    print(f"Total articles saved: {total}")


if __name__ == "__main__":
    main()
