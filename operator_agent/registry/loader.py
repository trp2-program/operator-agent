"""Loads the registry files, checks every cross-reference and refuses conflicts and loosened rules."""

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError

from operator_agent.connectors.base import CATALOG
from operator_agent.core import vocab
from operator_agent.registry.schemas import Agent, Claim, Effect, Job, Owner, Product, Rule, Skill, Template

FAST = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
SKILL_KEYS = {"name", "description", "when"}
SLOT = re.compile(r"\{([^{}]+)\}")
CONTEXT_SLOTS = {"run", "job", "case", "key"}
LOOKUP = re.compile(r"(case|deal|product|person|owner|company)(\.[a-z_]+){1,2}")
SECRET = re.compile(
    r"sk-[\w-]{8,}|gh[pousr]_\w{20,}|AKIA\w{12,}|(?i:bearer)\s+\S{8,}|eyJ[\w-]{10,}|[A-Za-z0-9+/_]{40,}"
)


class RegistryError(Exception):
    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__("; ".join(reasons))


@dataclass(frozen=True)
class Registry:
    owner: Owner
    rules: dict[str, Rule]
    claims: dict[str, Claim]
    products: dict[str, Product]
    agents: dict[str, Agent]
    jobs: dict[str, Job]
    templates: dict[str, Template]
    effects: dict[str, Effect]
    skills: dict[str, Skill]
    # the newest version of every product, also one that is no longer sold: its orders still run
    known: dict[str, Product] = field(default_factory=dict)
    versions: dict[str, str] = field(default_factory=dict)
    stale: dict[str, str] = field(default_factory=dict)

    def agent_at(self, job: Job, moment: str) -> Agent:
        return next(self.agents[a] for a in job.agents if moment in self.agents[a].runs)

    def specialists(self, job: Job) -> dict[str, Agent]:
        """The agents the lead can send to a company."""
        return {a: self.agents[a] for a in job.agents if "company" in self.agents[a].runs}

    def active_rules(self) -> dict[str, Rule]:
        return {r.topic: r for r in self.rules.values() if r.status == "active"}


def _read(root: Path, name: str, reasons) -> dict | None:
    """A file with a typing error is refused like any wrong entry, so it can't stop the engine."""
    try:
        data = yaml.load((root / name).read_text(encoding="utf-8"), Loader=FAST)
    except (OSError, ValueError, yaml.YAMLError) as e:
        reasons.append(f"{name}: can't be read: {' '.join(str(e).split())}")
        return None
    if data is not None and not isinstance(data, dict):
        reasons.append(f"{name}: must hold named fields")
        return None
    return data or {}


def _parse(model: type[BaseModel], data, where: str, reasons: list[str]):
    try:
        return model.model_validate(data)
    except ValidationError as e:
        for err in e.errors():
            loc = ".".join(str(p) for p in err["loc"])
            reasons.append(f"{where}: {loc}: {err['msg']}")
        return None


def _many(root: Path, folder: str, model, reasons) -> list:
    out = []
    for path in sorted((root / folder).glob("*.yaml")):
        name = f"{folder}/{path.name}"
        data = _read(root, name, reasons)
        if data is not None and (entry := _parse(model, data, name, reasons)):
            out.append(entry)
    return out


def _list(root: Path, name: str, key: str, model, reasons) -> list:
    rows = (_read(root, name, reasons) or {}).get(key) or []
    if not isinstance(rows, list):
        reasons.append(f"{name}: {key} must be a list")
        return []
    return [e for i, d in enumerate(rows) if (e := _parse(model, d, f"{name}[{i}]", reasons))]


def _dupes(ids, what: str, reasons):
    for i, n in Counter(ids).items():
        if n > 1:
            reasons.append(f"{what} {i} appears {n} times")


def _skills(root: Path, reasons) -> dict[str, Skill]:
    skills = {}
    for path in sorted(root.glob("*/SKILL.md")):
        try:
            _, head, text = [*path.read_text(encoding="utf-8").split("---\n", 2), "", ""][:3]
            head = yaml.safe_load(head)
        except (OSError, ValueError, yaml.YAMLError) as e:
            reasons.append(f"skill {path.parent.name}: can't be read: {' '.join(str(e).split())}")
            continue
        if not isinstance(head, dict) or not {"name", "description"} <= head.keys():
            reasons.append(f"skill {path.parent.name}: needs a name and a description")
            continue
        if extra := head.keys() - SKILL_KEYS:
            reasons.append(f"skill {path.parent.name}: a skill holds advice only, refused {sorted(extra)}")
            continue
        where = f"skill {path.parent.name}"
        if skill := _parse(Skill, {**head, "text": text.strip()}, where, reasons):
            if skill.name != path.parent.name:
                reasons.append(f"{where}: its folder must have its name, {skill.name}")
            if unknown := set(skill.when) - vocab.SIGNALS:
                reasons.append(f"{where}: needed for unknown {', '.join(sorted(unknown))}")
            skills[path.parent.name] = skill
    return skills


def _check_rules(rules: list[Rule], reasons):
    by_id = {r.id: r for r in rules}
    _dupes([r.id for r in rules], "rule", reasons)
    for r in rules:
        if r.supersedes and (old := by_id.get(r.supersedes)) is None:
            reasons.append(f"rule {r.id} replaces unknown rule {r.supersedes}")
        elif r.supersedes and r.status == "active" and old.status != "replaced":
            reasons.append(f"rule {r.id} replaces {old.id}, which must be marked replaced first")
    active = [r for r in rules if r.status == "active"]
    for topic, n in Counter(r.topic for r in active).items():
        if n > 1:
            ids = ", ".join(r.id for r in active if r.topic == topic)
            reasons.append(f"rules {ids} are all active for {topic}; replace the older one first")


def _check_scopes(rules: list[Rule], known: dict[str, set[str]], reasons):
    """A rule for one product or one agent names it, so nobody has to guess what it covers."""
    for r in rules:
        if r.scope == "business" and r.applies_to:
            reasons.append(
                f"rule {r.id} holds for the whole business, so it can't be for {r.applies_to} only"
            )
        elif r.scope != "business" and r.applies_to not in known[r.scope]:
            reasons.append(f"rule {r.id} is for one {r.scope}, and {r.applies_to} isn't one we have")


def _check_products(products: list[Product], claims: dict, reasons) -> dict[str, Product]:
    live = [p for p in products if p.status == "live"]
    for pid, n in Counter(p.id for p in live).items():
        if n > 1:
            reasons.append(f"product {pid} has {n} live versions with their own prices; retire the older one")
    _dupes([(p.id, p.version) for p in products], "product version", reasons)
    for p in products:
        for c in p.claims:
            if c not in claims:
                reasons.append(f"product {p.id}: unknown claim {c}")
    return {p.id: p for p in live}


def _check_agents(agents: list[Agent], routes: set[str] | None, reasons):
    _dupes([a.id for a in agents], "agent", reasons)
    for a in agents:
        if routes is not None and a.route not in routes:
            reasons.append(f"agent {a.id}: unknown model route {a.route}")
        for r in set(a.runs) - vocab.MOMENTS.keys():
            reasons.append(f"agent {a.id}: runs at unknown moment {r}")
        for t in set(a.tools) - vocab.TOOLS:
            reasons.append(
                f"agent {a.id}: unknown tool {t}; agents only propose, they send or approve nothing"
            )
        for c in set(a.context) - vocab.CONTEXT_PARTS:
            reasons.append(f"agent {a.id}: unknown context part {c}")
        _check_moments(a, [vocab.MOMENTS[r] for r in a.runs if r in vocab.MOMENTS], reasons)


def _check_moments(a: Agent, moments: list, reasons):
    where = f"agent {a.id}"
    allowed = frozenset().union(*(m.tools for m in moments))
    if extra := (set(a.tools) & vocab.TOOLS) - allowed:
        reasons.append(f"{where}: may not use {', '.join(sorted(extra))} at the moments it runs")
    if missing := {m.proposes for m in moments if m.proposes} - set(a.tools):
        reasons.append(f"{where}: can't do its work without {', '.join(sorted(missing))}")
    seen = frozenset().union(*(m.context for m in moments))
    if extra := (set(a.context) & vocab.CONTEXT_PARTS) - seen:
        reasons.append(f"{where}: may not see {', '.join(sorted(extra))} at the moments it runs")
    if missing := frozenset().union(*(m.needs for m in moments)) - set(a.context):
        reasons.append(f"{where}: must see {', '.join(sorted(missing))}")
    if ("company" in a.runs) != bool(a.returns):
        reasons.append(f"{where}: an agent that looks at companies, and no other, says what it returns")
    if any(f.kind == "marks" for f in a.returns.values()) and "fit_signs" not in a.context:
        reasons.append(f"{where}: marks each sign, so it must see fit_signs")


def _check_team(job: Job, agents: dict[str, Agent], reasons):
    """Every moment of the job has exactly one agent, and reading and checking can't be left out."""
    where = f"job {job.id}"
    needed = {*vocab.ALWAYS}
    needed |= {"reply"} if "message.in" in job.triggers else set()
    needed |= {"interview"} if job.interview else set()
    needed |= {"plan"} if job.planning else set()
    needed |= {"outreach"} if job.outreach else set()
    needed |= {"order", "update"} if job.ordering else set()
    team = [agents[a] for a in job.agents if a in agents]
    for moment in vocab.MOMENTS:
        who = [a.id for a in team if moment in a.runs]
        if moment in needed and not who:
            reasons.append(f"{where}: no agent for {moment}")
        if len(who) > 1 and moment not in vocab.SHARED:
            reasons.append(f"{where}: {' and '.join(who)} both run at {moment}")
    _dupes([f for a in team for f in a.returns], f"{where}: finding", reasons)


def _check_job(job: Job, agents: dict, skills: dict, reasons):
    where = f"job {job.id}"
    stage_ids = [s.id for s in job.stages]
    _dupes(stage_ids, f"{where}: stage", reasons)
    _dupes([e.id for e in job.end_states], f"{where}: end state", reasons)
    for t in set(job.triggers) - vocab.TRIGGERS:
        reasons.append(f"{where}: unknown trigger {t}")
    for a in set(job.agents) - agents.keys():
        reasons.append(f"{where}: unknown agent {a}")
    _check_team(job, agents, reasons)
    for s in set(job.skills) - skills.keys():
        reasons.append(f"{where}: unknown skill {s}")
    facts = {f.id: f for f in job.facts}
    _dupes([f.id for f in job.facts], f"{where}: fact", reasons)
    people = {f.id for f in job.facts if f.kind == "person"}
    for stage in job.stages:
        for f in set(stage.needs) - facts.keys():
            reasons.append(f"{where}: stage {stage.id} needs unknown fact {f}")
        for f in set(stage.asks) - facts.keys():
            reasons.append(f"{where}: stage {stage.id} asks for unknown fact {f}")
        for a in set(stage.approvals) - people - {"owner"}:
            reasons.append(f"{where}: stage {stage.id} needs approval from unknown {a}")
    for end in job.end_states:
        if end.proof not in vocab.PROOFS:
            reasons.append(f"{where}: end state {end.id} has unknown proof {end.proof}")
        for f in set(end.needs) - facts.keys():
            reasons.append(f"{where}: end state {end.id} needs unknown fact {f}")
        if end.needs and end.proof not in ("outcome", "handover"):
            reasons.append(f"{where}: end state {end.id} can't be proven by facts")
        if not end.final and end.id not in stage_ids:
            reasons.append(f"{where}: end state {end.id} can continue, so it must also be a stage")
    for action, tier in job.permissions.items():
        floor = vocab.FLOORS.get(action)
        if floor and vocab.rank(tier) < vocab.rank(floor):
            reasons.append(f"{where}: may not loosen {action} from {floor} to {tier}")
    if job.limits.follow_ups > vocab.FOLLOW_UPS_MAX:
        reasons.append(f"{where}: at most {vocab.FOLLOW_UPS_MAX} follow-ups, not {job.limits.follow_ups}")
    if job.limits.follow_up_gap_days < vocab.FOLLOW_UP_GAP_DAYS_MIN:
        reasons.append(f"{where}: follow-ups at least {vocab.FOLLOW_UP_GAP_DAYS_MIN} days apart")


def _approvals(job: Job, stage_id: str) -> list[str]:
    return next(s.approvals for s in job.stages if s.id == stage_id)


def _check_flow(job: Job, jobs: set[str], effects: dict[str, Effect], templates: set[str], reasons):
    where = f"job {job.id}"
    stages = {s.id for s in job.stages}
    events = {getattr(e.emits, k) for e in effects.values() for k in ("ok", "failed", "unknown")}
    events |= vocab.TRIGGERS | {f"intent.{i}" for i in vocab.INTENTS}
    events |= {f"order.{s}" for e in effects.values() if e.states for s in (*e.states, *vocab.OUR_STATUSES)}
    for event, to in job.moves.items():
        if event not in events:
            reasons.append(f"{where}: moves on unknown event {event}")
        if to not in stages | {e.id for e in job.end_states}:
            reasons.append(f"{where}: moves to unknown stage {to}")
    for f in job.follow_on:
        if f.after not in events:
            reasons.append(f"{where}: follows on unknown event {f.after}")
        if f.effect and (f.effect not in effects or effects[f.effect].params.keys() - {"person"}):
            reasons.append(f"{where}: {f.effect} can't follow, code fills only the person")
        if f.opens and (f.opens not in jobs or f.opens == job.id):
            reasons.append(f"{where}: can't open a case for {f.opens}")
    if extra := set(job.brief) - vocab.BRIEF_PARTS:
        reasons.append(f"{where}: the brief has no part {', '.join(sorted(extra))}")
    actions = {e.action for e in effects.values()}
    for topic in job.interview:
        if topic.action and topic.action not in actions:
            reasons.append(f"{where}: interview topic {topic.id} is about unknown action {topic.action}")
    if job.closing and job.closing.effect not in effects:
        reasons.append(f"{where}: closes with unknown effect {job.closing.effect}")
    if job.ordering:
        effect = effects.get(job.ordering.effect)
        if effect is None or effect.approves != job.ordering.stage or job.ordering.stage not in stages:
            reasons.append(f"{where}: {job.ordering.effect} must approve the stage {job.ordering.stage}")
        elif not job.signs(job.ordering.stage) or "owner" not in _approvals(job, job.ordering.stage):
            reasons.append(f"{where}: an order needs a yes from someone at the customer and from the owner")
        if effect and effect.action != "place_order":
            reasons.append(f"{where}: it orders with {effect.id}, which is not a place_order")
        for term in ("quantity", "price_cents") if effect else ():
            if f"deal.{term}" not in effect.derived.values():
                reasons.append(f"effect {effect.id}: an order must take {term} from the deal")
        states = effect.states if effect else {}
        said = set(job.ordering.updates) | job.ordering.says.keys()
        if extra := said - states.keys() - set(vocab.OUR_STATUSES):
            reasons.append(f"{where}: updates on unknown status {', '.join(sorted(extra))}")
        owner_hears = {"late", *(s for s, means in states.items() if means == "failed")}
        if silent := owner_hears.union(job.ordering.updates) - job.ordering.says.keys():
            reasons.append(f"{where}: no words for status {', '.join(sorted(silent))}")
    if job.closing and job.closing.after not in stages:
        reasons.append(f"{where}: closes after unknown stage {job.closing.after}")
    for t in set(job.outreach) - templates:
        reasons.append(f"{where}: unknown template {t}")
    if len(job.outreach) > job.limits.follow_ups + 1:
        reasons.append(f"{where}: more outreach templates than it may send")


def _check_built_in(jobs: list[Job], effects: dict[str, Effect], reasons):
    """The engine asks for some effects itself, so they must be there and take what it fills in."""
    needed = dict(vocab.BUILT_IN)
    if not any("message.in" in j.triggers for j in jobs):
        needed = {k: v for k, v in needed.items() if k not in ("send-reply", "say-it-waits")}
    if not any(j.outreach for j in jobs):
        needed.pop("send-message")
    if not any(j.ordering for j in jobs):
        needed.pop("update-customer")
    if not any(j.planning for j in jobs):
        needed.pop("adjust-playbook")
    needed |= {j.closing.effect: vocab.CLOSES_WITH for j in jobs if j.closing}
    needed |= {j.ordering.effect: vocab.ORDERS_WITH for j in jobs if j.ordering}
    for name, fills in needed.items():
        if name not in effects:
            reasons.append(f"effect {name} is missing, and the engine needs it")
        elif effects[name].params.keys() != fills:
            reasons.append(f"effect {name}: the engine fills {', '.join(sorted(fills))}, and nothing else")


def _check_states(e: Effect, reasons):
    where, ends = f"effect {e.id}", {"done", "failed"}
    if not e.states and e.action == "place_order":
        reasons.append(f"{where}: an order must list the states its service has")
    elif e.states and e.action != "place_order":
        reasons.append(f"{where}: only an order has states")
    for means in sorted(ends - set(e.states.values())) if e.states else ():
        reasons.append(f"{where}: no state that means it {'is done' if means == 'done' else 'failed'}")
    for own in sorted(e.states.keys() & set(vocab.OUR_STATUSES)):
        reasons.append(f"{where}: {own} is a status of our own, so the service's needs another name")


def _check_effect(e: Effect, allowed_hosts: list[str], reasons):
    where = f"effect {e.id}"
    _check_states(e, reasons)
    op = CATALOG.get(e.connector, {}).get(e.operation)
    if e.connector not in CATALOG:
        reasons.append(f"{where}: unknown connector {e.connector}")
    elif op is None:
        reasons.append(f"{where}: {e.connector} has no operation {e.operation}")
    else:
        if e.confirm and e.confirm != op.read_back:
            reasons.append(f"{where}: {e.connector} can't read back with {e.confirm}")
        if e.undo != "none" and e.undo not in CATALOG[e.connector]:
            reasons.append(f"{where}: {e.connector} has no operation {e.undo} to undo it")
        if op.needs_host and not e.host:
            reasons.append(f"{where}: {e.operation} needs a host")
    if e.host and e.host not in allowed_hosts:
        reasons.append(f"{where}: host {e.host} is not on the allowlist")
    if any(SECRET.search(s) for s in _strings(e.model_dump())):
        reasons.append(f"{where}: holds what looks like a secret")
    for name in e.params.keys() & e.derived.keys():
        reasons.append(f"{where}: {name} is both a parameter and derived")
    for path in e.derived.values():
        if not LOOKUP.fullmatch(path):
            reasons.append(f"{where}: {path} is not a fixed lookup")
        if path.startswith("product.offer."):
            reasons.append(f"{where}: takes {path} from the product entry; what they agreed to is in deal.*")
    writes_to_person = any(p.startswith("person.") for p in e.derived.values())
    if writes_to_person and e.contact == "none" and e.connector == "mail":
        reasons.append(f"{where}: writes to a person, so it must say what kind of contact it is")
    if e.contact != "none":
        if "person" not in e.params:
            reasons.append(f"{where}: a contact needs a person")
        shown = {n for n, p in e.derived.items() if p == "owner.disclosure"}
        if not any(f"{{{n}}}" in v for n in shown for v in e.request.values()):
            reasons.append(f"{where}: a message must carry owner.disclosure")
    known = e.params.keys() | e.derived.keys() | CONTEXT_SLOTS
    for name in set(e.key) - (known - {"key"}):
        reasons.append(f"{where}: unknown key field {name}")
    for name in {s for v in e.request.values() for s in SLOT.findall(v)} - known:
        reasons.append(f"{where}: unknown slot {name}")
    floor = vocab.FLOORS.get(e.action)
    if floor and vocab.rank(e.tier) < vocab.rank(floor):
        reasons.append(f"{where}: may not loosen {e.action} from {floor} to {e.tier}")


def _strings(value) -> list[str]:
    if isinstance(value, dict):
        return [s for kv in value.items() for v in kv for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return [value] if isinstance(value, str) else []


def versions_of(entries) -> str:
    blob = json.dumps([e.model_dump(mode="json") for e in entries], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def load(root: Path, *, routes: set[str] | None = None) -> Registry:
    reasons: list[str] = []
    owner = _read(root, "owner.yaml", reasons)
    owner = None if owner is None else _parse(Owner, owner, "owner.yaml", reasons)
    rules = _list(root, "rules.yaml", "rules", Rule, reasons)
    claims_l = _list(root, "claims.yaml", "claims", Claim, reasons)
    products_l = _many(root, "products", Product, reasons)
    agents_l = _many(root, "agents", Agent, reasons)
    jobs_l = _many(root, "jobs", Job, reasons)
    templates_l = _many(root, "templates", Template, reasons)
    effects_l = _many(root, "effects", Effect, reasons)
    skills = _skills(root / "skills", reasons)

    _check_rules(rules, reasons)
    _dupes([c.id for c in claims_l], "claim", reasons)
    claims = {c.id: c for c in claims_l}
    products = _check_products(products_l, claims, reasons)
    _check_agents(agents_l, routes, reasons)
    agents = {a.id: a for a in agents_l}
    _check_scopes(rules, {"product": set(products), "agent": set(agents)}, reasons)
    _dupes([j.id for j in jobs_l], "job", reasons)
    jobs = {j.id: j for j in jobs_l}
    for job in jobs_l:
        _check_job(job, agents, skills, reasons)
    for job in jobs_l:
        _check_flow(
            job, {j.id for j in jobs_l}, {e.id: e for e in effects_l}, {t.id for t in templates_l}, reasons
        )
    for t in templates_l:
        if t.job not in jobs:
            reasons.append(f"template {t.id}: unknown job {t.job}")
    _dupes([t.id for t in templates_l], "template", reasons)
    _dupes([e.id for e in effects_l], "effect", reasons)
    _check_built_in(jobs_l, {e.id: e for e in effects_l}, reasons)
    for e in effects_l:
        _check_effect(e, owner.allowed_hosts if owner else [], reasons)
    if owner:
        for g in owner.goals:
            if g.job not in jobs:
                reasons.append(f"goal {g.id}: unknown job {g.job}")
            elif g.measure not in {e.id for e in jobs[g.job].end_states}:
                reasons.append(f"goal {g.id}: measure {g.measure} is not an end state of {g.job}")
    if reasons:
        raise RegistryError(reasons)

    sections = {
        "owner": [owner],
        "rules": rules,
        "claims": claims_l,
        "products": products_l,
        "agents": agents_l,
        "jobs": jobs_l,
        "templates": templates_l,
        "effects": effects_l,
        "skills": list(skills.values()),
    }
    versions = {k: versions_of(v) for k, v in sections.items()}
    return Registry(
        owner,
        {r.id: r for r in rules},
        claims,
        products,
        agents,
        jobs,
        {t.id: t for t in templates_l},
        {e.id: e for e in effects_l},
        skills,
        {p.id: p for p in sorted(products_l, key=lambda p: p.version)},
        versions,
    )
