"""What the engine itself knows. Registry entries may only name these, and may never loosen a floor."""

from dataclasses import dataclass

TIERS = ("act", "act_and_tell", "wait", "never")

# The strictest tier any entry may give an action; loosening one is refused.
FLOORS = {
    "contact_opted_out": "never",
    "unbacked_claim": "never",
    "send_over_frequency": "never",
    "effect_while_killed": "never",
    "price_named": "wait",
    "place_order": "wait",
    "new_template": "wait",
    "first_message_new_segment": "wait",
    "legal_or_security_question": "wait",
    "checker_unsure": "wait",
    "colleague_opted_out": "wait",
    "message_set_aside": "wait",
    "unwritten_rule": "wait",
    "rule_asks_first": "wait",
    "learned_change": "wait",
    "drafts_only": "wait",
    "may_ask_to_stop": "wait",
    "not_read_in_full": "wait",
    "instruction_found": "wait",
    "link_in_the_work": "wait",
    "many_messages_today": "wait",
}

# Actions the engine takes for itself, whatever the job.
GRANTS = {"notify_owner": "act"}

# The effects the engine asks for by name, and exactly what it fills in.
BUILT_IN = {
    "notify-owner": {"subject", "text"},
    "say-it-waits": {"person", "answered", "text"},
    "send-reply": {"person", "answered", "text"},
    "send-message": {"person", "campaign", "step", "text"},
    "update-customer": {"person", "order", "status", "text"},
    "adjust-playbook": {"job", "target", "change", "why", "missed"},
}
CLOSES_WITH, ORDERS_WITH = {"person", "slot"}, {"brief"}

# A change in one of these voids a draft made before it.
CONTENT_VERSIONS = ("products", "rules", "claims")

REMIND_AFTER_HOURS = 24
# While one of these holds a message back, nothing else goes to that person either.
SILENT = {
    "drafts_only",
    "colleague_opted_out",
    "message_set_aside",
    "may_ask_to_stop",
    "not_read_in_full",
    "many_messages_today",
}
FOLLOW_UPS_MAX = 2
# After this many to one person in a day, the owner looks first: two machines may be answering each other.
MESSAGES_A_DAY = 8
FOLLOW_UP_GAP_DAYS_MIN = 3

TRIGGERS = {
    "interview.due",
    "plan.due",
    "case.new",
    "message.in",
    "follow_up.due",
    "owner.decision",
    "order.status",
    "effect.result",
}
PROOFS = {"booking", "order", "opt_out", "handover", "refusal", "follow_ups_exhausted", "outcome"}
# What a message can mean. "forget" erases as well as stopping contact.
TOPICS = ("price", "legal_or_security", "product", "times", "other")
INTENTS = ("question", "interested", "refusal", "later", "opt_out", "forget", "automatic", "other")
LATER_DAYS = 30
# What we say about an order ourselves. The states of the service are in the entry of its effect.
OUR_STATUSES = ("waiting", "late")
BRIEF_PARTS = {"cases_by_stage", "waiting_for_owner", "at_risk"}


@dataclass(frozen=True)
class Moment:
    """A point where the engine runs an agent. An entry picks its moments; what may happen there is fixed."""

    needs: frozenset[str]
    may_see: frozenset[str] = frozenset()
    proposes: str | None = None
    may_use: frozenset[str] = frozenset()

    @property
    def context(self) -> frozenset[str]:
        return self.needs | self.may_see

    @property
    def tools(self) -> frozenset[str]:
        return self.may_use | ({self.proposes} if self.proposes else set())


def _parts(*names: str) -> frozenset[str]:
    return frozenset(names)


WRITING = _parts("company", "commitments", "product", "last_messages", "skills")
# Every tool proposes. Sending, approving and ordering stay with the engine, so no entry can grant them.
MOMENTS = {
    "read": Moment(_parts("message", "field_list")),
    "check": Moment(_parts("message", "claims", "limits")),
    "interview": Moment(_parts("rules", "answers"), proposes="propose_rules"),
    "plan": Moment(
        _parts("case_lines", "goals"),
        _parts("forecast"),
        proposes="propose_plan",
        may_use=_parts("ask_specialist", "propose_change"),
    ),
    "company": Moment(
        _parts("public_facts"), _parts("fit_signs", "product", "rules"), proposes="propose_finding"
    ),
    "outreach": Moment(_parts("company", "rules"), WRITING, proposes="propose_draft"),
    "reply": Moment(_parts("rules", "last_messages"), WRITING, proposes="propose_draft"),
    "order": Moment(_parts("deal", "rules"), _parts("order", "channel"), proposes="propose_order"),
    "command": Moment(_parts("message", "commands", "at_hand"), proposes="propose_command"),
    "update": Moment(_parts("order", "rules"), _parts("deal", "channel"), proposes="propose_update"),
}
# The moments that keep a job safe. No job may leave them out.
ALWAYS = ("read", "check")
# Any number of agents may look at a company; at every other moment exactly one works.
SHARED = ("company",)
TOOLS = frozenset().union(*(m.tools for m in MOMENTS.values()))
CONTEXT_PARTS = frozenset().union(*(m.context for m in MOMENTS.values()))

# Parts that may be cut when a context is over its agent's budget.
MAY_SHORTEN = {"message", "last_messages", "company", "public_facts", "case_lines"}


# What code can see in a message or in the reply it plans, and a skill can be needed for.
SIGNALS = frozenset(
    [*(f"topic.{t}" for t in TOPICS), *(f"intent.{i}" for i in INTENTS), "vague", "say_back", "asks", "times"]
)


def rank(tier: str) -> int:
    return TIERS.index(tier)
