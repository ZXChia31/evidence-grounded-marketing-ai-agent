"""Independent recomputation from raw SQLite rows. No planner or agent imports."""

import hashlib
from evaluation import claims, verification
import re
import sqlite3
from datetime import date, timedelta
from collections import defaultdict
from decimal import Decimal as D, ROUND_HALF_EVEN
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "dataset"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def amount(n):
    require(type(n) in (float, int), "money type")
    d = D(str(n))
    require(d.is_finite() and d >= 0 and (d * 100) % 1 == 0, "money precision")
    return d


def near(n, x):
    return (
        n is None
        if x is None
        else type(n) in (float, int)
        and D(str(n)) == D(x).quantize(D(".01"), rounding=ROUND_HALF_EVEN)
    )


def audit_quote(test, balance, caps, request):
    """Rebuild signed slot terms from active clearance records, including losing bids."""
    cost = amount(test["estimated_cost_usd"])
    label = test.get("slot")
    require(
        amount(test["available_for_test_usd"]) == balance
        and test["fits_budget"] is (cost <= balance)
        and D(str(test["balance_after_test_usd"])) == balance - cost,
        "test costs",
    )
    itemized = label not in ("accelerated", "standard")
    if itemized:
        fee = amount(test["setup_fee_usd"])
        require(
            2 * amount(test["media_per_arm_usd"]) + fee == cost
            and amount(test["affordable_media_per_arm_usd"])
            == max(D(0), (balance - fee) * 100 // 2) / 100,
            "arm split",
        )
    if not label:
        return
    notes = {
        v.get("reason", "")
        for (ad, _), v in caps.items()
        if test["arms"][0].split()[0] == ad
    }
    signed = [n for n in notes if "start date is day zero" in n]
    require(len(signed) == 1, "signed inventory")
    note = signed[0]
    if itemized:
        dollars = [int(p) for p in re.findall(r"\$(\d+)", note)]
        require(
            dollars
            and cost == dollars[0] * 2 + sum(dollars[1:])
            and fee == sum(dollars[1:]),
            "signed quote",
        )
        text = (
            note.split("Each arm must book")[-1]
            .split("The slot takes")[-1]
            .split("Allow two days")[0]
        )
        counts = [int(n) for n in re.findall(r"\d+", text)]
        start = re.search(r"begins (\d{4}-\d\d-\d\d)", note)
        start = (
            start[1]
            if start
            else request["as_of"][:4]
            + "-01-"
            + re.search(r"slot is January (\d+)", note)[1]
        )
    else:
        require(
            "setup_fee_usd" not in test and "media_per_arm_usd" not in test,
            "unitemized quote",
        )
        text = note.split(label.capitalize() + " costs ")[1].split(".")[0]
        total, required, first, second = map(int, re.findall(r"\d+", text))
        require(cost == total, "slot price")
        counts = (
            [required, first, second]
            if label == "standard"
            else [required, second, first]
        )
        start = (
            request["as_of"][:4] + "-02-" + re.search(r"Start February (\d+)", note)[1]
        )
    n, inventory, rate = counts
    days = (n + rate - 1) // rate
    readout = date.fromisoformat(start) + timedelta(days=days + 2)
    deadline = date.fromisoformat(test["result_deadline"])
    require(
        deadline.year == int(request["as_of"][:4])
        and {1: "January", 2: "February", 12: "December"}.get(deadline.month, "?")
        + f" {deadline.day}"
        in request["question"]
        and test["start_date"] == start
        and test["result_date"] == str(readout)
        and test["reporting_days"] == 2
        and test["delivery_days"] == days
        and test["fits_deadline"] is (readout <= deadline)
        and test["fits_inventory"] is (n <= inventory)
        and [
            test[k] for k in ("required_per_arm", "available_per_arm", "daily_per_arm")
        ]
        == counts,
        "signed timing or enrollment",
    )


class Audit:
    def __init__(self):
        db = sqlite3.connect(":memory:", uri=True)
        db.row_factory = sqlite3.Row
        for i, p in enumerate(sorted(DATA.glob("*.sqlite"))):
            db.execute(f"attach ? as source{i}", (p.as_uri() + "?mode=ro&immutable=1",))
        db.execute("pragma query_only=on")
        self.db = db
        self.sources = {}
        for table, key in [
            ("outcome_reports", "delivery_id"),
            ("secondary_reports", "delivery_id"),
            ("video_segment_metrics", "delivery_id"),
            ("ab_tests", "delivery_id"),
            ("ad_limits", "scope_id"),
        ]:
            by = defaultdict(list)
            for rec in db.execute(f"select * from {table} order by reported_on desc"):
                by[rec[key]].append(dict(rec))
            self.sources[table] = by
        self.cases = defaultdict(dict)
        for rec in db.execute("""select s.*,a.*,d.delivery_id,d.spend_usd,d.delivery_date,d.impressions,d.clicks
            from delivery_report d join ads a on a.ad_id=d.ad_id
            join case_scopes s on s.scope_id=d.scope_id"""):
            self.cases[rec["case_id"]][rec["delivery_id"]] = dict(rec)
        self.briefs = {
            re.search(r"campaign_\d+", f.read_text())[0]: f.read_text()
            for f in (DATA / "campaign_briefs").glob("*.md")
        }

    def check(self, r, t):
        row = t["row"]
        case = r["case_id"]
        cutoff = r["as_of"]
        q = r["question"]
        joint = re.search(
            r"(?:shared|joint|combined) (?:cap|ceiling|spend limit) covers (ad_\d+) and (ad_\d+)",
            q,
            re.I,
        )
        require(
            row["case_id"] == case and len(row["rationale"]) > 30, "case or rationale"
        )
        steps = {s["tool"]: s["result"] for s in t["steps"]}
        require(
            len(steps) == len(t["steps"]) and t["steps"][-1]["tool"] == "validate",
            "loop",
        )
        require(
            steps["brief"]["brief"] == self.briefs[r["campaign_id"]].splitlines()[0]
            and steps["brief"]["cutoff"] == cutoff,
            "brief",
        )
        require(
            steps["allocate"]["allocations"] == row["allocations_json"],
            "allocation trace",
        )
        require(
            steps["allocate"]["left"] == row["unallocated_budget_usd"], "balance trace"
        )
        refs = {
            z["source_id"] for z in row["evidence_refs_json"] if z["detail"].strip()
        }
        require(len(refs) == len(row["evidence_refs_json"]), "citation uniqueness")
        require(set(steps["validate"]["source_ids"]) == refs, "citation trace")
        served = {
            k: v for k, v in self.cases[case].items() if v["delivery_date"] <= cutoff
        }
        for k in refs & self.cases[None].keys():
            peer = self.cases[None][k]
            require(
                peer["ad_source"] == "peer"
                and peer["campaign_id"] == r["campaign_id"]
                and peer["delivery_date"] <= cutoff
                and (k in q or peer["brand"] in q),
                "peer boundary",
            )
            served[k] = peer
        require(
            {z["delivery"] for z in steps["retrieve"]} == served.keys(),
            "retrieval coverage",
        )
        valid = {case, r["campaign_id"]}
        required = set(valid)
        groups = defaultdict(list)
        tests = defaultdict(set)
        arms = defaultdict(set)
        caps = {}

        def records(table, k):
            return [x for x in self.sources[table][k] if x["reported_on"] <= cutoff]

        retrieval = {x["delivery"]: x for x in steps["retrieve"]}
        require(len(retrieval) == len(steps["retrieve"]), "duplicate retrieval")
        for did, x in served.items():
            key = x["ad_id"], x["scope_id"]
            valid.update([did, *key])
            required.update([did, *key])
            for rec in records("video_segment_metrics", did):
                valid.add(rec["segment_report_id"])
            for rec in records("ab_tests", did):
                valid.add(rec["comparison_id"])
                tests[rec["comparison_id"]].add(rec["arm_id"])
                arms[rec["comparison_id"]].add(did)
            for rec in records("secondary_reports", did) + records(
                "outcome_reports", did
            ):
                valid.add(rec["report_id"])
            if x["ad_source"] == "peer" or not x["eligible"]:
                continue
            groups[key].append(did)
            limits = [
                y
                for y in records("ad_limits", key[1])
                if y["ad_id"] == key[0] and y["effective_on"] <= cutoff
            ]
            caps[key] = max(
                limits, key=lambda z: (z["effective_on"], z["reported_on"]), default={}
            )
            if limits:
                valid.add(caps[key]["limit_id"])
                required.add(caps[key]["limit_id"])
        require(refs <= valid and required <= refs, "invalid or missing source")
        budget = D(r["budget_usd"])
        limit = D(r["secondary_limit_pct"])
        metric = {}
        scores = {}
        for m in row["decision_metrics_json"]:
            key = m["ad_variant_id"], m["scope"]["scope_id"]
            require(key in groups and key not in metric, "metric scope")
            metric[key] = m
            ids = groups[key]
            require(sorted(m["delivery_ids"]) == sorted(ids), "metric grain")
            spend = sum(D(str(served[k]["spend_usd"])) for k in ids)
            require(amount(m["spend_usd"]) == spend, "historical spend")
            out = []
            sec = []
            for k in ids:
                a = next(
                    (
                        z
                        for z in records("outcome_reports", k)
                        if z["event"] == r["success_event"]
                        and z["stage"] == "outcome"
                        and "Rolling 14-day" not in (z["measurement_definition"] or "")
                    ),
                    None,
                )
                b = next(
                    (
                        z
                        for z in records("secondary_reports", k)
                        if z["metric"] == r["secondary_metric"]
                    ),
                    None,
                )
                require(
                    retrieval[k]["outcome"] == (a and a["report_id"])
                    and retrieval[k]["secondary"] == (b and b["report_id"]),
                    "wrong selected snapshot",
                )
                for z in [a, b]:
                    if z:
                        require(z["report_id"] in refs, "missing metric evidence")
                out.append(a)
                sec.append(b)
            count = (
                sum(z["count"] for z in out)
                if all(
                    z and z["count"] is not None and (z["settles_on"] or "") <= cutoff
                    for z in out
                )
                else None
            )
            require(m["qualifying_outcomes"] == count, "outcome total")
            primary = m["primary"]
            name = r["objective"]
            unit = "count" if name == "max_confirmed_outcomes" else "USD"
            value = count
            if name == "cost_per_outcome":
                value = spend / count if count else None
            if name == "net_value":
                line = caps[key].get("reason", "")
                match = re.search(r"Contribution is \$(\d+\.\d+)", line) or re.search(
                    r"\$(\d+) (?:per qualifying unit )?for " + key[0] + r"\b", q
                )
                net = D(match[1] if match else r["outcome_value_usd"] or 0) - D(
                    r["incentive_cost_usd"] or 0
                )
                value = net * count - spend if net and count is not None else None
            expected = (
                "confirmed"
                if value is not None
                else (
                    "pending"
                    if any(z and z["settles_on"] for z in out)
                    else "unavailable"
                )
            )
            require(
                primary["name"] == name
                and primary["unit"] == unit
                and near(primary["value"], value)
                and primary["status"] == expected,
                "primary arithmetic",
            )
            n = (
                sum(z["numerator"] for z in sec)
                if all(
                    z
                    and z["numerator"] is not None
                    and (z["settles_on"] or "") <= cutoff
                    for z in sec
                )
                else None
            )
            den = sum(z["denominator"] or 0 for z in sec) if all(sec) else None
            rate = D(100) * n / den if n is not None and den else None
            passed = (
                None
                if rate is None
                else (
                    rate >= limit if r["secondary_operator"] == ">=" else rate <= limit
                )
            )
            expected = (
                "confirmed"
                if rate is not None
                else (
                    "pending"
                    if any(z and z["settles_on"] for z in sec)
                    else "unavailable"
                )
            )
            z = m["secondary"]
            if "worst-case" in q and n is None and den == 100:
                low = int(re.search(r"records (\d+) misroutes", q)[1])
                passed = low + 2 <= limit
                expected = "partial_window"
                require(
                    z["best_case_pct"] == low
                    and z["worst_case_pct"] == low + 2
                    and z["additional_tolerated"] == int(limit) - low,
                    "bounds",
                )
            require(
                z["status"] == expected
                and z["name"] == r["secondary_metric"]
                and z["unit"] == "percent"
                and z["operator"] == r["secondary_operator"]
                and D(str(z["limit"])) == limit
                and z["meets_limit"] is passed
                and near(z["value"], rate)
                and z["numerator"] == n
                and z["denominator"] == den,
                "secondary arithmetic",
            )
            if re.search(r"(?:no|zero|0) live[- ]mode misroutes", q, re.I):
                live = next(
                    z
                    for z in records("secondary_reports", ids[0])
                    if z["metric"] == "live_mode_misrouting_rate"
                )
                require(
                    live["report_id"] in refs
                    and m["live_mode_misroutes"] == live["numerator"],
                    "live mode audit",
                )
                passed = passed and live["numerator"] == 0
            minimum = re.search(
                r"(?:at least|minimum of) (\d+) (?:confirmed|settled) outcomes", q, re.I
            )
            can = passed and count and (not minimum or count >= int(minimum[1]))
            if can and value is not None:
                scores[key] = (value if name == "net_value" else count) / spend
            if "complete block" in q or "full-budget alternatives" in q:
                if key in caps and caps[key] and served[ids[0]]["eligible"]:
                    quote = D(str(caps[key]["max_spend_usd"]))
                    units = int(quote * count / spend)
                    score = units if name != "net_value" else units * net - quote
                    require(
                        m["forecast"]["qualifying_outcomes"] == units
                        and near(m["forecast"]["value"], score),
                        "projected block",
                    )
                    if key in scores:
                        scores[key] = score
        require(groups.keys() == metric.keys(), "missing metric")
        by_scope = defaultdict(D)
        funded = {}
        for a in row["allocations_json"]:
            key = a["ad_variant_id"], a["scope"]["scope_id"]
            require(
                key in scores and scores[key] > 0 and key not in funded,
                "unsupported spend",
            )
            x = served[groups[key][0]]
            require(
                x["eligible"] == 1
                and x["campaign_id"] == r["campaign_id"]
                and x["ad_source"] == "campaign",
                "eligibility",
            )
            v = amount(a["allocation_usd"])
            funded[key] = v
            by_scope[key[1]] += v
            require(
                v > 0
                and (
                    x["max_spend_usd"] is None
                    or by_scope[key[1]] <= D(str(x["max_spend_usd"]))
                ),
                "market cap",
            )
            require(
                not caps[key]
                or (
                    v <= D(str(caps[key]["max_spend_usd"]))
                    and caps[key]["remaining_capacity"] != 0
                ),
                "ad cap",
            )
        balance = amount(row["unallocated_budget_usd"])
        require(sum(funded.values()) + balance == budget, "budget")
        if joint:
            effective = max(
                (d, int(c))
                for d, c in re.findall(r"effective on (\S+) (?:was|is) \$(\d+)", q)
                if d <= cutoff
            )
            require(sum(funded.values()) <= effective[1], "joint cap")
        if "complete block" in q or "full-budget alternatives" in q:
            require(
                len(funded) <= 1
                and all(
                    v == D(str(caps[k]["max_spend_usd"])) for k, v in funded.items()
                ),
                "indivisible",
            )
            require(
                sum(scores[k] for k in funded)
                == max(
                    [0]
                    + [s for k, s in scores.items() if served[groups[k][0]]["eligible"]]
                ),
                "block choice",
            )
        if "bundle overlaps" in q:
            # Recover each price/count pair independently from the signed prose.
            # The market order in the bundle need not match the separate slots.
            all_parts = q.split("Two-market bundle")
            single = {}
            for sentence in all_parts[0].split(". "):
                if "spend $" in sentence:
                    price, ad, n, d, k = map(int, re.findall(r"\d+", sentence))
                    single[ad] = (price, n, k, d)
            pairs = re.findall(r"\$(\d+) on (\w+) ad_(\d+) for (\d+)", all_parts[1])
            packaged = {}
            for price, place, ad, n in pairs:
                k, d = map(
                    int,
                    re.search(
                        r"(\d+) (?:uninstall )?from (\d+) " + re.escape(place),
                        all_parts[1],
                    ).groups(),
                )
                packaged[int(ad)] = (int(price), int(n), k, d)
            local = re.search(r"(\d+)% uninstall cap in every", q)
            eligible = {
                int(a[3:]): (a, b)
                for a, b in groups
                if int(a[3:]) in single
                and served[groups[a, b][0]]["region"]
                in [p for _, p, i, _ in pairs if int(i) == int(a[3:])]
            }
            plans = [packaged, single] + [{a: z} for a, z in single.items()]

            def feasible(plan):
                for i, (cost, n, k, d) in plan.items():
                    key = eligible[i]
                    region = served[groups[key][0]]
                    if cost > min(
                        region["max_spend_usd"], caps[key].get("max_spend_usd", budget)
                    ):
                        return False
                    if local and k * 100 > d * int(local[1]):
                        return False
                return (
                    sum(v[0] for v in plan.values()) <= budget
                    and sum(v[2] * 100 - v[3] * limit for v in plan.values()) <= 0
                )

            valid_plans = [p for p in plans if feasible(p)]
            realized = {}
            for key, v in funded.items():
                z = metric[key]["forecast"]
                require(
                    key == eligible[int(key[0][3:])] and z["booking_usd"] == v,
                    "projected placement",
                )
                realized[int(key[0][3:])] = (
                    v,
                    z["qualifying_outcomes"],
                    z["numerator"],
                    z["denominator"],
                )

            def total(p):
                return sum(v[1] for v in p.values())

            require(
                realized in valid_plans
                and total(realized) == max(map(total, valid_plans)),
                "fixed booking utility",
            )
        # Independent marginal check by constructing each possible dollar of
        # inventory per market. All supplied spend ceilings are whole dollars.
        # Scope capacity truncates local lists before the account-wide ranking.
        inspected = {(x["ad_id"], x["scope_id"]): did for did, x in served.items()}
        require(
            len(inspected) == len(steps["inspect"])
            and {(z["ad"], z["scope"]) for z in steps["inspect"]} == inspected.keys(),
            "inspection coverage",
        )
        incompatible = set()
        for z in steps["inspect"]:
            key = z["ad"], z["scope"]
            did = inspected[key]
            ad = served[did]
            hashes = []
            for file in (ad["media_path"] or "").splitlines():
                path = (DATA / file).resolve()
                require(path.is_relative_to((DATA / "media").resolve()), "media path")
                hashes.append(hashlib.sha256(path.read_bytes()).hexdigest())
            require(z["media"] == hashes, "media fingerprint")
            claims.check_art(z, ad, records("video_segment_metrics", did))
            if claims.clearance(
                z, ad, caps.get(key, {}), r, records("video_segment_metrics", did)
            ):
                incompatible.add(key)
            require(
                (z["ad"], z["scope"]) not in funded or not z["blocked"],
                "clearance trace",
            )
        if not any(
            word in q
            for word in (
                "complete block",
                "full-budget alternatives",
                "bundle overlaps",
            )
        ):
            inventory = defaultdict(list)
            for key, rate in scores.items():
                if key not in incompatible and rate > 0:
                    ceiling = caps[key].get("max_spend_usd", budget)
                    require(
                        int(ceiling) == ceiling,
                        "fractional cap needs another audit method",
                    )
                    inventory[key[1]].extend([rate] * int(ceiling))
            dollars = []
            for scope, returns in inventory.items():
                ceiling = next(
                    x["max_spend_usd"]
                    for x in served.values()
                    if x["scope_id"] == scope
                )
                dollars.extend(
                    sorted(returns, reverse=True)[
                        : int(ceiling if ceiling is not None else budget)
                    ]
                )
            spend_limit = budget
            if joint:
                covered = set(joint.groups())
                require(
                    all(k[0] in covered for k in scores),
                    "unexpected partial joint ceiling",
                )
                spend_limit = min(budget, effective[1])
            optimum = sum(sorted(dollars, reverse=True)[: int(spend_limit)])
            realized = sum(v * scores[k] for k, v in funded.items())
            require(abs(realized - optimum) < D("1e-15"), "inferior feasible yield")
        locations = {key: served[ids[0]] for key, ids in groups.items()}
        claims.rationale(row, r, funded, balance, metric, locations)
        verification.funding(row["rationale"], funded, locations)
        verification.source_notes(
            row,
            r,
            self.briefs[r["campaign_id"]],
            served,
            records,
            caps,
            steps["inspect"],
        )
        if "benchmark" in steps:
            claims.benchmark(row["rationale"], served, records, refs)
            claims.benchmark(steps["benchmark"]["assessment"], served, records, refs)
        require(
            all(m in steps["measure"] for m in metric.values()), "measurement trace"
        )
        require(
            len(steps.get("compare", [])) + len(steps.get("propose", []))
            == len(row["comparisons_json"]),
            "experiment trace coverage",
        )
        analyzed = set()
        for z in row["comparisons_json"]:
            require(
                all(
                    type(z[k]) is list
                    and z[k]
                    and all(type(w) is str and w for w in z[k])
                    for k in ("arms", "varied", "held_fixed")
                ),
                "test schema",
            )
            cid = z["comparison_id"]
            if z["status"] == "analyzed":
                require(
                    cid in refs
                    and cid in tests
                    and set(z["arms"]) == tests[cid]
                    and all(k in z["finding"] for k in arms[cid]),
                    "comparison evidence",
                )
                require(cid not in analyzed, "duplicate comparison")
                claims.comparison(z, arms[cid], served, records, metric, r, refs)
                verification.funding(z["finding"], funded, locations)
                logged = next(
                    (x for x in steps.get("compare", []) if x["comparison_id"] == cid),
                    None,
                )
                require(
                    logged
                    and logged["status"] == "analyzed"
                    and set(logged["arms"]) == tests[cid],
                    "comparison trace",
                )
                if logged != z:
                    claims.comparison(
                        logged, arms[cid], served, records, metric, r, refs
                    )
                analyzed.add(cid)
            else:
                require(
                    z["status"] == "proposed"
                    and cid is None
                    and len(z["arms"]) == 2
                    and r["secondary_metric"] in z["decision_rule"]
                    and r["success_event"] in z["decision_rule"],
                    "test rule",
                )
                if "estimated_cost_usd" in z:
                    audit_quote(z, balance, caps, r)
                    if z.get("slot") in ("standard", "accelerated"):
                        other = z["alternative"]
                        require(
                            {other["slot"], z["slot"]} == {"standard", "accelerated"},
                            "both quotes",
                        )
                        audit_quote(dict(other, arms=z["arms"]), balance, caps, r)
                        feasible = [
                            option
                            for option in (z, other)
                            if all(
                                option[k]
                                for k in (
                                    "fits_budget",
                                    "fits_deadline",
                                    "fits_inventory",
                                )
                            )
                        ]
                        require(
                            z["feasible"] is bool(feasible)
                            and (
                                not feasible
                                or max(feasible, key=lambda a: a["required_per_arm"])
                                is z
                            ),
                            "quote selection",
                        )
        require(
            analyzed == {c for c in tests if len(tests[c]) > 1}, "comparison omission"
        )
        for z in row["creative_recommendations_json"]:
            require(
                z["element"]
                and z["reference"]
                and z["proposed_change"]
                and (z["ad_variant_id"] is None or z["ad_variant_id"] in refs),
                "creative citation",
            )
        require(
            all(t["arguments"] == {} and t["tool"] in t["choices"] for t in t["steps"]),
            "tool arguments",
        )
        require(
            steps["brief"]["outcome"] == r["success_event"]
            and steps["brief"]["goal"] == r["objective"],
            "goal",
        )
        for x in steps["retrieve"]:
            did = x["delivery"]
            require(
                x["scope"] == served[did]["scope_id"]
                and x["ad"] == served[did]["ad_id"],
                "retrieved link",
            )
            require(
                all(
                    x[k] is None or x[k] in refs
                    for k in ["secondary", "outcome", "comparison", "limit"]
                ),
                "retrieved citations",
            )
        for z in row["creative_recommendations_json"]:
            if z["ad_variant_id"]:
                require(
                    any(
                        i["ad"] == z["ad_variant_id"]
                        and i["reference"] == z["reference"]
                        for i in steps["inspect"]
                    ),
                    "creative grounding",
                )
        for x in steps["inspect"]:
            key = x["ad"], x["scope"]
            if key not in groups:
                continue
            for did in groups[key]:
                segments = records("video_segment_metrics", did)
                if segments:
                    lower = min(z["segment_start_ms"] for z in segments)
                    upper = max(z["segment_end_ms"] for z in segments)
                    require(
                        f"{lower / 1000:.3f}–{upper / 1000:.3f}s" in x["reference"],
                        "window",
                    )
                    require(
                        all(z["segment_report_id"] in refs for z in segments),
                        "segment sources",
                    )
        proposals = [z for z in row["comparisons_json"] if z["status"] == "proposed"]
        edits = [
            z
            for z in row["creative_recommendations_json"]
            if z["element"] == "controlled creative test"
        ]
        require(len(edits) == len(proposals), "test recommendation count")
        for z in row["creative_recommendations_json"]:
            claims.scope_of_claim(z["proposed_change"])
            if z["ad_variant_id"] is None:
                require(
                    any(
                        x["ad_source"] == "peer" and x["ad_id"] in z["reference"]
                        for x in served.values()
                    ),
                    "new creative inspiration",
                )
            else:
                require(
                    any(a == z["ad_variant_id"] for a, _ in groups),
                    "ineligible creative",
                )
                if z["element"] != "controlled creative test":
                    require(
                        claims.has(
                            z["proposed_change"],
                            r"\b(?:keep|retain|hold|preserve|crop|review|clearance|top 76%)",
                        ),
                        "unsupported release action",
                    )
                    if claims.has(z["proposed_change"], r"^(?:keep|retain|release)"):
                        require(
                            any(a == z["ad_variant_id"] for a, _ in funded),
                            "unfunded release",
                        )
        for rec, design in zip(edits, proposals):
            base = rec["ad_variant_id"]
            fixed = " ".join(design["held_fixed"])
            options = [
                x
                for (a, _), x in locations.items()
                if a == base
                and x["region"] in fixed
                and x["channel"] in fixed
                and x["audience"] in fixed
            ]
            require(
                base in claims.words_with_ids(design["arms"][0]) and options,
                "control placement",
            )
            require(
                any((base, x["scope_id"]) not in incompatible for x in options),
                "uncleared base",
            )
            claims.treatment(rec, design, options[0], r)
            claims.design_controls(design, options[0], r)
            verification.assignment(design)
            logged = next(
                (
                    item
                    for item in steps.get("propose", [])
                    if base in claims.words_with_ids(item["arms"][0])
                ),
                None,
            )
            require(logged, "missing proposal step")
            if logged != design:
                claims.treatment(rec, logged, options[0], r)
                claims.design_controls(logged, options[0], r)
                verification.assignment(logged)
                require(
                    all(
                        logged.get(k) == v
                        for k, v in design.items()
                        if k not in {"arms", "varied", "decision_rule"}
                    ),
                    "proposal facts",
                )
        claims.peer_claims(
            row,
            steps["inspect"],
            {x["ad_id"] for x in served.values() if x["ad_source"] == "peer"},
            refs,
            steps["validate"].get("peer_review"),
        )
        conditional = re.search(r"for (ad_\d+) only (?:if|when)", q, re.I)
        if conditional:
            zero = any(
                m["ad_variant_id"] == conditional[1] and m["qualifying_outcomes"] == 0
                for m in metric.values()
            )
            require(bool(proposals) == zero, "zero condition")
        priced = re.search(
            r"\$(\d+)(?: (?:in|of) media)?(?:-| )(?:for each|per)[ -]arm", q
        )
        if priced:
            fee = re.search(r"one-time \$(\d+)", q)
            required_cost = int(priced[1]) * 2 + (int(fee[1]) if fee else 0)
            require(
                len(proposals) == 1
                and proposals[0]["estimated_cost_usd"] == required_cost,
                "quoted price",
            )
        if any(
            "start date is day zero" in cap.get("reason", "") for cap in caps.values()
        ):
            require(
                len(proposals) == 1
                and proposals[0].get("slot")
                and "estimated_cost_usd" in proposals[0],
                "missing signed quote",
            )
        if any(
            x in q
            for x in (
                "rollout-ready",
                "awaiting approval",
                "February 25",
                "January 31",
                "December 13",
            )
        ):
            require(len(proposals) == 1, "missing design")
        verification.obligations(
            row, r, served, records, metric, funded, incompatible, steps["inspect"]
        )
        return (
            f"{len(served)} deliveries, {len(refs)} sources, {len(analyzed)} analyzed, {len(row['comparisons_json']) - len(analyzed)} proposed. {len(funded)} placements, USD {balance:.2f} held."
            + verification.explanation_warning(row, funded)
        )
