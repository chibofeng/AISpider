"""
Batch policy page fetcher — fetches multiple policy URLs in parallel,
converts HTML to markdown, and saves each as a .md file.

Designed to be called from the policy-search skill to replace slow
sequential WebFetch calls with fast parallel HTTP fetching.

Usage:
  python batch_fetch.py --input 04-filtered.json --output-dir 05-policies/ --workers 10
  python batch_fetch.py --input 04-filtered.json --output-dir 05-policies/ --dry-run
"""
import argparse
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from html2md import html_to_markdown

SCRIPT_DIR = Path(__file__).parent

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

MAX_RETRIES = 3
RETRY_BASE_DELAY = 2
REQUEST_TIMEOUT = 20
DEFAULT_WORKERS = 10
MIN_CONTENT_LENGTH = 100


# ── Error type classification ──────────────────────────────────────────────

class ErrorType:
    """Structured error categories for fetch failures."""
    NETWORK_TIMEOUT = "network_timeout"
    HTTP_403_ANTI_CRAWL = "http_403_anti_crawl"
    HTTP_404_NOT_FOUND = "http_404_not_found"
    HTTP_5XX_SERVER_ERROR = "http_5xx_server_error"
    HTTP_OTHER = "http_other_error"
    CONNECTION_ERROR = "connection_error"
    CONTENT_TOO_SHORT = "content_too_short"
    REDIRECT_LOOP = "redirect_loop"
    PARSE_ERROR = "parse_error"
    OTHER = "other"


def classify_error(error_msg: str, status_code: int | None = None) -> str:
    """Classify an error message + optional HTTP status into a structured error_type."""
    if status_code == 403:
        return ErrorType.HTTP_403_ANTI_CRAWL
    if status_code == 404:
        return ErrorType.HTTP_404_NOT_FOUND
    if status_code and 500 <= status_code < 600:
        return ErrorType.HTTP_5XX_SERVER_ERROR
    if status_code and 400 <= status_code < 500:
        return ErrorType.HTTP_OTHER
    if "Timeout" in error_msg:
        return ErrorType.NETWORK_TIMEOUT
    if "Connection error" in error_msg:
        return ErrorType.CONNECTION_ERROR
    if "Content too short" in error_msg:
        return ErrorType.CONTENT_TOO_SHORT
    if "Parse error" in error_msg:
        return ErrorType.PARSE_ERROR
    if "redirect" in error_msg.lower() or "Redirect" in error_msg:
        return ErrorType.REDIRECT_LOOP
    return ErrorType.OTHER


def is_retryable(error_type: str) -> bool:
    """Determine if an error is worth retrying. Permanent failures (404, 403, parse errors)
    and content-too-short won't improve on retry."""
    non_retryable = {
        ErrorType.HTTP_404_NOT_FOUND,
        ErrorType.HTTP_403_ANTI_CRAWL,
        ErrorType.PARSE_ERROR,
        ErrorType.CONTENT_TOO_SHORT,
    }
    return error_type not in non_retryable


# ── Thread-safety helpers ───────────────────────────────────────────────────
# ── Thread-safety helpers ───────────────────────────────────────────────────

_print_lock = threading.Lock()
_results_lock = threading.Lock()

_results: list[dict] = []


def ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def log(msg: str) -> None:
    with _print_lock:
        print(msg, flush=True)


def sanitize_filename(title: str, max_len: int = 60) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "", title)
    name = re.sub(r"\s+", "_", name)
    if len(name) > max_len:
        name = name[:max_len]
    return name


def fetch_url(url: str, retries: int = MAX_RETRIES) -> tuple[str | None, str | None, int | None]:
    """Fetch a URL with retry and exponential backoff.
    Returns (html, error_type, status_code) — error_type/status_code are None on success.
    """
    last_error = None
    last_status = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()

            if resp.encoding and resp.encoding.lower() != "iso-8859-1":
                return resp.text, None, None

            content = resp.content
            head = content[:1024].decode("ascii", errors="ignore")
            meta_match = re.search(r'charset=["\']?([\w-]+)', head, re.IGNORECASE)
            encoding = meta_match.group(1) if meta_match else "utf-8"
            return content.decode(encoding, errors="replace"), None, None

        except requests.Timeout:
            last_error = f"Timeout ({REQUEST_TIMEOUT}s)"
            last_status = None
        except requests.ConnectionError as e:
            last_error = f"Connection error: {e}"
            last_status = None
        except requests.HTTPError as e:
            last_status = e.response.status_code if e.response is not None else None
            last_error = f"HTTP {last_status}"
            if last_status in (400, 401, 403, 404, 405, 410) and last_status != 429:
                error_type = classify_error(last_error, last_status)
                log(f"  ✗ [{ts()}] Non-retryable error: {url[:80]} — {last_error} ({error_type})")
                return None, error_type, last_status
        except requests.RequestException as e:
            last_error = f"Request error: {e}"
            last_status = None

        if attempt < retries:
            delay = RETRY_BASE_DELAY ** attempt
            log(f"  ⚠ [{ts()}] Retry {attempt}/{retries} in {delay}s: {url[:80]} — {last_error}")
            time.sleep(delay)

    error_type = classify_error(last_error or "unknown", last_status)
    log(f"  ✗ [{ts()}] Failed after {retries} retries: {url[:80]} — {last_error} ({error_type})")
    return None, error_type, last_status


def fetch_and_convert(
    index: int,
    total: int,
    item: dict,
    output_dir: Path,
) -> dict:
    """
    Fetch a single policy page, convert to markdown, save to file.
    Returns a result dict with timing and status.
    Thread-safe.
    """
    url = item["url"]
    t_start = time.time()

    log(f"  [{ts()}] [{index}/{total}] Fetching: {url[:100]}")

    html, error_type, http_status = fetch_url(url)
    fetch_duration = time.time() - t_start

    if not html:
        result = {
            "index": index,
            "title": item.get("title", ""),
            "url": url,
            "source_domain": item.get("source_domain", ""),
            "status": "error",
            "error": "Failed to fetch page after retries",
            "error_type": error_type or ErrorType.OTHER,
            "retryable": is_retryable(error_type or ErrorType.OTHER),
            "http_status": http_status,
            "fetch_duration_seconds": round(fetch_duration, 2),
            "content_length": 0,
            "source_file": "",
        }
        with _results_lock:
            _results.append(result)
        return result

    # Convert to markdown
    try:
        parsed = html_to_markdown(html, url)
    except Exception as e:
        result = {
            "index": index,
            "title": item.get("title", ""),
            "url": url,
            "source_domain": item.get("source_domain", ""),
            "status": "error",
            "error": f"Parse error: {e}",
            "error_type": ErrorType.PARSE_ERROR,
            "retryable": False,
            "http_status": http_status,
            "fetch_duration_seconds": round(fetch_duration, 2),
            "content_length": 0,
            "source_file": "",
        }
        with _results_lock:
            _results.append(result)
        return result

    title = parsed.get("title") or item.get("title", "untitled")
    date_str = parsed.get("date", "")
    markdown = parsed.get("markdown", "")

    if len(markdown) < MIN_CONTENT_LENGTH:
        result = {
            "index": index,
            "title": title,
            "url": url,
            "source_domain": item.get("source_domain", ""),
            "status": "error",
            "error": f"Content too short ({len(markdown)} chars)",
            "error_type": ErrorType.CONTENT_TOO_SHORT,
            "retryable": False,
            "http_status": http_status,
            "fetch_duration_seconds": round(fetch_duration, 2),
            "content_length": len(markdown),
            "source_file": "",
        }
        with _results_lock:
            _results.append(result)
        return result

    # Save to file
    padded_index = str(index).zfill(3)
    safe_title = sanitize_filename(title)
    filename = f"{padded_index}-{date_str}_{safe_title}.md" if date_str else f"{padded_index}-{safe_title}.md"
    filepath = output_dir / filename

    authority = item.get("from_site", item.get("source_domain", ""))
    content = f"""# Step 5 - 政策详情抓取: 编号 {padded_index}

<!--
  抓取时间: {datetime.now().isoformat()}
  抓取耗时: {fetch_duration:.1f}s
  抓取状态: success
  内容长度: {len(markdown)} chars
-->

| 字段         | 内容        |
| ------------ | ----------- |
| **政策名称** | {title}     |
| **发布机构** | {authority} |
| **发布日期** | {date_str}  |
| **原文链接** | {url}       |
| **抓取状态** | success     |
| **内容长度** | {len(markdown)} chars |

## 要点

{markdown[:3000]}

## 关联性

<待 Step 5.5 评分>
"""
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    total_duration = time.time() - t_start
    log(f"  ✓ [{ts()}] [{index}/{total}] Saved: {filename} ({len(markdown)} chars, {total_duration:.1f}s)")

    result = {
        "index": index,
        "title": title,
        "url": url,
        "source_domain": item.get("source_domain", ""),
        "date": date_str,
        "status": "success",
        "fetch_duration_seconds": round(fetch_duration, 2),
        "content_length": len(markdown),
        "source_file": str(filepath.relative_to(output_dir.parent.parent.parent))
        if "policy-search" in str(output_dir) else filename,
        "source_file_abs": str(filepath),
    }
    with _results_lock:
        _results.append(result)
    return result


def load_filtered_results(input_path: str) -> list[dict]:
    """Load policy URLs from 04-filtered.json or similar JSON."""
    with open(input_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    # Support both "results" key (04-filtered.json format) and flat array
    if isinstance(data, list):
        return data
    if "results" in data:
        return data["results"]
    return []


def main():
    parser = argparse.ArgumentParser(
        description="Batch fetch policy pages in parallel"
    )
    parser.add_argument("--input", type=str, required=True,
                        help="Path to JSON file with policy URLs (e.g. 04-filtered.json)")
    parser.add_argument("--output-dir", type=str, required=True,
                        help="Directory to save .md files")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                        help=f"Number of parallel workers (default: {DEFAULT_WORKERS})")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print what would be fetched without downloading")
    parser.add_argument("--summary", type=str, default=None,
                        help="Path to write summary JSON (default: <output-dir>/../05-fetch-summary.json)")
    args = parser.parse_args()

    items = load_filtered_results(args.input)
    if not items:
        print(f"No results found in {args.input}")
        sys.exit(1)

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    total = len(items)
    workers = min(args.workers, total)

    print(f"{'='*60}")
    print(f"Batch Policy Fetcher")
    print(f"  Input: {args.input}")
    print(f"  URLs to fetch: {total}")
    print(f"  Workers: {workers}")
    print(f"  Output: {output_dir}")
    print(f"  Retries: {MAX_RETRIES}")
    print(f"  Timeout: {REQUEST_TIMEOUT}s")
    print(f"{'='*60}")

    if args.dry_run:
        for i, item in enumerate(items, 1):
            print(f"  [{i}/{total}] {item.get('title', item.get('url', ''))[:100]}")
            print(f"         {item.get('url', '')}")
        return

    t_start = time.time()

    # Parallel fetch all URLs
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {}
        for i, item in enumerate(items, 1):
            future = executor.submit(
                fetch_and_convert, i, total, item, output_dir
            )
            futures[future] = i

        for future in as_completed(futures):
            try:
                future.result()
            except Exception as e:
                idx = futures[future]
                log(f"  ✗ [{ts()}] [{idx}/{total}] Unexpected error: {e}")
                with _results_lock:
                    _results.append({
                        "index": idx,
                        "title": "",
                        "url": "",
                        "status": "error",
                        "error": str(e),
                        "error_type": ErrorType.OTHER,
                        "retryable": True,
                        "http_status": None,
                        "fetch_duration_seconds": 0,
                        "content_length": 0,
                        "source_file": "",
                    })

    # Sort results by index
    _results.sort(key=lambda r: r["index"])

    elapsed = time.time() - t_start

    # Stats
    succeeded = [r for r in _results if r["status"] == "success"]
    failed = [r for r in _results if r["status"] != "success"]
    total_content = sum(r.get("content_length", 0) for r in succeeded)
    fetch_times = [r.get("fetch_duration_seconds", 0) for r in _results if r["fetch_duration_seconds"] > 0]

    # Build errors summary by error_type
    error_summary: dict[str, int] = {}
    for r in failed:
        et = r.get("error_type", ErrorType.OTHER)
        error_summary[et] = error_summary.get(et, 0) + 1

    summary = {
        "_step": "Step 5 - 批量并行抓取: Python ThreadPoolExecutor 并行获取所有政策页面",
        "timing": {
            "started_at": datetime.fromtimestamp(t_start).isoformat(),
            "completed_at": datetime.now().isoformat(),
            "duration_seconds": round(elapsed, 2),
            "parallelism": f"{workers} workers",
            "slowest_fetch_seconds": round(max(fetch_times), 2) if fetch_times else 0,
            "fastest_fetch_seconds": round(min(fetch_times), 2) if fetch_times else 0,
            "avg_fetch_seconds": round(sum(fetch_times) / len(fetch_times), 2) if fetch_times else 0,
        },
        "total_urls": total,
        "succeeded": len(succeeded),
        "failed": len(failed),
        "errors": error_summary,
        "total_content_chars": total_content,
        "results": _results,
    }

    # Write summary
    summary_path = args.summary or str(output_dir.parent / "05-fetch-summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print(f"\n{'='*60}")
    print(f"Batch Fetch Complete:")
    print(f"  Total elapsed: {elapsed:.1f}s")
    print(f"  Succeeded: {len(succeeded)}/{total}")
    print(f"  Failed: {len(failed)}/{total}")
    print(f"  Total content: {total_content:,} chars")
    if fetch_times:
        print(f"  Fetch time: min={min(fetch_times):.1f}s, max={max(fetch_times):.1f}s, avg={sum(fetch_times)/len(fetch_times):.1f}s")
    print(f"  Summary: {summary_path}")

    if failed:
        print(f"\n  Failed URLs:")
        for r in failed:
            print(f"    [{r['index']}] {r.get('url', '?')[:100]}")
            print(f"         Error: {r.get('error', 'unknown')}")

    sys.exit(0 if len(failed) == 0 else 1)


if __name__ == "__main__":
    main()
