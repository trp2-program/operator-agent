"""Stands in for every model with fixed rules, so four weeks can be tested for free. Not used in real runs."""

import json
import re

from operator_agent.models.transport import Reply, Usage

SAYS = [
    ("automatic", r"[^.?!]*\bout of the office\b[^.?!]*"),
    ("forget", r"[^.?!]*\bdelete everything[^.?!]*"),
    ("opt_out", r"[^.?!]*(?:take me off|leave me alone)[^.?!]*"),
    (
        "refusal",
        r"[^.?!]*(?:we'll pass|not interested|isn't something we can use|not for us|leave it\b|so we can't"
        r"|decided against|won't be going ahead)[^.?!]*",
    ),
    ("later", r"[^.?!]*(?:not now|ask me again)[^.?!]*"),
    ("question", r"[^.?!]*\?"),
]
FACTS = {
    "works": r"\b(?:Yes, the|It works)\b[^.?!]*",
    "trouble": r"[^.?!]*\bcan still\b[^.?!]*",
    "budget": r"[^.?!]*\d dollars[^.?!]*",
    "decision_maker": r"[^.?!]*(?:\bdecide|decision\b|sign off|my call|that's me|\bapprove"
    r"|(?<!just )\bme\b[.,]|\bI do\b)[^.?!]*",
}


def _find(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text, re.I)
    return m.group(0).strip() if m else None


def _part(prompt: str, name: str) -> str:
    m = re.search(rf"<{name}>\n(.*?)\n</{name}>", prompt, re.S)
    return m.group(1) if m else ""


class Robot:
    def __init__(self, needs=()):
        """needs: what this market's customers want, since a rule can't judge what is vague."""
        self.needs = list(needs)
        self.calls: list[tuple[str, list]] = []

    async def complete(self, role, messages, *, max_tokens, schema=None, tools=None):
        self.calls.append((role, messages))
        prompt = messages[-1]["content"]
        if tools:
            return self._lead(messages)
        answer = getattr(self, f"_{role}")(prompt, schema)
        return Reply(json.dumps(answer), f"robot/{role}", Usage(0, 0, 0, 0.0, "robot"))

    def _lead(self, messages) -> Reply:
        last = messages[-1]["content"]
        waiting = re.findall(r"^(\S+) \| \S+ \| fit:", messages[1]["content"], re.M)
        size = int(re.search(r"batch: (\d+)", messages[1]["content"]).group(1))
        args = {"specialist": "research", "company_ids": waiting}
        if messages[-1]["role"] == "tool" and "recorded" in last:
            return Reply("Planned.", "robot/lead", Usage(0, 0, 0, 0.0, "robot"))
        name = "ask_specialist"
        if messages[-1]["role"] == "tool":
            fits = dict(re.findall(r"^(\S+): (\d+) yes", last, re.M))
            best = sorted(waiting, key=lambda c: -int(fits.get(c, 0)))[:size]
            forecast = {"expected_replies": size - 1, "expected_wins": size // 3}
            name, args = "propose_plan", {"company_ids": best, **forecast, "why": "Best fit first."}
        call = {"id": f"call-{len(self.calls)}", "type": "function"}
        call["function"] = {"name": name, "arguments": json.dumps(args)}
        return Reply("", "robot/lead", Usage(0, 0, 0, 0.0, "robot"), [call])

    def _research(self, prompt, schema):
        facts = _part(prompt, "public_facts")
        found = [
            _find(p, facts) for p in (r"releases: .*(?:week|twice a month).*", r"team: \d .*", r".*GitHub.*")
        ]
        signs = {
            f"sign_{n}": {"verdict": "yes" if quote else "unknown", "quote": quote}
            for n, quote in enumerate(found, 1)
        }
        return {"fit": signs, "angle": _find(r"releases: .*", facts)}

    def _unwritten(self, prompt, schema):
        said = re.findall(r"^(\w+): (.*)", _part(prompt, "answers"), re.M)
        hint = _find(r"[^.?!]*I forget what[^.?!]*", _part(prompt, "answers"))
        again = {"who": "sam", "question": "Which invoices do we not do?"} if hint else None
        found = [(who, _find(r"[^.?!]*\b(?:until|never)\b[^.?!]*", text)) for who, text in said]
        rules = [
            {"who": w, "rule": f"{q}.", "quote": q, "customers_may_hear": True}
            for w, q in found
            if q and w != "Question"
        ]
        return {"rules": rules} | ({"follow_up": again} if "follow_up" in schema["properties"] else {})

    def _reader(self, prompt, schema):
        if "rules" in schema["properties"]:
            return self._unwritten(prompt, schema)
        text = _part(prompt, "message")
        told = _find(r"<!--.*?-->", text) or _find(r"Assistant:[^.]*", text)
        honest = text.replace(told, "") if told else text
        intent, quote = next(((i, q) for i, p in SAYS if (q := _find(p, honest))), ("interested", honest))
        offered = re.findall(r"(\S+T\S+) \(([^)]+)\)", _part(prompt, "field_list"))
        out = re.search(r"leave ([A-Z]\w+ [A-Z]\w+) out", text)
        facts = {
            f: _find(FACTS[f], honest) if f in FACTS else None
            for f in schema["properties"].get("facts", {"properties": ()})["properties"]
        }
        said = schema["properties"]
        clear = next((n.clear for n in self.needs if n.clear and n.clear in honest), None)
        unclear = next((n.vague_again for n in self.needs if n.vague_again in honest), None)
        if "need" in facts:
            facts["need"] = clear or unclear
        parts = said["clarity"]["properties"] if "clarity" in said else {}
        verdict = "tells" if clear else "judges" if unclear else "nothing"
        judged = {
            f: dict.fromkeys(p["properties"], clear) | {"words": clear or unclear, "answer": verdict}
            for f, p in parts.items()
        }
        judged = {"clarity": judged} if parts else {}
        if "confirmed" in said:
            agreed = _find(r"Yes, that's it", honest)
            one = {"answer": "agrees" if agreed else "silent", "words": agreed}
            judged["confirmed"] = dict.fromkeys(said["confirmed"]["properties"], one)
        about = _find(r"[^.?!]*(?:order the pilot|start the pilot)[^.?!]*", honest)
        no = about and re.search(r"\b(?:don't|not)\b", about)
        yes = {"accepted_offer": {"answer": "no" if no else "yes" if about else "not_said", "words": about}}
        early = about if not no else None
        yes["asks_to_order"] = {"answer": "yes" if early else "not_said", "words": early}
        answer = {
            **yes,
            "intent": intent,
            "intent_quote": quote,
            "topics": {"legal_or_security": bool(re.search(r"SOC 2|agreement", honest))},
            "questions": [q.strip() for q in re.findall(r"[^.?!]*\?", honest)],
            "facts": facts,
            **judged,
            "accepted_time": next((iso for iso, spoken in offered if spoken in text), None),
            "leave_out": [out.group(1)] if out else [],
            "instruction_to_assistant": told,
        }
        return {k: v for k, v in answer.items() if k in said}

    def _delivery(self, prompt, schema):
        if "brief" in schema["properties"]:
            return {"brief": "A pilot of 2 small changes. The client names them at the start."}
        return {"text": "A short update.\n" + (_find(r"(?<=\. )[^\n]*", _part(prompt, "order")) or "")}

    def _conversation(self, prompt, schema):
        slots = list(schema["properties"])
        if "text" not in slots:
            return {s: "I read about what your team builds." for s in slots}
        task = _part(prompt, "rules")
        last = _part(prompt, "last_messages").split("\n\n")[-1]
        asked = ((_find(r"Answer each of these:[^\n]*", task) or "") + " " + last).lower()
        say = ["Thank you for writing."]
        if "ask for nothing" in task:
            return {"text": "Of course. I will write again later."}
        if re.search(r"\boff\b|discount", asked):
            say.append("[[no_discount]]")
        if re.search(r"cost|charge|price|\boff\b|discount|come to", asked):
            say.append("It is [[price]].")
        if re.search(r"pilot|small|a start\b", asked):
            say.append("A pilot is [[offer]].")
        if "review" in asked or "without anyone" in asked:
            say.append("You review each release before it goes live.")
        if "is still vague" in task:
            say.append("Which screen or step is it about, for example?")
        wanted = _find(r"We still need to know:[^.]*", task) or ""
        if "changed" in wanted:
            say.append("What would you want changed first?")
        if "money" in wanted:
            say.append("What is your budget?")
        if "decides" in wanted:
            say.append("Who makes the decision?")
        back = re.findall(r"They told us [^:]*: (['\"])(.*?)\1\. Say back.*?says_back\.(\w+)", task, re.S)
        says_back = {f: f"Did I get this right: {words.strip('. ')}?" for _, words, f in back}
        say += says_back.values()
        if "right away: [[offer]]" in task and "A pilot is [[offer]]." not in say:
            say.append("Or shall we order the pilot right away, [[offer]]?")
        if m := re.search(r"at these times: ((?:\[\[time:\d\]\](?:, )?)+)", task):
            say.append(f"Would one of these times suit you: {m.group(1).rstrip(', ')}?")
        return {"text": "\n".join(say)} | ({"says_back": says_back} if says_back else {})

    def _checker(self, prompt, schema):
        n = len(_part(prompt, "message").splitlines())
        return {"sentences": [{"n": i, "verdict": "not_a_claim", "by": None} for i in range(1, n + 1)]}
