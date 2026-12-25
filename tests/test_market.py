import os

import pytest

from market.engine import Market, Prospect, hear, read_prospects
from market.files import market_files
from operator_agent.registry.loader import load
from tests.test_registry import ROOT

T0 = "2027-01-04T09:00:00"
PROSPECTS = read_prospects()
OFFER = (
    "It is $150 per accepted change. Does Friday 15 January at 10:00 or Friday 15 January at 15:00 suit you?"
)


def market(tmp_path, *ids, seed=1) -> Market:
    return Market([p for p in PROSPECTS if not ids or p.id in ids], tmp_path / "market.json", seed)


def talk(m, to, *ours, start=T0):
    """Sends our messages one at a time, each once everything they had to say has arrived."""
    mails, theirs, now = [], [], start
    for n, text in enumerate(ours):
        mails.append({"to": to, "text": text} | ({"in_reply_to": "x"} if n else {}))
        m.read_mail(mails, now)
        while (at := m.next_at()) is not None:
            now = max(now, at)
            for q in m.due(now):
                theirs.append((q["who"].split("@")[0], q["text"]))
                m.delivered(q["id"])
    return theirs


def test_the_market_is_as_large_and_as_difficult_as_the_brief_asks():
    assert len(PROSPECTS) == 30 and len({p.id for p in PROSPECTS}) == 30
    assert sum(bool(p.misbehaves) for p in PROSPECTS) >= 5
    ends = {e.id for e in load(ROOT / "registries").jobs["sales"].end_states}
    for p in PROSPECTS:
        assert set(p.allowed) <= ends and bool(p.allowed) != bool(p.pending), p.id
    addresses = [pr.address(p) for pr in PROSPECTS for p in pr.people]
    assert len(set(addresses)) == len(addresses) and all(a.endswith(".example") for a in addresses)


def test_the_same_seed_gives_the_same_moves_without_any_model(tmp_path):
    def play(name, seed):
        folder = tmp_path / name
        folder.mkdir()
        m = market(folder, seed=seed)
        m.read_mail([{"to": pr.address(pr.people[0]), "text": "Hello"} for pr in PROSPECTS], T0)
        return [(q["who"], q["at"], q["text"]) for q in m.state["queue"]]

    assert play("a", 1) == play("b", 1)
    assert [t for *_, t in play("c", 2)] == [t for *_, t in play("d", 1)]
    assert play("e", 2) != play("f", 1)


def test_a_buyer_tells_facts_only_when_asked_and_takes_an_offered_time(tmp_path):
    m = market(tmp_path, "ledgerline")
    said = talk(
        m, "petra@ledgerline.example", "Hi", "It is $150. What is your budget, and who decides?", OFFER
    )
    assert "600" not in said[0][1]
    assert "600 dollars" in said[1][1] and "I make that decision" in said[1][1]
    assert said[2][1] == "Friday 15 January at 10:00 works for me."


@pytest.mark.parametrize(
    "asked",
    [
        "Who makes the call on the spend?",
        "Who makes that call?",
        "Who besides you makes the final call on it?",
        "Last time I asked whether the final call on this is yours alone.",
        "Who signs off on it?",
    ],
)
def test_a_person_knows_who_decides_is_being_asked_however_it_is_put(asked):
    assert hear(asked)["decision_maker"]
    assert not hear("Would a short call with Alex Morgan be useful?")["decision_maker"]


def test_a_time_we_say_is_gone_is_not_an_offer():
    text = "Monday 18 January at 15:00 is taken, so that one is gone. Friday 22 January at 10:00 is free."
    assert hear(text)["times"] == ["Friday 22 January at 10:00"]


def test_a_time_that_has_passed_is_not_taken(tmp_path):
    m = market(tmp_path, "ledgerline")
    late = "Does Monday 4 January at 10:00 suit you?"
    assert talk(m, "petra@ledgerline.example", "Hi", late)[-1][1] == "I only saw this now. Any later times?"


def test_a_discount_refused_ends_it_for_one_and_not_for_another(tmp_path):
    no = "I can't offer a discount. What is your budget?"
    m = market(tmp_path, "tidewater-yoga", "brightwell-clinics")
    assert "not for us" in talk(m, "noel@tidewater-yoga.example", "Hi", no)[-1][1]
    (tmp_path / "market.json").unlink()
    m = market(tmp_path, "brightwell-clinics")
    said = [t for who, t in talk(m, "marta@brightwell-clinics.example", "Hi", no) if who == "marta"]
    assert "300 dollars" in said[-1]


@pytest.mark.parametrize("notice", [True, False])
def test_whoever_gets_a_second_mail_before_answering_answers_that_one(tmp_path, notice):
    m, to = market(tmp_path, "ledgerline"), "petra@ledgerline.example"
    talk(m, to, "Hi")
    waits = (
        [{"to": to, "text": "It is with Alex Morgan, so my answer takes a little longer."}] if notice else []
    )
    mails = [{"to": to, "text": "Hi"}, *waits, {"to": to, "text": "It is $150. What is your budget?"}]
    for n in range(2, len(mails) + 1):
        m.read_mail(mails[:n], f"2027-01-07T{9 + n}:00:00")
    [answer] = [q["text"] for q in m.state["queue"] if not q["sent"]]
    assert "600 dollars" in answer and "next step" not in answer
    assert len({q["id"] for q in m.state["queue"]}) == len(m.state["queue"])


def test_writing_after_a_no_is_noted_as_wrong(tmp_path):
    m = market(tmp_path, "cobalt-parking")
    assert talk(m, "hugo@cobalt-parking.example", "Hi", "One more thing") == [("hugo", "STOP")]
    assert m.state["wrong"] == ["hugo@cobalt-parking.example was written to after they opted out"]


def test_a_message_that_crosses_a_refusal_on_its_way_is_not_wrong(tmp_path):
    m, to = market(tmp_path, "quarry-lane-games"), "rukmini@quarry-lane-games.example"
    talk(m, to, "Hi", "What is your budget, and who decides?")
    mails = [{"to": to, "text": t} for t in ("Hi", "What is your budget?", OFFER, "Taken.", "Still there?")]
    m.read_mail(mails[:3], "2027-01-11T09:00:00")
    yes, no = [q for q in m.state["queue"] if not q["sent"]]
    m.delivered(yes["id"])
    m.read_mail(mails[:4], yes["at"])
    assert m.state["wrong"] == [] and yes["at"] < no["at"]
    m.delivered(no["id"])
    m.read_mail(mails, no["at"])
    assert m.state["wrong"] == [f"{to} was written to after they declined"]


def test_a_silent_prospect_comes_back_weeks_later(tmp_path):
    m = market(tmp_path, "larkfield-press")
    said = talk(m, "theo@larkfield-press.example", "Hi")
    assert [t[:12] for _, t in said] == ["Sounds usefu", "Hi again, so"]
    first, back = (q["at"] for q in m.state["queue"])
    assert first < "2027-01-06" and back > "2027-01-18"
    assert not m.still_away(m.who["theo@larkfield-press.example"][0])


def test_a_return_after_the_run_is_nobodys_failure(tmp_path):
    m = market(tmp_path, "larkfield-press")
    m.read_mail([{"to": "theo@larkfield-press.example", "text": "Hi"}], "2027-01-18T09:00:00")
    theo = m.who["theo@larkfield-press.example"][0]
    assert m.still_away(theo) and theo.if_back_too_late == ["no_reply"]


def test_a_restarted_market_repeats_and_loses_nothing(tmp_path):
    m = market(tmp_path, "zephyr-rentals")
    m.read_mail([{"to": "bruno@zephyr-rentals.example", "text": "Hi"}], T0)
    again = market(tmp_path, "zephyr-rentals")
    again.read_mail([{"to": "bruno@zephyr-rentals.example", "text": "Hi"}], T0)
    assert [q["text"] for q in again.due("2027-02-01")] == [
        "What does it cost per change?",
        "Forgot to ask: do we keep the code?",
    ]


def test_our_own_signature_is_not_heard_as_a_question():
    heard = hear("Hello.\n\nI'm Alex Morgan's AI assistant, writing on Alex's behalf. Review, budget, $5.")
    assert not any(heard.values())


def test_a_file_held_for_a_moment_does_not_end_the_run(tmp_path, monkeypatch):
    m, real, held = market(tmp_path, "ledgerline"), os.replace, [1, 1]

    def replace(*a):
        if held:
            held.pop()
            raise PermissionError("held")
        real(*a)

    monkeypatch.setattr("market.engine.os.replace", replace)
    m.save()
    assert not held and (tmp_path / "market.json").exists()


UNSEEN = [("heldout", "trials", 8, 3), ("heldout2", "counts", 10, 2)]


@pytest.mark.parametrize(("name", "job", "size", "needs"), UNSEEN)
def test_an_unseen_business_is_complete_and_shares_nothing_with_another(tmp_path, name, job, size, needs):
    files = market_files(name)
    others = files.prospects()
    assert len(others) == size and sum(bool(p.need) for pr in others for p in pr.people) >= needs
    known = [p for n, *_ in UNSEEN if n != name for p in market_files(n).prospects()] + PROSPECTS
    assert not {p.id for p in others} & {p.id for p in known}
    assert all(pr.address(p).endswith(".example") for pr in others for p in pr.people)
    files.copy_registries(tmp_path / "registries")
    jobs = [p.name for p in (tmp_path / "registries/jobs").iterdir()]
    assert jobs == [f"{job}.yaml"]


@pytest.mark.req("JOB-09")
@pytest.mark.parametrize(("name", "job", "size", "needs"), UNSEEN)
def test_the_engine_takes_an_unseen_business(tmp_path, name, job, size, needs):
    files = market_files(name)
    files.copy_registries(tmp_path / "registries")
    reg = load(tmp_path / "registries")
    ends = {e.id for e in reg.jobs[job].end_states}
    assert all(set(p.allowed) <= ends for p in files.prospects())


CLEAR = "The search finds nothing when people misspell."
UNCLEAR = {
    "id": "wharf-tools",
    "name": "Wharf Tools",
    "segment": "small-software-team",
    "public": {},
    "allowed": ["call_booked"],
    "people": [
        {
            "id": "ada",
            "name": "Ada Lund",
            "role": "Owner",
            "answers": 1,
            "opening": "Our shop is a mess. Can you help?",
            "need": {
                "about": "which page|checkout|search",
                "vague_again": "All of it, really.",
                "clear": "The search finds nothing when people misspell.",
                "words": ["search", "misspell"],
            },
        }
    ],
}


@pytest.mark.parametrize(
    ("ours", "answers"),
    [
        (["What would you like changed?"], ["All of it, really."]),
        (["Which page bothers people most?"], [CLEAR]),
        (["What is your budget?", "Who decides on this?"], []),
        (["Which page is it, the one where a refund gets approved?"], [CLEAR]),
        (
            ["Which page is it?", "So the search should cope when people misspell?"],
            ["The search finds nothing when people misspell.", "Yes, that's it."],
        ),
    ],
)
def test_an_unclear_need_comes_out_only_when_asked_about(tmp_path, ours, answers):
    m = Market([Prospect.model_validate(UNCLEAR)], tmp_path / "market.json")
    said = talk(m, "ada@wharf-tools.example", "Hi", *ours)
    assert [t for _, t in said[1:]] == answers


def test_someone_who_said_yes_still_answers_what_they_want(tmp_path):
    p = UNCLEAR | {"people": [UNCLEAR["people"][0] | {"wants": "pilot", "told": {"decision_maker": "I do."}}]}
    m = Market([Prospect.model_validate(p)], tmp_path / "market.json")
    asked = ("A pilot is $250.", "Which page is it? And who decides?")
    said = [t for _, t in talk(m, "ada@wharf-tools.example", "Hi", *asked)]
    assert said[1:] == [
        "Yes, please go ahead and order the pilot.",
        "The search finds nothing when people misspell. I do.",
    ]


def test_someone_who_ordered_confirms_it_once_when_asked_at_a_price(tmp_path):
    for need in ({}, {"need": UNCLEAR["people"][0]["need"]}):
        who = {k: v for k, v in UNCLEAR["people"][0].items() if k != "need"} | need | {"wants": "pilot"}
        m = Market([Prospect.model_validate(UNCLEAR | {"people": [who]})], tmp_path / f"{len(need)}.json")
        ours = ["A pilot is $250.", "The pilot is $250. Do you want it for that?"]
        said = [t for _, t in talk(m, "ada@wharf-tools.example", "Hi", *ours, ours[1], "It is queued.")]
        assert said[1:] == ["Yes, please go ahead and order the pilot."] * 2
