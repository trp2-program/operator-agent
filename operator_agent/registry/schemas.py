"""The shape of every registry entry. Unknown fields are refused."""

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


class Owner(Entry):
    id: str
    name: str
    version: int
    voice: str
    disclosure: str
    goals: list[Goal]
    allowed_hosts: list[str] = []


class Rule(Entry):
    id: str
    number: int
    topic: str
    text: str
    scope: Literal["business", "product", "agent"]
    source_quote: str
    effective_at: str
    status: Literal["proposed", "active", "replaced"]
    supersedes: str | None = None
    value: int | float | str | bool | None = None


class Evidence(Entry):
    file: str
    commit: str


class Claim(Entry):
    id: str
    text: str
    evidence: list[Evidence] = Field(min_length=1)
    measured: str
    limits: str | None = None


class Pilot(Entry):
    changes: int = Field(gt=0)
    price_cents: int = Field(ge=0)
    lead_days: int = Field(gt=0)


class Product(Entry):
    id: str
    version: int
    status: Status
    name: str
    summary: str
    price_cents: int = Field(ge=0)
    unit: str
    currency: Literal["USD"]
    pilot: Pilot | None = None
    terms: list[str] = []
    claims: list[str] = []
    channel: str
    capacity: int = Field(gt=0)
    fit_signs: list[str] = []


class Stage(Entry):
    id: str
    needs: list[str] = []
    approvals: list[str] = []
    auto: bool = False


class EndState(Entry):
    id: str
    proof: str
    final: bool = True
    reopens: bool = False


class Closing(Entry):
    """The effect a case works toward, and the stage it must have reached first."""

    effect: str
    after: str


class JobLimits(Entry):
    follow_ups: int = 2
    follow_up_gap_days: int = 3


class Ordering(Entry):
    """The effect that orders what was offered, and the stage whose approvals it needs."""

    effect: str
    stage: str
    updates: list[str] = []


class Topic(Entry):
    """One question for the owner's people. action: what a rule found this way must hold back."""

    id: str
    ask: str
    action: str | None = None


class Planning(Entry):
    """How often a job plans new cases, how many at once, and what counts as a win."""

    every_days: int = Field(gt=0)
    batch: int = Field(gt=0)
    product: str
    researched: str
    wins: list[str] = Field(min_length=1)


class Job(Entry):
    id: str
    version: int
    status: Status
    goal: str
    subject: str
    facts: list[str] = []
    fact_kinds: dict[str, Literal["amount", "person", "words"]] = {}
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
    interview: list[Topic] = []
    outreach: list[str] = []
    brief: list[str] = []

    def kind_of(self, fact: str) -> str:
        return self.fact_kinds.get(fact, "words")

    @model_validator(mode="after")
    def _kinds_are_facts(self):
        if extra := self.fact_kinds.keys() - set(self.facts):
            raise ValueError(f"fact_kinds names {', '.join(sorted(extra))}, which is not in facts")
        return self


class Agent(Entry):
    id: str
    version: int
    route: str
    does: str
    instructions: str
    tools: list[str] = []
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
