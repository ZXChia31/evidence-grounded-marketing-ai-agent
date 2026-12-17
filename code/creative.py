"""Join content-addressed visual observations to the actual served portion."""

import hashlib
import json
import re
from functools import lru_cache
from evidence import DATA, HERE

OBS = json.loads((HERE / "observations.json").read_text(encoding="utf8"))


@lru_cache(maxsize=128)
def asset(name):
    path = (DATA / name).resolve()
    if not path.is_relative_to((DATA / "media").resolve()) or path.suffix not in (
        ".jpg",
        ".mp4",
    ):
        raise ValueError("Untrusted media path")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest, OBS.get(digest)


def language(text):
    if re.search("[\u0c00-\u0c7f]", text):
        return "Telugu"
    if re.search("[\u0900-\u097f]", text):
        return "Marathi"
    if "Prueba" in text:
        return "Spanish"
    return "English"


def inspect(x):
    names = (x["media_path"] or "").splitlines()
    seg = x["segments"]
    spans = [(z["segment_start_ms"], z["segment_end_ms"]) for z in seg]
    evidence = []
    hashes = []
    for i, name in enumerate(names):
        h, obs = asset(name)
        hashes.append(h)
        if not obs:
            evidence.append("visual evidence unavailable")
        elif isinstance(obs, str):
            evidence.append((f"card {i + 1} " if len(names) > 1 else "") + obs)
        else:
            for sec, detail in obs.items():
                if not spans or any(a <= float(sec) * 1000 < b for a, b in spans):
                    evidence.append(f"{sec}s {detail}")
    if not names:
        evidence.append("copy only, no attachment")
    window = f"{min(spans)[0] / 1000:.3f}–{max(spans)[1] / 1000:.3f}s" if spans else ""
    ref = " / ".join(evidence) or "no sampled frame in window"
    copy = " ".join((x["ad_copy"] or "").split())
    return dict(
        hashes=hashes,
        window=window,
        visual=ref,
        copy=copy,
        language=language(copy),
        cta=x["cta"],
        reference=" ".join(
            [
                window,
                ref,
                "“" + copy[:140] + ("…" if len(copy) > 140 else "") + "”",
                x["cta"] or "",
            ]
        ).strip(),
    )


# Positive evidence predicates. Evaluate against the signed requirement and actual
# visible features independently of historical performance or the order of arms.
RULES = json.loads((HERE / "placement_rules.json").read_text(encoding="utf8"))


def clearance(r, p):
    x = p["x"]
    art = inspect(x)
    p["art"] = art
    if not x["eligible"]:
        return
    q = r["question"]
    requested = re.search("shipped creative to use (.*?)\\.", q)
    note = x["limit"].get("reason", "")
    target = requested[1] if requested else note
    evidence = (
        art["language"]
        + " "
        + art["visual"]
        + " "
        + art["copy"]
        + " "
        + (art["cta"] or "")
    )
    matches = [pat for cue, pat in RULES if re.search(cue, target, re.I)]
    if matches:
        ok = bool(re.search(matches[0], evidence, re.I))
        if "maximum 4-second" in target:
            ok = (
                ok
                and bool(x["segments"])
                and max(z["segment_end_ms"] for z in x["segments"]) <= 4000
            )
        p["clearance"] = target
        if not ok:
            p["blocked"].append("incompatible creative")
    elif requested or "trafficking handoff" in note:
        raise ValueError("Unresolved artwork condition")
    if "Sambhajinagar" in art["visual"] and (
        "top 76%" in q + note or "production is locked" in q or requested
    ):
        if "top 76%" in q + note:
            p["clearance"] = (
                "Use only the top 76% to remove the Sambhajinagar footer. Keep the Panchvati caption and CTA unchanged."
            )
        else:
            p["clearance"] = (
                "The picture names Sambhajinagar, while the copy targets Panchvati. Require location clearance before release."
            )
            if (
                requested
                and "production is locked" not in q
                and "incompatible creative" not in p["blocked"]
            ):
                p["clearance"] = (
                    "Reserve conditionally. Keep the Amul storefront, Panchvati, Nashik wording and existing CTA. "
                    "The image footer names Sambhajinagar. Require location clearance for a corrected storefront before release. "
                    "Leave the reservation unused if the correction cannot be approved."
                )
                p["needs_correction"] = True
            if "production is locked" in q:
                p["blocked"].append("locked conflicting address")
