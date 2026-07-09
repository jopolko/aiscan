"""
Weighted scoring engine. Takes per-module results and produces the final report.
"""
import json
from pathlib import Path

CONFIG = json.loads((Path(__file__).parent.parent / "config" / "scoring.json").read_text())
WEIGHTS = CONFIG["weights"]
GRADES = CONFIG["grades"]


def grade(score: float) -> str:
    for letter, threshold in sorted(GRADES.items(), key=lambda x: -x[1]):
        if score >= threshold:
            return letter
    return "F"


def aggregate(modules: dict[str, dict]) -> dict:
    """
    modules: {"robots": {"score": 80, "title": "...", "findings": [...]}, ...}
    Returns the full report dict.
    """
    total_weight = sum(WEIGHTS.get(k, 0) for k in modules)
    overall = 0.0
    sections = {}

    for key, result in modules.items():
        w = WEIGHTS.get(key, 0)
        weighted = (result["score"] * w) / total_weight if total_weight else 0
        overall += weighted
        sec = {
            "title": result["title"],
            "score": result["score"],
            "weight": round(w / total_weight if total_weight else 0, 3),
            "findings": result["findings"],
        }
        if "pages" in result:
            sec["pages"] = result["pages"]
        sections[key] = sec

    overall_score = round(overall)
    return {
        "overall_score": overall_score,
        "grade": grade(overall_score),
        "sections": sections,
    }
