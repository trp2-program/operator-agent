"""The one way a message comes in: matched to a person we know, by address."""

from operator_agent.core.store import Store


def receive(
    store: Store, address: str, source_id: str, text: str, at: str | None = None, ref: str | None = None
) -> int | None:
    """Nothing from someone who asked to be forgotten is stored, only that they wrote. ref: their own id."""
    person = store.person_at(address)
    if person is None:
        store.log("message.unknown_sender", {"source": source_id})
        return None
    if person["contact"] == "forgotten":
        store.log("message.from_forgotten", {"person": person["id"]})
        return None
    case = store.case_for(person["company"])
    if case is None:
        store.log("message.no_case", {"person": person["id"]})
        return None
    body = {"case": case["id"], "person": person["id"], "text": text} | ({"ref": ref} if ref else {})
    return store.record_event(source_id, "message.in", body, at=at)
