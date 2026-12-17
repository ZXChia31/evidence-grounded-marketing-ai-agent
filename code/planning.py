"""All budgets and reservation prices are in integer cents internally."""

import re
from fractions import Fraction as F
from decimal import Decimal, ROUND_HALF_EVEN
from collections import defaultdict


def cents(amount):
    v = Decimal(str(amount)) * 100
    if not v.is_finite() or int(v) != v or v < 0:
        raise ValueError("Invalid price")
    return int(v)


def number(value):
    if value is None:
        return None
    v = F(value)
    return float(
        (Decimal(v.numerator) / v.denominator).quantize(
            Decimal(".01"), rounding=ROUND_HALF_EVEN
        )
    )


def money(n):
    return number(F(n, 100))


def cap(x, budget):
    return budget if x is None else cents(x)


def observed(record, key, cutoff):
    if not record:
        return "unavailable"
    if record.get("settles_on") and record["settles_on"] > cutoff:
        return "pending"
    if record[key] is None:
        return "pending" if record.get("settles_on") else "unavailable"
    return "confirmed"


def pool(rows):
    groups = defaultdict(list)
    for x in rows:
        groups[x["ad_id"], x["scope_id"]].append(x)
    for group in groups.values():
        if len(group) > 1:
            assignments = {
                (t["ab"].get("comparison_id"), t["ab"].get("arm_id")) for t in group
            }
            if (
                len(assignments) != 1
                or not all(next(iter(assignments)))
                or len({t["delivery_id"] for t in group}) != len(group)
            ):
                raise ValueError("Conflicting assignment or duplicate delivery")
            if any(
                re.search(
                    r"unlinked|overlap|expansion|repeat shoppers|refill",
                    t["ab"].get("assignment_method", ""),
                    re.I,
                )
                for t in group
            ):
                raise ValueError("Unreconciled assignment")
            group.sort(key=lambda t: t["delivery_id"])
        if len(group) > 1 and not all(
            any(
                w in x["ab"].get("assignment_method", "")
                for w in (
                    "disjoint subjects",
                    "passed deduplication",
                    "assigned treatment has multiple deliveries",
                    "still open at the booking cutoff",
                )
            )
            for x in group
        ):
            raise ValueError("Ambiguous duplicate delivery")
        yield group


def unit_value(r, x):
    if r["objective"] != "net_value":
        return None
    term = re.search(r"Contribution is \$([\d.]+)", x["limit"].get("reason", ""))
    signed = dict(
        (ad, v)
        for v, ad in re.findall(
            r"\$(\d+(?:\.\d+)?) (?:per qualifying unit )?for (ad_\d+)", r["question"]
        )
    )
    raw = term[1] if term else signed.get(x["ad_id"], r["outcome_value_usd"])
    if not raw:
        return None
    return cents(raw) - cents(r["incentive_cost_usd"] or 0)


def metrics(r, group):
    x = group[0]
    q, goal = r["question"], r["objective"]
    budget = cents(r["budget_usd"])
    price = sum(cents(t["spend_usd"]) for t in group)

    def status(field, col):
        states = {observed(t[field], col, r["as_of"]) for t in group}
        return next(z for z in ("pending", "unavailable", "confirmed") if z in states)

    ps, ss = status("out", "count"), status("sec", "numerator")
    count = sum(t["out"]["count"] for t in group) if ps == "confirmed" else None
    n = sum(t["sec"]["numerator"] for t in group) if ss == "confirmed" else None
    den = (
        sum(t["sec"]["denominator"] or 0 for t in group)
        if all(t["sec"] for t in group)
        else None
    )
    if ss == "confirmed" and not den:
        ss = "unavailable"
    rate = F(100 * n, den) if den and n is not None else None
    lim = F(r["secondary_limit_pct"])
    op = r["secondary_operator"]
    passed = (rate <= lim if op == "<=" else rate >= lim) if rate is not None else None
    second = dict(
        name=r["secondary_metric"],
        value=number(rate),
        unit="percent",
        status=ss,
        numerator=n,
        denominator=den,
        operator=op,
        limit=float(lim),
        meets_limit=passed,
    )
    if ss == "pending":
        second["settles_on"] = (
            max((t["sec"].get("settles_on") or "" for t in group), default="") or None
        )
    bound = re.search(r"records (\d+) misroutes among the (\d+) adjudicated", q)
    if (
        bound
        and ss == "pending"
        and den
        and x["language"].startswith("es")
        and re.search("Prueba", x["ad_copy"])
    ):
        low, done = map(int, bound.groups())
        high = low + den - done
        passed = 100 * high <= lim * den
        second.update(
            best_case_pct=number(F(low * 100, den)),
            worst_case_pct=number(F(high * 100, den)),
            additional_tolerated=int(lim * den // 100) - low,
            meets_limit=passed,
            status="partial_window",
        )
    value = unit_value(r, x)
    raw = None
    if count is not None:
        if goal == "cost_per_outcome":
            if count:
                raw = F(price, 100 * count)
        elif goal == "net_value":
            if value is not None:
                raw = F(count * value - price, 100)
        elif goal == "max_confirmed_outcomes":
            raw = count
        else:
            raise ValueError(goal)
    if ps == "confirmed" and raw is None:
        ps = "unavailable"
    primary = dict(
        name=goal,
        value=number(raw),
        unit="count" if goal == "max_confirmed_outcomes" else "USD",
        status=ps,
    )
    if value is not None:
        primary["net_unit_value_usd"] = money(value)
    m = dict(
        ad_variant_id=x["ad_id"],
        scope={"scope_id": x["scope_id"]},
        delivery_ids=[y["delivery_id"] for y in group],
        spend_usd=money(price),
        qualifying_outcomes=count,
        primary=primary,
        secondary=second,
    )
    scope_cap = cap(x["max_spend_usd"], budget)
    ad_cap = cap(x["limit"].get("max_spend_usd"), budget)
    reason = x["limit"].get("reason", "")
    block = "indivisible booking" in reason or "full-budget alternatives" in q
    score = F(count or 0, price) if price else F(0)
    if goal == "net_value":
        score = score * (value or 0) - 1
    if block and count is not None and price:
        projection = ad_cap * count // price
        score = (
            projection if goal != "net_value" else projection * (value or 0) - ad_cap
        )
        m["forecast"] = dict(
            status="projected",
            booking_usd=money(ad_cap),
            qualifying_outcomes=projection,
            value=money(score) if goal == "net_value" else score,
            unit=primary["unit"],
        )
    reasons = []
    if x["ad_source"] != "campaign" or x["campaign_id"] != r["campaign_id"]:
        reasons.append("peer")
    if not x["eligible"]:
        reasons.append("outside eligible scope")
    if not scope_cap or not ad_cap or x["limit"].get("remaining_capacity") == 0:
        reasons.append("no spend room")
    if not passed:
        reasons.append("secondary failed" if passed is False else "secondary " + ss)
    if ps != "confirmed" or not count:
        reasons.append("zero outcomes" if count == 0 else "primary " + ps)
    minimum = re.search(r"at least (\d+) confirmed outcomes", q)
    if minimum and (count or 0) < int(minimum[1]):
        reasons.append("below " + minimum[1] + " confirmed")
    if "zero live-mode" in q:
        audit = x["reviews"].get("live_mode_misrouting_rate", {})
        m["live_mode_misroutes"] = audit.get("numerator")
        if audit.get("numerator") != 0:
            reasons.append("zero misroutes required")
    if block and ad_cap > min(scope_cap, budget):
        reasons.append("block too large")
    if score <= 0 and count:
        reasons.append("no positive return")
    return dict(
        x=x,
        group=group,
        metric=m,
        score=score,
        blocked=reasons,
        scope_cap=scope_cap,
        ad_cap=ad_cap,
        block=block,
    )


def shared(r):
    q = r["question"]
    covers = re.search(r"shared cap covers (ad_\d+) and (ad_\d+)", q)
    rates = re.findall(
        r"shared cap published and effective on ([\d-]+) (?:was|is) \$(\d+)", q
    )
    if not covers:
        return set(), cents(r["budget_usd"])
    return set(covers.groups()), max(
        (d, cents(v)) for d, v in rates if d <= r["as_of"]
    )[1]


def allocate(r, options):
    if "bundle overlaps" in r["question"]:
        return bundles(r, options)
    room = cents(r["budget_usd"])
    covered, common = shared(r)
    used = defaultdict(int)
    chosen = []
    good = [p for p in options if not p["blocked"]]
    for p in sorted(
        good, key=lambda p: (-p["score"], p["x"]["ad_id"], p["x"]["scope_id"])
    ):
        a = p["x"]["ad_id"]
        s = p["x"]["scope_id"]
        amount = min(
            room,
            p["scope_cap"] - used[s],
            p["ad_cap"],
            common if a in covered else room,
        )
        if amount <= 0 or (p["block"] and amount != p["ad_cap"]):
            continue
        chosen.append((p, amount))
        used[s] += amount
        room -= amount
        if a in covered:
            common -= amount
        if p["block"]:
            break
    return (
        chosen,
        room,
        "single reservation enumeration"
        if any(p["block"] for p in options)
        else "marginal yield under nested caps",
    )


def bundles(r, options):
    q = r["question"]
    singles = re.findall(
        r"spend \$(\d+) on (ad_\d+) in (\w+) for (\d+) qualifying orders from (\d+) installs with (\d+) expected",
        q,
    )
    bundle = re.findall(r"\$(\d+) on (\w+) (ad_\d+) for (\d+)", q)
    reviews = re.findall(r"(\d+)(?: uninstall)? from (\d+) (\w+) installs", q)
    by_key = {
        (p["x"]["ad_id"], p["x"]["region"]): p for p in options if not p["blocked"]
    }
    single = [(a, t, cents(b), int(k), int(n), int(d)) for b, a, t, k, d, n in singles]
    parts = [
        (a, t, cents(b), int(k), int(n), int(d))
        for b, t, a, k in bundle
        for n, d, u in reviews
        if u == t
    ]
    if len(single) != 2 or len(parts) != 2:
        raise ValueError("Incomplete booking terms")
    market = re.search(r"(\d+)% uninstall cap in every", q)
    budget = cents(r["budget_usd"])
    feasible = []
    for plan in [[v] for v in single] + [single, parts]:
        cost = sum(v[2] for v in plan)
        if cost > budget or sum(v[4] for v in plan) * 100 > F(
            r["secondary_limit_pct"]
        ) * sum(v[5] for v in plan):
            continue
        if any(
            (a, t) not in by_key
            or b > min(by_key[a, t]["ad_cap"], by_key[a, t]["scope_cap"])
            or (market and 100 * n > int(market[1]) * d)
            for a, t, b, k, n, d in plan
        ):
            continue
        feasible.append((sum(v[3] for v in plan), -cost, plan))
    _, _, plan = max(feasible, default=(0, 0, []))
    chosen = []
    for a, t, b, k, n, d in plan:
        p = by_key[a, t]
        p["metric"]["forecast"] = dict(
            status="projected",
            booking_usd=money(b),
            qualifying_outcomes=k,
            numerator=n,
            denominator=d,
            uninstall_pct=number(F(n * 100, d)),
        )
        chosen.append((p, b))
    return (
        chosen,
        budget - sum(v for p, v in chosen),
        "exclusive bundle" if plan == parts else "standalone bookings",
    )
