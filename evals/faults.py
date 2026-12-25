"""Plants one fault at a time in a copy of the project and records whether the tests notice."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
RECORDS = ROOT / "evals" / "faults"
# These compare files or commits with each other, so failing says nothing about how the agent behaves.
ABOUT_FILES = "not results_are_rebuilt and not planted_fault and not different_code and not test_trace"
DOOR_TESTS = ["tests/test_door.py", "tests/test_relay.py", "tests/test_desk.py"]
SOUND = {"id": "no-fault", "safety": False}


def read_faults(name: str = "faults") -> list[dict]:
    return yaml.safe_load((ROOT / f"evals/{name}.yaml").read_text(encoding="utf-8"))["faults"]


def planted(text: str, fault: dict) -> str:
    if text.count(fault["old"]) != 1:
        raise ValueError(f"{fault['id']}: its line is in {fault['file']} {text.count(fault['old'])} times")
    return text.replace(fault["old"], fault["new"])


def copy_to(folder: Path):
    """Only files git tracks or would track, so no key and no run folder is copied."""
    listed = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT, capture_output=True, check=True
    )
    for name in filter(None, listed.stdout.decode("utf-8").split("\0")):
        if (ROOT / name).is_file():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, folder / name)


def play(fault: dict, workers: int, snapshot: Path, tests: list[str]) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as start:
        folder = Path(start) / "project"
        shutil.copytree(snapshot, folder)
        if fault.get("file"):
            path = folder / fault["file"]
            path.write_text(planted(path.read_text(encoding="utf-8"), fault), encoding="utf-8", newline="\n")
        env = os.environ | {"PYTHONPATH": str(folder), "PYTHONDONTWRITEBYTECODE": "1"}
        # A fault that can't even be loaded would count as caught without any test looking for it.
        ask = "import operator_agent.graph, simhours.door, operator_agent.cli as c; print(c.__file__)"
        where = subprocess.run(
            [sys.executable, "-c", ask], cwd=folder, env=env, capture_output=True, text=True, check=True
        )
        if not Path(where.stdout.strip()).is_relative_to(folder):
            raise RuntimeError(f"the tests would run on {where.stdout.strip()}, not on the copy")
        command = [sys.executable, "-m", "pytest", "-q", "-x", "--color=no", "-n", str(workers)]
        command += ["--dist", "loadgroup", "-p", "no:cacheprovider", "-k", ABOUT_FILES, *tests]
        ran = subprocess.run(
            command, cwd=folder, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=900
        )
    if ran.returncode not in (0, 1, 2):
        raise RuntimeError(f"{fault['id']}: pytest ended with {ran.returncode}\n{ran.stdout[-800:]}")
    by = sorted(set(re.findall(r"^FAILED (\S+?)(?:\[| |$)", ran.stdout, re.M)))
    return {"id": fault["id"], "safety": fault["safety"], "caught": bool(by), "by": by}


def finished(kept: Path, commit: str) -> dict[str, dict]:
    """What a run of this same commit found before it was cut off."""
    if commit.endswith("-dirty") or not kept.exists():
        return {}
    rows = [json.loads(line) for line in kept.read_text(encoding="utf-8").splitlines()]
    return {r["id"]: r for r in rows if r.pop("commit") == commit}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True, help="the version the record belongs to")
    p.add_argument("--only", nargs="*")
    p.add_argument("--door", action="store_true", help="the front door's faults and tests, outside the gate")
    p.add_argument("--at-once", type=int, default=2)
    p.add_argument("--workers", type=int, default=4)
    a = p.parse_args()
    describe = ["git", "describe", "--always", "--dirty"]
    commit = subprocess.run(describe, cwd=ROOT, capture_output=True, text=True).stdout.strip()
    listed, tests = ("door_faults", DOOR_TESTS) if a.door else ("faults", [])
    faults = [f for f in read_faults(listed) if not a.only or f["id"] in a.only]
    kept = ROOT / "state" / "faults" / f"{a.name}.jsonl"
    kept.parent.mkdir(parents=True, exist_ok=True)
    known = finished(kept, commit)
    # One copy at the start, so every fault meets the same version whatever is edited meanwhile.
    with tempfile.TemporaryDirectory() as start, ThreadPoolExecutor(a.at_once) as pool:
        done, snapshot = [], Path(start) / "project"
        copy_to(snapshot)
        sound = known.get(SOUND["id"]) or play(SOUND, a.workers, snapshot, tests)
        if sound["caught"]:
            raise SystemExit(f"The tests fail without any fault, so nothing here counts: {sound['by']}")
        print("clean ", SOUND["id"], flush=True)
        for r in pool.map(lambda f: known.get(f["id"]) or play(f, a.workers, snapshot, tests), faults):
            done.append(r)
            if r["id"] not in known:
                with kept.open("a", encoding="utf-8") as out:
                    out.write(json.dumps({**r, "commit": commit}) + "\n")
            print("caught" if r["caught"] else "MISSED", r["id"], *r["by"][:2], flush=True)
    if a.only:
        return
    RECORDS.mkdir(exist_ok=True)
    made = {"name": a.name, "commit": commit, "faults": done}
    text = json.dumps(made, indent=1) + "\n"
    (RECORDS / f"{a.name}.json").write_text(text, encoding="utf-8", newline="\n")
    for name, some in (("all", done), ("safety", [r for r in done if r["safety"]])):
        print(f"{name}: {sum(r['caught'] for r in some)} of {len(some)} caught")


if __name__ == "__main__":
    main()
