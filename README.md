# aiscan

Free, deterministic AI readiness scanner. Enter a domain and get a scored GEO (Generative Engine Optimization) report in under 30 seconds. No account, no API keys, no LLM inference at scan time.

Live at [joshuaopolko.com/aiscan](https://joshuaopolko.com/aiscan/)

---

## What it checks

| Module | Weight | What it covers |
|---|---|---|
| **Robots** | 25% | Per-bot allow/deny in robots.txt for 14 AI crawlers (GPTBot, ClaudeBot, PerplexityBot, Google-Extended, and more) |
| **Structured data** | 20% | JSON-LD presence, schema type, sameAs entity links, breadcrumbs |
| **Citability** | 20% | Passage-level answer-readiness: definition sentences, numbered lists, H2/H3 structure, nosnippet blocks |
| **Sitemap** | 15% | XML sitemap exists and is well-formed, lastmod freshness, page count |
| **Technical** | 20% | HTTPS, canonical, noindex, mobile viewport, client-side rendering detection |

Scores are deterministic: the same site always gets the same result. Only the site can change them.

---

## Architecture

```
browser --> Apache --> /aiscan/        (web/index.html + static files)
                   --> /aiscan/api/    (ProxyPass to Flask on :5050)

Flask API  api/app.py  port 5050
  |
  +-- scanner/robots.py
  +-- scanner/structured_data.py
  +-- scanner/citability.py
  +-- scanner/sitemap.py
  +-- scanner/technical.py
  +-- scanner/score.py
  +-- scanner/core.py        orchestrates modules, streams SSE events

config/bots.json             AI bot registry: UA strings, owners, roles
config/scoring.json          module weights, grade thresholds, timeouts

data/reports/                generated JSON reports, gitignored
```

Scan results stream back as Server-Sent Events so the UI updates module by module as each check completes.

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

The frontend (`web/`) is static HTML/JS. Open `web/index.html` directly in a browser or serve it from any web server. It calls `/aiscan/api/` by default; the prefix is derived from `location.pathname` in `web/static/scan.js`.

---

## Deploy

```bash
bash tools/deploy.sh
```

Rsyncs source to the VPS, syncs `web/` to the Apache docroot, pip-installs dependencies, and restarts the systemd service. Requires the `nowservingto` SSH alias to be configured.

**Apache proxy** (`/etc/apache2/conf-available/aiscan.conf` on the server):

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

- **llms.txt** - not yet widely adopted by AI crawlers
- **JS rendering** - headless Chromium requires a queue; deferred to a future tier
- **LLM calls during scanning** - all checks are deterministic code, zero inference cost
