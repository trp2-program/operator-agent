"""Prints one company's story from the records of a run: every message, move and approval."""

import json
import sys
from pathlib import Path

from operator_agent.core.store import Store

ROOT = Path(__file__).resolve().parent.parent


def story(store: Store, case_id: str) -> list[str]:
    lines = []
    case_id = store.case_for(case_id)["id"]
    for e in store.db.execute("SELECT * FROM events WHERE run=? ORDER BY id", (store.run,)):
        body = json.loads(e["body"])
        if body.get("case") == case_id and e["kind"] != "effect.result":
            what = body.get("text") or body.get("decision") or ""
            lines.append(
                (
                    e["at"],
                    f"< {e['kind']} {body.get('person') or ''} {what} [{e['status']} {e['note'] or ''}]",
                )
            )
    for i in store.db.execute("SELECT * FROM outbox WHERE run=? AND case_id=?", (store.run, case_id)):
        text = " / ".join(str(v) for v in json.loads(i["payload"])["params"].values()).replace("\n", " ")
        lines.append((i["updated_at"], f"> {i['effect']} {i['status']} ({i['reason'] or ''}) {text}"))
    for r in store.db.execute("SELECT * FROM log WHERE run=? AND kind LIKE 'case.%'", (store.run,)):
        body = json.loads(r["body"])
        if body["case"] == case_id:
            lines.append(
                (r["at"], f"  {r['kind']} {body.get('to') or body.get('from')} {body.get('why') or ''}")
            )
    return [f"{at[5:16]} {text}" for at, text in sorted(lines, key=lambda x: x[0])]


if __name__ == "__main__":
    folder = ROOT / "state" / "weeks" / sys.argv[1]
    for case in sys.argv[2:]:
        print(f"\n## {case}")
        print("\n".join(line[:330] for line in story(Store(folder / "records.db", folder.name), case)))
