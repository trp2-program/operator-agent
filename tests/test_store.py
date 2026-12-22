import pytest

from operator_agent.core.store import BadTransition, ClockBackwards, Store, business_key

T0 = "2027-01-04T09:00:00"


@pytest.fixture
def path(tmp_path):
    return tmp_path / "records.db"


def store(path, run="run-1") -> Store:
    s = Store(path, run)
    s.start_clock(T0)
    return s


@pytest.mark.req("ONCE-02")
def test_an_event_already_handled_does_nothing_even_after_a_restart(path):
    s = store(path)
    first = s.record_event("msg-7", "message.in", {"text": "yes"})
    s.finish_event(first)
    assert s.record_event("msg-7", "message.in", {"text": "yes"}) is None
    s.close()
    s = store(path)
    assert s.record_event("msg-7", "message.in", {"text": "yes"}) is None
    assert s.pending_events() == []


@pytest.mark.req("ONCE-03")
def test_a_second_run_with_the_same_message_ids_treats_them_as_new(path):
    store(path, "run-1").record_event("msg-7", "message.in", {})
    second = store(path, "run-2")
    assert second.record_event("msg-7", "message.in", {}) is not None
    assert business_key("run-1", "msg-7") != business_key("run-2", "msg-7")


def test_the_virtual_clock_survives_a_restart_and_never_goes_back(path):
    s = store(path)
    s.advance("2027-01-06T10:00:00")
    s.close()
    s = store(path)
    assert s.now() == "2027-01-06T10:00:00"
    with pytest.raises(ClockBackwards):
        s.advance(T0)


def test_the_same_business_key_gives_one_outbox_item(path):
    s = store(path)
    key = business_key("run-1", "p-1", "sales", "intro", "0")
    a = s.enqueue(key, "send-message", {"to": "p-1"}, tier="act", versions={})
    b = s.enqueue(key, "send-message", {"to": "someone-else"}, tier="act", versions={})
    assert a["id"] == b["id"] and len(s.items("draft")) == 1


def test_an_outbox_item_moves_only_along_its_states(path):
    s = store(path)
    key = business_key("run-1", "k")
    s.enqueue(key, "send-message", {}, tier="act", versions={})
    s.move(key, "ready")
    s.move(key, "sending")
    s.move(key, "sent", result={"id": "m1"})
    with pytest.raises(BadTransition):
        s.move(key, "sending")
    assert s.item(key)["attempts"] == 1


def test_a_failed_transaction_leaves_no_trace(path):
    s = store(path)
    s.open_case("c1", "job-a", "co-1", "first")
    with pytest.raises(RuntimeError), s.tx():
        s.update_case("c1", stage="second")
        s.enqueue(business_key("run-1", "x"), "send-message", {}, tier="act", versions={}, case_id="c1")
        raise RuntimeError("crash between the two writes")
    assert s.case("c1")["stage"] == "first" and s.items("draft") == []


def test_only_one_holder_has_a_lease_until_it_expires(path):
    a, b = store(path), store(path)
    assert a.acquire("engine", "proc-a", ttl_s=30, now=1000)
    assert not b.acquire("engine", "proc-b", ttl_s=30, now=1010)
    assert a.acquire("engine", "proc-a", ttl_s=30, now=1020)
    assert b.acquire("engine", "proc-b", ttl_s=30, now=1051)
    assert not a.acquire("engine", "proc-a", ttl_s=30, now=1052)
