# ndss-paper-scraper

Scrape accepted papers from the [NDSS Symposium](https://www.ndss-symposium.org/) (Network and Distributed System Security) and download PDFs. Outputs BibTeX with title, authors, abstract, and PDF URL for all years (1997-2026).

No external dependencies. Python 3.10+ standard library only.

## Quick Start

```bash
# Scrape all years → output/bibtex/NDSS_1997-2026.bib
python ndss_scrape.py --all

# Download PDFs from BibTeX
python ndss_download_pdf.py output/bibtex/NDSS_1997-2026.bib

# Or run both in one go
python ndss_scrape.py --all && python ndss_download_pdf.py output/bibtex/NDSS_1997-2026.bib
```

## Scripts

| Script | Description |
|--------|-------------|
| `ndss_scrape.py` | Scrape paper metadata from ndss-symposium.org → BibTeX |
| `ndss_download_pdf.py` | Download PDFs from BibTeX `pdf = {...}` fields |

## Features

### Scraper (`ndss_scrape.py`)

- Covers all NDSS years with data on the official site (1997-2026)
- Extracts: title, authors, abstract, PDF URL
- Three site-era parsers: Modern (2019+), Legacy (2000-2018), Archival (1997-1999)
- Single combined BibTeX output (default), optional per-year splitting (`--per-year`)
- Parallel detail-page fetching (`--workers N`, default 4)
- `--limit N` for test runs
- `--list-only` for fast title/author-only scraping (no detail pages)
- Per-year and overall statistics

### PDF Downloader (`ndss_download_pdf.py`)

- Reads BibTeX files and downloads PDFs referenced in `pdf = {...}` fields
- Organizes by year: `output/pdf/{year}/{CiteKey}.pdf`
- Skips existing files (safe to re-run)
- Parallel downloads (`--workers N`, default 4)
- `--dry-run` mode to preview downloads

## Usage

### Scraping

```bash
# Single year
python ndss_scrape.py --year 2024

# Range of years
python ndss_scrape.py --year-range 2019 2026

# All available years
python ndss_scrape.py --all

# Also output per-year BibTeX files
python ndss_scrape.py --all --per-year

# Test mode: limit to N papers per year
python ndss_scrape.py --year 2024 --limit 5

# Fast parallel fetching (8 threads)
python ndss_scrape.py --all -w 8

# List only (skip detail pages, no abstracts)
python ndss_scrape.py --all --list-only

# Custom output directory
python ndss_scrape.py --all -o data/ndss/

# Adjust request delay (default: 1.0s per thread)
python ndss_scrape.py --year 2024 --sleep 2.0
```

### PDF Download

```bash
# Download all PDFs
python ndss_download_pdf.py output/bibtex/NDSS_1997-2026.bib

# Parallel downloads (8 threads)
python ndss_download_pdf.py output/bibtex/NDSS2024.bib -w 8

# Dry run
python ndss_download_pdf.py output/bibtex/NDSS2024.bib --dry-run

# Custom output directory
python ndss_download_pdf.py output/bibtex/NDSS2024.bib -o downloads/
```

## Output Structure

```
output/
  bibtex/
    NDSS_1997-2026.bib      # Combined file
    NDSS2024.bib             # Per-year (with --per-year)
    ...
  pdf/
    2024/
      Wang2024Bernoulli.pdf
      ...
    2025/
      ...
```

### BibTeX File Naming

| Scenario | Output |
|----------|--------|
| Single year | `output/bibtex/NDSS2024.bib` |
| Multi-year | `output/bibtex/NDSS_2019-2026.bib` |
| `--limit 5` | `output/bibtex/NDSS2024_limit5.bib` |
| `--list-only` | `output/bibtex/NDSS2024_list.bib` |
| `--per-year` | Above + individual year files |

### Statistics

The scraper prints per-year and overall statistics to stderr:

```
Year   Papers      Authors       Abstract            PDF
------------------------------------------------------------
2024      143   143/143 (100%)   140/143 (97%)   140/143 (97%)
2025      211   211/211 (100%)   211/211 (100%)   211/211 (100%)
------------------------------------------------------------
Total: 1867 papers from 30 years
  Authors  : 1867/1867 (100%)
  Abstract : 1374/1867 (73%)
  PDF      : 1781/1867 (95%)
```

## Data Coverage

| Era | Years | Abstract | Notes |
|-----|-------|----------|-------|
| Modern | 2019-2026 | 96-100% | Individual paper pages with full metadata |
| No-page | 2016, 2018 | 0% | PDF direct links only, no abstracts |
| Legacy | 2000-2015, 2017 | 0-96% | Varies by year; 2012+ generally have abstracts |
| Archival | 1997-1999 | 0-78% | Sparse metadata |
| Redirect | 1993-1996 | N/A | No data on site; use DBLP |

## Known Limitations

- **1993-1996**: Redirect to other pages. Use [DBLP](https://dblp.org/db/conf/ndss/index.html) for these years.
- **2016, 2018**: No individual paper pages. Title, authors, and PDF URL only (no abstracts).
- **Pre-2012**: Abstract availability varies. Many pages lack abstract text.
- **Author affiliations**: Removed during parsing. Only author names are kept.

## Open Issues / TODO

Contributions and ideas are welcome.

- **1993-1996 coverage**: These years redirect on ndss-symposium.org and return no data. A DBLP fallback (e.g., via DBLP API) would fill this gap.
- **Abstract coverage (73%)**: ~500 papers (mostly 2000-2011, 2016, 2018) have no abstract on the official site. Possible improvements:
  - Fetch abstracts from Semantic Scholar or OpenAlex APIs as a fallback
  - Extract abstracts from downloaded PDFs (first paragraph after "Abstract" heading)
- **PDF coverage (95%)**: ~86 papers have no PDF URL on the site. Some may be available via alternate sources (DBLP, publisher pages).
- **Truncated author lists**: Some years show `(Author1, Author2...` with trailing `...` on the list page. Full author lists are only available on individual paper pages.
- **No DOI extraction**: DOIs are not currently extracted. Adding DOI lookup (via Crossref or Semantic Scholar) would improve BibTeX quality.
- **Title truncation**: Some list pages show truncated titles (ending with `...`). Full titles are available on detail pages but the list page version is used as the entry point.

## License

MIT
