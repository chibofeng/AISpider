"""
Government policy crawler - fetches policy pages from Chinese government websites,
converts HTML to markdown, and saves locally for offline search.

v2: Parallel fetching with ThreadPoolExecutor, retry with exponential backoff,
    error logging to errors.json, real-time progress output.

Usage:
  python crawl.py                          # Full crawl (all sites, all articles)
  python crawl.py --region 北京             # Only Beijing sites
  python crawl.py --days 30                 # Only last 30 days
  python crawl.py --region 北京 --days 90
  python crawl.py --dry-run                 # List URLs without fetching
  python crawl.py --workers 8               # Set parallel workers (default: 8)
  python crawl.py --no-parallel             # Force sequential mode
"""
import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from html2md import html_to_markdown

SCRIPT_DIR = Path(__file__).parent
CONFIG_PATH = SCRIPT_DIR / "config.json"
POLICIES_DIR = SCRIPT_DIR.parent / "policies"
ERRORS_FILE = SCRIPT_DIR / "errors.json"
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

# ── Configurable constants ──────────────────────────────────────────
MAX_RETRIES = 3                # Max retry attempts per request
RETRY_BASE_DELAY = 2           # Base seconds for exponential backoff (2s → 4s → 8s)
REQUEST_TIMEOUT = 15           # Connect + read timeout per request (seconds)
MAX_ARTICLES_PER_SITE = 50
DEFAULT_WORKERS = 8            # Default parallel workers

# ── Thread-safe state ──────────────────────────────────────────────
_print_lock = threading.Lock()
_errors_lock = threading.Lock()
_progress_lock = threading.Lock()

_errors_log: list[dict] = []
_global_counters = {
    "total_links_found": 0,
    "total_fetched": 0,
    "total_saved": 0,
    "total_failed": 0,
    "total_retried": 0,
}


def ts() -> str:
    """Timestamp for logging."""
    return datetime.now().strftime("%H:%M:%S")


def log(msg: str) -> None:
    """Thread-safe print."""
    with _print_lock:
        print(msg, flush=True)


def record_error(entry: dict) -> None:
    """Thread-safe error recording."""
    entry["timestamp"] = datetime.now().isoformat()
    with _errors_lock:
        _errors_log.append(entry)


def bump_counter(key: str, delta: int = 1) -> int:
    """Thread-safe counter increment. Returns new value."""
    with _progress_lock:
        _global_counters[key] += delta
        return _global_counters[key]


def flush_errors() -> None:
    """Write accumulated errors to errors.json."""
    with _errors_lock:
        if _errors_log:
            with open(ERRORS_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "total_errors": len(_errors_log),
                        "errors": _errors_log,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )


# ── Config helpers ─────────────────────────────────────────────────

def load_config() -> list[dict]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)
    # Support both array format and {sites: [...], allowed_domains: [...]} format
    if isinstance(config, dict) and "sites" in config:
        return config["sites"]
    return config


def load_progress() -> dict:
    if PROGRESS_FILE.exists():
        with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_progress(progress: dict) -> None:
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False, indent=2)


# ── HTTP with retry ────────────────────────────────────────────────

def fetch(url: str, retries: int = MAX_RETRIES) -> str | None:
    """
    Fetch a URL with retry and exponential backoff.
    Returns decoded HTML text, or None on failure.
    """
    last_error = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()

            # Detect encoding
            if resp.encoding and resp.encoding.lower() != "iso-8859-1":
                return resp.text

            content = resp.content
            head = content[:1024].decode("ascii", errors="ignore")
            meta_match = re.search(r'charset=["\']?([\w-]+)', head, re.IGNORECASE)
            encoding = meta_match.group(1) if meta_match else "utf-8"

            return content.decode(encoding, errors="replace")

        except requests.Timeout as e:
            last_error = f"Timeout ({REQUEST_TIMEOUT}s)"
            kind = "timeout"
        except requests.ConnectionError as e:
            last_error = f"Connection error: {e}"
            kind = "connection"
        except requests.HTTPError as e:
            status = e.response.status_code if e.response is not None else "?"
            last_error = f"HTTP {status}: {e}"
            kind = f"http_{status}"
            # Don't retry client errors except 429
            if status in (400, 401, 403, 404, 405, 410) and status != 429:
                record_error({
                    "url": url,
                    "error": last_error,
                    "kind": kind,
                    "attempts": attempt,
                    "retriable": False,
                })
                return None
        except requests.RequestException as e:
            last_error = f"Request error: {e}"
            kind = "request"

        if attempt < retries:
            delay = RETRY_BASE_DELAY ** attempt  # 2, 4, 8 seconds
            log(f"  ⚠ [{ts()}] Retry {attempt}/{retries} in {delay}s for {url[:80]} — {last_error}")
            bump_counter("total_retried")
            time.sleep(delay)
        else:
            record_error({
                "url": url,
                "error": last_error,
                "kind": kind,
                "attempts": attempt,
                "retriable": True,
            })

    return None


# ── URL matching ───────────────────────────────────────────────────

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
        full_url = full_url.split("#")[0]

        if full_url in seen:
            continue

        if is_article_url(href, pattern, domain) or is_article_url(full_url, pattern, domain):
            seen.add(full_url)
            links.append(full_url)

    return links


def extract_list_links(html: str, base_url: str, domain: str) -> list[str]:
    """Look for pagination links."""
    soup = BeautifulSoup(html, "lxml")
    links = []
    seen = set()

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


# ── File helpers ───────────────────────────────────────────────────

def sanitize_filename(title: str, max_len: int = 60) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "", title)
    name = re.sub(r"\s+", "_", name)
    if len(name) > max_len:
        name = name[:max_len]
    return name


# ── Article download (parallel per-article) ────────────────────────

def _download_article(
    article_url: str,
    index: int,
    total: int,
    output_dir: Path,
    region: str,
    agency: str,
    days_filter: int | None,
    site_label: str,
) -> tuple[str, bool]:
    """
    Download and save a single article. Returns (url, success).
    Thread-safe — writes to a unique file.
    """
    log(f"  [{ts()}] [{index}/{total}] {article_url[:100]}")

    article_html = fetch(article_url)
    if not article_html:
        bump_counter("total_failed")
        return (article_url, False)

    bump_counter("total_fetched")

    try:
        result = html_to_markdown(article_html, article_url)
    except Exception as e:
        log(f"    [!] Parse error: {e}")
        record_error({
            "url": article_url,
            "error": f"Parse error: {e}",
            "kind": "parse",
            "site": site_label,
        })
        bump_counter("total_failed")
        return (article_url, False)

    if not result["markdown"] or len(result["markdown"]) < 50:
        log(f"    [-] Content too short, skipping")
        bump_counter("total_failed")
        return (article_url, False)

    # Date filtering
    if days_filter is not None and result["date"]:
        try:
            article_date = datetime.strptime(result["date"], "%Y-%m-%d")
            cutoff = datetime.now() - timedelta(days=days_filter)
            if article_date < cutoff:
                log(f"    [-] Too old ({result['date']}), skipping")
                bump_counter("total_failed")
                return (article_url, False)
        except ValueError:
            pass

    # Write file
    date_part = result["date"] if result["date"] else "unknown"
    title_part = sanitize_filename(result["title"]) if result["title"] else "untitled"
    filename = f"{date_part}_{title_part}.md"
    filepath = output_dir / filename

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

    bump_counter("total_saved")
    log(f"    [+] Saved: {filename}")
    return (article_url, True)


# ── Site crawling (parallel per-site) ──────────────────────────────

def crawl_site(
    settings: dict,
    days_filter: int | None = None,
    dry_run: bool = False,
    workers: int = DEFAULT_WORKERS,
) -> int:
    """Crawl a single government site. Uses parallel article downloads."""
    region = settings["region"]
    agency = settings["agency"]
    url = settings["url"]
    domain = urlparse(url).netloc
    site_label = f"[{region}] {agency}"

    output_dir = POLICIES_DIR / region / agency
    output_dir.mkdir(parents=True, exist_ok=True)

    log(f"\n{'='*60}")
    log(f"[{ts()}] {site_label}")
    log(f"  URL: {url}")
    log(f"  Output: {output_dir}")

    # ── Fetch list page ──
    html = fetch(url)
    if not html:
        log(f"  [!] Failed to fetch list page for {site_label}")
        record_error({
            "site": site_label,
            "url": url,
            "error": "Failed to fetch list page",
            "kind": "list_page_fetch",
        })
        return 0

    # ── Extract links ──
    article_links = extract_article_links(html, url, settings)
    log(f"  Found {len(article_links)} article links on list page")

    # ── Pagination (sequential, low volume) ──
    page_links = extract_list_links(html, url, domain)
    for page_url in page_links[:3]:
        time.sleep(1)  # Small delay between pagination fetches
        page_html = fetch(page_url)
        if page_html:
            more_links = extract_article_links(page_html, page_url, settings)
            article_links.extend(more_links)
            log(f"  +{len(more_links)} links from page {page_url[:80]}")

    # ── Deduplicate + Limit ──
    article_links = list(dict.fromkeys(article_links))
    if len(article_links) > MAX_ARTICLES_PER_SITE:
        article_links = article_links[:MAX_ARTICLES_PER_SITE]
        log(f"  Limited to {MAX_ARTICLES_PER_SITE} articles")

    bump_counter("total_links_found", len(article_links))

    if dry_run:
        for link in article_links[:5]:
            log(f"    [DRY-RUN] {link}")
        if len(article_links) > 5:
            log(f"    ... and {len(article_links) - 5} more")
        return 0

    if not article_links:
        log(f"  No articles to download for {site_label}")
        return 0

    # ── Download articles in parallel ──
    total = len(article_links)
    saved = 0

    if workers <= 1:
        # Sequential mode
        for i, article_url in enumerate(article_links, 1):
            _, ok = _download_article(
                article_url, i, total, output_dir, region, agency, days_filter, site_label
            )
            if ok:
                saved += 1
            time.sleep(1)  # Polite delay between requests to same site
    else:
        # Parallel mode — use ThreadPoolExecutor
        # Submit all tasks to the executor
        with ThreadPoolExecutor(max_workers=min(workers, total)) as executor:
            futures = {}
            for i, article_url in enumerate(article_links, 1):
                future = executor.submit(
                    _download_article,
                    article_url, i, total, output_dir, region, agency, days_filter, site_label,
                )
                futures[future] = article_url

            # Collect results as they complete
            for future in as_completed(futures):
                url_done, ok = future.result()
                if ok:
                    saved += 1

    log(f"  [{ts()}] Done: {site_label} — {saved}/{total} articles saved")
    return saved


# ── Main ────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Government policy crawler v2 — parallel + retry"
    )
    parser.add_argument("--region", type=str, default=None,
                        help="Filter by region (国家级/北京/上海/宁波/成都)")
    parser.add_argument("--days", type=int, default=None,
                        help="Only fetch articles within N days")
    parser.add_argument("--dry-run", action="store_true",
                        help="List URLs without downloading")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                        help=f"Number of parallel workers (default: {DEFAULT_WORKERS})")
    parser.add_argument("--no-parallel", action="store_true",
                        help="Force sequential mode (--workers 1)")
    args = parser.parse_args()

    workers = 1 if args.no_parallel else args.workers

    config = load_config()

    sites = config
    if args.region:
        sites = [s for s in config if s["region"] == args.region]
        if not sites:
            print(f"No sites found for region: {args.region}")
            sys.exit(1)

    print(f"{'='*60}")
    print(f"Policy Crawler v2")
    print(f"  Sites: {len(sites)}")
    print(f"  Days filter: {args.days if args.days else 'none'}")
    print(f"  Dry run: {args.dry_run}")
    print(f"  Workers: {workers} {'(sequential)' if workers <= 1 else '(parallel)'}")
    print(f"  Max retries per request: {MAX_RETRIES}")
    print(f"  Request timeout: {REQUEST_TIMEOUT}s")
    print(f"  Output: {POLICIES_DIR}")
    print(f"  Error log: {ERRORS_FILE}")

    t_start = time.time()

    total_saved = 0
    for site in sites:
        saved = crawl_site(site, args.days, args.dry_run, workers)
        total_saved += saved

    # ── Flush error log ──
    flush_errors()

    elapsed = time.time() - t_start
    print(f"\n{'='*60}")
    print(f"Summary:")
    print(f"  Total elapsed: {elapsed:.1f}s")
    print(f"  Sites crawled: {len(sites)}")
    print(f"  Links found:   {_global_counters['total_links_found']}")
    print(f"  Fetched:       {_global_counters['total_fetched']}")
    print(f"  Saved:         {total_saved}")
    print(f"  Failed:        {_global_counters['total_failed']}")
    print(f"  Retries:       {_global_counters['total_retried']}")
    print(f"  Errors logged: {len(_errors_log)}")

    if _errors_log:
        print(f"\nErrors written to: {ERRORS_FILE}")
        # Print error summary
        by_kind = {}
        for e in _errors_log:
            k = e.get("kind", "unknown")
            by_kind[k] = by_kind.get(k, 0) + 1
        for kind, count in sorted(by_kind.items(), key=lambda x: -x[1]):
            print(f"  {kind}: {count}")

    if not args.dry_run and _errors_log:
        print(f"\n💡 Tip: Review {ERRORS_FILE} for details on failed requests.")
        print(f"   Rerun with the same args to retry failed URLs only.")


if __name__ == "__main__":
    main()
