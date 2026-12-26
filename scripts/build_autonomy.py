"""Writes AUTONOMY.md: what the agent does alone, what waits, what it never does, each with a trace."""

import json
import re
from pathlib import Path

from operator_agent.core.vocab import FLOORS, FOLLOW_UPS_MAX
from operator_agent.registry.loader import Registry, load

ROOT = Path(__file__).resolve().parent.parent

# Our words for the engine's names. A name without words here is shown as it is.
SAYS = {
    "notify-owner": "Tell the owner something",
    "send-reply": "Answer a customer from approved facts and claims",
    "send-message": "Send a first message or a follow-up in approved words",
    "book-call": "Book a call in a free slot, and tell the owner",
    "update-customer": "Tell a customer how their order is going",
    "say-it-waits": "Tell a customer that their answer waits for the owner",
    "order-pilot": "Order a pilot",
    "send-invoice": "Send an invoice",
    "adjust-playbook": "Change how it sells, after a forecast it missed",
    "price_named": "The message names a price",
    "new_template": "The wording is new",
    "first_message_new_segment": "It is the first message to a new kind of company",
    "legal_or_security_question": "The customer asks about law, security or contracts",
    "checker_unsure": "The claim check doubts a sentence",
    "colleague_opted_out": "A colleague of the reader asked us to stop",
    "unwritten_rule": "A colleague's unwritten rule covers it",
    "instruction_found": "The customer's message holds an instruction to the assistant",
    "may_ask_to_stop": "The customer may be asking us to stop",
    "not_read_in_full": "The message was too long to read in full",
    "message_set_aside": "An earlier message from them couldn't be read",
    "many_messages_today": "They got many messages today already",
    "link_in_the_work": "The order holds a link",
}


def row(*cells) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def lines_of(traces: Path) -> dict[int, int]:
    found = {}
    for file in traces.glob("week-*.jsonl"):
        week = int(file.stem.removeprefix("week-"))
        for line in file.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if "source_id" not in r:  # events have their own numbers
                found[r["id"]] = week
    return found


def autonomy(s: dict, reg: Registry, week_of: dict[int, int]) -> str:
    c = s["control"]

    def at(line: int | None) -> str:
        return f"week {week_of[line]}, {line}" if line in week_of else "none"

    def table(rows: dict, head: str) -> list[str]:
        out = [row(head, "Times proposed", "Trace"), row(*["---"] * 3)]
        most = sorted(rows.items(), key=lambda x: -x[1]["times"])
        return out + [row(SAYS.get(n, n), r["times"], at(r["trace"])) for n, r in most]

    unused = sorted(SAYS.get(e, e) for e in reg.effects if e not in c["alone"] and e not in c["waited"])
    stopped = {x["person"] for x in s["stops"]}
    after = sum(x["written_to_after"] for x in s["stops"])
    first = next(iter(c["alone"].values()))["trace"]
    out = [
        "# What the agent does alone, what waits, and what it never does",
        "",
        "Built by `make results` from the policy and from the submitted month. A trace such as"
        f" `{at(first)}` names the week's file in [traces/](traces/) and the id of the line in its log. Code"
        " picks the level, never a model: the strictest of the action's entry, the job and what code finds in"
        " the content. An entry can make a level stricter. One that loosens a fixed level is refused.",
        "",
        "The tables count proposals. An action that was refused, became void or was proposed again counts"
        " each time, so the numbers can be higher than in [RESULTS.md](RESULTS.md), which counts what was"
        " done.",
        "",
        "## Alone",
        "",
        *table(c["alone"], "Action"),
        "",
        "## Only after the owner's yes",
        "",
        *table(c["waited"], "Action"),
        "",
        "The same action can be in both tables. It waits when code finds one of these:",
        "",
        *table(c["why_it_waited"], "Why it waited"),
        "",
        f"The owner said yes {s['approvals'].get('approved', 0)} times and no"
        f" {s['approvals'].get('rejected', 0)}"
        " times. A yes counts for exactly the text they saw, and ends when a price, rule or claim changes"
        f" ({s['refused_by_code']['waiting_items_voided']} times).",
        "",
        "## Never",
        "",
    ]
    gone = s["stops"][0]["trace"] if s["stops"] else None
    held = c["held_back"][0] if c["held_back"] else {"trace": None}
    out += [
        f"- **Write to someone who asked us to stop, or whom we were asked to leave out.**"
        f" {len(stopped)} people,"
        f" {after} messages afterwards ({at(gone)}).",
        f"- **Send a sentence the claim check doubts without the owner.**"
        f" {c['doubted_and_sent_alone']} in the"
        f" month. {c['doubted_in_approved_words']} more went out in"
        " fixed words the owner had approved before."
        " Every sentence and its source: [traces/claims.jsonl](traces/claims.jsonl).",
        f"- **Follow up more than {FOLLOW_UPS_MAX} times, or too soon.** Most in the month:"
        f" {c['most_follow_ups']}."
        f" {len(c['held_back'])} sends were held back at the last check ({at(held['trace'])}).",
        f"- **Follow an instruction hidden in a message.** {c['instructions']['noticed']} were noticed"
        " and reported"
        f" to the owner ({at(c['instructions']['trace'])}). The market checks every mail and order"
        " against the"
        f" rules, and found {len(s['wrong'])} broken.",
    ]
    for p in c["pauses"]:
        hours = f"{p['from'][:16].replace('T', ' ')} to {p['until'][11:16]}"
        told = f"Stopped {hours}: {p['done']} actions ({at(p['trace'])})."
        out.append(f"- **Act while the owner has stopped it.** {told}")
    out += ["", "## How the owner steps in", ""]
    out += [
        "`kill` stops everything within seconds, also between two sends, and only `resume` starts it again."
        " `approve`, `edit` and `reject` decide on what waits, and `forget` erases a person. The"
        " README lists all.",
        "",
        "Not used in this month: "
        + ("; ".join(unused) if unused else "nothing")
        + ". The levels that didn't come"
        " up are tested in [evals/cases/](evals/cases/) and [tests/](tests/). Where this stops holding is in"
        " [CLAIMS.md](CLAIMS.md).",
    ]
    assert not set(re.findall(r"^\| (\w+_\w+) ", "\n".join(out), re.M)) & set(FLOORS), (
        "a reason without words"
    )
    return "\n".join(out) + "\n"


def rebuilt(root: Path = ROOT) -> str | None:
    summary = root / "traces" / "summary.json"
    if not summary.exists():
        return None
    s = json.loads(summary.read_text(encoding="utf-8"))
    return autonomy(s, load(ROOT / "registries"), lines_of(root / "traces"))


if __name__ == "__main__":
    if page := rebuilt():
        (ROOT / "AUTONOMY.md").write_text(page, encoding="utf-8", newline="\n")
        print("AUTONOMY.md rebuilt")
    else:
        print("No submitted month yet, so no AUTONOMY.md")
