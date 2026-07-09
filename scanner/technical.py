"""
Technical accessibility for AI crawlers: SPA/CSR detection, canonical tag,
noindex, mobile viewport, and HTTPS.
"""
import re
from urllib.parse import urlparse

_PAYWALL_CLS = re.compile(
    r'\b(paywall|login[\-_]?wall|subscribers?[\-_]?only|'
    r'paid[\-_]?content|premium[\-_]?content|locked[\-_]?content)\b', re.I
)
_PAYWALL_TXT = re.compile(
    r'(subscribe to (read|continue|access)|sign in to (read|continue)|'
    r'this (content|article) is for (subscribers?|members?)|'
    r'(unlock|access) this (article|post|content) by)', re.I
)

import requests
from bs4 import BeautifulSoup


def _is_csr(soup: BeautifulSoup, base_url: str) -> bool:
    """True if the page looks client-side rendered with no server-sent content."""
    for root_id in ("root", "app", "__next", "__nuxt"):
        div = soup.find("div", id=root_id)
        if div and len(div.get_text(strip=True)) < 200:
            return True
    return False


def check(base_url: str, session: requests.Session, timeout: tuple, soup: BeautifulSoup | None = None, response_headers: dict | None = None) -> dict:
    findings = []
    score = 0

    if soup is None:
        try:
            r = session.get(base_url, timeout=timeout)
            soup = BeautifulSoup(r.text, "lxml")
        except requests.RequestException:
            findings.append({
                "id": "tech_fetch_error",
                "severity": "high",
                "passed": False,
                "message": "Could not fetch page for technical analysis.",
            })
            return {"score": 0, "title": "Technical Access", "findings": findings}

    # HTTPS
    if base_url.startswith("https://"):
        score += 10
        findings.append({
            "id": "tech_https",
            "severity": "info",
            "passed": True,
            "message": "Page served over HTTPS.",
        })
    else:
        findings.append({
            "id": "tech_no_https",
            "severity": "critical",
            "passed": False,
            "message": "Page not served over HTTPS. AI crawlers and browsers treat HTTP as untrustworthy.",
        })

    # X-Robots-Tag HTTP header (overrides meta tags, invisible in HTML)
    if response_headers:
        x_robots = response_headers.get("X-Robots-Tag", "").lower()
        if x_robots:
            if "noindex" in x_robots:
                findings.append({
                    "id": "tech_x_robots_noindex",
                    "severity": "critical",
                    "passed": False,
                    "message": (
                        f"X-Robots-Tag header says noindex ({response_headers.get('X-Robots-Tag')}). "
                        "This HTTP-level block is invisible in HTML but prevents all AI indexing."
                    ),
                })
                score = max(0, score - 30)
            elif "nosnippet" in x_robots or "max-snippet=0" in x_robots:
                findings.append({
                    "id": "tech_x_robots_nosnippet",
                    "severity": "high",
                    "passed": False,
                    "message": (
                        f"X-Robots-Tag restricts AI snippets ({response_headers.get('X-Robots-Tag')}). "
                        "AI systems cannot generate excerpts, blocking citations."
                    ),
                })
            else:
                findings.append({
                    "id": "tech_x_robots_ok",
                    "severity": "info",
                    "passed": True,
                    "message": f"X-Robots-Tag header present and permissive ({response_headers.get('X-Robots-Tag')}).",
                })

    # Noindex and snippet restriction checks
    meta_robots = soup.find("meta", attrs={"name": re.compile(r"^robots$", re.I)})
    if meta_robots:
        content = meta_robots.get("content", "").lower()
        if "noindex" in content:
            findings.append({
                "id": "tech_noindex",
                "severity": "critical",
                "passed": False,
                "message": "Page has <meta name='robots' content='noindex'>. AI crawlers will not index this page.",
            })
        else:
            score += 40
            findings.append({
                "id": "tech_indexable",
                "severity": "info",
                "passed": True,
                "message": f"Robots meta tag present, page is indexable ({content}).",
            })
            # max-snippet controls how much AI systems can excerpt from this page
            if "nosnippet" in content or "max-snippet=0" in content:
                findings.append({
                    "id": "tech_nosnippet",
                    "severity": "high",
                    "passed": False,
                    "message": (
                        "Robots meta tag blocks AI snippet extraction (nosnippet or max-snippet=0). "
                        "AI systems cannot cite this page."
                    ),
                })
                score = max(0, score - 20)
            else:
                m = re.search(r"max-snippet=(-?\d+)", content)
                if m:
                    limit = int(m.group(1))
                    if limit == -1:
                        score += 5
                        findings.append({
                            "id": "tech_max_snippet_unlimited",
                            "severity": "info",
                            "passed": True,
                            "message": "max-snippet=-1 allows AI systems to extract full passage excerpts.",
                        })
                    elif limit < 160:
                        findings.append({
                            "id": "tech_max_snippet_low",
                            "severity": "warning",
                            "passed": False,
                            "message": (
                                f"max-snippet={limit} limits AI excerpt length to {limit} characters. "
                                "Set max-snippet=-1 to allow full passage citations."
                            ),
                        })
    else:
        score += 40
        findings.append({
            "id": "tech_indexable_default",
            "severity": "info",
            "passed": True,
            "message": "No robots meta tag restricting indexing.",
        })

    # SPA / client-side rendering detection
    if _is_csr(soup, base_url):
        findings.append({
            "id": "tech_csr_detected",
            "severity": "high",
            "passed": False,
            "message": (
                "Page appears client-side rendered: React/Vue/Next root div is nearly empty. "
                "AI crawlers that don't execute JavaScript see little or no content."
            ),
        })
    else:
        score += 25
        # Only surface SSR note if a JS framework is present (informational)
        html = str(soup)
        if re.search(r"__NEXT_DATA__|__NUXT__|__INITIAL_STATE__", html):
            findings.append({
                "id": "tech_ssr_framework",
                "severity": "info",
                "passed": True,
                "message": "JavaScript framework detected with server-side rendering. Content is accessible to AI crawlers.",
            })
        else:
            findings.append({
                "id": "tech_no_csr",
                "severity": "info",
                "passed": True,
                "message": "No client-side rendering issues detected.",
            })

    # Canonical tag
    canonical = soup.find("link", rel="canonical")
    if canonical and canonical.get("href", "").strip():
        href = canonical["href"].strip()
        score += 15
        # Check if it's self-referential (good) or pointing elsewhere (worth noting)
        page_path = urlparse(base_url).path.rstrip("/") or "/"
        canon_path = urlparse(href).path.rstrip("/") or "/"
        if page_path == canon_path:
            findings.append({
                "id": "tech_canonical",
                "severity": "info",
                "passed": True,
                "message": f"Canonical tag present and self-referential ({href}).",
            })
        else:
            findings.append({
                "id": "tech_canonical_external",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"Canonical tag points to a different URL ({href}). "
                    "AI citation signals consolidate to the canonical URL, not this page."
                ),
            })
            score -= 10
    else:
        findings.append({
            "id": "tech_no_canonical",
            "severity": "warning",
            "passed": False,
            "message": "No canonical tag. Add <link rel='canonical'> to prevent duplicate-content signal dilution.",
        })

    # Mobile viewport
    viewport = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})
    if viewport and viewport.get("content", "").strip():
        score += 10
        findings.append({
            "id": "tech_viewport",
            "severity": "info",
            "passed": True,
            "message": "Mobile viewport meta tag present.",
        })
    else:
        findings.append({
            "id": "tech_no_viewport",
            "severity": "info",
            "passed": False,
            "message": "No viewport meta tag. Google's mobile-first indexing requires this.",
        })

    # Paywall / login-wall detection
    paywall_reason = None
    if soup.find("input", {"type": re.compile(r"^password$", re.I)}):
        paywall_reason = "login form with password field detected"
    if not paywall_reason:
        el = (soup.body or soup).find(class_=_PAYWALL_CLS)
        if el:
            cls_name = (el.get("class") or [""])[0]
            paywall_reason = f"paywall element detected (class: {cls_name})"
    if not paywall_reason:
        sample = (soup.body or soup).get_text(" ", strip=True)[:3000]
        if _PAYWALL_TXT.search(sample):
            paywall_reason = "subscription/login prompt text detected"
    if paywall_reason:
        findings.append({
            "id": "tech_paywall",
            "severity": "high",
            "passed": False,
            "message": f"Paywall or login wall detected ({paywall_reason}). AI crawlers cannot read or cite gated content.",
        })
        score = max(0, score - 20)

    return {"score": min(100, max(0, score)), "title": "Technical Access", "findings": findings}
