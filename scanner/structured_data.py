"""
Extracts and validates JSON-LD structured data on the homepage.
Checks Schema.org type coverage, required properties, and @id/@sameAs integrity.
"""
import json
import re
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

REQUIRED_PROPS = {
    "Organization": ["name", "url"],
    "Person": ["name"],
    "Article": ["headline", "author", "datePublished"],
    "BlogPosting": ["headline", "author", "datePublished"],
    "WebSite": ["name", "url"],
    "WebPage": ["name", "url"],
    "Product": ["name", "description"],
    "LocalBusiness": ["name", "address", "telephone"],
    "FAQPage": ["mainEntity"],
    "BreadcrumbList": ["itemListElement"],
    "NewsArticle": ["headline", "author", "datePublished"],
    "HowTo": ["name", "step"],
}

HIGH_VALUE_TYPES = {
    "Organization", "Person", "Article", "BlogPosting", "NewsArticle",
    "WebSite", "Product", "LocalBusiness", "FAQPage", "HowTo",
}


def _extract_json_ld(soup: BeautifulSoup) -> list[dict]:
    blocks = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
            if isinstance(data, list):
                blocks.extend(data)
            else:
                blocks.append(data)
        except (json.JSONDecodeError, TypeError):
            pass
    return blocks


def _flatten_graph(blocks: list[dict]) -> list[dict]:
    """Expand @graph arrays into a flat list of schema objects."""
    out = []
    for block in blocks:
        if "@graph" in block:
            out.extend(block["@graph"])
        else:
            out.append(block)
    return out


def _get_type(obj: dict) -> str | None:
    t = obj.get("@type")
    if isinstance(t, list):
        return t[0] if t else None
    return t


def check(base_url: str, session: requests.Session, timeout: tuple, soup: BeautifulSoup | None = None) -> dict:
    findings = []
    score = 0

    if soup is None:
        try:
            r = session.get(base_url, timeout=timeout)
            soup = BeautifulSoup(r.text, "lxml")
        except requests.RequestException:
            findings.append({
                "id": "schema_fetch_error",
                "severity": "high",
                "passed": False,
                "message": "Could not fetch homepage to check structured data.",
            })
            return {"score": 0, "title": "Structured Data (JSON-LD)", "findings": findings}

    raw_blocks = _extract_json_ld(soup)
    blocks = _flatten_graph(raw_blocks)

    if not blocks:
        findings.append({
            "id": "schema_absent",
            "severity": "warning",
            "passed": False,
            "message": (
                "No JSON-LD structured data found. AI models rely heavily on schema markup "
                "to understand entities and content type."
            ),
        })
        return {"score": 0, "title": "Structured Data (JSON-LD)", "findings": findings}

    score += 30
    findings.append({
        "id": "schema_present",
        "severity": "info",
        "passed": True,
        "message": f"{len(blocks)} JSON-LD block(s) found.",
    })

    types_found = [t for b in blocks if (t := _get_type(b))]
    high_value = [t for t in types_found if t in HIGH_VALUE_TYPES]

    if high_value:
        score += 20
        findings.append({
            "id": "schema_high_value_types",
            "severity": "info",
            "passed": True,
            "message": f"High-value schema types: {', '.join(sorted(set(high_value)))}.",
        })
    else:
        findings.append({
            "id": "schema_low_value_types",
            "severity": "warning",
            "passed": False,
            "message": (
                f"Schema types found ({', '.join(set(types_found))}) but none are high-value "
                f"AI-indexing types (Organization, Article, FAQPage, etc.)."
            ),
        })

    # Required properties coverage
    missing_props = []
    for block in blocks:
        schema_type = _get_type(block)
        required = REQUIRED_PROPS.get(schema_type, [])
        for prop in required:
            if prop not in block:
                missing_props.append(f"{schema_type}.{prop}")

    if not missing_props:
        score += 20
        findings.append({
            "id": "schema_required_props",
            "severity": "info",
            "passed": True,
            "message": "All required properties present for detected schema types.",
        })
    else:
        deduction = min(20, len(missing_props) * 5)
        score = max(0, score - deduction)
        findings.append({
            "id": "schema_missing_props",
            "severity": "warning",
            "passed": False,
            "message": f"Missing required schema properties: {', '.join(missing_props[:8])}.",
        })

    # @id uniqueness check
    ids = [b.get("@id") for b in blocks if b.get("@id")]
    if len(ids) != len(set(ids)):
        findings.append({
            "id": "schema_duplicate_ids",
            "severity": "warning",
            "passed": False,
            "message": "Duplicate @id values found in JSON-LD. Each entity should have a unique @id.",
        })
    elif ids:
        score += 10
        findings.append({
            "id": "schema_ids_unique",
            "severity": "info",
            "passed": True,
            "message": f"{len(ids)} unique @id value(s) found.",
        })

    # WebSite or Organization @id anchored to the domain
    org_or_site = [b for b in blocks if _get_type(b) in ("Organization", "WebSite", "Person")]
    if org_or_site:
        score += 20
        findings.append({
            "id": "schema_entity_anchor",
            "severity": "info",
            "passed": True,
            "message": "Organization/WebSite/Person entity present for domain-level identity.",
        })
    else:
        findings.append({
            "id": "schema_no_entity",
            "severity": "warning",
            "passed": False,
            "message": (
                "No Organization, WebSite, or Person entity found. "
                "Add one to give AI models a canonical identity anchor for your domain."
            ),
        })

    # description: used verbatim by AI Overviews and citation surfaces
    entity_types = ("Organization", "Person")
    entity_blocks = [b for b in blocks if _get_type(b) in entity_types]
    if entity_blocks:
        missing_desc = list(dict.fromkeys(_get_type(b) for b in entity_blocks if not b.get("description")))
        if not missing_desc:
            score += 8
            findings.append({
                "id": "schema_description",
                "severity": "info",
                "passed": True,
                "message": "description present on all Organization/Person entities. AI Overviews pull this text directly.",
            })
        else:
            findings.append({
                "id": "schema_no_description",
                "severity": "high",
                "passed": False,
                "message": (
                    f"description missing from: {', '.join(missing_desc)}. "
                    "AI Overviews and citation engines use this field verbatim to describe your entity."
                ),
            })

        # logo: AI citation cards and knowledge panels use the logo URL
        org_blocks = [b for b in entity_blocks if _get_type(b) == "Organization"]
        if org_blocks:
            missing_logo = [b for b in org_blocks if not b.get("logo")]
            if not missing_logo:
                score += 5
                findings.append({
                    "id": "schema_logo",
                    "severity": "info",
                    "passed": True,
                    "message": "logo present on Organization schema. Used in AI citation cards and knowledge panels.",
                })
            else:
                findings.append({
                    "id": "schema_no_logo",
                    "severity": "warning",
                    "passed": False,
                    "message": (
                        "logo missing from Organization schema. "
                        "Add an absolute URL to your logo so AI citation cards and knowledge panels can display it."
                    ),
                })

        # alternateName: helps AI disambiguate acronym-heavy or multi-name brands
        missing_alt = [_get_type(b) for b in entity_blocks if not b.get("alternateName")]
        if not missing_alt:
            score += 3
            findings.append({
                "id": "schema_alternate_name",
                "severity": "info",
                "passed": True,
                "message": "alternateName present. Helps AI models resolve abbreviations and alternate brand names.",
            })
        else:
            findings.append({
                "id": "schema_no_alternate_name",
                "severity": "info",
                "passed": False,
                "message": (
                    "No alternateName on Organization/Person schema. "
                    "If your brand has a common abbreviation or alias, add it to improve AI disambiguation."
                ),
            })

    # sameAs: social profiles and authority links in Organization/Person/WebSite schema
    AUTHORITY_DOMAINS = {
        "wikipedia.org", "wikidata.org", "linkedin.com", "twitter.com", "x.com",
        "youtube.com", "facebook.com", "instagram.com", "github.com",
        "crunchbase.com", "pinterest.com", "tiktok.com",
    }
    same_as_links = []
    for b in org_or_site:
        sa = b.get("sameAs", [])
        if isinstance(sa, str):
            sa = [sa]
        same_as_links.extend(sa if isinstance(sa, list) else [])

    recognized = [u for u in same_as_links if any(d in u for d in AUTHORITY_DOMAINS)]

    if len(recognized) >= 2:
        score += 10
        findings.append({
            "id": "schema_same_as",
            "severity": "info",
            "passed": True,
            "message": (
                f"{len(recognized)} sameAs authority link(s) found "
                f"({', '.join(recognized[:3])}). "
                "Helps AI models verify and disambiguate the entity."
            ),
        })
    elif same_as_links:
        score += 4
        findings.append({
            "id": "schema_same_as_weak",
            "severity": "warning",
            "passed": False,
            "message": (
                f"{len(same_as_links)} sameAs link(s) found but fewer than 2 point to "
                "recognized authority profiles (Wikipedia, LinkedIn, YouTube, etc.). "
                "Broaden your sameAs set to strengthen entity disambiguation."
            ),
        })
    else:
        findings.append({
            "id": "schema_no_same_as",
            "severity": "warning",
            "passed": False,
            "message": (
                "No sameAs links in Organization/Person schema. "
                "Add links to social profiles, Wikipedia, and authoritative databases "
                "so AI models can verify and trust your entity."
            ),
        })

    # SpeakableSpecification: AI-specific signal that marks which content is citation-ready
    has_speakable = any(
        "speakable" in b or (isinstance(b.get("speakable"), (dict, list)))
        for b in blocks
    )
    if has_speakable:
        score += 10
        findings.append({
            "id": "schema_speakable",
            "severity": "info",
            "passed": True,
            "message": (
                "SpeakableSpecification found. This tells AI systems exactly which sections "
                "to prioritize for citation and voice responses."
            ),
        })
    else:
        findings.append({
            "id": "schema_no_speakable",
            "severity": "info",
            "passed": False,
            "message": (
                "No SpeakableSpecification in JSON-LD. Adding speakable with cssSelector "
                "marks your best citation-ready passages for AI systems."
            ),
        })

    # wordCount in Article/BlogPosting schema
    article_types = {"Article", "BlogPosting", "NewsArticle"}
    article_blocks = [b for b in blocks if _get_type(b) in article_types]
    if article_blocks:
        missing_wc = [b for b in article_blocks if "wordCount" not in b]
        if not missing_wc:
            score += 5
            findings.append({
                "id": "schema_wordcount",
                "severity": "info",
                "passed": True,
                "message": "wordCount property present on Article schema. Helps AI assess content depth.",
            })
        else:
            findings.append({
                "id": "schema_no_wordcount",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"wordCount missing from {len(missing_wc)} Article/BlogPosting schema node(s). "
                    "Add it so AI engines can assess content depth without fetching the full page."
                ),
            })

    # Author name consistency: Article author.name vs Person entity name
    person_blocks = [b for b in blocks if _get_type(b) == "Person"]
    if person_blocks and article_blocks:
        canonical_name = person_blocks[0].get("name", "")
        mismatches = []
        for ab in article_blocks:
            author = ab.get("author", {})
            if isinstance(author, list):
                author = author[0] if author else {}
            author_name = author.get("name", "") if isinstance(author, dict) else ""
            if author_name and canonical_name and author_name != canonical_name:
                mismatches.append(author_name)
        if mismatches:
            findings.append({
                "id": "schema_author_mismatch",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"Author name in Article schema (\"{mismatches[0]}\") differs from Person entity "
                    f"(\"{canonical_name}\"). Entity disambiguation requires consistent naming."
                ),
            })
        elif canonical_name:
            score += 5
            findings.append({
                "id": "schema_author_consistent",
                "severity": "info",
                "passed": True,
                "message": f"Author name consistent with Person entity (\"{canonical_name}\").",
            })

    return {"score": min(100, score), "title": "Structured Data (JSON-LD)", "findings": findings}
