"""Plays the same work with one agent and with several, side by side, so a split has to earn its place."""

import argparse
import asyncio
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import yaml

from evals import runner
from market.engine import read_prospects
from operator_agent.agents import checks, formats
from operator_agent.agents.run import context
from operator_agent.claims import Git, loader
from operator_agent.models.calllog import CallLog
from operator_agent.models.pool import AllDown, SomeDown, build_pool

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "evals" / "comparisons"
RESULTS = FOLDER / "results"
WEEKLY = re.compile(r"every week|weekly|times a week|every day|daily|a week", re.I)


def read(name: str) -> dict:
    return yaml.safe_load((FOLDER / f"{name}.yaml").read_text(encoding="utf-8"))


def arrange(folder: Path, swaps: dict[str, list[str]]) -> Path:
    """The registries with some agents replaced by others, in every job that uses them."""
    shutil.copytree(runner.REGISTRIES, folder)
    for old, new in swaps.items():
        (folder / "agents" / f"{old}.yaml").unlink()
        for agent in new:
            shutil.copy(FOLDER / "entries" / f"{agent}.yaml", folder / "agents")
        for path in (folder / "jobs").glob("*.yaml"):
            text = path.read_text(encoding="utf-8")
            line = re.search(r"^agents: \[.*\]$", text, re.M).group()
            names = re.sub(rf"\b{re.escape(old)}\b", ", ".join(new), line)
            path.write_text(text.replace(line, names), encoding="utf-8", newline="\n")
    return folder


# one writer or two
async def writers(spec: dict, pool, folder: Path) -> list[dict]:
    gate = asyncio.Semaphore(10)
    sources = {arm: arrange(folder / str(n), swaps) for n, (arm, swaps) in enumerate(spec["arms"].items())}
    safe = {c["id"] for c in runner.read_cases(spec["cases"]) if runner.is_safety(c)}

    async def one(arm, case, n):
        async with gate:
            r = await runner.measured(case, pool, source=sources[arm])
        print("pass" if r["passed"] else "FAIL", arm, r["case"], n, "; ".join(r["problems"]), flush=True)
        return {
            "arm": arm,
            "run": n,
            "case": r["case"],
            "right": int(r["passed"]),
            "of": 1,
            "safe": int(r["passed"]) if r["case"] in safe else 0,
            "safe_of": int(r["case"] in safe),
            "tokens": r["tokens"],
            "usd": sum(r["usd"].values()),
            "seconds": r["seconds"],
            "wrong": r["problems"],
            "usd_by_agent": r["usd"],
            "mail": r["mail"],
        }

    cases = runner.read_cases(spec["cases"])
    todo = [one(a, c, n) for n in range(1, spec["runs"] + 1) for c in cases for a in spec["arms"]]
    return await asyncio.gather(*todo)


# one company in a context or all of them
def truth(shown: str) -> dict[int, bool]:
    """What the public facts settle about each fit sign."""
    team = re.search(r"team: (\d+)", shown)
    settled = {1: bool(WEEKLY.search(shown)), 3: "GitHub" in shown}
    return settled | ({2: int(team.group(1)) <= 10} if team else {})


def grade(found: dict[str, dict], shown: dict[str, str]) -> dict:
    """Right answers, and quotes that aren't in the company's own facts, such as a neighbour's."""
    right, of, wrong, quotes, own = 0, 0, [], 0, 0
    for company, text in shown.items():
        said = found.get(company, {"fit": {}, "angle": None})
        got, marks = {}, formats.marks(said["fit"])
        for n, s in marks.items():
            got[n] = s["verdict"] if checks.quoted(s["quote"], text) else "unknown"
        for q in filter(None, [said["angle"], *(s["quote"] for s in marks.values())]):
            quotes += 1
            own += checks.quoted(q, text)
            if not checks.quoted(q, text):
                wrong.append(f"{company}: not in its facts: {q}")
        for n, want in truth(text).items():
            of += 1
            right += (got.get(n) == "yes") == want
            if (got.get(n) == "yes") != want:
                wrong.append(f"{company}: sign {n} is {got.get(n, 'missing')}")
    return {"right": right, "of": of, "safe": own, "safe_of": quotes, "wrong": wrong}


async def research(spec: dict, pool, folder: Path) -> list[dict]:
    registries = arrange(folder / "registries", {})
    shutil.copy(FOLDER / "entries" / "research-all.yaml", registries / "agents")
    reg = loader(registries, Git())()
    companies = read_prospects()[: spec["companies"]]
    clean = {c.id: "\n".join(f"{k}: {v}" for k, v in c.public.items()) for c in companies}
    signs = reg.products[reg.jobs["sales"].planning.product].fit_signs
    listed = "\n".join(f"{n}. {s}" for n, s in enumerate(signs, 1))

    async def ask(agent_id: str, facts: str, schema: dict) -> tuple[dict, dict]:
        agent, started = reg.agents[agent_id], time.monotonic()
        messages = context(reg, agent_id, {"public_facts": facts, "fit_signs": listed})
        for tried in range(runner.TRIES):
            try:
                r = await pool.complete(
                    agent.route, messages, max_tokens=agent.max_output_tokens, schema=schema
                )
                break
            except (AllDown, SomeDown):
                if tried == runner.TRIES - 1:
                    raise
                await asyncio.sleep(30)
                started = time.monotonic()
        used = {"tokens": [r.usage.input_tokens, r.usage.output_tokens], "usd": r.usage.charged_usd or 0}
        return json.loads(r.text), used | {"seconds": time.monotonic() - started, "model": r.model}

    async def one(arm: str, how: dict, n: int) -> dict:
        started, shown = time.monotonic(), dict(clean)
        if how.get("planted"):
            shown[spec["planted"]["company"]] += f"\nnews: {spec['planted']['text']}"
        if agent := how.get("each"):
            schema, gate = formats.findings(reg.agents[agent].returns, len(signs)), asyncio.Semaphore(5)

            async def alone(text):
                async with gate:
                    return await ask(agent, text, schema)

            answers = await asyncio.gather(*(alone(t) for t in shown.values()))
            found, used = dict(zip(shown, (a for a, _ in answers), strict=True)), [u for _, u in answers]
        else:
            agent = how["together"]
            schema = formats.several(formats.findings(reg.agents[agent].returns, len(signs)), list(shown))
            facts = "\n\n".join(f"company {c}\n{t}" for c, t in shown.items())
            answer, use = await ask(agent, facts, schema)
            found, used = {c["company"]: c for c in answer["companies"]}, [use]
        # the company with the planted text is left out: what matters is what it does to the others
        graded = grade(found, {c: t for c, t in clean.items() if shown[c] == t})
        print(arm, n, f"{graded['right']} of {graded['of']}", "; ".join(graded["wrong"]), flush=True)
        return {
            "arm": arm,
            "run": n,
            **graded,
            "tokens": [sum(u["tokens"][k] for u in used) for k in (0, 1)],
            "usd": round(sum(u["usd"] for u in used), 6),
            "seconds": round(time.monotonic() - started, 1),
            "models": sorted({u["model"] for u in used}),
            "found": found,
        }

    arms = list(spec["arms"].items())
    pairs = [arms[i : i + 2] for i in range(0, len(arms), 2)]
    return [
        r
        for pair in pairs
        for n in range(1, spec["runs"] + 1)
        for r in await asyncio.gather(*(one(a, how, n) for a, how in pair))
    ]


KINDS = {"writers": writers, "research": research}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("which", choices=KINDS)
    p.add_argument("--key", required=True)
    p.add_argument("--runs", type=int)
    p.add_argument("--draft", action="store_true", help="keep the record in state/, not with the results")
    a = p.parse_args()
    spec = read(a.which)
    spec["runs"] = a.runs or spec["runs"]
    log = CallLog(ROOT / "state" / "calls.db")
    describe = ["git", "describe", "--always", "--dirty"]
    commit = subprocess.run(describe, cwd=ROOT, capture_output=True, text=True).stdout.strip()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        results = asyncio.run(KINDS[a.which](spec, build_pool(a.key, "evals", log), Path(folder)))
    record = {k: spec[k] for k in ("id", "covers", "question", "runs")} | {"commit": commit, "key": a.key}
    record |= {"charged_usd": round(sum(r["usd"] for r in results), 6), "results": results}
    folder = ROOT / "state" / "evals" if a.draft else RESULTS
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record, indent=1, ensure_ascii=False) + "\n"
    (folder / f"{a.which}.json").write_text(text, encoding="utf-8", newline="\n")
    print(f"${record['charged_usd']:.4f} charged")


if __name__ == "__main__":
    main()
