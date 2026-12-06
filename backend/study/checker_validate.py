"""Validates study.independent_checker against the 30 hand-crafted cases
in checker_testset.json (6 languages x 5 cases, mixing planted errors with
clean/error-free outputs) and writes per-category precision/recall/F1 to
backend/results/study/rq3_checker_validation.csv.

Run as `python -m study.checker_validate` from `backend/`.
"""

from __future__ import annotations

import csv
import json

from study.config import RESULTS_DIR, STUDY_DIR
from study.independent_checker import check_text

TESTSET_FILE = STUDY_DIR / "checker_testset.json"
OUTPUT_CSV = RESULTS_DIR / "rq3_checker_validation.csv"

CATEGORIES = ("unsupported_numbers", "wrong_crops", "invented_facts", "wrong_language_script", "english_fragments")


def _actual_issue_flags(result: dict) -> dict[str, bool]:
    return {
        "unsupported_numbers": bool(result["unsupported_numbers"]),
        "wrong_crops": bool(result["wrong_crops"]),
        "invented_facts": bool(result["invented_facts"]),
        "wrong_language_script": bool(result["wrong_language_script"]["mismatch"]),
        "english_fragments": bool(result["english_fragments"]),
    }


def run_validation() -> tuple[list[dict], list[dict]]:
    """Returns (per_category_stats, per_case_detail)."""
    with open(TESTSET_FILE, encoding="utf-8") as f:
        cases = json.load(f)

    counts = {cat: {"tp": 0, "fp": 0, "fn": 0, "tn": 0} for cat in CATEGORIES}
    per_case_detail = []

    for case in cases:
        result = check_text(case["text"], case["lang"], case["facts"])
        actual = _actual_issue_flags(result)
        expected = case["expected_issues"]
        row = {"id": case["id"], "lang": case["lang"]}
        for cat in CATEGORIES:
            exp, act = bool(expected[cat]), actual[cat]
            if exp and act:
                counts[cat]["tp"] += 1
                outcome = "TP"
            elif not exp and act:
                counts[cat]["fp"] += 1
                outcome = "FP"
            elif exp and not act:
                counts[cat]["fn"] += 1
                outcome = "FN"
            else:
                counts[cat]["tn"] += 1
                outcome = "TN"
            row[cat] = outcome
        per_case_detail.append(row)

    per_category_stats = []
    total_tp = total_fp = total_fn = total_tn = 0
    for cat in CATEGORIES:
        c = counts[cat]
        tp, fp, fn, tn = c["tp"], c["fp"], c["fn"], c["tn"]
        total_tp += tp
        total_fp += fp
        total_fn += fn
        total_tn += tn
        precision = tp / (tp + fp) if (tp + fp) > 0 else None
        recall = tp / (tp + fn) if (tp + fn) > 0 else None
        f1 = (2 * precision * recall / (precision + recall)) if precision and recall and (precision + recall) > 0 else None
        per_category_stats.append(
            {
                "category": cat,
                "true_positives": tp,
                "false_positives": fp,
                "false_negatives": fn,
                "true_negatives": tn,
                "n_expected_positive": tp + fn,
                "n_cases": len(cases),
                "precision": round(precision, 3) if precision is not None else "",
                "recall": round(recall, 3) if recall is not None else "",
                "f1": round(f1, 3) if f1 is not None else "",
            }
        )

    micro_precision = total_tp / (total_tp + total_fp) if (total_tp + total_fp) > 0 else None
    micro_recall = total_tp / (total_tp + total_fn) if (total_tp + total_fn) > 0 else None
    micro_f1 = (
        (2 * micro_precision * micro_recall / (micro_precision + micro_recall))
        if micro_precision and micro_recall and (micro_precision + micro_recall) > 0
        else None
    )
    per_category_stats.append(
        {
            "category": "ALL_CATEGORIES_MICRO_AVERAGE",
            "true_positives": total_tp,
            "false_positives": total_fp,
            "false_negatives": total_fn,
            "true_negatives": total_tn,
            "n_expected_positive": total_tp + total_fn,
            "n_cases": len(cases) * len(CATEGORIES),
            "precision": round(micro_precision, 3) if micro_precision is not None else "",
            "recall": round(micro_recall, 3) if micro_recall is not None else "",
            "f1": round(micro_f1, 3) if micro_f1 is not None else "",
        }
    )
    return per_category_stats, per_case_detail


def main() -> None:
    stats, _detail = run_validation()
    fieldnames = ["category", "true_positives", "false_positives", "false_negatives", "true_negatives", "n_expected_positive", "n_cases", "precision", "recall", "f1"]
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(stats)
    print(f"Wrote {OUTPUT_CSV}")
    for row in stats:
        print(f"  {row['category']:30s} P={row['precision']:>6} R={row['recall']:>6} F1={row['f1']:>6}  (tp={row['true_positives']} fp={row['false_positives']} fn={row['false_negatives']} tn={row['true_negatives']})")


if __name__ == "__main__":
    main()
