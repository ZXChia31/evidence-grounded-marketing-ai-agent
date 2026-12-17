"""Offline claim checks. Only source records and audited numbers are authoritative.

Parse factual relationships, allowing the surrounding prose to vary. These
checks do not verify every implication of free text or the annotations themselves.
"""

import json
import re
from decimal import Decimal
from pathlib import Path

OBS = json.loads(
    (Path(__file__).resolve().parents[1] / "observations.json").read_text()
)
NUMBER = r"-?\d+(?:\.\d+)?"
CASH = rf"(?:\$|USD\s*)({NUMBER})"


def check(ok, why):
    if not ok:
        raise ValueError(why)


def words(s):
    return set(re.findall(r"[^\W_]+", s.casefold()))


def has(s, pattern):
    return re.search(pattern, s, re.I)


def direction(text, control, challenger, mixed):
    """Compare directional claims to raw counts per dollar, not rounded CPA."""
    a, b = control, challenger
    comparable = not mixed and all(
        m["qualifying_outcomes"] is not None and m["spend_usd"] > 0 for m in (a, b)
    )
    by_name = {
        "challenger": b,
        "treatment": b,
        "incumbent": a,
        "control": a,
        a["ad_variant_id"]: a,
        b["ad_variant_id"]: b,
    }
    subject = r"\b(" + "|".join(by_name) + r")\b"
    better = r"more efficient|more cost[- ]effective|cheaper|less expensive|lower (?:unit )?cost|costs? less|outperformed"
    worse = r"less efficient|less cost[- ]effective|more expensive|costlier|higher (?:unit )?cost|costs? more|underperformed"
    relation = rf"{subject}\s+(?:(?:is|was|proved|performed|had|has|at|delivered|a|the|to be|far|clearly|significantly)\s+)*({better}|{worse})\b"
    for claim in re.finditer(relation, text, re.I):
        m = by_name[claim[1].lower()]
        other = b if m is a else a
        check(comparable, "unsupported arm ranking")
        lhs = m["qualifying_outcomes"] * Decimal(str(other["spend_usd"]))
        rhs = other["qualifying_outcomes"] * Decimal(str(m["spend_usd"]))
        check(
            lhs > rhs if has(claim[2], better) else lhs < rhs, "reversed arm efficiency"
        )
    for claim in re.finditer(
        subject
        + r"\s+(?:also |actually )?(passed|cleared|missed|failed)\s+(?:the |all |its )?(?:secondary|quality|safety|return|limit|guardrail)",
        text,
        re.I,
    ):
        check(
            not mixed
            and by_name[claim[1].lower()]["secondary"]["meets_limit"]
            is bool(has(claim[2], "passed|cleared")),
            "reversed quality decision",
        )


def additional_results(finding, a, b, mixed):
    """Reconcile quantities even when they occur outside the arm summaries."""
    start, end = a["qualifying_outcomes"], b["qualifying_outcomes"]
    comparable = (
        not mixed and start and end is not None and a["spend_usd"] == b["spend_usd"]
    )
    for sentence in re.split(r"(?<=[.!?])\s+", finding):
        if re.match(r"arm_\d+\b", sentence):
            continue
        for pct in re.findall(rf"([+-]?{NUMBER})%", sentence):
            check(
                comparable
                and Decimal(pct) == round(Decimal(100) * (end - start) / start, 2),
                "unverified additional effect size",
            )
        for n in re.findall(
            r"\b(\d+) (?:qualifying|qualified|settled|confirmed)\b", sentence, re.I
        ):
            expected = (
                end
                if has(sentence, r"treatment|challenger")
                else start
                if has(sentence, r"control|incumbent")
                else None
            )
            check(
                not mixed and int(n) == expected, "unverified additional outcome count"
            )
        for amount in re.findall(CASH, sentence):
            side = (
                b
                if has(sentence, r"treatment|challenger")
                else a
                if has(sentence, r"control|incumbent")
                else None
            )
            check(
                not mixed
                and side
                and Decimal(amount)
                in (
                    Decimal(str(side["spend_usd"])),
                    Decimal(str(side["primary"]["value"])),
                ),
                "unverified additional price",
            )


def single_intervention(edit):
    """Foreign objects and secondary operations must not ride on a valid prefix."""
    unquoted = re.sub(r"“[^”]*”", "quoted copy", edit)
    for sentence in re.split(r"(?<=[.!?])\s+|;\s*", unquoted)[1:]:
        if has(
            sentence,
            r"^(?:keep|preserve|hold|retain|leave|maintain|do not change|freeze)\b",
        ):
            continue
        check(
            not has(
                sentence,
                r"\b(?:switch|substitute|insert|replace|swap|change|introduce|sell|feature|add|show|promote|deploy|remove)\b",
            ),
            "additional uncontrolled intervention",
        )


def scope_of_claim(text):
    """Catch asserted effects, including additions after correct evidence."""
    for sentence in re.split(r"(?<=[.!?])\s+|[;\n]", text):
        if not has(
            sentence,
            r"\b(gain|lift|improv\w*|caus\w*|effect\w*|increas\w*|grow\w*|sales|revenue|sold|orders?|units?|purchases?|earnings|returns?|results?|conversion\w*|profit\w*|outperform\w*|double[ds]? (?:the|your)|triple[ds]? (?:the|your)|works?|wins?)\b",
        ):
            continue
        if has(
            sentence,
            r"\b(?:cannot|can't|no evidence|does not|not established|uncertain|no guarantee|unlikely)\b",
        ) and not has(sentence, r"\b(but|however|yet)\b"):
            continue
        universal = has(
            sentence,
            r"\b(?:every|all|any|other|across)\s+(?:\w+ )?(?:markets?|audiences?|regions?|countries|customers?|campaigns?)\b|\b(?:everywhere|worldwide|universally)\b",
        )
        promise = has(
            sentence,
            r"\b(?:guarantee\w*|certainly|definitely|will|always|ensures?|assures?|proves?|causes?|inevitably)\b",
        )
        projection = has(
            sentence,
            r"\b(?:\w+fold|\d+(?:\.\d+)?[x×]|double[sd]?|triples?)\b|(?:lift|revenue|sales|growth|improvement|increase).{0,20}\d+(?:\.\d+)?%|\d+%\s+(?:more |higher )?(?:revenue|sales|growth|lift|improvement)",
        )
        check(
            not (universal or promise or projection), "unsupported effect or transfer"
        )


def check_limit(text, request):
    metric = request["secondary_metric"].replace("_", " ")
    plain = text.replace("_", " ").lower()
    match = re.search(
        re.escape(metric)
        + rf"\s*(<=|>=|≤|≥|at most|at least|at or below|at or above)\s*({NUMBER})%",
        plain,
    )
    check(match, "missing secondary condition")
    upper = match[1] in ("<=", "≤", "at most", "at or below")
    check(
        upper == (request["secondary_operator"] == "<=")
        and Decimal(match[2]) == Decimal(request["secondary_limit_pct"]),
        "secondary condition",
    )


def objective(text, r):
    patterns = {
        "cost_per_outcome": r"(?:low\w*|reduc\w*|minimi[sz]\w*|cheap\w*|less) (?:\w+ )?cost|cheaper (?:qualifying|confirmed)",
        "net_value": r"(?:positive|higher|more|greater|maximi[sz]\w*|increas\w*) net (?:value|contribution|return)",
        "max_confirmed_outcomes": r"(?:more|higher|most|maximi[sz]\w*) (?:qualifying|confirmed|settled)|(?:qualifying|confirmed) outcomes per dollar",
    }
    check(has(text, patterns[r["objective"]]), "primary direction")


def measured(text, m):
    """Bind a single placement or arm clause to its own totals."""
    p, s = m["primary"], m["secondary"]
    cash = [Decimal(x) for x in re.findall(CASH, text)]
    check(cash and cash[0] == Decimal(str(m["spend_usd"])), "reported spend")
    count = m["qualifying_outcomes"]
    if count is None:
        check(
            p["status"] in text and not has(text, r"\d+ qualifying"), "unsettled count"
        )
    else:
        found = re.findall(
            r"(?<!below )\b(\d+)\s+(?:qualifying|qualified|confirmed|settled)\b",
            text,
            re.I,
        )
        check(found and all(int(x) == count for x in found), "reported outcome count")
    if p["unit"] == "USD" and p["value"] is not None:
        check(len(cash) > 1 and cash[1] == Decimal(str(p["value"])), "reported primary")
    if s["value"] is not None:
        fraction = re.search(r"(\d+)\s*/\s*(\d+)", text)
        rate = re.search(rf"({NUMBER})%", text)
        check(
            fraction
            and tuple(map(int, fraction.groups())) == (s["numerator"], s["denominator"])
            and rate
            and Decimal(rate[1]) == Decimal(str(s["value"])),
            "reported secondary",
        )
    elif s["status"] == "partial_window":
        check(
            f"{s['best_case_pct']:g}–{s['worst_case_pct']:g}%" in text,
            "reported bounds",
        )
    else:
        check(s["status"] in text, "unsettled review")
    statuses = {
        True: r"pass(?:es|ed)?|met|meets",
        False: r"fail(?:s|ed)?|missed",
        None: r"unresolved|unknown",
    }
    check(has(text, r"\b(?:" + statuses[s["meets_limit"]] + r")\b"), "quality verdict")


def rationale(row, r, funded, balance, metric, locations):
    text = row["rationale"]
    scope_of_claim(text)
    clauses = re.split(r"\.\s+|[;\n]", text)
    hold = has(
        text,
        rf"(?:hold|reserve|leave|unallocated|remaining|retain|keep)\s*(?:all |budget |balance |of |is |back |: )*{CASH}",
    )
    check(hold and Decimal(hold[1]) == balance, "rationale balance")
    balances = re.findall(
        rf"{CASH} (?:left|unused|unspent|unallocated|remaining)\b", text, re.I
    )
    check(
        all(Decimal(v) == balance for v in balances), "contradictory remaining balance"
    )
    opening = text[: hold.start()]
    check(
        set(re.findall(r"\bad_\d+\b", opening)) == {a for a, _ in funded},
        "rationale funded ads",
    )
    for (ad, scope), amount in funded.items():
        region = locations[ad, scope]["region"]
        parts = re.split(r"[,;]|\bthen\b|\band\b", opening)
        check(
            any(
                ad in words_with_ids(part)
                and (region in part or scope in part)
                and [Decimal(v) for v in re.findall(CASH, part)] == [amount]
                for part in parts
            ),
            "rationale placement or amount",
        )
    if "bundle overlaps" in r["question"]:
        fs = [metric[key]["forecast"] for key in funded]
        for field, pattern in [
            ("qualifying_outcomes", r"(\d+) orders"),
            ("numerator", r"(\d+)/\d+ uninstalls"),
            ("denominator", r"\d+/(\d+) uninstalls"),
        ]:
            match = has(text, pattern)
            check(
                match and int(match[1]) == sum(f[field] for f in fs),
                "combined forecast",
            )
        check(f"{r['secondary_limit_pct']}% combined" in text, "combined limit")
    else:
        check_limit(text, r)
        if not any("forecast" in m for m in metric.values()):
            objective(text, r)
    for key, m in metric.items():
        ad, scope = key
        region = locations[key]["region"]
        for clause in clauses:
            if re.match(rf"{ad}\s+{re.escape(region)}(?: \({scope}\))?\s+—", clause):
                measured(clause, m)
            if re.match(rf"{ad} at \$", clause):
                f = m["forecast"]
                check(
                    f"{f['qualifying_outcomes']} whole outcomes" in clause
                    and Decimal(re.search(CASH, clause)[1])
                    == Decimal(str(f["booking_usd"])),
                    "booking projection",
                )
                if f["unit"] == "USD":
                    check(f"${f['value']:g} net" in clause, "net projection")


def words_with_ids(text):
    return set(re.findall(r"\w+", text))


def check_art(inspection, source, segments):
    """Rebind actual copy and sampled details even if the trace is edited too."""
    ref = inspection["reference"]
    copy = " ".join((source["ad_copy"] or "").split())
    quote = re.search("“(.*)”", ref)
    check(
        quote
        and copy.startswith(quote[1].removesuffix("…"))
        and (not copy or quote[1].strip("…"))
        and (not source["cta"] or ref.endswith(source["cta"])),
        "catalog copy or CTA",
    )
    seen = []
    for digest in inspection["media"]:
        observed = OBS.get(digest)
        check(observed, "unreviewed asset")
        if isinstance(observed, str):
            check(observed in ref, "unverified still")
        else:
            for sec, detail in observed.items():
                if not segments or any(
                    z["segment_start_ms"] <= float(sec) * 1000 < z["segment_end_ms"]
                    for z in segments
                ):
                    check(f"{sec}s {detail}" in ref, "unverified frame")
                    seen.append(sec)
    check(
        re.findall(r"(?<![\d.–])(\d+(?:\.\d+)?)s\s", ref.split("“")[0]) == seen,
        "frame outside played intervals",
    )


def treatment(rec, design, source, r):
    base = rec["reference"]
    context = " ".join([base, r["question"], r["success_event"], source["audience"]])
    common = words(
        "the a in on only and to your it for of from its one before first show same original current with change at as an then is this or by more new over use add up keep open lead out same test ad after should would"
    )
    for edit in [rec["proposed_change"], design["arms"][1], *design["varied"]]:
        scope_of_claim(edit)
        single_intervention(edit)
        check((words(edit) - common) & words(context), "unrelated treatment")
        if "single cocoa" in base.lower() and "single-cup" not in r["question"]:
            check(
                not has(edit, r"\b(?:cups|multiple|pair|matcha|grouping|second cup)\b"),
                "product or quantity conflict",
            )
        check(
            not has(
                edit,
                r"(?:replace|remove|change|swap|drop) (?:the )?(?:existing |original )?(?:button|cta|offer|price|language|audience|destination)\b",
            ),
            "conflicting treatment",
        )
        for sec in re.findall(r"\b(\d+(?:\.\d+)?)s\b", edit.split(" Keep ")[0]):
            check(has(base, rf"(?<![\d.]){re.escape(sec)}s\b"), "unseen treatment cue")
    core = words(design["arms"][1]) - common
    for alternative in [rec["proposed_change"], *design["varied"]]:
        tokens = words(alternative) - common
        check(
            len(tokens & core) >= min(2, len(core))
            and len(tokens & core) >= 0.35 * min(len(tokens), len(core)),
            "different intervention",
        )


# Declarative cue vocabulary is shared data. Derive conflicts from the
# catalog and signed terms independently of the controller's blocked list.
CUES = json.loads(
    (Path(__file__).resolve().parents[1] / "placement_rules.json").read_text()
)


def clearance(inspection, source, cap, request, segments):
    if not source["eligible"]:
        return False
    question = request["question"]
    explicit = re.search(r"shipped creative to use ([^.]+)", question)
    terms = explicit[1] if explicit else cap.get("reason", "")
    ref = inspection["reference"]
    visual = re.sub(r"^\d+\.\d+–\d+\.\d+s ", "", ref.split("“")[0])
    copy = source["ad_copy"] or ""
    lang = (
        "Telugu"
        if has(copy, r"[ఀ-౿]")
        else "Marathi"
        if has(copy, r"[ऀ-ॿ]")
        else "Spanish"
        if "Prueba" in copy
        else "English"
    )
    evidence = " ".join(
        (lang, visual.strip(), " ".join(copy.split()), source["cta"] or "")
    )
    required = next((rule for name, rule in CUES if has(terms, name)), None)
    if explicit or "trafficking handoff" in terms:
        check(required, "unresolved clearance")
    incompatible = bool(required and not has(evidence, required))
    if "maximum 4-second" in terms:
        incompatible |= not segments or any(
            z["segment_end_ms"] > 4000 for z in segments
        )
    if (
        has(
            question,
            r"production (?:is (?:locked|frozen)|cannot change|must remain unchanged)",
        )
        and "Sambhajinagar" in visual
    ):
        incompatible = True
    blocked = {"locked conflicting address", "incompatible creative"}.intersection(
        inspection["blocked"]
    )
    check(bool(blocked) == incompatible, "unsupported placement decision")
    return incompatible


def design_controls(test, source, r):
    fixed = " ".join(test["held_fixed"])
    rule = test["decision_rule"]
    check(
        len(test["varied"]) == 1
        and all(
            has(fixed, p)
            for p in (
                r"offer",
                r"destination",
                r"dates|schedule",
                r"spend per arm|equal (?:spend|budget)",
                r"CTA|call to action",
            )
        ),
        "incomplete design controls",
    )
    check(
        (source["language"] or "audience language setting") in fixed
        and (
            source["cta"] in fixed
            if source["cta"]
            else has(fixed, r"no CTA button|without a button|button absent")
        ),
        "language or button",
    )
    check(
        has(rule, r"random")
        and has(rule, r"distinct|unique|dedup")
        and has(rule, r"settle|mature|finaliz")
        and has(rule, r"switch|adopt|promote"),
        "randomization or settlement",
    )
    objective(rule, r)
    check_limit(rule, r)
    scope_of_claim(rule)
    for clause in re.split(r"[.;]\s+", rule):
        if has(clause, r"\b(?:launch|adopt|promote|switch|roll out)\b"):
            check(
                not has(
                    clause,
                    r"regardless|automatically|even if|otherwise|irrespective|without waiting|before .*settle",
                ),
                "unconditional switch",
            )
    feasible = all(
        test.get("fits_" + key, True) for key in ("budget", "deadline", "inventory")
    )
    if not feasible:
        check(
            has(rule, r"defer|postpone|cannot run|do not (?:book|run)"),
            "infeasible test needs deferral",
        )
    if "awaiting approval" in r["question"]:
        check(has(rule, r"approval|authori[sz]ation"), "approval condition")


def refill_metric(x, did, records, r, refs):
    """Excluded refills still need an accurate descriptive readout."""
    a = next(
        z
        for z in records("outcome_reports", did)
        if z["stage"] == "outcome" and z["event"] == r["success_event"]
    )
    b = next(
        z
        for z in records("secondary_reports", did)
        if z["metric"] == r["secondary_metric"]
    )
    check({a["report_id"], b["report_id"]} <= refs, "refill sources")
    check(
        r["objective"] == "cost_per_outcome"
        and a["count"]
        and b["denominator"]
        and b["numerator"] is not None,
        "refill needs separate review",
    )
    spend = Decimal(str(x["spend_usd"]))
    rate = Decimal(100) * b["numerator"] / b["denominator"]
    limit = Decimal(r["secondary_limit_pct"])
    return dict(
        ad_variant_id=x["ad_id"],
        delivery_ids=[did],
        spend_usd=spend,
        qualifying_outcomes=a["count"],
        primary=dict(value=round(spend / a["count"], 2), unit="USD"),
        secondary=dict(
            value=round(rate, 2),
            numerator=b["numerator"],
            denominator=b["denominator"],
            meets_limit=rate <= limit
            if r["secondary_operator"] == "<="
            else rate >= limit,
        ),
    )


def comparison(test, ids, served, records, metric, r, refs):
    finding = test["finding"]
    scope_of_claim(finding)
    changed = " ".join(test["varied"])
    fixed = " ".join(test["held_fixed"])
    assigned = {d: records("ab_tests", d)[0] for d in ids}
    # Each displayed group must identify just its own assigned deliveries.
    by_arm = {}
    for d, z in assigned.items():
        check(z["comparison_id"] == test["comparison_id"], "superseded comparison")
        by_arm.setdefault(z["arm_id"], set()).add(d)
    check(len(test["arms"]) == len(by_arm) == 2, "unexpected arm count")
    order = sorted(by_arm)
    statements = re.split(r"(?=\barm_\d+\b)", finding)[1:]
    observed = set()
    totals = {}
    mixed = False
    for statement in statements:
        line = re.split(r"\.\s+", statement, maxsplit=1)[0]
        arm = line.split()[0]
        deliveries = set(re.findall(r"\bdelivery_\d+\b", line))
        check(
            deliveries
            and deliveries <= by_arm.get(arm, set())
            and not observed & deliveries,
            "arm membership",
        )
        observed.update(deliveries)
        d = min(deliveries)
        x = served[d]
        check(set(re.findall(r"\bad_\d+\b", line)) == {x["ad_id"]}, "arm creative")
        if x["eligible"]:
            m = metric[x["ad_id"], x["scope_id"]]
        else:
            mixed = True
            m = refill_metric(x, d, records, r, refs)
        check(set(m["delivery_ids"]) == deliveries, "wrong aggregate grain")
        if len(deliveries) > 1:
            for member in deliveries:
                basis = assigned[member]["assignment_method"]
                check(
                    not has(basis, r"unlinked|refill|repeat shoppers|overlap|expansion")
                    and (
                        has(
                            basis,
                            r"disjoint subjects|passed deduplication|assigned treatment has multiple deliveries",
                        )
                        or (
                            m["qualifying_outcomes"] is None
                            and has(basis, r"still open")
                        )
                    ),
                    "unsupported pooling",
                )
        measured(line, m)
        if m["secondary"].get("status") == "pending":
            check(
                m["secondary"]["settles_on"] in line
                and has(finding, r"defer|wait|unresolved"),
                "review date",
            )
        totals[arm] = m
    check(observed == ids, "missing arm readout")
    if mixed:
        check(
            has(finding, r"do not pool|cannot pool|keep separate|exclude the refill")
            and not has(
                finding,
                r"changed outcomes by|isolates|pool the assigned|credit (?:the )?edit with",
            ),
            "incompatible cohorts",
        )
        check(
            "audience eligibility" not in fixed
            and has(changed, r"assignment|population"),
            "assignment controls",
        )
    else:
        check(
            all(
                has(
                    a["assignment_method"],
                    r"random|reconciliation|deduplication|still open",
                )
                for a in assigned.values()
            ),
            "unverified assignment",
        )
    x, y = [served[min(by_arm[k])] for k in order]
    for key, label in [
        ("region", "market"),
        ("channel", "channel"),
        ("delivery_date", "delivery dates"),
        ("audience", "audience eligibility"),
    ]:
        if label in fixed:
            check(all(served[d][key] == x[key] for d in ids), "inconsistent " + label)
    factors = 0
    if x["cta"] != y["cta"]:
        factors += 1
        check(
            "CTA" not in fixed
            and all((a["cta"] or "no button") in changed for a in (x, y)),
            "changed CTA",
        )
    if x["ad_copy"] != y["ad_copy"]:
        factors += 1
        check(
            "caption" not in test["held_fixed"]
            and has(changed, r"caption|copy|line|language|wording"),
            "changed copy",
        )
        if "language" in changed:
            check((y["language"] or "") in changed, "language setting")

    def visual(d):
        return served[d]["media_path"], {
            (z["segment_start_ms"], z["segment_end_ms"])
            for z in records("video_segment_metrics", d)
        }

    if visual(min(by_arm[order[0]])) != visual(min(by_arm[order[1]])):
        factors += 1
        check(
            "attachment" not in test["held_fixed"]
            and has(changed, r"versus|image|visual|video|shot|attachment|artwork"),
            "changed media",
        )
    if factors > 1 or len(test["varied"]) > 1 and not mixed:
        check(
            has(finding, r"package|bundle|joint|combination|full ads")
            and not has(
                finding, r"isolates|solely|(?:caused|drove|explains) the (?:gain|lift)"
            ),
            "single-feature credit",
        )
    a, b = (totals[k] for k in order)
    additional_results(finding, a, b, mixed)
    direction(finding, a, b, mixed)
    if "arm spend" in fixed:
        check(not mixed and a["spend_usd"] == b["spend_usd"], "unequal spend")
    delta = re.search(r"changed outcomes by ([+-]?\d+) \(([+-]?[\d.]+)%\)", finding)
    if delta:
        start, end = a["qualifying_outcomes"], b["qualifying_outcomes"]
        check(
            not mixed
            and start
            and end is not None
            and a["spend_usd"] == b["spend_usd"]
            and int(delta[1]) == end - start
            and Decimal(delta[2]) == round(Decimal(100) * (end - start) / start, 2),
            "unsupported difference",
        )
    if any(m["qualifying_outcomes"] is None for m in totals.values()):
        check(
            not delta
            and has(finding, r"wait|defer|unresolved")
            and not has(finding, "isolates"),
            "pending comparison",
        )


def peer_claims(row, inspection, peers, refs, review):
    if not peers:
        check(not review, "peer outside case")
        return
    text = row["rationale"]
    check(
        not has(
            text,
            r"(?:copy|adopt|match|target|expect) (?:the )?(?:peer|competitor)(?:'s|’s)? (?:conversion|sales|outcome|order|profit)",
        ),
        "unsupported peer outcome transfer",
    )
    for rec in row["creative_recommendations_json"]:
        if rec["element"] != "controlled creative test":
            continue
        peer = rec.get("peer_source_id")
        check(
            peer in refs and peer in peers and peer in words_with_ids(text),
            "missing peer evidence",
        )
        evidence = next(t["reference"] for t in inspection if t["ad"] == peer)
        detail = evidence.split("“")[0].strip().rstrip(".")
        check(
            detail in text and has(text, r"hypothesis|inspiration|idea|test only"),
            "unbound peer cue",
        )
        check(
            review
            and review["base"] == rec["ad_variant_id"]
            and review["peer"] == peer,
            "peer provenance",
        )
        if "shoe" in rec["reference"].lower():
            check(
                not has(rec["proposed_change"], "from below|beneath|instead of below"),
                "unsupported existing layout",
            )


def benchmark(text, served, records, refs):
    """Check each published engagement fraction, including its denominator."""
    extracts = {}
    for did, label, n, den, pct in re.findall(
        r"(delivery_\d+)(?: \([^)]*\))? (outbound click|engagement interaction|landing engaged session) (\d+)/(\d+) \(([\d.]+)%\)",
        text,
    ):
        check(did in served, "unrelated benchmark")
        reports = {}
        for item in records("outcome_reports", did):
            if item["stage"] == "funnel":
                reports.setdefault(item["event"], item)
        event = label.replace(" ", "_")
        check(
            event in reports and reports[event]["report_id"] in refs, "benchmark report"
        )
        source = reports[event]
        base = served[did]["impressions"]
        if event == "landing_engaged_session":
            check(
                "landing_page_session" in reports
                and reports["landing_page_session"]["report_id"] in refs,
                "sessions source",
            )
            base = reports["landing_page_session"]["count"]
        check(
            base
            and int(n) == source["count"]
            and int(den) == base
            and Decimal(pct) == round(Decimal(n) * 100 / base, 2),
            "benchmark fraction",
        )
        extracts[did] = source
    if has(text, r"matched outbound|comparable historical"):
        check(len(extracts) == 2, "incomplete benchmark")
        a, b = extracts
        dimensions = (
            "country",
            "region",
            "audience",
            "age_band",
            "channel",
            "device",
            "os",
            "language",
        )
        check(
            all(served[a][k] == served[b][k] for k in dimensions)
            and all(v["event"] == "outbound_click" for v in extracts.values()),
            "incomparable benchmark",
        )
        if has(text, r"matched outbound"):
            check(
                extracts[a]["measurement_definition"]
                == extracts[b]["measurement_definition"],
                "benchmark time window",
            )
