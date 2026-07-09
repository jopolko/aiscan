# aiscan

Free, deterministic AI readiness scanner. Checks whether ChatGPT, Claude, Perplexity, and Google AI Overviews can actually read and cite your pages. No account, no API key, no LLM inference at scan time.

Live at [joshuaopolko.com/aiscan](https://joshuaopolko.com/aiscan/)

---

## What gets checked

### AI Bot Access
Checks robots.txt rules for 14 AI crawlers individually: GPTBot and OAI-SearchBot (OpenAI), ClaudeBot and Claude-Web (Anthropic), PerplexityBot, Google-Extended (Gemini / AI Overviews), Bingbot (Microsoft Copilot), Amazonbot, meta-externalagent (Meta AI), DuckDuckBot, Bytespider (ByteDance / TikTok), Applebot-Extended (Apple Intelligence), CCBot, and cohere-ai. Goes beyond robots.txt with live HTTP verification to catch WAF and firewall blocks that robots.txt wouldn't reveal.

### Structured Data
Inspects JSON-LD coverage and quality: schema type, property completeness, entity anchoring via `sameAs` links, and `@id` integrity. Not just present/absent — it checks whether the markup actually tells AI systems who you are.

### Citability
Scores passage-level answer-readiness: definition sentences, answer-first layout, question-form headings, heading hierarchy (H2/H3 depth), content density, `nosnippet` directives that silently block AI from quoting you, and date freshness signals. This is the module most sites fail.

### Sitemap & Discoverability
Validates the XML sitemap (well-formed, reachable, `lastmod` timestamps), checks for dead URLs, IndexNow wiring, and Bing Webmaster verification.

### Technical Access
Client-side rendering detection (pages that require JS to load are invisible to most AI crawlers), `noindex` directives, `nosnippet` meta tags, canonical URL hygiene, mobile viewport, and HTTPS.

### Entity & Social Presence
Validates `sameAs` links, Wikipedia / Wikidata presence, and organizational or person schema — the signals AI systems use to confirm brand authenticity and decide whether to trust a source.

---

## Scoring

| Grade | Score | What it means |
|---|---|---|
| A | 90+ | AI crawlers can reach, read, and quote you |
| B | 75-89 | Minor gaps; one or two modules need attention |
| C | 60-74 | Meaningful access problems; citability likely low |
| D | 40-59 | Significant blocks or missing signals |
| F | below 40 | AI crawlers largely cannot access or cite this site |

Scores are deterministic: the same site always gets the same result. Only the site can change them.

---

## Architecture

```
browser --> Apache --> /aiscan/        (web/index.html + static files)
                   --> /aiscan/api/    (ProxyPass to Flask on :5050)

Flask API  api/app.py  port 5050
  |
  +-- scanner/robots.py           bot registry lookups + live HTTP check
  +-- scanner/structured_data.py  JSON-LD parse + entity validation
  +-- scanner/citability.py       heading structure, answer-first, nosnippet
  +-- scanner/sitemap.py          XML sitemap fetch + lastmod + dead URLs
  +-- scanner/technical.py        CSR detection, canonical, noindex, HTTPS
  +-- scanner/score.py            weight aggregation + grade assignment
  +-- scanner/core.py             orchestrates modules, streams SSE events

config/bots.json                  AI bot registry: UA strings, owners, roles
config/scoring.json               module weights, grade thresholds, timeouts

data/reports/                     generated JSON reports, gitignored
```

Scan results stream back as Server-Sent Events so the UI updates module by module as each check completes — no waiting for the full scan to finish.

---

## Running locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# CLI scan (prints JSON to stdout)
python tools/run_scan.py https://example.com

# API server on :5050
python api/app.py
```

The frontend (`web/`) is static HTML/JS. Open `web/index.html` in a browser or serve it from any web server. It calls `/aiscan/api/` by default; the prefix is derived from `location.pathname` in `web/static/scan.js`.

---

## Deploy

```bash
bash tools/deploy.sh
```

Rsyncs source to the VPS, syncs `web/` to the Apache docroot, pip-installs dependencies, and restarts the systemd service. Requires the `nowservingto` SSH alias.

**Apache proxy** (`/etc/apache2/conf-available/aiscan.conf`):

```apache
<Location /aiscan/api>
    ProxyPass http://127.0.0.1:5050/api
    ProxyPassReverse http://127.0.0.1:5050/api
</Location>
```

**Systemd service** (`/etc/systemd/system/aiscan.service`):

```ini
[Unit]
Description=AI Readiness Scanner API
After=network.target

[Service]
Type=simple
User=john
WorkingDirectory=/home/john/aiscan
Environment=PORT=5050
ExecStart=/home/john/aiscan/.venv/bin/python api/app.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

---

## Scanner module interface

Each module in `scanner/` exports a single function:

```python
def check(base_url: str, session: requests.Session, timeout: tuple, **kwargs) -> dict:
    return {
        "score": 0-100,
        "title": "Human-readable name",
        "findings": [
            {
                "id": "robots_gptbot_blocked",
                "severity": "critical",   # critical | high | warning | info
                "passed": False,
                "message": "GPTBot is blocked in robots.txt"
            }
        ]
    }
```

---

## Rate limiting

5 scans per IP per 10 minutes, enforced in the Flask API. No auth required.

---

## Out of scope (by design)

- **llms.txt** — not yet widely adopted by AI crawlers
- **JS rendering** — headless Chromium requires a queue; deferred to a future tier
- **LLM calls during scanning** — all checks are deterministic code, zero inference cost per scan
