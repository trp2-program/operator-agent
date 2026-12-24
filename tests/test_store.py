import sqlite3

import pytest

from operator_agent.core.store import (
    BadTransition,
    ClockBackwards,
    LeaseLost,
    OldRecords,
    Store,
    business_key,
)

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


@pytest.mark.req("WAKE-04")
def test_a_holder_who_was_replaced_can_write_nothing_more(path):
    a, b = store(path), store(path)
    a.acquire("engine", "proc-a", ttl_s=30, now=1000)
    a.fence("engine")
    with a.tx():
        a.log("mine", {})
    assert b.acquire("engine", "proc-b", ttl_s=30, now=1031)
    b.release("engine", "proc-b")
    for later_on in (None, 1100):
        if later_on:
            assert a.acquire("engine", "proc-a", ttl_s=30, now=later_on), "it is free again"
        with pytest.raises(LeaseLost), a.tx():
            a.log("mine", {})
    a.fence(None)
    with a.tx():
        a.log("mine", {})
    assert len(a.logged("mine")) == 2


@pytest.mark.req("ONCE-03")
def test_two_runs_in_one_file_share_nothing(path):
    a, b = store(path, "run-1"), store(path, "run-2")
    for s, stage in ((a, "new"), (b, "won")):
        s.open_case("c1", "job-a", "co-1", stage)
    a.update_case("c1", next_due=T0)
    a.add_evidence("c1", "refusal", "msg-1")
    a.set_switch("kill", "on")
    assert (a.case("c1")["stage"], b.case("c1")["stage"]) == ("new", "won")
    assert b.case("c1")["next_due"] is None and b.evidence("c1", "refusal") is None
    b.add_evidence("c1", "refusal", "msg-1")
    assert b.evidence("c1", "refusal") == "msg-1"
    assert a.switch("kill") == "on" and b.switch("kill") is None
    assert a.acquire("engine", "proc-a", ttl_s=30) and b.acquire("engine", "proc-b", ttl_s=30)
    assert a.runs() == ["run-1", "run-2"]


def test_a_file_from_an_older_version_is_refused_and_left_alone(path):
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE cases (id TEXT PRIMARY KEY, run TEXT)")
    old.execute("INSERT INTO cases VALUES ('c1', 'run-1')")
    old.commit()
    with pytest.raises(OldRecords, match="records.db"):
        Store(path, "run-1")
    assert old.execute("SELECT * FROM cases").fetchall() == [("c1", "run-1")]
    old.close()


def test_a_full_disk_is_reported_as_one_and_keeps_what_was_there(path):
    s = store(path)
    s.log("before", {})
    pages = s.db.execute("PRAGMA page_count").fetchone()[0]
    s.db.execute(f"PRAGMA max_page_count={pages}")
    with pytest.raises(sqlite3.OperationalError, match="full"), s.tx():
        for _ in range(500):
            s.log("more", {"text": "x" * 1000})
    s.db.execute("PRAGMA max_page_count=100000")
    with s.tx():
        s.log("after", {})
    assert len(s.logged("before")) == 1 and s.logged("more") == [] and len(s.logged("after")) == 1


def test_the_steps_of_one_message_are_found_without_reading_the_others(tmp_path):
    s = Store(tmp_path / "r.db", "run-1")
    s.start_clock("2027-01-04T09:00:00")
    for event in (1, 2, 1):
        s.log("step", {"event": event, "n": event * 10})
    assert [x["n"] for x in s.logged("step", event=1)] == [10, 10] and len(s.logged("step")) == 3
    sql = "SELECT body FROM log WHERE run=? AND kind=? AND json_extract(body, '$.event')=? ORDER BY id"
    plan = s.db.execute(f"EXPLAIN QUERY PLAN {sql}", ("run-1", "step", 1)).fetchall()
    assert "USING INDEX log_of_event (run=? AND kind=? AND <expr>=?)" in plan[0]["detail"]
    s.close()
