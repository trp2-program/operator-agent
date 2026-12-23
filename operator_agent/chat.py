"""The owner's plain words in, one exact command out. It runs only after the owner's yes to it."""

import argparse
import re
import shlex
from collections.abc import Callable
from contextlib import redirect_stderr
from dataclasses import dataclass
from io import StringIO

from operator_agent import learning
from operator_agent.agents import formats
from operator_agent.agents.checks import quoted
from operator_agent.agents.run import run_agent
from operator_agent.core.store import Store
from operator_agent.models.pool import NoModel
from operator_agent.registry.loader import Registry

YES = ("y", "yes")
WORDS = ("text", "note")


@dataclass
class Answer:
    say: str
    argv: list[str] | None = None


def commands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    [sub] = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    return {name: c for name, c in sub.choices.items() if name != "chat"}


def _fields(command: argparse.ArgumentParser) -> list[argparse.Action]:
    return [a for a in command._actions if a.dest != "help"]


def _catalogue(parser: argparse.ArgumentParser) -> str:
    [sub] = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    about = {a.dest: a.help for a in sub._choices_actions}
    lines = []
    for name, c in commands(parser).items():
        fields = [a.dest + (f" ({a.help})" if a.help else "") for a in _fields(c)]
        lines.append(f"{name}: {about[name]}. Fields: {', '.join(fields) or 'none'}")
    return "\n".join(lines)


def _named(store: Store, message: str) -> list:
    """The people the message may be about: their own name or id, or their company's."""
    said = set(re.findall(r"\w{3,}", message.lower()))
    rows = store.db.execute(
        "SELECT p.id, p.name, p.company, c.name AS firm FROM people p"
        " LEFT JOIN companies c ON c.run=p.run AND c.id=p.company WHERE p.run=? ORDER BY p.id",
        (store.run,),
    )
    return [
        r
        for r in rows
        if said & set(re.findall(r"\w{3,}", " ".join(str(v) for v in tuple(r)).lower())) or r["id"] in said
    ]


def _at_hand(store: Store, reg: Registry, people: list) -> str:
    lines = [f"person {p['id']}: {p['name']}, company {p['company']} ({p['firm']})" for p in people]
    for a in store.approvals(open_only=True):
        item = store.item(a["key"])
        lines.append(f"waiting for approval, id {a['id']}: {item['effect']} for {item['person'] or 'us'}")
    rules = store.db.execute("SELECT * FROM found_rules WHERE run=? AND status='active'", (store.run,))
    lines += [f"rule, id {r['id']}: {r['rule']}" for r in rules]
    lines += [f"change, id {c['id']}: {c['change']}" for job in reg.jobs for c in learning.active(store, job)]
    lines += [f"send nobody could confirm, key {i['key']}" for i in store.items("unknown")]
    lines += [f"claim, id {c}" for c in reg.claims]
    return "\n".join(lines) or "nothing"


def _ids(people: list, given: dict) -> dict:
    """The owner may say a name for our id. It counts when only one fits."""
    names = {
        "person": {(p["name"], p["id"]) for p in people},
        "company": {(p["firm"], p["company"]) for p in people},
    }
    given = dict(given)
    for field, pairs in names.items():
        said = (given.get(field) or "").strip().lower()
        if said and said not in {i.lower() for _, i in pairs}:
            fits = sorted(i for name, i in pairs if (name or "").lower() == said)
            if len(fits) > 1:
                raise ValueError(f"I know more than one {given[field]}: {', '.join(fits)}. Which one?")
            given[field] = fits[0] if fits else given[field]
    return given


def _argv(command: argparse.ArgumentParser, name: str, given: dict, message: str, hand: str) -> list[str]:
    """Raises ValueError with what is wrong, in words for the owner."""
    argv = [name]
    for field in _fields(command):
        value = given.get(field.dest)
        if field.nargs == 0:
            argv += [field.option_strings[0]] if value == "yes" else []
        elif not value:
            raise ValueError(f"I understood '{name}', but not which {field.dest} you mean.")
        elif field.dest in WORDS and (not quoted(value, message) or quoted(message, value)):
            raise ValueError(f"For '{name}' I may only use your own words. Write the {field.dest} in full.")
        elif field.dest not in WORDS and not field.choices and not _known(value, f"{hand}\n{message}"):
            raise ValueError(f"I know no {field.dest} {value!r}.")
        else:
            argv.append(value)
    return argv


def _known(value: str, where: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", where, re.I) is not None


async def propose(pool, store: Store, reg: Registry, parser: argparse.ArgumentParser, message: str) -> Answer:
    agent = next((a for a in reg.agents.values() if "command" in a.runs), None)
    if agent is None:
        return Answer("No agent is set up to read this. The commands work without one.")
    people, offers = _named(store, message), commands(parser)
    hand = _at_hand(store, reg, people)
    dests = sorted({f.dest for c in offers.values() for f in _fields(c)})
    parts = {"message": message, "commands": _catalogue(parser), "at_hand": hand}
    trigger = {"case": None, "trigger": "chat", "people": [p["id"] for p in people]}
    try:
        schema = formats.command(list(offers), dests)
        got, _ = await run_agent(pool, store, reg, agent, "command", parts, schema, trigger=trigger)
    except NoModel:
        return Answer("No model can be reached now. Every command still works without one.")
    if got["command"] is None:
        return Answer(f"I can't do that from here. I can: {', '.join(offers)}.")
    try:
        argv = _argv(offers[got["command"]], got["command"], _ids(people, got["fields"]), message, hand)
        with redirect_stderr(StringIO()):
            parser.parse_args(argv)
    except ValueError as e:
        return Answer(str(e))
    except SystemExit:
        return Answer(f"I understood '{got['command']}', but it doesn't fit: {got['fields']}")
    return Answer(shlex.join(argv), argv)


async def talk(
    pool,
    store: Store,
    load: Callable[[], Registry],
    parser: argparse.ArgumentParser,
    run: Callable[[list[str]], None],
    show: Callable[[int], bool],
    hear: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
):
    """Any answer but a plain yes drops the command and is read as something new."""
    waiting: list[str] | None = None
    while True:
        try:
            message = hear("> ").strip()
        except EOFError:
            return
        if waiting and message.lower().rstrip(".!") in YES:
            try:
                run(waiting)
            except SystemExit as e:
                say(f"Not done: {e.code}")
            waiting = None
            continue
        waiting = None
        if message.lower().rstrip(".!") in ("", "n", "no", *YES):
            continue
        if message.lower() in ("exit", "quit"):
            return
        answer = await propose(pool, store, load(), parser, message)
        waiting = answer.argv
        if waiting and waiting[0] in ("approve", "edit", "reject") and not show(int(waiting[1])):
            say(f"Nothing with id {waiting[1]} waits for you.")
            waiting = None
        elif waiting:
            say(f"This runs: {answer.say}\nRun it? (yes/no)")
        else:
            say(answer.say)
