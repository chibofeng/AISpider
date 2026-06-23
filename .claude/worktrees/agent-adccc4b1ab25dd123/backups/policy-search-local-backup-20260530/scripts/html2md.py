"""
HTML to Markdown converter for Chinese government policy pages.
Uses BeautifulSoup to extract article content and convert to clean markdown.
"""
import re
from bs4 import BeautifulSoup, NavigableString, Tag
from urllib.parse import urljoin


def html_to_markdown(html: str, base_url: str = "") -> dict:
    """
    Convert HTML content to markdown. Returns a dict with:
      - title: extracted title
      - date: extracted date (YYYY-MM-DD or empty)
      - markdown: body content in markdown
      - source_url: the base_url passed in
    """
    soup = BeautifulSoup(html, "lxml")

    # Remove noise elements
    for tag in soup.find_all(["script", "style", "noscript", "iframe", "nav", "footer"]):
        tag.decompose()

    # Extract title
    title = _extract_title(soup)

    # Extract date
    date_str = _extract_date(soup)

    # Find main content container
    content = _find_content(soup)

    # Convert to markdown
    md_lines = []
    if content:
        _convert_element(content, md_lines, base_url)

    body = "\n\n".join(md_lines)

    # Clean up excessive whitespace
    body = re.sub(r"\n{3,}", "\n\n", body)
    body = body.strip()

    return {
        "title": title,
        "date": date_str,
        "markdown": body,
        "source_url": base_url,
    }


def _extract_title(soup: BeautifulSoup) -> str:
    """Extract the policy title from various common patterns."""
    # Try <title> tag
    title_tag = soup.find("title")
    if title_tag and title_tag.get_text(strip=True):
        t = title_tag.get_text(strip=True)
        # Remove common suffixes
        t = re.sub(r"[-_|].*?(?:政府|部门|网站|首页).*$", "", t)
        t = t.strip()
        if len(t) > 5:
            return t

    # Try common title selectors in Chinese government sites
    selectors = [
        "h1", ".article-title", ".news-title", ".content-title",
        "#title", ".tit", ".bt", ".xxgk_title", ".wzbt",
        ".main-title", ".detail-title",
    ]
    for sel in selectors:
        el = soup.select_one(sel)
        if el and el.get_text(strip=True):
            return el.get_text(strip=True)

    return ""


def _extract_date(soup: BeautifulSoup) -> str:
    """Extract publication date."""
    text = soup.get_text()

    # Common date patterns: 2025-04-08, 2025年4月8日, 2025-04-08 14:30
    patterns = [
        r"(\d{4}[-/]\d{1,2}[-/]\d{1,2})",
        r"(\d{4}年\d{1,2}月\d{1,2}日)",
        r"发布时间[:：]\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})",
        r"发布日期[:：]\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})",
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            d = m.group(1)
            # Normalize to YYYY-MM-DD
            d = d.replace("年", "-").replace("月", "-").replace("日", "").replace("/", "-")
            return d
    return ""


def _find_content(soup: BeautifulSoup) -> Tag | None:
    """Find the main content container."""
    # Common content container IDs/classes in Chinese government sites
    selectors = [
        "#UCAP-CONTENT", "#zoom", "#content", "#article-content",
        ".article-content", ".news-content", ".content-text",
        ".TRS_Editor", ".TRS_PreAppend", ".Custom_UnionStyle",
        ".xxgk_content", ".wzcon", ".main-content",
        ".detail-content", ".article", "article",
        "#mainText", ".text", ".con",
    ]
    for sel in selectors:
        el = soup.select_one(sel)
        if el:
            return el

    # Fallback: find the largest text block
    candidates = []
    for div in soup.find_all(["div", "article", "section"]):
        text_len = len(div.get_text(strip=True))
        if text_len > 200:
            candidates.append((text_len, div))
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    return soup.find("body")


def _convert_element(el: Tag, lines: list[str], base_url: str) -> None:
    """Recursively convert an HTML element to markdown lines."""
    for child in el.children:
        if isinstance(child, NavigableString):
            text = str(child).strip()
            if text:
                # Append to last line if it's a paragraph continuation
                if lines and not lines[-1].startswith(("#", "-", "|", ">")):
                    lines[-1] += text
                else:
                    lines.append(text)
            continue

        if not isinstance(child, Tag):
            continue

        tag_name = child.name.lower()

        # Skip hidden elements
        style = child.get("style", "")
        if "display:none" in style or "display: none" in style:
            continue

        # Headings
        if tag_name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(tag_name[1])
            text = child.get_text(strip=True)
            if text:
                lines.append(f"{'#' * level} {text}")
            continue

        # Paragraphs
        if tag_name == "p":
            text = child.get_text(strip=True)
            if text and len(text) > 3:
                lines.append(text)
            continue

        # Links
        if tag_name == "a":
            href = child.get("href", "")
            text = child.get_text(strip=True)
            if text:
                if href and not href.startswith("javascript"):
                    full_url = urljoin(base_url, href)
                    lines.append(f"[{text}]({full_url})")
                else:
                    lines.append(text)
            continue

        # Lists
        if tag_name == "li":
            text = child.get_text(strip=True)
            if text:
                lines.append(f"- {text}")
            continue

        # Tables
        if tag_name == "table":
            _convert_table(child, lines)
            continue

        # Images
        if tag_name == "img":
            src = child.get("src", "")
            alt = child.get("alt", "")
            if src:
                full_src = urljoin(base_url, src)
                lines.append(f"![{alt}]({full_src})")
            continue

        # Line breaks
        if tag_name == "br":
            lines.append("")
            continue

        # Strong/bold
        if tag_name in ("strong", "b"):
            text = child.get_text(strip=True)
            if text:
                lines.append(f"**{text}**")
            continue

        # Horizontal rules
        if tag_name == "hr":
            lines.append("---")
            continue

        # Blockquotes
        if tag_name == "blockquote":
            text = child.get_text(strip=True)
            if text:
                for line in text.split("\n"):
                    lines.append(f"> {line.strip()}")
            continue

        # Pre/code
        if tag_name in ("pre", "code"):
            text = child.get_text()
            lines.append(f"```\n{text}\n```")
            continue

        # Divs, spans, sections: recurse
        _convert_element(child, lines, base_url)


def _convert_table(table: Tag, lines: list[str]) -> None:
    """Convert an HTML table to markdown table."""
    rows = table.find_all("tr")
    if not rows or len(rows) < 1:
        return

    lines.append("")

    for i, row in enumerate(rows):
        cells = row.find_all(["td", "th"])
        cell_texts = [c.get_text(strip=True).replace("\n", " ") for c in cells]
        if not cell_texts:
            continue
        lines.append("| " + " | ".join(cell_texts) + " |")
        if i == 0:
            lines.append("| " + " | ".join(["---"] * len(cell_texts)) + " |")

    lines.append("")
