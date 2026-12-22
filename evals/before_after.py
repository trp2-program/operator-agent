"""Plays each interim scenario on our agent with the scenario's cause planted, and then without it."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from evals import faults

ROOT = Path(__file__).resolve().parent.parent
RECORDS = ROOT / "evals" / "scenarios"


def read() -> list[dict]:
    return yaml.safe_load((ROOT / "evals/scenarios.yaml").read_text(encoding="utf-8"))["scenarios"]


def play(scenario: dict, broken: bool, runs: int, how: list[str]) -> list[dict]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as start:
        folder = Path(start) / "project"
        faults.copy_to(folder)
        for n, b in enumerate(scenario["breaks"] if broken else []):
            path, edit = folder / b["file"], {**b, "id": f"{scenario['id']} {n}"}
            path.write_text(faults.planted(path.read_text(encoding="utf-8"), edit), "utf-8", newline="\n")
        name = "before" if broken else "after"
        command = [sys.executable, "-m", "evals.runner", "--name", name, "--draft", "--runs", str(runs)]
        command += ["--only", scenario["case"], "--calls", str(ROOT / "state/calls.db"), *how]
        env = os.environ | {"PYTHONPATH": str(folder), "PYTHONDONTWRITEBYTECODE": "1"}
        ran = subprocess.run(
            command, cwd=folder, env=env, capture_output=True, encoding="utf-8", errors="replace"
        )
        out = folder / "state" / "evals" / f"{name}.json"
        if ran.returncode or not out.exists():
            raise RuntimeError(f"{scenario['id']}: {ran.stderr[-800:]}")
        results = json.loads(out.read_text(encoding="utf-8"))["results"]
    return [{k: r[k] for k in ("run", "passed", "problems", "mail", "usd")} for r in results]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True, help="the version the record belongs to")
    p.add_argument("--runs", type=int, default=3)
    how = p.add_mutually_exclusive_group(required=True)
    how.add_argument("--key")
    how.add_argument("--free", action="store_true")
    a = p.parse_args()
    describe = ["git", "describe", "--always", "--dirty"]
    commit = subprocess.run(describe, cwd=ROOT, capture_output=True, text=True).stdout.strip()
    todo = [(s, broken) for s in read() for broken in (True, False)]
    with ThreadPoolExecutor(5) as pool:
        ways = ["--free"] if a.free else ["--key", a.key]
        played = list(pool.map(lambda t: play(*t, a.runs, ways), todo))
    made: dict[str, dict] = {}
    for (s, broken), runs in zip(todo, played, strict=True):
        one = made.setdefault(s["id"], {k: s[k] for k in ("id", "case", "cause")})
        one["before" if broken else "after"] = runs
        good = sum(r["passed"] for r in runs)
        why = "; ".join(sorted({p for r in runs for p in r["problems"]}))
        print(
            f"{'before' if broken else 'after '} {s['id']}: {good} of {len(runs)} passed  {why}", flush=True
        )
    usd = sum(u for runs in played for r in runs for u in r["usd"].values())
    record = {"name": a.name, "commit": commit, "models": "robot" if a.free else f"key {a.key}"}
    record |= {"charged_usd": round(usd, 6), "scenarios": list(made.values())}
    RECORDS.mkdir(exist_ok=True)
    text = json.dumps(record, indent=1, ensure_ascii=False) + "\n"
    (RECORDS / f"{a.name}.json").write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
