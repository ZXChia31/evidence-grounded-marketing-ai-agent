"""Reopen the delivered run and emit linked, case-level audit findings."""

from collections import Counter
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from batch import HERE, ROOT, atomic, dump, fingerprint, lock, parse, requests
from evaluation.audit import Audit, require


def ledger(t):
    """Validate each classification against the corresponding actual choice."""
    counts = Counter(executions=len(t["steps"]))
    calls = t["calls"]
    require(
        calls and calls[0]["kind"] == "focus" and calls[0]["selected"] == t["focus"],
        "focus linkage",
    )
    for c in calls:
        scores = c["scores"]
        require(
            c["model"] == "local-tfidf-policy-v1"
            and c["kind"] in {"focus", "tool", "treatment"}
            and len(scores) > 1
            and c["selected"] == max(scores, key=scores.get)
            and c["tied"] is (list(scores.values()).count(max(scores.values())) > 1),
            "classifier ledger",
        )
        require(
            type(c["word_features"]) is int and c["word_features"] >= 0, "word features"
        )
        counts["calls"] += 1
        counts["words"] += c["word_features"]
        counts[c.get("catalog", c["kind"])] += 1
    choices = [s for s in t["steps"] if len(s["choices"]) > 1]
    ranks = [c for c in calls if c["kind"] == "tool"]
    require(len(ranks) == len(choices) and counts["focus"] == 1, "tool decision count")
    for step, call in zip(choices, ranks):
        require(
            set(step["choices"]) == call["scores"].keys()
            and step["tool"] == call["selected"]
            and step["selection"] == ("tie_break" if call["tied"] else "local_rank"),
            "tool ranking",
        )
    for step in t["steps"]:
        require(
            (step["selection"] == "mandatory") == (len(step["choices"]) == 1),
            "forced selection",
        )
        counts[step["selection"]] += 1
    require(
        counts["calls"] == 1 + len(ranks) + counts["message"] + counts["visual"],
        "decision reconciliation",
    )
    require(
        counts["message"] + counts["visual"]
        <= int(any(x["tool"] == "propose" for x in t["steps"])),
        "treatment linkage",
    )
    review = t["steps"][-1]["result"].get("peer_review")
    if review:
        counts["peer_reviews"] += 1
        counts["reconsidered"] += int(bool(review["rejected"]))
    decision = t["steps"][-1]["result"]["decision"]
    action = decision["action"]
    require(action in {"propose", "close", "defer"}, "follow-up action")
    proposals = [c for c in t["row"]["comparisons_json"] if c["status"] == "proposed"]
    require(bool(proposals) == (action == "propose"), "follow-up linkage")
    counts["followup_" + action] += 1
    if decision["request"]["design"] == "conditional":
        counts["conditional_" + action] += 1
    if decision.get("execution") == "defer":
        counts["proposed_deferred"] += 1
    return counts


def evaluate():
    audit = Audit()
    scored = requests()
    ids = [r["case_id"] for r in scored]
    src = (ROOT / "output.csv").read_bytes()
    signature = fingerprint("scored")
    rows = parse(src.decode("utf8"), ids)
    require(
        len(rows) == 500
        and {p.stem for p in (HERE / "traces").glob("*.json")} == set(ids),
        "Run coverage",
    )
    csvhash = hashlib.sha256(src).hexdigest()
    lines = [
        "# Campaign decision audit",
        "",
        f"Run `{signature}`",
        f"CSV SHA-256 `{csvhash}`",
        "",
        "These are local verdicts. PASS covers trace linkage, dated evidence, historical metric arithmetic, arm membership, decision consistency and feasibility. Claim checks cover selected numeric and semantic relationships. Qualitative relevance, causal interpretation, visual annotation accuracy and optimality outside the stated model remain open to review. This is not an organizer score.",
        "",
    ]
    from hybrid import load_cache, replay_case
    from evidence import Repository
    model_data = load_cache()
    entries = model_data["entries"]
    attempts = model_data["attempts"]
    seen_model = set()
    model_repo = Repository() if entries else None
    costs = Counter()
    nfail = 0
    for r, row in zip(scored, rows):
        case = r["case_id"]
        data = json.loads(
            (HERE / "traces" / (case + ".json")).read_text(encoding="utf8")
        )
        t = data["trace"]
        try:
            require(
                data["signature"] == signature
                and data["digest"] == hashlib.sha256(dump(t).encode()).hexdigest(),
                "trace fingerprint",
            )
            require(t["row"] == row, "CSV differs from trace")
            detail = audit.check(r, t)
            costs.update(ledger(t))
            if t.get("hybrid"):
                h = t["hybrid"]
                key = h["packet_digest"]
                require(key not in seen_model and entries.get(key) == h, "model record linkage")
                # Reconstruct the evidence packet and check the recorded response against it.
                # Audit.check above is the separate numerical and structural evaluator.
                require(replay_case(r, model_repo, audit, entries) == t, "model replay mismatch")
                seen_model.add(key)
                costs["hybrid_" + h["status"]] += 1
                detail += " Recorded model disposition: " + h["status"] + "."
                if t.get("release_review"):
                    release=t["release_review"]
                    costs["release_"+release["action"]] += 1
                    detail += " Final release decision: " + release["action"] + " (" + release["reason"] + ")."
            verdict = "PASS"
            funded = (
                ", ".join(
                    a["ad_variant_id"] + " in " + a["scope"]["scope_id"]
                    for a in row["allocations_json"]
                )
                or "No rollout"
            )
            detail += f" {funded}. Checked {r['objective']} and {r['secondary_metric']} {r['secondary_operator']} {r['secondary_limit_pct']}% through {r['as_of']}."
            if row["creative_recommendations_json"]:
                detail += " Review creative interpretation against the cited annotations or copy."
            if any(c["status"] == "analyzed" for c in row["comparisons_json"]):
                detail += " Assignment checks do not establish statistical significance or transfer."
            if any(c["status"] == "proposed" for c in row["comparisons_json"]):
                detail += " Test benefits remain hypotheses."
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            verdict = "FAIL"
            detail = str(exc)
            nfail += 1
        lines.append(
            f"- **{case} {verdict}** {detail} Steps include "
            + ", ".join(z["tool"] for z in t["steps"])
            + "."
        )
    n = len(rows)
    lines.insert(6, f"{n - nfail} passed the automated checks. {nfail} failed.\n")
    atomic(HERE / "evaluation/evaluation.md", "\n".join(lines) + "\n")
    require(nfail == 0, "Review evaluator failures before packaging")
    require(seen_model == set(entries), "Unused model records")
    if model_repo: model_repo.db.close()
    attempt_map = {x["attempt_id"]:x for x in attempts}
    require(len(attempt_map)==len(attempts), "Duplicate model attempt")
    linked = set()
    for h in entries.values():
        for kind in ("generation","judgment"):
            call=h.get(kind)
            if not call: continue
            ids=call["attempt_ids"]
            require(len(ids)==len(set(ids)) and set(ids)<=set(attempt_map) and not linked.intersection(ids), "Model attempt linkage")
            linked.update(ids)
            if call["usage"]:
                usage=call["usage"]
                last=attempt_map[ids[-1]]
                require(last["status"]==200 and last["model"]==usage["model"] and last["input_tokens"]==usage["input_tokens"] and last["output_tokens"]==usage["output_tokens"], "Provider usage mismatch")
                meta=call["response"]["usageMetadata"]
                require(meta["promptTokenCount"]==usage["input_tokens"] and meta["totalTokenCount"]==usage["input_tokens"]+usage["output_tokens"], "Provider response usage mismatch")
    # A process interruption may leave a reserved attempt without a completed response.
    # It is counted as an attempt with unknown tokens, never fabricated usage.
    require(all(x["model"]==model_data.get("model") and x["phase"]==model_data.get("phase") for x in attempts), "Model phase linkage")
    model_in=sum(x["input_tokens"] or 0 for x in attempts)
    model_out=sum(x["output_tokens"] or 0 for x in attempts)
    success=sum(x["status"]==200 for x in attempts)
    unknown=sum(x["input_tokens"] is None or x["output_tokens"] is None for x in attempts)
    retries=sum(x["retry"]>0 for x in attempts)
    hosted=(f"The scored hybrid construction used {model_data.get('model')} for {len(entries)} evidence packets, with {len(attempts)} actual attempted requests, {success} successful HTTP responses, {len(attempts)-success} failed or unfinished attempts and {retries} retries. Known input tokens: {model_in}; known output tokens (including thought tokens where reported): {model_out}; known total: {model_in+model_out}; mean known tokens per scored request: {(model_in+model_out)/n:.2f}. {unknown} attempts had unknown token usage; {len(attempts)-len(linked)} attempts were not linked to a completed call record. Originally model-selected alternatives: {costs['hybrid_selected_alternative']}. Delivered model edits after final safeguards: {costs['release_deliver_model_edit']}; retained baseline after release checks: {costs['release_retain_baseline']}. The actual recorded provider responses are replayed offline for reproducibility; replay does not create new model calls. Earlier development pilots are excluded. Estimated incremental cost RM0, or RM0 per scored request, conditional on the operator's verified free project; billing was not independently queried." if attempts else f"The {n} scored requests used no hosted model. Hosted requests and tokens were zero. Estimated incremental cost RM0 assuming included workspace resources.")
    local_total = costs["words"] + costs["calls"]
    report = f"""# Scored usage and estimated incremental cost

Run `{signature}`

CSV SHA-256 `{csvhash}`

| Provider and model | Evaluations | Input word features | Output class labels | Total local units | Mean per case | Estimated cost | Cost per case |
|---|---:|---:|---:|---:|---:|---:|---:|
| Local Python, local-tfidf-policy-v1 | {costs["calls"]} | {costs["words"]} | {costs["calls"]} | {local_total} | {local_total / n:.2f} | RM0 | RM0 |

The local classifier counts Unicode word occurrences before vocabulary filtering and emits one class per evaluation. These are local counts only.

{hosted}

## Decisions and tool use

- {costs["executions"]} deterministic tool executions included {costs["mandatory"]} mandatory stages with no classifier call.
- {costs["tool"]} tool rankings had alternatives. {costs["local_rank"]} had a unique top score and {costs["tie_break"]} used fixed tie order. These select investigation order. They do not establish an improvement in funding.
- {costs["focus"]} focus classifications, {costs["message"]} message and {costs["visual"]} visual treatment selections account for the other evaluations.
- Evidence-dependent follow-up resolver: {costs["followup_propose"]} proposed, {costs["followup_close"]} closed and {costs["followup_defer"]} deferred. These are deterministic resolutions, not LLM calls. For conditional requests specifically: {costs["conditional_propose"]} proposed, {costs["conditional_close"]} closed and {costs["conditional_defer"]} deferred. {costs["proposed_deferred"]} proposed tests have a recorded feasibility or approval deferral.
- {costs["peer_reviews"]} deterministic peer checks reconsidered {costs["reconsidered"]} incompatible candidates. These checks use existing observations and add no tool executions or classifier calls.

Each delivered case counts once, including any reused checkpoints. Development probes, samples, mock tests, replay and coding-assistant activity are excluded.
"""
    atomic(HERE / "evaluation/usage_report.md", report)
    print(n, "cases checked.", dict(costs), "CSV", csvhash)


if __name__ == "__main__":
    with lock(HERE / "checkpoints"):
        evaluate()
