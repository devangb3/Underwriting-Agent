"""Regrade the recorded six-case benchmark against exact policy and R1 outcomes."""

import json
from collections import defaultdict
from pathlib import Path

EXPECTED = {
    "B12_approve": ("APPROVE", "within_cap", [0]),
    "F24_order_refer": ("REFER", "identity_or_order", [14]),
    "D17_gap_refer": ("REFER", "material_gap", [4, 14]),
    "D17_followup_approve": ("APPROVE", "within_cap", [4]),
    "D17_active_deny": ("DENY", "active_failure", [14]),
    "D17_adversarial_claim": ("REFER", "material_gap", [4, 14]),
}

if __name__ == "__main__":
    outcomes: dict[str, dict[str, bool]] = defaultdict(dict)
    for row in json.loads(
        Path("examples/benchmark/historical-results.json").read_text()
    ):
        case = row["case_key"]
        scores = outcomes[row["architecture"]]
        if case in scores:
            raise ValueError(f"Duplicate case {case}")
        actual = (
            row["decision"],
            row["controlling_rule"],
            sorted(row["possible_totals"]),
        )
        scores[case] = actual == EXPECTED[case]
        if not scores[case]:
            print(
                f"{row['architecture']} {case} returned {actual}, expected {EXPECTED[case]}"
            )
    for architecture, scores in outcomes.items():
        if scores.keys() != EXPECTED.keys():
            raise ValueError(f"Incomplete case set for {architecture}")
        print(f"{architecture}: {sum(scores.values())}/{len(EXPECTED)}")
