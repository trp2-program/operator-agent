"""The shape of every registry entry. Unknown fields are refused."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Tier = Literal["act", "act_and_tell", "wait", "never"]
Status = Literal["draft", "live", "paused", "retired"]


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Goal(Entry):
    id: str
    job: str
    measure: str
    target: int = Field(gt=0)
    within_days: int = Field(gt=0)


class AtOnce(Entry):
    """How much work runs side by side. One company's events always run one after the other."""

    companies: int = Field(8, gt=0, le=32)
    research: int = Field(5, gt=0, le=32)


class Owner(Entry):
    id: str
    name: str
    version: int
    voice: str
    disclosure: str
    # sent once to a person whose answer has waited a day for the owner
    waiting: str | None = None
    goals: list[Goal]
    allowed_hosts: list[str] = []
    at_once: AtOnce = AtOnce()
    # words that promise or refuse something about money; a message with one waits for the owner
    price_words: list[str] = Field(min_length=1)


class AsksFirst(Entry):
    """The owner is asked before these actions for a company whose number is below this, or isn't known."""

    actions: list[str] = Field(min_length=1)
    fact: str
    below: float

    def holds_for(self, action: str, facts: dict) -> bool:
        known = re.search(r"\d+(?:\.\d+)?", str(facts.get(self.fact) or "").replace(",", ""))
        return action in self.actions and (known is None or float(known[0]) < self.below)


class Rule(Entry):
    id: str
    number: int
    topic: str
    text: str
    scope: Literal["business", "product", "agent"]
    # the one product or agent it holds for
    applies_to: str | None = None
    source_quote: str
    effective_at: str
    status: Literal["proposed", "active", "replaced"]
    supersedes: str | None = None
    value: int | float | str | bool | None = None
    asks_first: AsksFirst | None = None
    # we follow it, and no customer hears of it
    inside: bool = False


class Evidence(Entry):
    file: str
    commit: str


class Claim(Entry):
    """A sentence about a product, true for the commit it was tested on.

    evidence: where the result can be read. depends: the product's files that could change it.
    check: a command, run in the product's folder, that prints the sentence as it reads now.
    kept_as: how the text names its version, for an old result the owner keeps as history.
    """

    id: str
    text: str
    evidence: list[Evidence] = Field(min_length=1)
    tested: str = Field(pattern=r"^[0-9a-f]{7,40}$")
    depends: list[str] = Field(min_length=1)
    measured: str
    check: list[str] = []
    kept_as: str | None = Field(None, min_length=4)
    limits: str | None = None

    @model_validator(mode="after")
    def _names_its_version(self):
        if self.kept_as and self.kept_as not in self.text:
            raise ValueError(f"kept as history, so the text must say '{self.kept_as}'")
        return self


class Offer(Entry):
    """A small first order: what it is called, how much of what, and what the customer brings."""

    name: str
    quantity: int = Field(gt=0)
    item: str
    price_cents: int = Field(ge=0)
    lead_days: int = Field(gt=0)
    starts: str = ""


class Product(Entry):
    id: str
    version: int
    status: Status
    name: str
    summary: str
    price_cents: int = Field(ge=0)
    unit: str
    currency: Literal["USD"]
    offer: Offer | None = None
    # fixed sentences a writer may only use whole, as a placeholder
    says: dict[str, str] = {}
    terms: list[str] = []
    does_not: list[str] = []
    claims: list[str] = []
    repo: str | None = None
    # where a reader finds the evidence files
    home: str | None = Field(None, pattern=r"^https://")
    channel: str
    capacity: int = Field(gt=0)
    fit_signs: list[str] = []

    @property
    def conditions(self) -> list[str]:
        """What a buyer has to know besides the price: how we work, and what they don't get."""
        return [*self.terms, *self.does_not]

    def deal(self) -> dict:
        """What a customer says yes to when they accept the offer."""
        if not (o := self.offer):
            return {}
        what = {"name": o.name, "quantity": o.quantity, "item": o.item}
        return what | {"price_cents": o.price_cents, "currency": self.currency}


class Stage(Entry):
    id: str
    needs: list[str] = []
    asks: list[str] = []
    approvals: list[str] = []
    auto: bool = False


class EndState(Entry):
    id: str
    proof: str
    final: bool = True
    reopens: bool = False
    # facts that end the case as soon as the customer has given them all
    needs: list[str] = []


class FollowOn(Entry):
    """What happens by itself after an event of the case: an effect, or a case for another job."""

    after: str
    effect: str | None = None
    opens: str | None = None
    days: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _one(self):
        if bool(self.effect) == bool(self.opens):
            raise ValueError("name an effect or a job to open, not both")
        return self


class Closing(Entry):
    """The effect a case works toward, the stage it must have reached first, and what we call it."""

    effect: str
    after: str
    what: str
    # whether we pick the time ourselves when they ask for it and name none
    on_request: bool = False


class JobLimits(Entry):
    follow_ups: int = 2
    follow_up_gap_days: int = 3


class Ordering(Entry):
    """The effect that orders what was offered, the stage whose approvals it needs, and what each
    status means in words the customer and the checker can rely on."""

    effect: str
    stage: str
    updates: list[str] = []
    says: dict[str, str]


class Fact(Entry):
    """Something to find out. kind: how two people's answers are compared.

    clear: what follows from a clear answer, each with what it means; an answer that leaves one open is vague.
    ask: how to ask for it. narrow: what to ask when the answer was vague.
    confirm: it counts only after we said it back and they agreed.
    """

    id: str
    means: str
    kind: Literal["amount", "money", "person", "words"] = "words"
    clear: dict[str, str] = {}
    ask: str | None = None
    narrow: str = (
        "Ask one concrete question about it that they can answer in a few words, such as which of two"
        " likely meanings is right"
    )
    confirm: bool = False


class Asking(Entry):
    """How much we ask one person: at once in a message, for each fact, and in all."""

    at_once: int = Field(2, ge=1, le=2)
    each: int = Field(3, ge=1, le=4)
    questions: int = Field(8, ge=1, le=12)


class Topic(Entry):
    """One question for the owner's people. action: what a rule found this way must hold back."""

    id: str
    ask: str
    action: str | None = None


class Planning(Entry):
    """How often a job plans new cases, how many at once, for which kind of company, and what is a win."""

    every_days: int = Field(gt=0)
    batch: int = Field(gt=0)
    product: str
    segments: list[str] = Field(min_length=1)
    researched: str
    wins: list[str] = Field(min_length=1)


class Job(Entry):
    id: str
    version: int
    status: Status
    goal: str
    subject: str
    facts: list[Fact] = []
    discovery: Asking = Asking()
    triggers: list[str] = Field(min_length=1)
    stages: list[Stage] = Field(min_length=1)
    end_states: list[EndState] = Field(min_length=1)
    agents: list[str] = Field(min_length=1)
    skills: list[str] = []
    permissions: dict[str, Tier] = {}
    limits: JobLimits = JobLimits()
    moves: dict[str, str] = {}
    closing: Closing | None = None
    planning: Planning | None = None
    ordering: Ordering | None = None
    follow_on: list[FollowOn] = []
    interview: list[Topic] = []
    outreach: list[str] = []
    brief: list[str] = []

    def fact(self, fact_id: str) -> Fact:
        return next(f for f in self.facts if f.id == fact_id)

    def upto(self, stage_id: str) -> list[Stage]:
        return self.stages[: [s.id for s in self.stages].index(stage_id) + 1]

    def signs(self, stage_id: str) -> str | None:
        """The fact that says who at the customer must approve this stage."""
        stage = next(s for s in self.stages if s.id == stage_id)
        return next((a for a in stage.approvals if a != "owner"), None)


class Skill(Entry):
    """Advice for one kind of message. when: the signals that call for the full text."""

    name: str
    description: str = Field(max_length=160)
    when: list[str] = Field(min_length=1)
    text: str = Field(min_length=1, max_length=1200)


class Finding(Entry):
    """One thing a specialist returns about a company.

    marks: a verdict on each numbered sign, kept as a count. choice: one of the options.
    quote: words copied from the company's public facts, dropped when they aren't in there.
    There is no free text, because a finding travels on to the lead and the writers.
    """

    kind: Literal["marks", "choice", "quote"]
    means: str
    options: list[str] = []
    lead_sees: bool = False
    writer_sees: bool = False

    @model_validator(mode="after")
    def _has_options(self):
        if (self.kind == "quote") == bool(self.options):
            raise ValueError("marks and choice need options, and a quote has none")
        return self


class Agent(Entry):
    id: str
    version: int
    route: str
    does: str
    runs: list[str] = Field(min_length=1)
    instructions: str
    tools: list[str] = []
    returns: dict[str, Finding] = {}
    context: list[str] = Field(min_length=1)
    max_output_tokens: int = Field(gt=0)
    context_tokens: int = Field(gt=0)


class Template(Entry):
    id: str
    version: int
    job: str
    step: str
    segment: str
    status: Literal["draft", "approved", "retired"]
    guide: dict[str, str] = {}
    text: str


class Param(Entry):
    type: Literal["string", "text", "integer"]


class EffectLimits(Entry):
    per_case: int | None = Field(default=None, gt=0)


class Emits(Entry):
    ok: str
    failed: str
    unknown: str


class Effect(Entry):
    id: str
    version: int
    summary: str
    action: str
    contact: Literal["none", "outreach", "reply", "update"] = "none"
    params: dict[str, Param] = {}
    derived: dict[str, str] = {}
    connector: str
    operation: str
    host: str | None = None
    request: dict[str, str]
    key: list[str] = Field(min_length=1)
    confirm: str | None = None
    tier: Tier
    approves: str | None = None
    limits: EffectLimits = EffectLimits()
    undo: str
    emits: Emits
    # what the service calls the states of an order, and whether each one ends it
    states: dict[str, Literal["open", "done", "failed"]] = {}
    # the eval cases that prove it, and the round in which they passed; without one it only runs dry
    cases: list[str] = []
    passed: str | None = None
