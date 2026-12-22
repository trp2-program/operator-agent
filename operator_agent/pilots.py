"""Follows pilots after they are ordered: their status, their time limit and the room for the next one."""

import json

from operator_agent.connectors.base import CallFailed, CallUnknown, Connector
from operator_agent.core.store import Store
from operator_agent.effects.gate import FULL, later
from operator_agent.effects.request import notify
from operator_agent.registry.loader import Registry

ENDED = {"live", "failed"}
OWNER_HEARS = {"failed", "late"}
# What each status means, in words the customer and the checker can rely on.
MEANS = {
    "waiting": "The pilot is approved. We do one at a time, so it starts when the current one is finished.",
    "queued": "The pilot is ordered and waiting to start.",
    "building": "The work on the pilot has started.",
    "testing": "The pilot's changes are being checked.",
    "live": "The pilot's changes are finished and checked, and ready for your review.",
    "late": "The pilot is taking longer than planned and isn't finished yet.",
    "failed": "The pilot didn't work out. Nothing was released.",
}


def seen(store: Store, order: str) -> list[str]:
    rows = store.db.execute(
        "SELECT json_extract(body, '$.status') AS s FROM events WHERE run=? AND kind='order.status'"
        " AND json_extract(body, '$.order')=? ORDER BY id",
        (store.run, order),
    )
    return [r["s"] for r in rows]


def _tell(store: Store, reg: Registry, item, status: str, note: str | None):
    with store.tx():
        body = {"case": item["case_id"], "order": item["key"], "status": status, "note": note}
        new = store.record_event(f"order:{item['key']}:{status}", "order.status", body)
        if new and status in OWNER_HEARS:
            text = f"The pilot for {item['case_id']}: {MEANS[status]}" + (f" It says: {note}" if note else "")
            notify(store, reg, f"pilot {item['key'][:12]} {status}", text)


async def watch(store: Store, reg: Registry, connectors: dict[str, Connector]):
    """Asks each open order where it is. No answer means nothing is known, so nothing changes."""
    for item in store.items("sent", "ready"):
        entry = reg.effects[item["effect"]]
        if entry.action != "pilot_order":
            continue
        known = seen(store, item["key"])
        if item["status"] == "ready":
            if item["reason"] == FULL and "waiting" not in known:
                _tell(store, reg, item, "waiting", None)
            continue
        if ENDED & set(known):
            continue
        try:
            got = await connectors[entry.connector].read(entry.confirm, item["key"])
        except (CallUnknown, CallFailed, TimeoutError, OSError) as e:
            store.log("order.no_answer", {"order": item["key"], "why": str(e)})
            continue
        if got and got["state"] not in known:
            _tell(store, reg, item, got["state"], got.get("note"))
        product = reg.products[json.loads(item["payload"])["derived"]["product"]]
        due = later(item["updated_at"], days=product.pilot.lead_days)
        if (got or {}).get("state") not in ENDED and "late" not in known and store.now() > due:
            _tell(store, reg, item, "late", None)
