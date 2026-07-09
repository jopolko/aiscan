"""
Checks robots.txt for AI bot access rules and verifies live HTTP responses
per bot user-agent to detect silent blocks (e.g. Cloudflare UA filtering).
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

CONFIG_DIR = Path(__file__).parent.parent / "config"
BOTS = json.loads((CONFIG_DIR / "bots.json").read_text())


def _parse_robots_rules(text: str) -> dict[str, list[tuple[str, str]]]:
    """Return {agent_lower: [(allow|disallow, path), ...]} from robots.txt text."""
    rules: dict[str, list[tuple[str, str]]] = {}
    current_agents: list[str] = []
    for raw in text.splitlines():
        line = raw.split("#")[0].strip()
        if not line:
            current_agents = []
            continue
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip().lower()
        val = val.strip()
        if key == "user-agent":
            current_agents.append(val.lower())
            for a in current_agents:
                rules.setdefault(a, [])
        elif key in ("allow", "disallow"):
            for a in current_agents:
                rules.setdefault(a, []).append((key, val))
    return rules


def _is_allowed(rules: dict, agent_name: str, path: str = "/") -> str:
    """
    Return 'allowed', 'blocked', or 'no-rule' for a given agent on a path.
    Checks the specific agent first, then '*'.
    """
    for lookup in [agent_name.lower(), "*"]:
        agent_rules = rules.get(lookup, [])
        if not agent_rules:
            continue
        # Longest-match wins (standard robots.txt spec)
        matched_allow = None
        matched_disallow = None
        for kind, pattern in agent_rules:
            if not pattern:
                continue
            regex = re.escape(pattern).replace(r"\*", ".*").replace(r"\$", "$")
            if re.match(regex, path):
                if kind == "allow":
                    if matched_allow is None or len(pattern) > len(matched_allow[1]):
                        matched_allow = (kind, pattern)
                else:
                    if matched_disallow is None or len(pattern) > len(matched_disallow[1]):
                        matched_disallow = (kind, pattern)
        if matched_allow and matched_disallow:
            return "allowed" if len(matched_allow[1]) >= len(matched_disallow[1]) else "blocked"
        if matched_allow:
            return "allowed"
        if matched_disallow:
            return "blocked" if matched_disallow[1] != "" else "allowed"
        # Agent section found but no path rule matched -> allowed
        return "allowed"
    return "no-rule"


def check(base_url: str, session: requests.Session, timeout: tuple) -> dict:
    robots_url = urljoin(base_url, "/robots.txt")
    findings = []
    score = 100

    robots_text = ""
    robots_ok = False
    robots_unreachable = False
    try:
        r = session.get(robots_url, timeout=timeout)
        robots_text = r.text if r.status_code == 200 else ""
        robots_ok = r.status_code == 200
    except requests.exceptions.ConnectionError:
        robots_unreachable = True
    except requests.RequestException:
        pass

    if robots_unreachable:
        return {
            "score": 0,
            "title": "AI Bot Access",
            "findings": [],
            "bot_results": [],
            "unreachable": True,
        }
    elif not robots_ok:
        findings.append({
            "id": "robots_missing",
            "severity": "warning",
            "passed": False,
            "message": "No robots.txt found. Bots may be uncertain about crawl permissions.",
        })
        score -= 10
    else:
        findings.append({
            "id": "robots_present",
            "severity": "info",
            "passed": True,
            "message": "robots.txt found.",
        })

    rules = _parse_robots_rules(robots_text)

    bot_results = []
    blocked_count = 0
    for bot_key, bot_info in BOTS.items():
        status = _is_allowed(rules, bot_key)
        if status == "blocked":
            blocked_count += 1
        bot_results.append({
            "bot": bot_key,
            "owner": bot_info["owner"],
            "role": bot_info.get("role", "training"),
            "robots_status": status,
        })

    # Score penalty: each blocked AI bot costs points
    score -= blocked_count * 8
    score = max(0, score)

    for r in bot_results:
        blocked = r["robots_status"] == "blocked"
        passed = not blocked
        role = r.get("role", "training")
        if blocked:
            sev = "critical" if role == "search" else "high"
            if role == "search":
                msg = (
                    f"{r['bot']} ({r['owner']}): blocked. "
                    "These pages will not appear in this AI's live search results."
                )
            else:
                msg = (
                    f"{r['bot']} ({r['owner']}): blocked. "
                    "This bot cannot update its training data from this site. "
                    "Existing AI knowledge of this site is unaffected."
                )
        else:
            msg = f"{r['bot']} ({r['owner']}): {r['robots_status']}"
            sev = "info"
        findings.append({
            "id": f"robots_{r['bot'].lower().replace('-', '_')}",
            "severity": sev,
            "passed": passed,
            "message": msg,
            "bot": r["bot"],
            "robots_status": r["robots_status"],
        })

    # Bing/ChatGPT relationship: GPTBot blocked but Bingbot allowed
    gptbot_status = next((b["robots_status"] for b in bot_results if b["bot"] == "GPTBot"), None)
    bingbot_status = next((b["robots_status"] for b in bot_results if b["bot"] == "Bingbot"), None)
    if gptbot_status == "blocked" and bingbot_status in ("allowed", "no-rule"):
        findings.append({
            "id": "robots_bing_chatgpt_partial",
            "severity": "info",
            "passed": False,
            "message": (
                "GPTBot is blocked, but Bingbot is allowed. ChatGPT web search queries the Bing "
                "index in addition to its own GPTBot crawl, so ChatGPT has partial visibility "
                "through Bing even while GPTBot is blocked. Unblocking GPTBot gives ChatGPT "
                "direct crawl access and improves citation freshness."
            ),
        })

    # Live UA verification: fetch homepage with each bot's UA to detect WAF/Cloudflare blocks.
    # First establish a baseline with the scanner's own UA. If that also gets blocked,
    # the IP is the problem - not the bot UA - so skip individual bot checks entirely.
    blocked_bots = [b for b in bot_results if b["robots_status"] == "blocked"]
    live_check_bots = [b for b in bot_results if b["robots_status"] in ("allowed", "no-rule")]

    baseline_blocked = False
    try:
        # Use the same session (with scanner UA) so UA-based blocks don't produce false positives.
        baseline_resp = session.get(base_url, timeout=timeout, allow_redirects=True)
        if baseline_resp.status_code in (403, 401, 407):
            baseline_blocked = True
            findings.append({
                "id": "live_ip_blocked",
                "severity": "critical",
                "passed": False,
                "message": (
                    f"Scanner IP blocked: {base_url} returned HTTP {baseline_resp.status_code} "
                    "to a plain browser-UA request. The site is blocking cloud/data-center IPs. "
                    "Per-bot live checks are skipped because all IPs from this range are blocked, "
                    "not just AI crawler user-agents."
                ),
            })
            score = max(0, score - 20)
    except requests.RequestException:
        pass

    # Live-check all allowed bots concurrently with a tighter per-request timeout.
    live_timeout = (4, 8)
    live_results: list[dict] = []

    def _live_check(b: dict) -> dict:
        bot_info = BOTS[b["bot"]]
        try:
            resp = requests.get(
                base_url,
                headers={"User-Agent": bot_info["ua"]},
                timeout=live_timeout,
                allow_redirects=True,
            )
            return {"bot": b["bot"], "status": resp.status_code, "error": None}
        except requests.exceptions.ConnectionError:
            return {"bot": b["bot"], "status": None, "error": "connection_refused"}
        except requests.RequestException:
            return {"bot": b["bot"], "status": None, "error": "request_error"}

    if not baseline_blocked and live_check_bots:
        with ThreadPoolExecutor(max_workers=min(len(live_check_bots), 8)) as ex:
            futures = {ex.submit(_live_check, b): b for b in live_check_bots}
            for future in as_completed(futures):
                live_results.append(future.result())

    passed_bots = [r["bot"] for r in live_results if r["status"] and r["status"] < 400]
    waf_blocked = [r for r in live_results if r["status"] and r["status"] in (403, 429, 503)]
    conn_refused = [r for r in live_results if r["error"] == "connection_refused"]

    passed_note = f" ({', '.join(passed_bots)} passed)" if passed_bots else ""

    if waf_blocked:
        blocked_names = ", ".join(r["bot"] for r in waf_blocked)
        score = max(0, score - min(30, len(waf_blocked) * 10))
        findings.append({
            "id": "live_waf_block",
            "severity": "critical",
            "passed": False,
            "message": (
                f"{len(waf_blocked)} bot(s) blocked by WAF/Cloudflare despite robots.txt allowing them: "
                f"{blocked_names}.{passed_note}"
            ),
        })

    if conn_refused:
        refused_names = ", ".join(r["bot"] for r in conn_refused)
        score = max(0, score - min(30, len(conn_refused) * 10))
        findings.append({
            "id": "live_conn_refused",
            "severity": "critical",
            "passed": False,
            "message": (
                f"{len(conn_refused)} bot(s) connection refused (firewall/WAF block): "
                f"{refused_names}.{passed_note}"
            ),
        })

    if passed_bots and not waf_blocked and not conn_refused:
        findings.append({
            "id": "live_all_ok",
            "severity": "info",
            "passed": True,
            "message": f"Live checks passed for all {len(passed_bots)} allowed bots: {', '.join(passed_bots)}.",
        })

    # ai.txt: emerging AI agent permissions file (distinct from robots.txt)
    try:
        ai_r = session.get(urljoin(base_url, "/ai.txt"), timeout=(4, 6), allow_redirects=True)
        if ai_r.status_code == 200 and ai_r.text.strip():
            text = ai_r.text
            has_user_agent = bool(re.search(r"(?i)^user-agent\s*:", text, re.M))
            has_contact = bool(re.search(r"(?i)^(contact|owner|email)\s*:", text, re.M))
            has_policy = bool(re.search(r"(?i)^(training|search|summary|citation|scraping)\s*:", text, re.M))
            quality_count = sum([has_user_agent, has_contact, has_policy])
            if quality_count >= 2:
                score = min(100, score + 5)
                findings.append({
                    "id": "robots_ai_txt_present",
                    "severity": "info",
                    "passed": True,
                    "message": (
                        "ai.txt found and structured (user-agent rules"
                        + (", contact info" if has_contact else "")
                        + (", usage policy" if has_policy else "")
                        + "). Signals proactive AI governance."
                    ),
                })
            else:
                score = min(100, score + 2)
                missing = []
                if not has_user_agent: missing.append("User-agent directives")
                if not has_contact: missing.append("Contact/Owner")
                if not has_policy: missing.append("Training/Citation policy")
                findings.append({
                    "id": "robots_ai_txt_sparse",
                    "severity": "info",
                    "passed": False,
                    "message": (
                        "ai.txt found but sparse. Consider adding: "
                        + ", ".join(missing) + "."
                    ),
                })
        else:
            findings.append({
                "id": "robots_no_ai_txt",
                "severity": "info",
                "passed": False,
                "message": (
                    "No ai.txt found. This emerging file (separate from robots.txt) lets you "
                    "declare per-agent AI permissions, training opt-in/out, and contact info."
                ),
            })
    except requests.RequestException:
        pass

    return {
        "score": max(0, min(100, score)),
        "title": "AI Bot Access",
        "findings": findings,
        "bot_results": bot_results,
    }
