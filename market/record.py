"""Turns a finished sales week into a small record for RESULTS.md, counted from its own records."""

import argparse
import json
from collections import Counter
from pathlib import Path

from operator_agent.connectors.ours import sandbox
from operator_agent.core.store import Store

ROOT = Path(__file__).resolve().parent.parent
WEEKS = ROOT / "evals" / "weeks"


def record(folder: Path, commit: str, key: str) -> dict:
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    db_run = "SELECT run, now FROM clock"
    store = Store(folder / "records.db", "")
    store.run, ended = store.db.execute(db_run).fetchone()
    services = sandbox(folder / "services.db")
    steps = [s for s in store.logged("step") if "context" in s]
    cost: dict[str, float] = {}
    for s in steps:
        agent = s["agent"].split("@")[0]
        cost[agent] = cost.get(agent, 0) + (s["usd"] or 0)
    decided = Counter(a["decision"] or "open" for a in store.db.execute("SELECT decision FROM approvals"))
    replies = store.db.execute("SELECT COUNT(*) FROM events WHERE kind='message.in'").fetchone()[0]
    forecasts = store.db.execute(
        "SELECT at, expected_replies, actual_replies, expected_wins, actual_wins FROM forecasts ORDER BY id"
    )
    verified = Counter(s["action"] for s in store.logged("step") if s["agent"] == "code:verify")
    made = {
        "name": folder.name,
        "commit": commit,
        "key": key,
        "ended": ended,
        "right": report["right"],
        "of": report["of"],
        "wrong": report["wrong"],
        "ends": dict(Counter(p["end"] for p in report["prospects"]).most_common()),
        "misplaced": [f"{p['prospect']}: {p['end']}, {p['why']}" for p in report["prospects"] if not p["ok"]],
        "messages_sent": len(services["mail"].all()),
        "messages_received": replies,
        "calls_booked": len(services["calendar"].all()),
        "pilots_ordered": len(services["delivery"].all()),
        "approvals": dict(decided),
        "drafts_doubted": [verified["doubted"], sum(verified.values())],
        "changes_used": len(store.logged("change.used")),
        "forecasts": [dict(f) for f in forecasts],
        "model_calls": len(steps),
        "agents": dict(Counter(s["agent"].split("@")[0] for s in steps)),
        "usd": {k: round(v, 6) for k, v in sorted(cost.items())},
        "charged_usd": round(sum(cost.values()), 6),
    }
    if permits := store.logged("run.permitted"):
        made["permit"] = {
            k: permits[-1][k] for k in ("gate", "mode", "degraded", "owner_decided") if k in permits[-1]
        }
    if needs := report.get("needs"):
        made["needs"] = {"of": len(needs)} | {
            k: sum(n[k] for n in needs) for k in ("clear", "kept", "confirmed", "questions")
        }
    store.close()
    for s in services.values():
        s.close()
    return made


def main():
    p = argparse.ArgumentParser()
    p.add_argument("name", help="the run's folder in state/weeks/")
    p.add_argument("--commit", required=True)
    p.add_argument("--key", required=True)
    a = p.parse_args()
    WEEKS.mkdir(parents=True, exist_ok=True)
    made = record(ROOT / "state" / "weeks" / a.name, a.commit, a.key)
    text = json.dumps(made, indent=1, ensure_ascii=False) + "\n"
    (WEEKS / f"{a.name}.json").write_text(text, encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
