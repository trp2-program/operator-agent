"""What to find out next from a customer. Code decides, from the job's entry and what was said and sent."""

import json
from collections import Counter
from typing import NamedTuple

from operator_agent.agents.checks import MYSELF, quoted, takes_time
from operator_agent.core import memory
from operator_agent.core.store import Store
from operator_agent.registry.schemas import Job


class Next(NamedTuple):
    asks: list[str] = []
    say_back: dict[str, str] = {}
    stuck: list[str] = []


class Discovery:
    """One person's side of one case, with the message being read counted in."""

    def __init__(self, store: Store, job: Job, case, person: str):
        self.store, self.job, self.case, self.person = store, job, case, person
        items = store.items("sent", "sending", "unknown", case_id=case["id"])
        abouts = [json.loads(i["payload"]).get("about", {}) for i in items if i["person"] == person]
        self.sent = [a for a in abouts if not a.get("waits")]
        # a reminder repeats nothing we asked, so their answer is to the message before it
        self.before = ([a for a in self.sent if not a.get("template")] or [{}])[-1]

    def _kept(self, what: str, fact: str):
        rows = memory.entries(self.store, "work", self.case["id"], "current")
        return next((r for r in rows if r["key"] == f"{what} {fact}"), None)

    def _said_back(self, fact: str) -> list[dict]:
        return [a["says_back"][fact] for a in self.sent if fact in a.get("says_back", {})]

    def words(self, fact: str, reading: dict | None = None) -> str | None:
        """What this person clearly said about it, or else what a colleague did."""
        if new := (reading or {}).get("facts", {}).get(fact):
            return new
        own = self._kept(f"{self.person} on", fact)
        return own["text"] if own else json.loads(self.case["facts"]).get(fact)

    def vague(self, fact: str, reading: dict) -> str | None:
        row = self._kept("vague", fact)
        return reading.get("vague", {}).get(fact) or (row["text"] if row else None)

    def open(self) -> dict[str, str]:
        """What our last message said back to them: the fact and our sentence. A yes confirms only that."""
        return self._unanswered([self.before])

    def _offered(self) -> dict[str, str]:
        """What we said back in our last offer or since. Whoever orders says yes to that too."""
        offers = [n for n, a in enumerate(self.sent) if a.get("offers")]
        return self._unanswered(self.sent[offers[-1] :] if offers else [])

    def _unanswered(self, messages: list[dict]) -> dict[str, str]:
        found = {}
        for f in (f.id for f in self.job.facts if f.confirm):
            last = ([a["says_back"][f] for a in messages if f in a.get("says_back", {})] or [None])[-1]
            if last and last["words"] == self.words(f) and not self._kept("confirmed", f):
                found[f] = last["as"]
        return found

    def last(self, what: str):
        """What our last message to them carried."""
        return self.sent[-1].get(what) if self.sent else None

    def just_asked(self) -> list[str]:
        """What our last message to them asked for. An answer such as "I do" means nothing without it."""
        return self.before.get("asks", [])

    def sort_out(self, reading: dict, text: str) -> dict:
        """Splits what the reader found into clear, vague and confirmed."""
        reading = self._one_use(reading, text)
        facts, open_now = dict(reading["facts"]), self.open()
        vague = {f: facts.pop(f) for f in reading.get("vague", []) if f in facts}
        vague = {f: w for f, w in vague.items() if not self.words(f)}
        # they answered our question as well as they can, and only their yes to what we say back settles it
        facts |= {f: vague.pop(f) for f in list(vague) if f in self.just_asked() and self._named(f, reading)}
        yes = {f for f, q in (reading.get("confirmed") or {}).items() if q}
        if reading.get("accepted_offer"):
            open_now = self._offered() | open_now
            yes |= open_now.keys() - facts.keys()
        confirmed = {f: open_now[f] for f in yes if f in open_now}
        for f in [f.id for f in self.job.facts if f.confirm and f.id in facts]:
            if f in confirmed or quoted(facts[f], self.words(f) or ""):
                del facts[f]
        return {**reading, "facts": facts, "vague": vague, "confirmed": confirmed}

    def _named(self, fact: str, reading: dict) -> bool:
        """Whether the reader found each thing the entry asks of a clear answer, whatever its verdict."""
        said = (reading.get("clarity") or {}).get(fact) or {}
        return all(said.get(part) for part in self.job.fact(fact).clear)

    def _one_use(self, reading: dict, text: str) -> dict:
        """Words that answer our question or take a time aren't also an order, a yes or a need."""
        plain = [f.id for f in self.job.facts if not f.clear and f.id in self.just_asked()]
        answers = [reading["facts"][f] for f in plain if reading["facts"].get(f)]

        def used(words: str | None) -> bool:
            return bool(words) and any(quoted(words, a) and quoted(a, words) for a in answers)

        at, agreed = reading.get("accepted_time"), reading.get("confirmed") or {}
        judged = {f.id for f in self.job.facts if f.clear}
        # a yes to our offer doesn't say who may give it
        people = {f.id for f in self.job.facts if f.kind == "person" and f.id not in self.just_asked()}
        yes, early = reading.get("accepted_offer") or "", reading.get("asks_to_order") or ""
        # a sentence that gives another answer is that answer, and hardly ever a go-ahead too
        if any(w and quoted(w, early) for f, w in reading["facts"].items() if f not in people):
            early = ""
        facts = {
            f: w
            for f, w in reading["facts"].items()
            if f not in people or not (quoted(w, yes) or (early and quoted(early, w)))
        }
        for f in reading.get("themself", []):
            w = facts.get(f) or ""
            # nor does a sentence that already told us something else
            others = [] if f in self.just_asked() else [v for g, v in facts.items() if g != f]
            if any(quoted(w, o) or quoted(o, w) for o in (yes or early, *others)) and not MYSELF.search(w):
                facts.pop(f, None)
        return {
            **reading,
            "facts": {f: w for f, w in facts.items() if f not in judged or not used(w)},
            "confirmed": {
                f: w for f, w in agreed.items() if not used(w) and not (at and takes_time(w, at, text))
            },
            "accepted_offer": None if used(yes) else reading.get("accepted_offer"),
            "asks_to_order": early or None,
            "maybe_accepted": yes if used(yes) else None,
        }

    def confirmed(self, fact: str, reading: dict) -> str | None:
        if said := reading.get("confirmed", {}).get(fact):
            return said
        row = self._kept("confirmed", fact)
        if row and row["person"] == self.person and reading.get("facts", {}).get(fact):
            return None
        return row["text"] if row else None

    def missing(self, known: dict, reading: dict, upto: str) -> list[str]:
        """What a stage can't do without and we don't have yet, in the entry's order."""
        needs = {f for s in self.job.upto(upto) for f in s.needs}
        return [f.id for f in self.job.facts if f.id in needs and not self._have(f, known, reading)]

    def _have(self, fact, known: dict, reading: dict) -> bool:
        return bool(self.confirmed(fact.id, reading) if fact.confirm else known.get(fact.id))

    def next(self, known: dict, reading: dict, upto: str | None) -> Next:
        if upto is None:
            return Next()
        limits, must = self.job.discovery, self.missing(known, reading, upto)
        nice = {f for s in self.job.upto(upto) for f in s.asks}
        asked = Counter(f for a in self.sent for f in a.get("asks", []))
        say_back, asks = {}, []
        for f in self.job.facts:
            if f.id not in {*must, *nice} or self._have(f, known, reading):
                continue
            if f.confirm and (words := self.words(f.id, reading)):
                before = [b["words"] for b in self._said_back(f.id)]
                if before.count(words) < (limits.each if f.id in must else 1):
                    say_back[f.id] = words
            elif asked.total() < limits.questions and asked[f.id] < limits.each:
                # a question they passed over is asked again only when we can't go on without it
                if f.id in must or not asked[f.id] or f.id in reading.get("vague", {}):
                    asks.append(f.id)
        say_back = dict(list(say_back.items())[: limits.at_once])
        asks = asks[: limits.at_once - len(say_back)]
        return Next(asks, say_back, [] if asks or say_back else must)

    def record(self, reading: dict, source: str):
        """Files what is vague or confirmed. What two people want may differ, so that is no dispute."""
        store, case, how = self.store, self.case["id"], {"source": source, "person": self.person}
        for f, words in reading.get("vague", {}).items():
            memory.put(store, "work", case, f"vague {f}", words, trust="said", **how)
        for f in [f.id for f in self.job.facts if f.confirm]:
            new, sentence = reading["facts"].get(f), reading.get("confirmed", {}).get(f)
            if new:
                memory.put(store, "work", case, f"{self.person} on {f}", new, trust="said", **how)
                memory.put(store, "work", case, f"vague {f}", None, trust="said", **how)
                if not self.confirmed(f, reading):
                    memory.put(store, "work", case, f"confirmed {f}", None, trust="said", **how)
            if sentence:
                memory.put(store, "work", case, f"confirmed {f}", sentence, trust="said", **how)
