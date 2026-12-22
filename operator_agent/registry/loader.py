"""Loads the registry files, checks every cross-reference and refuses conflicts and loosened rules."""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError

from operator_agent.core import vocab
from operator_agent.registry.schemas import Agent, Claim, Job, Owner, Product, Rule, Template

SKILL_KEYS = {"name", "description"}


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
    skills: dict[str, str]
    versions: dict[str, str] = field(default_factory=dict)

    def active_rules(self) -> dict[str, Rule]:
        return {r.topic: r for r in self.rules.values() if r.status == "active"}


def _read(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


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
        if entry := _parse(model, _read(path), f"{folder}/{path.name}", reasons):
            out.append(entry)
    return out


def _list(root: Path, name: str, key: str, model, reasons) -> list:
    data = _read(root / name) or {}
    return [e for i, d in enumerate(data.get(key, [])) if (e := _parse(model, d, f"{name}[{i}]", reasons))]


def _dupes(ids, what: str, reasons):
    for i, n in Counter(ids).items():
        if n > 1:
            reasons.append(f"{what} {i} appears {n} times")


def _skills(root: Path, reasons) -> dict[str, str]:
    skills = {}
    for path in sorted(root.glob("*/SKILL.md")):
        text = path.read_text(encoding="utf-8")
        head = yaml.safe_load(text.split("---")[1]) if text.startswith("---") else None
        if not isinstance(head, dict) or not {"name", "description"} <= head.keys():
            reasons.append(f"skill {path.parent.name}: needs a name and a description")
            continue
        if extra := head.keys() - SKILL_KEYS:
            reasons.append(f"skill {path.parent.name}: a skill holds advice only, refused {sorted(extra)}")
            continue
        skills[path.parent.name] = head["description"]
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
        for t in set(a.tools) - vocab.TOOLS:
            reasons.append(f"agent {a.id}: unknown tool {t}")
        for c in set(a.context) - vocab.CONTEXT_PARTS:
            reasons.append(f"agent {a.id}: unknown context part {c}")


def _check_job(job: Job, agents: dict, skills: dict, reasons):
    where = f"job {job.id}"
    stage_ids = [s.id for s in job.stages]
    _dupes(stage_ids, f"{where}: stage", reasons)
    _dupes([e.id for e in job.end_states], f"{where}: end state", reasons)
    for t in set(job.triggers) - vocab.TRIGGERS:
        reasons.append(f"{where}: unknown trigger {t}")
    for a in set(job.agents) - agents.keys():
        reasons.append(f"{where}: unknown agent {a}")
    for s in set(job.skills) - skills.keys():
        reasons.append(f"{where}: unknown skill {s}")
    for stage in job.stages:
        for f in set(stage.needs) - set(job.facts):
            reasons.append(f"{where}: stage {stage.id} needs unknown fact {f}")
        for a in set(stage.approvals) - vocab.APPROVERS:
            reasons.append(f"{where}: stage {stage.id} needs approval from unknown {a}")
    for end in job.end_states:
        if end.proof not in vocab.PROOFS:
            reasons.append(f"{where}: end state {end.id} has unknown proof {end.proof}")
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


def _digest(entries) -> str:
    blob = json.dumps([e.model_dump(mode="json") for e in entries], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def load(root: Path, *, skills_dir: Path | None = None, routes: set[str] | None = None) -> Registry:
    reasons: list[str] = []
    owner = _parse(Owner, _read(root / "owner.yaml"), "owner.yaml", reasons)
    rules = _list(root, "rules.yaml", "rules", Rule, reasons)
    claims_l = _list(root, "claims.yaml", "claims", Claim, reasons)
    products_l = _many(root, "products", Product, reasons)
    agents_l = _many(root, "agents", Agent, reasons)
    jobs_l = _many(root, "jobs", Job, reasons)
    templates_l = _many(root, "templates", Template, reasons)
    skills = _skills(skills_dir, reasons) if skills_dir and skills_dir.exists() else {}

    _check_rules(rules, reasons)
    _dupes([c.id for c in claims_l], "claim", reasons)
    claims = {c.id: c for c in claims_l}
    products = _check_products(products_l, claims, reasons)
    _check_agents(agents_l, routes, reasons)
    agents = {a.id: a for a in agents_l}
    _dupes([j.id for j in jobs_l], "job", reasons)
    jobs = {j.id: j for j in jobs_l}
    for job in jobs_l:
        _check_job(job, agents, skills, reasons)
    for t in templates_l:
        if t.job not in jobs:
            reasons.append(f"template {t.id}: unknown job {t.job}")
    _dupes([t.id for t in templates_l], "template", reasons)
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
    }
    versions = {k: _digest(v) for k, v in sections.items()}
    return Registry(
        owner,
        {r.id: r for r in rules},
        claims,
        products,
        agents,
        jobs,
        {t.id: t for t in templates_l},
        skills,
        versions,
    )
