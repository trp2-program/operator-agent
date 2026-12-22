"""Decides how far an action may go without the owner. Strictest answer wins; unknown actions wait."""

from operator_agent.core import vocab
from operator_agent.registry.schemas import Job


def tier_for(action: str, entry_tier: str, job: Job | None, flags: frozenset[str] = frozenset()) -> str:
    """flags: further actions that code found in the content, such as a price in a reply."""
    tiers = [entry_tier, *(vocab.FLOORS.get(f, "wait") for f in flags)]
    if action in vocab.GRANTS:
        return max([*tiers, vocab.GRANTS[action]], key=vocab.rank)
    if action in vocab.FLOORS:
        tiers.append(vocab.FLOORS[action])
    if job and action in job.permissions:
        tiers.append(job.permissions[action])
    elif action not in vocab.FLOORS:
        tiers.append("wait")
    return max(tiers, key=vocab.rank)
