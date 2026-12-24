"""Follows orders after they are placed: their status, their time limit and the room for the next one."""

from operator_agent.connectors.base import CallUnknown, Connector
from operator_agent.core.store import Store
from operator_agent.effects.gate import FULL, later
from operator_agent.effects.request import notify
from operator_agent.registry.loader import Registry

NO_ANSWER = (CallUnknown, TimeoutError, OSError)


def seen(store: Store, order: str) -> list[str]:
    rows = store.db.execute(
        "SELECT json_extract(body, '$.status') AS s FROM events WHERE run=? AND kind='order.status'"
        " AND json_extract(body, '$.order')=? ORDER BY id",
        (store.run, order),
    )
    return [r["s"] for r in rows]


def _tell(store: Store, reg: Registry, item, status: str, note: str | None):
    means = reg.effects[item["effect"]].states.get(status)
    with store.tx():
        body = {"case": item["case_id"], "order": item["key"], "status": status, "note": note}
        body["ended"] = means in ("done", "failed")
        new = store.record_event(f"order:{item['key']}:{status}", "order.status", body)
        if new and (means == "failed" or status == "late"):
            says = reg.jobs[store.case(item["case_id"])["job"]].ordering.says[status]
            text = f"The order for {item['case_id']}: {says}" + (f" It says: {note}" if note else "")
            notify(store, reg, f"order {item['key'][:12]} {status}", text)


async def watch(store: Store, reg: Registry, connectors: dict[str, Connector]):
    """Asks each open order where it is. No answer means nothing is known, so nothing changes."""
    for item in store.items("sent", "ready"):
        entry = reg.effects[item["effect"]]
        if entry.action != "place_order":
            continue
        known = seen(store, item["key"])
        if item["status"] == "ready":
            if item["reason"] == FULL and "waiting" not in known:
                _tell(store, reg, item, "waiting", None)
            continue
        if store.order_ended(item["key"]):
            continue
        product = reg.known[store.case(item["case_id"])["product"]]
        overdue = store.now() > later(item["updated_at"], days=product.offer.lead_days)
        try:
            got = await connectors[entry.connector].read(entry.confirm, item["key"]) or {}
            state = got["state"] if got else None
            if got and state not in entry.states:
                raise ValueError(f"unknown state {state}")
        except Exception as e:  # one service that breaks must not stop the work of the others
            store.log("order.no_answer", {"order": item["key"], "why": f"{type(e).__name__}: {e}"})
            if not isinstance(e, NO_ANSWER):
                text = f"I can't read what the delivery service says about the order for {item['case_id']}."
                notify(store, reg, f"unreadable {item['key'][:12]}", text)
            elif overdue:
                case = item["case_id"]
                text = f"The delivery service gives no answer about the order for {case}, which is due."
                notify(store, reg, f"silent {item['key'][:12]}", text)
            continue
        if state and state not in known:
            _tell(store, reg, item, state, got.get("note"))
        if overdue and not store.order_ended(item["key"]) and "late" not in known:
            _tell(store, reg, item, "late", None)
