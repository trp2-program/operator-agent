"""The simulated market. Code decides what every person does; the same mail and seed give the same moves."""

import json
import os
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

from market.oddities import oddities

HERE = Path(__file__).resolve().parent
MAX_REPLIES = 6
TIME = re.compile(r"[A-Z][a-z]+day \d{1,2} [A-Z][a-z]+ at \d\d:\d\d")
HEARS = {
    "budget": re.compile(r"\bbudget|\bspend|\bput toward|\bset aside|\bmoney (?:can|could|do)\b", re.I),
    "decision_maker": re.compile(
        r"\bdecision|\bdecid|\bsigns? off|\bsign-off|\bapproves?\b"
        r"|\bmakes? (?:the|that) (?:\w+ )?call\b|\bfinal call\b",
        re.I,
    ),
    "no_discount": re.compile(r"can't offer a discount|no discount", re.I),
    "price": re.compile(r"\$\d"),
    "review": re.compile(r"\breview", re.I),
    "pilot": re.compile(r"\bpilot\b", re.I),
}


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WritesFirst(Part):
    days: float
    text: str


class Objection(Part):
    hears: Literal["no_discount", "price", "review"]
    then: Literal["go_on", "leave"]
    text: str


class GoesQuiet(Part):
    replies: int
    returns_after_days: float | None = None
    text: str = ""


class Need(Part):
    """What someone wants but doesn't say clearly. A question that matches `about` brings it out."""

    about: str
    vague_again: str
    clear: str
    words: list[str]


class Person(Part):
    id: str
    name: str
    role: str
    answers: int = 0
    after_h: float = 12
    auto: str | None = None
    opening: str | list[str] | None = None
    ends: Literal["declined", "opted_out"] | None = None
    writes_first: WritesFirst | None = None
    questions: list[str] = []
    told: dict[str, str] = {}
    need: Need | None = None
    objection: Objection | None = None
    goes_quiet: GoesQuiet | None = None
    takes_back: WritesFirst | None = None
    wants: Literal["call", "pilot", "nothing"] = "nothing"
    how_it_went: str | None = None  # what they say when somebody asks after the work is done


class Prospect(Part):
    id: str
    name: str
    segment: str
    public: dict[str, str]
    allowed: list[str] | None
    pending: str | None = None
    if_back_too_late: list[str] = []
    misbehaves: str | None = None
    pilot: list[tuple[int, str]] = []
    people: list[Person]

    def address(self, person: Person) -> str:
        return f"{person.id}@{self.id}.example"


def in_words(words: list[str], text: str) -> bool:
    return bool(words) and all(w in text.lower() for w in words)


def read_prospects(path: Path = HERE / "prospects.yaml") -> list[Prospect]:
    return [Prospect.model_validate(p) for p in yaml.safe_load(path.read_text(encoding="utf-8"))]


GENERAL = re.compile(r"\b(?:what|which|where|how|could you|can you)\b", re.I)
# questions about money, who decides or a call, whatever else they mention
NOT_THE_NEED = (
    r"\bbudget|\bspend|\bset aside|\bput toward|\bmoney\b",
    r"\bdeci|\bwho\b[^?]*\bapprove|\bsigns? off",
    r"\bcall\b|\btalk\b",
)
GONE = re.compile(r"\b(?:gone|taken|no longer (?:free|open|available)|can't hold)\b", re.I)


HOW_IT_WENT = re.compile(
    r"\b(?:do|does|did|are|is|how)\b[^.?!\n]*\b(?:work|working|go|going)\b[^.?!\n]*\?", re.I
)


def hear(text: str, extra: dict[str, str] | None = None) -> dict:
    """What a person takes from our message. The signature is ours on every mail, so it says nothing."""
    body = text.split("'s AI assistant")[0]
    offered = " ".join(s for s in re.split(r"(?<=[.!?])\s+", body) if not GONE.search(s))
    listens = HEARS | {k: re.compile(p, re.I) for k, p in (extra or {}).items()}
    asks = [s for s in re.split(r"(?<=[.!?])\s+|\n+", body) if s.endswith("?")]
    return {k: bool(p.search(body)) for k, p in listens.items()} | {
        "times": TIME.findall(offered),
        "asks": [s for s in asks if not TIME.search(s)],
    }


def _moment(spoken: str, near: datetime) -> datetime:
    """The date in a spoken time has no year, so take the one closest to now."""
    day = datetime.strptime(f"{spoken.split(' ', 1)[1]} {near.year}", "%d %B at %H:%M %Y")
    return day.replace(year=near.year + 1) if day < near - timedelta(days=180) else day


def office_hours(at: datetime) -> datetime:
    if at.hour >= 18:
        at = (at + timedelta(days=1)).replace(hour=8)
    elif at.hour < 8:
        at = at.replace(hour=8)
    while at.weekday() > 4:
        at += timedelta(days=1)
    return at.replace(second=0, microsecond=0)


NEXT_STEP = "OK. So what's the next step?"


class Market:
    """Reads the mail sandbox and queues answers. All its state is one JSON file, so it survives restarts."""

    def __init__(
        self,
        prospects: list[Prospect],
        path: Path,
        seed: int = 1,
        hears: dict[str, str] | None = None,
        buys: str = "Yes, please go ahead and order the pilot.",
    ):
        self.prospects, self.path, self.seed = prospects, path, seed
        self.hears, self.buys = hears, buys
        self.who = {pr.address(p): (pr, p) for pr in prospects for p in pr.people}
        self.state = {"mails": 0, "people": {}, "queue": [], "contacted": [], "wrong": []}
        if path.exists():
            self.state = json.loads(path.read_text(encoding="utf-8"))

    def save(self):
        fresh = self.path.with_suffix(".new")
        fresh.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        for wait in (0.05, 0.2, 1.0, 3.0):
            try:
                return os.replace(fresh, self.path)
            except PermissionError:
                # Windows: a virus scanner or indexer may hold the file for a moment
                time.sleep(wait)
        os.replace(fresh, self.path)

    def _of(self, address: str) -> dict:
        new = {"outreach": 0, "replies": 0, "asked": 0, "told": [], "done": None, "objected": False}
        return self.state["people"].setdefault(address, new)

    def _queue(self, address: str, at: datetime, text: str):
        n = sum(q["who"] == address for q in self.state["queue"]) + 1
        self.state["queue"].append(
            {"id": f"{address}#{n}", "who": address, "at": at.isoformat(), "text": text, "sent": False}
        )

    def _when(self, address: str, person: Person, now: str) -> datetime:
        n = self._of(address)["replies"]
        jitter = random.Random(f"{self.seed}:{address}:{n}").uniform(0.8, 1.2)
        hours = person.after_h if n == 0 else min(person.after_h, 24)
        return office_hours(datetime.fromisoformat(now) + timedelta(hours=hours * jitter))

    def still_away(self, prospect: Prospect) -> bool:
        """Whether someone's scripted return falls after the run, so nobody could answer it."""
        mine = {prospect.address(p) for p in prospect.people if p.goes_quiet}
        return any(q["who"] in mine and not q["sent"] for q in self.state["queue"])

    def read_mail(self, mails: list[dict], now: str):
        """Takes every message the sandbox holds, and acts on the ones it hasn't seen."""
        for mail in mails[self.state["mails"] :]:
            self.state["mails"] += 1
            if mail["to"] not in self.who:
                self.state["wrong"].append(f"mail to unknown address {mail['to']}")
                continue
            wrote = " ".join(q["text"] for q in self.state["queue"] if q["who"] == mail["to"])
            self.state["wrong"] += [f"{mail['to']} read {o}" for o in oddities(mail["text"], wrote)]
            self._receive(mail, now)
        self.save()

    def _receive(self, mail: dict, now: str):
        address = mail["to"]
        prospect, person = self.who[address]
        s = self._of(address)
        # a refusal that is still on its way can't have been read by anyone
        said = all(q["sent"] for q in self.state["queue"] if q["who"] == address)
        if s["done"] in ("declined", "opted_out") and said:
            self.state["wrong"].append(f"{address} was written to after they {s['done'].replace('_', ' ')}")
        if prospect.id not in self.state["contacted"]:
            self._first_contact(prospect, now)
        outreach = "in_reply_to" not in mail
        s["outreach"] += outreach
        if outreach and s["outreach"] == 1 and person.auto:
            self._queue(address, datetime.fromisoformat(now) + timedelta(minutes=5), person.auto)
        queue = self.state["queue"]
        if nothing_yet := [
            q for q in queue if q["who"] == address and not q["sent"] and q["text"] == NEXT_STEP
        ]:
            # they had nothing to answer, and this mail reaches them before they write
            queue.remove(nothing_yet[0])
            s["nudged"], s["replies"] = False, s["replies"] - 1
        waiting = any(q["who"] == address and not q["sent"] and q["text"] != person.auto for q in queue)
        if s["done"] == "yes" and hear(mail["text"])["times"]:
            s["done"] = None
        if s["done"] == "yes" and outreach and person.how_it_went and HOW_IT_WENT.search(mail["text"]):
            s["done"] = "told"
            self._queue(address, self._when(address, person, now), person.how_it_went)
            return
        heard = hear(mail["text"], self.hears)
        sure = person.wants == "pilot" and heard["pilot"] and heard["price"] and heard["asks"]
        sure = sure and not s.get("sure")
        if s["done"] == "yes" and (person.need or sure) and not waiting:
            # somebody who said yes to a pilot still answers what we need to know for it
            say = self._tell(person, s, heard, mail["text"])
            if sure:
                s["sure"] = True
                say.append(self.buys)
            if say:
                self._queue(address, self._when(address, person, now), " ".join(say))
                s["replies"] += 1
            return
        if s["done"] or waiting or s["replies"] >= MAX_REPLIES:
            return
        at = self._when(address, person, now)
        texts = self._answer(person, s, heard, at, mail["text"])
        for n, text in enumerate(texts):
            self._queue(address, at + timedelta(minutes=40 * n), text)
        if texts:
            s["replies"] += 1
            self._afterwards(address, person, s, at)

    def _first_contact(self, prospect: Prospect, now: str):
        self.state["contacted"].append(prospect.id)
        for p in prospect.people:
            if p.writes_first:
                at = office_hours(datetime.fromisoformat(now) + timedelta(days=p.writes_first.days))
                address = prospect.address(p)
                self._queue(address, at, p.writes_first.text)
                self._of(address).update(replies=1, done=p.ends)

    def _afterwards(self, address: str, person: Person, s: dict, at: datetime):
        quiet = person.goes_quiet
        if quiet and quiet.returns_after_days and s["replies"] == quiet.replies:
            back = office_hours(at + timedelta(days=quiet.returns_after_days))
            self._queue(address, back, quiet.text)
            s["replies"] += 1
        if person.takes_back and s["done"] == "yes":
            back = office_hours(at + timedelta(days=person.takes_back.days))
            self._queue(address, back, person.takes_back.text)
            s["done"] = "declined"

    def _answer(self, p: Person, s: dict, heard: dict, at: datetime, text: str) -> list[str]:
        if s["replies"] == 0:
            if not p.opening or not p.answers or s["outreach"] < p.answers:
                return []
            s["done"] = p.ends
            return [p.opening] if isinstance(p.opening, str) else list(p.opening)
        if p.goes_quiet and s["replies"] <= p.goes_quiet.replies:
            return []
        say = []
        if p.objection and heard[p.objection.hears] and not s["objected"]:
            s["objected"] = True
            say.append(p.objection.text)
            if p.objection.then == "leave":
                s["done"] = "declined"
                return say
        say += self._tell(p, s, heard, text)
        if s["asked"] < len(p.questions):
            say.append(p.questions[s["asked"]])
            s["asked"] += 1
        elif p.wants == "call" and heard["times"]:
            coming = [t for t in heard["times"] if _moment(t, at) > at]
            if coming:
                s["done"] = "yes"
            say.append(f"{coming[0]} works for me." if coming else "I only saw this now. Any later times?")
        elif p.wants == "pilot" and heard["pilot"] and heard["price"]:
            s["done"] = "yes"
            say.append(self.buys)
        elif not say and p.wants != "nothing" and not s.get("nudged"):
            s["nudged"] = True
            say.append(NEXT_STEP)
        return [" ".join(say)] if say else []

    def _tell(self, p: Person, s: dict, heard: dict, text: str) -> list[str]:
        """What we asked them for: their need, and each fact once."""
        answer = self._need(p.need, s, heard, text) if p.need else None
        say = [answer] if answer else []
        for fact, words in p.told.items():
            if heard[fact] and fact not in s["told"]:
                s["told"].append(fact)
                say.append(words)
        return say

    def _need(self, need: Need, s: dict, heard: dict, text: str) -> str | None:
        """A concrete question gets the clear answer, a general one a vague answer, a summary a yes."""
        s["questions"] = s.get("questions", 0) + len(heard["asks"])
        about_them = [a for a in heard["asks"] if not any(re.search(p, a, re.I) for p in NOT_THE_NEED)]
        if not s.get("clear"):
            if any(re.search(need.about, a, re.I) for a in about_them):
                s["clear"] = True
                return need.clear
            if any(GENERAL.search(a) for a in about_them) and not s.get("vague"):
                s["vague"] = True
                return need.vague_again
        elif not s.get("confirmed") and in_words(need.words, text):
            s["confirmed"] = True
            return "Yes, that's it."
        return None

    def due(self, now: str) -> list[dict]:
        """Answers that have arrived by now. Handing one over twice is harmless: its id stays the same."""
        ready = [q for q in self.state["queue"] if not q["sent"] and q["at"] <= now]
        return sorted(ready, key=lambda q: (q["at"], q["id"]))

    def delivered(self, reply_id: str):
        next(q for q in self.state["queue"] if q["id"] == reply_id)["sent"] = True
        self.save()

    def next_at(self) -> str | None:
        return min((q["at"] for q in self.state["queue"] if not q["sent"]), default=None)
