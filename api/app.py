"""
Flask API for the AI readiness scanner.
Apache proxies /api/ to this process (port 5050).
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

from flask import Flask, Response, jsonify, request, stream_with_context

sys.path.insert(0, str(Path(__file__).parent.parent))
from scanner.core import scan_url, scan_url_stream

app = Flask(__name__)
REPORTS_DIR = Path(__file__).parent.parent / "data" / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)
_URL_INDEX_PATH = REPORTS_DIR / "_url_index.json"

_rate: dict[str, list[float]] = {}
_RATE_WINDOW = 600
_RATE_MAX = 5


def _check_rate(ip: str) -> bool:
    now = time.time()
    hits = [t for t in _rate.get(ip, []) if now - t < _RATE_WINDOW]
    _rate[ip] = hits
    if len(hits) >= _RATE_MAX:
        return False
    _rate[ip].append(now)
    return True


def _get_ip() -> str:
    return request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()


def _load_url_index() -> dict:
    if _URL_INDEX_PATH.exists():
        try:
            return json.loads(_URL_INDEX_PATH.read_text())
        except Exception:
            return {}
    return {}


def _update_url_index(url: str, report_id: str) -> None:
    index = _load_url_index()
    ids = [r for r in index.get(url, []) if r != report_id]
    ids.insert(0, report_id)
    index[url] = ids[:20]
    try:
        _URL_INDEX_PATH.write_text(json.dumps(index))
    except Exception:
        pass


def _get_previous_report(url: str, current_id: str) -> dict | None:
    index = _load_url_index()
    for rid in index.get(url, []):
        if rid == current_id:
            continue
        path = REPORTS_DIR / f"{rid}.json"
        if path.exists():
            try:
                return json.loads(path.read_text())
            except Exception:
                pass
    return None


def _collect_failure_ids(report: dict) -> set[str]:
    ids: set[str] = set()
    for sec in report.get("sections", {}).values():
        for f in sec.get("findings", []):
            if not f.get("passed"):
                ids.add(f.get("id", ""))
        for page in sec.get("pages", []):
            for f in page.get("findings", []):
                if not f.get("passed"):
                    ids.add(f.get("id", ""))
    return ids - {""}


def _compute_diff(old: dict, new: dict) -> dict:
    old_ids = _collect_failure_ids(old)
    new_ids = _collect_failure_ids(new)
    module_deltas: dict[str, int] = {}
    for key in ("robots", "structured_data", "citability", "sitemap", "technical"):
        delta = (
            new.get("sections", {}).get(key, {}).get("score", 0)
            - old.get("sections", {}).get(key, {}).get("score", 0)
        )
        if delta != 0:
            module_deltas[key] = delta
    return {
        "previous_report_id": old.get("report_id"),
        "previous_scanned_at": old.get("scanned_at"),
        "score_delta": new.get("overall_score", 0) - old.get("overall_score", 0),
        "module_deltas": module_deltas,
        "new_issue_count": len(new_ids - old_ids),
        "fixed_issue_count": len(old_ids - new_ids),
    }


def _save_report(report: dict) -> str:
    report_id = hashlib.sha256(
        f"{report['url']}{report['scanned_at']}".encode()
    ).hexdigest()[:12]
    report["report_id"] = report_id
    prev = _get_previous_report(report["url"], report_id)
    if prev:
        report["diff"] = _compute_diff(prev, report)
    (REPORTS_DIR / f"{report_id}.json").write_text(json.dumps(report, indent=2))
    _update_url_index(report["url"], report_id)
    return report_id


def _parse_max_pages(raw: str, default: int = 4) -> int:
    try:
        return min(19, max(1, int(raw)))
    except (ValueError, TypeError):
        return default


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


@app.route("/api/scan/stream")
def api_scan_stream():
    ip = _get_ip()
    url = request.args.get("url", "").strip()
    max_pages = _parse_max_pages(request.args.get("max_pages", "4"))

    def generate():
        if not _check_rate(ip):
            yield _sse({"type": "error", "message": "Rate limit: max 5 scans per 10 minutes."})
            return
        if not url or len(url) > 500:
            yield _sse({"type": "error", "message": "Valid url parameter required."})
            return
        try:
            for event in scan_url_stream(url, max_pages=max_pages):
                if event["type"] == "result":
                    _save_report(event["report"])
                yield _sse(event)
        except Exception as e:
            yield _sse({"type": "error", "message": f"Scan failed: {e}"})

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/api/scan", methods=["POST"])
def api_scan():
    ip = _get_ip()
    if not _check_rate(ip):
        return jsonify({"error": "Rate limit: max 5 scans per 10 minutes."}), 429

    data = request.get_json(force=True, silent=True) or {}
    url = (data.get("url") or "").strip()
    max_pages = _parse_max_pages(data.get("max_pages", "4"))
    if not url or len(url) > 500:
        return jsonify({"error": "url is required"}), 400

    try:
        report = scan_url(url, max_pages=max_pages)
    except Exception as e:
        return jsonify({"error": f"Scan failed: {e}"}), 500

    _save_report(report)
    return jsonify(report)


@app.route("/api/report/<report_id>")
def api_report(report_id: str):
    if not report_id.isalnum() or len(report_id) != 12:
        return jsonify({"error": "invalid report id"}), 400
    path = REPORTS_DIR / f"{report_id}.json"
    if not path.exists():
        return jsonify({"error": "not found"}), 404
    return app.response_class(path.read_text(), mimetype="application/json")


@app.route("/api/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    app.run(host="127.0.0.1", port=port, debug=False)
