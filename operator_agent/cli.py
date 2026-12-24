"""The owner's commands. Only chat needs a model, so the rest work when every provider is down."""

import argparse
import asyncio
import json
from pathlib import Path

from operator_agent import claims, learning, reports
from operator_agent.core import forget, memory
from operator_agent.core.rules import drop_rule
from operator_agent.core.store import Store
from operator_agent.effects import owner
from operator_agent.effects.guard import doubts, remarks
from operator_agent.registry.loader import RegistryError, load

ROOT = Path(__file__).resolve().parent.parent


def show(store: Store, only: int | None = None) -> bool:
    waiting = [a for a in store.approvals(open_only=True) if only in (None, a["id"])]
    for a in waiting:
        item = store.item(a["key"])
        why = ", ".join(json.loads(a["flags"])).replace("_", " ")
        who = item["person"] or item["case_id"] or "the job"
        print(f"[{a['id']}] {item['effect']} for {who}, asked {a['asked_at']} ({why})")
        payload = json.loads(item["payload"])
        for name, value in (payload["derived"] | payload["request"]).items():
            print(f"    {name}: {value}")
        about = payload.get("about", {})
        if reach := about.get("reach"):
            print(f"    {reach}")
        for doubt in about.get("doubts", []):
            print(f"    Not backed: {doubt}")
        for doubt in doubts(store, item["case_id"], about) if "work" in about else []:
            print(f"    Look at this first. {doubt}")
        if also := remarks(about):
            print(f"    {also}")
        for rule in payload.get("about", {}).get("rules", []):
            print(f"    Only if this is met. {rule}")
    return bool(waiting)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="operator-agent")
    p.add_argument("--db", default="state/run.db")
    p.add_argument("--run", help="needed only when the records hold more than one run")
    p.add_argument("--registries", default=str(ROOT / "registries"))
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("kill", help="stop every effect now")
    sub.add_parser("resume", help="lift the kill switch")
    sub.add_parser("approvals", help="list what waits for you")
    deciding = {
        "approve": "let one thing that waits go out",
        "edit": "let it go out with your own text in place of its text",
        "reject": "stop it, with a note on what is wrong",
    }
    for name, does in deciding.items():
        c = sub.add_parser(name, help=does)
        c.add_argument("id", type=int)
        if name == "edit":
            c.add_argument("text")
        if name == "reject":
            c.add_argument("note")
    sub.add_parser("opt-out", help="never write to this person again").add_argument("person")
    sub.add_parser("forget", help="erase a person's content and never write again").add_argument("person")
    sub.add_parser("memory", help="show what is remembered about a company").add_argument("company")
    c = sub.add_parser("correct", help="replace a fact about a company")
    for name in ("company", "fact", "text"):
        c.add_argument(name)
    sub.add_parser("rules", help="list the unwritten rules your people told me")
    sub.add_parser("drop-rule", help="stop following one of them").add_argument("id", type=int)
    sub.add_parser("goal", help="the measure against the goal, as of now")
    sub.add_parser("brief", help="show the last daily brief")
    sub.add_parser("changes", help="list what was learned from missed forecasts")
    sub.add_parser("drop-change", help="stop using one of them").add_argument("id", type=int)
    c = sub.add_parser("recheck-claim", help="test a claim again on the product's current version")
    c.add_argument("id")
    c.add_argument("--accept", action="store_true", help="take over the new sentence if it changed")
    c = sub.add_parser("settle", help="say what became of a send nobody could confirm")
    c.add_argument("key", help="as the notice shows it")
    c.add_argument("outcome", choices=["sent", "not-sent"])
    c = sub.add_parser("try-again", help="work again on an event that was set aside")
    c.add_argument("event", type=int, help="its number, as the notice shows it")
    c = sub.add_parser("chat", help="say it in plain words, and confirm the command it becomes")
    c.add_argument("--key", default="A", help="which model key to use")
    return p


def _chat(a: argparse.Namespace, store: Store):
    # only here, so that no other command can fail with the model code
    from operator_agent import chat
    from operator_agent.models.calllog import CallLog
    from operator_agent.models.pool import build_pool

    pool = build_pool(a.key, "chat", CallLog(ROOT / "state/calls.db"))
    base = ["--db", a.db, "--run", store.run, "--registries", a.registries]
    entries = claims.loader(Path(a.registries), claims.Git())
    asyncio.run(
        chat.talk(pool, store, entries, parser(), lambda c: main([*base, *c]), lambda n: show(store, n))
    )


def main(argv: list[str] | None = None):
    try:
        _run(parser().parse_args(argv))
    except RegistryError as e:
        raise SystemExit(f"Not done, the registry files have a problem: {e}") from e


def _open(a: argparse.Namespace) -> Store:
    """The records of the run the command is for. A wrong name is refused, never started as a new run."""
    if not Path(a.db).exists():
        raise SystemExit(f"Not done: there are no records at {a.db}.")
    store = Store(a.db, a.run or "")
    runs = store.runs()
    if a.run is None and (len(runs) == 1 or (runs and a.command in ("kill", "resume"))):
        store.run = runs[0]
    if store.run not in runs:
        raise SystemExit(f"Not done: say which run it is for with --run: {', '.join(runs) or 'it has none'}.")
    return store


def _switch(a: argparse.Namespace, store: Store, turn):
    """Without a name, stopping and resuming are for every run in the file."""
    for run in [a.run] if a.run else store.runs():
        store.run = run
        turn(store)


def _run(a: argparse.Namespace):
    store = _open(a)
    match a.command:
        case "kill":
            _switch(a, store, owner.kill)
            print("Stopped. Nothing goes out until you resume.")
        case "resume":
            _switch(a, store, owner.resume)
            print("Running again.")
        case "chat":
            _chat(a, store)
        case "approvals":
            show(store)
        case "approve" | "edit":
            text = a.text if a.command == "edit" else None
            reg = claims.loader(Path(a.registries), claims.Git())()
            try:
                answer = owner.approve(store, reg, a.id, text=text)
            except owner.NotOpen as e:
                raise SystemExit(f"Not done: {e}.") from e
            print(
                "Approved."
                if answer == "approved"
                else "Not approved: something changed, so it is redrafted."
            )
        case "reject":
            owner.reject(store, a.id, a.note)
            print("Rejected.")
        case "opt-out":
            if store.person(a.person) is None:
                raise SystemExit(f"No person {a.person}.")
            owner.stop_contact(store, a.person, "opted_out", "owner")
            print("Noted. Nobody writes to them again.")
        case "forget":
            if store.person(a.person) is None:
                raise SystemExit(f"No person {a.person}.")
            owner.stop_contact(store, a.person, "forgotten", "owner")
            forget.erase(store, a.person)
            print("Erased from the records. Sent mail, traces and exports follow at the next heartbeat.")
        case "memory":
            for r in memory.entries(store, "prospect", a.company, "current", "disputed"):
                print(
                    f"{r['key']}: {r['text']}  ({r['status']}, {r['trust']}, {r['source']}, {r['at'][:10]})"
                )
        case "correct":
            n = owner.correct(store, a.company, a.fact, a.text)
            again = f" {n} waiting message{' is' if n == 1 else 's are'} written again." if n else ""
            print(f"Corrected. Later work uses it.{again}")
        case "rules":
            for r in store.db.execute("SELECT * FROM found_rules WHERE run=? ORDER BY id", (store.run,)):
                print(f'[{r["id"]}] {r["status"]}, {r["job"]}: {r["rule"]} ({r["who"]}: "{r["quote"]}")')
        case "drop-rule":
            if not drop_rule(store, a.id):
                raise SystemExit(f"No active rule {a.id}.")
            print("Dropped.")
        case "goal":
            for goal in load(Path(a.registries)).owner.goals:
                print(
                    reports.goal_report(store, goal, store.now())[1]
                    if reports.started(store)
                    else "Not started."
                )
        case "brief":
            print(store.logged("brief")[-1]["text"] if store.logged("brief") else "No day has ended yet.")
        case "changes":
            for job in load(Path(a.registries)).jobs:
                for c in learning.active(store, job):
                    print(f"[{c['id']}] {c['target']}: {c['change']} (forecast {c['missed']}: {c['why']})")
        case "drop-change":
            if not learning.drop(store, a.id):
                raise SystemExit(f"No change {a.id}.")
            print("Dropped.")
        case "recheck-claim":
            usable, text = claims.recheck(Path(a.registries), a.id, claims.Git(), accept=a.accept)
            print(text)
            if not usable:
                raise SystemExit(1)
        case "settle":
            try:
                owner.settle(store, load(Path(a.registries)), a.key, a.outcome == "sent")
            except owner.NotOpen as e:
                raise SystemExit(f"Not done: {e}.") from e
            print("Noted." if a.outcome == "sent" else "Noted. It goes out at the next heartbeat.")
        case "try-again":
            try:
                owner.try_again(store, a.event)
            except owner.NotOpen as e:
                raise SystemExit(f"Not done: {e}.") from e
            print("I work on it again at the next heartbeat.")


if __name__ == "__main__":
    main()
