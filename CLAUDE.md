# aiscan - AI Readiness Scanner

SaaS tool: deterministic Python scanner that checks whether AI systems can read and cite a website.

## Key constraint

Zero AI API calls at scan time. All checks are code. No LLM inference during scans.

## Architecture

- `scanner/` - Pure Python modules (robots, structured_data, citability, sitemap, score)
- `api/app.py` - Flask API on port 5050, proxied by Apache at /api/
- `web/` - Static HTML/JS, Apache serves at /aiscan/ or domain root
- `data/reports/` - JSON report files, named by 12-char SHA256 of url+timestamp
- `config/bots.json` - AI bot registry (UA strings, owners)
- `config/scoring.json` - Weights (robots 0.30, schema 0.25, citability 0.25, sitemap 0.20)

## Running locally

```
source ~/.venv/bin/activate
python tools/run_scan.py https://example.com      # CLI scan
python api/app.py                                  # API server on :5050
```

## Deploy

`tools/deploy.sh` - rsync to VPS, restart systemd service `aiscan`.
Apache ProxyPass: `ProxyPass /api/ http://127.0.0.1:5050/api/`

## Scanner module interface

Each module exports `check(base_url, session, timeout, **kwargs) -> dict`:
- `score`: 0-100
- `title`: display string
- `findings`: list of {id, severity, passed, message}

Severities: `critical` > `high` > `warning` > `info`

## What is NOT in scope (by design)

- llms.txt (not widely used)
- JS rendering gap (deferred to premium; requires headless Chromium queue)
- Monitoring/alerting (future tier)
- Any AI API call during scan
