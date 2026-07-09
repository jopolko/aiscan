"""
Scan orchestrator. scan_url_stream() is a generator that yields progress events
then a final result event. scan_url() wraps it for CLI/sync use.
"""
import json
import time
from datetime import datetime, timezone
from typing import Generator
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from pathlib import Path

from . import robots as robots_mod
from . import structured_data as schema_mod
from . import citability as cit_mod
from . import sitemap as sitemap_mod
from . import technical as tech_mod
from .score import aggregate

_cfg = json.loads((Path(__file__).parent.parent / "config" / "scoring.json").read_text())
_TIMEOUT = (_cfg["timeouts"]["connect"], _cfg["timeouts"]["read"])
_SCANNER_UA = _cfg["user_agent"]


def _normalise_url(url: str) -> str:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    parsed = urlparse(url)
    path = parsed.path
    if path and path.rstrip("/"):
        return f"{parsed.scheme}://{parsed.netloc}{path}"
    return f"{parsed.scheme}://{parsed.netloc}"


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _is_single_page(url: str) -> bool:
    return bool(urlparse(url).path.rstrip("/"))


def _short_label(url: str) -> str:
    path = urlparse(url).path.rstrip("/")
    return path if path else "/"


def _fetch_page(url: str, session: requests.Session) -> tuple[BeautifulSoup | None, dict, str | None, str | None]:
    """Returns (soup, headers, error_type, final_url). error_type is None on success."""
    try:
        r = session.get(url, timeout=_TIMEOUT, allow_redirects=True)
        if r.status_code in (403, 401, 407):
            return None, dict(r.headers), f"blocked_{r.status_code}", r.url
        if r.status_code >= 400:
            return None, dict(r.headers), f"http_{r.status_code}", r.url
        return BeautifulSoup(r.text, "lxml"), dict(r.headers), None, r.url
    except requests.exceptions.ConnectionError:
        return None, {}, "connection_refused", None
    except requests.exceptions.Timeout:
        return None, {}, "timeout", None
    except requests.RequestException:
        return None, {}, "error", None


def _cross_page_checks(
    page_titles: dict[str, str],
    schema_pages: list[dict],
    cit_pages: list[dict],
    tech_pages: list[dict],
) -> list[dict]:
    findings: list[dict] = []

    # Duplicate page titles
    if len(page_titles) > 1:
        counts: dict[str, list[str]] = {}
        for url, title in page_titles.items():
            counts.setdefault(title.lower().strip(), []).append(url)
        dups = {t: urls for t, urls in counts.items() if len(urls) > 1 and t}
        if dups:
            example = next(iter(dups))
            findings.append({
                "id": "cp_duplicate_titles",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"{len(dups)} duplicate page title(s) found across scanned pages "
                    f"(e.g. \"{example[:60]}\"). Each page needs a unique title for AI entity disambiguation."
                ),
            })

    # Schema presence inconsistency
    if len(schema_pages) > 1:
        has_schema = [p for p in schema_pages if any(f["id"] == "schema_present" and f["passed"] for f in p["findings"])]
        no_schema = [p for p in schema_pages if any(f["id"] == "schema_absent" and not f["passed"] for f in p["findings"])]
        if has_schema and no_schema:
            findings.append({
                "id": "cp_schema_inconsistent",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"{len(no_schema)} of {len(schema_pages)} scanned pages have no JSON-LD while others do. "
                    "Inconsistent schema means AI entity recognition varies by page."
                ),
            })

    # Score variance: flag pages dragging the site average down significantly
    if len(schema_pages) > 1:
        url_scores: dict[str, list[int]] = {}
        for pages in (schema_pages, cit_pages, tech_pages):
            for p in pages:
                url_scores.setdefault(p["url"], []).append(p["score"])
        avg_per_url = {u: sum(s) / len(s) for u, s in url_scores.items()}
        site_avg = sum(avg_per_url.values()) / len(avg_per_url)
        laggards = [(u, a) for u, a in avg_per_url.items() if a < site_avg - 25 and a < 55]
        if laggards:
            worst_url, worst_avg = min(laggards, key=lambda x: x[1])
            short = urlparse(worst_url).path.rstrip("/") or "/"
            findings.append({
                "id": "cp_score_variance",
                "severity": "info",
                "passed": False,
                "message": (
                    f"High score variance: {short} averages {int(worst_avg)} "
                    f"vs site average of {int(site_avg)}. Review that page separately."
                ),
            })

    return findings


def scan_url_stream(url: str, max_pages: int = 4) -> Generator[dict, None, None]:
    target_url = _normalise_url(url)
    base_url = _origin(target_url)
    single_page = _is_single_page(target_url)
    started_at = datetime.now(timezone.utc)
    session = requests.Session()
    session.headers.update({"User-Agent": _SCANNER_UA})

    # Step 1: robots (always domain-level) -- also serves as our connectivity probe
    yield {"type": "progress", "step": 1, "total": None, "message": "Checking AI bot access..."}
    robots_result = robots_mod.check(base_url, session, _TIMEOUT)

    if robots_result.get("unreachable"):
        yield {
            "type": "error",
            "message": (
                f"{base_url} refused the connection. The server is likely blocking "
                "requests from cloud or data-center IP addresses, so we can't assess "
                "AI readiness for this site."
            ),
        }
        return

    # Fetch the primary page (homepage in domain mode, target page in single-page mode)
    primary_soup, primary_headers, primary_fetch_error, primary_final_url = _fetch_page(target_url, session)

    if primary_fetch_error and primary_fetch_error.startswith("blocked_"):
        code = primary_fetch_error.split("_")[1]
        yield {
            "type": "error",
            "message": (
                f"{target_url} returned HTTP {code} to our scanner. "
                "The site is likely blocking requests from cloud or data-center IP addresses. "
                "This affects all page-level checks (structured data, citability, technical). "
                "The robots.txt and sitemap checks may still be partially valid."
            ),
        }
        return

    # Step 2: sitemap (domain-level; pass soup only in domain mode for meta-tag checks)
    yield {"type": "progress", "step": 2, "total": None, "message": "Checking sitemap..."}
    sitemap_result = sitemap_mod.check(
        base_url, session, _TIMEOUT,
        soup=primary_soup if not single_page else None,
    )

    if single_page:
        pages_to_scan = [target_url]
    else:
        sample_urls = sitemap_mod.sample_pages(base_url, session, _TIMEOUT, max_pages=max_pages, soup=primary_soup)
        pages_to_scan = [target_url] + sample_urls

    total_steps = 2 + len(pages_to_scan)

    schema_pages: list[dict] = []
    cit_pages: list[dict] = []
    tech_pages: list[dict] = []
    page_titles: dict[str, str] = {}

    for i, page_url in enumerate(pages_to_scan):
        label = _short_label(page_url) if single_page else ("Homepage" if page_url == target_url else _short_label(page_url))
        yield {
            "type": "progress",
            "step": 3 + i,
            "total": total_steps,
            "message": f"Scanning {label}...",
        }
        if page_url == target_url:
            soup, page_headers = primary_soup, primary_headers
        else:
            soup, page_headers, _, _ = _fetch_page(page_url, session)
        if soup:
            title_el = soup.find("title")
            if title_el:
                page_titles[page_url] = title_el.get_text(strip=True)
        schema_result = schema_mod.check(page_url, session, _TIMEOUT, soup=soup)
        cit_result = cit_mod.check(page_url, session, _TIMEOUT, soup=soup)
        tech_result = tech_mod.check(page_url, session, _TIMEOUT, soup=soup, response_headers=page_headers)
        schema_pages.append({
            "url": page_url,
            "label": label,
            "score": schema_result["score"],
            "findings": schema_result["findings"],
        })
        cit_pages.append({
            "url": page_url,
            "label": label,
            "score": cit_result["score"],
            "findings": cit_result["findings"],
            "citation_passages": cit_result.get("citation_passages", []),
            "js_framework": cit_result.get("js_framework"),
            "js_gap": cit_result.get("js_gap", False),
            "js_confident": cit_result.get("js_confident", False),
        })
        tech_pages.append({
            "url": page_url,
            "label": label,
            "score": tech_result["score"],
            "findings": tech_result["findings"],
        })

    def avg_score(pages: list[dict]) -> int:
        return round(sum(p["score"] for p in pages) / len(pages)) if pages else 0

    cross_findings = []
    if not single_page and len(pages_to_scan) > 1:
        cross_findings = _cross_page_checks(page_titles, schema_pages, cit_pages, tech_pages)

    # Warn when the scanned URL redirected to a different domain/subdomain (e.g. wikipedia.org -> www.wikipedia.org)
    if primary_final_url and _origin(primary_final_url) != _origin(target_url):
        cross_findings.insert(0, {
            "id": "cp_redirect_domain",
            "severity": "info",
            "passed": False,
            "message": (
                f"Scanned URL redirected to {primary_final_url}. "
                "Results reflect the redirect destination. "
                "For content-specific GEO analysis, scan a content page directly."
            ),
        })

    modules = {
        "robots": robots_result,
        "structured_data": {
            "score": avg_score(schema_pages),
            "title": "Structured Data (JSON-LD)",
            "findings": [],
            "pages": schema_pages,
        },
        "citability": {
            "score": avg_score(cit_pages),
            "title": "Citability",
            "findings": [],
            "pages": cit_pages,
        },
        "sitemap": sitemap_result,
        "technical": {
            "score": avg_score(tech_pages),
            "title": "Technical Access",
            "findings": [],
            "pages": tech_pages,
        },
    }
    if cross_findings:
        modules["cross_page"] = {
            "score": 0,
            "title": "Cross-Page Consistency",
            "findings": cross_findings,
        }

    report = aggregate(modules)
    report["url"] = target_url
    report["scanned_at"] = started_at.isoformat()
    report["duration_s"] = round(time.time() - started_at.timestamp(), 1)
    report["pages_scanned"] = len(pages_to_scan)

    yield {"type": "result", "report": report}


def scan_url(url: str, max_pages: int = 4) -> dict:
    for event in scan_url_stream(url, max_pages=max_pages):
        if event["type"] == "result":
            return event["report"]
    raise RuntimeError("scan_url_stream ended without a result event")
