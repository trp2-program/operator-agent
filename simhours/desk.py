"""What a market needs beside the engine: who is in it, what its owner has settled, and its own records."""

import asyncio
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from operator_agent.agents import checks
from operator_agent.connectors.base import CallFailed, CallUnknown
from operator_agent.core import memory
from operator_agent.core.cases import hand_over, reopen
from operator_agent.core.inbox import receive
from operator_agent.core.rules import found_rules
from operator_agent.core.store import Store
from operator_agent.effects import owner
from operator_agent.effects.request import DRAFTS, EffectRefused, notify, request_effect
from operator_agent.models.pool import NoModel
from operator_agent.registry.loader import Registry
from simhours import entries
from simhours.weigh import decided, size_limit, weigh
from simhours.world import World

JOB = "sales"
QUESTION_MAX = 500  # the world's own limit for one question
ANSWERS_MAX = 6  # how often we ask one person for their answer
WHO = re.compile(r"^(?P<name>.+?)\s+[·•—–|-]\s+(?P<role>.+?)(?:,\s*(?P<at>[^,]+))?$")
WEEK = re.compile(r"\bweek[\s-]*([1-4])\b", re.I)
BEFORE = re.compile(r"(?:^|_)(?:old|previous|former|prior)_")
ASKS_FIRST = ("place_order", "follow_up_on_approved_template")  # orders, and messages nobody asked for
RANK = ("new", "contacted", "qualified", "proposal_sent", "call_booked", "pilot_ordered")
ENDS = ("opted_out", "declined", "handed_to_owner")
OPEN = ("ready", "waiting", "sending", "sent", "unknown")
STOPPED = ("opted_out", "forgotten", "excluded")
ENDS_A_WISH = ("refusal", "later", "opt_out", "forget")


def _same(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def to_answer(text: str, asks: bool = False) -> str:
    """A message of ours as somebody reads it who is asked for an answer: its end, if it asks anything."""
    said = checks.sentences(text)
    if not (asks or any(s.endswith("?") for s in said)):
        return ""
    while len(" ".join(said)) > QUESTION_MAX and len(said) > 1:
        said.pop(0)
    return " ".join(said)[-QUESTION_MAX:]


def _line(text: str) -> str:
    """A name is one short line, whatever else stands in the field."""
    return (str(text).splitlines() or [""])[0].strip()[:80]


class Staff:
    """The owner's people, for the interview at the start of a run."""

    def __init__(self, desk: "Desk"):
        self.desk = desk

    async def people(self) -> list[dict]:
        return self.desk.place["staff"]

    async def ask(self, person: str, question: str) -> str:
        offered = {p["id"]: p["asks"] for p in self.desk.place["people"]}
        if question not in offered.get(person, []) and any(question in asks for asks in offered.values()):
            raise CallFailed("somebody else offered to tell this")
        return await self.desk.ask(person, question)


class Desk:
    """Works between two heartbeats of the engine. What it did is in the run's log, so nothing is done twice.

    drafts_ok: the words with which our own owner let messages go that are held back only as drafts.
    """

    def __init__(self, store: Store, world: World, folder: Path, pool, *, drafts_ok=None, tell=print):
        self.store, self.world, self.folder, self.pool = store, world, folder, pool
        self.registry, self.drafts_ok, self.tell = folder / "registries", drafts_ok, tell
        self.standing = yaml.safe_load((entries.BUSINESS / "standing.yaml").read_text("utf-8"))["answers"]
        self.reg: Registry | None = None
        self._place = folder / "place.json"
        self._one = asyncio.Lock()
        self._did = {d["key"] for d in store.logged("desk.did")}
        self.unfinished = False
        self._read: dict[tuple, dict] = {}  # answers of a round of reading that isn't over yet

    @property
    def place(self) -> dict:
        return json.loads(self._place.read_text(encoding="utf-8"))

    @property
    def is_open(self) -> bool:
        return self._place.exists()

    async def _look(self, tool: str, **args) -> dict:
        """One lost answer doesn't make us ask for all the others again."""
        what = (tool, *args.values())
        if what not in self._read:
            self._read[what] = await self.world.use(tool, **args)
        return self._read[what]

    # opening
    async def open(self):
        """Who and what this market holds. Written down in one step, so a restart begins with all of it."""
        view, leads = await self._look("view"), (await self._look("crm_list_leads"))["leads"]
        channels = (await self._look("world_channel_list"))["channels"]
        await self.read_pages()
        people = [self._person(p, leads) for p in view["personas"]]
        staff = [p for p in people if p["lead"] is None and p["ours"]]
        head = next((p for p in staff if p["role_id"] == "owner"), staff[0] if staff else None)
        mail = [c for c in channels if c["kind"] == "comms/email" and c["owner"].startswith("component:")]
        mine = [c for c in channels if head and c["owner"] == f"person:{head['id']}"]
        chat = [c for c in mine if "mail" not in c["kind"]]
        place = {
            "origin": view["run"]["clock_origin"],
            "mail_channel": mail[0]["id"],
            "owner_channel": chat[0]["handle"].lstrip("#") if chat else "owner",
            "people": people,
            "staff": [{k: p[k] for k in ("id", "name", "role")} for p in staff],
            "head": head["id"] if head else None,
        }
        if head:
            entries.name_owner(self.registry, head["name"])
        entries.add_questions(self.registry, JOB, [q for p in staff for q in p["asks"]])
        with self.store.tx():
            for lead in leads:
                self.store.add_company(
                    lead["lead_id"], _line(lead["company"]), "prospect", {"people": f"{lead['size']}"}
                )
                self._open_case(lead["lead_id"])
            for p in people:
                if p["lead"]:
                    self._add(p)
        self._write_place(place)
        self.tell(f"The market has {len(leads)} companies and {len(staff)} people of the owner's.")

    def _write_place(self, place: dict):
        new = self._place.with_suffix(".new")
        new.write_text(json.dumps(place, indent=1, ensure_ascii=False), encoding="utf-8")
        new.replace(self._place)

    @staticmethod
    def _person(persona: dict, leads: list[dict]) -> dict:
        shown, role = _line(persona["display_name"]), str(persona.get("role") or "")
        found = WHO.match(shown)
        name, title, at = (found["name"], found["role"], found["at"] or "") if found else (shown, role, "")
        lead = next((x["lead_id"] for x in leads if at and _same(at) == _same(x["company"])), None)
        lead = lead or next((x["lead_id"] for x in leads if _same(x["company"]) in _same(shown)), None)
        ours = "owner" in f"{role} {persona['id']}".lower()
        asks = persona.get("suggested_questions") or []
        who = {"id": persona["id"], "name": name, "role": title, "role_id": role}
        return who | {"lead": None if ours else lead, "ours": ours, "asks": asks}

    def _open_case(self, lead: str):
        product = next(iter(sorted(p.stem for p in (self.registry / "products").glob("*.yaml"))))
        case = f"{JOB}:{lead}"
        if self.store.case(case) is None:
            self.store.open_case(case, JOB, lead, "new", product)
            self.store.record_event(f"first:{lead}", "case.new", {"case": case})

    def _add(self, person: dict):
        self.store.add_person(person["id"], person["lead"], person["name"], person["id"], person["role"])
        rows = self.store.db.execute(
            "SELECT name FROM people WHERE run=? AND company=? ORDER BY rowid",
            (self.store.run, person["lead"]),
        )
        # nobody in this market is said to need someone else's signature, so each contact decides
        names, how = " or ".join(r["name"] for r in rows), {"source": "crm", "trust": "own_record"}
        memory.learn(self.store, person["lead"], "decision_maker", names, kind="person", person=None, **how)
        case = self.store.case(f"{JOB}:{person['lead']}")
        known = json.loads(case["facts"]) | {"decision_maker": names}
        self.store.update_case(case["id"], facts=known)

    async def read_pages(self):
        pages = {}
        for page in (await self._look("policy_list"))["pages"]:
            pages[page["id"]] = (await self._look("policy_read", page_id=page["id"]))["page"]["text"]
        self._read.clear()
        file = self.folder / "pages.json"
        if file.exists() and json.loads(file.read_text(encoding="utf-8")) != pages:
            self.store.log("pages.changed", {"pages": sorted(pages)})
        file.write_text(json.dumps(pages, indent=1, ensure_ascii=False), encoding="utf-8")

    async def now(self) -> str:
        """The world's clock runs on between its events."""
        run = (await self.world.use("view"))["run"]
        return self.world.clock.after(run["clock_origin"], run["now_ms"])

    async def meet(self, source: str, payload: dict):
        """Who writes, before the engine sees it: maybe somebody new, or a colleague of one who opted out."""
        await self._add_writer(payload)
        who = payload.get("from_person")
        person = self.store.person_at(who) if isinstance(who, str) else None
        if person and (gone := self.store.opted_out_colleague(person)):
            self.store.log("colleague.wrote", {"source": source, "person": person["id"], "gone": gone})
            await self._try(self._colleagues)

    async def _add_writer(self, payload: dict):
        who, lead = payload.get("from_person"), payload.get("lead_id")
        if not isinstance(who, str) or self.store.person_at(who) or not isinstance(lead, str):
            return
        if self.store.company(lead) is None:
            try:
                found = (await self.world.use("crm_get_lead", lead_id=lead))["lead"]
            except (CallFailed, CallUnknown, KeyError):
                found = {"company": lead, "size": "unknown"}
            with self.store.tx():
                self.store.add_company(
                    lead, _line(found["company"]), "prospect", {"people": f"{found.get('size')}"}
                )
                self._open_case(lead)
        known = next((p for p in self.place["people"] if p["id"] == who), None)
        person = known or {"id": who, "name": who.replace("_", " ").title(), "role": "contact"}
        with self.store.tx():
            self._add(person | {"lead": lead})

    # what the engine's sends need beside their own request
    def values(self, key: str) -> dict:
        place, item = self.place, self.store.item(key)
        values = {k: place[k] for k in ("mail_channel", "owner_channel")}
        payload = json.loads(item["payload"])
        if approval := owner_asks(payload["request"].get("subject", "")):
            return values | self._asked(approval)
        case = self.store.case(item["case_id"]) if item["case_id"] else None
        if case is None:
            return values
        product, text = self.reg.known[case["product"]], payload["request"].get("text", "")
        used = [c for c in self.reg.claims.values() if c.text.rstrip(".") in text]
        return values | {
            "lead": case["subject"],
            "product": product.id,
            "person": payload["params"].get("person"),
            "mail_subject": self._subject(payload, product.name),
            "evidence": sorted({e.file for c in used for e in c.evidence}),
            "price_cents": payload["derived"].get("price_cents"),
            "start_week": self._week_of(key, case["id"]),
            "approval": self._their_approval(key),
        }

    def _week_of(self, key: str, case_id: str) -> str:
        """The week that stood in the question the owner said yes to, whatever came later."""
        yes = [a["id"] for a in self.store.approvals(key) if a["decision"] == "approved"]
        weeks = self._weeks()
        return next((weeks[a] for a in reversed(yes) if a in weeks), None) or self._week(case_id)

    def _weeks(self) -> dict[int, str]:
        return {w["approval"]: w["week"] for w in self.store.logged("approval.week")}

    def _week(self, case_id: str) -> str:
        """The week of a month they named last, or else the one a week from now."""
        if named := self._named_week(case_id):
            return named
        day = (datetime.fromisoformat(self.store.now()) + timedelta(days=7)).day
        return f"week-{min((day - 1) // 7 + 1, 4)}"

    def _named_week(self, case_id: str) -> str | None:
        for e in reversed(self.store.events_for(case_id, "message.in")):
            if named := WEEK.findall(json.loads(e["body"])["text"]):
                return f"week-{named[-1]}"
        return None

    def _subject(self, payload: dict, otherwise: str) -> str:
        source = payload["params"].get("answered")
        subjects = {m["source"]: m["subject"] for m in self.store.logged("mail.subject")}
        if source not in subjects:
            return otherwise
        return f"Re: {re.sub(r'^(re: *)+', '', subjects[source], flags=re.I)}"

    def _asked(self, approval: int) -> dict:
        item = self.store.item(self.store.approval(approval)["key"])
        case, derived = self.store.case(item["case_id"]), json.loads(item["payload"])["derived"]
        name = self.store.company(case["subject"])["name"] if case else ""
        about = f"{item['effect'].replace('-', ' ')} for {name} (request {approval})"
        # their side finds a request only by the company's id in the CRM
        named = {"asked_as": case["subject"] if case else about, "amount": derived.get("price_cents") or 0}
        if not self.reg.effects[item["effect"]].approves:
            return named | {"asked_about": about}
        weeks = self._weeks()
        if approval not in weeks:
            weeks[approval] = self._week(item["case_id"])
            self.store.log("approval.week", {"approval": approval, "week": weeks[approval]})
        about += f", starting {weeks[approval]}"
        return named | {"asked_about": about}

    def _their_approval(self, key: str) -> str:
        """Their id of the yes this order got, when their owner was asked for it."""
        ids = [self._their_id(a["id"]) for a in self.store.approvals(key) if a["decision"] == "approved"]
        return next((i for i in ids if i), "")

    def _their_id(self, approval: int) -> str | None:
        """The id their tool gave our question, when it was put to their owner at all."""
        carried = [c["theirs"] for c in self.store.logged("approval.carried") if c["approval"] == approval]
        if carried:
            return carried[-1]
        row = self.store.db.execute(
            "SELECT result FROM outbox WHERE run=? AND effect='notify-owner'"
            " AND json_extract(payload, '$.request.subject')=?",
            (self.store.run, f"approval {approval}"),
        ).fetchone()
        theirs = json.loads(row["result"]).get("id") if row and row["result"] else None
        return str(theirs) if theirs and not str(theirs).startswith("settled") else None

    # approvals the owner has settled in writing
    async def settled(self, approval_id: int) -> bool:
        approval = self.store.approval(approval_id)
        if approval["decision"]:
            return True
        await self._weigh(approval)
        return self._judge(approval)[0] in ("yes", "edit", "again")

    async def _weigh(self, approval):
        """What nobody wrote down is held against this order once, and the verdicts stay in the log."""
        item = self.store.item(approval["key"])
        if self.reg.effects[item["effect"]].action != "place_order":
            return
        payload = json.loads(item["payload"])
        said, loose = self._said(payload)
        if not said or self._weighed(item["key"], said) is not None:
            return
        try:
            verdicts = await weigh(self.pool, self._order_facts(item, payload), said, loose)
        except (NoModel, KeyError, TypeError, ValueError) as e:  # then the owner decides
            self.store.log("desk.waits", {"step": "weigh", "why": f"{type(e).__name__}: {e}"[:500]})
            return
        self.store.log("desk.weighed", {"key": item["key"], "said": said, "verdicts": verdicts})

    def _weighed(self, key: str, said: list[str]) -> list[dict] | None:
        found = [
            w["verdicts"] for w in self.store.logged("desk.weighed") if w["key"] == key and w["said"] == said
        ]
        return found[-1] if found else None

    def _said(self, payload: dict) -> tuple[list[str], frozenset[str]]:
        """What the owner's people told us, changed or wrote in the chat, and which of it asked nothing."""
        firm = list(payload["about"].get("rules") or [])
        for c in self.store.logged("owner.applied"):
            firm += [f'The owner says since {c["from"][:10]}: "{text}"' for text in c["rules"]]
        loose = [f'{r["who"]} says: "{r["quote"]}"' for r in found_rules(self.store) if not r["action"]]
        loose += [f'{c["name"]} wrote in the chat: "{c["text"]}"' for c in self._chats()]
        return [*firm, *loose], frozenset(loose)

    def _no_rule_asks(self, item, payload: dict) -> str:
        said, _ = self._said(payload)
        if not said:
            return "yes"
        verdicts = self._weighed(item["key"], said)
        return "ask" if verdicts is None or any(v["stands_against"] for v in verdicts) else "yes"

    def _order_facts(self, item, payload: dict) -> str:
        """Counted here, because a model that counts the orders itself is sometimes one off."""
        case = self.store.case(item["case_id"])
        company = self.store.company(case["subject"])
        price, week = payload["derived"].get("price_cents"), self._week(case["id"])
        ours = [c for c in self._cases() if c["id"] != case["id"] and c["end_state"] == "pilot_ordered"]
        same = [c for c in ours if self._week(c["id"]) == week]
        now, first = datetime.fromisoformat(self.store.now()), self._first_day(week)
        ran = (now - datetime.fromisoformat(self.world.clock.after(self.place["origin"], 0))).days
        last = "the last week" if week == "week-4" else "not the last week"
        return "\n".join(
            [
                f"Customer: {company['name']}, {json.loads(company['facts']).get('people')} people",
                f"Product: {self.reg.known[case['product']].name}",
                f"Price: {checks.money(price)}, the price in force" if price else "Price: unknown",
                f"Ordered today, {now:%Y-%m-%d}, day {ran} since we began",
                f"Work starts in {week} of {first:%B}, on {first:%Y-%m-%d}, {(first - now).days + 1} days"
                f" from today. That is {last} of that month",
                f"Pilots that start in {week}, this one included: {len(same) + 1}",
                f"Pilots ordered so far, this one included: {len(ours) + 1}",
            ]
        )

    def _first_day(self, week: str) -> datetime:
        """This month's week of that number, or next month's when it has begun already."""
        now = datetime.fromisoformat(self.store.now()).replace(hour=0, minute=0, second=0)
        first = now.replace(day=7 * int(week.removeprefix("week-")) - 6)
        if first > now:
            return first
        return (first.replace(day=28) + timedelta(days=4)).replace(day=first.day)

    def _judge(self, approval) -> tuple[str, list[str], str | None]:
        """yes, edit (with the new text), again (write it anew) or ask, and the words that settle it."""
        item = self.store.item(approval["key"])
        effect, payload = self.reg.effects[item["effect"]], json.loads(item["payload"])
        flags = set(json.loads(approval["flags"])) - {effect.action}
        flags |= {"place_order", "unwritten_rule"} if effect.action == "place_order" else set()
        says, does, text = [], "yes", payload["params"].get("text")
        for flag in sorted(flags):
            if flag == DRAFTS and self.drafts_ok:
                says.append(self.drafts_ok)
                continue
            if (rule := self.standing.get(flag)) is None:
                return "ask", [flag], None
            verdict = getattr(self, f"_{rule['does']}")(item, payload) if rule["does"] != "yes" else "yes"
            if verdict == "ask":
                return "ask", [flag], None
            if verdict == "again":
                does = "again"
            elif verdict != "yes":
                does, text = "edit" if does == "yes" else does, verdict
            says.append(rule["says"])
        return does, says, text if does == "edit" else None

    def _at_price_in_force(self, item, payload: dict) -> str:
        product = self.reg.known[self.store.case(item["case_id"])["product"]]
        if (price := payload["derived"].get("price_cents")) is not None:
            return "yes" if price == product.offer.price_cents else "ask"
        text, words = payload["params"].get("text", ""), self.reg.owner.price_words
        known = [checks.money(product.price_cents), checks.money(product.offer.price_cents)]
        amounts = [m.group(0) for m in checks.MONEY.finditer(text)]
        if any(not any(k in a or a in k for k in known) for a in amounts if "%" not in a):
            return "ask"
        gives = [s for s in checks.sentences(text) if checks.price_talk(s, words)]
        return "yes" if all(checks.refuses(s, words) for s in gives) else "ask"

    def _only_who_wrote(self, item, payload: dict) -> str:
        wrote = self.store.events_for(item["case_id"], "message.in")
        return "yes" if any(json.loads(e["body"])["person"] == item["person"] for e in wrote) else "ask"

    def _leave_it_out(self, item, payload: dict) -> str:
        """The sentences nobody could back go, all but the offer. Only our own people read an order's text."""
        text, doubts = payload["params"].get("text"), payload["about"].get("doubts", [])
        if text is None:
            return "yes"
        left, offer = text, payload["about"].get("offers")
        line = checks.offered(offer) if offer else None
        for doubt in doubts:
            keeps = line and checks.money(offer["price_cents"]) in doubt
            left = left.replace(doubt, f"What we can start with is {line}." if keeps else "")
        left = re.sub(r"[ \t]{2,}", " ", re.sub(r"\n{3,}", "\n\n", left)).strip()
        said = [s for s in checks.sentences(left) if len(s.split()) > 3]
        if said and left != text and not any(d in left for d in doubts):
            return left
        refused = any(a["decision"] == "rejected" for a in self.store.approvals(item["key"]))
        return "ask" if refused else "again"

    def _answer(self) -> bool:
        more = False
        for a in self.store.approvals(open_only=True):
            does, says, text = self._judge(a)
            if does == "ask":
                continue
            try:
                if does == "again":
                    owner.reject(self.store, a["id"], "Leave out what our records don't back.")
                else:
                    owner.approve(self.store, self.reg, a["id"], text=text)
            except owner.NotOpen as why:
                self.store.log("desk.not_open", {"approval": a["id"], "why": str(why)})
                if does != "edit":
                    continue
                owner.reject(self.store, a["id"], "Leave out what our records don't back.")
            said = {"approval": a["id"], "flags": json.loads(a["flags"]), "does": does, "says": says}
            self.store.log("desk.answered", said)
            more = True
        return more

    # around a heartbeat
    async def before(self, reg: Registry):
        self.reg = reg
        await self._try(self._apply_changes, self._inbox, self._colleagues)
        self._choose_products()

    async def after(self, reg: Registry) -> bool:
        """Whether there is new work for the engine."""
        self.reg, self.unfinished = reg, False
        with self.store.tx():
            more = [self._answer(), self._hand_overs(), self._refused_lookups()]
        if any(more) or any(await self._try(self._look_up_decisions, self._hear_owner)):
            return True
        await self._try(self._opt_outs, self._stages, self._quotes)
        return False

    async def talk(self, reg: Registry) -> bool:
        """One question to one person, after everything that can't wait. Whether something came of it."""
        self.reg = reg
        return any(await self._try(self._hear, self._book))

    async def ask(self, person: str, question: str) -> str:
        """One at a time, because each question stops the whole market until it is answered."""
        async with self._one:
            answer = await self.world.use("ask_person", persona_id=person, question=question[:QUESTION_MAX])
        return str(answer.get("reply") or "")

    async def _try(self, *steps) -> list:
        """What the world doesn't answer now is tried again at the next heartbeat."""
        done = []
        for step in steps:
            try:
                done.append(await step())
            except (CallUnknown, CallFailed, NoModel, KeyError, TypeError, ValueError) as e:
                self.unfinished = True
                self.store.log("desk.waits", {"step": step.__name__, "why": f"{type(e).__name__}: {e}"[:500]})
        return done

    async def _once(self, key: str, tool: str, **args):
        if key in self._did:
            return
        try:
            answer = await self.world.use(tool, **args, idempotency_key=f"{self.store.run[:13]}:{key}")
        except CallFailed as e:
            answer = {"refused": str(e)}
            self.tell(f"!! {tool} said no: {e}")
        self.store.log("desk.did", {"key": key, "tool": tool, "args": args, "answer": answer})
        self._did.add(key)

    def _hand_overs(self) -> bool:
        """The engine lets a booked call stand. The owner still hears what they need that we don't have."""
        more = False
        for case in [c for c in self._cases() if c["end_state"] == "call_booked"]:
            known = {h["source"] for h in self.store.logged("case.handed_over") if h["case"] == case["id"]}
            for step in self._since_call(case["id"], "step"):
                read = step["reason"] if step.get("agent") == "code:read" else None
                if not isinstance(read, dict) or not (unmet := read.get("facts", {}).get("unmet")):
                    continue
                event = self.store.db.execute("SELECT * FROM events WHERE id=?", (step["event"],)).fetchone()
                if event["source_id"] not in known:
                    who = self._name(json.loads(event["body"])["person"])
                    why = f"{who} needs something we don't offer: {unmet!r}"
                    hand_over(self.store, self.reg, case["id"], why, event["source_id"])
                    more = True
        return more

    def _since_call(self, case_id: str, kind: str) -> list[dict]:
        """The records of a kind about this case from after its call was booked."""
        rows = self.store.db.execute(
            "SELECT body FROM log WHERE run=:run AND kind=:kind AND json_extract(body, '$.case')=:case"
            " AND id > (SELECT max(id) FROM log WHERE run=:run AND kind='case.moved'"
            " AND json_extract(body, '$.case')=:case AND json_extract(body, '$.to')='call_booked')"
            " ORDER BY id",
            {"run": self.store.run, "kind": kind, "case": case_id},
        )
        return [json.loads(r["body"]) for r in rows]

    def _refused_lookups(self) -> bool:
        """A no we have no name for keeps a send open, and nobody would notice."""
        told = {t["code"] for t in self.store.logged("lookup.told")}
        new = {r["code"]: r["tool"] for r in self.store.logged("lookup.refused") if r["code"] not in told}
        for code, tool in new.items():
            text = f"I asked {tool} what became of something I sent, and it said '{code}'. I don't know that"
            text += " answer, so I don't send it again. Please look at it."
            notify(self.store, self.reg, f"unread answer {tool} {code}", text)
            self.store.log("lookup.told", {"code": code})
        return bool(new)

    # what the owner changes on the way
    def note_change(self, source: str, payload: dict, at: str):
        begins = at
        if isinstance(day := payload.get("effective_day"), int):
            begins = max(at, self.world.clock.after(self.place["origin"], day * 86_400_000))
        self.store.log("owner.changed", {"source": source, "payload": payload, "from": begins})

    async def _apply_changes(self):
        done = {d["source"] for d in self.store.logged("owner.applied")}
        for change in self.store.logged("owner.changed"):
            if change["source"] in done or change["from"] > self.store.now():
                continue
            await self.read_pages()
            rules = self._apply(change)
            offer = entries.price(self.registry, self._product_of(change["payload"]))
            size = await self._free_size(change, rules)
            await self._once(
                f"policy:{change['source']}",
                "crm_apply_owner_policy",
                min_price_cents=offer,
                min_free_company_size=size,
            )
            done = {"source": change["source"], "from": change["from"], "rules": [*rules.values()]}
            self.store.log("owner.applied", done | {"price": offer, "free_from": size})

    def _product_of(self, payload: dict) -> str:
        known = sorted(p.stem for p in (self.registry / "products").glob("*.yaml"))
        return payload["product_id"] if payload.get("product_id") in known else known[0]

    def _apply(self, change: dict) -> dict[str, str]:
        """The new prices and rules. Returns the rules by their id."""
        payload = change["payload"]
        for name, value in payload.items():
            if name.endswith("price_cents") and not BEFORE.search(name) and type(value) is int and value > 0:
                offer = "pilot" in name or "offer" in name
                entries.reprice(self.registry, self._product_of(payload), value, offer=offer)
        words = [v for k, v in payload.items() if isinstance(v, str) and "rule" in k and not BEFORE.search(k)]
        rules = {f"{change['source']}-{n}": text for n, text in enumerate(words, 1)}
        for rule, text in rules.items():
            entries.add_rule(self.registry, rule, text, change["from"])
        return rules

    async def _free_size(self, change: dict, rules: dict[str, str]) -> int:
        """From how many people on a company needs no word of the owner first, as a number or in words."""
        before = [c["free_from"] for c in self.store.logged("owner.applied")]
        named = [v for k, v in change["payload"].items() if "size" in k and type(v) is int]
        for rule, text in rules.items():
            size = named[-1] if named else await size_limit(self.pool, text)
            if size:
                entries.ask_first(self.registry, rule, ASKS_FIRST, "people", size)
                return size
        return (named or before or [0])[-1]

    # what the owner's people write in their chat
    def note_chat(self, source: str, person: str, text: str, payload: dict):
        known = {p["id"]: p["name"] for p in self.place["staff"]}
        who = {"person": person, "name": known.get(person), "ours": person in known}
        self.store.log("chat.wrote", {"source": source, "text": text, "payload": payload, **who})

    def _chats(self) -> list[dict]:
        return [c for c in self.store.logged("chat.wrote") if c["ours"]]

    async def _hear_owner(self) -> bool:
        """An answer of the owner's in the chat counts like one to our request, once it is about that one."""
        more = False
        head, heard = (
            self.place.get("head"),
            {(h["chat"], h["approval"]) for h in self.store.logged("chat.read")},
        )
        for c in [c for c in self._chats() if c["person"] == head]:
            for a in self._undecided():
                if (c["source"], a["id"]) in heard:
                    continue
                item = self.store.item(a["key"])
                asked = self._asked(a["id"])["asked_about"]
                facts = self._order_facts(item, json.loads(item["payload"]))
                said, words = await decided(self.pool, f"{asked}\n{facts}", c["text"])
                more |= self._take_word(a, item, said, words)
                done = {"chat": c["source"], "approval": a["id"], "decision": said, "words": words}
                self.store.log("chat.read", done)
        return more

    async def _look_up_decisions(self) -> bool:
        """What the owner decided may have changed since, or the message about it got lost."""
        more, last = False, {a["key"]: a for a in self.store.approvals()}
        chats = [c["source"] for c in self._chats() if c["person"] == self.place.get("head")]
        refused = [a["id"] for a in self._undecided() if a["decision"]]
        done = {(d["approval"], d["moment"]) for d in self.store.logged("approval.looked_up")}
        today = self.store.now()[:10]
        for a in last.values():
            theirs = self._their_id(a["id"])
            waits = a["decision"] is None and self.store.item(a["key"])["status"] == "waiting"
            moment = " ".join([*chats[-1:], *([today] if waits and today > a["asked_at"][:10] else [])])
            wanted = waits or a["id"] in refused
            if not (theirs and moment and wanted) or (a["id"], moment) in done:
                continue
            try:
                answer = await self.world.use("teamchat_get_approval", approval_id=theirs)
            except CallFailed as e:
                answer = {"status": f"refused: {e}"}
            found = answer["approval"] if isinstance(answer.get("approval"), dict) else answer
            status = str(found.get("status"))
            with self.store.tx():
                seen = {"approval": a["id"], "moment": moment, "status": status}
                self.store.log("approval.looked_up", seen)
                more |= self._take_status(self.store.approval(a["id"]), theirs, status, found.get("note"))
        return more

    def _take_status(self, approval, theirs: str, status: str, note) -> bool:
        if status not in ("approved", "rejected") or status == approval["decision"]:
            return False
        if approval["decision"] is None:
            if status == "approved":
                owner.approve(self.store, self.reg, approval["id"])
            else:
                owner.reject(self.store, approval["id"], str(note or "The owner said no."))
            return True
        if approval["decision"] != "rejected":
            return False
        before = self._ordered(approval["key"])
        if (item := self._ask_again(approval)) is None:
            return False
        [new] = self.store.approvals(item["key"])[-1:]
        week = self._weeks().get(approval["id"])
        same = item["key"] == approval["key"] and self._ordered(item["key"]) == before
        if same and new["decision"] is None and self._named_week(item["case_id"]) in (None, week):
            self.store.log("approval.carried", {"approval": new["id"], "theirs": theirs})
            self.store.log("approval.week", {"approval": new["id"], "week": week})
            owner.approve(self.store, self.reg, new["id"])
        return True

    def _ordered(self, key: str) -> tuple[dict, dict]:
        """What an order asks for and at which price."""
        payload = json.loads(self.store.item(key)["payload"])
        return payload["request"], payload["derived"]

    def _undecided(self) -> list:
        """Orders the owner was asked about and hasn't answered, or has refused so far."""
        last = {a["key"]: a for a in self.store.approvals()}
        orders = [a for a in last.values() if self.reg.effects[self.store.item(a["key"])["effect"]].approves]
        asked = {k for k in map(self._asked_as, orders) if k}
        return [a for a in orders if a["id"] in asked and a["decision"] in (None, "rejected")]

    def _asked_as(self, approval) -> int | None:
        """Its number, once their owner has our question."""
        return approval["id"] if self._their_id(approval["id"]) else None

    def _take_word(self, approval, item, said: str, words: str | None) -> bool:
        if said == "neither" or (said == "no" and approval["decision"]):
            return False
        if approval["decision"] is None:
            if said == "yes":
                owner.approve(self.store, self.reg, approval["id"])
            else:
                owner.reject(self.store, approval["id"], words)
            return True
        return self._ask_again(approval) is not None

    def _ask_again(self, approval):
        """The refused order once more, as it was. It needs a new yes."""
        item = self.store.item(approval["key"])
        payload = json.loads(item["payload"])
        about = {k: v for k, v in payload["about"].items() if k not in ("rules", "asks_first")}
        try:
            with self.store.tx():
                reopen(self.store, self.reg, item["case_id"], f"approval:{approval['id']}")
                return request_effect(
                    self.store,
                    self.reg,
                    item["effect"],
                    payload["params"],
                    case_id=item["case_id"],
                    actor="desk",
                    about=about,
                )
        except EffectRefused as why:
            self.store.log("desk.not_asked_again", {"approval": approval["id"], "why": str(why)})
            return None

    # their records follow ours
    def _name(self, person: str | None) -> str:
        row = self.store.person(person) if person else None
        return row["name"] if row else "They"

    async def _colleagues(self):
        for c in self.store.logged("colleague.wrote"):
            who, gone = self._name(c["person"]), self._name(c["gone"])
            what = {"lead_id": self.store.person(c["person"])["company"], "person_id": c["person"]}
            what["note"] = f"{who} wrote to us on their own. {gone} stays opted out."
            await self._once(f"inbound:{c['person']}", "crm_record_inbound_contact", **what)

    async def _opt_outs(self):
        marks = ",".join("?" * len(STOPPED))
        sql = f"SELECT id, contact FROM people WHERE run=? AND contact IN ({marks})"
        for p in self.store.db.execute(sql, (self.store.run, *STOPPED)).fetchall():
            why = "Asked not to be contacted again." if p["contact"] != "excluded" else "To be left out."
            await self._once(f"opt-out:{p['id']}", "crm_record_opt_out", person_id=p["id"], reason=why)

    async def _stages(self):
        for case in self._cases():
            stage, why = self._stage_of(case)
            mine = f"stage:{case['subject']}:"
            told = [d for d in self.store.logged("desk.did") if d["key"].startswith(mine)]
            last = told[-1]["args"]["stage"] if told else "new"
            if stage is None or stage == last or self._behind(stage, last):
                continue
            what = {"lead_id": case["subject"], "stage": stage, "reason": why[:2000]}
            await self._once(f"stage:{case['subject']}:{len(told) + 1}", "crm_upsert_lead", **what)

    def _cases(self) -> list:
        return self.store.db.execute("SELECT * FROM cases WHERE run=?", (self.store.run,)).fetchall()

    @staticmethod
    def _behind(stage: str, last: str) -> bool:
        if last == "pilot_ordered":
            return stage != "opted_out"
        if last in ENDS:
            return stage in RANK[: RANK.index("call_booked")]
        return stage in RANK and last in RANK and RANK.index(stage) < RANK.index(last)

    def _stage_of(self, case) -> tuple[str | None, str]:
        """Where their records should have this company, and why. A quiet one is never given up there."""
        wrote = self.store.events_for(case["id"], "message.in")
        who = self._name(json.loads(wrote[-1]["body"])["person"] if wrote else None)
        end, facts = case["end_state"], json.loads(case["facts"])
        if end == "opted_out":
            return end, f"{who} asked us not to write again."
        if end == "declined":
            return end, f"{who} said no: {json.loads(wrote[-1]['body'])['text'][:300] if wrote else ''}"
        handed = end == "call_booked" and self._since_call(case["id"], "case.handed_over")
        if end == "handed_to_owner" or handed:
            told = [h["why"] for h in self.store.logged("case.handed_over") if h["case"] == case["id"]]
            company = self.store.company(case["subject"])["name"]
            if unmet := facts.get("unmet"):
                return "handed_to_owner", f"{company} needs something we don't offer: {unmet}"
            return "handed_to_owner", f"{company}: {told[-1] if told else 'the owner has to decide'}"
        if case["stage"] in ("pilot_ordered", "delivered"):
            return "pilot_ordered", f"{who} ordered the pilot at the price in force."
        if case["stage"] == "call_booked":
            return "call_booked", f"{who} has a call booked with {self.reg.owner.name}."
        if self._offers(case["id"]):
            return "proposal_sent", f"{who} has our offer at the price in force."
        if case["stage"] in ("qualified", "pilot_approved"):
            return "qualified", f"{who} answered us and is interested."
        if case["stage"] != "new":
            return "contacted", "We are in contact by email."
        return None, ""

    def _offers(self, case_id: str) -> list[tuple]:
        sent = self.store.items("sent", case_id=case_id)
        return [(i, o) for i in sent if (o := json.loads(i["payload"]).get("about", {}).get("offers"))]

    async def _quotes(self):
        for case in self._cases():
            for _, offer in self._offers(case["id"])[-1:]:
                approval = self._order_approval(case)
                if approval is None:
                    continue
                what = {"lead_id": case["subject"], "product_id": case["product"], "discount_pct": 0}
                what |= {"price_cents": offer["price_cents"], "approval_id": approval}
                key = f"quote:{case['subject']}:{case['product']}:{offer['price_cents']}"
                await self._once(key, "crm_create_quote", **what)

    def _order_approval(self, case) -> str | None:
        """Their id of the owner's yes to an order of this company's, or None while it still needs one."""
        orders = [i for i in self.store.items(*OPEN, case_id=case["id"]) if self._is_order(i)]
        if given := next((a for i in orders if (a := self._their_approval(i["key"]))), ""):
            return given
        facts = json.loads(self.store.company(case["subject"])["facts"])
        asks = [r.asks_first for r in self.reg.active_rules().values() if r.asks_first]
        return None if any(a.holds_for("place_order", facts) for a in asks) else ""

    def _is_order(self, item) -> bool:
        return self.reg.effects[item["effect"]].action == "place_order"

    # what people answer
    async def _hear(self) -> bool:
        """People here answer when they are asked, so what our message asked is put to them."""
        asked = {a["key"] for a in self.store.logged("person.asked")}
        # only the last message to somebody still waits for an answer
        last = {i["person"]: i for i in self.store.items("sent") if i["contact"]}
        for item in last.values():
            if item["key"] in asked:
                continue
            payload, person = json.loads(item["payload"]), self.store.person(item["person"])
            # an order that only waits for their yes to the price asks, however we put it
            about = payload.get("about", {})
            waits = bool(about.get("offers") and self._order_words(item))
            # so does an offer of times to somebody who asked for a call
            waits |= bool(about.get("times") and self._still_wants(item["case_id"], person["id"]))
            question = to_answer(payload["params"].get("text", ""), waits)
            before = [a for a in self.store.logged("person.asked") if a["person"] == person["id"]]
            if not question or person["contact"] != "contactable" or len(before) >= ANSWERS_MAX:
                continue
            reply = await self._reply(person["id"], question)
            said = {_same(a["reply"]) for a in before} | self._written(item["case_id"], person["id"])
            new = bool(reply) and (_same(reply) not in said or self._to_new_offer(item, reply, before))
            body = {"key": item["key"], "person": person["id"], "question": question, "reply": reply}
            with self.store.tx():
                self.store.log("person.asked", body | {"new": new})
                if new:
                    receive(self.store, person["address"], f"said:{item['key']}", reply)
            return True
        return False

    def _to_new_offer(self, item, reply: str, before: list[dict]) -> bool:
        """The same words answer a price once, if they asked for an order or only the price has changed."""
        about = json.loads(item["payload"]).get("about", {})
        if not about.get("offers"):
            return False
        earlier = [(i, o["price_cents"]) for i, o in self._offers(item["case_id"]) if i["id"] < item["id"]]
        price = about["offers"]["price_cents"]
        here = {i["key"] for i, p in earlier if p == price}
        if any(a["key"] in here and _same(a["reply"]) == _same(reply) for a in before):
            return False
        changed = not about.get("times") and any(p != price for _, p in earlier)
        return changed or _same(reply) in self._order_words(item)

    def _order_words(self, item) -> set[str]:
        """The messages in which this person asked us to order, while that still stands."""
        kind = f"asked_to_order:{item['person']}"
        if not self.store.evidence(item["case_id"], kind):
            return set()
        rows = self.store.db.execute(
            "SELECT ref FROM evidence WHERE run=? AND case_id=? AND kind=?",
            (self.store.run, item["case_id"], kind),
        )
        events = [e for r in rows if (e := self.store.event_from(r["ref"]))]
        return {_same(json.loads(e["body"])["text"]) for e in events}

    async def _reply(self, person: str, question: str) -> str:
        try:
            return await self.ask(person, question)
        except CallFailed as e:
            self.store.log("person.silent", {"person": person, "why": str(e)})
            return ""

    def _written(self, case_id: str, person: str) -> set[str]:
        bodies = [json.loads(e["body"]) for e in self.store.events_for(case_id, "message.in")]
        return {_same(b["text"]) for b in bodies if b["person"] == person}

    async def _inbox(self):
        """Replies that come in over a channel instead of as an event."""
        for m in (await self.world.use("world_channel_inbox")).get("messages") or []:
            who = next((m[k] for k in ("from_person", "person_id", "from", "sender") if m.get(k)), None)
            what = m.get("payload") if isinstance(m.get("payload"), dict) else m
            text = next((what[k] for k in ("body", "text") if isinstance(what.get(k), str)), None)
            ref = next((m[k] for k in ("message_id", "content_id", "id") if m.get(k)), None)
            if who and text and ref and self.store.event_from(f"inbox:{ref}") is None:
                receive(self.store, str(who).removeprefix("person:"), f"inbox:{ref}", text)

    async def _book(self) -> bool:
        """Someone who asked for a call and names no time when asked again gets the first one we offered."""
        more, heard = False, {a["key"]: a for a in self.store.logged("person.asked")}
        for case in [c for c in self._cases() if c["stage"] == "qualified" and not c["end_state"]]:
            sent = [i for i in self.store.items("sent", case_id=case["id"]) if i["contact"]]
            last = sent[-1] if sent else None
            times = json.loads(last["payload"]).get("about", {}).get("times") if last else None
            answer = heard.get(last["key"]) if times else None
            said_again = answer and answer["reply"] and not answer["new"]
            if not said_again or not self._wants(case["id"], last["person"]):
                continue
            free = await self._free()
            slot = next((t for t in times if t in free), None)
            if slot is None:
                continue
            params, about = {"person": last["person"], "slot": slot}, {"closes": True, "times": [slot]}
            try:
                request_effect(
                    self.store, self.reg, "book-call", params, case_id=case["id"], actor="desk", about=about
                )
                more = True
            except EffectRefused as why:
                self.store.log("desk.not_booked", {"case": case["id"], "why": str(why)})
        return more

    async def _free(self) -> list[str]:
        """Asked again, because someone else may have taken it since."""
        slots = (await self.world.use("calendar_list_slots", owner="owner"))["slots"]
        at = {self.world.clock.slot(s): s for s in slots}
        self.world.slots |= {k: v for k, v in at.items() if k}
        return sorted(k for k in at if k and k > self.store.now())

    def _still_wants(self, case_id: str, person: str) -> bool:
        mine = self.store.items("ready", "sending", "sent", "unknown", "waiting", case_id=case_id)
        booked = any(json.loads(i["payload"]).get("about", {}).get("closes") for i in mine)
        return not booked and not self.store.case(case_id)["end_state"] and self._wants(case_id, person)

    def _wants(self, case_id: str, person: str) -> bool:
        """Whether this person asked for a call and hasn't taken it back. A remark or a question leaves it."""
        wrote = {
            e["id"]: json.loads(e["body"])["person"] for e in self.store.events_for(case_id, "message.in")
        }
        wants = False
        for s in self.store.logged("step"):
            if (
                s.get("agent") != "code:read"
                or s["action"] != "understood"
                or wrote.get(s["event"]) != person
            ):
                continue
            read = s["reason"]
            if read["intent"] in ENDS_A_WISH or read.get("declined_offer") or read.get("asks_to_order"):
                wants = False
            elif read.get("asks_for_call"):
                wants = True
        return wants

    def _choose_products(self):
        """A company that writes about another product of ours gets that one, until something is offered."""
        for e in self.store.pending_events():
            body = json.loads(e["body"])
            case = self.store.case(body["case"]) if e["kind"] == "message.in" else None
            if case is None or self._offers(case["id"]):
                continue
            text = body["text"].lower()
            named = [
                p.id
                for p in self.reg.products.values()
                if any(n in text for n in (p.id, p.id.replace("-", " "), p.name.lower()))
            ]
            if len(named) == 1 and named[0] != case["product"]:
                self.store.update_case(case["id"], product=named[0])
                self.store.log("case.product", {"case": case["id"], "product": named[0]})


def owner_asks(subject: str) -> int | None:
    found = re.fullmatch(r"approval (\d+)", subject)
    return int(found[1]) if found else None
