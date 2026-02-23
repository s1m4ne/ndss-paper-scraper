#!/usr/bin/env python3
"""
NDSS Proceedings Scraper
========================
Scrapes NDSS accepted papers from ndss-symposium.org across all years.
Extracts title, authors, abstract (when available), and PDF URLs.
Outputs BibTeX format.

Three site eras:
  Modern  (2019-2026): /ndss-paper/{slug}/ with div.paper-data
  Legacy  (2000-2015, 2017): /ndssYYYY/.../{slug}/ with Author(s):/Abstract:
  No-page (2016, 2018): PDF direct links only, no abstracts available

Usage:
    # Single year → output/bibtex/NDSS2024.bib
    python ndss_scrape.py --year 2024

    # Range of years → output/bibtex/NDSS_2019-2026.bib
    python ndss_scrape.py --year-range 2019 2026

    # All available years → output/bibtex/NDSS_1997-2026.bib
    python ndss_scrape.py --all

    # Also output per-year files
    python ndss_scrape.py --all --per-year

    # Test mode: 5 papers per year
    python ndss_scrape.py --year 2024 --limit 5

    # Fast parallel fetching (8 threads)
    python ndss_scrape.py --all -w 8

    # List only (skip individual page fetching, no abstracts)
    python ndss_scrape.py --year-range 2000 2026 --list-only

    # Custom output directory
    python ndss_scrape.py --all -o data/ndss/
"""

from __future__ import annotations

import argparse
import html as html_lib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path
from threading import Lock

# ============================================================
# Constants
# ============================================================

BASE_URL = "https://www.ndss-symposium.org"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

MIN_YEAR = 1993
MAX_YEAR = 2026

# Years where the accepted-papers list links directly to PDFs
# (no individual paper pages exist → no abstracts from site)
NO_PAPER_PAGE_YEARS = {2016, 2018}


# ============================================================
# HTTP Utilities
# ============================================================

def fetch_html(url: str, retries: int = 3) -> tuple[str, str]:
    """Fetch HTML content from URL with retries.

    Returns:
        (html_content, final_url) — final_url may differ from input if redirected.
    """
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as resp:
                final_url = resp.url
                return resp.read().decode("utf-8", errors="replace"), final_url
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            if attempt < retries - 1:
                wait = (attempt + 1) * 3
                print(f"    Retry {attempt+1}: HTTP {e.code}. Waiting {wait}s...",
                      file=sys.stderr)
                time.sleep(wait)
            else:
                raise
        except Exception as e:
            if attempt < retries - 1:
                wait = (attempt + 1) * 3
                print(f"    Retry {attempt+1}: {e}. Waiting {wait}s...",
                      file=sys.stderr)
                time.sleep(wait)
            else:
                raise
    return "", url


# ============================================================
# List Page Parsers
# ============================================================

def get_accepted_papers_url(year: int) -> str:
    """Get the URL for a year's accepted papers page."""
    return f"{BASE_URL}/ndss{year}/accepted-papers/"


class PaperListParserPtCv(HTMLParser):
    """Parser for pages using PT Content Views plugin (e.g. NDSS 2026).

    Structure:
      <div class="pt-cv-content-item ...">
        <h2 class="pt-cv-title"><a href="URL">Title</a></h2>
        <div class="pt-cv-ctf-display_authors">Authors (Affiliations)</div>
      </div>
    """

    def __init__(self):
        super().__init__()
        self.papers: list[dict] = []
        self._in_title = False
        self._in_authors = False
        self._title_buf = ""
        self._url_buf = ""
        self._author_buf = ""

    def handle_starttag(self, tag, attrs):
        ad = dict(attrs)
        cls = ad.get("class", "")
        if tag == "h2" and "pt-cv-title" in cls:
            self._in_title = True
            self._title_buf = ""
            self._url_buf = ""
        elif tag == "a" and self._in_title:
            self._url_buf = ad.get("href", "")
        elif tag == "div" and (
            "display_authors" in cls or "ctf-display_authors" in cls
        ):
            self._in_authors = True
            self._author_buf = ""

    def handle_endtag(self, tag):
        if tag == "h2" and self._in_title:
            self._in_title = False
        elif tag == "div" and self._in_authors:
            self._in_authors = False
            if self._title_buf.strip():
                self.papers.append({
                    "title": self._title_buf.strip(),
                    "url": self._url_buf,
                    "authors": _clean_authors(self._author_buf.strip()),
                    "pdf_url": "",
                })
            self._title_buf = ""
            self._url_buf = ""
            self._author_buf = ""

    def handle_data(self, data):
        if self._in_title:
            self._title_buf += data
        elif self._in_authors:
            self._author_buf += data


def _clean_authors(text: str) -> str:
    """Remove affiliations in parentheses and clean whitespace."""
    text = re.sub(r"\s*\([^)]*\)", "", text)
    return re.sub(r"\s+", " ", text).strip().rstrip(",")


def _is_paper_title(text: str) -> bool:
    """Check if a heading is likely a paper title (not a section label)."""
    t = text.strip().lower()
    if len(t) < 8:
        return False
    skip = [
        r"^(summer|fall|winter|spring)\b",
        r"^session\s",
        r"^(keynote|panel|tutorial|workshop|invited)\b",
        r"^(best|distinguished)\s+paper",
        r"^(opening|closing|lunch|break|reception|registration)\b",
        r"^(program|programme)\b",
        r"^accepted\s+papers",
        r"^call\s+for",
        r"^\d{4}\s",
        r"^related\b",
        r"^quick\s+links",
        r"^about\b",
        r"^contact\b",
        r"^subscribe\b",
        r"^recent\b",
        r"^categories?\b",
        r"^archives?\b",
        r"^search\b",
        r"^share\b",
        r"^tag\b",
        r"^menu\b",
        r"^navigation\b",
        r"^follow\b",
        r"^ndss\s",
        r"^previous\s+events?\b",
    ]
    return not any(re.match(p, t) for p in skip)


def parse_list_page_general(html_content: str) -> list[dict]:
    """Parse accepted papers list for most years (not PT Content Views).

    Works by splitting HTML on h2/h3 headings and extracting paper info
    from each section. Handles both:
      - Title inside <a> in heading (2019-2025)
      - Title in plain heading + separate Read More link (2000-2018)
    """
    papers = []

    # Remove HTML comments (e.g., commented-out headings that confuse splitting)
    html_content = re.sub(r"<!--.*?-->", "", html_content, flags=re.DOTALL)

    # Split by h2/h3 headings → [before, heading1, after1, heading2, after2, ...]
    parts = re.split(r"<h[23][^>]*>(.*?)</h[23]>", html_content, flags=re.DOTALL)

    for i in range(1, len(parts), 2):
        heading_html = parts[i]
        after = parts[i + 1] if i + 1 < len(parts) else ""

        # Extract title and optional URL from heading
        link_m = re.search(
            r'<a\s+href="([^"]*)"[^>]*>(.*?)</a>', heading_html, re.DOTALL
        )
        if link_m:
            url = link_m.group(1)
            title = re.sub(r"<[^>]+>", "", link_m.group(2)).strip()
        else:
            url = ""
            title = re.sub(r"<[^>]+>", "", heading_html).strip()

        title = html_lib.unescape(title).strip()
        if not _is_paper_title(title):
            continue

        # Find "Read More" / "More Details" link after heading
        rm_pattern = (
            r'<a\s+[^>]*href="([^"]*)"[^>]*>\s*(?:<[^>]*>\s*)*'
            r"(?:Read More|More Details|More details)"
            r"(?:\s*<[^>]*>)*\s*</a>"
        )
        rm_m = re.search(rm_pattern, after[:2000], re.DOTALL | re.IGNORECASE)

        if rm_m:
            rm_url = rm_m.group(1)
            if not url:
                url = rm_url
            elif ".pdf" in url and ".pdf" not in rm_url:
                url = rm_url  # prefer paper page over PDF

        # Extract author text: between heading and Read More link
        author_section = after[: rm_m.start()] if rm_m else after[:600]
        author_text = re.sub(r"<[^>]+>", " ", author_section)
        author_text = html_lib.unescape(author_text)
        author_text = re.sub(r"\s+", " ", author_text).strip()
        author_text = re.sub(
            r"\s*(Read More|More Details|More details|Paper)\s*$",
            "", author_text, flags=re.IGNORECASE,
        ).strip()
        author_clean = _clean_authors(author_text)

        # Make URL absolute
        if url and not url.startswith("http"):
            url = BASE_URL + (url if url.startswith("/") else "/" + url)

        # Detect PDF direct link
        pdf_url = ""
        if url and url.endswith(".pdf"):
            pdf_url = url
            url = ""  # no paper page

        papers.append({
            "title": title,
            "url": url,
            "authors": author_clean,
            "pdf_url": pdf_url,
        })

    return papers


def _deduplicate_papers(papers: list[dict]) -> list[dict]:
    """Remove duplicate entries (same title), keeping the one with a URL."""
    seen: dict[str, int] = {}
    result: list[dict] = []
    for p in papers:
        key = p["title"].lower().strip()
        if key in seen:
            idx = seen[key]
            # If existing entry has no URL but this one does, replace
            if not result[idx].get("url") and p.get("url"):
                result[idx] = p
        else:
            seen[key] = len(result)
            result.append(p)
    return result


def parse_list_page(html_content: str, year: int) -> list[dict]:
    """Parse accepted papers list, auto-detecting format."""
    if "pt-cv-title" in html_content:
        parser = PaperListParserPtCv()
        parser.feed(html_content)
        for p in parser.papers:
            if p["url"] and not p["url"].startswith("http"):
                p["url"] = BASE_URL + p["url"]
        return _deduplicate_papers(parser.papers)
    return _deduplicate_papers(parse_list_page_general(html_content))


# ============================================================
# Paper Detail Page Parsers
# ============================================================

def extract_details_modern(html_content: str) -> dict:
    """Extract from modern template (2019-2026): div.paper-data.

    Structure:
      <div class="paper-data">
        <p><strong>AUTHORS</strong></p>
        <p>ABSTRACT</p>
      </div>
      <div class="paper-buttons">
        <a class="... pdf-button ...">Paper</a>
      </div>
    """
    result = {"abstract": "", "pdf_url": ""}

    m = re.search(
        r'<div\s+class="paper-data">(.*?)</div>', html_content, re.DOTALL
    )
    if not m:
        return result

    paper_data = m.group(1)

    # Abstract: everything after the last </strong> in paper-data
    strong_parts = paper_data.split("</strong>")
    if len(strong_parts) >= 2:
        abstract_html = strong_parts[-1]
        text = re.sub(r"<[^>]+>", " ", abstract_html)
        text = html_lib.unescape(text)
        text = re.sub(r"\s+", " ", text).strip().strip(")")
        if len(text) > 50:
            result["abstract"] = text

    # PDF link
    m_pdf = re.search(
        r'class="[^"]*pdf-button[^"]*"[^>]*href="([^"]*)"', html_content
    )
    if not m_pdf:
        m_pdf = re.search(r'href="([^"]*\.pdf)"', html_content)
    if m_pdf:
        pdf = m_pdf.group(1)
        if not pdf.startswith("http"):
            pdf = BASE_URL + pdf
        result["pdf_url"] = pdf

    return result


def extract_details_legacy(html_content: str) -> dict:
    """Extract from legacy template (2000-2015, 2017).

    Structure:
      <p><strong>Author(s): </strong>NAMES</p>
      <p><strong>Download: </strong><a href="PDF">Paper</a></p>
      <h2>Abstract:</h2>
      <p>ABSTRACT TEXT</p>
    """
    result = {"abstract": "", "pdf_url": ""}

    # Abstract: all content between "Abstract:" heading and next heading/section
    m_abs = re.search(
        r"<h[23][^>]*>\s*Abstract:?\s*</h[23]>\s*(.*?)(?=<h[23]|<section|<footer|$)",
        html_content, re.DOTALL,
    )
    if m_abs:
        abs_html = m_abs.group(1)
        text = re.sub(r"<[^>]+>", " ", abs_html)
        text = html_lib.unescape(text)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > 50:
            result["abstract"] = text

    # Fallback: some older pages (pre-2012) have abstract text as a plain
    # paragraph without an "Abstract:" heading. Look for substantial text
    # in the main content area that isn't a label field.
    if not result["abstract"]:
        # Try to isolate the main content area
        content = html_content
        m_main = re.search(
            r'<section[^>]*class="[^"]*new-wrapper[^"]*"[^>]*>(.*?)(?:</section>|<footer)',
            content, re.DOTALL,
        )
        if m_main:
            content = m_main.group(1)

        label_re = re.compile(
            r"^(Author|Download|Date|Document|Additional|Associated|"
            r"Published|Presented|Event|Category|Tag|Share|Related)",
            re.IGNORECASE,
        )
        for m_p in re.finditer(r"<p[^>]*>(.*?)</p>", content, re.DOTALL):
            ptext = re.sub(r"<[^>]+>", "", m_p.group(1))
            ptext = html_lib.unescape(ptext)
            ptext = re.sub(r"\s+", " ", ptext).strip()
            if len(ptext) < 100:
                continue
            if label_re.match(ptext):
                continue
            result["abstract"] = ptext
            break

    # PDF URL
    m_pdf = re.search(
        r"Download:?\s*</strong>\s*<a\s+href=\"([^\"]*)\"", html_content
    )
    if not m_pdf:
        m_pdf = re.search(r'href="([^"]*\.pdf)"', html_content)
    if m_pdf:
        pdf = m_pdf.group(1)
        if not pdf.startswith("http"):
            pdf = BASE_URL + pdf
        result["pdf_url"] = pdf

    return result


def extract_details_simple(html_content: str) -> dict:
    """Extract from simple template (some pre-2012 pages).

    These pages have no "Author(s):" label and no "Abstract:" heading.
    Content is directly inside section.new-wrapper:
      <section class="new-wrapper">
        <p><strong>AUTHORS</strong></p>
        <p>ABSTRACT TEXT</p>
        ...
      </section>
    """
    result = {"abstract": "", "pdf_url": ""}

    # Isolate section.new-wrapper content
    m_sec = re.search(
        r'<section[^>]*class="[^"]*new-wrapper[^"]*"[^>]*>(.*?)(?:</section>|<footer)',
        html_content, re.DOTALL,
    )
    if not m_sec:
        return result

    content = m_sec.group(1)

    # Find a substantial <p> that isn't authors (wrapped in <strong>)
    for m_p in re.finditer(r"<p[^>]*>(.*?)</p>", content, re.DOTALL):
        inner = m_p.group(1).strip()
        # Skip paragraphs whose content is mostly <strong> (= author names)
        if inner.startswith("<strong>"):
            continue
        text = re.sub(r"<[^>]+>", "", inner)
        text = html_lib.unescape(text)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > 100:
            result["abstract"] = text
            break

    # PDF URL
    m_pdf = re.search(r'href="([^"]*\.pdf)"', content)
    if m_pdf:
        pdf = m_pdf.group(1)
        if not pdf.startswith("http"):
            pdf = BASE_URL + pdf
        result["pdf_url"] = pdf

    return result


def extract_paper_details(html_content: str) -> dict:
    """Auto-detect template and extract abstract + PDF URL."""
    if '<div class="paper-data">' in html_content:
        return extract_details_modern(html_content)
    if "Abstract:" in html_content or "Author(s):" in html_content:
        return extract_details_legacy(html_content)
    # Fallback for older pages without labels
    if "new-wrapper" in html_content:
        return extract_details_simple(html_content)
    return {"abstract": "", "pdf_url": ""}


# ============================================================
# BibTeX Utilities
# ============================================================

def make_cite_key(title: str, authors: str, year: int) -> str:
    """Generate BibTeX citation key: LastnameYearWord."""
    # First author's last name
    first_author = authors.split(",")[0].strip() if authors else ""
    if " and " in first_author:
        first_author = first_author.split(" and ")[0].strip()
    last = first_author.split()[-1] if first_author else "Unknown"
    last = re.sub(r"[^a-zA-Z]", "", last)

    # First significant word of title
    words = re.sub(r"[^a-zA-Z\s]", "", title).split()
    skip = {
        "a", "an", "the", "on", "in", "of", "for", "and", "or", "to",
        "with", "by", "is", "are", "how", "do", "does", "can", "when",
        "where", "what", "why", "not", "no", "its", "from", "at", "as",
    }
    first_word = next((w for w in words if w.lower() not in skip), "")
    if not first_word and words:
        first_word = words[0]
    first_word = first_word.capitalize()

    return f"{last}{year}{first_word}"


def escape_bibtex(text: str) -> str:
    """Escape special BibTeX characters."""
    for ch, esc in [("%", "\\%"), ("&", "\\&"), ("_", "\\_"), ("#", "\\#")]:
        text = text.replace(ch, esc)
    return text


def format_authors_bibtex(authors: str) -> str:
    """Convert 'A, B, C and D' to 'A and B and C and D' for BibTeX."""
    if not authors:
        return ""
    # Handle Oxford comma: ", and " → " and "
    text = re.sub(r",\s+and\s+", " and ", authors)
    # Replace remaining ", " with " and "
    text = re.sub(r",\s+", " and ", text)
    return text


def paper_to_bibtex(paper: dict) -> str:
    """Convert paper dict to BibTeX string."""
    key = paper.get("_cite_key_override") or make_cite_key(
        paper.get("title", ""), paper.get("authors", ""), paper.get("year", 0)
    )
    lines = [f"@inproceedings{{{key},"]

    fields: list[tuple[str, str]] = []
    if paper.get("title"):
        fields.append(("title", escape_bibtex(paper["title"])))
    if paper.get("authors"):
        fields.append(
            ("author", escape_bibtex(format_authors_bibtex(paper["authors"])))
        )
    if paper.get("abstract"):
        fields.append(("abstract", escape_bibtex(paper["abstract"])))
    if paper.get("year"):
        fields.append(("year", str(paper["year"])))
    fields.append(("venue", "NDSS"))
    if paper.get("url"):
        fields.append(("url", paper["url"]))
    if paper.get("pdf_url"):
        fields.append(("pdf", paper["pdf_url"]))

    for name, value in fields:
        lines.append(f"  {name} = {{{value}}},")
    lines.append("}")
    return "\n".join(lines)


# ============================================================
# Statistics
# ============================================================

def _frac(part: int, total: int) -> str:
    """Format 'part/total (XX%)' string."""
    if total == 0:
        return "0/0"
    pct = part * 100 // total
    return f"{part}/{total} ({pct}%)"


def print_statistics(results: dict[int, list[dict]]) -> None:
    """Print comprehensive CLI statistics."""
    W = 72
    pr = lambda *a, **kw: print(*a, file=sys.stderr, **kw)

    pr()
    pr("=" * W)
    pr("  NDSS Proceedings — Scraping Summary")
    pr("=" * W)

    # --- Per-year table ---
    pr(f"  {'Year':<6} {'Papers':>6}   {'Authors':>10}   {'Abstract':>12}   {'PDF':>12}")
    pr("  " + "-" * (W - 4))

    tot_p = tot_a = tot_ab = tot_pdf = 0

    for year in sorted(results):
        papers = results[year]
        n = len(papers)
        na = sum(1 for p in papers if p.get("authors"))
        nab = sum(1 for p in papers if p.get("abstract"))
        npdf = sum(1 for p in papers if p.get("pdf_url"))
        pr(
            f"  {year:<6} {n:>6}   {_frac(na, n):>10}   {_frac(nab, n):>12}   {_frac(npdf, n):>12}"
        )
        tot_p += n
        tot_a += na
        tot_ab += nab
        tot_pdf += npdf

    pr("  " + "-" * (W - 4))

    # --- Total summary ---
    n_years = len(results)
    pr(f"  Total: {tot_p} papers from {n_years} years")
    pr(f"    Authors  : {_frac(tot_a, tot_p)}")
    pr(f"    Abstract : {_frac(tot_ab, tot_p)}")
    pr(f"    PDF      : {_frac(tot_pdf, tot_p)}")
    pr("=" * W)


# ============================================================
# Core Scraping Logic
# ============================================================

def _fetch_paper_detail(paper: dict, index: int, total: int,
                        print_lock: Lock) -> dict:
    """Fetch detail page for a single paper. Thread-safe.

    Returns dict with keys: index, abstract, pdf_url, error.
    """
    paper_url = paper.get("url", "")
    title_short = paper.get("title", "?")[:55]
    result = {"index": index, "abstract": "", "pdf_url": "", "error": ""}

    try:
        page_html, _ = fetch_html(paper_url)
        details = extract_paper_details(page_html)
        result["abstract"] = details.get("abstract", "")
        result["pdf_url"] = details.get("pdf_url", "")

        with print_lock:
            if result["abstract"]:
                print(
                    f"  [{index+1}/{total}] {title_short}...  "
                    f"abs: {len(result['abstract'])} chars",
                    file=sys.stderr,
                )
            else:
                print(
                    f"  [{index+1}/{total}] {title_short}...  abs: ✗",
                    file=sys.stderr,
                )
    except urllib.error.HTTPError as e:
        msg = "404 (page not found)" if e.code == 404 else f"HTTP {e.code}"
        result["error"] = msg
        with print_lock:
            print(f"  [{index+1}/{total}] {title_short}...  {msg}", file=sys.stderr)
    except Exception as e:
        result["error"] = str(e)
        with print_lock:
            print(f"  [{index+1}/{total}] {title_short}...  ERROR: {e}", file=sys.stderr)

    return result


def scrape_year(
    year: int,
    limit: int = 0,
    sleep_sec: float = 1.0,
    list_only: bool = False,
    workers: int = 1,
) -> list[dict]:
    """Scrape papers for one NDSS year.

    Args:
        year: Conference year (1993-2026).
        limit: Max papers to process (0 = all).
        sleep_sec: Delay between HTTP requests (per-thread).
        list_only: If True, skip individual page fetching.
        workers: Number of parallel threads for detail page fetching.

    Returns:
        List of paper dicts with title, authors, abstract, url, pdf_url, year.
    """
    print(f"\n{'=' * 50}", file=sys.stderr)
    print(f"  NDSS {year}", file=sys.stderr)
    print(f"{'=' * 50}", file=sys.stderr)

    # 1. Fetch accepted papers list page
    url = get_accepted_papers_url(year)
    print(f"  List: {url}", file=sys.stderr)

    try:
        html_content, final_url = fetch_html(url)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            print(f"  No accepted-papers page (404)", file=sys.stderr)
            return []
        print(f"  ERROR fetching list: HTTP {e.code}", file=sys.stderr)
        return []
    except Exception as e:
        print(f"  ERROR fetching list: {e}", file=sys.stderr)
        return []

    # Detect redirect to a different year's page
    if final_url != url:
        m_redir = re.search(r"ndss(\d{4})", final_url)
        if m_redir and int(m_redir.group(1)) != year:
            redir_year = m_redir.group(1)
            print(
                f"  SKIP: Redirected to NDSS {redir_year} page",
                file=sys.stderr,
            )
            return []

    if not html_content or len(html_content) < 500:
        print(f"  WARNING: Page too short ({len(html_content)} bytes)", file=sys.stderr)
        return []

    # 2. Parse list
    papers = parse_list_page(html_content, year)
    total_on_page = len(papers)
    print(f"  Found: {total_on_page} papers", file=sys.stderr)

    if not papers:
        print(f"  WARNING: No papers found", file=sys.stderr)
        return []

    # 3. Apply limit
    if limit > 0 and len(papers) > limit:
        papers = papers[:limit]
        print(f"  Limited to: {limit} (of {total_on_page})", file=sys.stderr)

    # 4. Set year
    for p in papers:
        p["year"] = year
        p.setdefault("abstract", "")
        p.setdefault("pdf_url", "")

    # 5. Fetch individual paper pages for abstracts
    if not list_only:
        has_pages = year not in NO_PAPER_PAGE_YEARS
        if not has_pages:
            print(
                f"  Note: {year} has no individual paper pages (PDF-only era)",
                file=sys.stderr,
            )
        else:
            # Collect papers that need detail fetching
            fetchable = [
                (i, p) for i, p in enumerate(papers) if p.get("url")
            ]

            if fetchable:
                print_lock = Lock()
                fetched = 0
                abs_ok = 0
                n_workers = min(workers, len(fetchable))

                def _worker(item):
                    idx, paper = item
                    time.sleep(sleep_sec * 0.1)  # stagger thread starts
                    result = _fetch_paper_detail(
                        paper, idx, len(papers), print_lock,
                    )
                    time.sleep(sleep_sec)
                    return idx, result

                with ThreadPoolExecutor(max_workers=n_workers) as pool:
                    futures = {
                        pool.submit(_worker, item): item
                        for item in fetchable
                    }
                    for future in as_completed(futures):
                        idx, result = future.result()
                        if result["error"]:
                            continue
                        fetched += 1
                        if result["abstract"]:
                            papers[idx]["abstract"] = result["abstract"]
                            abs_ok += 1
                        if result["pdf_url"] and not papers[idx].get("pdf_url"):
                            papers[idx]["pdf_url"] = result["pdf_url"]

                print(
                    f"  Detail pages: {fetched} fetched, {abs_ok} abstracts",
                    file=sys.stderr,
                )

    return papers


# ============================================================
# Main
# ============================================================

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scrape NDSS proceedings from ndss-symposium.org",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s --year 2024                          # Single year → output/bibtex/NDSS2024.bib
  %(prog)s --year-range 2019 2026               # Range → output/bibtex/NDSS_2019-2026.bib
  %(prog)s --all                                # All years → output/bibtex/NDSS_1997-2026.bib
  %(prog)s --all --per-year                     # Also output per-year files
  %(prog)s --all --limit 5                      # All years, 5 papers each (testing)
  %(prog)s --all -w 8                           # Fast parallel (8 threads)
  %(prog)s --year-range 2000 2026 --list-only   # Titles+authors only
  %(prog)s --all -o data/ndss/                  # Custom output directory
        """,
    )
    grp = parser.add_mutually_exclusive_group(required=True)
    grp.add_argument("--year", "-y", type=int, help="Single year to scrape")
    grp.add_argument(
        "--year-range", nargs=2, type=int, metavar=("START", "END"),
        help="Range of years to scrape (inclusive)",
    )
    grp.add_argument(
        "--all", action="store_true",
        help=f"Scrape all available years ({MIN_YEAR}-{MAX_YEAR})",
    )
    parser.add_argument(
        "--limit", "-n", type=int, default=0,
        help="Max papers per year (0 = all). Useful for testing.",
    )
    parser.add_argument(
        "--output-dir", "-o", type=str, default="output",
        help="Output directory (default: output/). BibTeX saved to {output}/bibtex/",
    )
    parser.add_argument(
        "--sleep", type=float, default=1.0,
        help="Delay between HTTP requests in seconds (default: 1.0)",
    )
    parser.add_argument(
        "--workers", "-w", type=int, default=4,
        help="Number of parallel threads for detail page fetching (default: 4)",
    )
    parser.add_argument(
        "--per-year", action="store_true",
        help="Also output individual BibTeX files per year",
    )
    parser.add_argument(
        "--list-only", action="store_true",
        help="Only fetch list page (skip detail pages, no abstracts)",
    )
    args = parser.parse_args()

    # Determine years
    if args.year:
        years = [args.year]
    elif args.year_range:
        years = list(range(args.year_range[0], args.year_range[1] + 1))
    else:  # --all
        years = list(range(MIN_YEAR, MAX_YEAR + 1))

    for y in years:
        if y < MIN_YEAR or y > MAX_YEAR:
            print(
                f"WARNING: Year {y} outside known range ({MIN_YEAR}-{MAX_YEAR})",
                file=sys.stderr,
            )

    # Scrape
    all_results: dict[int, list[dict]] = {}
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    for year in years:
        papers = scrape_year(
            year, limit=args.limit, sleep_sec=args.sleep,
            list_only=args.list_only, workers=args.workers,
        )
        if papers:
            all_results[year] = papers

    if not all_results:
        print("\nNo papers found.", file=sys.stderr)
        return 0

    # --- Build filename suffix ---
    suffix_parts = []
    if args.list_only:
        suffix_parts.append("list")
    if args.limit:
        suffix_parts.append(f"limit{args.limit}")
    suffix = "_" + "_".join(suffix_parts) if suffix_parts else ""

    # --- Write output ---
    sorted_years = sorted(all_results)

    # Single output file (always)
    if len(sorted_years) == 1:
        y = sorted_years[0]
        out_name = f"NDSS{y}{suffix}.bib"
    else:
        y_min, y_max = sorted_years[0], sorted_years[-1]
        out_name = f"NDSS_{y_min}-{y_max}{suffix}.bib"

    # Deduplicate cite keys by appending a/b/c suffix
    all_papers = []
    for year in sorted_years:
        all_papers.extend(all_results[year])

    key_counts: dict[str, int] = {}
    for p in all_papers:
        key = make_cite_key(
            p.get("title", ""), p.get("authors", ""), p.get("year", 0)
        )
        key_counts[key] = key_counts.get(key, 0) + 1

    key_seen: dict[str, int] = {}
    all_bib = []
    for p in all_papers:
        key = make_cite_key(
            p.get("title", ""), p.get("authors", ""), p.get("year", 0)
        )
        if key_counts[key] > 1:
            idx = key_seen.get(key, 0)
            key_seen[key] = idx + 1
            # a, b, c, ...
            p["_cite_key_override"] = key + chr(ord("a") + idx)
        all_bib.append(paper_to_bibtex(p))

    bib_dir = output_dir / "bibtex"
    bib_dir.mkdir(parents=True, exist_ok=True)

    outfile = bib_dir / out_name
    outfile.write_text("\n\n".join(all_bib) + "\n", encoding="utf-8")

    total = sum(len(ps) for ps in all_results.values())
    print(
        f"\n  → {outfile}  ({total} papers)",
        file=sys.stderr,
    )

    # Per-year files (optional)
    if args.per_year and len(sorted_years) > 1:
        for year in sorted_years:
            yfile = bib_dir / f"NDSS{year}{suffix}.bib"
            bib = "\n\n".join(paper_to_bibtex(p) for p in all_results[year]) + "\n"
            yfile.write_text(bib, encoding="utf-8")
        print(
            f"  → {len(sorted_years)} per-year files (NDSS{sorted_years[0]}{suffix}.bib ... NDSS{sorted_years[-1]}{suffix}.bib)",
            file=sys.stderr,
        )

    # Statistics
    print_statistics(all_results)

    return 0


if __name__ == "__main__":
    sys.exit(main())
