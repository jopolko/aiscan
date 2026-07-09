"""
Sitemap health: presence, XML validity, URL count, lastmod freshness,
canonical consistency, and a sample of URL status codes.
"""
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

_NOISE = re.compile(
    r"/(tag|tags|category|categories|author|authors|page|feed|"
    r"wp-json|wp-admin|wp-content|sitemap|search|cart|checkout|"
    r"account|login|logout|register|privacy|terms|legal|cookie|cdn-cgi)(/|$)|"
    r"\.(xml|json|rss|atom|css|js|png|jpg|jpeg|gif|svg|pdf|zip)$",
    re.I,
)


def _find_sitemap_urls(robots_text: str, base_url: str) -> list[str]:
    candidates = []
    for line in robots_text.splitlines():
        m = re.match(r"(?i)sitemap:\s*(.+)", line.strip())
        if m:
            candidates.append(m.group(1).strip())
    if not candidates:
        candidates.append(urljoin(base_url, "/sitemap.xml"))
        candidates.append(urljoin(base_url, "/sitemap_index.xml"))
    return candidates


def _parse_sitemap_xml(text: str) -> tuple[list[str], list[str]]:
    """Return (page_urls, child_sitemap_urls)."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return [], []

    tag = root.tag.lower()
    pages = []
    children = []

    if "sitemapindex" in tag:
        for sm in root.findall("sm:sitemap", NS) or root.findall("sitemap"):
            loc = sm.findtext("sm:loc", namespaces=NS) or sm.findtext("loc") or ""
            if loc:
                children.append(loc.strip())
    else:
        for url in root.findall("sm:url", NS) or root.findall("url"):
            loc = url.findtext("sm:loc", namespaces=NS) or url.findtext("loc") or ""
            if loc:
                pages.append(loc.strip())

    return pages, children


def _extract_lastmod(text: str) -> list[datetime]:
    dates = []
    for m in re.finditer(r"<lastmod>([^<]+)</lastmod>", text):
        val = m.group(1).strip()
        for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
            try:
                dates.append(datetime.strptime(val[:19], fmt).replace(tzinfo=timezone.utc))
                break
            except ValueError:
                pass
    return dates


def check(base_url: str, session: requests.Session, timeout: tuple, max_check: int = 10, soup=None) -> dict:
    findings = []
    score = 0

    # Get robots.txt to find sitemap declaration
    try:
        robots_r = session.get(urljoin(base_url, "/robots.txt"), timeout=timeout)
        robots_text = robots_r.text if robots_r.status_code == 200 else ""
    except requests.RequestException:
        robots_text = ""

    sitemap_candidates = _find_sitemap_urls(robots_text, base_url)
    sitemap_text = ""
    sitemap_found_url = None

    for url in sitemap_candidates:
        try:
            r = session.get(url, timeout=timeout)
            if r.status_code == 200 and ("<urlset" in r.text or "<sitemapindex" in r.text):
                sitemap_text = r.text
                sitemap_found_url = url
                break
        except requests.RequestException:
            continue

    if not sitemap_text:
        findings.append({
            "id": "sitemap_missing",
            "severity": "warning",
            "passed": False,
            "message": "No sitemap.xml found. AI crawlers use sitemaps to discover and prioritize content.",
        })
        return {"score": 0, "title": "Sitemap Health", "findings": findings}

    score += 30
    findings.append({
        "id": "sitemap_present",
        "severity": "info",
        "passed": True,
        "message": f"Sitemap found at {sitemap_found_url}.",
    })

    # Declared in robots.txt?
    if "sitemap:" in robots_text.lower():
        score += 10
        findings.append({
            "id": "sitemap_in_robots",
            "severity": "info",
            "passed": True,
            "message": "Sitemap URL declared in robots.txt.",
        })
    else:
        findings.append({
            "id": "sitemap_not_in_robots",
            "severity": "warning",
            "passed": False,
            "message": "Sitemap not declared in robots.txt. Add 'Sitemap: https://...' for bot discoverability.",
        })

    pages, children = _parse_sitemap_xml(sitemap_text)

    # If sitemap index, pull first child
    if children and not pages:
        findings.append({
            "id": "sitemap_index",
            "severity": "info",
            "passed": True,
            "message": f"Sitemap index found with {len(children)} child sitemap(s).",
        })
        try:
            r = session.get(children[0], timeout=timeout)
            if r.status_code == 200:
                pages, _ = _parse_sitemap_xml(r.text)
        except requests.RequestException:
            pass

    url_count = len(pages)
    if url_count == 0:
        findings.append({
            "id": "sitemap_empty",
            "severity": "warning",
            "passed": False,
            "message": "Sitemap parsed but contains no URLs.",
        })
        return {"score": score, "title": "Sitemap Health", "findings": findings}

    score += 10
    findings.append({
        "id": "sitemap_url_count",
        "severity": "info",
        "passed": True,
        "message": f"Sitemap contains {url_count} URL(s).",
    })

    # lastmod freshness
    dates = _extract_lastmod(sitemap_text)
    if children and not dates:
        try:
            r2 = session.get(children[0], timeout=timeout)
            dates = _extract_lastmod(r2.text)
        except requests.RequestException:
            pass

    if dates:
        newest = max(dates)
        days_old = (datetime.now(timezone.utc) - newest).days
        if days_old <= 30:
            score += 20
            findings.append({
                "id": "sitemap_fresh",
                "severity": "info",
                "passed": True,
                "message": f"Sitemap lastmod dates are recent (newest: {newest.strftime('%Y-%m-%d')}).",
            })
        elif days_old <= 180:
            score += 10
            findings.append({
                "id": "sitemap_ok_date",
                "severity": "info",
                "passed": True,
                "message": f"Sitemap lastmod dates are moderately fresh ({days_old} days old).",
            })
        else:
            findings.append({
                "id": "sitemap_stale",
                "severity": "warning",
                "passed": False,
                "message": f"Sitemap lastmod dates are stale ({days_old} days old). Update after publishing.",
            })
    else:
        findings.append({
            "id": "sitemap_no_lastmod",
            "severity": "warning",
            "passed": False,
            "message": "No <lastmod> dates in sitemap. Add them so AI crawlers prioritize fresh content.",
        })

    # Sample URL status checks
    sample = pages[:max_check]
    dead = []
    for url in sample:
        try:
            head = session.head(url, timeout=(4, 8), allow_redirects=True)
            if head.status_code >= 400:
                dead.append((url, head.status_code))
        except requests.RequestException:
            dead.append((url, "timeout"))

    if not dead:
        score += 30
        findings.append({
            "id": "sitemap_urls_healthy",
            "severity": "info",
            "passed": True,
            "message": f"All {len(sample)} sampled URLs returned 2xx/3xx.",
        })
    else:
        penalty = min(30, len(dead) * 10)
        score = max(0, score - penalty)
        for url, code in dead[:3]:
            findings.append({
                "id": "sitemap_dead_url",
                "severity": "warning",
                "passed": False,
                "message": f"Sitemap URL returned {code}: {url}",
            })

    # IndexNow: push-notifies Bing (ChatGPT's retrieval index) of new content immediately
    has_indexnow = False
    on_cloudflare = False
    try:
        r = session.head(urljoin(base_url, "/indexnow.txt"), timeout=(4, 6))
        has_indexnow = r.status_code == 200
        on_cloudflare = (
            "cloudflare" in r.headers.get("server", "").lower()
            or "cf-cache-status" in r.headers
            or "cf-ray" in r.headers
        )
    except requests.RequestException:
        pass

    if not on_cloudflare:
        try:
            trace = session.get(urljoin(base_url, "/cdn-cgi/trace"), timeout=(4, 6))
            on_cloudflare = trace.status_code == 200 and "fl=" in trace.text and "colo=" in trace.text
        except requests.RequestException:
            pass

    if not has_indexnow and soup is not None:
        has_indexnow = bool(soup.find("meta", attrs={"name": "indexnow-key"}))

    if has_indexnow:
        score += 10
        findings.append({
            "id": "sitemap_indexnow",
            "severity": "info",
            "passed": True,
            "message": "IndexNow key found. New content will be push-notified to Bing (ChatGPT's index) immediately.",
        })
    else:
        if on_cloudflare:
            findings.append({
                "id": "sitemap_no_indexnow",
                "severity": "warning",
                "passed": False,
                "message": (
                    "No IndexNow key file or meta tag detected. "
                    "This site is on Cloudflare — if Crawler Hints is enabled in the Cloudflare dashboard "
                    "(Speed > Crawler Hints), IndexNow submissions happen at the CDN layer and leave no "
                    "visible key in the HTML. Check Bing Webmaster Tools > IndexNow to confirm."
                ),
            })
        else:
            findings.append({
                "id": "sitemap_no_indexnow",
                "severity": "warning",
                "passed": False,
                "message": (
                    "IndexNow not implemented. Without it, Bing (ChatGPT's retrieval index) "
                    "learns about new content on its own crawl schedule, not at publish time. "
                    "Note: if this site uses Cloudflare with Crawler Hints enabled, IndexNow may "
                    "already be active at the CDN layer and will not be detected by this scanner."
                ),
            })

    # Bing site verification: prerequisite for Bing Webmaster Tools and Copilot signals
    bing_verified = False
    if soup is not None:
        bing_verified = bool(soup.find("meta", attrs={"name": "msvalidate.01"}))
    if bing_verified:
        score += 5
        findings.append({
            "id": "sitemap_bing_verified",
            "severity": "info",
            "passed": True,
            "message": "Bing site verification tag found (msvalidate.01). Bing Webmaster Tools access confirmed.",
        })
    else:
        findings.append({
            "id": "sitemap_no_bing_verified",
            "severity": "info",
            "passed": False,
            "message": (
                "No Bing site verification tag. Verifying in Bing Webmaster Tools gives crawl "
                "control and IndexNow access for ChatGPT's retrieval index."
            ),
        })

    # llms.txt: AI model context file checked by every major GEO scanner
    try:
        llms_r = session.get(urljoin(base_url, "/llms.txt"), timeout=(5, 10), allow_redirects=True)
        if llms_r.status_code == 200 and llms_r.text.strip():
            text = llms_r.text
            has_headings = bool(re.search(r"^#+\s", text, re.M))
            has_urls = bool(re.search(r"https?://\S+", text))
            line_count = len([ln for ln in text.splitlines() if ln.strip()])
            if has_headings and has_urls and line_count >= 5:
                score += 10
                findings.append({
                    "id": "sitemap_llms_txt",
                    "severity": "info",
                    "passed": True,
                    "message": f"llms.txt found and structured ({line_count} lines with headings and URLs).",
                })
            else:
                score += 3
                findings.append({
                    "id": "sitemap_llms_txt_sparse",
                    "severity": "warning",
                    "passed": False,
                    "message": (
                        "llms.txt found but sparse. Add ## headings and direct URLs to key pages "
                        "so AI models can navigate without a full crawl."
                    ),
                })
        else:
            findings.append({
                "id": "sitemap_no_llms_txt",
                "severity": "info",
                "passed": False,
                "message": (
                    "No llms.txt found. This file tells AI models which pages matter most "
                    "and summarizes your site for direct AI context ingestion."
                ),
            })
    except requests.RequestException:
        pass

    return {"score": min(100, score), "title": "Sitemap & Discoverability", "findings": findings}


def _links_from_homepage(base_url: str, soup: "BeautifulSoup", max_pages: int) -> list[str]:
    """Extract internal content links from a homepage soup as a sitemap fallback."""
    base_netloc = urlparse(base_url).netloc
    seen_paths: set[str] = set()
    urls: list[str] = []
    for a in soup.find_all("a", href=True):
        full = urljoin(base_url, a["href"].strip())
        parsed = urlparse(full)
        if parsed.netloc != base_netloc:
            continue
        if parsed.scheme not in ("http", "https"):
            continue
        path = parsed.path.rstrip("/") or "/"
        if path in ("", "/"):
            continue
        if _NOISE.search(path):
            continue
        if path in seen_paths:
            continue
        seen_paths.add(path)
        urls.append(f"{parsed.scheme}://{parsed.netloc}{parsed.path}")
        if len(urls) >= max_pages:
            break
    return urls


def sample_pages(
    base_url: str,
    session: requests.Session,
    timeout: tuple,
    max_pages: int = 4,
    soup: "BeautifulSoup | None" = None,
) -> list[str]:
    """
    Return up to max_pages content page URLs for multi-page scanning.
    Primary source: sitemap (sorted by lastmod descending).
    Fallback when no sitemap: internal links extracted from the homepage soup.
    """
    try:
        robots_r = session.get(urljoin(base_url, "/robots.txt"), timeout=timeout)
        robots_text = robots_r.text if robots_r.status_code == 200 else ""
    except requests.RequestException:
        robots_text = ""

    sitemap_text = ""
    for candidate in _find_sitemap_urls(robots_text, base_url):
        try:
            r = session.get(candidate, timeout=timeout)
            if r.status_code == 200 and ("<urlset" in r.text or "<sitemapindex" in r.text):
                sitemap_text = r.text
                break
        except requests.RequestException:
            continue

    if not sitemap_text:
        if soup is not None:
            return _links_from_homepage(base_url, soup, max_pages)
        return []

    pages, children = _parse_sitemap_xml(sitemap_text)

    # Expand first child of a sitemap index
    if children and not pages:
        try:
            r = session.get(children[0], timeout=timeout)
            if r.status_code == 200:
                pages, _ = _parse_sitemap_xml(r.text)
                sitemap_text = r.text
        except requests.RequestException:
            pass

    # Parse lastmod alongside URLs
    entries: list[tuple[str, datetime | None]] = []
    try:
        root = ET.fromstring(sitemap_text)
        for url_el in root.findall("sm:url", NS) or root.findall("url"):
            loc = url_el.findtext("sm:loc", namespaces=NS) or url_el.findtext("loc") or ""
            lm_str = url_el.findtext("sm:lastmod", namespaces=NS) or url_el.findtext("lastmod") or ""
            lm = None
            for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
                try:
                    lm = datetime.strptime(lm_str[:19], fmt).replace(tzinfo=timezone.utc)
                    break
                except (ValueError, TypeError):
                    pass
            if loc:
                entries.append((loc.strip(), lm))
    except ET.ParseError:
        entries = [(u, None) for u in pages]

    # Filter: remove homepage, noise paths, and duplicate trailing-slash variants
    base_path = urlparse(base_url).netloc
    seen_paths: set[str] = set()
    filtered = []
    for loc, lm in entries:
        parsed = urlparse(loc)
        if parsed.netloc != base_path:
            continue
        path = parsed.path.rstrip("/") or "/"
        if path in ("", "/"):
            continue
        if _NOISE.search(path):
            continue
        if path in seen_paths:
            continue
        seen_paths.add(path)
        filtered.append((loc, lm))

    # Sort: entries with lastmod first (newest first), then no-date entries
    with_date = sorted([(u, lm) for u, lm in filtered if lm], key=lambda x: x[1], reverse=True)
    without_date = [u for u, lm in filtered if lm is None]

    ordered = [u for u, _ in with_date] + without_date

    # For small sites (<= 20 pages) newest-first is representative enough.
    # For larger sites, spread across oldest/middle/newest so the sample
    # reflects the full history of the site, not just recent work.
    if len(ordered) > 20 and max_pages >= 3:
        newest = ordered[0]
        oldest = ordered[-1]
        mid = ordered[len(ordered) // 2]
        spread = [newest, mid, oldest]
        # fill any remaining slots from newest-first (skip already picked)
        seen = set(spread)
        for u in ordered:
            if len(spread) >= max_pages:
                break
            if u not in seen:
                spread.append(u)
                seen.add(u)
        return spread

    return ordered[:max_pages]
