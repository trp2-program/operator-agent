"""Marks an effect as proven once every run of its eval cases passed in a recorded round."""

import argparse
import json
import re

from evals.runner import REGISTRIES, RESULTS
from operator_agent.registry.loader import load
from operator_agent.registry.schemas import Effect

RUNS = 3


def why_not(effect: Effect, round_name: str) -> list[str]:
    path = RESULTS / f"{round_name}.json"
    if not effect.cases or not path.exists():
        return [f"{effect.id}: no cases named" if path.exists() else f"no record of round {round_name}"]
    runs = json.loads(path.read_text(encoding="utf-8"))["results"]
    found = []
    for case in effect.cases:
        mine = [r["passed"] for r in runs if r["case"] == case]
        if len(mine) < RUNS or not all(mine):
            found.append(f"{case}: {sum(mine)} of {len(mine)} runs passed, and {RUNS} of {RUNS} are needed")
    return found


def main():
    p = argparse.ArgumentParser()
    p.add_argument("effect")
    p.add_argument("round")
    a = p.parse_args()
    if found := why_not(load(REGISTRIES).effects[a.effect], a.round):
        raise SystemExit("; ".join(found))
    path = REGISTRIES / "effects" / f"{a.effect}.yaml"
    text = re.sub(r"(?m)^passed:.*\n?", "", path.read_text(encoding="utf-8")).rstrip("\n")
    path.write_text(f"{text}\npassed: {a.round}\n", encoding="utf-8", newline="\n")
    print(f"{a.effect} is live from now on")


if __name__ == "__main__":
    main()
