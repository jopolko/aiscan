#!/usr/bin/env python3
"""CLI: python tools/run_scan.py https://example.com"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from scanner import scan_url


def main():
    if len(sys.argv) < 2:
        print("Usage: python tools/run_scan.py <url>", file=sys.stderr)
        sys.exit(1)

    url = sys.argv[1]
    print(f"Scanning {url}...", file=sys.stderr)

    report = scan_url(url)

    print(f"\nOverall: {report['overall_score']}/100 (Grade {report['grade']})")
    print(f"Scanned: {report['url']}")
    print(f"Duration: {report.get('duration_s', '?')}s\n")

    for key, sec in report["sections"].items():
        print(f"  {sec['title']}: {sec['score']}/100")
        for f in sec["findings"]:
            icon = "OK" if f["passed"] else f"!! [{f['severity']}]"
            print(f"    {icon}  {f['message']}")
        print()

    if "--json" in sys.argv:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
