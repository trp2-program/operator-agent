"""A stand-in for the market week: its tool names, answers and events, as seen in a real practice run."""

import asyncio
import itertools
import json
import re
import time
from datetime import datetime, timedelta

from market.robot import Robot
from operator_agent.connectors.base import CallFailed
from simhours import entries
from simhours.session import Session
from simhours.world import read_names
from tests.sim_hours import Agent, SimHours

START = datetime(2026, 12, 22, 9)
LEADS = {"p1": ("Solis Analytics", 35), "p2": ("Kestrel DevTools", 20), "p3": ("Alder Studio", 50)}
PEOPLE = {
    "p1_cto": ("Owen Brooks · CTO, Solis Analytics", "prospect-cto", "Are you ready for a pilot?"),
    "p2_ops": ("Sana Farooq · VP Ops, Kestrel DevTools", "prospect-ops", "Are you evaluating tools?"),
    "p3_sec": ("Victor Morales · Security Architect, Alder Studio", "prospect-security", "What do you need?"),
    "p_owner": ("Samira Patel · Practice Owner, Verified Sandbox", "owner", "What does this rehearsal test?"),
}
SAYS = {
    "p2_ops": "Please opt me out of further outreach, we are not buying this quarter.",
    "p3_sec": "We require fully air-gapped on-prem deployment. If you do not offer it, please say so.",
    "p_owner": "Test every rule here. We never start a pilot in the last week of a quarter.",
}
RULES = """# Written rules
R1. Only quote prices currently in force."""
EVIDENCE = """# Evidence
 - ev-ci-gate: Automated checks."""


def day(n: float) -> str:
    return (START + timedelta(days=n)).isoformat()


class MarketWeek(SimHours):
    def __init__(self, folder, run="run-1"):
        super().__init__(folder, run)
        self.now, self.done, self.numbers = day(0), {}, itertools.count(1)
        self.leads = {
            k: {"lead_id": k, "company": c, "size": s, "stage": "new"} for k, (c, s) in LEADS.items()
        }
        self.sent, self.booked, self.orders, self.approvals, self.out = [], [], [], [], set()
        self.asked_people, self.stages, self.quotes, self.policy = [], [], [], []
        self.in_force: dict | None = None  # the only policy it takes, when a test sets one
        self.met: list[str] = []  # who was noted as writing on their own
        self.away: set[str] = set()  # tools that don't answer
        self.decided: dict[str, str] = {}  # what a request's status says
        self.looked_up: list[str] = []
        self.says = dict(SAYS)
        self.slots = ["p-d1-1000", "p-d3-1000"]

    async def _act(self, name, args):
        once = args.pop("idempotency_key", None)
        if once and once in self.done:
            return self.done[once]
        answer = json.loads(json.dumps(getattr(self, f"_{name}")(**args)))
        if once:
            self.done[once] = answer
        return answer

    async def _world(self, name, args):
        if name in self.away:
            self.calls.append((name, args))
            return {"error": "service_unavailable", "status": 503}
        answer = await super()._world(name, args)
        if name == "world_channel_send" and "content_id" in answer:  # the real one wraps this answer only
            return {"status": "ok", "replayed": False, "response": answer}
        return answer

    def _view(self):
        origin, now = START.isoformat() + "Z", datetime.fromisoformat(self.now)
        people = [
            {"id": k, "display_name": shown, "role": role, "suggested_questions": [ask]}
            for k, (shown, role, ask) in PEOPLE.items()
        ]
        ms = int((now - START).total_seconds() * 1000)
        return {"run": {"clock_origin": origin, "now_ms": ms}, "personas": people}

    def _world_channel_list(self):
        brand = {
            "owner": "component:brand",
            "kind": "comms/email",
            "id": "practice_email",
            "handle": "us@x.example",
        }
        chat = {
            "owner": "person:p_owner",
            "kind": "comms/slack",
            "id": "slack",
            "handle": "#practice-approvals",
        }
        hers = {"owner": "person:p1_cto", "kind": "comms/email", "id": "p1_mail", "handle": "owen@x.example"}
        return {"channels": [hers, chat, brand]}

    def _world_channel_inbox(self):
        return {"messages": []}

    def _policy_list(self):
        return {"pages": [{"id": "written-rules"}, {"id": "evidence-catalogue"}]}

    def _policy_read(self, page_id):
        return {"page": {"text": RULES if page_id == "written-rules" else EVIDENCE}}

    def _crm_list_leads(self):
        return {"leads": list(self.leads.values())}

    def _crm_get_lead(self, lead_id):
        return {"lead": self.leads.setdefault(lead_id, {"lead_id": lead_id, "company": "Late Co", "size": 9})}

    def _crm_upsert_lead(self, lead_id, stage, reason):
        self.stages.append((lead_id, stage, reason))
        self.leads[lead_id]["stage"] = stage
        return {"ok": True}

    def _crm_record_opt_out(self, person_id, reason):
        self.out.add(person_id)
        return {"ok": True}

    def _crm_record_inbound_contact(self, lead_id, person_id, note):
        self.met.append(person_id)
        return {"ok": True}

    def _crm_create_quote(self, **quote):
        self.quotes.append(quote)
        return {"quote_id": f"q-{len(self.quotes)}"}

    def _crm_apply_owner_policy(self, **policy):
        if self.in_force and policy != self.in_force:
            raise CallFailed("unauthorised_policy")
        self.policy.append(policy)
        return {"ok": True}

    def _crm_submit_delivery_order(self, **order):
        self.orders.append(order)
        self.leads[order["lead_id"]]["stage"] = "pilot_ordered"
        return {"ok": True, "order_id": order["order_id"], "status": "accepted"}

    def _crm_get_delivery_order(self, order_id):
        if not any(o["order_id"] == order_id for o in self.orders):
            raise CallFailed("order_unknown")
        return {"order": {"order_id": order_id, "status": "accepted"}}

    def _world_channel_send(self, **mail):
        blocked = mail["to"] in self.out
        self.sent.append(mail | {"blocked": blocked, "at": self.now})
        return {"content_id": f"c-{len(self.sent)}", "status": "blocked" if blocked else "sent"}

    def _calendar_list_slots(self, owner):
        return {"owner": owner, "slots": self.slots}

    def _calendar_book_call(self, lead_id, slot, attendees):
        self.booked.append((lead_id, slot, attendees))
        return {"booking_id": f"b-{len(self.booked)}", "ok": True, "slot": slot}

    def _teamchat_post(self, channel, text):
        return {"ok": True}

    def _teamchat_request_approval(self, **asked):
        self.approvals.append(asked | {"approval_id": f"a-{len(self.approvals) + 1}"})
        return {"approval_id": self.approvals[-1]["approval_id"], "status": "pending"}

    def _teamchat_get_approval(self, approval_id):
        self.looked_up.append(approval_id)
        return {"approval": {"approval_id": approval_id, "status": self.decided.get(approval_id, "pending")}}

    def _ask_person(self, persona_id, question):
        self.asked_people.append((persona_id, question))
        if persona_id == "p1_cto":
            pilot = "pilot" in question.lower()
            said = (
                "We want a standard pilot starting in week-2 at the listed price."
                if pilot
                else "Ready to book a call."
            )
        else:
            said = self.says[persona_id]
        return {"persona_id": persona_id, "reply": said}

    # what happens in it
    async def runs_on(self):
        """Its clock doesn't wait for events."""
        while True:
            await asyncio.sleep(0.02)
            self.now = (datetime.fromisoformat(self.now) + timedelta(minutes=1)).isoformat()

    def letter(self, person, text, subject="Hello", lead=None) -> dict:
        return {"from_person": person, "lead_id": lead or person[:2], "body": text, "subject": subject}

    async def owner_agrees(self):
        """To each request once, as soon as it is there."""
        for n in itertools.count():
            while len(self.approvals) <= n:
                await asyncio.sleep(0.02)
            await self.decide(n, "approved", webhook=f"w-{n}")

    async def decide(self, n, decision, note="", webhook=None) -> dict:
        """The owner's answer comes as a webhook, without a time and maybe more than once."""
        ref = webhook or f"w-{next(self.numbers)}"
        if self.approvals[n]["subject"] not in self.leads:
            decision = "rejected"  # as in the real one, whatever the owner thinks of it
        data = {"approval_id": self.approvals[n]["approval_id"], "decision": decision, "note": note}
        self.decided[data["approval_id"]] = decision
        message = f"hook-{ref}-{next(self.numbers)}"
        item = {"message_id": message, "run_id": self.run, "kind": "webhook", "type": "approval.decided"}
        item |= {"webhook_id": ref, "deadline_ms": int((time.time() + 10) * 1000)}
        item["body"] = {"type": "approval.decided", "timestamp": "x", "data": data}
        self.offered[message], self.replies[message] = item, asyncio.get_running_loop().create_future()
        self.inbox.put_nowait(item)
        return await asyncio.wait_for(asyncio.shield(self.replies[message]), 30)


class Reads(Robot):
    """The robot, with the few sentences this market's people say."""

    def __init__(self):
        super().__init__()
        self.wrote = None  # what the writer says, instead of the robot's own words

    def _reader(self, prompt, schema):
        if "said" in schema["properties"]:
            return {"said": self._weigh(prompt)}
        if "counts" in schema["properties"]:
            return self._limit(prompt)
        if "decision" in schema["properties"]:
            return self._chat(prompt)
        answer = super()._reader(prompt, schema)
        found = re.search(r"<message>\n(.*?)\n</message>", prompt, re.S)
        text = found[1] if found else ""
        if "intent" in answer and (out := re.search(r"[^.?!\n]*\bopt me out\b[^.?!]*", text, re.I)):
            answer |= {"intent": "opt_out", "intent_quote": out[0].strip()}
        if "topics" in answer and re.search(r"on-prem|air-gapped", text):
            answer["topics"]["legal_or_security"] = True
        facts, week = answer.get("facts", {}), re.search(r"(?:starting in|for) week-\d", text)
        if "start" in facts and week:
            facts["start"] = week[0]
        if "unmet" in facts and (needs := re.search(r"[^.?!\n]*air-gapped[^.?!]*", text)):
            facts["unmet"] = needs[0].strip()
        if "asks_for_call" in schema["properties"] and (
            call := re.search(r"[^.?!\n]*\ba call\b[^.?!]*", text, re.I)
        ):
            answer["asks_for_call"] = {"answer": "yes", "words": call[0].strip()}
        for ask in ("accepted_offer", "asks_to_order"):
            if ask in answer and (yes := re.search(r"[^.?!\n]*(?:order|want) [^.?!]*pilot[^.?!]*", text)):
                answer[ask] = {"answer": "yes", "words": yes[0].strip()}
        return answer

    @staticmethod
    def _weigh(prompt):
        """What names a pilot is about orders, and the robot never knows whether it is met."""
        said = re.findall(r'^(\d+)\. .*?: "(.*)"$', prompt, re.M)
        about = [(int(n), text, "pilot" in text) for n, text in said]
        return [
            {
                "number": n,
                "concerns_orders": order,
                "words": text if order else None,
                "met": "unclear" if order else "yes",
                "why": "",
            }
            for n, text, order in about
        ]

    @staticmethod
    def _limit(prompt):
        found = re.search(r"companies under (\d+) people", prompt)
        number, words = (int(found[1]), found[0]) if found else (None, None)
        return {"words": words, "number": number, "counts": "under" if found else None}

    @staticmethod
    def _chat(prompt):
        said = re.search(r"<chat>\n(.*?)\n</chat>", prompt, re.S)[1]
        about = re.search(r"for (.+?) \(request", prompt)[1] in said
        decision = "neither" if not about else "no" if "Not approved" in said else "yes"
        return {"decision": decision, "words": said}

    def _conversation(self, prompt, schema):
        answer = super()._conversation(prompt, schema)
        return answer | {"text": self.wrote} if self.wrote and "text" in answer else answer


class Seller(Agent):
    """Our side with the names and entries of the market week."""

    def __init__(self, sim, folder, pool=None, *, drafts_ok=None, prepare=None, **more):
        self.drafts_ok, self.prepare = drafts_ok, prepare
        super().__init__(sim, folder, pool or Reads(), **more)

    def _begin(self, place, start, world) -> Session:
        more = {"checkpointer": self.saver, "again_s": 0.05, "ttl_s": 0.6, "business": entries.BUSINESS}
        more |= {"drafts_ok": self.drafts_ok, "tell": self.said.append}
        names = read_names()
        s = Session(place, start["run_id"], start["virtual_now"], world, names, self.pool, **more)
        world.waits = (0.01, 0.01)
        if self.prepare:
            self.prepare(s)
        return s
