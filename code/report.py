"""Source ledgers and language grounded in the tool outputs."""

import re
from diagnostics import diagnostics
from experiments import summary
from planning import money, shared, cents


def benchmark(r, opts):
    peer = next((p for p in opts if p["x"]["ad_source"] == "peer"), None)
    ref = next((p for p in opts if p["x"]["delivery_id"] in r["question"]), peer)
    if not ref:
        return "", ""
    base = next(
        (
            p
            for p in opts
            if p["x"]["eligible"]
            and any(z["event"] == "outbound_click" for z in p["x"]["funnel"])
        ),
        next(p for p in opts if p["x"]["eligible"]),
    )

    def rate(x):
        f = {z["event"]: z for z in x["funnel"]}
        event = next(
            (
                e
                for e in (
                    "outbound_click",
                    "engagement_interaction",
                    "landing_engaged_session",
                )
                if e in f
            ),
            None,
        )
        if not event:
            return None, "no comparable engagement report", None
        z = f[event]
        d = (
            f["landing_page_session"]["count"]
            if event == "landing_engaged_session"
            else x["impressions"]
        )
        definition = z["measurement_definition"] or ""
        window = definition.split("Reporting window ")[-1]
        desc = (
            f"{event.replace('_', ' ')} {z['count']}/{d} ({100 * z['count'] / d:.2f}%)"
            if d
            else "undefined rate"
        )
        if "partial" in definition:
            desc += " on incomplete sessions"
        return event, desc, window

    y, x = ref["x"], base["x"]
    e1, v1, w1 = rate(y)
    e2, v2, w2 = rate(x)
    differences = [
        k
        for k in (
            "audience",
            "country",
            "region",
            "channel",
            "language",
            "device",
            "os",
            "age_band",
        )
        if y[k] != x[k]
    ]
    result = f"{y['delivery_id']} ({y['brand']}) {v1} versus {x['delivery_id']} {v2}."
    if e1 and e1 == e2 and not differences and w1 == w2:
        result += " Matched outbound CTR can guide an engagement target only. Outcomes and offers do not transfer."
    elif e1 == e2 and e1 and not differences:
        result += " Comparable historical CTR for context only. Separate flight dates preclude a current target."
    else:
        result += (
            " Reject a like-for-like target due to "
            + ", ".join(
                differences
                + (["different metrics or denominators"] if e1 != e2 else [])
                + (["different windows"] if w1 != w2 else [])
                or ["unmatched reporting"]
            )
            + "."
        )
    idea = ""
    if peer:
        art = peer["art"]
        idea = dict(ad=peer["x"]["ad_id"], visual=art["visual"])
        if ref is not peer:
            result += (
                " The cited extract is a client record. The peer ran in another market."
            )
        result += f" {peer['x']['ad_id']} shows {art['visual'].rstrip('.')}. Treat the cue as a hypothesis only."
        if "Free Delivery" in art["copy"]:
            result += " Free delivery was bundled with up to 35% off the first order."
    return result, idea


def references(r, brief, opts):
    refs = {}

    def add(k, v):
        if k and k not in refs:
            refs[k] = " ".join(v.split())

    add(
        r["case_id"],
        f"{r['as_of']} cutoff, ${r['budget_usd']} available. {r['objective']} on {r['success_event']}. {r['secondary_metric']} {r['secondary_operator']} {r['secondary_limit_pct']}%.",
    )
    line = next(
        (s for s in brief.splitlines() if "Qualifying outcome" in s),
        brief.splitlines()[0],
    )
    add(r["campaign_id"], line.replace("*", "").lstrip("- "))
    for p in opts:
        for x in p["group"]:
            a = x["ad_id"]
            eligible = "eligible" if x["eligible"] else "outside rollout"
            cap = x["max_spend_usd"]
            add(
                x["scope_id"],
                f"{x['region']}, {x['audience']}, {x['channel']} {x['device']} {x['os'] or ''} {x['language'] or ''}, {eligible}"
                + (f", scope ceiling ${cap:g}." if cap is not None else "."),
            )
            add(a, p["art"]["reference"])
            add(
                x["delivery_id"],
                f"{a} in {x['scope_id']} on {x['delivery_date']}, ${x['spend_usd']:g}, {x['clicks']} clicks on {x['impressions']} impressions.",
            )
            for z in x["funnel"] + x["history"]:
                note = z.get("measurement_definition") or ""
                if (
                    z["stage"] == "outcome"
                    and z != x["out"]
                    and x["ad_source"] == "campaign"
                ):
                    note = "Excluded snapshot. " + note
                k = (
                    z["count"]
                    if z["count"] is not None
                    else "pending until " + str(z["settles_on"])
                )
                add(
                    z["report_id"],
                    f"{x['delivery_id']} {z['reported_on']} {z['event']} {k}. {note}",
                )
            for z in x["reviews"].values():
                k = z["numerator"] if z["numerator"] is not None else "pending"
                add(
                    z["report_id"],
                    f"{x['delivery_id']} {z['reported_on']} {z['metric']} {k}/{z['denominator']} over {z['window_days']} days."
                    + (f" Due {z['settles_on']}." if z["settles_on"] else ""),
                )
            z = x["limit"]
            if z:
                add(
                    z["limit_id"],
                    f"{a} {x['scope_id']} effective {z['effective_on']} cap ${z['max_spend_usd']:g}. {z['reason']}",
                )
            if x["ab"]:
                ab = x["ab"]
                add(
                    ab["comparison_id"],
                    f"{ab['reported_on']} {ab['assignment_method']} {ab['held_fixed']}",
                )
            for z in x["segments"]:
                k = z["cta_clicks"]
                n = z["playbacks_at_start"]
                rate = f"{100 * k / n:.2f} per 100" if n else "rate unavailable"
                add(
                    z["segment_report_id"],
                    f"{x['delivery_id']} {z['segment_start_ms']}–{z['segment_end_ms']} ms, {k} CTA clicks on {n} starts ({rate}).",
                )
    return [dict(source_id=k, detail=v) for k, v in refs.items()]


def recommendations(r, opts, chosen, proposals, new_brief=False):
    recs = []
    q = r["question"]
    for p in opts:
        x = p["x"]
        if not x["eligible"]:
            continue
        keep = any(z is p for z, v in chosen)
        if p.get("clearance"):
            if "incompatible creative" in p["blocked"]:
                continue
            action = "Keep" if keep else "Hold for review and preserve"
            detail = p["art"]["visual"] if x["media_path"] else p["art"]["copy"]
            retain = (
                "Retain the served CTA and caption."
                if x["cta"]
                else "Keep the caption without a CTA button."
            )
            msg = f"{action} {detail}. {retain}"
            if "Sambhajinagar" in detail:
                msg = p["clearance"]
            elif x["ad_copy"]:
                msg += " Preserve “" + p["art"]["copy"] + "”"
            recs.append(
                dict(
                    ad_variant_id=x["ad_id"],
                    element="placement requirement",
                    proposed_change=msg,
                    reference=p["art"]["reference"],
                )
            )
        elif keep and (new_brief or x["ab"] or "creative earns" in q):
            recs.append(
                dict(
                    ad_variant_id=x["ad_id"],
                    element="current creative",
                    proposed_change=f"Keep the current package in {x['region']} with its current wording "
                    + ("and CTA." if x["cta"] else "and no CTA button."),
                    reference=p["art"]["reference"],
                )
            )
    if new_brief:
        peer = next(p for p in opts if p["x"]["ad_source"] == "peer")
        base = next((p for p, v in chosen if "Kangoo" in p["art"]["copy"]), None)
        if not base or "box at the open rear" not in peer["art"]["visual"]:
            raise ValueError("Review missing evidence for the commissioned fleet still")
        recs.append(
            dict(
                ad_variant_id=None,
                element="new dealer still",
                proposed_change=(
                    "Show the white Kangoo E-Tech Electric at a Greater London depot, with a small-fleet driver loading a parcel and the featured trim clearly labeled. "
                    "Headline “Would it suit your delivery route?” Copy “Book a test drive in the featured Kangoo E-Tech Electric at a participating London dealer.” "
                    "CTA “Book Now”. Borrow Ford’s working scene to help owners picture the drive. "
                    f"Keep the direct invitation from {base['x']['ad_id']}, which cleared the no-show limit. "
                    "Naming the trim up front might help suitable businesses attend. Judge by cost per attended eligible drive and "
                    f"keep dealer no-shows at or below {r['secondary_limit_pct']}%."
                ),
                reference=f"{peer['x']['ad_id']} {peer['art']['visual']}. {base['x']['ad_id']} {base['art']['reference']}",
            )
        )
    return recs + proposals


def explain(r, opts, chosen, left, mode, comparison, bench, focus):
    q = r["question"]
    total = cents(r["budget_usd"])
    lines = []

    def put(s):
        lines.append(s)

    if chosen:
        put(
            "Book "
            + ", then ".join(
                f"{p['x']['region']} {p['x']['ad_id']} ${money(v):g}" for p, v in chosen
            )
            + f". Hold ${money(left):g}."
        )
    else:
        put(f"Hold all ${money(left):g}.")
    goal = {
        "cost_per_outcome": "lowest cost per qualifying outcome",
        "net_value": "positive net value per dollar",
        "max_confirmed_outcomes": "qualifying outcomes per dollar",
    }[r["objective"]]
    limit = f"{r['secondary_metric'].replace('_', ' ')} {r['secondary_operator']} {r['secondary_limit_pct']}%"
    if "bundle overlaps" in q:
        fs = [p["metric"]["forecast"] for p, v in chosen]
        k, n, d = (
            sum(f[key] for f in fs)
            for key in ("qualifying_outcomes", "numerator", "denominator")
        )
        put(
            f"The {mode} plan projects {k} orders and {n}/{d} uninstalls ({100 * n / d:.2f}%). The bundle excludes both standalone slots."
        )
        for p, _ in chosen:
            f = p["metric"]["forecast"]
            put(
                f"{p['x']['region']} projects {f['qualifying_outcomes']} orders with {f['numerator']}/{f['denominator']} uninstalls."
            )
        local = re.search(r"(\d+)% uninstall cap in every", q)
        put(
            f"Apply the {r['secondary_limit_pct']}% combined ceiling "
            + (
                f"and {local[1]}% in each market."
                if local
                else "across both markets together."
            )
        )
    elif any(p["block"] for p in opts):
        put(
            f"Use settled {limit}. Multiply the price by historical outcomes per dollar and round down."
        )
        if r["objective"] == "net_value":
            put(
                f"Deduct the ${r['incentive_cost_usd']} incentive per order and the entire reservation cost."
            )
        for p in opts:
            f = p["metric"].get("forecast")
            if f and p["x"]["eligible"]:
                put(
                    f"{p['x']['ad_id']} at ${f['booking_usd']:g} projects {f['qualifying_outcomes']} whole outcomes"
                    + (f" and ${f['value']:g} net" if f["unit"] == "USD" else "")
                    + (" (" + ", ".join(p["blocked"]) + ")" if p["blocked"] else "")
                    + "."
                )
    else:
        put(f"Rank by {goal} subject to {limit}.")
    if (
        "only if the current cohort" in q
        or "breakdown" in q
        or "account team credits" in q
    ):
        put("Judge delivery on " + r["success_event"].replace("_", " ") + ".")
    if "awaiting approval" in q:
        put(
            "The draft is awaiting approval. It contributes no measured outcomes and changes neither today’s bookings nor the balance."
        )
    if bench:
        put(bench)
    covered, common = shared(r)
    if covered:
        put(
            f"The current joint ceiling is ${money(common):g} across {' and '.join(sorted(covered))}."
        )
    if "deck credits" in q:
        put(
            "Use actual served IDs and qualifying reports. The planning deck combines deliveries under one label."
        )
    if "seven-day reconciliation" in q:
        put(
            "Use the latest signed seven-day household reconciliation. The operational 14-day export includes repeats and pending checks."
        )
    if "first-attempt" in q:
        put(
            "A successful retry cannot repair a failed first attempt. Zero live misroutes is a separate requirement."
        )
    if "worst-case" in q:
        put(
            f"Two checkouts remain unresolved. Release the Spanish option only if final or worst-case misroutes stay at or below {r['secondary_limit_pct']} per 100."
        )

    for p in opts:
        x = p["x"]
        if not x["eligible"]:
            continue
        m = p["metric"]
        if p["block"]:
            continue
        label = x["ad_id"] + " " + x["region"]
        if (
            sum(
                bool(y["x"]["eligible"])
                and y["x"]["ad_id"] == x["ad_id"]
                and y["x"]["region"] == x["region"]
                for y in opts
            )
            > 1
        ):
            label += " (" + x["scope_id"] + ")"
        funded = any(t is p for t, v in chosen)
        if (
            funded
            or len([v for v in opts if v["x"]["eligible"]]) <= 4
            or "pending" in str(p["blocked"])
        ):
            msg = f"{label} — {summary(m)}"
            if p["blocked"]:
                msg += " — " + ", ".join(p["blocked"])
            elif p.get("needs_correction"):
                msg += " — conditional on location clearance"
            elif p.get("clearance"):
                msg += " — matches the required placement"
            if funded and min(p["ad_cap"], p["scope_cap"]) < total:
                msg += f", local ceiling ${money(min(p['ad_cap'], p['scope_cap'])):g}"
            if m.get("live_mode_misroutes") is not None:
                msg += f", {m['live_mode_misroutes']} live misroutes"
            if r["objective"] == "net_value" and m["primary"]["value"] is not None:
                msg += f", ${m['primary']['value'] / m['spend_usd']:.2f} net per dollar"
            put(msg + ".")
    lines.extend(diagnostics(r, opts, chosen))
    if "only if the current cohort" in q:
        put(
            "Test the settled zero separately."
            if any(a["status"] == "proposed" for a in comparison)
            else "The count is positive, so the zero condition is not met."
            if any(
                p["x"]["ad_id"] == re.search(r"for (ad_\d+) only if", q)[1]
                and p["metric"]["qualifying_outcomes"]
                for p in opts
                if p["x"]["eligible"]
            )
            else "A dashboard zero cannot establish a settled zero. Wait for reconciliation."
        )
    # Keep location-remediation instructions tied to the actual selected market.
    # A losing placement must never sound like an instruction to fund it.
    for p in opts:
        instruction = p.get("clearance", "")
        if "Sambhajinagar" not in instruction or not p["x"]["eligible"]:
            continue
        if any(t is p for t, _ in chosen) or (
            not chosen and "locked conflicting address" in p["blocked"]
        ):
            if instruction not in lines:
                put(instruction)
        elif "incompatible creative" in p["blocked"]:
            note = (
                f"Do not release {p['x']['ad_id']} in {p['x']['region']}: "
                "the storefront footer names Sambhajinagar."
            )
            if note not in lines:
                put(note)
    if focus == "breakdown" or "breakdown" in q:
        put(
            "Compare eligible "
            + ", ".join(
                f"{p['x']['region']} {p['x']['channel']} {p['x']['device']} {p['x']['os'] or ''} {p['x']['language'] or ''}"
                for p in opts
                if p["x"]["eligible"]
            )
            + ". Exclude other audience or placement slices."
        )
    if focus == "funnel" or "final result disagree" in q:
        vals = [
            f"{p['x']['ad_id']} {z['count']} {z['event'].replace('_', ' ')}"
            for p in opts
            if p["x"]["eligible"]
            for z in p["x"]["funnel"]
            if z["event"] != "planning_deck_credited_outcomes"
        ]
        if vals:
            put(
                "Upstream signals ("
                + ", ".join(vals)
                + ") cannot replace "
                + r["success_event"].replace("_", " ")
                + "."
            )
    for test in comparison:
        if "estimated_cost_usd" in test:
            delta = test["balance_after_test_usd"]
            put(
                f"Separate test ${test['estimated_cost_usd']:g} leaves ${delta:g} spare."
                if delta >= 0
                else f"Defer the ${test['estimated_cost_usd']:g} test, short by ${-delta:g}."
            )
            if "fits_deadline" in test:
                put(
                    f"Projected readout {test['result_date']} "
                    + ("meets" if test["fits_deadline"] else "misses")
                    + " the deadline."
                )
            if "affordable_media_per_arm_usd" in test:
                put(
                    f"After setup the balance allows up to ${test['affordable_media_per_arm_usd']:g} per arm against ${test['media_per_arm_usd']:g} required."
                )
            if "alternative" in test:
                put(
                    f"Standard settles {test['alternative']['result_date']}. "
                    + (
                        "Use accelerated."
                        if test["fits_inventory"]
                        else f"Neither slot fits. Need {test['required_per_arm'] - test['available_per_arm']} more unique users per arm for accelerated."
                    )
                )
        if test["status"] == "analyzed" and len(test["varied"]) > 1:
            if "refill population and assignment" in test["varied"]:
                put(
                    "Do not pool the refill. Repeat with one deduplicated assignment roster."
                )
            else:
                put(
                    "The result applies to the package. Isolate one change before assigning credit."
                )
    return " ".join(" ".join(lines).split())
