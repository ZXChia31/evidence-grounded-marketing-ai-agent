"""Stage only known solution paths. Test a clean extraction before publishing."""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]
ROOT = CODE.parent
STAGE = ROOT / "submission-stage"
BASE = [
    "agent.py",
    "hybrid.py",
    "hybrid_live.py",
    "batch.py",
    "creative.py",
    "diagnostics.py",
    "evidence.py",
    "experiments.py",
    "ideas.py",
    "main.py",
    "planning.py",
    "policy.py",
    "provider.py",
    "report.py",
    "config.example.json",
    "observations.json",
    "placement_rules.json",
    "README.md",
    "requirements.txt",
]
EVAL = [
    "main.py",
    "audit.py",
    "claims.py",
    "verification.py",
    "samples.py",
    "package.py",
    "usage_report.md",
    "evaluation.md",
]
TESTS = [
    "test_claims.py",
    "test_hybrid.py",
    "test_invariants.py",
    "test_followups.py",
    "test_batch.py",
    "test_policy.py",
    "test_creative.py",
    "test_engine.py",
]


def verify(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    subprocess.run([sys.executable, "code/evaluation/main.py"], cwd=ROOT, check=True)
    paths = BASE + ["evaluation/" + n for n in EVAL] + ["tests/" + n for n in TESTS]
    if (CODE / "model_responses.json").is_file():
        paths += ["model_responses.json"]
    traces = sorted((CODE / "traces").glob("case_*.json"))
    verify(len(traces) == 500, "trace coverage")
    paths += ["traces/" + p.name for p in traces]
    STAGE.mkdir(exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="release-", dir=STAGE))
    archive = stage / "code.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in paths:
            p = CODE / name
            verify(
                p.resolve().is_relative_to(CODE) and not p.is_symlink(),
                "path outside code",
            )
            raw = p.read_bytes()
            verify(
                not re.search(
                    rb"AIza[\w-]{30,}|sk-[\w-]{30,}|-{5}BEGIN .*PRIVATE KEY|gh[pousr]_[a-zA-Z0-9]{30,}",
                    raw,
                ),
                "credential pattern",
            )
            item = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            target = stage / "files" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            z.writestr(item, target.read_bytes())
    replay = stage / "replay"
    with zipfile.ZipFile(archive) as z:
        verify(z.namelist() == paths and not z.testzip(), "archive membership or CRC")
        z.extractall(replay / "code")
    # Reuse exactly the kickoff inputs. No prior checkpoint or output file.
    (replay / "dataset").symlink_to(ROOT / "dataset", target_is_directory=True)
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL")}
    env["PYTHONHASHSEED"] = "31"
    for tool in ["code/main.py", "code/evaluation/main.py"]:
        subprocess.run([sys.executable, tool], cwd=replay, check=True, env=env)
    for path in [
        "output.csv",
        "code/evaluation/evaluation.md",
        "code/evaluation/usage_report.md",
    ]:
        verify(
            digest(ROOT / path) == digest(replay / path), "Replay differs in " + path
        )
    for p in traces:
        verify(
            digest(p) == digest(replay / "code/traces" / p.name),
            "Replay differs in " + p.name,
        )
    dest = ROOT / "code.zip"
    if dest.exists():
        dest.replace(stage / "previous-code.zip")
    archive.replace(dest)
    print(
        f"Checked {len(paths)} members and full byte-identical replay in {stage.name}."
    )
    print("code.zip SHA-256", digest(dest))


if __name__ == "__main__":
    run()
