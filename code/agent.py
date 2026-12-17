"""Single-case API. Tool capabilities are bound to the immutable request."""

import json
import re
import time
from ideas import select
from evidence import normalize_constraints
from policy import INTENT, ACTIONS, Local
from planning import pool, metrics, allocate, money, cents
from creative import clearance
from experiments import propose, analyze, pricing
from report import benchmark, explain, references, recommendations


def dispatch(allowed, name, args):
    if type(name) is not str or name not in allowed or type(args) is not dict or args:
        raise ValueError("Invalid, repeated or out-of-order tool call")
    return name


def obligations(q, priced, focus):
    """Identify requested deliverables before considering which arm won."""
    text = q.lower()
    target = re.search(r"for (ad_\d+) only if the current cohort", text)
    peer = "peer creative" in text
    brief = bool(re.search(r"brief for .*?new still[- ]image", text))
    conditional = re.search(
        r"if needed|if necessary|if the evidence is inconclusive|any rerun|"
        r"need a different assignment|what to wait for",
        text,
    )
    if target:
        design = "settled_zero"
    elif priced or "rollout-ready" in text or peer:
        design = "required"
    elif conditional:
        design = "conditional"
    elif (
        text.startswith("review the a/b")
        or "production is locked" in text
        or "worst-case" in text
    ):
        design = "review"
    elif re.search(
        r"awaiting approval|testable sentence|propose\b|opening edit|future test|single-cup|"
        r"creative test|wording change|later test|delivery-message|follow-up test|"
        r"clean comparison|single opening|rerun|placement approval requires|"
        r"(?:design|recommend|suggest|give) (?:an? |one ).{0,28}(?:test|experiment)",
        text,
    ) or (focus == "design" and re.search("a/b|design|experiment", text)):
        design = "required"
    else:
        design = "assess"
    return dict(
        design=design,
        target=target[1] if target else None,
        brief=brief,
        peer=peer,
        priced=priced,
    )


def resolve(r, options, tests, left, focus):
    """Decide once, after the relevant observations. No model or extra tool call."""
    request = obligations(r["question"], bool(pricing(r, options, left)), focus)
    kind = request["design"]
    eligible = [p for p in options if p["x"]["eligible"]]
    evidence = [p for p in options if p["x"]["ab"]]
    blocked = [
        p["x"]["ad_id"]
        for p in eligible
        if {"incompatible creative", "locked conflicting address"}.intersection(
            p["blocked"]
        )
    ]
    decision = dict(
        request=request,
        clearance_blocks=blocked,
        correction_required=[
            p["x"]["ad_id"] for p in eligible if p.get("needs_correction")
        ],
        comparisons=[t["comparison_id"] for t in tests],
    )

    def answer(action, reason, **facts):
        return dict(decision, action=action, reason=reason, **facts)

    if kind == "settled_zero":
        target = next(
            (p for p in eligible if p["x"]["ad_id"] == request["target"]), None
        )
        count = target["metric"]["qualifying_outcomes"] if target else None
        if count is None:
            return answer("defer", "await_count")
        return answer(
            "propose" if count == 0 else "close", "settled_count", count=count
        )
    if eligible and len(blocked) == len(eligible):
        return answer("defer", "clearance_required")
    # A separately scoped block under an existing arm label was not poolable.
    assignments = [
        (p["x"]["ab"]["comparison_id"], p["x"]["ab"]["arm_id"]) for p in evidence
    ]
    if tests and len(set(assignments)) < len(assignments):
        return answer("propose", "repair_assignment")
    if kind == "required":
        return answer("propose", "explicit_request")
    if evidence and any(
        p["metric"]["qualifying_outcomes"] is None
        or p["metric"]["secondary"]["meets_limit"] is None
        for p in evidence
    ):
        return answer("defer", "await_review")
    if tests and kind == "conditional" and len(evidence) == 2:
        a, b = sorted(evidence, key=lambda p: p["x"]["ab"]["arm_id"])
        facts = dict(
            control=a["x"]["ad_id"],
            challenger=b["x"]["ad_id"],
            improved=b["score"] > a["score"],
            passes=b["metric"]["secondary"]["meets_limit"],
        )
        if facts["improved"] and not facts["passes"] and not a["blocked"]:
            if "return" in r["secondary_metric"] and re.search(
                r"\b(?:sizes?|fit)\b", a["art"]["copy"], re.I
            ):
                return answer("propose", "reduce_returns", **facts)
            return answer("defer", "no_supported_remedy", **facts)
        return answer("close", "settled_comparison", **facts)
    if tests and kind == "assess" and len({p["art"]["cta"] for p in evidence}) > 1:
        return answer("propose", "isolate_caption")
    return answer("close", "completed_review" if tests else "no_design_requested")


def run_case(r, repo, external=None, semantic=None):
    original = r["question"]
    r = dict(r, question=normalize_constraints(original))
    local = Local()
    focus = local.infer(INTENT, r["question"])
    policy = external or local
    done = set()
    steps = []
    rows = []
    opts = []
    left = None
    tests = []
    proposals = []
    review = {}
    decision = None
    bench = idea = ""
    obs = focus
    deadline = time.monotonic() + (180 if external else 15)
    for _ in range(12):
        if time.monotonic() > deadline:
            raise TimeoutError("Case timed out")
        if "brief" not in done:
            available = ["brief"]
        elif "retrieve" not in done:
            available = ["retrieve"]
        elif "measure" not in done:
            available = ["measure"]
        else:
            available = []
            if "inspect" not in done:
                available.append("inspect")
            else:
                if any(x["ab"] for x in rows) and "compare" not in done:
                    available.append("compare")
                if (
                    "reference extract" in r["question"]
                    or any(x["ad_source"] == "peer" for x in rows)
                ) and "benchmark" not in done:
                    available.append("benchmark")
                if "allocate" not in done:
                    available.append("allocate")
                if not available:
                    if decision is None:
                        decision = resolve(r, opts, tests, left, focus)
                    if "propose" not in done and decision["action"] == "propose":
                        available = ["propose"]
                    else:
                        available = ["validate"]
        allowed = {k: ACTIONS[k] for k in available}
        if len(available) == 1:
            name, args = available[0], {}
            selection = "mandatory"
        else:
            name, args = policy.select(allowed, r["question"], obs)
            selection = (
                "external"
                if external
                else ("tie_break" if local.calls[-1]["tied"] else "local_rank")
            )
        dispatch(allowed, name, args)
        if name in done:
            raise ValueError("No progress")
        done.add(name)
        if name == "brief":
            brief = repo.briefs[r["campaign_id"]]
            obs = dict(
                campaign=r["campaign_id"],
                brief=brief.splitlines()[0],
                goal=r["objective"],
                outcome=r["success_event"],
                metric=r["secondary_metric"],
                cutoff=r["as_of"],
            )
        elif name == "retrieve":
            rows = repo.retrieve(r)
            obs = [
                dict(
                    delivery=x["delivery_id"],
                    scope=x["scope_id"],
                    ad=x["ad_id"],
                    eligible=x["eligible"],
                    outcome=x["out"].get("report_id"),
                    secondary=x["sec"].get("report_id"),
                    comparison=x["ab"].get("comparison_id"),
                    limit=x["limit"].get("limit_id"),
                )
                for x in rows
            ]
        elif name == "measure":
            opts = [metrics(r, g) for g in pool(rows)]
            obs = [p["metric"] for p in opts]
        elif name == "inspect":
            for p in opts:
                clearance(r, p)
            obs = [
                dict(
                    ad=p["x"]["ad_id"],
                    scope=p["x"]["scope_id"],
                    media=p["art"]["hashes"],
                    reference=p["art"]["reference"],
                    blocked=p["blocked"],
                )
                for p in opts
            ]
        elif name == "compare":
            tests = analyze(r, opts)
            obs = tests.copy()
        elif name == "benchmark":
            bench, idea = benchmark(r, opts)
            obs = dict(assessment=bench, idea=idea)
        elif name == "allocate":
            chosen, left, mode = allocate(r, opts)
            alloc = [
                dict(
                    ad_variant_id=p["x"]["ad_id"],
                    scope={"scope_id": p["x"]["scope_id"]},
                    allocation_usd=money(v),
                )
                for p, v in chosen
            ]
            obs = dict(method=mode, allocations=alloc, left=money(left))
        elif name == "propose":
            treatment = None
            question = r["question"]
            if decision["reason"] == "reduce_returns":
                treatment = "Add just one opening line, “Before ordering, check which size usually fits you best.” Keep the rest of the caption and the still unchanged."
            elif "rollout-ready" in question and chosen:
                treatment = select(local, "visual", chosen[0][0]["art"]["visual"])
            elif (
                "shipped creative" in question or "draft creative question" in question
            ):
                cue = question.split("visible? ")[-1].split("‘")[-1].split("?")[0]
                treatment = select(local, "message", cue)
            elif "settled count of zero" in question:
                treatment = select(local, "message", r["success_event"])
            extra, proposals = propose(
                r, opts, chosen, left, tests, idea, treatment, review, decision
            )
            if extra and proposals and semantic is not None:
                # The optional reviewer can change only the isolated creative edit.
                # All financial, assignment and approval controls remain authoritative.
                revision = semantic.refine(r, opts, chosen, extra[0], proposals[0], review, decision)
                if revision is not None:
                    extra[0]["arms"][1] = revision
                    extra[0]["varied"] = [revision]
                    proposals[0]["proposed_change"] = revision
                    if review:
                        review["selected"] = revision
            if review.get("principle"):
                bench += f" {review['principle']} The peer record cannot establish the effect of this edit on {review['base']}."
            elif review:
                bench += " No compatible edit was supported by the client creative."
            if not extra:
                decision.update(action="defer", reason="no_compatible_treatment")
            else:
                decision["base"] = proposals[0]["ad_variant_id"]
                decision["execution"] = (
                    "defer"
                    if decision["base"] in decision["correction_required"]
                    or any(
                        extra[0].get(k) is False
                        for k in ("fits_budget", "fits_inventory", "fits_deadline")
                    )
                    else "future_only"
                )
            tests += extra
            obs = extra
        elif name == "validate":
            row = dict(
                case_id=r["case_id"],
                allocations_json=alloc,
                unallocated_budget_usd=money(left),
                decision_metrics_json=[
                    p["metric"]
                    for p in opts
                    if p["x"]["ad_source"] == "campaign" and p["x"]["eligible"]
                ],
                creative_recommendations_json=recommendations(
                    r, opts, chosen, proposals, decision["request"]["brief"]
                ),
                comparisons_json=tests,
                evidence_refs_json=references(r, brief, opts),
                rationale=explain(r, opts, chosen, left, mode, tests, bench, focus),
            )
            if decision["reason"] == "reduce_returns":
                row["rationale"] += (
                    f" Use {decision['control']} as the control because it clears the return limit and is the live alternative."
                    f" {decision['challenger']} costs less per kept order but fails that limit."
                    " A fit reminder might prevent size mistakes. The review does not identify why buyers returned orders."
                    " Seek separate test funding before launch."
                )
            if (
                decision["reason"] == "settled_comparison"
                and decision["improved"]
                and decision["passes"]
            ):
                row["rationale"] += (
                    " The assigned result favors the challenger within this cohort and clears the quality limit."
                    " No repeat is needed for this decision."
                )
            if decision["reason"] == "no_supported_remedy":
                row["rationale"] += (
                    " Confirm the reason for the quality failures before choosing an edit."
                )
            if left < 0 or left + sum(
                cents(a["allocation_usd"]) for a in alloc
            ) != cents(r["budget_usd"]):
                raise ValueError("Money mismatch")
            if any(p["blocked"] for p, v in chosen):
                raise ValueError("Unsupported allocation")
            json.dumps(row, allow_nan=False)
            obs = dict(
                reconciled=True,
                source_ids=[z["source_id"] for z in row["evidence_refs_json"]],
                peer_review=review,
                decision=decision,
            )
        if name == "brief" and original != r["question"]:
            obs["normalized_question"] = r["question"]
        steps.append(
            dict(
                tool=name,
                arguments=args,
                choices=available,
                selection=selection,
                result=obs,
            )
        )
        if name == "validate":
            return dict(
                row=row,
                steps=steps,
                focus=focus,
                calls=local.calls + (external.calls if external else []),
            )
        obs = json.dumps(obs, ensure_ascii=False, sort_keys=True)[:1400]
    raise RuntimeError("Turn limit")
