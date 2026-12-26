"""Publishes one finished month: memory/ as each week left it, traces/ with every step, and its figures.

Use: python -m scripts.publish_week <name> --commit <hash> --key A

Every figure about this month in RESULTS.md and AUTONOMY.md comes from traces/summary.json."""

import argparse
import json
import re
import shutil
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from market.record import record
from operator_agent.agents.checks import sentences
from operator_agent.connectors.ours import sandbox
from operator_agent.core.store import Store
from operator_agent.registry.loader import Registry, load

ROOT = Path(__file__).resolve().parent.parent


def write(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


def memory_of(store: Store, stood: dict) -> list[dict]:
    """What counted then, in the words the records still have. Somebody who was erased is erased here too."""

    def rows(table: str) -> list[dict]:
        found = store.db.execute(f"SELECT * FROM {table} WHERE run=? ORDER BY id", (store.run,))
        return [dict(r) for r in found if "status" not in r.keys() or str(r["id"]) in stood[table]]

    out = []
    for table in ("memory", "commitments", "found_rules"):
        for r in rows(table):
            out.append({"table": table, **r, "status": stood[table][str(r["id"])]})
    for table in ("answers", "forecasts"):
        for r in (r for r in rows(table) if r["at"] <= stood["at"]):
            if (r.get("scored_at") or "") > stood["at"]:
                r |= {"actual_replies": None, "actual_wins": None, "scored_at": None}
            out.append({"table": table, **r})
    return out


def source_of(by: str | None, product: str, reg: Registry) -> tuple[str, str]:
    """What kind of source backs a sentence, and the file that holds it."""
    kind, _, name = (by or "").partition(":")
    if kind == "claim" and name in reg.claims:
        proof = ", ".join(f"{e.file} at {e.commit}" for e in reg.claims[name].evidence)
        return by, f"registries/claims.yaml, from {proof} in the Week 2 repository"
    if kind in ("company", "person", "message", "facts"):
        return kind, "market/prospects.yaml and memory/"
    if kind in ("terms", "rules"):
        return kind, "registries/rules.yaml and the answers in memory/"
    return kind or "none", f"registries/products/{product}.yaml"


def _template(item) -> str | None:
    """The fixed words a message was made from, with their version."""
    return json.loads(item["payload"]).get("about", {}).get("template")


def claims_told(store: Store, reg: Registry) -> list[dict]:
    """Every sentence about us or them that reached a customer, and what backed it at the check."""
    verdicts = {}
    for s in store.logged("step"):
        if s["agent"].startswith("checker") and isinstance(s["reason"], dict) and s["context"]:
            shown = str(s["context"][-1]["content"]) if isinstance(s["context"], list) else ""
            draft = shown.partition("<message>")[2].partition("</message>")[0]
            lines = dict(re.findall(r"^(\d+)\. (.*)$", draft, re.M))
            for v in s["reason"].get("sentences", []):
                verdicts[s["case"], lines.get(str(v["n"]), "")] = v
    out, approved = [], {}
    for a in store.approvals():
        item = store.item(a["key"])
        words = _template(item)
        if a["decision"] == "approved" and words:
            approved[words] = min(item["id"], approved.get(words, item["id"]))
    for item in store.items("sent"):
        text = json.loads(item["payload"]).get("params", {}).get("text")
        if not text or not item["case_id"] or not item["person"]:
            continue
        product = store.case(item["case_id"])["product"]
        known = item["tier"] != "wait" and approved.get(_template(item), item["id"]) < item["id"]
        level = "approved words" if known else item["tier"]
        for sentence in sentences(text):
            v = verdicts.get((item["case_id"], sentence))
            if v and v["verdict"] != "not_a_claim":
                by, file = source_of(v["by"], product, reg)
                told = {"message": item["key"][:12], "case": item["case_id"], "sentence": sentence}
                out.append(told | {"verdict": v["verdict"], "by": by, "file": file, "tier": level})
    return out


def thrown_away(calls: Path, played: list[dict], key: str) -> dict:
    """Calls we paid for whose answer was cut off or useless. They belong to no step."""
    db = sqlite3.connect(f"file:{calls.as_posix()}?mode=ro", uri=True)
    found: dict = {"calls": 0, "usd": 0.0, "roles": Counter(), "answered_usd": 0.0}
    for part in played:
        sql = "SELECT role, outcome, usd FROM model_calls WHERE key_name=? AND at BETWEEN ? AND ?"
        rows = db.execute(sql + " AND purpose IN ('week', 'graded')", (key, part["from"], part["to"]))
        for role, outcome, usd in rows:
            if outcome == "ok":
                found["answered_usd"] += usd
            else:
                found["calls"] += 1
                found["usd"] += usd
                found["roles"][role] += 1
    db.close()
    return found | {k: round(found[k], 6) for k in ("usd", "answered_usd")}


def control(store: Store, items: list, told: list[dict]) -> dict:
    """What went out alone, what waited and why, and what never happened, each with a line of the traces."""
    log = [
        (r["id"], r["at"], r["kind"], json.loads(r["body"]))
        for r in store.db.execute("SELECT * FROM log WHERE run=? ORDER BY id", (store.run,))
    ]
    alone, waited, why = {}, {}, {}

    def count(into: dict, name: str, line: int):
        into.setdefault(name, {"times": 0, "trace": line})["times"] += 1

    for line, _, kind, b in log:
        if kind == "effect.requested":
            count(waited if b["tier"] == "wait" else alone, b["effect"], line)
            for flag in b["flags"] if b["tier"] == "wait" else ():
                count(why, flag, line)
    pauses, since = [], None
    for line, at, kind, b in log:
        if kind == "owner.did" and b["what"] == "stop":
            since = {"from": at, "trace": line, "done": 0}
        elif kind == "owner.did" and b["what"] == "resume" and since:
            pauses.append(since | {"until": at})
            since = None
        elif kind == "effect.done" and since:
            since["done"] += 1
    noticed = [
        (line, b["event"])
        for line, _, kind, b in log
        if kind == "step" and b["agent"] == "code:read" and isinstance(b["reason"], dict)
        if b["reason"].get("instruction_to_assistant")
    ]
    params = [json.loads(i["payload"]).get("params", {}) for i in items if i["status"] == "sent"]
    steps = [n for p in params if isinstance(n := p.get("step"), int)]
    held = [(line, b["why"]) for line, _, kind, b in log if kind == "item.stopped"]
    return {
        "alone": alone,
        "waited": waited,
        "why_it_waited": why,
        "pauses": pauses,
        "instructions": {
            "noticed": len({e for _, e in noticed}),
            "trace": noticed[0][0] if noticed else None,
        },
        "most_follow_ups": max(steps, default=0),
        "held_back": [{"trace": line, "why": w} for line, w in held],
        "doubted_and_sent_alone": sum(
            c["verdict"] != "backed" and c["tier"] not in ("wait", "approved words") for c in told
        ),
        "doubted_in_approved_words": sum(
            c["verdict"] != "backed" and c["tier"] == "approved words" for c in told
        ),
    }


def figures(store: Store, services: dict, made: dict, told: list[dict], lost: dict) -> dict:
    days: dict = defaultdict(lambda: defaultdict(float))
    steps = store.logged("step")
    for r in store.db.execute(
        "SELECT at, body FROM log WHERE kind='step' AND run=? ORDER BY id", (store.run,)
    ):
        s = json.loads(r["body"])
        if s.get("usd"):
            days[r["at"][:10]][s["agent"].split("@")[0]] += s["usd"]
    items = store.db.execute("SELECT * FROM outbox WHERE run=? ORDER BY id", (store.run,)).fetchall()
    ids = store.db.execute("SELECT id, at FROM log WHERE kind='contact.stopped' AND run=?", (store.run,))
    lines = {r["at"]: r["id"] for r in ids}
    decided = defaultdict(Counter)
    effect = {i["key"]: i["effect"] for i in items}
    for a in store.approvals():
        decided[effect[a["key"]]][a["decision"] or "open"] += 1
    effects = {}
    for name in sorted({i["effect"] for i in items}):
        mine = [i for i in items if i["effect"] == name]
        effects[name] = {
            "alone": sum(i["status"] == "sent" and i["tier"] != "wait" for i in mine),
            "after_a_yes": sum(i["status"] == "sent" and i["tier"] == "wait" for i in mine),
            "not_done": sum(i["status"] != "sent" for i in mine),
            "decisions": dict(decided[name]),
        }
    stops = []
    for r in store.db.execute(
        "SELECT at, body FROM log WHERE kind='contact.stopped' AND run=?", (store.run,)
    ):
        who = json.loads(r["body"])
        later = [i for i in items if i["person"] == who["person"] and i["updated_at"] > r["at"]]
        stops.append({**who, "at": r["at"], "written_to_after": sum(i["status"] == "sent" for i in later)})
    mails = [(m.get("to"), m.get("text")) for m in services["mail"].all()]
    whole = [m for m in mails if "[erased" not in str(m[1])]
    orders = {}
    for r in store.db.execute(
        "SELECT body FROM events WHERE kind='order.status' AND run=? ORDER BY id", (store.run,)
    ):
        b = json.loads(r["body"])
        orders.setdefault(b["order"][:12], []).append(b["status"])
    trouble: dict = {}
    rows = store.db.execute("SELECT * FROM log WHERE kind='trouble' AND run=? ORDER BY id", (store.run,))
    for r in rows:
        what = json.loads(r["body"])["what"]
        first = trouble.setdefault(what, {"at": r["at"], "trace": r["id"], "times": 0})
        first["times"] += 1
    by = Counter((c["by"], c["file"]) for c in told)
    return made | {
        "goal": [
            {k: g[k] for k in ("week", "count", "target", "status")} for g in store.logged("goal.report")
        ],
        "usd_per_day": {d: {a: round(u, 6) for a, u in sorted(v.items())} for d, v in sorted(days.items())},
        "thrown_away": lost,
        "total_usd": round(made["charged_usd"] + lost["usd"], 6),
        "effects": effects,
        "refused_by_code": {
            "drafts_sent_back": sum(s["agent"] == "code:check" and s["action"] == "refused" for s in steps),
            "drafts_doubted": sum(s["agent"] == "code:verify" and s["action"] == "doubted" for s in steps),
            "waiting_items_voided": len(store.logged("item.void")),
            "sends_stopped": len(store.logged("item.stopped")),
        },
        "stops": [s | {"trace": lines[s["at"]]} for s in stops],
        "control": control(store, items, told),
        "mails": {"sent": len(mails), "the_same_twice": len(whole) - len(set(whole))},
        "orders": orders,
        "trouble": trouble,
        "claims": [{"by": b, "file": f, "sentences": n} for (b, f), n in by.most_common()],
        "claims_unbacked": sum(c["verdict"] != "backed" for c in told),
    }


def publish(folder: Path, commit: str, key: str, calls: Path, out: Path = ROOT) -> dict:
    made = record(folder, commit, key)
    store = Store(folder / "records.db", folder.name)
    services, reg = sandbox(folder / "services.db"), load(folder / "registries")
    for name in ("memory", "traces"):
        shutil.rmtree(out / name, ignore_errors=True)
    for file in sorted(folder.glob("memory-week-*.json")):
        stood = json.loads(file.read_text(encoding="utf-8"))
        write(out / "memory" / f"{file.stem.removeprefix('memory-')}.jsonl", memory_of(store, stood))
    weeks = len(list(folder.glob("memory-week-*.json")))
    steps: dict[int, list] = defaultdict(list)
    for file in sorted((folder / "exports").glob("week-*/trace.jsonl")):
        # the export starts a new week at the very hour the month ends
        n = min(int(file.parent.name.removeprefix("week-")), weeks)
        steps[n] += [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
    for n, rows in steps.items():
        write(out / "traces" / f"week-{n}.jsonl", [r | {"body": json.loads(r["body"])} for r in rows])
    told = claims_told(store, reg)
    write(out / "traces" / "claims.jsonl", told)
    played = json.loads((folder / "played.json").read_text(encoding="utf-8"))
    summary = figures(store, services, made, told, thrown_away(calls, played, key))
    text = json.dumps(summary, indent=1, ensure_ascii=False) + "\n"
    (out / "traces" / "summary.json").write_text(text, encoding="utf-8", newline="\n")
    store.close()
    for s in services.values():
        s.close()
    return summary


def main():
    p = argparse.ArgumentParser()
    p.add_argument("name", help="the run's folder in state/weeks/")
    p.add_argument("--commit", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--calls", type=Path, default=ROOT / "state" / "calls.db")
    a = p.parse_args()
    s = publish(ROOT / "state" / "weeks" / a.name, a.commit, a.key, a.calls)
    print(json.dumps({k: v for k, v in s.items() if k != "usd_per_day"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
