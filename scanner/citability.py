"""
Passage-level citability heuristics: heading hierarchy, answer-first structure,
question headings, content density, date freshness, meta signals,
infographic detection, and Wikipedia entity presence.

All checks are purely structural/statistical over the fetched HTML, except the
Wikipedia lookup which calls the free Wikipedia search API (no auth required).
"""
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, Tag


def _count_words(text: str) -> int:
    return len(text.split())


def _detect_js_framework(soup: BeautifulSoup) -> tuple[str | None, bool]:
    """
    Return (framework_name, high_confidence).
    framework_name is None if no signals found.
    high_confidence is False for the content-thinness fallback.
    """
    # --- High-confidence fingerprints ---
    if soup.find("script", id="__NEXT_DATA__"):
        return "Next.js", True
    if soup.find(attrs={"id": "___gatsby"}) or soup.find(attrs={"id": "gatsby-focus-wrapper"}):
        return "Gatsby", True
    # Nuxt 2/3
    for script in soup.find_all("script"):
        text = script.string or ""
        if "__NUXT__" in text or "window.__nuxt" in text.lower():
            return "Nuxt", True
    if soup.find(attrs={"ng-version": True}):
        return "Angular", True
    if soup.find(attrs={"data-reactroot": True}):
        return "React", True
    # SvelteKit: data-sveltekit-preload-data on links, or __sveltekit_ in inline scripts
    if soup.find(attrs={"data-sveltekit-preload-data": True}):
        return "SvelteKit", True
    for script in soup.find_all("script"):
        text = script.string or ""
        if "__sveltekit_" in text or "data-svelte-h" in text:
            return "SvelteKit", True
    # Svelte (non-Kit): data-svelte-h attributes on elements
    if soup.find(attrs={"data-svelte-h": True}):
        return "Svelte", True
    # Remix
    for script in soup.find_all("script"):
        text = script.string or ""
        if "__remixContext" in text or "__remixManifest" in text:
            return "Remix", True
    # Qwik
    if soup.find(attrs={"q:container": True}) or soup.find(attrs={"q:base": True}):
        return "Qwik", True
    # Ember
    if soup.find(attrs={"data-ember-action": True}) or soup.find(class_=re.compile(r"\bember-view\b")):
        return "Ember", True
    # Vue standalone (not Nuxt): scoped style attributes or empty div#app
    if soup.find(attrs=re.compile(r"^data-v-[0-9a-f]+")):
        return "Vue", True
    # <noscript> with meaningful content is an explicit JS-required signal
    noscript = soup.find("noscript")
    if noscript and len(noscript.get_text(strip=True)) > 20:
        return "JavaScript (required)", True
    # Generic React/Vue shell: div#root or div#app with very little text
    for id_ in ("root", "app"):
        el = soup.find(attrs={"id": id_})
        if el and len(el.get_text(strip=True)) < 200:
            return "React/Vue", True

    # --- Low-confidence content-thinness fallback ---
    # Fires only when body is very thin AND heavily scripted, suggesting undetected CSR.
    # Uses hedged language in the UI ("may use client-side rendering").
    ext_scripts = sum(
        1 for s in soup.find_all("script")
        if s.get("src") and (
            s.get("src", "").endswith((".js", ".mjs"))
            or s.get("type") == "module"
        )
    )
    body_text = (soup.body or soup).get_text(" ", strip=True)
    body_words = len(body_text.split())
    headings = (soup.body or soup).find_all(re.compile(r"^h[1-6]$"))
    if ext_scripts >= 5 and body_words < 150 and not headings:
        return "an undetected framework", False

    return None, False


def _heading_hierarchy_valid(headings: list[tuple[int, str]]) -> tuple[bool, str | None]:
    """Return (valid, first_skip_description). Skip description is None when valid."""
    prev = 0
    for level, _ in headings:
        if level > prev + 1 and prev != 0:
            return False, f"H{prev} -> H{level}"
        prev = level
    return True, None


def _first_paragraph_after(tag: Tag) -> str:
    """Return the text of the first <p> sibling after a heading tag."""
    for sibling in tag.next_siblings:
        if isinstance(sibling, Tag):
            if sibling.name == "p":
                return sibling.get_text(" ", strip=True)
            if sibling.name in ("h1", "h2", "h3", "h4", "h5", "h6"):
                break
    return ""


def _is_answer_first(heading_text: str, first_para: str) -> bool:
    """Heuristic: first paragraph is a direct answer if it's not empty and is short-ish."""
    if not first_para:
        return False
    words = first_para.split()
    return 5 <= len(words) <= 120


def _extract_date(soup: BeautifulSoup) -> datetime | None:
    """Try to find a publish/modified date in common locations."""
    # <time datetime="...">
    for tag in soup.find_all("time"):
        dt_str = tag.get("datetime", "")
        for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
            try:
                return datetime.strptime(dt_str[:19], fmt).replace(tzinfo=timezone.utc)
            except (ValueError, TypeError):
                pass

    # meta name="article:published_time" or property="article:published_time"
    for attr in ("name", "property", "itemprop"):
        for meta in soup.find_all("meta", {attr: re.compile(r"published|modified|date", re.I)}):
            val = meta.get("content", "")
            for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
                try:
                    return datetime.strptime(val[:19], fmt).replace(tzinfo=timezone.utc)
                except (ValueError, TypeError):
                    pass

    # JSON-LD datePublished (quick grep, not full parse)
    for script in soup.find_all("script", type="application/ld+json"):
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', script.string or "")
        if m:
            val = m.group(1)
            for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
                try:
                    return datetime.strptime(val[:19], fmt).replace(tzinfo=timezone.utc)
                except ValueError:
                    pass
    return None


def _wikipedia_entity_name(soup: BeautifulSoup, base_url: str) -> str | None:
    """Extract the primary entity name from the page for a Wikipedia lookup."""
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "{}")
            if isinstance(data, list):
                data = data[0] if data else {}
            if data.get("@type") in (
                "Organization", "Corporation", "NGO", "GovernmentOrganization",
                "EducationalOrganization", "SportsOrganization", "LocalBusiness",
            ):
                name = data.get("name", "").strip()
                if name:
                    return name
        except Exception:
            pass
    og_site = soup.find("meta", attrs={"property": "og:site_name"})
    if og_site and og_site.get("content", "").strip():
        return og_site["content"].strip()
    host = urlparse(base_url).netloc.lstrip("www.")
    parts = host.split(".")
    if parts:
        return parts[0].replace("-", " ").title()
    return None


def _check_wikipedia(entity_name: str, session: requests.Session) -> dict | None:
    """Search Wikipedia for entity_name. Returns a finding dict or None on network error."""
    try:
        resp = session.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": entity_name,
                "format": "json",
                "srlimit": 1,
                "srprop": "title|snippet",
            },
            timeout=(4, 8),
        )
        results = resp.json().get("query", {}).get("search", [])
        if not results:
            return {
                "id": "cit_no_wikipedia",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"No Wikipedia article found for \"{entity_name}\". "
                    "Wikipedia presence is the single strongest off-site AI citation signal: "
                    "ChatGPT cites Wikipedia in ~48% of responses, Perplexity in ~47%."
                ),
            }
        title = results[0]["title"]
        if entity_name.lower() in title.lower() or title.lower() in entity_name.lower():
            score_note = "strongly boosts AI citation likelihood across ChatGPT, Perplexity, and Bing Copilot"
            return {
                "id": "cit_wikipedia_present",
                "severity": "info",
                "passed": True,
                "message": (
                    f"Wikipedia article found: \"{title}\". "
                    f"Wikipedia presence {score_note}."
                ),
            }
        return {
            "id": "cit_wikipedia_uncertain",
            "severity": "info",
            "passed": False,
            "message": (
                f"No Wikipedia article closely matching \"{entity_name}\" found "
                f"(nearest result: \"{title}\"). "
                "Wikipedia presence is the single strongest off-site AI citation signal. "
                "If an article exists, add a sameAs link in Organization schema."
            ),
        }
    except Exception:
        return None


def check(base_url: str, session: requests.Session, timeout: tuple, soup: BeautifulSoup | None = None) -> dict:
    findings = []
    score = 0

    if soup is None:
        try:
            r = session.get(base_url, timeout=timeout)
            soup = BeautifulSoup(r.text, "lxml")
        except requests.RequestException:
            findings.append({
                "id": "cit_fetch_error",
                "severity": "high",
                "passed": False,
                "message": "Could not fetch homepage for citability analysis.",
            })
            return {"score": 0, "title": "Citability", "findings": findings}

    # Author attribution check (before decompose: bylines can be in article headers)
    author_found = False
    for cls_pattern in (r"\bauthor\b", r"\bbyline\b", r"\bpost-author\b", r"\barticle-author\b"):
        tag = soup.find(class_=re.compile(cls_pattern, re.I))
        if tag and len(tag.get_text(strip=True)) > 2:
            author_found = True
            break
    if not author_found:
        for attr_val in ("author", "articleAuthor"):
            if soup.find(attrs={"itemprop": attr_val}):
                author_found = True
                break
    if not author_found and soup.find("a", rel=lambda r: isinstance(r, list) and "author" in r):
        author_found = True

    if author_found:
        score += 8
        findings.append({
            "id": "cit_author_present",
            "severity": "info",
            "passed": True,
            "message": "Author attribution found. Named authorship is an E-E-A-T signal that boosts AI citation trust.",
        })
    else:
        findings.append({
            "id": "cit_no_author",
            "severity": "info",
            "passed": False,
            "message": (
                "No visible author attribution found. Named authorship (byline, itemprop=author, "
                "or rel=author) is an E-E-A-T signal that increases AI citation likelihood."
            ),
        })

    # Extract entity name for Wikipedia check before noise removal strips JSON-LD
    _entity_name = _wikipedia_entity_name(soup, base_url)

    # Remove nav, footer, aside, header noise
    for tag in soup(["nav", "footer", "aside", "header", "script", "style"]):
        tag.decompose()

    body = soup.body or soup
    main = soup.find("main") or soup.find("article") or body

    # Check H1 on the full body first, then within main separately.
    # Some sites place H1 in a hero section outside <main> (valid HTML, but poor structure).
    body_h1 = bool(body.find("h1"))
    main_is_body = main is body

    # Heading hierarchy uses main content only to avoid counting nav/sidebar headings
    headings = [(int(h.name[1]), h.get_text(" ", strip=True))
                for h in main.find_all(re.compile(r"^h[1-6]$"))]
    has_h1 = any(lvl == 1 for lvl, _ in headings)

    if has_h1 or (body_h1 and not main_is_body):
        # H1 anywhere in the body is sufficient for GEO - AI crawlers read the full page
        has_h1 = True
        score += 10
        findings.append({
            "id": "cit_h1_present",
            "severity": "info",
            "passed": True,
            "message": "H1 heading present.",
        })
    else:
        findings.append({
            "id": "cit_h1_missing",
            "severity": "warning",
            "passed": False,
            "message": "No H1 heading found. AI models use H1 as the primary topic signal.",
        })

    hierarchy_valid, first_skip = _heading_hierarchy_valid(headings)
    if headings:
        if hierarchy_valid:
            score += 10
            findings.append({
                "id": "cit_hierarchy_valid",
                "severity": "info",
                "passed": True,
                "message": "Heading hierarchy is well-structured (no skipped levels).",
            })
        else:
            skip_note = f" (first skip: {first_skip})" if first_skip else ""
            findings.append({
                "id": "cit_hierarchy_invalid",
                "severity": "warning",
                "passed": False,
                "message": f"Heading levels skip{skip_note}. Fix to help AI parse document structure.",
            })

    # Answer-first: do H2/H3s have a direct paragraph answer?
    h2_h3_tags = main.find_all(re.compile(r"^h[23]$"))
    answer_first_count = 0
    for h in h2_h3_tags:
        first_para = _first_paragraph_after(h)
        if _is_answer_first(h.get_text(), first_para):
            answer_first_count += 1

    if h2_h3_tags:
        ratio = answer_first_count / len(h2_h3_tags)
        if ratio >= 0.7:
            score += 20
            findings.append({
                "id": "cit_answer_first",
                "severity": "info",
                "passed": True,
                "message": (
                    f"{int(ratio*100)}% of section headings are followed by a direct answer paragraph."
                ),
            })
        elif ratio >= 0.4:
            score += 10
            findings.append({
                "id": "cit_answer_first_partial",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"Only {int(ratio*100)}% of sections have a direct answer after the heading. "
                    f"AI citation models favor sections where the first paragraph answers the heading."
                ),
            })
        else:
            findings.append({
                "id": "cit_answer_first_low",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"Fewer than 40% of sections lead with a direct answer. "
                    f"Restructure content so the first sentence after each H2/H3 states the answer."
                ),
            })

    # Question headings
    question_headings = [txt for _, txt in headings if txt.rstrip().endswith("?")]
    if question_headings:
        score += 10
        findings.append({
            "id": "cit_question_headings",
            "severity": "info",
            "passed": True,
            "message": (
                f"{len(question_headings)} question-form heading(s) found. "
                "These match naturally to AI assistant queries."
            ),
        })
    else:
        findings.append({
            "id": "cit_no_question_headings",
            "severity": "info",
            "passed": False,
            "message": (
                "No question-form headings (e.g. 'How do I...?'). "
                "Consider adding some to align with conversational AI queries."
            ),
        })

    # Lists and tables
    lists = main.find_all(["ul", "ol", "table"])
    if lists:
        score += 10
        findings.append({
            "id": "cit_structured_content",
            "severity": "info",
            "passed": True,
            "message": f"{len(lists)} list(s)/table(s) found. Structured content is highly citable.",
        })
    else:
        findings.append({
            "id": "cit_no_structured_content",
            "severity": "warning",
            "passed": False,
            "message": "No lists or tables. Add structured content to improve citation likelihood.",
        })

    # Word count
    body_text = main.get_text(" ", strip=True)
    word_count = _count_words(body_text)
    if word_count >= 600:
        score += 10
        findings.append({
            "id": "cit_word_count",
            "severity": "info",
            "passed": True,
            "message": f"Page has {word_count} words. Substantive content improves citability.",
        })
    elif word_count >= 200:
        score += 5
        findings.append({
            "id": "cit_word_count_ok",
            "severity": "info",
            "passed": True,
            "message": f"Page has {word_count} words.",
        })
    else:
        findings.append({
            "id": "cit_thin_content",
            "severity": "warning",
            "passed": False,
            "message": f"Page has only {word_count} words. Thin pages are rarely cited by AI models.",
        })

    # Meta description
    meta_desc = soup.find("meta", attrs={"name": "description"})
    if meta_desc and meta_desc.get("content", "").strip():
        score += 10
        desc_len = len(meta_desc["content"])
        findings.append({
            "id": "cit_meta_description",
            "severity": "info",
            "passed": True,
            "message": f"Meta description present ({desc_len} chars).",
        })
    else:
        findings.append({
            "id": "cit_no_meta_description",
            "severity": "warning",
            "passed": False,
            "message": "No meta description. AI systems often use this as the page summary.",
        })

    # Passage length distribution (134-167 words is the AI extraction window)
    paras = [p.get_text(" ", strip=True) for p in main.find_all("p")
             if len(p.get_text(strip=True)) > 30]
    if paras:
        para_word_counts = [_count_words(p) for p in paras]
        optimal = sum(1 for w in para_word_counts if 134 <= w <= 167)
        short = sum(1 for w in para_word_counts if w < 134)
        ratio_opt = optimal / len(para_word_counts)
        if ratio_opt >= 0.4:
            score += 10
            findings.append({
                "id": "cit_passage_length",
                "severity": "info",
                "passed": True,
                "message": (
                    f"{int(ratio_opt*100)}% of paragraphs are in the 134-167 word AI extraction window "
                    f"({optimal}/{len(para_word_counts)} paragraphs)."
                ),
            })
        elif ratio_opt >= 0.15:
            score += 5
            findings.append({
                "id": "cit_passage_length_partial",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"Only {int(ratio_opt*100)}% of paragraphs hit the 134-167 word extraction window. "
                    f"{int(short/len(para_word_counts)*100)}% are under 134 words. "
                    "AI systems extract full paragraphs; short ones rarely make it as citations."
                ),
            })
        else:
            findings.append({
                "id": "cit_passage_length_poor",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"{int(short/len(para_word_counts)*100)}% of paragraphs are under 134 words. "
                    "Expand key paragraphs to 134-167 words: one claim, supporting evidence, implication."
                ),
            })

    # OG tags (used by AI citation surfaces and social sharing)
    og_image = soup.find("meta", attrs={"property": "og:image"})
    og_title = soup.find("meta", attrs={"property": "og:title"})
    og_desc = soup.find("meta", attrs={"property": "og:description"})
    og_missing = []
    if og_image and og_image.get("content", "").strip():
        score += 8
        findings.append({
            "id": "cit_og_image",
            "severity": "info",
            "passed": True,
            "message": "og:image present. AI citation surfaces and social previews can show a rich card.",
        })
    else:
        og_missing.append("og:image")
    if og_title and og_title.get("content", "").strip():
        score += 4
    else:
        og_missing.append("og:title")
    if og_desc and og_desc.get("content", "").strip():
        score += 3
    else:
        og_missing.append("og:description")
    if og_missing:
        findings.append({
            "id": "cit_og_missing",
            "severity": "warning" if "og:image" in og_missing else "info",
            "passed": False,
            "message": f"Missing Open Graph tags: {', '.join(og_missing)}. These affect AI rich-card rendering.",
        })

    # Image alt text coverage
    all_imgs = main.find_all("img")
    if all_imgs:
        with_alt = [img for img in all_imgs if img.get("alt", "").strip()]
        ratio = len(with_alt) / len(all_imgs)
        if ratio >= 0.9:
            score += 8
            findings.append({
                "id": "cit_img_alt_good",
                "severity": "info",
                "passed": True,
                "message": (
                    f"{len(with_alt)}/{len(all_imgs)} images have alt text. "
                    "AI systems use alt text to understand visual content."
                ),
            })
        elif ratio >= 0.5:
            score += 4
            findings.append({
                "id": "cit_img_alt_partial",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"Only {len(with_alt)}/{len(all_imgs)} images have alt text. "
                    "Add descriptive alt text to all images so AI models understand visual content."
                ),
            })
        else:
            findings.append({
                "id": "cit_img_alt_poor",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"{len(all_imgs) - len(with_alt)}/{len(all_imgs)} images are missing alt text. "
                    "AI crawlers cannot interpret images without alt text."
                ),
            })

    # Infographic-heavy detection: many images with little text means AI crawlers see near-nothing
    if all_imgs and word_count < 500 and len(paras) < len(all_imgs):
        canvas_count = len(main.find_all("canvas"))
        svg_count = len(main.find_all("svg"))
        extras = []
        if canvas_count:
            extras.append(f"{canvas_count} canvas chart(s)")
        if svg_count:
            extras.append(f"{svg_count} inline SVG(s)")
        findings.append({
            "id": "cit_infographic_heavy",
            "severity": "high",
            "passed": False,
            "message": (
                f"Infographic-heavy page: {len(all_imgs)} images, {word_count} words, "
                f"{len(paras)} text paragraph(s)"
                + (f", {', '.join(extras)}" if extras else "")
                + ". AI crawlers cannot read image-based data or charts. "
                "Add a text summary table or paragraph beneath each infographic."
            ),
        })

    # Video / multi-modal content
    video_iframes = main.find_all(
        "iframe", src=re.compile(r"youtube|vimeo|youtu\.be|dailymotion", re.I)
    )
    video_tags = main.find_all("video")
    if video_iframes or video_tags:
        score += 5
        count = len(video_iframes) + len(video_tags)
        findings.append({
            "id": "cit_video_present",
            "severity": "info",
            "passed": True,
            "message": (
                f"{count} video embed(s) found. Multi-modal content correlates with higher AI citation rates."
            ),
        })

    # Wikipedia entity check (homepage only to avoid redundant API calls on inner pages)
    if _entity_name and not urlparse(base_url).path.rstrip("/"):
        wiki_finding = _check_wikipedia(_entity_name, session)
        if wiki_finding:
            if wiki_finding["passed"]:
                score += 8
            findings.append(wiki_finding)

    # Date freshness
    pub_date = _extract_date(soup)
    if pub_date:
        days_old = (datetime.now(timezone.utc) - pub_date).days
        if days_old <= 365:
            score += 10
            findings.append({
                "id": "cit_fresh_content",
                "severity": "info",
                "passed": True,
                "message": f"Content date found ({pub_date.strftime('%Y-%m-%d')}), {days_old} days old.",
            })
        else:
            findings.append({
                "id": "cit_stale_content",
                "severity": "warning",
                "passed": False,
                "message": (
                    f"Content date is {days_old} days old ({pub_date.strftime('%Y-%m-%d')}). "
                    "AI models favor recent content."
                ),
            })
    else:
        findings.append({
            "id": "cit_no_date",
            "severity": "warning",
            "passed": False,
            "message": (
                "No publish date found. Add <time datetime='...'/> or datePublished JSON-LD "
                "so AI models know how recent your content is."
            ),
        })

    # Citation passage preview: top passages most likely to be cited by AI
    def _pscore(text: str) -> float:
        wc = _count_words(text)
        s = 0.0
        if 80 <= wc <= 200:
            s += 3.0
        elif 40 <= wc <= 300:
            s += 1.0
        if 134 <= wc <= 167:
            s += 2.0
        if re.search(r'\b\d[\d,.]*\s*(%|percent|million|billion|thousand)', text, re.I):
            s += 1.5
        elif re.search(r'\b\d[\d,.]*\b', text):
            s += 0.5
        return s

    citation_passages = []
    if paras:
        scored = sorted(paras, key=_pscore, reverse=True)
        citation_passages = [
            {"text": p[:500] + ("…" if len(p) > 500 else ""), "word_count": _count_words(p)}
            for p in scored[:3]
            if _pscore(p) >= 1.0
        ]

    js_framework, js_confident = _detect_js_framework(soup)
    js_gap = bool(js_framework) and (not has_h1 or word_count < 300)

    return {
        "score": min(100, score),
        "title": "Citability",
        "findings": findings,
        "citation_passages": citation_passages,
        "js_framework": js_framework,
        "js_gap": js_gap,
        "js_confident": js_confident,
    }
