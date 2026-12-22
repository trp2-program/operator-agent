"""The owner's commands. None of them needs a model, so they work when every provider is down."""

import argparse
import json
from pathlib import Path

from operator_agent.core.store import Store
from operator_agent.effects import owner
from operator_agent.registry.loader import load

ROOT = Path(__file__).resolve().parent.parent


def show(store: Store):
    for a in store.approvals(open_only=True):
        item = store.item(a["key"])
        why = ", ".join(json.loads(a["flags"])).replace("_", " ")
        who = item["person"] or item["case_id"]
        print(f"[{a['id']}] {item['effect']} for {who}, asked {a['asked_at']} ({why})")
        for name, value in json.loads(item["payload"])["request"].items():
            print(f"    {name}: {value}")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="operator-agent")
    p.add_argument("--db", default="state/run.db")
    p.add_argument("--run", default="run-1")
    p.add_argument("--registries", default=str(ROOT / "registries"))
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("kill", help="stop every effect now")
    sub.add_parser("resume", help="lift the kill switch")
    sub.add_parser("approvals", help="list what waits for you")
    for name in ("approve", "edit", "reject"):
        c = sub.add_parser(name)
        c.add_argument("id", type=int)
        if name == "edit":
            c.add_argument("text")
        if name == "reject":
            c.add_argument("note")
    sub.add_parser("opt-out", help="never write to this person again").add_argument("person")
    c = sub.add_parser("settle", help="say what became of a send nobody could confirm")
    c.add_argument("key")
    c.add_argument("outcome", choices=["sent", "not-sent"])
    return p


def main(argv: list[str] | None = None):
    a = parser().parse_args(argv)
    store = Store(a.db, a.run)
    match a.command:
        case "kill":
            owner.kill(store)
            print("Stopped. Nothing goes out until you resume.")
        case "resume":
            owner.resume(store)
            print("Running again.")
        case "approvals":
            show(store)
        case "approve" | "edit":
            text = a.text if a.command == "edit" else None
            answer = owner.approve(store, load(Path(a.registries)), a.id, text=text)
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
        case "settle":
            owner.settle(store, a.key, a.outcome == "sent")
            print("Noted.")


if __name__ == "__main__":
    main()
