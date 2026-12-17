"""Supplement a booking with the requested counterfactual or cohort arithmetic."""

import re
from math import ceil, floor
from fractions import Fraction
from planning import money


def diagnostics(r, options, chosen):
    q = r["question"].lower()
    limit = float(r["secondary_limit_pct"])
    active = [p for p in options if p["x"]["eligible"]]
    booked = [p for p, v in chosen]
    notes = []
    add = notes.append
    if "signed contribution terms" in q:
        add("Unit terms already include credits and returns. Deduct media once.")
    if "deck credits" in q:
        for p in active:
            x = p["x"]
            for z in x["funnel"]:
                if z["event"] == "planning_deck_credited_outcomes":
                    add(
                        f"The deck line on {x['delivery_id']} is attributed to the served {x['ad_id']}, using {p['metric']['qualifying_outcomes']} qualified results."
                    )
    if "at least" in q and "confirmed outcomes" in q:
        threshold = re.search(r"at least (\d+) confirmed", q)
        if threshold:
            add("Require " + threshold[1] + " settled outcomes before release.")
    if "additional spend" in q:
        for p in active:
            x = p["x"]
            if x["limit"].get("remaining_capacity") == 0:
                add(
                    f"{x['region']} has zero remaining operating capacity. Local approvals cannot transfer."
                )
    if "breakdown" in q:
        excluded = [p["x"] for p in options if not p["x"]["eligible"]]
        if excluded:
            alt = max(excluded, key=lambda x: x["out"].get("count") or 0)
            add(
                f"The {alt['region']} {alt['channel']} {alt['device']} {alt['os']} archive ({alt['delivery_id']}) is ineligible even with {alt['out'].get('count')} qualifying results."
            )
    if "only if" in q or "require at least" in q:
        for p in active:
            x = p["x"]
            if p["metric"]["primary"]["status"] == "pending":
                due = x["out"].get("settles_on")
                if due:
                    add(
                        f"{x['ad_id']} is due {due}, "
                        + ("after" if due > r["decision_deadline"] else "by")
                        + f" the {r['decision_deadline']} deadline."
                    )
    if "actual copy" in q or "wording on the live" in q:
        for p in booked:
            add(f"{p['x']['region']} uses “{p['art']['copy']}”")
    if "one cost-per" in q or "combined historical" in q:
        count = sum(p["metric"]["qualifying_outcomes"] for p in booked)
        spend = sum(p["metric"]["spend_usd"] for p in booked)
        num = sum(p["metric"]["secondary"]["numerator"] for p in booked)
        den = sum(p["metric"]["secondary"]["denominator"] for p in booked)
        if count and den:
            add(
                f"Together ${spend:g} bought {count} qualifying outcomes (${spend / count:.2f} each) with {num}/{den} reviewed events ({100 * num / den:.2f}%)."
            )
    if re.search("largest number of late|percentage-point gap|volume leader", q):
        lead = max(active, key=lambda p: p["metric"]["qualifying_outcomes"] or 0)
        z = lead["metric"]["secondary"]
        if z["value"] is not None:
            bound = Fraction(str(r["secondary_limit_pct"])) * z["denominator"] / 100
            requirement = (
                f"at most {floor(bound)}"
                if r["secondary_operator"] == "<="
                else f"at least {ceil(bound)}"
            )
            add(
                f"{lead['x']['ad_id']} is {abs(limit - z['value']):.2f} points from the limit. Require {requirement} of {z['denominator']}."
            )
    for p, v in chosen:
        x = p["x"]
        m = p["metric"]
        z = m["secondary"]
        label = x["ad_id"] + " in " + x["region"]
        if "per $100" in q:
            add(
                f"{label} delivered {100 * m['qualifying_outcomes'] / m['spend_usd']:.2f} per $100."
            )
        if "point cushion" in q:
            add(f"{label} has {limit - z['value']:.2f} percentage points of room.")
        if "attendance rates" in q:
            n = z["denominator"] - z["numerator"]
            add(
                f"{label} attendance was {n}/{z['denominator']} ({100 * n / z['denominator']:.2f}%)."
            )
        if (
            "one additional return" in q
            or "second substitution" in q
            or "currently verified projects" in q
        ):
            change = 1 if r["secondary_operator"] == "<=" else -1
            rate = 100 * (z["numerator"] + change) / z["denominator"]
            add(
                f"One adverse reclassification takes {label} to {rate:.2f}% and "
                + ("fails" if change * (rate - limit) > 0 else "passes")
                + " the check."
            )
        if "order were reversed" in q:
            unit = m["primary"]["net_unit_value_usd"]
            add(
                f"One reversal cuts {label} by ${unit:g} to ${m['primary']['value'] - unit:g}."
            )
        if "share" in q and "order starts" in q:
            d = next((t["count"] for t in x["funnel"] if "order" in t["event"]), 0)
            if d:
                add(
                    f"{label} converted {m['qualifying_outcomes']}/{d} starts ({100 * m['qualifying_outcomes'] / d:.2f}%)."
                )
        if "another dollar" in q or "expand" in q:
            total = sum(a for y, a in chosen if y["x"]["scope_id"] == x["scope_id"])
            room = min(p["scope_cap"] - total, p["ad_cap"] - v)
            if room > 0:
                add(f"{label} could absorb ${money(room):g} more.")
        if (
            "opening-shot" in q
            or "pickup-time selector" in q
            or "bring into the opening" in q
        ):
            segments = [s for s in x["segments"] if s["playbacks_at_start"]]
            if segments:

                def ctr(s):
                    return Fraction(s["cta_clicks"], s["playbacks_at_start"])

                best = max(segments, key=ctr)
                add(
                    f"CTA clicks per 100 starts rise from {float(ctr(segments[0])) * 100:.2f} at the opening to {float(ctr(best)) * 100:.2f} at {best['segment_start_ms'] / 1000:g}–{best['segment_end_ms'] / 1000:g}s. Test this cue on settled outcomes because later viewers are self-selected."
                )
    return notes
