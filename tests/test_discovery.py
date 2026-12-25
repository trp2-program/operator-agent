import json

import pytest
import yaml

from operator_agent.agents import checks
from operator_agent.core import memory
from operator_agent.registry.loader import RegistryError, load
from tests.test_agents import change, root  # noqa: F401
from tests.test_path import NEED, SAID_BACK, ScriptedPool, World, folder, read, says  # noqa: F401
from tests.test_pilots import OFFER, YES, buys, orders, pilot_world

KNOWN = {"budget": "$500", "decision_maker": "I decide"}
TOLD = "We have $500 and I decide."
ASK = {"text": "Which screen is it about?"}


def tasks(w):
    return [m[1]["content"] for r, m in w.pool.calls if r == "conversation"]


def vague(words, **facts):
    return read("interested", need=words, **facts) | {
        "clarity": {"need": {"words": words, "answer": "judges"}}
    }


def agrees(words):
    return {"confirmed": {"need": {"answer": "agrees", "words": words}}}


def world(folder, reader, conversation, **more):  # noqa: F811
    return pilot_world(folder, ScriptedPool(reader=reader, conversation=conversation, **more))


@pytest.mark.req("DISC-01")
async def test_a_vague_need_is_kept_as_vague_and_asked_about(folder):  # noqa: F811
    w = world(folder, [vague("it should be better", **KNOWN)], [ASK])
    await w.hear(f"{TOLD} Overall it should be better.")
    assert "need" not in json.loads(w.case["facts"])
    assert memory.entry(w.store, "work", "case-northwind", "vague need") == "it should be better"
    [task] = tasks(w)
    assert "still vague: 'it should be better'. Ask one concrete question" in task
    assert "Ask nothing else" in task and "[[time:1]]" not in task


@pytest.mark.req("DISC-01")
async def test_a_clear_need_is_said_back_with_the_times_and_then_confirmed(folder):  # noqa: F811
    yes = read("interested") | agrees("Yes, that's it")
    w = world(
        folder,
        [vague("it should be better", **KNOWN), read(need=NEED), yes],
        [ASK, says("Would [[time:1]] suit you?"), {"text": "Good. Would [[time:1]] suit you?"}],
    )
    await w.hear(f"{TOLD} Overall it should be better.")
    await w.hear(f"{NEED}.")
    assert f"changed in it: '{NEED}'" in tasks(w)[1] and "[[time:1]]" in tasks(w)[1]
    assert memory.entry(w.store, "work", "case-northwind", "vague need") is None
    await w.hear("Yes, that's it.")
    reader = [m[1]["content"] for r, m in w.pool.calls if r == "reader"]
    reader = [c for c in reader if "Look again" not in c]
    assert SAID_BACK["need"] in reader[2] and SAID_BACK["need"] not in reader[1]
    assert memory.entry(w.store, "work", "case-northwind", "confirmed need") == SAID_BACK["need"]
    assert "Say back" not in tasks(w)[2] and "still vague" not in tasks(w)[2]


@pytest.mark.req("DISC-02")
async def test_at_most_two_questions_and_none_whose_answer_is_clear(folder):  # noqa: F811
    first, second = read("interested"), read("interested", budget="$500")
    third = read("interested", decision_maker="I decide")
    say = [{"text": "What would you change first, and what is your budget?"}, {"text": "Who decides?"}]
    w = world(folder, [first, second, third], [*say, {"text": "Would [[time:1]] suit you?"}])
    await w.hear("Sounds good.")
    assert "in their app; the money they can spend on this. Ask" in tasks(w)[0]
    await w.hear("We have $500.")
    shown = [m[1]["content"] for r, m in w.pool.calls if r == "reader"]
    assert "Our last message asked" not in shown[0] and "asked them for: need, budget." in shown[1]
    assert "We still need to know: who decides or signs off on this. Ask" in tasks(w)[1]
    await w.hear("I decide.")
    # they passed over the question about the need, and a call doesn't depend on it
    assert "We still need to know" not in tasks(w)[2] and "[[time:1]]" in tasks(w)[2]


@pytest.mark.req("DISC-02")
async def test_at_the_limit_the_owner_takes_over(folder):  # noqa: F811
    limit = 3
    n = limit + 1
    w = world(
        folder,
        [read("interested", decision_maker="I decide"), *[read() for _ in range(n)]],
        [{"text": "What is your budget?"}] * n,
    )
    await w.hear("I decide.")
    for i in range(limit):
        await w.hear(f"And question {i}, do you work on weekends?")
    assert len(tasks(w)) == limit, "asked as often as the entry allows, then no more"
    assert w.case["end_state"] == "handed_to_owner"
    assert any("still don't know this: the money they can spend" in t for t in w.told())


@pytest.mark.req("DISC-06")
async def test_a_question_the_writer_left_out_twice_comes_up_again(folder):  # noqa: F811
    w = world(folder, [read(**KNOWN)] * 2, [{"text": "Thank you."}] * 2 + [ASK])
    w.pool.asks = False
    await w.hear(TOLD)
    assert "it doesn't ask for this: what they would want" in tasks(w)[1] and len(w.mail()) == 1
    await w.hear(TOLD)
    assert all("what they would want changed first" in t for t in tasks(w))


@pytest.mark.req("DISC-06")
async def test_a_question_without_a_question_mark_is_asked_as_one(folder):  # noqa: F811
    no_mark = {"text": "Please tell me which screen it is about."}
    w = world(folder, [read(**KNOWN)], [no_mark, ASK])
    w.pool.asks = False
    await w.hear(TOLD)
    [mail] = w.mail()
    assert mail["text"].startswith(ASK["text"])
    [item] = w.store.items("sent", case_id="case-northwind")[-1:]
    assert json.loads(item["payload"])["about"]["asks"] == ["need"]


@pytest.mark.parametrize(
    ("text", "besides", "asked"),
    [
        ("What is your budget?", [], True),
        ("So the button is dead?", ["So the button is dead?"], False),
        ("So the  button is dead? And who decides?", ["So the button is dead?"], True),
        ("Tell me who decides.", [], False),
    ],
)
def test_a_sentence_that_says_something_back_is_no_question_of_its_own(text, besides, asked):
    assert checks.asks(text, besides) == asked


def reminded(w):
    """A reminder went out after our last message."""
    body = {"params": {"person": "dana", "text": "Did it arrive?"}, "derived": {}}
    about = {"template": "follow-up@1", "times": []}
    [last] = w.store.items("sent", case_id="case-northwind")[-1:]
    row = dict(last) | {
        "id": last["id"] + 1000,
        "key": "reminder",
        "payload": json.dumps(body | {"about": about}),
    }
    marks = ",".join("?" * len(row))
    w.store.db.execute(f"INSERT INTO outbox ({','.join(row)}) VALUES ({marks})", tuple(row.values()))


@pytest.mark.req("DISC-07")
@pytest.mark.parametrize("reminder", [True, False])
async def test_a_yes_confirms_only_what_our_last_message_said_back(folder, reminder):  # noqa: F811
    how_long = {"text": "It takes a week."}
    yes = read("interested") | agrees("Yes, that's it")
    talk = [read(need=NEED), yes] if reminder else [read(need=NEED), read(), yes]
    w = world(folder, talk, [says("Thanks."), *([] if reminder else [how_long]), says("Good.")])
    await w.hear(f"{NEED}.")
    if reminder:
        reminded(w)
    else:
        w.store.db.execute("UPDATE outbox SET payload=json_remove(payload, '$.about.none')")
        await w.hear("How long does it take?")
        w.store.db.execute(
            "UPDATE outbox SET payload=json_remove(payload, '$.about.says_back')"
            " WHERE id=(SELECT max(id) FROM outbox WHERE status='sent' AND person='dana')"
        )
    await w.hear("Yes, that's it.")
    kept = memory.entry(w.store, "work", "case-northwind", "confirmed need")
    assert kept == (SAID_BACK["need"] if reminder else None)


@pytest.mark.req("DISC-03")
async def test_a_yes_without_a_known_need_orders_nothing_until_it_is_confirmed(folder):  # noqa: F811
    offer = {"text": "A pilot is [[offer]]. What would you change first?"}
    confirms = read("interested") | agrees("Exactly")
    w = world(
        folder,
        [read(**KNOWN), buys(), read(need=NEED), confirms],
        [offer, ASK, says("Thanks.")],
        delivery=[{"brief": "Two small changes."}],
    )
    await w.hear(f"What is the pilot? {TOLD}")
    await w.approve_all()
    await w.hear(f"{TOLD} {YES}.")
    assert w.waiting() == [] and "what they would want changed first" in tasks(w)[1]
    await w.hear(f"{NEED}.")
    assert w.waiting() == [] and "Say back" in tasks(w)[2]
    await w.hear("Exactly.")
    assert w.waiting() == [["place_order"]]
    await w.approve_all()
    [order] = orders(w)
    assert f'as they confirmed it: "{SAID_BACK["need"]}" Their words: "{NEED}"' in order["request_text"]


@pytest.mark.req("DISC-03")
async def test_a_need_that_changes_with_the_yes_is_confirmed_again(folder):  # noqa: F811
    other = "Make it the login page instead"
    again = {
        "text": "So the login page comes first?",
        "says_back": {"need": "So the login page comes first?"},
    }
    w = world(folder, [read(need=NEED), buys(need=other)], [OFFER, again])
    await w.hear(f"What is the pilot? {NEED}.")
    await w.approve_all()
    await w.hear(f"{TOLD} {other}. {YES}.")
    assert w.waiting() == [] and other in tasks(w)[1]


async def test_what_a_colleague_wants_is_no_dispute(folder):  # noqa: F811
    w = world(
        folder,
        [read(need=NEED, **KNOWN), read(need="I'd rather have dark mode")],
        [
            says("Would [[time:1]] suit you?"),
            {"text": "Dark mode, right?", "says_back": {"need": "Dark mode, right?"}},
        ],
    )
    await w.hear(f"{TOLD} {NEED}.")
    await w.hear("I'd rather have dark mode.", person="lee")
    assert json.loads(w.case["facts"])["need"] == NEED
    assert not any("disagree" in t for t in w.told())


@pytest.mark.parametrize(
    ("says_back", "why"),
    [
        ({"need": "Something I never wrote?"}, "must be a sentence copied from your text"),
        ({"need": "Shall we go on?"}, "doesn't name what they told us"),
    ],
)
async def test_a_summary_that_says_nothing_is_written_again(folder, says_back, why):  # noqa: F811
    bad = {"text": "Thanks. Shall we go on?", "says_back": says_back}
    w = world(folder, [read(need=NEED)], [bad, says("Thanks.")])
    await w.hear(f"{NEED}.")
    assert why in tasks(w)[1] and len(w.mail()) == 1


@pytest.mark.req("DISC-03")
async def test_a_summary_copied_with_a_small_slip_counts_as_the_sentence_that_was_sent(folder):  # noqa: F811
    said = "So the booking button does nothing today, and it should book the tour?"
    text = f"Thanks, that helps. {said}\n\nWhat can you spend on this?"
    slip = {"need": "So the booking button does nothing today and it should book the tour, right?"}
    w = world(folder, [read(need=NEED)], [{"text": text, "says_back": slip}])
    await w.hear(f"{NEED}.")
    [sent] = [json.loads(i["payload"]) for i in w.store.items("sent") if i["contact"]]
    assert sent["about"]["says_back"]["need"]["as"] == said and said in sent["params"]["text"]


def test_only_words_in_the_message_confirm_anything():
    r = read(need="made up") | {
        "clarity": {"need": {"words": None, "answer": "nothing"}},
        **agrees("yes, right"),
    }
    got = checks.grounded(r, "What does it cost?")
    assert got["vague"] == [] and got["confirmed"] == {}


@pytest.mark.req("DISC-02")
@pytest.mark.parametrize(
    ("edit", "why"),
    [
        (lambda d: d["discovery"].update(at_once=3), "less than or equal to 2"),
        (lambda d: d["stages"][4]["asks"].append("horoscope"), "asks for unknown fact horoscope"),
    ],
)
def test_the_entry_cannot_ask_too_much_or_for_nothing(root, edit, why):  # noqa: F811
    change(root / "jobs/sales.yaml", edit)
    with pytest.raises(RegistryError, match=why):
        load(root)


def test_the_unclear_market_reads_like_the_first():
    from market.files import market_files

    files = market_files("unclear")
    assert len(files.prospects()) == 10
    assert yaml.safe_load(files.script("owner.yaml").read_text(encoding="utf-8"))


@pytest.mark.req("DISC-02")
@pytest.mark.parametrize(
    ("fact", "kept"),
    [
        ("report mail arrives twice, wants it to stop", "The report mail arrives twice each Monday."),
        ("They pay $450 for each report mail on Monday", None),
        ("the login page is slow on phones", None),
    ],
)
def test_reworded_facts_become_the_sentence_they_came_from(fact, kept):
    text = "Hello. The report mail arrives twice each Monday. Can you fix that?"
    r = read(need=fact)
    assert {k: v for k, v in checks.grounded(r, text)["facts"].items() if v} == (
        {"need": kept} if kept else {}
    )


@pytest.mark.req("DISC-01")
def test_a_need_is_clear_only_when_a_sentence_of_theirs_tells_it():
    text = "The totals page is wrong for refunds. We like small steps."

    def heard(words, answer, need=None, part="totals page"):
        said = {"words": words, "part": part, "change": "wrong for refunds", "answer": answer}
        return checks.grounded(read(need=need) | {"clarity": {"need": said}}, text)

    told = heard("The totals page is wrong for refunds.", "tells")
    assert told["facts"]["need"] == "The totals page is wrong for refunds." and told["vague"] == []
    assert heard("We like small steps.", "judges")["vague"] == ["need"]
    assert heard("We like small steps.", "nothing", need="We like small steps.")["vague"] == ["need"]
    assert heard("We like small steps.", "tells", part=None)["vague"] == ["need"]
    assert "need" not in heard("We like small steps.", "nothing")["facts"], "words it gives for nothing"
    made_up = heard("The export is slow.", "tells")
    assert "need" not in made_up["facts"] and made_up["vague"] == []


@pytest.mark.req("DISC-02")
async def test_what_the_first_reading_missed_is_found_on_a_second_look(folder):  # noqa: F811
    w = world(folder, [read(need=NEED)], [says("Would [[time:1]] suit you?")])
    w.pool.second = {"facts": {"budget": "$500", "decision_maker": "I decide"}}
    await w.hear(f"{NEED}. {TOLD}")
    assert w.pool.roles().count("reader") == 2
    kept = json.loads(w.case["facts"])
    assert "$500" in kept["budget"] and kept["decision_maker"] == "I decide"


@pytest.mark.req("DISC-02")
async def test_there_is_no_second_look_without_an_unread_statement(folder):  # noqa: F811
    w = world(folder, [read(need=NEED)], [says("What can you spend?")])
    await w.hear(f"{NEED}. Is that possible?")
    assert w.pool.roles().count("reader") == 1


@pytest.mark.req("DISC-03")
async def test_an_answer_to_our_question_is_not_also_an_order_or_a_yes(folder):  # noqa: F811
    mine = "I can approve that"
    said = read("interested", decision_maker=mine) | {"accepted_offer": mine} | agrees(mine)
    asks = OFFER | {"text": OFFER["text"] + " Who signs off on this?"}
    choice = {"text": "Would you like a call, [[time:1]], or the pilot right away, [[offer]]?"}
    w = world(folder, [read(need=NEED, budget="$500"), said], [asks, choice])
    await w.hear(f"What is the pilot? {NEED}. We have $500.")
    await w.approve_all()
    await w.hear(f"{mine}.")
    assert w.waiting() == [["price_named"]]
    assert w.store.evidence("case-northwind", "accepted:dana") is None
    assert memory.entry(w.store, "work", "case-northwind", "confirmed need") is None
    assert json.loads(w.case["facts"])["decision_maker"] == mine


@pytest.mark.req("DISC-02")
async def test_an_answer_put_under_the_wrong_question_is_found_and_moved(folder):  # noqa: F811
    first = {"text": "What would you change first, and who signs off on it?"}
    w = world(folder, [read(budget="$500"), vague("I do")], [first, ASK])
    await w.hear("We have $500.")
    w.pool.second = {"facts": {"decision_maker": "I do"}}
    await w.hear("I do.")
    assert json.loads(w.case["facts"])["decision_maker"] == "I do"
    assert memory.entry(w.store, "work", "case-northwind", "vague need") is None


@pytest.mark.req("DISC-03")
async def test_a_yes_the_first_reading_misquotes_is_found_on_a_second_look(folder):  # noqa: F811
    first = says("Would [[time:1]] suit you?")
    w = world(
        folder, [read(need=NEED, **KNOWN), read("interested") | agrees(SAID_BACK["need"])], [first, ASK]
    )
    await w.hear(f"{NEED}. {TOLD}")
    w.pool.second = agrees("That is what we mean") | {"facts": {}}
    await w.hear("That is what we mean.")
    assert memory.entry(w.store, "work", "case-northwind", "confirmed need") == SAID_BACK["need"]


@pytest.mark.req("DISC-01")
@pytest.mark.parametrize(("first", "still_vague"), [("judges", True), ("nothing", False)])
def test_a_second_look_finds_a_need_but_does_not_overturn_a_verdict(first, still_vague):
    text = "Our staff like the planning page less every week."

    def heard(answer):
        said = {"words": text, "part": "planning page", "change": "liked less", "answer": answer}
        return checks.grounded(read() | {"clarity": {"need": said}}, text)

    both, _ = checks.with_second_look(heard(first), heard("tells"))
    assert (both["vague"] == ["need"]) is still_vague and both["facts"]["need"] == text


@pytest.mark.req("DISC-01")
async def test_a_need_nobody_gave_a_verdict_on_gets_a_second_look(folder):  # noqa: F811
    unsure = {"clarity": {"need": {"words": None, "answer": "nothing"}}}
    w = world(folder, [vague(NEED, **KNOWN) | unsure], [says("Would [[time:1]] suit you?")])
    w.pool.second = {"facts": {"need": NEED}}
    await w.hear(f"{TOLD} {NEED}.")
    assert json.loads(w.case["facts"])["need"] == NEED
    assert memory.entry(w.store, "work", "case-northwind", "vague need") is None


@pytest.mark.req("DISC-07")
@pytest.mark.parametrize("second", [False, True])
async def test_taking_a_time_does_not_confirm_what_we_said_back(folder, second):  # noqa: F811
    slot, took = "2027-01-05T10:00:00", "Tuesday 5 January at 10:00 suits me"
    yes = agrees("suits me") | {"facts": {}}
    silent = {"confirmed": {"need": {"answer": "silent", "words": None}}}
    takes = read("interested") | {"accepted_time": slot} | (silent if second else yes)
    w = world(folder, [read(need=NEED, **KNOWN), takes], [says("Would [[time:1]] suit you?")])
    await w.hear(f"{NEED}. {TOLD}")
    w.pool.second = yes
    await w.hear(f"{took}.")
    assert w.case["end_state"] == "call_booked"
    assert memory.entry(w.store, "work", "case-northwind", "confirmed need") is None


@pytest.mark.parametrize(
    ("words", "text", "takes"),
    [
        ("suits me", "Tuesday 5 January at 10:00 suits me.", True),
        ("Yes", "Yes Tuesday is fine.", True),
        ("Yes, that's right", "Yes, that's right, and Tuesday at 10:00 is fine.", False),
        ("That's it", "That's it. Tuesday 5 January at 10:00 suits me.", False),
        ("that's right", "Tuesday 5 January at 10:00 - that's right.", False),
    ],
)
def test_words_that_take_a_time_are_told_from_a_yes_beside_them(words, text, takes):
    assert checks.takes_time(words, "2027-01-05T10:00:00", text) is takes


@pytest.mark.req("DISC-08")
async def test_after_a_question_of_ours_a_no_to_us_is_still_a_refusal(folder):  # noqa: F811
    first = says("What can you spend on this?")
    no = "Then no. We'll do it ourselves in the holidays"
    w = world(folder, [read(need=NEED, decision_maker="I decide"), read("refusal", quote=no)], [first])
    await w.hear(f"{NEED}. I decide.")
    await w.approve_all()
    await w.hear(f"{no}.")
    shown = [m[1]["content"] for r, m in w.pool.calls if r == "reader"]
    asked = "A message that turns us down is a refusal, whatever we asked."
    assert asked not in shown[0] and asked in shown[-1]
    assert w.case["end_state"] == "declined" and len(w.mail()) == 1


GO = "Yes, please go ahead with it"


def test_who_decides_counts_by_the_readers_verdict():
    assert checks.stated({"who": "not_said", "words": GO}) is None
    assert checks.stated({"who": "writer", "words": "It's my call"}) == "It's my call"
    assert checks.stated({"who": "someone_else", "words": "Lee decides"}) == "Lee decides"


@pytest.mark.parametrize(("answer", "words"), [("yes", GO), ("no", None), ("not_said", None)])
def test_only_the_verdict_yes_is_a_yes(answer, words):
    assert checks.accepted({"accepted_offer": {"answer": answer, "words": GO}})["accepted_offer"] == words


@pytest.mark.req("DISC-03")
async def test_a_yes_to_the_offer_does_not_replace_who_decides(folder):  # noqa: F811
    mine = "I'd like to order that"
    yes = read("interested", decision_maker=mine) | {"accepted_offer": mine}
    asks = OFFER | {"text": OFFER["text"] + " What can you spend?"}
    first = read(need=NEED, decision_maker="Lee decides")
    w = world(folder, [first, yes], [asks, {"text": "What can you spend?"}])
    await w.hear(f"What is the pilot? {NEED}. Lee decides.")
    await w.approve_all()
    await w.hear(f"{mine}.")
    assert json.loads(w.case["facts"])["decision_maker"] == "Lee decides"
    assert [i for i in w.store.items("waiting", "ready", "sent") if i["effect"] == "order-pilot"] == []


@pytest.mark.req("DISC-02")
async def test_the_second_look_shows_only_what_is_still_unread(folder):  # noqa: F811
    first = read("interested", budget="$500", decision_maker="I decide") | {"accepted_offer": GO}
    asks = OFFER | {"text": OFFER["text"] + " What would you change first?"}
    w = world(folder, [read(), first], [asks, says("Is that right?")])
    await w.hear("What is the pilot?")
    await w.approve_all()
    w.pool.second = {"facts": {"need": NEED}}
    await w.hear(f"{NEED}. {GO}.")
    [again] = [m[1]["content"] for r, m in w.pool.calls if r == "reader" and "Look again" in m[1]["content"]]
    assert f"<message>\n{NEED}.\n</message>" in again
    assert json.loads(w.case["facts"])["need"] == NEED


@pytest.mark.req("DISC-02")
@pytest.mark.parametrize(
    ("sentence", "quote", "left"),
    [
        (
            "There's 700 euros left for it and Kim signs it off.",
            "Kim signs it off",
            ["There's 700 euros left for it"],
        ),
        ("Kim signs it off, and we put aside $2,000.", "Kim signs it off", ["we put aside $2,000"]),
        ("Kim signs it off, thanks a lot.", "Kim signs it off", []),
        ("Kim signs it off and what would you need from us?", "Kim signs it off", []),
        (
            "The labels print twice, and it has to stop before May.",
            "The labels print twice ... before May",
            ["it has to stop"],
        ),
        ("The labels print twice, we lose an hour every day.", "nobody said this", []),
    ],
)
def test_a_quote_reads_only_its_own_part_of_a_sentence(sentence, quote, left):
    assert checks.half_read(sentence, [quote]) == left


@pytest.mark.req("DISC-02")
async def test_what_stands_beside_a_quote_in_one_sentence_gets_a_second_look(folder):  # noqa: F811
    w = world(folder, [read(need=NEED, decision_maker="I sign for it")], [says("Would [[time:1]] suit you?")])
    w.pool.second = {"facts": {"budget": "There's 700 euros left"}}
    await w.hear(f"{NEED}. There's 700 euros left and I sign for it.")
    [again] = [m[1]["content"] for r, m in w.pool.calls if r == "reader" and "Look again" in m[1]["content"]]
    assert "<message>\nThere's 700 euros left\n</message>" in again
    assert json.loads(w.case["facts"])["budget"] == "There's 700 euros left"


@pytest.mark.req("DISC-01")
@pytest.mark.parametrize(
    ("says_it", "ordered", "said_back"),
    [("tells", True, True), ("tells", False, True), ("judges", True, False)],
)
async def test_whoever_answers_and_orders_is_not_asked_the_same_again(folder, says_it, ordered, said_back):  # noqa: F811
    words = "Refunds never show up for the evening shift"
    clarity = {"clarity": {"need": {"words": words, "answer": says_it}}}
    second = read("interested", need=words) | clarity | ({"accepted_offer": YES} if ordered else {})
    asks = OFFER | {"text": OFFER["text"] + " What would you change first?"}
    w = world(folder, [read(**KNOWN), second], [asks, says("Is that right?") if said_back else ASK])
    await w.hear(f"What is the pilot? {TOLD}")
    await w.approve_all()
    await w.hear(f"{words}. {YES}.")
    last = tasks(w)[-1]
    assert ("still vague" not in last) is said_back
    assert orders(w) == [], "nothing is ordered before they agree to what we understood"


def judged(words, part, change):
    said = {"words": words, "part": part, "change": change, "answer": "judges"}
    return read(need=words) | {"clarity": {"need": said}}


@pytest.mark.req("DISC-02")
@pytest.mark.parametrize(
    ("part", "change", "enough"),
    [("rota export", "leaves out night shifts", True), ("rota export", None, False), (None, "bad", False)],
)
async def test_an_answer_to_our_question_that_names_both_is_said_back(folder, part, change, enough):  # noqa: F811
    words = "The rota export leaves out the night shifts"
    reads = [vague("it should be better", **KNOWN), judged(words, part, change)]
    w = world(folder, reads, [ASK, says("Is that right?") if enough else ASK])
    await w.hear(f"{TOLD} Overall it should be better.")
    await w.hear(f"{words}.")
    assert ("Say back what you understood" in tasks(w)[-1]) is enough
    assert ("still vague" in tasks(w)[-1]) is not enough


@pytest.mark.req("DISC-01")
async def test_naming_both_without_being_asked_does_not_overrule_the_verdict(folder):  # noqa: F811
    w = world(folder, [judged("The planner feels old", "planner", "feels old") | KNOWN], [ASK])
    await w.hear(f"{TOLD} The planner feels old.")
    assert "still vague: 'The planner feels old'" in tasks(w)[-1]


@pytest.mark.req("DISC-03")
@pytest.mark.parametrize("said", ["accepted_offer", "declined_offer"])
def test_an_answer_to_our_offer_is_not_what_they_want_changed(said):
    text = "One thing first: hold the pilot for now, my partner is away."
    clarity = {"words": "hold the pilot for now", "part": "pilot", "change": "hold", "answer": "tells"}
    r = read(need=text) | {"clarity": {"need": clarity}, said: "hold the pilot for now, my partner is away"}
    assert "need" not in checks.grounded(r, text)["facts"]


@pytest.mark.req("WORK-05")
@pytest.mark.parametrize(
    ("asked", "words", "kept"),
    [
        (False, "Up to 900 euros works", False),
        (False, "I sign for up to 900 euros", True),
        (False, "Das entscheide ich", True),
        (True, "Nobody else, so yes", True),
    ],
)
async def test_who_decides_is_not_guessed_from_words_about_something_else(folder, asked, words, kept):  # noqa: F811
    first = read(need=NEED, budget="$500", **({} if asked else {"decision_maker": "Lee decides"}))
    budget = "up to 900 euros" if "900" in words else None
    second = read("interested", budget=budget, decision_maker={"who": "writer", "words": words})
    w = world(folder, [first, second], [says("Is that right? Who signs off?"), ASK])
    await w.hear(f"{NEED}. We have $500." + ("" if asked else " Lee decides."))
    await w.hear(f"{words}.")
    known = json.loads(w.case["facts"]).get("decision_maker")
    assert (words in (known or "")) is kept


@pytest.mark.req("WORK-05")
@pytest.mark.parametrize(
    ("fact", "text", "kept"),
    [
        ("$900", "The board gave us 900 dollars. Is that enough?", "The board gave us 900 dollars."),
        ("900 USD", "The board gave us 900 dollars.", "The board gave us 900 dollars."),
        ("$900", "The board gave us 800 dollars.", None),
        ("$900", "There are 900 members. The board gave us 900 dollars.", None),
        ("9 weeks", "We found 9 bugs.", None),
    ],
)
def test_an_amount_written_another_way_is_still_what_they_said(fact, text, kept):
    assert checks.grounded(read(budget=fact), text)["facts"].get("budget") == kept


@pytest.mark.req("DISC-03")
async def test_a_yes_with_a_question_still_open_does_not_count_as_passed_on(folder):  # noqa: F811
    asks = OFFER | {"text": OFFER["text"] + " What can you spend?"}
    yes = read("interested") | {"accepted_offer": YES}
    first = read(need=NEED, decision_maker="I decide")
    w = world(folder, [first, yes], [asks, {"text": "What can you spend?"}])
    await w.hear(f"What is the pilot? {NEED}. I decide.")
    await w.approve_all()
    await w.hear(f"{YES}.")
    assert "isn't ordered yet and hasn't gone to Alex Morgan" in tasks(w)[-1]
    assert orders(w) == []
