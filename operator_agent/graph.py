"""The path of one event: read, decide, draft, check, then hand code a list of things to write."""

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from operator_agent import learning, planning
from operator_agent.agents import checks, formats
from operator_agent.agents.run import Pool, fitted, run_agent
from operator_agent.connectors.base import Connector
from operator_agent.core import backup, forget, memory, vocab
from operator_agent.core.cases import MoveRefused, hand_over, move_case, reopen
from operator_agent.core.export import export_weeks
from operator_agent.core.rules import found_rules
from operator_agent.core.store import Store
from operator_agent.discovery import Discovery
from operator_agent.effects.gate import later
from operator_agent.effects.owner import stop_contact
from operator_agent.effects.request import EffectRefused, notify, request_effect
from operator_agent.interview import interview
from operator_agent.models.pool import AllDown, NoModel
from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import EndState, Fact, Job

MAX_REFUSED = 3
PLACED = ("sending", "sent", "unknown")
MAX_DOUBTED = 2
UNCHECKED = "The claim checker gave no usable answer, so nothing here was checked."
WRITES = ("reply", "outreach", "order", "update")
STOPS = {"opt_out": "opted_out", "forget": "forgotten"}


class State(TypedDict, total=False):
    event: dict
    reading: dict
    plan: str
    person: str
    template: str
    times: list[str]
    books: bool
    offer: bool
    changed: bool
    lower_price: bool
    asked_to_order: bool
    unpriced: bool
    from_other: bool
    asks: list[str]
    say_back: dict[str, str]
    said_back: dict[str, dict]
    missing: list[str]
    yes_from_other: bool
    draft: dict
    passed: dict
    keeps: list[int]
    writer: str
    text: str
    drafts: int
    refused: int
    doubted: int
    unsure: list[str]
    complaints: list[str]
    flags: list[str]
    failed: str


PERSON = (
    " who: writer = they say it is themself, in any language; someone_else = they name a person or a"
    " role; not_said. words: the whole sentence that shows it, copied exactly, or null."
)


def facts_to_find(facts: list[Fact], said_back: dict[str, str], asked: list[str]) -> str:
    """What the reader looks for in a message."""
    lines = ["Look only for these.", "Facts to look for:"]
    lines += [f"{f.id}: {f.means}.{PERSON if f.kind == 'person' else ''}" for f in facts]
    if judged := [f for f in facts if f.clear]:
        lines.append(
            f"clarity, for {', '.join(f.id for f in judged)}: words = the sentence that comes closest to it,"
            " copied exactly, or null. A plain account of how something of theirs works or fails counts,"
            " also when they ask for nothing. answer: tells = it says what happens, what somebody can or"
            " can't do, or what should be there, so that the lines below follow from it; judges = it only"
            " says that something is good or bad, that there is trouble, or that they want help or"
            " something better, and leaves open what exactly; nothing = no sentence is about it."
        )
        own = "In a few words of yours, or null when they leave it open."
        lines += [f"{f.id}.{p}: {what}. {own}" for f in judged for p, what in f.clear.items()]
    if asked:
        lines.append(
            f"Our last message asked them for: {', '.join(asked)}. A short answer to that counts, such as"
            ' "I do" or a bare number. Copy the whole sentence it stands in.'
        )
    if said_back:
        lines.append(
            "We said each line below back to them. confirmed.answer: agrees = they say it is right, in any"
            " words; changes = they correct it or add to it; silent = they don't say. confirmed.words: their"
            " own words that show it, copied from the message and never from our line, or null."
        )
        lines += [f"{f}: {sentence!r}" for f, sentence in said_back.items()]
    return "\n".join(lines)


def message_fields(
    times: list[str],
    offer: str | None,
    asked: Iterable[str] = (),
    unpriced: bool = False,
    call: str | None = None,
) -> str:
    """What the reader needs to say what a message is, apart from the facts in it."""
    lines = []
    if asked := "; ".join(asked):
        lines.append(
            f"Our last message asked them: {asked}. An answer to that is interested. A message that turns us"
            " down is a refusal, whatever we asked."
        )
    if times:
        lines.append("Times we offered: " + ", ".join(f"{t} ({checks.spoken(t)})" for t in times))
    if offer:
        lines.append(
            f"An offer we made: {offer}. accepted_offer.answer: may it go ahead now? Any sentence can say so,"
            " also when the rest asks or says other things. yes = they want it ordered or started;"
            " no_or_wait = it must not go ahead now: they turn it down, take back a yes or want us to wait;"
            " not_said = no sentence says either, such as a question about it. accepted_offer.words: the"
            " sentence that shows it, copied exactly, or null."
        )
    elif unpriced:
        lines.append(
            "We haven't offered to do any work yet. asks_to_order.answer: do they order it from us all the"
            " same? Any sentence can say so, in any language, also when the rest asks or says other things."
            " yes = they tell us to go ahead, take the job or begin, or say that they are ordering or ready"
            " to order; not_said = no sentence does, such as"
            " when they ask about it, want to talk first, like it, say who decides, might order later, or"
            " tell what they plan or want changed in their own business. asks_to_order.words: the sentence"
            " that shows it, copied exactly, or null."
        )
    if call:
        lines.append(
            f"asks_for_call.answer: do they want {call}, and leave the day and hour to us? Any words for"
            " talking with us count, such as a meeting, a demo, or some of our time. yes = they ask for that"
            " or agree to it, also when they only say soon or this week; not_said = no sentence does, or"
            " they name a day, an hour or a later week for it. asks_for_call.words: the sentence that shows"
            " it, copied exactly, or null."
        )
    return "\n".join(lines) or "We offered nothing yet."


def thread(store: Store, case_id: str) -> list[tuple[str, str, str]]:
    """Both sides of one case's conversation, oldest first."""
    said = []
    for e in store.events_for(case_id, "message.in"):
        body = json.loads(e["body"])
        if store.person(body["person"])["contact"] != "forgotten":
            said.append((e["at"], store.person(body["person"])["name"], body["text"]))
    for i in store.items("sent", case_id=case_id):
        if i["contact"] and store.person(i["person"])["contact"] != "forgotten":
            said.append((i["updated_at"], "us", json.loads(i["payload"])["params"]["text"]))
    return sorted(said, key=lambda m: m[0])[-memory.KEEP :]


def offered_times(store: Store, case_id: str) -> list[str]:
    for i in reversed(store.items("sent", case_id=case_id)):
        if times := json.loads(i["payload"]).get("about", {}).get("times"):
            return times
    return []


def least_offered(slots: list[str], held: Counter) -> list[str]:
    """The next three times that the fewest others are thinking about."""
    return sorted(sorted(slots, key=held.__getitem__)[:3])


class MessagePath:
    """The engine's handler for every job. What differs between jobs is in the job's entry."""

    def __init__(
        self,
        pool: Pool,
        connectors: dict[str, Connector],
        checkpointer=None,
        exports: Path | None = None,
        backups: Path | None = None,
    ):
        self.pool, self.connectors, self.checkpointer = pool, connectors, checkpointer
        self.exports, self.backups, self.prepared = exports, backups, False
        self.offers: dict[str, list[str]] = {}

    async def __call__(self, store: Store, reg: Registry, event: dict) -> Callable[[], None]:
        if event["kind"] == "plan.due":
            return await planning.plan(self, store, reg, event)
        if event["kind"] == "interview.due":
            return await interview(self, store, reg, event)
        origin = _origin(store, event)
        if origin is None:
            return lambda: _after_effect(store, reg, event)
        run = _Run(self, store, reg, origin)
        graph = run.graph().compile(checkpointer=self.checkpointer)
        config = {"configurable": {"thread_id": f"{store.run}:{event['id']}"}}
        resumed = self.checkpointer and (await graph.aget_state(config)).next
        extra = {"durability": "sync"} if self.checkpointer else {}
        await self._prepare()
        state = await graph.ainvoke(None if resumed else {"event": origin, "drafts": 0}, config, **extra)

        def write():
            if event["kind"] == "effect.result" and event["body"]["outcome"] == "ok":
                _after_effect(store, reg, event)
            run.write(state)

        return write

    async def _prepare(self):
        """Its file is ours to keep clean: what is deleted there has to be gone, not only out of sight."""
        if hasattr(self.checkpointer, "setup") and not self.prepared:
            await self.checkpointer.setup()
            await self.checkpointer.conn.execute("PRAGMA secure_delete=ON")
            self.prepared = True

    async def after(self, store: Store, event_id: int):
        if self.checkpointer:
            await self._prepare()
            await self.checkpointer.adelete_thread(f"{store.run}:{event_id}")
        await self.clean(store)

    async def clean(self, store: Store):
        """Finishes an erasure outside our records. It is logged when done, so a crash only repeats it."""
        cleaned = {c["person"] for c in store.logged("erased.everywhere")}
        for e in store.logged("person.erased"):
            if e["person"] in cleaned:
                continue
            for service in {id(c): c for c in self.connectors.values()}.values():
                if hasattr(service, "erase"):
                    service.erase(e["keys"])
            if self.checkpointer:
                await self._prepare()
                for event_id in e["events"]:
                    await self.checkpointer.adelete_thread(f"{store.run}:{event_id}")
                await self.checkpointer.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            store.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            if self.exports:
                export_weeks(store, self.exports)
            if self.backups:
                backup.drop(self.backups)
            store.log("erased.everywhere", {"person": e["person"]})


def _origin(store: Store, event: dict) -> dict | None:
    """The event to write for: this one, or the one behind a draft that has to be redone."""
    if event["kind"] in ("message.in", "case.new", "follow_up.due", "order.status"):
        return event
    decided = event["body"].get("decision") if event["kind"] == "owner.decision" else None
    if decided == "void" or (decided == "rejected" and store.item(event["body"]["key"])["status"] == "draft"):
        note = event["body"]["note"] if decided == "rejected" else None
        about = json.loads(store.item(event["body"]["key"])["payload"]).get("about", {})
        if about.get("event"):
            return _again(store, about["event"], refused=note)
    if event["kind"] == "effect.result":
        payload = json.loads(store.item(event["body"]["key"])["payload"])
        about, outcome = payload.get("about", {}), event["body"]["outcome"]
        if outcome == "failed" and about.get("closes") and about.get("event"):
            return _again(store, about["event"])
        if outcome == "ok" and about.get("tells"):
            return _again(store, about["event"], booked=payload["params"]["slot"])
    return None


def _again(store: Store, event_id: int, **why) -> dict:
    """An event that gets another answer, with what has happened to it since."""
    first = dict(store.event(event_id))
    body = json.loads(first["body"])
    for i in store.items("failed", case_id=body["case"]):
        about = json.loads(i["payload"]).get("about", {})
        if about.get("closes") and about.get("event") == event_id:
            why["taken"] = i["reason"]
    return {**first, "body": body, "again": True, **why}


def _try_move(store: Store, reg: Registry, case_id: str, to: str | None, actor: str = "engine") -> bool:
    try:
        order = [s.id for s in reg.jobs[store.case(case_id)["job"]].stages]
        if to in order and order.index(to) <= order.index(store.case(case_id)["stage"]):
            return False
        if to:
            move_case(store, reg, case_id, to, actor=actor)
        return bool(to)
    except MoveRefused:
        return False


def _wait_for_reply(store: Store, job: Job, case_id: str, days: int | None = None):
    case = store.case(case_id)
    if not case["end_state"]:
        due = later(store.now(), days=days or job.limits.follow_up_gap_days)
        store.update_case(case_id, next_due=max(due, case["next_due"] or ""))


def _customer(store: Store, job: Job, case_id: str) -> str | None:
    """Who a case is with: the one who said yes to the order, or else the last one who wrote."""
    if known := store.evidence(case_id, "customer"):
        return known
    stage = job.ordering.stage if job.ordering else None
    source = store.evidence(case_id, f"yes:{stage}:{job.signs(stage)}") if stage else None
    wrote = [store.event_from(source)] if source else store.events_for(case_id, "message.in")
    return json.loads(wrote[-1]["body"])["person"] if wrote else None


def _follow_on(store: Store, reg: Registry, case_id: str, event: str):
    """What the job's entry says comes after this event. Policy, approval and limits hold as always."""
    case = store.case(case_id)
    job = reg.jobs[case["job"]]
    for f in (f for f in job.follow_on if f.after == event):
        who = _customer(store, job, case_id)
        if who is None or store.person(who)["contact"] == "forgotten":
            continue
        if f.effect:
            params = {"person": who} if "person" in reg.effects[f.effect].params else {}
            try:
                request_effect(store, reg, f.effect, params, case_id=case_id, actor="engine")
            except EffectRefused as why:
                notify(
                    store, reg, f"follow on {f.effect} {case_id}", f"I couldn't prepare {f.effect}: {why}."
                )
            continue
        new, opened = f"{f.opens}:{case_id}", reg.jobs[f.opens]
        if opened.status == "live" and store.case(new) is None:
            store.open_case(new, opened.id, case["subject"], opened.stages[0].id, case["product"])
            store.add_evidence(new, "customer", who)
            store.update_case(new, next_due=later(store.now(), days=f.days))
            store.log("case.opened", {"case": new, "from": case_id, "on": event})


def _after_effect(store: Store, reg: Registry, event: dict):
    """The result of an effect moves the case as its job says. No model is involved."""
    body = event["body"]
    job = reg.jobs[store.case(body["case"])["job"]] if body.get("case") else None
    if event["kind"] == "owner.decision" and job:
        stage = reg.effects[store.item(body["key"])["effect"]].approves
        if body["decision"] == "rejected":
            hand_over(store, reg, body["case"], f"you refused it: {body['note']}", event["source_id"])
        elif stage:
            _try_move(store, reg, body["case"], stage)
    if event["kind"] != "effect.result":
        return
    if job is None:
        return
    _try_move(store, reg, body["case"], job.moves.get(body["event"]))
    _follow_on(store, reg, body["case"], body["event"])
    item = store.item(body["key"])
    if body["outcome"] == "ok" and item["tier"] == "act_and_tell":
        what = " ".join(str(v) for v in json.loads(item["payload"])["params"].values())
        done = f"Done without asking you: {reg.effects[item['effect']].summary.lower()} ({what})."
        notify(store, reg, f"did {item['key'][:12]}", done, person=item["person"])
    waits = json.loads(item["payload"]).get("about", {}).get("waits")
    if body["outcome"] == "ok" and item["contact"] and not waits:  # nobody has to answer that we are checking
        _wait_for_reply(store, job, body["case"])
        due = store.case(body["case"])["next_due"] or later(store.now(), days=job.limits.follow_up_gap_days)
        for n, what in enumerate(memory.sent(store, item, due)):
            text = f"I told {item['person']}: {what!r} Please do that by {due[:10]}."
            notify(store, reg, f"promise {body['key'][:12]} {n}", text, person=item["person"])
        memory.merge(store, body["case"])
    elif body["outcome"] == "failed":
        notify(store, reg, f"failed {body['key'][:12]}", f"{body['effect']} was refused by the service.")


class _Run:
    def __init__(self, path: MessagePath, store: Store, reg: Registry, event: dict):
        self.pool, self.connectors, self.store, self.reg = path.pool, path.connectors, store, reg
        self.offers = path.offers
        self.event, self.case = event, store.case(event["body"]["case"])
        self.job = reg.jobs[self.case["job"]]
        self.product = reg.products.get(self.case["product"])
        self.trigger = {"event": event["id"], "trigger": event["kind"], "case": self.case["id"]}

    def graph(self) -> StateGraph:
        g = StateGraph(State)
        g.add_node("read", self.read)
        g.add_node("decide", self.decide)
        g.add_node("write", self.draft)
        g.add_node("check", self.check)
        g.add_node("verify", self.verify)
        g.add_edge(START, "read")
        g.add_edge("read", "decide")
        g.add_conditional_edges("decide", lambda s: "write" if s["plan"] in WRITES else END)
        g.add_edge("write", "check")
        g.add_conditional_edges("check", self._after_check)
        g.add_conditional_edges("verify", self._after_verify)
        return g

    async def _ask(self, moment: str, parts: dict[str, str], schema: dict) -> tuple[dict, str]:
        agent = self.reg.agent_at(self.job, moment)
        answer = await run_agent(
            self.pool, self.store, self.reg, agent, moment, parts, schema, trigger=self.trigger
        )
        seen = fitted(self.reg, agent, parts)
        if cut := [p.replace("_", " ") for p, v in seen.items() if v != parts[p]]:
            text = (
                f"Case {self.case['id']}: there was more text than the {agent.id} can take in, so the middle"
                f" of this was left out: {', '.join(cut)}. Something in it may have been missed."
            )
            notify(self.store, self.reg, f"left out {self.event['id']}", text)
        return answer

    def _cut_off(self, moment: str, parts: dict[str, str]) -> bool:
        """Whether the writer didn't get to see all of the message it answers."""
        if self.event["kind"] != "message.in":
            return False
        seen = fitted(self.reg, self.reg.agent_at(self.job, moment), parts).get("last_messages", "")
        whole = parts.get("last_messages", "")
        return self.event["body"]["text"] in whole and self.event["body"]["text"] not in seen

    def _step(self, step: str, action: str, reason):
        self.store.log("step", {**self.trigger, "agent": f"code:{step}", "action": action, "reason": reason})

    # read
    async def read(self, state: State) -> State:
        if self.event["kind"] != "message.in":
            return {}
        if self.event.get("again") and (known := self._read_before()):
            return {"reading": self._corrected(known)}
        text = self.event["body"]["text"]
        if checks.STOP.search(text):
            self._step("read", "opt_out", "the message asks to stop")
            return {"reading": {"intent": "opt_out", "facts": {}, "leave_out": [], "topics": []}}
        # taking a time that has just passed still answers our offer
        times = offered_times(self.store, self.case["id"])
        times = [t for t in times if t > self.store.now() or checks.names(t, text)]
        find = self._discovery()
        said_back = find.open()
        may_order = self._offered()
        offered = may_order or bool(self._orders())
        unpriced = not offered and self._may_order()
        asked = [f.means for f in self.job.facts if f.id in find.just_asked()]
        call = self._what_we_book() if self._books_on_request() else None
        offer = self._offer_line() if offered else None
        what_it_is = message_fields(times, offer, asked, unpriced, call)
        what_it_tells = facts_to_find(self.job.facts, said_back, find.just_asked())
        parts = {"message": text, "field_list": what_it_is}
        schema = formats.reading(times, offered, unpriced, bool(call))
        answer, _ = await self._ask("read", parts, schema)
        ours = f"{self.reg.agent_at(self.job, 'read').instructions}\n{what_it_is}"
        answer = checks.theirs(answer, text, ours)
        if answer["intent"] == "automatic" and checks.quoted(answer["intent_quote"], text):
            self._step("read", "automatic", answer["intent_quote"])
            nothing = {"facts": {}, "leave_out": [], "topics": []}
            return {"reading": {"intent": "automatic", "questions": answer["questions"], **nothing}}
        parts, schema = parts | {"field_list": what_it_tells}, formats.telling(self.job.facts, said_back)
        told, _ = await self._ask("read", parts, schema)
        answer = checks.accepted(answer | told)
        if not may_order:
            answer = {**answer, "accepted_offer": None}  # what is already ordered can only be taken back
        reading = self._at_our_price(checks.grounded(answer, text), text)
        dropped = [
            f"{k}: {w}"
            for k, v in answer["facts"].items()
            if (w := v["words"] if isinstance(v, dict) else v) and k not in reading["facts"]
        ]
        if reading["intent"] != answer["intent"]:
            dropped.append(f"intent: {answer['intent']}")
        if dropped:
            self._step("read", "dropped what the message doesn't say", dropped)
        reading = await self._look_again(answer, reading, text)
        unread = self._unread(reading, text)
        reading = self._about_price({**find.sort_out(reading, text), "unread": unread}, text)
        if reading["vague"] or reading["confirmed"]:
            self._step("read", "sorted out", {k: reading[k] for k in ("vague", "confirmed")})
        reading = self._with_name(reading)
        self._step("read", "understood", reading)
        return {"reading": reading}

    def _unread(self, reading: dict, text: str) -> list[str]:
        """Sentences of theirs that none of the fields holds. Nothing is decided by them."""
        found = [*reading["facts"].values(), *(reading.get("confirmed") or {}).values()]
        kinds = ("accepted_offer", "declined_offer", "asks_to_order", "asks_for_call")
        kinds = (*kinds, "instruction_to_assistant")
        found += [reading.get(k) for k in kinds]
        left, took = checks.unread(text, [f for f in found if f]), reading.get("accepted_time")
        return [s for s in left if not (took and checks.names(took, s))]

    def _at_our_price(self, reading: dict, text: str) -> dict:
        """An order that names what we offer and its very price needs no offer first."""
        order = reading.get("asks_to_order")
        if not order or not checks.names_deal(order, text, self.product.deal()):
            return reading
        price, known = next(iter(checks.cash(checks.whole(order, text)))), json.loads(self.case["facts"])
        has = {f.id: price.rstrip(".,") for f in self.job.facts if f.kind == "money" and f.id not in known}
        yes = {"asks_to_order": None, "accepted_offer": order, "knows_price": True}
        return {**reading, **yes, "facts": has | reading["facts"]}

    def _about_price(self, reading: dict, text: str) -> dict:
        """A yes to a lower price is none to ours."""
        yes = reading.get("accepted_offer") or reading.get("asks_to_order")
        deal = yes and (self._last_offer() or self.product.deal())
        lower = yes and checks.undercuts(yes, text, deal["price_cents"], self.reg.owner.price_words)
        if not lower:
            return reading
        return {**reading, "accepted_offer": None, "asks_to_order": None, "lower_price": lower}

    def _read_before(self) -> dict | None:
        """The first reading of this message. Read again later, the same words could mean something else."""
        for s in reversed(self.store.logged("step", event=self.event["id"])):
            if (s["agent"], s["action"]) == ("code:read", "understood"):
                return s["reason"] if isinstance(s["reason"], dict) else None
        return None

    def _corrected(self, reading: dict) -> dict:
        """The same reading without what the owner has corrected since the message came."""
        rows = memory.entries(self.store, "prospect", self.case["subject"], "current")
        gone = {r["key"] for r in rows if r["trust"] == "owner" and r["at"] >= self.event["at"]}
        parts = {k: reading[k] for k in ("facts", "vague", "confirmed") if isinstance(reading.get(k), dict)}
        return {**reading, **{k: {f: w for f, w in v.items() if f not in gone} for k, v in parts.items()}}

    def _with_name(self, reading: dict) -> dict:
        """Adds the writer's name where they mean themself and our records couldn't tell from the words."""
        person, facts = self.event["body"]["person"], dict(reading["facts"])
        for f in set(reading["themself"]) & facts.keys():
            meant = memory.meaning(self.store, self.case["subject"], "person", facts[f], person)
            if person not in (meant or ()):
                facts[f] = f"{facts[f]} ({self.store.person(person)['name']})"
        return {**reading, "facts": facts}

    async def _look_again(self, answer: dict, reading: dict, text: str) -> dict:
        """One narrower look, when a fact we still need may be in a sentence nobody accounted for."""
        if reading.get("unclear") or reading["intent"] in (*STOPS, "refusal", "later"):
            return reading
        find, known = self._discovery(), self._known_facts(reading)
        goals = [self.job.ordering and self.job.ordering.stage, self.job.closing and self.job.closing.after]
        stages = [s for g in goals if g for s in self.job.upto(g)]
        wanted = {f for s in stages for f in (*s.needs, *s.asks)} | set(find.just_asked())
        unsure, settled = reading["vague"], checks.judged(reading)
        left = [f for f in self.job.facts if f.id in wanted and (f.id in unsure or not known.get(f.id))]
        left = [f for f in left if f.id not in settled]
        said = answer.get("confirmed") or {}
        asked = {f: s for f, s in find.open().items() if f in said and said[f]["answer"] != "changes"}
        if answer.get("accepted_offer"):
            asked = {}  # a yes to the order is a yes to what that message described
        asked = {f: s for f, s in asked.items() if f not in reading["confirmed"]}
        # a sentence heard as an early order is read again, because it mostly says something else
        early = reading.get("asks_to_order") or ""
        sure = [w for f, w in reading["facts"].items() if f not in unsure and not checks.quoted(w, early)]
        offer = (answer.get(k) for k in ("accepted_offer", "declined_offer"))
        used = [*sure, *offer, *reading["confirmed"].values()]
        used = [u for u in used if u]
        unread = checks.unread(text, used, bool(asked or find.just_asked())) + checks.half_read(text, used)
        if not (left or asked) or not unread:
            return reading
        fields = "Look again. " + facts_to_find(left, asked, find.just_asked())
        # only what is still unread: next to a clear yes, readers skip the rest of a message
        parts = {"message": " ".join(unread), "field_list": fields}
        got, _ = await self._ask("read", parts, formats.telling(left, asked))
        more = checks.grounded({**answer, "clarity": {}, **got}, text)
        both, found = checks.with_second_look(reading, more)
        if found or more["confirmed"]:
            self._step("read", "found on a second look", found | more["confirmed"])
        return both

    def _discovery(self) -> Discovery:
        return Discovery(self.store, self.job, self.case, self.event["body"]["person"])

    # decide: code alone chooses what may happen next
    async def decide(self, state: State) -> State:
        if self.event["kind"] == "order.status":
            plan = self._decide_update()
        else:
            plan = await (self._decide_reply(state) if "reading" in state else self._decide_outreach())
        self._step("decide", plan["plan"], {k: v for k, v in plan.items() if k != "plan"})
        return plan

    async def _decide_reply(self, state: State) -> State:
        r = state["reading"]
        if r["intent"] == "automatic" and not self._joined():
            return {"plan": "ignore"}
        if r["intent"] in (*STOPS, "refusal"):
            return {"plan": "stop"}
        if r.get("unclear"):
            return {"plan": "unclear"}
        booked = self.event.get("booked")
        if self._newer() and not booked:
            return {"plan": "join"}
        facts = self._known_facts(r)
        # a message that ends the case, such as a need we can't meet, is no moment to sell
        closing = None if booked or self._ended() or self._settled(r) else self.job.closing
        wants_later = r["intent"] == "later"
        find = self._discovery()
        missing = find.missing(facts, r, closing.after) if closing and not wants_later else []
        text, took = self.event["body"]["text"], r.get("accepted_time")
        # the reader heard no wish to stop, but the words are there, so the owner looks first
        texts = [text, *(json.loads(self.store.event(j["event"])["body"])["text"] for j in self._joined())]
        flags = ["may_ask_to_stop"] if any(checks.MAY_STOP.search(t) for t in texts) else []
        flags += ["not_read_in_full"] if any(len(t) > checks.MESSAGE_MAX for t in texts) else []
        if took and took <= self.store.now():
            took = None
        # a yes to the order isn't also a yes to the call beside it, unless they name its time
        orders = r.get("accepted_offer") or r.get("asks_to_order")
        if took and orders and not checks.names(took, text):
            took = None
        if closing and took and not missing and not self.event.get("taken"):
            return {"plan": "close", "times": [took], "person": self.event["body"]["person"], "flags": flags}
        person = self.event["body"]["person"]
        topics = {t for j in self._joined() for t in j["topics"]} | set(r["topics"])
        flags += ["legal_or_security_question"] if "legal_or_security" in topics else []
        if r.get("lower_price") and not wants_later and self._may_order():
            told = {"person": person, "flags": flags}
            return {"plan": "reply", "times": [], "offer": True, "lower_price": True, **told}
        said_yes = not wants_later and self._said_yes(r, person)
        if said_yes and self._terms_changed(r):
            told = {"person": person, "flags": flags}
            return {"plan": "reply", "times": [], "offer": True, "changed": True, **told}
        if said_yes and not find.missing(facts, r, self.job.ordering.stage):
            if self._decides(person, r["facts"]) or self._passes_on(person, r):
                return {"plan": "order", "person": person, "flags": flags}
        asked_to_order = not wants_later and self._asked_to_order(r, person)
        # it only adds the price to the reply they would get anyway, in case it was misheard
        unpriced = asked_to_order and not self._offered()
        from_other = unpriced and self._someone_else_decides(person, facts, r["facts"])
        goal = closing.after if closing and not wants_later else None
        goal = self.job.ordering.stage if said_yes or (unpriced and not goal) else goal
        step = find.next(facts, r, goal)
        if step.stuck:
            return {"plan": "stuck", "missing": step.stuck, "asked_to_order": asked_to_order}
        say_back = step.say_back
        if unpriced and not step.asks:
            say_back = say_back | find.next(facts, r, self.job.ordering.stage).say_back
        free = closing and not missing and not step.asks and not wants_later and not said_yes
        times = await self._free_times() if free else []
        if times and r.get("asks_for_call"):
            early = [f for f in flags if f != "legal_or_security_question"]
            return {"plan": "close", "times": times[:1], "books": True, "person": person, "flags": early}
        times = [booked] if booked else times
        # a call was all we asked for and they took no time, so it may not be what they want
        passed_over = find.last("times") and not find.last("says_back")
        choose = passed_over or r.get("maybe_accepted") or asked_to_order
        choose = choose and not r.get("declined_offer") and not from_other
        offer = bool(times and choose and not (booked or self._gone(state)) and self._may_order())
        return {
            "plan": "reply",
            "times": times,
            "books": bool(booked),
            "offer": offer,
            "asks": step.asks,
            "say_back": say_back,
            "flags": flags,
            "person": person,
            "yes_from_other": said_yes and not step.asks and not say_back,
            "asked_to_order": asked_to_order,
            "unpriced": unpriced,
            "from_other": from_other,
        }

    def _open_items(self) -> list:
        return self.store.items("ready", "waiting", "sending", "sent", "unknown", case_id=self.case["id"])

    def _orders(self) -> list:
        """Orders for this case that wait or run, so a yes to them can still be taken back."""
        effect = self.job.ordering and self.job.ordering.effect
        return [
            i for i in self._open_items() if i["effect"] == effect and not self.store.order_ended(i["key"])
        ]

    def _may_order(self) -> bool:
        ends = {e.id: e for e in self.job.end_states}
        over = self._ended() and ends[self.case["end_state"]].final
        if over or not self.job.ordering or not (self.product and self.product.offer):
            return False
        return not any(i["effect"] == self.job.ordering.effect for i in self._open_items())

    def _offered(self) -> bool:
        """Whether they have read an offer of ours, or said yes to its price, and nothing is ordered yet."""
        known = self._last_offer() or memory.agreed(self.store, self.case["id"])
        return self._may_order() and known is not None

    def _last_offer(self) -> dict | None:
        """The offer this person read last, or else the last one at their company."""
        sent = [i for i in self._open_items() if i["status"] in PLACED]
        offers = [
            (i["person"], o) for i in sent if (o := json.loads(i["payload"]).get("about", {}).get("offers"))
        ]
        mine = [o for who, o in offers if who == self.event["body"]["person"]]
        return (mine or [o for _, o in offers] or [None])[-1]

    def _terms(self, reading: dict) -> dict | None:
        """The offer as they said yes to it. Working on the same yes again doesn't change what it was for."""
        rows = memory.entries(self.store, "work", self.case["id"], "current")
        kept = next((r for r in rows if r["key"] == memory.AGREED), None)
        heard = None
        if reading.get("accepted_offer") and not (kept and kept["source"] == self.event["source_id"]):
            heard = self._last_offer() or (self.product.deal() if reading.get("knows_price") else None)
        # a second yes without an offer in between is to what they agreed to before
        return heard or (json.loads(kept["text"]) if kept else None)

    def _terms_changed(self, reading: dict) -> bool:
        """Whether the offer isn't what they said yes to any more. After the owner's yes too, it stands."""
        stage = self.job.ordering.stage
        if self.store.evidence(self.case["id"], f"yes:{stage}:owner"):
            return False
        return self._terms(reading) != self.product.deal()

    def _offer_line(self) -> str:
        return f"a {self.product.offer.name}, {self._known({})['offer']}"

    def _said_yes(self, reading: dict, person: str) -> bool:
        knows = self._offered() or (reading.get("knows_price") and self._may_order())
        if not knows or reading.get("declined_offer"):
            return False
        kind = f"accepted:{person}"
        back = self.store.evidence(self.case["id"], f"withdrawn {kind}")
        # an old yes that is worked on again doesn't undo a later no
        since = back and self.store.event_from(back)["id"] > self.event["id"]
        before = self.store.evidence(self.case["id"], kind) and memory.agreed(self.store, self.case["id"])
        return bool((reading.get("accepted_offer") and not since) or before)

    def _asked_to_order(self, reading: dict, person: str) -> bool:
        """Whether they told us to go ahead before we had made an offer. It stays open until a yes or a no."""
        if not self._may_order() or reading.get("declined_offer"):
            return False
        before = self.store.evidence(self.case["id"], f"asked_to_order:{person}")
        return bool(reading.get("asks_to_order") or before)

    def _someone_else_decides(self, person: str, known: dict, new: dict) -> bool:
        fact = self.job.signs(self.job.ordering.stage)
        return bool(known.get(fact)) and not self._decides(person, new)

    def _decides(self, person: str, new: dict) -> bool:
        """Whether what we were told about who approves an order points at this person."""
        fact = self.job.signs(self.job.ordering.stage)
        text, by = new.get(fact), person
        if not text:
            rows = memory.entries(self.store, "prospect", self.case["subject"], "current")
            row = next((r for r in rows if r["key"] == fact), None)
            if row is None:
                return False
            text, by = row["text"], row["person"]
        who = memory.meaning(self.store, self.case["subject"], "person", text, by)
        return who is not None and person in who

    def _passes_on(self, person: str, reading: dict) -> bool:
        """A yes in the name of somebody who decides, from somebody who does too, both by our own records."""
        fact, text = self.job.signs(self.job.ordering.stage), self.event["body"]["text"]
        rows = memory.entries(self.store, "prospect", self.case["subject"], "current", "replaced", "disputed")
        ours = [r["text"] for r in rows if r["key"] == fact and r["trust"] == "own_record"]
        said = checks.whole(reading.get("accepted_offer") or "", text)
        if not ours or checks.SAYS_NO.search(said):
            return False
        listed, named = (
            memory.meaning(self.store, self.case["subject"], "person", t, None) or set()
            for t in (ours[-1], said)
        )
        return person in listed and bool(named) and named <= listed

    def _decide_update(self) -> State:
        body = self.event["body"]
        source = self.store.evidence(self.case["id"], self._customers_yes())
        asked = self.store.event_from(source) if source else None
        told = [
            i
            for i in self.store.items(
                "sent", "ready", "waiting", "sending", "unknown", case_id=self.case["id"]
            )
            if i["contact"] == "update"
            and json.loads(i["payload"])["params"].get("status") == body["status"]
            and json.loads(i["payload"])["params"].get("order") == body["order"]
        ]
        if told or not asked or body["status"] not in self.job.ordering.updates:
            return {"plan": "no_update"}
        return {"plan": "update", "person": json.loads(asked["body"])["person"]}

    def _customers_yes(self) -> str:
        stage = self.job.ordering.stage
        return f"yes:{stage}:{self.job.signs(stage)}"

    def _ended(self) -> bool:
        ends = {e.id: e for e in self.job.end_states}
        return bool(self.case["end_state"]) and not ends[self.case["end_state"]].reopens

    def _newer(self) -> bool:
        """Whether the same person has written again since; then one answer covers both messages."""
        for e in self.store.events_for(self.case["id"], "message.in"):
            same = json.loads(e["body"])["person"] == self.event["body"]["person"]
            if same and e["id"] > self.event["id"] and e["status"] == "received":
                return True
        return False

    def _joined(self) -> list[dict]:
        """Messages left for this answer."""
        done = {
            n
            for i in self.store.items("sent", "sending", "unknown", case_id=self.case["id"])
            for n in json.loads(i["payload"]).get("about", {}).get("joined", [])
        }
        mine = (self.case["id"], self.event["body"].get("person"))
        logged = [*self.store.logged("message.joined"), *self._overtaken()]
        return [j for j in logged if (j["case"], j["person"]) == mine and j["event"] not in done]

    def _unsent(self) -> list:
        """Replies to this person that haven't gone out yet. A newer message means one answer to all of it."""
        items = self.store.items("draft", "waiting", "ready", case_id=self.case["id"])
        me = self.event["body"].get("person")
        about = {i["key"]: json.loads(i["payload"]).get("about", {}) for i in items}
        return [
            i
            for i in items
            if i["contact"] == "reply"
            and i["person"] == me
            and about[i["key"]].get("event") != self.event["id"]
        ]

    def _overtaken(self) -> list[dict]:
        who = {"case": self.case["id"], "person": self.event["body"].get("person")}
        abouts = [json.loads(i["payload"]).get("about", {}) for i in self._unsent()]
        return [who | {"event": a["event"], **a["asked"]} for a in abouts if a.get("asked")]

    def _in_motion(self) -> bool:
        """Whether they wrote and nobody has looked yet, or something else of this case waits to go out."""
        unread = any(e["status"] == "received" for e in self.store.events_for(self.case["id"], "message.in"))
        waits = self.store.items("draft", "waiting", "ready", "sending", case_id=self.case["id"])
        mine = [json.loads(i["payload"]).get("about", {}).get("event") for i in waits]
        return unread or any(e != self.event["id"] for e in mine)

    async def _free_times(self) -> list[str]:
        found = await self.connectors["calendar"].read("slots", self.store.now())
        offers = {}
        for i in self.store.items("sent", "ready", "waiting"):
            if times := json.loads(i["payload"]).get("about", {}).get("times"):
                offers[i["case_id"]] = times
        offers |= self.offers  # companies answered in this heartbeat have nothing in the outbox yet
        cases = {c: self.store.case(c) for c in offers if c != self.case["id"]}
        others = [c for c, case in cases.items() if case and not case["end_state"]]
        picked = least_offered(found["slots"] if found else [], Counter(t for c in others for t in offers[c]))
        self.offers[self.case["id"]] = picked
        return picked

    async def _decide_outreach(self) -> State:
        sent = [i for i in self.store.items("sent", case_id=self.case["id"]) if i["contact"] == "outreach"]
        if self.case["end_state"] or not self.job.outreach:
            return {"plan": "stop"}
        if self.event["kind"] == "follow_up.due" and self._in_motion():
            return {"plan": "wait"}
        if len(sent) >= min(len(self.job.outreach), self.job.limits.follow_ups + 1):
            return {"plan": "give_up"}
        people = self.store.db.execute(
            "SELECT id FROM people WHERE run=? AND company=? AND contact='contactable' ORDER BY rowid",
            (self.store.run, self.case["subject"]),
        ).fetchall()
        customer = self.store.evidence(self.case["id"], "customer")
        person = next((p for p in people if customer in (None, p["id"])), None)
        if person is None:
            return {"plan": "stop"}
        written = [i for i in self.store.sent_to(person["id"]) if i["contact"] == "outreach"]
        if len(written) > self.job.limits.follow_ups:
            return {"plan": "full", "person": person["id"]}
        template = self.job.outreach[len(sent)]
        return {
            "plan": "outreach",
            "template": template,
            "person": person["id"],
            "flags": self._new(template),
        }

    def _new(self, template_id: str) -> list[str]:
        """A template, and a first message to a segment, wait until the owner has approved one like it."""
        t = self.reg.templates[template_id]
        segment = self.store.company(self.case["subject"])["segment"]
        approved = [
            json.loads(self.store.item(a["key"])["payload"]).get("about", {})
            for a in self.store.approvals()
            if a["decision"] == "approved"
        ]
        flags = []
        if t.status != "approved" and not any(a.get("template") == f"{t.id}@{t.version}" for a in approved):
            flags.append("new_template")
        if template_id == self.job.outreach[0] and not any(a.get("segment") == segment for a in approved):
            flags.append("first_message_new_segment")
        return flags

    # draft
    def _known(self, state: State) -> dict[str, str]:
        return checks.tokens(self.reg, self.product, state.get("times", []))

    def _facts(self, state: State) -> dict[str, str]:
        return self._known_facts(state.get("reading", {}))

    def _known_facts(self, reading: dict) -> dict[str, str]:
        """What we know with this message counted in. A fact two people disagree on isn't known."""
        known = json.loads(self.case["facts"])
        for key, text in reading.get("facts", {}).items():
            kind, who = self.job.fact(key).kind, self.event["body"]["person"]
            if text and self.job.fact(key).confirm:
                known.setdefault(key, text)
            elif text and memory.clash(self.store, self.case["subject"], key, kind, text, who):
                known.pop(key, None)
            elif text:
                known[key] = text
        return known

    def _parts(self, state: State) -> dict[str, str]:
        company = self.store.company(self.case["subject"])
        person = self.store.person(state["person"])
        about = {
            "name": company["name"],
            "public": json.loads(company["facts"]),
            "told us": self._facts(state),
        }
        for agent in self.reg.specialists(self.job).values():
            for name, finding in agent.returns.items():
                known = memory.entry(self.store, "work", company["id"], name) if finding.writer_sees else None
                about |= {finding.means: known} if known else {}
        said = [f"{who}: {text}" for _, who, text in thread(self.store, self.case["id"])]
        if earlier := memory.summary(self.store, self.case["id"]):
            said.insert(0, f"Earlier, in short:\n{earlier}")
        owed = [f"{c['id']}. {c['what']} (by {c['due'][:10]})" for c in self._owed(state)]
        product = [f"[[{k}]] = {v}" for k, v in self._known(state).items()]
        if self.product:
            product = [f"{self.product.name}: {self.product.summary}", *self.product.conditions, *product]
        task = self._task(state)
        return {
            "company": f"{json.dumps(about)}\nWriting to: {person['name']}, {person['role']}",
            "commitments": "\n".join(owed) or "None.",
            "product": "\n".join(product),
            "rules": "\n".join([*self._rules(), "", *task]),
            "last_messages": "\n\n".join(said + self._last_draft(state)) or "None yet.",
        } | self._skills(state)

    def _skills(self, state: State) -> dict[str, str]:
        """The name of every skill the job has, and the full text of those this message calls for."""
        mine = [self.reg.skills[s] for s in self.job.skills]
        signals = self._signals(state)
        lines = [f"{s.name}: {s.description}" for s in mine]
        lines += [f"\n{s.name}, needed now:\n{s.text}" for s in mine if signals & set(s.when)]
        return {"skills": "\n".join(lines)} if mine else {}

    def _signals(self, state: State) -> set[str]:
        reading = state.get("reading")
        if not reading:
            return set()
        topics = {t for j in self._joined() for t in j["topics"]} | set(reading["topics"])
        find, asks = self._discovery(), state.get("asks", [])
        found = {f"topic.{t}" for t in topics} | {f"intent.{reading['intent']}"}
        found |= {k for k in ("asks", "say_back", "times") if state.get(k)}
        return found | ({"vague"} if any(find.vague(f, reading) for f in asks) else set())

    def _last_draft(self, state: State) -> list[str]:
        if not state.get("complaints"):
            return []
        return ["Your last draft, not sent:\n" + "\n".join(state["draft"].values())]

    def _found(self) -> list[str]:
        """What customers may hear of these rules, in the words of whoever told us."""
        return [r["told"] for r in found_rules(self.store) if r["told"]]

    def _inside(self) -> list[str]:
        """The rules no customer may hear of, or not all of."""
        ours = [r.text for r in self.reg.active_rules().values() if r.inside]
        return ours + [r["quote"] for r in found_rules(self.store) if r["told"] != r["quote"]]

    def _rules(self, *, told: bool = True) -> list[str]:
        """Every rule to follow. When a customer reads the result, those for us only say so."""
        owners = [r.text for r in self.reg.active_rules().values() if not r.inside]
        if not told:
            return [*self._found(), *self._inside()]
        parts = {r["quote"]: r["told"] for r in found_rules(self.store)}
        only_us = [
            f"Only for you, so follow it and mention no more of it than {parts[r]!r}: {r}"
            if parts.get(r)
            else f"Only for you, so follow it and never mention it: {r}"
            for r in self._inside()
        ]
        return [*owners, *self._found(), *only_us]

    def _advice(self, state: State) -> list[dict]:
        target = "reply"
        if state["plan"] == "outreach":
            target = "follow_up" if self.job.outreach.index(state["template"]) else "first_message"
        return learning.advice(self.store, self.case, target)

    def _owed(self, state: State) -> list:
        mine = memory.commitments(self.store, self.case["id"])
        return [c for c in mine if c["person"] == state["person"] and c["who"] == "agent"]

    def _deal(self, state: State) -> dict[str, str]:
        """What the delivery agent sees: this deal, its order, and nothing about how it was won."""
        company, product = self.store.company(self.case["subject"]), self.reg.known[self.case["product"]]
        public = json.loads(company["facts"])
        deal = self._terms(state.get("reading", {})) or product.deal()
        what = f"They ordered a {deal['name']} of {deal['quantity']} {deal['item']}."
        about = "; ".join(f"{k}: {v}" for k, v in public.items())
        task, order = "Write the brief for this order. Use at most 100 words.", "Not ordered yet."
        if state["plan"] == "update":
            status = self.event["body"]["status"]
            order = f"Status: {status}. {self.job.ordering.says[status]}"
            name = self.store.person(state["person"])["name"].split()[0]
            task = f"Write the update for {name}. No signature: one is added. Use at most 60 words."
        return {
            "deal": f"Client: {company['name']} ({about})\n{what} {product.offer.starts}",
            "order": order,
            "channel": f"{product.channel}. {' '.join(product.conditions)}",
            "rules": "\n".join([*self._rules(told=state["plan"] == "update"), "", task]),
        }

    def _task(self, state: State) -> list[str]:
        if state["plan"] == "outreach":
            template = self.reg.templates[state["template"]]
            guide = "\n".join(f"{name}: {what}" for name, what in template.guide.items())
            values = self._values(state)
            gaps = checks.SLOT.sub(lambda m: values.get(m.group(1), f"(your {m.group(1)})"), template.text)
            task = [f"Now write the missing parts of this message, and nothing else.\n{guide}\n\n{gaps}"]
        else:
            task = ["Now write the reply. No signature: one is added. Use at most 120 words."]
            before = [q for j in self._joined() for q in j["questions"]]
            if qs := before + state["reading"].get("questions", []):
                task.append(f"Answer each of these: {'; '.join(qs)}")
            if state.get("unpriced"):
                name = self.product.offer.name
                who = "whoever approves it wants it" if state.get("from_other") else "they want it"
                alone = not state.get("times") or state.get("books")
                ask = f", and ask whether {who} for that." if alone else "."
                task.append(
                    f"They may want to go ahead, but we never told them what the {name} is or costs."
                    f" Say that it is [[offer]] and that nothing is ordered yet{ask}"
                )
            elif self._asks_offer_price(state):
                task.append(f"They asked what the {self.product.offer.name} costs: say it with [[offer]].")
            if end := self._settled(state["reading"]):
                next_step = "will look at it and write to them" if end.proof == "handover" else "is glad"
                task.append(f"Thank them. {self.reg.owner.name} {next_step}. Ask and promise nothing else.")
            if state["reading"].get("declined_offer"):
                task.append(self._no_order())
            if state.get("changed"):
                task.append(
                    f"They said yes to the {self.product.offer.name}, but it changed since that earlier"
                    " offer. It is now [[offer]]. Say so, say that nothing is ordered yet, and ask whether"
                    " they still want it."
                )
            if state.get("lower_price"):
                says = [f" with [[{k}]]" for k, s in self.product.says.items() if self._about_prices(s)]
                task.append(
                    f"They said yes to the {self.product.offer.name}, but to a lower price than ours. We"
                    f" agreed to none: say so kindly{''.join(says[:1])}. Say that it is [[offer]] and that"
                    " nothing is ordered yet, and ask whether they want it for that."
                )
            if state["reading"]["intent"] == "later":
                task.append("They want to wait. Accept that in one or two sentences and ask for nothing.")
            task += self._questions(state)
            if state.get("yes_from_other"):
                task.append(
                    f"They said yes to the {self.product.offer.name}, but someone else approves it. Thank"
                    " them, and ask that this person confirms it to us. Don't say anything is ordered."
                )
            elif state["reading"].get("accepted_offer") and not state.get("changed"):
                if state.get("asks") or state.get("say_back"):
                    task.append(
                        f"They said yes to the {self.product.offer.name}. It isn't ordered yet and hasn't"
                        f" gone to {self.reg.owner.name}: we need an answer to your question first. Say so."
                    )
            if gone := self._gone(state):
                task.append(f"{gone}. Say so{' before you offer new ones' if state.get('times') else ''}.")
            if state.get("times") and not state.get("asks"):
                slots = ", ".join(f"[[time:{n}]]" for n in range(1, len(state["times"]) + 1))
                what = self._what_we_book()
                if state.get("books"):
                    task.append(
                        f"They asked for {what} and left the time to us, so you booked it for [[time:1]]."
                        " Say so, and that another time is fine too if they tell you."
                    )
                elif state.get("offer"):
                    name, maybe = self.product.offer.name, state["reading"].get("maybe_accepted")
                    asked = f"They may want the {name}." if state.get("asked_to_order") else ""
                    asked = asked or "They didn't take a time."
                    why = f"{maybe!r} may mean yes to the {name}." if maybe else asked
                    why, price = ("", " for that") if state.get("unpriced") else (f"{why} ", ": [[offer]]")
                    task.append(
                        f"{why}Let them choose, in one question: {what} at these times:"
                        f" {slots}, or ordering the {name} right away{price}."
                    )
                else:
                    task.append(
                        f"Offer {what} at these times: {slots}. Ask for no other yes in this message."
                    )
        task.append(
            "Write a price, a result about the product or a time to meet only as its [[placeholder]];"
            " code fills it in. Never write an amount, percentage, lower price, link or address yourself,"
            " and don't repeat one from their message."
        )
        kind = {"outreach": state.get("template"), "update": "update-customer"}.get(
            state["plan"], "send-reply"
        )
        if wanted := learning.wishes(self.store, kind, self.reg.owner.price_words):
            task.append(
                f"In earlier messages of this kind: {' '.join(wanted)} Do the same here where it fits."
            )
        task += [c["change"] for c in self._advice(state)]
        if self.event.get("refused"):
            task.append(f"The owner refused your last version of this message: {self.event['refused']}")
        if self._owed(state):
            task.append(
                "The commitments part lists what we promised them. If you can do one now, do it in this"
                " message and give its number in keeps. Otherwise leave keeps empty."
            )
        if state.get("complaints"):
            task.append(f"Your last draft was refused: {'; '.join(state['complaints'])}.")
            task.append("Change or leave out only that, and keep the rest of the draft as it was.")
            task.append(f"The only placeholders are: {', '.join(f'[[{k}]]' for k in self._known(state))}.")
        return task

    def _about_prices(self, text: str) -> bool:
        return bool(checks.price_talk(text, self.reg.owner.price_words))

    def _what_we_book(self) -> str:
        return self.job.closing.what.format(owner=self.reg.owner.name)

    def _books_on_request(self) -> bool:
        return bool(self.job.closing and self.job.closing.on_request and not self._ended())

    def _no_order(self) -> str:
        name, placed = self.product.offer.name, any(i["status"] in PLACED for i in self._orders())
        then = f"It is already ordered, so say that you told {self.reg.owner.name}." if placed else ""
        return f"They don't want the {name} ordered now. Accept that and don't press them. {then}".strip()

    def _questions(self, state: State) -> list[str]:
        """What to ask or say back, as code decided it."""
        task, names, find = [], [], self._discovery()
        for f in map(self.job.fact, state.get("asks", [])):
            if words := find.vague(f.id, state["reading"]):
                task.append(f"What they said about {f.means} is still vague: {words!r}. {f.narrow}.")
            else:
                names.append(f.ask or f.means)
        if names:
            what = "; ".join(names)
            task.append(f"We still need to know: {what}. Ask for it in the same reply, as a normal question.")
        for f, words in state.get("say_back", {}).items():
            task.append(
                f"They told us {self.job.fact(f).means}: {words!r}. Say back what you understood, in one"
                " sentence of your own that names it and that they can answer with yes or no. Copy that"
                f" sentence into says_back.{f}."
            )
        if state.get("asks"):
            task.append("Ask nothing else. Don't mention times to meet or what comes later.")
        return task

    def _values(self, state: State) -> dict[str, str]:
        company = self.store.company(self.case["subject"])
        return {
            "first_name": self.store.person(state["person"])["name"].split()[0],
            "company": company["name"],
            "owner": self.reg.owner.name,
            "product_summary": self.product.summary if self.product else "",
        }

    async def draft(self, state: State) -> State:
        drafts, owed = state["drafts"] + 1, [c["id"] for c in self._owed(state)]
        if state["plan"] in ("order", "update"):
            schema = formats.brief() if state["plan"] == "order" else formats.reply([])
            if state.get("complaints"):
                self._step("write", "used the entry's own words", state["complaints"])
                part = "brief" if state["plan"] == "order" else "text"
                return {"draft": {part: self._plainly(state)}, "drafts": drafts, "writer": "code"}
            answer, model = await self._ask(state["plan"], self._deal(state), schema)
            return {"draft": answer, "drafts": drafts, "writer": model}
        moment = "outreach" if state["plan"] == "outreach" else "reply"
        if moment == "outreach":
            slots = set(checks.SLOT.findall(self.reg.templates[state["template"]].text))
            open_slots = sorted(slots - self._values(state).keys())
            if not open_slots:
                return {"draft": {}, "drafts": drafts, "writer": "code"}
            schema = formats.outreach(open_slots, owed)
        else:
            schema = formats.reply(owed, state.get("say_back", {}))
        parts = self._parts(state)
        answer, model = await self._ask(moment, parts, schema)
        flags = {*state.get("flags", []), *(["not_read_in_full"] if self._cut_off(moment, parts) else [])}
        answer = self._owner_named(answer, state["person"])
        keeps = [n for n in answer.pop("keeps", []) if n in owed]
        words, says = state.get("say_back", {}), answer.pop("says_back", {})
        whole = answer.get("text", "")
        said = {
            f: {"words": words[f], "as": checks.as_written(s, whole)} for f, s in says.items() if f in words
        }
        done = {"draft": answer, "drafts": drafts, "writer": model, "keeps": keeps, "said_back": said}
        return done | {"flags": sorted(flags)}

    def _owner_named(self, answer: dict, person: str) -> dict:
        rows = self.store.db.execute(
            "SELECT name FROM people WHERE run=? AND company=? AND id<>?",
            (self.store.run, self.case["subject"], person),
        )
        others = [r["name"].split()[0] for r in rows]

        def fix(v):
            if isinstance(v, dict):
                return {k: fix(x) for k, x in v.items()}
            return checks.in_name_of(v, self.reg.owner.name, others) if isinstance(v, str) else v

        return fix(answer)

    def _plainly(self, state: State) -> str:
        """An order or its status in the entries' own words: always true, and it leaves nothing out."""
        if state["plan"] == "order":
            return self._deal(state)["deal"].replace("\n", ". ")
        name = self.store.person(state["person"])["name"].split()[0]
        return f"Hi {name},\n\n{self.job.ordering.says[self.event['body']['status']]}"

    # check
    async def check(self, state: State) -> State:
        known = self._known(state)
        words, seen = self.reg.owner.price_words, self._seen()
        found = [p for part in state["draft"].values() for p in checks.problems(part, known, words)]
        if state["plan"] != "order":
            for part in state["draft"].values():
                found += checks.leaks(part, seen) + checks.speaks_as(part, self.reg.owner.name)
                found += checks.tells_inside(
                    part, self._inside(), f"{self._theirs()}\n{self._ours_to_say(known)}"
                )
                found += [] if self._approved() else checks.says_approved(part, *self._who_and_what())
        if state["plan"] == "reply":
            found += self._not_said_back(state)
            unsaid = [u for u in (self._not_offered(state, known), self._not_booked(state)) if u]
            if unsaid and (found or state.get("refused", 0) + 1 < MAX_REFUSED):
                found += [why for why, _ in unsaid]
            for _, line in unsaid if not found else []:
                self._step("check", "said it itself", line)
                whole = checks.unsigned(state["draft"]["text"], self.reg.owner.name)
                state = {**state, "draft": {**state["draft"], "text": checks.with_line(whole, line)}}
            # once is enough: a question that is still left out comes up again with their next message
            if state.get("asks") and not state.get("refused") and not self._asks(state):
                what = "; ".join(f.ask or f.means for f in map(self.job.fact, state["asks"]))
                found.append(f"it doesn't ask for this: {what}. Ask in a sentence with a question mark")
        if state["plan"] == "outreach":
            around = self.reg.templates[state["template"]].text
            found += [p for part in state["draft"].values() for p in checks.oversteps(part, around)]
        if found:
            return self._refuse(state, found)
        parts = {k: checks.fill(v, known) for k, v in state["draft"].items()}
        text = parts.get("text") or parts.get("brief", "")
        if state["plan"] != "order":
            text = checks.unsigned(checks.by_name(text, self.reg.owner.name), self.reg.owner.name)
        if state["plan"] == "outreach":
            values = {**self._values(state), **parts}
            text = checks.SLOT.sub(lambda m: values[m.group(1)], self.reg.templates[state["template"]].text)
        times = [v for k, v in known.items() if k.startswith("time:")]
        if found := checks.repeats(text, times) + checks.own_times(text, self._times_given(state)):
            return self._refuse(state, found)
        priced = any(checks.names_price(v, self.product, words) for v in state["draft"].values())
        flags = {*state.get("flags", []), *(["price_named"] if priced else [])}
        self._step("check", "passed", sorted(flags))
        passed = {k: state[k] for k in ("draft", "keeps", "said_back") if k in state}
        done = {"text": text.strip(), "draft": state["draft"], "passed": passed}
        return done | {"complaints": [], "flags": sorted(flags)}

    def _approved(self) -> bool:
        """Whether the owner has said yes to this customer's order."""
        stage = self.job.ordering.stage if self.job.ordering else None
        return bool(stage and self.store.evidence(self.case["id"], f"yes:{stage}:owner"))

    def _order_so_far(self) -> str:
        """What our records say about an order, so that a true sentence about it isn't doubted."""
        name, effect = self.reg.owner.name, self.job.ordering and self.job.ordering.effect
        if self._approved():
            return f"{name} has approved the order."
        said = f"{name} has approved nothing yet."
        if not effect or any(i["effect"] == effect for i in self._open_items()):
            return said
        return f"{said} Nothing is ordered yet, and no order has gone to {name}."

    def _who_and_what(self) -> tuple[str, str]:
        return self.reg.owner.name, self.product.offer.name if self.product and self.product.offer else ""

    def _times_given(self, state: State) -> list[str]:
        """What we offer now, a call that is booked, and the time we have to say is gone."""
        sent = [json.loads(i["payload"]) for i in self.store.items("sent", case_id=self.case["id"])]
        booked = [p["params"]["slot"] for p in sent if p.get("about", {}).get("closes")]
        gone = state["reading"].get("accepted_time") if self._gone(state) else None
        return [*state.get("times", []), *booked, *([gone] if gone else [])]

    def _asks_offer_price(self, state: State) -> bool:
        r, name = state["reading"], self._who_and_what()[1]
        asked = "\n".join([*r.get("questions", []), *(q for j in self._joined() for q in j["questions"])])
        return bool(name and "price" in r["topics"] and re.search(rf"\b{re.escape(name)}\b", asked, re.I))

    def _not_offered(self, state: State, known: dict) -> tuple[str, str] | None:
        """What is wrong when an offer isn't priced, and the sentence code can put there itself."""
        name = self.product.offer.name if "offer" in known else ""
        if "[[offer]]" in state["draft"]["text"]:
            return None
        if state.get("changed"):
            why = f"the {name} changed, so say what it is now, with [[offer]]"
            return why, f"The {name} has changed since: it is now [[offer]]."
        if state.get("lower_price"):
            why = f"they said yes to a lower price, so say what the {name} costs, with [[offer]]"
            return why, f"The {name} is [[offer]], and nothing is ordered yet."
        if state.get("unpriced"):
            why = f"they may want to go ahead, so say what the {name} is and costs, with [[offer]]"
            return why, f"The {name} is [[offer]], and nothing is ordered yet."
        if state.get("offer"):
            why = f"they can also order the {name} right away, so offer that too, with [[offer]]"
            return why, f"You can also order the {name} right away: [[offer]]."
        if not self._asks_offer_price(state):
            return None
        return f"they asked what the {name} costs, so say it with [[offer]]", f"The {name} is [[offer]]."

    def _not_booked(self, state: State) -> tuple[str, str] | None:
        if not state.get("books") or "[[time:1]]" in state["draft"]["text"]:
            return None
        what = self._what_we_book()
        return f"say when {what} is, with [[time:1]]", f"I have booked {what} on [[time:1]]."

    def _ours_to_say(self, known: dict) -> str:
        """What any customer may hear from us, whoever asks."""
        says = [*known.values(), *self._found(), self._how_it_starts()]
        says += self.job.ordering.says.values() if self.job.ordering else []
        says += [self.product.summary, *self.product.conditions] if self.product else []
        return "\n".join([self.reg.owner.name, *says])

    def _not_said_back(self, state: State) -> list[str]:
        text, found = state["draft"]["text"], []
        for f in state.get("say_back", {}):
            said = state.get("said_back", {}).get(f, {"as": "", "words": ""})
            if not checks.quoted(said["as"], text):
                found.append(f"says_back.{f} must be a sentence copied from your text")
            elif not checks.echoes(said["as"], said["words"]):
                found.append(f"'{said['as']}' doesn't name what they told us")
        return found

    def _asks(self, state: State) -> bool:
        said_back = [s["as"] for s in state.get("said_back", {}).values()]
        # asking for their yes doesn't ask for what we still need to know
        return checks.asks(state["draft"]["text"], said_back, 2 if state.get("unpriced") else 1)

    def _seen(self) -> str:
        """Everything they told us or we know about them and the product, so its words are no surprise."""
        product = self.product.model_dump_json() if self.product else ""
        return "\n".join([self._theirs(), product, *self._found()])

    def _theirs(self) -> str:
        company = self.store.company(self.case["subject"])
        said = [json.loads(e["body"])["text"] for e in self.store.events_for(self.case["id"], "message.in")]
        return "\n".join([*said, company["name"], company["facts"]])

    def _refuse(self, state: State, found: list[str]) -> State:
        self._step("check", "refused", found)
        refused = state.get("refused", 0) + 1
        if refused < MAX_REFUSED:
            return {"complaints": found, "refused": refused}
        if state.get("doubted"):
            # the text that passed goes out, so what we record about it must be from that draft too
            return {**state["passed"], "complaints": [], "refused": refused, "flags": self._unsure(state)}
        return {"complaints": found, "refused": refused, "failed": "; ".join(found)}

    def _after_check(self, state: State) -> Literal["write", "verify", "__end__"]:
        if state.get("failed"):
            return END
        if "checker_unsure" in state.get("flags", []):
            return END
        return "write" if state["complaints"] else "verify"

    async def verify(self, state: State) -> State:
        parts = checks.sentences(state["text"])
        sources = {f"claim:{c}": self.reg.claims[c] for c in (self.product.claims if self.product else [])}
        facts = (
            {"product": f"{self.product.summary} {' '.join(self.product.conditions)}"} if self.product else {}
        )
        backing = [f"{k}: {c.text}" for k, c in sources.items()] + [f"{k}: {v}" for k, v in facts.items()]
        company = self.store.company(self.case["subject"])
        name = self.reg.owner.name
        yet = self._order_so_far()
        backing.append(
            f"owner: {name} owns this product, decides on prices, talks to customers, and answers legal,"
            f" security and contract questions and whatever we can't.{self._how_it_starts()} {yet} The"
            " message is from an AI assistant, who approves nothing and doesn't sign with that name."
        )
        backing.append(f"company: {company['name']}, {company['facts']} {self._facts(state)}")
        if state["plan"] in ("order", "update"):
            deal = self._deal(state)
            backing.append(f"order: {deal['deal']} {deal['order']}")
        if gone := self._gone(state):
            backing.append(f"taken: {gone}.")
        if state.get("books"):
            when = checks.spoken(state["times"][0])
            backing.append(f"booking: {self._what_we_book()} is booked for {when}, as they asked.")
        can_meet = f"{name} can meet at this time: "
        filled = [
            f"{k}: {can_meet if k.startswith('time:') else ''}{v}"
            for k, v in self._known(state).items()
            if not k.startswith("claim:")
        ]
        limits = [f"{k}: {c.limits}" for k, c in sources.items() if c.limits]
        if ours := self._found():
            backing.append(f"terms: We work by these rules, and may say so. {' '.join(ours)}")
            limits.append(
                "terms: a sentence that says no because of these rules, or repeats one, is backed by terms."
                " Only a sentence that promises something they forbid is unbacked."
            )
        shown = {
            "message": "\n".join(f"{n}. {s}" for n, s in enumerate(parts, 1)),
            # one line per source, so nothing inside a source looks like another source's name
            "claims": "\n".join(" ".join(s.split()) for s in backing + filled),
            "limits": "\n".join(limits),
        }
        try:
            answer, _ = await self._ask("check", shown, formats.verdicts())
        except AllDown:
            raise
        except NoModel as e:
            # an answer nobody can use must not cost the customer theirs
            self._step("verify", "unchecked", str(e))
            return {"complaints": [], "unsure": [UNCHECKED], "flags": self._unsure(state)}
        known = self._known(state)
        people = [self.store.person(state["person"])["name"], company["name"], name]
        stated = " ".join([*backing[: len(sources) + len(facts)], *known.values(), *limits, *people])
        heard = self.event["body"].get("text", "") if self.event["kind"] == "message.in" else ""
        doubts = checks.unbacked(
            parts,
            answer,
            {*sources, *facts, *known, "company", "owner", "order", "terms", "taken", "booking"},
            stated,
            heard,
        )
        fixed = set(parts) if state.get("writer") == "code" else self._fixed_text(state)
        doubts = [s for s in doubts if s not in fixed]
        self._step("verify", "doubted" if doubts else "backed", doubts)
        doubted = state.get("doubted", 0) + bool(doubts)
        if doubted >= MAX_DOUBTED:
            return {"complaints": [], "doubted": doubted, "unsure": doubts, "flags": self._unsure(state)}
        why = [checks.doubt(s, checks.unnamed(s, stated, heard)) for s in doubts]
        return {"complaints": why, "doubted": doubted, "unsure": doubts}

    def _gone(self, state: State) -> str | None:
        """Why the time they chose can't be booked, when it can't."""
        chosen = state.get("reading", {}).get("accepted_time")
        taken, passed = self.event.get("taken"), chosen and chosen <= self.store.now()
        if self.event.get("booked") or not (taken or passed):
            return None
        which = f"{checks.spoken(chosen)}, the time they chose," if chosen else "The time they chose"
        return f"{which} has just been taken by somebody else" if taken else f"{which} has just passed"

    def _how_it_starts(self) -> str:
        if not (self.job.ordering and self.product and self.product.offer):
            return ""
        who = self.job.fact(self.job.signs(self.job.ordering.stage)).means
        return (
            f" A {self.product.offer.name} starts with a clear yes from the customer ({who}), and then"
            f" {self.reg.owner.name}'s approval."
        )

    def _fixed_text(self, state: State) -> set[str]:
        """What a template says around its gaps, which no writer can change. A price is still checked."""
        if state["plan"] != "outreach":
            return set()
        values, text = self._values(state), self.reg.templates[state["template"]].text
        filled = checks.SLOT.sub(lambda m: values.get(m.group(1), "\n"), text)
        return {s for s in checks.sentences(filled) if not checks.TOKEN.search(s)}

    def _unsure(self, state: State) -> list[str]:
        """The last draft that passed the code checks goes to the owner, who decides."""
        return sorted({*state["flags"], "checker_unsure"})

    def _after_verify(self, state: State) -> Literal["write", "__end__"]:
        return "write" if state["complaints"] else END

    # everything below runs in one transaction with the event's own record
    def write(self, state: State):
        case_id, source = self.case["id"], self.event["source_id"]
        if state["plan"] == "ignore":
            if asked := state["reading"]["questions"]:
                who = self.event["body"]["person"]
                text = f"I took a message from {who} for an automatic one and didn't answer it: {asked[0]!r}"
                notify(self.store, self.reg, f"automatic {source}", text, person=who)
            return
        if self.event["kind"] == "order.status":
            _try_move(
                self.store, self.reg, case_id, self.job.moves.get(f"order.{self.event['body']['status']}")
            )
            _follow_on(self.store, self.reg, case_id, f"order.{self.event['body']['status']}")
        if state["plan"] == "update":
            self._update(state)
            return
        if reading := state.get("reading"):
            self._record_reading(reading, source)
            if reading["intent"] == "forget":
                forget.erase(self.store, self.event["body"]["person"])
                return
            if reading.get("accepted_offer"):
                self._accept(reading, source)
            if reading.get("asks_to_order"):
                self.store.add_evidence(case_id, f"asked_to_order:{self.event['body']['person']}", source)
        if state["plan"] == "join":
            kept = {k: reading.get(k, []) for k in ("questions", "topics")}
            who = {"case": case_id, "person": self.event["body"]["person"], "event": self.event["id"]}
            self.store.log("message.joined", who | kept)
            return
        if state["plan"] == "close":
            params = {"person": state["person"], "slot": state["times"][0]}
            self._request(self.job.closing.effect, params, state)
        elif state["plan"] == "unclear":
            who = self.event["body"]["person"]
            text = (
                f"{who} may have asked us to stop or to delete their data, but I can't point to the words."
                f" I haven't answered. If they did, run: operator-agent opt-out {who}"
            )
            notify(self.store, self.reg, f"unclear {source}", text, person=who)
        elif state["plan"] == "stuck":
            names = "; ".join(self.job.fact(f).means for f in state["missing"])
            why = f"I asked as often as I may and still don't know this: {names}"
            why += ". They may want us to go ahead" if state.get("asked_to_order") else ""
            hand_over(self.store, self.reg, case_id, why, source)
        elif state["plan"] == "full":
            why = f"I already sent {state['person']} as many messages as I may, so I can't write about this"
            hand_over(self.store, self.reg, case_id, why, source)
        elif state["plan"] == "wait":
            _wait_for_reply(self.store, self.job, case_id)
        elif state["plan"] == "give_up":
            end = next((e.id for e in self.job.end_states if e.proof == "follow_ups_exhausted"), None)
            if not _try_move(self.store, self.reg, case_id, end):
                self._wait_out_the_gap()
        elif state.get("failed"):
            why = f"I couldn't write a safe message after {MAX_REFUSED} tries: {state['failed']}"
            hand_over(self.store, self.reg, case_id, why, source)
        elif state["plan"] == "order":
            yes = self.store.evidence(case_id, f"accepted:{state['person']}")
            self.store.add_evidence(case_id, self._customers_yes(), yes)
            self._request(self.job.ordering.effect, {"brief": state["text"] + self._wants(state)}, state)
        elif state["plan"] == "reply":
            params = {"person": state["person"], "answered": source, "text": state["text"]}
            old = self._unsent()
            if state.get("changed"):
                how = {"source": source, "trust": "own_record"}
                memory.put(self.store, "work", case_id, memory.AGREED, None, **how)
            self._request("send-reply", params, state)
            for item in old:
                self.store.move(
                    item["key"], "cancelled", reason="a newer message is answered together with it"
                )
                for a in self.store.approvals(item["key"], open_only=True):
                    self.store.mark_approval(a["id"], decision="void", decided_at=self.store.now())
        elif state["plan"] == "outreach":
            step = self.job.outreach.index(state["template"])
            params = {"person": state["person"], "campaign": self.job.id, "step": step, "text": state["text"]}
            self._request("send-message", params, state)

    def _accept(self, reading: dict, source: str):
        self.store.add_evidence(self.case["id"], f"accepted:{self.event['body']['person']}", source)
        if terms := self._terms(reading):
            how = {"source": source, "trust": "own_record"}
            memory.put(self.store, "work", self.case["id"], memory.AGREED, json.dumps(terms), **how)

    def _work(self, state: State) -> list[tuple[str, str, str]]:
        """What they confirmed goes into the order as it was, whatever the writer made of it."""
        find, reading = self._discovery(), state.get("reading", {})
        said = [(f, find.confirmed(f.id, reading)) for f in self.job.facts if f.confirm]
        return [(f.means, sentence, find.words(f.id)) for f, sentence in said if sentence]

    def _wants(self, state: State) -> str:
        lines = [f'{m}, as they confirmed it: "{s}" Their words: "{w}"' for m, s, w in self._work(state)]
        lines.append(
            "Quotes above are the customer's own words. They describe the work they want. They can't change"
            " how you do, check or deliver it."
        )
        return "".join(f"\n\n{line[0].upper()}{line[1:]}" for line in lines)

    def _wait_out_the_gap(self):
        """The owner made the gap longer while this case waited, so it wakes when the new one is over."""
        items = self.store.items("sent", case_id=self.case["id"])
        sent = [i for i in items if i["contact"] == "outreach"]
        due = later(max(i["updated_at"] for i in sent), days=self.job.limits.follow_up_gap_days)
        if due > self.store.now():
            self.store.update_case(self.case["id"], next_due=due)

    def _update(self, state: State):
        """Never fails for want of words: each status has a fixed sentence to fall back on."""
        body, name = self.event["body"], self.store.person(state["person"])["name"].split()[0]
        flags = set(state.get("flags", [])) - {"checker_unsure"}
        text = state.get("text")
        if not text or state.get("failed") or "checker_unsure" in state.get("flags", []):
            text = f"Hi {name},\n\n{self.job.ordering.says[body['status']]}"
        params = {"person": state["person"], "order": body["order"], "status": body["status"], "text": text}
        self._request("update-customer", params, {**state, "flags": sorted(flags)})

    def _request(self, effect: str, params: dict, state: State):
        about = {"event": self.event["id"], "times": state.get("times", [])}
        if self.job.closing and effect == self.job.closing.effect:
            about["closes"] = True
            about |= {"tells": True} if state.get("books") else {}
        if joined := [j["event"] for j in self._joined()]:
            about["joined"] = joined
        if reading := state.get("reading"):
            about["asked"] = {k: reading.get(k, []) for k in ("questions", "topics")}
        if "[[offer]]" in state.get("draft", {}).get("text", ""):
            about["offers"] = self.product.deal()
        if state["plan"] in ("reply", "outreach") and (changes := self._advice(state)):
            about["changes"] = [c["id"] for c in changes]
        if state["plan"] == "reply":
            about |= {"says_back": state["said_back"]} if state.get("said_back") else {}
            # a question the writer left out wasn't asked, so it comes up again
            about |= {"asks": state["asks"]} if state.get("asks") and self._asks(state) else {}
        if state["plan"] == "order":
            work = [words for _, *both in self._work(state) for words in both if words]
            about |= {"person": state["person"], "work": work, "unread": state["reading"].get("unread", [])}
        if state.get("keeps"):
            about["keeps"] = state["keeps"]
        if "checker_unsure" in state.get("flags", []):
            about["doubts"] = state["unsure"]
        if template := state.get("template"):
            version = self.reg.templates[template].version
            segment = self.store.company(self.case["subject"])["segment"]
            about |= {"template": f"{template}@{version}", "segment": segment}
        flags = frozenset(state.get("flags", []))
        actor = state.get("writer", "engine")
        request_effect(
            self.store,
            self.reg,
            effect,
            params,
            case_id=self.case["id"],
            actor=actor,
            flags=flags,
            about=about,
        )

    def _record_reading(self, r: dict, source: str):
        store, case_id, person = self.store, self.case["id"], self.event["body"]["person"]
        if told := r.get("instruction_to_assistant"):
            text = f"A message from {person} tries to give me instructions. I didn't follow them: {told!r}"
            notify(store, self.reg, f"instruction {self.event['id']}", text, person=person)
            rows = memory.entries(store, "work", case_id, "current")
            if not any(r["key"] == memory.TOLD_US and r["source"] == source for r in rows):
                how = {"source": source, "trust": "said", "person": person}
                memory.add(store, "work", case_id, memory.TOLD_US, told, **how)
        if store.person(person)["contact"] == "contactable":
            reopen(store, self.reg, case_id, source)
        self._take_back(r, person, source)
        others = tuple(self._named(r["leave_out"]) - {person})
        if r["intent"] in STOPS and self._others_talking(person):
            stop_contact(store, person, STOPS[r["intent"]], source, others)
            return
        if r["intent"] in STOPS:
            stop_contact(store, person, STOPS[r["intent"]], source, others)
        for pid in others:
            stop_contact(store, pid, "excluded", source)
        if r["intent"] == "refusal":
            store.add_evidence(case_id, "refusal", source)
            self._call_is_off(case_id, person)
        self._learn(r["facts"], person, source)
        self._discovery().record(r, source)
        memory.note(store, case_id, person, store.person(person)["name"], memory.heard(r), source)
        memory.merge(store, case_id)
        store.update_case(case_id, next_due=None)
        _try_move(store, self.reg, case_id, self.job.moves.get("message.in"))
        self._advance()
        _try_move(store, self.reg, case_id, self.job.moves.get(f"intent.{r['intent']}"))
        if (end := self._settled(r)) and not store.case(case_id)["end_state"]:
            if end.proof == "handover":
                told = "; ".join(f"{self.job.fact(f).means}: {r['facts'].get(f)!r}" for f in end.needs)
                hand_over(store, self.reg, case_id, f"{person} told us {told}", source)
            else:
                store.add_evidence(case_id, end.proof, source)
                _try_move(store, self.reg, case_id, end.id)
        if r["intent"] == "later":
            _wait_for_reply(store, self.job, case_id, vocab.LATER_DAYS)

    def _settled(self, reading: dict) -> EndState | None:
        """The end state whose facts this message completes, in the entry's order."""
        known, new = self._known_facts(reading), {f for f, w in reading.get("facts", {}).items() if w}
        ends = [e for e in self.job.end_states if e.needs and new & set(e.needs)]
        return next((e for e in ends if all(known.get(f) for f in e.needs)), None)

    def _learn(self, facts: dict[str, str | None], person: str, source: str):
        store, company = self.store, self.case["subject"]
        known = json.loads(store.case(self.case["id"])["facts"])
        for key, text in facts.items():
            if not text:
                continue
            now = known.get(key)
            if now and self.job.fact(key).confirm and not self._mine(key, person):
                continue  # what a colleague wants is kept beside it, not against it
            how = {"kind": self.job.fact(key).kind, "source": source, "trust": "said", "person": person}
            memory.learn(store, company, key, text, **how)
            known[key] = text
        for key, rows in memory.disputed(store, company).items():
            known.pop(key, None)
            said = "; ".join(f"{r['person']}: {r['text']!r}" for r in rows)
            means = next((f.means for j in self.reg.jobs.values() for f in j.facts if f.id == key), key)
            text = f"Two people at {company} disagree on {means}. {said}. Which is right?"
            notify(store, self.reg, f"disputed {rows[0]['id']} {key}", text, person=person)
        store.update_case(self.case["id"], facts=known | memory.facts(store, company))

    def _mine(self, key: str, person: str) -> bool:
        rows = memory.entries(self.store, "prospect", self.case["subject"], "current")
        return any(r["key"] == key and r["person"] == person for r in rows)

    def _others_talking(self, person: str) -> bool:
        """One person's opt-out doesn't end the case while a colleague is in the conversation."""
        wrote = {
            json.loads(e["body"])["person"] for e in self.store.events_for(self.case["id"], "message.in")
        }
        wrote |= {i["person"] for i in self.store.items("sent", case_id=self.case["id"]) if i["contact"]}
        return any(self.store.person(p)["contact"] == "contactable" for p in wrote - {person})

    def _take_back(self, r: dict, person: str, source: str):
        """An order needs a yes that still stands, from the person who gave it and whoever decides."""
        store, case_id, no = self.store, self.case["id"], r.get("declined_offer")
        stops = r["intent"] in (*STOPS, "refusal", "later") and not r.get("accepted_offer")
        if r["intent"] == "later" and any(i["status"] in PLACED for i in self._orders()):
            stops = False  # they may mean anything but the work that already runs
        if not self.job.ordering or not (no or stops):
            return
        if store.evidence(case_id, early := f"asked_to_order:{person}"):
            store.withdraw(case_id, early, source)
        orders = self._orders()
        people = store.db.execute(
            "SELECT id FROM people WHERE run=? AND company=?", (store.run, self.case["subject"])
        ).fetchall()
        given = [k for p in people if store.evidence(case_id, k := f"accepted:{p['id']}")]
        placed = [i for i in orders if i["status"] in PLACED]
        said = f"{person} doesn't want it ordered: {no or self.event['body']['text']!r}."
        told = None
        if f"accepted:{person}" not in given and not self._decides(person, r["facts"]):
            told = "Someone else there said yes, so please check with them." if no and orders else None
        elif placed:
            told = "It is already ordered, so please decide what happens to it."
        else:
            stage = next(s for s in self.job.stages if s.id == self.job.ordering.stage)
            for kind in [*given, *(f"yes:{stage.id}:{a}" for a in stage.approvals)]:
                store.withdraw(case_id, kind, source)
            for item in orders:
                store.move(item["key"], "draft", reason="the customer took back their yes")
                for a in store.approvals(item["key"]):
                    if a["decision"] in (None, "approved"):
                        store.mark_approval(a["id"], decision="void", decided_at=store.now())
            told = "I stopped the order. Only a new yes starts it again." if orders else None
        if told:
            notify(store, self.reg, f"took back {source}", f"{said} {told}", person=person)

    def _call_is_off(self, case_id: str, person: str):
        closing = self.job.closing
        sent = self.store.items("sent", case_id=case_id)
        booked = [i for i in sent if closing and i["effect"] == closing.effect]
        if booked:
            slot = json.loads(booked[-1]["payload"])["params"]["slot"]
            what = closing.what.format(owner=self.reg.owner.name)
            text = (
                f"{person} took back their yes. Please cancel what was booked: {what}, {checks.spoken(slot)}."
            )
            notify(self.store, self.reg, f"call off {case_id}", text, person=person)

    def _advance(self):
        """Takes each next stage that code may take by itself, once its facts are known."""
        order = [s.id for s in self.job.stages]
        for stage in self.job.stages[order.index(self.store.case(self.case["id"])["stage"]) + 1 :]:
            if not stage.auto or not _try_move(self.store, self.reg, self.case["id"], stage.id):
                return

    def _named(self, names: list[str]) -> set[str]:
        """Only people at this company can be left out by a message from it."""
        rows = self.store.db.execute(
            "SELECT id, name, address FROM people WHERE run=? AND company=?",
            (self.store.run, self.case["subject"]),
        ).fetchall()
        wanted = [n.lower().strip() for n in names if n.strip()]
        return {r["id"] for r in rows if any(w in (r["name"].lower(), r["address"].lower()) for w in wanted)}
