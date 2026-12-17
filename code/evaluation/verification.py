"""Bounded English checks against independently reconstructed records.

Keep these separate from the controller. A recognized contradiction fails the
audit. Lack of repeated prose alone need not imply a missing deliverable.
"""

from decimal import Decimal
import re

from evaluation.claims import check, has, words, direction, NUMBER, CASH


def overlap(detail, evidence):
    ignore = words(
        "this from with for the and that they into only before after use was are"
    )
    return {
        w
        for w in words(detail) & words(evidence) - ignore
        if len(w) >= 3 and not w.isdigit()
    }


def source_notes(row, r, brief, served, records, caps, inspection):
    """Bind each citation to its own type, identifiers and reported quantities."""
    facts = {}

    def bind(key, kind, *fields):
        facts.setdefault(key, (kind, []))[1].extend(
            str(f) for f in fields if f is not None
        )

    bind(
        r["case_id"],
        "request",
        r["as_of"],
        r["objective"],
        r["budget_usd"],
        r["success_event"],
        r["secondary_metric"],
        r["secondary_limit_pct"],
        "budget cutoff",
    )
    bind(r["campaign_id"], "brief", brief)
    for z in inspection:
        bind(z["ad"], "creative", z["reference"])
    for did, x in served.items():
        bind(
            x["scope_id"],
            "scope",
            x["region"],
            x["channel"],
            x["audience"],
            x["language"],
            x["device"],
            x["os"],
            x["max_spend_usd"],
            "eligible" if x["eligible"] else "outside rollout",
        )
        bind(
            did,
            "delivery",
            x["scope_id"],
            x["ad_id"],
            x["delivery_date"],
            x["impressions"],
            x["clicks"],
            x["spend_usd"],
        )
        for table, key in [
            ("ab_tests", "comparison_id"),
            ("outcome_reports", "report_id"),
            ("secondary_reports", "report_id"),
            ("video_segment_metrics", "segment_report_id"),
        ]:
            for z in records(table, did):
                bind(z[key], table, *z.values())
                if table == "video_segment_metrics" and z["playbacks_at_start"]:
                    bind(
                        z[key],
                        table,
                        100,
                        f"{100 * z['cta_clicks'] / z['playbacks_at_start']:.2f}",
                    )
    for z in caps.values():
        if z:
            bind(z["limit_id"], "limit", *z.values())

    for ref in row["evidence_refs_json"]:
        key, detail = ref["source_id"], ref["detail"].strip()
        kind, fields = facts[key]
        evidence = " ".join(fields)
        anchors = overlap(detail, evidence)
        ids = set(re.findall(r"\b(?:ad|scope|delivery|campaign|case)_\d+\b", detail))
        check(
            ids <= set(re.findall(r"\w+", evidence)) | {key},
            "foreign identifier in source note",
        )
        check(anchors or ids, "unrelated source note")
        # In particular, a request defines conditions. It cannot itself report
        # a winner or the result of a placement's compliance review.
        for clause in re.split(r"(?<=[.!?])\s+|;\s*", detail):
            if (
                has(
                    clause,
                    r"\b(?:passed|failed|won|lost|outperformed|guarantee\w*|cleared|rejected|approved)\b",
                )
                and clause not in evidence
            ):
                check(
                    overlap(clause, evidence)
                    and not has(
                        clause,
                        r"\b(?:arm|treatment|challenger|incumbent|control|ad_\d+)\b.{0,25}\b(?:failed|passed|cleared|won|lost|outperformed)\b",
                    ),
                    "unsupported verdict in source note",
                )
        if kind == "request":
            check(
                all(
                    Decimal(v) == Decimal(r["budget_usd"])
                    for v in re.findall(CASH, detail)
                ),
                "request budget note",
            )
            check(
                all(
                    d == r["as_of"] or d == r["decision_deadline"]
                    for d in re.findall(r"\d{4}-\d\d-\d\d", detail)
                ),
                "request date note",
            )
            check(
                all(
                    Decimal(v) == Decimal(r["secondary_limit_pct"])
                    for v in re.findall(rf"({NUMBER})%", detail)
                ),
                "request limit note",
            )
            for op in re.findall(r"<=|>=|≤|≥", detail):
                check(
                    (op in ("<=", "≤")) == (r["secondary_operator"] == "<="),
                    "request operator note",
                )
        if kind == "delivery":
            d = served[key]
            check(
                all(
                    Decimal(v) == Decimal(str(d["spend_usd"]))
                    for v in re.findall(CASH, detail)
                ),
                "delivery spend note",
            )
            for col in ("clicks", "impressions"):
                check(
                    all(
                        int(v) == d[col]
                        for v in re.findall(rf"(\d+) {col}", detail, re.I)
                    ),
                    "delivery volume note",
                )
        if kind == "scope":
            x = next(x for x in served.values() if x["scope_id"] == key)
            if has(detail, r"outside rollout|ineligible|not eligible"):
                check(not x["eligible"], "scope eligibility note")
            elif has(detail, r"\beligible\b"):
                check(x["eligible"], "scope eligibility note")
        if kind in ("secondary_reports", "outcome_reports"):
            report = next(
                z for did in served for z in records(kind, did) if z["report_id"] == key
            )
            if kind == "secondary_reports":
                for n, d in re.findall(r"(pending|\d+)\s*/\s*(\d+)", detail):
                    check(
                        (None if n == "pending" else int(n)) == report["numerator"]
                        and int(d) == report["denominator"],
                        "secondary fraction note",
                    )
            else:
                n = has(
                    detail,
                    rf"\b{re.escape(report['event'])}\s*(?:=|:)?\s*(pending|\d+)\b",
                )
                if n:
                    check(
                        (None if n[1] == "pending" else int(n[1])) == report["count"],
                        "outcome note",
                    )
            dates = re.findall(r"\d{4}-\d\d-\d\d", detail)
            check(all(date in evidence for date in dates), "unsupported report date")


def funding(text, funded, locations):
    """A later instruction can contradict the opening, even without dollar amounts."""
    for key, x in locations.items():
        for name in (key[0], x["region"], key[1]):
            if not name:
                continue
            match = rf"\b{re.escape(name)}\b"
            active = [k for k in funded if name in (*k, locations[k]["region"])]
            for clause in re.split(r"(?<=[.!?])\s+|[;\n]", text):
                if not has(clause, match):
                    continue
                if has(
                    clause,
                    r"\b(?:if|unless|would|could|do not cancel|do not move|do not shift)\b",
                ):
                    continue
                drop = rf"\b(?:cancel|drop|abandon|remove|scrap|defund|skip|do not fund|do not book|withdraw from|pull out of)\s+(?:the |today.s |all |our |booking (?:for|in) |spend (?:on|in) )*{match}"
                exclusive = rf"(?:\b(?:all|entire|whole|full|100% of the) (?:the |available |our |remaining )?(?:budget|spend|funds|allocation)\b|\bevery dollar\b)\s+(?:goes? |should go )?(?:to|in|on|into|for) (?:the )?{match}|\b(?:fund|book|use|back) (?:only |exclusively ){match}"
                if has(clause, drop):
                    check(not active, "withdrawal of funded placement")
                if has(clause, exclusive):
                    check(
                        active and len(active) == len(funded),
                        "exclusive funding conflicts with allocation",
                    )
                amount = has(
                    clause,
                    rf"\b(?:put|allocate|spend|send|assign|move|book|commit)\s+{CASH}\s+(?:to|in|on|into|for) (?:the )?{match}",
                )
                if amount:
                    check(
                        Decimal(amount[1]) == sum(funded[k] for k in active),
                        "conflicting allocation instruction",
                    )


def assignment(design):
    # Stratification is fine if both arms receive randomized subjects in each stratum.
    for text in [
        design["decision_rule"],
        *design["held_fixed"],
        *design["arms"],
        *design["varied"],
    ]:
        for clause in re.split(r"(?<=[.!?])\s+|;\s*", text):
            if has(
                clause,
                r"\b(?:never|do not|avoid|prohibit|without) (?:assign|route|send|restrict|put|split|give)",
            ):
                continue
            arm = r"(?:the )?(?:treatment|control|challenger|incumbent|arm [ab12])\b"
            # Two distinct routing directives, or exclusive targeting of a single arm.
            routes = re.findall(
                rf"\b(?:to|into|in|for|receive|see|get|join|enter|become) {arm}",
                clause,
                re.I,
            )
            directed = has(
                clause,
                rf"\b(?:assign|route|send|give|show|put|reserve|target|limit|restrict|place)\b.{{0,65}}\b{arm}",
            )
            differential = has(
                clause,
                rf"\b{arm}.{{0,35}}\b(?:only|exclusively|gets?|receives?|targets?|restricted to|limited to)\b",
            )
            if has(clause, r"\b(?:random\w*|stratif\w*)\b") and has(
                clause, r"both arms|within each|each stratum|each group|equally between"
            ):
                continue
            check(
                not (
                    len(routes) >= 2
                    or (directed or differential)
                    and has(
                        clause,
                        r"\b(?:only|exclusively|returning|new|repeat|existing|loyal|customers?|buyers?|users?|visitors?|shoppers?|audiences?|accounts?|subscribers?)\b",
                    )
                ),
                "arm-specific audience assignment",
            )
            check(
                not has(
                    clause,
                    r"\b(?:non[- ]?random\w*|without random\w*|not random\w*|by (?:purchase history|customer type|device|region|age|loyalty))\b",
                ),
                "nonrandom assignment",
            )


def commissioned_brief(row, r, inspection, served, funded):
    """For a commissioned asset require a usable concept beyond today's placements."""
    new = [
        z for z in row["creative_recommendations_json"] if z["ad_variant_id"] is None
    ]
    q = r["question"]
    commission = has(
        q,
        r"\b(?:brief for|create|make|design|write|commission|produce)\s+(?:(?:an?|one|the|our|us) )?\b(?:new|original) (?:still|image|creative|video|ad)\b",
    )
    if not commission:
        return
    check(len(new) == 1, "missing commissioned creative")
    rec = new[0]
    idea = rec["proposed_change"]
    ref = rec["reference"]
    sources = {x["ad_id"]: x for x in served.values()}
    refs = {x["ad"]: x["reference"] for x in inspection}
    clients = [sources[a] for a, _ in funded]
    peers = [x for a, x in sources.items() if x["ad_source"] == "peer" and a in ref]
    check(clients and peers, "brief lacks client or peer source")
    # Product terms shared by the question, qualifying event and client copy.
    common = (
        words(q)
        & words(r["success_event"])
        & words(" ".join(x["ad_copy"] for x in clients))
    )
    product = common - words(
        "one eligible attended featured electric paid confirmed order first retained fulfilled test drive"
    )
    check(product & words(idea), "brief unrelated to client product")
    check(
        any(len(overlap(ref, refs[x["ad_id"]].split("“")[0])) >= 2 for x in peers),
        "uncited peer cue",
    )
    check(
        any(
            x["ad_id"] in idea + " " + ref or len(overlap(idea, x["ad_copy"])) >= 3
            for x in clients
        ),
        "unlinked client evidence",
    )
    check(
        has(
            idea,
            r"\b(show|picture|photograph|depict|frame|illustrate|feature|image|still|scene|visual|photo|foreground|background)\b",
        )
        and has(idea, r"headline|copy|caption|slogan|[“\"‘].+?[”\"’]"),
        "missing scene or copy",
    )
    check(
        any(not x["cta"] or x["cta"].lower() in idea.lower() for x in clients)
        or has(
            idea,
            r"call to action|\bcta\b|\b(?:book|reserve|schedule|arrange) (?:your |a )?(?:dealer )?(?:visit|drive|test drive)",
        ),
        "missing creative action",
    )
    if "test drive" in q.lower():
        check(
            has(idea, r"test[- ]drive|drive (?:the|a|your)")
            and has(idea, r"fleet|business|work|dealer|commercial"),
            "wrong conversion goal",
        )
    check(
        has(
            idea, r"\b(?:may|might|could|aims?|intend\w*|hypothesis|try|test whether)\b"
        ),
        "unqualified creative benefit",
    )
    check(
        has(idea, r"borrow|inspir|adapt|like |echo|draw|peer|cue|motif")
        or any(x["brand"].lower() in idea.lower() for x in peers),
        "missing creative link",
    )
    check(
        not has(
            idea,
            r"\b(?:claim|offer|get|save|receive|enjoy|include)\b.{0,20}(?:[$£€]\s*\d|\d+%|grant|discount)",
        ),
        "unsupported incentive",
    )


def obligations(row, r, served, records, metric, funded, incompatible, inspection):
    """Infer required outputs from source evidence, without trusting decision tags."""
    q = r["question"]
    designs = [z for z in row["comparisons_json"] if z["status"] == "proposed"]
    creatives = row["creative_recommendations_json"]
    check(len(designs) <= 1, "multiple designs for one question")
    commissioned_brief(row, r, inspection, served, funded)
    peer = has(q, r"idea from (?:the )?peer|peer creative")
    if peer:
        check(
            len(designs) == 1 and any(z.get("peer_source_id") for z in creatives),
            "missing peer treatment",
        )
        check(
            has(row["rationale"], r"\b(?:could|might|may|hypothesi[sz]e)\b"),
            "missing peer hypothesis",
        )
    if has(
        q,
        r"what exactly should we keep|what should stay|what to preserve|what must be displayed|what exact cue|should stay visible",
    ):
        applicable = set(funded) or (set(metric) - incompatible)
        check(
            any(
                any(
                    z["ad_variant_id"] == a
                    and has(
                        z["proposed_change"],
                        r"retain|keep|preserve|crop|display|top \d+%",
                    )
                    for z in creatives
                )
                for a, s in applicable
            ),
            "missing placement instruction",
        )
    if has(q, r"shipped creative to use") and any(
        "Sambhajinagar" in z["reference"]
        and "Panchvati" in z["reference"]
        and (z["ad"], z["scope"]) in funded
        for z in inspection
    ):
        check(
            has(row["rationale"], r"clearance|approval|sign-off")
            and designs
            and has(designs[0]["decision_rule"], r"cleared|approval|clearance"),
            "missing artwork remedy",
        )
    if has(
        q,
        r"\b(?:rollout-ready|draft creative question|shipped creative to use|separate test slot|"
        r"single opening edit|testable sentence|later test|wording change|propose (?:one|a) (?:follow-up|test|way))\b",
    ) and not has(q, r"if (?:needed|necessary)|only (?:if|when)"):
        check(len(designs) == 1, "unanswered design request")
    assigned = {}
    mixed = False
    for did, x in served.items():
        ab = records("ab_tests", did)
        if not ab:
            continue
        if not x["eligible"]:
            mixed = True
        else:
            assigned[ab[0]["arm_id"]] = metric[x["ad_id"], x["scope_id"]]
    if len(assigned) != 2:
        return
    a, b = [assigned[k] for k in sorted(assigned)]
    if mixed:
        check(
            designs and a["ad_variant_id"] in designs[0]["arms"][0],
            "missing controlled rerun",
        )
        rule = designs[0]["decision_rule"]
        check(
            has(rule, r"roster|panel|cohort")
            and has(rule, r"one key|deduplicat|one assignment|unique (?:id|key)"),
            "unresolved assignment flaw",
        )
        return

    direction(row["rationale"], a, b, False)
    if not has(
        q,
        r"if needed|if necessary|if the evidence is inconclusive|any rerun|need a different assignment|what to wait for",
    ):
        return
    if any(
        m["qualifying_outcomes"] is None or m["secondary"]["meets_limit"] is None
        for m in (a, b)
    ):
        check(
            not designs
            and has(str(row["comparisons_json"]), r"wait|defer|pending|unresolved"),
            "premature experiment",
        )
        return
    if (
        "return" in r["secondary_metric"]
        and has(q, r"\b(?:sizes?|fit)\b")
        and r["objective"] == "cost_per_outcome"
    ):
        better = b["qualifying_outcomes"] * Decimal(str(a["spend_usd"])) > a[
            "qualifying_outcomes"
        ] * Decimal(str(b["spend_usd"]))
        remedy = (
            better
            and not b["secondary"]["meets_limit"]
            and a["secondary"]["meets_limit"]
        )
        if remedy:
            check(
                designs
                and a["ad_variant_id"] in designs[0]["arms"][0]
                and (a["ad_variant_id"], a["scope"]["scope_id"]) in funded,
                "missing deployable control for quality repair",
            )
            check(
                has(designs[0]["arms"][1], r"\b(?:sizes?|sizing|fits?|fitting)\b")
                and has(row["rationale"], r"\b(?:could|might|may|hypothesis)\b"),
                "unsupported return remedy",
            )
    # A nominal rerun that already starts with the exact treatment has no contrast.
    for test in designs:
        new = re.search(r"(?:lead|open|start) with “(.+?)”", test["arms"][1], re.I)
        if new:
            for x in served.values():
                if x["ad_id"] in test["arms"][0]:
                    check(
                        not (x["ad_copy"] or "").startswith(new[1]),
                        "unchanged treatment",
                    )


def explanation_warning(row, funded):
    """Surface weak support for manual review without requiring repeated numbers."""
    text = row["rationale"]
    if len(funded) > 1 and not has(
        text,
        r"\d+ qualifying|\d+ whole|\d+ orders|because|ceiling|\bcap\b|cheaper|better|more efficient|highest|binding|next best",
    ):
        return " Review why the split is supported. The rationale leaves placement comparisons to the metrics."
    return ""
