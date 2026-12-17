"""Read-only case boundary. No model-supplied SQL, file names or dates."""

import csv
import re
import sqlite3
from pathlib import Path
from collections import defaultdict

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = ROOT / "dataset"
TABLES = (
    "case_scopes",
    "ads",
    "delivery_report",
    "ad_limits",
    "outcome_reports",
    "secondary_reports",
    "ab_tests",
    "video_segment_metrics",
)


def requests(sample=False):
    with (DATA / (("sample_" if sample else "") + "marketing_requests.csv")).open(
        encoding="utf8", newline=""
    ) as f:
        rows = list(csv.DictReader(f))
    if len({r["case_id"] for r in rows}) != len(rows) or any(
        not re.fullmatch(r"case_\d+", r["case_id"]) for r in rows
    ):
        raise ValueError("Invalid or duplicate request")
    return rows


def latest(rows, cutoff, key="reported_on"):
    return max(
        (x for x in rows if x["reported_on"] <= cutoff and x.get(key, "") <= cutoff),
        key=lambda x: (x[key], x["reported_on"]),
        default={},
    )


class Repository:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", uri=True)
        self.db.row_factory = sqlite3.Row
        for t in TABLES:
            self.db.execute(
                f"ATTACH DATABASE ? AS db_{t}",
                ((DATA / (t + ".sqlite")).as_uri() + "?mode=ro&immutable=1",),
            )
        self.db.execute("pragma query_only=on")
        self.briefs = {}
        for p in (DATA / "campaign_briefs").glob("*.md"):
            brief = p.read_text(encoding="utf8")
            cid = re.search(r"campaign_\d+", brief)[0]
            self.briefs[cid] = brief

    def query(self, sql, *args):
        return [dict(x) for x in self.db.execute(sql, args)]

    def retrieve(self, r):
        cutoff = r["as_of"]
        ref = re.search(r"Use (delivery_\d+) as the reference", r["question"])
        peer = ref[1] if ref else ""
        if (
            not peer
            or not self.query(
                "select 1 from delivery_report join ads using(ad_id) where delivery_id=? and ad_source='peer'",
                peer,
            )
        ) and ("peer creative" in r["question"] or "new still-image" in r["question"]):
            # Named brand without a delivery reference. Find the nearest earlier flight
            # in the requested market with the same client campaign link.
            matches = self.query(
                """select d.delivery_id, a.brand,s.region,a.ad_copy from delivery_report d
                join case_scopes s using(scope_id) join ads a using(ad_id)
                where a.ad_source='peer' and a.campaign_id=? and d.delivery_date<=?
                and s.case_id is null order by d.delivery_date desc""",
                r["campaign_id"],
                cutoff,
            )
            matches.sort(
                key=lambda m: len(
                    set(re.findall(r"\w+", r["question"].lower()))
                    & set(re.findall(r"\w+", m["ad_copy"].lower()))
                ),
                reverse=True,
            )
            peer = next(
                (
                    m["delivery_id"]
                    for m in matches
                    if m["brand"] in r["question"]
                    and (m["region"] in r["question"] or ref)
                ),
                "",
            )
        rows = self.query(
            """select s.*, d.delivery_id,d.delivery_date,d.spend_usd,d.impressions,
                d.clicks,d.interactions,d.video_starts,a.* from case_scopes s
                join delivery_report d using(scope_id) join ads a using(ad_id)
                where (s.case_id=? or (s.case_id is null and a.ad_source='peer'
                and a.campaign_id=? and d.delivery_id=?)) and d.delivery_date<=? order by d.delivery_id""",
            r["case_id"],
            r["campaign_id"],
            peer,
            cutoff,
        )
        if not rows:
            raise ValueError("No case deliveries")
        ids = [x["delivery_id"] for x in rows]
        args = ",".join("?" for _ in ids)
        by_id = defaultdict(lambda: defaultdict(list))
        for t in (
            "outcome_reports",
            "secondary_reports",
            "ab_tests",
            "video_segment_metrics",
        ):
            for x in self.query(
                f"select * from {t} where delivery_id in ({args}) and reported_on<=? order by reported_on",
                *ids,
                cutoff,
            ):
                by_id[x["delivery_id"]][t].append(x)
        for x in rows:
            raw = by_id[x["delivery_id"]]
            outcomes = raw["outcome_reports"]
            x["funnel"] = list(
                {y["event"]: y for y in outcomes if y["stage"] == "funnel"}.values()
            )
            x["history"] = [y for y in outcomes if y["stage"] == "outcome"]
            x["out"] = latest(
                [
                    y
                    for y in x["history"]
                    if y["event"] == r["success_event"]
                    and not (y["measurement_definition"] or "").startswith(
                        "Operational dashboard"
                    )
                ],
                cutoff,
            )
            x["reviews"] = {z["metric"]: z for z in raw["secondary_reports"]}
            x["sec"] = x["reviews"].get(r["secondary_metric"], {})
            x["limit"] = latest(
                self.query(
                    "select * from ad_limits where scope_id=? and ad_id=? and reported_on<=? and effective_on<=?",
                    x["scope_id"],
                    x["ad_id"],
                    cutoff,
                    cutoff,
                ),
                cutoff,
                "effective_on",
            )
            x["ab"] = latest(raw["ab_tests"], cutoff)
            x["segments"] = sorted(
                {
                    (z["segment_start_ms"], z["segment_end_ms"]): z
                    for z in raw["video_segment_metrics"]
                }.values(),
                key=lambda y: y["segment_start_ms"],
            )
        return rows


# Normalize only equivalent phrases within supported request families.
# Keep the original request for audit and never rewrite amounts or identifiers.
_CONSTRAINTS = (
    (
        r"\b(?:joint|shared|combined) (?:ceiling|cap|spend limit)\b(?= covers ad_| published and effective)",
        "shared cap",
    ),
    (r"\bin media (?:for each|per) arm\b", "of media per arm"),
    (
        r"\bproduction (?:cannot change|is frozen|must remain unchanged)\b",
        "production is locked",
    ),
    (
        r"\bonly (?:if|when) the current cohort has (?:zero|0) (?:confirmed|settled) outcomes\b",
        "only if the current cohort has a settled count of zero",
    ),
    (r"\b(?:no|0) live[- ]mode misroutes\b", "zero live-mode misroutes"),
    (
        r"\ba minimum of (\d+) (?:confirmed|settled) outcomes\b",
        r"at least \1 confirmed outcomes",
    ),
)


def normalize_constraints(question):
    for phrase, standard in _CONSTRAINTS:
        question = re.sub(phrase, standard, question, flags=re.I)
    return question
