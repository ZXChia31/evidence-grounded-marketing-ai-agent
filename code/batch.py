"""Single-writer batch and deterministic, atomic trace/checkpoint storage."""

import csv
import fcntl
import hashlib
import io
import json
import os
import tempfile
from contextlib import contextmanager
from evidence import HERE, ROOT, DATA, Repository, requests
from agent import run_case

HEADER = "case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale".split(
    ","
)


def dump(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(content.encode("utf8") if isinstance(content, str) else content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def fingerprint(phase):
    h = hashlib.sha256(phase.encode())
    for p in sorted([*HERE.glob("*.py"), *HERE.glob("*.json"), *DATA.rglob("*")]):
        if p.is_file() and p.name != "sample_output.csv":
            h.update(str(p.relative_to(ROOT)).encode() + b"\0")
            h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


@contextmanager
def lock(path):
    path.mkdir(parents=True, exist_ok=True)
    with (path / "writer.lock").open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def serialize(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, HEADER, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {k: dump(v) if k.endswith("_json") else v for k, v in row.items()}
        )
    return out.getvalue()


def parse(text, expected):
    if "\r" in text or not text.endswith("\n"):
        raise ValueError("Line endings")
    source = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    if source.fieldnames != HEADER or (
        DATA / "output.csv"
    ).read_text().strip() != ",".join(HEADER):
        raise ValueError("Header")
    rows = []
    for row in source:
        if None in row or any(not v or "\n" in v for v in row.values()):
            raise ValueError("Missing or multiline field")
        for k in HEADER:
            if k.endswith("_json"):
                obj = json.loads(row[k])
                if (
                    dump(obj) != row[k]
                    or not isinstance(obj, list)
                    or any(type(x) is not dict for x in obj)
                ):
                    raise ValueError("Invalid array")
                row[k] = obj
        row["unallocated_budget_usd"] = float(row["unallocated_budget_usd"])
        dump(row)
        rows.append(row)
    ids = [r["case_id"] for r in rows]
    if ids != expected or len(set(ids)) != len(ids):
        raise ValueError("Case coverage")
    return rows


def generate(request_list, work, signature, audit, repo, progress=False, model_entries=None):
    ids = [r["case_id"] for r in request_list]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate cases")
    traces = []
    reused = 0
    for i, r in enumerate(request_list, 1):
        path = work / (r["case_id"] + ".json")
        trace = None
        if path.is_file():
            try:
                saved = json.loads(path.read_text(encoding="utf8"))
                if (
                    saved["signature"] == signature
                    and saved["digest"]
                    == hashlib.sha256(dump(saved["trace"]).encode()).hexdigest()
                ):
                    audit.check(r, saved["trace"])
                    trace = saved["trace"]
                    reused += 1
            except (ValueError, KeyError, TypeError, IndexError):
                pass
        if trace is None:
            if model_entries:
                from hybrid import replay_case
                trace = replay_case(r, repo, audit, model_entries)
            else:
                trace = run_case(r, repo)
            audit.check(r, trace)
            record = dict(
                signature=signature,
                trace=trace,
                digest=hashlib.sha256(dump(trace).encode()).hexdigest(),
            )
            atomic(path, dump(record) + "\n")
        traces.append(trace)
        if progress and (i % 50 == 0 or i == len(ids)):
            print(f"{i}/{len(ids)} validated, {reused} resumed", flush=True)
    text = serialize([t["row"] for t in traces])
    if parse(text, ids) != [t["row"] for t in traces]:
        raise ValueError("CSV round trip")
    return traces, text


def run(sample=False, pilot=0):
    from evaluation.audit import Audit

    phase = "sample" if sample else "scored"
    reqs = requests(sample)
    if len(reqs) != (37 if sample else 500):
        raise ValueError("Request count")
    if pilot and not 0 < pilot < len(reqs):
        raise ValueError("Pilot size")
    signature = fingerprint(phase)
    base = HERE / "checkpoints"
    work = base / phase / signature
    from hybrid import load_cache
    entries = {} if sample else load_cache()["entries"]
    with lock(base):
        traces, text = generate(
            reqs[: pilot or None], work, signature, Audit(), Repository(), True, entries
        )
        if pilot:
            atomic(work / "pilot.csv", text)
            return
        if sample:
            atomic(base / "sample.csv", text)
            return
        if fingerprint(phase) != signature:
            raise ValueError("Inputs changed during execution")
        for t in traces:
            name = t["row"]["case_id"] + ".json"
            atomic(HERE / "traces" / name, (work / name).read_bytes())
        atomic(ROOT / "output.csv", text)
