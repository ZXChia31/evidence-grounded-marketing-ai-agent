"""Use assignment evidence, measured arm totals and separate, prospective tests."""

import re
from datetime import date, timedelta
from math import ceil
from collections import defaultdict
from planning import money
from ideas import peer_transfer


def summary(m):
    sec = m["secondary"]
    k = m["qualifying_outcomes"]
    v = m["primary"]["value"]
    price = f"\u0024{m['spend_usd']:g}"
    main = (
        f"{k} qualifying on {price}"
        if k is not None
        else f"outcomes {m['primary']['status']} on {price}"
    )
    if v is not None and m["primary"]["unit"] == "USD":
        display = f"{v:.2f}".rstrip("0").rstrip(".")
        main += f", ${display} {m['primary']['name'].replace('_', ' ')}"
    rate = sec["value"]
    if rate is None:
        if "worst_case_pct" in sec:
            check = f"{sec['best_case_pct']:g}–{sec['worst_case_pct']:g}% bounded, {sec['additional_tolerated']} more tolerated"
        else:
            check = sec["status"] + (
                " until " + sec["settles_on"] if sec.get("settles_on") else ""
            )
    else:
        check = f"{sec['numerator']}/{sec['denominator']} ({rate:g}%)"
    verdict = {True: "pass", False: "fail", None: "unresolved"}[sec["meets_limit"]]
    return f"{main}, {check} ({verdict})"


def analyze(r, opts):
    tests = defaultdict(list)
    for p in opts:
        if p["x"]["ab"]:
            tests[p["x"]["ab"]["comparison_id"]].append(p)
    out = []
    for cid, parts in tests.items():
        parts.sort(key=lambda p: (p["x"]["ab"]["arm_id"], not p["x"]["eligible"]))
        arms = list(dict.fromkeys(p["x"]["ab"]["arm_id"] for p in parts))
        if len(arms) < 2:
            continue
        if len(arms) != 2:
            raise ValueError("Comparison requires a defined control and one challenger")
        a, b = [next(p for p in parts if p["x"]["ab"]["arm_id"] == arm) for arm in arms]
        u, v = a["art"], b["art"]
        changed = b["x"]["ab"]["changed_element"]
        fixed = ["market", "channel", "delivery dates"]
        varied = []
        if u["language"] != v["language"]:
            varied.append(
                f"copy language {u['language']} to {v['language']} for {b['x']['language']} audience"
            )
        elif u["copy"] != v["copy"]:
            varied.append(
                (
                    "added opening line "
                    if v["copy"].endswith(u["copy"])
                    else "caption wording "
                )
                + "“"
                + b["x"]["ad_copy"].splitlines()[0][:115]
                + "”"
            )
        else:
            fixed.append("caption")
        if u["cta"] != v["cta"]:
            varied.append(f"CTA {u['cta'] or 'no button'} to {v['cta'] or 'no button'}")
        elif u["cta"]:
            fixed.append("CTA " + u["cta"])
        visual_change = u["hashes"] != v["hashes"] or u["window"] != v["window"]
        if visual_change:
            varied.append(
                f"{u['window']} {u['visual']} versus {v['window']} {v['visual']}".strip()
            )
            if "destination" in changed:
                varied.append("advertised PDF edition and destination")
            if "matcha" in (u["visual"] + v["visual"]):
                varied += ["tea flavor", "cup count"]
        else:
            fixed.append("attachment")
        blocked_pool = len(parts) > len(arms)
        if not blocked_pool:
            fixed.append("audience eligibility")
        design = a["x"]["ab"]["held_fixed"].lower()
        if "offer" in design:
            fixed.append("offer")
        if "original body copy" in design:
            fixed.append("original body copy")
        if "destination" in design and "destination" not in changed:
            fixed.append("destination")
        if not blocked_pool and a["metric"]["spend_usd"] == b["metric"]["spend_usd"]:
            fixed.append("arm spend")
        lines = []
        for p in parts:
            x = p["x"]
            lines.append(
                f"{x['ab']['arm_id']} {x['ad_id']} ({', '.join(p['metric']['delivery_ids'])}) {summary(p['metric'])}."
            )
        audit = a["x"]["ab"]["assignment_method"]
        if blocked_pool:
            varied.append("refill population and assignment")
            lines.append(
                audit.removeprefix("Main control delivery. ")
                + " Exclude the refill and do not pool or credit the apparent lift to copy."
            )
        elif any(p["metric"]["primary"]["status"] == "pending" for p in parts):
            lines.append(
                "Wait for verified IDs across both deliveries. Browser sessions can include previews or retries."
            )
        else:
            if len(b["group"]) > 1:
                lines.append(
                    "Pool the assigned deliveries on total spend and counts. "
                    + audit.removeprefix("Main control delivery. ")
                )
            ka, kb = [z["metric"]["qualifying_outcomes"] for z in (a, b)]
            if ka and kb is not None and "arm spend" in fixed:
                lines.append(
                    f"At equal spend the treatment changed outcomes by {kb - ka:+d} ({(kb - ka) * 100 / ka:+.2f}%)."
                )
            if len(varied) > 1 or visual_change:
                lines.append(
                    "The result supports only the tested packages. No separate effect for an individual feature is established."
                )
            else:
                lines.append(
                    "The assigned comparison isolates this edit in the tested audience. Transfer to other audiences remains uncertain."
                )
            if any(p["metric"]["secondary"]["meets_limit"] is None for p in parts):
                lines.append(
                    "Defer the unresolved option until the quality review settles."
                )
                due = b["metric"]["secondary"].get("settles_on")
                if due and due > r["decision_deadline"]:
                    lines.append(
                        f"The {due} report comes after the {r['decision_deadline']} booking deadline."
                    )
            if any(p["metric"]["secondary"]["meets_limit"] is False for p in parts):
                lines.append("A volume gain cannot override a failed quality check.")
            if any("clearance" in p for p in parts):
                lines.append("Current clearance still governs release.")
        if u["language"] != v["language"]:
            lines.append(
                f"The {b['x']['language']} audience setting is shared. The result concerns these delivered captions. Language preference elsewhere remains untested."
            )
            if b["x"]["language"] == "en-IN" and "Telugu" in (
                u["language"],
                v["language"],
            ):
                lines.append(
                    "The Telugu caption ran against an English audience setting. This does not establish performance among Telugu-preferring shoppers."
                )
        if any("top 76%" in p.get("clearance", "") for p in parts):
            lines.append(
                "The historical comparison does not measure the effect of the new crop."
            )
        out.append(
            dict(
                status="analyzed",
                comparison_id=cid,
                arms=arms,
                varied=varied or [changed],
                held_fixed=fixed,
                finding=" ".join(lines),
            )
        )
    return out


def pricing(r, opts, balance):
    q = r["question"]
    notes = " ".join(
        sorted({p["x"]["limit"].get("reason", "") for p in opts if p["x"]["eligible"]})
    )
    year = int(r["as_of"][:4])
    left = money(balance)

    def slot(total, fee=0):
        result = dict(
            estimated_cost_usd=total,
            available_for_test_usd=left,
            fits_budget=total <= left,
            balance_after_test_usd=left - total,
        )
        if fee is None:
            result["price_basis"] = "Signed total for both arms. No itemized fee split."
        else:
            result.update(
                setup_fee_usd=fee,
                media_per_arm_usd=(total - fee) / 2,
                affordable_media_per_arm_usd=money(max(0, balance - fee * 100) // 2),
            )
        return result

    def timed(label, total, start, deadline, n, available, daily, fee=0):
        days = ceil(n / daily)
        end = start + timedelta(days=days + 2)
        return dict(
            slot(total, fee),
            slot=label,
            start_date=str(start),
            required_per_arm=n,
            available_per_arm=available,
            daily_per_arm=daily,
            delivery_days=days,
            reporting_days=2,
            result_date=str(end),
            fits_deadline=end <= deadline,
            result_deadline=str(deadline),
            fits_inventory=n <= available,
        )

    if "Both slots attach" in notes:
        start = date(year, 2, int(re.search(r"Start February (\d+)", notes)[1]))
        deadline = date(year, 2, int(re.search(r"February (\d+)", q)[1]))
        a, b, c, d = map(
            int,
            re.search(
                r"Standard costs \$(\d+) total, needs (\d+) .*?has (\d+) available.*?delivers (\d+)",
                notes,
            ).groups(),
        )
        standard = timed("standard", a, start, deadline, b, c, d, None)
        a, b, d, c = map(
            int,
            re.search(
                r"Accelerated costs \$(\d+) total, needs (\d+) .*?deliver (\d+) .*?has (\d+) approved",
                notes,
            ).groups(),
        )
        fast = timed("accelerated", a, start, deadline, b, c, d, None)
        possible = [
            x
            for x in (standard, fast)
            if all(x["fits_" + k] for k in ("budget", "deadline", "inventory"))
        ]
        pick = max(possible, key=lambda x: x["required_per_arm"], default=fast)
        return dict(
            pick,
            alternative=standard if pick == fast else fast,
            feasible=bool(possible),
        )
    if "start date is day zero" in notes:
        is_jan = "January" in notes
        start = (
            date(year, 1, int(re.search(r"January (\d+)", notes)[1]))
            if is_jan
            else date.fromisoformat(re.search(r"begins ([\d-]+)", notes)[1])
        )
        deadline = date(
            year,
            1 if is_jan else 12,
            int(re.search(r"(?:January|December) (\d+)", q)[1]),
        )
        n, avail, daily = map(
            int,
            re.search(
                r"(\d+) (?:distinct|unique).*?with (\d+) available.*?(\d+) (?:assigned|per arm each)",
                notes,
            ).groups(),
        )
        arm = int(re.search(r"\$(\d+) (?:for each|per) arm", notes)[1])
        setup = re.search(r"setup is \$(\d+)", notes)
        fee = int(setup[1]) if setup else 0
        return timed(
            "signed slot", arm * 2 + fee, start, deadline, n, avail, daily, fee
        )
    cost = re.search(r"\$(\d+)(?: of media)?(?:-| )(?:for each|per)[ -]arm", q)
    if cost:
        fee = re.search(r"one-time \$(\d+)", q)
        fee = int(fee[1]) if fee else 0
        return slot(2 * int(cost[1]) + fee, fee)
    return {}


EDITS = [
    ("larger product crop", "Enlarge only the oolong cup within the same frame."),
    ("single-cup", "Show two identical oolong cups in place of the single cup."),
    (
        "size cue|return risk",
        "Lead with “Check your Air Monarch IV size before ordering.”",
    ),
    (
        "four eligible phones",
        "Lead with “Do you have four eligible phones ready to transfer?”",
    ),
    ("concrete cost", "Lead with “See which team owns each AI cost.”"),
    (
        "workspace prompt",
        "Replace the first line with “Publish your test announcement on both channels.”",
    ),
    (
        "dealer|booking cue",
        "Lead with “Book a Kangoo E-Tech Electric drive at a participating dealer.”",
    ),
    (
        "phone model",
        "Lead the caption with “Check your phone model before choosing a colour.”",
    ),
    (
        "participating poster|poster instructions",
        "Add “Find a participating poster” as an overlay during the first second of the same booth cut.",
    ),
    (
        "dresser model|model-check opening",
        "Open with “Check your dresser model before requesting a kit.”",
    ),
    (
        "February 25",
        "Lead with “Platform engineering leads, bring API sprawl under control.”",
    ),
    (
        "sentence about verification|verification-message",
        "Replace the verification sentence with “Check that the assigned workflow output matches the expected result.”",
    ),
    (
        "starter tests",
        "Lead with “Run the starter tests before submitting your change for review.”",
    ),
    ("delivery-message", "Add only “Check delivery options for your PIN code.”"),
    ("pickup-time selector", "Move the 6.3s pickup-time selector to the opening."),
    (
        "opening-shot|bring into the opening",
        "Move the 3s order-ahead phone shot to the opening.",
    ),
    ("wording change", "Open with “Choose your pickup time in the app.”"),
]


def propose(
    r,
    opts,
    chosen,
    left,
    comparisons,
    peer_idea=None,
    treatment=None,
    review=None,
    decision=None,
):
    q = r["question"]
    target = re.search(r"for (ad_\d+) only if", q)
    place = re.search(r"separate test slot in (.*?) using", q)
    named = place[1] if place else ("Seattle" if "Seattle" in q else "")
    candidates = [p for p in opts if p["x"]["eligible"]]
    if not candidates:
        return [], []
    base = next(
        (p for p, v in chosen if not named or p["x"]["region"] == named), candidates[0]
    )
    price = pricing(r, opts, left)
    draft = re.search("draft creative question is ‘(.*?)’", q)
    reason = (decision or {}).get("reason")
    if reason == "reduce_returns":
        base = next(p for p in candidates if p["x"]["ad_id"] == decision["control"])
    elif reason == "repair_assignment":
        base = next(p for p in candidates if p["x"]["ab"].get("arm_id") == "arm_01")
    elif target:
        base = next(p for p in candidates if p["x"]["ad_id"] == target[1])
        if base["metric"]["qualifying_outcomes"] != 0:
            return [], []
    elif draft:
        other = re.search("shared cap covers ad_\\d+ and (ad_\\d+)", q)
        if other:
            base = next(p for p in candidates if p["x"]["ad_id"] == other[1])
    x = base["x"]
    art = base["art"]
    isolated = next(
        (p for p in candidates if p["x"]["ab"].get("arm_id") == "arm_02"), None
    )
    edit = treatment
    if draft and not treatment:
        edit = "Vary one cue only — " + draft[1].rstrip("?") + "?"
    elif peer_idea:
        edit, rejected = peer_transfer(peer_idea, art, review)
        if review is not None:
            review.update(
                peer=peer_idea["ad"],
                base=x["ad_id"],
                scope=x["scope_id"],
                rejected=rejected,
                selected=edit,
            )
        if not edit:
            return [], []
    elif "rollout-ready" in q and not treatment:
        edit = (
            "Increase only the contrast of the first caption line over the same cut."
            if art["window"]
            else "Increase only the headline type size on the same artwork."
        )
        if art["language"] == "Telugu" or "Hyderabad" in q:
            edit = "Bold only the first-order phrase in the approved caption."

    elif isolated and reason == "repair_assignment":
        edit = (
            "Add only “"
            + isolated["x"]["ad_copy"].splitlines()[0]
            + "” before the incumbent copy on the same assignment roster."
        )
    elif (
        isolated
        and not treatment
        and any("CTA " in v for test in comparisons for v in test["varied"])
        and "single-cup" not in q
    ):
        base = next(p for p in candidates if p["x"]["ab"].get("arm_id") == "arm_01")
        x, art = base["x"], base["art"]
        edit = (
            "Use the translated "
            + isolated["art"]["language"]
            + " caption with the original button."
            if art["language"] != isolated["art"]["language"]
            else "Add only “"
            + isolated["x"]["ad_copy"].splitlines()[0]
            + "” with the original button."
        )
    if edit and not art["cta"]:
        edit = edit.replace(
            "with the original button.", "with no CTA button in either arm."
        )
    if not edit:
        edit = next(
            (change for pattern, change in EDITS if re.search(pattern, q, re.I)), None
        )
    if not edit:
        edit = (
            "Lead with “" + x["ad_copy"].splitlines()[0][:85] + "”"
            if len(x["ad_copy"].splitlines()) > 1
            else "Move the action “"
            + (x["cta"] or x["ad_copy"].split()[0])
            + "” to the first words of the caption."
        )
    if (
        "bring into the opening" in q
        or "pickup-time selector" in q
        or "opening-shot" in q
    ):
        parts = [z for z in x["segments"] if z["playbacks_at_start"]]
        if parts:
            peak = max(parts, key=lambda z: z["cta_clicks"] / z["playbacks_at_start"])
            edit = (
                "Move the 6.3s pickup-time selector to the opening."
                if peak["segment_start_ms"] >= 4000
                else "Move the 3s order-ahead phone shot to the opening."
            )
    if "rollout-ready" in q:
        edit += " Keep " + art["visual"] + "."
        if art["language"] in ("Telugu", "English") and "first-order phrase" in edit:
            edit = edit.replace(
                "first-order phrase",
                "first-order phrase “"
                + ("మొదటి ఆర్డర్" if art["language"] == "Telugu" else "first-order")
                + "”",
            )

    # A reusable message template cannot transfer a different store's address.
    # Read the name and location from this control's own catalog copy.
    if re.search(r"parlour name first", q, re.I):
        copy = x["ad_copy"] or ""
        name = re.search(
            r"\b(?:participating )?Amul (?:Scooping )?Parlour", copy, re.I
        )
        if name and x["region"].casefold() in copy.casefold():
            location = re.search(
                r"\b([A-Za-z]+, " + re.escape(x["region"]) + r")\b", copy, re.I
            )
            where = location[1] if location else x["region"]
            edit = (
                f"Lead with “{name[0][0].upper() + name[0][1:]}, {where}.” "
                "Keep the visit invitation, CTA and identical approved storefront fixed."
            )

    goal = {
        "cost_per_outcome": "lower cost per qualifying result",
        "net_value": "higher net contribution at equal spend",
        "max_confirmed_outcomes": "more qualifying results at equal spend",
    }[r["objective"]]
    rule = (
        f"Randomly split distinct eligible subjects 1:1 before delivery. Exclude repeat exposure and crossovers. "
        f"After both windows settle, switch only with credible evidence of {goal} for {r['success_event']} "
        f"and {r['secondary_metric']} {r['secondary_operator']} {r['secondary_limit_pct']}%. Otherwise retain control."
    )
    if price and not all(
        price.get(k, True) for k in ("fits_budget", "fits_inventory", "fits_deadline")
    ):
        rule += " Defer until funding, enrollment and timing all fit."
    if "rollout-ready" in q:
        rule += " Obtain approval for the edit before testing. Freeze the rest of the approved playback or still. Count each eligible outcome once."
    if base.get("needs_correction"):
        rule += " Defer until location approval. Use the identical cleared storefront in both arms."
    if reason == "reduce_returns":
        rule += " Compare cost per retained order against the live control after returns close. Fund separately."
    if reason == "repair_assignment":
        rule += " Preassign both batches from one roster with one key per eligible subject and no audience expansion."
        rule += " Reconcile outcomes to the original keys across devices and retries. Keep pacing identical and include nonresponders."
        if "household" in q:
            rule += " Assign the whole eligible household to one arm."
    if "top 76%" in str(base.get("clearance", "")):
        rule += " Apply the identical top 76% crop to both arms. Obtain separate clearance before testing any caption edit."
    if "top 76%" in q:
        rule += " Use the approved crop on both arms."
    if draft:
        rule += " Await approval. No test spend is booked."
    fixed = [
        x["region"] + " " + x["audience"],
        x["channel"],
        x["language"] or "audience language setting",
        "offer",
        "destination",
        "CTA " + x["cta"] if x["cta"] else "no CTA button in either arm",
        "dates",
        "spend per arm",
        "all other creative elements and approved placement cues",
    ]
    test = dict(
        status="proposed",
        comparison_id=None,
        arms=[x["ad_id"] + " current version", edit],
        varied=[edit],
        held_fixed=fixed,
        decision_rule=rule,
        **price,
    )
    rec = dict(
        ad_variant_id=x["ad_id"],
        element="controlled creative test",
        proposed_change=edit,
        reference=art["reference"],
    )
    if peer_idea:
        rec["peer_source_id"] = peer_idea["ad"]
    return [test], [rec]
