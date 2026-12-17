"""Compare semantic fields of worked plans. Never imported by the planner."""

from collections import Counter
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from batch import DATA, HERE, parse, requests, atomic


def compare():
    with (DATA / "sample_output.csv").open(encoding="utf8", newline="") as f:
        work = {
            r["case_id"]: {
                k: json.loads(v) if k.endswith("_json") else v for k, v in r.items()
            }
            for r in csv.DictReader(f)
        }
    actual = parse(
        (HERE / "checkpoints/sample.csv").read_text(),
        [r["case_id"] for r in requests(True)],
    )
    stats = Counter()
    issues = []
    for r in actual:
        cid = r["case_id"]
        w = work[cid]

        def index(z, k):
            return {
                (i["ad_variant_id"], i["scope"]["scope_id"]): i for i in z[k + "_json"]
            }

        def allocation(z):
            return {k: i["allocation_usd"] for k, i in index(z, "allocations").items()}

        if (
            allocation(w) == allocation(r)
            and float(w["unallocated_budget_usd"]) == r["unallocated_budget_usd"]
        ):
            stats["allocation and balance matches"] += 1
        else:
            issues.append(f"{cid} allocation")
        a = index(r, "decision_metrics")
        exp = index(w, "decision_metrics")
        stats["extra metric placements"] += len(a.keys() - exp.keys())
        for key, m in exp.items():
            stats["worked placements"] += 1
            if key not in a:
                issues.append(f"{cid} missing {key}")
                continue
            for sub in ("primary", "secondary"):
                fields = ["name", "unit", "status", "value"] + (
                    ["operator", "limit", "meets_limit"] if sub == "secondary" else []
                )
                diffs = [
                    k
                    for k in fields
                    if m[sub].get(k) != a[key][sub].get(k)
                    and not (
                        k == "value"
                        and all(type(z[sub][k]) in (int, float) for z in (m, a[key]))
                        and abs(m[sub][k] - a[key][sub][k]) <= 0.00500001
                    )
                ]
                if diffs:
                    issues.append(
                        f"{cid} {key} {sub} {diffs} worked {m[sub]} computed {a[key][sub]}"
                    )
                else:
                    stats[sub + " matches"] += 1

        def tests(z):
            return sorted(
                (
                    t["status"],
                    t.get("comparison_id"),
                    t.get("estimated_cost_usd"),
                    t.get("fits_budget"),
                )
                for t in z["comparisons_json"]
            )

        if tests(w) == tests(r):
            stats["comparison type, ID and price matches"] += 1
        else:
            issues.append(f"{cid} comparisons {tests(w)} vs {tests(r)}")
        if bool(w["creative_recommendations_json"]) == bool(
            r["creative_recommendations_json"]
        ):
            stats["creative presence matches"] += 1
        else:
            issues.append(f"{cid} creative presence")
        if any(t["status"] == "proposed" for t in w["comparisons_json"]):
            stats["worked proposed designs"] += 1
            targets = {z["ad_variant_id"] for z in w["creative_recommendations_json"]}
            actual_targets = {
                z["ad_variant_id"]
                for z in r["creative_recommendations_json"]
                if z["element"] == "controlled creative test"
            }
            if targets == actual_targets:
                stats["same proposed creative targets"] += 1
            else:
                issues.append(
                    f"{cid} review proposed targets. Worked {sorted(targets)}, generated {sorted(actual_targets)}."
                )

        def sources(z):
            return {e["source_id"] for e in z["evidence_refs_json"]}

        stats["worked citations"] += len(sources(w))
        stats["shared citations"] += len(sources(w) & sources(r))
    text = (
        "# Worked sample diagnostics\n\nLocal policy. Checks do not grade the quality of the prose.\n\n"
        + "\n".join(f"- {k} = {v}" for k, v in stats.items())
        + "\n\n"
        + "\n".join("- " + x for x in issues)
        + "\n"
    )
    atomic(HERE / "checkpoints/sample_review.md", text)
    print(text)


if __name__ == "__main__":
    compare()
